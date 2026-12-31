"""Trial readings of small evaluator-backed edges."""
from types import SimpleNamespace as NS
import math

import pytest

from extract.common import Context
from extract.features import (
    Unsupported, _RoundedEdge, _SampledRoundedEdge, _curve_trial, _curve_law_ways,
    extract_fillet, guess_variable_fillets, settle_variable_fillets,
)
from test_extract import _straight_edge, _rail, _variable_set, obj
from fakes import param


REFUSAL = 'variable radius fillet: where its radii are can only be proven along straight edges and arcs'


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
    if middle:
        assert len(ways) > 4
    else:
        assert len(ways) == 2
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
    ways = _curve_law_ways(step, [(0, 1), (.5, 3), (1, 2)], chain)
    assert [way['steps'][0]['start'] for way in ways[:2]] == [[-20, -10, 0], [20, 10, 0]]
    assert all(way['steps'][0]['mid'] == [[.5, 3]] for way in ways)
    assert len(ways) == 4  # Only the smooth laws are missing from the earlier length readings.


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


def read_curve(edges, *, trying=False, linked=False, middle=True):
    ctx = Context()
    ctx.trying, ctx.read_only = trying, linked
    reasons = []
    original = ctx.tries
    ctx.tries = lambda name, why: reasons.append((name, why)) or original(name, why)
    edge_set = _variable_set(edges[0], .1, .2, isTangentChain=False,
                             **(dict(midPositions=[param(.5)], midRadii=[param(.3)]) if middle else {}))
    edge_set.edges = edges
    feature = obj('FilletFeature', name='Round', edgeSets=[edge_set], faces=[])
    return ctx, reasons, feature


@pytest.mark.parametrize('kind', ['NurbsCurve3D', 'Ellipse3D', ''])
def test_first_reading_requests_a_trial_and_keeps_the_exact_refusal(kind):
    edge = curve()
    edge.geometry = obj(kind) if kind else None
    ctx, reasons, feature = read_curve([edge])
    with pytest.raises(Unsupported) as caught:
        extract_fillet(feature, 'v', 'Round', False, ctx)
    assert str(caught.value) == REFUSAL
    assert ctx.tried == ['Round']
    assert reasons == [('Round', REFUSAL)]


@pytest.mark.parametrize('kind', ['NurbsCurve3D', 'Ellipse3D', ''])
@pytest.mark.parametrize('settle', [False, True])
def test_trial_reaches_the_sampled_length_law(kind, settle):
    edge = curve()
    edge.geometry = obj(kind) if kind else None
    ctx, reasons, feature = read_curve([edge], trying=True)
    entry = extract_fillet(feature, 'v', 'Round', False, ctx)
    assert reasons == [('Round', REFUSAL)]
    radii, chain = entry['_guess']
    assert radii == [(0, 1), (.5, 3), (1, 2)]
    assert isinstance(chain[0], _SampledRoundedEdge)
    assert chain[0].at(.5)[0] == pytest.approx([10, 5, 0])
    if settle:
        assert settle_variable_fillets(feature, entry, ctx) == []
    guess_variable_fillets(entry)
    assert '_guess' not in entry
    assert entry['start'] == [0, 0, 0]
    assert entry['mid'] == [[.5, 3]]
    assert entry['edge_sets'][0]['radius_mm'] == 1 and entry['radius2_mm'] == 2
    ways = [entry, *(way['steps'][0] for way in entry['other_ways'])]
    assert ways[1]['start'] == [20, 10, 0] and ways[1]['mid'] == [[.5, 3]]
    assert all(way['if_shape_differs'] for way in entry['other_ways'])
    assert all('_guess' not in row and 'other_ways' not in row for row in ways[1:])


@pytest.mark.parametrize('trying', [False, True])
@pytest.mark.parametrize('hidden', ['suppressed', 'linked'])
def test_hidden_curves_are_never_tried(trying, hidden):
    ctx, reasons, feature = read_curve([curve()], trying=trying, linked=hidden == 'linked')
    with pytest.raises(Unsupported) as caught:
        extract_fillet(feature, 'v', 'Round', hidden == 'suppressed', ctx)
    assert str(caught.value) == REFUSAL
    assert ctx.tried == [] and reasons == [] and ctx.warnings == []


@pytest.mark.parametrize('trying', [False, True])
def test_an_unreadable_curve_is_requested_before_a_trial_reports_why(trying):
    edge = curve()
    edge.evaluator = NS(getParameterExtents=lambda: (False, 0, 1))
    ctx, reasons, feature = read_curve([edge], trying=trying)
    with pytest.raises(Unsupported) as caught:
        extract_fillet(feature, 'v', 'Round', False, ctx)
    expected = REFUSAL + ", and it can't be tried along its curves: an edge can't be evaluated" if trying else REFUSAL
    assert str(caught.value) == expected
    assert reasons == [('Round', REFUSAL)] and ctx.tried == ['Round']


def test_new_smooth_and_backward_parameter_laws_follow_the_earlier_readings():
    chain = trial([curve()])
    radii = [(0, 1), (.5, 3), (1, 2)]
    step = dict(id='v', name='Round', kind='fillet', edge_sets=[dict(radius_mm=1, edges=[])])
    rows = [way['steps'][0] for way in _curve_law_ways(step, radii, chain)]
    assert [row['start'] for row in rows[:4]] == [[0, 0, 0], [20, 10, 0], [0, 0, 0], [20, 10, 0]]
    assert [row['mid'][0][0] for row in rows[:4]] == pytest.approx([.5, .5, .25, .25], abs=1e-5)
    assert all(row['mid'][0][1] == 3 for row in rows[:4])
    assert all(not row.get('smooth') for row in rows[:4])
    for start, position in [([0, 0, 0], .5), ([20, 10, 0], .5),
                            ([0, 0, 0], .25), ([20, 10, 0], .75)]:
        assert any(row['start'] == start and row.get('smooth') and
                   row['mid'][0][0] == pytest.approx(position, abs=1e-5) for row in rows[4:])
    assert any(row['start'] == [20, 10, 0] and not row.get('smooth') and
               row['mid'][0][0] == pytest.approx(.75, abs=1e-5) for row in rows[4:])
    assert all(row not in rows[:i] for i, row in enumerate(rows))


@pytest.mark.parametrize('reverse_native', [False, True])
@pytest.mark.parametrize('line_size,forward,backward', [(1, .625, .375), (2, .6875, .3125)])
def test_parameter_shares_follow_each_edge_and_both_chain_walks(reverse_native, line_size, forward, backward):
    edge = curve()
    if reverse_native:
        edge.startVertex, edge.endVertex = edge.endVertex, edge.startVertex
        edge.evaluator = _rail(lambda t: (2 * (1 - t) ** 2, (1 - t) ** 2, 0)).evaluator
    line = _straight_edge((-2 * line_size, -line_size, 0), (0, 0, 0))
    line.geometry = obj('Line3D')
    line.tangentiallyConnectedEdges = edge.tangentiallyConnectedEdges = [line, edge]
    ctx, _, feature = read_curve([line, edge], trying=True)
    edge_set = feature.edgeSets[0]
    edge_set.midPositions, edge_set.midRadii = [param(.25), param(.75)], [param(.3), param(.4)]
    entry = extract_fillet(feature, 'v', 'Round', False, ctx)
    guess_variable_fillets(entry)
    rows = [entry, *(way['steps'][0] for way in entry['other_ways'])]
    start = [-20 * line_size, -10 * line_size, 0]
    assert rows[0]['start'] == start and rows[0]['mid'] == [[.25, 3], [.75, 4]]
    assert rows[1]['start'] == [20, 10, 0] and rows[1]['mid'] == [[.25, 3], [.75, 4]]
    for smooth in [False, True]:
        for end, positions in [(start, [.25, forward]), ([20, 10, 0], [backward, .75])]:
            assert any(row['start'] == end and bool(row.get('smooth')) == smooth and
                       [t for t, _ in row['mid']] == pytest.approx(positions, abs=1e-5) for row in rows[2:])


def test_parameter_positions_on_a_bent_curve_come_from_its_evaluator():
    edge = _straight_edge((0, 0, 0), (2, 2, 0))
    edge.geometry = obj('NurbsCurve3D')
    edge.evaluator = _rail(lambda t: (2 * t, 2 * t * t, 0)).evaluator
    chain = trial([edge])
    step = dict(id='v', name='Round', kind='fillet', edge_sets=[dict(radius_mm=1, edges=[])])
    rows = [way['steps'][0] for way in _curve_law_ways(step, [(0, 1), (.5, 3), (1, 2)], chain)]
    # Integral of the speed of (2t, 2t^2), divided by its total length.
    at_half = (.5 * math.sqrt(2) + math.asinh(1) / 2) / (math.sqrt(5) + math.asinh(2) / 2)
    assert any(row['start'] == [0, 0, 0] and row['mid'][0][0] == pytest.approx(at_half, abs=1e-5)
               for row in rows)
    assert any(row['start'] == [20, 20, 0] and row['mid'][0][0] == pytest.approx(1 - at_half, abs=1e-5)
               for row in rows)


def test_bad_parameter_data_leaves_the_length_readings_available():
    chain = trial([curve()])
    chain[0].edge.evaluator = NS(getParameterExtents=lambda: (False, 0, 1))
    step = dict(id='v', name='Round', kind='fillet', edge_sets=[dict(radius_mm=1, edges=[])])
    rows = [way['steps'][0] for way in _curve_law_ways(step, [(0, 1), (.5, 3), (1, 2)], chain)]
    assert len(rows) == 4 and all(row['mid'] == [[.5, 3]] for row in rows)


def test_zero_start_radius_keeps_the_schema_orientation_in_added_readings():
    chain = trial([curve()])
    step = dict(id='v', name='Round', kind='fillet', edge_sets=[dict(radius_mm=2, edges=[])])
    rows = [way['steps'][0] for way in _curve_law_ways(step, [(0, 0), (.5, 3), (1, 2)], chain)]
    assert all(row['edge_sets'][0]['radius_mm'] == 2 and row['radius2_mm'] == 0 for row in rows)
    assert any(row['start'] == [20, 10, 0] and row['mid'][0][0] == pytest.approx(.75, abs=1e-5)
               for row in rows)


def test_finished_border_ranking_of_older_readings_stays_ahead_of_new_ones(monkeypatch):
    from extract import features
    chain = trial([curve()])
    step = dict(id='v', name='Round', kind='fillet', edge_sets=[dict(radius_mm=1, edges=[])])
    monkeypatch.setattr(features, '_measured_radius', lambda *_: 1)

    def score(_chain, law, _places, _shown, _smooth, backward):
        return 0, (law[1][0] * 10 + (0 if backward else 1),)

    monkeypatch.setattr(features, '_worst_place', score)
    rows = [way['steps'][0] for way in _curve_law_ways(step, [(0, 1), (.5, 3), (1, 2)], chain, borders=[[]])]
    assert [row['start'] for row in rows[:4]] == [[20, 10, 0], [0, 0, 0], [20, 10, 0], [0, 0, 0]]
    assert [row['mid'][0][0] for row in rows[:4]] == pytest.approx([.25, .25, .5, .5], abs=1e-5)
    assert all(not row.get('smooth') for row in rows[:4])
