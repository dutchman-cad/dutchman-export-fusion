"""The corner of a chamfer, where two or more of its edges meet."""

import pytest

import fakes
from extract import extract_design
from fakes import obj
from test_extract import _chamfer_box_edge

FRONT, SIDE, BACK = [((0, 0, 1), (4, 0, 1)), ((4, 0, 1), (4, 3, 1)), ((0, 3, 1), (4, 3, 1))]


UPRIGHT = ((4, 0, 0), (4, 0, 1))


def chamfered(corner, *edges, warnings=None):
    edge_set = obj("EqualDistanceChamferEdgeSet", distance=fakes.param(.2), isTangentChain=False,
                   edges=[_chamfer_box_edge(*edge) for edge in edges])
    feature = obj("ChamferFeature", edgeSets=[edge_set], cornerType=corner)
    model = extract_design(fakes.fake_app(), fakes.fake_design([fakes.timeline_object(feature, "Chamfer1")]))
    if warnings is not None:
        warnings += [text for text in model["warnings"] if "chamfered edges meet" in text]
    return model["timeline"][-1]


def test_a_blended_corner_is_refused_only_where_edges_meet():
    entry = chamfered(2, FRONT, SIDE)
    assert entry["kind"] == "unsupported"
    assert "chamfer with a blended corner" in entry["reason"]
    assert chamfered(2, FRONT, BACK)["kind"] == "chamfer"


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
