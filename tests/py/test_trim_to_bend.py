"""Regression coverage for the six independently measured Fusion corners."""
import math

import pytest

from test_extract import _corner_flange, _flange_entry, fakes


@pytest.mark.parametrize('thickness,radius,gap,height,angle', [
    (2, 1, .5, 20, 90),
    (2, 2, .5, 20, 90),
    (3, 1, .5, 20, 90),
    (2, 1, 1, 20, 90),
    (2, 1, .5, 30, 90),
    (2, 1, .5, 30, 120),
])
def test_trim_to_bend_rule(thickness, radius, gap, height, angle):
    feature = _corner_flange(3)
    rule = feature.parentComponent.activeSheetMetalRule
    rule.thickness = fakes.param(thickness / 10)
    rule.bendRadius = fakes.param(radius / 10)
    rule.gap = fakes.param(gap / 10)
    rule.twoBendReliefSize = None  # TrimToBend has no explicit relief size.
    feature.definition.distance = fakes.param(height / 10)
    feature.definition.angle = fakes.param(math.radians(angle))
    entry = _flange_entry(feature)
    assert entry['kind'] == 'sheet_flange', entry
    params = entry['parameters']
    assert params['corner_relief_shape'] == 'notch'
    assert params['corner_relief'] == thickness + radius
    assert params['radius'] == radius
    assert params['height'] == height
    assert params['angle'] == pytest.approx(angle)
    assert entry['relief_rule']['gap'] == gap
