"""Fillets of picked faces and features: the edges are read before the step and proven after it.

The block here is 4 x 3 x 1 cm with real shapes: a face knows which points are on it, and gives the
nearest point of its surface for any other one, as Fusion's evaluators do.
"""

import itertools
import math
import sys

import pytest

import fakes
from extract import extract_design
from extract.common import Context
from fakes import NS, obj, pt
from test_extract import box_design, validate

SIZE = (4, 3, 1)
R = .2
TOP, BOTTOM, LEFT, RIGHT, FRONT, BACK = (2, 1), (2, 0), (0, 0), (0, 1), (1, 0), (1, 1)


@pytest.fixture(autouse=True)
def fusion(monkeypatch):
    core = NS(Point3D=NS(create=pt))
    monkeypatch.setitem(sys.modules, "adsk", NS(core=core))
    monkeypatch.setitem(sys.modules, "adsk.core", core)


def xyz(p):
    return (p.x, p.y, p.z)


def evaluator(nearest, normal, inside):
    """`nearest`, `normal`, and `inside` take a point as (x, y, z) in cm."""
    return NS(getParameterAtPoint=lambda p: (True, nearest(xyz(p))),
              isParameterOnFace=lambda at: inside(at),
              getPointAtParameter=lambda at: (True, pt(*at)),
              getNormalAtPoint=lambda p: (True, pt(*normal(xyz(p)))))


class Block:
    """Its faces are (axis, end) and its edges are pairs of faces. `at` is the marker's position."""

    def __init__(self):
        self.body = NS(name="Body1", objectType="adsk::fusion::BRepBody", entityToken="body")
        self.faces, self.edges, self.vertices = {}, {}, {}
        for axis, end in itertools.product(range(3), (0, 1)):
            normal = [0, 0, 0]
            normal[axis] = 1 if end else -1
            self.faces[axis, end] = obj("BRepFace", body=self.body, edges=[], evaluator=evaluator(
                lambda p: p, lambda p, n=tuple(normal): n, lambda p: True))
        for corner in itertools.product((0, 1), repeat=3):
            self.vertices[corner] = NS(geometry=pt(*[c * s for c, s in zip(corner, SIZE)]), edges=[])
        for a, b in itertools.combinations(self.faces, 2):
            if a[0] == b[0]:
                continue
            along = 3 - a[0] - b[0]
            middle = [0, 0, 0]
            for axis, end in (a, b):
                middle[axis] = end * SIZE[axis]
            middle[along] = SIZE[along] / 2
            ends = [self.vertices[tuple(high if i == along else dict((a, b))[i] for i in range(3))] for high in (0, 1)]
            edge = obj("BRepEdge", pointOnEdge=pt(*middle), faces=[self.faces[a], self.faces[b]], body=self.body,
                       startVertex=ends[0], endVertex=ends[1])
            edge.tangentiallyConnectedEdges = [edge]
            self.edges[frozenset((a, b))] = edge
            for owner in (self.faces[a], self.faces[b], *ends):
                owner.edges.append(edge)

    def edge(self, a, b):
        return self.edges[frozenset((a, b))]

    def round(self, a, b, radius=R):
        """The face a fillet makes of the edge between two faces."""
        along = 3 - a[0] - b[0]
        center = {axis: radius if end == 0 else SIZE[axis] - radius for axis, end in (a, b)}

        def outward(p):
            v = [0 if i == along else p[i] - center[i] for i in range(3)]
            length = math.sqrt(sum(c * c for c in v)) or 1
            return [c / length for c in v]

        def nearest(p):
            n = outward(p)
            return tuple(p[i] if i == along else center[i] + radius * n[i] for i in range(3))

        def inside(p):
            n = outward(p)
            return (all(n[axis] * (1 if end else -1) > 0 for axis, end in (a, b))
                    and radius <= p[along] <= SIZE[along] - radius)
        return obj("BRepFace", evaluator=evaluator(nearest, outward, inside), edges=[])


def join(*faces):
    """Faces that share an edge."""
    edge = NS(faces=list(faces))
    for face in faces:
        face.edges.append(edge)


def corner():
    """The patch where rounds meet. No round has its middle there."""
    return obj("BRepFace", edges=[], evaluator=evaluator(lambda p: (0, 0, -9), lambda p: (0, 0, 1), lambda p: True))


SIDES = [LEFT, FRONT, RIGHT, BACK]


def rounded_top(block, radius=R):
    rounds = [block.round(TOP, side, radius) for side in SIDES]
    corners = [corner() for _ in rounds]
    for i, patch in enumerate(corners):
        join(patch, rounds[i])
        join(patch, rounds[(i + 1) % 4])
    return rounds + corners


def model_of(picks, made, *, chain=True, suppressed=False, sets=None, **attrs):
    """The model of a block with one fillet. Its picks are only there just before the step, and the
    faces it made only just after it."""
    holder = []

    class Fillet(NS):
        @property
        def edgeSets(self):
            return sets or [obj("ConstantRadiusFilletEdgeSet", radius=fakes.param(R), isTangentChain=chain, **attrs,
                                edges=picks if holder[0].timeline.markerPosition == 2 else [])]

        @property
        def faces(self):
            return made if holder[0].timeline.markerPosition == 3 else []
    fillet = Fillet(objectType="adsk::fusion::FilletFeature", entityToken="round", name="Round")
    holder.append(box_design([fakes.timeline_object(fillet, "Round", suppressed)])[0])
    model = extract_design(fakes.fake_app(), holder[0])
    validate(model)
    return model


def points(entry):
    return sorted(edge["point"] for es in entry["edge_sets"] for edge in es["edges"])


TOP_EDGES = [[0, 15, 10], [20, 0, 10], [20, 30, 10], [40, 15, 10]]


@pytest.mark.parametrize("chain", [True, False])
def test_a_picked_face_becomes_its_edges(chain):
    block = Block()
    entry = model_of([block.faces[TOP]], rounded_top(block), chain=chain)["timeline"][-1]
    assert entry["kind"] == "fillet"
    assert points(entry) == TOP_EDGES
    assert entry["edge_sets"][0]["radius_mm"] == 2
    assert entry["tangent_chain"] is False
    assert not [key for key in entry if key.startswith("_")]


def test_a_picked_feature_becomes_the_edges_of_its_faces():
    block = Block()
    pick = obj("ExtrudeFeature", name="Boss", faces=[block.faces[TOP]])
    assert points(model_of([pick], rounded_top(block))["timeline"][-1]) == TOP_EDGES


def test_a_face_and_one_of_its_own_edges_are_written_once():
    block = Block()
    entry = model_of([block.faces[TOP], block.edge(TOP, LEFT)], rounded_top(block))["timeline"][-1]
    assert points(entry) == TOP_EDGES


def test_an_edge_that_goes_in_is_rounded_outward():
    # The inside corner of an L: the round lies on the open side of the edge.
    normals = [(1, 0, 0), (0, 0, 1)]
    walls = [obj("BRepFace", edges=[], evaluator=evaluator(lambda p: p, lambda p, n=n: n, lambda p: True))
             for n in normals]
    edge = obj("BRepEdge", pointOnEdge=pt(1, 1, 1), faces=walls)
    edge.tangentiallyConnectedEdges = [edge]
    walls[0].edges.append(edge)

    def normal(p):
        x, z = 1 + R - p[0], 1 + R - p[2]
        return x / math.hypot(x, z), 0, z / math.hypot(x, z)
    made = obj("BRepFace", edges=[], evaluator=evaluator(
        lambda p: (1 + R - R * normal(p)[0], p[1], 1 + R - R * normal(p)[2]), normal, lambda p: True))
    assert points(model_of([walls[0]], [made])["timeline"][-1]) == [[10, 10, 10]]


def test_a_smooth_edge_of_the_face_is_left_out():
    block = Block()
    top = block.faces[TOP]
    smooth = obj("BRepEdge", pointOnEdge=pt(1, 1, 1), faces=[top, block.faces[TOP]])
    top.edges.append(smooth)
    assert points(model_of([top], rounded_top(block))["timeline"][-1]) == TOP_EDGES


def refused(*args, **kw):
    entry = model_of(*args, **kw)["timeline"][-1]
    assert entry["kind"] == "unsupported"
    assert entry["reason"].startswith("FilletFeature Round: fillet ")
    return entry["reason"]


def test_an_edge_the_fillet_left_sharp_is_refused():
    block = Block()
    assert "the edge at (40, 15, 10) mm was rounded" in refused(
        [block.faces[TOP]], [block.round(TOP, side) for side in SIDES if side != RIGHT])


def test_another_radius_is_refused():
    block = Block()
    assert "was rounded" in refused([block.faces[TOP]], rounded_top(block, radius=.25))


def test_a_round_no_picked_edge_explains_is_refused():
    block = Block()
    assert "a face that none of the edges" in refused(
        [block.faces[TOP]], rounded_top(block) + [block.round(BOTTOM, LEFT)])


def test_the_round_of_another_edge_between_two_rounds_is_not_a_corner():
    # The upright edge is rounded as well, and its round touches two of the others.
    block = Block()
    made = rounded_top(block)
    upright = block.round(LEFT, FRONT)
    join(upright, made[0])
    join(upright, made[1])
    assert "a face that none of the edges" in refused([block.faces[TOP]], made + [upright])


def test_a_corner_needs_the_edges_beside_it():
    block = Block()
    for vertex in block.vertices.values():
        del vertex.edges
    assert "a face that none of the edges" in refused([block.faces[TOP]], rounded_top(block))


def test_no_result_is_refused():
    assert "Fusion doesn't give the faces the fillet made" in refused([Block().faces[TOP]], [])


def test_a_feature_without_faces_is_refused():
    assert "a picked ExtrudeFeature: Fusion doesn't give its faces" in refused(
        [obj("ExtrudeFeature", name="Boss", faces=[])], [])


def test_a_suppressed_step_is_refused():
    block = Block()
    pick = [obj("ConstantRadiusFilletEdgeSet", radius=fakes.param(R), edges=[block.faces[TOP]])]
    assert "the step is suppressed" in refused([], [], suppressed=True, sets=pick)


def test_a_chord_length_is_refused():
    block = Block()
    assert 'fillet of picked faces or steps: only a plain constant radius can be exported' in refused(
        [block.faces[TOP]], rounded_top(block), isChordLength=True)


def test_a_linked_design_is_refused():
    from extract.features import Unsupported, extract_fillet
    ctx = Context()
    ctx.read_only = True
    fillet = obj("FilletFeature", edgeSets=[obj("ConstantRadiusFilletEdgeSet", radius=fakes.param(R),
                                                edges=[Block().faces[TOP]])])
    with pytest.raises(Unsupported, match="a linked design can only be read at its end"):
        extract_fillet(fillet, "t1", "Round", False, ctx)


def lost_edges(**health):
    fillet = obj("FilletFeature", edgeSets=[obj("ConstantRadiusFilletEdgeSet", radius=fakes.param(R), edges=[])])
    entry = fakes.timeline_object(fillet, "Round")
    design, _ = box_design([entry])
    # Before the step, Fusion says only that it isn't computed there.
    marker = design.timeline

    class Item(NS):
        @property
        def healthState(self):
            return health.get("state", 0) if marker.markerPosition == 3 else 4
    marker._items[2] = Item(**vars(entry), errorOrWarningMessage=health.get("said", ""))
    model = extract_design(fakes.fake_app(), design)
    assert marker.markerPosition == marker.count
    return model


def test_edges_that_are_gone_in_fusion_come_with_its_warning():
    model = lost_edges(state=1, said="<b>1 Reference Failures</b>The edge is lost.")
    reason = model["timeline"][-1]["reason"]
    assert reason.startswith("FilletFeature Round: a fillet with no readable edges; the bodies around the step")
    assert "; Fusion marks it with a warning" in reason
    assert "The edge is lost" in reason and "Repair it in Fusion" in reason
    assert any("The edge is lost" in note for note in model["warnings"])


def test_edges_that_fusion_says_nothing_about():
    reason = lost_edges()["timeline"][-1]["reason"]
    assert reason.startswith("FilletFeature Round: a fillet with no readable edges; the bodies around the step")
    assert "Fusion marks" not in reason


@pytest.mark.parametrize("read_only, suppressed, why", [
    (True, False, "a linked design can only be read at its end"), (False, True, "the step is suppressed")])
def test_edges_read_away_from_the_step_say_why(read_only, suppressed, why):
    from extract.features import Unsupported, extract_fillet
    ctx = Context()
    ctx.read_only = read_only
    fillet = obj("FilletFeature", edgeSets=[obj("ConstantRadiusFilletEdgeSet", radius=fakes.param(R), edges=[])])
    with pytest.raises(Unsupported, match="no readable edges: " + why):
        extract_fillet(fillet, "t1", "Round", suppressed, ctx)


def test_the_body_of_a_picked_feature_is_the_one_of_its_faces():
    from extract.start_shape import used_bodies
    block = Block()
    fillet = obj("FilletFeature", edgeSets=[obj("ConstantRadiusFilletEdgeSet", edges=[
        obj("ExtrudeFeature", faces=[block.faces[TOP]])])])
    assert used_bodies(fillet, {"kind": "fillet"}) == [block.body]


def test_a_face_without_a_normal_is_refused_as_a_fillet():
    block = Block()
    block.faces[LEFT].evaluator.getNormalAtPoint = lambda p: (False, None)
    assert "Fusion doesn't give the normal of a face beside an edge" in refused([block.faces[TOP]], [])
