"""Steps for which Fusion refuses a property, though it shows what they did."""

import pytest

import fakes
from fakes import NS, obj, pt
from extract import extract_design, unread
from extract.features import LostInput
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


# The checks on their own.

LOST = "Fusion doesn't give its profile"


def plain_extrude(**changes):
    values = dict(operation=0, extentOne=obj("DistanceExtentDefinition", distance=fakes.param(2.0)),
                  parentComponent=NS(bRepBodies=[PLATE]))
    return obj("ExtrudeFeature", **{**values, **changes})


def started(feature, shared=False, **ctx):
    return unread.start_extrude(feature, "t3", "Lost1", LOST, NS(warn=print, **ctx), shared)


def test_what_is_there_before_a_lost_extrude_is_kept_for_the_check():
    entry = started(plain_extrude(parentComponent=NS(bRepBodies=[plate_with_top()])))
    state = entry.pop("_lost_profile")
    assert (entry["kind"], entry["operation"], entry["sketch"]) == ("extrude", "join", "t3_profile")
    assert state["distance"] == 20 and list(state["before"]) == ["Body1"]
    assert state["levels"] == {"Body1": [([0, 0, 1], 1.0)]}


@pytest.mark.parametrize("feature,options,why", [
    (plain_extrude(), dict(read_only=True), "a linked design's timeline isn't rolled"),
    (plain_extrude(), dict(shared=True), "it reaches bodies of several components"),
    (plain_extrude(hasTwoExtents=True), {}, "only when it goes to one side"),
    (plain_extrude(isSolid=False), {}, "a thin or surface extrude"),
    (plain_extrude(extentOne=obj("ToEntityExtentDefinition")), {}, "its ToEntityExtentDefinition doesn't state a distance"),
    (plain_extrude(extentOne=NS()), {}, "its extent doesn't state a distance"),
    (plain_extrude(extentOne=obj("DistanceExtentDefinition", distance=fakes.param(0.0))), {}, "its distance is zero"),
    (plain_extrude(taperAngle=fakes.param(.1)), {}, "with a taper its end face isn't its profile"),
    (plain_extrude(operation=9), {}, "its operation"),
    (plain_extrude(parentComponent=NS(bRepBodies=[PLATE, PLATE])), {}, "two bodies have the name Body1"),
    (plain_extrude(parentComponent=None), {}, "bRepBodies"),
])
def test_a_lost_extrude_that_cannot_be_checked_is_refused_before_it(feature, options, why):
    with pytest.raises(LostInput) as refused:
        started(feature, **options)
    assert str(refused.value).startswith(LOST + ", and its faces can't stand in for it: ") and why in str(refused.value)


def test_surfaces_do_not_count_as_bodies_of_a_lost_extrude():
    sheet = fakes.fake_body("Body1", 0.0, 5.0, (0, 0, 0))
    sheet.isSolid = False
    assert unread._measured(NS(bRepBodies=[PLATE, sheet])) == {"Body1": (12.0, [2, 1.5, .5])}


@pytest.mark.parametrize("faces,after,old,why", [
    ([], 16.0, 12.0, "it left no end face"),
    ([flat(1, 2, .5, 2.5, 3), flat(2, 3, .5, 2.5, 2)], 16.0, 12.0, "its end faces aren't in one plane"),
    ([POST[0]], 100004.0, 100000.0, "it is too small beside its body to be measured"),
])
def test_end_faces_that_say_nothing_are_refused(faces, after, old, why):
    feature = NS(endFaces=faces, parentComponent=NS(bRepBodies=[fakes.fake_body("Body1", after, 40.0, (2, 1.5, .5))]))
    entry = {"id": "t3", "operation": "join",
             "_lost_profile": {"before": {"Body1": (old, [2, 1.5, .5])}, "distance": 20.0, "levels": {}}}
    with pytest.raises(LostInput, match=why):
        unread.settle_extrude(feature, entry, LOST)


def test_the_faces_of_a_moved_body_have_to_be_readable():
    with pytest.raises(LostInput, match="the faces of its bodies can't be read to check it"):
        unread.body_faces([NS(name="Body1")], LOST)


# Lost profiles with only walls are guesses, kept only by the part comparison.
def walls(z0=0.0, z1=1.0, gap=0.0, lean=0.0):
    corners = [(1, .5), (2, .5), (2, 2.5), (1, 2.5)]
    found = []
    for i, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1])):
        if i == 3:
            b = (b[0], b[1] + gap)
        vertices = [(*a, z0), (*b, z0), (*b, z1), (*a, z1)]
        edges = [NS(geometry=obj("Line3D", startPoint=pt(*c), endPoint=pt(*d)))
                 for c, d in zip(vertices, vertices[1:] + vertices[:1])]
        dx, dy = b[0]-a[0], b[1]-a[1]
        found.append(obj("BRepFace", geometry=obj("Plane", origin=pt(*a, z0), normal=pt(dy, -dx, lean)),
                         loops=[NS(edges=edges)]))
    return found


def wall_reading(extent, *, trying=False, sides=None, end=None, operation=1, **changes):
    from extract.common import Context
    ctx = Context()
    ctx.trying = trying
    ctx.sketch_entries["s1"] = {"plane": {"origin": [0, 0, 0], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}}
    feature = plain_extrude(operation=operation, extentOne=extent, sideFaces=walls() if sides is None else sides,
                            endFaces=[] if end is None else end, **changes)
    entry = unread.start_extrude(feature, "t3", "Lost1", LOST, ctx, False)
    feature.parentComponent = NS(bRepBodies=[joined(PLATE, 2.0, (1.5, 1.5, .5), -1 if operation == 1 else 1)])
    unread.settle_extrude(feature, entry, LOST)
    return entry, ctx


def test_a_through_cut_with_four_walls_is_only_a_trial():
    extent = obj("ThroughAllExtentDefinition", direction=0)
    with pytest.raises(LostInput, match="doesn't state a distance"):
        wall_reading(extent)
    row, ctx = wall_reading(extent, trying=True)
    assert row["targets"] == ["Body1"] and row["operation"] == "cut"
    assert row["extent"] == {"type": "through_all", "direction": "positive"}
    assert len(row["_path_sketches"][0]["lines"]) == 4
    assert ctx.tried == ["Lost1"]


def test_a_cut_up_to_a_parallel_face_measures_the_distance_in_a_trial():
    extent = obj("ToEntityExtentDefinition", entity=flat(0, 4, 0, 3, 1))
    with pytest.raises(LostInput, match="ToEntityExtentDefinition doesn't state a distance"):
        wall_reading(extent)
    row, ctx = wall_reading(extent, trying=True)
    assert row["extent"] == {"type": "distance", "distance_mm": 10.0, "direction": "positive"}
    assert ctx.tried == ["Lost1"]


def test_a_cut_up_to_a_tilted_face_compares_only_its_walls(monkeypatch):
    from extract import features
    target = flat(0, 4, 0, 3, 1)
    target.geometry.normal = pt(0, 1, 1)
    # The existing target reader uses a Fusion ray. The section reader doesn't invent one.
    monkeypatch.setattr(features, "_target_hit", lambda *args: (pt(1.5, 1.5, 1), target, 1))
    extent = obj("ToEntityExtentDefinition", entity=target)
    with pytest.raises(LostInput, match="doesn't state a distance"):
        wall_reading(extent)
    row, ctx = wall_reading(extent, trying=True, end=[target])
    assert row["extent"]["type"] == "to_entity"
    assert row["extent"]["point_mm"] == [15, 15, 10]
    assert ctx.tried == ["Lost1"]


@pytest.mark.parametrize("sides", [walls(gap=.001), walls(lean=.1), walls()[:3], []])
def test_an_open_or_slanted_wall_outline_stays_refused_in_a_trial(sides):
    with pytest.raises(LostInput, match="it left no end face"):
        wall_reading(obj("DistanceExtentDefinition", distance=fakes.param(1)), trying=True, sides=sides)


def test_a_wall_section_can_cross_the_start_plane_without_an_edge_on_it():
    row, _ = wall_reading(obj("DistanceExtentDefinition", distance=fakes.param(1)),
                           trying=True, sides=walls(-.5, 1))
    assert row["_path_sketches"][0]["plane"]["origin"] == [0, 0, 0]
    assert len(row["profiles"][0]["loops"][0]["curves"]) == 4


def test_a_distance_cut_without_an_end_face_keeps_its_first_refusal():
    extent = obj("DistanceExtentDefinition", distance=fakes.param(1))
    with pytest.raises(LostInput, match="it left no end face"):
        wall_reading(extent)
    row, ctx = wall_reading(extent, trying=True)
    assert row["extent"]["distance_mm"] == 10 and ctx.tried == ["Lost1"]


def test_the_timeline_does_not_claim_that_a_wall_guess_proves_the_volume():
    from extract.model import _extract_part
    from extract.versions import Reading
    feature = extrude(1, POCKET[0], 1.0, sideFaces=walls())
    feature._thing.endFaces = []
    design = design_with(feature, [PLATE], [joined(PLATE, 2, (1.5, 1.5, .5), -1)])
    first = Reading()
    normal = _extract_part(fakes.fake_app(), design, reading=first)
    assert normal["timeline"][-1]["kind"] == "unsupported"
    assert first.ctx.tried == ["Lost1"]
    trial = _extract_part(fakes.fake_app(), design, reading=Reading(trying=True))
    validate(trial)
    assert trial["timeline"][-1]["kind"] == "extrude"
    assert any("most likely reading" in w for w in trial["warnings"])
    assert not any("agree with the volume" in w for w in trial["warnings"])
    assert not any(k.startswith("_") for k in trial["timeline"][-1])


@pytest.mark.parametrize("trying", [False, True])
def test_a_stated_taper_on_walls_is_only_tried(trying):
    import math
    from extract.wire import cross
    bottom = [(1, .5, 0), (2, .5, 0), (2, 2.5, 0), (1, 2.5, 0)]
    top = [(.9, .4, 1), (2.1, .4, 1), (2.1, 2.6, 1), (.9, 2.6, 1)]
    sides = []
    for i in range(4):
        j = (i+1) % 4
        vertices = [bottom[i], bottom[j], top[j], top[i]]
        normal = cross([b-a for a, b in zip(bottom[i], bottom[j])],
                       [b-a for a, b in zip(bottom[i], top[i])])
        edges = [NS(geometry=obj("Line3D", startPoint=pt(*a), endPoint=pt(*b)))
                 for a, b in zip(vertices, vertices[1:] + vertices[:1])]
        sides.append(obj("BRepFace", geometry=obj("Plane", origin=pt(*bottom[i]), normal=pt(*normal)),
                         loops=[NS(edges=edges)]))
    extent = obj("DistanceExtentDefinition", distance=fakes.param(1))
    if not trying:
        with pytest.raises(LostInput, match="with a taper its end face isn't its profile"):
            wall_reading(extent, sides=sides, taperAngleOne=fakes.param(math.atan(.1)))
    else:
        row, ctx = wall_reading(extent, trying=True, sides=sides, taperAngleOne=fakes.param(math.atan(.1)))
        assert row["taper_deg"] == pytest.approx(math.degrees(math.atan(.1)))
        assert ctx.tried == ["Lost1"]



def test_a_join_whose_end_is_inside_the_body_can_try_its_walls():
    extent = obj("DistanceExtentDefinition", distance=fakes.param(1))
    with pytest.raises(LostInput, match="it left no end face"):
        wall_reading(extent, operation=0)
    row, _ = wall_reading(extent, trying=True, operation=0)
    assert row["operation"] == "join" and row["targets"] == ["Body1"]


def test_a_parallel_target_with_an_end_face_uses_the_existing_volume_check():
    extent = obj("ToEntityExtentDefinition", entity=flat(0, 4, 0, 3, 1))
    row, _ = wall_reading(extent, trying=True, operation=0, end=[flat(1, 2, .5, 2.5, 1)], sides=[])
    assert row["extent"]["distance_mm"] == 10
    assert row["_path_sketches"][0]["plane"]["origin"][2] == 0



def test_a_curved_target_also_uses_the_wall_trial(monkeypatch):
    from extract import features
    target = obj("BRepFace", geometry=obj("Cylinder"))
    monkeypatch.setattr(features, "_target_hit", lambda *args: (pt(1.5, 1.5, 1), target, 1))
    row, _ = wall_reading(obj("ToEntityExtentDefinition", entity=target), trying=True)
    assert row["extent"]["type"] == "to_entity"


def test_a_refused_wall_property_keeps_the_original_refusal():
    sides = [Refusing(walls()[0], "loops"), *walls()[1:]]
    with pytest.raises(LostInput, match="it left no end face"):
        wall_reading(obj("DistanceExtentDefinition", distance=fakes.param(1)), trying=True, sides=sides)


# Plate rims have topology as well as curves. All dimensions below belong to made-up parts.
def round_rim(x, y, radius, z):
    return [NS(geometry=obj("Circle3D", center=pt(x, y, z), normal=pt(0, 0, 1), radius=radius))]


def slot_rim(z):
    import math
    return [NS(geometry=obj("Line3D", startPoint=pt(1, .5, z), endPoint=pt(2, .5, z))),
            NS(geometry=obj("Arc3D", center=pt(2, 1, z), radius=.5, normal=pt(0, 0, 1),
                            startPoint=pt(2, .5, z), endPoint=pt(2, 1.5, z),
                            startAngle=-math.pi/2, endAngle=math.pi/2)),
            NS(geometry=obj("Line3D", startPoint=pt(2, 1.5, z), endPoint=pt(1, 1.5, z))),
            NS(geometry=obj("Arc3D", center=pt(1, 1, z), radius=.5, normal=pt(0, 0, 1),
                            startPoint=pt(1, 1.5, z), endPoint=pt(1, .5, z),
                            startAngle=math.pi/2, endAngle=3*math.pi/2))]


def rim_plate(shape="round", *, distance=2.0, cached=False):
    """A 40 by 30 by 10 mm plate. Caps and wall edges share the same topology objects."""
    import math
    if shape == "slot":
        rims = [(slot_rim, False)]
        volume, center = 1 + math.pi/4, (1.5, 1, .5)
    elif shape == "frame":
        rims = [(lambda z: round_rim(2, 1.5, .6, z), False),
                (lambda z: round_rim(2, 1.5, .2, z), True)]
        volume, center = math.pi * (.6**2 - .2**2), (2, 1.5, .5)
    elif shape == "three":
        rims = [(lambda z, x=x: round_rim(x, 1.5, .2, z), False) for x in (1, 2, 3)]
        volume, center = 3 * math.pi * .2**2, (2, 1.5, .5)
    else:
        rims = [(lambda z: round_rim(2, 1.5, .3, z), False)]
        volume, center = math.pi * .3**2, (2, 1.5, .5)
    before = joined(PLATE, 0, (0, 0, 0))
    before.faces = [flat(0, 4, 0, 3, z) for z in (0, 1)]
    after = joined(before, volume, center, -1)
    caps = [flat(0, 4, 0, 3, z) for z in (0, 1)]
    # The material outside the openings has an old outer edge, which must not enter the sketch.
    for cap in caps:
        for edge in cap.loops[0].edges:
            edge.faces = [cap, obj("BRepFace")]
    sides, islands = [], []
    for make, island in rims:
        ends = [make(z) for z in (0, 1)]
        rim_caps = caps
        if island:
            rim_caps = [obj("BRepFace", geometry=cap.geometry, loops=[]) for cap in caps]
            islands += rim_caps
        for cap, edges in zip(rim_caps, ends):
            cap.loops.append(NS(isOuter=island, edges=edges))
        group = []
        for a, b in zip(*ends):
            curve = a.geometry
            if curve.objectType.endswith("Line3D"):
                dx, dy = curve.endPoint.x-curve.startPoint.x, curve.endPoint.y-curve.startPoint.y
                surface = obj("Plane", origin=curve.startPoint, normal=pt(dy, -dx, 0))
            else:
                surface = obj("Cylinder", axis=pt(0, 0, 1), origin=curve.center, radius=curve.radius)
            wall = obj("BRepFace", geometry=surface, loops=[NS(edges=[a, b])])
            a.faces, b.faces = [rim_caps[0], wall], [rim_caps[1], wall]
            group.append(wall)
        # Vertical edges between wall pieces (the seam of a whole cylinder has only one face).
        if len(group) > 1:
            for a, b in zip(group, group[1:] + group[:1]):
                seam = NS(faces=[a, b])
                a.loops[0].edges.append(seam)
                b.loops[0].edges.append(seam)
        sides += group
    after.faces = caps + islands + sides
    raw = obj("ExtrudeFeature", operation=1, hasTwoExtents=False, taperAngleOne=fakes.param(0),
              extentOne=obj("DistanceExtentDefinition", distance=fakes.param(distance)),
              endFaces=[], startFaces=[], sideFaces=sides, profile=None)
    feature = raw if cached else Refusing(raw, "profile")
    return feature, before, after


def read_rim_plate(feature, before, after, trying=True):
    from extract.common import Context
    ctx = Context()
    ctx.trying = trying
    raw = getattr(feature, "_thing", feature)
    raw.parentComponent = NS(bRepBodies=[before])
    row = unread.start_extrude(raw, "t3", "Lost1", LOST, ctx, False)
    raw.parentComponent.bRepBodies = [after]
    unread.settle_extrude(raw, row, LOST)
    return row, ctx


@pytest.mark.parametrize("shape,count,holes,lines,arcs,circles", [
    ("round", 1, 0, 0, 0, 1),
    ("slot", 1, 0, 2, 2, 0),
    ("frame", 1, 1, 0, 0, 2),
    ("three", 3, 0, 0, 0, 3),
])
def test_plate_rims_supply_exact_curves_and_islands_only_in_a_trial(shape, count, holes, lines, arcs, circles):
    feature, before, after = rim_plate(shape)
    with pytest.raises(LostInput, match="it left no end face"):
        read_rim_plate(feature, before, after, trying=False)
    row, ctx = read_rim_plate(feature, before, after)
    assert ctx.tried == ["Lost1"] and row["_profile_try"]
    assert row["operation"] == "cut" and row["targets"] == ["Body1"]
    assert row["extent"] == {"type": "distance", "direction": "positive", "distance_mm": 10}
    assert len(row["profiles"]) == count
    assert sum(not loop["outer"] for ref in row["profiles"] for loop in ref["loops"]) == holes
    sketch = row["_path_sketches"][0]
    assert [len(sketch[k]) for k in ("lines", "arcs", "circles")] == [lines, arcs, circles]
    assert sketch["plane"]["origin"][2] == 0


def test_a_plate_cut_up_to_a_face_uses_the_plate_thickness_without_its_sketch():
    feature, before, after = rim_plate()
    feature._thing.extentOne = obj("ToEntityExtentDefinition", entity=after.faces[1])
    row, ctx = read_rim_plate(feature, before, after)
    assert row["extent"] == {"type": "distance", "direction": "positive", "distance_mm": 10}
    assert ctx.tried == ["Lost1"]


@pytest.mark.parametrize("distance", [-.9, .9])
def test_a_stated_cut_shorter_than_the_plate_is_refused(distance):
    with pytest.raises(LostInput, match="it left no end face"):
        read_rim_plate(*rim_plate(distance=distance))


@pytest.mark.parametrize("fault", ["older", "old_identity", "curved", "tilted", "third", "short_wall", "open", "unread"])
def test_plate_walls_that_do_not_prove_whole_new_rims_keep_the_refusal(fault):
    feature, before, after = rim_plate("slot")
    raw = feature._thing
    if fault == "older":
        raw.sideFaces = raw.sideFaces[1:]
    elif fault == "old_identity":
        before.faces.append(raw.sideFaces[0])
    elif fault == "curved":
        after.faces[1].geometry = obj("Cylinder", axis=pt(0, 0, 1))
    elif fault == "tilted":
        after.faces[1].geometry.normal = pt(0, 1, 1)
    elif fault == "third":
        cap = flat(0, 4, 0, 3, .5)
        after.faces.append(cap)
        raw.sideFaces[0].loops[0].edges.append(NS(faces=[raw.sideFaces[0], cap]))
    elif fault == "short_wall":
        raw.sideFaces[0].loops[0].edges.pop(1)
    elif fault == "open":
        after.faces[0].loops[1].edges[0].geometry.endPoint = pt(1.8, .5, 0)
    else:
        raw.sideFaces[0] = Refusing(raw.sideFaces[0], "loops")
    with pytest.raises(LostInput, match="it left no end face"):
        read_rim_plate(feature, before, after)


@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("trying", [False, True])
def test_a_broken_plate_cut_keeps_the_warning_in_both_readings(cached, trying):
    from extract.model import _extract_part
    from extract.versions import Reading
    feature, before, after = rim_plate("three", cached=cached)
    design = design_with(feature, [before], [after], healthState=1,
                         errorOrWarningMessage="Profile 1 missing; using cached geometry")
    if cached:
        # The readable remainder is not the whole profile, so it must never be the cut's outline.
        feature.profile = fakes.profile_for(box_design()[1])
    reading = Reading(trying=trying)
    model = _extract_part(fakes.fake_app(), design, reading=reading)
    validate(model)
    step = model["timeline"][-1]
    assert step["kind"] == ("extrude" if trying else "unsupported")
    assert any('Fusion marks it with a warning: "Profile 1 missing; using cached geometry"' in note
               for note in model["warnings"])
    assert reading.ctx.tried == ["Lost1"]
    if trying:
        assert len(step["profiles"]) == 3
        assert any("most likely reading" in note for note in model["warnings"])
        # The depth is the plate's, not one that Fusion gave: whoever edits the plate has to know.
        assert any("its depth of 10 mm are taken from the opening" in note and "no longer goes through" in note
                   for note in model["warnings"])
        assert not any("agree with the volume" in note for note in model["warnings"])
        assert not any(key.startswith("_") for key in step)


def test_a_cached_partial_profile_with_an_end_face_still_refuses():
    from extract.model import _extract_part
    from extract.versions import Reading
    feature, before, after = rim_plate(cached=True)
    feature.endFaces = [POCKET[0]]
    feature.profile = fakes.profile_for(box_design()[1])
    design = design_with(feature, [before], [after], healthState=1,
                         errorOrWarningMessage="Profile 1 missing")
    model = _extract_part(fakes.fake_app(), design, reading=Reading(trying=True))
    assert model["timeline"][-1]["kind"] == "unsupported"
    assert "one of its profiles is gone" in model["timeline"][-1]["reason"]


@pytest.mark.parametrize("reverse", [False, True])
def test_rim_cut_frame_can_start_at_either_plate_face(reverse):
    feature, before, after = rim_plate(distance=-2)
    # A plane normal and its parametric sense need not point along the original cut.
    if reverse:
        for face in before.faces + after.faces[:2]:
            face.geometry.normal = pt(0, 0, -1)
    row, _ = read_rim_plate(feature, before, after)
    sketch = row["_path_sketches"][0]
    assert sketch["plane"]["origin"][2] == (10 if reverse else 0)
    assert row["extent"]["distance_mm"] == 10


def test_a_failed_plate_trial_keeps_the_original_warning():
    from extract.model import _extract_part
    from extract.versions import Reading
    feature, before, after = rim_plate(distance=.5)
    design = design_with(feature, [before], [after], healthState=1,
                         errorOrWarningMessage="Profile 1 missing")
    model = _extract_part(fakes.fake_app(), design, reading=Reading(trying=True))
    assert model["timeline"][-1]["kind"] == "unsupported"
    assert any("it left no end face" in note and "Profile 1 missing" in note for note in model["warnings"])
