import json
import types
import sys
import math
import os
import re

import pytest

from extract import extract_design, features
from extract.bodies import body_look, extract_bodies
from extract.common import Context
from extract.model import MODEL_SCHEMA

import fakes
from fakes import NS, obj, pt

SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "model-schema", "model.schema.json")


def validate(model):
    jsonschema = pytest.importorskip("jsonschema")
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        jsonschema.validate(model, json.load(f))


def box_design(extra=()):
    sketch = fakes.box_sketch()
    extrude = obj(
        "ExtrudeFeature",
        profile=fakes.profile_for(sketch),
        operation=3,
        hasTwoExtents=False,
        extentDefinition=obj("DistanceExtentDefinition", distance=fakes.param(1.0)),
        taperAngle=fakes.param(0.0),
    )
    timeline = [fakes.timeline_object(sketch, "Sketch1"), fakes.timeline_object(extrude, "Extrude1")]
    timeline += list(extra)
    body = fakes.fake_body("Body1", 12.0, 38.0, (2.0, 1.5, 0.5))
    params = [NS(name="L", expression="40 mm", unit="mm", value=4.0, comment="")]
    return fakes.fake_design(timeline, [body], params, params), sketch


def test_box_sketch_and_extrude():
    design, _ = box_design()
    model = extract_design(fakes.fake_app(), design)
    assert model["schema"] == MODEL_SCHEMA
    assert model["units"] == "mm"
    sketch, extrude = model["timeline"]
    assert sketch["kind"] == "sketch"
    assert sketch["plane"]["standard"] == "XY"
    assert [ln["id"] for ln in sketch["lines"]] == ["l1", "l2", "l3", "l4"]
    assert sketch["lines"][1]["end"] == [40.0, 30.0]
    assert sketch["points"] == []
    assert extrude["kind"] == "extrude"
    assert extrude["sketch"] == sketch["id"]
    assert extrude["operation"] == "new"
    assert extrude["extent"] == {"type": "distance", "distance_mm": 10.0, "direction": "positive"}
    assert extrude["profiles"] == [{"loops": [{"outer": True, "curves": ["l1", "l2", "l3", "l4"]}]}]
    assert model["warnings"] == []
    validate(model)


def test_lines_on_top_of_each_other_get_the_same_points():
    from extract import units
    drawn, projected = NS(x=2.293913666783449, y=1.2), NS(x=2.2939136667834372, y=1.2)
    assert drawn.x != projected.x
    assert units.point2_mm(drawn) == units.point2_mm(projected) == [22.939136668, 12.0]
    assert str(units.point2_mm(NS(x=-1e-14, y=0.0))[0]) == "0.0"  # and not -0.0


def test_parameters_and_bodies_are_in_millimeters():
    design, _ = box_design()
    model = extract_design(fakes.fake_app(), design)
    assert model["parameters"] == [
        {"name": "L", "kind": "user", "expression": "40 mm", "unit": "mm", "quantity": "length", "value": 40.0}
    ]
    body = model["bodies"][0]
    assert math.isclose(body["volume_mm3"], 12000.0)
    assert math.isclose(body["area_mm2"], 3800.0)
    assert body["center_of_mass_mm"] == [20.0, 15.0, 5.0]
    assert "bounds_mm" not in body


def test_a_body_records_where_it_reaches():
    design, _ = box_design()
    design.allComponents[0].bRepBodies[0].boundingBox = NS(minPoint=pt(0, 0, 0), maxPoint=pt(4, 3, 1))
    body = extract_design(fakes.fake_app(), design)["bodies"][0]
    assert body["bounds_mm"] == [[0.0, 0.0, 0.0], [40.0, 30.0, 10.0]]


@pytest.mark.parametrize("volumes,expected,area", [
    ({3: 0.0, 2: 0.0, 1: 7.5, 0: 8.0}, 7500.0, 2500.0),
    ({3: 9.0}, 9000.0, 2500.0),
    ({3: 0.0, 2: 0.0, 1: 0.0, 0: 0.0}, 0.0, 2500.0),
])
def test_a_volume_of_zero_comes_from_the_next_accuracy(monkeypatch, volumes, expected, area):
    levels = NS(LowCalculationAccuracy=0, MediumCalculationAccuracy=1,
                HighCalculationAccuracy=2, VeryHighCalculationAccuracy=3)
    fusion = NS(CalculationAccuracy=levels)
    monkeypatch.setitem(sys.modules, "adsk", NS(fusion=fusion))
    monkeypatch.setitem(sys.modules, "adsk.fusion", fusion)

    def measure(level):
        return NS(volume=volumes[level], area=25.0 if level == 3 else 30.0,
                  centerOfMass=NS(x=float(level), y=0.0, z=0.0))

    design, _ = box_design()
    design.allComponents[0].bRepBodies[0].getPhysicalProperties = measure
    body = extract_design(fakes.fake_app(), design)["bodies"][0]
    assert math.isclose(body["volume_mm3"], expected)
    assert math.isclose(body["area_mm2"], area)


def _look(name, **values):
    from types import SimpleNamespace as NS
    return NS(id=name, name=name,
              appearanceProperties=[NS(id=key, value=value) for key, value in values.items()])


def _opacity(**attrs):
    body = fakes.fake_body("Panel", 1.0, 6.0, (0, 0, 0))
    vars(body).update(attrs)
    component = fakes.obj("Component", name="Door", bRepBodies=[body])
    design = fakes.obj("Design", allComponents=[component])
    return extract_bodies(design, Context())[0].get("opacity")


def test_a_see_through_body_states_its_opacity():
    from types import SimpleNamespace as NS
    solid = _look("Steel", opaque_albedo=None)
    acrylic = _look("Acrylic", transparent_color=None, transparent_distance=1.0)
    assert _opacity(appearance=solid) is None
    assert _opacity(appearance=acrylic) == 0.3
    assert _opacity(appearance=_look("Tint", generic_transparency=0.6)) == 0.4
    assert _opacity(appearance=_look("Window", glazing_transmittance_color=None)) == 0.3
    assert _opacity(appearance=_look("Invisible", generic_transparency=1.0)) == 0.1
    assert _opacity(appearance=solid, visibleOpacity=0.5) == 0.5
    assert _opacity(appearance=solid, opacity=0.25) == 0.25
    # Fusion draws the faces' appearance, whatever the body's says.
    assert _opacity(appearance=solid, faces=[NS(appearance=acrylic)] * 2) == 0.3
    assert _opacity(appearance=acrylic, faces=[NS(appearance=solid)] * 2) is None
    assert _opacity(appearance=acrylic, faces=[NS(appearance=solid), NS(appearance=acrylic)]) == 0.3


def test_an_opacity_that_cannot_be_read_counts_as_opaque():
    class Unreadable:
        @property
        def appearanceProperties(self):
            raise RuntimeError("no material")

    assert _opacity(appearance=Unreadable(), visibleOpacity="?") is None
    assert _opacity() is None


def test_unsupported_feature_gets_an_entry_and_a_warning():
    loft = obj("LoftFeature")
    design, _ = box_design([fakes.timeline_object(loft, "Loft1")])
    model = extract_design(fakes.fake_app(), design)
    entry = model["timeline"][-1]
    assert entry["kind"] == "unsupported"
    assert entry["fusion_type"] == "LoftFeature"
    assert any("Loft1" in w for w in model["warnings"])
    validate(model)


def test_suppressed_flag_is_carried():
    design, sketch = box_design()
    design.timeline.item(1).isSuppressed = True
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["suppressed"] is True


@pytest.mark.parametrize("suppressed", [False, True])
def test_delete_faces_report_missing_inputs(suppressed):
    from extract.common import Context
    from extract.model import extract_timeline

    entries = [fakes.timeline_object(obj("DeleteFaceFeature"), f"DeleteFace{i}")
               for i in range(1, 4)]
    for entry in entries:
        entry.isSuppressed = suppressed
    design, _ = box_design(entries)
    ctx = Context()
    timeline = extract_timeline(design, ctx)
    refused = timeline[-3:]
    assert len(refused) == 3
    for entry in refused:
        assert entry["kind"] == "unsupported"
        assert entry["fusion_type"] == "DeleteFaceFeature"
        assert entry["suppressed"] is suppressed
        assert "the deleted faces can't be read just before the step" in entry["reason"]
    model = extract_design(fakes.fake_app(), design)
    assert any("the deleted faces can't be read just before the step" in warning
               for warning in model["warnings"])


def test_tapered_extrude_is_preserved():
    design, _ = box_design()
    design.timeline.item(1).entity.taperAngle = fakes.param(math.radians(5))
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["taper_deg"] == pytest.approx(5)


def test_symmetric_and_through_all_extents():
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.extentDefinition = obj("SymmetricExtentDefinition", distance=fakes.param(0.5), isFullLength=False)
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["extent"] == {"type": "distance", "distance_mm": 10.0, "direction": "symmetric"}
    ext.extentDefinition = obj("ThroughAllExtentDefinition", direction=1)
    ext.operation = 1
    ext.participantBodies = [NS(name="Body1", boundingBox=NS(minPoint=pt(0, 0, -1), maxPoint=pt(4, 3, 0)))]
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["extent"]["direction"] == "negative"
    assert model["timeline"][1]["extent"]["distance_mm"] == 11


def test_two_sided_extent():
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.hasTwoExtents = True
    ext.extentOne = obj("DistanceExtentDefinition", distance=fakes.param(0.4))
    ext.extentTwo = obj("DistanceExtentDefinition", distance=fakes.param(0.2))
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["extent"] == {"type": "two_sides", "distance_mm": 4.0, "distance2_mm": 2.0}


def test_revolve_about_a_sketch_line():
    axis = fakes.sketch_line((0, 0), (0, 2), "axis", construction=True)
    rect = [
        fakes.sketch_line((0.5, 0), (1.5, 0), "r1"),
        fakes.sketch_line((1.5, 0), (1.5, 2), "r2"),
        fakes.sketch_line((1.5, 2), (0.5, 2), "r3"),
        fakes.sketch_line((0.5, 2), (0.5, 0), "r4"),
    ]
    sketch = fakes.fake_sketch("sk2", lines=[axis] + rect)
    profile = obj("Profile", parentSketch=sketch, profileLoops=[
        NS(isOuter=True, profileCurves=[NS(sketchEntity=ln) for ln in rect])])
    rev = obj("RevolveFeature", profile=profile, operation=3, axis=axis,
              extentDefinition=obj("AngleExtentDefinition", angle=fakes.param(2 * math.pi)))
    design = fakes.fake_design([fakes.timeline_object(sketch, "Sketch1"), fakes.timeline_object(rev, "Revolve1")])
    model = extract_design(fakes.fake_app(), design)
    item = model["timeline"][1]
    assert item["kind"] == "revolve"
    assert item["axis"] == {"type": "sketch_line", "entity": "l1"}
    assert math.isclose(item["angle_deg"], 360.0)
    assert item["profiles"][0]["loops"][0]["curves"] == ["l2", "l3", "l4", "l5"]
    validate(model)


def test_fillet_edges_become_points():
    edge = NS(pointOnEdge=pt(0.0, 0.0, 0.5))
    fillet = obj("FilletFeature", edgeSets=[obj("ConstantRadiusFilletEdgeSet", radius=fakes.param(0.5), edges=[edge])])
    design, _ = box_design([fakes.timeline_object(fillet, "Fillet1")])
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][2] == {
        "id": "t3", "name": "Fillet1", "kind": "fillet", "suppressed": False,
        "edge_sets": [{"radius_mm": 5.0, "edges": [{"point": [0.0, 0.0, 5.0]}]}],
    }
    validate(model)


def test_variable_fillet_is_unsupported():
    fillet = obj("FilletFeature", edgeSets=[obj("VariableRadiusFilletEdgeSet")])
    design, _ = box_design([fakes.timeline_object(fillet, "Fillet1")])
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][2]["kind"] == "unsupported"


def test_counterbore_hole_from_a_sketch_point():
    sketch = fakes.fake_sketch("top", points=[fakes.sketch_point(2.0, 1.5, "hp")])
    sketch.transform = fakes.transform((0, 0, 1.0), (1, 0, 0), (0, 1, 0), (0, 0, 1))
    sp = NS(worldGeometry=pt(2.0, 1.5, 1.0), parentSketch=sketch)
    hole = obj(
        "HoleFeature", holeType=1,
        holePositionDefinition=obj("SketchPointsHolePositionDefinition", sketchPoints=[sp]),
        extentDefinition=obj("ThroughAllExtentDefinition"),
        holeDiameter=fakes.param(0.6), counterboreDiameter=fakes.param(1.0), counterboreDepth=fakes.param(0.4),
    )
    design, _ = box_design([fakes.timeline_object(sketch, "Sketch2"), fakes.timeline_object(hole, "Hole1")])
    model = extract_design(fakes.fake_app(), design)
    sk2 = model["timeline"][2]
    assert sk2["plane"]["standard"] == "XY" and sk2["plane"]["offset_mm"] == 10.0
    assert sk2["points"] == [{"id": "p2", "position": [20.0, 15.0]}]
    item = model["timeline"][3]
    assert item["hole_type"] == "counterbore"
    assert item["positions"] == [[20.0, 15.0, 10.0]]
    assert item["direction"] == [-0.0, -0.0, -1.0]
    assert item["diameter_mm"] == 6.0
    assert item["counterbore_diameter_mm"] == 10.0 and item["counterbore_depth_mm"] == 4.0
    assert item["extent"] == {"type": "through_all"}
    validate(model)


def test_an_exception_in_one_feature_does_not_lose_the_rest():
    broken = obj("ExtrudeFeature")  # no profile attribute
    design, _ = box_design([fakes.timeline_object(broken, "Broken")])
    model = extract_design(fakes.fake_app(), design)
    assert [t["kind"] for t in model["timeline"]] == ["sketch", "extrude", "unsupported"]
    assert any("Broken" in w for w in model["warnings"])


def test_hand_written_models_match_the_schema():
    models = os.path.join(os.path.dirname(__file__), "..", "models")
    names = sorted(n for n in os.listdir(models) if n.endswith(".json"))
    assert names
    for n in names:
        with open(os.path.join(models, n), encoding="utf-8") as f:
            validate(json.load(f))


def test_timeline_groups_are_skipped_and_features_still_read():
    from types import SimpleNamespace as NS
    group = NS(isGroup=True, name="Group1", isSuppressed=False)
    design, _ = box_design()
    items = [design.timeline.item(i) for i in range(design.timeline.count)]
    design.timeline = fakes.Timeline([group] + items)
    model = extract_design(fakes.fake_app(), design)
    assert len(model["timeline"]) == len(items)
    assert model["timeline"][0]["id"] == "t1"


@pytest.mark.parametrize("definition", ["Offset", "Angle", "ThreePoints", "Midplane", "Tangent"])
def test_evaluated_construction_plane(definition):
    plane = obj("ConstructionPlane", definition=obj(definition + "ConstructionPlaneDefinition"),
                geometry=NS(origin=pt(0, 0, 2), normal=pt(0, 0, 1)))
    design, _ = box_design([fakes.timeline_object(plane, "Plane1")])
    model = extract_design(fakes.fake_app(), design)
    entry = model["timeline"][-1]
    assert entry["kind"] == "construction_plane"
    assert entry["plane"]["origin"] == [0, 0, 20]
    x, y = entry["plane"]["x_dir"], entry["plane"]["y_dir"]
    assert x[0]*y[1] - x[1]*y[0] == pytest.approx(1)
    validate(model)


def test_modern_extrude_extent_one():
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    del ext.extentDefinition
    ext.extentOne = obj("DistanceExtentDefinition", distance=fakes.param(0.4))
    ext.isSymmetric = True
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["extent"] == {
        "type": "distance", "distance_mm": 4.0, "direction": "symmetric"}


def test_chord_fillet_matches_shared_model():
    fillet = obj("FilletFeature", edgeSets=[obj("ConstantRadiusFilletEdgeSet",
        isChordLength=True, radius=fakes.param(0.1), edges=[obj("BRepEdge", pointOnEdge=pt(2,0,1))])])
    design, _ = box_design([fakes.timeline_object(fillet, "fillet_chord")])
    model = extract_design(fakes.fake_app(), design)
    assert model['timeline'][-1]['fillet_type'] == 'chord'
    assert model['timeline'][-1]['edge_sets'][0]['radius_mm'] == 1
    validate(model)


@pytest.mark.parametrize("kind, reason", [("BaseFeature", 'base feature: Fusion does not give its bodies'),
    ("Occurrence", "assembly occurrence"), ("MirrorFeature", 'Fusion does not give the position and direction of its plane'),
    ("MoveFeature", "only bodies with a name, or faces")])
def test_explicit_refusals(kind, reason):
    design, _ = box_design([fakes.timeline_object(obj(kind), kind)])
    model = extract_design(fakes.fake_app(), design)
    assert reason in model["timeline"][-1]["reason"]
    validate(model)


def test_fillet_entity_selection():
    fillet = obj("FilletFeature", edgeSets=[obj("ConstantRadiusFilletEdgeSet",
        radius=fakes.param(0.1), entities=[NS(pointOnEdge=pt(1, 2, 3))])])
    design, _ = box_design([fakes.timeline_object(fillet, "Fillet1")])
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][-1]["edge_sets"] == [
        {"radius_mm": 1, "edges": [{"point": [10, 20, 30]}]}]


@pytest.mark.parametrize("angle", [90, 360])
def test_revolve_angle_one(angle):
    design, sketch = box_design()
    axis = sketch.sketchCurves.sketchLines[0]
    rev = obj("RevolveFeature", profile=fakes.profile_for(sketch), operation=3,
              axis=axis, angleOne=fakes.param(math.radians(angle)), angleTwo=None)
    design.timeline.item(1).entity = rev
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["angle_deg"] == pytest.approx(angle)
    validate(model)


@pytest.mark.parametrize("hole_type", [0, 2])
def test_simple_and_countersink_depth(hole_type):
    sketch = fakes.fake_sketch("holes")
    sp = NS(worldGeometry=pt(1, 2, 0), parentSketch=sketch)
    hole = obj("HoleFeature", holeType=hole_type,
        holePositionDefinition=obj("SketchPointsHolePositionDefinition", sketchPoints=[sp]),
        extentDefinition=obj("DistanceExtentDefinition", distance=fakes.param(2)),
        holeDiameter=fakes.param(0.4), countersinkDiameter=fakes.param(0.8),
        countersinkAngle=fakes.param(math.pi / 2))
    design, _ = box_design([fakes.timeline_object(hole, "Hole1")])
    model = extract_design(fakes.fake_app(), design)
    entry = model["timeline"][-1]
    assert entry["hole_type"] == ("simple" if hole_type == 0 else "countersink")
    assert entry["extent"] == {"type": "distance", "distance_mm": 20}
    if hole_type == 2:
        assert entry["countersink_angle_deg"] == pytest.approx(90)
    validate(model)


def test_rollback_restores_marker_on_cancel(monkeypatch):
    from extract import features
    design, _ = box_design()
    design.timeline.markerPosition = 2
    def cancel(*args):
        assert design.timeline.markerPosition == 1
        raise KeyboardInterrupt()
    monkeypatch.setitem(__import__('extract.model', fromlist=['_FEATURES'])._FEATURES,
                        'ExtrudeFeature', cancel)
    with pytest.raises(KeyboardInterrupt):
        extract_design(fakes.fake_app(), design)
    assert design.timeline.markerPosition == 2


def test_input_edges_read_before_feature_and_exception_reason():
    class BadFillet:
        objectType = 'adsk::fusion::FilletFeature'
        @property
        def edgeSets(self):
            assert design.timeline.markerPosition == 2
            raise RuntimeError('edge read failed')
    design, _ = box_design([fakes.timeline_object(BadFillet(), 'Fillet')])
    result = extract_design(fakes.fake_app(), design)
    reason = result['timeline'][-1]['reason']
    assert reason.startswith("FilletFeature Fillet: Fusion doesn't give its edgeSets (edge read failed)")
    assert "the bodies around the step don't show the picks either" in reason
    assert design.timeline.markerPosition == 3


def test_preservation_guard():
    from extract.runner import extract_preserving_design
    design, _ = box_design()
    extract_preserving_design(fakes.fake_app(), design)
    def broken(app, design):
        design.timeline.markerPosition = 0
        raise RuntimeError('mid-export')
    with pytest.raises(RuntimeError, match='mid-export'):
        extract_preserving_design(fakes.fake_app(), design, broken)
    assert design.timeline.markerPosition == design.timeline.count
    def mutates(app, design):
        design.allComponents[0].bRepBodies[0].physicalProperties.volume += 1
    result = extract_preserving_design(fakes.fake_app(), design, mutates)
    assert 'body mass properties' in result['error']
    assert 'before=' in result['error'] and 'rel=' in result['error']
    validate(result)


def test_to_entity_planar_extrude():
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.extentOne = obj('ToEntityExtentDefinition', entity=obj('ConstructionPlane',
        geometry=NS(origin=pt(0, 0, 2), normal=pt(0, 0, 1))), offset=fakes.param(0))
    result = extract_design(fakes.fake_app(), design)
    assert result['timeline'][1]['extent']['distance_mm'] == 20


def test_edge_hole_evaluated_placement():
    hole = obj('HoleFeature', holeType=0,
        holePositionDefinition=obj('EdgeHolePositionDefinition'),
        position=pt(1, 2, 3), direction=pt(0, 0, -1),
        extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)),
        holeDiameter=fakes.param(.4))
    design, _ = box_design([fakes.timeline_object(hole, 'Hole')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['positions'] == [[10, 20, 30]]
    assert entry['direction'] == [0, 0, -1]


@pytest.mark.parametrize('kind', ['ConstructionAxis', 'BRepEdge'])
def test_revolve_evaluated_axis(kind):
    design, sketch = box_design()
    design.timeline.item(1).entity = obj('RevolveFeature',
        profile=fakes.profile_for(sketch), operation=3,
        axis=obj(kind, geometry=fakes.straight((0, 0, 0), (0, 2, 0)) if kind == 'BRepEdge'
                 else obj('InfiniteLine3D', origin=pt(0, 0, 0), direction=pt(0, 1, 0))),
        angleOne=fakes.param(2 * math.pi))
    result = extract_design(fakes.fake_app(), design)
    axis = result['timeline'][1]['axis']
    assert axis['point'] == [0, 0, 0]
    assert axis['direction'] == [0, 1, 0]
    assert result['timeline'][0]['lines'][-1]['construction']


@pytest.mark.parametrize('kind', ['DistanceHoleExtentDefinition', 'AllHoleExtentDefinition', 'ToEntityHoleExtentDefinition'])
def test_hole_specific_extent_classes(kind):
    definition = obj(kind, distance=fakes.param(1),
        entity=NS(geometry=NS(origin=pt(0, 0, 0), normal=pt(0, 0, 1))))
    hole = obj('HoleFeature', holeType=0,
        holePositionDefinition=obj('EdgeHolePositionDefinition'),
        position=pt(0, 0, 1), direction=pt(0, 0, -1),
        extentDefinition=definition, holeDiameter=fakes.param(.4), tipAngle=fakes.param(math.pi / 2))
    design, _ = box_design([fakes.timeline_object(hole, 'Hole')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'hole'
    assert entry['tip_angle_deg'] == pytest.approx(90)
    if kind != 'AllHoleExtentDefinition':
        assert entry['extent']['distance_mm'] == pytest.approx(10)


@pytest.mark.parametrize('symmetric,second,first,total', [(True, 0, 90, 180), (False, 30, 90, 90), (False, 0, -270, -270)])
def test_revolve_extents(symmetric, second, first, total):
    design, sketch = box_design()
    design.timeline.item(1).entity = obj('RevolveFeature',
        profile=fakes.profile_for(sketch), operation=3, isSymmetric=symmetric,
        axis=sketch.sketchCurves.sketchLines[0],
        angleOne=fakes.param(math.radians(first)), angleTwo=fakes.param(math.radians(second)))
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['angle_deg'] == pytest.approx(total)
    assert entry['angle2_deg'] == pytest.approx(second)


def test_start_offset():
    design, _ = box_design()
    design.timeline.item(1).entity.startExtent = obj('OffsetStartDefinition', offset=fakes.param(.5))
    assert extract_design(fakes.fake_app(), design)['timeline'][1]['start_offset_mm'] == 5


@pytest.mark.parametrize('entity_kind,selection', [('ExtrudeFeature', 'features'), ('BRepBody', 'bodies')])
def test_planar_feature_mirror_and_split(entity_kind, selection):
    plane = NS(geometry=NS(origin=pt(0, 0, 0), normal=pt(1, 0, 0)))
    mirror = obj('MirrorFeature', mirrorPlane=plane, inputEntities=[obj(entity_kind, name='Extrude1')],
                 isCombine=False)
    split = obj('SplitBodyFeature', splittingTool=plane, splitBody=NS(name='Body1'))
    design, _ = box_design([fakes.timeline_object(mirror, 'Mirror'), fakes.timeline_object(split, 'Split')])
    entries = extract_design(fakes.fake_app(), design)['timeline']
    assert entries[-2][selection] == ['Extrude1']
    assert entries[-1]['kind'] == 'split'
    validate(extract_design(fakes.fake_app(), design))


def _mirrored_body(added=0, flag=None, sources=("Body1",), read_only_component=True):
    """A body mirror whose component holds `added` more bodies once the marker is past it."""
    class Component:
        @property
        def bRepBodies(self):
            past = design.timeline.markerPosition > 2
            return [NS(name=n) for n in (*sources, *(f"copy{i}" for i in range(added if past else 0)))]

    plane = NS(geometry=NS(origin=pt(4, 0, 0), normal=pt(1, 0, 0)))
    mirror = obj('MirrorFeature', mirrorPlane=plane, inputEntities=[obj('BRepBody', name=n) for n in sources])
    if read_only_component:
        mirror.parentComponent = Component()
    if flag is not None:
        mirror.isCombine = flag
    design, _ = box_design([fakes.timeline_object(mirror, 'Mirror1')])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model


@pytest.mark.parametrize('added,flag,combine', [(0, None, True), (0, True, True), (1, False, None),
                                                (1, None, None), (1, True, None)])
def test_body_mirror_says_whether_the_copy_was_joined(added, flag, combine):
    step = _mirrored_body(added, flag)['timeline'][-1]
    assert step['kind'] == 'mirror'
    assert step['bodies'] == ['Body1']
    assert step.get('combine') == combine
    assert '_mirrored' not in step


@pytest.mark.parametrize('flag,combine', [(True, True), (False, None)])
def test_body_mirror_without_readable_bodies_takes_the_feature_setting(flag, combine):
    assert _mirrored_body(flag=flag, read_only_component=False)['timeline'][-1].get('combine') == combine


@pytest.mark.parametrize('kwargs,reason', [
    (dict(read_only_component=False), "can't be read whether the mirrored copies are joined"),
    (dict(added=1, sources=("Body1", "Body2")), 'added 1 bodies for 2 mirrored'),
    (dict(added=0, flag=False), 'added 0 bodies for 1 mirrored'),
])
def test_body_mirror_with_an_unproven_join_is_refused(kwargs, reason):
    model = _mirrored_body(**kwargs)
    assert any(reason in warning for warning in model['warnings']), model['warnings']
    assert not any(step['kind'] == 'mirror' for step in model['timeline'])


def test_new_body_name_is_read_after_the_feature():
    design, _ = box_design()
    tl = design.timeline
    ext = tl.item(1).entity
    body = NS(name="Bracket")

    def bodies_now():
        # Fusion: rolled to just before the feature, it has made no body yet.
        return [body] if tl.markerPosition >= 2 else []

    class Rolled:
        def __init__(self, inner):
            self._inner = inner

        @property
        def bodies(self):
            return bodies_now()

        def __getattr__(self, attr):
            return getattr(self._inner, attr)

    tl.item(1).entity = Rolled(ext)
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["body_name"] == "Bracket"
    assert tl.markerPosition == tl.count


@pytest.mark.parametrize("edge_set_type", ["ConstantRadiusFilletEdgeSet", "VariableRadiusFilletEdgeSet"])
@pytest.mark.parametrize("feature_attrs, set_attrs", [({"isG2": True}, {}), ({}, {"continuity": 2})])
def test_curvature_fillet_refuses_with_reason(feature_attrs, set_attrs, edge_set_type):
    es = obj(edge_set_type, isChordLength=False, **set_attrs)
    fillet = obj("FilletFeature", edgeSets=[es], **feature_attrs)
    design, _ = box_design([fakes.timeline_object(fillet, "Fillet1")])
    model = extract_design(fakes.fake_app(), design)
    reason = model["timeline"][-1]["reason"]
    assert "curvature (G2) fillet: not supported yet" in reason
    assert "SolidCraft's curvature fillet isn't the same shape as Fusion's" in reason
    assert model["timeline"][-1]["kind"] == "unsupported"


def test_split_accepts_direct_plane_and_evaluated_body():
    from extract.features import extract_split
    from extract.common import Context
    feature = NS(splittingTool=NS(origin=pt(0, 0, 1), normal=pt(0, 0, 1)),
                 bodies=[NS(name="Block")])
    assert extract_split(feature, "t1", "Split", False, Context())["plane"]["normal"] == [0, 0, -1]


@pytest.mark.parametrize("tool, named", [
    (obj("SketchCircle", geometry=obj("Circle3D", center=pt(0, 0, 0), normal=pt(0, 0, 1), radius=1)),
     "SketchCircle (Circle3D)"),
    (obj("SketchArc", geometry=obj("Arc3D", center=pt(0, 0, 0), normal=pt(0, 0, 1))), "SketchArc (Arc3D)"),
    (obj("SketchLine", geometry=obj("Line3D")), "SketchLine (Line3D)"),
    (obj("BRepFace", geometry=obj("Cylinder", origin=pt(0, 0, 0), axis=pt(0, 0, 1))), "BRepFace (Cylinder)"),
    (obj("BRepBody", name="Cutter"), "BRepBody"),
    (None, "doesn't give the splitting tool"),
])
def test_split_by_anything_but_a_plane_is_refused_by_name(tool, named):
    split = obj("SplitBodyFeature", splittingTool=tool, bodies=[NS(name="Block")])
    design, _ = box_design([fakes.timeline_object(split, "Split1")])
    entry = extract_design(fakes.fake_app(), design)["timeline"][-1]
    assert entry["kind"] == "unsupported"
    assert entry["reason"].startswith("SplitBodyFeature Split1: split body: ")
    assert named in entry["reason"]


def test_split_tool_that_fusion_does_not_read_is_named():
    class Face:
        objectType = "adsk::fusion::BRepFace"

        @property
        def geometry(self):
            raise RuntimeError("3 : the face is gone")
    split = obj("SplitBodyFeature", splittingTool=Face(), bodies=[NS(name="Block")])
    design, _ = box_design([fakes.timeline_object(split, "Split1")])
    reason = extract_design(fakes.fake_app(), design)["timeline"][-1]["reason"]
    assert "its BRepFace tool can't be read: 3 : the face is gone" in reason


@pytest.mark.parametrize("tool_type", ["ConstructionPlane", "BRepFace"])
def test_split_by_a_plane_or_a_flat_face(tool_type):
    tool = obj(tool_type, geometry=obj("Plane", origin=pt(1, 0, 2), normal=pt(0, 0, 2)))
    split = obj("SplitBodyFeature", splittingTool=tool, bodies=[NS(name="Block")])
    from extract.common import Context
    entry = features.extract_split(split, "t1", "Split1", False, Context())
    assert entry["plane"] == {"origin": [10, 0, 20], "normal": [0, 0, -1]}


def test_base_step_payload_and_cleanup(tmp_path):
    from extract.features import extract_base
    from extract.common import Context
    class Manager:
        def createSTEPExportOptions(self, path, body):
            assert body.bRepBodies[0].name == "Imported"
            return path
        def execute(self, path):
            with open(path, "w") as stream:
                stream.write("ISO-10303-21;\n#1=MANIFOLD_SOLID_BREP('Imported',#2);\nEND-ISO-10303-21;")
            return True
    ctx = Context()
    ctx.step_directory = str(tmp_path)
    body = NS(name="Imported")
    feature = NS(bodies=[body],
                 parentComponent=NS(bRepBodies=[body], parentDesign=NS(exportManager=Manager())))
    result = extract_base(feature, "t1", "Base", False, ctx)
    assert result["kind"] == "base_step"
    assert result["step_bodies"][0]["step_text"].startswith("ISO-10303-21;")
    assert list(tmp_path.iterdir()) == []


def test_multiple_fillet_sets_are_not_blanket_refused():
    feature = obj("FilletFeature", edgeSets=[NS(), NS()])
    design, _ = box_design([fakes.timeline_object(feature, "Fillet")])
    assert "simultaneous blending" not in extract_design(fakes.fake_app(), design)["timeline"][-1]["reason"]


def test_remove_body_has_specific_reason():
    design, _ = box_design([fakes.timeline_object(obj("RemoveFeature"), "RemoveBody-Body")])
    assert "Remove: Fusion doesn't give the removed body" in extract_design(fakes.fake_app(), design)["timeline"][-1]["reason"]


def test_one_side_to_hole_reads_target_without_extent():
    from extract.features import extract_hole
    from extract.common import Context
    feature = NS(holeType=0, holePositionDefinition=obj("EdgeHolePositionDefinition"),
                 position=pt(0, 0, 0), direction=pt(0, 0, -1),
                 extentDefinition=obj("OneSideToExtentDefinition", toEntity=NS(
                     geometry=NS(origin=pt(0, 0, -2), normal=pt(0, 0, 1)))),
                 holeDiameter=fakes.param(.4))
    assert extract_hole(feature, "t1", "Hole", False, Context())["extent"]["distance_mm"] == 20


def test_offset_to_plane_measures_length_from_start():
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.startExtent = obj('OffsetStartDefinition', offset=fakes.param(.3))
    ext.extentDefinition = obj('ToEntityExtentDefinition', entity=NS(
        geometry=NS(origin=pt(0, 0, 2), normal=pt(0, 0, 1))))
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['start_offset_mm'] == 3
    assert entry['extent']['distance_mm'] == 17


@pytest.mark.parametrize('direction', [0, 1, 2])
def test_through_all_uses_corners_on_both_sides(direction):
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.extentDefinition = obj('ThroughAllExtentDefinition', direction=direction)
    ext.operation = 1
    ext.participantBodies = [NS(name='Body1', boundingBox=NS(
        minPoint=pt(-1, -1, -3), maxPoint=pt(1, 1, 2)))]
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    if direction == 2:
        assert entry['extent'] == {'type': 'two_sides', 'distance_mm': 21, 'distance2_mm': 31}
    else:
        assert entry['extent'] == {'type': 'distance', 'distance_mm': 21 if direction == 0 else 31,
                                   'direction': 'positive' if direction == 0 else 'negative'}


@pytest.mark.parametrize('stated', [0, 1])
def test_through_all_cuts_into_the_material_whatever_side_is_stated(stated):
    # A cut sketched on the top face with all material below it (P20) removes material below.
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.extentDefinition = obj('ThroughAllExtentDefinition', direction=stated)
    ext.operation = 1
    ext.participantBodies = [NS(name='Body1', boundingBox=NS(minPoint=pt(-1, -1, -1), maxPoint=pt(1, 1, 0)))]
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['extent'] == {'type': 'distance', 'distance_mm': 11, 'direction': 'negative'}


def flat_face(z, normal=(0, 0, 1)):
    return NS(geometry=obj('Plane', origin=pt(0, 0, z), normal=pt(*normal)))


@pytest.mark.parametrize('operation', [0, 3])
def test_through_all_added_material_takes_its_length_from_the_finished_feature(operation):
    # SolidCraft's through-all runs past the model; Fusion's stops at its end (F51, F67).
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.extentDefinition = obj('ThroughAllExtentDefinition', direction=0)
    ext.operation = operation
    ext.endFaces = [flat_face(1.5), flat_face(1.5, (0, 0, -1))]
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['extent'] == {'type': 'distance', 'distance_mm': 15, 'direction': 'positive'}
    ext.endFaces = [flat_face(-1.5)]
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['extent'] == {'type': 'distance', 'distance_mm': 15, 'direction': 'negative'}
    for faces, reason in (([], 'one flat end'), ([flat_face(1), flat_face(2)], 'one flat end'),
                          ([flat_face(1, (1, 0, 0))], 'slanted or curved')):
        ext.endFaces = faces
        entry = extract_design(fakes.fake_app(), design)['timeline'][1]
        assert entry['kind'] == 'unsupported' and reason in entry['reason']


@pytest.mark.parametrize('operation,taper', [(1, 0.1)])
def test_tapered_through_all_cut_of_an_unreadable_profile_is_refused(operation, taper):
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.extentDefinition = obj('ThroughAllExtentDefinition', direction=0)
    ext.operation = operation
    ext.taperAngle = fakes.param(taper)
    ext.participantBodies = [NS(name='Body1', boundingBox=NS(minPoint=pt(-1, -1, 0), maxPoint=pt(1, 1, 1)))]
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    # The stand-in profile has no curves to move over. test_object_end.py has the ones that are exported.
    assert entry['kind'] == 'unsupported'
    assert 'extrude with a taper: the curves of its profile' in entry['reason']


def test_symmetric_revolve_stated_on_its_angle_extent():
    # F15c: Fusion keeps the symmetric flag on the extent definition and the angle of one side.
    design, sketch = box_design()
    design.timeline.item(1).entity = obj('RevolveFeature',
        profile=fakes.profile_for(sketch), operation=3,
        axis=sketch.sketchCurves.sketchLines[0],
        extentDefinition=obj('AngleExtentDefinition', angle=fakes.param(math.pi / 2), isSymmetric=True),
        angleOne=fakes.param(math.pi / 2))
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['angle_deg'] == pytest.approx(180)
    assert entry['symmetric'] is True


def test_empty_base_is_geometry_free():
    from extract.features import extract_base, Unsupported
    from extract.common import Context
    assert extract_base(NS(bodies=[]), "t1", "Empty", False, Context())["kind"] == "empty_base"
    with pytest.raises(Unsupported, match="base feature: Fusion does not give its bodies"):
        extract_base(NS(), "t1", "Unreadable", False, Context())


@pytest.mark.parametrize("kind", ["RemoveFeature", "MoveFeature"])
def test_named_body_edit(kind):
    matrix = [[0, -1, 0, 2], [1, 0, 0, 3], [0, 0, 1, 4], [0, 0, 0, 1]]
    body = obj("BRepBody", name="Body1")
    feature = obj(kind, bodies=[body], inputEntities=[body],
                  definition=NS(transform=NS(getCell=lambda r, c: matrix[r][c])))
    design, _ = box_design([fakes.timeline_object(feature, "Edit")])
    model = extract_design(fakes.fake_app(), design)
    entry = model["timeline"][-1]
    assert entry["kind"] == ("move" if kind == "MoveFeature" else "remove")
    assert entry["bodies"] == ["Body1"]
    if kind == "MoveFeature":
        assert [row[3] for row in entry["matrix"][:3]] == [20, 30, 40]
        assert entry["matrix"][0][:3] == [0, -1, 0]
    validate(model)


@pytest.mark.parametrize("value", [2, -1, float("nan")])
def test_move_rejects_nonrigid_matrix(value):
    matrix = [[value, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    feature = obj("MoveFeature", inputEntities=[obj("BRepBody", name="Body1")],
                  definition=NS(transform=NS(getCell=lambda r, c: matrix[r][c])))
    design, _ = box_design([fakes.timeline_object(feature, "Move")])
    assert extract_design(fakes.fake_app(), design)["timeline"][-1]["kind"] == "unsupported"


class _LostProfile:
    objectType = "adsk::fusion::ExtrudeFeature"

    @property
    def profile(self):
        raise RuntimeError("2 : InternalValidationError : res")


@pytest.mark.parametrize("state,message,said", [
    (1, "Profile 1 missing<b>1 Reference Failures</b><br/>The profile reference is lost.<br/>Profile 1 missing",
     '; Fusion marks it with a warning: "Profile 1 missing. 1 Reference Failures. The profile '
     'reference is lost". Repair it in Fusion and export again to keep this step'),
    (2, "", "; Fusion marks it with an error. Repair it in Fusion and export again to keep this step"),
    (4, "", "; Fusion has not computed it. Repair it in Fusion and export again to keep this step"),
    (0, "", ""),
])
def test_a_feature_that_lost_its_input_says_what_fusion_says(state, message, said):
    entry = fakes.timeline_object(_LostProfile(), "Pocket")
    entry.healthState, entry.errorOrWarningMessage = state, message
    # The body has no box, so it can't be shown that a failed step changed nothing.
    body = fakes.fake_body("Body1", 12.0, 38.0, (2.0, 1.5, 0.5))
    result = extract_design(fakes.fake_app(), fakes.fake_design([entry], [body]))
    step = result["timeline"][-1]
    assert step["kind"] == "unsupported"
    assert step["reason"].startswith("ExtrudeFeature Pocket: Fusion doesn't give its profile "
                                     "(2 : InternalValidationError : res), and its faces can't stand in for it: ")
    assert step["reason"].partition("; ")[2] == said.removeprefix("; ")
    assert any(w.startswith("Pocket: ExtrudeFeature skipped: Fusion doesn't give its profile") for w in result["warnings"])


@pytest.mark.parametrize("state,message,kept", [
    (1, "Profile 2 missing<b>1 Reference Failures</b><br/>The profile reference is lost and this feature is using "
        "cached geometry", False),
    (1, "Face 1 missing<b>1 Reference Failures</b><br/>The model is using cached geometry to solve", True),
    (0, "", True),
])
def test_an_extrude_that_lost_one_of_its_profiles_is_not_exported_with_the_rest(state, message, kept):
    design, _ = box_design()
    step = design.timeline.item(1)
    step.healthState, step.errorOrWarningMessage = state, message
    entry = extract_design(fakes.fake_app(), design)["timeline"][1]
    if kept:
        assert entry["kind"] == "extrude"
    else:
        assert entry["kind"] == "unsupported"
        assert "one of its profiles is gone" in entry["reason"]
        assert 'Fusion marks it with a warning: "Profile 2 missing' in entry["reason"]


def _side(kind, **shape):
    return NS(geometry=obj(kind, **{k: v if k == "radius" else NS(x=v[0], y=v[1], z=v[2]) for k, v in shape.items()}))


@pytest.mark.parametrize("extra,health,kept", [
    ([], 1, True),  # a warning about something else: every side stands on a named line
    ([_side("Cylinder", origin=(1, 1, 0), axis=(0, 0, 1), radius=.2)], 1, False),
    ([_side("Plane", origin=(.5, 0, 0), normal=(1, 0, 0))], 1, False),
    ([_side("Cylinder", origin=(1, 1, 0), axis=(1, 0, 0), radius=.2)], 1, True),  # not along the extrude
    ([_side("Cylinder", origin=(1, 1, 0), axis=(0, 0, 1), radius=.2)], 0, True),  # a healthy step isn't checked
])
def test_an_extrude_with_a_side_on_no_named_curve_lost_a_profile_in_any_language(extra, health, kept):
    design, sketch = box_design()
    step = design.timeline.item(1)
    step.healthState, step.errorOrWarningMessage = health, "Profil 2 fehlt<br/>Die Profilreferenz ging verloren"
    sides = []
    for line in sketch.sketchCurves.sketchLines:
        a, b = line.startSketchPoint.geometry, line.endSketchPoint.geometry
        sides.append(_side("Plane", origin=(a.x, a.y, a.z), normal=(b.y - a.y, a.x - b.x, 0)))
    step.entity.sideFaces = sides + extra
    entry = extract_design(fakes.fake_app(), design)["timeline"][1]
    assert entry["kind"] == ("extrude" if kept else "unsupported"), entry
    if not kept:
        assert "one of its profiles is gone" in entry["reason"] and "Profil 2 fehlt" in entry["reason"]


def test_revolve_two_sides_angle_extent_definition():
    design, sketch = box_design()
    design.timeline.item(1).entity = obj("RevolveFeature", operation=3,
        profile=fakes.profile_for(sketch), axis=sketch.sketchCurves.sketchLines[0],
        extentDefinition=obj("TwoSidesAngleExtentDefinition",
            angleOne=fakes.param(math.pi / 2), angleTwo=fakes.param(math.pi / 4)))
    entry = extract_design(fakes.fake_app(), design)["timeline"][1]
    assert entry["angle_deg"] == pytest.approx(90)
    assert entry["angle2_deg"] == pytest.approx(45)
    assert entry["symmetric"] is False


def test_sweep_extracts_named_sketch_path():
    from extract.common import Context, token
    from extract.features import extract_sweep, Unsupported
    sketch = fakes.box_sketch()
    ctx = Context()
    ctx.sketch_ids[token(sketch)] = "profile"
    profile = fakes.profile_for(sketch)
    for loop in profile.profileLoops:
        for pc in loop.profileCurves:
            ctx.entity_ids[token(pc.sketchEntity)] = "edge"
    curve = obj("SketchLine", parentSketch=sketch)
    ctx.entity_ids[token(curve)] = "path_line"
    ctx.sketch_entries["profile"] = dict(id="profile", plane=dict(origin=[0, 0, 0], x_dir=[1, 0, 0], y_dir=[0, 1, 0]),
                                          lines=[dict(id="path_line", start=[0, 0], end=[10, 0])])
    feature = obj("SweepFeature", profile=profile, path=[NS(entity=curve)],
                  orientation=1, operation=3)
    entry = extract_sweep(feature, "sweep", "Sweep", False, ctx)
    assert entry["path"] == [{"sketch": "profile", "curve": "path_line"}]
    assert entry["orientation"] == "perpendicular"
    feature.taperAngle = fakes.param(0.1)
    ctx.sketch_entries.clear()
    with pytest.raises(Unsupported, match="a curve of its path isn't among the exported sketches"):
        extract_sweep(feature, "sweep", "Sweep", False, ctx)
    feature.taperAngle = fakes.param(0)
    feature.guideSurfaces = [NS()]
    with pytest.raises(Unsupported, match="guide surface"):
        extract_sweep(feature, "sweep", "Sweep", False, ctx)


@pytest.mark.parametrize("enum_name", ["ThinExtrudeWallLocations", "ThinExtrudeWallLocation"])
@pytest.mark.parametrize("short_members", [True, False])
def test_centered_thin_extrude_preserves_wall(monkeypatch, enum_name, short_members):
    import sys
    import types
    fusion = types.ModuleType("adsk.fusion")
    members = {"Center": 17, "Side1": 18, "Side2": 19} if short_members else {
        "CenterThinExtrudeWallLocation": 17, "Side1ThinExtrudeWallLocation": 18,
        "Side2ThinExtrudeWallLocation": 19}
    setattr(fusion, enum_name, NS(**members))
    adsk = types.ModuleType("adsk")
    adsk.fusion = fusion
    monkeypatch.setitem(sys.modules, "adsk", adsk)
    monkeypatch.setitem(sys.modules, "adsk.fusion", fusion)
    design, _ = box_design()
    feature = design.timeline.item(1).entity
    feature.isThinExtrude = True
    feature.thinExtrudeWallThicknessOne = fakes.param(0.2)
    feature.thinExtrudeWallLocationOne = 17
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["thin"] == {"thickness_mm": 2.0, "side": "center"}
    validate(model)
    for location in (18, 19):
        feature.thinExtrudeWallLocationOne = location
        refused = extract_design(fakes.fake_app(), design)
        assert "side faces that it left can't be read" in refused["timeline"][1]["reason"]

    for location, reason in ((None, "Fusion does not give which side of the profile has the wall"),
                             (999, "Fusion gives an unknown choice for which side of the profile has the wall")):
        feature.thinExtrudeWallLocationOne = location
        refused = extract_design(fakes.fake_app(), design)
        assert reason in refused["timeline"][1]["reason"]
    feature.thinExtrudeWallLocationOne = 17
    feature.thinExtrudeWallThicknessOne = fakes.param(0)
    refused = extract_design(fakes.fake_app(), design)
    assert 'Fusion gives no wall thickness greater than zero' in refused["timeline"][1]["reason"]
    feature.thinExtrudeWallThicknessOne = fakes.param(0.2)
    feature.thinExtrudeWallLocationOne = 17
    feature.hasTwoExtents = True
    feature.extentOne = feature.extentDefinition
    feature.extentTwo = feature.extentDefinition
    feature.thinExtrudeWallThicknessTwo = fakes.param(0.2)
    feature.thinExtrudeWallLocationTwo = 17
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["thin"] == {"thickness_mm": 2.0, "side": "center"}
    for thickness, location in ((0.3, 17), (0.2, 18)):
        feature.thinExtrudeWallThicknessTwo = fakes.param(thickness)
        feature.thinExtrudeWallLocationTwo = location
        refused = extract_design(fakes.fake_app(), design)
        assert "different walls" in refused["timeline"][1]["reason"]


def test_split_result_geometry_and_names():
    from extract.features import split_result_bodies
    bodies = []
    for name, x in [("Right", 3), ("Left", 1)]:
        body = fakes.fake_body(name, 6, 10, (x, 1.5, .5))
        body.boundingBox = NS(minPoint=pt(x-1, 0, 0), maxPoint=pt(x+1, 3, 1))
        bodies.append(body)
    results = split_result_bodies(NS(bodies=bodies))
    assert [r["name"] for r in results] == ["Right", "Left"]
    assert results[0]["volume_mm3"] == 6000
    assert results[0]["center_of_mass_mm"] == [30, 15, 5]
    assert results[1]["bounds_mm"] == [[0, 0, 0], [20, 30, 10]]


def test_curved_to_entity_extent():
    design, _ = box_design()
    design.timeline.item(1).entity.extentDefinition = obj("ToEntityExtentDefinition",
        entity=NS(pointOnFace=pt(1, 2, 3)), isExtended=True)
    entry = extract_design(fakes.fake_app(), design)["timeline"][1]
    assert entry["extent"] == {"type": "to_entity", "point_mm": [10, 20, 30], "extend_to_face": True}


def test_changed_token_resolves_design_entity():
    from extract.common import Context
    entity = NS(entityToken="new")
    ctx = Context()
    ctx.design = NS(findEntityByToken=lambda key: [entity] if key == "old" else [])
    assert ctx.resolve({"old": "l1"}, entity) == "l1"


@pytest.mark.parametrize("name", ["Rigid", "Pin", "Slider"])
def test_assembly_constraint_refusal_names_relationship(name):
    design, _ = box_design([fakes.timeline_object(obj("AssemblyConstraintSet"), name)])
    model = extract_design(fakes.fake_app(), design)
    entry = model["timeline"][-1]
    assert entry["kind"] == "unsupported"
    assert f"AssemblyConstraintSet {name}" in entry["reason"]
    assert "the parts stay where they stand" in entry["reason"]
    validate(model)


@pytest.mark.parametrize("kind", ["SketchFittedSpline", "SketchControlPointSpline", "SketchEllipse"])
def test_profile_curve_refusal_names_untranslated_geometry(kind):
    design, sketch = box_design()
    profile = fakes.profile_for(sketch)
    profile.profileLoops[0].profileCurves[0].sketchEntity = obj(kind, name="Boundary")
    design.timeline.item(1).entity.profile = profile
    model = extract_design(fakes.fake_app(), design)
    entry = model["timeline"][-1]
    assert entry["kind"] == "unsupported"
    assert f"Boundary ({kind})" in entry["reason"]
    assert "no exact SolidCraft" in entry["reason"]
    validate(model)


@pytest.mark.parametrize('inside,outside,direction', [(0.1, 0, 'inside'), (0, 0.2, 'outside')])
def test_fusion_shell_matches_shared_model(inside, outside, direction):
    feature = obj('ShellFeature', insideThickness=fakes.param(inside),
                  outsideThickness=fakes.param(outside), shellType=0,
                  inputEntities=[obj('BRepFace', pointOnFace=pt(2, 1.5, 1))])
    design, _ = box_design([fakes.timeline_object(feature, 'Shell1')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'shell'
    assert entry['direction'] == direction
    assert entry['thickness_mm'] == (inside or outside) * 10
    assert entry['faces'] == [[20, 15, 10]]
    validate(model)


def _open_top(beside, picked=('top',)):
    """The row of a shell that opens faces of a block. The normal of the wall beside its top is `beside` at
    the edge that they share."""
    faces = {name: obj('BRepFace', token=name, pointOnFace=pt(*at), evaluator=NS(
        getNormalAtPoint=lambda point, normal=normal: (True, pt(*normal))))
        for name, at, normal in (('top', (2, 1.5, 1), (0, 0, 1)), ('side', (4, 1.5, .5), beside))}
    edge = obj('BRepEdge', faces=list(faces.values()), pointOnEdge=pt(4, 1.5, 1))
    for face in faces.values():
        face.edges = [edge]
    feature = obj('ShellFeature', insideThickness=fakes.param(.1), outsideThickness=fakes.param(0), shellType=0,
                  inputEntities=[faces[name] for name in picked])
    design, _ = box_design([fakes.timeline_object(feature, 'Shell1')])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model['timeline'][-1]


def test_a_shell_that_opens_a_face_running_smoothly_into_its_neighbor_is_refused():
    # Measured on a flat top that goes over into a round: Fusion leaves 14 faces and 9,605.717 mm3, and
    # SolidCraft 11 faces and 9,929.521 mm3.
    entry = _open_top((0, 0, 1))
    assert entry['kind'] == 'unsupported'
    assert 'an opened face runs smoothly into a face that stays' in entry['reason']


def test_a_shell_with_a_sharp_edge_or_with_both_faces_opened_is_kept():
    assert _open_top((1, 0, 0))['kind'] == 'shell'
    # Nothing is left of the smooth edge when both of its faces are opened.
    assert _open_top((0, 0, 1), ('top', 'side'))['kind'] == 'shell'


def _emboss(depth=.1, centroid=(2, 1.5), volume=13.2, **change):
    # The 12 cm3 box from z = 0 to 1 cm, with the whole 4 x 3 cm profile raised from its top.
    def flat(z, **more):
        face = obj('BRepFace', geometry=obj('Plane'), pointOnFace=pt(2, 1.5, z),
                   evaluator=NS(getNormalAtPoint=lambda point: (True, pt(0, 0, 1))), **more)
        face.body = NS(name='Body1', volume=12.0)
        return face

    sketch = fakes.box_sketch('emboss')
    profile = fakes.profile_for(sketch)
    profile.areaProperties = lambda: NS(area=12.0, centroid=pt(2, 1.5))
    feature = obj('EmbossFeature', profiles=[profile], inputFaces=[flat(1)], depth=fakes.param(depth),
                  horizontalDistance=fakes.param(0), verticalDistance=fakes.param(0),
                  rotationAngle=fakes.param(0), bodies=[NS(name='Body1', volume=volume)],
                  faces=[flat(1 + depth, area=12.0, centroid=pt(*centroid, 1 + depth))])
    for key, value in change.items():
        setattr(feature, key, value)
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'), fakes.timeline_object(feature, 'Emboss1')])
    model = extract_design(fakes.fake_app(), design)
    return model, model['timeline'][-1]


@pytest.mark.parametrize('depth, volume, mode', [(.1, 13.2, 'emboss'), (-.1, 10.8, 'deboss')])
def test_emboss_on_one_flat_face(depth, volume, mode):
    model, entry = _emboss(depth, volume=volume)
    assert entry['kind'] == 'emboss', entry.get('reason')
    assert entry['parameters']['mode'] == mode and entry['parameters']['depth'] == 1
    assert '_emboss' not in entry
    validate(model)


@pytest.mark.parametrize('change, reason', [
    ({'centroid': (2.5, 1.5)}, 'straight over'),
    ({'volume': 14.0}, 'volume'),
    ({'faces': []}, 'area of its profiles'),
    ({'inputFaces': [NS(), NS()]}, 'curved face (of unknown type)'),
    ({'rotationAngle': fakes.param(.5)}, "couldn't give the curves of its outline"),
])
def test_emboss_that_is_not_proven_is_refused(change, reason):
    _, entry = _emboss(**change)
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']


def _outlined(corners, plane='XY'):
    """A sketch of one closed outline, and its profile with the pieces of curves that Fusion states."""
    ends = list(zip(corners, corners[1:] + corners[:1]))
    lines = [fakes.sketch_line(a, b, f'laid{n}') for n, (a, b) in enumerate(ends)]
    sketch = fakes.fake_sketch('laid', lines=lines, plane=plane)
    pieces = [NS(sketchEntity=line, geometry=fakes.straight(a, b)) for line, (a, b) in zip(lines, ends)]
    return sketch, obj('Profile', parentSketch=sketch, profileLoops=[NS(isOuter=True, profileCurves=pieces)])


def _placed_emboss(corners, place, area, center, volume, face, plane='XY', out=None, geometry=None, depth=.1, **change):
    """An emboss whose raised face has its corners and edges where `place` puts the outline's (cm)."""
    sketch, profile = _outlined(corners, plane)
    middles = [tuple((p + q) / 2 for p, q in zip(a, b)) for a, b in zip(corners, corners[1:] + corners[:1])]
    face.body = NS(name='Body1', volume=12.0)
    first = pt(*place(*corners[0]))
    made = obj('BRepFace', geometry=geometry or obj('Plane'), pointOnFace=first, area=area, centroid=pt(*center),
               evaluator=NS(getNormalAtPoint=lambda point: (True, out(point) if out else pt(0, 0, 1))),
               vertices=[NS(geometry=pt(*place(*c))) for c in corners],
               edges=[NS(pointOnEdge=pt(*place(*m))) for m in middles])
    values = dict(horizontalDistance=fakes.param(0), verticalDistance=fakes.param(0), rotationAngle=fakes.param(0))
    feature = obj('EmbossFeature', profiles=[profile], inputFaces=[face], depth=fakes.param(depth), faces=[made],
                  bodies=[NS(name='Body1', volume=volume)], **{**values, **change})
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'), fakes.timeline_object(feature, 'Emboss1')])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model, model['timeline'][-1]


SQUARE = [(0, 0), (1, 0), (1, 1), (0, 1)]


def _wrapped(shift=0.0, place=None, **change):
    # A wall of radius 2 cm around z. The sketch lies in the plane y = 0, through the axis, and sees
    # the wall from +y, so a point (u, v) of it lands at the angle u / 2 from y towards x, at z = -v.
    def away(point):
        return pt(point.x / math.hypot(point.x, point.y), point.y / math.hypot(point.x, point.y), 0)

    def cylinder(radius):
        return obj('Cylinder', origin=pt(0, 0, 0), axis=pt(0, 0, 1), radius=radius)

    wall = obj('BRepFace', geometry=cylinder(2), pointOnFace=pt(0, 2, 0),
               evaluator=NS(getNormalAtPoint=lambda point: (True, away(point))))
    low, high = shift / 2, (1 + shift) / 2
    center = (4.2 * (math.cos(low) - math.cos(high)), 4.2 * (math.sin(high) - math.sin(low)), -.5)
    return _placed_emboss(SQUARE, place or (lambda u, v: (2.1 * math.sin((u + shift) / 2), 2.1 * math.cos((u + shift) / 2), -v)),
                          1.05, center, 12.1025, wall, 'XZ', away, cylinder(2.1), **change)


@pytest.mark.parametrize('shift, change', [(0.0, {}), (.5, {'horizontalDistance': fakes.param(.5)})])
def test_emboss_on_a_cylinder_gets_a_sketch_that_touches_the_wall(shift, change):
    model, entry = _wrapped(shift, **change)
    assert entry['kind'] == 'emboss', entry.get('reason')
    copy, source = model['timeline'][-2], model['timeline'][-3]
    assert entry['parameters']['sketch'] == copy['id'] and copy['lines'] == source['lines']
    assert entry['parameters']['face'] == [0, 20, 0] and entry['parameters']['depth'] == 1
    turn = (shift + .5) / 2
    plane = copy['plane']
    assert plane['x_dir'] == pytest.approx([math.cos(turn), -math.sin(turn), 0], abs=1e-9)
    assert plane['y_dir'] == pytest.approx([0, 0, -1], abs=1e-9)
    # The middle of the profile is on the wall, where its plane touches it.
    assert [o + 5 * x for o, x in zip(plane['origin'], plane['x_dir'])] == pytest.approx(
        [20 * math.sin(turn), 20 * math.cos(turn), 0], abs=1e-6)


def test_emboss_that_is_projected_onto_the_cylinder_is_refused():
    def straight_down(u, v):
        return u, math.sqrt(2.1 ** 2 - u ** 2), -v
    _, entry = _wrapped(place=straight_down)
    assert entry['kind'] == 'unsupported'
    assert 'leaves the outline of its profiles' in entry['reason']


@pytest.mark.parametrize('sign', [1, -1])
def test_emboss_that_is_moved_and_turned_gets_a_moved_sketch(sign):
    # The L (area 4 cm2) is turned by a quarter about its own origin, then moved by (3, 1) cm.
    ell = [(0, 0), (2, 0), (2, 1), (1, 1), (1, 3), (0, 3)]
    top = obj('BRepFace', geometry=obj('Plane'), pointOnFace=pt(2, 1.5, 1),
              evaluator=NS(getNormalAtPoint=lambda point: (True, pt(0, 0, 1))))
    def place(u, v):
        return 3 - sign * v, 1 + sign * u, 1.1
    model, entry = _placed_emboss(ell, place, 4.0, place(.75, 1.25), 12.4, top, horizontalDistance=fakes.param(3),
                                  verticalDistance=fakes.param(1), rotationAngle=fakes.param(math.pi / 2))
    assert entry['kind'] == 'emboss', entry.get('reason')
    plane = model['timeline'][-2]['plane']
    assert plane['origin'] == pytest.approx([30, 10, 0], abs=1e-6)
    assert plane['x_dir'] == pytest.approx([0, sign, 0], abs=1e-9)
    assert plane['y_dir'] == pytest.approx([-sign, 0, 0], abs=1e-9)


def _two_tops(monkeypatch, spans=((0, 1.5), (2, 4)), volume=12.2):
    # Two squares, each over its own flat face in the plane z = 1 cm.
    adsk = types.ModuleType('adsk')
    adsk.core = NS(Point3D=NS(create=pt))
    monkeypatch.setitem(sys.modules, 'adsk', adsk)
    monkeypatch.setitem(sys.modules, 'adsk.core', adsk.core)

    def top(low, high):
        face = obj('BRepFace', geometry=obj('Plane'), pointOnFace=pt((low + high) / 2, 1.5, 1),
                   evaluator=NS(getNormalAtPoint=lambda point: (True, pt(0, 0, 1)),
                                getParameterAtPoint=lambda point: (True, point),
                                isParameterOnFace=lambda at: low < at.x < high))
        face.body = NS(name='Body1', volume=12.0)
        return face

    squares = [[(x, 0), (x + 1, 0), (x + 1, 1), (x, 1)] for x in (.25, 2.5)]
    drawn = [[(fakes.sketch_line(a, b, f'two{n}{i}'), a, b) for i, (a, b) in enumerate(zip(c, c[1:] + c[:1]))]
             for n, c in enumerate(squares)]
    sketch = fakes.fake_sketch('two', lines=[line for square in drawn for line, _a, _b in square])
    profiles, raised = [], []
    for corners, square in zip(squares, drawn):
        pieces = [NS(sketchEntity=line, geometry=fakes.straight(a, b)) for line, a, b in square]
        profiles.append(obj('Profile', parentSketch=sketch, profileLoops=[NS(isOuter=True, profileCurves=pieces)]))
        raised.append(_text_face(1.1, 1.0, (corners[0][0] + .5, .5), corners))
    feature = obj('EmbossFeature', profiles=profiles, inputFaces=[top(*span) for span in spans], depth=fakes.param(.1),
                  horizontalDistance=fakes.param(0), verticalDistance=fakes.param(0), rotationAngle=fakes.param(0),
                  bodies=[NS(name='Body1', volume=volume)], faces=raised)
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'), fakes.timeline_object(feature, 'Emboss1')])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model


def test_emboss_on_two_flat_faces_becomes_one_step_for_each(monkeypatch):
    steps = _two_tops(monkeypatch)['timeline'][-2:]
    assert [step['name'] for step in steps] == ['Emboss1_f1', 'Emboss1_f2']
    assert [step['parameters']['face'] for step in steps] == [[7.5, 15, 10], [30, 15, 10]]
    assert [len(step['parameters']['profiles']) for step in steps] == [1, 1]


@pytest.mark.parametrize('change, reason', [
    ({'spans': ((0, 4), (0, 4))}, 'is over 2 of its 2 faces'), ({'volume': 12.3}, 'volume')])
def test_emboss_on_two_flat_faces_that_is_not_proven_is_refused(monkeypatch, change, reason):
    entry = _two_tops(monkeypatch, **change)['timeline'][-1]
    assert entry['kind'] == 'unsupported' and reason in entry['reason']


def _wall_faces(low, high, drop=()):
    """The faces of a box between two corners (mm), without those named in `drop`, such as '-z'."""
    faces = {}
    for axis, sign in ((a, s) for a in range(3) for s in (-1, 1)):
        name = '-+'[sign > 0] + 'xyz'[axis]
        if name in drop:
            continue
        ends = [[low[i], high[i]] if i != axis else [high[i] if sign > 0 else low[i]] for i in range(3)]
        corners = [(x, y, z) for x in ends[0] for y in ends[1] for z in ends[2]]
        spans = [high[i] - low[i] for i in range(3) if i != axis]
        faces[name] = obj('BRepFace', geometry=obj('Plane'), area=spans[0] * spans[1] / 100, edges=[],
                          pointOnFace=pt(*(v / 10 for v in corners[0])), vertices=[NS(geometry=pt(*(v / 10 for v in c))) for c in corners],
                          evaluator=NS(getNormalAtPoint=lambda point, a=axis, s=sign: (True, pt(*(s if i == a else 0 for i in range(3))))))
    return faces


def _ribs(monkeypatch, lines, faces, grown, upright=False, kind='rib', extend=False):
    """A rib on one line of each sketch, over a floor below z = 0. `lines` holds (plane, start, end)."""
    from extract import walls
    core = NS(Point3D=NS(create=pt))
    adsk = types.ModuleType('adsk')
    adsk.core = core
    monkeypatch.setitem(sys.modules, 'adsk', adsk)
    monkeypatch.setitem(sys.modules, 'adsk.core', core)
    ctx, profile = Context(), []
    for n, (plane, start, end) in enumerate(lines):
        sketch, curve = obj('Sketch'), obj('SketchLine')
        curve.parentSketch = sketch
        ctx.sketch_ids[sketch.entityToken], ctx.entity_ids[curve.entityToken] = f't{n}', 'l1'
        ctx.sketch_entries[f't{n}'] = dict(id=f't{n}', name=f'Sketch{n + 1}', kind='sketch', plane=plane, lines=[
            dict(id='l1', start=start, end=end, construction=False)], constraints=['kept'], dimensions=[])
        profile.append(curve)
    floor = NS(name='Body1', volume=100.0, boundingBox=NS(minPoint=pt(-3, -3, -1), maxPoint=pt(3, 3, 1)),
               pointContainment=lambda spot: 0 if spot.z < 0 else 2)
    feature = obj(kind.title() + 'Feature', profile=profile, thickness=fakes.param(.2), isSymmetric=True,
                  isDirectionFlipped=False, isNormalDirection=upright, isExtendProfile=extend, faces=faces,
                  parentComponent=NS(bRepBodies=[floor]))
    entry = getattr(features, 'extract_' + kind)(feature, 't9', 'Rib1', False, ctx)
    floor.volume += grown
    return walls.settle(lambda: feature, entry, ctx), entry


def _standing(y):
    return dict(origin=[0, y, 0], x_dir=[1, 0, 0], y_dir=[0, 0, 1])


TOP = dict(origin=[0, 0, 10], x_dir=[1, 0, 0], y_dir=[0, 1, 0])


def _apart(ends=('-z',), high=10):
    return [face for y in (0, 20) for face in _wall_faces((0, y - 1, 0), (20, y + 1, high), ends).values()]


def test_ribs_from_two_sketches_become_one_step_for_each(monkeypatch):
    lines = [(_standing(0), [0, 10], [20, 10]), (_standing(20), [0, 10], [20, 10])]
    sketches, entry = _ribs(monkeypatch, lines, _apart(), .8)
    steps = [entry, *entry['_more_steps']]
    assert sketches == []
    assert [(s['name'], s['sketch'], s['curves']) for s in steps] == [('Rib1_s1', 't0', ['l1']), ('Rib1_s2', 't1', ['l1'])]
    assert all(s['symmetric'] is False and s['flip'] is False and 'depth_mm' not in s for s in steps)


def test_a_free_end_gives_the_depth_of_a_rib(monkeypatch):
    lines = [(_standing(0), [0, 10], [20, 10]), (_standing(20), [0, 10], [20, 10])]
    faces = [face for y in (0, 20) for face in _wall_faces((0, y - 1, 6), (20, y + 1, 10)).values()]
    _, entry = _ribs(monkeypatch, lines, faces, .32)
    assert entry['depth_mm'] == pytest.approx(4)


def test_a_thickness_to_one_side_moves_the_sketch(monkeypatch):
    lines = [(_standing(-1), [0, 10], [20, 10]), (_standing(19), [0, 10], [20, 10])]
    sketches, entry = _ribs(monkeypatch, lines, _apart(), .8)
    assert [row['plane']['origin'] for row in sketches] == [pytest.approx([0, 0, 0]), pytest.approx([0, 20, 0])]
    assert entry['sketch'] == sketches[0]['id']


def test_the_end_of_an_upright_web_that_stretches_makes_its_line_longer(monkeypatch):
    lines = [(TOP, [2, 0], [20, 0]), (TOP, [0, 20], [20, 20])]
    sketches, entry = _ribs(monkeypatch, lines, _apart(('-z', '-x')), .8, upright=True, kind='web', extend=True)
    [row] = sketches
    assert row['lines'][0]['start'] == pytest.approx([0, 0]) and row['lines'][0]['end'] == pytest.approx([20, 0])
    assert row['constraints'] == [] and entry['sketch'] == row['id']


def _crossing():
    """Two walls of 20 x 2 x 10 mm that cross in the middle: each side is in two pieces."""
    pieces = {(axis, half): _wall_faces(*(((-10, -1, 0), (-1, 1, 10)) if (axis, half) == (0, 0) else
                                          ((1, -1, 0), (10, 1, 10)) if (axis, half) == (0, 1) else
                                          ((-1, -10, 0), (1, -1, 10)) if half == 0 else ((-1, 1, 0), (1, 10, 10))),
                                        ('-z', '+x' if (axis, half) == (0, 0) else '-x' if (axis, half) == (0, 1) else
                                         '+y' if half == 0 else '-y')) for axis in (0, 1) for half in (0, 1)}
    for i in (0, 1):
        for j in (0, 1):
            one, two = pieces[0, i]['-+'[j] + 'y'], pieces[1, j]['-+'[i] + 'x']
            x, y = (-.1, .1)[i], (-.1, .1)[j]
            edge = NS(faces=[one, two], geometry=obj('Line3D'), startVertex=NS(geometry=pt(x, y, 0)),
                      endVertex=NS(geometry=pt(x, y, 1)))
            one.edges.append(edge)
            two.edges.append(edge)
    return [face for piece in pieces.values() for face in piece.values()]


def test_webs_that_cross_count_their_common_piece_once(monkeypatch):
    lines = [(TOP, [-10, 0], [10, 0]), (TOP, [0, -10], [0, 10])]
    _, entry = _ribs(monkeypatch, lines, _crossing(), .76, upright=True, kind='web')
    assert [s['sketch'] for s in (entry, *entry['_more_steps'])] == ['t0', 't1']
    with pytest.raises(features.Unsupported, match='the bodies grew by 800 mm3'):
        _ribs(monkeypatch, lines, _crossing(), .8, upright=True, kind='web')


@pytest.mark.parametrize('faces, grown, reason', [
    (_apart(), .9, 'the bodies grew by 900 mm3'),
    (_apart(('-z', '+y')), .8, "can't be told from its faces"),
    (_apart(('-z', '+z')), .8, 'which way it grows'),
])
def test_ribs_from_two_sketches_that_are_not_proven_are_refused(monkeypatch, faces, grown, reason):
    lines = [(_standing(0), [0, 10], [20, 10]), (_standing(20), [0, 10], [20, 10])]
    with pytest.raises(features.Unsupported, match='its profile is from 2 sketches') as refusal:
        _ribs(monkeypatch, lines, faces, grown)
    assert reason in str(refusal.value)


def test_a_rib_on_one_sketch_that_cannot_be_checked_stays_as_fusion_states_it(monkeypatch):
    sketches, entry = _ribs(monkeypatch, [(_standing(0), [0, 10], [20, 10])], [], .4)
    assert sketches == [] and entry['symmetric'] is True and '_walls' not in entry


def _fill(monkeypatch, volume=6.0, inside=0, center=(1, 1.5, .5), **change):
    # `inside` is what Fusion says about the middle of the cell's box; other points are outside.
    # Only the finished body is asked: asking a cell has ended Fusion.
    core = NS(Point3D=NS(create=pt))
    adsk = types.ModuleType('adsk')
    adsk.core = core
    monkeypatch.setitem(sys.modules, 'adsk', adsk)
    monkeypatch.setitem(sys.modules, 'adsk.core', core)

    def containment(point):
        return inside if (point.x, point.y, point.z) == (1, 1.5, .5) else 2
    # The left half of the 4 x 3 x 1 cm box, cut off by a plane at x = 2 cm.
    half = NS(minPoint=pt(0, 0, 0), maxPoint=pt(2, 3, 1))
    cell = NS(isSelected=True, cellBody=NS(volume=6.0, boundingBox=half,
                                           physicalProperties=NS(centerOfMass=pt(*center))))
    feature = obj('BoundaryFillFeature', operation=3, isRemoveTools=False,
                  tools=[obj('BRepBody', name='Body1'),
                         obj('ConstructionPlane', geometry=obj('Plane', origin=pt(2, 0, 0), normal=pt(1, 0, 0)))],
                  bRepCells=[cell, NS(isSelected=False)],
                  bodies=[NS(name='Body2', volume=volume, boundingBox=half, pointContainment=containment)])
    for key, value in change.items():
        setattr(feature, key, value)
    design, _ = box_design([fakes.timeline_object(feature, 'Fill1')])
    design.timeline.item(1).entity.bodies = [fakes.fake_body('Body1', 12.0, 38.0, (2.0, 1.5, 0.5))]
    model = extract_design(fakes.fake_app(), design)
    return model, model['timeline'][-1]


@pytest.mark.parametrize('center', [(1, 1.5, .5), (0, 0, 0)], ids=['center', 'center not inside'])
def test_boundary_fill_of_a_body_and_a_plane(monkeypatch, center):
    model, entry = _fill(monkeypatch, center=center)
    assert entry['kind'] == 'boundary_fill', entry.get('reason')
    assert entry['body_name'] == 'Body2'
    assert entry['parameters'] == {'tools': ['Body1'], 'planes': [{'base': 'YZ', 'offset_mm': 20}],
                                   'cells': [[10, 15, 5]], 'remove_tools': False}
    assert '_fill' not in entry
    validate(model)


def test_boundary_fill_of_two_cells_names_a_point_only_one_of_them_holds(monkeypatch):
    def cell(low, high, center):
        return NS(isSelected=True, cellBody=NS(volume=3.0, boundingBox=NS(minPoint=pt(*low), maxPoint=pt(*high)),
                                               physicalProperties=NS(centerOfMass=pt(*center))))

    def fill(second):
        whole = NS(minPoint=pt(0, 0, 0), maxPoint=pt(2, 3, 1))
        return _fill(monkeypatch, bRepCells=[cell((0, 0, 0), (1, 3, 1), (.5, 1.5, .5)), second],
                     bodies=[NS(name='Body2', volume=6.0, boundingBox=whole, pointContainment=lambda point: 0)])[1]

    entry = fill(cell((1, 0, 0), (2, 3, 1), (1.5, 1.5, .5)))
    assert entry['parameters']['cells'] == [[5, 15, 5], [15, 15, 5]]
    # The second cell reaches around the first one, whose points could be in either.
    entry = fill(cell((0, 0, 0), (2, 3, 1), (1.5, 1.5, .5)))
    assert entry['kind'] == 'unsupported' and 'no point is proven' in entry['reason']


@pytest.mark.parametrize('change, reason', [
    ({'volume': 5.0}, 'not its selected cells'),
    ({'inside': 2}, 'no point is proven inside a selected cell (in cm: center of mass [1.0, 1.5, 0.5] has containment 2'),
    ({'operation': 2}, 'new body, joins, or cuts'),
    ({'tools': [obj('BRepBody', name='Elsewhere')]}, 'no exported step names'),
    ({'tools': [obj('BRepBody', name='Body1', isSolid=False)]}, 'surface body'),
])
def test_boundary_fill_that_is_not_proven_is_refused(monkeypatch, change, reason):
    _, entry = _fill(monkeypatch, **change)
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']


def _solid(name, *boxes, lumps=1):
    # A body made of boxes, each two corners in cm, that touch but don't overlap.
    def containment(point):
        at = point.x, point.y, point.z
        return 0 if any(all(a < v < b for a, v, b in zip(low, at, high)) for low, high in boxes) else 2
    return obj('BRepBody', name=name, isSolid=True, lumps=NS(count=lumps), pointContainment=containment,
               volume=sum(math.prod(b - a for a, b in zip(low, high)) for low, high in boxes),
               boundingBox=NS(minPoint=pt(*(min(low[i] for low, _ in boxes) for i in range(3))),
                              maxPoint=pt(*(max(high[i] for _, high in boxes) for i in range(3)))))


def _changing_fill(monkeypatch, operation, cell, before, after, tools=('Body1',), remove=False, slope=(1, 0, 0)):
    adsk = types.ModuleType('adsk')
    adsk.core = NS(Point3D=NS(create=pt))
    monkeypatch.setitem(sys.modules, 'adsk', adsk)
    monkeypatch.setitem(sys.modules, 'adsk.core', adsk.core)

    class Owner:
        name = 'Part'

        @property
        def bRepBodies(self):
            return after if design.timeline.markerPosition > 2 else before
    body = _solid('', cell)
    body.physicalProperties = NS(centerOfMass=pt(*((a + b) / 2 for a, b in zip(*cell))))
    plane = obj('ConstructionPlane', geometry=obj('Plane', origin=pt(1, 0, 0), normal=pt(*slope)))
    feature = obj('BoundaryFillFeature', operation=operation, isRemoveTools=remove, parentComponent=Owner(),
                  tools=[*(obj('BRepBody', name=name, isSolid=True) for name in tools), plane],
                  bRepCells=[NS(isSelected=True, cellBody=body)], bodies=after[:1])
    design, _ = box_design([fakes.timeline_object(feature, 'Fill1')])
    design.timeline.item(1).entity.bodies = [fakes.fake_body('Body1', 12.0, 38.0, (2.0, 1.5, 0.5))]
    model = extract_design(fakes.fake_app(), design)
    return model, model['timeline'][-1]


_BLOCK = (0, 0, 0), (4, 3, 1)
_ON_TOP = (0, 0, 1), (1, 1, 2)


def test_boundary_fill_that_joins_a_body(monkeypatch):
    model, entry = _changing_fill(monkeypatch, 0, _ON_TOP, [_solid('Body1', _BLOCK)],
                                  [_solid('Body1', _BLOCK, _ON_TOP)], slope=(.6, 0, .8))
    assert entry['kind'] == 'boundary_fill', entry.get('reason')
    assert entry['parameters'] == {
        'tools': ['Body1'], 'planes': [{'origin': [10, 0, 0], 'normal': [.6, 0, .8]}], 'cells': [[5, 5, 15]],
        'remove_tools': False, 'operation': 'join', 'participants': ['Body1']}
    assert 'body_name' not in entry and '_fill' not in entry
    validate(model)


def test_boundary_fill_that_cuts_its_tool(monkeypatch):
    model, entry = _changing_fill(monkeypatch, 1, ((0, 0, 0), (1, 3, 1)), [_solid('Body1', _BLOCK)],
                                  [_solid('Body1', ((1, 0, 0), (4, 3, 1)))])
    assert entry['kind'] == 'boundary_fill', entry.get('reason')
    assert (entry['parameters']['operation'], entry['parameters']['participants']) == ('cut', ['Body1'])
    assert entry['parameters']['cells'] == [[5, 15, 5]]
    validate(model)


def test_boundary_fill_that_joins_nothing_makes_a_body(monkeypatch):
    _, entry = _changing_fill(monkeypatch, 0, _ON_TOP, [_solid('Body1', _BLOCK)],
                              [_solid('Body1', _BLOCK), _solid('Body2', _ON_TOP)])
    assert entry['kind'] == 'boundary_fill', entry.get('reason')
    assert entry['body_name'] == 'Body2' and 'operation' not in entry['parameters']


@pytest.mark.parametrize('operation, cell, after, reason', [
    (0, _ON_TOP, [_solid('Body1', _BLOCK, ((0, 0, 1), (1, 2, 2)))], 'is not that body with its selected cells'),
    (0, _ON_TOP, [_solid('Body1', _BLOCK, _ON_TOP, lumps=2)], "isn't one connected piece"),
    (0, _ON_TOP, [_solid('Body1', _BLOCK)], '0 bodies changed'),
    (1, ((0, 0, 0), (1, 3, 1)), [_solid('Body1', ((2, 0, 0), (4, 3, 1)))], 'without its selected cells'),
    (1, ((0, 0, 0), (1, 3, 1)), [], 'no body that is left changed'),
])
def test_boundary_fill_that_changes_a_body_in_another_way_is_refused(monkeypatch, operation, cell, after, reason):
    _, entry = _changing_fill(monkeypatch, operation, cell, [_solid('Body1', _BLOCK)], after)
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']


def test_boundary_fill_names_the_body_that_a_join_takes_in():
    fill = {'kind': 'boundary_fill', 'suppressed': False, 'parameters': {
        'tools': ['A'], 'planes': [], 'cells': [[0, 0, 0]], 'remove_tools': False, 'operation': 'join',
        'participants': ['A', 'B']}}
    made = [{'kind': 'extrude', 'body_name': name} for name in ('A', 'B', 'C')]
    assert features.named_bodies([*made, fill]) == {'A', 'C'}


def _two_sided_shell(inside, outside, after):
    # The 40 x 30 x 10 mm box, opened on its top.
    body = NS(name='Body1', boundingBox=NS(minPoint=pt(0, 0, 0), maxPoint=pt(4, 3, 1)))
    top = obj('BRepFace', pointOnFace=pt(2, 1.5, 1), geometry=obj('Plane'),
              evaluator=NS(getNormalAtPoint=lambda point: (True, pt(0, 0, 1))))
    top.body = body
    made = NS(name='Body1', boundingBox=NS(minPoint=pt(*after[0]), maxPoint=pt(*after[1])))
    feature = obj('ShellFeature', insideThickness=fakes.param(inside), outsideThickness=fakes.param(outside),
                  shellType=0, inputEntities=[top], bodies=[made])
    design, _ = box_design([fakes.timeline_object(feature, 'Shell1')])
    model = extract_design(fakes.fake_app(), design)
    return model, model['timeline'][-1]


def test_shell_to_both_sides_with_equal_thicknesses():
    model, entry = _two_sided_shell(.1, .1, ((-.1, -.1, -.1), (4.1, 3.1, 1)))
    assert entry['kind'] == 'shell', entry.get('reason')
    assert entry['direction'] == 'both' and entry['thickness_mm'] == 2
    assert '_shell' not in entry
    validate(model)


@pytest.mark.parametrize('inside, outside, after, reason', [
    (.2, .1, ((-.1, -.1, -.1), (4.1, 3.1, 1)), '2 mm inside and 1 mm outside'),
    (.1, .1, ((0, 0, 0), (4, 3, 1)), "doesn't reach"),
])
def test_shell_to_both_sides_that_is_not_proven_is_refused(inside, outside, after, reason):
    _, entry = _two_sided_shell(inside, outside, after)
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']


def test_fusion_equal_chamfer_matches_shared_model():
    feature = obj('ChamferFeature', edgeSets=[obj('EqualDistanceChamferEdgeSet',
        distance=fakes.param(0.1), edges=[obj('BRepEdge', pointOnEdge=pt(2, 0, 1))])])
    design, _ = box_design([fakes.timeline_object(feature, 'Chamfer')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'chamfer'
    assert entry['distance_mm'] == 1
    assert entry['edges'] == [[20, 0, 10]]
    validate(model)


@pytest.mark.parametrize('feature', [
    obj('ShellFeature', insideThickness=fakes.param(0.1), outsideThickness=fakes.param(0.1)),
    obj('ChamferFeature', edgeSets=[obj('TwoDistancesChamferEdgeSet')]),
    obj('Joint', jointMotion=obj('RevoluteJointMotion')),
    obj('AsBuiltJoint', jointMotion=obj('RigidJointMotion')),
])
def test_new_readers_refuse_unrepresentable_options(feature):
    design, _ = box_design([fakes.timeline_object(feature, 'NamedEdit')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    if feature.objectType.split('::')[-1] in ('Joint', 'AsBuiltJoint'):
        assert entry['kind'] == 'extrude'
        assert any('NamedEdit' in note and 'skipped' in note for note in model['warnings'])
    else:
        assert entry['kind'] == 'unsupported'
        assert entry['reason']


def test_timeline_uses_only_count_and_item():
    design, _ = box_design()
    assert not hasattr(design.timeline, 'timelineObjects')
    marker = design.timeline.markerPosition
    assert len(extract_design(fakes.fake_app(), design)['timeline']) == 2
    assert design.timeline.markerPosition == marker


@pytest.mark.parametrize('selection', ['BRepBody', 'ExtrudeFeature'])
@pytest.mark.parametrize('mode', [0, 1])
def test_fusion_rectangular_pattern(selection, mode):
    axis = obj('ConstructionAxis', geometry=NS(direction=pt(1, 0, 0), origin=pt(0, 0, 0)))
    feature = obj('RectangularPatternFeature', inputEntities=[obj(selection, name='Seed')],
                  patternDistanceType=mode, quantityOne=fakes.param(3), quantityTwo=fakes.param(1),
                  directionOneEntity=axis, distanceOne=fakes.param(2 if mode == 0 else 1))
    design, _ = box_design([fakes.timeline_object(feature, 'Copies')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'rectangular_pattern'
    params = entry['parameters']
    assert params['bodies' if selection == 'BRepBody' else 'features'] == ['Seed']
    assert params['dir1'] == [1, 0, 0]
    assert params['count1'] == 3
    assert params['spacing1' if mode == 1 else 'extent1'] == (10 if mode == 1 else 20)
    assert params['distance1'] == ('count_spacing' if mode == 1 else 'count_extent')
    if selection == 'ExtrudeFeature':
        filename = 'rectangular_pattern.json' if mode == 0 else 'rectangular_pattern_spacing.json'
        with open(os.path.join(os.path.dirname(__file__), '..', 'models', filename)) as f:
            assert params == json.load(f)['timeline'][-1]['parameters']
    validate(model)


@pytest.mark.parametrize('selection, key', [('BRepBody', 'bodies'), ('ExtrudeFeature', 'features')])
def test_rectangular_pattern_multiple_seeds(selection, key):
    seeds = [obj(selection, name='SeedA'), obj(selection, name='SeedB')]
    feature = obj('RectangularPatternFeature', inputEntities=NS(count=2, item=lambda i: seeds[i]),
                  patternDistanceType=0, quantityOne=fakes.param(3),
                  distanceOne=fakes.param(1), directionOneEntity=obj(
                      'ConstructionAxis', geometry=NS(direction=pt(1, 0, 0))))
    design, _ = box_design([fakes.timeline_object(feature, 'Copies')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'rectangular_pattern'
    assert entry['parameters'][key] == ['SeedA', 'SeedB']
    assert entry['parameters']['join'] == (key == 'features')
    validate(model)


def test_fusion_circular_pattern_matches_shared_golden_input():
    axis = obj('ConstructionAxis', geometry=NS(direction=pt(0, 0, 1), origin=pt(0, 0, 0)))
    feature = obj('CircularPatternFeature', inputEntities=[obj('BRepBody', name='Seed')],
                  axis=axis, quantity=fakes.param(4), totalAngle=fakes.param(-2 * math.pi))
    design, _ = box_design([fakes.timeline_object(feature, 'Copies')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'circular_pattern'
    with open(os.path.join(os.path.dirname(__file__), '..', 'models', 'circular_pattern.json')) as f:
        assert entry['parameters'] == json.load(f)['timeline'][-1]['parameters']
    validate(model)


@pytest.mark.parametrize('kind, option', [
    ('CoilFeature', 'no taper angle, diameter, pitch, section, or position'),
    ('LoftFeature', 'sections'),
    ('PressPullFeature', 'Fusion does not give the resulting offset, extrude, or fillet settings'),
    ('DraftFeature', 'draftType'), ('ThickenFeature', 'thickness'),
    ('RibFeature', 'profile extension'), ('WebFeature', 'profile extension'),
    ('EmbossFeature', 'profiles'), ('RuleFilletFeature', "doesn't list the edges"), ('FlangeFeature', 'flange definition'),
])
def test_feature_options_refuse_by_name(kind, option):
    design, _ = box_design([fakes.timeline_object(obj(kind), 'NamedEdit')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert kind in entry['reason'] and 'NamedEdit' in entry['reason'] and option in entry['reason']


@pytest.mark.parametrize('mode', [False, True])
def test_thread_cosmetic_and_modeled_are_distinguished(mode):
    feature = obj('ThreadFeature', isModeled=mode)
    design, _ = box_design([fakes.timeline_object(feature, 'Thread1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert 'threadInfo' in entry['reason']


@pytest.mark.parametrize('change, reason', [
    ({'isSymmetricInDirectionOne': True}, 'symmetric'),
    ({'suppressedElements': [1]}, 'suppressed elements'),
    ({'quantityOne': fakes.param(2.5)}, 'integer'),
    ({'inputEntities': [obj('BRepFace', name='Face')]}, 'face'),
    ({'inputEntities': [obj('BRepFace')]}, 'made all the selected faces'),
    ({'inputEntities': [obj('Occurrence', name='Instance')]}, 'pattern occurrence selections'),
    ({'inputEntities': [obj('BRepFace'), obj('Occurrence')]}, 'pattern face and occurrence selections'),
    ({'inputEntities': [obj('BRepBody', name='Solid'), obj('ExtrudeFeature', name='Seed')]},
     'pattern mixed body and feature selections'),
    ({'inputEntities': [obj('Sketch', name='Sketch')]}, 'unsupported selection types: Sketch'),
    ({'inputEntities': None}, "Fusion doesn't give what it repeats"),
    ({'inputEntities': []}, 'what it repeats has no name'),
    ({'directionOneEntity': obj('SketchArc')}, 'straight line'),
])
def test_rectangular_pattern_unsupported_options(change, reason):
    values = dict(inputEntities=[obj('BRepBody', name='Seed')], patternDistanceType=0,
                  quantityOne=fakes.param(3), distanceOne=fakes.param(2),
                  directionOneEntity=obj('ConstructionAxis', geometry=NS(direction=pt(1, 0, 0))))
    values.update(change)
    design, _ = box_design([fakes.timeline_object(obj('RectangularPatternFeature', **values), 'Copies')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']


def path_pattern_feature(**changes):
    values = dict(inputEntities=[obj('ExtrudeFeature', name='Seed')],
                  isOrientationAlongPath=False, startPoint=fakes.param(0), quantity=fakes.param(3),
                  patternElements=fakes.pattern_elements([fakes.shift(i) for i in range(3)]),
                  distance=fakes.param(1), patternDistanceType=1,
                  path=[NS(entity=obj('SketchLine', worldGeometry=obj(
                      'Line3D', startPoint=pt(0, 0, 0), endPoint=pt(10, 0, 0))),
                           isOpposedToEntity=False)])
    values.update(changes)
    return obj('PathPatternFeature', **values)


def test_straight_path_pattern_matches_golden_model():
    design, _ = box_design([fakes.timeline_object(path_pattern_feature(), 'Copies')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    with open(os.path.join(os.path.dirname(__file__), '..', 'models', 'path_pattern_line.json')) as f:
        assert entry['parameters'] == json.load(f)['timeline'][-1]['parameters']
    assert entry['kind'] == 'rectangular_pattern'
    validate(model)


@pytest.mark.parametrize('changes, option', [
    # Instances that turn with the path, or sit anywhere else, are not a rectangular pattern.
    ({'patternElements': fakes.pattern_elements([fakes.shift(0), fakes.shift(1), fakes.shift(2.5)])},
     "aren't where"),
    ({'patternElements': []}, "doesn't give the positions"),
    ({'isSymmetric': True}, 'symmetric'),
    ({'path': []}, 'path placement'),
    ({'path': [NS(entity=obj('SketchArc', geometry=obj('Arc3D')))]}, 'curved'),
    ({'distance': fakes.param(float('nan'))}, 'distance'),
    ({'distance': fakes.param(20)}, 'finite path'),
    ({'patternDistanceType': 99}, 'Fusion gives an unknown choice between spacing and total length'),
    ({'quantity': fakes.param(1.5)}, 'quantity'),
])
def test_path_pattern_refuses_options(changes, option):
    design, _ = box_design([fakes.timeline_object(path_pattern_feature(**changes), 'Copies')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert option in entry['reason']


def test_path_pattern_runs_where_its_instances_are():
    # The other way from the line's own direction, as a flipped pattern or a later start point gives.
    feature = path_pattern_feature(isOrientationAlongPath=True, startPoint=fakes.param(0.5),
                                   patternElements=fakes.pattern_elements([fakes.shift(-i) for i in range(3)]))
    design, _ = box_design([fakes.timeline_object(feature, 'Copies')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['parameters']['dir1'] == [-1, 0, 0]
    assert entry['parameters']['spacing1'] == 10


@pytest.mark.parametrize('distance, mode, opposed, expected', [
    (2, 0, False, [1, 0, 0]),
    (-1, 1, False, [-1, 0, 0]),
    (1, 1, True, [-1, 0, 0]),
])
def test_path_pattern_distance_and_direction(distance, mode, opposed, expected):
    feature = path_pattern_feature(distance=fakes.param(distance), patternDistanceType=mode)
    feature.path[0].isOpposedToEntity = opposed
    feature.patternElements = fakes.pattern_elements([fakes.shift(i * expected[0]) for i in range(3)])
    design, _ = box_design([fakes.timeline_object(feature, 'Copies')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'rectangular_pattern'
    params = entry['parameters']
    assert params['dir1'] == expected
    assert params['spacing1' if mode else 'extent1'] == abs(distance) * 10
    assert params['distance1'] == ('count_spacing' if mode else 'count_extent')


@pytest.mark.parametrize('operation', [0, 1, 2])
@pytest.mark.parametrize('keep', [False, True])
def test_combine_reader(operation, keep):
    feature = obj('CombineFeature', targetBody=obj('BRepBody', name='Target'),
        toolBodies=[obj('BRepBody', name='Tool')], operation=operation, isKeepToolBodies=keep)
    design, _ = box_design([fakes.timeline_object(feature, 'Combine')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'combine'
    assert entry['target'] == 'Target' and entry['tools'] == ['Tool']
    assert entry['operation'] == ['join','cut','intersect'][operation]
    assert entry['keep_tools'] == keep
    validate(model)


@pytest.mark.parametrize('distance', [-0.1, 0, 0.1])
def test_offset_faces_reader(distance):
    feature = obj('OffsetFacesFeature', distance=fakes.param(distance),
        faces=[obj('BRepFace', pointOnFace=pt(2,1.5,1))])
    design, _ = box_design([fakes.timeline_object(feature, 'Offset')])
    model = extract_design(fakes.fake_app(), design)
    assert model['timeline'][-1]['distance_mm'] == distance * 10
    assert model['timeline'][-1]['faces'] == [[20,15,10]]
    validate(model)


def _pressed_fillet(monkeypatch, on_after):
    """Offset Faces that picks a fillet face with a tangent face on each side and a sharp one.
    `on_after` lists the points on the body after the step."""
    import sys
    import types
    core, fusion = types.ModuleType('adsk.core'), types.ModuleType('adsk.fusion')
    core.Point3D = NS(create=lambda x, y, z: (round(x, 6), round(y, 6), round(z, 6)))
    fusion.PointContainment = NS(PointOnPointContainment=1)
    adsk = types.ModuleType('adsk')
    adsk.core, adsk.fusion = core, fusion
    for name, module in (('adsk', adsk), ('adsk.core', core), ('adsk.fusion', fusion)):
        monkeypatch.setitem(sys.modules, name, module)

    def face(point, normal):
        return obj('BRepFace', pointOnFace=pt(*point), body=NS(name='Body1'), edges=[],
                   evaluator=NS(getNormalAtPoint=lambda at: (True, pt(*normal(at)))))

    lower, upper = pt(0, 0, .7), pt(0, .3, 1)
    fillet = face((0, .1, .9), lambda at: (0, -1, 0) if at is lower else (0, 0, 1) if at is upper else (0, -.6, .8))
    front = face((0, 0, .5), lambda at: (0, -1, 0))
    top = face((0, 1, 1), lambda at: (0, 0, 1))
    end = face((4, 1, .5), lambda at: (1, 0, 0))
    for other, at in ((front, lower), (top, upper), (end, pt(4, .1, .9))):
        edge = NS(pointOnEdge=at, faces=[fillet, other])
        fillet.edges.append(edge)
        other.edges.append(edge)
    feature = obj('OffsetFacesFeature', distance=fakes.param(.1), inputFaces=[fillet])
    body = NS(name='Body1', pointContainment=lambda at: 1 if at in on_after else 0)
    feature.parentComponent = NS(bRepBodies=[body])
    design, _ = box_design([fakes.timeline_object(feature, 'Offset')])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model['timeline'][-1]


_PUSHED_FILLET, _PUSHED_FRONT, _PUSHED_TOP = (0, .04, .98), (0, -.1, .5), (0, 1, 1.1)


@pytest.mark.parametrize('on_after,faces', [
    ([_PUSHED_FILLET, _PUSHED_FRONT, _PUSHED_TOP], [[0, 1, 9], [0, 10, 10], [0, 0, 5]]),
    ([_PUSHED_FILLET, (0, 0, .5), (0, 1, 1)], [[0, 1, 9]]),
])
def test_offset_faces_takes_the_tangent_faces_that_moved(monkeypatch, on_after, faces):
    entry = _pressed_fillet(monkeypatch, on_after)
    assert entry['kind'] == 'offset_faces'
    assert entry['distance_mm'] == 1
    assert sorted(entry['faces']) == sorted(faces)
    assert '_tangent' not in entry


@pytest.mark.parametrize('on_after', [[_PUSHED_FILLET, _PUSHED_FRONT], [_PUSHED_FRONT, _PUSHED_TOP]])
def test_offset_faces_with_unproven_tangent_faces_is_refused(monkeypatch, on_after):
    entry = _pressed_fillet(monkeypatch, on_after)
    assert entry['kind'] == 'unsupported'
    assert 'which faces tangent to the selected ones it moved' in entry['reason']


def _pushed_edge(monkeypatch, on_after):
    """Offset Faces by 80 mm on the flat edge of a plate whose corner is rounded."""
    import sys
    import types
    core, fusion = types.ModuleType('adsk.core'), types.ModuleType('adsk.fusion')
    core.Point3D = NS(create=lambda x, y, z: (round(x, 6), round(y, 6), round(z, 6)))
    fusion.PointContainment = NS(PointOnPointContainment=1)
    adsk = types.ModuleType('adsk')
    adsk.core, adsk.fusion = core, fusion
    for name, module in (('adsk', adsk), ('adsk.core', core), ('adsk.fusion', fusion)):
        monkeypatch.setitem(sys.modules, name, module)

    def face(point, normal, surface):
        return obj('BRepFace', pointOnFace=pt(*point), body=NS(name='Body1'), edges=[], geometry=obj(surface),
                   evaluator=NS(getNormalAtPoint=lambda at: (True, pt(*normal(at)))))

    first, second = pt(4.5, 3, 0), pt(5, 2.5, 0)
    flat = face((2, 3, 0), lambda at: (0, 1, 0), 'Plane')
    corner = face((4.8, 2.9, 0), lambda at: (0, 1, 0) if at is first else (1, 0, 0) if at is second else (.6, .8, 0),
                  'Cylinder')
    side = face((5, 1, 0), lambda at: (1, 0, 0), 'Plane')
    for one, other, at in ((flat, corner, first), (corner, side, second)):
        edge = NS(pointOnEdge=at, faces=[one, other])
        one.edges.append(edge)
        other.edges.append(edge)
    feature = obj('OffsetFacesFeature', distance=fakes.param(8), inputFaces=[flat])
    feature.parentComponent = NS(bRepBodies=[NS(name='Body1', pointContainment=lambda at: 1 if at in on_after else 0)])
    design, _ = box_design([fakes.timeline_object(feature, 'Offset')])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model['timeline'][-1]


def test_a_rounded_corner_travels_with_the_flat_face_beside_it(monkeypatch):
    # The corner's point (4.8, 2.9) stands 8 cm further along y afterwards, and the side stays.
    entry = _pushed_edge(monkeypatch, [(2, 11, 0), (4.8, 10.9, 0), (5, 1, 0)])
    assert (entry['kind'], entry['faces'], entry['distance_mm']) == ('offset_faces', [[20, 30, 0]], 80)


def test_a_corner_that_went_anywhere_else_is_refused(monkeypatch):
    entry = _pushed_edge(monkeypatch, [(2, 11, 0), (5, 1, 0)])
    assert entry['kind'] == 'unsupported'
    assert 'which faces tangent to the selected ones it moved' in entry['reason']


def test_tapped_hole_in_the_timeline_reads_its_cut_face():
    feature = obj('HoleFeature', name='Tap', holeType=0, holeTapType=2, isModeled=False,
                  tappedHoleInfo=NS(threadType='ISO Metric profile', threadDesignation='M10x1.5',
                                    threadClass='6H', isRightHanded=True, minorDiameter=.8526),
                  holePositionDefinition=obj('PointHolePositionDefinition'), position=pt(1, 1, 1),
                  direction=pt(0, 0, -1), holeDiameter=fakes.param(.85), tipAngle=None,
                  extentDefinition=obj('AllHoleExtentDefinition'),
                  sideFaces=[obj('BRepFace', geometry=obj('Cylinder', radius=.4263))])
    design, _ = box_design([fakes.timeline_object(feature, 'Tap')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['diameter_mm'] == pytest.approx(8.526, abs=1e-9)
    assert '_tapped' not in entry
    validate(model)


@pytest.mark.parametrize('kind, attrs, reason', [
    ('CombineFeature', {}, 'the target and every tool'),
    ('CombineFeature', {'isNewComponent': True}, 'new component'),
    ('OffsetFacesFeature', {}, "doesn't give the picked faces"),
])
def test_batch3_invalid_inputs_refuse(kind, attrs, reason):
    design, _ = box_design([fakes.timeline_object(obj(kind, **attrs), 'Invalid')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']


@pytest.mark.parametrize('modeled', [False, True])
def test_iso_thread_reader_refuses_unverified_geometry(modeled):
    face = obj('BRepFace', geometry=obj('Cylinder'), body=NS(name='Body1'), pointOnFace=pt(1, 0, 0.1))
    feature = obj('ThreadFeature', isModeled=modeled, isFullLength=True,
                  threadedFaces=[face], threadInfo=NS(threadType='ISO Metric profile',
                  threadDesignation='M20', threadClass='6g', isRightHanded=False))
    design, _ = box_design([fakes.timeline_object(feature, 'Thread1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert ('modeled full-length thread shape is unverified' if modeled else
            'whether the cylinder is a hole or a shaft') in entry['reason']


def _wall(at, normal):
    """A flat face through `at` (cm) with that outward normal, 3 cm along y and from z = 0 to 1 cm."""
    corners = [pt(at[0] - ((y - at[1]) * normal[1] + (z - at[2]) * normal[2]) / normal[0], y, z)
               for y, z in ((0, 0), (3, 0), (3, 1), (0, 1))]
    return NS(pointOnFace=pt(*at), geometry=obj('Plane'), vertices=[NS(geometry=corner) for corner in corners],
              edges=[NS(geometry=obj('Line3D'), faces=[]) for _ in corners],
              evaluator=NS(getNormalAtPoint=lambda point: (True, pt(*normal))))


def _draft(made, definition=None, angles=(5,), **change):
    # A 40 x 30 x 10 mm box drafted on the face at x = 40 about its bottom plane.
    definition = definition or obj('AngleExtentDefinition', angle=fakes.param(math.radians(angles[0])))
    feature = obj('DraftFeature', draftType=0, plane=NS(geometry=obj('Plane', origin=pt(0, 0, 0), normal=pt(0, 0, 1))),
                  draftDefinition=definition, inputFaces=[_wall((4, 1.5, .5), (1, 0, 0))], faces=made)
    for key, value in change.items():
        setattr(feature, key, value)
    design, _ = box_design([fakes.timeline_object(feature, 'Draft1')])
    model = extract_design(fakes.fake_app(), design)
    return model, model['timeline'][-1]


def _leaning(degrees, height=0.5, hinge=0.0):
    """The face at x = 40 mm after it turned by `degrees` about the line at z = `hinge` cm."""
    a = math.radians(degrees)
    return _wall((4 - (height - hinge) * math.tan(a), 1.5, height), (math.cos(a), 0, math.sin(a)))


@pytest.mark.parametrize('lean', [5, -5])
def test_draft_takes_its_direction_from_the_faces_it_made(lean):
    model, entry = _draft([_leaning(lean)])
    assert entry['kind'] == 'draft', entry.get('reason')
    assert entry['parameters']['angle'] == pytest.approx(lean)
    assert entry['parameters']['faces'] == [[40, 15, 5]]
    assert entry['parameters']['pull'] == [0, 0, 1]
    assert entry['parameters']['neutral'] == {'origin': [0, 0, 0], 'normal': [0, 0, 1]}
    assert '_draft' not in entry
    validate(model)


def test_draft_with_two_sides_and_faces_on_one_side():
    sides = obj('TwoSidesAngleExtentDefinition', angleOne=fakes.param(math.radians(5)),
                angleTwo=fakes.param(math.radians(10)))
    _, entry = _draft([_leaning(10)], sides)
    assert entry['kind'] == 'draft', entry.get('reason')
    assert entry['parameters']['angle'] == pytest.approx(10)


@pytest.mark.parametrize('made, change, reason', [
    # Turned about a line at half height, and not about the one on the neutral plane.
    ([_leaning(5, .75, .5), _leaning(-10, .25, .5)], {}, 'turn about its line'),
    ([_leaning(4)], {}, 'not the angle of the feature'),
    ([_leaning(5, hinge=.5)], {}, 'turn about its line'),
    ([_leaning(5)], {'draftType': 2}, 'unknown type'),
    ([_leaning(5)], {'draftType': 1, 'plane': None}, 'pull direction of this parting-line draft'),
    ([_leaning(5)], {'inputFaces': [NS(geometry=obj('Torus'))]}, 'only flat faces'),
    ([_leaning(5)], {'inputFaces': [_wall((4, 1.5, .5), (.8, 0, .6))]}, 'turn about its line'),
])
def test_draft_that_is_not_proven_is_refused(made, change, reason):
    _, entry = _draft(made, **change)
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason'] and 'Draft1' in entry['reason']


def _rectangle(x0, x1, body=None):
    """A flat face at z = 1 cm, from x0 to x1 and 3 cm deep."""
    corners = [pt(x, y, 1) for x, y in ((x0, 0), (x1, 0), (x1, 3), (x0, 3))]
    face = obj('BRepFace', geometry=obj('Plane'), area=(x1 - x0) * 3.0, pointOnFace=pt((x0 + x1) / 2, 1.5, 1),
               evaluator=NS(getNormalAtPoint=lambda point: (True, pt(0, 0, 1))),
               edges=[NS(geometry=obj('Line3D'))] * 4, vertices=[NS(geometry=corner) for corner in corners])
    face.body = body
    return face


def _split_face(tool, pieces):
    body = NS(name='Body1')
    top = _rectangle(0, 4, body)
    body.faces = [top]
    feature = obj('SplitFaceFeature', splittingTool=[tool], facesToSplit=[top],
                  bodies=[NS(name='Body1', faces=[_rectangle(*span) for span in pieces])])
    design, _ = box_design([fakes.timeline_object(feature, 'Division')])
    model = extract_design(fakes.fake_app(), design)
    return model, model['timeline'][-1]


@pytest.mark.parametrize('tool', [
    obj('ConstructionPlane', geometry=obj('Plane', origin=pt(2, 0, 0), normal=pt(1, 0, 0))),
    obj('SketchLine', worldGeometry=obj('Line3D', startPoint=pt(2, 0, 1), endPoint=pt(2, 3, 1)),
        parentSketch=NS(xDirection=pt(1, 0, 0), yDirection=pt(0, 1, 0))),
])
def test_split_face_along_a_plane_or_a_straight_line(tool):
    model, entry = _split_face(tool, [(0, 2), (2, 4)])
    assert entry['kind'] == 'split_face', entry.get('reason')
    assert entry['body'] == 'Body1' and entry['faces'] == [[20, 15, 10]]
    assert entry['plane']['origin'][0] == 20
    assert [abs(v) for v in entry['plane']['normal']] == [1, 0, 0]
    assert '_split_face' not in entry
    validate(model)


@pytest.mark.parametrize('pieces, reason', [
    ([(0, 4)], 'not the pieces'),
    ([(0, 1), (1, 4)], 'not cut along the whole plane'),
    ([(0, 2), (2, 3)], 'not the pieces'),
])
def test_split_face_that_is_not_proven_is_refused(pieces, reason):
    tool = obj('ConstructionPlane', geometry=obj('Plane', origin=pt(2, 0, 0), normal=pt(1, 0, 0)))
    _, entry = _split_face(tool, pieces)
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']


def _round_band(low, high, body=None):
    # A cylinder of radius 1 cm around the z axis.
    def ring(z):
        points = [pt(math.cos(math.radians(n)), math.sin(math.radians(n)), z) for n in range(361)]
        return NS(geometry=obj('Circle3D', evaluator=NS(getParameterExtents=lambda: (True, 0, 1),
                                                        getStrokes=lambda a, b, near: (True, points))))
    face = obj('BRepFace', geometry=obj('Cylinder', origin=pt(0, 0, 0), axis=pt(0, 0, 1), radius=1.0),
               area=2 * math.pi * (high - low), pointOnFace=pt(-1, 0, (low + high) / 2), edges=[ring(low), ring(high)])
    face.body = body
    return face


@pytest.mark.parametrize('pieces, reason', [
    ([(0, 1), (1, 3)], None),
    ([(0, 3)], 'not the pieces'),
    ([(0, 2), (2, 3)], 'not cut along the whole plane'),
])
def test_split_face_of_a_cylinder(pieces, reason):
    body = NS(name='Body1')
    body.faces = [_round_band(0, 3, body)]
    tool = obj('ConstructionPlane', geometry=obj('Plane', origin=pt(0, 0, 1), normal=pt(0, 0, 1)))
    feature = obj('SplitFaceFeature', splittingTool=[tool], facesToSplit=body.faces,
                  bodies=[NS(name='Body1', faces=[_round_band(*span) for span in pieces])])
    design, _ = box_design([fakes.timeline_object(feature, 'Division')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    if reason:
        assert entry['kind'] == 'unsupported' and reason in entry['reason']
        return
    assert entry['kind'] == 'split_face', entry.get('reason')
    assert entry['faces'] == [[-10, 0, 15]]
    validate(model)


def test_split_face_on_two_bodies_is_a_step_for_each():
    bodies = [NS(name='Body1'), NS(name='Body2')]
    for body in bodies:
        body.faces = [_rectangle(0, 4, body)]
    tool = obj('ConstructionPlane', geometry=obj('Plane', origin=pt(2, 0, 0), normal=pt(1, 0, 0)))
    feature = obj('SplitFaceFeature', splittingTool=[tool], facesToSplit=[body.faces[0] for body in bodies],
                  bodies=[NS(name=body.name, faces=[_rectangle(0, 2), _rectangle(2, 4)]) for body in bodies])
    design, _ = box_design([fakes.timeline_object(feature, 'Division')])
    rows = extract_design(fakes.fake_app(), design)['timeline'][-2:]
    assert [(row['kind'], row['name'], row['body']) for row in rows] == [
        ('split_face', 'Division_b1', 'Body1'), ('split_face', 'Division_b2', 'Body2')]
    assert not any('_split_face' in row for row in rows)


def _ring_split(cut=1.0, others=0):
    # A circle of radius 1 cm in the middle of the 4 x 3 cm top, drawn on the floor below it.
    def ring(radius, z):
        points = [pt(2 + radius * math.cos(math.radians(n)), 1.5 + radius * math.sin(math.radians(n)), z)
                  for n in range(361)]
        points[-1] = points[0]
        return obj('Circle3D', evaluator=NS(getParameterExtents=lambda: (True, 0, 1),
                                            getStrokes=lambda a, b, near: (True, points)))

    def flat(area, *edges):
        return obj('BRepFace', geometry=obj('Plane', origin=pt(0, 0, 1), normal=pt(0, 0, 1)), area=area,
                   pointOnFace=pt(.2, .2, 1), evaluator=NS(getNormalAtPoint=lambda point: (True, pt(0, 0, 1))),
                   edges=[NS(geometry=edge) for edge in edges])
    corners = [(0, 0, 1), (4, 0, 1), (4, 3, 1), (0, 3, 1)]
    rim = [fakes.straight(a, b) for a, b in zip(corners, corners[1:] + corners[:1])]
    circles = [obj('SketchCircle', isConstruction=False, radius=1.0, geometry=ring(1.0, 0.0),
                   centerSketchPoint=fakes.sketch_point(2, 1.5, 'middle'))]
    circles += [obj('SketchCircle', isConstruction=False, radius=.1, centerSketchPoint=fakes.sketch_point(n, 9, f'o{n}'))
                for n in range(others)]
    sketch = fakes.fake_sketch('rings', circles=circles)
    for circle in circles:
        circle.parentSketch = sketch
    body = NS(name='Body1')
    body.faces = [flat(12.0, *rim)]
    body.faces[0].body = body
    inner = math.pi * cut ** 2
    pieces = [flat(12.0 - inner, *rim, ring(cut, 1.0)), flat(inner, ring(cut, 1.0))]
    feature = obj('SplitFaceFeature', splittingTool=circles[:1], facesToSplit=body.faces,
                  bodies=[NS(name='Body1', faces=pieces)])
    design, _ = box_design([fakes.timeline_object(sketch, 'Rings'), fakes.timeline_object(feature, 'Division')])
    model = extract_design(fakes.fake_app(), design)
    return model, model['timeline'][-1]


def test_split_face_along_a_circle():
    model, entry = _ring_split()
    assert entry['kind'] == 'split_face', entry.get('reason')
    assert entry['sketch'] == model['timeline'][2]['id'] and entry['loops'] is True
    assert 'plane' not in entry
    validate(model)


@pytest.mark.parametrize('change, reason', [
    ({'cut': .8}, "isn't where its curves cut"),
    ({'others': 1}, '1 of the 2 curves of sketch Rings'),
])
def test_split_face_along_a_circle_that_is_not_proven_is_refused(change, reason):
    _, entry = _ring_split(**change)
    assert entry['kind'] == 'unsupported' and reason in entry['reason']


def _boxed(name, high, volume):
    return obj('BRepBody', name=name, volume=volume,
               boundingBox=NS(minPoint=pt(0, 0, 0), maxPoint=pt(*high)))


def _scale(after, **change):
    # Body1 is 4 x 3 x 1 cm, scaled about the origin.
    feature = obj('ScaleFeature', inputEntities=[_boxed('Body1', (4, 3, 1), 12.0)], isUniform=True,
                  point=obj('ConstructionPoint', geometry=pt(0, 0, 0)), scaleFactor=fakes.param(2),
                  bodies=[after])
    for key, value in change.items():
        setattr(feature, key, value)
    design, _ = box_design([fakes.timeline_object(feature, 'Scale1')])
    model = extract_design(fakes.fake_app(), design)
    return model, model['timeline'][-1]


def test_uniform_scale():
    model, entry = _scale(_boxed('Body1', (8, 6, 2), 96.0))
    assert entry['kind'] == 'scale', entry.get('reason')
    assert entry['parameters'] == {'bodies': ['Body1'], 'factor': 2, 'origin': [0, 0, 0], 'name': 'Scale1'}
    assert '_scale' not in entry
    validate(model)


def test_scale_with_a_factor_for_each_axis():
    model, entry = _scale(_boxed('Body1', (8, 3, .5), 12.0), isUniform=False, xScale=fakes.param(2),
                          yScale=fakes.param(1), zScale=fakes.param(.5))
    assert entry['kind'] == 'scale', entry.get('reason')
    assert entry['parameters']['factors'] == [2, 1, .5]
    validate(model)


@pytest.mark.parametrize('after, change, reason', [
    (_boxed('Body1', (6, 8, 2), 96.0), {}, 'not where its factors and point put it'),
    (_boxed('Body1', (8, 6, 2), 90.0), {}, 'volume'),
    (_boxed('Body2', (8, 6, 2), 96.0), {}, 'not the bodies it scaled'),
    (_boxed('Body1', (8, 6, 2), 96.0), {'inputEntities': [obj('Occurrence')]}, 'only bodies'),
    (_boxed('Body1', (8, 6, 2), 96.0), {'point': None}, 'missing point'),
])
def test_scale_that_is_not_proven_is_refused(after, change, reason):
    _, entry = _scale(after, **change)
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']


def test_loft_sections_and_named_guide_refusal():
    from extract.common import Context, token
    from extract.features import extract_loft, Unsupported
    sketch = fakes.box_sketch()
    ctx = Context()
    ctx.sketch_ids[token(sketch)] = 'section'
    profile = fakes.profile_for(sketch)
    for loop in profile.profileLoops:
        for pc in loop.profileCurves:
            ctx.entity_ids[token(pc.sketchEntity)] = 'edge'
    feature = obj('LoftFeature', loftSections=[NS(entity=profile, endCondition=obj('LoftFreeEndCondition'))] * 2,
                  centerLineOrRails=NS(count=0), isClosed=False, isSolid=True, operation=3)
    entry = extract_loft(feature, 'loft', 'Loft', False, ctx)
    assert len(entry['sections']) == 2
    feature.centerLineOrRails.count = 1
    with pytest.raises(Unsupported, match='loft: Fusion does not give its guide rails or center line'):
        extract_loft(feature, 'loft', 'Loft', False, ctx)


def test_a_plain_loft_past_its_region_stays_a_step(monkeypatch):
    from extract import loft_ends
    from extract.common import Context
    from extract.features import extract_loft, Unsupported

    def past(*_):
        raise Unsupported(loft_ends._PAST_REGION)
    monkeypatch.setattr(loft_ends, '_outline', past)
    free = obj('LoftFreeEndCondition')
    feature = obj('LoftFeature', loftSections=[NS(endCondition=c, entity=NS()) for c in (free, free)],
                  centerLineOrRails=NS(count=0), isClosed=False, isSolid=True, operation=3)
    monkeypatch.setattr('extract.features._profile_refs', lambda *_, **__: ('section', []))
    ctx = Context()
    ctx.sketch_entries['section'] = {'id': 'section', 'plane': {}}
    entry = extract_loft(feature, 'loft', 'Loft', False, ctx)
    assert len(entry['sections']) == 2 and '_loft' not in entry and not ctx.tried


def test_loft_reads_rails_from_their_entities():
    from extract.common import Context
    from extract.features import extract_loft
    rail = [fakes.sketch_line((0, 0), (1, 0), 'rail')]
    ctx = Context()
    ctx.sketch_ids['guide'], ctx.entity_ids['rail'] = 'g', 'l9'
    ctx.sketch_entries['g'] = dict(id='g', plane=dict(origin=[0, 0, 0], x_dir=[1, 0, 0], y_dir=[0, 1, 0]),
                                   lines=[dict(id='l9', start=[0, 0], end=[10, 0])])
    rail[0].parentSketch = NS(entityToken='guide')
    free = obj('LoftFreeEndCondition')
    feature = obj('LoftFeature', loftSections=[NS(entity=NS(), endCondition=free)] * 2,
                  centerLineOrRails=NS(count=2, isCenterLine=False, item=lambda i: NS(entity=rail[0])),
                  isClosed=False, isSolid=True, operation=3)
    from unittest.mock import patch
    with patch('extract.features._profile_refs', return_value=('section', [])):
        entry = extract_loft(feature, 'loft', 'Loft', False, ctx)
    assert entry['rails'] == [{'sketch': 'g', 'curves': ['l9']}] * 2


def test_a_loft_with_one_guide_rail_is_refused_by_name():
    from extract.common import Context
    from extract.features import extract_loft, Unsupported
    rail = fakes.sketch_line((0, 0), (1, 0), 'rail')
    ctx = Context()
    ctx.sketch_ids['guide'], ctx.entity_ids['rail'] = 'g', 'l9'
    ctx.sketch_entries['g'] = dict(id='g', plane=dict(origin=[0, 0, 0], x_dir=[1, 0, 0], y_dir=[0, 1, 0]),
                                   lines=[dict(id='l9', start=[0, 0], end=[10, 0])])
    rail.parentSketch = NS(entityToken='guide')
    feature = obj('LoftFeature', loftSections=[], isClosed=False, isSolid=True, operation=3,
                  centerLineOrRails=NS(count=1, isCenterLine=False, item=lambda i: NS(entity=rail)))
    with pytest.raises(Unsupported, match='one guide rail'):
        extract_loft(feature, 'loft', 'Loft', False, ctx)


@pytest.mark.parametrize('position', [0, 1])
@pytest.mark.parametrize('condition', [None, 'LoftTangentEndCondition', 'LoftSmoothEndCondition',
                                       'LoftDirectionEndCondition'])
def test_loft_nonfree_or_unavailable_conditions_are_named(position, condition):
    from extract.common import Context
    from extract.features import extract_loft, Unsupported
    # The condition must be refused before any attempt to resolve the section's geometry.
    free = obj('LoftFreeEndCondition')
    sections = [NS(endCondition=free, entity=NS()) for _ in range(2)]
    sections[position].endCondition = None if condition is None else obj(condition)
    feature = obj('LoftFeature', loftSections=sections,
                  centerLineOrRails=NS(count=0), isClosed=False, isSolid=True, operation=3)
    from unittest.mock import patch
    with patch('extract.features._profile_refs', return_value=('section', [])):
        location = ['start', 'end'][position]
        reason = (f'loft {location}: Fusion does not give its end condition, so a free end cannot be assumed'
                  if condition is None else f'LoftFeature {location} condition {condition}')
        with pytest.raises(Unsupported, match=reason):
            extract_loft(feature, 'loft', 'Loft', False, Context())


@pytest.mark.parametrize('sketches, kept', [(('a', 'b'), True), (('b', 'a'), False), (('a', 'other'), False)])
def test_a_loft_connector_names_curves_of_its_own_sections(sketches, kept):
    # An id such as l1 is in every sketch, so the sketch has to be the one of the section.
    from unittest.mock import patch
    from extract.common import Context
    from extract.features import extract_loft, Unsupported
    ctx, points = Context(), []
    for index, sketch in enumerate(sketches):
        ctx.sketch_ids[f'token-{sketch}'], ctx.entity_ids[f'line{index}'] = sketch, 'l1'
        line = fakes.sketch_line((0, 0), (1, 0), f'line{index}')
        line.parentSketch = NS(entityToken=f'token-{sketch}')
        points.append(NS(curve=line, parameter=fakes.param(0.5)))
    free = obj('LoftFreeEndCondition')
    feature = obj('LoftFeature', loftSections=[NS(entity=NS(), endCondition=free)] * 2, connectors=[points],
                  centerLineOrRails=NS(count=0), isClosed=False, isSolid=True, operation=3)
    with patch('extract.features._profile_refs', side_effect=[('a', []), ('b', [])]):
        if kept:
            entry = extract_loft(feature, 'loft', 'Loft', False, ctx)
            assert entry['connectors'] == [[dict(curve='l1', at=0.5)] * 2]
        else:
            with pytest.raises(Unsupported, match='not in the sketch of its section'):
                extract_loft(feature, 'loft', 'Loft', False, ctx)


def test_loft_passes_through_a_middle_section_without_a_condition():
    from extract.common import Context
    from extract.features import extract_loft
    free = obj('LoftFreeEndCondition')
    feature = obj('LoftFeature', loftSections=[NS(endCondition=c, entity=NS()) for c in (free, None, free)],
                  centerLineOrRails=NS(count=0), isClosed=False, isSolid=True, operation=3)
    from unittest.mock import patch
    with patch('extract.features._profile_refs', return_value=('section', [])):
        assert len(extract_loft(feature, 'loft', 'Loft', False, Context())['sections']) == 3


def _tangent_loft(monkeypatch, slopes, tangent=(True, True), shift=0.0, grow=0.0, lean=0.0, **change):
    """A loft from a flat 4 x 2 cm face to one 3 cm above it, which is moved by `shift` and is larger
    by `grow` on every side. A corner goes sideways and up as the cubics with these slopes at both
    ends say: ((sideways, up), (sideways, up)), each a part of the whole way."""
    core = NS(Point3D=NS(create=pt))
    adsk = types.ModuleType('adsk')
    adsk.core = core
    monkeypatch.setitem(sys.modules, 'adsk', adsk)
    monkeypatch.setitem(sys.modules, 'adsk.core', core)

    def way(axis, t):
        first, last = slopes[0][axis] / 3, 1 - slopes[1][axis] / 3
        return 3 * first * t * (1 - t) ** 2 + 3 * last * t ** 2 * (1 - t) + t ** 3

    def section(t):
        return shift * way(0, t), 2 + grow * way(0, t), 1 + grow * way(0, t), 3 * way(1, t)

    def nearest(point):
        low, high = 0.0, 1.0
        for _ in range(60):
            middle = (low + high) / 2
            low, high = (middle, high) if 3 * way(1, middle) < point.z else (low, middle)
        x, a, b, z = section(low)
        dx, dy = min(max(point.x - x, -a), a), min(max(point.y, -b), b)
        if a - abs(dx) < b - abs(dy):
            dx = math.copysign(a, dx)
        else:
            dy = math.copysign(b, dy)
        return True, pt(x + dx, dy, z)

    def corner(i, t):
        x, a, b, z = section(t)
        return pt(x + a * (1, 1, -1, -1)[i], b * (-1, 1, 1, -1)[i], z)

    def edge(at, faces=()):
        return NS(geometry=NS(objectType='adsk::core::Line3D', startPoint=at(0), endPoint=at(1)), faces=list(faces),
                  evaluator=NS(getParameterExtents=lambda: (True, 0.0, 1.0),
                               getPointAtParameter=lambda t: (True, at(t))))

    def flat(t):
        face = obj('BRepFace', geometry=obj('Plane', origin=pt(0, 0, 3 * t), normal=pt(0, 0, 1)))
        edges = []
        for i in range(4):
            a, b = corner(i, t), corner((i + 1) % 4, t)
            out = pt(*[(1, 0), (0, 1), (-1, 0), (0, -1)][i], lean)
            beside = obj('BRepFace', evaluator=NS(getNormalAtPoint=lambda _, out=out: (True, out)))
            edges.append(edge(lambda s, a=a, b=b: pt(a.x + (b.x - a.x) * s, a.y + (b.y - a.y) * s, a.z), [face, beside]))
        face.loops = [NS(isOuter=True, edges=edges)]
        return face
    wall = obj('BRepFace', edges=[edge(lambda t, i=i: corner(i, t)) for i in range(4)],
               evaluator=NS(getParameterAtPoint=nearest, isParameterOnFace=lambda _: True,
                            getPointAtParameter=lambda point: (True, point)))
    ends = [obj('LoftTangentEndCondition', tangencyWeight=fakes.param(1.0)) if is_tangent else obj('LoftFreeEndCondition')
            for is_tangent in tangent]
    feature = obj('LoftFeature', loftSections=[NS(entity=flat(t), endCondition=end) for t, end in enumerate(ends)],
                  centerLineOrRails=NS(count=0), isClosed=False, isSolid=True, operation=3,
                  bodies=[NS(name='Body2')], faces=[wall])
    for key, value in change.items():
        setattr(feature, key, value)
    return feature


def _settled_loft(feature):
    from extract import loft_ends
    entry = features.extract_loft(feature, 't3', 'Loft1', False, Context())
    loft_ends.settle(feature, entry)
    return entry


@pytest.mark.parametrize('place', [dict(shift=1.0), dict(grow=.3), dict()])
@pytest.mark.parametrize('tangent', [(True, True), (True, False), (False, True)])
def test_a_tangent_loft_that_leaves_as_solidcrafts_does_is_exported(monkeypatch, place, tangent):
    # SolidCraft's length at a corner: the distance to the corner it pairs with.
    sideways = math.hypot(place.get('shift', 0), math.sqrt(2) * place.get('grow', 0))
    up = math.hypot(sideways, 3) / 3
    free = (2, 2 - up)  # with one free end the wall is quadratic
    slopes = [(0, up) if is_tangent else free for is_tangent in tangent]
    entry = _settled_loft(_tangent_loft(monkeypatch, slopes, tangent, **place))
    assert entry['continuity'] == ['g1' if is_tangent else 'g0' for is_tangent in tangent]
    assert 'leave' not in entry and '_loft' not in entry
    assert [sketch['id'] for sketch in entry['_path_sketches']] == [row['sketch'] for row in entry['sections']]
    assert len({row['sketch'] for row in entry['sections']}) == 2


def test_another_weight_is_the_strength_of_a_loft_whose_sides_move_out_alike(monkeypatch):
    entry = _settled_loft(_tangent_loft(monkeypatch, ((0, .8), (0, 1.3)), grow=.3))
    assert 'continuity' not in entry
    turn, chord = math.degrees(math.atan(.1)), math.hypot(.3, 3)
    first, last = entry['leave']
    assert first == dict(angle=pytest.approx(-turn), strength=pytest.approx(.8 * 3 / chord))
    assert last == dict(angle=pytest.approx(turn), strength=pytest.approx(1.3 * 3 / chord))


@pytest.mark.parametrize('tangent', [(True, False), (False, True)])
@pytest.mark.parametrize('far', [(2, 1.2), (1, 1)])
def test_a_free_end_beside_another_weight_keeps_its_shape(monkeypatch, tangent, far):
    # A quadratic wall, or a cubic one that arrives along the straight line between the corners.
    slopes = [(0, .8), far] if tangent[0] else [far, (0, .8)]
    leave = _settled_loft(_tangent_loft(monkeypatch, slopes, tangent, grow=.3))['leave']
    near, other = leave if tangent[0] else leave[::-1]
    assert near['strength'] == pytest.approx(.8 * 3 / math.hypot(.3, 3))
    if far == (1, 1):
        assert other is None
    else:
        assert other['strength'] == pytest.approx(math.hypot(2 * .3, 1.2 * 3) / math.hypot(.3, 3))


def test_a_weight_that_solidcraft_cannot_state_is_refused_with_the_measured_one(monkeypatch):
    up = math.hypot(1, 3) / 3
    with pytest.raises(features.Unsupported) as why:
        _settled_loft(_tangent_loft(monkeypatch, ((0, 1.5 * up), (0, up)), shift=1.0))
    assert str(why.value).startswith('LoftFeature start condition LoftTangentEndCondition: ')
    assert '1.5 times and 1 times the length' in str(why.value)
    assert 'the start with the tangency weight 1' in str(why.value)


def test_a_direction_end_is_exported_when_it_leaves_square_to_its_section(monkeypatch):
    # Nothing has to be tangent to the faces beside it, so they may lean.
    up = math.hypot(1, 3) / 3
    ends = [obj('LoftDirectionEndCondition') for _ in range(2)]
    feature = _tangent_loft(monkeypatch, ((0, up), (0, up)), shift=1.0, lean=.1)
    for section, end in zip(feature.loftSections, ends):
        section.endCondition = end
    assert _settled_loft(feature)['continuity'] == ['g1', 'g1']
    # An end that leans sideways isn't that wall.
    feature = _tangent_loft(monkeypatch, ((.3, up), (0, up)), shift=1.0)
    for section, end in zip(feature.loftSections, ends):
        section.endCondition = end
    with pytest.raises(features.Unsupported, match='LoftFeature start condition LoftDirectionEndCondition: '):
        _settled_loft(feature)


@pytest.mark.parametrize('change, reason', [
    (dict(centerLineOrRails='center'), 'together with a center line'),
    (dict(centerLineOrRails='rails'), 'guide rails'),
    (dict(faces=[]), "doesn't give the faces"),
])
def test_a_tangent_loft_that_cannot_be_compared_is_refused(monkeypatch, change, reason):
    from unittest.mock import patch
    guides = change.get('centerLineOrRails')
    if guides:
        count = 1 if guides == 'center' else 2
        change = dict(centerLineOrRails=NS(count=count, isCenterLine=count == 1, item=lambda i: NS(entity=NS())))
    feature = _tangent_loft(monkeypatch, ((0, 1), (0, 1)), **change)
    with patch('extract.features._loft_chain', return_value=dict(sketch='g', curves=['l1'])):
        with pytest.raises(features.Unsupported, match=reason):
            _settled_loft(feature)


def test_a_suppressed_tangent_loft_and_one_of_three_sections_are_refused(monkeypatch):
    feature = _tangent_loft(monkeypatch, ((0, 1), (0, 1)))
    with pytest.raises(features.Unsupported, match='suppressed'):
        features.extract_loft(feature, 't3', 'Loft1', True, Context())
    feature.loftSections.insert(1, NS(entity=NS(), endCondition=None))
    with pytest.raises(features.Unsupported, match='a section between its ends'):
        features.extract_loft(feature, 't3', 'Loft1', False, Context())


def test_solidcrafts_pairing_is_only_taken_when_it_is_certain():
    from extract.loft_ends import _pairing
    square = [[0, 0], [2, 0], [2, 2], [0, 2]]
    assert _pairing(square, square[1:] + square[:1], ([1, 1], [1, 1]), (4, 4)) == 3
    # An eighth of a turn is as far from one corner as from the next.
    turned = [[1, 1 - 2 ** .5], [1 + 2 ** .5, 1], [1, 1 + 2 ** .5], [1 - 2 ** .5, 1]]
    assert _pairing(square, turned, ([1, 1], [1, 1]), (4, 4)) is None


def test_solidcrafts_pairing_joins_a_square_to_a_longer_rectangle():
    from extract.loft_ends import _pairing
    # Scaled to the area 1, the corners are at (.5, .5) and (.87, .29), so a pair costs .42. A corner that
    # is left alone costs at least .1 and .5, because one of the two sides there is square to any side.
    square = [[0, 0], [2, 0], [2, 2], [0, 2]]
    long = [[0, 0], [3, 0], [3, 1], [0, 1]]
    assert _pairing(square, long, ([1, 1], [1.5, .5]), (4, 3)) == 0
    # At four times as long as wide it costs .56, and at nine times 1.0, which isn't certain any more.
    assert _pairing(square, [[0, 0], [9, 0], [9, 1], [0, 1]], ([1, 1], [4.5, .5]), (4, 9)) is None


# A 2 x 2 cm square on z = 0, and the same one after a quarter turn and 30 degrees about the y axis. A corner
# at the distance r from that axis goes to (0, y, r), or to r (cos 30, y, sin 30).
_SQUARE = [(1, -1, 0), (3, -1, 0), (3, 1, 0), (1, 1, 0)]
_UPRIGHT = [(0, -1, 1), (0, -1, 3), (0, 1, 3), (0, 1, 1)]
_COS, _SIN = math.cos(math.radians(30)), math.sin(math.radians(30))
_LEANING = [(_COS, -1, _SIN), (3 * _COS, -1, 3 * _SIN), (3 * _COS, 1, 3 * _SIN), (_COS, 1, _SIN)]


def _loft_in_space(monkeypatch, before, after, conditions=('Free', 'Free'), first=None, last=None, turn=0, facing=0.0):
    """A loft in cm whose corner `before[j]` goes to `after[j + turn]`, along the cubic with the derivatives
    `first(chord)` and `last(chord)` at its ends. They are the straight line by default. The faces beside the
    sections lean by `facing` degrees."""
    core = NS(Point3D=NS(create=pt))
    adsk = types.ModuleType('adsk')
    adsk.core = core
    monkeypatch.setitem(sys.modules, 'adsk', adsk)
    monkeypatch.setitem(sys.modules, 'adsk.core', core)
    count = len(before)

    def row(j, t):
        p, q = before[j % count], after[(j + turn) % count]
        chord = [b - a for a, b in zip(p, q)]
        d, e = (shape(chord) if shape else chord for shape in (first, last))
        parts = 2 * t ** 3 - 3 * t ** 2 + 1, 3 * t ** 2 - 2 * t ** 3, t ** 3 - 2 * t ** 2 + t, t ** 3 - t ** 2
        return [sum(part * v for part, v in zip(parts, place)) for place in zip(p, q, d, e)]

    def edge(at, faces=()):
        return NS(geometry=NS(objectType='adsk::core::Line3D', startPoint=at(0), endPoint=at(1)), faces=list(faces),
                  evaluator=NS(getParameterExtents=lambda: (True, 0.0, 1.0),
                               getPointAtParameter=lambda t: (True, at(t))))

    def wall(j):
        def place(s, t):
            return [a + (b - a) * s for a, b in zip(row(j, t), row(j + 1, t))]

        def nearest(point):
            aim = [point.x, point.y, point.z]
            s, t = min(((a / 6, b / 6) for a in range(7) for b in range(7)),
                       key=lambda way: math.dist(place(*way), aim))
            for _ in range(15):
                miss = [a - b for a, b in zip(aim, place(s, t))]
                across = [b - a for a, b in zip(row(j, t), row(j + 1, t))]
                along = [(b - a) / 2e-6 for a, b in zip(place(s, t - 1e-6), place(s, t + 1e-6))]
                aa, ab, bb = (sum(a * b for a, b in zip(m, n)) for m, n in
                              ((across, across), (across, along), (along, along)))
                a, b = (sum(m * n for m, n in zip(way, miss)) for way in (across, along))
                size = aa * bb - ab * ab
                if size < 1e-12:
                    break
                s = min(max(s + (a * bb - b * ab) / size, -.5), 1.5)
                t = min(max(t + (b * aa - a * ab) / size, -.5), 1.5)
            return True, NS(s=s, t=t)
        return obj('BRepFace', edges=[edge(lambda t, i=i: pt(*row(i, t))) for i in (j, j + 1)],
                   evaluator=NS(getParameterAtPoint=nearest,
                                isParameterOnFace=lambda at: all(-1e-6 <= v <= 1 + 1e-6 for v in (at.s, at.t)),
                                getPointAtParameter=lambda at: (True, pt(*place(at.s, at.t)))))

    def cross(a, b):
        return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]

    def flat(corners):
        sides = [[b - a for a, b in zip(p, q)] for p, q in zip(corners, corners[1:] + corners[:1])]
        normal = cross(sides[0], sides[1])
        normal = [v / math.hypot(*normal) for v in normal]
        face = obj('BRepFace', geometry=obj('Plane', origin=pt(*corners[0]), normal=pt(*normal)))
        edges = []
        for corner, side in zip(corners, sides):
            out = [v / math.hypot(*side) for v in cross(side, normal)]
            lean = [v + math.tan(math.radians(facing)) * n for v, n in zip(out, normal)]
            beside = obj('BRepFace', evaluator=NS(getNormalAtPoint=lambda _, lean=lean: (True, pt(*lean))))
            edges.append(edge(lambda s, p=corner, way=side: pt(*[a + b * s for a, b in zip(p, way)]), [face, beside]))
        face.loops = [NS(isOuter=True, edges=edges)]
        return face
    ends = [obj(f'Loft{kind}EndCondition', tangencyWeight=fakes.param(1.0)) if kind == 'Tangent'
            else obj(f'Loft{kind}EndCondition') for kind in conditions]
    return obj('LoftFeature', loftSections=[NS(entity=flat(corners), endCondition=end)
                                            for corners, end in zip((before, after), ends)],
               centerLineOrRails=NS(count=0), isClosed=False, isSolid=True, operation=3,
               bodies=[NS(name='Body2')], faces=[wall(j) for j in range(count)])


def _along(*way):
    """A derivative of SolidCraft's square end: as long as the way between the two corners."""
    return lambda chord: [math.hypot(*chord) * v for v in way]


@pytest.mark.parametrize('after, arrives', [(_UPRIGHT, (-1, 0, 0)), (_LEANING, (-_SIN, 0, _COS))])
@pytest.mark.parametrize('start', [0, 1, 2])
def test_square_ends_between_sections_at_an_angle_are_exported(monkeypatch, after, arrives, start):
    # Each corner goes to the one at its own distance from the y axis, wherever the second outline starts. At 90
    # degrees its way is r sqrt(2) long, and at 30 degrees 2 r sin(15). It leaves along +Z.
    after = after[start:] + after[:start]
    entry = _settled_loft(_loft_in_space(monkeypatch, _SQUARE, after, ('Tangent', 'Direction'),
                                         _along(0, 0, 1), _along(*arrives), turn=-start))
    assert entry['continuity'] == ['g1', 'g1']
    assert not {'leave', 'connectors', '_loft'} & set(entry)


@pytest.mark.parametrize('conditions', [('Tangent', 'Free'), ('Free', 'Tangent')])
def test_one_square_end_between_sections_at_an_angle_is_quadratic(monkeypatch, conditions):
    leaves, arrives = _along(0, 0, 1), _along(-1, 0, 0)
    if conditions[0] == 'Tangent':
        def arrives(chord):
            return [2 * c - d for c, d in zip(chord, leaves(chord))]
    else:
        square = arrives

        def leaves(chord):
            return [2 * c - d for c, d in zip(chord, square(chord))]
    entry = _settled_loft(_loft_in_space(monkeypatch, _SQUARE, _UPRIGHT, conditions, leaves, arrives))
    assert entry['continuity'] == ['g1' if kind == 'Tangent' else 'g0' for kind in conditions]


@pytest.mark.parametrize('after', [_UPRIGHT, _LEANING, [(0, -.5, 1), (0, -.5, 4), (0, .5, 4), (0, .5, 1)]])
def test_plain_ends_between_sections_at_an_angle_need_nothing_when_the_pairs_agree(monkeypatch, after):
    entry = _settled_loft(_loft_in_space(monkeypatch, _SQUARE, after))
    assert not {'continuity', 'leave', 'connectors', '_loft'} & set(entry)


@pytest.mark.parametrize('after', [_UPRIGHT, _LEANING])
def test_plain_ends_get_connectors_where_fusion_joins_other_corners(monkeypatch, after):
    # Fusion's edge from (1, -1, 0) goes to the outer corner here, one place on from where SolidCraft joins it.
    entry = _settled_loft(_loft_in_space(monkeypatch, _SQUARE, after, turn=1))
    assert entry['connectors'] == [[dict(curve=a, at=0), dict(curve=b, at=0)] for a, b in
                                   (('e1', 'e2'), ('e2', 'e3'), ('e3', 'e4'), ('e4', 'e1'))]


def test_a_square_end_that_joins_other_corners_is_refused_with_the_pair(monkeypatch):
    with pytest.raises(features.Unsupported) as why:
        _settled_loft(_loft_in_space(monkeypatch, _SQUARE, _UPRIGHT, ('Tangent', 'Tangent'),
                                     _along(0, 0, 1), _along(-1, 0, 0), turn=1))
    assert ('Fusion joins the corner (10, -10, 0) mm of the first section to (0, -10, 30) mm, '
            'and SolidCraft joins it to (0, -10, 10) mm') in str(why.value)


def test_a_cut_between_sections_at_an_angle_shows_its_pairs_on_what_is_left_of_its_edges(monkeypatch):
    feature = _loft_in_space(monkeypatch, _SQUARE, _UPRIGHT)
    for wall in feature.faces:
        wall.evaluator.isParameterOnFace = lambda _: False
        for edge in wall.edges:
            whole = edge.evaluator.getPointAtParameter
            edge.evaluator.getPointAtParameter = lambda t, whole=whole: whole(.2 + t / 2)
    assert 'connectors' not in _settled_loft(feature)
    feature.faces = feature.faces[:1]
    with pytest.raises(features.Unsupported, match='only 2 of the 4 edges'):
        _settled_loft(feature)


def test_a_leaning_end_is_exported_when_one_angle_and_strength_give_its_walls(monkeypatch):
    # From 2 x 2 to 2.6 x 2.6 cm over 3 cm, each side leans outward by atan(.1). Leaving at 20 degrees takes
    # the rest as the angle. A corner then rises by hypot(.3, 3) cos 20 for a strength of 1, and by 2 here.
    small = [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)]
    large = [(1.3 * x, 1.3 * y, 3) for x, y, _ in small]
    out = 2 * math.tan(math.radians(20))
    entry = _settled_loft(_loft_in_space(
        monkeypatch, small, large, ('Tangent', 'Free'), facing=-20,
        first=lambda chord: [math.copysign(out, chord[0]), math.copysign(out, chord[1]), 2]))
    first, last = entry['leave']
    assert first == dict(angle=pytest.approx(20 - math.degrees(math.atan(.1))),
                         strength=pytest.approx(2 / (math.hypot(.3, 3) * math.cos(math.radians(20)))))
    assert last is None
    assert 'continuity' not in entry


def test_a_leaning_end_that_the_command_cannot_state_is_refused_with_its_angle(monkeypatch):
    # Every corner leaves 10 degrees toward +X, so one wall leans inward, one outward, and two not at all.
    turn = math.radians(10)
    with pytest.raises(features.Unsupported) as why:
        _settled_loft(_loft_in_space(monkeypatch, _SQUARE, _UPRIGHT, ('Tangent', 'Tangent'),
                                     _along(math.sin(turn), 0, math.cos(turn)), _along(-1, 0, 0), facing=10))
    assert "At the start, an edge of Fusion's loft leans by 10 degrees" in str(why.value)
    assert 'A face beside the start section leans by 10 degrees' in str(why.value)


def test_a_round_section_at_an_angle_is_refused_with_a_tangent_end():
    from extract.loft_ends import prepare, prepare_plain
    regions = [dict(loops=[dict(outer=True, curves=['c1'])])]
    rows = [dict(plane=dict(origin=origin, x_dir=[0, 1, 0], y_dir=y),
                 circles=[dict(id='c1', center=[0, 0], radius_mm=5)])
            for origin, y in (([20, 0, 0], [1, 0, 0]), ([0, 0, 20], [0, 0, 1]))]
    sections = [dict(sketch=name, profiles=regions) for name in 'ab']
    with pytest.raises(features.Unsupported, match='arcs or circles stands at an angle'):
        prepare(rows, sections, (True, True), [], 'Loft: ')
    assert prepare_plain(rows, sections) is None  # such a loft goes on without the comparison


def test_a_tangent_loft_in_a_timeline_has_a_sketch_for_each_face(monkeypatch):
    feature = _tangent_loft(monkeypatch, ((0, 1), (0, 1)))
    design, _ = box_design([fakes.timeline_object(feature, 'Loft1')])
    design.timeline.item(1).entity.bodies = [fakes.fake_body('Body1', 12.0, 38.0, (2.0, 1.5, 0.5))]
    model = extract_design(fakes.fake_app(), design)
    *_, first, last, loft = model['timeline']
    assert (first['kind'], last['kind'], loft['kind']) == ('sketch', 'sketch', 'loft')
    assert [row['sketch'] for row in loft['sections']] == [first['id'], last['id']]
    assert loft['continuity'] == ['g1', 'g1']
    assert not any(key.startswith('_') for key in loft)
    validate(model)


@pytest.mark.parametrize('kind', ['rib', 'web'])
def test_wall_curve_and_options(kind):
    from extract.common import Context, token
    from extract import features
    sketch = fakes.box_sketch()
    curve = obj('SketchLine', parentSketch=sketch)
    ctx = Context()
    ctx.sketch_ids[token(sketch)] = 'sketch'
    ctx.entity_ids[token(curve)] = 'line'
    feature = obj(kind.title()+'Feature', profile=[curve], thickness=fakes.param(.2),
                  isSymmetric=True, isDirectionFlipped=True, isNormalDirection=False,
                  isExtendProfile=True)
    entry = getattr(features, 'extract_'+kind)(feature, kind, kind, False, ctx)
    assert entry['thickness_mm'] == 2
    assert entry['extend'] and entry['symmetric'] and entry['flip']
    assert entry['curves'] == ['line']

def test_variable_fillet_evaluated_endpoints():
    from extract.features import extract_fillet
    edge = obj('BRepEdge', pointOnEdge=pt(2, 0, 1), startVertex=NS(geometry=pt(0, 0, 1)),
               endVertex=NS(geometry=pt(4, 0, 1)))
    feature = obj('FilletFeature', edgeSets=[obj('VariableRadiusFilletEdgeSet',
        edges=[edge], startRadius=0.1, endRadius=0.2)])
    result = extract_fillet(feature, 'v', 'Variable', False, None)
    assert result['fillet_type'] == 'variable'
    assert result['start'] == [0, 0, 10]
    assert result['radius2_mm'] == 2
    assert result['tangent_chain'] is False


def _straight_edge(a, b, connected=()):
    """An edge from `a` to `b` in cm. Fusion lists the edge itself in its tangent chain."""
    edge = obj('BRepEdge', pointOnEdge=pt(*[(p + q) / 2 for p, q in zip(a, b)]),
               startVertex=NS(geometry=pt(*a)), endVertex=NS(geometry=pt(*b)))
    edge.tangentiallyConnectedEdges = [edge, *connected]
    return edge


def _variable_set(edge, start, end, **kw):
    return obj('VariableRadiusFilletEdgeSet', edges=[edge], startRadius=fakes.param(start),
               endRadius=fakes.param(end), **kw)


def _constant_set(edges, radius, **kw):
    return obj('ConstantRadiusFilletEdgeSet', edges=edges, radius=fakes.param(radius), **kw)


def _fillet_model(sets, *after, **kw):
    fillet = obj('FilletFeature', name='Round', edgeSets=sets, **{'isTangentChain': False, **kw})
    entries = [fakes.timeline_object(fillet, 'Round')]
    entries += [fakes.timeline_object(make(fillet), name) for name, make in after]
    return extract_design(fakes.fake_app(), box_design(entries)[0])


def test_variable_and_constant_fillet_sets_become_one_step_each():
    # Two upright edges and one top edge of a block; no two of them meet.
    model = _fillet_model([
        _constant_set([_straight_edge((0, 0, 0), (0, 0, 1))], .3),
        _variable_set(_straight_edge((4, 0, 0), (4, 0, 1)), .1, .2),
        _variable_set(_straight_edge((4, 3, 1), (0, 3, 1)), .4, .25)])
    assert model['timeline'][2:] == [
        {'id': 't3', 'name': 'Round_s1', 'kind': 'fillet', 'suppressed': False, 'tangent_chain': False,
         'whole_chains': True, 'edge_sets': [{'radius_mm': 3, 'edges': [{'point': [0, 0, 5]}]}]},
        {'id': 't3_s2', 'name': 'Round_s2', 'kind': 'fillet', 'suppressed': False, 'tangent_chain': False,
         'fillet_type': 'variable', 'radius2_mm': 2, 'start': [40, 0, 0],
         'edge_sets': [{'radius_mm': 1, 'edges': [{'point': [40, 0, 5]}]}]},
        {'id': 't3_s3', 'name': 'Round_s3', 'kind': 'fillet', 'suppressed': False, 'tangent_chain': False,
         'fillet_type': 'variable', 'radius2_mm': 2.5, 'start': [40, 30, 10],
         'edge_sets': [{'radius_mm': 4, 'edges': [{'point': [20, 30, 10]}]}]},
    ]
    validate(model)


def test_split_fillet_set_keeps_its_tangent_chain():
    tail = _straight_edge((0, 1, 1), (0, 2, 1))
    model = _fillet_model([_constant_set([_straight_edge((0, 0, 1), (0, 1, 1), [tail])], .3),
                           _variable_set(_straight_edge((4, 0, 0), (4, 0, 1)), .1, .2)], isTangentChain=True)
    assert model['timeline'][2]['edge_sets'] == [
        {'radius_mm': 3, 'edges': [{'point': [0, 5, 10]}, {'point': [0, 15, 10]}]}]


def test_constant_fillet_sets_that_share_a_vertex_stay_one_step():
    model = _fillet_model([_constant_set([_straight_edge((0, 0, 0), (0, 0, 1))], .3),
                           _constant_set([_straight_edge((0, 0, 1), (4, 0, 1))], .2)])
    assert [step['name'] for step in model['timeline'][2:]] == ['Round']
    assert [s['radius_mm'] for s in model['timeline'][2]['edge_sets']] == [3, 2]


def test_mirror_repeats_every_step_of_a_split_fillet():
    plane = NS(geometry=NS(origin=pt(5, 0, 0), normal=pt(1, 0, 0)))
    model = _fillet_model(
        [_constant_set([_straight_edge((0, 0, 0), (0, 0, 1))], .3),
         _variable_set(_straight_edge((4, 0, 0), (4, 0, 1)), .1, .2)],
        ('Mirror', lambda seed: obj('MirrorFeature', mirrorPlane=plane, inputEntities=[seed])))
    assert model['timeline'][-1]['features'] == ['Round_s1', 'Round_s2']


def _refused_fillets():
    upright, top = ((0, 0, 0), (0, 0, 1)), ((0, 0, 1), (4, 0, 1))
    far = ((4, 3, 0), (4, 3, 1))
    unread = _straight_edge(*upright)
    del unread.tangentiallyConnectedEdges
    no_vertex = _straight_edge(*upright)
    no_vertex.endVertex = None
    corner = NS(vertex=NS(geometry=pt(0, 0, 1)), distances=[.3])
    setback = dict(isRollingBallCorner=False, setbackVertices=[corner])
    return [
        ('shared vertex', [_variable_set(_straight_edge(*upright), .1, .2),
                           _constant_set([_straight_edge(*top)], .3)], {},
         'fillet edge sets 1 and 2 share a vertex'),
        ('shared by chain', [_constant_set([_straight_edge((0, 3, 0), (0, 3, 1), [_straight_edge(*top)])], .3),
                             _variable_set(_straight_edge(*upright), .1, .2)], dict(isTangentChain=True),
         'fillet edge sets 1 and 2 share a vertex'),
        ('variable chain', [_variable_set(_straight_edge(*upright, [_straight_edge(*top)]), .1, .2),
                            _constant_set([_straight_edge(*far)], .3)], dict(isTangentChain=True),
         'can only be proven along straight edges and arcs'),
        ('unread chain', [_constant_set([unread], .3), _variable_set(_straight_edge(*far), .1, .2)],
         dict(isTangentChain=True), "ConstantRadiusFilletEdgeSet 1: its tangent chain can't be read"),
        ('unknown chain', [_constant_set([_straight_edge(*upright, [_straight_edge(*top)])], .3),
                           _variable_set(_straight_edge(*far), .1, .2)], dict(isTangentChain=None),
         "ConstantRadiusFilletEdgeSet 1: Fusion doesn't say whether it follows its tangent chain"),
        ('unread vertex', [_constant_set([no_vertex], .3), _variable_set(_straight_edge(*far), .1, .2)], {},
         "ConstantRadiusFilletEdgeSet 1: the vertices of its edges can't be read"),
        ('setback, one set', [_variable_set(_straight_edge(*upright), .1, .2)], setback,
         'variable radius fillet with setback corners'),
        ('setback, two sets', [_variable_set(_straight_edge(*upright), .1, .2),
                               _constant_set([_straight_edge(*far)], .3)], setback,
         'setback fillet with several radius sets'),
        ('middle radius', [_variable_set(_straight_edge(*upright), .1, .2, midRadii=[fakes.param(.3)])], {},
         'radii: 1, positions: 0'),
        ('chord', [_constant_set([_straight_edge(*upright)], .3, isChordLength=True),
                   _constant_set([_straight_edge(*far)], .3)], {},
         'chord-length fillet: only one set of edges can be exported'),
    ]


@pytest.mark.parametrize('sets,options,message', [pytest.param(*case[1:], id=case[0]) for case in _refused_fillets()])
def test_fillet_sets_that_stay_refused(sets, options, message):
    entry = _fillet_model(sets, **options)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert entry['reason'].startswith('FilletFeature Round: ')
    assert message in entry['reason']


def _on_top_front(a, b, flip=False):
    """A straight edge at the top front of a block, from x = `a` to `b` in cm, between two flat faces.
    A flipped one runs the other way in Fusion."""
    ends = [(a, 0, 1), (b, 0, 1)]
    edge = _straight_edge(*(ends[::-1] if flip else ends))
    edge.geometry = obj('Line3D')
    edge.faces = [obj('BRepFace', geometry=obj('Plane'), evaluator=NS(
        getNormalAtPoint=lambda _p, n=normal: (True, pt(*n)))) for normal in ((0, 0, 1), (0, -1, 0))]
    return edge


def _in_one_chain(*edges):
    for edge in edges:
        edge.tangentiallyConnectedEdges = list(edges)
    return list(edges)


def _six_long(flips=()):
    """Three edges of 1, 2, and 3 cm in one line."""
    return _in_one_chain(*(_on_top_front(a, b, i in flips) for i, (a, b) in enumerate(((0, 1), (1, 3), (3, 6)))))


def _finished_round(radius, length=6):
    """The face of a round at the top front whose radius at the share s of the length is radius(s)."""
    def border(at):
        def strokes(_low, _high, _tolerance):
            return True, [pt(*at(i / 240)) for i in range(241)]
        return obj('BRepEdge', evaluator=NS(getParameterExtents=lambda: (True, 0, 1), getStrokes=strokes,
                                            getPointAtParameter=lambda s: (True, pt(*at(s)))))
    return obj('BRepFace', edges=[border(lambda s: (s * length, radius(s), 1)),
                                  border(lambda s: (s * length, 0, 1 - radius(s)))])


def _variable_round(picks, start, end, radius=None, *, chain=True, suppressed=False, ctx=None, **kw):
    """The entry of a variable fillet, proven from a finished round when `radius` gives one."""
    from extract.features import extract_fillet, settle_variable_fillets
    edge_set = obj('VariableRadiusFilletEdgeSet', edges=picks, startRadius=fakes.param(start),
                   endRadius=fakes.param(end), isTangentChain=chain, **kw)
    feature = obj('FilletFeature', edgeSets=[edge_set], faces=[_finished_round(radius)] if radius else [])
    entry = extract_fillet(feature, 'v', 'Round', suppressed, ctx)
    if '_law' in entry:
        settle_variable_fillets(feature, entry)
    return entry


def _between(**radii):
    return dict(midPositions=[fakes.param(v) for v in radii['at']], midRadii=[fakes.param(v) for v in radii['radii']])


FLIPS = [(), (0,), (1,), (2,), (0, 1, 2)]


@pytest.mark.parametrize('pick', [0, 1, 2])
@pytest.mark.parametrize('flips', FLIPS)
def test_a_changing_radius_runs_along_a_whole_straight_chain(flips, pick):
    # Which way Fusion runs one of the edges doesn't change where the radii are.
    edges = _six_long(flips)
    entry = _variable_round([edges[pick]], .1, .3, lambda s: .1 + .2 * s)
    assert entry['fillet_type'] == 'variable' and entry['tangent_chain'] is True
    assert entry['start'] == pytest.approx([0, 0, 10])
    assert entry['edge_sets'][0]['radius_mm'] == pytest.approx(1)
    assert entry['radius2_mm'] == pytest.approx(3)
    assert len(entry['edge_sets'][0]['edges']) == 1
    assert not {'mid', 'smooth', '_law'} & entry.keys()


@pytest.mark.parametrize('flips', FLIPS)
def test_the_radii_of_a_chain_start_from_the_end_that_the_round_shows(flips):
    entry = _variable_round(_six_long(flips), .1, .3, lambda s: .3 - .2 * s)
    assert entry['start'] == pytest.approx([60, 0, 10])
    assert (entry['edge_sets'][0]['radius_mm'], entry['radius2_mm']) == pytest.approx((1, 3))


def _peak(s):
    return .1 + .3 * s / .25 if s <= .25 else .4 - .2 * (s - .25) / .75


@pytest.mark.parametrize('backward', [False, True])
def test_radii_between_the_ends_keep_their_share_of_the_length(backward):
    entry = _variable_round(_six_long(), .1, .2, lambda s: _peak(1 - s if backward else s),
                            **_between(at=[.25], radii=[.4]))
    assert entry['start'] == pytest.approx([60 if backward else 0, 0, 10])
    assert entry['mid'] == [pytest.approx([.25, 4])]
    assert 'smooth' not in entry


def test_radii_between_the_ends_of_one_straight_edge():
    entry = _variable_round([_in_one_chain(_on_top_front(0, 6))[0]], .1, .2, _peak, **_between(at=[.25], radii=[.4]))
    assert entry['tangent_chain'] is False
    assert entry['mid'] == [pytest.approx([.25, 4])]


@pytest.mark.parametrize('flip', [False, True])
@pytest.mark.parametrize('radius,start', [
    (lambda s: .1 + .2 * s, 0), (lambda s: .3 - .2 * s, 60), (None, None)])
def test_the_round_of_a_single_edge_shows_its_start(flip, radius, start):
    entry = _variable_round([_in_one_chain(_on_top_front(0, 6, flip))[0]], .1, .3, radius)
    if start is None:  # no round shows it: the start vertex of the edge
        start = 60 if flip else 0
    assert entry['start'] == pytest.approx([start, 0, 10])
    assert (entry['edge_sets'][0]['radius_mm'], entry['radius2_mm']) == pytest.approx((1, 3))
    assert entry['tangent_chain'] is False and '_law' not in entry


def test_a_smooth_change_between_the_radii_is_told_from_a_straight_one():
    # Through 1, 4, and 1 mm at 0, 1/2, and 1: the slope is 0 in the middle, 6 and -6 mm at the ends.
    def smooth(s):
        u = min(s, 1 - s) * 2
        return .1 + .3 * (u + u * u - u ** 3)
    entry = _variable_round(_six_long(), .1, .1, smooth, **_between(at=[.5], radii=[.4]))
    assert entry['smooth'] is True
    assert entry['mid'] == [pytest.approx([.5, 4])]


def test_a_radius_of_0_goes_to_the_far_end():
    entry = _variable_round(_six_long(), 0, .3, lambda s: .1 * s / .25 if s <= .25 else .1 + .2 * (s - .25) / .75,
                            **_between(at=[.25], radii=[.1]))
    assert entry['start'] == pytest.approx([60, 0, 10])
    assert (entry['edge_sets'][0]['radius_mm'], entry['radius2_mm']) == pytest.approx((3, 0))
    assert entry['mid'] == [pytest.approx([.75, 1])]


def _closed_edges():
    corners = [(0, 0, 1), (4, 0, 1), (4, 3, 1), (0, 3, 1)]
    return _in_one_chain(*(_straight_edge(a, b) for a, b in zip(corners, corners[1:] + corners[:1])))


def test_one_radius_all_along_is_a_constant_round_on_any_edges():
    entry = _variable_round(_closed_edges(), .2, .2, **_between(at=[.5], radii=[.2]))
    assert entry['edge_sets'][0]['radius_mm'] == 2 and len(entry['edge_sets'][0]['edges']) == 4
    assert not {'fillet_type', 'radius2_mm', 'start', 'mid'} & entry.keys()


def _refused_chains():
    def curved_side():
        edges = _six_long()
        edges[1].faces[0].geometry = obj('Cylinder')
        return edges
    branch = _in_one_chain(_on_top_front(0, 1), _on_top_front(1, 3), _straight_edge((1, 0, 1), (1, 2, 1)))
    corner = [_on_top_front(0, 1), _straight_edge((1, 0, 1), (1, 2, 1))]
    corner[1].geometry = obj('Line3D')
    return [
        ('closed', _closed_edges(), {}, 'close on themselves'),
        ('branch', branch, {}, 'branch'),
        ('corner', corner, dict(chain=False), 'meet at a corner'),
        ('part of a chain', _six_long()[:2], dict(chain=False), 'only a part of their tangent chain'),
        ('curved side', curved_side(), {}, 'between two flat faces'),
        ('suppressed', _six_long(), dict(suppressed=True), 'the step is suppressed'),
        ('linked', _six_long(), dict(ctx=NS(read_only=True)), 'in a linked design'),
        ('no round', _six_long(), {}, "don't show its radii"),
        ('another round', _six_long(), dict(radius=lambda s: .1 + .2 * s * s), "SolidCraft's would have"),
        ('no position', _six_long(), _between(at=[], radii=[.3]), 'radii: 1, positions: 0'),
        ('position as a length', _six_long(), _between(at=[2.5], radii=[.3]), 'shares of the length'),
        ('0 between', _six_long(), _between(at=[.5], radii=[0]), 'a radius of 0 between the ends'),
    ]


@pytest.mark.parametrize('picks,options,message', [pytest.param(*case[1:], id=case[0]) for case in _refused_chains()])
def test_chains_that_stay_refused(picks, options, message):
    from extract.features import Unsupported
    with pytest.raises(Unsupported, match=message):
        _variable_round(picks, .1, .2, **options)


@pytest.mark.parametrize('picks,options,message', [
    pytest.param(*case[1:], id=case[0]) for case in _refused_chains() if case[0] in ('corner', 'curved side')])
def test_a_chain_that_nothing_proves_is_tried_from_both_ends(picks, options, message):
    from extract.features import guess_variable_fillets
    said = []
    ctx = NS(read_only=False, tries=lambda name, why: said.append(why) or True)
    entry = _variable_round(picks, .1, .2, ctx=ctx, **options)
    assert message in said[0]
    guess_variable_fillets(entry)
    assert '_guess' not in entry
    way, = entry['other_ways']
    turned, = way['steps']
    assert way['if_shape_differs'] and 'run another way' in way['note']
    assert (entry['edge_sets'][0]['radius_mm'], entry['radius2_mm']) == pytest.approx((1, 2))
    assert turned['start'] != entry['start'] and 'other_ways' not in turned


def _rail(at):
    """An edge of a face through the points at(0) to at(1), in cm."""
    return obj('BRepEdge', evaluator=NS(
        getParameterExtents=lambda: (True, 0, 1), getPointAtParameter=lambda s: (True, pt(*at(s))),
        getStrokes=lambda _low, _high, _tolerance: (True, [pt(*at(i / 720)) for i in range(721)])))


def _on_circle(degrees, radius=1.0, z=1.0, center=(0, 0)):
    a = math.radians(degrees)
    return center[0] + radius * math.cos(a), center[1] + radius * math.sin(a), z


def _rim(first, last, *, wall='Cylinder', lean=0.0, around=False, center=(0, 0), connected=()):
    """The arc of the top rim of a round part with a radius of 1 cm, from one angle to another in degrees,
    between the flat top and a wall whose normal leans up by `lean` degrees."""
    edge = _rail(lambda s: _on_circle(first + (last - first) * s, center=center))
    edge.pointOnEdge = pt(*_on_circle((first + last) / 2, center=center))
    edge.startVertex, edge.endVertex = (NS(geometry=pt(*_on_circle(a, center=center))) for a in (first, last))
    edge.geometry = obj('Arc3D', center=pt(*center, 1), normal=pt(0, 0, 1))
    up, out = math.sin(math.radians(lean)), math.cos(math.radians(lean))

    def outward(point):
        x, y = point.x - center[0], point.y - center[1]
        return True, pt(out * x / math.hypot(x, y), out * y / math.hypot(x, y), up)
    foot = _rail(lambda s: _on_circle(360 * s if around else first + (last - first) * s, z=0, center=center))
    edge.faces = [obj('BRepFace', geometry=obj('Plane'), evaluator=NS(getNormalAtPoint=lambda _p: (True, pt(0, 0, 1)))),
                  obj('BRepFace', geometry=obj(wall), edges=[edge, foot], evaluator=NS(getNormalAtPoint=outward))]
    edge.tangentiallyConnectedEdges = [edge, *connected]
    return edge


def _rim_round(first, last, radius, reach=1.0, down=(0, 1.0), center=(0, 0)):
    """The round of such a rim, whose radius (cm) at the share s of the length is radius(s). Its borders are
    `reach` times the radius from the edge: inward on the top, and along `down` (outward, downward) on the wall."""
    def angle(s):
        return first + (last - first) * s

    def on_wall(s):
        far = reach * radius(s)
        return _on_circle(angle(s), 1 + down[0] * far, 1 - down[1] * far, center)
    return obj('BRepFace', edges=[
        _rail(lambda s: _on_circle(angle(s), 1 - reach * radius(s), center=center)), _rail(on_wall)])


def _prove(picks, faces, start, end, **kw):
    """The entry of a variable fillet with these finished faces, the notes, and the context."""
    from extract.common import Context
    from extract.features import extract_fillet, settle_variable_fillets
    feature = obj('FilletFeature', faces=faces, edgeSets=[obj(
        'VariableRadiusFilletEdgeSet', edges=picks, startRadius=fakes.param(start), endRadius=fakes.param(end),
        **{'isTangentChain': False, **kw})])
    ctx = Context()
    entry = extract_fillet(feature, 'v', 'Round', False, ctx)
    return entry, settle_variable_fillets(feature, entry), ctx


def test_a_place_on_an_arc_is_a_share_of_its_length():
    # 90 degrees with a radius of 10 mm, from 1 to 3 mm: at 30 degrees it is 1 + 2 * 30 / 90 = 1.6667 mm.
    from extract import features
    edge = _rim(0, 90)
    [[arc]] = features._open_chains([edge])
    arc.read_sides()
    assert arc.length == pytest.approx(5 * math.pi)
    assert arc.at(1 / 3)[0] == pytest.approx([10 * math.sqrt(3) / 2, 5, 10])
    borders = [features._edge_line(rail)[0] for rail in _rim_round(0, 90, lambda s: .1 + .2 * s).edges]
    assert features._measured_radius(arc, 1 / 3, 1, borders) == pytest.approx(5 / 3, abs=1e-4)
    assert features._measured_radius(arc, 1 / 3, -1, borders) is None
    low, high = features._solidcraft_positions([arc], 0, 1 / 3, False)
    assert features._radius_at([(0, 1), (1, 3)], low, False) == pytest.approx(5 / 3)
    assert low == pytest.approx(high)


@pytest.mark.parametrize('backward', [False, True])
@pytest.mark.parametrize('first,last', [(0, 90), (90, 0), (300, 420)])
def test_a_changing_radius_along_an_arc_beside_a_round_wall(first, last, backward):
    entry, notes, _ctx = _prove([_rim(first, last)], [
        _rim_round(first, last, lambda s: .1 + .2 * (1 - s if backward else s))], .1, .3)
    assert entry['fillet_type'] == 'variable' and entry['tangent_chain'] is False
    assert entry['start'] == pytest.approx([10 * v for v in _on_circle(last if backward else first)])
    assert (entry['edge_sets'][0]['radius_mm'], entry['radius2_mm']) == pytest.approx((1, 3))
    assert not {'mid', 'smooth', '_law'} & entry.keys()
    assert notes == ['Info: Round: its radius changes along an arc, which needs SolidCraft 0.69 or newer. '
                     'An older one puts the radii in slightly different places']


def test_a_changing_radius_along_an_arc_beside_a_cone():
    # The wall's normal leans up by 30 degrees, so the two normals are 60 degrees apart. The ball touches both
    # faces r * tan(30) from the edge, and the wall runs down and outward: sin(30) out, cos(30) down.
    entry, _notes, _ctx = _prove([_rim(0, 90, wall='Cone', lean=30)], [_rim_round(
        0, 90, lambda s: .1 + .2 * s, reach=math.tan(math.radians(30)), down=(.5, math.sqrt(3) / 2))], .1, .3)
    assert entry['start'] == pytest.approx([10, 0, 10])
    assert (entry['edge_sets'][0]['radius_mm'], entry['radius2_mm']) == pytest.approx((1, 3))


def test_a_smooth_change_between_the_ends_of_an_arc():
    # As on a straight edge: through 1, 4, and 1 mm, without a sharp change.
    def smooth(s):
        u = min(s, 1 - s) * 2
        return .1 + .3 * (u + u * u - u ** 3)
    entry, _notes, _ctx = _prove([_rim(0, 90)], [_rim_round(0, 90, smooth)], .1, .1, **_between(at=[.5], radii=[.4]))
    assert entry['smooth'] is True and entry['mid'] == [pytest.approx([.5, 4])]


def test_a_radius_between_the_ends_that_changes_nothing_is_left_out():
    entry, _notes, _ctx = _prove([_rim(0, 90)], [_rim_round(0, 90, lambda s: .1 + .2 * s)], .1, .3,
                                 **_between(at=[.25], radii=[.15]))
    assert 'mid' not in entry and entry['radius2_mm'] == pytest.approx(3)


def _line_and_arc():
    """10 mm straight to the corner of a plate, then a quarter of a circle with a radius of 10 mm."""
    arc = _rim(270, 360, center=(1, 1))
    line = _on_top_front(0, 1)
    return _in_one_chain(line, arc)


def test_the_share_of_an_arc_in_a_chain_is_only_known_roughly():
    # By length, the arc begins at 10 / (10 + 15.708) = 0.38898. As one piece in SolidCraft, it counts as
    # 10 * sqrt(2) = 14.142 mm, so it begins at 10 / 24.142 = 0.41421. Both are possible places.
    from extract import features
    [chain] = features._open_chains(_line_and_arc())
    assert features._solidcraft_positions(chain, 0, 1, False) == pytest.approx((.38898, .38898), abs=1e-5)
    low, high = features._solidcraft_positions(chain, 0, 1, True)
    assert low < .38898 < .41421 < high


def test_a_chain_with_an_arc_is_refused_with_the_place_and_the_radii():
    from extract.features import Unsupported
    total = 10 + 5 * math.pi

    def radius(length):
        return .1 + .2 * length / total
    faces = [_finished_round(lambda s: radius(10 * s), length=1),
             _rim_round(270, 360, lambda s: radius(10 + 5 * math.pi * s), center=(1, 1))]
    with pytest.raises(Unsupported, match=r'at \(.*\), the finished round in Fusion has a radius of .* mm, and '
                                          r"SolidCraft's is only known to be from .* to .* mm: it gives each edge of"):
        _prove(_line_and_arc(), faces, .1, .3)


def test_a_chain_with_an_arc_whose_radius_hardly_changes_is_exported():
    # The place of the arc doesn't matter when the radius changes by only 0.001 mm in all.
    faces = [_finished_round(lambda s: .1 + .0001 * s * 10 / 25.708, length=1),
             _rim_round(270, 360, lambda s: .1 + .0001 * (10 + 15.708 * s) / 25.708, center=(1, 1))]
    entry, notes, _ctx = _prove(_line_and_arc(), faces, .1, .1001)
    assert entry['tangent_chain'] is True and entry['start'] == pytest.approx([0, 0, 10])
    assert len(notes) == 1


@pytest.mark.parametrize('first,last,options,radius,between,message', [
    # At 1/4 the straight change gives 1.5 mm, and this round has 1 + 2 / 16 = 1.125 mm there.
    pytest.param(0, 90, {}, lambda s: .1 + .2 * s * s, {}, "SolidCraft's would have", id='another round'),
    pytest.param(0, 90, {}, lambda s: _peak(s), _between(at=[.25], radii=[.4]), 'sharp change of the radius on an arc',
                 id='sharp change'),
    pytest.param(0, 90, dict(around=True), lambda s: .1 + .2 * s, {}, 'goes all the way around', id='full wall'),
    pytest.param(0, 270, {}, lambda s: .1 + .2 * s, {}, 'goes all the way around', id='three quarters'),
    pytest.param(0, 90, dict(wall='Sphere'), lambda s: .1 + .2 * s, {}, 'flat, cylindrical, and conical faces',
                 id='sphere')])
def test_arcs_that_stay_refused(first, last, options, radius, between, message):
    from extract.features import Unsupported
    end = .2 if between else .3
    with pytest.raises(Unsupported, match=message):
        _prove([_rim(first, last, **options)], [_rim_round(first, last, radius)], .1, end, **between)


def test_a_curve_that_is_no_arc_is_refused():
    from extract.features import Unsupported
    edge = _on_top_front(0, 6)
    edge.geometry = obj('NurbsCurve3D')
    with pytest.raises(Unsupported, match='along straight edges and arcs'):
        _prove([edge], [_finished_round(lambda s: .1 + .2 * s)], .1, .3)


def test_separate_chains_in_one_set_are_one_step_each():
    # The arc is on another part of the body, and its radii run the other way.
    picks = [_on_top_front(0, 6), _rim(0, 90, center=(20, 20))]
    faces = [_finished_round(lambda s: .1 + .2 * s), _rim_round(0, 90, lambda s: .3 - .2 * s, center=(20, 20))]
    entry, notes, ctx = _prove(picks, faces, .1, .3)
    [other] = entry['_more_steps']
    assert (entry['name'], other['name']) == ('Round_s1', 'Round_s2') == tuple(ctx.split_steps['Round'])
    assert entry['start'] == pytest.approx([0, 0, 10]) and other['start'] == pytest.approx([200, 210, 10])
    for step in (entry, other):
        assert step['tangent_chain'] is False and '_law' not in step
        assert (step['edge_sets'][0]['radius_mm'], step['radius2_mm']) == pytest.approx((1, 3))
    assert len(notes) == 1 and notes[0].startswith('Info: Round_s2: ')


def test_one_chain_that_shows_no_round_refuses_the_whole_set():
    from extract.features import Unsupported
    with pytest.raises(Unsupported, match="don't show its radii at"):
        _prove([_on_top_front(0, 6), _on_top_front(8, 9)], [_finished_round(lambda s: .1 + .2 * s)], .1, .3)


def test_a_chain_beside_a_constant_set_is_a_step_of_its_own():
    from extract.common import Context
    from extract.features import extract_fillet, settle_variable_fillets
    feature = obj('FilletFeature', faces=[_finished_round(lambda s: .3 - .2 * s)], edgeSets=[
        _constant_set([_straight_edge((0, 3, 0), (0, 3, 1))], .3, isTangentChain=False),
        obj('VariableRadiusFilletEdgeSet', edges=_six_long((1,))[:1], startRadius=fakes.param(.1),
            endRadius=fakes.param(.3), isTangentChain=True)])
    entry = extract_fillet(feature, 'v', 'Round', False, Context())
    settle_variable_fillets(feature, entry)
    [chain] = entry['_more_steps']
    assert entry['tangent_chain'] is False and 'fillet_type' not in entry
    assert chain['tangent_chain'] is True and chain['start'] == pytest.approx([60, 0, 10])
    assert '_law' not in chain


def test_the_timeline_reader_proves_a_chain_after_its_step():
    holder = []

    class Fillet(NS):
        @property
        def faces(self):
            return [_finished_round(lambda s: .3 - .2 * s)] if holder[0].timeline.markerPosition == 3 else []
    fillet = Fillet(objectType='adsk::fusion::FilletFeature', entityToken='round', name='Round', edgeSets=[
        obj('VariableRadiusFilletEdgeSet', edges=_six_long(), startRadius=fakes.param(.1), endRadius=fakes.param(.3),
            isTangentChain=True)])
    holder.append(box_design([fakes.timeline_object(fillet, 'Round')])[0])
    model = extract_design(fakes.fake_app(), holder[0])
    validate(model)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'fillet' and entry['start'] == pytest.approx([60, 0, 10])
    assert not [key for key in entry if key.startswith('_')]


def _chamfer_edge_set(kind, attrs, order, flipped=None):
    """A box's top edge, running along the top or the side face (`order`: 'top_first' or 'side_first').

    Fusion lists the two faces in an order that means nothing here, so they come back reversed."""
    top = obj('BRepFace', evaluator=NS(getNormalAtPoint=lambda p: (True, pt(0, 0, 1))))
    side = obj('BRepFace', evaluator=NS(getNormalAtPoint=lambda p: (True, pt(0, -1, 0))))
    first, second = (top, side) if order == 'top_first' else (side, top)
    edge = obj('BRepEdge', pointOnEdge=pt(2, 0, 1), faces=[second, first],
               coEdges=[NS(isOpposedToEdge=True, loop=NS(face=second)), NS(isOpposedToEdge=False, loop=NS(face=first))])
    es = obj(kind, distanceOne=0.1, edges=[edge], **attrs)
    if flipped is not None:
        es.isFlipped = flipped
    return es


@pytest.mark.parametrize('kind,attrs,key,expected', [
    ('TwoDistancesChamferEdgeSet', {'distanceTwo': 0.2}, 'distance2_mm', 2),
    ('DistanceAndAngleChamferEdgeSet', {'angle': math.pi/4}, 'angle_deg', 45),
])
@pytest.mark.parametrize('order,flipped,reference_flip', [
    # Distance one is on the face whose boundary runs along the edge; isFlipped moves it to the other face.
    # SolidCraft's flip=false puts it on the face that faces up most (the top).
    ('top_first', None, False),
    ('top_first', False, False),
    ('top_first', True, True),
    ('side_first', None, True),
    ('side_first', True, False),
])
def test_asymmetric_chamfer_face_order(kind, attrs, key, expected, order, flipped, reference_flip):
    from extract.features import extract_chamfer
    es = _chamfer_edge_set(kind, attrs, order, flipped)
    result = extract_chamfer(NS(edgeSets=[es]), 'c', 'Chamfer', False, None)
    assert result['reference_flip'] is reference_flip
    assert result['distance_mm'] == pytest.approx(1)
    assert result[key] == pytest.approx(expected)


def test_asymmetric_chamfer_validates_against_shared_model():
    for kind, attrs in (('TwoDistancesChamferEdgeSet', {'distanceTwo': 0.2}),
                        ('DistanceAndAngleChamferEdgeSet', {'angle': math.pi/6})):
        feature = obj('ChamferFeature', edgeSets=[_chamfer_edge_set(kind, attrs, 'side_first', True)])
        design, _ = box_design([fakes.timeline_object(feature, 'Chamfer')])
        model = extract_design(fakes.fake_app(), design)
        entry = model['timeline'][-1]
        assert entry['kind'] == 'chamfer'
        assert entry['reference_flip'] is False
        validate(model)


@pytest.mark.parametrize('kind,attrs,match', [
    ('TwoDistancesChamferEdgeSet', {'distanceTwo': 0}, 'second distance'),
    ('DistanceAndAngleChamferEdgeSet', {'angle': 0}, 'angle'),
    ('DistanceAndAngleChamferEdgeSet', {'angle': math.pi}, 'angle'),
])
def test_asymmetric_chamfer_refuses_bad_sizes(kind, attrs, match):
    from extract.features import extract_chamfer, Unsupported
    es = _chamfer_edge_set(kind, attrs, 'top_first')
    with pytest.raises(Unsupported, match=match):
        extract_chamfer(NS(edgeSets=[es]), 'c', 'Chamfer', False, None)


def test_asymmetric_chamfer_refuses_ties_and_mixed_sides():
    from extract.features import extract_chamfer, Unsupported
    es = _chamfer_edge_set('TwoDistancesChamferEdgeSet', {'distanceTwo': 0.2}, 'top_first')
    other = _chamfer_edge_set('TwoDistancesChamferEdgeSet', {'distanceTwo': 0.2}, 'side_first').edges[0]
    es.edges.append(other)
    with pytest.raises(Unsupported, match='different edges need the first chamfer size on opposite sides'):
        extract_chamfer(NS(edgeSets=[es]), 'c', 'Chamfer', False, None)
    vertical = obj('BRepFace', evaluator=NS(getNormalAtPoint=lambda p: (True, pt(1, 0, 0))))
    vertical2 = obj('BRepFace', evaluator=NS(getNormalAtPoint=lambda p: (True, pt(0, 1, 0))))
    es.edges = [obj('BRepEdge', pointOnEdge=pt(0, 0, 0), coEdges=[
        NS(isOpposedToEdge=False, loop=NS(face=vertical)), NS(isOpposedToEdge=True, loop=NS(face=vertical2))])]
    with pytest.raises(Unsupported, match='the side that gets the first chamfer size is uncertain'):
        extract_chamfer(NS(edgeSets=[es]), 'c', 'Chamfer', False, None)


def test_press_pull_resolved_offset():
    from extract.features import extract_press_pull
    face = obj('BRepFace', pointOnFace=pt(2,0,1))
    feature = NS(resolvedFeature=obj('OffsetFacesFeature', faces=[face], distance=-0.1))
    assert extract_press_pull(feature, 'p', 'Press', False, None)['distance_mm'] == -1


@pytest.mark.parametrize('axis', [NS(origin=pt(1, 2, 3), direction=pt(0, 0, 1)),
                                  obj('BRepEdge', geometry=fakes.straight((1, 2, 3), (1, 2, 5))),
                                  obj('SketchLine', worldGeometry=fakes.straight((1, 2, 3), (1, 2, 5)))])
def test_native_coil_evaluated_axis_and_units(axis):
    from extract.common import Context
    from extract.features import extract_coil
    feature = obj('CoilFeature', taperAngle=0, section='circular', sectionPosition='center',
                  axis=axis,
                  diameter=2, sectionSize=.2, pitch=.5, revolutions=3,
                  isClockwise=True, isDirectionFlipped=False, startAngle=math.pi / 2, operation=3)
    entry = extract_coil(feature, 'coil', 'Coil', False, Context())
    assert entry['kind'] == 'coil_native'
    assert entry['parameters']['base'] == [10, 20, 30]
    assert entry['parameters']['axis'] == [0, 0, 1]
    assert entry['parameters']['start_angle'] == 90
    assert entry['parameters']['pitch'] == 5


def test_setback_equal_distances_and_unequal_refusal():
    from extract.common import Context
    from extract.features import extract_fillet, Unsupported
    corner = NS(vertex=NS(geometry=pt(0, 0, 0)), distances=[.3, .3, .3])
    edge = NS(pointOnEdge=pt(0, 0, 1))
    feature = obj('FilletFeature', isRollingBallCorner=False, setbackVertices=[corner],
                  edgeSets=[obj('ConstantRadiusFilletEdgeSet', radius=.1, edges=[edge])])
    entry = extract_fillet(feature, 'f', 'Fillet', False, Context())
    assert entry['setbacks'] == [dict(vertex=[0, 0, 0], distance=3)]
    corner.distances = [.3, .4, .3]
    with pytest.raises(Unsupported, match='unequal per-edge'):
        extract_fillet(feature, 'f', 'Fillet', False, Context())


def test_loft_chain_preserves_order_and_refuses_unmapped():
    from extract.common import Context, token
    from extract.features import _loft_chain, Unsupported
    ctx = Context()
    sketch = NS()
    curves = [NS(parentSketch=sketch), NS(parentSketch=sketch)]
    ctx.sketch_ids[token(sketch)] = 's'
    for i, curve in enumerate(curves):
        ctx.entity_ids[token(curve)] = str(i)
    ctx.sketch_entries['s'] = dict(id='s', plane=dict(origin=[0, 0, 0], x_dir=[1, 0, 0], y_dir=[0, 1, 0]),
                                   lines=[dict(id=str(i), start=[i * 10, 0], end=[(i + 1) * 10, 0]) for i in range(2)])
    assert _loft_chain(curves, ctx) == dict(sketch='s', curves=['0', '1'])
    ctx.entity_ids.clear()
    with pytest.raises(Unsupported, match='loft guide rail or center line: its sketch curves were not exported'):
        _loft_chain(curves, ctx)


def test_rule_fillet_resolved_edges_disable_tangent_expansion():
    edge = obj('BRepEdge', pointOnEdge=pt(1, 0, 1))
    feature = obj('RuleFilletFeature', edgeSets=[obj('ConstantRadiusFilletEdgeSet',
                  edges=[edge], radius=fakes.param(0.1))])
    design, _ = box_design([fakes.timeline_object(feature, 'RuleRound')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'fillet'
    assert entry['tangent_chain'] is False
    assert entry['edge_sets'] == [{'radius_mm': 1, 'edges': [{'point': [10, 0, 10]}]}]
    validate(model)


@pytest.mark.parametrize('thickness,symmetric', [(0.2, False), (-0.2, False), (0.4, True)])
def test_thicken_whole_surface(thickness, symmetric):
    surface = obj('BRepBody', name='Surface1', isSolid=False)
    feature = obj('ThickenFeature', inputFaces=[surface], thickness=fakes.param(thickness),
                  isSymmetric=symmetric, operation=0 if symmetric else 3)
    design, _ = box_design([fakes.timeline_object(feature, 'Thicken1')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'thicken'
    assert entry['surface_bodies'] == ['Surface1']
    # No body of its own shows how thick it is. Fusion's one value is that of each side, not the whole.
    assert entry['thickness_mm'] == thickness * (20 if symmetric else 10)
    assert entry['symmetric'] == symmetric
    validate(model)


def test_thicken_partial_surface_refuses_by_name():
    surface = obj('BRepBody', name='Surface1', isSolid=False)
    face = obj('BRepFace', body=surface)
    surface.faces = [face, obj('BRepFace', body=surface)]
    feature = obj('ThickenFeature', inputFaces=[face], thickness=fakes.param(0.2))
    design, _ = box_design([fakes.timeline_object(feature, 'PartialThicken')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert 'PartialThicken' in entry['reason'] and 'several picked faces' in entry['reason']


def test_thicken_single_face_copies_exact_selection():
    body = obj('BRepBody', name='Body1', isSolid=True)
    face = obj('BRepFace', body=body, pointOnFace=pt(2, 1.5, 1))
    feature = obj('ThickenFeature', inputFaces=[face], thickness=fakes.param(0.2),
                  isSymmetric=False, operation=3)
    design, _ = box_design([fakes.timeline_object(feature, 'FaceThicken')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'thicken'
    assert entry['source_faces'] == [{'body': 'Body1', 'point': [20, 15, 10],
                                      'body_name': 't3_thicken_surface'}]
    assert entry['surface_bodies'] == ['t3_thicken_surface']
    assert entry['remove_source_faces'] is True
    validate(model)


@pytest.mark.parametrize("degrees", [-1440, -90, 0, 90, 1440])
def test_sweep_twist_in_degrees(degrees):
    from extract.common import Context, token
    from extract.features import extract_sweep
    sketch = fakes.box_sketch()
    ctx = Context()
    ctx.sketch_ids[token(sketch)] = "profile"
    profile = fakes.profile_for(sketch)
    for loop in profile.profileLoops:
        for pc in loop.profileCurves:
            ctx.entity_ids[token(pc.sketchEntity)] = "edge"
    curve = obj("SketchLine", parentSketch=sketch)
    ctx.entity_ids[token(curve)] = "path"
    ctx.sketch_entries["profile"] = dict(id="profile", plane=dict(origin=[0, 0, 0], x_dir=[1, 0, 0], y_dir=[0, 1, 0]),
                                          lines=[dict(id="path", start=[0, 0], end=[10, 0])])
    feature = obj("SweepFeature", profile=profile, path=[NS(entity=curve)],
                  orientation=0, operation=3, twistAngle=fakes.param(math.radians(degrees)))
    assert extract_sweep(feature, "s", "Twist", False, ctx)["twist_deg"] == pytest.approx(degrees)


def test_revolve_full_extent_overrides_inactive_angles():
    design, sketch = box_design()
    design.timeline.item(1).entity = obj("RevolveFeature", operation=3,
        profile=fakes.profile_for(sketch), axis=sketch.sketchCurves.sketchLines[0],
        angleOne=fakes.param(math.pi / 2), angleTwo=fakes.param(math.pi / 4),
        extentDefinition=obj("FullExtentDefinition"))
    entry = extract_design(fakes.fake_app(), design)["timeline"][1]
    assert entry["angle_deg"] == 360
    assert entry["angle2_deg"] == 0


def test_revolve_unknown_extent_refused_even_with_angle():
    design, sketch = box_design()
    design.timeline.item(1).entity = obj("RevolveFeature", operation=3,
        profile=fakes.profile_for(sketch), axis=sketch.sketchCurves.sketchLines[0],
        angleOne=fakes.param(math.pi / 2), extentDefinition=obj("MysteryExtentDefinition"))
    model = extract_design(fakes.fake_app(), design)
    assert "MysteryExtentDefinition" in str(model["warnings"])


def _vertex(x, y, z, edges=None):
    return NS(geometry=pt(x, y, z), edges=edges if edges is not None else [])


def _edge_of(a, b, faces=None, normal=(0, 1, 0)):
    start, end = _vertex(*a), _vertex(*b)
    mid = pt(*[(p + q) / 2 for p, q in zip(a, b)])
    wall = NS(area=2.0, evaluator=NS(getNormalAtPoint=lambda point: (True, pt(*normal))))
    top = NS(area=60.0, evaluator=NS(getNormalAtPoint=lambda point: (True, pt(0, 0, 1))))
    return obj('BRepEdge', pointOnEdge=mid, startVertex=start, endVertex=end, faces=faces or [wall, top])


def _plate_edge(y=6.0, relieved=True):
    """The edge of a 10 x 6 plate at y, with free corners when relieved is true."""
    edge = _edge_of((0, y, 0.2), (10, y, 0.2))
    inward = 0.0 if y > 3 else 6.0
    for vertex, x in ((edge.startVertex, 0), (edge.endVertex, 10)):
        side = _edge_of((x, y, 0.2), (x, inward, 0.2))
        down = _edge_of((x, y, 0.2), (x, y, 0.0))
        vertex.edges = [edge, side, down]
    return edge


def _edge_definition(edge, width=0):
    return NS(edge=edge, widthType=width)


def _rule(**change):
    attrs = dict(thickness=fakes.param(0.2), bendRadius=fakes.param(0.1), kFactor=0.44, reliefShape=1)
    attrs.update(change)
    return NS(**attrs)


def _override(on=False, **attrs):
    return NS(isOverridden=on, **attrs)


def _flange(edge_definitions=None, **change):
    edges = edge_definitions if edge_definitions is not None else [_edge_definition(_plate_edge())]
    if 'edge_definitions' in change:
        edges = change.pop('edge_definitions')
    definition = NS(edgeDefinitions=edges, distance=fakes.param(2.0), angle=fakes.param(math.pi / 2),
                    heightDatumType=1, bendPositionType=2, isFlipped=False, extentType=0)
    feature_attrs = dict(definitionType=1, definition=definition,
                         parentComponent=NS(activeSheetMetalRule=_rule()),
                         bendRadiusOverride=_override(), bendReliefOverride=_override(),
                         twoBendCornerOverride=_override(), threeBendCornerOverride=_override())
    for key, value in change.items():
        if key in definition.__dict__:
            setattr(definition, key, value)
        else:
            feature_attrs[key] = value
    return obj('FlangeFeature', **feature_attrs)


def _flange_entry(feature):
    design, _ = box_design([fakes.timeline_object(feature, 'Flange1')])
    return extract_design(fakes.fake_app(), design)['timeline'][-1]


def test_sheet_flange_maps_to_shared_kind():
    entry = _flange_entry(_flange())
    assert entry['kind'] == 'sheet_flange'
    p = entry['parameters']
    assert (p['type'], p['height'], p['radius'], p['edges']) == ('edge', 20, 1, [[50, 60, 2]])
    assert abs(p['angle'] - 90) < 1e-9
    assert (p['position'], p['height_from'], p['flip'], p['bend_relief_shape']) == ('inside', 'outer', False, 'tear')


def test_sheet_flange_start_edge_inner_datum_flipped_override_radius():
    entry = _flange_entry(_flange(bendPositionType=3, heightDatumType=0, isFlipped=True,
                                  bendRadiusOverride=_override(True, bendRadius=fakes.param(0.3))))
    p = entry['parameters']
    assert (p['position'], p['height_from'], p['flip'], p['radius']) == ('outside', 'inner', True, 3)


def test_sheet_flange_on_opposite_edges():
    entry = _flange_entry(_flange([_edge_definition(_plate_edge(6.0)), _edge_definition(_plate_edge(0.0))]))
    assert entry['kind'] == 'sheet_flange' and len(entry['parameters']['edges']) == 2


def test_sheet_flange_other_relief_shape_is_kept_at_free_corners():
    entry = _flange_entry(_flange(parentComponent=NS(activeSheetMetalRule=_rule(reliefShape=2))))
    assert entry['kind'] == 'sheet_flange'


def test_sheet_flange_relief_shape_override_refused_where_sheet_runs_on():
    edge = _plate_edge()
    # A concave end: the neighbouring edge leaves along the flange's own side.
    edge.startVertex.edges[1] = _edge_of((0, 6, 0.2), (0, 9, 0.2))
    entry = _flange_entry(_flange([_edge_definition(edge)], bendReliefOverride=_override(True, shape=0)))
    assert entry['kind'] == 'unsupported' and 'bend relief Straight' in entry['reason']


def test_flange_bend_position_outside_maps_to_material_outside():
    entry = _flange_entry(_flange(bendPositionType=1))
    assert entry['kind'] == 'sheet_flange'
    assert entry['parameters']['position'] == 'material_outside'


@pytest.mark.parametrize('change, reason', [
    ({'bendPositionType': 4}, 'Flange1: bend position Tangent to Side is not supported yet'),
    ({'bendPositionType': 0}, 'Flange1: bend position Legacy is not supported yet'),
    ({'bendPositionType': 9}, 'Flange1: bend position 9 is not supported yet'),
    ({'heightDatumType': 7}, 'height datum'),
    ({'extentType': 1}, 'up to an object'),
    ({'edge_definitions': []}, 'no resolved flange edges'),
    ({'distance': fakes.param(0)}, 'invalid height or angle'),
    ({'edge_definitions': [_edge_definition(_plate_edge(), 1)]}, 'symmetric width'),
    ({'edge_definitions': [_edge_definition(_plate_edge(), 7)]}, 'flange width type 7'),
    ({'edge_definitions': [_edge_definition(_plate_edge(), 2)]}, 'two-sided width'),
    ({'edge_definitions': [_edge_definition(_plate_edge(), 3)]}, 'bend faces do not give one stretch'),
    ({'threeBendCornerOverride': _override(True)}, 'three-bend corner override'),
    ({'bendReliefOverride': _override(True, shape=2)}, None),
    ({'parentComponent': NS(activeSheetMetalRule=None)}, 'rule bend radius is unavailable'),
])
def test_sheet_flange_refuses_unmapped_options(change, reason):
    feature = _flange(**change)
    entry = _flange_entry(feature)
    if reason is None:
        assert entry['kind'] == 'sheet_flange'  # free corners: the shape cannot change the body
        return
    assert entry['kind'] == 'unsupported'
    assert 'FlangeFeature' in entry['reason'] and reason in entry['reason']


def _corner_flange(shape=3, placement=0, **changes):
    left = _edge_of((0, 6, 0.2), (10, 6, 0.2))
    right = _edge_of((10, 6, 0.2), (10, 0, 0.2))
    feature = _flange([_edge_definition(left), _edge_definition(right)],
                      parentComponent=NS(activeSheetMetalRule=_rule(
                          gap=fakes.param(.07), twoBendReliefShape=shape,
                          twoBendReliefSize=fakes.param(.4), twoBendReliefPlacement=placement)),
                      **changes)
    feature.definition.isMiteredCorners = True
    return feature


def test_sheet_flange_corner_rule():
    entry = _flange_entry(_corner_flange())
    assert entry['kind'] == 'sheet_flange'
    assert entry['parameters']['corner_relief_shape'] == 'notch'
    assert entry['parameters']['corner_relief'] == 3
    assert entry['relief_rule']['gap'] == pytest.approx(.7)


@pytest.mark.parametrize('shape, reason', [
    (0, 'round relief placement 0'),
    (2, 'tear relief shape 2 is not supported yet')])
@pytest.mark.parametrize('override', [False, True])
def test_sheet_flange_corner_round_and_tear_refused(shape, reason, override):
    feature = _corner_flange(shape)
    if override:
        feature.twoBendCornerOverride = _override(True, shape=shape, size=fakes.param(.6),
                                                  placement=0)
    entry = _flange_entry(feature)
    assert entry['kind'] == 'unsupported'
    assert entry['name'] in entry['reason'] and reason in entry['reason']


@pytest.mark.parametrize('shape, placement, reason', [
    (1, 0, 'square relief placement 0 (No)'), (3, 1, 'placement 1'),
    (0, 2, 'round relief placement 2 (Tangent)'), (0, 3, 'round relief placement 3 (Vertex)'),
    (2, 2, 'placement 2')])
def test_sheet_flange_corner_refusal(shape, placement, reason):
    entry = _flange_entry(_corner_flange(shape, placement))
    assert entry['kind'] == 'unsupported' and reason in entry['reason']


@pytest.mark.parametrize('shape, label', [(1, 'square'), (3, 'trim-to-bend')])
def test_sheet_flange_corner_unverified_override(shape, label):
    feature = _corner_flange(twoBendCornerOverride=_override(
        True, shape=shape, size=fakes.param(.8), placement=0))
    entry = _flange_entry(feature)
    assert entry['kind'] == 'unsupported'
    assert f'shape {shape} ({label})' in entry['reason']
    assert 'exact relief cut geometry has not been verified' in entry['reason']


@pytest.mark.parametrize('miter', [False, None])
def test_sheet_flange_corner_requires_miter(miter):
    feature = _corner_flange()
    feature.definition.isMiteredCorners = miter
    entry = _flange_entry(feature)
    assert entry['kind'] == 'unsupported' and f'mitered corner setting {miter} is not supported' in entry['reason']


@pytest.mark.parametrize('member, value, reason', [
    ('gap', None, 'gap None'), ('gap', fakes.param(-.1), 'gap -1'),
    ('twoBendReliefPlacement', None, 'placement None'),
    ('twoBendReliefShape', None, 'shape None'),
    ('thickness', fakes.param(0), 'thickness 0'),
    ('kFactor', 2, 'K-factor 2 is missing or outside the accepted range'),
])
def test_sheet_flange_corner_missing_or_invalid_rule(member, value, reason):
    feature = _corner_flange()
    setattr(feature.parentComponent.activeSheetMetalRule, member, value)
    entry = _flange_entry(feature)
    assert entry['kind'] == 'unsupported' and reason in entry['reason']


@pytest.mark.parametrize('attribute, label', [
    ('twoBendCornerOverride', 'two-bend corner'),
    ('threeBendCornerOverride', 'three-bend corner'),
])
@pytest.mark.parametrize('on_definition', [False, True])
@pytest.mark.parametrize('state', ['active', 'unavailable', 'inactive'])
def test_sheet_flange_corner_override_state(attribute, label, on_definition, state):
    feature = _flange()
    owner = feature.definition if on_definition else feature
    setattr(owner, attribute, NS() if state == 'unavailable' else _override(state == 'active'))
    entry = _flange_entry(feature)
    if state == 'inactive' or (attribute == 'twoBendCornerOverride' and state == 'active'):
        assert entry['kind'] == 'sheet_flange'
    else:
        assert entry['kind'] == 'unsupported'
        assert label + ' override' in entry['reason']
        if state == 'unavailable':
            assert 'state is unavailable' in entry['reason']
        else:
            assert 'corner relief shape and size' in entry['reason']
            assert 'its corner relief shape and size cannot be reproduced exactly' in entry['reason']


def test_contour_flange_is_refused_by_name():
    entry = _flange_entry(_flange(definitionType=3))
    assert entry['kind'] == 'unsupported' and 'contour flange' in entry['reason']


def _base_flange(side=0, **change):
    sketch = fakes.box_sketch('sk2')
    definition = NS(profiles=[fakes.profile_for(sketch)], orientation=side)
    attrs = dict(definitionType=2, definition=definition, bodies=[NS(name='Plate')], parentComponent=NS(activeSheetMetalRule=_rule()),
                 bendRadiusOverride=_override())
    attrs.update(change)
    return sketch, obj('FlangeFeature', **attrs)


@pytest.mark.parametrize('side, flip', [(0, False), (1, True)])
def test_base_flange_maps_to_sheet_face_with_rule_values(side, flip):
    sketch, feature = _base_flange(side)
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'), fakes.timeline_object(feature, 'BaseFlange1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'sheet_face'
    assert (entry['thickness_mm'], entry['bend_radius_mm'], entry['k_factor'], entry['flip']) == (2, 1, 0.44, flip)
    assert entry['sketch'] == 't3' and entry['profiles']


@pytest.mark.parametrize('gap, expected', [(fakes.param(.07), .7), (fakes.param(0), 0),
                                           (None, None), (fakes.param(-.1), None)])
def test_base_flange_carries_the_rule_gap(gap, expected):
    rule = _rule(gap=gap)
    sketch, feature = _base_flange(parentComponent=NS(activeSheetMetalRule=rule))
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'), fakes.timeline_object(feature, 'BaseFlange1')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'sheet_face'
    assert entry.get('gap_mm') == (None if expected is None else pytest.approx(expected))
    validate(model)


def test_base_flange_keeps_its_body_name():
    sketch, feature = _base_flange(bodies=[NS(name='Plate')])
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'), fakes.timeline_object(feature, 'BaseFlange1')])
    model = extract_design(fakes.fake_app(), design)
    assert model['timeline'][-1]['body_name'] == 'Plate'
    validate(model)


@pytest.mark.parametrize('change, reason', [
    ({'parentComponent': NS(activeSheetMetalRule=None)}, 'rule is unavailable'),
    ({'parentComponent': NS(activeSheetMetalRule=_rule(kFactor=1.5))}, 'K-factor'),
    ({'bendRadiusOverride': _override(True)}, 'bend radius override'),
])
def test_base_flange_refuses_unmapped_rule_state(change, reason):
    sketch, feature = _base_flange(**change)
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'), fakes.timeline_object(feature, 'BaseFlange1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported' and reason in entry['reason']


def test_base_flange_reads_the_rule_when_fusion_refuses_the_override_read():
    """Fusion raises on a base flange's bendRadiusOverride; that means no override."""
    class RefusesOverride(NS):
        @property
        def bendRadiusOverride(self):
            raise RuntimeError('3 : Base flanges do not support sheet metal rule overrides')

    sketch, plain = _base_flange()
    definition = RefusesOverride(profiles=plain.definition.profiles, orientation=0)
    feature = RefusesOverride(objectType=plain.objectType, entityToken=plain.entityToken, definitionType=2,
                              definition=definition, bodies=plain.bodies,
                              parentComponent=plain.parentComponent)
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'), fakes.timeline_object(feature, 'BaseFlange1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'sheet_face'
    assert (entry['thickness_mm'], entry['bend_radius_mm'], entry['k_factor']) == (2, 1, 0.44)


def test_base_flange_centered_is_refused():
    sketch, feature = _base_flange(2)
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'), fakes.timeline_object(feature, 'BaseFlange1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported' and 'centered' in entry['reason']


@pytest.mark.parametrize('kind', ['ContourFlangeFeature', 'BendFeature', 'UnfoldFeature',
                                  'RefoldFeature', 'FlatPatternFeature', 'SheetMetalRuleFeature'])
def test_other_sheet_metal_features_refuse_by_name(kind):
    design, _ = box_design([fakes.timeline_object(obj(kind), 'SheetEdit')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert kind in entry['reason'] and 'SheetEdit' in entry['reason']


@pytest.mark.parametrize('second', [0, -3, 7])
def test_extrude_independent_side_tapers(second):
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.hasTwoExtents = True
    ext.extentOne = obj('DistanceExtentDefinition', distance=fakes.param(.8))
    ext.extentTwo = obj('DistanceExtentDefinition', distance=fakes.param(.3))
    ext.taperAngleOne = fakes.param(math.radians(5))
    ext.taperAngleTwo = fakes.param(math.radians(second))
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['extent'] == {'type': 'two_sides', 'distance_mm': 8, 'distance2_mm': 3}
    assert entry['taper_deg'] == pytest.approx(5)
    assert entry['taper2_deg'] == pytest.approx(second)
    validate(extract_design(fakes.fake_app(), design))


def two_distances(first, second, taper=0, start=None):
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.hasTwoExtents = True
    ext.extentOne = obj('DistanceExtentDefinition', distance=fakes.param(first))
    ext.extentTwo = obj('DistanceExtentDefinition', distance=fakes.param(second))
    ext.taperAngleOne = fakes.param(math.radians(taper))
    ext.taperAngleTwo = fakes.param(0)
    if start:
        ext.startExtent = obj('OffsetStartDefinition', offset=fakes.param(start))
    return extract_design(fakes.fake_app(), design)['timeline'][1]


def test_negative_second_distance_starts_the_extrude_inside_the_first_side():
    entry = two_distances(1.5, -.5)
    assert entry['extent'] == {'type': 'distance', 'distance_mm': pytest.approx(10), 'direction': 'positive'}
    assert entry['start_offset_mm'] == pytest.approx(5)
    assert 'taper2_deg' not in entry


@pytest.mark.parametrize('first,second,start,length', [
    # Measured in Fusion, from the heights of the ends of a cut.
    (1.5, -.5, 5, 10), (.5, -1.5, 5, 10),
    # The barrels of a hinge, 7 mm wide: Fusion drew them from -44 to -37 mm and from -22 to -15 mm.
    (-4.4, 3.7, -44, 7), (-1.5, 2.2, -22, 7),
    # One side without any height: a printed carriage has -12 and 0 mm.
    (-1.2, 0, -12, 12), (0, 1.2, -12, 12), (0, -1.2, 0, 12), (1.2, 0, 0, 12),
])
def test_two_distances_on_one_side_of_the_sketch_run_from_the_nearer_to_the_farther(first, second, start, length):
    entry = two_distances(first, second)
    assert entry['extent'] == {'type': 'distance', 'distance_mm': pytest.approx(length), 'direction': 'positive'}
    assert entry['start_offset_mm'] == pytest.approx(start)
    assert 'taper2_deg' not in entry


def test_two_negative_distances_run_to_both_sides_the_other_way_round():
    # Measured in Fusion: -15 and -5 run from -15 to 5.
    entry = two_distances(-1.5, -.5)
    assert entry['extent'] == {'type': 'two_sides', 'distance_mm': pytest.approx(5), 'distance2_mm': pytest.approx(15)}
    assert entry['start_offset_mm'] == 0


@pytest.mark.parametrize('first,second,taper,reason', [
    (.5, -.5, 0, 'it has no thickness'),
    (0, 0, 0, 'it has no thickness'),
    # The stand-in profile has no curves to move over. test_object_end.py has the ones that are exported.
    (-1.2, 0, 5, 'extrude with a taper'),
    (1.5, -.5, 5, 'extrude with a taper'),
    (-1.5, -.5, 5, 'extrude with a taper'),
])
def test_other_negative_two_sided_distances_are_refused(first, second, taper, reason):
    entry = two_distances(first, second, taper)
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']


def test_negative_second_distance_adds_to_the_start_that_the_extrude_has():
    # Fusion cuts from 7 to 14 mm: 23450.22 mm3 are left of a 40 x 30 x 20 mm block with a 10 mm circle.
    entry = two_distances(1.2, -.5, start=.2)
    assert entry['extent'] == {'type': 'distance', 'distance_mm': pytest.approx(7), 'direction': 'positive'}
    assert entry['start_offset_mm'] == pytest.approx(7)


def test_extrude_modern_negative_extent_direction():
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.extentOne = obj('DistanceExtentDefinition', distance=fakes.param(.8))
    ext.extentDirection = 1
    assert extract_design(fakes.fake_app(), design)['timeline'][1]['extent']['direction'] == 'negative'


def test_extrude_mixed_extents_refused_by_both_names():
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.hasTwoExtents = True
    ext.extentOne = obj('DistanceExtentDefinition', distance=fakes.param(.8))
    ext.extentTwo = obj('ToEntityExtentDefinition')
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['kind'] == 'unsupported'
    assert 'DistanceExtentDefinition / ToEntityExtentDefinition' in entry['reason']



@pytest.mark.parametrize('extent,field', [('OneSideToExtentDefinition', 'toEntity'),
                                         ('ToEntityExtentDefinition', 'entity')])
def test_revolve_to_object_extent_aliases(extent, field):
    design, sketch = box_design()
    design.timeline.item(1).entity = obj('RevolveFeature',
        profile=fakes.profile_for(sketch), operation=3,
        axis=sketch.sketchCurves.sketchLines[0],
        extentDefinition=obj(extent, **{field: NS(pointOnFace=pt(0, 1, 1))}))
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['kind'] == 'revolve'
    assert entry['to_point_mm'] == [0, 10, 10]


@pytest.mark.parametrize('kinds', [('BRepFace',), ('Occurrence',),
                                  ('ExtrudeFeature', 'BRepFace'),
                                  ('ExtrudeFeature', 'BRepBody')])
def test_pattern_refuses_unsupported_seeds_by_name(kinds):
    from extract.features import _pattern_selection, Unsupported
    seeds = [obj(kind, name='Seed' + str(i)) for i, kind in enumerate(kinds)]
    with pytest.raises(Unsupported) as error:
        _pattern_selection(NS(inputEntities=seeds))
    for i, kind in enumerate(kinds):
        assert kind + ' Seed' + str(i) in str(error.value)

def _hem(**changes):
    attrs = dict(hemType='single', isFullLength=True,
                 edges=[obj('BRepEdge', pointOnEdge=pt(2, 0, .2), geometry=obj('Line3D'))],
                 definition=NS(length=fakes.param(.8), gap=fakes.param(.1), isFlipped=False),
                 parentComponent=NS(activeSheetMetalRule=NS(thickness=fakes.param(.2))))
    attrs.update(changes)
    return obj('HemFeature', **attrs)


@pytest.mark.parametrize('flip', [False, True])
@pytest.mark.parametrize('gap', [0, .1, .15])
def test_hem_verified_length_datum(flip, gap):
    feature = _hem(definition=NS(length=fakes.param(.8), gap=fakes.param(gap), isFlipped=flip))
    design, _ = box_design([fakes.timeline_object(feature, 'Hem1')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'sheet_hem'
    assert entry['parameters'] == dict(name='Hem1', edges=[[20, 0, 2]],
                                       length=pytest.approx(6 - 5 * gap), gap=10 * gap, flip=flip)
    validate(model)


@pytest.mark.parametrize('length', [.2, .25])
def test_hem_refuses_length_at_or_below_bend(length):
    feature = _hem(definition=NS(length=fakes.param(length), gap=fakes.param(.1), isFlipped=False))
    design, _ = box_design([fakes.timeline_object(feature, 'Hem1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert 'HemFeature Hem1: length is at or below the outer bend radius' in entry['reason']


@pytest.mark.parametrize('kind', ['closed', 'open', 'rolled', 'teardrop', 'double', 123])
def test_hem_named_type_refusals(kind):
    design, _ = box_design([fakes.timeline_object(_hem(hemType=kind), 'Hem1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert all(text in entry['reason'] for text in ('HemFeature', 'Hem1', str(kind)))


def _hem_edge(**changes):
    attrs = dict(pointOnEdge=pt(2, 0, .2), geometry=obj('Line3D'))
    attrs.update(changes)
    return obj('BRepEdge', **attrs)


@pytest.mark.parametrize('changes, reason', [
    (dict(isFullLength=False), 'the hem uses part of an edge, or Fusion does not give its width; only full-edge hems can be exported'),
    (dict(isFullLength=None), 'the hem uses part of an edge, or Fusion does not give its width; only full-edge hems can be exported'),
    (dict(definition=None), 'definition is unavailable'),
    (dict(edges=[]), 'Fusion does not give the selected hem edges'),
    (dict(edges=None), 'Fusion does not give the selected hem edges'),
    (dict(edges=[obj('BRepFace', pointOnEdge=pt(2, 0, .2), geometry=obj('Line3D'))]),
     'the hem selection is not a model edge'),
    (dict(edges=[_hem_edge(pointOnEdge=None)]), 'the hem selection is not a model edge'),
    (dict(edges=[_hem_edge(geometry=obj('Arc3D'))]),
     'the hem edge is curved, or Fusion does not give its shape; only straight edges can be exported'),
    (dict(edges=[_hem_edge(), _hem_edge(geometry=None)]),
     'the hem edge is curved, or Fusion does not give its shape; only straight edges can be exported'),
])
def test_hem_refuses_width_definition_and_edges(changes, reason):
    design, _ = box_design([fakes.timeline_object(_hem(**changes), 'Hem1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert entry['reason'] == 'HemFeature Hem1: ' + reason


@pytest.mark.parametrize('read', ['missing', 'none', 'raises'])
def test_hem_unreadable_type_refuses_without_inventing_a_kind(read):
    feature = _hem(hemType=None)
    if read == 'missing':
        del feature.hemType
    elif read == 'raises':
        class UnreadableHem:
            @property
            def hemType(self):
                raise RuntimeError('Fusion property is unavailable')

        unreadable = UnreadableHem()
        unreadable.__dict__.update(vars(feature))
        feature = unreadable
    # Even a definition copy claiming a kind is not a verified recovery path.
    feature.definition.hemType = 'single'
    design, _ = box_design([fakes.timeline_object(feature, 'Hem unreadable')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert entry['reason'] == (
        'HemFeature Hem unreadable: Fusion does not give the hem type, so it cannot be exported')
    assert 'hem type None' not in entry['reason']


def test_joint_origin_timeline_entry_is_skipped():
    from extract import extract_design
    design, _ = box_design()
    entry = design.timeline.item(0)
    entry.entity = fakes.obj('JointOrigin', name='Joint Origin1')
    model = extract_design(fakes.fake_app(), design)
    assert not [t for t in model['timeline'] if t.get('fusion_type') == 'JointOrigin']
@pytest.mark.parametrize("tool_type", ["Sketch", "ConstructionPlane", "BRepFace", "BRepBody", "SketchLine"])
def test_split_face_refusal_names_tool(tool_type):
    feature = obj("SplitFaceFeature", splittingTool=obj(tool_type))
    design, _ = box_design([fakes.timeline_object(feature, "Face division")])
    marker = design.timeline.markerPosition
    model = extract_design(fakes.fake_app(), design)
    entry = model["timeline"][-1]
    assert entry["kind"] == "unsupported"
    assert f"split face Face division with {tool_type} tool" in entry["reason"]
    assert "only one plane, flat face, or straight sketch line can be the splitting tool" in entry["reason"]
    assert design.timeline.markerPosition == marker


@pytest.mark.parametrize("attrs, reason", [
    ({}, "split face Face division: Fusion does not give its splitting tool; check the tool selection in Fusion and export again"),
    ({"splittingTool": NS()}, "split face Face division: Fusion does not identify its splitting tool; check the tool selection in Fusion and export again"),
])
def test_split_face_refusal_for_unreadable_tool(attrs, reason):
    feature = obj("SplitFaceFeature", **attrs)
    design, _ = box_design([fakes.timeline_object(feature, "Face division")])
    model = extract_design(fakes.fake_app(), design)
    entry = model["timeline"][-1]
    assert entry["kind"] == "unsupported"
    assert reason in entry["reason"]
    assert "this kind of step cannot be rebuilt from its settings yet" not in entry["reason"]
@pytest.mark.parametrize('target', [None, NS(geometry=NS(origin=pt(0, 0, 0), normal=pt(1, 0, 0)))])
def test_revolve_one_side_to_object_has_precise_refusal(target):
    design, sketch = box_design()
    definition = obj('OneSideToExtentDefinition')
    if target is not None:
        definition.toEntity = target
    design.timeline.item(1).entity = obj('RevolveFeature', operation=3,
        profile=fakes.profile_for(sketch), axis=sketch.sketchCurves.sketchLines[0],
        angleOne=fakes.param(math.pi / 3), extentDefinition=definition)
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['kind'] == 'unsupported'
    assert 'OneSideToExtentDefinition: target' in entry['reason']
    assert 'Fusion gives no point on the face or plane it ends at' in entry['reason']
    assert 'angle_deg' not in entry
@pytest.mark.parametrize('first, second', [(5, -3), (5, 0), (0, 7)])
def test_two_through_all_side_tapers_of_an_unreadable_profile_are_refused(first, second):
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.hasTwoExtents = True
    ext.extentOne = obj('ThroughAllExtentDefinition')
    ext.extentTwo = obj('ThroughAllExtentDefinition')
    ext.taperAngleOne = fakes.param(math.radians(first))
    ext.taperAngleTwo = fakes.param(math.radians(second))
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['kind'] == 'unsupported'
    assert 'extrude with a taper: the curves of its profile' in entry['reason']


def test_two_through_all_sides_without_taper_still_map():
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.hasTwoExtents = True
    ext.extentOne = obj('ThroughAllExtentDefinition')
    ext.extentTwo = obj('ThroughAllExtentDefinition')
    ext.endFaces, ext.startFaces = [flat_face(2)], [flat_face(-1)]
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['extent'] == {'type': 'two_sides', 'distance_mm': 20, 'distance2_mm': 10}


def test_entities_are_read_in_their_own_component():
    # Fusion hands back an axis where the occurrence puts it (A25a) or an edge (A20c).
    from extract.common import items, native
    own = obj('BRepEdge', name='own')
    placed = obj('BRepEdge', assemblyContext=NS(name='Ring:1'), nativeObject=own)
    assert native(placed) is own and items([placed, own]) == [own, own]
    occurrence = obj('Occurrence', assemblyContext=NS(name='Ring:1'), nativeObject=own)
    assert native(occurrence) is occurrence


def test_a_curve_that_leaves_the_sketch_plane_is_kept_spatially():
    design, sketch = box_design()
    sketch.sketchCurves.sketchLines[0].endSketchPoint.geometry.z = 1.0
    entry = extract_design(fakes.fake_app(), design)['timeline'][0]
    assert entry['kind'] == 'sketch'
    rows = extract_design(fakes.fake_app(), design)['timeline']
    assert rows[1]['kind'] == 'sketch_3d'
    assert rows[1]['curves'][0]['points'][1][2] == 10


def test_hidden_bodies_are_marked():
    design, _ = box_design()
    design.allComponents[0].bRepBodies[0].isLightBulbOn = False
    model = extract_design(fakes.fake_app(), design)
    assert model['bodies'][0]['visible'] is False
    validate(model)


@pytest.mark.parametrize('modeled', [False, True])
@pytest.mark.parametrize('cls', ['2A', '2B'])
@pytest.mark.parametrize('member', ['inputCylindricalFaces', 'threadedFaces'])
def test_unified_thread_refuses_unverified_geometry(modeled, cls, member):
    face = obj('BRepFace', geometry=obj('Cylinder'), body=NS(name='Body1'),
               pointOnFace=pt(1, 0, 0.1))
    feature = obj('ThreadFeature', isModeled=modeled, isFullLength=True,
                  threadInfo=NS(threadType='ANSI Unified Screw Threads',
                                threadDesignation='5/16-24 UNF', threadClass=cls,
                                isRightHanded=True), **{member: [face]})
    design, _ = box_design([fakes.timeline_object(feature, 'UnifiedThread')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert ('modeled full-length thread shape is unverified' if modeled else
            'whether the cylinder is a hole or a shaft') in entry['reason']


@pytest.mark.parametrize('selection, reason', [
    ({}, 'Fusion does not give the selected cylinders or the threaded faces'),
    ({'inputCylindricalFaces': []}, 'Fusion lists no cylinders to thread'),
])
def test_thread_missing_selection_is_named(selection, reason):
    feature = obj('ThreadFeature', isModeled=False, isFullLength=True,
                  threadInfo=NS(threadType='ANSI Unified Screw Threads'), **selection)
    design, _ = box_design([fakes.timeline_object(feature, 'MissingSelection')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']


@pytest.mark.parametrize("feature_attrs, set_attrs", [({"isG2": True}, {}), ({}, {"continuity": 2})])
def test_curvature_fillet_refuses_with_reason_original(feature_attrs, set_attrs):
    es = obj("ConstantRadiusFilletEdgeSet", isChordLength=False, **set_attrs)
    fillet = obj("FilletFeature", edgeSets=[es], **feature_attrs)
    design, _ = box_design([fakes.timeline_object(fillet, "Fillet1")])
    model = extract_design(fakes.fake_app(), design)
    assert "curvature (G2)" in model["timeline"][-1]["reason"]


def test_body_identity_uses_body_name_without_feature_name():
    from extract.features import _body_name
    feature = NS(operation=3, bodies=[NS(name='Standalone solid')])
    assert _body_name(feature) == 'Standalone solid'


def test_body_identity_api_exception_refuses_only_feature():
    design, _ = box_design()
    original = design.timeline.item(1).entity

    class BrokenBodies:
        @property
        def bodies(self):
            raise RuntimeError('InternalValidationError referenceKey')

        def __getattr__(self, attr):
            return getattr(original, attr)

    design.timeline.item(1).entity = BrokenBodies()
    model = extract_design(fakes.fake_app(), design)
    assert model['timeline'][0]['kind'] == 'sketch'
    assert model['timeline'][1]['kind'] == 'unsupported'
    assert any('InternalValidationError referenceKey' in w for w in model['warnings'])
    assert design.timeline.markerPosition == design.timeline.count


@pytest.mark.parametrize('failure', ['area', 'evaluator'])
def test_base_flange_uses_exact_loops_without_optional_evaluation(failure):
    sketch, feature = _base_flange()
    profile = feature.definition.profiles[0]

    def unavailable(*args):
        raise RuntimeError('profile is not evaluated before the feature')

    if failure == 'area':
        profile.areaProperties = unavailable
    else:
        profile.areaProperties = lambda: NS(centroid=pt(1, 1, 0))
        for curve in profile.profileLoops[0].profileCurves:
            curve.geometry = NS(evaluator=NS(getParameterExtents=unavailable))
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'),
                            fakes.timeline_object(feature, 'BaseFlange1')])
    marker = design.timeline.markerPosition
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'sheet_face'
    assert entry['profiles'] == [{'loops': [{'outer': True, 'curves': ['l1', 'l2', 'l3', 'l4']}]}]
    assert design.timeline.markerPosition == marker


def test_base_flange_rule_and_body_are_read_after_feature():
    sketch, feature = _base_flange()
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'),
                            fakes.timeline_object(feature, 'BaseFlange1')])

    class Component:
        @property
        def activeSheetMetalRule(self):
            assert design.timeline.markerPosition == 4
            return _rule()

    feature.parentComponent = Component()
    class Body:
        @property
        def name(self):
            assert design.timeline.markerPosition == 4
            return 'Plate'

    feature.bodies = [Body()]
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'sheet_face' and entry['thickness_mm'] == 2
    assert entry['body_name'] == 'Plate'


def test_base_flange_failed_rule_read_has_named_refusal():
    class Component:
        @property
        def activeSheetMetalRule(self):
            raise RuntimeError('rule not evaluated')

    sketch, feature = _base_flange(parentComponent=Component())
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'),
                            fakes.timeline_object(feature, 'BaseFlange1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert 'sheet metal rule thickness' in entry['reason']


def test_base_flange_failed_profile_read_has_named_refusal():
    class Profile:
        objectType = 'adsk::fusion::Profile'

        @property
        def parentSketch(self):
            raise RuntimeError('profile not evaluated')

    sketch, feature = _base_flange()
    feature.definition.profiles = [Profile()]
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'),
                            fakes.timeline_object(feature, 'BaseFlange1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert 'profile loops are unavailable' in entry['reason']


@pytest.mark.parametrize('value, supported', [(fakes.param(0.44), True), (float('nan'), False)])
def test_base_flange_rule_parameter_and_nonfinite_values(value, supported):
    sketch, feature = _base_flange(parentComponent=NS(activeSheetMetalRule=_rule(kFactor=value)))
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'),
                            fakes.timeline_object(feature, 'BaseFlange1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert (entry['kind'] == 'sheet_face') == supported
    if supported:
        assert entry['k_factor'] == 0.44
    else:
        assert 'K-factor' in entry['reason']


@pytest.mark.parametrize('kind,attrs,key,expected', [
    ('TwoDistancesChamferEdgeSet', {'distanceTwo': 0.2}, 'distance2_mm', 2),
    ('DistanceAndAngleChamferEdgeSet', {'angle': math.pi/4}, 'angle_deg', 45),
])
def test_asymmetric_chamfer_reference(kind, attrs, key, expected):
    from extract.features import extract_chamfer
    top = obj('BRepFace', evaluator=NS(getNormalAtPoint=lambda p: (True, pt(0,0,1))))
    side = obj('BRepFace', evaluator=NS(getNormalAtPoint=lambda p: (True, pt(0,-1,0))))
    edge = obj('BRepEdge', pointOnEdge=pt(2,0,1), coEdges=[
        NS(isOpposedToEdge=True, loop=NS(face=side)), NS(isOpposedToEdge=False, loop=NS(face=top))])
    es = obj(kind, distanceOne=0.1, edges=[edge], referenceFace=top, **attrs)
    result = extract_chamfer(NS(edgeSets=[es]), 'c', 'Chamfer', False, None)
    assert result['reference_flip'] is False
    assert result[key] == pytest.approx(expected)
    es.isFlipped = True
    assert extract_chamfer(NS(edgeSets=[es]), 'c', 'Chamfer', False, None)['reference_flip'] is True


@pytest.mark.parametrize('extent,field', [('OneSideToExtentDefinition', 'toEntity'),
                                         ('ToEntityExtentDefinition', 'entity')])
@pytest.mark.parametrize('kind', ['ConstructionPlane', 'BRepBody', 'BRepFace', 'BRepVertex'])
def test_revolve_to_entity_missing_point_names_target_kind(extent, field, kind):
    design, sketch = box_design()
    target = obj(kind, geometry=NS(origin=pt(0, 0, 0), normal=pt(1, 0, 0)))
    design.timeline.item(1).entity = obj('RevolveFeature', operation=3,
        profile=fakes.profile_for(sketch), axis=sketch.sketchCurves.sketchLines[0],
        extentDefinition=obj(extent, **{field: target}))
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['kind'] == 'unsupported'
    assert 'target ' + kind in entry['reason']
    assert 'to_point_mm' not in entry


@pytest.mark.parametrize('kind', ['BRepVertex', 'ConstructionPoint'])
def test_revolve_point_geometry_target(kind):
    from extract.features import _revolve_target_point
    definition = obj('ToEntityExtentDefinition', entity=obj(kind, geometry=pt(1, 2, 3)))
    assert _revolve_target_point(definition) == [10, 20, 30]


def test_revolve_unavailable_target_geometry_names_kind():
    from extract.features import _revolve_target_point, Unsupported

    class Target:
        objectType = 'adsk::fusion::BRepFace'

        @property
        def pointOnFace(self):
            raise RuntimeError('not evaluated')

    with pytest.raises(Unsupported, match='target BRepFace: Fusion does not give its shape just before the step'):
        _revolve_target_point(obj('ToEntityExtentDefinition', entity=Target()))

@pytest.mark.parametrize('height,reason', [(-1.5, None), (-2, 'never reached'),
                                          (-1, 'multiple ambiguous'), (0, 'contains the axis')])
def test_revolve_construction_plane_contact(height, reason):
    axis = fakes.sketch_line((0, 0), (0, 2), 'axis', construction=True)
    rect = [fakes.sketch_line(a, b, 'r'+str(i)) for i, (a, b) in enumerate([
        ((.5, 0), (1.5, 0)), ((1.5, 0), (1.5, 2)),
        ((1.5, 2), (.5, 2)), ((.5, 2), (.5, 0))])]
    sketch = fakes.fake_sketch('sk2', lines=[axis]+rect)
    profile = obj('Profile', parentSketch=sketch, profileLoops=[
        NS(isOuter=True, profileCurves=[NS(sketchEntity=line) for line in rect])])
    target = obj('ConstructionPlane', geometry=NS(origin=pt(0, 0, height), normal=pt(0, 0, 1)))
    rev = obj('RevolveFeature', profile=profile, operation=3, axis=axis,
              extentDefinition=obj('OneSideToExtentDefinition', matchShape=False, toEntity=target))
    design = fakes.fake_design([fakes.timeline_object(sketch, 'Sketch1'), fakes.timeline_object(rev, 'Revolve1')])
    model = extract_design(fakes.fake_app(), design)
    item = model['timeline'][1]
    if reason:
        assert item['kind'] == 'unsupported'
        assert reason in item['reason']
    else:
        assert item['kind'] == 'revolve'
        assert item['angle_deg'] == pytest.approx(90)
        assert 'to_point_mm' not in item
        validate(model)


@pytest.mark.parametrize('override, placement, label', [
    (False, 0, 'No'), (False, 1, 'Intersection'), (False, 2, 'Tangent'),
    (False, 3, 'Vertex'), (True, 0, 'Tangent'), (True, 1, 'Intersection'),
    (True, 2, 'Vertex'), (True, 3, 'unavailable'),
])
def test_corner_placement_enum_tables(override, placement, label):
    feature = _corner_flange(placement=placement)
    if override:
        feature.twoBendCornerOverride = _override(True, shape=0, size=fakes.param(.4),
                                                 placement=placement)
    entry = _flange_entry(feature)
    if placement == 0 and not override:
        assert entry['kind'] == 'sheet_flange'
    elif placement == 0:
        assert 'round relief placement 0 (Tangent) is not supported yet' in entry['reason']
    else:
        assert entry['kind'] == 'unsupported'
        assert f'placement {placement} ({label})' in entry['reason']


def test_corner_vertex_round_override_refused():
    feature = _corner_flange(twoBendCornerOverride=_override(
        True, shape=0, size=fakes.param(.4), placement=2))
    entry = _flange_entry(feature)
    assert entry['kind'] == 'unsupported'
    assert entry['name'] in entry['reason']
    assert 'two-bend corner round relief placement 2 (Vertex) is not supported yet' in entry['reason']


@pytest.mark.parametrize('shape, label', [(4, 'linear weld'), (5, 'arc weld'), (6, 'laser weld')])
@pytest.mark.parametrize('override', [False, True])
def test_corner_weld_names(shape, label, override):
    feature = _corner_flange(shape)
    if override:
        feature.twoBendCornerOverride = _override(True, shape=shape, placement=0)
    entry = _flange_entry(feature)
    assert entry['kind'] == 'unsupported'
    assert f'({label})' in entry['reason']


@pytest.mark.parametrize('override', [True])
def test_trim_to_bend_measured_configuration_refused(override):
    feature = _corner_flange(3)
    rule = feature.parentComponent.activeSheetMetalRule
    rule.thickness = fakes.param(.2)
    rule.bendRadius = fakes.param(.1)
    rule.gap = fakes.param(.05)
    feature.definition.distance = fakes.param(2)
    if override:
        feature.twoBendCornerOverride = _override(True, shape=3, placement=0)
    entry = _flange_entry(feature)
    assert entry['kind'] == 'unsupported', entry
    assert 'trim-to-bend corner relief is not mapped yet' in entry['reason']
@pytest.mark.parametrize('count', [1, 2])
def test_circular_pattern_occurrence_selection(count):
    from extract.features import extract_circular_pattern
    seeds = [obj('Occurrence', name='Component:' + str(i + 1)) for i in range(count)]
    feature = obj('CircularPatternFeature',
                  inputEntities=NS(count=count, item=lambda i: seeds[i]),
                  axis=obj('ConstructionAxis', geometry=NS(
                      direction=pt(0, 0, 1), origin=pt(1, 0, 0))),
                  quantity=fakes.param(4), totalAngle=fakes.param(-math.pi))
    entry = extract_circular_pattern(feature, 'p', 'Ring', False, None)
    assert entry['parameters']['components'] == [e.name for e in seeds]
    assert entry['parameters']['join'] is False
    assert entry['parameters']['axis']['origin'] == [10, 0, 0]
    assert entry['parameters']['reversed'] is True
@pytest.mark.parametrize('other', ['JointOrigin', 'BRepBody', 'ExtrudeFeature', 'BRepFace'])
def test_circular_pattern_mixed_occurrences_name_all_kinds(other):
    from extract.features import _pattern_selection
    from extract.features import Unsupported
    with pytest.raises(Unsupported) as error:
        _pattern_selection(NS(inputEntities=[obj('Occurrence', name='Seed:1'),
                                            obj(other, name='Other')]), allow_components=True)
    assert 'Occurrence' in str(error.value)
    assert other in str(error.value)


def _width_edge(reverse=False, z=0.2):
    """The y = 0 edge of the 40 x 30 mm base flange."""
    a, b = (0, 0, z), (4, 0, z)
    edge = _edge_of(b, a, normal=(0, -1, 0)) if reverse else _edge_of(a, b, normal=(0, -1, 0))
    for vertex in (edge.startVertex, edge.endVertex):
        vertex.edges = [edge, edge, edge]
    return edge


def _bend(lo, hi, radius, axis=(1, 0, 0), y=0.3):
    return NS(geometry=obj('Cylinder', axis=pt(*axis), radius=radius, origin=pt(lo, y, 0.2 + radius)),
              vertices=[_vertex(lo, y, 0.2), _vertex(hi, y, 0.2)])


def _width_entry(edges, faces, side=0, base=True, **change):
    sketch, base_feature = _base_flange(side)
    feature = _flange([_edge_definition(edge, 3) for edge in edges], faces=faces, **change)
    timeline = [fakes.timeline_object(sketch, 'Sketch2')]
    if base:
        timeline.append(fakes.timeline_object(base_feature, 'BaseFlange1'))
    timeline.append(fakes.timeline_object(feature, 'Flange1'))
    design, _ = box_design(timeline)
    return extract_design(fakes.fake_app(), design)['timeline'][-1]


def _bends(lo=0.5, hi=2.8):
    return [_bend(lo, hi, 0.1), _bend(lo, hi, 0.3)]


@pytest.mark.parametrize('reverse, side, z, setbacks', [
    (False, 0, 0.2, (5, 12)),
    (True, 0, 0.2, (5, 12)),
    # The base flange grew the other way, so SolidCraft walks the edge from its far end.
    (False, 1, 0.0, (12, 5)),
    (True, 1, 0.0, (12, 5)),
])
def test_two_offsets_width_is_measured_from_the_bend(reverse, side, z, setbacks):
    entry = _width_entry([_width_edge(reverse, z)], _bends(), side=side)
    assert entry['kind'] == 'sheet_flange', entry
    p = entry['parameters']
    assert (p['start_setback'], p['end_setback']) == setbacks
    assert '_width' not in entry


def test_two_offsets_width_with_equal_offsets_needs_no_base_flange():
    p = _width_entry([_width_edge()], _bends(0.7, 3.3), base=False)['parameters']
    assert (p['start_setback'], p['end_setback']) == (7, 7)


@pytest.mark.parametrize('arguments, reason', [
    (dict(base=False), 'unequal offsets is not supported yet except on the outline of a base flange'),
    (dict(faces=[]), 'bend faces do not give one stretch'),
    (dict(faces=[_bend(0.5, 2.8, 0.1)]), 'bend faces do not give one stretch'),
    (dict(faces=[_bend(0.5, 2.8, 0.1), _bend(0.5, 2.7, 0.3)]), 'bend faces do not give one stretch'),
    (dict(faces=_bends() + _bends(3.0, 3.5)), 'bend faces do not give one stretch'),
    (dict(faces=_bends(0.5, 4.5)), 'bend runs past its edge'),
    (dict(bendReliefOverride=_override(True, shape=2)), 'two-offsets width with bend relief Round'),
])
def test_two_offsets_width_refusals(arguments, reason):
    arguments = dict(arguments)
    entry = _width_entry([_width_edge()], arguments.pop('faces', _bends()), **arguments)
    assert entry['kind'] == 'unsupported'
    assert 'FlangeFeature' in entry['reason'] and reason in entry['reason'], entry['reason']


def test_two_offsets_width_off_the_base_plate_refused():
    entry = _width_entry([_width_edge(z=1.0)], _bends())
    assert entry['kind'] == 'unsupported' and 'unequal offsets' in entry['reason']


def test_two_offsets_widths_differing_between_edges_become_steps():
    other = _edge_of((0, 3, 0.2), (4, 3, 0.2), normal=(0, 1, 0))
    for vertex in (other.startVertex, other.endVertex):
        vertex.edges = [other, other, other]
    faces = _bends() + [_bend(1.0, 2.0, 0.1, y=2.7), _bend(1.0, 2.0, 0.3, y=2.7)]
    entry = _width_entry([_width_edge(), other], faces)
    assert (entry['kind'], entry['name']) == ('sheet_flange', 'Flange1_e2'), entry
    p = entry['parameters']
    # SolidCraft walks the far edge from x = 40 to x = 0.
    assert (p['name'], p['edges'], p['start_setback'], p['end_setback']) == ('Flange1_e2', [[20, 30, 2]], 20, 10)


def test_two_offsets_width_at_a_meeting_corner_refused():
    across = _edge_of((4, 0, 0.2), (4, 3, 0.2), normal=(1, 0, 0))
    entry = _width_entry([_width_edge(), across], _bends())
    assert entry['kind'] == 'unsupported' and 'meet at a corner' in entry['reason']


@pytest.mark.parametrize('later_sketch', [False, True])
def test_marker_excludes_later_entities_without_reading_them(later_sketch):
    class RolledBack:
        isGroup = False
        name = 'LaterSketch' if later_sketch else 'LaterFeature'

        @property
        def entity(self):
            pytest.fail('rolled back entity must never be read')

        def rollTo(self, before):
            pytest.fail('rolled back entry must never be evaluated')

    design, _ = box_design()
    baseline = extract_design(fakes.fake_app(), design)
    entries = [design.timeline.item(i) for i in range(2)]
    entries.append(RolledBack())
    if later_sketch:
        entries.append(RolledBack())  # A later consumer must also remain unread.
    design.timeline = fakes.Timeline(entries)
    design.timeline.markerPosition = 2
    result = extract_design(fakes.fake_app(), design)
    assert result['timeline'] == baseline['timeline']
    assert result['bodies'] == baseline['bodies']
    assert design.timeline.markerPosition == 2
    assert f'{len(entries) - 2} timeline features after the current timeline position' in result['warnings'][-1]
    assert all('rolled back past the timeline position slider; not part of the current body' in note
               for note in result['warnings'][:-1])


def test_marker_at_start_refuses_empty_export():
    design, _ = box_design()
    design.timeline.markerPosition = 0
    with pytest.raises(ValueError, match='timeline position slider is at the very start: nothing to export'):
        extract_design(fakes.fake_app(), design)
    assert design.timeline.markerPosition == 0


def test_marker_before_sketch_excludes_its_later_consumer():
    later_sketch = fakes.box_sketch()
    consumer = obj('ExtrudeFeature', profile=fakes.profile_for(later_sketch))
    design, _ = box_design([
        fakes.timeline_object(later_sketch, 'LaterSketch'),
        fakes.timeline_object(consumer, 'LaterExtrude'),
    ])
    design.timeline.markerPosition = 2
    result = extract_design(fakes.fake_app(), design)
    assert [entry['name'] for entry in result['timeline']] == ['Sketch1', 'Extrude1']
    assert result['warnings'] == [
        'LaterSketch: rolled back past the timeline position slider; not part of the current body',
        'LaterExtrude: rolled back past the timeline position slider; not part of the current body',
        '2 timeline features after the current timeline position are not part of the current body',
    ]
    assert design.timeline.markerPosition == 2


@pytest.mark.parametrize('bodies', [[], [NS(name='')], [NS(name='A'), NS(name='B')]])
def test_base_flange_refuses_unverified_body_identity(bodies):
    sketch, feature = _base_flange(bodies=bodies)
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'),
                            fakes.timeline_object(feature, 'NamedBase')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert 'NamedBase' in entry['reason']
    assert 'base flange: Fusion must give exactly one named finished body' in entry['reason']


@pytest.mark.parametrize('mode, field', [(0, 'extent'), (1, 'spacing')])
def test_rectangular_pattern_two_signed_directions(mode, field):
    axis = obj('ConstructionAxis', geometry=NS(direction=pt(1, 0, 0)))
    feature = obj('RectangularPatternFeature', inputEntities=[obj('ExtrudeFeature', name='Seed')],
                  patternDistanceType=mode, quantityOne=fakes.param(4), quantityTwo=fakes.param(3),
                  directionOneEntity=axis, directionTwoEntity=axis,
                  distanceOne=fakes.param(2), distanceTwo=fakes.param(-3))
    design, _ = box_design([fakes.timeline_object(feature, 'Grid')])
    params = extract_design(fakes.fake_app(), design)['timeline'][-1]['parameters']
    assert params[field + '1'] == 20
    assert params[field + '2'] == 30
    assert params['dir1'] == [1, 0, 0]
    assert params['dir2'] == [-1, 0, 0]
    assert params['distance1'] == params['distance2'] == 'count_' + field


@pytest.mark.parametrize('change', ['same', 'name', 'depth', 'override', 'missing'])
def test_two_offsets_straight_requires_matching_body_rule(change):
    rule = _rule(name='Body rule', reliefShape=0, reliefWidth=fakes.param(.3), reliefDepth=fakes.param(.4))
    sketch, base = _base_flange(parentComponent=NS(activeSheetMetalRule=rule))
    other = _rule(name='Body rule', reliefShape=0, reliefWidth=fakes.param(.3), reliefDepth=fakes.param(.4))
    if change == 'name':
        other.name = 'Other'
    if change == 'depth':
        other.reliefDepth = fakes.param(.5)
    edge = _width_edge()
    edge.body = NS(name='Plate')
    flange = _flange([_edge_definition(edge, 3)], faces=_bends(),
                     parentComponent=NS(activeSheetMetalRule=other))
    if change == 'override':
        flange.bendReliefOverride = _override(True, shape=0)
    timeline = [fakes.timeline_object(sketch, 'Sketch2')]
    if change != 'missing':
        timeline.append(fakes.timeline_object(base, 'Base'))
    timeline.append(fakes.timeline_object(flange, 'Straight'))
    design, _ = box_design(timeline)
    result = extract_design(fakes.fake_app(), design)['timeline']
    if change == 'same':
        assert result[-1]['kind'] == 'sheet_flange', result[-1]
        assert result[-2]['relief_width_mm'] == 3
        assert result[-1]['relief_rule']['relief_depth'] == 4
    else:
        assert result[-1]['kind'] == 'unsupported'
        assert 'Straight' in result[-1]['reason'] and 'not supported yet' in result[-1]['reason']


def test_model_face_extrude_captures_outer_and_inner_input_loops():
    outer = obj('BRepLoop', isOuter=True, edges=[
        obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(0, 0, 2), endPoint=pt(4, 0, 2))),
        obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(4, 0, 2), endPoint=pt(0, 3, 2))),
        obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(0, 3, 2), endPoint=pt(0, 0, 2)))])
    inner = obj('BRepLoop', isOuter=False, edges=[obj('BRepEdge', geometry=obj(
        'Circle3D', center=pt(1, 1, 2), normal=pt(0, 0, 1), radius=.2))])
    face = obj('BRepFace', geometry=obj('Plane', origin=pt(0, 0, 2), normal=pt(0, 0, 1)),
               loops=[outer, inner])
    feature = obj('ExtrudeFeature', profile=face, operation=0,
                  extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(.5)))
    design, _ = box_design([fakes.timeline_object(feature, 'Face extrusion')])
    model = extract_design(fakes.fake_app(), design)
    sketch, entry = model['timeline'][-2:]
    assert sketch['kind'] == 'sketch' and entry['kind'] == 'extrude'
    assert entry['sketch'] == sketch['id']
    assert sketch['plane']['origin'] == [0, 0, 20]
    assert len(sketch['lines']) == 3 and sketch['circles'][0]['radius_mm'] == 2
    assert entry['profiles'] == [{'loops': [
        {'outer': True, 'curves': ['e1', 'e2', 'e3']},
        {'outer': False, 'curves': ['e4']}]}]
    assert any('from a model face' in w for w in model['warnings'])
    validate(model)


def flat_face_at(x, corners, **more):
    """A flat face square to X, with straight edges through the (y, z) corners."""
    ends = [pt(x, *corner) for corner in corners]
    edges = [obj('BRepEdge', geometry=obj('Line3D', startPoint=a, endPoint=b))
             for a, b in zip(ends, ends[1:] + ends[:1])]
    return obj('BRepFace', geometry=obj('Plane', origin=pt(x, 0, 0), normal=pt(1, 0, 0)),
               loops=[obj('BRepLoop', isOuter=True, edges=edges)], **more)


def face_revolve(axis, *faces, **more):
    faces = faces or (flat_face_at(1, [(1, 0), (2, 0), (2, 3), (1, 3)]),)
    feature = obj('RevolveFeature', profile=list(faces) if len(faces) > 1 else faces[0], operation=0, axis=axis,
                  **{'extentDefinition': obj('AngleExtentDefinition', angle=fakes.param(math.pi / 2)), **more})
    design, _ = box_design([fakes.timeline_object(feature, 'Face revolve')])
    return extract_design(fakes.fake_app(), design)


def world_line(start, end):
    return obj('SketchLine', worldGeometry=obj('Line3D', startPoint=pt(*start), endPoint=pt(*end)))


@pytest.mark.parametrize('axis', [
    obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(1, 0, 0), endPoint=pt(1, 0, 5))),
    obj('ConstructionAxis', geometry=obj('InfiniteLine3D', origin=pt(1, 0, 0), direction=pt(0, 0, 1))),
    world_line((1, 0, 0), (1, 0, 5)),
])
def test_a_model_face_revolves_about_an_axis_in_its_plane(axis):
    model = face_revolve(axis)
    sketch, entry = model['timeline'][-2:]
    assert (sketch['kind'], entry['kind']) == ('sketch', 'revolve')
    assert entry['sketch'] == sketch['id'] and entry['operation'] == 'join'
    assert entry['angle_deg'] == pytest.approx(90)
    assert entry['profiles'] == [{'loops': [{'outer': True, 'curves': ['e1', 'e2', 'e3', 'e4']}]}]
    assert '_path_sketches' not in entry
    # The axis is a construction line of the outline's sketch, wherever Fusion's own line is.
    line = next(row for row in sketch['lines'] if row['id'] == entry['axis']['entity'])
    assert line['construction'] and entry['axis']['direction'] == [0, 0, 1]
    plane = sketch['plane']
    ends = [[o + a * x + b * y for o, x, y in zip(plane['origin'], plane['x_dir'], plane['y_dir'])]
            for a, b in (line['start'], line['end'])]
    assert ends[0] == pytest.approx([10, 0, 0]) and ends[1] == pytest.approx([10, 0, 1])
    assert any('Revolve profile captured from a model face' in w for w in model['warnings'])
    validate(model)


def test_adjacent_model_faces_revolve_as_regions_of_one_sketch():
    axis = obj('ConstructionAxis', geometry=obj('InfiniteLine3D', origin=pt(1, 0, 0), direction=pt(0, 0, 1)))
    model = face_revolve(axis, flat_face_at(1, [(1, 0), (2, 0), (2, 3), (1, 3)]),
                         flat_face_at(1, [(2, 0), (4, 0), (4, 3), (2, 3)]))
    sketch, entry = model['timeline'][-2:]
    first, second = (region['loops'][0]['curves'] for region in entry['profiles'])
    assert len(set(first) & set(second)) == 1
    assert len([row for row in sketch['lines'] if not row['construction']]) == 7
    validate(model)


def test_a_model_face_revolves_up_to_a_vertex():
    to = obj('BRepVertex', geometry=pt(3, 2, 1))
    model = face_revolve(world_line((1, 0, 0), (1, 0, 5)),
                         extentDefinition=obj('ToEntityExtentDefinition', entity=to))
    assert model['timeline'][-1]['kind'] == 'revolve'
    assert model['timeline'][-1]['to_point_mm'] == [30, 20, 10]
    validate(model)


@pytest.mark.parametrize('axis, faces, reason', [
    (world_line((2, 0, 0), (2, 0, 5)), (), 'does not lie in the profile plane'),
    (world_line((1, 0, 0), (2, 0, 5)), (), 'does not lie in the profile plane'),
    (world_line((1, 0, 0), (1, 0, 5)), (obj('BRepFace', geometry=obj('Cylinder')),), 'a profile face is curved'),
    (world_line((1, 0, 0), (1, 0, 5)), (flat_face_at(1, [(1, 0), (2, 0), (2, 3)]),
                                        flat_face_at(2, [(1, 0), (2, 0), (2, 3)])), 'not in one plane'),
])
def test_a_model_face_revolve_that_is_not_proven_stays_out(axis, faces, reason):
    model = face_revolve(axis, *faces)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'unsupported' and reason in entry['reason']
    assert [row['kind'] for row in model['timeline']] == ['sketch', 'extrude', 'unsupported']


@pytest.mark.parametrize('away, edge, kept', [
    (5e-7, {}, True),                                      # within the distance Fusion takes for none
    (2e-6, {}, False),
    (2e-6, dict(isTolerant=False, tolerance=1e-4), False),
    (2e-5, dict(isTolerant=True, tolerance=3e-5), True),   # the edge states how loosely it fits
    (4e-5, dict(isTolerant=True, tolerance=3e-5), False),
    (2e-4, dict(isTolerant=True, tolerance=1e-3), False),  # more than the export's own accuracy
])
def test_a_model_face_boundary_lies_in_its_plane_as_closely_as_fusion_states(away, edge, kept):
    face = flat_face_at(1, [(0, 0), (4, 0), (4, 3)])
    first = face.loops[0].edges[0]
    vars(first).update(edge)
    first.geometry.startPoint = pt(1 + away, 0, 0)
    feature = obj('ExtrudeFeature', profile=face, operation=0,
                  extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(.5)))
    design, _ = box_design([fakes.timeline_object(feature, 'Face extrusion')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == ('extrude' if kept else 'unsupported')
    if not kept:
        assert f"leaves its plane by {away * 10:.2g} mm" in entry['reason']


def axis_beside(origin, x, y, start=(0, 0), end=(0, 2), reading=None):
    """The box's profile, revolved about the first line of a second sketch: both sketches have an l1."""
    from extract.model import _extract_part
    line = fakes.sketch_line(start, end, "guide")
    guide = fakes.fake_sketch("skg", lines=[line])
    guide.transform = fakes.transform(origin, x, y, geometry_cross(x, y))
    line.parentSketch = guide
    design, own = box_design()
    turn = obj("RevolveFeature", profile=fakes.profile_for(own), operation=3, axis=line,
               angleOne=fakes.param(math.pi))
    design.timeline = fakes.Timeline([fakes.timeline_object(own, "Sketch1"), fakes.timeline_object(guide, "Guide"),
                                      fakes.timeline_object(turn, "Revolve1")])
    return extract_design(fakes.fake_app(), design) if reading is None else _extract_part(
        fakes.fake_app(), design, reading=reading)


def geometry_cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


@pytest.mark.parametrize("x, y, direction", [
    ((1, 0, 0), (0, 1, 0), [0, 1, 0]),
    ((0, 0, 1), (1, 0, 0), [1, 0, 0]),  # a sketch square to the profile's that meets it in the line
])
def test_a_revolve_axis_in_another_sketch_is_not_taken_for_a_line_of_the_profile(x, y, direction):
    model = axis_beside((-1, 0.5, 0), x, y)
    own, _guide, entry = model["timeline"]
    assert entry["kind"] == "revolve", entry
    assert entry["axis"]["entity"] != "l1"
    line = next(row for row in own["lines"] if row["id"] == entry["axis"]["entity"])
    assert line["construction"] and line["start"] == pytest.approx([-10, 5])
    assert entry["axis"]["point"] == pytest.approx([-10, 5, 0])
    assert entry["axis"]["direction"] == pytest.approx(direction)
    validate(model)


@pytest.mark.parametrize("origin, x, y", [((-1, 0, 1), (1, 0, 0), (0, 1, 0)), ((-1, 0, 0), (1, 0, 0), (0, 0, 1))])
def test_a_revolve_axis_in_another_sketch_must_lie_in_the_profile_plane(origin, x, y):
    entry = axis_beside(origin, x, y)["timeline"][-1]
    assert entry["kind"] == "unsupported" and "does not lie in the profile plane" in entry["reason"]


@pytest.mark.parametrize("y", [(0, 1, 0), (0, 0.8, 0.6)])
def test_a_revolve_axis_beside_the_profile_plane_is_tried_where_it_falls_onto_it(y):
    from extract import versions
    plain, trial = versions.Reading(), versions.Reading(trying=True)
    assert axis_beside((-1, 0, 1), (1, 0, 0), y, reading=plain)["timeline"][-1]["kind"] == "unsupported"
    assert plain.ctx.tried == ["Revolve1"]
    own, _guide, entry = axis_beside((-1, 0, 1), (1, 0, 0), y, reading=trial)["timeline"]
    assert entry["kind"] == "revolve", entry
    line = next(row for row in own["lines"] if row["id"] == entry["axis"]["entity"])
    assert line["start"] == pytest.approx([-10, 0]) and line["end"] == pytest.approx([-10, 1])
    assert entry["axis"]["point"] == pytest.approx([-10, 0, 0])
    assert entry["axis"]["direction"] == pytest.approx([0, 1, 0])


def test_a_revolve_axis_square_to_the_profile_plane_isnt_tried():
    from extract import versions
    trial = versions.Reading(trying=True)
    assert axis_beside((-1, 0, 1), (1, 0, 0), (0, 0, 1), reading=trial)["timeline"][-1]["kind"] == "unsupported"
    assert trial.ctx.tried == []


def test_nonplanar_model_face_extrude_refuses():
    feature = obj('ExtrudeFeature', profile=obj('BRepFace', geometry=obj('Cylinder')))
    design, _ = box_design([fakes.timeline_object(feature, 'Face extrusion')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert "a profile face is curved" in entry['reason']


@pytest.mark.parametrize('key', ['inputFaces', 'inputEntities', 'entities'])
@pytest.mark.parametrize('distance', [-.2, .2])
def test_offset_faces_input_selection_preserves_signed_side(key, distance):
    face = obj('BRepFace', pointOnFace=pt(1, 2, 3))
    feature = obj('OffsetFacesFeature', distance=fakes.param(distance), **{key: [face]})
    design, _ = box_design([fakes.timeline_object(feature, 'Offset')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'offset_faces'
    assert entry['faces'] == [[10, 20, 30]]
    assert entry['distance_mm'] == distance * 10


def test_offset_faces_native_input_and_missing_distance():
    from extract.features import extract_offset_faces, Unsupported
    face = obj('BRepFace', pointOnFace=pt(1, 2, 3))
    proxy = obj('BRepFace', assemblyContext=NS(), nativeObject=face,
                pointOnFace=pt(9, 9, 9))
    feature = obj('OffsetFacesFeature', inputFaces=[proxy], distance=-.1)
    assert extract_offset_faces(feature, 'f', 'Offset', False, NS())['faces'] == [[10, 20, 30]]
    feature.distance = None
    with pytest.raises(Unsupported, match='signed distance'):
        extract_offset_faces(feature, 'f', 'Offset', False, NS())


def test_model_face_profile_reversed_tilted_arc():
    from extract.features import _face_profile
    face = obj('BRepFace', isParamReversed=True,
        geometry=obj('Plane', origin=pt(2, 0, 0), normal=pt(1, 0, 0)),
        loops=[NS(isOuter=True, edges=[NS(geometry=obj('Arc3D', center=pt(2, 0, 0),
            normal=pt(1, 0, 0), startPoint=pt(2, 1, 0), endPoint=pt(2, 0, 1),
            radius=1, startAngle=0, endAngle=math.pi/2)),
            NS(geometry=obj('Line3D', startPoint=pt(2, 0, 1), endPoint=pt(2, 1, 0)))])])
    sketch, refs = _face_profile(face, 'f')
    assert sketch['arcs'][0]['sweep_deg'] == -90
    assert sketch['arcs'][0]['radius_mm'] == 10
    assert refs[0]['loops'][0]['curves'] == ['e1', 'e2']


def edge_of(curve, start=None, end=None, middle=None, extents=None, **more):
    """An edge at z = 2 cm with its ends, a point on it, and its range on the curve."""
    at = lambda p: pt(p[0], p[1], 2)
    if start is not None:
        more.update(startVertex=NS(geometry=at(start)), endVertex=NS(geometry=at(end or start)))
    if middle is not None:
        more['pointOnEdge'] = at(middle)
    if extents:
        more['evaluator'] = NS(getParameterExtents=lambda: (True, *extents))
    return obj('BRepEdge', geometry=curve, **more)


def straight_edge(a, b):
    return edge_of(obj('Line3D', startPoint=pt(*a, 2), endPoint=pt(*b, 2)), a, b)


def spline_curve(points, degree=2, knots=(0, 0, 0, 1, 1, 1), **more):
    return fakes.nurbs(**{**dict(isPeriodic=False, isRational=False, degree=degree, knots=list(knots),
                                 controlPoints=[pt(*p, 2) for p in points]), **more})


def face_within(area, outer, *holes):
    """A flat face at z = 2 cm that looks up."""
    loops = [obj('BRepLoop', isOuter=n == 0, edges=edges) for n, edges in enumerate([outer, *holes])]
    return obj('BRepFace', geometry=obj('Plane', origin=pt(0, 0, 2), normal=pt(0, 0, 1)), area=area,
               centroid=pt(1, 1, 2), loops=loops)


def in_face(sketch, x, y):
    """A point of the model, in mm, in the axes of the outline's sketch."""
    plane = sketch['plane']
    away = [a - b for a, b in zip((x, y, 20), plane['origin'])]
    return [sum(a * b for a, b in zip(away, plane[axis])) for axis in ('x_dir', 'y_dir')]


def arch_face(area=16 / 3):
    """A side of 4 cm under a parabola that is 2 cm high: 16/3 cm2. The parabola runs against its loop."""
    curve = spline_curve([(0, 0), (2, 4), (4, 0)])
    return face_within(area, [straight_edge((0, 0), (4, 0)), edge_of(curve, (0, 0), (4, 0), (2, 2))])


def ellipse_curve(kind='Ellipse3D', **more):
    """2 cm by 1 cm about the origin."""
    return obj(kind, center=pt(0, 0, 2), normal=pt(0, 0, 1), majorAxis=pt(1, 0, 0), majorRadius=2, minorRadius=1, **more)


def half_ellipse(side=1, area=math.pi):
    arc = edge_of(ellipse_curve('EllipticalArc3D'), (2, 0), (-2, 0), (0, side))
    return face_within(area, [arc, straight_edge((-2, 0), (2, 0))])


def outline_of(face):
    sketch, refs = features._face_profile(face, 'f')
    return sketch, refs[0]['loops']


def test_a_face_outline_keeps_the_spline_of_an_edge():
    sketch, loops = outline_of(arch_face())
    row, = sketch['splines']
    assert loops == [{'outer': True, 'curves': ['e1', 's1']}]
    assert (row['id'], row['degree'], row['knots']) == ('s1', 2, [0, 0, 0, 1, 1, 1]) and 'weights' not in row
    for point, place in zip(row['points'], ((0, 0), (20, 40), (40, 0))):
        assert point == pytest.approx(in_face(sketch, *place))


@pytest.mark.parametrize('extents', [(0.25, 1), (0.25, 0.75)])
def test_a_face_outline_cuts_a_spline_to_its_edge(extents):
    # The parabola is at x = 4t and y = 8t(1 - t), and the edge is a part of it.
    ends = [(4 * t, 8 * t * (1 - t)) for t in extents]
    t = sum(extents) / 2
    a, b = extents
    under = 16 * ((b * b - a * a) - 2 * (b ** 3 - a ** 3) / 3)
    corners = [ends[1], (ends[1][0], -1), (ends[0][0], -1), ends[0]]
    face = face_within(under + 4 * (b - a), [
        edge_of(spline_curve([(0, 0), (2, 4), (4, 0)]), *ends, (4 * t, 8 * t * (1 - t)), extents),
        *(straight_edge(p, q) for p, q in zip(corners, corners[1:]))])
    sketch, _loops = outline_of(face)
    row, = sketch['splines']
    assert row['knots'] == [a] * 3 + [b] * 3
    for point, place in zip((row['points'][0], row['points'][-1]), ends):
        assert point == pytest.approx(in_face(sketch, *(10 * v for v in place)))


@pytest.mark.parametrize('extents, start, middle', [
    (None, (-1, 0), None), ((0, 4), (-1, 0), (1, 0)), ((1, 5), (0, -1), (0, 1))])
def test_a_closed_spline_is_a_loop_of_its_own(extents, start, middle):
    # A square with corners 1 cm from the origin as a closed spline of degree 1, whose seam is at a corner.
    square = spline_curve([(-1, 0), (0, -1), (1, 0), (0, 1), (-1, 0)], 1, [0, 0, 1, 2, 3, 4, 4])
    sketch, loops = outline_of(face_within(2, [edge_of(square, start, None, middle, extents)]))
    row, = sketch['splines']
    assert loops == [{'outer': True, 'curves': ['s1']}] and row['points'][0] == pytest.approx(row['points'][-1])
    assert len(row['points']) == 5 and row['points'][0] == pytest.approx(in_face(sketch, *(10 * v for v in start)))


def test_a_periodic_spline_is_written_clamped():
    # A closed uniform spline of degree 2 on a square of side 2 cm touches the middle of its sides:
    # 4 cm2 less a third of the half square that each corner's parabola leaves out.
    corners = [(1, 1), (-1, 1), (-1, -1), (1, -1)]
    curve = spline_curve(corners + corners[:2], 2, range(9), isPeriodic=True)
    sketch, _loops = outline_of(face_within(4 - 4 / 6, [edge_of(curve, (0, 1), middle=(0, -1))]))
    row, = sketch['splines']
    assert row['knots'] == [2, 2, 2, 3, 4, 5, 6, 6, 6]
    for point in (row['points'][0], row['points'][-1]):
        assert point == pytest.approx(in_face(sketch, 0, 10))


def test_a_whole_ellipse_and_a_part_of_one_are_exact():
    sketch, loops = outline_of(face_within(2 * math.pi, [edge_of(ellipse_curve())]))
    row, = sketch['splines']
    assert loops[0]['curves'] == ['s1'] and row['degree'] == 2 and len(row['points']) == 9
    assert row['points'][0] == row['points'][-1]
    for side in (1, -1):
        sketch, loops = outline_of(half_ellipse(side))
        row, = sketch['splines']
        assert row['knots'] == [0, 0, 0, 1, 1, 2, 2, 2]
        assert row['weights'] == pytest.approx([1, math.sqrt(.5), 1, math.sqrt(.5), 1])
        assert row['points'][2] == pytest.approx(in_face(sketch, 0, 10 * side))


@pytest.mark.parametrize('degree', [3, 4])
def test_a_conic_that_is_stated_at_a_higher_degree_is_written_at_degree_2(degree):
    # A quarter of a circle of radius 1 cm: x * w, y * w, and w of its control points, raised in degree.
    w = math.sqrt(.5)
    raised = [(1, 0, 1), (w, w, w), (0, 1, 1)]
    while len(raised) <= degree:
        n = len(raised)
        raised = [raised[0], *([(i * a + (n - i) * b) / n for a, b in zip(raised[i - 1], raised[i])]
                               for i in range(1, n)), raised[-1]]
    curve = spline_curve([(x / v, y / v) for x, y, v in raised], degree, [0] * (degree + 1) + [1] * (degree + 1),
                         isRational=True, weights=[v for _x, _y, v in raised])
    sketch, _loops = outline_of(face_within(math.pi / 4, [
        edge_of(curve, (1, 0), (0, 1), (w, w)), straight_edge((0, 1), (0, 0)), straight_edge((0, 0), (1, 0))]))
    row, = sketch['splines']
    assert (row['degree'], row['knots']) == (2, [0, 0, 0, 1, 1, 1])
    assert row['weights'] == pytest.approx([1, w, 1])
    assert row['points'][1] == pytest.approx(in_face(sketch, 10, 10))


def test_a_circle_that_is_split_into_edges_is_written_as_arcs():
    circle = obj('Circle3D', center=pt(0, 0, 2), normal=pt(0, 0, 1), radius=1)
    halves = [edge_of(circle, (1, 0), (-1, 0), (0, side)) for side in (1, -1)]
    sketch, loops = outline_of(face_within(math.pi, halves))
    assert sketch['circles'] == [] and loops[0]['curves'] == ['e1', 'e2']
    assert sorted(row['sweep_deg'] for row in sketch['arcs']) == pytest.approx([-180, 180])


def test_a_hole_with_a_spline_counts_against_the_area():
    square = [straight_edge(a, b) for a, b in (((-3, -3), (3, -3)), ((3, 3), (3, -3)), ((3, 3), (-3, 3)), ((-3, 3), (-3, -3)))]
    face = face_within(36 - 2 * math.pi, square, [edge_of(ellipse_curve())])
    assert outline_of(face)[1][1] == {'outer': False, 'curves': ['s1']}
    face.area = 36
    with pytest.raises(features.Unsupported, match='encloses 2971.68.* states 3600 mm2 .*difference of 628 mm2'):
        outline_of(face)


@pytest.mark.parametrize('face, reason', [
    (lambda: arch_face(5), 'encloses 533.333.* states 500 mm2'),
    (lambda: half_ellipse(area=3), 'difference of'),
    (lambda: face_within(1, [edge_of(spline_curve([(0, 0), (2, 4), (4, 0)]), (0, 0), (4, 0), (2, 2)),
                           straight_edge((0, 0), (3, 0))]), "edges of a loop don't meet: there is a gap of 10 mm"),
    (lambda: face_within(1, [edge_of(spline_curve([(0, 0), (2, 4), (4, 0)]), (0, 0), (3, 1.5)),
                           straight_edge((0, 0), (3, 1.5))]), "doesn't state which one"),
    (lambda: face_within(1, [edge_of(spline_curve([(0, 0), (2, 4), (4, 0)]), (0, 0), (3, 1.5), None, (0, .5)),
                           straight_edge((0, 0), (3, 1.5))]), 'mm from the ends of the edge'),
    (lambda: face_within(1, [edge_of(spline_curve([(0, 0), (2, 4), (4, 0)]))]), "doesn't give the ends"),
    (lambda: face_within(1, [edge_of(spline_curve([(0, 0), (1, 4), (3, 4), (4, 0)], 3, [0] * 4 + [1] * 4, isRational=True,
                                                weights=[1, 2, 2, 1]), (0, 0), (4, 0))]), 'only at degree 2'),
    (lambda: face_within(1, [edge_of(spline_curve([(0, 0), (2, 4), (4, 0)], isPeriodic=True, knots=[0, 1, 2, 3]),
                                   (0, 0))]), '4 knots for 3 control points'),
    (lambda: face_within(1, [edge_of(ellipse_curve('EllipticalArc3D'), (2, 0), (0, 1))]), 'no point on the edge'),
    (lambda: face_within(1, [edge_of(ellipse_curve('EllipticalArc3D'), (2, 0), (0, 1.5), (0, 1))]), 'mm off the ellipse'),
    (lambda: face_within(1, [edge_of(obj('Helix3D'))]), 'Helix3D'),
])
def test_a_face_outline_that_is_not_proven_is_refused(face, reason):
    with pytest.raises(features.Unsupported, match=reason):
        outline_of(face())


def test_a_face_outline_with_a_spline_needs_the_area_of_the_face():
    face = arch_face()
    del face.area
    with pytest.raises(features.Unsupported, match="doesn't state the area"):
        outline_of(face)


def test_faces_that_share_a_spline_share_its_sketch_curve():
    curve = spline_curve([(0, 0), (2, 4), (4, 0)])
    above = face_within(4 * 5 - 16 / 3, [edge_of(curve, (0, 0), (4, 0), (2, 2)), straight_edge((4, 0), (4, 5)),
                                      straight_edge((4, 5), (0, 5)), straight_edge((0, 5), (0, 0))])
    feature = obj('ExtrudeFeature', profile=[arch_face(), above], operation=0,
                  extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(.5)))
    design, _ = box_design([fakes.timeline_object(feature, 'Two faces')])
    sketch, entry = extract_design(fakes.fake_app(), design)['timeline'][-2:]
    assert entry['kind'] == 'extrude', entry
    assert [row['id'] for row in sketch['splines']] == ['s1']
    assert all('s1' in region['loops'][0]['curves'] for region in entry['profiles'])


@pytest.mark.parametrize('face', [arch_face, half_ellipse])
@pytest.mark.parametrize('step', ['extrude', 'revolve', 'sweep', 'loft'])
def test_every_step_with_a_profile_takes_a_free_outline(step, face):
    free = obj('LoftFreeEndCondition')
    made = {
        'extrude': lambda: obj('ExtrudeFeature', profile=face(), operation=0,
                               extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(.5))),
        'revolve': lambda: obj('RevolveFeature', profile=face(), operation=0, axis=obj(
            'BRepEdge', geometry=obj('Line3D', startPoint=pt(-2, 0, 2), endPoint=pt(4, 0, 2))),
            extentDefinition=obj('AngleExtentDefinition', angle=fakes.param(math.pi / 2))),
        'sweep': lambda: obj('SweepFeature', profile=face(), operation=0, orientation=1, path=[NS(entity=obj(
            'BRepEdge', geometry=obj('Line3D', startPoint=pt(0, 0, 2), endPoint=pt(0, 0, 5))))]),
        'loft': lambda: obj('LoftFeature', loftSections=[
            NS(entity=face(), endCondition=free), NS(entity=face(), endCondition=free)],
            centerLineOrRails=NS(count=0), isClosed=False, isSolid=True, operation=0),
    }[step]()
    design, _ = box_design([fakes.timeline_object(made, 'Free outline')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == step, entry
    assert '_path_sketches' not in entry
    rows = {row['id']: row for row in model['timeline'][2:-1]}
    used = entry['sections'] if step == 'loft' else [entry]
    assert len({part['sketch'] for part in used}) == len(used)
    for part in used:
        assert len(rows[part['sketch']]['splines']) == 1
        assert 's1' in part['profiles'][0]['loops'][0]['curves']
    assert any('captured from a model face' in w for w in model['warnings'])
    validate(model)


def test_multi_body_storage_isolates_and_cleans_each_body(tmp_path, monkeypatch):
    import sys
    from extract.features import extract_base
    from extract.common import Context
    deleted = []
    exported = []
    class Bodies(list):
        def add(self, body, base):
            self.append(body)
            base.edited = self
            return body
    class Base:
        edited = ()
        def startEdit(self): pass
        def finishEdit(self):
            # Real Fusion gives every new body its default name here, whatever was set before.
            for body in self.edited:
                body.name = 'Body1'
    class Occurrences:
        def addNewComponent(self, matrix):
            component = NS(bRepBodies=Bodies(), features=NS(baseFeatures=NS(add=Base)))
            return NS(component=component, deleteMe=lambda: deleted.append(component))
    class Manager:
        def createSTEPExportOptions(self, path, component):
            assert len(component.bRepBodies) == 1
            exported.append(component.bRepBodies[0].name)
            return path
        def execute(self, path):
            with open(path, 'w') as stream:
                stream.write('stored')
            return True
    core = NS(Matrix3D=NS(create=lambda: None))
    fusion = NS(TemporaryBRepManager=NS(get=lambda: NS(copy=lambda body: NS(name='copy'))))
    monkeypatch.setitem(sys.modules, 'adsk', NS(core=core, fusion=fusion))
    monkeypatch.setitem(sys.modules, 'adsk.core', core)
    monkeypatch.setitem(sys.modules, 'adsk.fusion', fusion)
    bodies = [NS(name='First'), NS(name='Second')]
    component = NS(bRepBodies=bodies, parentDesign=NS(exportManager=Manager(),
                   rootComponent=NS(occurrences=Occurrences())))
    ctx = Context()
    ctx.step_directory = str(tmp_path)
    result = extract_base(NS(bodies=bodies, parentComponent=component), 't1', 'Stored', False, ctx)
    assert [entry['name'] for entry in result['step_bodies']] == exported == ['First', 'Second']
    # Two for each body: one for its shape and one for its color.
    assert len(deleted) == 4
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('hidden, below, exports', [(True, [], ['whole', 'copy']), (False, ['child'], ['copy']),
                                                    (False, [], ['whole'])])
def test_a_stored_body_is_exported_alone(tmp_path, monkeypatch, hidden, below, exports):
    # Fusion leaves a hidden component's shape out of the STEP file, and adds the parts below it.
    import sys
    from extract.features import extract_base
    from extract.common import Context
    seen, deleted = [], []

    class Bodies(list):
        def add(self, body, base):
            self.append(body)

    class Manager:
        def createSTEPExportOptions(self, path, component):
            return path, component

        def execute(self, options):
            path, component = options
            seen.append(component.label)
            with open(path, 'w') as stream:
                if component.label == 'copy' or not hidden:
                    stream.write("#1=MANIFOLD_SOLID_BREP('%s',#2);" % component.bRepBodies[0].name)
            return True

    def new_component(matrix):
        base = NS(startEdit=lambda: None, finishEdit=lambda: None)
        part = NS(label='copy', bRepBodies=Bodies(), features=NS(baseFeatures=NS(add=lambda: base)))
        return NS(component=part, deleteMe=lambda: deleted.append(part))
    core = NS(Matrix3D=NS(create=lambda: None))
    fusion = NS(TemporaryBRepManager=NS(get=lambda: NS(copy=lambda body: NS(name='Body1'))))
    monkeypatch.setitem(sys.modules, 'adsk', NS(core=core, fusion=fusion))
    monkeypatch.setitem(sys.modules, 'adsk.core', core)
    monkeypatch.setitem(sys.modules, 'adsk.fusion', fusion)
    body = NS(name='Cover')
    design = NS(exportManager=Manager(), rootComponent=NS(occurrences=NS(addNewComponent=new_component)))
    component = NS(label='whole', bRepBodies=[body], occurrences=below, parentDesign=design)
    ctx = Context()
    ctx.step_directory = str(tmp_path)
    result = extract_base(NS(bodies=[body], parentComponent=component), 't1', 'Stored', False, ctx)
    assert seen == exports
    # Each copy is made twice: once for its shape and once for its color.
    assert len(deleted) == 2 * exports.count('copy')
    assert result['step_bodies'] == [dict(name='Cover', step_text="#1=MANIFOLD_SOLID_BREP('Cover',#2);")]


@pytest.mark.parametrize("heal", [True, False])
@pytest.mark.parametrize("property_name", ["isHealing", "heal", "isHeal"])
@pytest.mark.parametrize("selection_name", ["deletedFaces", "faces", "inputFaces"])
def test_delete_faces_input_state(heal, property_name, selection_name):
    design, _ = box_design()
    marker = design.timeline.markerPosition

    class Delete:
        objectType = "adsk::fusion::DeleteFaceFeature"

        @property
        def picks(self):
            assert design.timeline.markerPosition == marker
            return [obj("BRepFace", pointOnFace=pt(2, 1.5, 1)),
                    obj("BRepFace", pointOnFace=pt(1, 0, 0))]

    setattr(Delete, selection_name, Delete.picks)
    feature = Delete()
    setattr(feature, property_name, heal)
    entries = list(design.timeline._items)
    entries.append(fakes.timeline_object(feature, "Delete"))
    design.timeline = fakes.Timeline(entries)
    model = extract_design(fakes.fake_app(), design)
    entry = model["timeline"][-1]
    assert entry["kind"] == "delete_faces"
    assert entry["heal"] is heal
    assert entry["faces"] == [[20, 15, 10], [10, 0, 0]]
    assert design.timeline.markerPosition == marker + 1
    validate(model)


@pytest.mark.parametrize("attrs,reason", [
    ({"deletedFaces": []}, "the deleted faces can't be read"),
    ({"deletedFaces": [obj("BRepFace", pointOnFace=pt(float('nan'), 0, 0))]},
     "the deleted faces can't be read"),
])
def test_delete_faces_invalid_inputs(attrs, reason):
    feature = obj("DeleteFaceFeature", **attrs)
    design, _ = box_design([fakes.timeline_object(feature, "Delete")])
    entry = extract_design(fakes.fake_app(), design)["timeline"][-1]
    assert entry["kind"] == "unsupported"
    assert reason in entry["reason"]


def test_delete_faces_unreadable_heal_falls_back():
    from extract.features import extract_delete_faces

    class Delete:
        deletedFaces = [obj("BRepFace", pointOnFace=pt(0, 0, 0))]
        heal = False

        @property
        def isHealing(self):
            raise RuntimeError("unavailable")

    assert extract_delete_faces(Delete(), "t1", "Delete", False, None)["heal"] is False


@pytest.mark.parametrize("attrs", [{}, {"heal": 1}])
def test_delete_faces_without_a_readable_heal_setting_heal(attrs):
    feature = obj("DeleteFaceFeature", deletedFaces=[obj("BRepFace", pointOnFace=pt(0, 0, 0))], **attrs)
    design, _ = box_design([fakes.timeline_object(feature, "Delete")])
    entry = extract_design(fakes.fake_app(), design)["timeline"][-1]
    assert entry["kind"] == "delete_faces"
    assert entry["heal"] is True


@pytest.mark.parametrize('separation', [0, 2])
@pytest.mark.parametrize('offset,normal,reason', [
    (0, (0, 0, -1), None),
    (1, (0, 0, 1), 'the profile faces are not in one plane'),
    (0, (0, 1, 0), 'the profile faces are not in one plane'),
])
def test_multiple_model_faces_use_common_frame(offset, normal, reason, separation):
    def face(vertices, z, n):
        return obj('BRepFace', geometry=obj('Plane', origin=pt(0, 0, z), normal=pt(*n)),
                   loops=[obj('BRepLoop', isOuter=True, edges=[
                       obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(*a, z), endPoint=pt(*b, z)))
                       for a, b in zip(vertices, vertices[1:] + vertices[:1])])])
    a = face([(0, 0), (1, 0), (1, 1), (0, 1)], 0, (0, 0, 1))
    b = face([(1+separation, 0), (2+separation, 0),
              (2+separation, 1), (1+separation, 1)], offset, normal)
    a.loops.append(obj('BRepLoop', isOuter=False, edges=[obj('BRepEdge', geometry=obj(
        'Circle3D', center=pt(.5, .5, 0), normal=pt(0, 0, 1), radius=.1))]))
    feature = obj('ExtrudeFeature', profile=[a, b], operation=0,
                  extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(.5)))
    design, _ = box_design([fakes.timeline_object(feature, 'Synthetic extrusion')])
    model = extract_design(fakes.fake_app(), design)
    if reason:
        assert reason in model['timeline'][-1]['reason']
        return
    sketch, entry = model['timeline'][-2:]
    assert len(entry['profiles']) == 2
    assert len(sketch['lines']) == (8 if separation else 7)
    assert entry['profiles'][0]['loops'][1]['outer'] is False
    assert len(sketch['circles']) == 1
    picks = [set(p['loops'][0]['curves']) for p in entry['profiles']]
    assert len(picks[0] & picks[1]) == (0 if separation else 1)
    validate(model)


@pytest.mark.parametrize('target_side', [0, 1])
@pytest.mark.parametrize('operation', [0, 1, 2, 3])
def test_extrude_mixed_planar_extents(target_side, operation):
    design, _ = box_design()
    feature = design.timeline.item(1).entity
    feature.operation = operation
    feature.hasTwoExtents = True
    feature.startExtent = obj('OffsetStartDefinition', offset=fakes.param(.2))
    sides = [obj('DistanceExtentDefinition', distance=fakes.param(.7)) for _ in range(2)]
    sides[target_side] = obj('ToEntityExtentDefinition', entity=obj('ConstructionPlane',
        # The offset goes along the plane's normal, which points away from the sketch on both sides.
        geometry=NS(origin=pt(0, 0, 1.2 if target_side == 0 else -.8), normal=pt(0, 0, 1 if target_side == 0 else -1))),
        offset=fakes.param(.1))
    feature.extentOne, feature.extentTwo = sides
    result = extract_design(fakes.fake_app(), design)
    entry = result['timeline'][1]
    assert entry['extent'] == {'type': 'two_sides',
        'distance_mm': 11 if target_side == 0 else 7,
        'distance2_mm': 11 if target_side == 1 else 7}
    assert entry['operation'] == {0: 'join', 1: 'cut', 2: 'intersect', 3: 'new'}[operation]
    validate(result)


def test_extrude_slanted_target_names_missing_limit_support():
    design, _ = box_design()
    design.timeline.item(1).entity.extentOne = obj('ToEntityExtentDefinition',
        entity=obj('BRepFace', geometry=NS(origin=pt(0, 0, 2), normal=pt(0, 1, 1))))
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['kind'] == 'unsupported'
    assert "couldn't find where the profile meets its target" in entry['reason']


class UnavailableExtrudeTarget:
    objectType = 'adsk::fusion::ToEntityExtentDefinition'
    offset = fakes.param(.1)

    @property
    def entity(self):
        raise RuntimeError('InternalValidationError targets.size()')


@pytest.mark.parametrize('fallback', [True, False])
def test_extrude_target_validation_failure(fallback):
    design, _ = box_design()
    definition = UnavailableExtrudeTarget()
    if fallback:
        definition.toEntity = obj('ConstructionPlane',
            geometry=NS(origin=pt(0, 0, 2), normal=pt(0, 0, 1)))
    design.timeline.item(1).entity.extentOne = definition
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    if fallback:
        assert entry['extent'] == {'type': 'distance', 'distance_mm': 21, 'direction': 'positive'}
    else:
        assert entry['kind'] == 'unsupported'
        assert entry['reason'].startswith('ExtrudeFeature Extrude1: extrude up to an object: Fusion does not give the object it ends at, and ')


@pytest.mark.parametrize('target_side', [0, 1])
def test_extrude_mixed_point_target_names_missing_second_kind(target_side):
    design, _ = box_design()
    feature = design.timeline.item(1).entity
    feature.hasTwoExtents = True
    sides = [obj('DistanceExtentDefinition', distance=fakes.param(.7)) for _ in range(2)]
    sides[target_side] = obj('ToEntityExtentDefinition', entity=NS(pointOnFace=pt(0, 0, 2)))
    feature.extentOne, feature.extentTwo = sides
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['kind'] == 'unsupported'
    assert entry['reason'] == ('ExtrudeFeature Extrude1: two-sided extrude: one side ends at a point and the other at a distance. '
                               'SolidCraft requires a distance on both sides')


def test_extrude_body_target_names_missing_limit_support():
    design, _ = box_design()
    design.timeline.item(1).entity.extentOne = obj('ToEntityExtentDefinition', entity=obj('BRepBody'))
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    assert entry['kind'] == 'unsupported'
    assert "couldn't find where the profile meets its target" in entry['reason']


def _square(low, high):
    points = [pt(low, low, 0), pt(high, low, 0), pt(high, high, 0), pt(low, high, 0), pt(low, low, 0)]
    evaluator = NS(getParameterExtents=lambda: (True, 0, 1), getStrokes=lambda *args: (True, points))
    return NS(profileCurves=[NS(geometry=NS(evaluator=evaluator))])


@pytest.mark.parametrize('kind', ['ConstructionPlane', 'BRepFace'])
@pytest.mark.parametrize('height', [3, -3])
@pytest.mark.parametrize('outward', [1, -1])
@pytest.mark.parametrize('offset', [.2, -.2])
def test_flat_target_and_start_offsets_go_outward_from_the_object(kind, height, outward, offset):
    from extract.features import _extrude_to_entity
    profile = fakes.profile_for(fakes.box_sketch())
    # A face states its outside only through its evaluator: its plane's normal may point inward.
    plane = NS(origin=pt(0, 0, height), normal=pt(0, 0, outward if kind == 'ConstructionPlane' else -outward))
    entity = obj(kind, geometry=plane, pointOnFace=pt(1, 1, height),
                 evaluator=NS(getNormalAtPoint=lambda point: (True, pt(0, 0, outward))))
    end = (height + outward * offset) * 10
    extent = _extrude_to_entity(obj('ToEntityExtentDefinition', entity=entity, offset=fakes.param(offset)), profile, 0)
    assert extent['type'] == 'distance'
    assert extent['distance_mm'] * (1 if extent['direction'] == 'positive' else -1) == pytest.approx(end)

    design, _ = box_design()
    design.timeline.item(1).entity.startExtent = obj('FromEntityStartDefinition', entity=entity, offset=fakes.param(offset))
    assert extract_design(fakes.fake_app(), design)['timeline'][1]['start_offset_mm'] == pytest.approx(end)


def _ray_setup(monkeypatch, heights, loops=None, reaches=lambda x, y: True):
    """A profile at z = 0 and a component whose faces lines along z meet at the given heights.

    As in Fusion, only the component can find faces along a line (a body can't), a one-sided
    extrude doesn't state its direction, and the hits come back in no useful order."""
    import sys
    core = NS(Point3D=NS(create=pt), Vector3D=NS(create=pt), ObjectCollection=NS(create=list))
    fusion = NS(BRepEntityTypes=NS(BRepFaceEntityType=1))
    monkeypatch.setitem(sys.modules, 'adsk', NS(core=core, fusion=fusion))
    monkeypatch.setitem(sys.modules, 'adsk.core', core)
    monkeypatch.setitem(sys.modules, 'adsk.fusion', fusion)
    body, other = obj('BRepBody', name='Target'), obj('BRepBody', name='Other')
    # Every face of the target points up, so an extrude from above meets it head on.
    outward = NS(getNormalAtPoint=lambda point: (True, pt(0, 0, 1)))
    faces = {z: obj('BRepFace', body=body, evaluator=outward) for z in heights}
    near = obj('BRepFace', body=other)
    calls = []

    def find(origin, ray, kind, tolerance, visible_only, points):
        calls.append((origin, ray.z))
        found = [(z, face) for z, face in faces.items() if (z - origin.z) * ray.z > 0 and reaches(origin.x, origin.y)]
        found.append((origin.z + ray.z * .5, near))  # another body in between
        points.extend(pt(origin.x, origin.y, z) for z, _face in found)
        return [face for _z, face in found]

    body.parentComponent = NS(findBRepUsingRay=find)
    profile = fakes.profile_for(fakes.box_sketch())
    profile.profileLoops = loops or [_square(0, 4)]
    profile.areaProperties = lambda: NS(centroid=pt(2, 2, 0))
    return body, faces, profile, calls


@pytest.mark.parametrize('height', [2, -2])
@pytest.mark.parametrize('surface', ['Plane', 'Cylinder', 'Cone', 'Sphere', 'Torus'])
def test_extrude_evaluated_terminal_face(monkeypatch, surface, height):
    from extract.features import _extrude_to_entity, Unsupported
    _body, faces, profile, _calls = _ray_setup(monkeypatch, [height, height * 2])
    target = faces[height]
    target.pointOnFace = pt(50, 50, height)  # not under the profile, which must not matter
    target.geometry = obj(surface)
    if surface == 'Plane':
        target.geometry.origin, target.geometry.normal = pt(0, 0, height), pt(0, 1, 1)
    definition = obj('ToEntityExtentDefinition', entity=target)
    assert _extrude_to_entity(definition, profile, 0) == {
        'type': 'to_entity', 'point_mm': [20, 20, height * 10], 'extend_to_face': False}
    target.geometry = obj('NurbsSurface')
    with pytest.raises(Unsupported, match="SolidCraft can't end on this kind of face: NurbsSurface"):
        _extrude_to_entity(definition, profile, 0)


@pytest.mark.parametrize('height,along', [(2, 1), (-2, -1)])
@pytest.mark.parametrize('offset', [-.3, .2])
def test_slanted_face_offset(monkeypatch, offset, height, along):
    from extract.features import _extrude_to_entity
    _body, faces, profile, _calls = _ray_setup(monkeypatch, [height])
    faces[height].geometry = obj('Plane', origin=pt(0, 0, height), normal=pt(0, 1, 1))
    result = _extrude_to_entity(obj('ToEntityExtentDefinition', entity=faces[height], offset=fakes.param(offset)), profile, 0)
    assert result['to_offset'] == pytest.approx(along * offset * 10)
    assert result['point_mm'] == [20, 20, height * 10]


@pytest.mark.parametrize('heights,expected', [([5, 3], 30), ([-5, -3], -30)])
def test_body_target_takes_the_nearest_face(monkeypatch, heights, expected):
    from extract.features import _extrude_to_entity
    body, _faces, profile, _calls = _ray_setup(monkeypatch, heights)
    result = _extrude_to_entity(obj('ToEntityExtentDefinition', entity=body), profile, 0)
    assert result['point_mm'] == [20, 20, expected]


def test_target_search_stays_inside_the_profile(monkeypatch):
    from extract.features import _extrude_to_entity
    # A ring: its centroid lies in the hole, and only its right side is over the target.
    body, _faces, profile, calls = _ray_setup(monkeypatch, [3], loops=[_square(0, 4), _square(1, 3)],
                                             reaches=lambda x, y: x > 3)
    result = _extrude_to_entity(obj('ToEntityExtentDefinition', entity=body), profile, 0)
    assert result['point_mm'][0] > 30 and result['point_mm'][2] == 30
    assert not any(1 < origin.x < 3 and 1 < origin.y < 3 for origin, _way in calls)


@pytest.mark.parametrize('heights,reason', [([], "doesn't meet its target"), ([3, -3], 'both sides')])
def test_unclear_target_is_refused(monkeypatch, heights, reason):
    from extract.features import _extrude_to_entity, Unsupported
    body, _faces, profile, _calls = _ray_setup(monkeypatch, heights)
    with pytest.raises(Unsupported, match=reason):
        _extrude_to_entity(obj('ToEntityExtentDefinition', entity=body), profile, 0)


def test_target_in_another_component_is_refused(monkeypatch):
    from extract.features import _extrude_to_entity, Unsupported
    body, _faces, profile, _calls = _ray_setup(monkeypatch, [3])
    profile.parentSketch.parentComponent = NS(name='Other component')
    with pytest.raises(Unsupported, match='another component'):
        _extrude_to_entity(obj('ToEntityExtentDefinition', entity=body), profile, 0)


@pytest.mark.parametrize('selection', ['inputEntities', 'inputFaces'])
def test_delete_faces_skips_empty_result_selection(selection):
    feature = obj('DeleteFaceFeature', deletedFaces=[], faces=[])
    setattr(feature, selection, [obj('BRepFace', pointOnFace=pt(1, 2, 3))])
    design, _ = box_design([fakes.timeline_object(feature, 'Delete')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'delete_faces'
    assert entry['faces'] == [[10, 20, 30]]


@pytest.mark.parametrize('selection', ['entity', 'bodies'])
@pytest.mark.parametrize('occurrence', [False, True])
def test_remove_resolves_stated_inputs(selection, occurrence):
    body = obj('BRepBody', name='Body1')
    proxy = obj('BRepBody', nativeObject=body, name='Proxy')
    entity = obj('Occurrence', bRepBodies=[proxy]) if occurrence else proxy
    feature = obj('RemoveFeature', **{selection: entity if selection == 'entity' else [entity]})
    design, _ = box_design([fakes.timeline_object(feature, 'Remove')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'remove'
    assert entry['bodies'] == ['Body1']
    validate(extract_design(fakes.fake_app(), design))


NO_SHAPE_TYPES = ["RigidGroup", "MotionLink", "TangentRelationship", "Canvas", "Decal", "UserCoordinateSystem"]


@pytest.mark.parametrize("position", [0, 1, 2])
@pytest.mark.parametrize("kind", NO_SHAPE_TYPES)
def test_an_item_without_shape_keeps_the_features(kind, position):
    design, _ = box_design()
    expected = extract_design(fakes.fake_app(), design)["timeline"]
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    entries.insert(position, fakes.timeline_object(obj(kind), "Item1"))
    design.timeline = fakes.Timeline(entries)
    model = extract_design(fakes.fake_app(), design)
    # Same steps with the same ids: the skipped item leaves no gap in the numbering.
    assert model["timeline"] == expected
    assert [(t["id"], t["kind"]) for t in model["timeline"]] == [("t1", "sketch"), ("t2", "extrude")]
    info, lost = model["warnings"]
    assert info == f"Info: Item1: {kind} carries no geometry; skipped"
    assert lost.startswith("Item1: the ") and "isn't carried over" in lost
    validate(model)


@pytest.mark.parametrize("kind", NO_SHAPE_TYPES)
def test_a_suppressed_item_without_shape_loses_nothing(kind):
    design, _ = box_design([fakes.timeline_object(obj(kind), "Item1", True)])
    model = extract_design(fakes.fake_app(), design)
    assert [t["kind"] for t in model["timeline"]] == ["sketch", "extrude"]
    assert model["warnings"] == [f"Info: Item1: suppressed {kind} skipped"]


@pytest.mark.parametrize("kind", ["SomeNewFeature", "Feature"])
def test_an_unknown_type_still_falls_back_to_stored_shape(monkeypatch, kind):
    from extract import features

    def stored(feature, tid, name, suppressed, ctx):
        return dict(id=tid, name=name, kind="empty_base", suppressed=suppressed)
    monkeypatch.setattr(features, "extract_base", stored)
    design, _ = box_design([fakes.timeline_object(obj("RigidGroup"), "Group1"),
                            fakes.timeline_object(obj(kind), "Odd1")])
    design.allComponents[0].name = "Block"
    model = extract_design(fakes.fake_app(), design)
    assert [t["id"] for t in model["timeline"]] == ["stored1"]
    assert any("Odd1" in w and "kept as stored geometry" in w for w in model["warnings"])
    assert not any("Group1" in w and "stored geometry" in w for w in model["warnings"])


def copied_body_design(later=(), source_attrs=(), copy_attrs=()):
    """The 40 x 30 x 10 mm box, pasted in place as Body2, then the given steps."""
    design, _ = box_design()
    component = design.allComponents[0]
    props = NS(volume=12.0, area=38.0, centerOfMass=pt(2, 1.5, 0.5))

    def body(name, attrs):
        return obj("BRepBody", **{**dict(name=name, isSolid=True, faces=[NS()] * 6, physicalProperties=props,
                                         parentComponent=component), **dict(attrs)})
    source, copied = body("Body1", source_attrs), body("Body2", copy_attrs)
    # Fusion lists only the bodies that exist where the timeline stands.
    made = [(2, source), (3, copied)]

    class Present:
        def __iter__(self):
            return iter([b for step, b in made if design.timeline.markerPosition >= step])

        def __getitem__(self, index):
            return made[index][1]
    component.bRepBodies = Present()
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    entries[1].entity.bodies = [source]
    # Fusion gives the step's own body only once the timeline stands after it.
    feature = type("Copy", (), {
        "objectType": "adsk::fusion::CopyPasteBody", "parentComponent": component, "sourceBody": [source],
        "bodies": property(lambda self: [copied] if design.timeline.markerPosition >= 3 else [])})()
    for step in later:
        step.parentComponent = component
    design.timeline = fakes.Timeline(entries + [fakes.timeline_object(feature, "CopyPasteBody1")] + [
        fakes.timeline_object(step, f"Later{i + 1}") for i, step in enumerate(later)])
    return design


def copied_edge(body):
    return obj("BRepEdge", pointOnEdge=pt(4, 3, 0.5), body=NS(name=body))


def copied_fillet(*bodies):
    return obj("FilletFeature", edgeSets=[obj("ConstantRadiusFilletEdgeSet", radius=fakes.param(0.2),
                                              edges=[copied_edge(b) for b in bodies])])


def copied_cut(targets):
    sketch = fakes.box_sketch("sk2", 1.0, 1.0)
    sketch.name = "Sketch2"
    return obj("ExtrudeFeature", profile=fakes.profile_for(sketch), operation=1, hasTwoExtents=False,
               extentDefinition=obj("DistanceExtentDefinition", distance=fakes.param(1.0)),
               taperAngle=fakes.param(0.0), participantBodies=[obj("BRepBody", name=t) for t in targets])


def test_copied_body_is_a_second_instance_in_place():
    model = extract_design(fakes.fake_app(), copied_body_design())
    assert [t["kind"] for t in model["timeline"]] == ["sketch", "extrude", "rectangular_pattern"]
    assert model["timeline"][-1]["parameters"] == {
        "bodies": ["Body1"], "join": False, "dir1": [1, 0, 0], "count1": 2,
        "distance1": "count_spacing", "spacing1": 0, "name": "CopyPasteBody1", "body_name": "Body2"}
    assert [b["name"] for b in model["bodies"]] == ["Body1", "Body2"]
    assert model["warnings"] == []
    validate(model)


def test_cut_on_the_copy_only_names_the_copy():
    model = extract_design(fakes.fake_app(), copied_body_design([copied_cut(["Body2"])]))
    assert [t["kind"] for t in model["timeline"]] == ["sketch", "extrude", "rectangular_pattern", "sketch", "extrude"]
    copied, cut = model["timeline"][2], model["timeline"][-1]
    assert copied["parameters"]["body_name"] == "Body2"
    assert cut["operation"] == "cut"
    assert cut["targets"] == ["Body2"]
    validate(model)


@pytest.mark.parametrize("body", ["Body1", "Body2"])
def test_fillet_after_a_copied_body_names_its_body(body):
    model = extract_design(fakes.fake_app(), copied_body_design([copied_fillet(body)]))
    fillet = model["timeline"][-1]
    assert fillet["kind"] == "fillet" and fillet["body"] == body
    assert fillet["edge_sets"][0]["edges"] == [{"point": [40, 30, 5]}]
    validate(model)


def copied_draft(body):
    wall = _wall((4, 1.5, .5), (1, 0, 0))
    wall.body = NS(name=body)
    return obj("DraftFeature", draftType=0,
               plane=NS(geometry=obj("Plane", origin=pt(0, 0, 0), normal=pt(0, 0, 1))),
               draftDefinition=obj("AngleExtentDefinition", angle=fakes.param(math.pi / 60)),
               inputFaces=[wall], faces=[_leaning(3)])


def test_draft_after_a_copied_body_names_its_body():
    model = extract_design(fakes.fake_app(), copied_body_design([copied_draft("Body2")]))
    assert model["timeline"][-1]["parameters"]["body"] == "Body2"
    validate(model)


def copied_chamfer():
    return obj("ChamferFeature", edgeSets=[obj("EqualDistanceChamferEdgeSet", distance=fakes.param(0.1),
                                               edges=[copied_edge("Body2")])])


def copied_offset():
    return obj("OffsetFacesFeature", distance=fakes.param(0.2),
               faces=[obj("BRepFace", pointOnFace=pt(2, 1.5, 1), body=NS(name="Body2"))])


@pytest.mark.parametrize("step, reason", [
    (copied_chamfer, "which body this chamfer step picks"),
    (lambda: copied_fillet("Body1", "Body2"), "picks must be on one body"),
    (lambda: copied_fillet("Other"), "picks must be on one body"),
    (lambda: copied_cut([]), "must be stated by name"),
])
def test_steps_that_cannot_name_the_copied_body_are_refused(step, reason):
    model = extract_design(fakes.fake_app(), copied_body_design([step()]))
    refusals = [w for w in model["warnings"] if w.startswith("Later1: ")]
    assert len(refusals) == 1 and reason in refusals[0]
    assert not any(w.startswith("CopyPasteBody1: ") for w in model["warnings"])


def test_an_offset_after_a_copied_body_names_its_body():
    step = extract_design(fakes.fake_app(), copied_body_design([copied_offset()]))["timeline"][-1]
    assert (step["kind"], step["body"]) == ("offset_faces", "Body2")


def test_a_point_is_enough_once_only_one_body_is_left():
    design = copied_body_design([copied_chamfer()])
    component = design.allComponents[0]
    both = component.bRepBodies
    # The source is removed before the chamfer: only the copy is left there.
    remove = obj("RemoveFeature", bodies=[both[0]], parentComponent=component)
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    entries.insert(3, fakes.timeline_object(remove, "Remove1"))
    design.timeline = fakes.Timeline(entries)

    class Rolled:
        name = "Component"
        bRepBodies = property(lambda self: both if design.timeline.markerPosition < 4 else [both[1]])
    rolled = Rolled()
    design.allComponents = [rolled]
    for entry in entries:
        entry.entity.parentComponent = rolled
    both[0].parentComponent = both[1].parentComponent = rolled
    model = extract_design(fakes.fake_app(), design)
    assert [t["kind"] for t in model["timeline"]] == [
        "sketch", "extrude", "rectangular_pattern", "remove", "chamfer"]


@pytest.mark.parametrize("source_attrs, copy_attrs, reason", [
    ({}, {"physicalProperties": NS(volume=12.0, area=38.0, centerOfMass=pt(3, 1.5, 0.5))}, "in the place"),
    ({}, {"isSolid": False}, "only solid bodies"),
    ({}, {"name": "Body1"}, "exactly one body"),
    ({}, {"name": ""}, "no readable name"),
    ({"parentComponent": None}, {}, "component of the source"),
])
def test_unsettled_copied_bodies_are_refused(source_attrs, copy_attrs, reason):
    model = extract_design(fakes.fake_app(), copied_body_design(source_attrs=source_attrs, copy_attrs=copy_attrs))
    assert any(w.startswith("CopyPasteBody1: ") and reason in w for w in model["warnings"])


def test_copy_of_a_body_no_step_names_finds_the_step_that_makes_it():
    design = copied_body_design()
    design.timeline.item(1).entity.bodies = []
    model = extract_design(fakes.fake_app(), design)
    # Body1 is the only body that is there after the extrude and not before it.
    assert [step["kind"] for step in model["timeline"]] == ["sketch", "extrude", "rectangular_pattern"]
    assert model["timeline"][1]["body_name"] == "Body1"
    assert model["warnings"] == []


def test_copy_of_a_body_that_is_there_before_the_only_step_is_refused():
    design = copied_body_design()
    design.timeline.item(1).entity.bodies = []
    source, copied = (design.allComponents[0].bRepBodies[index] for index in (0, 1))

    class Present:
        """Body1 stands there from the start, so the extrude didn't make it."""
        def __iter__(self):
            return iter([source, copied] if design.timeline.markerPosition >= 3 else [source])

        def __getitem__(self, index):
            return (source, copied)[index]
    design.allComponents[0].bRepBodies = Present()
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["body_name"] is None
    assert any("no earlier step of this part makes Body1" in w for w in model["warnings"])


def test_cut_paste_body_without_readable_faces_is_refused_by_name():
    design, _ = box_design([fakes.timeline_object(obj("CutPasteBody"), "CutPasteBody1")])
    entry = extract_design(fakes.fake_app(), design)["timeline"][-1]
    assert entry["kind"] == "unsupported"
    assert entry["reason"] == "CutPasteBody CutPasteBody1: the faces of Body1 can't be read"


def test_copied_body_history_does_not_also_store_the_finished_shape(monkeypatch):
    from extract import features

    def unexpected_store(*args, **kwargs):
        pytest.fail("a copied body with editable history must not also store its finished shape")
    monkeypatch.setattr(features, "extract_base", unexpected_store)
    model = extract_design(fakes.fake_app(), copied_body_design())
    assert [step["kind"] for step in model["timeline"]] == ["sketch", "extrude", "rectangular_pattern"]
    assert model["warnings"] == []


def test_a_copy_of_a_body_from_elsewhere_starts_from_its_stored_shape(monkeypatch):
    from extract import start_shape
    design = copied_body_design()
    # Only the copy is a step of this part: something outside its timeline makes Body1.
    copy = design.timeline.item(design.timeline.count - 1)
    design.timeline = fakes.Timeline([copy])
    component = design.allComponents[0]
    source = copy.entity.sourceBody[0]
    copied = obj("BRepBody", name="Body2", isSolid=True, faces=source.faces,
                 physicalProperties=source.physicalProperties, parentComponent=component)

    class Present:
        def __iter__(self):
            return iter([source, copied] if design.timeline.markerPosition >= 1 else [source])
    component.bRepBodies = Present()
    type(copy.entity).bodies = property(lambda self: [copied] if design.timeline.markerPosition >= 1 else [])
    monkeypatch.setattr(start_shape.features, "extract_base", lambda feature, tid, name, *_: {
        "id": tid, "name": name, "kind": "base_step", "suppressed": False,
        "step_bodies": [{"name": b.name, "step_text": "MANIFOLD_SOLID_BREP("} for b in feature.bodies]})
    steps = extract_design(fakes.fake_app(), design)["timeline"]
    assert [s["kind"] for s in steps] == ["base_step", "rectangular_pattern"]
    assert steps[0]["step_bodies"][0]["name"] == "Body1" and steps[1]["parameters"]["body_name"] == "Body2"
    assert "_copies" not in steps[1]


def test_feature_that_repeats_a_symmetric_pattern_is_refused():
    pattern = _edge_pattern(isSymmetricInDirectionOne=True, patternElements=fakes.pattern_elements(
        [fakes.shift(-2), fakes.shift(0), fakes.shift(2)]))
    mirror = obj('MirrorFeature', inputEntities=[obj('RectangularPatternFeature', name='Copies')],
                 mirrorPlane=obj('ConstructionPlane', geometry=NS(origin=pt(0, 0), normal=pt(0, 1))))
    assert 'repeats Copies' in _refusal(pattern, fakes.timeline_object(mirror, 'Mirror1'))


def _hole_wall(x):
    # A hole of 0.4 cm through the 1 cm plate: its wall is pi x 0.4 x 1 cm2.
    return fakes.face('Cylinder', math.pi * 0.4, (x, 1, 0.5))


def _pocket_faces(x, floor=0.5):
    # A pocket of 1 x 0.5 cm, 0.4 cm deep from the top at z = 1 cm, with its corner at (x, 2).
    return [fakes.face('Plane', floor, (x + 0.5, 2.25, 0.6)),
            fakes.face('Plane', 0.4, (x + 0.5, 2, 0.8)), fakes.face('Plane', 0.4, (x + 0.5, 2.5, 0.8)),
            fakes.face('Plane', 0.2, (x, 2.25, 0.8)), fakes.face('Plane', 0.2, (x + 1, 2.25, 0.8))]


def _made_hole(faces, name='Hole1', **changes):
    values = dict(name=name, holeType=0, holePositionDefinition=obj('EdgeHolePositionDefinition'),
                  position=pt(1, 1, 1), direction=pt(0, 0, -1), holeDiameter=fakes.param(0.4),
                  extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)), faces=faces)
    return obj('HoleFeature', **{**values, **changes})


def _made_pocket(faces, name='Pocket1', operation=1):
    return obj('ExtrudeFeature', name=name, profile=fakes.profile_for(fakes.box_sketch()), operation=operation,
               hasTwoExtents=False, taperAngle=fakes.param(0.0), faces=faces,
               extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(-0.4)))


def _face_pattern(steps, selected, **changes):
    """The last timeline item: a pattern of `selected`, three times 2 cm apart along x, after `steps`."""
    design, _ = box_design([fakes.timeline_object(s, getattr(s, 'name', 'Step')) for s in steps]
                           + [fakes.timeline_object(_edge_pattern(inputEntities=selected, **changes), 'Copies')])
    for step in steps:
        if isinstance(step, fakes.ChangingFeature):
            step.timeline = design.timeline
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assert design.timeline.markerPosition == design.timeline.count
    return model['timeline'][-1]


_ROW = {'join': True, 'name': 'Copies', 'count1': 3, 'dir1': [1, 0, 0], 'distance1': 'count_spacing', 'spacing1': 20}


def test_pattern_of_one_holes_faces_repeats_the_hole():
    wall = _hole_wall(1)
    entry = _face_pattern([_made_hole([wall])], [wall])
    assert entry['kind'] == 'rectangular_pattern', entry
    assert entry['parameters'] == {'features': ['Hole1'], **_ROW}


@pytest.mark.parametrize('transforms', [True, False], ids=['transforms', 'faces'])
def test_pattern_of_a_pockets_faces_repeats_the_pocket(transforms):
    faces = _pocket_faces(0.5)
    changes = {} if transforms else {
        'patternElements': [NS(isSuppressed=False, faces=_pocket_faces(0.5 + 2 * i)) for i in range(3)]}
    # The order of a selection means nothing.
    entry = _face_pattern([_made_pocket(faces)], faces[::-1], **changes)
    assert entry['kind'] == 'rectangular_pattern', entry
    assert entry['parameters'] == {'features': ['Pocket1'], **_ROW}


def test_pattern_of_two_features_faces_repeats_both_in_timeline_order():
    wall, pocket = _hole_wall(1), _pocket_faces(0.5)
    entry = _face_pattern([_made_hole([wall]), _made_pocket(pocket)], [*pocket, wall])
    assert entry['kind'] == 'rectangular_pattern', entry
    assert entry['parameters'] == {'features': ['Hole1', 'Pocket1'], **_ROW}


def test_circular_pattern_of_a_holes_faces_repeats_the_hole():
    wall = _hole_wall(1)
    ring = _ring(_AXES[0], inputEntities=[wall],
                 patternElements=fakes.pattern_elements([fakes.shift(0), _QUARTER[1], _HALF]))
    design, _ = box_design([fakes.timeline_object(_made_hole([wall]), 'Hole1'), fakes.timeline_object(ring, 'Copies')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'circular_pattern', entry
    assert entry['parameters']['features'] == ['Hole1'] and entry['parameters']['reversed'] is False


@pytest.mark.parametrize('gained, reason', [
    ([_hole_wall(3)], None),
    ([], "didn't gain the image of every picked face"),
    ([_hole_wall(2.5)], "didn't gain the image of every picked face"),
    ([_hole_wall(3), _hole_wall(3.5)], "didn't gain the image of every picked face"),
])
def test_mirror_of_a_holes_faces_mirrors_the_hole(gained, reason):
    wall = _hole_wall(1)

    class Component:
        entityToken = 'here'

        @property
        def bRepBodies(self):
            past = design.timeline.markerPosition == design.timeline.count
            return [NS(name='Body1', faces=[wall] + (gained if past else []))]
    mirror = obj('MirrorFeature', inputEntities=[wall], parentComponent=Component(),
                 mirrorPlane=obj('ConstructionPlane', geometry=NS(origin=pt(2, 0, 0), normal=pt(1, 0, 0))))
    design, _ = box_design([fakes.timeline_object(_made_hole([wall]), 'Hole1'), fakes.timeline_object(mirror, 'Mirror1')])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    entry = model['timeline'][-1]
    if reason:
        assert entry['kind'] == 'unsupported' and reason in entry['reason'], entry
    else:
        assert (entry['kind'], entry['features']) == ('mirror', ['Hole1']), entry
        assert '_mirrored_faces' not in entry


@pytest.mark.parametrize('gained, trying, taken', [
    ([_hole_wall(2.5)], True, True), ([_hole_wall(2.5)], False, False), ([], True, False)])
def test_a_trial_leaves_a_mirrored_face_that_is_cut_short_to_the_rebuilt_shape(gained, trying, taken):
    from extract import mirror_proof
    from extract.common import Context
    from extract.features import Unsupported
    wall, ctx = _hole_wall(1), Context()
    ctx.trying = trying
    part = NS(entityToken='here', bRepBodies=[NS(name='Body1', faces=[wall])])
    mirror = obj('MirrorFeature', inputEntities=[wall], parentComponent=part)
    entry = {'name': 'Mirror1', 'plane': {'origin': [20, 0, 0], 'normal': [1, 0, 0]}}
    state = mirror_proof.note_faces(mirror, ctx)
    part.bRepBodies[0].faces += gained
    if taken:
        mirror_proof.settle_faces(mirror, entry, state, ctx)
        assert ctx.tried == ['Mirror1']
    else:
        with pytest.raises(Unsupported, match="didn't gain the image"):
            mirror_proof.settle_faces(mirror, entry, state, ctx)


def _plate_body(name, xs, volume=1.0, center=(1, 0, 0)):
    """A body with a round wall at each of `xs`."""
    return NS(name=name, faces=[_hole_wall(x) for x in xs],
              physicalProperties=NS(volume=volume, centerOfMass=pt(*center)))


def _order(before, after, operations=(1,), combine=False, cut=('Plate',)):
    from extract import mirror_proof
    part = NS(bRepBodies=before)
    feature = NS(parentComponent=part)
    sources = [obj('ExtrudeFeature', name=f'Step{i}', operation=op) for i, op in enumerate(operations)]
    state = mirror_proof.note_bodies(feature, sources, combine, list(cut))
    part.bRepBodies = after
    entry = {'bodies': ['Plate'], 'plane': {'origin': [20, 0, 0], 'normal': [1, 0, 0]}}
    return mirror_proof.settle_bodies(feature, entry, state), entry.get('body_names')


def test_the_copies_show_whether_bodies_or_features_are_mirrored_first():
    # The hole at x = 1 cm of a plate across the plane x = 2 cm has its image at 3 cm.
    before, both = [_plate_body('Plate', [1])], _plate_body('Plate', [1, 3])
    assert _order(before, [both, _plate_body('Copy', [1, 3])]) == ('features', ['Copy'])
    assert _order(before, [both, _plate_body('Copy', [3])]) == ('bodies', ['Copy'])


@pytest.mark.parametrize('copy, operations, reason', [
    ([2.5], (1,), 'neither the images'),
    ([3], (0,), 'a mirrored join would touch both'),
    ([3], (2,), 'neither joins nor cuts'),
])
def test_an_order_that_the_copies_do_not_show_is_refused(copy, operations, reason):
    with pytest.raises(features.Unsupported, match=reason):
        _order([_plate_body('Plate', [1])], [_plate_body('Plate', [1, 3]), _plate_body('Copy', copy)], operations)


@pytest.mark.parametrize('volume, center, operations, cut, reason', [
    (2.0, (2, 0, 0), (1,), (), None),
    (2.0, (2, 0, 0), (0, 0), (), None),
    (1.9, (2, 0, 0), (1,), (), 'not just itself and its image'),
    (2.0, (2.1, 0, 0), (1,), (), 'not just itself and its image'),
    (2.0, (2, 0, 0), (0, 1), (), "don't all join or all cut"),
    (2.0, (2, 0, 0), (1,), ('Plate',), 'lies in its original'),
])
def test_joined_copies_need_a_body_of_just_two_halves(volume, center, operations, cut, reason):
    before, after = [_plate_body('Plate', [1])], [_plate_body('Plate', [1, 3], volume, center)]
    if reason:
        with pytest.raises(features.Unsupported, match=reason):
            _order(before, after, operations, True, cut)
    else:
        assert _order(before, after, operations, True, cut) == ('joined', None)


def test_a_mirror_of_faces_that_an_offset_moved_is_tried_with_the_step_behind_it():
    hole = {'id': 'h', 'name': 'Hole1', 'kind': 'hole'}
    push = {'id': 'o', 'name': 'Push1', 'kind': 'offset_faces', 'suppressed': False, 'distance_mm': 2.0,
            'faces': [[10.0, 2.0, 3.0]], '_tangent': {}}
    chamfer = {'id': 'c', 'name': 'Chamfer1', 'kind': 'chamfer'}
    was, now, other = _hole_wall(1), _hole_wall(1), _hole_wall(3)
    steps = [(None, _made_hole([was]), hole), (None, obj('ChamferFeature', name='Chamfer1', faces=[was]), chamfer)]
    makers = features.makers_of([was], steps)
    assert [entry['name'] for *_, entry in makers] == ['Hole1']  # a chamfer can't be repeated
    moved = (None, obj('OffsetFacesFeature', name='Push1', faces=[now]), push)
    offsets, rest = features.before_offsets([*steps, moved], [now, other], {'Push1': makers})
    assert offsets == [(push, makers)] and rest == [other]
    entry = {'id': 'm', 'name': 'Mirror1', 'kind': 'mirror', 'plane': {'origin': [20, 0, 0], 'normal': [1, 0, 0]}}
    features.mirror_offsets(entry, [push])
    assert entry['_more_steps'] == [{'id': 'm_offset1', 'name': 'Mirror1_offset1', 'kind': 'offset_faces',
                                     'suppressed': False, 'distance_mm': 2.0, 'faces': [[30.0, 2.0, 3.0]]}]


def test_a_mirror_of_pushed_faces_becomes_a_mirror_and_an_offset_in_a_trial():
    from extract import versions
    from extract.model import _extract_part
    was, now = _hole_wall(1), _hole_wall(1)
    was.body = now.body = NS(name='Body1')
    was.pointOnFace, was.edges = pt(1.2, 1, 0.5), []
    was.evaluator = NS(getNormalAtPoint=lambda at: (True, pt(-1, 0, 0)))

    class Component:
        entityToken = 'here'

        @property
        def bRepBodies(self):
            past = design.timeline.markerPosition == design.timeline.count
            return [NS(name='Body1', faces=[now] + ([_hole_wall(3)] if past else []))]
    part = Component()
    push = obj('OffsetFacesFeature', name='Push1', inputFaces=[was], distance=fakes.param(0.1), faces=[now],
               parentComponent=part)
    mirror = obj('MirrorFeature', inputEntities=[now], parentComponent=part,
                 mirrorPlane=obj('ConstructionPlane', geometry=NS(origin=pt(2, 0, 0), normal=pt(1, 0, 0))))
    design, _ = box_design([fakes.timeline_object(_made_hole([was]), 'Hole1'), fakes.timeline_object(push, 'Push1'),
                            fakes.timeline_object(mirror, 'Mirror1')])
    plain = versions.Reading()
    push_row, entry = _extract_part(fakes.fake_app(), design, reading=plain)['timeline'][-2:]
    assert push_row['kind'] == 'offset_faces', push_row['reason']
    assert entry['kind'] == 'unsupported' and "can't be repeated as a feature" in entry['reason']
    assert plain.ctx.tried == ['Mirror1']
    rows = _extract_part(fakes.fake_app(), design, reading=versions.Reading(trying=True))['timeline']
    assert [(row['kind'], row['name']) for row in rows[-3:]] == [
        ('offset_faces', 'Push1'), ('mirror', 'Mirror1'), ('offset_faces', 'Mirror1_offset1')]
    assert rows[-2]['features'] == ['Hole1'] and rows[-1]['distance_mm'] == 1


def _tried_makers(steps, selected):
    """The features a pattern of faces repeats when it is tried, and why it isn't certain."""
    said = []
    earlier = [(None, step, {'name': name, 'kind': kind, 'operation': operation})
               for name, step, kind, operation in steps]
    made = features.face_makers(selected, earlier, tries=lambda why: said.append(why) or True)
    return [step[1] for step, _ in made], said


def test_a_tried_pattern_of_faces_repeats_the_step_that_made_them():
    faces, wall = _pocket_faces(0.5), _hole_wall(1)
    pocket, hole = _made_pocket(faces), _made_hole([wall])
    fillet = obj('FilletFeature', name='Fillet1', faces=[wall])
    made, said = _tried_makers([('Pocket1', pocket, 'extrude', 'cut')], faces[1:])
    assert made == [pocket] and 'only some of the faces of Pocket1 are selected' in said[0]
    made, said = _tried_makers([('Hole1', hole, 'hole', 'cut'), ('Fillet1', fillet, 'fillet', 'cut')], [wall])
    assert made == [hole] and 'Hole1 and Fillet1 both made or changed' in said[0]


def test_a_pattern_of_some_faces_is_tried_with_the_whole_step():
    from extract import versions
    from extract.model import _extract_part
    faces = _pocket_faces(0.5)
    design, _ = box_design([fakes.timeline_object(_made_pocket(faces), 'Pocket1'),
                            fakes.timeline_object(_edge_pattern(inputEntities=faces[1:]), 'Copies')])
    reading = versions.Reading(trying=True)
    entry = _extract_part(fakes.fake_app(), design, reading=reading)['timeline'][-1]
    assert entry['kind'] == 'rectangular_pattern' and entry['parameters'] == {'features': ['Pocket1'], **_ROW}
    assert reading.ctx.tried == ['Copies']


def test_pattern_of_part_of_a_features_faces_is_refused():
    faces = _pocket_faces(0.5)
    entry = _face_pattern([_made_pocket(faces)], faces[1:])
    assert entry['kind'] == 'unsupported'
    assert 'only some of the faces of Pocket1 are selected' in entry['reason']


def test_pattern_of_a_feature_changed_by_a_fillet_is_refused():
    # The pocket is step 3, the fillet step 4, and the pattern step 5. The fillet narrows the pocket's floor.
    made, now = _pocket_faces(0.5), _pocket_faces(0.5, floor=0.4)
    values = vars(_made_pocket(made))
    del values['faces']
    pocket = fakes.ChangingFeature(**values, faces_at=lambda marker: made if marker <= 3 else now)
    entry = _face_pattern([pocket, obj('FilletFeature', name='Fillet1', faces=[])], now)
    assert entry['kind'] == 'unsupported'
    assert 'a later step changed the faces of Pocket1' in entry['reason']


def test_pattern_of_faces_refuses_what_no_single_feature_settles():
    wall, other = _hole_wall(1), _hole_wall(3)
    hole = _made_hole([wall])
    cases = [
        ([hole], [wall, other], 'no earlier feature in this component made all the selected faces'),
        ([hole, obj('FilletFeature', name='Fillet1', faces=[wall])], [wall], 'Hole1 and Fillet1 both made or changed'),
        ([_made_hole([wall], holeType=9)], [wall], "Hole1 made them, and it can't be exported itself"),
        ([_made_pocket([wall], operation=3)], [wall], "Pocket1 doesn't add to or cut a body"),
        ([_made_hole([wall], parentComponent=NS(entityToken='elsewhere'))], [wall], 'in this component'),
    ]
    for steps, selected, reason in cases:
        entry = _face_pattern(steps, selected, parentComponent=NS(entityToken='here'))
        assert entry['kind'] == 'unsupported' and reason in entry['reason'], entry


def test_no_face_maker_keeps_the_first_readings_refusal():
    with pytest.raises(features.Unsupported) as refused:
        features.face_makers([_hole_wall(1)], [])
    assert str(refused.value) == (
        "pattern of faces: no earlier feature in this component made all the selected faces, "
        "and the first reading doesn't repeat faces on their own; without a maker: 1 of 1 (Cylinder)")


@pytest.mark.parametrize('elements, reason', [
    (None, "doesn't give the positions"),
    (fakes.pattern_elements([fakes.shift(0), fakes.shift(2), fakes.shift(5)]), "aren't where"),
])
def test_pattern_of_faces_needs_its_instances_even_along_an_axis(elements, reason):
    wall = _hole_wall(1)
    axis = obj('ConstructionAxis', geometry=obj('InfiniteLine3D', origin=pt(0, 0), direction=pt(1, 0, 0)))
    entry = _face_pattern([_made_hole([wall])], [wall], directionOneEntity=axis, patternElements=elements)
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']


def test_pattern_of_faces_in_a_linked_design_is_refused():
    from extract.model import _extract_part
    wall = _hole_wall(1)
    design, _ = box_design([fakes.timeline_object(_made_hole([wall]), 'Hole1'),
                            fakes.timeline_object(_edge_pattern(inputEntities=[wall]), 'Copies')])
    entry = _extract_part(fakes.fake_app(), design, read_only=True)['timeline'][-1]
    assert entry['kind'] == 'unsupported' and "a linked design's timeline isn't rolled" in entry['reason']


_HALF = fakes.matrix([[-1, 0, 0, 6], [0, -1, 0, 0], [0, 0, 1, 0]])

_QUARTER = {1: fakes.matrix([[0, -1, 0, 3], [1, 0, 0, -3], [0, 0, 1, 0]]),
            -1: fakes.matrix([[0, 1, 0, 3], [-1, 0, 0, 3], [0, 0, 1, 0]])}




def _edge(a, b):
    """A straight edge as Fusion gives it: two end points, and no direction."""
    return obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(*a), endPoint=pt(*b)))



_AXES = [_edge((3, 0, 0), (3, 0, 2)),
         obj('BRepEdge', geometry=obj('Circle3D', center=pt(3, 0, 0), normal=pt(0, 0, 1))),
         obj('BRepEdge', geometry=obj('Arc3D', center=pt(3, 0, 0), normal=pt(0, 0, 1)))]


def _edge_pattern(**changes):
    values = dict(inputEntities=[obj('ExtrudeFeature', name='Seed')], patternDistanceType=1,
                  quantityOne=fakes.param(3), quantityTwo=fakes.param(1), distanceOne=fakes.param(2),
                  directionOneEntity=_edge((1, 5, 0), (4, 5, 0)), suppressedElementsIds=[],
                  patternElements=fakes.pattern_elements([fakes.shift(0), fakes.shift(2), fakes.shift(4)]))
    values.update(changes)
    return obj('RectangularPatternFeature', **values)



def _ring(axis, **changes):
    """A pattern whose elements, as Fusion's do, have faces where the copies are."""
    seed = obj('ExtrudeFeature', name='Seed', faces=[fakes.face('Plane', 1, (4, 1, 0))])
    values = dict(inputEntities=[seed], axis=axis, quantity=fakes.param(3),
                  totalAngle=fakes.param(math.pi), suppressedElementsIds=[])
    values.update(changes)
    picked = values['inputEntities'][0]
    like = picked if hasattr(picked, 'centroid') else seed.faces[0]
    center = [like.centroid.x, like.centroid.y, like.centroid.z]
    for element in values.get('patternElements') or []:
        at = [sum(element.transform.getCell(r, c) * center[c] for c in range(3)) + element.transform.getCell(r, 3)
              for r in range(3)]
        element.faces = [obj('BRepFace', geometry=like.geometry, area=like.area, centroid=pt(*at))]
    return obj('CircularPatternFeature', **values)



def _pattern_items(feature, *more):
    design, _ = box_design([fakes.timeline_object(feature, 'Copies'), *more])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model['timeline'][2:] if len(model['timeline']) > 2 else model['timeline'][-1:]



def _refusal(feature, *more):
    entry = _pattern_items(feature, *more)[-1]
    assert entry['kind'] == 'unsupported', entry
    return entry['reason']



@pytest.mark.parametrize('sketch_line', [False, True])
@pytest.mark.parametrize('distance', [2, -2])
@pytest.mark.parametrize('way', [1, -1])
def test_pattern_along_an_edge_runs_the_way_its_instances_do(sketch_line, distance, way):
    entity = _edge((1, 5, 0), (4, 5, 0))
    if sketch_line:  # `geometry` is in the sketch's own axes
        entity = obj('SketchLine', worldGeometry=entity.geometry,
                     geometry=obj('Line3D', startPoint=pt(0, 0), endPoint=pt(0, 3)))
    placed = fakes.pattern_elements([fakes.shift(0), fakes.shift(2 * way), fakes.shift(4 * way)])
    entry, = _pattern_items(_edge_pattern(directionOneEntity=entity, distanceOne=fakes.param(distance),
                                          patternElements=placed))
    assert entry['parameters'] == {'features': ['Seed'], 'join': True, 'name': 'Copies', 'count1': 3,
                                   'dir1': [way, 0, 0], 'distance1': 'count_spacing', 'spacing1': 20}



def test_pattern_along_two_edges_settles_each_sense():
    # 2 x 2 instances: 3 cm against the first edge, and 2 cm along the second.
    placed = [fakes.shift(0), fakes.shift(-3), fakes.shift(0, 2), fakes.shift(-3, 2)]
    entry, = _pattern_items(_edge_pattern(
        patternDistanceType=0, quantityOne=fakes.param(2), distanceOne=fakes.param(3),
        quantityTwo=fakes.param(2), distanceTwo=fakes.param(2), directionTwoEntity=_edge((0, 0, 0), (0, 7, 0)),
        patternElements=fakes.pattern_elements(placed)))
    params = entry['parameters']
    assert (params['dir1'], params['extent1']) == ([-1, 0, 0], 30)
    assert (params['dir2'], params['extent2']) == ([0, 1, 0], 20)



@pytest.mark.parametrize('way', [1, -1])
def test_pattern_sense_from_exact_face_positions(way):
    def hole(x):
        return obj('BRepFace', geometry=obj('Cylinder'), area=1.5, centroid=pt(x, 1, 0.5))
    # Fusion gives no transforms: the hole at x = 1 cm is repeated twice, 2 cm apart.
    elements = [NS(isSuppressed=False, faces=[hole(1 + 2 * way * i)]) for i in range(3)]
    feature = _edge_pattern(patternElements=elements,
                            inputEntities=[obj('HoleFeature', name='Seed', faces=[hole(1)])])
    entry, = _pattern_items(feature)
    assert entry['parameters']['dir1'] == [way, 0, 0]
    elements[2].faces = [hole(9)]
    assert "aren't where" in _refusal(feature)



@pytest.mark.parametrize('changes, reason', [
    ({'patternElements': None}, "doesn't give the positions"),
    ({'patternElements': fakes.pattern_elements([fakes.shift(0)] * 3)}, "doesn't give the positions"),
    ({'patternElements': fakes.pattern_elements([fakes.shift(0), fakes.shift(1), fakes.shift(2)])}, "aren't where"),
    ({'patternElements': fakes.pattern_elements([fakes.shift(0), fakes.shift(2)])}, "aren't where"),
    ({'suppressedElementsIds': [1]}, 'suppressed elements'),
    ({'patternElements': [NS(isSuppressed=True, transform=fakes.shift(2))]}, 'suppressed elements'),
    ({'directionOneEntity': _edge((1, 1, 1), (1, 1, 1))}, 'direction is zero'),
])
def test_pattern_along_an_edge_refuses_what_it_cannot_settle(changes, reason):
    assert reason in _refusal(_edge_pattern(**changes))



def test_pattern_along_an_edge_is_read_after_the_pattern():
    feature = _edge_pattern()
    placed = feature.patternElements
    del feature.patternElements
    design, _ = box_design([fakes.timeline_object(feature, 'Copies')])
    entry = design.timeline.item(design.timeline.count - 1)
    roll = entry.rollTo

    def roll_to(before):
        feature.patternElements = None if before else placed
        return roll(before)
    entry.rollTo = roll_to
    assert extract_design(fakes.fake_app(), design)['timeline'][-1]['kind'] == 'rectangular_pattern'



def test_pattern_along_an_axis_follows_its_instances():
    axis = obj('ConstructionAxis', geometry=obj('InfiniteLine3D', origin=pt(0, 0), direction=pt(1, 0, 0)))
    placed = fakes.pattern_elements([fakes.shift(0), fakes.shift(-2), fakes.shift(-4)])
    entry, = _pattern_items(_edge_pattern(directionOneEntity=axis, patternElements=placed))
    assert entry['parameters']['dir1'] == [-1, 0, 0]



@pytest.mark.parametrize('axis', _AXES, ids=['line', 'circle', 'arc'])
@pytest.mark.parametrize('way', [1, -1])
def test_circular_pattern_about_an_edge_turns_the_way_its_instances_do(axis, way):
    placed = fakes.pattern_elements([fakes.shift(0), _QUARTER[way], _HALF])
    entry, = _pattern_items(_ring(axis, patternElements=placed))
    params = entry['parameters']
    assert params['axis'] == {'origin': [30, 0, 0], 'dir': [0, 0, 1]}
    assert (params['count'], params['angle'], params['reversed']) == (3, 180, way < 0)



@pytest.mark.parametrize('axis', _AXES, ids=['line', 'circle', 'arc'])
def test_circular_pattern_about_an_edge_full_turn_and_refusals(axis):
    # Either sense gives the same four instances, so nothing has to be settled.
    entry, = _pattern_items(_ring(axis, quantity=fakes.param(4), totalAngle=fakes.param(2 * math.pi)))
    assert (entry['parameters']['count'], entry['parameters']['angle']) == (4, 360)
    assert "doesn't give the faces" in _refusal(_ring(axis))
    # Copies that keep their orientation aren't turned ones.
    slid = fakes.pattern_elements([fakes.shift(0), fakes.shift(3, -3), fakes.shift(6)])
    assert "aren't where" in _refusal(_ring(axis, patternElements=slid))



@pytest.mark.parametrize('mode, distance, step', [(1, 2, 2), (0, 8, 2), (0, 4, 2)],
                         ids=['spacing', 'extent over both sides', 'extent of each side'])
def test_symmetric_pattern_is_two_patterns_that_share_the_seed(mode, distance, step):
    placed = fakes.pattern_elements([fakes.shift(i * step) for i in (0, 1, 2, -1, -2)])
    first, second = _pattern_items(_edge_pattern(
        isSymmetricInDirectionOne=True, patternDistanceType=mode, quantityOne=fakes.param(5),
        distanceOne=fakes.param(distance), patternElements=placed))
    # Five instances are the seed and two on each side; each half counts the seed.
    shared = {'features': ['Seed'], 'join': True, 'count1': 3, 'distance1': 'count_spacing', 'spacing1': 20}
    assert first['parameters'] == {**shared, 'name': 'Copies', 'dir1': [1, 0, 0]}
    assert second['parameters'] == {**shared, 'name': 'Copies (opposite)', 'dir1': [-1, 0, 0]}
    assert first['id'] != second['id']



@pytest.mark.parametrize('changes, reason', [
    ({'quantityOne': fakes.param(4)}, 'symmetric direction One: an even count'),
    ({'quantityTwo': fakes.param(2)}, 'missing distance Two'),
    ({'patternElements': None}, "doesn't give the positions"),
    ({}, "aren't where"),  # the instances are all on one side
])
def test_symmetric_pattern_refuses_what_is_not_exact(changes, reason):
    assert reason in _refusal(_edge_pattern(isSymmetricInDirectionOne=True, **changes))


def _styled(rgb, extra=''):
    return ("#1=MANIFOLD_SOLID_BREP('Body1',#2);\n#3=STYLED_ITEM('',(#4),#1);\n#4=PRESENTATION_STYLE_ASSIGNMENT((#5));\n"
            f"#5=SURFACE_STYLE_USAGE(.BOTH.,#6);\n#6=COLOUR_RGB('Opaque(27,34,82)',{rgb});\n#7=COLOUR_RGB('',0.6,0.6,0.6);\n{extra}")


def test_a_copied_body_takes_the_color_fusion_shows():
    gray, yellow = _styled('0.6,0.6,0.6'), _styled('0.9,0.68,\n0.14')
    assert features._with_color(gray, yellow) == _styled('0.9,0.68,0.14')
    # Two colors on one body, or none, can't be put on the copy.
    two = _styled('0.9,0.6,0.1', "#8=OVER_RIDING_STYLED_ITEM('',(#9),#2,#3);\n#9=COLOUR_RGB('',0.,0.,1.);\n")
    assert features._with_color(gray, two) == gray
    assert features._with_color(gray, "#1=MANIFOLD_SOLID_BREP('Body1',#2);") == gray


def test_colors_never_stop_an_export(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, 'adsk', NS(core=NS(Matrix3D=NS(create=lambda: None))))
    monkeypatch.setitem(sys.modules, 'adsk.core', NS(Matrix3D=NS(create=lambda: None)))
    gone = []
    def refuse(_):
        raise RuntimeError('3 : the body is in another design')
    holder = NS(component=NS(), deleteMe=lambda: gone.append(1))
    design = NS(rootComponent=NS(occurrences=NS(addNewComponent=lambda _: holder)))
    assert features._colored_step_text(None, design, NS(copyToComponent=refuse), 'x') is None
    assert gone == [1]


class _Occurrence:
    """An occurrence whose placement can only be read with the marker just before the step."""

    objectType = "adsk::fusion::Occurrence"

    def __init__(self, design, name, component, rows, at):
        self.design, self.name, self.component, self.rows, self.at = design, name, component, rows, at

    @property
    def transform2(self):
        if self.design.timeline.markerPosition != self.at:
            raise RuntimeError("the placement was read at the wrong timeline position")
        cells = [float(v) for row in self.rows for v in row] + [0.0, 0.0, 0.0, 1.0]
        return NS(asArray=lambda: cells)


def _moved_by(x=0.0, y=0.0, z=0.0):
    return [[1, 0, 0, x], [0, 1, 0, y], [0, 0, 1, z]]


def _two_components(target_rows=None, here_rows=None, extra_target=None, kind="BRepFace", normal=(0, 0, 1),
                    point=(1, 1, 2), picked=False):
    """The box's extrude in component Base, and a flat face of component Lid to end at (cm)."""
    design, sketch = box_design()
    root = NS(name="Root", bRepBodies=[])
    base, lid = NS(name="Base"), NS(name="Lid")
    document = fakes.component_document([root, base, lid])
    document.rootComponent = root
    sketch.parentComponent = base
    body = NS(name="LidBody", parentComponent=lid)
    plane = NS(origin=pt(*point), normal=pt(*normal))
    if kind == "BRepVertex":
        entity = obj(kind, geometry=pt(*point), body=body)
    elif kind == "BRepFace":
        entity = obj(kind, geometry=plane, body=body, pointOnFace=pt(*point),
                     evaluator=NS(getNormalAtPoint=lambda p: (True, pt(*normal))))
    else:
        entity = obj(kind, geometry=plane, component=lid)
    occurrences = [_Occurrence(design, "Base:1", base, here_rows or _moved_by(), 1),
                   _Occurrence(design, "Lid:1", lid, target_rows or _moved_by(z=3), 1)]
    if extra_target:
        occurrences.append(_Occurrence(design, "Lid:2", lid, extra_target, 1))
    root.allOccurrences = occurrences
    if picked:
        entity = obj(kind, assemblyContext=occurrences[-1], nativeObject=entity)
    return design, entity


def _to_entity(design, entity, offset=0.0):
    design.timeline.item(1).entity.extentDefinition = obj(
        "ToEntityExtentDefinition", entity=entity, offset=fakes.param(offset))
    return extract_design(fakes.fake_app(), design)["timeline"][1]


@pytest.mark.parametrize("kind", ["BRepFace", "ConstructionPlane"])
@pytest.mark.parametrize("offset", [0.0, 0.5])
def test_extrude_ends_at_a_plane_of_another_component(kind, offset):
    design, entity = _two_components(here_rows=_moved_by(z=1), kind=kind)
    entry = _to_entity(design, entity, offset)
    # The plane is at z = 2 cm in Lid, Lid stands at 3 cm, and Base at 1 cm.
    assert entry["extent"] == {"type": "distance", "distance_mm": pytest.approx(40 + offset * 10),
                               "direction": "positive"}


def test_extrude_to_another_component_follows_its_turn():
    # Lid is turned a quarter about X, so its plane y = 2 cm is the plane z = 2 cm outside it.
    turn = [[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0]]
    design, entity = _two_components(target_rows=turn, normal=(0, 1, 0), point=(1, 2, 1))
    assert _to_entity(design, entity)["extent"]["distance_mm"] == pytest.approx(20)


def test_extrude_to_the_picked_occurrence_of_another_component():
    design, entity = _two_components(extra_target=_moved_by(z=-7), picked=True)
    entry = _to_entity(design, entity)
    assert entry["extent"] == {"type": "distance", "distance_mm": pytest.approx(50), "direction": "negative"}


def test_extrude_ends_at_a_vertex_of_another_component():
    design, entity = _two_components(kind="BRepVertex")
    assert _to_entity(design, entity)["extent"]["point_mm"] == [10, 10, 50]


@pytest.mark.parametrize("changes,reason", [
    (dict(extra_target=_moved_by(z=9)), "component Lid has 2 matching occurrences"),
    (dict(normal=(0, 1, 1)), r"another component \(Lid\) and isn't parallel to the sketch"),
    (dict(target_rows=[[-1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 3]]), "placed as a mirror image"),
])
def test_unproven_plane_of_another_component_is_refused(changes, reason):
    design, entity = _two_components(**changes)
    entry = _to_entity(design, entity)
    assert entry["kind"] == "unsupported"
    assert re.search(reason, entry["reason"]), entry["reason"]


def test_placements_of_a_linked_design_are_not_read():
    from extract.features import _extrude_to_entity, Unsupported
    design, entity = _two_components()
    profile = design.timeline.item(1).entity._feature.profile
    with pytest.raises(Unsupported, match="timeline isn't rolled"):
        _extrude_to_entity(obj("ToEntityExtentDefinition", entity=entity), profile, 0, rolled=False)


def test_extrude_starts_at_a_face_of_another_component():
    design, entity = _two_components(here_rows=_moved_by(z=1))
    design.timeline.item(1).entity.startExtent = obj("FromEntityStartDefinition", entity=entity,
                                                     offset=fakes.param(0.5))
    entry = extract_design(fakes.fake_app(), design)["timeline"][1]
    assert entry["start_offset_mm"] == pytest.approx(45)


@pytest.mark.parametrize("read_only,selection,why", [
    (False, [], "Fusion gives 0 deleted faces"),
    (False, [obj("BRepEdge")], "a deleted entity is a BRepEdge, not a face"),
    (False, RuntimeError("3 : Didn't roll editing feature back."), "Fusion raised: 3 : Didn't roll"),
    (True, RuntimeError("3 : Didn't roll editing feature back."), "linked design's timeline isn't rolled"),
])
def test_delete_faces_refusal_says_what_was_read(read_only, selection, why):
    from extract.features import extract_delete_faces, Unsupported

    class Delete:
        @property
        def deletedFaces(self):
            if isinstance(selection, Exception):
                raise selection
            return selection

    ctx = Context()
    ctx.read_only = read_only
    with pytest.raises(Unsupported, match="can't be read just before the step.*" + why):
        extract_delete_faces(Delete(), "t1", "Delete", False, ctx)


def _moved_face(definition, side_normal=(1, 0, 0), side="Plane", after=1.5, face_normal=(0, 0, 1),
                face_kind="Plane"):
    """The box, then a Move Face of its top (z = 1 cm). Each read raises at the wrong marker."""
    design = None

    def at(*markers):
        assert design.timeline.markerPosition in markers

    def plane(z, normal=(0, 0, 1)):
        return obj("Plane", origin=pt(0, 0, z), normal=pt(*normal))

    top = obj("BRepFace", geometry=obj(face_kind, origin=pt(0, 0, 1), normal=pt(*face_normal)),
              pointOnFace=pt(2, 1.5, 1),
              evaluator=NS(getNormalAtPoint=lambda point: (True, pt(*face_normal))))
    beside = obj("BRepFace", geometry=obj(side, origin=pt(4, 0, 0), normal=pt(*side_normal),
                                          axis=pt(*side_normal)))
    top.edges = [NS(faces=[top, beside])]

    class Move:
        objectType = "adsk::fusion::MoveFeature"

        @property
        def inputEntities(self):
            at(2)
            return [top]

        @property
        def definition(self):
            at(2)
            return definition

        @property
        def faces(self):
            at(3)
            return [obj("BRepFace", geometry=plane(after))]

    design, _ = box_design([fakes.timeline_object(Move(), "Move1")])
    return design


def _by_xyz(x=0.0, y=0.0, z=0.5, **attrs):
    return obj("MoveFeatureTranslateXYZDefinition", xDistance=fakes.param(x), yDistance=fakes.param(y),
               zDistance=fakes.param(z), **attrs)


def _free_move(rows):
    return obj("MoveFeatureFreeMoveDefinition", transform=fakes.matrix(rows))


@pytest.mark.parametrize("definition", [_by_xyz(), _free_move(_moved_by(z=0.5))])
@pytest.mark.parametrize("side,side_normal", [("Plane", (1, 0, 0)), ("Cylinder", (0, 0, 1))])
def test_move_face_along_its_normal_exports_as_an_offset(definition, side, side_normal):
    design = _moved_face(definition, side=side, side_normal=side_normal)
    model = extract_design(fakes.fake_app(), design)
    entry = model["timeline"][-1]
    assert entry == {"id": "t3", "name": "Move1", "kind": "offset_faces", "suppressed": False,
                     "distance_mm": 5.0, "faces": [[20, 15, 10]]}
    assert design.timeline.markerPosition == 3
    validate(model)


@pytest.mark.parametrize("definition,changes,reason", [
    (_by_xyz(x=0.1), {}, "isn't straight along the normal"),
    (_by_xyz(z=0), {}, "by no distance"),
    (_free_move([[0, -1, 0, 0], [1, 0, 0, 0], [0, 0, 1, 0]]), {}, "it turns the faces"),
    (obj("MoveFeatureRotateDefinition"), {}, "defined as MoveFeatureRotateDefinition"),
    (_by_xyz(), {"face_kind": "Cylinder"}, "only flat faces"),
    (_by_xyz(), {"side_normal": (1, 0, 1)}, "doesn't run along the move"),
    (_by_xyz(), {"side": "Torus"}, "neighboring Torus surface"),
    (_by_xyz(), {"after": 0.5}, "no face of the finished feature is where the stated move puts it"),
])
def test_unproven_move_face_is_refused(definition, changes, reason):
    entry = extract_design(fakes.fake_app(), _moved_face(definition, **changes))["timeline"]
    reasons = [row.get("reason", "") for row in entry]
    assert any(reason in text for text in reasons), reasons


def _face_chamfer(set_kind="EqualDistanceChamferEdgeSet", smooth=False, chain=False, extra=()):
    """The box, then a chamfer that selects its top face. The face's edges raise after the step."""
    design = None

    def side(normal):
        return obj("BRepFace", evaluator=NS(getNormalAtPoint=lambda point: (True, pt(*normal))))

    top = side((0, 0, 1))

    def edge(x, normal):
        return obj("BRepEdge", pointOnEdge=pt(x, 0, 1), faces=[top, side(normal)],
                   tangentiallyConnectedEdges=[])

    around = [edge(1, (0, 0, 1) if smooth else (0, -1, 0)), edge(2, (1, 0, 0))]
    if chain:
        around[0].tangentiallyConnectedEdges = [edge(3, (0, 1, 0))]
    seam = obj("BRepEdge", pointOnEdge=pt(9, 9, 9), faces=[top, top])

    class Face:
        objectType = "adsk::fusion::BRepFace"
        entityToken = "top-face"

        @property
        def edges(self):
            assert design.timeline.markerPosition == 2
            return around + [seam]

    edge_set = obj(set_kind, edges=[Face(), *extra], distance=fakes.param(0.1),
                   distanceOne=fakes.param(0.1), distanceTwo=fakes.param(0.2))
    feature = obj("ChamferFeature", edgeSets=[edge_set])
    design, _ = box_design([fakes.timeline_object(feature, "Chamfer1")])
    return extract_design(fakes.fake_app(), design)


def test_chamfer_of_a_face_exports_the_edges_it_had():
    model = _face_chamfer()
    entry = model["timeline"][-1]
    assert entry["kind"] == "chamfer"
    assert entry["distance_mm"] == 1.0
    assert entry["edges"] == [[10, 0, 10], [20, 0, 10]]
    validate(model)


@pytest.mark.parametrize("changes,reason", [
    (dict(set_kind="TwoDistancesChamferEdgeSet"), "which side gets the first one isn't proven"),
    (dict(smooth=True), "a smooth edge"),
    (dict(chain=True), "tangent chain runs past that face's edges"),
    (dict(extra=[obj("ExtrudeFeature")]), "it also selects ExtrudeFeature"),
])
def test_unproven_face_chamfer_is_refused(changes, reason):
    reasons = [row.get("reason", "") for row in _face_chamfer(**changes)["timeline"]]
    assert any(reason in text for text in reasons), reasons


def _chamfer_box_edge(start, end, end_normal=None):
    """A straight edge of a block, in cm, with a flat face square to it at each end."""
    along = [b - a for a, b in zip(start, end)]
    length = math.sqrt(sum(v * v for v in along))
    normal = end_normal or [v / length for v in along]
    sides = [obj('BRepFace', token=f'side{start}{end}{i}') for i in range(2)]

    def vertex(at):
        cap = obj('BRepFace', token=f'cap{at}{normal}', geometry=obj('Plane', normal=fakes.pt(*normal)))
        return NS(geometry=fakes.pt(*at), faces=sides + [cap])
    return obj('BRepEdge', startVertex=vertex(start), endVertex=vertex(end), faces=sides,
               geometry=obj('Line3D'), tangentiallyConnectedEdges=[],
               pointOnEdge=fakes.pt(*[(a + b) / 2 for a, b in zip(start, end)]),
               boundingBox=NS(minPoint=fakes.pt(*map(min, start, end)), maxPoint=fakes.pt(*map(max, start, end))))


def _two_set_chamfer(second, first_distance=.2, second_distance=.3):
    first = _chamfer_box_edge((0, 0, 1), (4, 0, 1))
    sets = [obj('EqualDistanceChamferEdgeSet', edges=[edge], distance=fakes.param(value))
            for edge, value in ((first, first_distance), (second, second_distance))]
    return obj('ChamferFeature', edgeSets=sets)


def test_chamfer_sets_that_leave_each_other_alone_become_one_step_each():
    feature = _two_set_chamfer(_chamfer_box_edge((0, 3, 1), (4, 3, 1)))
    model = extract_design(fakes.fake_app(), fakes.fake_design([fakes.timeline_object(feature, 'Chamfer1')]))
    first, second = model['timeline']
    assert (first['name'], first['distance_mm'], first['edges']) == ('Chamfer1_s1', 2, [[20, 0, 10]])
    assert (second['name'], second['distance_mm'], second['edges']) == ('Chamfer1_s2', 3, [[20, 30, 10]])
    assert first['id'] != second['id'] and first['kind'] == second['kind'] == 'chamfer'


@pytest.mark.parametrize('second,reason', [
    (_chamfer_box_edge((4, 0, 1), (4, 3, 1)), 'share a vertex'),
    # 4 mm apart, and the two chamfers are 2 and 3 mm wide.
    (_chamfer_box_edge((0, .4, 1), (4, .4, 1)), 'too close together'),
    (_chamfer_box_edge((0, 3, 1), (4, 3, 1), end_normal=(.6, .8, 0)), "doesn't end square"),
])
def test_chamfer_sets_that_may_change_each_other_stay_out(second, reason):
    model = extract_design(fakes.fake_app(), fakes.fake_design(
        [fakes.timeline_object(_two_set_chamfer(second), 'Chamfer1')]))
    [entry] = model['timeline']
    assert entry['kind'] == 'unsupported' and reason in entry['reason']



@pytest.mark.parametrize('case', ['curved', 'vertex', 'far', 'unreadable'])
def test_chamfer_set_separation_trial(case):
    from extract.features import extract_chamfer, Unsupported
    second = _chamfer_box_edge((0, .4, 1), (4, .4, 1))
    if case == 'vertex':
        second = _chamfer_box_edge((4, 0, 1), (4, 3, 1))
    elif case == 'far':
        second = _chamfer_box_edge((0, 3, 1), (4, 3, 1))
    feature = _two_set_chamfer(second)
    if case == 'curved':
        for edge_set in feature.edgeSets:
            edge_set.edges[0].geometry = obj('Arc3D')
    elif case == 'unreadable':
        del second.startVertex
    calls = []
    ctx = NS(split_steps={}, warn=lambda text: None,
             tries=lambda name, why: calls.append((name, why)) or False)
    if case == 'far':
        first = extract_chamfer(feature, 'c', 'Step1', False, ctx)
        assert not calls
    else:
        with pytest.raises(Unsupported):
            extract_chamfer(feature, 'c', 'Step1', False, ctx)
        assert bool(calls) == (case != 'unreadable')
    ctx.tries = lambda name, why: calls.append((name, why)) or True
    if case == 'unreadable':
        with pytest.raises(Unsupported, match="its edges can't be read"):
            extract_chamfer(feature, 'c', 'Step1', False, ctx)
        assert not calls
        return
    result = extract_chamfer(feature, 'c', 'Step1', False, ctx)
    rows = [result, *result['_more_steps']]
    assert [row['name'] for row in rows] == ['Step1_s1', 'Step1_s2']
    assert [row['distance_mm'] for row in rows] == [2, 3]
    if case == 'far':
        assert result == first and not calls
    else:
        assert calls and all(name == 'Step1' for name, _ in calls)


def _two_body_paste(second_copy_x=8.0, second_source_x=8.0, second_copy_volume=6.0):
    """Two bodies made by the extrude, both pasted in place in one step."""
    design, _ = box_design()
    component = design.allComponents[0]

    def body(name, x, volume=12.0):
        return obj("BRepBody", name=name, isSolid=True, faces=[NS()] * 6, parentComponent=component,
                   physicalProperties=NS(volume=volume, area=38.0, centerOfMass=pt(x, 1.5, 0.5)),
                   boundingBox=NS(minPoint=pt(x - 2, 0, 0), maxPoint=pt(x + 2, 3, 1)))
    sources = [body("Body1", 2.0), body("Body2", second_source_x, 6.0)]
    # Listed the other way around: only their geometry pairs them.
    copies = [body("Body4", second_copy_x, second_copy_volume), body("Body3", 2.0)]
    made = [(2, sources[0]), (2, sources[1]), (3, copies[1]), (3, copies[0])]

    class Present:
        def __iter__(self):
            return iter([b for step, b in made if design.timeline.markerPosition >= step])

        def __getitem__(self, index):
            return made[index][1]
    component.bRepBodies = Present()
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    entries[1].entity.bodies = sources
    feature = type("Copy", (), {
        "objectType": "adsk::fusion::CopyPasteBody", "parentComponent": component, "sourceBody": sources,
        "bodies": property(lambda self: copies if design.timeline.markerPosition >= 3 else [])})()
    design.timeline = fakes.Timeline(entries + [fakes.timeline_object(feature, "Paste1")])
    return design


def test_a_paste_of_two_bodies_is_one_copy_step_for_each(monkeypatch):
    # The fake extrude states one body; say it makes both.
    monkeypatch.setattr(features, "named_bodies", lambda timeline: {"Body1", "Body2"})
    model = extract_design(fakes.fake_app(), _two_body_paste())
    steps = model["timeline"][2:]
    assert [(s["name"], s["parameters"]["name"], s["parameters"]["bodies"], s["parameters"]["body_name"])
            for s in steps] == [("Paste1_s1", "Paste1_s1", ["Body2"], "Body4"),
                                ("Paste1_s2", "Paste1_s2", ["Body1"], "Body3")]
    assert steps[0]["id"] != steps[1]["id"] and not any("_copies" in s for s in steps)


@pytest.mark.parametrize("changes,reason", [
    ({"second_copy_volume": 7.0}, "no source body has the geometry of Body4"),
    ({"second_copy_x": 8.1}, "no source body has the geometry of Body4"),
    # Both sources are the same shape in the same place.
    ({"second_source_x": 2.0, "second_copy_x": 2.0, "second_copy_volume": 12.0}, None),
])
def test_a_paste_that_geometry_cannot_pair_stays_out(monkeypatch, changes, reason):
    monkeypatch.setattr(features, "named_bodies", lambda timeline: {"Body1", "Body2"})
    design = _two_body_paste(**changes)
    if reason is None:
        first, second = design.timeline.item(1).entity.bodies
        second.physicalProperties = first.physicalProperties
        reason = "geometry doesn't tell which source body"
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][-1]["kind"] == "unsupported" and reason in model["timeline"][-1]["reason"]


def _two_pads(monkeypatch, containment):
    """One new-body extrude of two rectangles, which makes Body1 and Body2 side by side."""
    core = NS(Point3D=NS(create=pt))
    adsk = types.ModuleType('adsk')
    adsk.core = core
    monkeypatch.setitem(sys.modules, 'adsk', adsk)
    monkeypatch.setitem(sys.modules, 'adsk.core', core)
    monkeypatch.setattr(features, '_centroid_inside', lambda profile: True)
    spans = [(0.0, 2.0), (3.0, 4.5)]
    lines, profiles = [], []
    for n, (x0, x1) in enumerate(spans):
        corners = [(x0, 0), (x1, 0), (x1, 2), (x0, 2)]
        sides = [fakes.sketch_line(a, b, f"p{n}l{i}") for i, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1]))]
        lines += sides
        profiles.append(sides)
    sketch = fakes.fake_sketch("pads", lines=lines)
    profiles = [obj("Profile", parentSketch=sketch,
                    profileLoops=[NS(isOuter=True, profileCurves=[NS(sketchEntity=side) for side in sides])],
                    areaProperties=lambda x0=x0, x1=x1: NS(centroid=pt((x0 + x1) / 2, 1, 0)))
                for sides, (x0, x1) in zip(profiles, spans)]
    bodies = [NS(name=f"Body{n}", boundingBox=NS(minPoint=pt(x0, 0, 0), maxPoint=pt(x1, 2, 1)),
                 pointContainment=lambda p, x0=x0, x1=x1: containment(p, x0, x1))
              for n, (x0, x1) in enumerate(spans, 1)]
    extrude = obj("ExtrudeFeature", profile=profiles, operation=3, hasTwoExtents=False,
                  extentDefinition=obj("DistanceExtentDefinition", distance=fakes.param(1.0)),
                  taperAngle=fakes.param(0.0), bodies=bodies)
    design = fakes.fake_design([fakes.timeline_object(sketch, "Sketch1"), fakes.timeline_object(extrude, "Pads")])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model['timeline'][1:]


def test_an_extrude_of_two_bodies_is_one_step_for_each(monkeypatch):
    steps = _two_pads(monkeypatch, lambda p, x0, x1: 0 if x0 < p.x < x1 and p.z == 0.5 else 2)
    assert [(s['name'], s['body_name'], len(s['profiles'])) for s in steps] == [('Pads_s1', 'Body1', 1),
                                                                               ('Pads_s2', 'Body2', 1)]
    assert features.named_bodies(steps) == {'Body1', 'Body2'}


@pytest.mark.parametrize('containment', [2, 0], ids=['in neither body', 'in both bodies'])
def test_an_extrude_whose_regions_bodies_are_not_shown_stays_one_step(monkeypatch, containment):
    [step] = _two_pads(monkeypatch, lambda p, x0, x1: containment)
    assert (step['name'], step['body_name'], len(step['profiles'])) == ('Pads', None, 2)


def _rgb(red, green, blue):
    return NS(red=red, green=green, blue=blue)


def _painted(name, color, **attrs):
    entry = NS(id="generic_diffuse", name="Color", value=color and _rgb(*color), **attrs)
    return NS(id=name, name=name, appearanceProperties=[entry])


_STEEL = _painted("Steel - Satin", (160, 160, 160))
_BLACK = _painted("Black", (10, 10, 10))
_GREEN = _painted("Green", (0, 200, 0))


def _steel_body(**attrs):
    body = fakes.fake_body("Panel", 1.0, 6.0, (0, 0, 0))
    vars(body).update(dict(material=NS(appearance=_STEEL), appearance=_STEEL), **attrs)
    return body


def _color(body=None, **component_attrs):
    body = body or _steel_body()
    component = fakes.obj("Component", name="Door", bRepBodies=[body], **component_attrs)
    design = fakes.obj("Design", allComponents=[component])
    return extract_bodies(design, Context())[0].get("color")


def test_the_color_comes_from_what_fusion_shows():
    assert _color() == [160, 160, 160]
    assert _color(_steel_body(appearance=_BLACK)) == [10, 10, 10]
    assert _color(appearance=_GREEN) == [0, 200, 0]
    # The component's doesn't cover one that the body has of its own.
    assert _color(_steel_body(appearance=_BLACK), appearance=_GREEN) == [10, 10, 10]
    assert _color(_steel_body(faces=[NS(appearance=_GREEN)] * 2)) == [0, 200, 0]
    mixed = [NS(appearance=_GREEN), NS(appearance=_BLACK)]
    assert _color(_steel_body(appearance=_BLACK, faces=mixed)) == [10, 10, 10]
    # Every face of these 61 is green, so Fusion shows the body green, however many there are.
    assert _color(_steel_body(faces=[NS(appearance=_GREEN)] * 61)) == [0, 200, 0]
    body = _steel_body()
    del body.appearance
    assert _color(body) == [160, 160, 160]


def _faces(*counted):
    return [NS(appearance=look) for look, count in counted for _ in range(count)]


@pytest.mark.parametrize('green, black, color', [
    (9, 1, [0, 200, 0]),     # one face in ten may differ
    (8, 2, [160, 160, 160]),  # more do, so the body keeps its own color
    (55, 6, [0, 200, 0]),     # 61 faces, of which 6 may differ
    (54, 7, [160, 160, 160]),
    (4000, 1, [0, 200, 0]),
])
def test_nearly_all_faces_give_the_body_its_color(green, black, color):
    for faces in (_faces((_GREEN, green), (_BLACK, black)), _faces((_BLACK, black), (_GREEN, green))):
        assert _color(_steel_body(faces=faces)) == color


def test_a_face_without_its_own_look_shows_the_body_as_a_placement_has_it():
    at = pt(1, 2, 3)
    evaluator = NS(getParameterAtPoint=lambda point: (True, point), isParameterOnFace=lambda _: True)
    plain = [NS(appearance=_STEEL, appearanceSourceType=1, pointOnFace=at, evaluator=evaluator)]
    faces = [NS(appearance=_GREEN, appearanceSourceType=4) for _ in range(9)] + plain
    body = _steel_body(faces=faces)
    body.createForAssemblyContext = lambda occurrence: NS(appearance=_BLACK, faces=faces)
    component = fakes.obj("Component", name="Door", bRepBodies=[body])
    component.parentDesign = NS(rootComponent=NS(allOccurrencesByComponent=lambda _: [NS(appearance=None)]),
                                activeOccurrence=None)
    row = extract_bodies(fakes.obj("Design", allComponents=[component]), Context())[0]
    assert row["color"] == [0, 200, 0]
    assert row["face_colors"] == [{"color": [10, 10, 10], "points_mm": [[10, 20, 30]]}]


class _Face:
    reads = 0

    def __init__(self, look):
        self.look = look

    @property
    def appearance(self):
        _Face.reads += 1
        return self.look


def test_reading_faces_stops_when_none_can_have_nearly_all():
    _Face.reads = 0
    faces = [_Face(_GREEN if n % 2 else _BLACK) for n in range(4000)]
    component = fakes.obj("Component", name="Door", bRepBodies=[])
    color = body_look(_steel_body(faces=faces), component, {}, {})[1]
    # Half of them differ, which shows after about a fifth: 400 faces in 4000 may differ.
    assert color == (160, 160, 160) and _Face.reads < 1000


def test_placements_that_look_alike_read_all_faces_once():
    _Face.reads = 0
    faces = [_Face(_GREEN) for _ in range(500)]
    body = _steel_body(faces=faces)
    body.createForAssemblyContext = lambda occurrence: NS(appearance=_STEEL, faces=faces)
    component = fakes.obj("Component", name="Door", bRepBodies=[body])
    color = body_look(body, component, {}, {}, [NS(appearance=None)] * 8)[1]
    # All 500 once, and the first 60 again for each of the other seven placements.
    assert color == (0, 200, 0) and _Face.reads == 500 + 7 * 60


def test_a_color_that_cannot_be_told_is_left_out():
    textured = _painted("Wood", None, connectedTexture=NS())
    assert _color(_steel_body(appearance=textured)) == [160, 160, 160]
    assert _color(_steel_body(appearance=textured, material=None)) == [176, 176, 176]
    several = _painted("Two tone", None, values=[_rgb(1, 2, 3), _rgb(4, 5, 6)])
    assert _color(_steel_body(appearance=several)) is None
    based = _painted("Printed", (5, 6, 7), connectedTexture=NS())
    assert _color(_steel_body(appearance=based)) == [5, 6, 7]
    other = NS(name="Odd", appearanceProperties=[NS(id="odd_color", name="Color", value=_rgb(9, 8, 7))])
    assert _color(_steel_body(appearance=other)) == [9, 8, 7]
    assert _color(_steel_body(appearance=_look("Plain"), material=None)) is None


@pytest.mark.parametrize('texture', [dict(connectedTexture=NS()), dict(hasConnectedTexture=True)])
def test_textured_black_uses_a_stated_color_instead(texture):
    textured = _painted("Grain", (0, 0, 0), **texture)
    assert _color(_steel_body(appearance=textured)) == [160, 160, 160]
    assert _color(_steel_body(appearance=textured), appearance=_GREEN) == [0, 200, 0]
    assert _color(_steel_body(appearance=textured, material=NS(appearance=_GREEN))) == [0, 200, 0]
    assert _color(_steel_body(appearance=textured, material=None)) == [176, 176, 176]


@pytest.mark.parametrize('base', [None, (0, 0, 0)])
def test_the_clear_coat_of_a_textured_appearance_is_not_its_color(base):
    # Fusion's woods give no base color, and pure white for the coat above the picture.
    grain = _painted("Grain", base, hasConnectedTexture=True)
    grain.appearanceProperties[0].id = "opaque_albedo"
    grain.appearanceProperties.append(NS(id="surface_albedo", name="Color", objectType="adsk::core::ColorProperty",
                                         value=_rgb(255, 255, 255)))
    assert _color(_steel_body(appearance=grain)) == [160, 160, 160]
    assert _color(_steel_body(appearance=grain, material=None)) == [176, 176, 176]


@pytest.mark.parametrize('textured, body_color, face_colors', [(True, (176, 176, 176), [[9, 9, 9]]), (False, (0, 0, 0), [[0, 0, 0], [9, 9, 9]])])
def test_black_from_the_file_with_the_colors_on_screen_is_no_color_of_a_picture(textured, body_color, face_colors):
    from extract import bodies
    look = _painted("Grain", (0, 0, 0), hasConnectedTexture=textured)
    screen = NS(unsure=lambda *_: True, look=lambda *_: ((0, 0, 0), [((0, 0, 0), [[1, 1, 1]]), ((9, 9, 9), [[2, 2, 2]])], [], False))
    body = _steel_body(appearance=look, material=None)
    _, color, _, faces, notes, read = bodies._look(body, fakes.obj("Component", name="Panel"), {}, {}, None, screen)
    assert (color, [face["color"] for face in faces], read) == (body_color, face_colors, True)
    assert len(notes) == (1 if textured else 0)


def test_a_black_body_with_a_picture_for_its_roughness_stays_black():
    from extract import appearance
    rough = _painted("Rubber", (0, 0, 0))
    rough.appearanceProperties.append(NS(id="surface_roughness", name="Roughness", value=0.2, hasConnectedTexture=True,
                                         objectType="adsk::core::FloatProperty"))
    assert _color(_steel_body(appearance=rough)) == [0, 0, 0]
    assert not appearance._textured(rough)


def test_a_plain_black_body_stays_black():
    plain = _painted("Plain black", (0, 0, 0), hasConnectedTexture=False, connectedTexture=None)
    assert _color(_steel_body(appearance=plain)) == [0, 0, 0]


def test_a_textured_color_that_is_almost_black_stays_the_color():
    textured = _painted("Printed", (0, 0, 1), connectedTexture=NS())
    assert _color(_steel_body(appearance=textured)) == [0, 0, 1]


@pytest.mark.parametrize('flag', [None, True])
def test_an_unreadable_texture_does_not_stop_the_export(flag):
    class Unreadable(NS):
        @property
        def connectedTexture(self):
            raise RuntimeError("texture unavailable")

        @property
        def hasConnectedTexture(self):
            if flag is None:
                raise RuntimeError("texture flag unavailable")
            return flag

    look = _painted("Paint", (0, 0, 0))
    look.appearanceProperties[0] = Unreadable(**vars(look.appearanceProperties[0]))
    assert _color(_steel_body(appearance=look)) == ([0, 0, 0] if flag is None else [160, 160, 160])


def test_a_textured_body_without_a_plain_color_names_the_lost_picture():
    textured = _painted("Grain", (0, 0, 0), connectedTexture=NS())
    body = _steel_body(appearance=textured, material=None)
    component = fakes.obj("Component", name="Panel", bRepBodies=[body])
    context = Context()
    row = extract_bodies(fakes.obj("Design", allComponents=[component]), context)[0]
    assert row["color"] == [176, 176, 176]
    assert context.warnings == ["Info: Panel: the picture can't be read; the body has plain gray (176, 176, 176)"]


def _placed_color(*overrides, around=None):
    """A steel body whose placements have the given appearance overrides."""
    body = _steel_body()
    outer = around and NS(appearance=around, assemblyContext=None)
    placements = [NS(appearance=look, assemblyContext=outer) for look in overrides]
    # The body as a placement shows it still states the material's appearance here.
    body.createForAssemblyContext = lambda occurrence: NS(appearance=_STEEL, faces=[])
    component = fakes.obj("Component", name="Door", bRepBodies=[body])
    component.parentDesign = NS(rootComponent=NS(allOccurrencesByComponent=lambda _: placements),
                                activeOccurrence=None)
    context = Context()
    row = extract_bodies(fakes.obj("Design", allComponents=[component]), context)[0]
    return row.get("color"), [text for text in context.warnings if "different colors" in text]


def test_the_most_frequent_color_of_the_placements_wins():
    assert _placed_color(_BLACK) == ([10, 10, 10], [])
    assert _placed_color(None, around=_GREEN) == ([0, 200, 0], [])
    color, notes = _placed_color(_GREEN, _BLACK, _BLACK)
    assert color == [10, 10, 10]
    assert len(notes) == 1 and notes[0].startswith("Info: Door: ") and "Panel" in notes[0]


def test_textured_black_copies_do_not_outvote_a_known_color():
    textured = _painted("Grain", (0, 0, 0), connectedTexture=NS())
    assert _placed_color(textured, textured, _GREEN) == ([0, 200, 0], [])
    assert _placed_color(*[textured] * 9, _GREEN) == ([0, 200, 0], [])
    assert _placed_color(textured, textured) == ([160, 160, 160], [])
    plain = _painted("Plain black", (0, 0, 0))
    assert _placed_color(plain, plain, _GREEN)[0] == [0, 0, 0]


def test_a_placement_shows_its_own_body_appearance():
    body = _steel_body()
    body.createForAssemblyContext = lambda occurrence: NS(appearance=_BLACK, faces=[])
    component = fakes.obj("Component", name="Door", bRepBodies=[body])
    component.parentDesign = NS(rootComponent=NS(allOccurrencesByComponent=lambda _: [NS(appearance=None)]),
                                activeOccurrence=None)
    design = fakes.obj("Design", allComponents=[component])
    row = extract_bodies(design, Context())[0]
    assert row["color"] == [10, 10, 10]
    validate({**extract_design(fakes.fake_app(), box_design()[0]), "bodies": [row]})


@pytest.mark.parametrize('kind', ['fillet', 'chamfer'])
@pytest.mark.parametrize('health, second_normal, there, left', [
    (2, (0, 0, 1), True, []),   # failed in Fusion, on the line of a split face: there is nothing to cut
    (0, (0, 0, 1), False, None),
    (2, (1, 0, 0), True, ['unsupported']),    # failed for another reason, on a sharp edge
])
def test_a_failed_fillet_or_chamfer_on_smooth_edges_is_skipped(kind, health, second_normal, there, left):
    from extract.common import Context
    from extract.model import extract_timeline

    def side(normal):
        return obj('BRepFace', evaluator=NS(getNormalAtPoint=lambda point: (True, fakes.pt(*normal))))

    edge = obj('BRepEdge', pointOnEdge=fakes.pt(2, 1.5, 1), faces=[side((0, 0, 1)), side(second_normal)])
    edge_set = 'ConstantRadiusFilletEdgeSet' if kind == 'fillet' else 'EqualDistanceChamferEdgeSet'
    size = {'radius' if kind == 'fillet' else 'distance': fakes.param(0.1)}
    feature = obj('FilletFeature' if kind == 'fillet' else 'ChamferFeature',
                  edgeSets=[obj(edge_set, edges=[edge], isTangentChain=False, **size)])
    step = NS(entity=feature, name='Step1', isSuppressed=False, healthState=health)
    # A body without a box: the comparison of the bodies can't show that the step did nothing.
    bodies = [fakes.fake_body('Body1', 12.0, 38.0, (2.0, 1.5, 0.5))] if there else []
    ctx = Context()
    rows = extract_timeline(fakes.fake_design([step], bodies), ctx)
    assert [row['kind'] for row in rows] == ([kind] if left is None else left), rows
    assert any('changes no shape' in warning for warning in ctx.warnings) == (left == [])


@pytest.mark.parametrize('kind', ['fillet', 'chamfer'])
def test_the_bodies_before_a_step_on_smooth_edges_are_read_before_it(kind, monkeypatch):
    from extract import start_shape
    from extract.common import Context
    from extract.model import extract_timeline

    up = lambda: obj('BRepFace', evaluator=NS(getNormalAtPoint=lambda point: (True, fakes.pt(0, 0, 1))))
    edge = obj('BRepEdge', pointOnEdge=fakes.pt(2, 1.5, 1), faces=[up(), up()])
    edge_set = 'ConstantRadiusFilletEdgeSet' if kind == 'fillet' else 'EqualDistanceChamferEdgeSet'
    size = {'radius' if kind == 'fillet' else 'distance': fakes.param(0.1)}
    feature = obj('FilletFeature' if kind == 'fillet' else 'ChamferFeature',
                  edgeSets=[obj(edge_set, edges=[edge], isTangentChain=False, **size)])
    design = fakes.fake_design([NS(entity=feature, name='Step1', isSuppressed=False, healthState=0)])
    seen, prepare = [], start_shape.StartShapes.prepare

    def noted(self, *args, **kwargs):
        seen.append(design.timeline.markerPosition)
        return prepare(self, *args, **kwargs)
    monkeypatch.setattr(start_shape.StartShapes, 'prepare', noted)
    extract_timeline(design, Context())
    assert seen == [0]


def mirror_design(kinds, later=(), made=('Body1 (1)',), **attrs):
    """The 40 x 30 x 10 mm box, a cut, and a mirror across the plane x = 50 mm.

    The component holds Body1 once the marker is past the extrude, and the bodies in `made`
    as well once it is past the mirror, as Fusion shows it while the timeline is rolled.
    """
    design, sketch = box_design()
    body = design.allComponents[0].bRepBodies[0]
    body.objectType = 'adsk::fusion::BRepBody'
    body.boundingBox = NS(minPoint=pt(0, 0, 0), maxPoint=pt(4, 3, 1))
    cut = obj('ExtrudeFeature', name='Cut1', profile=fakes.profile_for(sketch), operation=1,
              hasTwoExtents=False, taperAngle=fakes.param(0.0), participantBodies=[body],
              extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(0.2)))
    copies = [fakes.fake_body(name, 12.0, 38.0, (8.0, 1.5, 0.5)) for name in made]

    class Component:
        name = 'Part'

        @property
        def bRepBodies(self):
            made_yet = [body] if design.timeline.markerPosition >= 2 else []
            return made_yet + (copies if design.timeline.markerPosition >= 3 + len(cuts) else [])

    component = Component()
    cut2 = obj('ExtrudeFeature', name='Cut2', profile=fakes.profile_for(sketch), operation=1,
               hasTwoExtents=False, taperAngle=fakes.param(0.0), participantBodies=[body],
               extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(0.3)))
    chosen = {'body': body, 'feature': cut, 'feature2': cut2}
    cuts = [fakes.timeline_object(cut, 'Cut1')]
    if 'feature2' in kinds:
        cuts.append(fakes.timeline_object(cut2, 'Cut2'))
    mirror = obj('MirrorFeature', parentComponent=component,
                 mirrorPlane=NS(geometry=NS(origin=pt(5, 0, 0), normal=pt(2, 0, 0))),
                 inputEntities=[chosen[kind] for kind in kinds], **attrs)
    design.timeline = fakes.Timeline(design.timeline._items + [
        *cuts, fakes.timeline_object(mirror, 'Mirror1'), *later])
    design.allComponents = [component]
    return design, copies


def mirror_steps(design):
    from extract.common import Context
    from extract.model import extract_timeline
    ctx = Context()
    ctx.design = design
    # Without the box's sketch, extrude, and cut.
    return extract_timeline(design, ctx)[3:], ctx.warnings


MIRROR_PLANE = {'origin': [50, 0, 0], 'normal': [1, 0, 0]}


@pytest.mark.parametrize('combine', [False, True])
def test_mirror_of_bodies_only(combine):
    design, _ = mirror_design(['body'], isCombine=combine, made=() if combine else ('Body1 (1)',))
    (entry,), warnings = mirror_steps(design)
    expected = {'id': 't4', 'name': 'Mirror1', 'kind': 'mirror', 'suppressed': False,
                'bodies': ['Body1'], 'plane': MIRROR_PLANE}
    if combine:
        expected['combine'] = True
    else:
        expected['body_names'] = ['Body1 (1)']
    assert entry == expected
    assert warnings == []


def test_mirror_of_features_only():
    design, _ = mirror_design(['feature'], isCombine=False, made=())
    (entry,), warnings = mirror_steps(design)
    assert entry == {'id': 't4', 'name': 'Mirror1', 'kind': 'mirror', 'suppressed': False,
                     'features': ['Cut1'], 'plane': MIRROR_PLANE}
    assert warnings == []


@pytest.mark.parametrize('kinds', [['body', 'feature'], ['feature', 'body']])
def test_mirror_of_bodies_and_features_is_two_mirrors_bodies_first(kinds):
    design, _ = mirror_design(kinds, isCombine=False)
    model = extract_design(fakes.fake_app(), design)
    assert model['timeline'][3:] == [
        {'id': 't4', 'name': 'Mirror1', 'kind': 'mirror', 'suppressed': False,
         'bodies': ['Body1'], 'plane': MIRROR_PLANE, 'combine': False, 'body_names': ['Body1 (1)']},
        {'id': 't4_features', 'name': 'Mirror1', 'kind': 'mirror', 'suppressed': False,
         'features': ['Cut1'], 'plane': MIRROR_PLANE}]
    assert [b['name'] for b in model['bodies']] == ['Body1', 'Body1 (1)']
    assert model['warnings'] == ['Info: Mirror1: its inputs are bodies and features; written as two mirrors, '
                                 'the bodies first and then the features']
    assert design.timeline.markerPosition == design.timeline.count
    validate(model)


@pytest.mark.parametrize('kinds', [['body', 'feature', 'feature2'], ['feature', 'body', 'feature2']])
def test_mirror_of_a_body_and_two_features_mirrors_each_input_once(kinds):
    design, _ = mirror_design(kinds, isCombine=False)
    model = extract_design(fakes.fake_app(), design)
    assert [e['name'] for e in model['timeline']] == ['Sketch1', 'Extrude1', 'Cut1', 'Cut2', 'Mirror1', 'Mirror1']
    assert model['timeline'][4:] == [
        {'id': 't5', 'name': 'Mirror1', 'kind': 'mirror', 'suppressed': False,
         'bodies': ['Body1'], 'plane': MIRROR_PLANE, 'combine': False, 'body_names': ['Body1 (1)']},
        {'id': 't5_features', 'name': 'Mirror1', 'kind': 'mirror', 'suppressed': False,
         'features': ['Cut1', 'Cut2'], 'plane': MIRROR_PLANE}]
    assert [b['name'] for b in model['bodies']] == ['Body1', 'Body1 (1)']
    validate(model)


@pytest.mark.parametrize('kind, attrs', [
    ('ExtrudeFeature', {'operation': 3}), ('RevolveFeature', {'operation': 4}),
    ('CircularPatternFeature', {}), ('CombineFeature', {'operation': 0})])
def test_mirror_of_a_body_and_a_feature_that_makes_bodies_is_refused(kind, attrs):
    design, _ = mirror_design(['body', 'feature'], isCombine=False)
    mirror = design.timeline.item(3).entity
    mirror.inputEntities = [mirror.inputEntities[0], obj(kind, name='Maker', **attrs)]
    (entry,), _ = mirror_steps(design)
    assert entry['kind'] == 'unsupported'
    assert 'Maker makes or replaces whole bodies' in entry['reason']


@pytest.mark.parametrize('x, reason', [
    (4, None), (0, None), (2, 'cuts through the bounds of Body1'), (3.9, 'cuts through the bounds of Body1'),
    (None, 'the bounds of Body1 are unavailable')])
def test_mirror_of_bodies_and_features_needs_the_body_on_one_side_of_the_plane(x, reason):
    design, _ = mirror_design(['body', 'feature'], isCombine=False)
    mirror = design.timeline.item(3).entity
    if x is None:
        del mirror.inputEntities[0].boundingBox
    else:
        mirror.mirrorPlane.geometry.origin = pt(x, 0, 0)
    entries, _ = mirror_steps(design)
    if reason is None:
        assert [e['kind'] for e in entries] == ['mirror', 'mirror']
    else:
        assert [e['kind'] for e in entries] == ['unsupported']
        assert reason in entries[0]['reason']


def test_suppressed_mirror_of_bodies_and_features():
    design, _ = mirror_design(['body', 'feature'], isCombine=False)
    design.timeline.item(3).isSuppressed = True
    entries, warnings = mirror_steps(design)
    assert [(e['kind'], e['suppressed']) for e in entries] == [('mirror', True)] * 2
    assert warnings == []


@pytest.mark.parametrize('attrs, made, reason', [
    ({'isCombine': True}, (), 'mirror of bodies and features with copies joined to their originals'),
    ({}, ('Body1 (1)',), 'Fusion does not say whether the mirrored bodies are joined to their originals'),
    ({'isCombine': False}, (), 'went from 1 to 1 bodies'),
    ({'isCombine': False}, ('Body1 (1)', 'Body1 (2)'), 'went from 1 to 3 bodies'),
    ({'isCombine': False}, ('Body1',), 'two bodies have the same name'),
])
def test_mirror_of_bodies_and_features_refusals(attrs, made, reason):
    design, _ = mirror_design(['body', 'feature'], made=made, **attrs)
    (entry,), warnings = mirror_steps(design)
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']
    assert any('Mirror1' in w and reason in w for w in warnings)


def later_step(use, body):
    plane = NS(geometry=NS(origin=pt(5, 0, 0), normal=pt(1, 0, 0)))
    if use == 'split':
        return obj('SplitBodyFeature', splittingTool=plane, splitBody=body, bodies=[])
    if use == 'remove':
        return obj('RemoveFeature', bodies=[body])
    if use == 'combine':
        other = obj('BRepBody', name='Tool')
        return obj('CombineFeature', targetBody=other, toolBodies=[body], operation=0, isKeepToolBodies=False)
    if use == 'cut':
        return obj('ExtrudeFeature', profile=fakes.profile_for(fakes.box_sketch('sk1')), operation=1,
                   hasTwoExtents=False, taperAngle=fakes.param(0.0), participantBodies=[body],
                   extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(0.1)))
    if use == 'pattern':
        axis = NS(geometry=NS(origin=pt(0, 0, 0), direction=pt(0, 0, 1)))
        return obj('CircularPatternFeature', inputEntities=[body], axis=axis,
                   totalAngle=fakes.param(math.pi), quantity=fakes.param(2))
    return obj('MirrorFeature', mirrorPlane=plane, inputEntities=[body], isCombine=True)


@pytest.mark.parametrize('use', ['split', 'remove', 'combine', 'cut', 'pattern', 'mirror'])
@pytest.mark.parametrize('picked', ['original', 'mirrored', 'named'])
def test_later_step_on_a_body_of_a_mirror_of_bodies_and_features(use, picked):
    body = obj('BRepBody', name='Body1' if picked == 'original' else 'Body1 (1)')
    later = fakes.timeline_object(later_step(use, body), 'Later')
    design, copies = mirror_design(['body', 'feature'], [later], isCombine=False)
    if picked != 'named':  # the copy isn't where the mirror puts the source, so its name can't be told
        copies[0].physicalProperties.centerOfMass = pt(9, 1.5, 0.5)
    entries, _ = mirror_steps(design)
    assert [e['kind'] for e in entries[:2]] == ['mirror', 'mirror']
    if picked == 'original':
        assert entries[2]['kind'] != 'unsupported'
        assert '"Body1"' in json.dumps(entries[2])
    elif picked == 'named':
        assert entries[0]['body_names'] == ['Body1 (1)']
        assert entries[2]['kind'] != 'unsupported'
        assert '"Body1 (1)"' in json.dumps(entries[2])
    else:
        assert entries[2]['kind'] == 'unsupported'
        assert 'uses body Body1 (1), made by Mirror1' in entries[2]['reason']


def test_later_step_on_a_mirror_of_bodies_and_features_itself():
    mirror = obj('MirrorFeature', name='Mirror1')
    later = fakes.timeline_object(later_step('mirror', mirror), 'Later')
    design, _ = mirror_design(['body', 'feature'], [later], isCombine=False)
    entries, _ = mirror_steps(design)
    assert entries[-1]['kind'] == 'unsupported'
    assert 'uses Mirror1, a mirror of bodies and features' in entries[-1]['reason']


def test_linked_mirror_of_bodies_and_features_is_refused():
    from extract.model import _extract_part
    design, _ = mirror_design(['body', 'feature'], isCombine=False)
    model = _extract_part(fakes.fake_app(), design, read_only=True)
    assert any("a linked design's timeline isn't rolled" in w for w in model['warnings'])


ELL = ((0, 0), (2, 0), (2, 1), (1, 1), (1, 3), (0, 3))  # area 4 cm2, centroid (0.75, 1.25)
RING = ((2.5, 1), (3.5, 1), (3.5, 2), (2.5, 2))  # with a square counter: area 0.75 cm2
COUNTER = ((2.75, 1.25), (3.25, 1.25), (3.25, 1.75), (2.75, 1.75))


def _text_face(z, area, centroid, *loops):
    def middle(a, b):
        return NS(pointOnEdge=pt((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, z))

    return obj('BRepFace', geometry=obj('Plane'), pointOnFace=pt(*loops[0][0], z),
               evaluator=NS(getNormalAtPoint=lambda point: (True, pt(0, 0, 1))),
               area=area, centroid=pt(*centroid, z),
               vertices=[NS(geometry=pt(*p, z)) for loop in loops for p in loop],
               edges=[middle(a, b) for loop in loops for a, b in zip(loop, loop[1:] + loop[:1])])


def _text_emboss(depth=.1, faces=None, volume=None, normal=(0, 0, 1), **change):
    # A 12 cm3 box from z = 0 to 1 cm, with the text "LO" raised from or sunk into its top.
    sketch = fakes.box_sketch('emboss')
    curves = fakes.outline(*ELL) + fakes.outline(*RING) + fakes.outline(*COUNTER)
    text = fakes.sketch_text(sketch, 'LO', curves)
    top = obj('BRepFace', geometry=obj('Plane'), pointOnFace=pt(2, 1.5, 1),
              evaluator=NS(getNormalAtPoint=lambda point: (True, pt(*normal))))
    top.body = NS(name='Body1', volume=12.0)
    if faces is None:
        faces = [_text_face(1 + depth, 4.0, (.75, 1.25), ELL), _text_face(1 + depth, .75, (3, 1.5), RING, COUNTER)]
    feature = obj('EmbossFeature', profiles=[text], inputFaces=[top], depth=fakes.param(depth),
                  horizontalDistance=fakes.param(0), verticalDistance=fakes.param(0),
                  rotationAngle=fakes.param(0), faces=faces,
                  bodies=[NS(name='Body1', volume=12.0 + 4.75 * depth if volume is None else volume)])
    for key, value in change.items():
        setattr(feature, key, value)
    design, _ = box_design([fakes.timeline_object(sketch, 'Sketch2'), fakes.timeline_object(feature, 'Emboss1')])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model, model['timeline'][-1]


@pytest.mark.parametrize('depth, mode', [(.1, 'emboss'), (-.1, 'deboss')])
def test_emboss_of_a_sketch_text_stays_a_step(depth, mode):
    model, entry = _text_emboss(depth)
    assert entry['kind'] == 'emboss', entry.get('reason')
    outlines = model['timeline'][-2]
    assert outlines['name'] == 'Emboss1 text outlines "LO"'
    assert entry['parameters'] == {
        'sketch': outlines['id'], 'face': [20, 15, 10], 'targets': ['Body1'], 'depth': 1, 'mode': mode,
        'profiles': [
            {'loops': [{'outer': True, 'curves': ['x1', 'x2', 'x3', 'x4', 'x5', 'x6']}]},
            {'loops': [{'outer': True, 'curves': ['x7', 'x8', 'x9', 'x10']},
                       {'outer': False, 'curves': ['x11', 'x12', 'x13', 'x14']}]}]}
    assert [(c['start'], c['end']) for c in outlines['lines'][:2]] == [([0, 0], [20, 0]), ([20, 0], [20, 10])]
    assert model['warnings'][-1] == ('Info: Emboss1: text "LO" is exported as its outline curves; it keeps '
                                     "its shape but can't be edited as text")


# The L turned half around about its centroid has the same area and centroid.
TURNED = tuple((1.5 - x, 2.5 - y) for x, y in ELL)


@pytest.mark.parametrize('change, reason', [
    ({'faces': [_text_face(1.1, 4.0, (.75, 1.25), TURNED), _text_face(1.1, .75, (3, 1.5), RING, COUNTER)]},
     'leaves the outline'),
    ({'faces': [_text_face(1.1, 4.75, (21 / 19, 49 / 38), ELL)]},
     'it made 1 faces at its depth for 2 outline regions'),
    ({'faces': [_text_face(1.1, 3.0, (.75, 1.25), ELL), _text_face(1.1, 1.75, (12 / 7, 19 / 14), RING)]},
     'has the area and place of no outline region'),
    ({'faces': []}, 'area of its profiles'),
    ({'volume': 13.0}, 'volume'),
    ({'normal': (0, 1, 0)}, 'not parallel'),
])
def test_emboss_of_a_text_that_is_not_proven_is_refused(change, reason):
    model, entry = _text_emboss(**change)
    assert entry['kind'] == 'unsupported'
    assert entry['reason'].startswith('EmbossFeature Emboss1: ')
    assert reason in entry['reason']
    assert not any('is exported as its outline' in note for note in model['warnings'])


def test_emboss_of_a_text_on_a_cone_is_refused():
    _, entry = _text_emboss(inputFaces=[obj('BRepFace', geometry=obj('Cone'))])
    assert entry['reason'].startswith('EmbossFeature Emboss1: it goes onto a cone')


def test_outline_areas_and_centroids_are_exact():
    from extract.text import outline_regions
    # A half disk, a cap below a parabola, a quarter disk with a rational spline, and a circle.
    sketch = dict(
        lines=[dict(id='a', start=[0, 10], end=[0, -10]), dict(id='b', start=[20, 0], end=[0, 0]),
               dict(id='c', start=[0, 0], end=[10, 0]), dict(id='d', start=[0, 10], end=[0, 0])],
        arcs=[dict(id='e', center=[0, 0], start=[0, -10], end=[0, 10], sweep_deg=180, radius_mm=10)],
        circles=[dict(id='f', center=[5, 7], radius_mm=3)],
        splines=[dict(id='s1', degree=2, knots=[0, 0, 0, 1, 1, 1], points=[[0, 0], [10, 20], [20, 0]]),
                 dict(id='s2', degree=2, knots=[0, 0, 0, 1, 1, 1], points=[[10, 0], [10, 10], [0, 10]],
                      weights=[1, math.sqrt(.5), 1])])
    regions = outline_regions(sketch, [{'loops': [{'outer': True, 'curves': ids}]} for ids in
                                       (['e', 'a'], ['s1', 'b'], ['c', 's2', 'd'], ['f'])])
    third = 40 / (3 * math.pi)
    expected = [(50 * math.pi, (third, 0)), (400 / 3, (10, 4)), (25 * math.pi, (third, third)), (9 * math.pi, (5, 7))]
    for region, (area, centroid) in zip(regions, expected):
        assert region['area'] == pytest.approx(area, rel=1e-12)
        assert region['centroid'] == pytest.approx(centroid, abs=1e-10)


@pytest.mark.parametrize('curve, on, off', [
    (('arcs', dict(center=[0, 0], start=[10, 0], end=[0, 10], sweep_deg=90, radius_mm=10)), [6, 8], [-6, 8]),
    (('circles', dict(center=[0, 0], radius_mm=10)), [-6, -8], [6, 8.01]),
    (('splines', dict(degree=2, knots=[0, 0, 0, 1, 1, 1], points=[[0, 0], [10, 20], [20, 0]])), [5, 7.5], [5, 7.51]),
])
def test_points_on_an_outline_curve(curve, on, off):
    from extract.text import _on_curve
    assert _on_curve(on, *curve)
    assert not _on_curve(off, *curve)


_QUARTER_ABOUT_X = [[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0]]


def _named_component(name):
    return NS(name=name, entityToken="component-" + name, sketches=[], bRepBodies=[])


def _sketch_beside(kind="ExtrudeFeature", sketch_rows=None, here_rows=None, text=False, **change):
    """A step in component Base whose sketch, without an earlier row, is in component Sketches.
    Lengths are in cm. Returns (design, feature, sketch, the two components)."""
    base, other = _named_component("Base"), _named_component("Sketches")
    root = NS(name="Root", entityToken="component-root", bRepBodies=[])
    fakes.component_document([root, base, other]).rootComponent = root
    sketch = fakes.box_sketch()
    sketch.name, sketch.parentComponent, sketch.isLightBulbOn = "Outline", other, True
    values = dict(profile=fakes.profile_for(sketch), operation=3, parentComponent=base, name="Step1",
                  taperAngle=fakes.param(0.0))
    if kind == "ExtrudeFeature":
        values.update(hasTwoExtents=False,
                      extentDefinition=obj("DistanceExtentDefinition", distance=fakes.param(1.0)))
    values.update(change)
    feature = obj(kind, **values)
    design = fakes.fake_design([fakes.timeline_object(feature, "Step1")])
    design.allComponents = [base]
    root.allOccurrences = [_Occurrence(design, "Base:1", base, here_rows or _moved_by(), 0),
                           _Occurrence(design, "Sketches:1", other, sketch_rows or _moved_by(), 0)]
    return design, feature, sketch, (base, other)


def _timeline_of(design):
    return extract_design(fakes.fake_app(), design)


def _refused_step(model):
    """What the warnings say about steps that are kept as finished shape."""
    refused = [w for w in model["warnings"] if " skipped: " in w]
    assert len(refused) == 1, model["warnings"]
    return refused[0]


@pytest.mark.parametrize("rows", [_moved_by(), _moved_by(1, 2, 3)])
def test_a_step_sketch_of_a_component_in_the_same_place_is_exported_as_it_was(rows):
    design, *_ = _sketch_beside(sketch_rows=rows, here_rows=rows)
    model = _timeline_of(design)
    sketch, extrude = model["timeline"]
    assert sketch["plane"] == {"origin": [0, 0, 0], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0],
                               "standard": "XY", "offset_mm": 0.0}
    assert extrude["kind"] == "extrude" and extrude["sketch"] == sketch["id"]
    assert model["warnings"] == []


def test_a_step_sketch_of_a_moved_component_is_moved_with_it():
    design, *_ = _sketch_beside(sketch_rows=_moved_by(z=3), here_rows=_moved_by(z=1))
    model = _timeline_of(design)
    validate(model)
    sketch, extrude = model["timeline"]
    assert sketch["plane"]["origin"] == pytest.approx([0, 0, 20])
    assert sketch["plane"]["offset_mm"] == pytest.approx(20)
    assert extrude["extent"] == {"type": "distance", "distance_mm": 10.0, "direction": "positive"}
    assert model["warnings"] == [
        "Info: Step1: its sketch Outline stands in component Sketches; it is exported here with the step"]


def test_a_step_sketch_of_a_turned_component_is_turned_with_it():
    turn = [row[:3] + [shift] for row, shift in zip(_QUARTER_ABOUT_X, (1, 0, 2))]
    design, *_ = _sketch_beside(sketch_rows=turn)
    plane = _timeline_of(design)["timeline"][0]["plane"]
    assert plane["origin"] == pytest.approx([10, 0, 20])
    assert plane["x_dir"] == pytest.approx([1, 0, 0])
    assert plane["y_dir"] == pytest.approx([0, 0, 1])


def test_a_carried_step_sketch_stays_hidden():
    design, _feature, sketch, (_base, other) = _sketch_beside(sketch_rows=_moved_by(z=3))
    sketch.isLightBulbOn = False
    other.sketches = [sketch]
    assert _timeline_of(design)["timeline"][0]["visible"] is False


@pytest.mark.parametrize("change,why", [
    ("twice", "component Sketches has 2 matching occurrences"),
    ("mirrored", "component Sketches is placed as a mirror image"),
    ("suppressed", r"another component \(Sketches\) and the step is suppressed"),
])
def test_a_step_sketch_without_a_proven_place_is_refused(change, why):
    mirrored = [[-1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
    design, _feature, _sketch, (base, other) = _sketch_beside(
        sketch_rows=mirrored if change == "mirrored" else _moved_by(z=3))
    if change == "twice":
        root = base.parentDesign.rootComponent
        root.allOccurrences.append(_Occurrence(design, "Sketches:2", other, _moved_by(z=9), 0))
    if change == "suppressed":
        design.timeline.item(0).isSuppressed = True
        base.parentDesign.rootComponent.allOccurrences = [
            _Occurrence(design, "Base:1", base, _moved_by(), 1),
            _Occurrence(design, "Sketches:1", other, _moved_by(z=3), 1)]
    model = _timeline_of(design)
    assert not any(entry["kind"] in ("sketch", "extrude") for entry in model["timeline"])
    assert re.search(why, _refused_step(model)), _refused_step(model)


def test_a_step_sketch_of_another_component_in_a_linked_design_is_refused():
    _design, feature, sketch, _components = _sketch_beside()
    with pytest.raises(features.Unsupported, match=r"another component \(Sketches\).*timeline isn't rolled"):
        features.input_sketch(feature, feature.profile, sketch, "t1_profile", "Step1", "profile sketch",
                              Context(), True, False)


@pytest.mark.parametrize("replaced", [False, True])
def test_two_extrudes_from_one_sketch_when_the_first_takes_its_outline_from_its_faces(replaced):
    from extract import model as reading
    design, feature, sketch, _components = _sketch_beside(sketch_rows=_moved_by(z=2))
    ctx, timeline = Context(), []
    design.timeline.markerPosition = 0

    def copy(tid):
        return features.input_sketch(feature, feature.profile, sketch, tid + "_profile", tid, "profile sketch",
                                     ctx, False, False)
    first = copy("t1")
    reading._append_sketch(timeline, first, ctx)
    if not replaced:
        # The second one is made from the copy that is there.
        assert copy("t2") is None and ctx.resolve(ctx.sketch_ids, sketch) == "t1_profile"
        return
    outline = {**first, "name": "Model face profile", "lines": first["lines"][:1]}
    reading._append_outline(timeline, outline, ctx)
    second = copy("t2")
    assert second["id"] == "t2_profile" and len(second["lines"]) == len(first["lines"]) > 1
    reading._append_sketch(timeline, second, ctx)
    assert timeline == [outline, second]
    assert ctx.resolve(ctx.sketch_ids, sketch) == "t2_profile"
    # An outline under a new id leaves the copy in use.
    reading._append_outline(timeline, {**outline, "id": "t3_section"}, ctx)
    assert copy("t4") is None


def _flat_target(component, z):
    plane = NS(origin=pt(0, 0, z), normal=pt(0, 0, 1))
    return obj("BRepFace", geometry=plane, pointOnFace=pt(0, 0, z),
               body=NS(name="Stop", parentComponent=component))


@pytest.mark.parametrize("own,distance", [(True, 30), (False, 50)])
def test_a_carried_sketch_extrudes_up_to_a_face(own, distance):
    # The sketch lands at z = 20 mm in Base. The face is at z = 5 cm in its own component.
    design, feature, _sketch, (base, other) = _sketch_beside(sketch_rows=_moved_by(z=2))
    feature.extentDefinition = obj("ToEntityExtentDefinition", offset=fakes.param(0.0),
                                   entity=_flat_target(base if own else other, 5))
    extent = _timeline_of(design)["timeline"][-1]["extent"]
    assert extent == {"type": "distance", "distance_mm": pytest.approx(distance), "direction": "positive"}


def test_a_carried_sketch_extrudes_from_a_face():
    design, feature, _sketch, (base, _other) = _sketch_beside(sketch_rows=_moved_by(z=2))
    feature.startExtent = obj("FromEntityStartDefinition", entity=_flat_target(base, 5),
                              offset=fakes.param(0.0))
    assert _timeline_of(design)["timeline"][-1]["start_offset_mm"] == pytest.approx(30)


def test_a_carried_sketch_cuts_through_all_the_bodies_where_they_are():
    design, feature, _sketch, (base, _other) = _sketch_beside(
        sketch_rows=_moved_by(z=2), operation=1,
        extentDefinition=obj("ThroughAllExtentDefinition", direction=0, isFlipDirection=False))
    body = NS(name="Block", parentComponent=base, boundingBox=NS(minPoint=pt(0, 0, 0), maxPoint=pt(4, 3, 5)))
    feature.participantBodies = [body]
    ctx = Context()
    design.timeline.markerPosition = 0
    features.input_sketch(feature, feature.profile, _sketch, "t1_profile", "Step1", "profile sketch",
                          ctx, False, False)
    extrude = features.extract_extrude(feature, "t1", "Step1", False, ctx)
    # From z = 20 mm the bodies reach 30 mm ahead and 20 mm behind; Fusion's side flag picks ahead.
    assert extrude["extent"] == {"type": "distance", "distance_mm": pytest.approx(31), "direction": "positive"}


@pytest.mark.parametrize("target,why", [
    ("body", r"sketch is in another component \(Sketches\) and the target is in component Sketches"),
    ("unknown", "doesn't say which component this is in"),
])
def test_a_carried_sketch_refuses_a_target_it_cannot_place(monkeypatch, target, why):
    fusion = types.ModuleType("adsk")
    fusion.core, fusion.fusion = types.ModuleType("adsk.core"), types.ModuleType("adsk.fusion")
    for module_name, module in (("adsk", fusion), ("adsk.core", fusion.core), ("adsk.fusion", fusion.fusion)):
        monkeypatch.setitem(sys.modules, module_name, module)
    design, feature, _sketch, (_base, other) = _sketch_beside(sketch_rows=_moved_by(z=2))
    entity = (obj("BRepBody", name="Stop", parentComponent=other) if target == "body"
              else obj("ConstructionPlane", geometry=NS(origin=pt(0, 0, 5), normal=pt(0, 0, 1))))
    feature.extentDefinition = obj("ToEntityExtentDefinition", entity=entity, offset=fakes.param(0.0))
    reason = _refused_step(_timeline_of(design))
    assert re.search(why, reason), reason


def test_a_text_of_a_moved_component_is_refused():
    design, feature, sketch, _components = _sketch_beside(sketch_rows=_moved_by(z=2))
    feature.profile = obj("SketchText", parentSketch=sketch)
    assert "a sketch text in another component (Sketches)" in _refused_step(_timeline_of(design))


def _second_step(design, feature, sketch_rows):
    """One more extrude of the same sketch; the Sketches component stands at `sketch_rows` for it."""
    second = obj("ExtrudeFeature", **{**{k: v for k, v in vars(feature).items()
                                         if k not in ("objectType", "entityToken")}, "name": "Step2"})
    first = design.timeline.item(0).entity._feature
    design.timeline = fakes.Timeline([fakes.timeline_object(first, "Step1"),
                                      fakes.timeline_object(second, "Step2")])
    root = first.parentComponent.parentDesign.rootComponent
    base, other = [o.component for o in root.allOccurrences]

    class Moving(_Occurrence):
        @property
        def transform2(self):
            rows = self.rows[self.design.timeline.markerPosition]
            return NS(asArray=lambda: [float(v) for row in rows for v in row] + [0.0, 0.0, 0.0, 1.0])

    root.allOccurrences = [Moving(design, "Base:1", base, [_moved_by()] * 3, None),
                           Moving(design, "Sketches:1", other, [_moved_by(z=2), sketch_rows, sketch_rows], None)]
    return design


@pytest.mark.parametrize("later,kinds", [
    (_moved_by(z=2), ["sketch", "extrude", "extrude"]),
    (_moved_by(z=7), ["sketch", "extrude", "unsupported"]),
    (_moved_by(), ["sketch", "extrude", "unsupported"]),
])
def test_a_later_step_uses_the_carried_sketch_only_where_it_was(later, kinds):
    design, feature, _sketch, (base, _other) = _sketch_beside()
    feature.extentDefinition = obj("ToEntityExtentDefinition", offset=fakes.param(0.0),
                                   entity=_flat_target(base, 5))
    model = _timeline_of(_second_step(design, feature, later))
    if "unsupported" not in kinds:
        assert [row["kind"] for row in model["timeline"]] == kinds
        assert model["timeline"][2]["extent"]["distance_mm"] == pytest.approx(30)
    else:
        reason = _refused_step(model)
        assert reason.startswith("Step2: ") and "doesn't stand where it did for the earlier step" in reason


@pytest.mark.parametrize("later, origin, distance", [
    (_moved_by(z=7), [0, 0, 70], 20),
    (_moved_by(), [0, 0, 0], 50),
])
def test_a_trial_copies_a_sketch_again_at_its_later_place(later, origin, distance):
    from extract.model import _extract_timeline
    design, feature, sketch, (base, _other) = _sketch_beside()
    feature.extentDefinition = obj("ToEntityExtentDefinition", offset=fakes.param(0.0),
                                   entity=_flat_target(base, 5))
    _second_step(design, feature, later)
    ctx = Context()
    ctx.trying = True
    timeline = _extract_timeline(design, ctx, design.timeline.markerPosition)
    assert [row['kind'] for row in timeline] == ['sketch', 'extrude', 'sketch', 'extrude']
    first, cut1, second, cut2 = timeline
    assert (first['name'], second['name']) == ('Outline', 'Outline (2)')
    assert first['id'] != second['id']
    assert first['plane']['origin'] == [0, 0, 20]
    assert second['plane']['origin'] == origin
    assert cut1['sketch'] == first['id'] and cut2['sketch'] == second['id']
    assert cut1['extent']['distance_mm'] == pytest.approx(30)
    assert cut2['extent']['distance_mm'] == pytest.approx(distance)
    assert ctx.resolve(ctx.sketch_ids, sketch) == second['id']
    assert ctx.tried == ['Step2']


def test_a_suppressed_step_does_not_try_a_new_place_of_a_carried_sketch():
    from extract.model import _append_sketch
    design, feature, sketch, _components = _sketch_beside(sketch_rows=_moved_by(z=2))
    ctx = Context()
    ctx.trying = True
    design.timeline.markerPosition = 0
    first = features.input_sketch(feature, feature.profile, sketch, 's1', 'Step1', 'profile sketch',
                                 ctx, False, False)
    _append_sketch([], first, ctx)
    _second_step(design, feature, _moved_by())
    design.timeline.markerPosition = 1
    with pytest.raises(features.Unsupported, match="doesn't stand where it did for the earlier step"):
        features.input_sketch(feature, feature.profile, sketch, 's2', 'Step2', 'profile sketch',
                              ctx, False, True)
    assert ctx.tried == []
    assert ctx.resolve(ctx.sketch_ids, sketch) == 's1'


def _revolve_beside(extent=None, **change):
    change.setdefault("axis", None)
    design, feature, sketch, components = _sketch_beside(
        "RevolveFeature", sketch_rows=_moved_by(z=2), angleOne=fakes.param(math.pi),
        extentDefinition=extent or obj("AngleExtentDefinition", angle=fakes.param(math.pi)), **change)
    if feature.axis is None:
        feature.axis = sketch.sketchCurves.sketchLines[0]
        feature.axis.parentSketch = sketch
    return design, feature, sketch, components


def _construction_axis(component, z):
    return obj("ConstructionAxis", component=component,
               geometry=obj("InfiniteLine3D", origin=pt(0, 0, z), direction=pt(1, 0, 0)))


def test_a_revolve_of_a_carried_sketch_keeps_its_own_line_as_axis():
    design, *_ = _revolve_beside()
    sketch, revolve = _timeline_of(design)["timeline"]
    assert sketch["plane"]["origin"] == pytest.approx([0, 0, 20])
    assert revolve["axis"] == {"type": "sketch_line", "entity": "l1"}
    assert revolve["angle_deg"] == pytest.approx(180)


@pytest.mark.parametrize("kind", ["ConstructionAxis", "BRepEdge"])
@pytest.mark.parametrize("own,z", [(True, 2), (False, 0)])
def test_a_revolve_of_a_carried_sketch_moves_a_model_axis_into_its_component(own, z, kind):
    design, feature, _sketch, (base, other) = _revolve_beside()
    component = base if own else other
    feature.axis = (_construction_axis(component, z) if kind == "ConstructionAxis" else
                    obj("BRepEdge", body=NS(parentComponent=component),
                        geometry=fakes.straight((0, 0, z), (2, 0, z))))
    revolve = _timeline_of(design)["timeline"][-1]
    assert revolve["kind"] == "revolve", revolve
    assert revolve["axis"]["point"] == pytest.approx([0, 0, 20])


def test_a_revolve_of_a_carried_sketch_refuses_an_axis_line_of_another_sketch():
    design, feature, *_ = _revolve_beside()
    feature.axis = fakes.sketch_line((0, 0), (1, 0), "elsewhere")
    feature.axis.parentSketch = NS(parentComponent=NS(name="Axes"))
    assert "a line of another sketch, in component Axes" in _refused_step(_timeline_of(design))


def test_a_revolve_of_a_carried_sketch_ends_at_a_vertex_of_another_component():
    design, feature, _sketch, (_base, other) = _revolve_beside()
    feature.extentDefinition = obj(
        "ToEntityExtentDefinition", offset=fakes.param(0.0),
        entity=obj("BRepVertex", geometry=pt(1, 2, 3), body=NS(parentComponent=other)))
    assert _timeline_of(design)["timeline"][-1]["to_point_mm"] == pytest.approx([10, 20, 50])


@pytest.mark.parametrize("own,z", [(True, 5), (False, 3)])
def test_a_revolve_of_a_carried_sketch_ends_at_a_plane_where_it_is(own, z):
    # The box turns about its own first edge, at z = 20 mm in Base. Its far edge touches the plane
    # z = 50 mm after a quarter turn. In the other component that plane is z = 30 mm.
    design, feature, _sketch, (base, other) = _revolve_beside()
    feature.extentDefinition = obj(
        "ToEntityExtentDefinition", offset=fakes.param(0.0),
        entity=obj("ConstructionPlane", component=base if own else other,
                   geometry=NS(origin=pt(0, 0, z), normal=pt(0, 0, 1))))
    revolve = _timeline_of(design)["timeline"][-1]
    assert revolve["kind"] == "revolve", revolve
    assert revolve["angle_deg"] == pytest.approx(90)


def _sweep_beside(edge=None):
    design, feature, sketch, (base, other) = _sketch_beside(
        "SweepFeature", sketch_rows=_moved_by(z=2), orientation=1, twistAngle=fakes.param(0.0),
        distanceOne=fakes.param(1.0), distanceTwo=fakes.param(0.0), participantBodies=[], path=[])
    line = fakes.sketch_line((0, 0), (0, 5), "rail")
    rail = fakes.fake_sketch("rails", lines=[line], plane="XZ")
    rail.name, rail.parentComponent, line.parentSketch = "Rail", other, rail
    curve = line
    if edge:
        curve = obj("BRepEdge", body=NS(parentComponent={"own": base, "other": other}[edge]),
                    geometry=obj("Line3D", startPoint=pt(0, 0, 0), endPoint=pt(0, 0, 5)))
    feature.path = [NS(entity=curve)]
    return design


def test_a_sweep_carries_its_profile_and_path_sketches():
    model = _timeline_of(_sweep_beside())
    profile, path, sweep = model["timeline"]
    assert profile["plane"]["origin"] == pytest.approx([0, 0, 20])
    assert path["plane"]["origin"] == pytest.approx([0, 0, 20])
    assert sweep["kind"] == "sweep" and sweep["path"] == [{"sketch": path["id"], "curve": "l1"}]
    assert [w.split(";")[0] for w in model["warnings"]] == [
        "Info: Step1: its sketch Outline stands in component Sketches",
        "Info: Step1: its sketch Rail stands in component Sketches"]


@pytest.mark.parametrize("edge,z", [("own", 0), ("other", 20)])
def test_a_sweep_moves_a_path_edge_of_another_component(edge, z):
    model = _timeline_of(_sweep_beside(edge))
    _profile, path, sweep = model["timeline"]
    assert sweep["kind"] == "sweep", sweep
    assert path["plane"]["origin"] == pytest.approx([0, 0, z])
    assert any("its path edge stands in component Sketches" in w for w in model["warnings"]) == (edge == "other")


def test_a_surface_extrude_of_a_carried_sketch_is_measured_where_it_is():
    design, feature, sketch, _components = _sketch_beside(sketch_rows=_moved_by(z=2), isSolid=False)
    line = sketch.sketchCurves.sketchLines[0]
    line.parentSketch = sketch
    feature.profile = [obj("PathEntity", entity=line)]
    ctx = Context()
    design.timeline.markerPosition = 0
    features.input_sketch(feature, line, sketch, "t1_profile", "Step1", "profile sketch", ctx, False, False)
    ctx.sketch_entries["t1_profile"] = {"lines": [{"id": "l1", "start": [0, 0], "end": [40, 0]}]}
    row = features.extract_extrude(feature, "t1", "Step1", False, ctx)
    origin, normal = row["_surface"]["frame"]
    assert row["kind"] == "surface_extrude"
    assert origin == pytest.approx([0, 0, 20]) and normal == pytest.approx([0, 0, 1])


def _stroked(entity, points):
    """A piece of a profile on `entity`, with the strokes that Fusion's evaluator would give."""
    evaluator = NS(getParameterExtents=lambda: (True, 0.0, 1.0),
                   getStrokes=lambda low, high, tolerance: (True, [pt(x, y) for x, y in points]))
    return NS(sketchEntity=entity, geometry=NS(evaluator=evaluator))


def _round(cx, cy, radius, start=0.0, sweep=2 * math.pi):
    return [(cx + radius * math.cos(start + sweep * i / 90), cy + radius * math.sin(start + sweep * i / 90))
            for i in range(91)]


def _sketch_circle(x, y, radius, token):
    return obj("SketchCircle", token=token, centerSketchPoint=fakes.sketch_point(x, y, token + "c"),
               radius=radius, isConstruction=False)


def _crossed_circle(holes):
    """A circle of radius 2 that a line crosses, with a round hole on each side named in `holes`.
    Returns the design of a new-body extrude of both halves."""
    circle = _sketch_circle(0, 0, 2, "crossed")
    line = fakes.sketch_line((0, -2.5), (0, 2.5), "crossing")
    rounds = {side: _sketch_circle(side, 0, 0.3, f"hole{side}") for side in holes}
    sketch = fakes.fake_sketch("halves", lines=[line], circles=[circle, *rounds.values()])
    profiles = []
    for side in (-1, 1):
        ends = [(0, -2 * side), (0, 2 * side)]
        outer = [_stroked(circle, _round(0, 0, 2, -side * math.pi / 2, math.pi)), _stroked(line, ends[::-1])]
        loops = [NS(isOuter=True, profileCurves=outer)]
        if side in rounds:
            loops.append(NS(isOuter=False, profileCurves=[_stroked(rounds[side], _round(side, 0, 0.3))]))
        profiles.append(obj("Profile", parentSketch=sketch, profileLoops=loops))
    sketch.profiles = profiles
    extrude = obj("ExtrudeFeature", profile=profiles, operation=3, hasTwoExtents=False,
                  extentDefinition=obj("DistanceExtentDefinition", distance=fakes.param(1.0)),
                  taperAngle=fakes.param(0.0), bodies=[])
    return fakes.fake_design([fakes.timeline_object(sketch, "Sketch1"), fakes.timeline_object(extrude, "Halves")])


@pytest.mark.parametrize("holes", [(-1, 1), (-1,)])
def test_regions_with_the_same_outer_curves_are_picked_by_a_point_in_their_material(holes):
    model = extract_design(fakes.fake_app(), _crossed_circle(holes))
    validate(model)
    step = model["timeline"][-1]
    assert step["kind"] == "extrude", step
    for side, profile in zip((-1, 1), step["profiles"]):
        x, y = (value / 10 for value in profile["pick_point"])
        assert x * side > 0.01 and math.hypot(x, y) < 1.99
        if side in holes:
            assert math.hypot(x - side, y) > 0.31
            assert "point" not in profile
        else:
            assert profile["pick_point"] == profile.get("point", profile["pick_point"])


def test_a_region_alone_with_its_outer_curves_states_no_pick_point():
    design = _crossed_circle((-1, 1))
    sketch = design.timeline.item(0).entity
    sketch.profiles = sketch.profiles[:1]
    design.timeline.item(1).entity.profile = sketch.profiles
    step = extract_design(fakes.fake_app(), design)["timeline"][-1]
    assert all("pick_point" not in profile for profile in step["profiles"])


@pytest.mark.parametrize("stroked", [True, False])
def test_a_spline_in_several_pieces_is_picked_by_a_point_or_listed_once(stroked):
    # Another curve cuts the spline, and SolidCraft can count its pieces in another way than Fusion.
    spline = obj("SketchFittedSpline", token="arch", isConstruction=False, geometry=fakes.nurbs(
        isPeriodic=False, degree=2, knots=[0, 0, 0, 1, 1, 1], controlPoints=[pt(0, 0), pt(1, 2), pt(2, 0)],
        isRational=False))
    base = fakes.sketch_line((2, 0), (0, 0), "base")
    sketch = fakes.fake_sketch("arch", lines=[base], circles=[_sketch_circle(1, .5, .2, "window")])
    sketch.sketchCurves.sketchFittedSplines = [spline]
    pieces = [(spline, [(0, 0), (.5, .75), (1, 1)]), (spline, [(1, 1), (1.5, .75), (2, 0)]),
              (base, [(2, 0), (1, 0)]), (base, [(1, 0), (0, 0)])]
    outer = [_stroked(*piece) if stroked else NS(sketchEntity=piece[0]) for piece in pieces]
    window = sketch.sketchCurves.sketchCircles[0]
    inner = [_stroked(window, _round(1, .5, .2)) if stroked else NS(sketchEntity=window)]
    profile = obj("Profile", parentSketch=sketch, profileLoops=[NS(isOuter=True, profileCurves=outer),
                                                               NS(isOuter=False, profileCurves=inner)])
    sketch.profiles = [profile]
    extrude = obj("ExtrudeFeature", profile=[profile], operation=3, hasTwoExtents=False,
                  extentDefinition=obj("DistanceExtentDefinition", distance=fakes.param(1.0)),
                  taperAngle=fakes.param(0.0), bodies=[])
    design = fakes.fake_design([fakes.timeline_object(sketch, "Sketch1"), fakes.timeline_object(extrude, "Arch")])
    step = extract_design(fakes.fake_app(), design)["timeline"][-1]
    assert step["kind"] == "extrude", step
    region = step["profiles"][0]
    assert ("pick_point" in region) == stroked
    if stroked:
        x, y = (value / 10 for value in region["pick_point"])
        assert math.hypot(x - 1, y - .5) > .21 and 0 < y < 1
    else:
        assert region["loops"][0]["curves"] == ["s1", "l1", "l1"]


@pytest.mark.parametrize("extra,picked", [(((0.5, 0), (1.5, 0)), True), (((2, 0), (3, 0)), False),
                                          (((0, 0.5), (2, 0.5)), False)])
def test_a_region_beside_a_line_that_runs_along_its_side_is_picked_by_a_point(extra, picked):
    # A second line over part of one side: the side may be named after either of the two.
    corners = [(0, 0), (2, 0), (2, 1), (0, 1)]
    sides = list(zip(corners, corners[1:] + corners[:1])) + [extra]
    lines = [fakes.sketch_line(a, b, f"doubled{i}") for i, (a, b) in enumerate(sides)]
    for line, (a, b) in zip(lines, sides):
        line.geometry = obj("Line3D", startPoint=pt(*a), endPoint=pt(*b))
    sketch = fakes.fake_sketch("doubled", lines=lines)
    outer = [_stroked(line, side) for line, side in zip(lines[:4], sides)]
    profile = obj("Profile", parentSketch=sketch, profileLoops=[NS(isOuter=True, profileCurves=outer)])
    sketch.profiles = [profile]
    extrude = obj("ExtrudeFeature", profile=[profile], operation=3, hasTwoExtents=False,
                  extentDefinition=obj("DistanceExtentDefinition", distance=fakes.param(1.0)),
                  taperAngle=fakes.param(0.0), bodies=[])
    design = fakes.fake_design([fakes.timeline_object(sketch, "Sketch1"), fakes.timeline_object(extrude, "Block")])
    step = extract_design(fakes.fake_app(), design)["timeline"][-1]
    assert step["kind"] == "extrude", step
    assert ("pick_point" in step["profiles"][0]) == picked


def _region(*loops):
    """A profile whose loops are closed chains of straight pieces through the given corners."""
    return NS(profileLoops=[
        NS(isOuter=n == 0, profileCurves=[_stroked(None, [a, b]) for a, b in zip(corners, corners[1:] + corners[:1])])
        for n, corners in enumerate(loops)])


def test_the_interior_point_of_a_c_shape_lies_in_its_material():
    shape = _region([(0, 0), (4, 0), (4, 1), (1, 1), (1, 3), (4, 3), (4, 4), (0, 4)])
    x, y = features._interior_point(shape)
    assert 0.001 < x < 3.999 and 0.001 < y < 3.999
    assert x < 0.999 or y < 0.999 or y > 3.001


@pytest.mark.parametrize("shape", [
    # A wall so thin (0.0015 mm) that no point in it is 0.001 mm away from its sides.
    _region([(0, 0), (1, 0), (1, 1), (0, 1)],
            [(0.00015, 0.00015), (0.99985, 0.00015), (0.99985, 0.99985), (0.00015, 0.99985)]),
    # An outline that doesn't close.
    NS(profileLoops=[NS(isOuter=True, profileCurves=[_stroked(None, [(0, 0), (1, 0)]),
                                                     _stroked(None, [(1, 0), (1, 1)])])]),
])
def test_no_interior_point_is_given_where_it_would_be_doubtful(shape):
    assert features._interior_point(shape) is None


def test_a_point_in_a_thin_wall_is_in_its_material():
    """SolidCraft 0.72.0 and 0.73.0 pick such a wall by a point 0.0012 mm away from its sides."""
    x, y = features._interior_point(_region([(0, 0), (1, 0), (1, 1), (0, 1)],
                                            [(0.0005, 0.0005), (0.9995, 0.0005), (0.9995, 0.9995), (0.0005, 0.9995)]))
    outer = min(x, 1 - x, y, 1 - y)
    assert outer > 0.0002
    assert outer < 0.0005 - 0.0001  # outside the inner square


def _stored_bodies(monkeypatch, tmp_path, count, scratch_opens=True, is_solid=True, shape=None, written=None):
    """A part with `count` solids in one component, and a Fusion that counts the components added to
    the open design, the documents opened, and the files written. `written` gives the text of a file with
    a list of bodies."""
    import sys
    from extract.features import extract_base
    from extract.common import Context
    seen = dict(components=0, documents=0, closed=[], files=[])

    class Bodies(list):
        def add(self, body, base=None):
            self.append(body)
            return body

    def body(name, holder, source=None):
        made = NS(name=name, isSolid=is_solid, source=source, temporary=False)
        made.isLightBulbOn = getattr(source, 'isLightBulbOn', True)
        made.deleteMe = lambda: holder.remove(made)
        made.copyToComponent = lambda target: target.bRepBodies.add(body(name, target.bRepBodies, made))
        return made

    class Manager:
        def createSTEPExportOptions(self, path, component):
            return path, component

        def execute(self, options):
            path, component = options
            with open(path, 'w') as stream:
                if shape:
                    stream.write(shape)
                    return True
                if written:
                    shown = [each for each in component.bRepBodies if each.isLightBulbOn]
                    seen['files'].append(len(shown))
                    stream.write(written(shown))
                    return True
                for each in component.bRepBodies:
                    stream.write("#1=MANIFOLD_SOLID_BREP('%s',#2);\n" % each.name)
            return True

    def new_component(matrix):
        seen['components'] += 1
        base = NS(startEdit=lambda: None, finishEdit=lambda: None)
        part = NS(bRepBodies=Bodies(), features=NS(baseFeatures=NS(add=lambda: base)))
        return NS(component=part, bRepBodies=part.bRepBodies, deleteMe=lambda: None)

    users = NS(name='users')
    app = NS(activeDocument=users)
    root = NS(bRepBodies=Bodies())
    scratch_design = NS(rootComponent=root, exportManager=Manager())

    def add_document(kind):
        if not scratch_opens:
            raise RuntimeError('too many editable documents')
        seen['documents'] += 1
        document = NS(products=NS(itemByProductType=lambda _: scratch_design))
        document.close = lambda save: seen['closed'].append((save, len(root.bRepBodies))) or True
        app.activeDocument = document
        return document

    users.activate = lambda: setattr(app, 'activeDocument', users)
    app.documents = NS(add=add_document)

    def copied(source):
        made = body('Body1', root.bRepBodies, source)
        made.temporary = True
        made.copyToComponent = source.copyToComponent
        return made

    core = NS(Matrix3D=NS(create=lambda: None), DocumentTypes=NS(FusionDesignDocumentType=0))
    fusion = NS(TemporaryBRepManager=NS(get=lambda: NS(copy=copied)), Design=NS(cast=lambda d: d),
                DesignTypes=NS(DirectDesignType=0))
    monkeypatch.setitem(sys.modules, 'adsk', NS(core=core, fusion=fusion))
    monkeypatch.setitem(sys.modules, 'adsk.core', core)
    monkeypatch.setitem(sys.modules, 'adsk.fusion', fusion)
    bodies = []
    bodies.extend(body(f'Solid{n}', bodies) for n in range(count))
    component = NS(bRepBodies=bodies, parentDesign=NS(exportManager=Manager(),
                   rootComponent=NS(occurrences=NS(addNewComponent=new_component))))
    ctx = Context()
    ctx.step_directory = str(tmp_path)

    def run(context=None):
        return extract_base(NS(bodies=list(bodies), parentComponent=component), 't1', 'Stored', False, context or ctx)
    run.bodies = bodies
    return app, run, seen


@pytest.mark.parametrize('count', [2, 7])
def test_stored_bodies_add_no_component_to_the_open_design(tmp_path, monkeypatch, count):
    from extract import scratch
    app, run, seen = _stored_bodies(monkeypatch, tmp_path, count)
    users = app.activeDocument
    with scratch.Session(app) as session:
        result = run()
        assert app.activeDocument is users
    assert [e['name'] for e in result['step_bodies']] == [f'Solid{n}' for n in range(count)]
    assert all("'%s'" % e['name'] in e['step_text'] for e in result['step_bodies'])
    assert (seen['components'], seen['documents']) == (0, 1)
    # Closed once, without saving, and empty.
    assert seen['closed'] == [(False, 0)] and session.notes == []
    assert scratch.current() is None


def test_stored_bodies_without_a_scratch_document_are_copied_as_before(tmp_path, monkeypatch):
    from extract import scratch
    app, run, seen = _stored_bodies(monkeypatch, tmp_path, 3, scratch_opens=False)
    with scratch.Session(app) as session:
        result = run()
    assert [e['name'] for e in result['step_bodies']] == ['Solid0', 'Solid1', 'Solid2']
    assert seen['components'] == 6
    assert len(session.notes) == 1 and 'too many editable documents' in session.notes[0]


def test_the_scratch_document_is_closed_after_an_error(tmp_path, monkeypatch):
    from extract import scratch
    app, run, seen = _stored_bodies(monkeypatch, tmp_path, 2)
    with pytest.raises(KeyboardInterrupt):
        with scratch.Session(app):
            run()
            raise KeyboardInterrupt
    assert seen['closed'] == [(False, 0)] and scratch.current() is None


def test_a_failed_activation_leaves_the_users_design_active(tmp_path, monkeypatch):
    # The first activation fails, and closing the scratch document makes a third one active.
    from extract import scratch
    app, run, seen = _stored_bodies(monkeypatch, tmp_path, 2)
    users, other, tries = app.activeDocument, NS(name='other'), []
    real = app.documents.add

    def add(kind):
        document = real(kind)
        close = document.close
        document.close = lambda save: close(save) and (setattr(app, 'activeDocument', other) or True)
        return document

    def activate():
        tries.append(1)
        if len(tries) > 1:
            app.activeDocument = users

    app.documents.add, users.activate = add, activate
    with scratch.Session(app) as session:
        result = run()
    assert app.activeDocument is users and len(result['step_bodies']) == 2
    assert seen['closed'] == [(False, 0)] and "couldn't be made active" in session.notes[0]


def test_the_export_stops_when_the_users_design_cannot_be_made_active(tmp_path, monkeypatch):
    from extract import scratch
    app, run, seen = _stored_bodies(monkeypatch, tmp_path, 2)
    app.activeDocument.activate = lambda: None
    with pytest.raises(scratch.Lost, match='active document again'):
        with scratch.Session(app):
            run()


def test_no_scratch_document_opens_once_sealed(tmp_path, monkeypatch):
    from extract import scratch
    app, run, seen = _stored_bodies(monkeypatch, tmp_path, 2)
    with scratch.Session(app) as session:
        session.seal()
        run()
    assert (seen['documents'], seen['components'], session.notes) == (0, 4, [])


@pytest.mark.parametrize('solid', [True, False])
def test_a_solid_that_comes_back_without_one_is_refused(tmp_path, monkeypatch, solid):
    from extract.features import Unsupported
    app, run, seen = _stored_bodies(monkeypatch, tmp_path, 2, is_solid=solid, shape='SHELL')
    if solid:
        with pytest.raises(Unsupported, match='Solid0'):
            run()
    else:
        assert [e['step_text'] for e in run()['step_bodies']] == ['SHELL', 'SHELL']


def test_one_body_that_cannot_be_copied_does_not_take_the_others_color(tmp_path, monkeypatch):
    from extract import scratch, features
    app, run, seen = _stored_bodies(monkeypatch, tmp_path, 3)
    asked = []
    monkeypatch.setattr(features, 'component_key', lambda component: 'part')
    monkeypatch.setattr(features, '_colored_step_text', lambda *a: asked.append(a) and None)
    monkeypatch.setattr(features, '_with_color', lambda text, colored: text + 'colored')

    def refuse(target):
        raise RuntimeError('no')

    bodies = run.bodies
    bodies[0].copyToComponent = bodies[1].copyToComponent = refuse
    for body in bodies:
        body.parentComponent = NS(name='Plate')
    with scratch.Session(app) as session:
        result = run()
    assert [e['step_text'].endswith('colored') for e in result['step_bodies']] == [False, False, True]
    assert len(asked) == 1 and len(session.notes) == 1 and 'Solid0' in session.notes[0]


def _surface_file(bodies, unit='.MILLI.'):
    """A made-up STEP file of surfaces that each have one corner and one color, last body first. A
    temporary copy comes out gray."""
    records, shapes, styles = [], [], []
    for index, body in enumerate(reversed(bodies)):
        source, first = body.source or body, 100 + 10 * index
        red = 0.5 if body.temporary else source.red
        records += [f"#{first}=SHELL_BASED_SURFACE_MODEL('{body.name}',(#{first + 1}));",
                    f"#{first + 1}=OPEN_SHELL('',(#{first + 2}));",
                    f"#{first + 2}=ADVANCED_FACE('',(#{first + 3}),$,.T.);",
                    f"#{first + 3}=VERTEX_POINT('',#{first + 4});",
                    f"#{first + 4}=CARTESIAN_POINT('',({10.0 * source.x},0.,0.));",
                    f"#{first + 5}=STYLED_ITEM('',(#{first + 6}),#{first});",
                    f"#{first + 6}=COLOUR_RGB('',{red},0.,0.);"]
        shapes.append(f"#{first}")
        styles.append(f"#{first + 5}")
    return "\n".join([
        "ISO-10303-21;", "HEADER;", "ENDSEC;", "DATA;",
        f"#1=MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',({','.join(styles)}),#3);",
        f"#2=MANIFOLD_SURFACE_SHAPE_REPRESENTATION('',({','.join(shapes)}),#3);",
        f"#3=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT({unit},.METRE.));",
        *records, "ENDSEC;", "END-ISO-10303-21;", ""])


def _loose_surfaces(monkeypatch, tmp_path, count, written=_surface_file):
    """A part of `count` surfaces of 100 mm2, one cm apart."""
    app, run, seen = _stored_bodies(monkeypatch, tmp_path, count, is_solid=False, written=written)
    for x, body in enumerate(run.bodies):
        body.faces = [NS()]
        body.area = 1.0
        body.red = round(x / 10000, 4)
        _put_at(body, x)
    run.directory = str(tmp_path)
    return app, run, seen


def _put_at(body, x):
    body.x = x
    body.vertices = [NS(geometry=fakes.pt(x, 0.0, 0.0))]
    body.boundingBox = NS(minPoint=fakes.pt(x, 0.0, 0.0), maxPoint=fakes.pt(x + 1.0, 1.0, 0.0))


def _stored_surfaces(app, run):
    """The stored bodies, and the notes about them."""
    from extract import scratch
    ctx = Context()
    ctx.step_directory = run.directory
    with scratch.Session(app):
        return run(ctx)['step_bodies'], ctx.warnings


def _has_only_itself(entry, body):
    """Whether a stored body's file has this surface with its corner and its color, and no other."""
    text = entry['step_text']
    return (entry['name'] == body.name and text.count('SHELL_BASED_SURFACE_MODEL(') == 1
            and f"SHELL_BASED_SURFACE_MODEL('{body.name}'," in text
            and re.findall(r"CARTESIAN_POINT\('',\(([^,]*),", text) == [str(10.0 * body.x)]
            and re.findall(r"COLOUR_RGB\('',([^,]*),", text) == [str(body.red)])


@pytest.mark.parametrize('count, files', [(30, [30]), (1200, [500, 500, 200])])
def test_many_loose_surfaces_are_written_together(tmp_path, monkeypatch, count, files):
    app, run, seen = _loose_surfaces(monkeypatch, tmp_path, count)
    # A STEP file leaves a hidden body out, so its copy has to be shown.
    run.bodies[4].isLightBulbOn = False
    stored, notes = _stored_surfaces(app, run)
    assert notes == [] and len(stored) == count
    assert all(_has_only_itself(entry, body) for entry, body in zip(stored, run.bodies))
    assert stored[3]['area_mm2'] == pytest.approx(100.0)
    assert stored[3]['bounds_mm'] == [[30.0, 0.0, 0.0], [40.0, 10.0, 0.0]]
    # Each group once for the shapes and once for the colors.
    assert seen['files'] == [size for size in files for _ in range(2)]
    assert seen['components'] == 0 and run.bodies[4].isLightBulbOn is False


@pytest.mark.parametrize('count', [10, 20])
def test_a_few_loose_surfaces_are_written_one_by_one(tmp_path, monkeypatch, count):
    app, run, seen = _loose_surfaces(monkeypatch, tmp_path, count)
    stored, notes = _stored_surfaces(app, run)
    assert notes == [] and set(seen['files']) == {1}
    assert all(_has_only_itself(entry, body) for entry, body in zip(stored, run.bodies))
    assert not any('area_mm2' in entry for entry in stored)


@pytest.mark.parametrize('change, reason', [
    (lambda bodies: _surface_file(bodies[:7] + bodies[8:]), 'it lacks 1 of 30 surfaces, such as Solid7'),
    (lambda bodies: _surface_file(bodies).replace("'surface-7'", "''"), "it doesn't say which surface is which"),
    (lambda bodies: _surface_file(bodies).replace("'surface-7'", "'surface-8'"),
     'it has more than one surface for Solid8'),
    # The same area and box size in two places, with the names exchanged.
    (lambda bodies: _surface_file(bodies).replace("'surface-7'", "'x'").replace("'surface-8'", "'surface-7'")
     .replace("'x'", "'surface-8'"), "the surface that it calls Solid7 has none of that body's corners"),
    (lambda bodies: _surface_file(bodies, unit='$'), "it isn't in millimeters"),
])
def test_surfaces_that_are_not_clear_in_a_shared_file_are_written_one_by_one(tmp_path, monkeypatch, change, reason):
    def written(bodies):
        return change(bodies) if len(bodies) > 1 else _surface_file(bodies)

    app, run, seen = _loose_surfaces(monkeypatch, tmp_path, 30, written)
    stored, notes = _stored_surfaces(app, run)
    assert notes == ["Info: Stored: 30 surface bodies are written one by one, because their shared file can't "
                     "be used: " + reason]
    assert all(_has_only_itself(entry, body) for entry, body in zip(stored, run.bodies))
    # The shared file is tried once.
    assert [size for size in seen['files'] if size > 1] == [30]


def test_surfaces_that_are_the_same_or_have_one_name_are_told_apart(tmp_path, monkeypatch):
    app, run, seen = _loose_surfaces(monkeypatch, tmp_path, 30)
    # Two exactly the same, in one place and with one name, and one more of that name elsewhere.
    _put_at(run.bodies[12], 11)
    for body in run.bodies[11:14]:
        body.name = "Hull's skin"
    run.bodies[12].red = run.bodies[11].red
    stored, notes = _stored_surfaces(app, run)
    assert notes == [] and [entry['name'] for entry in stored[11:14]] == ["Hull's skin"] * 3
    assert all("SHELL_BASED_SURFACE_MODEL('Hull''s skin'," in entry['step_text'] for entry in stored[11:14])
    assert '(110.0,0.,0.)' in stored[11]['step_text'] and '(110.0,0.,0.)' in stored[12]['step_text']
    assert '(130.0,0.,0.)' in stored[13]['step_text']


def test_surfaces_keep_their_shared_shapes_when_their_colors_come_one_by_one(tmp_path, monkeypatch):
    def written(bodies):
        whole = bodies if len(bodies) == 1 or bodies[0].temporary else bodies[1:]
        return _surface_file(whole)

    app, run, seen = _loose_surfaces(monkeypatch, tmp_path, 30, written)
    stored, notes = _stored_surfaces(app, run)
    assert notes == [] and all(_has_only_itself(entry, body) for entry, body in zip(stored, run.bodies))
    assert all('area_mm2' in entry for entry in stored)


def test_a_shared_file_whose_surfaces_hang_together_is_not_taken_apart():
    from extract import step_groups
    bodies = [NS(name=f'surface-{x}', source=None, temporary=False, x=x, red=0.1) for x in range(2)]
    text = _surface_file(bodies)
    wanted = {body.name: (f'Skin{body.x}', [[10.0 * body.x, 0.0, 0.0]]) for body in bodies}
    files = step_groups.split(text, wanted)
    assert "('Skin0'," in files['surface-0'] and "('Skin1'," in files['surface-1']
    ends = "ENDSEC;\nEND-ISO"
    for changed, reason in [
            (text.replace(ends, "#9=GROUP('',(#100,#110));\n" + ends), 'a GROUP in it ties'),
            (text.replace(ends, "#9=MANIFOLD_SOLID_BREP('',#101);\n" + ends), 'it holds a solid'),
            (text.split(ends)[0], "it isn't complete"),
            (text.replace('DATA;', ''), 'it has no data')]:
        with pytest.raises(step_groups.Unclear, match=reason):
            step_groups.split(changed, wanted)


def test_the_notes_of_the_scratch_document_are_in_the_error(tmp_path, monkeypatch):
    from extract import runner
    app, run, seen = _stored_bodies(monkeypatch, tmp_path, 2, scratch_opens=False)
    design, _ = box_design()

    def extractor(app_, design_):
        raise ValueError('boom')

    monkeypatch.setattr(runner, '_modified', lambda _: False)
    with pytest.raises(runner.ExportStopped) as stopped:
        runner.extract_preserving_design(app, design, extractor)
    assert 'boom' in str(stopped.value) and 'too many editable documents' in str(stopped.value)


def _linked_run(monkeypatch, tmp_path, inner_extractor, design_has_bodies=True):
    """An export whose own extractor runs a second one, as for a linked design."""
    from extract import runner
    app, run, seen = _stored_bodies(monkeypatch, tmp_path, 2)
    users = app.activeDocument
    linked = NS(name='linked')
    linked.activate = lambda: setattr(app, 'activeDocument', linked)
    design, _ = box_design()
    inner_design, _ = box_design()
    monkeypatch.setattr(runner, '_modified', lambda _: False)
    monkeypatch.setattr(runner, 'has_linked', lambda _: True)
    monkeypatch.setattr(runner, '_has_bodies', lambda _: design_has_bodies)
    seen.update(inner=None, during=[])

    def extractor(app_, design_):
        app.activeDocument = linked
        try:
            runner.extract_preserving_design(app, inner_design, lambda a, d: inner_extractor(run, app, linked))
        except Exception as exc:
            seen['inner'] = str(exc)
        seen['during'].append(len(seen['closed']))
        app.activeDocument = users
        return dict(warnings=[], after=run())

    return app, users, seen, lambda: runner.extract_preserving_design(app, design, extractor)


def test_a_linked_design_uses_the_scratch_document_of_the_export(tmp_path, monkeypatch):
    def inner(run, app, linked):
        run()
        assert app.activeDocument is linked
        return dict(warnings=[])

    app, users, seen, export = _linked_run(monkeypatch, tmp_path, inner, design_has_bodies=False)
    model = export()
    assert seen['inner'] is None and len(model['after']['step_bodies']) == 2
    # One document for both, open until the export ends.
    assert (seen['documents'], seen['components'], seen['during'], len(seen['closed'])) == (1, 0, [0], 1)
    assert model['warnings'] == [] and app.activeDocument is users


def test_an_occurrence_that_cannot_be_read_counts_as_a_linked_part(tmp_path, monkeypatch):
    from extract import runner
    app, users, seen, export = _linked_run(monkeypatch, tmp_path, lambda *_: dict(warnings=[]), design_has_bodies=False)

    def unreadable(_):
        raise RuntimeError('no')

    monkeypatch.setattr(runner, 'has_linked', unreadable)
    export()
    assert len(seen['closed']) == 1 and app.activeDocument is users


def test_a_failure_in_a_linked_design_leaves_the_scratch_document_usable(tmp_path, monkeypatch):
    def inner(run, app, linked):
        raise ValueError('unreadable')

    app, users, seen, export = _linked_run(monkeypatch, tmp_path, inner)
    export()
    assert 'unreadable' in seen['inner'] and (seen['documents'], seen['components']) == (1, 0)


def test_a_linked_design_that_cannot_be_made_active_again_keeps_its_shape(tmp_path, monkeypatch):
    def inner(run, app, linked):
        linked.activate = lambda: None
        made = run.bodies[0].copyToComponent

        def copy(target):
            app.activeDocument = NS(name='third')
            made(target)

        run.bodies[0].copyToComponent = copy
        run()
        return dict(warnings=[])

    app, users, seen, export = _linked_run(monkeypatch, tmp_path, inner)
    export()
    assert "couldn't make it the active document" in seen['inner'] and app.activeDocument is users


def test_a_lost_design_of_the_user_stops_the_whole_export(tmp_path, monkeypatch):
    from extract import runner

    def inner(run, app, linked):
        users = app.users
        made = run.bodies[0].copyToComponent
        users.activate = lambda: None

        def copy(target):
            made(target)
            app.activeDocument = NS(name='third')

        run.bodies[0].copyToComponent = copy
        app.activeDocument = users
        run()

    app, users, seen, export = _linked_run(monkeypatch, tmp_path, inner)
    app.users = users
    with pytest.raises(runner.ExportStopped, match='active document again'):
        export()
    assert seen['inner'] is None and seen['during'] == []


def test_a_direct_design_leaves_out_only_the_body_without_a_shape(tmp_path, monkeypatch):
    from extract import features
    from extract.common import Context
    app, run, seen = _stored_bodies(monkeypatch, tmp_path, 3, is_solid=True)
    real = features._shape_text
    monkeypatch.setattr(features, '_shape_text', lambda session, manager, design, body, path:
                        'SHELL' if body.name == 'Solid1' else real(session, manager, design, body, path))
    ctx = Context()
    ctx.step_directory, ctx.left_out = str(tmp_path), []
    result = run(ctx)
    assert [e['name'] for e in result['step_bodies']] == ['Solid0', 'Solid2']
    assert [name for name, _ in ctx.left_out] == ['Solid1']


@pytest.mark.parametrize('fails', [{'Body2'}, {'Body1', 'Body2'}])
def test_a_direct_design_names_the_left_out_bodies_and_stops_without_any(monkeypatch, fails):
    from extract import features
    from extract import model as model_module
    design, _ = box_design()
    design.designType = 0
    component = NS(name='Plate', bRepBodies=[NS(name='Body1'), NS(name='Body2')])
    design.allComponents = [component]

    def stored(feature, tid, name, suppressed, ctx):
        ctx.left_out.extend((b.name, 'no solid') for b in feature.bodies if b.name in fails)
        return dict(id=tid, name=name, kind='base_step', suppressed=False,
                    step_bodies=[dict(name=b.name, step_text='x') for b in feature.bodies if b.name not in fails])

    monkeypatch.setattr(features, 'extract_base', stored)
    monkeypatch.setattr(model_module, 'extract_bodies', lambda *_: [])
    monkeypatch.setattr(model_module, 'extract_surface_bodies', lambda *_: [])
    monkeypatch.setattr(features, 'extract_meshes', lambda *_: [])
    if len(fails) == 2:
        with pytest.raises(features.Unsupported, match='Plate/Body1, Plate/Body2'):
            model_module._extract_part(fakes.fake_app(), design)
        return
    part = model_module._extract_part(fakes.fake_app(), design)
    assert [e['name'] for row in part['timeline'] for e in row['step_bodies']] == ['Body1']
    assert any('Plate: Body2 is left out' in note for note in part['warnings'])


def test_mirror_offset_history_keeps_consecutive_and_split_steps():
    face = _hole_wall(1)
    seed = (None, _made_hole([face]), {"id": "h", "name": "Hole", "kind": "hole"})
    def offset(key):
        return (None, obj("OffsetFacesFeature", faces=[face]), {
            "id": key, "name": key, "kind": "offset_faces", "distance_mm": 1,
            "faces": [[10, 0, 0]], "suppressed": False})
    first, last = offset("a"), offset("b")
    last[2]["_more_steps"] = [{**last[2], "id": "b2", "name": "b2", "body": "Other"}]
    for picked in ([face],):
        behind, rest = features.before_offsets([seed, first, last], picked, {"a": [seed], "b": [first]})
        assert not rest
        assert [row["id"] for row, _ in behind] == ["a", "b"]
        assert all(makers == [seed] for _, makers in behind)
        entry = {"id": "m", "name": "Mirror", "plane": {"origin": [20, 0, 0], "normal": [1, 0, 0]}}
        features.mirror_offsets(entry, [row for row, _ in behind])
        assert len(entry["_more_steps"]) == 3
        assert entry["_more_steps"][-1]["body"] == "Other"
    # Missing provenance stays refused by the normal face-maker reader.
    behind, rest = features.before_offsets([last], [face], {})
    assert not behind and rest == [face]


@pytest.mark.parametrize("attrs", [
    {"faces": [NS()] * 5},
    {"physicalProperties": NS(volume=11.9, area=38.0, centerOfMass=pt(2, 1.5, 0.5))},
])
def test_different_pasted_body_stores_its_own_shape(monkeypatch, attrs):
    design = copied_body_design(copy_attrs=attrs)
    copied = design.allComponents[0].bRepBodies[1]
    seen = []

    def stored(feature, tid, name, suppressed, ctx):
        seen.append((feature.bodies, design.timeline.markerPosition))
        return dict(id=tid, name=name, suppressed=suppressed, kind="base_step",
                    step_bodies=[dict(name="Body2", step_text="MANIFOLD_SOLID_BREP(")])

    monkeypatch.setattr(features, "extract_base", stored)
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][-1]["kind"] == "base_step"
    assert seen == [([copied], 3)]
    assert any("no longer follows its source" in w for w in model["warnings"])


def test_paste_reads_source_before_its_later_change():
    design = copied_body_design([obj("RemoveFeature", bodies=[])])
    source = design.allComponents[0].bRepBodies[0]
    original = source.physicalProperties

    class Changing:
        def __getattr__(self, key):
            return getattr(source, key)

        @property
        def physicalProperties(self):
            if design.timeline.markerPosition > 3:
                return NS(volume=8.0, area=30.0, centerOfMass=pt(2, 1.5, 0.5))
            return original

    design.timeline.item(2).entity.sourceBody = [Changing()]
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][2]["kind"] == "rectangular_pattern"
    assert not any("faces and volume" in w for w in model["warnings"])


@pytest.mark.parametrize("tool, reason", [
    (None, "split face Divide: the step is suppressed, so its splitting tool cannot be read"),
    (NS(), "split face Divide: the step is suppressed, so its splitting tool cannot be identified"),
    ([obj("BRepBody"), obj("BRepBody")],
     "split face Divide with 2 tools: the step is suppressed, so its selected faces cannot be checked"),
])
def test_suppressed_face_split_reports_suppression_when_its_tool_is_missing(tool, reason):
    from extract.face_split import extract_split_face
    with pytest.raises(features.Unsupported) as caught:
        extract_split_face(NS(splittingTool=tool), "t1", "Divide", True, NS())
    assert str(caught.value) == reason


def test_picture_material_average_is_written_to_the_body_model(tmp_path):
    from test_picture_color import jpeg, texture, write
    look = texture(write(tmp_path, jpeg(values=((256,),))))
    body = _steel_body(appearance=look, material=NS(appearance=look))
    component = fakes.obj("Component", name="Panel", bRepBodies=[body])
    context = Context()
    row = extract_bodies(fakes.obj("Design", allComponents=[component]), context)[0]
    assert row["color"] == [160, 160, 160]
    assert context.warnings == ["Info: Panel: the picture isn't exported; the body has its average color"]
