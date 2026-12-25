"""Exact model-edge guides; all dimensions here are made-up centimeters."""

import math

import pytest

import fakes
from fakes import NS, obj, pt
from extract import extract_design
from extract.common import Context
from extract.features import Unsupported
from extract.guide_edges import capture, capture_chain
from extract.sweep_path import Path
from test_extract import validate
from test_sweep_kinds import _design, _face, SQUARE


def _line(a=(1, 0, 0), b=(2, 0, 4)):
    return obj("BRepEdge", geometry=obj("Line3D", startPoint=pt(*a), endPoint=pt(*b)))


def _loft(guides, center=True, condition="Free", suppressed=False):
    sections = [fakes.box_sketch("low"), fakes.box_sketch("high")]
    sections[1].transform = fakes.transform((0, 0, 4), (1, 0, 0), (0, 1, 0), (0, 0, 1))
    feature = obj("LoftFeature", isClosed=False, isSolid=True, operation=3,
                  centerLineOrRails=NS(count=len(guides), isCenterLine=center,
                                      item=lambda i: NS(entity=guides[i] if isinstance(guides[i], list) else [guides[i]])),
                  loftSections=[NS(entity=fakes.profile_for(sketch),
                                   endCondition=obj("Loft" + condition + "EndCondition")) for sketch in sections])
    design = fakes.fake_design([*(fakes.timeline_object(sketch, "Section") for sketch in sections),
                                fakes.timeline_object(feature, "Loft", suppressed)])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model


@pytest.mark.parametrize("center", [True, False])
def test_loft_model_edges_get_exact_guides_in_the_timeline(center):
    edges = [_line((0, 0, 0), (0, 0, 4))] if center else [
        _line((0, 0, 0), (0, 0, 4)), _line((4, 0, 0), (4, 0, 4))]
    model = _loft(edges, center)
    loft = model["timeline"][-1]
    assert loft["kind"] == "loft", model["warnings"]
    refs = [loft["centerline"]] if center else loft["rails"]
    assert len(refs) == len(edges)
    sketches = {row["id"]: row for row in model["timeline"] if row["kind"] == "sketch"}
    for guide, edge in zip(refs, edges):
        path = Path([dict(sketch=guide["sketch"], curve=guide["curves"][0])], sketches)
        assert path.point(0) == pytest.approx([10 * v for v in vars(edge.geometry.startPoint).values()])
        assert path.point(path.length) == pytest.approx([10 * v for v in vars(edge.geometry.endPoint).values()])
    assert any("exact sketch copies" in warning for warning in model["warnings"])


@pytest.mark.parametrize("kind", ["arc", "spline"])
def test_loft_centerline_can_be_an_exact_planar_curve(kind):
    if kind == "arc":
        shape = obj("Arc3D", center=pt(0, 0, 0), startPoint=pt(2, 0, 0), normal=pt(0, 1, 0),
                    radius=2, startAngle=0, endAngle=math.pi / 2)
    else:
        shape = fakes.nurbs(controlPoints=[pt(0, 0, 0), pt(1, 0, 2), pt(0, 0, 4)], degree=2,
                            knots=[0, 0, 0, 1, 1, 1], isPeriodic=False, isRational=True, weights=[1, .5, 1])
    model = _loft([obj("BRepEdge", geometry=shape)])
    loft = model["timeline"][-1]
    assert loft["kind"] == "loft", model["warnings"]
    row = next(row for row in model["timeline"] if row["id"] == loft["centerline"]["sketch"])
    if kind == "arc":
        assert row["arcs"][0]["sweep_deg"] == pytest.approx(90)
    else:
        assert row["splines"][0]["weights"] == [1, .5, 1]


@pytest.mark.parametrize("center,condition,reason", [
    (False, "Free", "one guide rail"),
    (True, "Tangent", "no end condition together with a center line"),
])
def test_model_edge_guides_keep_the_existing_loft_limits(center, condition, reason):
    model = _loft([_line()], center, condition)
    assert not any(row["kind"] == "loft" for row in model["timeline"])
    assert any(reason in warning for warning in model["warnings"])


def _sweep(edge, face=None):
    design = _design([face or _face(40, [(2 * x, 2 * y) for x, y in SQUARE], area=1600)],
                     rail=((10, 0), (20, 40)))
    design.timeline.item(2).entity.guideRail = [NS(entity=edge)]
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model


def test_sweep_straight_model_edge_rail_still_needs_the_matching_end_face():
    model = _sweep(_line())
    sweep = model["timeline"][-1]
    assert sweep["kind"] == "sweep", model["warnings"]
    assert sweep["rail_fit"] == "scale"
    sketch = next(row for row in model["timeline"] if row["id"] == sweep["guide_rail"]["sketch"])
    path = Path([dict(sketch=sketch["id"], curve=sweep["guide_rail"]["curves"][0])], {sketch["id"]: sketch})
    assert path.point(0) == pytest.approx([10, 0, 0])
    assert path.point(path.length) == pytest.approx([20, 0, 40])
    refused = _sweep(_line(), _face(40))
    assert not any(row["kind"] == "sweep" for row in refused["timeline"])
    assert any("no end face is where" in warning for warning in refused["warnings"])


@pytest.mark.parametrize("middle,next_start,kept", [
    ((1.5, -2), (1.5, -2), True),
    ((1.6, -2), (1.6, -2), False),
    ((1.5, -2), (1.51, -2), False),
])
def test_only_a_connected_straight_sketch_chain_can_be_one_sweep_rail(middle, next_start, kept):
    design = _design([_face(40, [(2 * x, 2 * y) for x, y in SQUARE], area=1600)],
                     rail=((10, 0), (20, 40)))
    sketch = design.timeline.item(1).entity
    rails = [fakes.sketch_line(middle, (1, 0), "rail1"),
             fakes.sketch_line(next_start, (2, -4), "rail2")]
    for rail in rails:
        rail.parentSketch = sketch
    sketch.sketchCurves.sketchLines[-1:] = rails
    design.timeline.item(2).entity.guideRail = [NS(entity=rail) for rail in rails]
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    sweeps = [row for row in model["timeline"] if row["kind"] == "sweep"]
    assert bool(sweeps) == kept, model["warnings"]
    if kept:
        assert len(sweeps[0]["guide_rail"]["curves"]) == 2
        assert sweeps[0]["rail_fit"] == "scale"


@pytest.mark.parametrize("edge,reason", [
    (_line((1, 0, 0), (2, 0, 3)), "ends before its path"),
    (_line((1, 0, 1), (2, 0, 4)), "doesn't start in the plane"),
    (_line((1, 0, 0), (2, 1, 4)), "in one plane"),
    (obj("BRepEdge", geometry=obj("Arc3D", center=pt(0, 0, 0), startPoint=pt(1, 0, 0),
                                  normal=pt(0, 1, 0), radius=1, startAngle=0, endAngle=1)), "straight"),
])
def test_model_rails_keep_the_straight_coplanar_full_length_checks(edge, reason):
    model = _sweep(edge)
    assert not any(row["kind"] == "sweep" for row in model["timeline"])
    assert any(reason in warning for warning in model["warnings"])


def test_unread_guide_geometry_keeps_the_original_error_and_the_next_step():
    class LostEdge:
        objectType = "adsk::fusion::BRepEdge"

        @property
        def geometry(self):
            raise RuntimeError("guide geometry was removed")

    design = _design([_face(40)], rail=((10, 0), (20, 40)))
    design.timeline.item(2).entity.guideRail = [NS(entity=LostEdge())]
    design.timeline = fakes.Timeline([*(design.timeline.item(i) for i in range(design.timeline.count)),
                                     fakes.timeline_object(fakes.box_sketch("next"), "Next")])
    model = extract_design(fakes.fake_app(), design)
    assert any("geometry" in warning and "guide geometry was removed" in warning for warning in model["warnings"])
    assert model["timeline"][-1]["kind"] == "sketch"


def test_capture_does_not_register_failed_or_temporary_edges():
    ctx = Context()
    capture(_line(), NS(), "guide", "Guide", False, ctx)
    assert not getattr(ctx, "base_edge_refs", {})
    assert not ctx.sketch_entries
    edge = obj("BRepEdge", geometry=obj("Ellipse3D"))
    with pytest.raises(Unsupported, match="Ellipse3D"):
        capture(edge, NS(), "guide", "Guide", False, ctx)


def test_loft_combines_coplanar_edges_in_the_original_order():
    arc = obj("BRepEdge", geometry=obj("Arc3D", center=pt(1, 0, 1), startPoint=pt(1, 0, 0),
                                      normal=pt(0, 1, 0), radius=1, startAngle=0, endAngle=math.pi / 2))
    model = _loft([[_line((0, 0, 0), (1, 0, 0)), arc]])
    loft = model["timeline"][-1]
    assert loft["kind"] == "loft", model["warnings"]
    ref = loft["centerline"]
    row = next(row for row in model["timeline"] if row["id"] == ref["sketch"])
    path = Path([dict(sketch=ref["sketch"], curve=eid) for eid in ref["curves"]], {row["id"]: row})
    assert path.point(0) == pytest.approx([0, 0, 0])
    assert path.point(10 + 5 * math.pi / 2) == pytest.approx(
        [10 * (1 - math.sqrt(.5)), 0, 10 * (1 - math.sqrt(.5))])
    assert path.point(path.length) == pytest.approx([0, 0, 10])
    assert row["arcs"][0]["sweep_deg"] == pytest.approx(-90)


@pytest.mark.parametrize("edges,reason", [
    ([_line((0, 0, 0), (1, 0, 0)), _line((1, 0, 0), (1, 1, 0)),
      _line((1, 1, 0), (1, 1, 1))], "non-planar"),
    ([_line((0, 0, 0), (1, 0, 0)), _line((2, 0, 0), (3, 0, 0))], "don't meet end to end"),
])
def test_loft_still_refuses_spatial_or_disconnected_edge_chains(edges, reason):
    model = _loft([edges])
    assert not any(row["kind"] == "loft" for row in model["timeline"])
    assert any(reason in warning for warning in model["warnings"])


def test_spline_names_and_weights_survive_combining_a_guide():
    spline = obj("BRepEdge", geometry=fakes.nurbs(
        controlPoints=[pt(1, 0, 0), pt(2, 1, 0), pt(3, 0, 0)], degree=2,
        knots=[0, 0, 0, 1, 1, 1], isPeriodic=False, isRational=True, weights=[1, .5, 1]))
    row, ids = capture_chain([_line((0, 0, 0), (1, 0, 0)), spline], NS(), "guide", "Guide", False, Context())
    assert ids == ["g1", "s1"]
    assert row["splines"][0]["weights"] == [1, .5, 1]
    assert row["splines"][0]["knots"] == [0, 0, 0, 1, 1, 1]


def test_capture_carries_the_original_proxy_into_the_feature_frame(monkeypatch):
    from extract import guide_edges
    edge = _line()
    proxy = NS(objectType=edge.objectType, assemblyContext=NS(), nativeObject=edge)
    feature, ctx = NS(), Context()

    def placement(raw, owner, context, what, suppressed):
        assert raw is proxy and owner is feature and context is ctx
        assert suppressed
        return [0, -1, 0, 50, 1, 0, 0, 20, 0, 0, 1, 0]

    monkeypatch.setattr(guide_edges, "_reference", placement)
    row = capture(proxy, feature, "guide", "Guide", True, ctx)
    path = Path([dict(sketch=row["id"], curve="e1")], {row["id"]: row})
    assert row["suppressed"]
    assert path.point(0) == pytest.approx([50, 30, 0])
    assert path.point(path.length) == pytest.approx([50, 40, 40])
