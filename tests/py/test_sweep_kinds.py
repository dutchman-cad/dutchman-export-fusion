"""Sweeps with a twist, a taper, a guide rail, or a part of their path.

The profile is a square of 20 x 20 mm around the path, on XY, and the path runs 40 mm up Z, unless a
test says otherwise. The end faces are the ones worked out by hand for the shape the test names.
"""

import copy
import math

import pytest

from extract import extract_design
from extract.features import Unsupported
from extract.sweep_path import Path

import fakes
from fakes import NS, obj, pt
from test_extract import validate

HOME = NS(entityToken="home", name="home", bRepBodies=[])
XY = {"origin": [0, 0, 0], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}
SQUARE = [(10, 10), (-10, 10), (-10, -10), (10, -10)]


def _edge(a, b):
    """An edge by its two ends in mm."""
    at = lambda p: pt(*(v / 10 for v in p))
    return NS(startVertex=NS(geometry=at(a)), endVertex=NS(geometry=at(b)))


def _face(z, corners=SQUARE, area=400.0, middle=(0, 0)):
    ring = [(*c, z) for c in corners]
    return obj("BRepFace", area=area / 100, centroid=pt(middle[0] / 10, middle[1] / 10, z / 10),
               body=NS(parentComponent=HOME),
               edges=[_edge(a, b) for a, b in zip(ring, ring[1:] + ring[:1])])


def _turned(corners, degrees, size=1.0):
    cos, sin = math.cos(math.radians(degrees)) * size, math.sin(math.radians(degrees)) * size
    return [(x * cos - y * sin, x * sin + y * cos) for x, y in corners]


def _twisted_side(degrees, high):
    """The four edges of a square prism that turns by `degrees` over `high` mm."""
    def edge(corner):
        def at(t):
            (x, y), = _turned([corner], degrees * t)
            return True, pt(x / 10, y / 10, high * t / 10)
        return NS(evaluator=NS(getParameterExtents=lambda: (True, 0.0, 1.0), getPointAtParameter=at))
    return obj("BRepFace", edges=[edge(corner) for corner in SQUARE])


def _design(ends=(), sides=(), corners=SQUARE, path=(((0, 0), (0, 40)),), rail=None, middle=(0, 0), area=400.0,
            suppressed=False, **asked):
    points = [(x / 10, y / 10) for x, y in corners]
    profile = fakes.fake_sketch("outline", lines=[
        fakes.sketch_line(a, b, f"side{i}") for i, (a, b) in enumerate(zip(points, points[1:] + points[:1]))])
    # The XZ sketch's y axis runs down Z.
    draw = lambda a, b, token: fakes.sketch_line((a[0] / 10, -a[1] / 10), (b[0] / 10, -b[1] / 10), token)
    lines = [draw(a, b, f"path{i}") for i, (a, b) in enumerate(path)]
    guide = draw(*rail, "rail") if rail else None
    way = fakes.fake_sketch("way", lines=lines + ([guide] if guide else []), plane="XZ")
    for line in way.sketchCurves.sketchLines:
        line.parentSketch = way
    picked = fakes.profile_for(profile)
    picked.areaProperties = lambda *args: NS(area=area / 100, centroid=pt(middle[0] / 10, middle[1] / 10))
    feature = obj("SweepFeature", profile=picked, path=[NS(entity=line) for line in lines], orientation=1,
                  operation=3, parentComponent=HOME, startFaces=[_face(0)], endFaces=list(ends),
                  sideFaces=list(sides), **{key: fakes.param(value) for key, value in asked.items()})
    if guide:
        feature.guideRail = [NS(entity=guide)]
    return fakes.fake_design([fakes.timeline_object(profile, "Outline"), fakes.timeline_object(way, "Way"),
                              fakes.timeline_object(feature, "Sweep1", suppressed)])


def _export(*args, **kwargs):
    model = extract_design(fakes.fake_app(), _design(*args, **kwargs))
    validate(model)
    return model


def _refusal(*args, **kwargs):
    model = _export(*args, **kwargs)
    refused = [w for w in model["warnings"] if "SweepFeature skipped" in w]
    assert len(refused) == 1, model["warnings"]
    assert not any(row["kind"] == "sweep" for row in model["timeline"])
    return refused[0]


# A twist


@pytest.mark.parametrize("stated,shown", [(30, 30), (-30, -30), (30, -30)])
def test_the_end_face_shows_which_way_a_twist_turns(stated, shown):
    """Right-handed going up, a corner at (10, 10) goes to 10 (cos 30 - sin 30, sin 30 + cos 30) = (3.66,
    13.66). The volume stays 400 x 40 = 16000 mm3."""
    if shown == 30:
        assert _turned(SQUARE, 30)[0] == pytest.approx((3.6602540, 13.6602540))
    model = _export([_face(40, _turned(SQUARE, shown))], twistAngle=math.radians(stated))
    assert model["timeline"][-1]["twist_deg"] == pytest.approx(shown)
    assert any("its faces show" in w for w in model["warnings"]) == (stated != shown)


@pytest.mark.parametrize("stated", [90, 180, -90])
@pytest.mark.parametrize("sign", [1, -1])
def test_the_side_edges_show_a_twist_that_ends_on_its_own_corners(stated, sign):
    """After a quarter turn either way, the end of a square is the same square."""
    model = _export([_face(40)], [_twisted_side(sign * stated, 40)], twistAngle=math.radians(stated))
    assert model["timeline"][-1]["twist_deg"] == pytest.approx(sign * stated)


def test_a_twist_whose_direction_does_not_show_is_exported_with_a_warning():
    model = _export([_face(40)], twistAngle=math.radians(90))
    assert model["timeline"][-1]["twist_deg"] == pytest.approx(90)
    assert any("couldn't be checked: its end faces fit more than one reading" in w for w in model["warnings"])


def test_a_twist_that_ends_elsewhere_is_refused():
    assert "isn't where a twist of 30 degrees" in _refusal([_face(40, _turned(SQUARE, 20))], twistAngle=math.radians(30))


def test_a_twist_runs_from_the_curve_at_the_profile():
    """Fusion can list the path from its far end. SolidCraft's twist starts at the first curve."""
    model = _export([_face(40, _turned(SQUARE, 30))], path=[((0, 15), (0, 40)), ((0, 0), (0, 15))],
                    twistAngle=math.radians(30))
    assert [row["curve"] for row in model["timeline"][-1]["path"]] == ["l2", "l1"]


def test_a_twist_with_the_profile_part_way_along_is_refused():
    assert "stands part way along its path" in _refusal(path=[((0, -20), (0, 40))], twistAngle=math.radians(30))


# A part of the path


def test_a_part_of_a_path_works_for_a_model_face_as_the_profile():
    """The square is a flat face at z = 0. A quarter of 40 mm ends at z = 10."""
    design = _design([_face(10)], distanceOne=.25, distanceTwo=0.0)
    ring = [(x / 10, y / 10, 0) for x, y in SQUARE]
    edges = [obj("BRepEdge", geometry=obj("Line3D", startPoint=pt(*a), endPoint=pt(*b)))
             for a, b in zip(ring, ring[1:] + ring[:1])]
    feature = design.timeline.item(design.timeline.count - 1).entity
    feature.profile = obj("BRepFace", area=4, centroid=pt(0, 0, 0), body=NS(parentComponent=HOME),
                          geometry=obj("Plane", origin=pt(0, 0, 0), normal=pt(0, 0, 1)),
                          loops=[obj("BRepLoop", isOuter=True, edges=edges)])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    outline, cut, sweep = model["timeline"][-3:]
    assert sweep["kind"] == "sweep", sweep
    assert sweep["sketch"] == outline["id"] and len(outline["lines"]) == 4
    assert [row["sketch"] for row in sweep["path"]] == [cut["id"]]


def test_a_quarter_of_the_path_becomes_a_path_of_its_own():
    """A quarter of 40 mm: the volume is 400 x 10 = 4000 mm3."""
    model = _export([_face(10)], distanceOne=.25, distanceTwo=0.0)
    way, cut, sweep = model["timeline"][-3:]
    assert way["lines"][0]["end"] == pytest.approx([0, -40])
    assert (cut["kind"], cut["plane"]) == ("sketch", way["plane"])
    assert cut["lines"][0]["start"] == pytest.approx([0, 0])
    assert cut["lines"][0]["end"] == pytest.approx([0, -10])
    assert sweep["path"] == [{"sketch": cut["id"], "curve": "l1"}]


def test_a_part_of_several_curves_cuts_the_one_it_ends_in():
    """Three quarters of 15 + 25 mm is all of the first curve and 15 mm of the second: 12000 mm3."""
    model = _export([_face(30)], path=[((0, 0), (0, 15)), ((0, 15), (0, 40))], distanceOne=.75)
    way, cut, sweep = model["timeline"][-3:]
    assert sweep["path"] == [{"sketch": way["id"], "curve": "l1"}, {"sketch": cut["id"], "curve": "l2"}]
    assert cut["lines"][0]["start"] == pytest.approx([0, -15])
    assert cut["lines"][0]["end"] == pytest.approx([0, -30])


def test_a_part_that_ends_elsewhere_is_refused():
    assert "no end face is where the stated values put it" in _refusal([_face(15)], distanceOne=.25)


def test_a_part_whose_faces_cannot_be_read_is_refused():
    design = _design(distanceOne=.25)
    del design.timeline.item(2).entity.endFaces
    design.timeline.item(2).entity.startFaces = []
    model = extract_design(fakes.fake_app(), design)
    assert any("can't be measured" in w and "skipped" in w for w in model["warnings"])


@pytest.mark.parametrize("ends,low,high", [
    ((20, -5), -5, 20),    # each share is of its own side, side one ahead: 25 mm, 10000 mm3
    ((10, -10), -10, 10),  # each share is of its own side, side one behind: 20 mm, 8000 mm3
    ((30, -15), -15, 30),  # each share is of the whole path, side one ahead: 45 mm, 18000 mm3
])
def test_both_sides_of_the_profile_are_one_path_through_it(ends, low, high):
    """The path runs from -20 to 40, and the shares are a half and a quarter."""
    model = _export([_face(z) for z in ends], path=[((0, -20), (0, 40))], distanceOne=.5, distanceTwo=.25)
    cut = model["timeline"][-2]
    assert sorted(-row[1] for row in (cut["lines"][0]["start"], cut["lines"][0]["end"])) == pytest.approx([low, high])


def test_both_whole_sides_keep_the_path():
    """60 mm in all: 24000 mm3."""
    model = _export([_face(40), _face(-20)], path=[((0, -20), (0, 40))], distanceOne=1.0, distanceTwo=1.0)
    assert [row["kind"] for row in model["timeline"]] == ["sketch", "sketch", "sweep"]
    assert model["timeline"][-1]["path"][0]["sketch"] == model["timeline"][1]["id"]


def test_one_whole_side_is_not_exported_along_the_whole_path():
    """Fusion stops at the profile: 400 x 40 = 16000 mm3, and not 24000."""
    model = _export([_face(40)], path=[((0, -20), (0, 40))], distanceOne=1.0, distanceTwo=0.0)
    cut = model["timeline"][-2]["lines"][0]
    assert sorted(-row[1] for row in (cut["start"], cut["end"])) == pytest.approx([0, 40])


@pytest.mark.parametrize("shown", [90, 45, -90, -45])
def test_a_twist_over_a_part_of_the_path_takes_the_angle_its_faces_show(shown):
    """Half of the path with a twist of 90 degrees: over that half, or 45 because it is for the whole."""
    model = _export([_face(20, _turned(SQUARE, shown))], [_twisted_side(shown, 20)], distanceOne=.5,
                    twistAngle=math.radians(90))
    assert model["timeline"][-1]["twist_deg"] == pytest.approx(shown)


# A taper


@pytest.mark.parametrize("sign,size,volume", [(1, 1.5, 40 * (400 + 600 + 900) / 3), (-1, .5, 40 * (400 + 200 + 100) / 3)])
def test_a_taper_with_equally_far_sides_is_an_end_scale(sign, size, volume):
    """A lean of 1 in 8 moves each side by 5 mm over 40 mm: 25333.33 mm3 outward, 9333.33 inward."""
    taper = math.atan(1 / 8)
    model = _export([_face(40, _turned(SQUARE, 0, size), 400 * size ** 2)], taperAngle=sign * taper)
    sweep = model["timeline"][-1]
    assert sweep["end_scale"] == pytest.approx(size)
    assert 40 * 400 * (1 + size + size ** 2) / 3 == pytest.approx(volume)
    # The end face decides, also when it shows the other direction.
    other = _export([_face(40, _turned(SQUARE, 0, size), 400 * size ** 2)], taperAngle=-sign * taper)
    assert other["timeline"][-1]["end_scale"] == pytest.approx(size)


def test_a_taper_over_half_the_path_grows_half_as_much():
    """2.5 mm on each side over 20 mm: 20 (400 + 500 + 625) / 3 = 10166.67 mm3."""
    model = _export([_face(20, _turned(SQUARE, 0, 1.25), 625)], taperAngle=math.atan(1 / 8), distanceOne=.5)
    assert model["timeline"][-1]["end_scale"] == pytest.approx(1.25)
    assert model["timeline"][-1]["path"][0]["sketch"] == model["timeline"][-2]["id"]


@pytest.mark.parametrize("sign,size", [(1, 1.5), (-1, .5)])
def test_an_end_scale_follows_the_taper_angle(sign, size):
    design = _design([_face(40, _turned(SQUARE, 0, size), 400 * size ** 2)])
    design.timeline.item(2).entity.taperAngle = NS(value=math.atan(1 / 8), expression="lean")
    sweep = extract_design(fakes.fake_app(), design)["timeline"][-1]
    text = sweep["formulas"]["end_scale"]
    # The path is 40 mm long and the sides are 10 mm away from it.
    assert text.startswith("1 + tan(lean) * " if sign > 0 else "1 - tan(lean) * ")
    assert float(text.rsplit(" ", 1)[1]) == pytest.approx(4)
    assert sweep["end_scale"] == pytest.approx(size)


def test_a_share_of_the_path_that_follows_a_formula_is_said():
    design = _design([_face(20, _turned(SQUARE, 0, 1.25), 625)], taperAngle=math.atan(1 / 8))
    design.timeline.item(2).entity.distanceOne = NS(value=.5, expression="share")
    sweep = extract_design(fakes.fake_app(), design)["timeline"][-1]
    assert sweep["formulas"] == {"distanceOne": ""}


def test_a_taper_of_unequal_sides_is_refused():
    """40 x 20 moved out by 5 mm is 50 x 30, and no scale makes both."""
    oblong = [(20, 10), (-20, 10), (-20, -10), (20, -10)]
    assert "all equally far from it" in _refusal(corners=oblong, area=800, taperAngle=math.atan(1 / 8))


def test_a_taper_along_a_bent_path_is_refused():
    assert "straight path" in _refusal(path=[((0, 0), (0, 20)), ((0, 20), (20, 20))], taperAngle=.1)


def test_a_taper_and_a_twist_together_are_refused():
    assert "taper angle and a twist" in _refusal(taperAngle=.1, twistAngle=.1)


# A guide rail


@pytest.mark.parametrize("fit,corners,area", [
    ("scale", [(15, 15), (-15, 15), (-15, -15), (15, -15)], 900),    # 40 (400 + 600 + 900) / 3 = 25333.33 mm3
    ("stretch", [(15, 10), (-15, 10), (-15, -10), (15, -10)], 600),  # 20 x 40 x 25 = 20000 mm3
])
def test_the_end_face_shows_how_a_guide_rail_sizes_the_profile(fit, corners, area):
    model = _export([_face(40, corners, area)], rail=((10, 0), (15, 40)))
    sweep = model["timeline"][-1]
    assert sweep["rail_fit"] == fit
    assert sweep["guide_rail"] == {"sketch": model["timeline"][1]["id"], "curves": ["l2"]}


@pytest.mark.parametrize("rail,why", [
    (((10, 0), (15, 40)), "no end face is where"),  # the end is still 20 x 20: the profile keeps its size
    (((10, 0), (15, 30)), "ends before its path"),
    (((10, 5), (15, 40)), "doesn't start in the plane"),
    (((0, 0), (15, 40)), "starts on its path"),
])
def test_other_guide_rails_are_refused(rail, why):
    assert why in _refusal([_face(40)], rail=rail)


def test_a_suppressed_step_shows_nothing_and_is_refused():
    model = _export(suppressed=True, distanceOne=.25)
    assert not any(row["kind"] == "sweep" for row in model["timeline"])


# The path itself


def _sketch(kind, row, sid="s"):
    return {sid: {"id": sid, "plane": XY, kind: [{"id": "e", **row}]}}


REF = [{"sketch": "s", "curve": "e"}]


def test_an_arc_is_cut_at_its_share_of_the_angle():
    arc = {"center": [0, 0], "start": [20, 0], "end": [0, 20], "radius_mm": 20, "sweep_deg": 90}
    path = Path(REF, _sketch("arcs", arc))
    assert path.length == pytest.approx(10 * math.pi)
    _refs, (cut,) = path.cut(0, path.length / 3, "t", "Sweep1", {})
    assert cut["arcs"][0]["sweep_deg"] == pytest.approx(30)
    assert cut["arcs"][0]["end"] == pytest.approx([20 * math.cos(math.pi / 6), 10])
    path.reverse()
    _refs, (cut,) = path.cut(0, path.length / 3, "t", "Sweep1", {})
    assert cut["arcs"][0]["start"] == pytest.approx([10, 20 * math.cos(math.pi / 6)])
    assert cut["arcs"][0]["end"] == pytest.approx([0, 20])


def test_a_section_turns_with_a_quarter_circle_and_back():
    from extract.sweep_path import turned
    arc = {"center": [0, 0], "start": [20, 0], "end": [0, 20], "radius_mm": 20, "sweep_deg": 90}
    path = Path(REF, _sketch("arcs", arc))
    vector = [1.0, 0.0, 0.0]
    for axis, angle in path.turning(0, path.length):
        vector = turned(vector, axis, angle)
    assert vector == pytest.approx([0, 1, 0], abs=1e-9)
    for axis, angle in path.turning(path.length, 0):
        vector = turned(vector, axis, angle)
    assert vector == pytest.approx([1, 0, 0], abs=1e-9)


def test_a_spline_is_cut_at_its_true_length_and_keeps_its_shape():
    """y = x2 from 0 to 1 is sqrt(5) / 2 + asinh(2) / 4 long, which isn't half done at x = 0.5."""
    parabola = {"degree": 2, "knots": [0, 0, 0, 1, 1, 1], "points": [[0, 0], [.5, 0], [1, 1]]}
    length = lambda x: x * math.sqrt(1 + 4 * x * x) / 2 + math.asinh(2 * x) / 4
    path = Path(REF, _sketch("splines", parabola))
    assert path.length == pytest.approx(length(1), abs=1e-9)
    _refs, (cut,) = path.cut(path.length / 4, path.length / 2, "t", "Sweep1", {})
    row = cut["splines"][0]
    assert len(row["knots"]) == len(row["points"]) + 3
    for (x, y), share in ((row["points"][0], .25), (row["points"][-1], .5)):
        assert y == pytest.approx(x * x, abs=1e-9)
        assert length(x) == pytest.approx(path.length * share, abs=1e-8)
    part = Path(REF, _sketch("splines", row))
    assert part.length == pytest.approx(path.length / 4, abs=1e-8)
    x, y, _z = part.point(part.length / 2)
    assert y == pytest.approx(x * x, abs=1e-9)


def test_a_rational_spline_is_cut_on_its_circle():
    circle = {"degree": 2, "knots": [0, 0, 0, 1, 1, 1], "points": [[20, 0], [20, 20], [0, 20]],
              "weights": [1, math.sqrt(.5), 1]}
    path = Path(REF, _sketch("splines", circle))
    assert path.length == pytest.approx(10 * math.pi, abs=1e-7)
    _refs, (cut,) = path.cut(0, path.length / 3, "t", "Sweep1", {})
    row = cut["splines"][0]
    assert row["points"][-1] == pytest.approx([20 * math.cos(math.pi / 6), 10], abs=1e-6)
    assert len(row["weights"]) == len(row["points"])


def test_a_path_edge_of_the_step_is_redrawn_in_its_own_sketch():
    made = _sketch("lines", {"start": [0, 0], "end": [40, 0]})
    refs, sketches = Path(REF, made).cut(0, 10, "t", "Sweep1", made)
    assert (refs, sketches) == (REF, [])
    assert made["s"]["lines"][0]["end"] == pytest.approx([10, 0])


def test_paths_without_two_ends_are_named():
    ring = _sketch("circles", {"center": [0, 0], "radius_mm": 5})
    with pytest.raises(Unsupported, match="whole circle"):
        Path(REF, ring)
    corners = [[0, 0], [30, 0], [0, 40]]
    triangle = {"s": {"id": "s", "plane": XY, "lines": [
        {"id": f"l{i}", "start": corners[i], "end": corners[(i + 1) % 3]} for i in range(3)]}}
    path = Path([{"sketch": "s", "curve": f"l{i}"} for i in range(3)], triangle)
    assert path.closed and path.length == pytest.approx(120)


@pytest.mark.parametrize("trying", [False, True])
@pytest.mark.parametrize("chain", [False, True])
def test_carried_path_needs_a_second_reading(monkeypatch, trying, chain):
    from extract import sweep_kinds as reader
    sketch = {"id": "way", "kind": "sketch", "plane": {
        "origin": [0, 0, 10], "x_dir": [1, 0, 0], "y_dir": [0, 0, 1]},
        "lines": [{"id": "line", "start": [0, 0], "end": [0, 40]}]}
    if chain:
        sketch["lines"] = [{"id": "line", "start": [0, 0], "end": [0, 20]},
                           {"id": "next", "start": [0, 20], "end": [0, 40]}]
    path = Path([{"sketch": "way", "curve": row["id"]} for row in sketch["lines"]], {"way": sketch})
    caps = [obj("BRepFace", centroid=pt(0, 0, z), geometry=obj(
        "Plane", normal=pt(0, 0, 1))) for z in (0, 4)]
    feature = NS(startFaces=caps[:1], endFaces=caps[1:], profile=[NS()])
    monkeypatch.setattr(reader.object_end, "_of_the_step", lambda *args: True)
    monkeypatch.setattr(reader, "_region", lambda *args: NS(area=400, middle=[0, 0, 0]))
    check = NS(path=path, asked=NS(twist=0, taper=0, rail=[], two=None, one=1),
               plane=XY, sketches={"way": sketch}, reason="its path doesn't meet")
    entry = {"id": "s", "name": "Sweep", "path": path.refs()}
    ctx = NS(tries=lambda *args: trying)
    if not trying:
        with pytest.raises(Unsupported, match="doesn't meet"):
            reader._carried_path(feature, entry, check, ctx)
    else:
        rows = reader._carried_path(feature, entry, check, ctx)
        assert rows[0]["plane"]["origin"] == [0, 0, 0]
        assert entry["path"][0] == {"sketch": "s_carried1", "curve": "line"}
        assert len(rows) == (2 if chain else 1)
    for bad in ([], [caps[1]], [NS()]):
        feature.startFaces = bad
        with pytest.raises(Unsupported, match="end faces don't show"):
            reader._carried_path(feature, entry, check, ctx)

    feature.startFaces = caps[:1]
    for field, value in (("twist", 10), ("taper", 5), ("rail", [NS()]), ("two", 0.5)):
        before = getattr(check.asked, field)
        setattr(check.asked, field, value)
        with pytest.raises(Unsupported, match="end faces don't show"):
            reader._carried_path(feature, entry, check, ctx)
        setattr(check.asked, field, before)
    caps[1].centroid = pt(0, 0, 5)
    with pytest.raises(Unsupported, match="end faces don't show"):
        reader._carried_path(feature, entry, check, ctx)


@pytest.mark.parametrize("caps", [0, 1])
@pytest.mark.parametrize("flipped", [False, True])
def test_carried_tangent_sides_are_only_a_trial(monkeypatch, caps, flipped):
    from extract import sweep_kinds as reader
    sketch = {"id": "way", "plane": XY, "lines": [
        {"id": "a", "start": [0, 0], "end": [10, 0]},
        {"id": "b", "start": [20, 10], "end": [20, 20]}], "arcs": [
        {"id": "c", "start": [10, 0], "end": [20, 10], "center": [10, 10],
         "radius_mm": 10, "sweep_deg": 90}]}
    refs = [{"sketch": "way", "curve": c} for c in ("a", "c", "b")]
    path = Path(refs, {"way": sketch})
    middle = [20, 20, 5] if flipped else [0, 0, 5]
    surfaces = [obj("Plane", origin=pt(0, .2, 0), normal=pt(0, 1, 0)),
                obj("Cylinder", origin=pt(1, 1, 0), axis=pt(0, 0, 1), radius=.8),
                obj("Plane", origin=pt(1.8, 0, 0), normal=pt(1, 0, 0))]
    feature = NS(startFaces=[], endFaces=[NS()] if caps else [], profile=[NS()],
                 isDirectionFlipped=flipped, sideFaces=[NS(geometry=s) for s in surfaces])
    monkeypatch.setattr(reader.object_end, "_of_the_step", lambda *args: True)
    monkeypatch.setattr(reader, "_region", lambda *args: NS(area=4, middle=middle))
    monkeypatch.setattr(reader, "_outline", lambda *args: ([], [], [(middle, 2)]))
    check = NS(path=path, sketches={"way": sketch, "profile": {}},
               plane={"x_dir": [0, 0, 1], "y_dir": [1, 0, 0] if flipped else [0, 1, 0]},
               asked=NS(one=1, shares=(1.03, None), two=None, twist=0, taper=0, rail=[]),
               reason="its path does not meet its profile")
    entry = {"id": "s", "name": "Sweep", "operation": "cut", "sketch": "profile", "path": refs}
    for trying in (False, True):
        ctx = NS(tries=lambda *args: trying)
        if not trying:
            with pytest.raises(Unsupported, match="end faces don't show"):
                reader._carried_path(feature, entry, check, ctx)
        else:
            rows = reader._carried_path(feature, entry, check, ctx)
            assert len(rows) == 4
            assert rows[-1]["lines"][0]["end"][0] == pytest.approx(path.length * .03)
    surfaces[1].radius = .4
    with pytest.raises(Unsupported, match="end faces don't show"):
        reader._carried_path(feature, entry, check, ctx)


@pytest.mark.parametrize("share, flipped", [(1.03, False), (1.03, True), (1, False), (.5, False)])
def test_a_profile_before_the_path_starts_the_sweep_there(monkeypatch, share, flipped):
    from extract import sweep_kinds as reader
    # 10 mm straight up, a quarter circle of 10 mm, and 5 mm straight on. The profile is 0.4 mm below.
    rows = {"id": "way", "plane": {"origin": [0, 0, 0], "x_dir": [1, 0, 0], "y_dir": [0, 0, 1]},
            "lines": [{"id": "a", "start": [0, 0], "end": [0, 10]}, {"id": "b", "start": [10, 20], "end": [15, 20]}],
            "arcs": [{"id": "c", "start": [0, 10], "end": [10, 20], "center": [10, 10],
                      "radius_mm": 10, "sweep_deg": -90}]}
    names = ("b", "c", "a") if flipped else ("a", "c", "b")
    path = Path([{"sketch": "way", "curve": c} for c in names], {"way": rows})
    total = 15 + 5 * math.pi
    assert path.length == pytest.approx(total)
    left = total * share - .4 - total  # past the path's end when it is above 0
    if share == .5:
        turn = (total * .5 - .4 - 10) / 10  # it ends in the arc
        end = [10 - 10 * math.cos(turn), 0, 10 + 10 * math.sin(turn)]
        square = [math.sin(turn), 0, math.cos(turn)]
    else:
        end, square = [15 + left, 0, 20], [1, 0, 0]
    # A corner of the body takes a part of the end face away, so its middle is somewhere else.
    face = lambda at, normal: NS(geometry=obj("Plane", origin=pt(*(v / 10 for v in at)), normal=pt(*normal)))
    cap = face([end[0] - square[2], 3, end[2] + square[0]], square)
    feature = NS(startFaces=[], endFaces=[], faces=[face([0, 1, 0], [0, 1, 0]), cap], profile=[NS()])
    monkeypatch.setattr(reader.object_end, "_of_the_step", lambda *args: True)
    asked = NS(one=min(share, 1), shares=(share, None), two=None, twist=0, taper=0, rail=[])
    check = NS(path=path, sketches={"way": rows}, plane={"origin": [7, 7, -.4], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]},
               asked=asked, reason="its path doesn't meet the plane of its profile", own={})
    entry = {"id": "s", "name": "Sweep", "operation": "cut", "sketch": "profile", "path": path.refs()}
    with pytest.raises(Unsupported, match="doesn't meet the plane"):
        reader._carried_path(feature, entry, check, NS(tries=lambda *args: False))
    made = reader._carried_path(feature, entry, check, NS(tries=lambda *args: True))
    built = Path(entry["path"], {"way": rows, **{row["id"]: row for row in made}})
    assert built.length == pytest.approx(total * share)
    assert built.point(0) == pytest.approx([0, 0, -.4])
    assert built.point(built.length) == pytest.approx(end)
    # The plain reading, measured from the path's own start, isn't taken for this one.
    cap.geometry.origin = pt(*((v + .4 * n) / 10 for v, n in zip(end, square)))
    entry["path"] = path.refs()
    with pytest.raises(Unsupported, match="end faces don't show"):
        reader._carried_path(feature, entry, check, NS(tries=lambda *args: True))


def _straight_end_case(share=1.0, far_end=False, normal_sign=1):
    """An 8 mm line, a radius 6 quarter circle, and a 5 mm line, with a square profile.

    The profile is half a millimeter outside either end. These are sketch snapshots,
    as the edge reader supplies them; no body or live geometry is needed for a trial.
    """
    way = {"id": "way", "name": "Way", "kind": "sketch", "suppressed": False,
           "plane": {"origin": [0, 0, 0], "x_dir": [1, 0, 0], "y_dir": [0, 0, 1]},
           "lines": [{"id": "a", "start": [0, 0], "end": [0, 8]},
                     {"id": "b", "start": [6, 14], "end": [11, 14]}],
           "arcs": [{"id": "c", "start": [0, 8], "end": [6, 14], "center": [6, 8],
                     "radius_mm": 6, "sweep_deg": -90}],
           "circles": [], "points": [], "constraints": [], "dimensions": []}
    plane = {"origin": [0, 0, -.5], "x_dir": [normal_sign, 0, 0], "y_dir": [0, 1, 0]}
    if far_end:
        plane = {"origin": [11.5, 0, 14], "x_dir": [0, normal_sign, 0], "y_dir": [0, 0, 1]}
    profile = {"id": "profile", "name": "Profile", "kind": "sketch", "suppressed": False, "plane": plane,
               "lines": [{"id": f"l{i}", "start": a, "end": b} for i, (a, b) in enumerate(
                   zip([[-1, -1], [1, -1], [1, 1], [-1, 1]], [[1, -1], [1, 1], [-1, 1], [-1, -1]]))],
               "arcs": [], "circles": [], "points": [], "constraints": [], "dimensions": []}
    sketches = {"way": way, "profile": profile}
    path = Path([{"sketch": "way", "curve": c} for c in ("a", "c", "b")], sketches)
    entry = {"id": "s", "name": "Sweep", "kind": "sweep", "suppressed": False, "sketch": "profile",
             "profiles": [{"loops": [{"curves": [f"l{i}" for i in range(4)], "outer": True}]}],
             "path": path.refs(), "operation": "cut", "orientation": "perpendicular", "twist_deg": 0}
    asked = NS(one=min(share, 1), two=None, shares=(share, None), twist=0, taper=0, rail=[], partial=share != 1)
    check = NS(displaced=True, path=path, sketches=sketches, plane=plane, asked=asked, own={},
               reason="its path doesn't meet the plane of its profile, so it isn't known where the sweep starts")
    return entry, check


@pytest.mark.parametrize("share", [1.0, 1.05])
@pytest.mark.parametrize("far_end", [False, True])
@pytest.mark.parametrize("normal_sign", [-1, 1])
@pytest.mark.parametrize("reverse", [False, True])
def test_straight_end_readings_have_independent_sketches(share, far_end, normal_sign, reverse):
    from extract import sweep_kinds as reader
    entry, check = _straight_end_case(share, far_end, normal_sign)
    if reverse:
        check.path.reverse()
        entry['path'] = check.path.refs()
    saved = copy.deepcopy((entry, check.sketches))
    ways = reader._straight_end_ways(entry, check)
    assert len(ways) == (3 if share > 1 else 2)
    total = 13 + 3 * math.pi
    lengths = [total + .5, total * share + .5, total] if share > 1 else [total + .5, total]
    seen = set()
    for way, expected in zip(ways, lengths):
        assert way['if_shape_differs'] is True
        steps = way['steps']
        ids = {row['id'] for row in steps[:-1]}
        assert not seen.intersection(ids)
        seen.update(ids)
        sweep = steps[-1]
        sketches = {**check.sketches, **{row['id']: row for row in steps[:-1]}}
        path = Path(sweep['path'], sketches)
        assert path.length == pytest.approx(expected)
        normal = [0, 0, 1] if not far_end else [1, 0, 0]
        origin = sketches[sweep['sketch']]['plane']['origin']
        assert sum((p - o) * n for p, o, n in zip(path.point(0), origin, normal)) == pytest.approx(0)
        assert sweep['profiles'] == entry['profiles']
        assert 'other_ways' not in sweep
    moved = ways[-1]['steps'][0]
    assert moved['plane']['origin'] == pytest.approx([11, 0, 14] if far_end else [0, 0, 0])
    assert (entry, check.sketches) == saved


def test_missing_plane_keeps_the_refusal_until_a_trial():
    from extract import sweep_kinds as reader
    entry, check = _straight_end_case(1.05)
    saved = copy.deepcopy(check.sketches)
    notes, tried = [], []
    ctx = NS(sketch_entries=check.sketches, warn=notes.append,
             tries=lambda *args: tried.append(args) or False)
    feature = NS(startFaces=[], endFaces=[], faces=[], profile=[], isDirectionFlipped=True)
    reader.plan(feature, entry, check.asked, ctx, [])
    assert entry['_sweep'].displaced
    before = copy.deepcopy(entry)
    with pytest.raises(Unsupported):
        reader.settle(feature, entry, entry['_sweep'], ctx)
    assert tried and 'other_ways' not in entry
    assert entry['path'] == before['path']
    ctx.tries = lambda *args: True
    rows = reader.settle(feature, entry, entry.pop('_sweep'), ctx)
    assert Path(entry['path'], {**saved, **{row['id']: row for row in rows}}).length == pytest.approx(
        check.path.length + .5)
    assert len(entry['other_ways']) == 2
    assert all(way['if_shape_differs'] for way in entry['other_ways'])
    assert check.sketches == saved
    model = _export()
    model['timeline'] = [*saved.values(), *rows, entry]
    validate(model)


def test_the_existing_whole_path_reading_precedes_the_new_trials():
    from extract import sweep_kinds as reader
    entry, check = _straight_end_case(1.0)
    original = copy.deepcopy(entry)
    # A standard plane and its offset must not override the moved copy's origin.
    check.plane.update(standard='XY', offset_mm=-.5)
    ctx = NS(sketch_entries=check.sketches, warn=lambda *args: None)
    reader.plan(NS(), entry, check.asked, ctx, [])
    assert {k: v for k, v in entry.items() if k != 'other_ways'} == original
    ways = entry['other_ways']
    assert len(ways) == 2 and all(way['if_shape_differs'] for way in ways)
    moved = ways[-1]['steps'][0]
    assert moved['plane'] == {'origin': [0, 0, 0], 'x_dir': [1, 0, 0], 'y_dir': [0, 1, 0]}
    assert check.plane['offset_mm'] == -.5


def test_existing_cap_reading_stays_before_the_straight_end_trials(monkeypatch):
    from extract import sweep_kinds as reader
    entry, check = _straight_end_case(1.05)
    total = check.path.length
    # The existing reading measures the share from the profile, rather than adding the gap.
    stop = [11 + .05 * total - .5, 0, 14]
    cap = NS(geometry=obj('Plane', origin=pt(*(v / 10 for v in stop)), normal=pt(1, 0, 0)))
    feature = NS(startFaces=[], endFaces=[], faces=[cap])
    monkeypatch.setattr(reader.object_end, '_of_the_step', lambda *args: True)
    rows = reader._carried_path(feature, entry, check, NS(tries=lambda *args: True))
    built = Path(entry['path'], {**check.sketches, **{row['id']: row for row in rows}})
    assert built.length == pytest.approx(total * 1.05)
    assert len(entry['other_ways']) == 3
    assert entry['other_ways'][0]['steps'][0]['id'].endswith('_plane')


def test_captured_edges_in_later_readings_survive_an_earlier_trim(monkeypatch):
    from extract import sweep_kinds as reader
    entry, check = _straight_end_case()
    original = check.sketches.pop('way')
    refs = []
    for kind, curve in [('lines', original['lines'][0]), ('arcs', original['arcs'][0]),
                        ('lines', original['lines'][1])]:
        row = {**original, 'id': curve['id'], 'lines': [], 'arcs': [], kind: [copy.deepcopy(curve)]}
        check.sketches[row['id']] = row
        refs.append({'sketch': row['id'], 'curve': curve['id']})
    check.path = Path(refs, check.sketches)
    check.own = {key: row for key, row in check.sketches.items() if key != 'profile'}
    entry['path'] = refs
    cap = NS(geometry=obj('Plane', origin=pt(1.05, 0, 1.4), normal=pt(1, 0, 0)))
    feature = NS(startFaces=[], endFaces=[], faces=[cap])
    monkeypatch.setattr(reader.object_end, '_of_the_step', lambda *args: True)
    reader._carried_path(feature, entry, check, NS(tries=lambda *args: True))
    assert check.own['b']['lines'][0]['end'] == pytest.approx([10.5, 14])
    used = set()
    for way, length in zip(entry['other_ways'], [check.path.length + .5, check.path.length]):
        steps = way['steps']
        snapshots = {row['id']: row for row in steps[:-1]}
        assert not used.intersection(snapshots)
        used.update(snapshots)
        assert Path(steps[-1]['path'], {**check.sketches, **snapshots}).length == pytest.approx(length)


@pytest.mark.parametrize('kind', ['curved', 'oblique', 'far', 'partial', 'too_long', 'twist', 'taper', 'rail',
                                 'two_sides', 'parallel', 'suppressed'])
def test_ineligible_straight_end_trials_are_refused(kind):
    from extract import sweep_kinds as reader
    entry, check = _straight_end_case()
    if kind == 'curved':
        check.path = Path(check.path.refs()[1:], check.sketches)
    elif kind == 'oblique':
        check.plane['x_dir'] = [math.sqrt(.5), 0, math.sqrt(.5)]
    elif kind == 'far':
        check.plane['origin'][2] = -2 * check.path.length
    elif kind == 'partial':
        check.asked.shares = (.5, None)
    elif kind == 'too_long':
        check.asked.shares = (3, None)
    elif kind in ('twist', 'taper', 'two_sides', 'rail'):
        setattr(check.asked, {'two_sides': 'two'}.get(kind, kind), [NS()] if kind == 'rail' else .5)
    elif kind == 'parallel':
        entry['orientation'] = 'parallel'
    else:
        entry['suppressed'] = True
    assert reader._straight_end_ways(entry, check) == []


def test_a_curved_far_end_is_not_continued():
    from extract import sweep_kinds as reader
    entry, check = _straight_end_case(1.05)
    check.path = Path(check.path.refs()[:-1], check.sketches)
    entry['path'] = check.path.refs()
    ways = reader._straight_end_ways(entry, check)
    assert len(ways) == 2  # reach the plane, or move the profile; never extend a curved end
    assert all(not row['id'].endswith('_extra') for way in ways for row in way['steps'])


@pytest.mark.parametrize('share', [1.0, 1.05])
def test_a_path_meeting_the_plane_keeps_its_existing_reading(share):
    model = _export([_face(40)], distanceOne=share)
    assert [row['kind'] for row in model['timeline']] == ['sketch', 'sketch', 'sweep']
    assert 'other_ways' not in model['timeline'][-1]


@pytest.mark.parametrize('share', [1.0, 1.05])
def test_a_path_starting_just_behind_the_plane_keeps_the_existing_reading(share):
    model = _export([_face(40)], path=[((0, -.5), (0, 40))], distanceOne=share)
    sweep = model['timeline'][-1]
    assert sweep['kind'] == 'sweep' and 'other_ways' not in sweep
    sketches = {row['id']: row for row in model['timeline'] if row['kind'] == 'sketch'}
    path = Path(sweep['path'], sketches)
    assert path.length == pytest.approx(40.5 if share == 1 else 40)


def test_a_far_path_can_use_the_new_trial_after_bounded_readings_are_excluded():
    from extract import sweep_kinds as reader
    entry, check = _straight_end_case(1.05)
    check.plane['origin'][2] = -2 * check.path.length
    feature = NS(startFaces=[], endFaces=[], faces=[], profile=[])
    assert reader._straight_end_ways(entry, check) == []
    rows = reader._carried_path(feature, entry, check, _trial_context(check))
    assert rows[0]['plane']['origin'] == pytest.approx([0, 0, 0])
    assert len(entry['other_ways']) == 1


def test_unreadable_finished_faces_can_only_offer_a_trial():
    from extract import sweep_kinds as reader
    class Gone:
        @property
        def faces(self):
            raise RuntimeError('unavailable')

        startFaces = faces
        endFaces = faces

    entry, check = _straight_end_case()
    with pytest.raises(Unsupported):
        reader._carried_path(Gone(), entry, check, NS(tries=lambda *args: False))
    rows = reader._carried_path(Gone(), entry, check, NS(tries=lambda *args: True))
    assert rows and entry['other_ways']


def _nearest_end_case(reverse=False, spatial=False):
    """A radius 6 quarter circle starts 10 mm above an offset square's plane."""
    entry, check = _straight_end_case(.5)
    check.plane['origin'] = [2, 3, -2]
    check.path = Path([{'sketch': 'way', 'curve': 'c'}], check.sketches)
    if spatial:
        check.sketches['way'] = {
            'id': 'way', 'name': 'Way', 'kind': 'sketch_3d', 'suppressed': False,
            'curves': [{'id': 'c', 'type': 'arc', 'start': [0, 0, 8], 'through': [
                6 - 3 * math.sqrt(2), 0, 8 + 3 * math.sqrt(2)], 'end': [6, 0, 14]}], 'points': []}
        check.path = Path(check.path.refs(), check.sketches)
    if reverse:
        check.path.reverse()
    entry['path'] = check.path.refs()
    return entry, check


def _trial_context(check, trying=True, read_only=False):
    from extract.common import Context
    ctx = Context()
    ctx.sketch_entries = check.sketches
    ctx.trying, ctx.read_only = trying, read_only
    return ctx


def _empty_sweep_faces():
    return NS(startFaces=[], endFaces=[], faces=[], profile=[], parentComponent=HOME)


def _flat_cap(point, normal):
    return NS(geometry=obj('Plane', origin=pt(*(v / 10 for v in point)), normal=pt(*normal)),
              body=NS(parentComponent=HOME))


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('spatial', [False, True])
def test_a_trial_moves_the_profile_to_the_nearest_curved_end(reverse, spatial):
    from extract import sweep_kinds as reader
    entry, check = _nearest_end_case(reverse, spatial)
    original = copy.deepcopy(check.sketches)
    ctx = _trial_context(check)
    feature = _empty_sweep_faces()
    reader.plan(feature, entry, check.asked, ctx, [])
    rows = reader.settle(feature, entry, entry.pop('_sweep'), ctx)
    sketches = {**check.sketches, **{row['id']: row for row in rows}}
    moved = sketches[entry['sketch']]
    assert moved['plane']['origin'] == pytest.approx([2, 3, 8])
    assert moved['plane']['x_dir'] == check.plane['x_dir']
    assert moved['plane']['y_dir'] == check.plane['y_dir']
    assert moved['lines'] == original['profile']['lines']
    assert moved['constraints'] == moved['dimensions'] == []
    path = Path(entry['path'], sketches)
    assert path.point(0) == pytest.approx([0, 0, 8])
    assert path.point(path.length) == pytest.approx([6, 0, 14])
    assert path.length == pytest.approx(3 * math.pi)  # whole path, despite the stated half
    assert ctx.tried == ['Sweep']
    assert check.sketches == original
    model = _export()
    model['timeline'] = [*original.values(), *rows, entry]
    validate(model)


def test_a_second_trial_links_the_unchanged_profile_plane_to_the_nearest_end():
    from extract import sweep_kinds as reader
    entry, check = _nearest_end_case()
    rows = reader._carried_path(_empty_sweep_faces(), entry, check, _trial_context(check))
    assert rows[0]['id'] == entry['sketch']
    way, = entry['other_ways']
    assert way['if_shape_differs'] is True
    link, sweep = way['steps']
    assert sweep['sketch'] == 'profile'
    assert sweep['profiles'] == entry['profiles']
    built = Path(sweep['path'], {**check.sketches, link['id']: link})
    assert built.point(0) == pytest.approx([0, 0, -2])
    assert built.point(10) == pytest.approx([0, 0, 8])
    assert built.point(built.length) == pytest.approx([6, 0, 14])
    assert built.length == pytest.approx(10 + 3 * math.pi)
    assert check.sketches['profile']['plane']['origin'] == [2, 3, -2]


@pytest.mark.parametrize('normal_sign', [-1, 1])
def test_the_nearest_end_is_chosen_by_distance_to_the_plane(normal_sign):
    from extract import sweep_kinds as reader
    entry, check = _straight_end_case(.5, far_end=True, normal_sign=normal_sign)
    check.plane['origin'] = [13, 3, 10]
    ways = reader._nearest_end_ways(_empty_sweep_faces(), entry, check, _trial_context(check))
    moved, sweep = ways[0]['steps']
    assert moved['plane']['origin'] == pytest.approx([11, 3, 10])
    built = Path(sweep['path'], check.sketches)
    assert built.point(0) == pytest.approx([11, 0, 14])
    assert built.point(built.length) == pytest.approx([0, 0, 0])
    link, sweep = ways[1]['steps']
    built = Path(sweep['path'], {**check.sketches, link['id']: link})
    assert built.point(0) == pytest.approx([13, 0, 14])
    assert built.point(2) == pytest.approx([11, 0, 14])


def test_an_oblique_nearest_end_neither_moves_the_profile_nor_adds_a_link():
    from extract import sweep_kinds as reader
    entry, check = _nearest_end_case()
    check.plane['x_dir'] = [math.sqrt(3) / 2, 0, .5]
    original = copy.deepcopy((entry, check.sketches))
    ways = reader._nearest_end_ways(_empty_sweep_faces(), entry, check, _trial_context(check))
    way, = ways
    sweep, = way['steps']
    assert sweep['sketch'] == entry['sketch']
    built = Path(sweep['path'], check.sketches)
    assert built.point(0) == pytest.approx([0, 0, 8])
    assert built.length == pytest.approx(3 * math.pi)
    assert (entry, check.sketches) == original


@pytest.mark.parametrize('source', ['startFaces', 'faces', 'endFaces'])
@pytest.mark.parametrize('at_plane', [False, True])
def test_a_flat_start_cap_orders_the_two_new_readings(source, at_plane):
    from extract import sweep_kinds as reader
    entry, check = _nearest_end_case()
    feature = _empty_sweep_faces()
    # The origin is away from the path, as it can be on a trimmed cap.
    cap = _flat_cap([4, 5, -2 if at_plane else 8], [0, 0, -1])
    setattr(feature, source, [cap])
    feature.endFaces.append(_flat_cap([6, 4, 15], [1, 0, 0]))
    rows = reader._carried_path(feature, entry, check, _trial_context(check))
    assert rows[0]['id'].endswith('_nearest_link' if at_plane else '_nearest_profile')
    assert entry['sketch'] == ('profile' if at_plane else rows[0]['id'])
    alternative, = entry['other_ways']
    assert alternative['steps'][0]['id'].endswith('_nearest_profile' if at_plane else '_nearest_link')


@pytest.mark.parametrize('kind', ['slanted', 'curved', 'elsewhere', 'unreadable'])
def test_faces_that_do_not_show_the_start_leave_the_moved_profile_first(kind):
    from extract import sweep_kinds as reader
    entry, check = _nearest_end_case()
    cap = _flat_cap([0, 0, -2], [0, 0, 1])
    if kind == 'slanted':
        cap.geometry.normal = pt(1, 0, 1)
    elif kind == 'curved':
        cap.geometry = obj('Cylinder', origin=pt(0, 0, -.2), axis=pt(0, 0, 1), radius=1)
    elif kind == 'elsewhere':
        cap.body.parentComponent = NS(entityToken='other', name='Other')
    else:
        cap = NS()
    feature = _empty_sweep_faces()
    feature.faces = [cap]
    ways = reader._nearest_end_ways(feature, entry, check, _trial_context(check))
    assert ways[0]['steps'][0]['id'].endswith('_nearest_profile')


def test_the_first_reading_still_refuses_a_missing_plane_with_the_same_words():
    from extract import sweep_kinds as reader
    entry, check = _nearest_end_case()
    ctx = _trial_context(check, trying=False)
    feature = _empty_sweep_faces()
    original = copy.deepcopy(entry)
    with pytest.raises(Unsupported) as why:
        reader._profile_station(check.path, check.plane['origin'], [0, 0, 1])
    assert str(why.value) == ("its path doesn't meet the plane of its profile, "
                              "so it isn't known where the sweep starts")
    reader.plan(feature, entry, check.asked, ctx, [])
    with pytest.raises(Unsupported) as why:
        reader.settle(feature, entry, entry.pop('_sweep'), ctx)
    assert str(why.value) == "sweep: its end faces don't show a whole flat path carried to its profile"
    assert entry == original
    assert ctx.tried == ['Sweep']  # schedule the part's second reading without changing its first
    assert reader._nearest_end_ways(feature, entry, check, ctx) == []


@pytest.mark.parametrize('suppressed', [False, True])
def test_suppressed_and_linked_sweeps_get_no_nearest_end_trial(suppressed):
    from extract import sweep_kinds as reader
    entry, check = _nearest_end_case()
    ctx = _trial_context(check, read_only=not suppressed)
    entry['suppressed'] = suppressed
    feature = _empty_sweep_faces()
    assert reader._nearest_end_ways(feature, entry, check, ctx) == []
    if suppressed:
        with pytest.raises(Unsupported, match='a suppressed sweep'):
            reader.plan(feature, entry, check.asked, ctx, [])
    with pytest.raises(Unsupported, match="its path doesn't meet"):
        reader._carried_path(feature, entry, check, ctx)
    assert 'other_ways' not in entry
    assert ctx.tried == []


def test_multiple_plane_crossings_get_no_new_trial():
    from extract import sweep_kinds as reader
    entry, check = _straight_end_case(.5)
    check.sketches['way']['lines'] = [
        {'id': 'a', 'start': [0, -2], 'end': [0, 2]},
        {'id': 'b', 'start': [0, 2], 'end': [2, -2]}]
    entry['path'] = [{'sketch': 'way', 'curve': c} for c in ('a', 'b')]
    ctx = _trial_context(check)
    with pytest.raises(Unsupported) as why:
        reader.plan(_empty_sweep_faces(), entry, check.asked, ctx, [])
    assert str(why.value) == ("sweep: its path meets the plane of its profile more than once, "
                              "so it isn't known where the sweep starts")
    assert '_sweep' not in entry and 'other_ways' not in entry
    assert ctx.tried == []


def test_older_straight_end_readings_stay_before_the_nearest_end_trials():
    from extract import sweep_kinds as reader
    entry, check = _straight_end_case(1.05)
    feature = _empty_sweep_faces()
    feature.startFaces = [_flat_cap([0, 0, 0], [0, 0, 1])]
    old = reader._straight_end_ways(entry, check)
    rows = reader._carried_path(feature, entry, check, _trial_context(check))
    assert rows == old[0]['steps'][:-1]
    assert entry['other_ways'][:2] == old[1:]
    assert entry['other_ways'][2]['steps'][0]['id'].endswith('_nearest_profile')
    assert entry['other_ways'][3]['steps'][0]['id'].endswith('_nearest_link')


def test_the_existing_plain_reading_stays_first_even_in_a_trial():
    from extract import sweep_kinds as reader
    entry, check = _nearest_end_case()
    check.asked.one, check.asked.partial, check.asked.shares = 1, False, (1, None)
    original = copy.deepcopy(entry)
    ctx = _trial_context(check)
    feature = _empty_sweep_faces()
    feature.startFaces = [_flat_cap([0, 0, -2], [0, 0, 1])]
    reader.plan(feature, entry, check.asked, ctx, [])
    assert reader.settle(feature, entry, entry.pop('_sweep'), ctx) == []
    assert {key: value for key, value in entry.items() if key != 'other_ways'} == original
    assert entry['other_ways'][0]['steps'][0]['id'].endswith('_nearest_link')
    assert entry['other_ways'][1]['steps'][0]['id'].endswith('_nearest_profile')


def test_new_path_snapshots_survive_an_older_reading_trimming_captured_edges(monkeypatch):
    from extract import sweep_kinds as reader
    entry, check = _nearest_end_case()
    check.own = {'way': check.sketches['way']}
    original = copy.deepcopy(check.sketches['way'])

    def trim(*args):
        check.sketches['way']['arcs'][0]['sweep_deg'] = -45
        return []

    monkeypatch.setattr(reader, '_carried_reading', trim)
    reader._carried_path(_empty_sweep_faces(), entry, check, _trial_context(check))
    ids = set()
    for reading in entry['other_ways']:
        rows = reading['steps']
        assert rows[0]['arcs'] == original['arcs']
        assert rows[0]['id'] not in ids
        ids.add(rows[0]['id'])
        built = Path(rows[-1]['path'], {**check.sketches, **{row['id']: row for row in rows[:-1]}})
        assert built.length == pytest.approx(3 * math.pi + (10 if rows[-1]['sketch'] == 'profile' else 0))
