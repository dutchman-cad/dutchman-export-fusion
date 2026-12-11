import json
import math
import os

import pytest

from extract import extract_design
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
    design.timeline.item(1).isSuspended = True
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["suppressed"] is True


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
    group = NS(isGroup=True, name="Group1", isSuspended=False)
    design, _ = box_design()
    items = [design.timeline.item(i) for i in range(design.timeline.count)]
    design.timeline = fakes.Timeline([group] + items)
    model = extract_design(fakes.fake_app(), design)
    assert len(model["timeline"]) == len(items)
    assert model["timeline"][0]["id"] == "t1"


@pytest.mark.parametrize("definition", ["Offset", "Angle", "ThreePoints", "Midplane", "Tangent", "ThroughTwoEdges", "AlongPath"])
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


@pytest.mark.parametrize("kind, reason", [("BaseFeature", "body collection is unavailable"),
    ("Occurrence", "assembly occurrence"), ("MirrorFeature", "evaluated planar geometry"),
    ("MoveFeature", "identity mapping")])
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
    design.timeline.markerPosition = 1
    def cancel(*args):
        assert design.timeline.markerPosition == 1
        raise KeyboardInterrupt()
    monkeypatch.setitem(__import__('extract.model', fromlist=['_FEATURES'])._FEATURES,
                        'ExtrudeFeature', cancel)
    with pytest.raises(KeyboardInterrupt):
        extract_design(fakes.fake_app(), design)
    assert design.timeline.markerPosition == 1


def test_input_edges_read_before_feature_and_exception_reason():
    class BadFillet:
        objectType = 'adsk::fusion::FilletFeature'
        @property
        def edgeSets(self):
            assert design.timeline.markerPosition == 2
            raise RuntimeError('edge read failed')
    design, _ = box_design([fakes.timeline_object(BadFillet(), 'Fillet')])
    result = extract_design(fakes.fake_app(), design)
    assert result['timeline'][-1]['reason'] == 'FilletFeature: Fusion could not provide the evaluated feature geometry'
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
        axis=obj(kind, geometry=obj('InfiniteLine3D', origin=pt(0, 0, 0), direction=pt(0, 1, 0))),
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


def test_planar_feature_mirror_and_split():
    plane = NS(geometry=NS(origin=pt(0, 0, 0), normal=pt(1, 0, 0)))
    mirror = obj('MirrorFeature', mirrorPlane=plane, inputEntities=[obj('ExtrudeFeature', name='Extrude1')])
    split = obj('SplitBodyFeature', splittingTool=plane, splitBody=NS(name='Body1'))
    design, _ = box_design([fakes.timeline_object(mirror, 'Mirror'), fakes.timeline_object(split, 'Split')])
    entries = extract_design(fakes.fake_app(), design)['timeline']
    assert entries[-2]['features'] == ['Extrude1']
    assert entries[-1]['kind'] == 'split'
    validate(extract_design(fakes.fake_app(), design))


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


@pytest.mark.parametrize("feature_attrs, set_attrs", [({"isG2": True}, {}), ({}, {"continuity": 2})])
def test_curvature_fillet_refuses_with_reason(feature_attrs, set_attrs):
    es = obj("ConstantRadiusFilletEdgeSet", isChordLength=False, **set_attrs)
    fillet = obj("FilletFeature", edgeSets=[es], **feature_attrs)
    design, _ = box_design([fakes.timeline_object(fillet, "Fillet1")])
    model = extract_design(fakes.fake_app(), design)
    assert "curvature (G2)" in model["timeline"][-1]["reason"]


def test_split_accepts_direct_plane_and_evaluated_body():
    from extract.features import extract_split
    from extract.common import Context
    feature = NS(splittingTool=NS(origin=pt(0, 0, 1), normal=pt(0, 0, 1)),
                 bodies=[NS(name="Block")])
    assert extract_split(feature, "t1", "Split", False, Context())["plane"]["normal"] == [0, 0, -1]


def test_base_step_payload_and_cleanup(tmp_path):
    from extract.features import extract_base
    from extract.common import Context
    class Manager:
        def createSTEPExportOptions(self, path, body):
            assert body.bRepBodies[0].name == "Imported"
            return path
        def execute(self, path):
            with open(path, "w") as stream:
                stream.write("ISO-10303-21;\nEND-ISO-10303-21;")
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
    assert "requires named BRepBody inputs" in extract_design(fakes.fake_app(), design)["timeline"][-1]["reason"]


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


@pytest.mark.parametrize('operation,taper', [(0, 0.0), (3, 0.0), (1, 0.1)])
def test_through_all_join_new_or_tapered_is_refused(operation, taper):
    # Fusion's through-all join or new body stops at material; a bounded distance overshoots (F51).
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.extentDefinition = obj('ThroughAllExtentDefinition', direction=0)
    ext.operation = operation
    ext.taperAngle = fakes.param(taper)
    ext.participantBodies = [NS(name='Body1', boundingBox=NS(minPoint=pt(-1, -1, 0), maxPoint=pt(1, 1, 1)))]
    entry = extract_design(fakes.fake_app(), design)['timeline'][1]
    if operation == 1:
        assert entry['kind'] == 'unsupported'
        assert 'through-all' in entry['reason']
    else:
        assert entry['extent'] == {'type': 'through_all', 'direction': 'positive'}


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
    with pytest.raises(Unsupported, match="collection is unavailable"):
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
    feature = obj("SweepFeature", profile=profile, path=[NS(entity=curve)],
                  orientation=0, operation=3)
    entry = extract_sweep(feature, "sweep", "Sweep", False, ctx)
    assert entry["path"] == [{"sketch": "profile", "curve": "path_line"}]
    assert entry["orientation"] == "perpendicular"
    for field in ("taperAngle",):
        setattr(feature, field, fakes.param(0.1))
        with pytest.raises(Unsupported, match="verified exact"):
            extract_sweep(feature, "sweep", "Sweep", False, ctx)
        setattr(feature, field, fakes.param(0))
    feature.guideRail = NS()
    with pytest.raises(Unsupported, match="guide"):
        extract_sweep(feature, "sweep", "Sweep", False, ctx)


def test_centered_thin_extrude_preserves_wall(monkeypatch):
    import sys
    import types
    fusion = types.ModuleType("adsk.fusion")
    fusion.ThinExtrudeWallLocation = NS(CenterThinExtrudeWallLocation=17)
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
    feature.thinExtrudeWallLocationOne = 18
    refused = extract_design(fakes.fake_app(), design)
    assert "wall orientation" in refused["timeline"][1]["reason"]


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
    assert "occurrence placement alone" in entry["reason"]
    validate(model)


def _spline_design(spline):
    design, sketch = box_design()
    sketch.sketchCurves.sketchFittedSplines = [spline]
    profile = fakes.profile_for(sketch)
    profile.profileLoops[0].profileCurves = [NS(sketchEntity=spline)]
    design.timeline.item(1).entity.profile = profile
    return design


def _closed_cubic(**extra):
    base = [(-2, 0), (-1, -1.2), (1, -1.2), (2, 0), (1, 1.2), (-1, 1.2)]
    points = [pt(x, y) for x, y in base + base[:3]]
    geo = NS(degree=3, controlPoints=points, knots=[float(i) for i in range(13)],
             isRational=False, weights=[], **extra)
    return obj("SketchFittedSpline", name="Closed", geometry=geo, isConstruction=False, fitPoints=[])


def test_closed_periodic_spline_is_exported_clamped_and_used_by_the_extrude():
    spline = _closed_cubic()
    model = extract_design(fakes.fake_app(), _spline_design(spline))
    sketch = model["timeline"][0]
    [out] = sketch["splines"]
    assert out["id"] == "s1" and out["degree"] == 3
    assert out["knots"][:4] == [3.0] * 4 and out["knots"][-4:] == [9.0] * 4
    assert len(out["knots"]) == len(out["points"]) + 4
    assert out["points"][0] == pytest.approx(out["points"][0]) and "weights" not in out
    extrude = model["timeline"][-1]
    assert extrude["kind"] == "extrude"
    assert extrude["profiles"][0]["loops"][0]["curves"] == ["s1"]
    validate(model)


def test_rational_spline_keeps_its_weights():
    geo = NS(degree=2, controlPoints=[pt(0, 0), pt(1, 1), pt(2, 0)], knots=[0, 0, 0, 1, 1, 1],
             isRational=True, weights=[1, .5, 1])
    spline = obj("SketchControlPointSpline", name="Arc", geometry=geo, isConstruction=False)
    model = extract_design(fakes.fake_app(), _spline_design(spline))
    assert model["timeline"][0]["splines"][0]["weights"] == [1, .5, 1]
    assert model["timeline"][0]["splines"][0]["points"] == [[0, 0], [10, 10], [20, 0]]
    validate(model)


def test_unreadable_spline_is_not_exported_and_its_extrude_is_refused():
    geo = NS(degree=3, controlPoints=[pt(0, 0), pt(1, 1)], knots=[0, 1], isRational=False, weights=[])
    spline = obj("SketchFittedSpline", name="Bad", geometry=geo, isConstruction=False)
    model = extract_design(fakes.fake_app(), _spline_design(spline))
    assert "splines" not in model["timeline"][0]
    entry = model["timeline"][-1]
    assert entry["kind"] == "unsupported" and "Bad (SketchFittedSpline)" in entry["reason"]


def test_clamp_nurbs_preserves_the_curve():
    from extract import geometry
    base = [(-2, 0), (-1, -1.2), (1, -1.2), (2, 0), (1, 1.2), (-1, 1.2)]
    pts = [list(p) for p in base + base[:3]]
    knots = [float(i) for i in range(13)]
    out, k, w = geometry.clamp_nurbs(pts, 3, knots)
    assert w is None and k[:4] == [3.0]*4 and k[-4:] == [9.0]*4
    assert len(out) == len(k) - 4
    assert out[0] == pytest.approx(out[-1])  # periodic input gives a closed curve
    with pytest.raises(ValueError):
        geometry.clamp_nurbs(pts, 3, knots[:-1])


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
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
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
                  directionOneEntity=axis, distanceOne=fakes.param(2 if mode == 1 else 1))
    design, _ = box_design([fakes.timeline_object(feature, 'Copies')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'rectangular_pattern'
    params = entry['parameters']
    assert params['bodies' if selection == 'BRepBody' else 'features'] == ['Seed']
    assert params['dir1'] == [1, 0, 0]
    assert params['count1'] == 3
    assert params['spacing1' if mode == 0 else 'extent1'] == (10 if mode == 0 else 20)
    assert params['distance1'] == ('count_spacing' if mode == 0 else 'count_extent')
    if selection == 'ExtrudeFeature':
        filename = 'rectangular_pattern.json' if mode == 1 else 'rectangular_pattern_spacing.json'
        with open(os.path.join(os.path.dirname(__file__), '..', 'models', filename)) as f:
            assert params == json.load(f)['timeline'][-1]['parameters']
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
    ('CoilFeature', 'taperAngle'),
    ('LoftFeature', 'sections'),
    ('PressPullFeature', 'resolved'),
    ('DraftFeature', 'isNeutralPlane'), ('ThickenFeature', 'thickness'),
    ('RibFeature', 'profile extension'), ('WebFeature', 'profile extension'),
    ('EmbossFeature', 'profiles'), ('RuleFilletFeature', 'rule predicates'), ('FlangeFeature', 'sheet metal options'),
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
                  orientation=0, startPoint=fakes.param(0), quantity=fakes.param(3),
                  distance=fakes.param(1), patternDistanceType=0,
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
    ({'orientation': 1}, 'orientation'),
    ({'startPoint': fakes.param(0.5)}, 'startPoint'),
    ({'isSymmetric': True}, 'symmetric'),
    ({'path': []}, 'path placement'),
    ({'path': [NS(entity=obj('SketchArc', geometry=obj('Arc3D')))]}, 'curved'),
    ({'distance': fakes.param(float('nan'))}, 'distance'),
    ({'distance': fakes.param(20)}, 'finite path'),
    ({'patternDistanceType': 99}, 'patternDistanceType'),
    ({'quantity': fakes.param(1.5)}, 'quantity'),
])
def test_path_pattern_refuses_options(changes, option):
    design, _ = box_design([fakes.timeline_object(path_pattern_feature(**changes), 'Copies')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert option in entry['reason']


@pytest.mark.parametrize('distance, mode, opposed, expected', [
    (2, 1, False, [1, 0, 0]),
    (-1, 0, False, [-1, 0, 0]),
    (1, 0, True, [-1, 0, 0]),
])
def test_path_pattern_distance_and_direction(distance, mode, opposed, expected):
    feature = path_pattern_feature(distance=fakes.param(distance), patternDistanceType=mode)
    feature.path[0].isOpposedToEntity = opposed
    design, _ = box_design([fakes.timeline_object(feature, 'Copies')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'rectangular_pattern'
    params = entry['parameters']
    assert params['dir1'] == expected
    assert params['extent1' if mode else 'spacing1'] == abs(distance) * 10
    assert params['distance1'] == ('count_extent' if mode else 'count_spacing')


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


@pytest.mark.parametrize('kind, attrs, reason', [
    ('CombineFeature', {}, 'target/tool'),
    ('CombineFeature', {'isNewComponent': True}, 'new component'),
    ('OffsetFacesFeature', {}, 'face selections'),
])
def test_batch3_invalid_inputs_refuse(kind, attrs, reason):
    design, _ = box_design([fakes.timeline_object(obj(kind, **attrs), 'Invalid')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']


@pytest.mark.parametrize('modeled', [False, True])
def test_iso_thread_reader_preserves_specification(modeled):
    face = obj('BRepFace', geometry=obj('Cylinder'), body=NS(name='Body1'), pointOnFace=pt(1, 0, 0.1))
    feature = obj('ThreadFeature', isModeled=modeled, isFullLength=True,
                  threadedFaces=[face], threadInfo=NS(threadType='ISO Metric profile',
                  threadDesignation='M20', threadClass='6g', isRightHanded=False))
    design, _ = box_design([fakes.timeline_object(feature, 'Thread1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'thread'
    assert entry['parameters'] == dict(faces=[dict(body='Body1', point=[10, 0, 1])],
                                     designation='M20', modeled=modeled, hand='left', **{'class':'6g'})
    validate(dict(schema=MODEL_SCHEMA, source=dict(app='fusion', app_version='test', document='thread'),
                  units='mm', parameters=[], timeline=[entry], bodies=[], warnings=[]))


def test_neutral_plane_draft_reader():
    feature = obj('DraftFeature', isNeutralPlane=True, angle=fakes.param(math.pi/60),
                  neutralPlane=NS(geometry=obj('Plane', origin=pt(0,0,0), normal=pt(0,0,1))),
                  pullDirection=pt(0,0,1), faces=[NS(pointOnFace=pt(0,1.5,.5))])
    design, _ = box_design([fakes.timeline_object(feature, 'Draft1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'draft'
    assert entry['parameters']['angle'] == pytest.approx(3)
    assert entry['parameters']['faces'] == [[0,15,5]]
    assert entry['parameters']['pull'] == [0,0,1]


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
    feature = obj('LoftFeature', loftSections=[NS(profile=profile, continuity=0)] * 2,
                  centerLineOrRails=NS(count=0), isClosed=False, isSolid=True, operation=3)
    entry = extract_loft(feature, 'loft', 'Loft', False, ctx)
    assert len(entry['sections']) == 2
    feature.centerLineOrRails.count = 1
    with pytest.raises(Unsupported, match='rails/centerline'):
        extract_loft(feature, 'loft', 'Loft', False, ctx)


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
    edge = obj('BRepEdge', pointOnEdge=pt(2, 0, 1), startVertex=NS(geometry=pt(0, 0, 1)))
    feature = obj('FilletFeature', edgeSets=[obj('VariableRadiusFilletEdgeSet',
        edges=[edge], startRadius=0.1, endRadius=0.2)])
    result = extract_fillet(feature, 'v', 'Variable', False, None)
    assert result['fillet_type'] == 'variable'
    assert result['start'] == [0, 0, 10]
    assert result['radius2_mm'] == 2
    assert result['tangent_chain'] is False


@pytest.mark.parametrize('kind,attrs,key,expected', [
    ('TwoDistancesChamferEdgeSet', {'distanceTwo': 0.2}, 'distance2_mm', 2),
    ('DistanceAndAngleChamferEdgeSet', {'angle': math.pi/4}, 'angle_deg', 45),
])
def test_asymmetric_chamfer_reference(kind, attrs, key, expected):
    from extract.features import extract_chamfer
    top = obj('BRepFace', evaluator=NS(getNormalAtPoint=lambda p: (True, pt(0,0,1))))
    side = obj('BRepFace', evaluator=NS(getNormalAtPoint=lambda p: (True, pt(0,-1,0))))
    edge = obj('BRepEdge', pointOnEdge=pt(2,0,1), faces=[side, top])
    es = obj(kind, distanceOne=0.1, edges=[edge], referenceFace=top, **attrs)
    result = extract_chamfer(NS(edgeSets=[es]), 'c', 'Chamfer', False, None)
    assert result['reference_flip'] is False
    assert result[key] == pytest.approx(expected)
    es.isFlipped = True
    assert extract_chamfer(NS(edgeSets=[es]), 'c', 'Chamfer', False, None)['reference_flip'] is True


def test_press_pull_resolved_offset():
    from extract.features import extract_press_pull
    face = obj('BRepFace', pointOnFace=pt(2,0,1))
    feature = NS(resolvedFeature=obj('OffsetFacesFeature', faces=[face], distance=-0.1))
    assert extract_press_pull(feature, 'p', 'Press', False, None)['distance_mm'] == -1


def test_native_coil_evaluated_axis_and_units():
    from extract.common import Context
    from extract.features import extract_coil
    feature = obj('CoilFeature', taperAngle=0, section='circular', sectionPosition='center',
                  axis=NS(origin=pt(1, 2, 3), direction=pt(0, 0, 1)),
                  diameter=2, sectionSize=.2, pitch=.5, revolutions=3,
                  isClockwise=True, isDirectionFlipped=False, startAngle=math.pi / 2, operation=3)
    entry = extract_coil(feature, 'coil', 'Coil', False, Context())
    assert entry['kind'] == 'coil_native'
    assert entry['parameters']['base'] == [10, 20, 30]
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
    assert _loft_chain(curves, ctx) == dict(sketch='s', curves=['0', '1'])
    ctx.entity_ids.clear()
    with pytest.raises(Unsupported, match='unmapped'):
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
                  isSymmetric=symmetric, operation=3)
    design, _ = box_design([fakes.timeline_object(feature, 'Thicken1')])
    model = extract_design(fakes.fake_app(), design)
    entry = model['timeline'][-1]
    assert entry['kind'] == 'thicken'
    assert entry['surface_bodies'] == ['Surface1']
    assert entry['thickness_mm'] == thickness * 10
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
    assert 'PartialThicken' in entry['reason'] and 'partial surface' in entry['reason']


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


def _flange(**change):
    edge = obj('BRepEdge', pointOnEdge=pt(2, 0, 0.2))
    attrs = dict(edges=[edge], height=fakes.param(1.0), angle=fakes.param(math.pi / 2),
                 bendRadius=fakes.param(0.2), position='outside', heightDatum='outer',
                 isDirectionFlipped=False, bendReliefShape='tear')
    attrs.update(change)
    return obj('FlangeFeature', **attrs)


def test_sheet_flange_maps_to_shared_kind():
    design, _ = box_design([fakes.timeline_object(_flange(), 'Flange1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'sheet_flange'
    p = entry['parameters']
    assert (p['type'], p['height'], p['radius'], p['edges']) == ('edge', 10, 2, [[20, 0, 2]])
    assert abs(p['angle'] - 90) < 1e-9
    assert (p['position'], p['height_from'], p['flip'], p['bend_relief_shape']) == ('outside', 'outer', False, 'tear')


@pytest.mark.parametrize('change, reason', [
    ({'position': 'centered'}, 'position'),
    ({'bendReliefShape': 'round'}, 'bend relief'),
    ({'edges': []}, 'no resolved flange edges'),
    ({'height': fakes.param(0)}, 'invalid'),
])
def test_sheet_flange_refuses_unmapped_options(change, reason):
    design, _ = box_design([fakes.timeline_object(_flange(**change), 'Flange1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert 'FlangeFeature' in entry['reason'] and reason in entry['reason']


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


# --- split tools, split face, patch, stitch, boundary fill -------------------------------------

def _ctx():
    from extract.common import Context
    return Context()


def _face(body="Tool", point=(1, 2, 3)):
    return obj("BRepFace", body=NS(name=body), pointOnFace=pt(*point))


def test_split_with_a_face_tool_names_body_and_point():
    from extract.features import extract_split
    feature = NS(splittingTool=_face(), splitBody=NS(name="Body1"))
    entry = extract_split(feature, "t1", "Split", False, _ctx())
    assert entry["tool_face"] == {"body": "Tool", "point": [10, 20, 30]}
    assert "plane" not in entry


def test_split_with_a_single_face_surface_body_uses_its_face():
    from extract.features import extract_split
    surface = obj("BRepBody", faces=[_face("Surf")])
    entry = extract_split(NS(splittingTool=surface, splitBody=NS(name="B")), "t1", "S", False, _ctx())
    assert entry["tool_face"]["body"] == "Surf"


@pytest.mark.parametrize("tool, text", [
    (obj("BRepBody", faces=[_face(), _face()]), "2 faces"),
    (obj("Sketch"), "Sketch"),
])
def test_split_refuses_other_tools_by_name(tool, text):
    from extract.features import extract_split, Unsupported
    with pytest.raises(Unsupported, match=text):
        extract_split(NS(splittingTool=tool, splitBody=NS(name="B")), "t1", "S", False, _ctx())


def test_split_refuses_an_unextended_tool():
    from extract.features import extract_split, Unsupported
    feature = NS(splittingTool=_face(), splitBody=NS(name="B"), isSplittingToolExtended=False)
    with pytest.raises(Unsupported, match="not extended"):
        extract_split(feature, "t1", "S", False, _ctx())


def test_split_face_with_plane_and_face_tools():
    from extract.features import extract_split_face
    face = obj("BRepFace", body=NS(name="Body1"), pointOnFace=pt(2, 0, 0))
    plane = NS(geometry=NS(origin=pt(1, 0, 0), normal=pt(1, 0, 0)))
    entry = extract_split_face(NS(facesToSplit=[face], splittingTool=plane), "t1", "SF", False, _ctx())
    assert entry["kind"] == "split_face" and entry["body"] == "Body1"
    assert entry["faces"] == [[20, 0, 0]] and entry["plane"]["normal"] == [1, 0, 0]
    entry = extract_split_face(NS(facesToSplit=[face], splittingTool=_face()), "t1", "SF", False, _ctx())
    assert entry["tool_face"]["body"] == "Tool"


def test_split_face_refuses_vector_split_types():
    from extract.features import extract_split_face, Unsupported
    face = obj("BRepFace", body=NS(name="Body1"), pointOnFace=pt(2, 0, 0))
    with pytest.raises(Unsupported, match="surface-intersection"):
        extract_split_face(NS(facesToSplit=[face], splittingTool=_face(), splitType=0), "t1", "SF", False, _ctx())


def _edge(point, body="Body1"):
    return obj("BRepEdge", pointOnEdge=pt(*point), body=NS(name=body))


def test_patch_reads_the_edge_loop_and_continuity():
    from extract.features import extract_patch
    feature = NS(operation=3, continuity=1, interiorRailsAndPoints=None,
                 boundaryCurve=NS(pathEntities=[_edge((0, 0, 1)), _edge((1, 0, 1))]))
    entry = extract_patch(feature, "t1", "Patch1", False, _ctx())
    assert entry["edges"] == [[0, 0, 10], [10, 0, 10]]
    assert entry["continuity"] == "g1" and entry["body"] == "Body1"


@pytest.mark.parametrize("attrs, text", [
    (dict(operation=0), "other than new body"),
    (dict(continuity=3), "G0, G1 and G2"),
    (dict(boundaryCurve=NS(pathEntities=[obj("SketchLine")])), "model edges"),
    (dict(interiorRailsAndPoints=[1]), "interior rails"),
])
def test_patch_refuses_unrepresented_inputs_by_name(attrs, text):
    from extract.features import extract_patch, Unsupported
    base = dict(operation=3, continuity=0, interiorRailsAndPoints=None,
                boundaryCurve=NS(pathEntities=[_edge((0, 0, 1))]))
    base.update(attrs)
    with pytest.raises(Unsupported, match=text):
        extract_patch(NS(**base), "t1", "Patch1", False, _ctx())


def test_stitch_reads_named_surface_bodies_and_tolerance():
    from extract.features import extract_stitch, Unsupported
    surfaces = [obj("BRepBody", name="A"), obj("BRepBody", name="B")]
    entry = extract_stitch(NS(stitchSurfaces=surfaces, operation=3, tolerance=fakes.param(0.01)), "t1", "St", False, _ctx())
    assert entry["surface_bodies"] == ["A", "B"] and entry["tolerance_mm"] == pytest.approx(0.1)
    with pytest.raises(Unsupported, match="join"):
        extract_stitch(NS(stitchSurfaces=surfaces, operation=0, tolerance=fakes.param(0.01)), "t1", "St", False, _ctx())


def test_boundary_fill_reads_cells_or_refuses():
    from extract.features import extract_boundary_fill, Unsupported
    tools = [obj("BRepBody", name="A"), obj("BRepBody", name="B")]
    cell = NS(pointOnCell=pt(1, 1, 1))
    entry = extract_boundary_fill(NS(operation=3, tools=tools, bRepCells=[cell], isRemoveTools=True),
                                  "t1", "BF", False, _ctx())
    assert entry["tools"] == ["A", "B"] and entry["cells"] == [[10, 10, 10]] and entry["remove_tools"]
    with pytest.raises(Unsupported, match="no point inside"):
        extract_boundary_fill(NS(operation=3, tools=tools, bRepCells=[NS()]), "t1", "BF", False, _ctx())


def test_new_kinds_validate_against_the_schema():
    for name in ("split_tool_face", "split_face", "patch_stitch", "boundary_fill"):
        path = os.path.join(os.path.dirname(__file__), "..", "models", name + ".json")
        with open(path, encoding="utf-8") as f:
            validate(json.load(f))


@pytest.mark.parametrize("kind,geometry_value,field,expected", [
    ("ConstructionAxis", NS(origin=pt(1, 2, 3), direction=pt(0, 0, 2)), "axis",
     {"origin": [10, 20, 30], "direction": [0, 0, 1]}),
    ("ConstructionPoint", pt(1, 2, 3), "point", [10, 20, 30]),
])
def test_construction_snapshots(kind, geometry_value, field, expected):
    feature = obj(kind, geometry=geometry_value)
    design, _ = box_design([fakes.timeline_object(feature, "WorkReference")])
    model = extract_design(fakes.fake_app(), design)
    entry = model["timeline"][-1]
    assert entry[field] == expected
    validate(model)


@pytest.mark.parametrize("kind,g", [
    ("ConstructionPlane", None),
    ("ConstructionPlane", NS(origin=pt(0, 0), normal=pt(0, 0))),
    ("ConstructionAxis", NS(origin=pt(0, 0), direction=pt(0, 0))),
    ("ConstructionPoint", pt(float("nan"), 0)),
])
def test_unresolvable_construction_refuses_by_name(kind, g):
    design, _ = box_design([fakes.timeline_object(obj(kind, geometry=g), "BrokenReference")])
    entry = extract_design(fakes.fake_app(), design)["timeline"][-1]
    assert entry["kind"] == "unsupported"
    assert "BrokenReference" in entry["reason"]
    assert "construction" in entry["reason"]


def test_variable_chord_fillet_refuses_by_name():
    edge = obj("BRepEdge", pointOnEdge=pt(2, 0, 1),
               startVertex=NS(geometry=pt(0, 0, 1)))
    fillet = obj("FilletFeature", edgeSets=[obj("VariableRadiusFilletEdgeSet",
        edges=[edge], startRadius=0.1, endRadius=0.2, isChordLength=True)])
    design, _ = box_design([fakes.timeline_object(fillet, "VariableChord")])
    model = extract_design(fakes.fake_app(), design)
    entry = model["timeline"][-1]
    assert entry["kind"] == "unsupported"
    assert entry["fusion_type"] == "FilletFeature"
    assert "VariableChord" in entry["reason"]
    assert "VariableRadiusFilletEdgeSet: chord-length variable radii" in entry["reason"]
    assert any("VariableChord: FilletFeature skipped" in w for w in model["warnings"])
    assert design.timeline.markerPosition == design.timeline.count
