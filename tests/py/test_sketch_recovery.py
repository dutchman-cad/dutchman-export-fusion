"""Sketch recovery requires exact geometry and keeps unrelated readable inputs."""

import math

import pytest

import fakes
from fakes import NS, obj, pt
from extract.sketch import _resolved_spline
from test_profile_curves import curve, quarter_ellipses, read_sketch, size
from test_region_curves import model, outline, piece, refused, region, square


class UnreadReference:
    def __init__(self, geometry):
        self.geometry = geometry

    @property
    def sketchEntity(self):
        raise RuntimeError("2 : curve reference unavailable")


@pytest.mark.parametrize("missing", ["null", "absent", "unreadable"])
def test_missing_straight_profile_reference_is_proved_by_geometry_and_area(missing):
    sketch = square()
    pieces = [piece(c) for c in sketch.sketchCurves.sketchLines]
    geometry = pieces[0].geometry
    pieces[0] = {"null": NS(sketchEntity=None, geometry=geometry),
                 "absent": NS(geometry=geometry),
                 "unreadable": UnreadReference(geometry)}[missing]
    result = model(sketch, region(sketch, pieces, area=12))
    assert outline(result) == ["l1", "l2", "l3", "l4"]
    x, y = result["timeline"][1]["profiles"][0]["pick_point"]
    assert 0 < x < 40 and 0 < y < 30
    assert any("missing region curve reference is recovered" in w for w in result["warnings"])
    if missing == "unreadable":
        assert any("2 : curve reference unavailable" in w for w in result["warnings"])


@pytest.mark.parametrize("fault", ["duplicate", "construction", "outside", "off_plane", "curved",
                                   "open", "wrong_area", "no_area", "unreadable_area", "no_strokes",
                                   "no_pick"])
def test_missing_profile_reference_is_not_guessed(fault, monkeypatch):
    sketch = square()
    lines = sketch.sketchCurves.sketchLines
    pieces = [piece(c) for c in lines]
    pieces[0].sketchEntity = None
    profile = region(sketch, pieces, area=12)
    if fault == "duplicate":
        lines.append(fakes.sketch_line((0, 0), (4, 0), "duplicate"))
    elif fault == "construction":
        lines[0].isConstruction = True
    elif fault == "outside":
        pieces[0].geometry.endPoint = pt(5, 0)
    elif fault == "off_plane":
        pieces[0].geometry.endPoint = pt(4, 0, .01)
    elif fault == "curved":
        pieces[0].geometry.objectType = "adsk::core::NurbsCurve3D"
    elif fault == "open":
        profile.profileLoops[0].profileCurves.pop()
    elif fault == "wrong_area":
        profile.areaProperties = lambda: NS(area=8)
    elif fault == "no_area":
        del profile.areaProperties
    elif fault == "unreadable_area":
        def fail():
            raise RuntimeError("2 : area unavailable")
        profile.areaProperties = fail
    elif fault == "no_strokes":
        del pieces[1].geometry.evaluator
    elif fault == "no_pick":
        monkeypatch.setattr("extract.features._interior_point", lambda _profile: None)
    reason = refused(model(sketch, profile))
    if fault == "unreadable_area":
        assert "2 : area unavailable" in reason
    elif fault == "no_pick":
        assert "needs an interior point to pick the region" in reason


def test_offset_dimension_reads_its_constraint_when_the_constraint_list_omits_it():
    a = fakes.sketch_line((0, 0), (4, 0), "a")
    b = fakes.sketch_line((0, .5), (4, .5), "b")
    sketch = fakes.fake_sketch("s", [a, b])
    offset = obj("OffsetConstraint", parentCurves=[a], childCurves=[b])
    sketch.sketchDimensions = [size("SketchOffsetCurvesDimension", .5, "Gap", offsetConstraint=offset,
                                    isDriving=False)]
    row, warnings = read_sketch(sketch)
    assert [(r["type"], r["refs"]) for r in row["relations"]] == [
        ("parallel", ["l1", "l2"]), ("distance", ["l2.start", "l1"])]
    assert row["relations"][1]["driven"] is True
    assert row["relations"][1]["value"] == 5
    assert not any("can't be carried over" in w for w in warnings)
    sketch.sketchDimensions[0].parameter.value = .7
    row, warnings = read_sketch(sketch)
    assert "relations" not in row
    assert any("distance isn't the one between its curves" in w for w in warnings)


class BrokenRelation:
    objectType = "adsk::fusion::ParallelConstraint"
    entityToken = "broken-relation"

    @property
    def lineOne(self):
        raise RuntimeError("2 : constraint input unavailable")


class BrokenDimension:
    objectType = "adsk::fusion::SketchRadialDimension"
    entityToken = "broken-dimension"

    def __init__(self, entity):
        self.entity = entity

    @property
    def parameter(self):
        raise RuntimeError("2 : dimension value unavailable")


def test_unreadable_constraint_and_dimension_do_not_cost_the_sketch_or_later_steps():
    from test_profile_curves import text_model
    sketch = fakes.box_sketch()
    circle = obj("SketchCircle", centerSketchPoint=fakes.sketch_point(2, 1, "center"),
                 radius=.5, isConstruction=False)
    sketch.sketchCurves.sketchCircles = [circle]
    sketch.geometricConstraints = [BrokenRelation(), obj("HorizontalConstraint", line=sketch.sketchCurves.sketchLines[0])]
    sketch.sketchDimensions = [BrokenDimension(circle), size("SketchDiameterDimension", 1, entity=circle)]
    result = text_model(sketch, fakes.profile_for(sketch))
    assert [r["kind"] for r in result["timeline"]] == ["sketch", "extrude"]
    assert [r["type"] for r in result["timeline"][0]["relations"]] == ["horizontal", "diameter"]
    assert any("2 : constraint input unavailable" in w for w in result["warnings"])
    assert any("2 : dimension value unavailable" in w for w in result["warnings"])


def test_unreadable_driven_flag_never_becomes_a_driving_dimension():
    class UnreadDriving(NS):
        @property
        def isDriving(self):
            raise RuntimeError("2 : driving flag unavailable")
    sketch = fakes.box_sketch()
    line = sketch.sketchCurves.sketchLines[0]
    sketch.sketchDimensions = [UnreadDriving(**vars(size(
        "SketchLinearDimension", 4, entityOne=line.startSketchPoint, entityTwo=line.endSketchPoint)))]
    row, warnings = read_sketch(sketch)
    assert "relations" not in row
    assert any("2 : driving flag unavailable" in w for w in warnings)


def test_unreadable_spline_leaves_other_geometry_and_refuses_its_consumers():
    class UnreadSpline:
        objectType = "adsk::fusion::SketchFixedSpline"
        entityToken, name, isConstruction = "broken-spline", "Curve", False

        @property
        def geometry(self):
            raise RuntimeError("2 : spline geometry unavailable")
    sketch = fakes.box_sketch()
    bad = UnreadSpline()
    sketch.sketchCurves.sketchFixedSplines = [bad, curve()]
    profile = obj("Profile", parentSketch=sketch, profileLoops=[NS(isOuter=True, profileCurves=[NS(sketchEntity=bad)])])
    result = model(sketch, profile)
    assert result["timeline"][0]["kind"] == "sketch"
    assert len(result["timeline"][0]["splines"]) == 1
    assert "2 : spline geometry unavailable" in refused(result)


def test_unreadable_optional_spline_points_leave_the_exact_curve():
    class UnreadPoints(NS):
        @property
        def fitPoints(self):
            raise RuntimeError("2 : fit points unavailable")
    sketch = fakes.fake_sketch("s")
    sketch.sketchCurves.sketchFittedSplines = [UnreadPoints(**vars(curve()))]
    row, warnings = read_sketch(sketch)
    assert row["splines"][0]["points"] == [[0, 0], [10, 10], [20, 0]]
    assert any("2 : fit points unavailable" in w for w in warnings)


def test_unreadable_optional_ellipse_form_leaves_the_exact_spline():
    class UnreadAxis(NS):
        @property
        def majorAxis(self):
            raise RuntimeError("2 : ellipse axis unavailable")
    ellipse = UnreadAxis(objectType="adsk::fusion::SketchEllipse", entityToken="ellipse",
                         isConstruction=False, geometry=quarter_ellipses(2, 1),
                         centerSketchPoint=fakes.sketch_point(0, 0, "center"),
                         majorAxisRadius=2, minorAxisRadius=1)
    sketch = fakes.fake_sketch("s")
    sketch.sketchCurves.sketchEllipses = [ellipse]
    row, warnings = read_sketch(sketch)
    assert row["splines"][0]["id"] == "s1"
    assert row["splines"][0]["weights"] == [1, math.sqrt(.5)] * 4 + [1]
    assert "ellipse" not in row["splines"][0]
    assert any("2 : ellipse axis unavailable" in w for w in warnings)


def test_weighted_degree_one_spline_is_elevated_exactly_span_by_span():
    from extract.text import _pieces
    points, weights, knots = [pt(0, 0), pt(2, 0), pt(2, 3)], [1, 3, 2], [2, 2, 5, 9, 9]
    c = curve(degree=1, controlPoints=points, knots=knots, isRational=True, weights=weights)
    result = _resolved_spline(c, "s1")
    assert result["degree"] == 2
    assert result["points"] == [[0, 0], [15, 0], [20, 0], [20, 12], [20, 30]]
    assert result["knots"] == [2, 2, 2, 5, 5, 9, 9, 9]
    assert result["weights"] == [1, 2, 3, 2.5, 2]
    source = dict(degree=1, points=[[0, 0], [20, 0], [20, 30]], knots=knots, weights=weights)
    for before, after in zip(_pieces("splines", source), _pieces("splines", result)):
        low, high, exact = before
        for part in range(17):
            u = low + (high - low) * part / 16
            assert math.dist(exact(u), after[2](u)) < 1e-12


def test_weighted_degree_one_elevation_respects_target_limits():
    assert _resolved_spline(curve(degree=1, controlPoints=[pt(i, 0) for i in range(251)],
        knots=[0] + list(range(251)) + [250], isRational=True, weights=[1, 2] * 125 + [1]), "s1") is None
    assert _resolved_spline(curve(degree=1, controlPoints=[pt(0, 0), pt(1, 0)],
        knots=[0, 0, 1, 1], isRational=True, weights=[1e308, 1.1e308]), "s1") is None
