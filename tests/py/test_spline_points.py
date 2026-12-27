"""Splines with two control points in a row in one place, which SolidCraft refuses."""

import math

import pytest

import fakes
from fakes import obj, pt
from extract import sketch


def exact(points, degree=3, knots=(0, 0, 0, 0, 1, 1, 1, 1)):
    curve = obj("SketchControlPointSpline", isConstruction=False, geometry=fakes.nurbs(
        isPeriodic=False, isRational=False, degree=degree, knots=list(knots),
        controlPoints=[pt(*p) for p in points]))
    return sketch._exact_spline(curve, "s1")


def at(row, t):
    """The point of the spline `row` at `t`, by de Boor's rule."""
    p, knots = row["degree"], row["knots"]
    span = min(max(i for i, knot in enumerate(knots) if knot <= t), len(row["points"]) - 1)
    held = row["points"][span - p:span + 1]
    for r in range(1, p + 1):
        for j in range(p, r - 1, -1):
            low = knots[j + span - p]
            part = (t - low) / (knots[j + 1 + span - r] - low)
            held[j] = [(1 - part) * a + part * b for a, b in zip(held[j - 1], held[j])]
    return held[p]


def apart(row):
    return all(math.dist(a, b) > 1e-6 for a, b in zip(row["points"], row["points"][1:]))


def test_two_middle_points_in_one_place_get_a_knot_between():
    row, why = exact([(0, 0), (1, 2), (1, 2), (3, 0)])
    assert why is None and row["degree"] == 3
    assert row["knots"] == [0, 0, 0, 0, 0.5, 1, 1, 1, 1]
    assert row["points"] == [[0, 0], [5, 10], [10, 20], [20, 10], [30, 0]]


@pytest.mark.parametrize("points, degree, knots", [
    ([(0, 0), (1, 2), (1, 2), (3, 0)], 3, (0, 0, 0, 0, 1, 1, 1, 1)),
    ([(0, 0), (1, 2), (1, 2), (1, 2), (3, 0)], 4, (0,) * 5 + (2,) * 5),
    ([(0, 0), (1, 2), (2, 3), (2, 3), (3, 0), (4, 1)], 3, (0, 0, 0, 0, .3, .7, 1, 1, 1, 1)),
])
def test_the_curve_stays_the_same(points, degree, knots):
    row, why = exact(points, degree, knots)
    assert why is None and apart(row)
    was = {"points": [[10 * x, 10 * y] for x, y in points], "degree": degree, "knots": list(knots)}
    for n in range(41):
        t = knots[-1] * n / 40
        assert at(row, t) == pytest.approx(at(was, t), abs=1e-9)


def test_a_straight_one_becomes_a_line_of_two_points():
    row, _ = exact([(0, 0), (0, 0), (3, 4), (3, 4)])
    assert (row["points"], row["degree"], row["knots"]) == ([[0, 0], [30, 40]], 1, [0, 0, 1, 1])


@pytest.mark.parametrize("points", [
    [(0, 0), (0, 0), (1, 2), (3, 0)],    # a bent curve that starts without a speed
    [(0, 0), (0, 0), (4, 0), (3, 0)],    # straight, but it runs back
    [(1, 1), (1, 1), (1, 1), (1, 1)],    # no curve at all
])
def test_one_that_cannot_be_written_is_refused_by_name(points):
    row, why = exact(points)
    assert row is None and 'two consecutive spline control points are in one place' in why


def test_a_curve_of_degree_2_with_two_in_one_place_is_refused():
    row, why = exact([(0, 0), (1, 2), (1, 2), (3, 0)], 2, (0, 0, 0, .5, 1, 1, 1))
    assert row is None and 'two consecutive spline control points are in one place' in why


def test_any_other_spline_stays_as_it_is():
    row, _ = exact([(0, 0), (1, 2), (2, 2), (3, 0)])
    assert len(row["points"]) == 4 and row["knots"] == [0, 0, 0, 0, 1, 1, 1, 1]
