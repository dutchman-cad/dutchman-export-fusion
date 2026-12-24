"""Extrudes to an object that is used up, or that Fusion doesn't give at all."""

import pytest

from extract import extract_design, features, object_end
from extract.common import Context
from extract.sketch import extract_sketch

import fakes
from fakes import NS, obj, pt
from test_extract import box_design, validate

# The box's profile is 4 x 3 cm on XY, so its area is 12 cm2 and its middle is (2, 1.5).
ENTRY = "ToEntityExtentDefinition"
HOME = "home component"


def _face(origin, normal, centroid, area=12.0, low=(0, 0, 0), high=(4, 3, 0), kind="Plane"):
    geometry = obj(kind, origin=pt(*origin), normal=pt(*normal))
    return obj("BRepFace", geometry=geometry, area=area, centroid=pt(*centroid),
               boundingBox=NS(minPoint=pt(*low), maxPoint=pt(*high)))


def _end(z, area=12.0, middle=(2.0, 1.5), normal=(0, 0, 1), kind="Plane", low=(0, 0), high=(4, 3)):
    return _face((0, 0, z), normal, (*middle, z), area, (*low, z), (*high, z), kind)


def _component(token, bodies=()):
    """A component as Fusion gives it: a new object each time, known by its token."""
    return NS(entityToken=token, name=token, bRepBodies=list(bodies))


def _made_faces(design, extrude, ends, starts):
    """As in Fusion here: the extrude has these faces only with the marker right after it. They are on a
    body of its own component, unless they name another body."""
    if getattr(extrude, "parentComponent", None) is None:
        extrude.parentComponent = _component(HOME)
    for face in (*ends, *starts):
        face = getattr(face, "nativeObject", None) or face
        if not hasattr(face, "body"):
            face.body = NS(parentComponent=_component(HOME))

    def only_after(faces):
        return property(lambda self: list(faces) if design.timeline.markerPosition == 2 else [])

    class Made(NS):
        endFaces, startFaces = only_after(ends), only_after(starts)

    made = Made(**vars(extrude))
    design.timeline.item(1).entity.__dict__.update(_feature=made, _owner=made)
    return made


def _design(ends=(), starts=(), definition=None):
    """The box, extruded to an object that Fusion doesn't give, with these faces once it is made."""
    # A later step, so that "right after the extrude" isn't the end of the timeline.
    design, _ = box_design([fakes.timeline_object(fakes.box_sketch("sk2"), "Sketch2")])
    extrude = design.timeline.item(1).entity._feature
    extrude.profile.areaProperties = lambda *args: NS(area=12.0, centroid=pt(2.0, 1.5))
    extrude.extentDefinition = definition or obj(ENTRY, entity=None, offset=fakes.param(0.0))
    extrude = _made_faces(design, extrude, ends, starts)
    return design, extrude


def _entry(design):
    marker = design.timeline.markerPosition
    model = extract_design(fakes.fake_app(), design)
    assert design.timeline.markerPosition == marker
    validate(model)
    return model["timeline"][1]


def test_a_target_that_is_there_only_before_the_step_is_read_there():
    design, extrude = _design()
    plane = obj("ConstructionPlane", geometry=NS(origin=pt(0, 0, 2), normal=pt(0, 0, 1)))

    class UsedUpLater:
        objectType = "adsk::fusion::" + ENTRY
        offset = fakes.param(0.5)

        @property
        def entity(self):
            return plane if design.timeline.markerPosition == 1 else None

    extrude.extentDefinition = UsedUpLater()
    assert _entry(design)["extent"] == {"type": "distance", "distance_mm": 25, "direction": "positive"}


@pytest.mark.parametrize("z,direction", [(2.5, "positive"), (-2.5, "negative")])
def test_a_flat_end_over_the_whole_profile_proves_the_distance(z, direction):
    design, _ = _design([_end(z)])
    model = extract_design(fakes.fake_app(), design)
    assert model["timeline"][1]["extent"] == {"type": "distance", "distance_mm": 25, "direction": direction}
    assert "_object_end" not in model["timeline"][1]
    assert any("exported as a distance" in warning for warning in model["warnings"])
    assert design.timeline.markerPosition == 3
    validate(model)


def test_the_end_faces_already_hold_the_target_offset_and_start_from_the_start_offset():
    design, extrude = _design([_end(2.5)], definition=obj(ENTRY, entity=None, offset=fakes.param(0.3)))
    extrude.startExtent = obj("OffsetStartDefinition", offset=fakes.param(0.4))
    entry = _entry(design)
    assert entry["extent"]["distance_mm"] == 21
    assert entry["start_offset_mm"] == 4


def test_two_pieces_of_one_flat_end_count_together():
    design, _ = _design([_end(2, 6.0, (1.0, 1.5)), _end(2, 6.0, (3.0, 1.5))])
    assert _entry(design)["extent"]["distance_mm"] == 20


def test_the_middle_of_a_sketch_profile_is_taken_into_the_model():
    # The sketch stands on XZ, away from the origin: its x is the model's x, its y is down.
    end = _face((0, 4.5, 0), (0, 1, 0), (3, 4.5, 1.5), low=(1, 4.5, 0), high=(5, 4.5, 3))
    design, extrude = _design([end])
    extrude.profile.parentSketch.transform = fakes.transform((1, 2, 3), (1, 0, 0), (0, 0, -1), (0, 1, 0))
    assert _entry(design)["extent"] == {"type": "distance", "distance_mm": 25, "direction": "positive"}


def test_a_face_profile_is_measured_by_its_own_area_and_centroid():
    face = obj("BRepFace", geometry=obj("Plane", origin=pt(0, 0, 1), normal=pt(0, 0, 1)), area=12.0,
               centroid=pt(2, 1.5, 1))
    proof = object_end.before([face], None, None, 0.0)
    assert (proof["area"], proof["middle"]) == (12.0, [2, 1.5, 1])
    face = _end(3)
    face.body = NS(parentComponent=_component(HOME))
    feature = NS(endFaces=[face], parentComponent=_component(HOME))
    entry = {}
    object_end.fill(feature, entry, proof)
    assert entry["extent"] == {"type": "distance", "distance_mm": 20, "direction": "positive"}


def _cut(ends, operation=1):
    """A cut or intersect of a block, up to the underside of a plate that is still there then."""
    design, extrude = _design(ends)
    block = fakes.fake_body("Block", 12.0, 38.0, (2.0, 1.5, 0.5))
    plate = fakes.fake_body("Plate", 12.0, 38.0, (2.0, 1.5, 2.5))
    block.faces, plate.faces = [_end(0), _end(3)], [_end(2, low=(-1, -1), high=(5, 4))]
    extrude.operation, extrude.participantBodies = operation, [block]
    extrude.parentComponent = _component(HOME, [block, plate])
    return design


@pytest.mark.parametrize("operation", [1, 2])
def test_a_cut_up_to_a_plate_that_is_still_there_is_measured(operation):
    # Fusion 2707 gives only the new face, also when the extrude crosses a cavity on its way.
    assert _entry(_cut([_end(2, normal=(0, 0, -1))], operation))["extent"]["distance_mm"] == 20


@pytest.mark.parametrize("operation", [1, 2])
@pytest.mark.parametrize("ends, reason", [
    ([], "no end face to measure"),  # what Fusion 2707 gives for an end inside a cavity
    ([_end(2, area=7.0, middle=(1.2, 1.5))], "don't match the profile"),  # partly inside one
    ([_end(2, area=20.0, middle=(3.0, 1.5))], "don't match the profile"),  # one face with a ledge
])
def test_a_cut_whose_end_is_not_the_whole_profile_is_refused(operation, ends, reason):
    assert reason in _entry(_cut(ends, operation))["reason"]


def test_an_end_face_of_a_component_is_read_in_its_own_space():
    face = _end(2)
    placed = obj("BRepFace", assemblyContext=NS(name="Lid:1"), nativeObject=face,
                 geometry=obj("Plane", origin=pt(0, 0, 9), normal=pt(0, 0, 1)), area=12.0,
                 centroid=pt(7, 1.5, 9))
    design, _ = _design([placed])
    assert _entry(design)["extent"]["distance_mm"] == 20


def test_an_end_in_another_component_is_refused():
    # The other component stands 1 cm up, so its own space puts the end at 5 mm, not at 15.
    face = _end(0.5)
    face.body = NS(parentComponent=_component("lid"))
    placed = obj("BRepFace", assemblyContext=NS(name="Lid:1"), nativeObject=face,
                 geometry=obj("Plane", origin=pt(0, 0, 1.5), normal=pt(0, 0, 1)), area=12.0,
                 centroid=pt(2, 1.5, 1.5))
    design, _ = _design([placed])
    assert "a body of another component" in _entry(design)["reason"]


@pytest.mark.parametrize("side", [0, 1])
def test_one_of_two_sides_ends_at_the_lost_object(side):
    up, down = (2.5, -0.7) if side == 0 else (0.7, -2.5)
    design, extrude = _design([_end(up)], [_end(down)])
    extrude.hasTwoExtents = True
    sides = [obj("DistanceExtentDefinition", distance=fakes.param(0.7)) for _ in range(2)]
    sides[side] = obj(ENTRY, entity=None, offset=fakes.param(0.0))
    extrude.extentOne, extrude.extentTwo = sides
    entry = _entry(design)
    assert entry["extent"] == {"type": "two_sides", "distance_mm": 25 if side == 0 else 7,
                               "distance2_mm": 25 if side == 1 else 7}


@pytest.mark.parametrize("side,ends,starts", [
    (0, [_end(0.7)], [_end(-2.5)]),  # the sides run the other way round
    (1, [_end(2.5)], [_end(-0.7)]),
    (0, [_end(2.5)], [_end(-0.9)]),  # the other side isn't at its distance
    (0, [_end(0.7)], []),  # one lone end, at the other side's distance
    (0, [_end(2.5)], [_end(0)]),
])
def test_two_sides_whose_faces_do_not_fit_are_refused(side, ends, starts):
    design, extrude = _design(ends, starts)
    extrude.hasTwoExtents = True
    sides = [obj("DistanceExtentDefinition", distance=fakes.param(0.7)) for _ in range(2)]
    sides[side] = obj(ENTRY, entity=None, offset=fakes.param(0.0))
    extrude.extentOne, extrude.extentTwo = sides
    entry = _entry(design)
    assert entry["kind"] == "unsupported"
    assert "which side is which" in entry["reason"]


@pytest.mark.parametrize("ends,reason", [
    ([], "no end face to measure"),
    ([_end(2, normal=(0, 0.6, 0.8))], "slanted or curved face"),
    ([_end(2, kind="Cylinder")], "slanted or curved face"),
    ([_end(2, 6.0), _end(3, 6.0)], "doesn't end at one height"),
    ([_end(2, 7.0)], "don't match the profile"),
    ([_end(2, 20.0)], "don't match the profile"),
    ([_end(2, middle=(2.5, 1.5))], "don't match the profile"),
    ([_end(0)], "doesn't end at one height"),
])
def test_an_end_that_proves_nothing_is_refused(ends, reason):
    entry = _entry(_design(ends)[0])
    assert entry["kind"] == "unsupported"
    assert "target entity is unavailable" in entry["reason"]
    assert reason in entry["reason"]


def test_end_faces_that_fusion_cannot_give_are_refused_and_the_marker_goes_back():
    class Broken:
        @property
        def geometry(self):
            raise RuntimeError("2 : InternalValidationError")

    entry = _entry(_design([Broken()])[0])
    assert "end faces of the extrude can't be read" in entry["reason"]


def test_a_tapered_extrude_is_not_measured_from_its_end():
    design, extrude = _design([_end(2)])
    extrude.taperAngle = fakes.param(0.1)
    assert "without taper" in _entry(design)["reason"]


def test_a_linked_design_says_that_its_timeline_is_not_rolled():
    design, extrude = _design([_end(2)])
    ctx = Context()
    ctx.design = design
    ctx.read_only = True
    sketch = extrude.profile.parentSketch
    ctx.sketch_entries["t1"] = extract_sketch(sketch, "t1", "Sketch1", False, ctx)
    with pytest.raises(features.Unsupported, match="linked design's timeline isn't rolled back"):
        features.extract_extrude(extrude, "t2", "Extrude1", False, ctx)


def test_a_sketch_moved_from_another_component_is_refused():
    profile = features._MovedProfile.__new__(features._MovedProfile)
    with pytest.raises(features.Unsupported, match="another component"):
        object_end.before([profile], None, None, 0.0)


def _face_profile(x=0.0, area=12.0):
    return obj("BRepFace", geometry=obj("Plane", origin=pt(0, 0, 0), normal=pt(0, 0, 1)), area=area,
               centroid=pt(x, 0, 0))


def test_several_profiles_have_the_middle_of_their_common_area():
    proof = object_end.before([_face_profile(0, 2.0), _face_profile(4, 6.0)], None, None, 1.5)
    assert (proof["area"], proof["middle"], proof["start_offset_mm"]) == (8.0, [3, 0, 0], 1.5)


@pytest.mark.parametrize("profiles", [[_face_profile(area=0.0)], [NS()], []])
def test_a_profile_that_cannot_be_measured_is_refused(profiles):
    with pytest.raises(features.Unsupported, match="its profile can't be measured"):
        object_end.before(profiles, None, None, 0.0)


@pytest.mark.parametrize("known", [0.0, -5.0])
def test_a_second_side_that_does_not_go_the_other_way_is_refused(known):
    with pytest.raises(features.Unsupported, match="its other side doesn't go the opposite way"):
        object_end.before([_face_profile()], 0, known, 0.0)


@pytest.mark.parametrize("body,why", [
    (NS(parentComponent=None), "a body of another component"),
    (NS(), "the end faces of the extrude can't be read"),
])
def test_an_end_face_whose_component_is_unknown_is_refused(body, why):
    face = _end(2)
    face.body = body
    proof = object_end.before([_face_profile()], None, None, 0.0)
    entry = {}
    with pytest.raises(features.Unsupported, match=why):
        object_end.fill(NS(endFaces=[face], parentComponent=_component(HOME)), entry, proof)
    assert entry == {}


@pytest.mark.parametrize("face,height", [
    (_end(2), 20), (_end(2, normal=(0, 0, -1)), 20), (_end(-1), -10),
    (_end(2, normal=(0, 0.6, 0.8)), None), (_end(2, kind="Cylinder"), None),
])
def test_the_height_of_an_end_is_measured_only_on_a_face_parallel_to_the_sketch(face, height):
    assert object_end._flat_height(face, [0, 0, 0], [0, 0, 1]) == height
