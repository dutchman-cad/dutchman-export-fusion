"""Faces that have an appearance of their own."""

import json

import pytest

import fakes
from extract import appearance, extract_design
from extract.bodies import apply_looks
from fakes import NS, pt
from test_extract import box_design, validate


def notes(*looks):
    design, _ = box_design()
    design.allComponents[0].bRepBodies[0].faces = [NS(appearance=NS(name=name)) for name in looks]
    return extract_design(fakes.fake_app(), design)["warnings"]


def test_a_body_with_differently_colored_faces_is_named():
    assert notes("Steel", "Steel", "Paint - Red") == [
        "Info: Body1: some of its faces have an appearance of their own; a body rebuilt from its steps gets one color"]


def test_faces_that_look_alike_get_no_note():
    assert notes("Steel", "Steel") == []


# Where Fusion says that an appearance comes from.
BODY, FACE, OVERRIDE = 1, 3, 4


def paint(name, color, transparency=None):
    entries = [NS(id="generic_diffuse", name="Color", value=color and NS(red=color[0], green=color[1], blue=color[2]))]
    if transparency is not None:
        entries.append(NS(id="generic_transparency", value=transparency))
    return NS(id=name, name=name, appearanceProperties=entries)


DARK = paint("Dark", (40, 40, 40))
WHITE = paint("White", (250, 250, 250))
RED = paint("Red", (200, 0, 0))
GLASS = paint("Glass", (10, 20, 30), transparency=0.7)


def face(look=DARK, source=BODY, at=(0.0, 0.0, 0.0), on=True):
    """A face whose point is `at`, in cm. `on` is what its evaluator says about that point."""
    evaluator = NS(getParameterAtPoint=lambda point: (True, point), isParameterOnFace=lambda _: on)
    return NS(appearance=look, appearanceSourceType=source, pointOnFace=pt(*at), evaluator=evaluator)


def painted(*faces):
    """The body row and the warnings of the box with the body dark and these faces."""
    design, _ = box_design()
    body = design.allComponents[0].bRepBodies[0]
    body.appearance, body.faces = DARK, list(faces)
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model["bodies"][0], model["warnings"]


def test_a_white_face_of_a_dark_box_is_listed():
    row, notes = painted(face(), face(WHITE, OVERRIDE, at=(2.0, 1.5, 1.0)), face())
    assert row["color"] == [40, 40, 40]
    assert row["face_colors"] == [{"color": [250, 250, 250], "points_mm": [[20.0, 15.0, 10.0]]}]
    assert notes == []


def test_two_looks_on_five_faces():
    row, notes = painted(face(WHITE, OVERRIDE, at=(1, 0, 0)), face(RED, FACE, at=(2, 0, 0)), face(),
                         face(WHITE, OVERRIDE, at=(3, 0, 0)), face(WHITE, OVERRIDE, at=(4, 0, 0)))
    assert row["face_colors"] == [
        {"color": [200, 0, 0], "points_mm": [[20.0, 0.0, 0.0]]},
        {"color": [250, 250, 250], "points_mm": [[10.0, 0.0, 0.0], [30.0, 0.0, 0.0], [40.0, 0.0, 0.0]]}]
    assert notes == []


def test_a_see_through_face_keeps_its_opacity():
    row, _ = painted(face(), face(GLASS, OVERRIDE))
    assert "opacity" not in row
    assert row["face_colors"] == [{"color": [10, 20, 30], "opacity": 0.3, "points_mm": [[0.0, 0.0, 0.0]]}]


def test_an_inherited_look_is_not_listed():
    row, notes = painted(face(), face(WHITE, BODY), face(RED, 0))
    assert "face_colors" not in row and notes == []


def test_an_override_that_looks_like_the_body_is_not_listed():
    row, notes = painted(face(), face(DARK, OVERRIDE))
    assert "face_colors" not in row and notes == []


def test_the_other_faces_are_listed_when_nearly_all_give_the_body_its_color():
    row, notes = painted(*[face(WHITE, OVERRIDE) for _ in range(9)], face(at=(5, 0, 0)))
    assert row["color"] == [250, 250, 250]
    assert row["face_colors"] == [{"color": [40, 40, 40], "points_mm": [[50.0, 0.0, 0.0]]}]
    assert notes == []


@pytest.mark.parametrize("unproven", [face(WHITE, OVERRIDE, on=False), face(WHITE, OVERRIDE, on=None)])
def test_a_point_that_cannot_be_checked_is_named(unproven):
    row, notes = painted(face(), face(), unproven)
    assert "face_colors" not in row
    assert notes == ["Info: Body1: the colors of 1 face with an appearance of their own are not exported: "
                     "no point could be checked to lie on the face"]


def test_a_face_color_that_cannot_be_told_is_named():
    row, notes = painted(face(), face(), face(paint("Wood", None), OVERRIDE))
    assert "face_colors" not in row
    assert notes == ["Info: Body1: the colors of 1 face with an appearance of their own are not exported: "
                     "their color can't be told"]


def test_the_faces_of_one_body_are_limited(monkeypatch):
    monkeypatch.setattr(appearance, "MAX_FACE_COLORS", 3)
    row, notes = painted(*[face() for _ in range(8)], *[face(WHITE, OVERRIDE) for _ in range(4)],
                         face(RED, OVERRIDE))
    assert [(entry["color"], len(entry["points_mm"])) for entry in row["face_colors"]] == [
        ([200, 0, 0], 1), ([250, 250, 250], 2)]
    assert len(notes) == 1 and notes[0].startswith("Info: Body1: only ") and "2 more" in notes[0]


def test_a_look_of_the_assembly_replaces_the_listed_faces():
    listed = [{"color": [1, 2, 3], "points_mm": [[0, 0, 0]]}]
    newer = [{"color": [4, 5, 6], "points_mm": [[0, 0, 0]]}]
    row = {"name": "Body1", "color": [40, 40, 40], "face_colors": listed}
    apply_looks([row], {"Body1": (1.0, (40, 40, 40), newer)})
    assert row["face_colors"] == listed
    apply_looks([row], {"Body1": (1.0, (200, 0, 0), newer)})
    assert row["face_colors"] == newer
    apply_looks([row], {"Body1": (1.0, (40, 40, 40), [])})
    assert "face_colors" not in row
    shape = {"name": "Body1", "step_text": "x"}
    apply_looks([shape], {"Body1": (1.0, (200, 0, 0), newer)})
    assert "face_colors" not in shape


def exported(faces, shown=DARK, **attrs):
    """The whole model of the box with the body showing `shown` and these faces, as text."""
    design, _ = box_design()
    body = design.allComponents[0].bRepBodies[0]
    body.appearance, body.faces = shown, faces
    vars(body).update(attrs)
    return json.dumps(extract_design(fakes.fake_app(), design), sort_keys=True)


@pytest.mark.parametrize("faces, shown", [
    ([face() for _ in range(6)], DARK),                        # every face inherits
    ([face(DARK, OVERRIDE) for _ in range(6)], DARK),          # every face set to the body's look
    ([face(WHITE, OVERRIDE) for _ in range(6)], DARK),         # every face painted the same
    ([face(), face(DARK, FACE), face(DARK, OVERRIDE)], DARK),  # both
    ([face(paint("Wood", None), OVERRIDE) for _ in range(6)], DARK),
    ([face(GLASS, OVERRIDE) for _ in range(6)], GLASS),
])
def test_a_body_of_one_color_is_exported_as_before(faces, shown):
    # Faces that don't say where their appearance comes from are read as before single faces had
    # colors of their own, so the two models must be the same.
    before = [NS(appearance=each.appearance) for each in faces]
    now = exported(faces, shown)
    assert now == exported(before, shown)
    assert "face_colors" not in now


def test_listed_faces_take_the_opacity_that_a_placement_gives_the_body():
    faces = [face(DARK, OVERRIDE), face(RED, OVERRIDE), face()]
    design, _ = box_design()
    component = design.allComponents[0]
    body = component.bRepBodies[0]
    body.appearance, body.faces = DARK, faces
    body.createForAssemblyContext = lambda _: NS(appearance=DARK, faces=faces, opacity=0.5)
    component.parentDesign = NS(rootComponent=NS(allOccurrencesByComponent=lambda _: [NS(appearance=None)]))
    row = extract_design(fakes.fake_app(), design)["bodies"][0]
    assert row["opacity"] == 0.5
    assert row["face_colors"] == [{"color": [200, 0, 0], "opacity": 0.5, "points_mm": [[0.0, 0.0, 0.0]]}]
