"""F08g rule square reliefs and conservative refusals, using fake Fusion objects."""
import math

import pytest

from test_extract import _corner_flange, _flange_entry, _override, fakes


@pytest.mark.parametrize('t,r,size,height,angle', [
    (2, 1, 8, 20, 90), (2, 2, 8, 20, 90), (3, 1, 12, 20, 90),
    (2, 1, 6, 20, 90), (2, 1, 8, 30, 120),
])
def test_square_rule(t, r, size, height, angle):
    feature = _corner_flange(1, 1)
    rule = feature.parentComponent.activeSheetMetalRule
    rule.thickness = fakes.param(t / 10)
    rule.bendRadius = fakes.param(r / 10)
    rule.gap = fakes.param(.05)
    rule.twoBendReliefSize = fakes.param(size / 10)
    feature.definition.distance = fakes.param(height / 10)
    feature.definition.angle = fakes.param(math.radians(angle))
    entry = _flange_entry(feature)
    assert entry['kind'] == 'sheet_flange', entry
    assert entry['parameters']['corner_relief_shape'] == 'rectangular'
    assert entry['parameters']['corner_relief'] == size
    assert entry['relief_rule']['gap'] == .5


@pytest.mark.parametrize('placement', [0, 2, 3, 99])
def test_square_unmeasured_placement(placement):
    entry = _flange_entry(_corner_flange(1, placement))
    assert entry['kind'] == 'unsupported'
    assert 'Flange1' in entry['reason']
    assert 'square relief placement' in entry['reason']
    assert 'not supported yet' in entry['reason']


def test_square_small_fallback_refused():
    feature = _corner_flange(1, 1)
    feature.parentComponent.activeSheetMetalRule.twoBendReliefSize = fakes.param(.2)
    entry = _flange_entry(feature)
    assert entry['kind'] == 'unsupported'
    assert 'square relief smaller than the bend zone is not supported yet' in entry['reason']


def test_square_override_refused():
    entry = _flange_entry(_corner_flange(twoBendCornerOverride=_override(
        True, shape=1, size=fakes.param(.8), placement=1)))
    assert entry['kind'] == 'unsupported'
    assert 'shape 1 (square) is not supported yet' in entry['reason']


@pytest.mark.parametrize('change', [dict(bendPositionType=1), dict(heightDatumType=0)])
def test_square_unmeasured_datum(change):
    feature = _corner_flange(1, 1)
    for key, value in change.items():
        setattr(feature.definition, key, value)
    entry = _flange_entry(feature)
    assert entry['kind'] == 'unsupported'
    assert 'not supported yet' in entry['reason']
