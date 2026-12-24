"""The corner of a chamfer, where two or more of its edges meet."""

import pytest

import fakes
from extract import extract_design
from fakes import obj
from test_extract import _chamfer_box_edge

FRONT, SIDE, BACK = [((0, 0, 1), (4, 0, 1)), ((4, 0, 1), (4, 3, 1)), ((0, 3, 1), (4, 3, 1))]


def chamfered(corner, *edges):
    edge_set = obj("EqualDistanceChamferEdgeSet", distance=fakes.param(.2), isTangentChain=False,
                   edges=[_chamfer_box_edge(*edge) for edge in edges])
    feature = obj("ChamferFeature", edgeSets=[edge_set], cornerType=corner)
    model = extract_design(fakes.fake_app(), fakes.fake_design([fakes.timeline_object(feature, "Chamfer1")]))
    return model["timeline"][-1]


@pytest.mark.parametrize("corner, what", [(1, "mitered"), (2, "blended")])
def test_another_corner_is_refused_only_where_edges_meet(corner, what):
    entry = chamfered(corner, FRONT, SIDE)
    assert entry["kind"] == "unsupported"
    assert f"chamfer with a {what} corner" in entry["reason"]
    assert chamfered(corner, FRONT, BACK)["kind"] == "chamfer"


def test_the_default_corner_is_exported():
    assert chamfered(0, FRONT, SIDE)["kind"] == "chamfer"


def test_a_corner_without_readable_vertices_is_refused():
    edge = _chamfer_box_edge(*FRONT)
    edge.endVertex = None
    edge_set = obj("EqualDistanceChamferEdgeSet", distance=fakes.param(.2), isTangentChain=False, edges=[edge])
    feature = obj("ChamferFeature", edgeSets=[edge_set], cornerType=1)
    model = extract_design(fakes.fake_app(), fakes.fake_design([fakes.timeline_object(feature, "Chamfer1")]))
    assert "the vertices of its edges can't be read" in model["timeline"][-1]["reason"]
