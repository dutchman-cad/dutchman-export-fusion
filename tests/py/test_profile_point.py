"""Profile picks keep their clearance from every trimmed outline, including holes."""

import math

import pytest
import fakes
from fakes import NS, pt
from extract import profile_point
from test_region_curves import line, piece, region, model, square


def stroke(points, kind="Line3D"):
    return NS(geometry=fakes.curve3d(kind, evaluator=NS(
        getParameterExtents=lambda: (True, 0, 1),
        getStrokes=lambda low, high, tolerance: (True, [pt(*p) for p in points]))))


def polygon(points):
    return [stroke([a, b]) for a, b in zip(points, points[1:] + points[:1])]


def profile(*loops):
    return NS(profileLoops=[NS(profileCurves=loop) for loop in loops])


def arc(radius, start=0, end=2 * math.pi, center=(0, 0)):
    points = [(center[0] + radius * math.cos(t), center[1] + radius * math.sin(t))
              for t in [start + (end - start) * n / 128 for n in range(129)]]
    return stroke(points, "Circle3D" if end - start == 2 * math.pi else "Arc3D")


def test_safe_existing_point_is_preserved_exactly():
    made = profile(polygon([(0, 0), (1, 0), (1, 1), (0, 1)]))
    preferred = [0.123456789, 0.4]
    chosen, narrow = profile_point.choose(made, preferred)
    assert chosen is preferred
    assert not narrow


def test_thin_l_finds_the_inside_corner():
    width = 0.02  # 0.2 mm arms
    made = profile(polygon([(0, 0), (1, 0), (1, width), (width, width), (width, 1), (0, 1)]))
    chosen, narrow = profile_point.choose(made, [0.5, width])
    expected = width * (2 - math.sqrt(2))
    assert chosen == pytest.approx([expected, expected], abs=0.0003)
    assert not narrow


def test_thin_ring_includes_the_hole():
    made = profile([arc(0.1)], [arc(0.09)])
    chosen, narrow = profile_point.choose(made, [0, 0])
    assert math.hypot(*chosen) == pytest.approx(0.095, abs=0.0001)
    assert not narrow
    assert profile_point.choose(made, [0, 0]) == (chosen, narrow)


def test_half_moon_between_two_arcs():
    # Two arcs meet at their ends, leaving a crescent above the inner arc.
    angle = math.atan2(0.075, 0.1)
    made = profile([arc(0.1, 0, math.pi),
                    arc(0.125, math.pi - angle, angle, center=(0, -0.075))])
    chosen, narrow = profile_point.choose(made, [0, 0])
    assert chosen[1] == pytest.approx(0.075, abs=0.0004)
    assert profile_point.clearance(profile_point.boundary(made), chosen) > 0.0245
    assert not narrow


def test_slot_point_near_the_border_moves_to_the_middle():
    made = profile(polygon([(0, 0), (1, 0), (1, 0.02), (0, 0.02)]))
    chosen, narrow = profile_point.choose(made, [0.4, 0.0000001])
    assert chosen == pytest.approx([0.5, 0.01])
    assert not narrow


def test_point_outside_concave_outline_is_replaced():
    made = profile(polygon([(0, 0), (1, 0), (1, 0.2), (0.2, 0.2), (0.2, 1), (0, 1)]))
    preferred = [0.5, 0.5]
    chosen, narrow = profile_point.choose(made, preferred)
    assert chosen != preferred
    assert profile_point.clearance(profile_point.boundary(made), chosen) > 0.11
    assert not narrow


def test_too_narrow_keeps_existing_selection():
    made = profile(polygon([(0, 0), (0.01, 0), (0.01, 0.0001), (0, 0.0001)]))
    preferred = [0.005, 0.00005]
    assert profile_point.choose(made, preferred) == (preferred, True)
    assert profile_point.choose(made) == (None, True)


def test_unreadable_curve_keeps_existing_point():
    class Broken:
        @property
        def profileLoops(self):
            raise RuntimeError('unavailable')
    preferred = [1, 2]
    assert profile_point.choose(Broken(), preferred) == (preferred, False)


def test_extrude_replaces_a_centroid_on_the_border():
    sketch = square()
    made = region(sketch, [piece(c) for c in sketch.sketchCurves.sketchLines])
    made.areaProperties = lambda: NS(area=12, centroid=pt(2, 0.0000001))
    ref = model(sketch, made)['timeline'][1]['profiles'][0]
    assert ref['point'] == pytest.approx([20, 15])


def test_narrow_extrude_reports_unchanged_selection():
    corners = [(0, 0), (0.01, 0), (0.01, 0.0001), (0, 0.0001)]
    lines = [line(a, b, f'e{n}') for n, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1]))]
    sketch = fakes.fake_sketch('s', lines)
    made = region(sketch, [piece(c) for c in lines])
    made.areaProperties = lambda: NS(area=0.000001, centroid=pt(0.005, 0.00005))
    result = model(sketch, made)
    assert result['timeline'][1]['profiles'][0]['point'] == [0.05, 0.0005]
    assert any('no point at least 0.001 mm' in warning for warning in result['warnings'])


def test_sampled_spline_boundary_is_used():
    made = profile([stroke([(0, 0), (0.5, 0.1), (1, 0)], "NurbsCurve3D"),
                    stroke([(1, 0), (1, 1), (0, 1), (0, 0)])])
    chosen, narrow = profile_point.choose(made, [0.5, 0.05])
    assert chosen[1] > 0.5
    assert profile_point.clearance(profile_point.boundary(made), chosen) > 0.44
    assert not narrow


def test_exact_clearance_threshold_keeps_a_line_profile_point():
    made = profile(polygon([(0, 0), (1, 0), (1, 1), (0, 1)]))
    preferred = [0.5, 0.005]
    assert profile_point.choose(made)[0] == [0.5, 0.5]
    assert profile_point.choose(made, preferred)[0] is preferred
