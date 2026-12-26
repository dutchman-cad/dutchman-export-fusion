"""Hems, contour flanges, and edge flanges as Fusion's own objects describe them."""

import math

import pytest

import fakes
from extract import contour_flange, extract_design
from fakes import NS, obj
from test_extract import (_base_flange, _edge_definition, _edge_of, _flange, _override, _rule, _vertex,
                          _width_edge, box_design, pt, validate)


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


def test_a_rule_that_solidcraft_refuses_is_refused():
    """SolidCraft makes no rule with a bend radius of zero or a gap under 0.01 mm, whatever the sheet needs."""
    straight = [(0, 0), (30, 0)]
    both = (straight, [(0, 1.5), (30, 1.5)])
    assert "bend radius of its sheet metal rule is zero" in refusal(
        straight, *both, rule=sheet_rule(bendRadius=fakes.param(0)))
    path, one, other, _, _ = SHEETS["L", "left"]
    own = NS(isOverridden=True, bendRadius=fakes.param(0.3))
    assert "bend radius of its sheet metal rule is zero" in refusal(
        path, one, other, rule=sheet_rule(bendRadius=fakes.param(0)), bendRadiusOverride=own)
    assert "gap of its sheet metal rule is 0 mm" in refusal(path, one, other, rule=sheet_rule(gap=fakes.param(0)))


def test_a_refused_contour_flange_tells_what_fusion_says():
    """The curves of a broken step are empty, and Fusion says why."""
    path, one, other, _, _ = SHEETS["L", "left"]
    sketch, curves = profile_sketch(path)
    step = contour(curves, folded(one, other, 0, 40))
    step.definition.profiles = []
    objects = [fakes.timeline_object(sketch, "Section"), fakes.timeline_object(step, "Flange1")]
    objects[1].healthState, objects[1].errorOrWarningMessage = 2, "Lost profile"
    reason = extract_design(fakes.fake_app(), box_design(objects)[0])["timeline"][-1]["reason"]
    assert reason.startswith("FlangeFeature Flange1: contour flange: Fusion doesn't list the curves")
    assert "Lost profile" in reason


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


# Edge flanges on a sheet of 40 x 30 mm, thickness 1, inner radius 2, K 0.44, 12 mm high from the
# outer faces. Everything below is worked out by hand from these, in mm:
#   leg past the bend = 12 - 3 tan(a/2): 9 at 90 degrees, 12 - sqrt(3) at 60
#   length of the bend in the flat = a (2 + 0.44): 3.8327430 at 90 degrees, 2.5551620 at 60
SIZE = dict(thickness=fakes.param(0.1), bendRadius=fakes.param(0.2))


def bend(lo, hi, inset, y=0.0, inward=1):
    """The two cylinders of a bend whose start lies `inset` mm inside the edge at y (y in cm)."""
    axis = y + inward * inset / 10
    return [NS(geometry=obj("Cylinder", axis=pt(1, 0, 0), radius=r, origin=pt(lo, axis, 0.3)),
               vertices=[_vertex(lo, axis, 0.1), _vertex(hi, axis, 0.1)]) for r in (0.2, 0.3)]


def edge(free=(False, False), y=0.0):
    """An edge along x of the sheet's top; `free` says at which ends the sheet stops with it."""
    made = _width_edge(z=0.1) if y == 0 else _edge_of((0, y, 0.1), (4, y, 0.1), normal=(0, 1, 0))
    for vertex, x, ends in zip((made.startVertex, made.endVertex), (0, 4), free):
        side = _edge_of((x, y, 0.1), (x, 1.5 if ends else -1.5, 0.1))
        vertex.edges = [made, side, _edge_of((x, y, 0.1), (x, y, 0.0))]
    made.body = NS(name="Plate")
    return made


def flanges(definitions, faces, degrees=90, rule=None, base_rule=None, **change):
    """The base flange and the steps of the edge flange after it."""
    rule = _rule(name="Rule", **{**SIZE, **(rule or {})})
    base_rule = rule if base_rule is None else _rule(name="Rule", **{**SIZE, **base_rule})
    sketch, base = _base_flange(parentComponent=NS(activeSheetMetalRule=base_rule))
    feature = _flange(definitions, faces=faces, distance=fakes.param(1.2), angle=fakes.param(math.radians(degrees)),
                      parentComponent=NS(activeSheetMetalRule=rule), **change)
    design, _ = box_design([fakes.timeline_object(sketch, "Sketch2"), fakes.timeline_object(base, "Base"),
                            fakes.timeline_object(feature, "Flange1")])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    at = next(n for n, row in enumerate(model["timeline"]) if row["name"] == "Base")
    return model["timeline"][at], model["timeline"][at + 1:]


def flange_sizes(p):
    """The flat length, and the depth and height of the folded box, that SolidCraft's sheet.flange
    makes of these parameters by the meaning that its command states for each position."""
    turn, tangent = math.radians(p["angle"]), math.tan(math.radians(p["angle"]) / 2)
    start = {"inside": 3 * tangent, "outside": 0, "material_outside": 2 * tangent,
             "tangent": 3 * math.sin(min(turn, math.pi / 2))}[p["position"]] - p.get("offset", 0)
    leg = p["height"] - 3 * tangent
    out, up = [0], [1]
    for r in (2, 3):
        for a in [turn] + ([math.pi / 2] if turn > math.pi / 2 else []):
            out.append(r * math.sin(a) - start)
            up.append(3 - r * math.cos(a))
        out.append(r * math.sin(turn) + leg * math.cos(turn) - start)
        up.append(3 - r * math.cos(turn) + leg * math.sin(turn))
    return pytest.approx((30 - start + turn * 2.44 + leg, 30 + max(out), max(up)), abs=1e-6)


@pytest.mark.parametrize("number, degrees, inset, position, offset, shape", [
    # Tangent to Side: the bend starts 2 + 1 = 3 inside the edge. Flat at 90 degrees:
    # 27 + 3.8327430 + 9. At 60: 27 + 2.5551620 + 10.2679492, and the flange's outer end stands
    # 3 sin 60 + 10.2679492 cos 60 - 3 = 3 + sqrt(3) past the edge. The top is the inner end,
    # 3 - 2 cos 60 + 10.2679492 sin 60 = 10.8923048 above the sheet's lower face.
    (4, 90, 3, "tangent", None, (39.8327430, 30, 12)),
    (4, 60, 3, "tangent", -0.4019238, (39.8231112, 34.7320508, 10.8923048)),
    (4, 120, 3, "tangent", None, (38.9141716, 30, 10.3923048)),
    # Legacy: 2 tan(a/2) + 1 / sin(a), so 3 at 90 degrees and 4 / sqrt(3) at 60.
    (0, 90, 3, "material_outside", -1, (39.8327430, 30, 12)),
    (0, 60, 2.3094011, "material_outside", -1.1547005, (40.5137101, 35.4226497, 10.8923048)),
])
def test_a_shifted_bend_position_is_worked_out_and_checked(number, degrees, inset, position, offset, shape):
    _, [entry] = flanges([_edge_definition(edge())], bend(0, 4, inset), degrees, bendPositionType=number)
    assert entry["kind"] == "sheet_flange", entry
    p = entry["parameters"]
    assert p["position"] == position
    assert p.get("offset") == (None if offset is None else pytest.approx(offset, abs=1e-6))
    assert shape == flange_sizes(p)
    assert "_width" not in entry and "start_setback" not in p


@pytest.mark.parametrize("number, name", [(4, "Tangent to Side"), (0, "Legacy")])
def test_a_bend_that_starts_elsewhere_is_refused(number, name):
    _, [entry] = flanges([_edge_definition(edge())], bend(0, 4, 2.5), bendPositionType=number)
    assert entry["kind"] == "unsupported"
    assert f"Flange1: bend position {name} is not supported yet here" in entry["reason"]
    assert "2.5 mm inside the edge, and 3 mm was expected" in entry["reason"]


@pytest.mark.parametrize("degrees, inset, shape", [
    # Inside: the bend starts 3 tan(a/2) inside the edge, so 3 at 90 degrees and sqrt(3) at 60.
    (90, 3, (39.8327430, 30, 12)), (60, 1.7320508, (41.0910604, 36, 10.8923048))])
@pytest.mark.parametrize("width, lo, hi, setbacks", [
    (1, 1.0, 3.0, (10, 10)),  # symmetric, 20 mm about the middle
    (1, 0.5, 2.5, (5, 15)),   # symmetric, 20 mm about a point at 15 mm
    (2, 0.5, 2.5, (5, 15)),   # 15 mm to one side of the middle and 5 mm to the other
    (3, 0.0, 2.8, (0, 12)),   # one offset
])
def test_each_width_is_read_from_the_bend(width, lo, hi, setbacks, degrees, inset, shape):
    _, [entry] = flanges([_edge_definition(edge(), width)], bend(lo, hi, inset), degrees)
    assert entry["kind"] == "sheet_flange", entry
    p = entry["parameters"]
    assert (p["start_setback"], p["end_setback"]) == pytest.approx(setbacks)
    assert shape == flange_sizes(p)


def test_edges_with_other_widths_become_steps_of_their_own():
    definitions = [_edge_definition(edge(), 1), _edge_definition(edge(y=3.0))]
    _, steps = flanges(definitions, bend(1.0, 3.0, 3) + bend(0, 4, 3, y=3.0, inward=-1))
    assert [step["name"] for step in steps] == ["Flange1_e1", "Flange1_e2"], steps
    rows = [step["parameters"] for step in steps]
    assert [row["name"] for row in rows] == ["Flange1_e1", "Flange1_e2"]
    assert [row["edges"] for row in rows] == [[[20, 0, 1]], [[20, 30, 1]]]
    assert [(row["start_setback"], row["end_setback"]) for row in rows] == [(10, 10), (0, 0)]


RELIEF = dict(reliefShape=0, reliefWidth=fakes.param(0.3), reliefDepth=fakes.param(0.4))


@pytest.mark.parametrize("degrees, inset, shape", [
    (90, 3, (39.8327430, 30, 12)), (60, 1.7320508, (41.0910604, 36, 10.8923048))])
@pytest.mark.parametrize("rule, override", [
    (RELIEF, None), (RELIEF, (0.3, 0.4)), (dict(reliefShape=1), (0.3, 0.4))])
def test_a_straight_relief_goes_on_the_rule_of_its_sheet(rule, override, degrees, inset, shape):
    change = {} if override is None else dict(bendReliefOverride=_override(
        True, shape=0, width=fakes.param(override[0]), depth=fakes.param(override[1])))
    base, [entry] = flanges([_edge_definition(edge(), 1)], bend(1.0, 3.0, inset), degrees, rule, **change)
    assert entry["kind"] == "sheet_flange", entry
    assert (base["bend_relief_shape"], base["relief_width_mm"], base["relief_depth_mm"]) == (
        "rectangular", pytest.approx(3), pytest.approx(4))
    assert entry["parameters"]["bend_relief_shape"] == "rectangular"
    assert entry["relief_rule"]["relief_width"] == base["relief_width_mm"]
    assert entry["relief_rule"]["relief_depth"] == base["relief_depth_mm"]
    assert shape == flange_sizes(entry["parameters"])


@pytest.mark.parametrize("span, free, change, reason", [
    ((1.0, 3.0), (True, True), dict(bendReliefOverride=_override(
        True, shape=0, width=fakes.param(0.2), depth=fakes.param(0.4))), "SolidCraft keeps one size for a sheet"),
    ((1.0, 3.0), (True, True), dict(bendReliefOverride=_override(True, shape=0)), "without its width and depth"),
    ((1.0, 3.0), (True, True), dict(bendPositionType=4), "with bend position Tangent to Side or Legacy"),
    ((0.2, 3.8), (True, True), {}, "narrower than the relief of 3 mm"),
    ((0.0, 3.0), (False, True), {}, "where the sheet runs on past the end of the edge"),
])
def test_an_unmeasured_straight_relief_is_refused(span, free, change, reason):
    _, [entry] = flanges([_edge_definition(edge(free), 1)], bend(*span, 3), rule=RELIEF, **change)
    assert entry["kind"] == "unsupported"
    assert reason in entry["reason"], entry["reason"]


def test_a_straight_relief_needs_no_strip_at_a_free_end():
    _, [entry] = flanges([_edge_definition(edge((True, True)), 3)], bend(0, 3.0, 3), rule=RELIEF)
    assert entry["kind"] == "sheet_flange", entry
    assert (entry["parameters"]["start_setback"], entry["parameters"]["end_setback"]) == (0, 10)


def plate(name, normal, spot, ends, body="Plate"):
    """A flat face of the sheet with one of its edges, in cm."""
    return obj("BRepFace", token=name, body=NS(name=body), area=9.0, pointOnFace=pt(*spot),
               geometry=obj("Plane"), evaluator=NS(getNormalAtPoint=lambda point: (True, pt(*normal))),
               edges=[NS(startVertex=_vertex(*ends[0]), endVertex=_vertex(*ends[1]))])


def join(*faces):
    for face in faces:
        face.tangentiallyConnectedFaces = [other for other in faces if other is not face]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("inner", [True, False])
def test_unequal_setbacks_at_the_far_edge_of_another_flange(inner, reverse):
    # A flange stands up at y = 0, 12 mm high. Its inner face, at y = 1, goes on from the top of the
    # sheet, and its outer face, at y = 0, from the bottom, which is the sketch plane. Laid flat, the
    # flange lies at y < 0, so walking with the sheet on the left goes toward +x on both faces.
    y, normal, level = (0.1, (0, 1, 0), 0.1) if inner else (0.0, (0, -1, 0), 0.0)
    sheet = plate("sheet", (0, 0, 1 if inner else -1), (2, 1.5, level), ((4, 3, level), (0, 3, level)))
    side = plate("side", normal, (2, y, 0.8), ((0, y, 1.2), (4, y, 1.2)))
    join(sheet, side)
    wall = NS(area=0.4, evaluator=NS(getNormalAtPoint=lambda point: (True, pt(0, 0, 1))))
    ends = [(4, y, 1.2), (0, y, 1.2)] if reverse else [(0, y, 1.2), (4, y, 1.2)]
    far = _edge_of(*ends, faces=[wall, side])
    for vertex in (far.startVertex, far.endVertex):
        vertex.edges = [far, far, far]
    # The bend starts 3 mm inside the far edge, so its axis stands at z = 12 - 3 = 9.
    faces = [NS(geometry=obj("Cylinder", axis=pt(1, 0, 0), radius=r, origin=pt(0.5, 0.3, 0.9)),
                vertices=[_vertex(0.5, 0.3, 0.9), _vertex(2.8, 0.3, 0.9)]) for r in (0.2, 0.3)]
    _, [entry] = flanges([_edge_definition(far, 3)], faces)
    assert entry["kind"] == "sheet_flange", entry
    p = entry["parameters"]
    assert (p["start_setback"], p["end_setback"]) == pytest.approx((5, 12))

    sheet.body = side.body = NS(name="Other")
    _, [entry] = flanges([_edge_definition(far, 3)], faces)
    assert entry["kind"] == "unsupported" and "where smooth faces join the sheet to one" in entry["reason"]


# A plate of 50 x 40, and a profile that starts at a corner of its far end: for each one the sheet
# along both on the side of the plate, as its two faces, worked out by hand like the ones above.
ON_PLATE = {
    # The profile is outside the bend: the flats end 4.5 before the corner.
    "toward": ([(50, 0), (50, 25)], "left",
               [(0, 0), (45.5, 0), ((45.5, 4.5), (50, 4.5)), (50, 25)],
               [(0, 1.5), (45.5, 1.5), ((45.5, 4.5), (48.5, 4.5)), (48.5, 25)],
               [(25, "inside", "outer", True, (50, 0))]),
    # The profile is inside the bend: the flats end 3 before the corner.
    "away": ([(50, 0), (50, 25)], "right",
             [(0, 0), (47, 0), ((47, 3), (50, 3)), (50, 25)],
             [(0, -1.5), (47, -1.5), ((47, 3), (51.5, 3)), (51.5, 25)],
             [(25, "material_outside", "inner", False, (50, 0))]),
    "step": ([(50, 0), (50, 25), (80, 25)], "left",
             [(0, 0), (45.5, 0), ((45.5, 4.5), (50, 4.5)), (50, 22), ((53, 22), (53, 25)), (80, 25)],
             [(0, 1.5), (45.5, 1.5), ((45.5, 4.5), (48.5, 4.5)), (48.5, 22), ((53, 22), (53, 26.5)), (80, 26.5)],
             [(25, "inside", "outer", True, (50, 0)), (30, "material_outside", "inner", False, (50, 25))]),
}


def plate_faces(side, width=(0, 40), plane="XY"):
    across = 1.5 if side == "left" else -1.5
    return folded([(0, 0), (50, 0)], [(0, across), (50, across)], *width, plane=plane).faces


def on_plate(shape, plane="XY", profile=None, change=lambda body: None, reverse=False, width=(0, 40), rule=None,
             **attrs):
    """The model of a plate and of the contour flange that goes on from it."""
    path, side, one, other, _ = ON_PLATE[shape]
    sketch, curves = profile_sketch(profile or path, plane)
    after = folded(one, other, 0, 40, plane)
    change(after)
    timeline = None

    class Body(NS):
        """Like a body in Fusion: it has the faces of the timeline's position."""
        @property
        def faces(self):
            return after.faces if timeline.markerPosition == timeline.count else plate_faces(side, width, plane)

    class Component(NS):
        @property
        def bRepBodies(self):
            return [body] if timeline.markerPosition > 1 else []

    body = Body(**vars(fakes.fake_body("Plate", 3.0, 45.4, (2.5, 2.0, 0.075))))
    component = Component(name="Part", activeSheetMetalRule=rule or sheet_rule(id="Rule1"))
    design = fakes.fake_design([])
    design.allComponents = [component]
    base_sketch = fakes.box_sketch("plate")
    base = obj("FlangeFeature", definitionType=2, bodies=[body], parentComponent=component,
               definition=NS(profiles=[fakes.profile_for(base_sketch)], orientation=0), bendRadiusOverride=None)
    step = contour(curves[::-1] if reverse else curves, body, parentComponent=component, **attrs)
    design.timeline = timeline = fakes.Timeline([
        fakes.timeline_object(base_sketch, "Outline"), fakes.timeline_object(base, "Base"),
        fakes.timeline_object(sketch, "Section"), fakes.timeline_object(step, "Flange1")])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("plane", ["XY", "XZ"])
@pytest.mark.parametrize("shape", list(ON_PLATE))
def test_a_contour_flange_on_a_plate_becomes_edge_flanges(shape, plane, reverse):
    model = on_plate(shape, plane, reverse=reverse)
    rows = [row for row in model["timeline"] if row["name"].startswith("Flange1")]
    wanted = ON_PLATE[shape][-1]
    assert [row["kind"] for row in rows] == ["sheet_flange"] * len(wanted), rows
    assert [row["name"] for row in rows] == ["Flange1", "Flange1 Bend 2"][:len(wanted)]
    for row, (height, position, height_from, flip, (x, y)) in zip(rows, wanted):
        given = row["parameters"]
        assert given["edges"] == [pytest.approx([x, y, 20] if plane == "XY" else [x, 20, -y])]
        assert (given["height"], given["angle"], given["radius"]) == pytest.approx((height, 90, 3))
        assert (given["position"], given["height_from"], given["flip"]) == (position, height_from, flip)
    assert any("goes on from Plate" in note for note in model["warnings"])


@pytest.mark.parametrize("words, change", [
    ("fit neither side", dict(change=lambda body: body.faces.pop())),
    ("fit neither side", dict(bendRadiusOverride=NS(isOverridden=True, bendRadius=fakes.param(0.2)))),
    # Wider than the flange: the plate runs on past the bend.
    ("doesn't go on from Plate along that whole edge", dict(width=(0, 60))),
    ("has the same sheet metal rule", dict(rule=sheet_rule())),
])
def test_a_contour_flange_on_a_plate_that_isnt_proven_is_refused(words, change):
    assert any(words in note for note in on_plate("toward", **change)["warnings"])


def test_a_plate_is_told_from_other_bodies():
    faces = contour_flange._finished_faces(NS(faces=plate_faces("left")), {
        "origin": (0, 0, 0), "x_dir": (1, 0, 0), "y_dir": (0, 1, 0)})
    along, side, thickness, bottom, top = contour_flange.plate_of(faces, (50, 1.5))
    assert (along.start, along.end) == (pytest.approx((0, 1.5)), (50, 1.5))
    assert (side, thickness, bottom, top) == ("right", pytest.approx(1.5), 0, 40)
    assert contour_flange.plate_of(faces, (50, 0.75)) is None  # in the middle of its end
    assert contour_flange.plate_of(faces[:5], (50, 0)) is None
    leaning = [face._replace(corners=[(x + y, y, z) for x, y, z in face.corners]) for face in faces]
    assert contour_flange.plate_of(leaning, (50, 0)) is None


def test_a_sheet_of_its_own_that_only_touches_a_plate_stays_a_contour_flange():
    straight = [(50, 0), (80, 0)]
    own = NS(name="Own", faces=folded(straight, [(50, 1.5), (80, 1.5)], 0, 40).faces)
    row = on_plate("toward", profile=straight, bodies=[own])["timeline"][-1]
    assert (row["kind"], row["body_name"], row["flip"]) == ("sheet_contour", "Own", True)


@pytest.mark.parametrize("profile, words", [
    ([(50, 0), (80, 0)], "runs straight on from Plate"),
    ([(50, 0), ((50, 8), (58, 8)), (58, 28)], "its profile has an arc"),
])
def test_a_profile_that_edge_flanges_cant_follow_is_refused_on_a_plate(profile, words):
    assert any(words in note for note in on_plate("toward", profile=profile)["warnings"])
