import math

import pytest

from extract import geometry, units
from fakes import NS


def test_arc_sweep_counter_clockwise_quarter():
    assert math.isclose(geometry.arc_sweep_deg([0, 0], [1, 0], [0, 1]), 90.0)


def test_arc_sweep_wraps_past_360():
    assert math.isclose(geometry.arc_sweep_deg([0, 0], [0, 1], [1, 0]), 270.0)


def test_arc_sweep_is_negative_when_the_arc_normal_is_flipped():
    assert math.isclose(geometry.arc_sweep_deg([0, 0], [1, 0], [0, 1], normal_z=-1), -270.0)


def test_arc_with_equal_ends_is_a_full_turn():
    assert math.isclose(geometry.arc_sweep_deg([0, 0], [1, 0], [1, 0]), 360.0)


def test_standard_planes():
    assert geometry.classify_plane([0, 0, 0], [1, 0, 0], [0, 1, 0]) == ("XY", 0.0)
    assert geometry.classify_plane([0, 0, 7], [1, 0, 0], [0, 1, 0]) == ("XY", 7.0)
    assert geometry.classify_plane([0, 0, 0], [1, 0, 0], [0, 0, -1]) == ("XZ", 0.0)
    assert geometry.classify_plane([0, 5, 0], [1, 0, 0], [0, 0, -1]) == ("XZ", 5.0)
    assert geometry.classify_plane([0, 0, 0], [0, 1, 0], [0, 0, 1]) == ("YZ", 0.0)


def test_a_plane_off_the_axis_is_not_standard():
    assert geometry.classify_plane([3, 0, 7], [1, 0, 0], [0, 1, 0]) == (None, 0.0)
    assert geometry.classify_plane([0, 0, 0], [0, 1, 0], [1, 0, 0]) == (None, 0.0)


def test_free_points_drop_endpoints():
    pts = [("p1", [0, 0]), ("p2", [5, 5])]
    assert geometry.free_points(pts, [[0, 0]]) == [("p2", [5, 5])]


def test_extrude_extent_kinds():
    assert geometry.extrude_extent("one_side", 10) == {"type": "distance", "distance_mm": 10, "direction": "positive"}
    assert geometry.extrude_extent("one_side", -10)["direction"] == "negative"
    assert geometry.extrude_extent("symmetric", 5, symmetric_full_length=False)["distance_mm"] == 10
    assert geometry.extrude_extent("symmetric", 5, symmetric_full_length=True)["distance_mm"] == 5
    assert geometry.extrude_extent("two_sides", 4, 2) == {"type": "two_sides", "distance_mm": 4, "distance2_mm": 2}
    assert geometry.extrude_extent("through_all") == {"type": "through_all", "direction": "positive"}
    assert geometry.extrude_extent("one_side", 0) is None
    assert geometry.extrude_extent("up_to_face") is None


@pytest.mark.parametrize("args", [
    ("one_side",), ("symmetric", 0), ("symmetric",),
    # A side without a distance, or one that runs back into the other, has no neutral form.
    ("two_sides", 4), ("two_sides", 4, 0), ("two_sides", -4, 2), ("two_sides", 4, -2),
])
def test_an_extent_without_a_neutral_form(args):
    assert geometry.extrude_extent(*args) is None


def test_a_plane_turned_in_itself_or_away_from_its_axis_is_not_standard():
    assert geometry.classify_plane([0, 0, 0], [0, 1, 0], [-1, 0, 0]) == (None, 0.0)
    assert geometry.classify_plane([0, 0, 0], [-1, 0, 0], [0, 1, 0]) == (None, 0.0)
    # The length of the directions doesn't count.
    assert geometry.classify_plane([0, 0, -7], [2, 0, 0], [0, 3, 0]) == ("XY", -7)


def test_a_vector_without_a_length_stays_as_it_is():
    assert geometry.normalize([0, 0, 0]) == [0, 0, 0]
    assert geometry.normalize([0, 3, 4]) == [0, .6, .8]


def test_vectors_of_different_lengths_are_never_close():
    assert not geometry.close([1, 2], [1, 2, 0])


def test_points_become_millimeters_and_directions_stay():
    assert units.point3_mm(NS(x=1, y=-2, z=.5)) == [10, -20, 5]
    assert units.point3_mm(NS(x=1, y=-2)) == [10, -20, 0]
    assert units.point2_mm(NS(x=1, y=-2, z=.5)) == [10, -20]
    assert units.vector3(NS(x=0, y=0, z=1)) == [0, 0, 1]


@pytest.mark.parametrize("unit, value, quantity, stated", [
    ("mm", 2.5, "length", 25), ("in", 2.54, "length", 25.4),  # Fusion holds every length in cm
    ("deg", math.pi / 2, "angle", 90), ("rad", math.pi, "angle", 180),
    ("", 3, "unitless", 3), ("kg", 3, "unitless", 3),
])
def test_a_parameter_in_the_units_of_the_model(unit, value, quantity, stated):
    assert units.quantity_of(unit) == quantity
    assert math.isclose(units.internal_to_model(value, quantity), stated)
