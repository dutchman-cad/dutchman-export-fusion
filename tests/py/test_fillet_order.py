"""A convex and a concave edge on a wall too low for both of their rounds.

In Fusion the round picked first keeps its place and the other one gives way. SolidCraft always
favors the convex one within a step, so the step is split in the order of the picks. The part is a
block with one step in it: a wall at x = 6 cm from the floor at y = 2 cm up to the top.
"""

import math
import sys

import pytest

import fakes
from extract import extract_design
from fakes import NS, obj, pt
from test_extract import box_design, validate

LENGTH = 5


@pytest.fixture(autouse=True)
def fusion(monkeypatch):
    core = NS(Point3D=NS(create=pt))
    monkeypatch.setitem(sys.modules, "adsk", NS(core=core))
    monkeypatch.setitem(sys.modules, "adsk.core", core)


def face(name, normal, inside=lambda p: True, kind="Plane"):
    evaluator = NS(getParameterAtPoint=lambda p: (True, (p.x, p.y, p.z)), isParameterOnFace=inside,
                   getPointAtParameter=lambda at: (True, pt(*at)), getNormalAtPoint=lambda p: (True, pt(*normal)))
    return obj("BRepFace", token=name, geometry=obj(kind), evaluator=evaluator)


def line(a, b, *faces):
    edge = obj("BRepEdge", token=f"{a}{b}", faces=list(faces), geometry=obj("Line3D"),
               pointOnEdge=pt(*[(p + q) / 2 for p, q in zip(a, b)]),
               startVertex=NS(geometry=pt(*a)), endVertex=NS(geometry=pt(*b)))
    edge.tangentiallyConnectedEdges = [edge]
    return edge


class Step:
    def __init__(self, height=1.8, slant=0.0, wall_kind="Plane", gap=False):
        """`slant` leans the top, in degrees. With `gap` the face has nothing between the two edges."""
        high = 2 + height
        self.wall = face("wall", (1, 0, 0), lambda p: not gap and 2 <= p[1] <= high and 0 <= p[2] <= LENGTH, wall_kind)
        turn = math.radians(slant)
        self.top = face("top", (math.sin(turn), math.cos(turn), 0))
        self.floor, self.end = face("floor", (0, 1, 0)), face("end", (0, 0, 1))
        self.convex = line((6, high, 0), (6, high, LENGTH), self.top, self.wall)
        self.concave = line((6, 2, 0), (6, 2, LENGTH), self.floor, self.wall)
        self.corner = line((6, high, LENGTH), (0, high, LENGTH), self.top, self.end)
        self.far = line((0, 0, 0), (0, 0, LENGTH), face("left", (-1, 0, 0)), face("bottom", (0, -1, 0)))


def constant(radius, *edges, **kw):
    return obj("ConstantRadiusFilletEdgeSet", edges=list(edges), radius=fakes.param(radius), isTangentChain=True, **kw)


def fillets(*sets):
    fillet = obj("FilletFeature", name="Round", edgeSets=list(sets))
    model = extract_design(fakes.fake_app(), box_design([fakes.timeline_object(fillet, "Round")])[0])
    validate(model)
    return model["timeline"][2:]


def points(step):
    return [(s["radius_mm"], [e["point"] for e in s["edges"]]) for s in step["edge_sets"]]


CONVEX, CONCAVE, FAR = [60, 38, 25], [60, 20, 25], [0, 0, 25]


def test_the_edge_picked_first_is_rounded_first():
    block = Step()
    for picks, order in (((block.convex, block.concave), (CONVEX, CONCAVE)),
                         ((block.concave, block.convex), (CONCAVE, CONVEX))):
        steps = fillets(constant(1, *picks))
        assert [step["name"] for step in steps] == ["Round_s1", "Round_s2"]
        assert [points(step) for step in steps] == [[(10, [order[0]])], [(10, [order[1]])]]
        assert all(step["tangent_chain"] is False for step in steps)


def finished(*rounds, **kw):
    """The faces of a finished step: each round touches the face beside the wall along a line."""
    def border(x, y):
        ends = [pt(x, y, 0), pt(x, y, LENGTH)]
        return NS(evaluator=NS(getParameterExtents=lambda: (True, 0, 1), getPointAtParameter=lambda at: (True, ends[0]),
                               getStrokes=lambda low, high, near: (True, ends)))
    return [NS(edges=[border(*each) for each in rounds])]


def ordered(faces, *sets):
    fillet = obj("FilletFeature", name="Round", edgeSets=list(sets), faces=faces)
    model = extract_design(fakes.fake_app(), box_design([fakes.timeline_object(fillet, "Round")])[0])
    validate(model)
    assert not any(key.startswith("_") for step in model["timeline"] for key in step)
    return [points(step) for step in model["timeline"][2:]]


def test_the_finished_rounds_show_which_one_was_first():
    # In its place, the convex round touches the top at x = 5 cm, and the concave one the floor at x = 7 cm.
    convex, concave = (5, 3.8), (7, 2)
    given_way = (5.01, 3.8), (7.01, 2)
    block = Step()
    as_picked, turned = [[(10, [CONVEX])], [(10, [CONCAVE])]], [[(10, [CONCAVE])], [(10, [CONVEX])]]
    for rounds, order in (((convex, given_way[1]), as_picked), ((given_way[0], concave), turned),
                          ((convex, concave), as_picked), (given_way, as_picked), ((), as_picked)):
        assert ordered(finished(*rounds), constant(1, block.convex, block.concave)) == order
    # Two sets keep their radii.
    assert ordered(finished((4.99, 3.8), (6.9, 2)), constant(1.1, block.convex), constant(.9, block.concave)) == [
        [(9, [CONCAVE])], [(11, [CONVEX])]]
    # An edge outside the conflict stays in the first step.
    assert ordered(finished((5.01, 3.8), concave), constant(1, block.convex, block.far, block.concave)) == [
        [(10, [FAR, CONCAVE])], [(10, [CONVEX])]]


def test_a_turned_order_takes_the_other_points_along():
    block = Step()
    straight(block.convex), straight(block.concave)
    fillet = obj("FilletFeature", name="Round", edgeSets=[constant(1, block.convex, block.concave)],
                 faces=finished((5.01, 3.8), (7, 2)))
    model = extract_design(fakes.fake_app(), box_design([fakes.timeline_object(fillet, "Round")])[0])
    first, second = model["timeline"][2:]
    assert others(first) == [(CONCAVE, [60, 20, 15])] and others(second) == [(CONVEX, [60, 38, 15])]


def test_orders_that_run_in_a_circle_have_no_turns():
    from extract.round_order import turns
    assert turns(3, [(0, 1), (1, 2)]) == [0, 1, 2]
    assert turns(3, [(1, 0), (1, 2)]) == [1, 0, 1]
    assert turns(3, [(0, 1), (1, 2), (2, 0)]) is None


def test_the_order_holds_across_sets_of_different_radii():
    block = Step()
    steps = fillets(constant(.9, block.concave), constant(1.1, block.convex))
    assert [points(step) for step in steps] == [[(9, [CONCAVE])], [(11, [CONVEX])]]


def test_edges_outside_the_conflict_stay_in_one_step():
    block = Step()
    steps = fillets(constant(1, block.concave, block.far, block.convex))
    assert [points(step) for step in steps] == [[(10, [CONCAVE, FAR])], [(10, [CONVEX])]]


@pytest.mark.parametrize("height, count", [(2.0, 1), (2.1, 1), (1.999, 2)])
def test_a_wall_as_high_as_both_rounds_need_is_no_conflict(height, count):
    block = Step(height)
    steps = fillets(constant(1, block.concave, block.convex))
    assert len(steps) == count
    if count == 1:
        assert steps[0]["name"] == "Round" and "tangent_chain" not in steps[0]


@pytest.mark.parametrize("height, count", [(1.5, 2), (1.6, 1)])
def test_a_round_reaches_less_far_on_the_wall_of_a_blunt_edge(height, count):
    # The normals of the top and the wall are 60 degrees apart: 10 mm * tan 30 = 5.77 mm.
    block = Step(height, slant=30)
    assert len(fillets(constant(1, block.concave, block.convex))) == count


def test_an_edge_that_meets_another_one_in_a_corner_is_refused():
    block = Step()
    step, = fillets(constant(1, block.concave, block.convex, block.corner))
    assert step["kind"] == "unsupported"
    assert "corner" in step["reason"] and "wall" in step["reason"]


def test_a_wall_the_first_round_uses_up_is_refused():
    block = Step(1.0)
    step, = fillets(constant(1, block.concave, block.convex))
    assert step["kind"] == "unsupported" and "whole wall" in step["reason"]


@pytest.mark.parametrize("block", [Step(wall_kind="Cylinder"), Step(gap=True)])
def test_edges_without_a_flat_wall_between_them_stay_one_step(block):
    assert len(fillets(constant(1, block.concave, block.convex))) == 1


def solid(block, high):
    """Give the edges of the block its body: the step up to y = `high`, and the floor beside it."""
    def containment(p):
        inside = 0 < p.x and 0 < p.y < (high if p.x < 6 else 2)
        return 0 if inside else 2
    for edge in (block.concave, block.convex, block.far):
        edge.body = NS(name="Body1", pointContainment=containment)
    return block


def ways(step):
    return [[(made["name"], points(made)) for made in way["steps"]] for way in step.get("other_ways", [])]


def test_a_fillet_has_two_other_ways_for_a_solidcraft_that_refuses_it():
    block = solid(Step(3), 5)
    convex = [60, 50, 25]
    step, = fillets(constant(1, block.convex, block.concave), constant(.5, block.far))
    assert points(step) == [(10, [convex, CONCAVE]), (5, [FAR])]
    assert ways(step) == [
        [("Round_concave", [(10, [CONCAVE])]), ("Round_convex", [(10, [convex]), (5, [FAR])])],
        [("Round_s1", [(10, [convex, CONCAVE])]), ("Round_s2", [(5, [FAR])])]]
    assert all(made["tangent_chain"] is False and "other_ways" not in made
               for way in step["other_ways"] for made in way["steps"])


def test_a_way_that_equals_another_one_or_the_step_itself_is_left_out():
    block = solid(Step(3), 5)
    # One set for each edge: the sets one by one are the concave edge and then the convex one.
    step, = fillets(constant(1, block.concave), constant(1, block.convex))
    assert [[name for name, _ in way] for way in ways(step)] == [["Round_concave", "Round_convex"]]
    # All edges stick out and are in one set, so there is no other way.
    step, = fillets(constant(1, block.convex, block.far))
    assert "other_ways" not in step


def test_the_sets_are_still_made_one_by_one_when_the_body_can_not_be_asked():
    block = Step(3)
    step, = fillets(constant(1, block.convex, block.concave), constant(.5, block.far))
    assert [[name for name, _ in way] for way in ways(step)] == [["Round_s1", "Round_s2"]]


def test_two_convex_edges_stay_one_step():
    block = Step()
    under = line((6, 2, 0), (6, 2, LENGTH), face("under", (0, -1, 0)), block.wall)
    assert len(fillets(constant(1, under, block.convex))) == 1


# SolidCraft's body can have a corner in the middle of an edge, so each edge has another point too.

def straight(edge):
    """Give an edge the curve evaluator that a straight one has in Fusion."""
    ends = [(p.x, p.y, p.z) for p in (edge.startVertex.geometry, edge.endVertex.geometry)]
    edge.evaluator = NS(getParameterExtents=lambda: (True, 0, LENGTH), getPointAtParameter=lambda at: (
        True, pt(*[p + at / LENGTH * (q - p) for p, q in zip(*ends)])))
    return edge


def others(step):
    return [(each["point"], [round(v, 6) for v in each["instead"]]) for each in step.get("other_points", [])]


def test_each_edge_of_a_fillet_has_another_point():
    block = solid(Step(3), 5)
    convex = [60, 50, 25]
    straight(block.convex), straight(block.far)
    step, = fillets(constant(1, block.convex, block.concave), constant(.5, block.far))
    # The concave edge can't be evaluated here, so it has no other point.
    assert others(step) == [(convex, [60, 50, 15]), (FAR, [0, 0, 15])]
    # The points are on the step itself, not on the steps of its other ways.
    assert step["other_ways"]
    assert not any("other_points" in made for way in step["other_ways"] for made in way["steps"])


def test_a_fillet_that_is_split_has_the_other_points_on_each_step():
    block = Step()
    straight(block.convex), straight(block.concave)
    first, second = fillets(constant(1, block.convex, block.concave))
    assert others(first) == [(CONVEX, [60, 38, 15])]
    assert others(second) == [(CONCAVE, [60, 20, 15])]


def test_an_edge_that_can_not_be_evaluated_has_no_other_point():
    block = Step(3)
    step, = fillets(constant(1, block.far))
    assert "other_points" not in step


def test_a_step_says_when_its_edges_go_on_only_into_each_other():
    def marked(**smooth):
        block = Step(3)
        for name in ("far", "convex"):
            getattr(block, name).tangentiallyConnectedEdges = [getattr(block, other) for other in smooth.get(name, ())]
        step, = fillets(constant(1, block.far, block.convex))
        return step.get("whole_chains")
    assert marked() is True
    assert marked(far=["convex"], convex=["far"]) is True
    assert marked(far=["concave"]) is None  # with its chain, the step would round one more edge
    block = Step(3)
    del block.far.tangentiallyConnectedEdges  # it doesn't say what it goes on into
    step, = fillets(constant(1, block.far))
    assert "whole_chains" not in step


@pytest.mark.parametrize("height, corner", [(1.0, False), (1.8, True)])
def test_uncertain_overlap_tries_all_edges_before_separate_steps(height, corner):
    from extract.common import Context
    from extract.features import _in_pick_order
    block = Step(height)
    edges = [block.concave, block.convex] + ([block.corner] if corner else [])
    edge_set = constant(1, *edges)
    fields = {"edge_sets": [{"radius_mm": 10, "edges": [
        {"point": [e.pointOnEdge.x * 10, e.pointOnEdge.y * 10, e.pointOnEdge.z * 10]}
        for e in edges]}]}
    ctx = Context()
    ctx.trying = True
    made = _in_pick_order(NS(), [(edge_set, fields)],
                          {"id": "t3", "name": "Round", "kind": "fillet", "suppressed": False}, ctx)
    assert made["edge_sets"] == fields["edge_sets"]
    ways = made["other_ways"]
    assert all(way["if_shape_differs"] is True for way in ways)
    said = [[points(step) for step in way["steps"]] for way in ways]
    alone = [[(10, [pick["point"]])] for pick in fields["edge_sets"][0]["edges"]]
    # In the order of the picks the corner's edge goes with the first round.
    assert said == ([alone] if not corner else [[[(10, [alone[0][0][1][0], alone[2][0][1][0]])], alone[1]], alone])
    assert ctx.tried == ["Round"]


def test_ridge_cuts_follow_the_existing_grouped_and_individual_tries():
    from extract import narrow_rounds
    from extract.common import Context
    from extract.features import _in_pick_order
    from test_narrow_rounds import ridge_result
    from test_rule_fillet import Wall, edge_set

    block, wall = Step(1), Wall()
    sets = [constant(1, block.concave, block.convex),
            edge_set(.6, wall.edges[3]), edge_set(.6, wall.edges[2])]
    separate = [(es, {"edge_sets": [{"radius_mm": es.radius.value * 10,
                                   "edges": [{"point": [e.pointOnEdge.x * 10, e.pointOnEdge.y * 10,
                                                        e.pointOnEdge.z * 10]} for e in es.edges]}]}) for es in sets]
    ctx = Context()
    ctx.trying = True
    entry = {"id": "t3", "name": "Round", "kind": "fillet", "suppressed": False}
    entry = _in_pick_order(NS(), separate, entry, ctx)
    previous = list(entry["other_ways"])
    assert previous[0]["steps"][0]["edge_sets"][0]["edges"][0]["point"] == [60, 20, 25]
    narrow_rounds.prepare(NS(), separate, entry, ctx)
    faces, _ = ridge_result(wall)
    narrow_rounds.settle(NS(faces=faces), entry, ctx)
    assert entry["other_ways"][:-1] == previous
    assert [step["kind"] for step in entry["other_ways"][-1]["steps"]] == ["sketch", "extrude", "fillet"]


@pytest.mark.parametrize("height, corner, reason", [
    (1, False, "the rounds of two edges overlap on the wall between them, and the first one uses up the whole wall"),
    (1.8, True, "the rounds of two edges overlap on the wall between them, and one of these edges meets another "
     "edge of the step in a corner. The corner needs both in one step; the overlap needs them one after the other"),
])
def test_overlap_refusals_keep_their_exact_words(height, corner, reason):
    from extract.common import Context
    from extract.features import Unsupported, extract_fillet
    block = Step(height)
    edges = [block.concave, block.convex] + ([block.corner] if corner else [])
    with pytest.raises(Unsupported) as refused:
        extract_fillet(obj("FilletFeature", edgeSets=[constant(1, *edges)]), "t3", "Round", False, Context())
    assert str(refused.value) == reason
