"""Steps for which Fusion refuses a property, though it shows what they did."""

import pytest

import fakes
from fakes import NS, obj, pt
from extract import extract_design
from test_extract import box_design, validate

REFUSED = "2 : InternalValidationError : res"


class Refusing:
    """A Fusion object that raises for the properties in `refuses`, like Fusion for a lost reference."""

    def __init__(self, thing, *refuses):
        self.__dict__.update(_thing=thing, _refuses=refuses)

    def __getattr__(self, key):
        if key in self._refuses:
            raise RuntimeError(REFUSED)
        return getattr(self._thing, key)


def flat(x0, x1, y0, y1, z):
    """A rectangular face at height z that looks up."""
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    edges = [NS(geometry=obj("Line3D", startPoint=pt(*a, z), endPoint=pt(*b, z)))
             for a, b in zip(corners, corners[1:] + corners[:1])]
    return obj("BRepFace", geometry=obj("Plane", origin=pt(x0, y0, z), normal=pt(0, 0, 1)), area=(x1 - x0) * (y1 - y0),
               centroid=pt((x0 + x1) / 2, (y0 + y1) / 2, z), loops=[NS(isOuter=True, edges=edges)])


def design_with(feature, before, after, name="Lost1", **timeline):
    """A plate of 40 by 30 by 10 mm, and `feature` after it. `before` and `after` are its bodies there."""
    step = fakes.timeline_object(feature, name, timeline.pop("suppressed", False))
    vars(step).update(timeline)
    design, _ = box_design([step])

    class Component:
        name = "Plate"

        @property
        def bRepBodies(self):
            return [[], [], before, after][design.timeline.markerPosition]
    component = Component()
    design.allComponents = [component]
    getattr(feature, "_thing", feature).parentComponent = component
    return design


PLATE = fakes.fake_body("Body1", 12.0, 38.0, (2, 1.5, .5))


def joined(body, volume, center, sign=1):
    """`body` with a volume added at `center`, or taken away there."""
    old, whole = body.physicalProperties, body.physicalProperties.volume + sign * volume
    middle = [(old.volume * getattr(old.centerOfMass, k) + sign * volume * c) / whole for k, c in zip("xyz", center)]
    return fakes.fake_body(body.name, whole, 40.0, middle)


def extrude(operation, face, distance, refuses=("profile",), **more):
    return Refusing(obj("ExtrudeFeature", operation=operation, profile=None, hasTwoExtents=False,
                        extentOne=obj("DistanceExtentDefinition", distance=fakes.param(distance)),
                        taperAngleOne=fakes.param(0.0), endFaces=[face], **more), *refuses)


# A post of 10 by 20 by 20 mm on the plate, and a pocket of 10 by 20 by 5 mm in it.
POST = flat(1, 2, .5, 2.5, 3), 2.0, 4.0, (1.5, 1.5, 2)
POCKET = flat(1, 2, .5, 2.5, .5), .5, 1.0, (1.5, 1.5, .75)


def lost_step(operation=0, stated=None, after=None, refuses=("profile",), health=None, **more):
    face, distance, volume, center = POCKET if operation == 1 else POST
    after = after or ([PLATE, fakes.fake_body("Body2", volume, 16, center)] if operation == 3 else
                      [joined(PLATE, volume, center, -1 if operation == 1 else 1)])
    if operation == 3:
        more["bodies"] = after[1:]
    feature = extrude(operation, more.pop("face", face), stated or distance, refuses, **more)
    model = extract_design(fakes.fake_app(), design_with(feature, [PLATE], after, **(health or {})))
    validate(model)
    return model


@pytest.mark.parametrize("operation,name,z,way,targets,body", [
    (0, "join", 10, "positive", ["Body1"], None),
    (1, "cut", 10, "negative", ["Body1"], None),
    (3, "new", 10, "positive", [], "Body2"),
])
def test_a_lost_profile_is_taken_from_the_end_face(operation, name, z, way, targets, body):
    model = lost_step(operation)
    sketch, step = model["timeline"][-2:]
    assert (step["kind"], step["operation"], step["sketch"]) == ("extrude", name, sketch["id"])
    assert step["targets"] == targets and step["body_name"] == body
    assert step["extent"] == {"type": "distance", "distance_mm": 5 if operation == 1 else 20, "direction": way}
    plane = sketch["plane"]
    assert plane["origin"] == pytest.approx([10, 5, z])
    corners = {tuple(round(o + a * x + b * y, 6) for o, x, y in zip(plane["origin"], plane["x_dir"], plane["y_dir"]))
               for a, b in (line["start"] for line in sketch["lines"])}
    assert corners == {(10, 5, z), (20, 5, z), (20, 25, z), (10, 25, z)}
    assert not [key for key in step if key.startswith("_")]
    assert model["warnings"] == [
        f"Info: Lost1: Fusion doesn't give its profile ({REFUSED}); its sketch is taken from the faces it left, "
        "which agree with the volume and the center of its body"]


@pytest.mark.parametrize("change,why", [
    ({"stated": 1.9}, "the volume of Body1 changed by 4000 mm3"),
    ({"face": flat(0, 1, .5, 2.5, 3)}, "the center of Body1 isn't where"),
    ({"after": [PLATE]}, "0 new, 0 changed, and 0 gone"),
    ({"after": [joined(PLATE, 4, (1.5, 1.5, 2)), fakes.fake_body("Body2", 1, 6, (9, 9, 9))]}, "1 new, 1 changed"),
    ({"operation": 2}, "an intersect leaves no faces"),
    ({"taperAngle": fakes.param(.1), "refuses": ("profile", "taperAngleOne")}, "Fusion doesn't give its taperAngleOne"),
    ({"refuses": ("profile", "extentOne")}, "Fusion doesn't give its extentOne"),
    ({"refuses": ("profile", "endFaces")}, "Fusion doesn't give its endFaces"),
    ({"isSymmetric": True}, "only when it goes to one side"),
    ({"isThinExtrude": True}, "a thin or surface extrude"),
])
def test_a_lost_profile_that_the_faces_do_not_prove_is_refused(change, why):
    model = lost_step(**change)
    assert not any(row["name"] == "Lost1" and row["kind"] == "extrude" for row in model["timeline"])
    note = next(w for w in model["warnings"] if w.startswith("Lost1: ExtrudeFeature skipped"))
    assert f"Fusion doesn't give its profile ({REFUSED}), and its faces can't stand in for it" in note
    assert why in note


def test_a_join_that_left_a_body_of_its_own_makes_a_new_one():
    _, _, volume, center = POST
    made = fakes.fake_body("Body2", volume, 16, center)
    step = lost_step(0, after=[PLATE, made], bodies=[made])["timeline"][-1]
    assert (step["operation"], step["targets"], step["body_name"]) == ("new", [], "Body2")


def plate_with_top(z=1.0):
    body = joined(PLATE, 1e-12, (2, 1.5, .5))
    body.faces = [flat(0, 4, 0, 3, z)]
    return body


@pytest.mark.parametrize("operation,face,stated,volume,center,start", [
    (0, POST[0], 3.0, 4.0, (1.5, 1.5, 2), 10),  # the post starts at the bottom of the plate
    (1, POCKET[0], 2.5, 1.0, (1.5, 1.5, .75), 10),  # the pocket is cut from 20 mm above the plate
])
def test_only_the_part_of_a_lost_extrude_that_shows_is_exported(operation, face, stated, volume, center, start):
    plate = plate_with_top()
    after = [joined(plate, volume, center, -1 if operation else 1)]
    step = extrude(operation, face, stated)
    model = extract_design(fakes.fake_app(), design_with(step, [plate], after))
    sketch, row = model["timeline"][-2:]
    assert (row["kind"], row["targets"]) == ("extrude", ["Body1"])
    assert row["extent"]["distance_mm"] == pytest.approx(5 if operation else 20)
    assert sketch["plane"]["origin"][2] == pytest.approx(start)
    assert "so it starts at the face of the body there" in model["warnings"][0]
    validate(model)


@pytest.mark.parametrize("top,center", [(1.2, (1.5, 1.5, 2)), (1.0, (1.5, 1.5, 1.9))])
def test_a_part_that_shows_has_to_fit_a_face_and_the_center(top, center):
    plate = plate_with_top(top)
    model = extract_design(fakes.fake_app(), design_with(extrude(0, POST[0], 3.0), [plate], [joined(plate, 4.0, center)]))
    assert not any(row["name"] == "Lost1" and row["kind"] == "extrude" for row in model["timeline"])
    assert any("make 6000 mm3, and the volume of Body1 changed by 4000 mm3" in w for w in model["warnings"])


def test_a_lost_step_that_fusion_could_not_make_is_skipped():
    def made(**faces):
        step = obj("ExtrudeFeature", operation=1, profile=None, hasTwoExtents=False, taperAngleOne=fakes.param(0.0),
                   extentOne=obj("DistanceExtentDefinition", distance=fakes.param(-.5)),
                   **{"startFaces": [], "endFaces": [], "sideFaces": [], **faces})
        return extract_design(fakes.fake_app(), design_with(Refusing(step, "profile"), [PLATE], [PLATE]))
    model = made()
    assert [row["kind"] for row in model["timeline"]] == ["sketch", "extrude"]
    assert model["warnings"] == [f"Info: Lost1: Fusion doesn't give its profile ({REFUSED}), and Fusion couldn't make "
                                 "it without that, so it changes no body; skipped"]
    # A face of its own says that it did something.
    assert any("Lost1: ExtrudeFeature skipped" in w for w in made(sideFaces=[POCKET[0]])["warnings"])


def test_a_refused_step_names_the_property_and_what_fusion_says():
    model = lost_step(2, health=dict(healthState=1, errorOrWarningMessage="Face 1 missing"))
    note = next(w for w in model["warnings"] if w.startswith("Lost1:"))
    assert note.endswith('Fusion marks it with a warning: "Face 1 missing". Repair it in Fusion and export again '
                         "to keep this step")


def test_a_suppressed_step_with_a_lost_profile_is_no_loss():
    model = lost_step(health={"suppressed": True}, after=[PLATE])
    assert model["timeline"][-1]["kind"] == "unsupported" and model["timeline"][-1]["suppressed"]
    assert [row["kind"] for row in model["timeline"]] == ["sketch", "extrude", "unsupported"]
    assert model["warnings"] == [f"Info: Lost1: Fusion doesn't give its profile ({REFUSED}); the step is suppressed, "
                                 "so no shape is missing"]


@pytest.mark.parametrize("operation,kept", [(3, True), (0, False)])
def test_refused_participants_matter_only_to_a_step_that_changes_bodies(operation, kept):
    design, sketch = box_design()
    step = design.timeline.item(1)
    step.entity._feature.operation = operation
    step.entity = Refusing(step.entity, "participantBodies")
    model = extract_design(fakes.fake_app(), design)
    assert any(row["kind"] == "extrude" for row in model["timeline"]) is kept
    assert any("Fusion doesn't give its participantBodies" in w for w in model["warnings"]) is not kept


def test_a_combine_names_the_property_it_lost():
    body = obj("BRepBody", name="Body1")
    combine = Refusing(obj("CombineFeature", operation=0, isKeepToolBodies=False, toolBodies=[body]), "targetBody")
    model = extract_design(fakes.fake_app(), design_with(combine, [PLATE], [PLATE]))
    assert f"Lost1: CombineFeature skipped: Fusion doesn't give its targetBody ({REFUSED})" in model["warnings"]


def moved_plate(shift, turned=False):
    """The plate's top and one side, `shift` cm further along x."""
    faces = [fakes.face("Plane", 12, (2 + shift, 1.5, 1)), fakes.face("Plane", 3, (4 + shift, 1.5, .5))]
    if turned:
        faces[1].centroid.x = shift
    return obj("BRepBody", name="Body1", isSolid=True, faces=faces,
               physicalProperties=NS(volume=12.0, area=38.0, centerOfMass=pt(2 + shift, 1.5, .5)))


@pytest.mark.parametrize("after,refuses,why", [
    (moved_plate(5), ("definition",), None),
    (moved_plate(6), ("definition",), "the faces of Body1 aren't where its matrix puts them"),
    (moved_plate(5, turned=True), ("definition",), "the faces of Body1 aren't where its matrix puts them"),
    (moved_plate(5), ("definition", "transform"), "Fusion doesn't give its transform"),
])
def test_a_move_without_its_definition_needs_its_faces_to_agree(after, refuses, why):
    before = moved_plate(0)
    rows = [[1, 0, 0, 5], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    move = Refusing(obj("MoveFeature", inputEntities=[before],
                        transform=NS(getCell=lambda r, c: rows[r][c])), *refuses)
    model = extract_design(fakes.fake_app(), design_with(move, [before], [after]))
    step = model["timeline"][-1]
    if why is None:
        assert (step["kind"], step["matrix"][0]) == ("move", [1, 0, 0, 50])
        assert not [key for key in step if key.startswith("_")]
    else:
        assert not any(row["kind"] == "move" for row in model["timeline"])
        assert any(why in w for w in model["warnings"]), model["warnings"]
