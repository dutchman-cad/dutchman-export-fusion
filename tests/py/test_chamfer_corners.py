"""The corner of a chamfer, where two or more of its edges meet."""

import itertools

import pytest

import fakes
from extract import extract_design
from fakes import NS, obj, pt
from test_extract import _chamfer_box_edge, box_design, validate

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
    assert "chamfer with a blended corner: where three or more chamfered edges meet" in entry["reason"]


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
