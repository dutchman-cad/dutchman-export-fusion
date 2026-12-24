"""Hems and contour flanges as Fusion's own objects describe them."""

import math

import pytest

import fakes
from extract import contour_flange, extract_design
from fakes import NS, obj, pt
from test_extract import box_design, validate


def last(step, name):
    design, _ = box_design([fakes.timeline_object(step, name)])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model["timeline"][-1]


@pytest.mark.parametrize("number, kind", list(enumerate(
    ["flat hem", "open hem", "rolled hem", "teardrop hem", "rope hem", "double hem"], 1)))
def test_a_hem_is_refused_with_its_kind(number, kind):
    entry = last(obj("HemFeature", definitionType=number, definition=NS()), "Hem1")
    assert entry["kind"] == "unsupported"
    assert entry["reason"].startswith(f"HemFeature Hem1: {kind}: ")


THICKNESS, RADIUS, K = 1.5, 3.0, 0.44
# A quarter turn at K 0.44: pi/2 * (3 + 0.44 * 1.5).
BEND = 5.749114556

# The curves of each profile in mm, in the order it runs, and by hand the sheet on either side: its
# two faces along the profile, its box, and its flat length. A step to ((cx, cy), end) goes there
# around that center.
L, U = [(0, 0), (30, 0), (30, 20)], [(0, 20), (0, 0), (30, 0), (30, 20)]
Z = [(0, 0), (20, 0), (20, 15), (40, 15)]
ROUND = [(0, 0), (30, 0), ((30, 8), (38, 8)), (38, 28)]
SHEETS = {
    # The profile is the outside of the bend: each flat side ends 4.5 before the corner.
    ("L", "left"): (L, [(0, 0), (25.5, 0), ((25.5, 4.5), (30, 4.5)), (30, 20)],
                    [(0, 1.5), (25.5, 1.5), ((25.5, 4.5), (28.5, 4.5)), (28.5, 20)],
                    ((0, 0), (30, 20)), 25.5 + 15.5 + BEND),
    # The profile is the inside of the bend: each flat side ends 3 before the corner.
    ("L", "right"): (L, [(0, 0), (27, 0), ((27, 3), (30, 3)), (30, 20)],
                     [(0, -1.5), (27, -1.5), ((27, 3), (31.5, 3)), (31.5, 20)],
                     ((0, -1.5), (31.5, 20)), 27 + 17 + BEND),
    ("U", "left"): (U, [(0, 20), (0, 4.5), ((4.5, 4.5), (4.5, 0)), (25.5, 0), ((25.5, 4.5), (30, 4.5)), (30, 20)],
                    [(1.5, 20), (1.5, 4.5), ((4.5, 4.5), (4.5, 1.5)), (25.5, 1.5), ((25.5, 4.5), (28.5, 4.5)),
                     (28.5, 20)],
                    ((0, 0), (30, 20)), 15.5 + 21 + 15.5 + 2 * BEND),
    ("U", "right"): (U, [(0, 20), (0, 3), ((3, 3), (3, 0)), (27, 0), ((27, 3), (30, 3)), (30, 20)],
                     [(-1.5, 20), (-1.5, 3), ((3, 3), (3, -1.5)), (27, -1.5), ((27, 3), (31.5, 3)), (31.5, 20)],
                     ((-1.5, -1.5), (31.5, 20)), 17 + 24 + 17 + 2 * BEND),
    # A Z is outside one bend and inside the other, on either side.
    ("Z", "left"): (Z, [(0, 0), (15.5, 0), ((15.5, 4.5), (20, 4.5)), (20, 12), ((23, 12), (23, 15)), (40, 15)],
                    [(0, 1.5), (15.5, 1.5), ((15.5, 4.5), (18.5, 4.5)), (18.5, 12), ((23, 12), (23, 16.5)),
                     (40, 16.5)],
                    ((0, 0), (40, 16.5)), 15.5 + 7.5 + 17 + 2 * BEND),
    ("Z", "right"): (Z, [(0, 0), (17, 0), ((17, 3), (20, 3)), (20, 10.5), ((24.5, 10.5), (24.5, 15)), (40, 15)],
                     [(0, -1.5), (17, -1.5), ((17, 3), (21.5, 3)), (21.5, 10.5), ((24.5, 10.5), (24.5, 13.5)),
                      (40, 13.5)],
                     ((0, -1.5), (40, 15)), 17 + 7.5 + 15.5 + 2 * BEND),
    # The drawn arc of 8 is the outside, so the inside is 6.5: 50 + pi/2 * (6.5 + 0.66).
    ("arc", "left"): (ROUND, ROUND, [(0, 1.5), (30, 1.5), ((30, 8), (36.5, 8)), (36.5, 28)],
                      ((0, 0), (38, 28)), 61.246901699),
    # The drawn arc is the inside: 50 + pi/2 * (8 + 0.66).
    ("arc", "right"): (ROUND, ROUND, [(0, -1.5), (30, -1.5), ((30, 8), (39.5, 8)), (39.5, 28)],
                       ((0, -1.5), (39.5, 28)), 63.603096189),
    # In the middle, each flat side ends 3.75 before the corner.
    ("L", "center"): (L, [(0, 0.75), (26.25, 0.75), ((26.25, 3.75), (29.25, 3.75)), (29.25, 20)],
                      [(0, -0.75), (26.25, -0.75), ((26.25, 3.75), (30.75, 3.75)), (30.75, 20)],
                      ((0, -0.75), (30.75, 20)), 26.25 + 16.25 + BEND),
}


def steps(path):
    """(start, end, center or None, a point on it) for each step of a path."""
    at, found = path[0], []
    for step in path[1:]:
        if not isinstance(step[0], tuple):
            found.append((at, step, None, None))
            at = step
            continue
        center, end = step[:2]
        way = [a + b - 2 * c for a, b, c in zip(at, end, center)]
        middle = step[2] if len(step) > 2 else tuple(
            c + math.dist(at, center) * w / math.hypot(*way) for c, w in zip(center, way))
        found.append((at, end, center, middle))
        at = end
    return found


def profile_sketch(path, plane="XY", clockwise=False):
    """A sketch of the path, and its curves in order."""
    curves, lines, arcs = [], [], []
    for number, (start, end, center, _) in enumerate(steps(path)):
        start, end = ([v / 10 for v in point] for point in (start, end))
        if center is None:
            curves.append(fakes.sketch_line(start, end, f"line{number}"))
            lines.append(curves[-1])
            continue
        if clockwise:
            start, end = end, start
        middle = [v / 10 for v in center]
        curves.append(obj("SketchArc", token=f"arc{number}", centerSketchPoint=fakes.sketch_point(*middle, "c"),
                          startSketchPoint=fakes.sketch_point(*start, "s"),
                          endSketchPoint=fakes.sketch_point(*end, "e"), radius=math.dist(start, middle),
                          geometry=NS(normal=pt(0, 0, -1 if clockwise else 1)), isConstruction=False))
        arcs.append(curves[-1])
    sketch = fakes.fake_sketch("section", lines=lines, arcs=arcs, plane=plane)
    for curve in curves:
        curve.parentSketch = sketch
    return sketch, curves


def folded(one, other, bottom, top, plane="XY", name="Bracket"):
    """A finished sheet as Fusion gives it, from its two faces along the profile."""
    def at(point, height):
        x, y = point
        return pt(x / 10, y / 10, height / 10) if plane == "XY" else pt(x / 10, height / 10, -y / 10)

    def face(kind, corners, **attrs):
        return obj("BRepFace", geometry=obj(kind, **attrs.pop("surface", {})),
                   vertices=[NS(geometry=corner) for corner in corners], **attrs)

    faces, normal = [], pt(0, 0, 1) if plane == "XY" else pt(0, 1, 0)
    for path in (one, other):
        for start, end, center, middle in steps(path):
            corners = [at(point, height) for point in (start, end) for height in (bottom, top)]
            faces.append(face("Plane", corners) if center is None else face(
                "Cylinder", corners, pointOnFace=at(middle, (bottom + top) / 2),
                surface={"origin": at(center, 7), "axis": normal, "radius": math.dist(start, center) / 10}))
    ends = [[path[0]] + [end for _, end, _, _ in steps(path)] for path in (one, other)]
    faces += [face("Plane", [at(points[i], height) for points in ends for height in (bottom, top)]) for i in (0, -1)]
    faces += [face("Plane", [at(point, height) for points in ends for point in points]) for height in (bottom, top)]
    return NS(name=name, faces=faces)


def sheet_rule(**change):
    values = dict(thickness=fakes.param(THICKNESS / 10), bendRadius=fakes.param(RADIUS / 10), kFactor=K, reliefShape=1)
    return NS(**{**values, **change})


def contour(curves, body, rule=None, **attrs):
    profile = obj("Profile", parentSketch=curves[0].parentSketch,
                  profileLoops=[NS(profileCurves=[NS(sketchEntity=curve) for curve in curves])])
    return obj("FlangeFeature", **{**dict(
        definitionType=3, bodies=[body], parentComponent=NS(activeSheetMetalRule=rule or sheet_rule()),
        definition=obj("ContourFlangeFeatureDefinition", direction=0, orientation=0, profiles=[profile])), **attrs})


def exported(sketch, *flanges, suppressed=False):
    objects = [fakes.timeline_object(sketch, "Section")]
    objects += [fakes.timeline_object(step, f"Flange{n}", suppressed) for n, step in enumerate(flanges, 1)]
    model = extract_design(fakes.fake_app(), box_design(objects)[0])
    validate(model)
    return model


@pytest.mark.parametrize("plane", ["XY", "XZ"])
@pytest.mark.parametrize("shape, side", list(SHEETS))
def test_a_contour_flange_is_exported_on_the_side_its_faces_show(shape, side, plane):
    path, one, other, box, _ = SHEETS[shape, side]
    points = [point for face in (one, other) for point in [face[0], *(end for _, end, _, _ in steps(face))]]
    assert (tuple(map(min, zip(*points))), tuple(map(max, zip(*points)))) == box
    sketch, curves = profile_sketch(path, plane)
    entry = exported(sketch, contour(curves, folded(one, other, 0, 40, plane)))["timeline"][-1]
    assert entry["kind"] == "sheet_contour", entry
    assert entry["flip"] == (side == "left")
    assert entry["orientation"] == ("center" if side == "center" else "side1")
    assert (entry["distance_mm"], entry["reverse"], entry["symmetric"]) == (40, False, False)
    assert len(entry["curves"]) == len(curves)
    assert entry["body_name"] == "Bracket" and "radius_mm" not in entry
    rule = entry["rule"]
    assert (rule["thickness"], rule["bend_radius"], rule["k_factor"]) == pytest.approx((1.5, 3, 0.44))


@pytest.mark.parametrize("shape, side", list(SHEETS))
def test_the_flat_length_of_a_contour_flange(shape, side):
    path, _, _, _, flat = SHEETS[shape, side]
    chain = contour_flange.in_order([
        contour_flange.Piece(f"c{n}", start, end) if center is None else
        contour_flange.Piece(f"c{n}", start, end, center, math.dist(start, center), math.pi / 2)
        for n, (start, end, center, _) in enumerate(steps(path))])
    low, high = {"left": (0, THICKNESS), "right": (-THICKNESS, 0), "center": (-0.75, 0.75)}[side]
    both = contour_flange.rails(chain, low, high, RADIUS)
    assert contour_flange.flat_length(both, THICKNESS, K, K) == pytest.approx(flat, abs=1e-8)


def test_a_drawn_arc_names_the_difference_in_the_flat_pattern():
    path, one, other, _, _ = SHEETS["arc", "left"]
    sketch, curves = profile_sketch(path)
    model = exported(sketch, contour(curves, folded(one, other, 0, 40)))
    # pi/2 * (0.5 - 0.44) * 1.5
    assert any("0.1414 mm longer than the K-factor gives" in note for note in model["warnings"])


def test_the_side_follows_the_order_of_the_curves():
    """SolidCraft starts at the free end of the first curve in the list, here the other end."""
    path, one, other, _, _ = SHEETS["L", "left"]
    sketch, curves = profile_sketch(path)
    entry = exported(sketch, contour(curves[::-1], folded(one, other, 0, 40)))["timeline"][-1]
    assert (entry["curves"], entry["flip"]) == (["l2", "l1"], False)


@pytest.mark.parametrize("bottom, top, reverse, symmetric", [
    (0, 40, False, False), (-40, 0, True, False), (-20, 20, False, True)])
def test_the_width_of_a_contour_flange(bottom, top, reverse, symmetric):
    path, one, other, _, _ = SHEETS["L", "right"]
    sketch, curves = profile_sketch(path)
    entry = exported(sketch, contour(curves, folded(one, other, bottom, top)))["timeline"][-1]
    assert (entry["distance_mm"], entry["reverse"], entry["symmetric"]) == (40, reverse, symmetric)
    assert entry["flip"] is False


@pytest.mark.parametrize("plane", ["XY", "XZ"])
def test_a_sheet_that_begins_off_its_sketch_gets_a_sketch_there(plane):
    path, one, other, _, _ = SHEETS["L", "right"]
    sketch, curves = profile_sketch(path, plane)
    *_, drawn, copied, entry = exported(sketch, contour(curves, folded(one, other, -10, 30, plane)))["timeline"]
    assert (entry["distance_mm"], entry["reverse"], entry["symmetric"]) == (40, False, False)
    assert entry["sketch"] == copied["id"] != drawn["id"]
    assert (copied["plane"]["standard"], copied["plane"]["offset_mm"]) == (plane, -10)
    assert copied["lines"] == drawn["lines"]


@pytest.mark.parametrize("clockwise", [False, True])
def test_a_single_arc_runs_counterclockwise(clockwise):
    drawn = [(20, 0), ((0, 0), (-20, 0), (0, 20))]
    outside = [(21.5, 0), ((0, 0), (-21.5, 0), (0, 21.5))]
    sketch, curves = profile_sketch(drawn, clockwise=clockwise)
    entry = exported(sketch, contour(curves, folded(drawn, outside, 0, 40)))["timeline"][-1]
    assert (entry["kind"], entry["flip"]) == ("sheet_contour", False)
    # The other half of the same circles has the same corners.
    below = [[path[0], (*path[1][:2], (0, -path[1][2][1]))] for path in (drawn, outside)]
    entry = exported(sketch, contour(curves, folded(*below, 0, 40)))["timeline"][-1]
    assert entry["kind"] == "unsupported" and "fit neither side" in entry["reason"]


def test_a_contour_flange_with_its_own_bend_radius():
    path, one, other, _, _ = SHEETS["L", "left"]
    sketch, curves = profile_sketch(path)
    body, rule = folded(one, other, 0, 40), sheet_rule(bendRadius=fakes.param(0.1))
    own = NS(isOverridden=True, bendRadius=fakes.param(0.3))
    entry = exported(sketch, contour(curves, body, rule, bendRadiusOverride=own))["timeline"][-1]
    assert (entry["radius_mm"], entry["rule"]["bend_radius"]) == pytest.approx((3, 1))
    entry = exported(sketch, contour(curves, body, rule))["timeline"][-1]
    assert entry["kind"] == "unsupported" and "a bend radius of 1 mm" in entry["reason"]


@pytest.mark.parametrize("change, stated", [
    ({}, {"bend_relief_shape": "tear"}),
    ({"reliefShape": 0, "reliefWidth": fakes.param(0.2), "reliefDepth": fakes.param(0.1)},
     {"bend_relief_shape": "rectangular", "relief_width": 2, "relief_depth": 1}),
    ({"reliefShape": 2}, {}),
    ({"gap": fakes.param(0.07)}, {"bend_relief_shape": "tear", "gap": 0.7}),
])
def test_the_rule_of_a_contour_flange(change, stated):
    path, one, other, _, _ = SHEETS["L", "left"]
    sketch, curves = profile_sketch(path)
    rule = exported(sketch, contour(curves, folded(one, other, 0, 40), sheet_rule(**change)))["timeline"][-1]["rule"]
    found = {key: value for key, value in rule.items() if "relief" in key or key == "gap"}
    assert {k: v for k, v in found.items() if isinstance(v, str)} == {k: v for k, v in stated.items() if isinstance(v, str)}
    assert {k: v for k, v in found.items() if not isinstance(v, str)} == pytest.approx(
        {k: v for k, v in stated.items() if not isinstance(v, str)})


def refusal(path, one, other, change=lambda body: None, **attrs):
    sketch, curves = profile_sketch(path)
    body = folded(one, other, 0, 40)
    change(body)
    entry = exported(sketch, contour(curves, body, **attrs))["timeline"][-1]
    assert entry["kind"] == "unsupported"
    return entry["reason"]


def test_a_contour_flange_whose_faces_differ_is_refused():
    path, one, other, _, _ = SHEETS["L", "left"]
    # 2 sides with 3 faces each, 2 ends, and 2 edges along the profile
    reason = refusal(path, one, other, lambda body: body.faces.append(body.faces[0]))
    assert "at most 10 of 10 faces" in reason and "the body has 11" in reason
    assert "the body has 9" in refusal(path, one, other, lambda body: body.faces.pop())
    assert "at a thickness of 2 mm" in refusal(path, one, other, rule=sheet_rule(thickness=fakes.param(0.2)))
    assert "K-factor of its sheet metal rule" in refusal(path, one, other, rule=sheet_rule(kFactor=None))


def test_a_contour_flange_on_an_earlier_body_is_refused():
    path, one, other, _, _ = SHEETS["L", "left"]
    sketch, curves = profile_sketch(path)
    body = folded(one, other, 0, 40)
    model = exported(sketch, contour(curves, body), contour(curves, body))
    first, second = (next(row for row in model["timeline"] if row["name"] == name) for name in ("Flange1", "Flange2"))
    assert first["kind"] == "sheet_contour"
    assert "built onto Bracket, a body from an earlier step" in second["reason"]


@pytest.mark.parametrize("path, words", [
    ([(0, 0), (30, 0), ((20, 0), (20, 10))], "isn't tangent"),
    ([(0, 0), (30, 0), (30, 20), (0, 0)], "a closed loop"),
    ([(0, 0), (30, 0), (10, 0)], "turn back"),
])
def test_a_profile_that_no_sheet_follows_is_refused(path, words):
    _, one, other, _, _ = SHEETS["L", "left"]
    assert words in refusal(path, one, other)


def test_a_suppressed_contour_flange_is_refused():
    path, one, other, _, _ = SHEETS["L", "left"]
    sketch, curves = profile_sketch(path)
    entry = exported(sketch, contour(curves, folded(one, other, 0, 40)), suppressed=True)["timeline"][-1]
    assert entry["kind"] == "unsupported" and "it is suppressed" in entry["reason"]
