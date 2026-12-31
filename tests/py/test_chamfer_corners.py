"""The corner of a chamfer, where two or more of its edges meet, and the face that gets its first size."""

import itertools
import math

import pytest

import fakes
from extract import extract_design
from fakes import NS, obj, pt
from test_extract import _chamfer_box_edge, box_design, validate
from test_unpicked_blend import BOX, cut, prism, run

FRONT, SIDE, BACK = [((0, 0, 1), (4, 0, 1)), ((4, 0, 1), (4, 3, 1)), ((0, 3, 1), (4, 3, 1))]


UPRIGHT = ((4, 0, 0), (4, 0, 1))


def chamfered(corner, *edges, warnings=None, distance=.2, loose=False):
    edge_set = obj("EqualDistanceChamferEdgeSet", distance=fakes.param(distance), isTangentChain=False,
                   edges=[_chamfer_box_edge(*edge) for edge in edges])
    if loose:
        edge_set.edges[0].endVertex = None
    feature = obj("ChamferFeature", edgeSets=[edge_set], cornerType=corner)
    model = extract_design(fakes.fake_app(), fakes.fake_design([fakes.timeline_object(feature, "Chamfer1")]))
    if warnings is not None:
        warnings += [text for text in model["warnings"] if "chamfered edges meet" in text]
    return model["timeline"][-1]


def test_a_blended_corner_is_refused_only_where_three_edges_meet():
    # Measured: with two edges a blended corner has the shape of the default one.
    assert chamfered(2, FRONT, SIDE)["kind"] == "chamfer"
    assert chamfered(2, FRONT, BACK)["kind"] == "chamfer"
    entry = chamfered(2, FRONT, SIDE, UPRIGHT)
    assert entry["kind"] == "unsupported"
    assert "only a default or mitered corner can be exported where three or more chamfered edges meet" in entry["reason"]


def test_an_unknown_kind_of_corner_is_refused_where_two_edges_meet():
    assert "chamfer with a" in chamfered(3, FRONT, SIDE)["reason"]
    assert chamfered(3, FRONT, BACK)["kind"] == "chamfer"


@pytest.mark.parametrize("corner, edges, noted", [
    (0, (FRONT, SIDE), False), (0, (FRONT, SIDE, BACK), False), (0, (FRONT, SIDE, UPRIGHT), True),
    (1, (FRONT, SIDE), False), (1, (FRONT, SIDE, UPRIGHT), False)])
def test_only_a_default_corner_of_three_edges_has_a_note(corner, edges, noted):
    # Measured on a block of 40 x 30 x 20 mm with 3 mm chamfers: where three edges meet, Fusion's default
    # corner has a flat of its own, and only the mitered one has the pointed corner of SolidCraft.
    warnings = []
    assert chamfered(corner, *edges, warnings=warnings)["kind"] == "chamfer"
    assert len(warnings) == noted


def test_a_corner_without_readable_vertices_is_refused():
    edge = _chamfer_box_edge(*FRONT)
    edge.endVertex = None
    edge_set = obj("EqualDistanceChamferEdgeSet", distance=fakes.param(.2), isTangentChain=False, edges=[edge])
    feature = obj("ChamferFeature", edgeSets=[edge_set], cornerType=2)
    model = extract_design(fakes.fake_app(), fakes.fake_design([fakes.timeline_object(feature, "Chamfer1")]))
    assert "the vertices of its edges can't be read" in model["timeline"][-1]["reason"]


def test_an_edge_without_a_vertex_does_not_hide_the_corner_of_the_others():
    warnings = []
    assert chamfered(0, BACK, FRONT, SIDE, UPRIGHT, warnings=warnings, loose=True)["kind"] == "chamfer"
    assert len(warnings) == 1


def test_a_refused_step_has_no_note_about_its_corner():
    warnings = []
    assert chamfered(0, FRONT, SIDE, UPRIGHT, warnings=warnings, distance=0)["kind"] == "unsupported"
    assert not warnings


class Block:
    """A block with a vertex at the origin. Its edges are (axis, the ends on the other two axes)."""

    def __init__(self, size=(4, 3, 2), body="Body1", hollow=False):
        """In a `hollow` one all faces look the other way, so its corners go in."""
        self.faces, self.edges = {}, {}
        for axis, end in itertools.product(range(3), (0, 1)):
            normal = [0, 0, 0]
            normal[axis] = 1 if bool(end) is not hollow else -1
            self.faces[axis, end] = obj("BRepFace", geometry=obj("Plane", normal=pt(*normal)), evaluator=NS(
                getNormalAtPoint=lambda at, normal=tuple(normal): (True, pt(*normal))))
        self.vertices = {
            ends: NS(geometry=pt(*[length * end for length, end in zip(size, ends)]),
                     faces=[self.faces[axis, end] for axis, end in enumerate(ends)])
            for ends in itertools.product((0, 1), repeat=3)}
        for axis, rest in itertools.product(range(3), itertools.product((0, 1), repeat=2)):
            first, last = ([*rest[:axis], end, *rest[axis:]] for end in (0, 1))
            start, end = (self.vertices[tuple(ends)] for ends in (first, last))
            a, b = ([p.geometry.x, p.geometry.y, p.geometry.z] for p in (start, end))
            self.edges[axis, rest] = obj(
                "BRepEdge", geometry=obj("Line3D"), startVertex=start, endVertex=end, body=NS(name=body),
                faces=[self.faces[k, first[k]] for k in range(3) if k != axis], tangentiallyConnectedEdges=[],
                pointOnEdge=pt(*[(p + q) / 2 for p, q in zip(a, b)]), boundingBox=NS(minPoint=pt(*a), maxPoint=pt(*b)))

    def corner(self):
        """The three edges at the corner farthest from the origin, along x, y, and z."""
        return [self.edges[axis, (1, 1)] for axis in range(3)]


def corner_step(edges, distance=.3, corner=0):
    """The row of a chamfer of these edges, and the notes about its corner."""
    edge_set = obj("EqualDistanceChamferEdgeSet", distance=fakes.param(distance), isTangentChain=False, edges=edges)
    feature = obj("ChamferFeature", edgeSets=[edge_set], cornerType=corner)
    design, _ = box_design([fakes.timeline_object(feature, "Chamfer1")])
    design.timeline._items[1].entity.bodies = [NS(name="Body1")]
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model["timeline"][-1], [text for text in model["warnings"] if "chamfered edges meet" in text]


def test_the_flat_of_a_default_corner_is_cut_off_at_twice_the_distance():
    """Measured in Fusion on a block of 40 x 30 x 20 mm, with the three edges at one corner cut by 3 mm:
    23,613.0 mm3 and 10 faces. Plain chamfers in SolidCraft: 23,615.25 mm3 and 9 faces.

    With the corner at the origin and the block along +x, +y, and +z, a chamfer of distance d takes away
    y + z < d along x, and so on. Each such prism holds d^2 / 2 for each mm of its edge.
    - Two of them share x + z < d and y + z < d: the squares of side d - z, so d^3 / 3.
    - All three share d^3 / 4: the cube of side d / 2 at the corner is in all of them and holds d^3 / 8.
      Where one coordinate t is over d / 2, the other two are under d - t, and that's d^3 / 24 for each
      of the three coordinates.
    The three planes meet at (d/2, d/2, d/2), and cross in pairs on the faces of the block at (d, d, 0),
    (d, 0, d), and (0, d, d). The flat goes through those three points, so it's x + y + z = 2d, which cuts
    each edge 2d from the corner. It takes away the tetrahedron of the four points: (d/2)^3 * 4 / 6.
    The block has 6 faces, the chamfers add 3, and the flat adds 1.
    """
    row, notes = corner_step(Block().corner())
    assert (row["kind"], row["distance_mm"], row["body"]) == ("chamfer", pytest.approx(3), "Body1")
    d = row["distance_mm"]
    mitered = 40 * 30 * 20 - d ** 2 / 2 * (40 + 30 + 20) + 3 * d ** 3 / 3 - d ** 3 / 4
    assert mitered == pytest.approx(23615.25)
    assert mitered - (d / 2) ** 3 * 4 / 6 == pytest.approx(23613.0)

    # The converter cuts the corner by 2d. Each edge is then picked in the middle of what is left of it.
    assert row["flat_corners"] == [pytest.approx([40, 30, 20])]
    assert row["edges"] == [pytest.approx([17, 30, 20]), pytest.approx([40, 12, 20]), pytest.approx([40, 30, 7])]
    assert notes == []

    # A SolidCraft that refuses the cut gets the plain chamfer, with the note.
    way, = row["other_ways"]
    plain, = way["steps"]
    assert way["if_shape_differs"] is True and "chamfered edges meet" in way["note"]
    assert "flat_corners" not in plain and "other_ways" not in plain
    assert plain["edges"] == [pytest.approx([20, 30, 20]), pytest.approx([40, 15, 20]), pytest.approx([40, 30, 10])]


def test_an_edge_away_from_the_corner_keeps_its_middle():
    block = Block()
    row, _ = corner_step([*block.corner(), block.edges[0, (0, 0)]])
    assert row["flat_corners"] == [pytest.approx([40, 30, 20])]
    assert row["edges"][3] == [20, 0, 0]


def slanted():
    edges = Block().corner()
    edges[2].startVertex.geometry = pt(4, 2.5, 0)
    return edges


@pytest.mark.parametrize("edges", [
    Block((4, 3, .6)).corner(),      # just as long as the corner takes, so nothing is left of the edge
    Block(hollow=True).corner(),     # the corner goes in
    Block(body="Body2").corner(),    # no exported step names this body
    slanted()])
def test_a_corner_that_is_not_proven_keeps_the_note(edges):
    row, notes = corner_step(edges)
    assert row["kind"] == "chamfer" and len(notes) == 1
    assert "flat_corners" not in row and "other_ways" not in row


def test_a_mitered_corner_and_one_of_two_edges_have_no_flat():
    for edges, corner in ((Block().corner(), 1), (Block().corner()[:2], 0), (Block().corner()[:2], 2)):
        row, notes = corner_step(edges, corner=corner)
        assert row["kind"] == "chamfer" and "flat_corners" not in row and not notes


# Chamfers with two sizes. The block runs along x, and is 3 cm wide (y) and 1 cm high (z). Its faces are
# two caps at x = 0 and 4, then the bottom, the wall at y = 3, the top, and the wall at y = 0.

BOTTOM, FAR, TOP, NEAR = range(2, 6)
FAR_EDGE, NEAR_EDGE = 6, 9            # between the top and each wall
CAP_TOP, CAP_FAR = 8, 5               # between the cap at x = 4 and the top, or the far wall


def picked(block, *picks):
    """Edges of the block, each with the number of the face that Fusion puts the first size on."""
    found = []
    for number, first in picks:
        edge = block.edges[number]
        one, other = sorted(edge.faces, key=lambda face: face is not block.faces[first])
        assert one is block.faces[first]
        edge.coEdges = [NS(isOpposedToEdge=True, loop=NS(face=other)), NS(isOpposedToEdge=False, loop=NS(face=one))]
        found.append(edge)
    return found


def two_sizes(edges, first=.3, second=.1, by_angle=False):
    """A set that cuts `first` on one face and `second` on the other, which meet at a right angle."""
    kind, size = (("DistanceAndAngle", dict(angle=fakes.param(math.atan2(second, first)))) if by_angle
                  else ("TwoDistances", dict(distanceTwo=fakes.param(second))))
    return obj(kind + "ChamferEdgeSet", edges=edges, distanceOne=fakes.param(first), isTangentChain=False, **size)


def chamfer_rows(block, *sets, faces=()):
    """The rows of the step. `faces` are those that Fusion lists for the finished chamfer."""
    return run(obj("ChamferFeature", edgeSets=list(sets), faces=list(faces)), block, prism(BOX))["timeline"][2:]


def refused(block, *sets, faces=()):
    row, = chamfer_rows(block, *sets, faces=faces)
    assert row["kind"] == "unsupported", row
    return row["reason"]


@pytest.mark.parametrize("by_angle", [False, True])
def test_parallel_edges_with_opposite_first_faces_are_two_steps(by_angle):
    block = prism(BOX)
    edges = picked(block, (FAR_EDGE, TOP), (NEAR_EDGE, NEAR))
    # The top loses 3 mm at the far edge, and 1 mm at the near one, where the wall loses 3 mm.
    after = prism(*cut(BOX, {2: (.1, .3), 3: (.1, .3)}))
    rows = chamfer_rows(block, two_sizes(edges, by_angle=by_angle), faces=[after.faces[4], after.faces[6]])
    assert [(row["name"], row["reference_flip"], row["edges"]) for row in rows] == [
        ("Step1_s1", False, [pytest.approx([16, 30, 10])]), ("Step1_s2", True, [pytest.approx([16, 0, 10])])]
    assert rows[0]["id"] != rows[1]["id"]
    key, size = ("angle_deg", math.degrees(math.atan2(.1, .3))) if by_angle else ("distance2_mm", 1)
    assert all((row["distance_mm"], row[key]) == (pytest.approx(3), pytest.approx(size)) for row in rows)


def test_parallel_edges_with_the_same_order_stay_one_step():
    block = prism(BOX)
    row, = chamfer_rows(block, two_sizes(picked(block, (FAR_EDGE, TOP), (NEAR_EDGE, TOP))))
    assert (row["name"], row["reference_flip"], len(row["edges"])) == ("Step1", False, 2)


@pytest.mark.parametrize("by_angle", [False, True])
def test_edges_that_meet_with_opposite_first_faces_are_refused_with_their_corner(by_angle):
    block = prism(BOX)
    edges = picked(block, (NEAR_EDGE, TOP), (CAP_TOP, 1))
    reason = refused(block, two_sizes(edges, by_angle=by_angle))
    assert "the edges that meet at (40, 0, 10) mm need the first size on faces that SolidCraft takes in opposite order" in reason


def test_edges_with_opposite_first_faces_are_refused_when_they_are_close():
    block = prism([(0, 0), (.5, 0), (.5, 1), (0, 1)])
    edges = picked(block, (FAR_EDGE, TOP), (NEAR_EDGE, NEAR))
    reason = refused(block, two_sizes(edges))
    assert reason == (
        "ChamferFeature Step1: chamfer set 1: its edges need opposite reference faces and are too close together "
        "to be cut one after the other")


def mixed_trial(block, picks, *, by_angle=False, suppressed=False, read_only=False, trying=True):
    from extract.common import Context
    from extract.features import extract_chamfer
    ctx = Context()
    ctx.trying, ctx.read_only = trying, read_only
    feature = obj("ChamferFeature", edgeSets=[two_sizes(picked(block, *picks), by_angle=by_angle)])
    return extract_chamfer(feature, "c", "Chamfer1", suppressed, ctx), ctx


@pytest.mark.parametrize("by_angle", [False, True])
@pytest.mark.parametrize("reading, flip, chain", [(0, False, True), (1, True, True),
                                                (2, False, False), (3, True, False)])
def test_close_reference_groups_have_four_ordered_trial_readings(by_angle, reading, flip, chain):
    block = prism([(0, 0), (.5, 0), (.5, 1), (0, 1)])
    row, ctx = mixed_trial(block, [(FAR_EDGE, TOP), (NEAR_EDGE, NEAR)], by_angle=by_angle)
    assert len(row["other_ways"]) == 3
    rows = [row, *(way["steps"][0] for way in row["other_ways"])]
    selected = rows[reading]
    assert selected["reference_flip"] is flip
    assert selected["tangent_chain"] is chain
    assert selected["edges"] == [pytest.approx([16, 0 if flip else 5, 10])]
    assert selected["opposite_edges"] == [pytest.approx([16, 5 if flip else 0, 10])]
    assert selected["distance_mm"] == pytest.approx(3)
    key, size = ("angle_deg", math.degrees(math.atan2(.1, .3))) if by_angle else ("distance2_mm", 1)
    assert selected[key] == pytest.approx(size)
    assert all(way["if_shape_differs"] and len(way["steps"]) == 1 for way in row["other_ways"])
    assert all("other_ways" not in other and "_more_steps" not in other for other in rows[1:])
    assert "_more_steps" not in row
    assert ctx.tried == ["Chamfer1"]
    design, _ = box_design()
    model = extract_design(fakes.fake_app(), design)
    model["timeline"].append(row)
    validate(model)


@pytest.mark.parametrize("by_angle", [False, True])
def test_a_trial_keeps_the_larger_reference_group_first(by_angle):
    block = prism(BOX)
    # The first pick belongs to the smaller group. The two top edges belong to the larger one.
    row, _ = mixed_trial(block, [(CAP_TOP, 1), (NEAR_EDGE, TOP), (FAR_EDGE, TOP)], by_angle=by_angle)
    readings = [row, *(way["steps"][0] for way in row["other_ways"])]
    assert [len(reading["edges"]) for reading in readings] == [2, 1, 2, 1]
    assert [len(reading["opposite_edges"]) for reading in readings] == [1, 2, 1, 2]
    assert [reading["reference_flip"] for reading in readings] == [False, True, False, True]


@pytest.mark.parametrize("by_angle", [False, True])
def test_a_trial_of_another_step_keeps_a_proven_chamfer_split(by_angle):
    row, ctx = mixed_trial(prism(BOX), [(FAR_EDGE, TOP), (NEAR_EDGE, NEAR)], by_angle=by_angle)
    assert row["name"] == "Chamfer1_s1"
    assert row["_more_steps"][0]["name"] == "Chamfer1_s2"
    assert "opposite_edges" not in row and "other_ways" not in row
    assert ctx.tried == []


@pytest.mark.parametrize("by_angle", [False, True])
def test_a_trial_picks_the_farthest_sample_when_no_point_is_proven_to_survive(by_angle):
    from extract.features import Unsupported
    block = prism([(0, 0), (.2, 0), (.2, 1), (0, 1)])
    picks = [(NEAR_EDGE, TOP), (CAP_TOP, 1)]
    with pytest.raises(Unsupported):
        mixed_trial(block, picks, by_angle=by_angle, trying=False)
    row, _ = mixed_trial(block, picks, by_angle=by_angle)
    # Every point of the cap edge is within the .3 cm reach. The .9 sample is farthest from y = 0.
    assert row["opposite_edges"] == [pytest.approx([40, 1.8, 10])]
    reverse = row["other_ways"][0]["steps"][0]
    assert reverse["edges"] == [pytest.approx([40, 1.2, 10])]
    # Reversing the order recomputes the surviving points on the other group as well.
    assert reverse["opposite_edges"] == [pytest.approx([16, 0, 10])]


@pytest.mark.parametrize("suppressed, read_only", [(True, False), (False, True)])
@pytest.mark.parametrize("meeting", [False, True])
@pytest.mark.parametrize("by_angle", [False, True])
def test_suppressed_or_linked_mixed_chamfers_are_never_tried(suppressed, read_only, meeting, by_angle):
    from extract.common import Context
    from extract.features import extract_chamfer, Unsupported
    block = prism([(0, 0), (.5, 0), (.5, 1), (0, 1)])
    picks = [(NEAR_EDGE, TOP), (CAP_TOP, 1)] if meeting else [(FAR_EDGE, TOP), (NEAR_EDGE, NEAR)]
    feature = obj("ChamferFeature", edgeSets=[two_sizes(picked(block, *picks), by_angle=by_angle)])
    ctx = Context()
    ctx.trying, ctx.read_only = True, read_only
    ctx.tries = lambda name, why: pytest.fail("a suppressed or linked step must not be tried")
    with pytest.raises(Unsupported):
        extract_chamfer(feature, "c", "Chamfer1", suppressed, ctx)
    assert ctx.tried == []


def test_a_trial_accepts_an_unknown_angle_reach():
    from extract.features import _mixed_chamfer_steps
    block = prism(BOX)
    edges = picked(block, (NEAR_EDGE, TOP), (CAP_TOP, 1))
    parts = [({"edges": [[16, 0, 10]], "distance_mm": 3, "angle_deg": 30, "reference_flip": False},
              [edges[0]], [None], []),
             ({"edges": [[40, 12, 10]], "distance_mm": 3, "angle_deg": 30, "reference_flip": True},
              [edges[1]], [None], [])]
    from extract.common import Context
    ctx = Context()
    ctx.trying = True
    row = _mixed_chamfer_steps(obj("ChamferFeature"), (two_sizes(edges, by_angle=True), parts),
                               dict(id="c", name="Chamfer1", kind="chamfer", suppressed=False), ctx)
    assert row["opposite_edges"] == [pytest.approx([40, 27, 10])]
    assert len(row["other_ways"]) == 3


def test_a_mixed_set_in_a_trial_keeps_the_other_sets_in_order():
    from extract.common import Context
    from extract.features import extract_chamfer
    block = prism([(0, 0), (.5, 0), (.5, 1), (0, 1)])
    extra = obj("EqualDistanceChamferEdgeSet", distance=fakes.param(.1), isTangentChain=False,
                edges=[_chamfer_box_edge((0, 5, 0), (4, 5, 0))])
    mixed = two_sizes(picked(block, (FAR_EDGE, TOP), (NEAR_EDGE, NEAR)))
    ctx = Context()
    ctx.trying = True
    row = extract_chamfer(obj("ChamferFeature", edgeSets=[extra, mixed]), "c", "Chamfer1", False, ctx)
    assert row["name"] == "Chamfer1_s1"
    assert "opposite_edges" not in row and "other_ways" not in row
    second, = row["_more_steps"]
    assert second["name"] == "Chamfer1_s2"
    assert len(second["other_ways"]) == 3
    assert all(way["steps"][0]["name"] == second["name"] for way in second["other_ways"])
    assert ctx.split_steps["Chamfer1"] == ["Chamfer1_s1", "Chamfer1_s2"]
    assert ctx.tried == ["Chamfer1"]


def test_new_mixed_chamfer_readings_follow_existing_ways():
    from extract.features import _mixed_chamfer_trial
    block = prism(BOX)
    edges = picked(block, (FAR_EDGE, TOP), (NEAR_EDGE, NEAR))
    parts = [({"edges": [[16, 30, 10]], "reference_flip": False}, [edges[0]], [.3], []),
             ({"edges": [[16, 0, 10]], "reference_flip": True}, [edges[1]], [.3], [])]
    old = {"steps": [dict(id="old", name="Older", kind="chamfer")]}
    entry = dict(id="c", name="Chamfer1", kind="chamfer", suppressed=False, other_ways=[old])
    row = _mixed_chamfer_trial(parts, entry)
    assert row["other_ways"][0] is old
    assert len(row["other_ways"]) == 4
    assert entry["other_ways"] == [old]
    assert all("other_ways" not in way["steps"][0] for way in row["other_ways"][1:])


@pytest.mark.parametrize("by_angle", [False, True])
def test_an_upright_edge_is_refused_unless_both_sizes_are_the_same(by_angle):
    block = prism(BOX)
    edges = picked(block, (CAP_FAR, FAR))
    assert "the side that gets the first chamfer size is uncertain: neither face of the edge at (40, 30, 4) mm" in refused(
        block, two_sizes(edges, by_angle=by_angle))
    row, = chamfer_rows(block, two_sizes(edges, .2, .2, by_angle))
    assert row["kind"] == "chamfer" and row["reference_flip"] is False


def test_an_upright_edge_goes_with_the_smooth_chain_it_is_in():
    # The far edge at the top is round. SolidCraft keeps the first size off the cap all along the chain.
    block = prism(*cut(BOX, {2: (.5, .5)}, rounded=True))
    wall, arc, top = 5, 8, 11
    edges = picked(block, (wall, 1), (arc, 1), (top, 1))
    row, = chamfer_rows(block, two_sizes(edges, .2, .1))
    assert row["kind"] == "chamfer" and row["reference_flip"] is True and len(row["edges"]) == 3
    assert "the side that gets the first chamfer size is uncertain" in refused(block, two_sizes(edges[:1], .2, .1))


def test_an_edge_whose_faces_change_places_along_it_is_refused():
    block = prism(BOX)
    edges = picked(block, (CAP_FAR, FAR))
    # As at the rim of a hole through a wall: its faces look up at one end, and down at the other.
    block.faces[FAR].evaluator = NS(getNormalAtPoint=lambda at: (True, pt(0, .8, .6 if at.z > .5 else -.6)))
    assert "faces up more than the other all along it" in refused(block, two_sizes(edges))


@pytest.mark.parametrize("by_angle", [False, True])
@pytest.mark.parametrize("corner, reason", [
    ((.1, .3), None),
    ((.3, .1), "has its two sizes the other way around than its settings say"),
    ((.2, .2), "cuts 2 mm and 2 mm off the faces of the edge at (16, 30, 10) mm, but its settings give 3 mm and 1 mm")])
def test_the_finished_chamfer_proves_which_face_gets_which_size(by_angle, corner, reason):
    block, after = prism(BOX), prism(*cut(BOX, {2: corner}))
    step = two_sizes(picked(block, (FAR_EDGE, TOP)), by_angle=by_angle)
    if reason:
        assert reason in refused(block, step, faces=[after.faces[4]])
    else:
        row, = chamfer_rows(block, step, faces=[after.faces[4]])
        assert row["kind"] == "chamfer" and row["reference_flip"] is False
        assert not [key for key in row if key.startswith("_")]
    # Without the finished faces there is nothing to compare.
    row, = chamfer_rows(block, step)
    assert row["kind"] == "chamfer"


def test_sets_of_different_kinds_are_one_step_each():
    block = prism(BOX)
    far, near = picked(block, (FAR_EDGE, FAR), (NEAR_EDGE, NEAR))
    equal = obj("EqualDistanceChamferEdgeSet", edges=[near], distance=fakes.param(.2), isTangentChain=False)
    first, second = chamfer_rows(block, two_sizes([far]), equal)
    assert (first["name"], first["distance2_mm"], first["reference_flip"]) == ("Step1_s1", pytest.approx(1), True)
    assert (second["name"], second["distance_mm"]) == ("Step1_s2", pytest.approx(2))
    assert "distance2_mm" not in second and "reference_flip" not in second


def test_a_real_mixed_corner_is_only_read_in_a_trial():
    from extract.features import extract_chamfer, Unsupported
    block = prism(BOX)
    edges = picked(block, (NEAR_EDGE, TOP), (CAP_TOP, 1), (FAR_EDGE, TOP))
    feature = obj('ChamferFeature', edgeSets=[two_sizes(edges)])
    calls = []
    ctx = NS(split_steps={}, warn=lambda text: None, tries=lambda name, why: calls.append((name, why)) or False)
    with pytest.raises(Unsupported, match=r'the edges that meet at \(40, 0, 10\) mm need the first size on faces that SolidCraft takes in opposite order'):
        extract_chamfer(feature, 'c', 'Step1', False, ctx)
    assert calls[0][0] == 'Step1'
    ctx.tries = lambda name, why: True
    row = extract_chamfer(feature, 'c', 'Step1', False, ctx)
    assert len(row['edges']) == 2
    assert len(row['_more_steps']) == 1
    assert len(row['_more_steps'][0]['edges']) == 1


def test_rounded_outline_with_two_order_flips_keeps_two_groups(monkeypatch):
    from extract import chamfer_sides as sides
    from test_unpicked_blend import edge
    # A line, semicircle, and line form two exactly tangent joints.
    paths = [lambda t: (-2 + 2*t, 0, 0),
             lambda t: (math.sin(math.pi*t), 1-math.cos(math.pi*t), 0),
             lambda t: (-2*t, 2, 0)]
    rows = []
    for i, path in enumerate(paths):
        ends = [path(0), path(1)]
        e = edge([], path, [NS(geometry=pt(*p)) for p in ends],
                 kind='Arc3D' if i == 1 else 'Line3D', count=21)
        rows.append(NS(edge=e, ends=ends, alike=False))
    monkeypatch.setattr(sides, '_flips', lambda rows, label: [False, True, False])
    groups = sides._groups(rows, 'chamfer', split=True)
    assert [(flip, len(own)) for flip, own in groups] == [(False, 2), (True, 1)]
    assert sides.smooth_joint(rows[0], rows[1], (0, 0, 0))
    assert sides.smooth_joint(rows[1], rows[2], (0, 2, 0))
    from extract.features import _mixed_chamfer_steps
    rows[1].edge.pointOnEdge = pt(0, 0, 0)  # removed by the first cut
    parts = [({'reference_flip': flip, 'edges': []}, [r.edge for r in own], [.1]*len(own), [])
             for flip, own in groups]
    es = two_sizes([r.edge for r in rows])
    result = _mixed_chamfer_steps(NS(), (es, parts),
                                  dict(id='c', name='Step1', kind='chamfer'), NS(split_steps={}, warn=lambda text: None))
    point, = result['_more_steps'][0]['edges']
    assert point != [0, 0, 0]
    assert math.hypot(point[0], point[1]) > 1
    assert math.hypot(point[0], point[1] - 20) > 1


def test_circular_arcs_prove_their_shared_tangent():
    from extract import chamfer_sides as sides
    from test_unpicked_blend import edge
    rows = []
    for offset in (0, math.pi):
        def path(t, offset=offset):
            return (math.cos(offset + math.pi*t), math.sin(offset + math.pi*t), 0)
        ends = [path(0), path(1)]
        e = edge([], path, [NS(geometry=pt(*p)) for p in ends], kind='Arc3D', count=21)
        rows.append(NS(edge=e, ends=ends))
    assert sides.smooth_joint(*rows, (-1, 0, 0))
    assert sides.smooth_joint(*rows, (1, 0, 0))
