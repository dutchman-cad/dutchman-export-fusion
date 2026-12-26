"""Thickened faces: their corners, the faces a chain adds, and a thickness on each side."""

import json
import sys
import types
from pathlib import Path

import pytest

import fakes
from extract import extract_design, formulas, thickening
from extract.common import Context
from extract.features import Unsupported
from fakes import NS, obj, pt
from test_extract import box_design, validate


def last(step, name):
    design, _ = box_design([fakes.timeline_object(step, name)])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model["timeline"][-1]


def surface(faces):
    body = obj("BRepBody", name="Surface1", isSolid=False)
    body.faces = [obj("BRepFace", body=body, pointOnFace=pt(0, 0, 0)) for _ in range(faces)]
    return body


def thicken(rounded, picks):
    return last(obj("ThickenFeature", inputFaces=picks, thickness=fakes.param(.2), isSymmetric=False, operation=3,
                    thickenType=rounded), "Thicken1")


def test_rounded_corners_of_a_thicken_are_refused_where_faces_meet():
    entry = thicken(1, [surface(2)])
    assert entry["kind"] == "unsupported" and "ThickenFeature with rounded corners" in entry["reason"]
    assert thicken(0, [surface(2)])["kind"] == "thicken"
    assert thicken(1, [surface(1)])["kind"] == "thicken"
    assert thicken(1, surface(1).faces)["kind"] == "thicken"


@pytest.fixture
def adsk(monkeypatch):
    module = types.ModuleType("adsk")
    module.core = NS(Point3D=NS(create=pt))
    monkeypatch.setitem(sys.modules, "adsk", module)
    monkeypatch.setitem(sys.modules, "adsk.core", module.core)


def block(is_solid=True):
    """An 80 x 40 x 10 mm block. Its top is two faces that run smoothly into each other at x = 40 mm,
    and its third face is the end at x = 80 mm."""
    body = obj("BRepBody", name="Block", isSolid=is_solid)

    def side(point, normal):
        return obj("BRepFace", body=body, pointOnFace=pt(*point), edges=[],
                   evaluator=NS(getNormalAtPoint=lambda at: (True, pt(*normal))))
    left, right, end = side((2, 2, 1), (0, 0, 1)), side((6, 2, 1), (0, 0, 1)), side((8, 2, .5), (1, 0, 0))
    for faces, at in [([left, right], (4, 2, 1)), ([right, end], (8, 2, 1))]:
        edge = obj("BRepEdge", faces=faces, pointOnEdge=pt(*at))
        for each in faces:
            each.edges.append(edge)
    body.faces = [left, right, end]
    return body


def plate(ahead, behind, x1=8):
    """The new body: from x = 0 to `x1`, `ahead` above the top of the block and `behind` below it (cm)."""
    def containment(point):
        inside = 0 < point.x < x1 and 0 < point.y < 4 and 1 - behind < point.z < 1 + ahead
        return 0 if inside else 2
    return obj("BRepBody", name="Plate", isSolid=True, pointContainment=containment)


def thickened(made, picks=(0,), thickness=.2, second=None, body=None, suppressed=False, **changes):
    """The settled row of a thicken of the block's faces `picks`, which makes the bodies `made`."""
    body = body or block()
    values = dict(inputFaces=[body.faces[i] for i in picks], isSymmetric=False, operation=3, thickenType=0,
                  isChainSelection=False, bodies=made if isinstance(made, list) else [made])
    if second is not None:
        values["thicknessTwo"] = fakes.param(second)
    feature = obj("ThickenFeature", thickness=fakes.param(thickness), **{**values, **changes})
    row = thickening.read(feature, "t1", "Thicken1", suppressed, Context(), thickness)
    thickening.settle(feature, row, row.pop("_thicken"))
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((Path(__file__).parents[2] / "model-schema" / "model.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(row, {"$ref": "#/$defs/timelineItem", "$defs": schema["$defs"]})
    return row


LEFT, RIGHT = [20, 20, 10], [60, 20, 10]


@pytest.mark.parametrize("x1, others", [(8, [RIGHT]), (4, None)], ids=["both faces", "the picked one"])
def test_a_chain_takes_the_faces_that_the_new_body_stands_on(adsk, x1, others):
    row = thickened(plate(.2, 0, x1), isChainSelection=True)
    source, = row["source_faces"]
    assert (source["point"], source.get("other_points")) == (LEFT, others)
    assert (row["thickness_mm"], row["symmetric"], "distance_mm" in source) == (2, False, False)


def test_a_chain_may_go_against_the_normal(adsk):
    assert thickened(plate(0, .2), thickness=-.2, isChainSelection=True)["thickness_mm"] == -2


@pytest.mark.parametrize("ahead, behind, low", [(.3, .1, -1), (.1, .3, -3)])
def test_two_distances_go_to_the_sides_that_the_new_body_shows(adsk, ahead, behind, low):
    row = thickened(plate(ahead, behind, 4), thickness=.3, second=.1)
    assert (row["thickness_mm"], row["symmetric"]) == (pytest.approx(4), False)
    assert row["source_faces"][0]["distance_mm"] == pytest.approx(low)


def test_two_equal_distances_are_a_symmetric_thicken(adsk):
    row = thickened(plate(.2, .2, 4), second=.2)
    assert (row["thickness_mm"], row["symmetric"]) == (pytest.approx(4), True)
    assert "distance_mm" not in row["source_faces"][0]


@pytest.mark.parametrize("chain", [True, False])
@pytest.mark.parametrize("each", [.1, .2], ids=["total", "each side"])
def test_a_symmetric_thicken_is_as_thick_as_the_new_body(adsk, each, chain):
    # Fusion's one value was that of each side where it was measured. The new body has the last word.
    picks = {} if chain else {"picks": (0, 1)}
    row = thickened(plate(each, each), isSymmetric=True, isChainSelection=chain, **picks)
    assert (row["thickness_mm"], row["symmetric"]) == (pytest.approx(20 * each), True)


@pytest.mark.parametrize("each, thickness", [(.1, 2), (.2, 4), (.15, None)])
def test_one_face_thickened_to_both_sides_is_as_thick_as_the_new_body(adsk, each, thickness):
    if thickness is None:
        with pytest.raises(Unsupported, match="Thicken to both sides: the new body doesn't show"):
            thickened(plate(each, each, 4), isSymmetric=True)
        return
    row = thickened(plate(each, each, 4), isSymmetric=True)
    assert (row["thickness_mm"], row["symmetric"]) == (pytest.approx(thickness), True)
    assert "other_points" not in row["source_faces"][0]


def test_several_picked_faces_of_one_body_become_one_sheet(adsk):
    source, = thickened(plate(.2, 0), picks=(1, 0))["source_faces"]
    assert sorted([source["point"], *source["other_points"]]) == [LEFT, RIGHT]


NOT_SHOWN = "doesn't show that it stands on the picked faces of Block"


@pytest.mark.parametrize("made, changes, reason", [
    (plate(.25, 0), dict(isChainSelection=True), NOT_SHOWN),             # thicker than stated
    (plate(.15, 0), dict(isChainSelection=True), NOT_SHOWN),             # thinner
    (plate(.2, 0, 4), dict(picks=(0, 1)), NOT_SHOWN),                    # a picked face is missing
    (plate(.3, .1), dict(thickness=.3, second=.1), NOT_SHOWN),           # it took a face nobody picked
    (plate(.3, .3, 4), dict(thickness=.3, second=.1), NOT_SHOWN),
    ([plate(.2, 0), plate(.2, 0)], dict(isChainSelection=True), "Fusion gives 2 bodies"),
    (plate(.3, .1), dict(thickness=.3, second=.1, operation=0), "doesn't make a body of its own"),
    (plate(.3, .1), dict(thickness=.3, second=.1, suppressed=True), "the step is suppressed"),
    (plate(.3, .1), dict(thickness=.3, second=.1, isSymmetric=True), "set to symmetric too"),
    (plate(.3, .1), dict(thickness=.3, second=-.1), "one thickness is negative"),
    (plate(.3, .1), dict(thickness=.3, second=.1, body=block(False)), "its faces are on a surface body"),
    (plate(.2, 0), dict(picks=(0, 1), thickenType=1), "rounded corners"),
])
def test_a_thicken_that_the_new_body_does_not_show_is_refused(adsk, made, changes, reason):
    with pytest.raises(Unsupported, match=reason):
        thickened(made, **changes)


def test_a_surface_body_with_two_equal_distances_is_exported_from_the_timeline(adsk):
    body = block(False)
    step = obj("ThickenFeature", inputFaces=[body], thickness=fakes.param(.2), thicknessTwo=fakes.param(.2),
               isSymmetric=False, operation=3, thickenType=0, bodies=[plate(.2, .2)])
    body.faces = body.faces[:2]
    row = last(step, "Thicken1")
    assert (row["kind"], row["symmetric"], row["source_faces"]) == ("thicken", True, []), row
    assert row["thickness_mm"] == pytest.approx(4)
    assert not any(key.startswith("_") for key in row)


def test_a_chain_needs_no_proof_only_where_no_face_is_near_to_smooth():
    # The top meets its neighbor at about 10 degrees: too much for a smooth edge, too little to be sure.
    body = block()
    feature = obj("ThickenFeature", inputFaces=[body.faces[0]], isSymmetric=False, operation=0, thickenType=0,
                  isChainSelection=True, bodies=[])
    body.faces[1].evaluator = NS(getNormalAtPoint=lambda at: (True, pt(.17, 0, .985)))
    with pytest.raises(Unsupported, match="doesn't make a body of its own"):
        thickening.read(feature, "t1", "Thicken1", False, Context(), .2)
    body.faces[1].evaluator = NS(getNormalAtPoint=lambda at: (True, pt(1, 0, 0)))
    assert thickening.read(feature, "t1", "Thicken1", False, Context(), .2) is None


def sized(value, text):
    """A thickness in cm with the text that was typed for it."""
    return formulas.read(NS(expression=text), value)


@pytest.mark.parametrize("ahead, behind, texts", [
    (.3, .1, ("(wall) + (rim)", "-(rim)")), (.1, .3, ("(rim) + (wall)", "-(wall)"))])
def test_both_thicknesses_keep_their_formulas(adsk, ahead, behind, texts):
    row = thickened(plate(ahead, behind, 4), thickness=sized(.3, "wall"), thicknessTwo=sized(.1, "rim"))
    assert formulas.state([row])[0]["formulas"] == dict(zip(("thickness_mm", "source_faces.0.distance_mm"), texts))


@pytest.mark.parametrize("second, text", [("wall", "(wall) + (wall)"), ("rim", "")])
def test_two_equal_thicknesses_follow_only_one_formula(adsk, second, text):
    row = thickened(plate(.2, .2, 4), thickness=sized(.2, "wall"), thicknessTwo=sized(.2, second))
    assert formulas.state([row])[0]["formulas"] == {"thickness_mm": text}
