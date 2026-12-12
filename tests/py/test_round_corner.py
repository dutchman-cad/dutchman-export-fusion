"""F08g rule Round reliefs at Intersection and their refusals, using fake Fusion objects."""
import math

import pytest

from test_extract import _corner_flange, _flange_entry, _override, fakes


def _feature(t=2, r=1, size=8, placement=1):
    feature = _corner_flange(0, placement)
    rule = feature.parentComponent.activeSheetMetalRule
    rule.thickness = fakes.param(t / 10)
    rule.bendRadius = fakes.param(r / 10)
    rule.gap = fakes.param(.05)
    rule.twoBendReliefSize = fakes.param(size / 10)
    return feature


@pytest.mark.parametrize('t,r,size,height,angle', [
    (2, 1, 8, 20, 90), (2, 2, 8, 20, 90), (3, 1, 12, 20, 90),
    (2, 1, 6, 20, 90), (2, 1, 8, 30, 120),
])
def test_round_rule(t, r, size, height, angle):
    feature = _feature(t, r, size)
    feature.definition.distance = fakes.param(height / 10)
    feature.definition.angle = fakes.param(math.radians(angle))
    entry = _flange_entry(feature)
    assert entry['kind'] == 'sheet_flange', entry
    assert entry['parameters']['corner_relief_shape'] == 'round'
    assert entry['parameters']['corner_relief'] == pytest.approx(size)
    assert entry['relief_rule']['gap'] == .5


@pytest.mark.parametrize('placement,label', [(0, 'No'), (2, 'Tangent'), (3, 'Vertex')])
def test_round_unmeasured_placement(placement, label):
    entry = _flange_entry(_feature(placement=placement))
    assert entry['kind'] == 'unsupported'
    assert 'Flange1' in entry['reason']
    assert f'round relief placement {placement} ({label}) is not supported yet' in entry['reason']


@pytest.mark.parametrize('size', [2, 4, 5.9])
def test_round_small_size_refused(size):
    entry = _flange_entry(_feature(size=size))
    assert entry['kind'] == 'unsupported'
    assert 'Flange1' in entry['reason']
    assert 'round relief size smaller than twice the thickness plus bend radius is not supported yet' in entry['reason']


@pytest.mark.parametrize('placement', [0, 1, 2])
def test_round_override_refused(placement):
    feature = _feature()
    feature.twoBendCornerOverride = _override(True, shape=0, size=fakes.param(.8), placement=placement)
    entry = _flange_entry(feature)
    assert entry['kind'] == 'unsupported'
    assert 'Flange1' in entry['reason']
    assert f'round relief placement {placement}' in entry['reason']
    assert 'not supported yet' in entry['reason']


@pytest.mark.parametrize('change', [dict(bendPositionType=1), dict(heightDatumType=0)])
def test_round_unmeasured_datum(change):
    feature = _feature()
    for key, value in change.items():
        setattr(feature.definition, key, value)
    entry = _flange_entry(feature)
    assert entry['kind'] == 'unsupported'
    assert 'not supported yet' in entry['reason']
