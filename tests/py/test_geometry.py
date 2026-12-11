import math

from extract import geometry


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
