"""Fillets of a kind that can't be exported are refused with what they are."""

import pytest

import fakes
from test_extract import _constant_set, _fillet_model, _straight_edge

EDGE = ((0, 0, 0), (0, 0, 1))


@pytest.mark.parametrize("kind, reason", [
    ("AsymmetricFilletEdgeSet", "a different radius on each side"),
    ("ChordLengthFilletEdgeSet", "a width instead of a radius"),
    ("SomeLaterFilletEdgeSet", "SomeLaterFilletEdgeSet: unknown kind of fillet"),
])
def test_other_edge_sets_are_named(kind, reason):
    edges = fakes.obj(kind, edges=[_straight_edge(*EDGE)])
    entry = _fillet_model([edges])["timeline"][-1]
    assert entry["kind"] == "unsupported" and reason in entry["reason"]


def test_a_setback_without_distances_says_so():
    entry = _fillet_model([_constant_set([_straight_edge(*EDGE)], .3)], isRollingBallCorner=False)["timeline"][-1]
    assert entry["kind"] == "unsupported" and "doesn't give the setback distances" in entry["reason"]
