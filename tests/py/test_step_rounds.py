"""Measured S-curves on made-up low walls; no predicted cylinder positions."""

import copy
import math

import pytest

import fakes
from extract import step_rounds, versions
from extract.common import Context
from extract.features import Unsupported, extract_fillet
from extract.model import _extract_part
from fakes import NS, obj
from test_extract import box_design, validate
from test_fillet_faces import fusion  # noqa: F401
from test_rule_fillet import Wall, cylinder, edge_set


class LowStep(Wall):
    def flat(self, normal, point, kind="Plane"):
        return super().flat(tuple(-v for v in normal), point, kind)

    def __init__(self, lean=0, shift=0, short=False, tilted_outer=0):
        # Wall is from (0, 0) to (3, lean) mm in the cross-section.
        # Material is to the right of the old outline as followed upward.
        self.shift = shift
        top_x = 3 + tilted_outer * 20
        super().__init__([(shift, -(.1 if short else 2)), (shift, 0),
                          (shift + .3, lean / 10), (shift + top_x / 10, lean / 10 + 2),
                          (shift + 4, lean / 10 + 2), (shift + 4, -2)])
        self.convex, self.concave = self.edges[1:3]

    def fillet(self, radii=(8, 8), free=()):
        return obj("FilletFeature", edgeSets=[edge_set(radii[0] / 10, self.convex),
                                             edge_set(radii[1] / 10, self.concave), *free])

    def result(self, radii=(8, 8), low=-4, outer_slope=0):
        a, b = radii
        # These axes stand in for measurements, not a prediction by the reader.
        # In the slanted outer case choose the second axis on the offset line,
        # then intersect that line with a circle about the first axis.
        c = (self.shift + a / 10, low / 10)
        normal = (-1 / math.hypot(1, outer_slope), outer_slope / math.hypot(1, outer_slope))
        base = (self.shift + .3 + b / 10 * normal[0],
                self.outline[2][1] + b / 10 * normal[1])
        direction = (outer_slope, 1)
        delta = [base[i] - c[i] for i in (0, 1)]
        aa = sum(d * d for d in direction)
        bb = 2 * sum(x * y for x, y in zip(delta, direction))
        cc = sum(x * x for x in delta) - ((a + b) / 10) ** 2
        t = (-bb + math.sqrt(bb * bb - 4 * aa * cc)) / (2 * aa)
        d = tuple(base[i] + t * direction[i] for i in (0, 1))
        faces = [cylinder(*c, a / 10, lambda way: True),
                 cylinder(*d, b / 10, lambda way: True, inward=True)]
        for face in faces:
            face.body = self.body
        touch = tuple(x + a / (a + b) * (y - x) for x, y in zip(c, d))
        tangent0 = (self.shift, c[1])
        tangent1 = (d[0] - b / 10 * normal[0], d[1] - b / 10 * normal[1])
        for p, own in ((tangent0, [faces[0]]), (touch, faces), (tangent1, [faces[1]])):
            self.line((p[0], 0, p[1]), (p[0], 5, p[1]), *own)
        return faces


def read(block, faces, radii=(8, 8), trying=True, free=()):
    ctx = Context()
    ctx.trying = trying
    entry = extract_fillet(block.fillet(radii, free), "t3", "Round", False, ctx)
    before = copy.deepcopy({k: v for k, v in entry.items() if not k.startswith("_")})
    entry.pop("_narrow_rounds", None)
    if "_step_rounds" in entry:
        step_rounds.settle(NS(faces=faces), entry, ctx)
    return entry, before, ctx


def steps(entry):
    return entry["other_ways"][-1]["steps"]


def profiles(entry):
    made = steps(entry)
    for sketch, extrude in zip(made[::2], made[1::2]):
        curves = {c["id"]: c for c in sketch["lines"] + sketch["arcs"]}
        for profile in extrude["profiles"]:
            path = [curves[cid] for cid in profile["loops"][0]["curves"]]
            yield extrude["operation"], [dict(c, sweep=math.radians(c["sweep_deg"]))
                                        if "sweep_deg" in c else c for c in path]


def numeric_area(path, count=2000):
    # Independent polygonal integration, rather than the production arc integral.
    points = []
    for curve in path:
        if "center" not in curve:
            points.append(curve["start"])
            continue
        c, r = curve["center"], curve["radius_mm"]
        a = math.atan2(curve["start"][1] - c[1], curve["start"][0] - c[0])
        points.extend((c[0] + r * math.cos(a + curve["sweep"] * i / count),
                       c[1] + r * math.sin(a + curve["sweep"] * i / count)) for i in range(count))
    return sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(points, points[1:] + points[:1])) / 2


@pytest.mark.parametrize("lean,radii,slope", [(0, (8, 8), 0), (3, (12, 12), 0),
                                               (0, (9, 7), 0), (0, (8, 8), .1)])
def test_exact_regions_and_signed_cross_section_change(lean, radii, slope):
    block = LowStep(lean, tilted_outer=slope)
    faces = block.result(radii, outer_slope=slope)
    entry, before, ctx = read(block, faces, radii)
    assert ctx.narrow_round_ways
    assert entry["edge_sets"] == before["edge_sets"]
    assert entry["other_ways"][:-1] == before["other_ways"]
    assert [s["operation"] for s in steps(entry) if s["kind"] == "extrude"] == ["join", "cut"]
    signed = 0
    for operation, path in profiles(entry):
        area = step_rounds._area(path)
        assert area == pytest.approx(numeric_area(path), abs=2e-6)
        for curve, following in zip(path, path[1:] + path[:1]):
            assert curve["end"] == following["start"]
            if "center" in curve:
                assert all(math.dist(curve[p], curve["center"]) == pytest.approx(curve["radius_mm"], abs=1e-8)
                           for p in ("start", "end"))
        signed += abs(area) * (1 if operation == "join" else -1)
    # Independent complete cross-section: close old and new boundaries on the right.
    # World outline uses x,z; reconstruct the new boundary directly from measured axes.
    c, d = [(f.geometry.origin.x * 10, f.geometry.origin.z * 10) for f in faces]
    a, b = radii
    touch = [x + a / (a + b) * (y - x) for x, y in zip(c, d)]
    normal = (-1 / math.hypot(1, slope), slope / math.hypot(1, slope))
    t0, t1 = [0, c[1]], [d[i] - b * normal[i] for i in (0, 1)]
    arc0 = step_rounds._arc(c, a, t0, touch, -1)
    arc1 = step_rounds._arc(d, b, touch, t1, 1)
    old = [step_rounds._line(p, q) for p, q in zip([t0, [0, 0], [3, lean]], [[0, 0], [3, lean], t1])]
    closure = [step_rounds._line(t1, [40, t1[1]]), step_rounds._line([40, t1[1]], [40, t0[1]]),
               step_rounds._line([40, t0[1]], t0)]
    change = abs(numeric_area([arc0, arc1] + closure)) - abs(numeric_area(old + closure))
    assert signed == pytest.approx(change, abs=3e-6)
    for sketch, extrude in zip(steps(entry)[::2], steps(entry)[1::2]):
        assert extrude["targets"] == ["Body1"]
        assert extrude["extent"]["distance_mm"] == pytest.approx(50)
        assert extrude["extent"]["direction"] == "negative"
    model = _extract_part(fakes.fake_app(), box_design([])[0])
    model["timeline"].append(entry)
    validate(model)


@pytest.mark.parametrize("low", [-2, -6])
def test_axes_are_measured_even_when_their_common_offset_changes(low):
    block = LowStep()
    entry, _, ctx = read(block, block.result(low=low))
    assert ctx.narrow_round_ways
    centers = [c["center"] for s in steps(entry) if s["kind"] == "sketch" for c in s["arcs"]]
    # Local coordinates: x runs along the wall; y is its outward normal (+z).
    assert any(c == pytest.approx([8, low]) for c in centers)


def test_a_zero_area_cut_is_left_out():
    block = LowStep()
    entry, _, ctx = read(block, block.result(low=0))
    assert ctx.narrow_round_ways
    assert len(steps(entry)) == 2
    assert steps(entry)[1]["operation"] == "join"
    operation, path = next(profiles(entry))
    assert step_rounds._area(path) == pytest.approx(numeric_area(path), abs=2e-6)


def test_the_perpendicular_cut_has_the_exact_circular_segment_area():
    block = LowStep()
    entry, _, _ = read(block, block.result())
    cut = sum(abs(step_rounds._area(path)) for operation, path in profiles(entry) if operation == "cut")
    # Integral from -4 to 0 of 8 - sqrt(8**2 - (y + 4)**2).
    assert cut == pytest.approx(32 - 2 * math.sqrt(48) - 32 * math.asin(.5), abs=1e-12)


@pytest.mark.parametrize("change", ["missing", "doubled", "not_touching", "almost_touching", "wrong_radius", "wrong_axis",
                                      "no_ridge", "short_ridge", "inward", "wrong_body"])
def test_no_offer_unless_every_cylinder_is_unique_and_proven(change):
    block = LowStep()
    faces = block.result()
    if change == "missing":
        faces.pop()
    elif change == "doubled":
        faces.append(copy.deepcopy(faces[0]))
    elif change == "not_touching":
        faces[1].geometry.origin.z += .01
    elif change == "almost_touching":
        faces[1].geometry.origin.z += .00005
    elif change == "wrong_radius":
        faces[0].geometry.radius += .01
    elif change == "wrong_axis":
        faces[1].geometry.axis.x += .01
    elif change == "no_ridge":
        faces[0].edges = faces[0].edges[:1]
    elif change == "short_ridge":
        faces[0].edges[1].endVertex.geometry.y -= .1
    elif change == "inward":
        faces[0].evaluator.getNormalAtPoint = lambda p: (True, fakes.pt(0, 0, 1))
    elif change == "wrong_body":
        faces[0].body = NS(name="Elsewhere")
    entry, before, ctx = read(block, faces)
    assert entry == before and not ctx.narrow_round_ways


@pytest.mark.parametrize("change", ["short_outer", "end_plane", "different_ends", "corner", "hole_in_the_wall"])
def test_input_limits_get_no_offer(change):
    block = LowStep(short=change == "short_outer")
    faces = block.result()
    free = []
    if change == "end_plane":
        block.ends[1].geometry.normal.z += .1
    elif change == "different_ends":
        block.concave.endVertex.geometry.y -= .1
    elif change == "corner":
        free = [edge_set(.1, block.rims[0][1])]
    elif change == "hole_in_the_wall":
        block.faces[1].loops.append(NS(edges=[]))
    entry, before, ctx = read(block, faces, free=free)
    assert entry == before and not ctx.narrow_round_ways


@pytest.mark.parametrize("side", [0, 2])
def test_an_outer_face_may_be_larger_than_the_wall(side):
    # The face goes on past one end of the wall and also to the other side of it, and it has a hole.
    plain, _, _ = read(LowStep(), LowStep().result())
    block = LowStep()
    face = block.faces[side]
    x = 0 if side == 0 else .3
    corners = [(x, 5, 0), (x, 9, 0), (x, 9, -2), (x, 9, 2)]
    for a, b in zip(corners, corners[1:]):
        block.line(a, b, face)
    face.loops.append(NS(isOuter=False, edges=[]))
    entry, _, ctx = read(block, block.result())
    assert ctx.narrow_round_ways and steps(entry) == steps(plain)


def test_an_unreadable_finished_face_preserves_the_existing_tries():
    class Broken(NS):
        @property
        def edges(self):
            raise RuntimeError("unreadable")
    block = LowStep()
    faces = block.result()
    faces[0] = Broken(geometry=faces[0].geometry, body=block.body)
    entry, before, ctx = read(block, faces)
    assert entry == before and not ctx.narrow_round_ways


def test_two_pairs_and_two_free_edges_are_one_atomic_offer():
    blocks = [LowStep(shift=s) for s in (0, 10)]
    faces = [face for block in blocks for face in block.result()]
    free_edges = [blocks[0].edges[4], blocks[1].edges[5]]
    fillet = obj("FilletFeature", edgeSets=[es for block in blocks for es in block.fillet().edgeSets] +
                 [edge_set(.1, free_edges[0]), edge_set(.2, free_edges[1])])
    ctx = Context()
    ctx.trying = True
    entry = extract_fillet(fillet, "t3", "Round", False, ctx)
    before = copy.deepcopy({k: v for k, v in entry.items() if not k.startswith("_")})
    prepared = entry["_step_rounds"]
    free_points = [[v * 10 for v in (e.pointOnEdge.x, e.pointOnEdge.y, e.pointOnEdge.z)] for e in free_edges]
    # These selections must never be read again after the marker moves.
    for edge in free_edges:
        del edge.pointOnEdge
    step_rounds.settle(NS(faces=faces), entry, ctx)
    assert len(steps(entry)) == 9
    free = steps(entry)[-1]
    assert free["kind"] == "fillet" and not free["tangent_chain"]
    assert free["edge_sets"] == [dict(radius_mm=r, edges=[dict(point=p)]) for r, p in zip((1, 2), free_points)]
    assert entry["other_ways"][:-1] == before["other_ways"]
    bad = {**before, "_step_rounds": prepared}
    step_rounds.settle(NS(faces=faces[:-1]), bad, ctx)
    assert bad == before


def test_first_reading_still_refuses_the_whole_wall_word_for_word():
    block = LowStep()
    with pytest.raises(Unsupported, match="^the rounds of two edges overlap on the wall between them, "
                                         "and the first one uses up the whole wall$"):
        read(block, block.result(), trying=False)


def test_timeline_settles_only_after_marker_and_leaves_no_private_fields():
    block = LowStep()
    faces = block.result()
    holder = []

    class Fillet(NS):
        @property
        def faces(self):
            assert holder[0].timeline.markerPosition == 3
            return faces
    fillet = Fillet(objectType="adsk::fusion::FilletFeature", edgeSets=block.fillet().edgeSets)
    holder.append(box_design([fakes.timeline_object(fillet, "Round")])[0])
    reading = versions.Reading(trying=True)
    model = _extract_part(fakes.fake_app(), holder[0], reading=reading)
    validate(model)
    entry = model["timeline"][-1]
    assert reading.ctx.narrow_round_ways
    assert all(not k.startswith("_") for k in entry)
    assert len(steps(entry)) == 4
