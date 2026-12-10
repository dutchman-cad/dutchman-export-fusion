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


def test_tapered_extrude_is_unsupported():
    design, _ = box_design()
    design.timeline.item(1).entity.taperAngle = fakes.param(math.radians(5))
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["kind"] == "unsupported"


def test_symmetric_and_through_all_extents():
    design, _ = box_design()
    ext = design.timeline.item(1).entity
    ext.extentDefinition = obj("SymmetricExtentDefinition", distance=fakes.param(0.5), isFullLength=False)
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["extent"] == {"type": "distance", "distance_mm": 10.0, "direction": "symmetric"}
    ext.extentDefinition = obj("ThroughAllExtentDefinition", direction=1)
    ext.operation = 1
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["extent"] == {"type": "through_all", "direction": "negative"}
    assert model["timeline"][1]["operation"] == "cut"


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
