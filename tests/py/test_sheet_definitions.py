"""Hems, contour flanges, and edge flanges as Fusion's own objects describe them."""

import math

import pytest

import fakes
from extract import extract_design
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


@pytest.mark.parametrize("direction, words", [(0, "to one side"), (1, "to two sides"), (2, "symmetric")])
def test_a_contour_flange_is_refused_with_its_direction(direction, words):
    definition = obj("ContourFlangeFeatureDefinition", direction=direction, orientation=0, profiles=[],
                     distance=fakes.param(2))
    entry = last(obj("FlangeFeature", definitionType=3, definition=definition), "Flange1")
    assert entry["kind"] == "unsupported"
    assert f"contour flange {words}: which side of its profile" in entry["reason"]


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


def folded(p):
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
    assert shape == folded(p)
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
    assert shape == folded(p)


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
    assert shape == folded(entry["parameters"])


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
    return obj("BRepFace", entityToken=name, body=NS(name=body), area=9.0, pointOnFace=pt(*spot),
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
