"""The tangency weight of a fillet, which pulls the round away from a circle."""

import pytest

import fakes
from test_extract import _constant_set, _fillet_model, _straight_edge, _variable_set

EDGE = ((0, 0, 0), (0, 0, 1))


@pytest.mark.parametrize("make", [lambda **kw: _constant_set([_straight_edge(*EDGE)], .3, **kw),
                                  lambda **kw: _variable_set(_straight_edge(*EDGE), .1, .2, **kw)])
def test_only_a_weight_of_one_is_a_round(make):
    assert _fillet_model([make(tangencyWeight=fakes.param(1.0))])["timeline"][-1]["kind"] == "fillet"
    entry = _fillet_model([make(tangencyWeight=fakes.param(1.5))])["timeline"][-1]
    assert entry["kind"] == "unsupported"
    assert "a tangency weight of 1.5" in entry["reason"]
