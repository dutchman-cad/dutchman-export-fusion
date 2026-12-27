"""Extrudes whose ends or tapers only the finished shape proves, such as one to an object that is used up."""

import math

import pytest

from extract import extract_design, extrude_ends, extrude_taper, features, object_end, through_side
from extract.common import Context
from extract.sketch import extract_sketch

import fakes
from fakes import NS, obj, pt
from test_extract import _ray_setup, box_design, flat_face, validate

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
    assert "Fusion does not give the object it ends at" in entry["reason"]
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


# Ends that need more than one plain distance, and tapers that the finished walls have to prove.

SLOPE = 0.2  # tan of the taper, so 5 mm along the extrude move a wall by 1 mm


def _angle(slope):
    return math.degrees(math.atan(slope))


def _outlined(extrude):
    """Give the box's profile the outline of 4 x 3 cm that Fusion states for its curves."""
    for piece, line in zip(extrude.profile.profileLoops[0].profileCurves, fakes.rectangle(0, 0, 4, 3)):
        ends = [line.startPoint, line.endPoint]
        line.evaluator = NS(getParameterExtents=lambda: (True, 0, 1),
                            getStrokes=lambda *args, ends=ends: (True, ends))
        piece.geometry = line
    return extrude.profile


def _walls(grow, *heights):
    """The four side faces of the box between heights in cm; `grow(z)` is how far each has moved out."""
    def corners(z):
        g = grow(z)
        return [(-g, -g, z), (4 + g, -g, z), (4 + g, 3 + g, z), (-g, 3 + g, z)]
    low, high = corners(heights[0]), corners(heights[-1])
    faces = []
    for n in range(4):
        found = [low[n], low[(n + 1) % 4], high[n], high[(n + 1) % 4]]
        middle = [sum(p[k] for p in found) / 4 for k in range(3)]
        faces.append(obj("BRepFace", pointOnFace=pt(*middle), vertices=[NS(geometry=pt(*p)) for p in found],
                         body=NS(parentComponent=_component(HOME))))
    return faces


def _tapered(walls, tapers, first=None, second=None, **changes):
    """The model of the box, extruded to two sides with tapers, whose finished side faces are `walls`."""
    design, _ = box_design()
    extrude = design.timeline.item(1).entity
    _outlined(extrude).areaProperties = lambda *args: NS(area=12.0, centroid=pt(2.0, 1.5))
    extrude.parentComponent, extrude.sideFaces = _component(HOME), walls
    extrude.hasTwoExtents = True
    extrude.extentOne, extrude.extentTwo = (
        obj("ThroughAllExtentDefinition") if d is None else obj("DistanceExtentDefinition", distance=fakes.param(d))
        for d in (first, second))
    extrude.taperAngleOne, extrude.taperAngleTwo = (fakes.param(math.atan(t)) for t in tapers)
    vars(extrude._feature).update(changes)
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model


def _volume(row, entry):
    """The volume in mm3 of a rectangle that grows along the extrude. Its area is a square function of the
    height, so the areas of both ends and of the middle give it exactly."""
    xs = [p[0] for line in row["lines"] for p in (line["start"], line["end"])]
    ys = [p[1] for line in row["lines"] for p in (line["start"], line["end"])]
    length, slope = entry["extent"]["distance_mm"], math.tan(math.radians(entry["taper_deg"]))
    areas = [(max(xs) - min(xs) + 2 * g) * (max(ys) - min(ys) + 2 * g)
             for g in (0, slope * length / 2, slope * length)]
    return length / 6 * (areas[0] + 4 * areas[1] + areas[2])


def test_a_taper_with_a_negative_side_starts_from_the_outline_at_its_start():
    # From 5 to 15 mm above the sketch, drafted from the sketch: 42 x 32 mm at the start, 44 x 34 in the
    # middle, 46 x 36 at the end. 10 / 6 * (1344 + 4 * 1496 + 1656) = 14973.33 mm3.
    model = _tapered(_walls(lambda z: SLOPE * z, .5, 1.5), (SLOPE, 0), 1.5, -.5)
    _sketch, section, entry = model["timeline"]
    assert entry["extent"] == {"type": "distance", "distance_mm": pytest.approx(10), "direction": "positive"}
    assert (entry["start_offset_mm"], entry["taper_deg"]) == (pytest.approx(5), pytest.approx(_angle(SLOPE)))
    assert entry["sketch"] == section["id"] and "taper2_deg" not in entry
    assert [line["start"] for line in section["lines"]] == [pytest.approx(p) for p in (
        (-1, -1), (41, -1), (41, 31), (-1, 31))]
    assert _volume(section, entry) == pytest.approx(14973.3333)
    assert any("doesn't follow the sketch" in warning for warning in model["warnings"])


def test_a_taper_that_starts_where_the_extrude_starts_keeps_the_sketch():
    # The same walls, but each drafted from 5 mm: 40 x 30, 42 x 32, 44 x 34. 10 / 6 * (1200 + 5376 + 1496).
    model = _tapered(_walls(lambda z: SLOPE * (z - .5), .5, 1.5), (SLOPE, 0), 1.5, -.5)
    sketch, entry = model["timeline"]
    assert (entry["sketch"], entry["start_offset_mm"]) == (sketch["id"], pytest.approx(5))
    assert _volume(sketch, entry) == pytest.approx(13453.3333)


def test_a_taper_with_a_side_at_zero_goes_the_other_way_from_the_sketch():
    # 12 mm down: 40 x 30, 42.4 x 32.4, 44.8 x 34.8. 2 * (1200 + 4 * 1373.76 + 1559.04) = 16508.16 mm3.
    model = _tapered(_walls(lambda z: -SLOPE * z, -1.2, 0), (SLOPE, 0), -1.2, 0)
    sketch, entry = model["timeline"]
    assert entry["extent"] == {"type": "distance", "distance_mm": pytest.approx(12), "direction": "negative"}
    assert entry["start_offset_mm"] == pytest.approx(0)
    assert _volume(sketch, entry) == pytest.approx(16508.16)


def test_two_negative_sides_with_tapers_take_each_taper_from_the_walls():
    # -15 and -5 run from -15 to 5 mm. The walls show that the first taper went down with its side.
    model = _tapered(_walls(lambda z: .1 * z if z > 0 else -.2 * z, 0, .5)
                     + _walls(lambda z: .1 * z if z > 0 else -.2 * z, -1.5, 0), (.2, .1), -1.5, -.5)
    entry = model["timeline"][-1]
    assert entry["extent"] == {"type": "two_sides", "distance_mm": pytest.approx(5),
                               "distance2_mm": pytest.approx(15)}
    assert (entry["taper_deg"], entry["taper2_deg"]) == (pytest.approx(_angle(.1)), pytest.approx(_angle(.2)))


@pytest.mark.parametrize("walls, reason", [
    (_walls(lambda z: .3 * z, .5, 1.5), "don't lie where any of its tapers"),
    (_walls(lambda z: SLOPE * z, 0, 1.5), "outside of its two ends"),
    # At 10 mm, 0.1 from the sketch and 0.2 from the start at 5 mm have both moved the walls by 1 mm.
    (_walls(lambda z: .1 * z, 1, 1), "don't show how it is drafted"),
    ([], "no side faces"),
])
def test_walls_that_do_not_prove_a_taper_are_refused(walls, reason):
    entry = _tapered(walls, (SLOPE, .1), 1.5, -.5)["timeline"][-1]
    assert entry["kind"] == "unsupported" and reason in entry["reason"]


def _through_cut(walls, tapers):
    block = fakes.fake_body("Block", 12.0, 38.0, (2.0, 1.5, 0.5))
    block.faces, block.boundingBox = [_end(-3), _end(2)], NS(minPoint=pt(-9, -9, -3), maxPoint=pt(9, 9, 2))
    return _tapered(walls, tapers, operation=1, participantBodies=[block],
                    parentComponent=_component(HOME, [block]))["timeline"][-1]


def test_a_cut_through_all_both_ways_keeps_both_tapers():
    # The block reaches from -30 to 20 mm, so 21 and 31 mm go through it whatever its last faces are.
    entry = _through_cut(_walls(lambda z: .1 * z, 0, 2) + _walls(lambda z: -.2 * z, -3, 0), (.1, .2))
    assert entry["extent"] == {"type": "two_sides", "distance_mm": pytest.approx(21),
                               "distance2_mm": pytest.approx(31)}
    assert (entry["taper_deg"], entry["taper2_deg"]) == (pytest.approx(_angle(.1)), pytest.approx(_angle(.2)))


def test_a_tapered_cut_that_closes_before_it_is_through_is_refused():
    # The walls close 15 mm away from the sketch, half of the way through the block.
    entry = _through_cut(_walls(lambda z: -.1 * z, 0, 2) + _walls(lambda z: 1.0 * z, -1.4, 0), (-.1, -1.0))
    assert "closes" in entry["reason"]


def _region(*loops):
    return [(outer, extrude_taper._loop([dict(piece) for piece in pieces], outer)) for outer, pieces in loops]


def _box_loop(w, h):
    corners = [(0, 0), (w, 0), (w, h), (0, h)]
    return [{"a": a, "b": b} for a, b in zip(corners, corners[1:] + corners[:1])]


def test_an_outline_grows_by_the_same_amount_everywhere():
    plate = _region((True, _box_loop(40, 30)), (False, [{"center": (20, 15), "radius": 5}]))
    assert extrude_taper.area(plate) == pytest.approx(1200 - 25 * math.pi)
    # The plate grows by 1 mm on every side, also into its hole.
    assert extrude_taper.area(extrude_taper.grown(plate, 1)) == pytest.approx(42 * 32 - 16 * math.pi)
    assert extrude_taper.area(extrude_taper.grown(plate, -2)) == pytest.approx(36 * 26 - 49 * math.pi)
    for amount in (5, -15):  # the hole closes, then the plate itself
        with pytest.raises(features.Unsupported, match="closes"):
            extrude_taper.grown(plate, amount)


@pytest.mark.parametrize("backward", [False, True])
def test_a_corner_between_an_arc_and_a_line_is_where_the_moved_curves_meet(backward):
    half = [{"center": (0, 0), "radius": 10, "a": (10, 0), "b": (-10, 0), "turn": 1}, {"a": (-10, 0), "b": (10, 0)}]
    if backward:
        half = [extrude_taper._turned_round(piece) for piece in half]
    region = _region((True, half))
    assert extrude_taper.area(region) == pytest.approx(50 * math.pi)
    # The part of a circle of radius 11 above y = -1.
    more = 121 * math.pi / 2 + math.sqrt(120) + 121 * math.asin(1 / 11)
    assert extrude_taper.area(extrude_taper.grown(region, 1)) == pytest.approx(more)


def test_an_outline_that_crosses_itself_is_refused():
    # Two 10 mm posts 1 mm apart, joined by a bridge: 1 mm more on every side closes the gap.
    corners = [(0, 0), (21, 0), (21, 20), (11, 20), (11, 5), (10, 5), (10, 20), (0, 20)]
    region = _region((True, [{"a": a, "b": b} for a, b in zip(corners, corners[1:] + corners[:1])]))
    with pytest.raises(features.Unsupported):
        extrude_taper._check_simple(extrude_taper.grown(region, 1))


def test_a_taper_of_a_spline_outline_is_refused_by_name():
    profile = NS(profileLoops=[NS(isOuter=True, profileCurves=[NS(geometry=fakes.nurbs())])])
    with pytest.raises(features.Unsupported, match="NurbsCurve3D"):
        extrude_taper.region_of(profile, None, None)


@pytest.mark.parametrize("ends, starts, fits", [
    ([_end(-.5)], [_end(-1.5)], True), ([_end(-.5)], [_end(0)], False), ([_end(-.5)], [], False)])
def test_an_object_behind_its_side_needs_both_ends_at_their_heights(ends, starts, fits):
    design, extrude = _design(ends, starts)
    extrude.hasTwoExtents = True
    extrude.extentOne = obj(ENTRY, entity=obj("ConstructionPlane", geometry=NS(origin=pt(0, 0, -.5),
                                                                              normal=pt(0, 0, 1))))
    extrude.extentTwo = obj("DistanceExtentDefinition", distance=fakes.param(1.5))
    entry = _entry(design)
    if fits:  # from -15 to -5 mm: 40 * 30 * 10 = 12000 mm3
        assert entry["extent"] == {"type": "distance", "distance_mm": pytest.approx(10), "direction": "positive"}
        assert entry["start_offset_mm"] == pytest.approx(-15)
    else:
        assert "opposite its stated side" in entry["reason"]


@pytest.mark.parametrize("z", [1.5, 2.5])
def test_an_offset_from_a_vertex_is_read_from_the_end_face(z):
    vertex = obj("BRepVertex", geometry=pt(1, 1, 2))
    design, _ = _design([_end(z)], definition=obj(ENTRY, entity=vertex, offset=fakes.param(.5)))
    assert _entry(design)["extent"] == {"type": "distance", "distance_mm": z * 10, "direction": "positive"}


def _two_ends(one, two, profile, operation=3, **changes):
    feature = NS(extentOne=one, extentTwo=two, operation=operation, **changes)
    return extrude_ends.two_ends(feature, NS(), profile, 0.0, False, False)


def _distance(value):
    return obj("DistanceExtentDefinition", distance=fakes.param(value))


@pytest.mark.parametrize("side", [0, 1])
def test_a_curved_end_and_a_distance_become_an_object_with_a_second_side(monkeypatch, side):
    height = 2 if side == 0 else -2
    _body, faces, profile, _calls = _ray_setup(monkeypatch, [2, -2])
    faces[height].geometry = obj("Cylinder")
    sides = [_distance(.7), _distance(.7)]
    sides[side] = obj(ENTRY, entity=faces[height])
    # Each side only looks its own way, so the face on the other side doesn't matter.
    assert _two_ends(*sides, profile) == (
        {"type": "to_entity", "point_mm": [20, 20, height * 10], "extend_to_face": False, "distance2_mm": 7},
        None, None, False, side == 1)
    sides[1 - side] = _distance(-.7)
    with pytest.raises(features.Unsupported, match="doesn't go the opposite way"):
        _two_ends(*sides, profile)


def test_two_curved_ends_are_refused(monkeypatch):
    _body, faces, profile, _calls = _ray_setup(monkeypatch, [2, -2])
    for face in faces.values():
        face.geometry = obj("Sphere")
    with pytest.raises(features.Unsupported, match="only one side"):
        _two_ends(*(obj(ENTRY, entity=faces[z]) for z in (2, -2)), profile)


def test_a_cut_through_all_on_one_side_runs_past_its_bodies():
    block = NS(name="Block", boundingBox=NS(minPoint=pt(-1, -1, -3), maxPoint=pt(1, 1, 2)))
    through, profile = obj("ThroughAllExtentDefinition"), fakes.profile_for(fakes.box_sketch())
    found = _two_ends(through, _distance(.5), profile, 1, participantBodies=[block])
    assert found == (None, (21, 5), None, False, False)
    assert _two_ends(_distance(.5), through, profile, 1, participantBodies=[block])[1] == (5, 31)
    # A second side that goes along is settled by the finished step, unless nothing lies beyond its end.
    assert _two_ends(through, _distance(-.5), profile, 1, participantBodies=[block]) == (
        None, (21, -5), None, False, False)
    with pytest.raises(features.Unsupported, match="goes the same way"):
        _two_ends(through, _distance(-2.5), profile, 1, participantBodies=[block])
    linked = NS(extentOne=through, extentTwo=_distance(-.5), operation=1,
                parentComponent=_component(HOME, [block]))
    with pytest.raises(features.Unsupported, match="goes the same way"):
        extrude_ends.two_ends(linked, NS(), profile, 0.0, False, True)


def _straight(*stretches):
    """The side faces of the box's profile, cut straight between these pairs of heights in cm."""
    return [face for low, high in stretches for face in _walls(lambda z: 0, low, high)]


def _halfway(monkeypatch, gone, faces, solid=lambda z: abs(z) < 2, had=(), **changes):
    """The entry of a through-all from a sketch halfway up a block, which reaches from -20 to 20 mm.

    `solid` says at which heights in cm the block has material inside the profile, `gone` where the step
    takes it away, and `faces` are the side faces that it leaves. `had` are the block's faces before."""
    design, _ = box_design()
    extrude = design.timeline.item(1).entity._feature
    _outlined(extrude).areaProperties = lambda *args: NS(area=12.0, centroid=pt(2.0, 1.5))
    ctx, home, done = Context(), _component(HOME), []
    ctx.design = design
    ctx.sketch_entries["t1"] = extract_sketch(extrude.profile.parentSketch, "t1", "Sketch1", False, ctx)
    _ray_setup(monkeypatch, [])
    block = NS(name="Block", parentComponent=home, boundingBox=NS(minPoint=pt(-1, -1, -2), maxPoint=pt(5, 4, 2)),
               faces=list(had), pointContainment=lambda p: 0 if solid(p.z) and not (done and gone(p.z)) else 2)
    home.bRepBodies = [block]
    vars(extrude).update({"operation": 1, "extentDefinition": obj("ThroughAllExtentDefinition"),
                          "participantBodies": [block], "parentComponent": home, "sideFaces": faces, **changes})
    entry = features.extract_extrude(extrude, "t2", "Cut", False, ctx)
    side, start = entry.pop("_through_side", None), entry.pop("_through_start", None)
    done.append(True)
    if side:
        through_side.settle(extrude, entry, side, ctx)
    if start:
        through_side.settle_start(extrude, entry, start, ctx)
    return entry


AHEAD = {"type": "distance", "distance_mm": pytest.approx(21), "direction": "positive"}
BACK = {"type": "distance", "distance_mm": pytest.approx(21), "direction": "negative"}
BOTH = {"type": "two_sides", "distance_mm": pytest.approx(21), "distance2_mm": pytest.approx(21)}


@pytest.mark.parametrize("gone, stretches, extent", [
    (lambda z: z > 0, [(0, 2)], AHEAD), (lambda z: z < 0, [(-2, 0)], BACK), (lambda z: True, [(-2, 2)], BOTH)])
def test_a_cut_through_all_without_a_side_goes_where_the_finished_step_shows(monkeypatch, gone, stretches, extent):
    entry = _halfway(monkeypatch, gone, _straight(*stretches))
    assert entry["extent"] == extent
    assert entry.get("taper2_deg") == (0.0 if extent is BOTH else None)


def test_a_pocket_on_the_other_side_leaves_the_way_open_to_the_faces(monkeypatch):
    # Under the profile nothing is left to cut. The block around the pocket still reaches down to -20 mm.
    entry = _halfway(monkeypatch, lambda z: z > 0, _straight((0, 2)), solid=lambda z: 0 < z < 2)
    assert entry["extent"] == AHEAD


def test_a_body_that_the_cut_does_not_work_on_does_not_count(monkeypatch):
    # Another body overlaps the block from 10 to 20 mm, and stays when the block is cut there.
    other = NS(name="Other", pointContainment=lambda p: 0 if 1 < p.z < 2 else 2)
    own = through_side._bodies
    monkeypatch.setattr(through_side, "_bodies", lambda feature, ctx: [*own(feature, ctx), other])
    assert _halfway(monkeypatch, lambda z: z > 0, _straight((0, 2)))["extent"] == AHEAD


def _on_surface(faces):
    """Give the walls of `_straight` the planes that they lie on."""
    for n, face in enumerate(faces):
        normal = [(0, 1, 0), (-1, 0, 0), (0, -1, 0), (1, 0, 0)][n % 4]
        face.geometry, face.area = obj("Plane", origin=face.pointOnFace, normal=pt(*normal)), 4.0
        face.evaluator = NS(getNormalAtPoint=lambda point, normal=normal: (True, pt(*normal)))
        corners = [vertex.geometry for vertex in face.vertices]
        face.boundingBox = NS(**{name: pt(*(pick(getattr(p, axis) for p in corners) for axis in "xyz"))
                                 for name, pick in (("minPoint", min), ("maxPoint", max))})
    return faces


def test_faces_on_both_sides_have_to_belong_together(monkeypatch):
    # A slot from -5 to 5 mm lies across the sketch, so no wall crosses its plane.
    def solid(z):
        return .5 < abs(z) < 2
    stretches = (.5, 2), (-2, -.5)
    assert _halfway(monkeypatch, lambda z: True, _on_surface(_straight(*stretches)), solid)["extent"] == BOTH
    apart = _on_surface(_straight(*stretches))
    del apart[1:4], apart[2:]  # a wall at y = 0 ahead and one at x = 4 behind
    apart[1].geometry.normal = pt(1, 0, 0)
    apart[1].pointOnFace = pt(4, 1.5, -1)
    apart[1].evaluator = NS(getNormalAtPoint=lambda point: (True, pt(1, 0, 0)))
    with pytest.raises(features.Unsupported, match="don't belong together"):
        _halfway(monkeypatch, lambda z: True, apart, solid)


@pytest.mark.parametrize("gone, faces, reason", [
    (lambda z: z > 0, [], "leaves no side faces"),
    (lambda z: z < 0, _straight((0, 2)), "side faces show ahead, but the points inside its profile show back"),
    (lambda z: True, _straight((0, 2)), "side faces show ahead, but the points inside its profile show both ways"),
    (lambda z: z > 0, _straight((-2, 2)), "side faces show both ways, but the points inside its profile show ahead"),
    (lambda z: z > 1, _straight((0, 2)), "only a part of the material"),
    (lambda z: False, _straight((0, 2)), "no point inside its profile")])
def test_a_way_that_is_not_proven_twice_is_refused(monkeypatch, gone, faces, reason):
    with pytest.raises(features.Unsupported, match=reason):
        _halfway(monkeypatch, gone, faces)


def test_a_stated_side_is_taken_without_a_proof(monkeypatch):
    entry = _halfway(monkeypatch, lambda z: z > 0, [],
                     extentDefinition=obj("ThroughAllExtentDefinition", isFlipDirection=True))
    assert entry["extent"] == BACK


def test_a_suppressed_or_linked_cut_without_a_side_stays_refused():
    block = NS(name="Block", boundingBox=NS(minPoint=pt(-1, -1, -2), maxPoint=pt(5, 4, 2)))
    for suppressed, read_only in ((True, False), (False, True)):
        design, _ = box_design()
        extrude = design.timeline.item(1).entity._feature
        vars(extrude).update(operation=1, extentDefinition=obj("ThroughAllExtentDefinition"),
                             participantBodies=[block], parentComponent=_component(HOME, [block]))
        ctx = Context()
        ctx.design, ctx.read_only = design, read_only
        ctx.sketch_entries["t1"] = extract_sketch(extrude.profile.parentSketch, "t1", "Sketch1", False, ctx)
        with pytest.raises(features.Unsupported, match="no stated side$"):
            features.extract_extrude(extrude, "t2", "Cut", suppressed, ctx)


@pytest.mark.parametrize("gone, stretch, direction", [
    (lambda z: z < 0, (0, 2), "positive"), (lambda z: z > 0, (-2, 0), "negative"),
    (lambda z: False, (-2, 2), "symmetric"),
    # The faces and the points disagree here, so the way stays as it was read before.
    (lambda z: z < 0, (-2, 0), "positive")])
def test_an_intersect_through_all_without_a_side_keeps_what_is_left(monkeypatch, gone, stretch, direction):
    entry = _halfway(monkeypatch, gone, _straight(stretch), operation=2)
    assert entry["extent"] == {"type": "through_all", "direction": direction}


@pytest.mark.parametrize("side", [0, 1])
def test_a_through_all_can_go_the_other_way_from_the_end_of_its_second_side(monkeypatch, side):
    way = 1 if side == 0 else -1
    ends = [obj("ThroughAllExtentDefinition"), _distance(-.5)][::way]

    def cut(gone, **changes):
        return _halfway(monkeypatch, gone, _straight(sorted((way * -2, way * .5))), hasTwoExtents=True,
                        extentOne=ends[0], extentTwo=ends[1], **changes)

    entry = cut(lambda z: way * z < .5)
    # From 5 mm past the sketch, across it, to 1 mm past the block.
    assert entry["start_offset_mm"] == pytest.approx(0)
    assert entry["extent"] == {"type": "two_sides", "distance_mm": pytest.approx(5 if side == 0 else 21),
                               "distance2_mm": pytest.approx(21 if side == 0 else 5)}
    assert entry["taper2_deg"] == 0
    # The faces alone prove nothing when the points say something else.
    with pytest.raises(features.Unsupported, match="don't start where the other side ends"):
        cut(lambda z: way * z > .5)


def test_a_wall_that_goes_on_from_one_of_the_body_does_not_count(monkeypatch):
    # The cut runs from 5 mm down through the block. One of its walls is one face with an outer wall, 40 mm high.
    walls = _on_surface(_straight((-2, .5)))[:3] + _on_surface(_straight((-2, 2)))[3:]
    more = dict(hasTwoExtents=True, extentOne=_distance(-.5), extentTwo=obj("ThroughAllExtentDefinition"))
    with pytest.raises(features.Unsupported, match="don't start where the other side ends"):
        _halfway(monkeypatch, lambda z: z > -.5, walls, **more)
    walls = _on_surface(_straight((-.5, 2)))[:3] + _on_surface(_straight((-2, 2)))[3:]
    with pytest.raises(features.Unsupported, match="don't start where the other side ends"):
        _halfway(monkeypatch, lambda z: z > -.5, walls, **more)
    entry = _halfway(monkeypatch, lambda z: z > -.5, walls, had=_on_surface(_straight((-2, 2)))[3:], **more)
    assert entry["extent"] == {"type": "two_sides", "distance_mm": pytest.approx(21), "distance2_mm": pytest.approx(5)}


@pytest.mark.parametrize("side", [0, 1])
def test_a_second_side_that_goes_along_starts_where_the_faces_do(monkeypatch, side):
    way = 1 if side == 0 else -1
    ends = [obj("ThroughAllExtentDefinition"), _distance(-.5)][::way]

    def cut(gone, *stretch):
        return _halfway(monkeypatch, gone, _straight(sorted(way * z for z in stretch)), hasTwoExtents=True,
                        extentOne=ends[0], extentTwo=ends[1])

    entry = cut(lambda z: way * z > .5, .5, 2)
    # From 5 mm to 1 mm past the block: 16 mm.
    low = 5 if side == 0 else -21
    assert entry["start_offset_mm"] == pytest.approx(low)
    assert entry["extent"] == {"type": "distance", "distance_mm": pytest.approx(16), "direction": "positive"}
    with pytest.raises(features.Unsupported, match="don't start where the other side ends"):
        cut(lambda z: way * z > 0, 0, 2)
    with pytest.raises(features.Unsupported, match="don't show that it starts"):
        cut(lambda z: way * z > 0, .5, 2)


@pytest.mark.parametrize("inside, offset", [(lambda z: z < 2, 3), (lambda z: z > 2, -3)])
def test_the_outside_of_a_face_without_a_normal_is_where_its_solid_is_not(monkeypatch, inside, offset):
    body, faces, profile, _calls = _ray_setup(monkeypatch, [2])
    faces[2].evaluator = NS(getNormalAtPoint=lambda point: (False, None))
    body.pointContainment = lambda point: 0 if inside(point.z) else 2
    definition = obj(ENTRY, entity=body, offset=fakes.param(.3))
    assert features._extrude_to_entity(definition, profile, 0)["to_offset"] == pytest.approx(offset)
    body.pointContainment = lambda point: 2
    with pytest.raises(features.Unsupported, match="which side of the target face is outside"):
        features._extrude_to_entity(definition, profile, 0)


def test_an_offset_is_not_taken_where_the_face_runs_along_the_extrude(monkeypatch):
    body, faces, profile, _calls = _ray_setup(monkeypatch, [2])
    faces[2].evaluator = NS(getNormalAtPoint=lambda p: (True, pt(1, 0, 0) if (p.x, p.y) == (2, 2) else pt(0, 0, 1)))
    definition = obj(ENTRY, entity=body, offset=fakes.param(.3))
    found = features._extrude_to_entity(definition, profile, 0)
    assert found["to_offset"] == pytest.approx(3) and found["point_mm"][:2] != [20, 20]
    faces[2].evaluator = NS(getNormalAtPoint=lambda p: (True, pt(1, 0, 0)))
    with pytest.raises(features.Unsupported, match="runs along the extrude"):
        features._extrude_to_entity(definition, profile, 0)


@pytest.mark.parametrize("way", [1, -1])
def test_an_object_on_both_sides_is_taken_where_the_end_faces_are(monkeypatch, way):
    # The profile stands in the middle of a tube, so its wall is 20 mm away both ways.
    body, faces, profile, _calls = _ray_setup(monkeypatch, [2, -2])
    either = extrude_ends.either_way(obj(ENTRY, entity=body), profile, 0.0)
    end = obj("BRepFace", pointOnFace=pt(2, 2, 2 * way), body=NS(parentComponent=_component(HOME)),
              vertices=[NS(geometry=pt(x, 0, 1.9 * way)) for x in (0, 4)])
    feature, entry = NS(parentComponent=_component(HOME), endFaces=[end]), {}
    extrude_ends.settle_way(feature, entry, either)
    assert entry["extent"]["point_mm"] == [20, 20, 20 * way]
    end.vertices[0].geometry.z = -1.9 * way
    with pytest.raises(features.Unsupported, match="don't show which way"):
        extrude_ends.settle_way(feature, entry, either)


@pytest.mark.parametrize("level, kind, taken", [
    (.04, "Plane", "positive"), (-.04, "Plane", "negative"), (.03, "Plane", "negative"), (.04, "Cylinder", "negative")])
def test_a_text_goes_the_way_its_end_faces_lie(level, kind, taken):
    # Fusion states 0.4 mm down for letters that it cuts 0.4 mm up into a plate over the sketch.
    end = obj("BRepFace", geometry=obj(kind, origin=pt(5, 5, level), normal=pt(0, 0, -1)),
              body=NS(parentComponent=_component(HOME)))
    feature = NS(parentComponent=_component(HOME), endFaces=[end])
    entry = {"start_offset_mm": 0.0, "extent": {"type": "distance", "direction": "negative", "distance_mm": .4}}
    turned = extrude_ends.settle_text_side(feature, entry, ([0, 0, 0], [0, 0, 1]))
    assert turned == (taken == "positive")
    assert entry["extent"] == {"type": "distance", "direction": taken, "distance_mm": .4}
    feature.endFaces = []
    assert not extrude_ends.settle_text_side(feature, entry, ([0, 0, 0], [0, 0, 1]))


def _slope(lift=0.0, side=1):
    """A face on the plane z = 2 + lift + 0.75 y, in cm, with its solid below it (or above, for -1)."""
    normal = (0, -.6 * side, .8 * side)
    return obj("BRepFace", geometry=obj("Plane", origin=pt(0, 0, 2 + lift), normal=pt(*normal)), area=15.0,
               pointOnFace=pt(1, 1, 2.75 + lift), centroid=pt(2, 1.5, 3.125 + lift),
               boundingBox=NS(minPoint=pt(0, 0, 2 + lift), maxPoint=pt(4, 3, 4.25 + lift)),
               evaluator=NS(getNormalAtPoint=lambda point: (True, pt(*normal))),
               body=NS(parentComponent=_component(HOME)))


def _to_the_last_face(monkeypatch, lifts, ends, starts=None):
    """The extent of a join through all, below faces that rise like `_slope` at these lifts."""
    _body, _faces, _profile, _calls = _ray_setup(monkeypatch, [])
    before = {lift: _slope(lift) for lift in lifts}

    def find(origin, ray, kind, tolerance, visible_only, points):
        if ray.z < 0:
            return []
        points.extend(pt(origin.x, origin.y, 2 + lift + .75 * origin.y) for lift in before)
        return list(before.values())

    home = _component(HOME)
    home.findBRepUsingRay = find
    design, _ = box_design()
    profile = _outlined(design.timeline.item(1).entity)
    profile.areaProperties = lambda *args: NS(area=12.0, centroid=pt(2, 1.5))
    last = extrude_ends.last_faces(NS(parentComponent=home), [profile], 0.0)
    entry = {"extent": {"type": "through_all", "direction": "positive" if starts is None else "symmetric"},
             "taper_deg": 0.0, "start_offset_mm": 0.0}
    feature = NS(parentComponent=home, endFaces=ends, startFaces=starts or [])
    features.fill_through_all_end(feature, entry, ((0, 0, 0), (0, 0, 1)), last)
    return entry["extent"]


@pytest.mark.parametrize("side", [1, -1])
def test_added_material_through_all_ends_on_the_last_slanted_face(monkeypatch, side):
    extent = _to_the_last_face(monkeypatch, [-1, 0], [_slope(side=side)])
    assert extent == {"type": "to_entity", "point_mm": pytest.approx([20, 15, 31.25]), "extend_to_face": False}
    # Below a plane, a prism is as large as its height at the middle of the profile says: 37500 mm3.
    assert 40 * 30 * extent["point_mm"][2] == pytest.approx(37500)


def test_added_material_through_all_both_ways_may_have_one_slanted_end(monkeypatch):
    extent = _to_the_last_face(monkeypatch, [0], [_slope()], [flat_face(-1)])
    assert extent["type"] == "to_entity" and extent["distance2_mm"] == pytest.approx(10)


@pytest.mark.parametrize("lifts, ends, starts, reason", [
    ([0, 1], [_slope()], None, "isn't the last one"),
    ([], [_slope()], None, "isn't the last one"),
    ([0], [_slope(), flat_face(1)], None, "a part of it ends elsewhere"),
    ([0], [_slope(), _slope(1)], None, "more than one of them"),
    ([0], [_slope()], [flat_face(1)], "doesn't have one flat end"),
])
def test_an_unclear_end_through_all_is_refused(monkeypatch, lifts, ends, starts, reason):
    with pytest.raises(features.Unsupported, match=reason):
        _to_the_last_face(monkeypatch, lifts, ends, starts)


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
