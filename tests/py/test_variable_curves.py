"""Trial readings of small evaluator-backed edges."""
from types import SimpleNamespace as NS

import pytest

from extract.features import (
    Unsupported, _RoundedEdge, _curve_trial, _curve_law_ways,
)
from test_extract import _straight_edge, _rail, obj


def curve():
    edge = _straight_edge((0, 0, 0), (2, 1, 0))
    edge.geometry = obj('NurbsCurve3D')
    edge.evaluator = _rail(lambda t: (2 * t * t, t * t, 0)).evaluator
    return edge


def trial(edges):
    rows = [_RoundedEdge(e, [e.startVertex.geometry.x * 10, e.startVertex.geometry.y * 10, 0],
                         [e.endVertex.geometry.x * 10, e.endVertex.geometry.y * 10, 0]) for e in edges]
    return _curve_trial(rows, [(0, 1), (1, 2)], NS(read_only=False))


@pytest.mark.parametrize('middle', [False, True])
def test_curve_trials_offer_both_ends_and_parameter_positions(middle):
    chain = trial([curve()])
    radii = [(0, 1), (.5, 3), (1, 2)] if middle else [(0, 1), (1, 2)]
    step = dict(id='v', name='Round', kind='fillet', edge_sets=[dict(radius_mm=1, edges=[])])
    ways = _curve_law_ways(step, radii, chain)
    assert len(ways) == (4 if middle else 2)
    assert ways[0]['steps'][0]['start'] == [0, 0, 0]
    assert ways[1]['steps'][0]['start'] == [20, 10, 0]
    if middle:
        assert ways[2]['steps'][0]['mid'][0][0] == pytest.approx(.25, abs=1e-5)


def test_unreadable_curve_keeps_refusal():
    edge = curve()
    edge.evaluator = NS(getParameterExtents=lambda: (False, 0, 1))
    with pytest.raises(Unsupported, match='along straight edges and arcs, and it can\'t be tried along its curves: '):
        trial([edge])


def test_a_curve_that_cannot_be_tried_says_why():
    edge = curve()
    edge.tangentiallyConnectedEdges = None
    line = _straight_edge((-2, -1, 0), (0, 0, 0))
    line.geometry, line.tangentiallyConnectedEdges = obj('Line3D'), None
    with pytest.raises(Unsupported, match="its tangent chain can't be read"):
        trial([line, edge])


def test_line_and_curve_share_whole_chain_length():
    edge = curve()
    line = _straight_edge((-2, -1, 0), (0, 0, 0))
    line.geometry = obj('Line3D')
    line.tangentiallyConnectedEdges = edge.tangentiallyConnectedEdges = [line, edge]
    chain = trial([line, edge])
    assert sum(row.length for row in chain) == pytest.approx(2 * (500 ** .5))
    step = dict(id='v', name='Round', kind='fillet', edge_sets=[dict(radius_mm=1, edges=[])])
    assert len(_curve_law_ways(step, [(0, 1), (.5, 3), (1, 2)], chain)) == 2


@pytest.mark.parametrize('joined', [True, False])
def test_fusion_says_whether_a_curve_goes_on_from_a_line(joined):
    # The curve starts about one degree beside the line, more than two edges measured exactly may differ.
    edge = curve()
    line = _straight_edge((-2, -1.05, 0), (0, 0, 0))
    line.geometry = obj('Line3D')
    line.tangentiallyConnectedEdges = [line, edge] if joined else [line]
    edge.tangentiallyConnectedEdges = [line, edge] if joined else [edge]
    if joined:
        assert len(trial([line, edge])) == 2
    else:
        with pytest.raises(Unsupported, match='meet at a corner'):
            trial([line, edge])
