"""Made-up spatial sketches; no application runtime is needed."""

import math

import pytest

import fakes
from fakes import NS, obj, pt
from extract import extract_design
from extract.common import Context, token
from extract.features import Unsupported, _loft_chain
from extract.sketch import extract_sketch
from extract.sweep_path import Path
from test_extract import validate


def line(a, b, key):
    return obj("SketchLine", token=key, startSketchPoint=obj("SketchPoint", geometry=pt(*a)),
               endSketchPoint=obj("SketchPoint", geometry=pt(*b)), isConstruction=False)


def spatial(curves, **kwargs):
    sketch = fakes.fake_sketch("space", **kwargs)
    sketch.is3D = True
    for kind, collection in (("SketchLine", "sketchLines"), ("SketchArc", "sketchArcs"),
                             ("SketchFixedSpline", "sketchFixedSplines"), ("SketchCircle", "sketchCircles")):
        setattr(sketch.sketchCurves, collection, [c for c in curves if c.objectType.endswith("::" + kind)])
    for curve in curves:
        curve.parentSketch = sketch
    return sketch


def chain():
    return [line((0, 0, 0), (0, 0, 1), "up"), line((0, 0, 1), (1, 0, 1), "across"),
            line((1, 1, 1), (1, 0, 1), "backward")]


def exported(sketch, steps=(), suppressed=False):
    design = fakes.fake_design([fakes.timeline_object(sketch, "Path", suppressed), *steps])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model


def read(sketch):
    ctx = Context()
    row = extract_sketch(sketch, "t1", "Path", False, ctx)
    ctx.sketch_entries[row["id"]] = row
    return row, ctx


def test_three_directions_and_backward_piece():
    curves = chain()
    sketch = spatial(curves)
    row, ctx = read(sketch)
    assert row["kind"] == "sketch_3d"
    assert [c["id"] for c in row["curves"]] == ["w1", "w2", "w3"]
    path = Path([dict(sketch="t1", curve=c["id"]) for c in row["curves"]], ctx.sketch_entries)
    assert path.length == 30
    assert path.point(30) == [10, 10, 10]
    assert path.direction(25) == [0, 1, 0]
    assert len(ctx.warnings) == 1 and "constraints and dimensions" in ctx.warnings[0]
    assert exported(sketch)["timeline"][0]["curves"] == row["curves"]


def arc():
    return obj("SketchArc", startSketchPoint=obj("SketchPoint", geometry=pt(0, 0, 1)),
               endSketchPoint=obj("SketchPoint", geometry=pt(1, 0, 2)),
               centerSketchPoint=obj("SketchPoint", geometry=pt(1, 0, 1)), radius=1,
               geometry=obj("Arc3D", normal=pt(0, 1, 0), startAngle=0, endAngle=math.pi / 2),
               isConstruction=False)


def test_line_arc_line_out_of_plane():
    sketch = spatial([line((0, 0, 0), (0, 0, 1), "rise"), arc(),
                      line((1, 0, 2), (1, 1, 2), "away")])
    row, ctx = read(sketch)
    assert row["kind"] == "sketch_3d"
    curved = row["curves"][-1]  # collections are emitted lines first
    assert curved["type"] == "arc"
    assert curved["through"] == pytest.approx([10 - 10 / math.sqrt(2), 0, 10 + 10 / math.sqrt(2)])
    path = Path([dict(sketch="t1", curve=eid) for eid in ("w1", "w3", "w2")], ctx.sketch_entries)
    assert path.length == pytest.approx(20 + 5 * math.pi)
    assert path.point(path.length) == pytest.approx([10, 10, 20])


def spline(knots=None, **kwargs):
    g = obj("NurbsCurve3D", controlPoints=[pt(0, 0, 0), pt(0, 0, 1), pt(1, 0, 2), pt(1, 1, 3)],
            degree=3, knots=knots or [0, 0, 0, 0, 1, 1, 1, 1], isPeriodic=False, isRational=False)
    for key, value in kwargs.items():
        setattr(g, key, value)
    return obj("SketchFixedSpline", geometry=g, isConstruction=False)


def test_exact_spatial_control_spline():
    row, ctx = read(spatial([spline()]))
    assert row["curves"][0]["type"] == "spline"
    path = Path([dict(sketch="t1", curve="w1")], ctx.sketch_entries)
    assert path.point(0) == pytest.approx([0, 0, 0], abs=1e-8)
    assert path.point(path.length) == pytest.approx([10, 10, 30], abs=1e-8)
    with pytest.raises(Unsupported, match="partial 3D spline"):
        path.cut(1, path.length - 1, "cut", "Cut", {})


@pytest.mark.parametrize("changes", [dict(isPeriodic=True), dict(degree=2), dict(isRational=True)])
def test_unsupported_spatial_spline_is_named(changes):
    row, ctx = read(spatial([spline(**changes)]))
    assert row["curves"] == []
    assert "SketchFixedSpline" in ctx.warnings[0] and "exactly" in ctx.warnings[0]


def test_flat_is3d_keeps_the_normal_reader_and_dimensions():
    sketch = fakes.box_sketch()
    sketch.is3D = True
    sketch.sketchDimensions = [obj("SketchLinearDimension", parameter=fakes.param(2.0))]
    model = exported(sketch)
    row = model["timeline"][0]
    assert row["kind"] == "sketch" and len(row["lines"]) == 4
    assert row["dimensions"][0]["value"] == 20
    assert not any("3D constraints" in w for w in model["warnings"])


def test_single_tilted_plane_becomes_a_normal_sketch():
    sketch = spatial([line((0, 0, 1), (1, 0, 2), "a"), line((1, 0, 2), (1, 1, 2), "b"),
                      line((1, 1, 2), (0, 1, 1), "c"), line((0, 1, 1), (0, 0, 1), "d")])
    row = exported(sketch)["timeline"][0]
    assert row["kind"] == "sketch"
    assert row["plane"]["origin"] == [0, 0, 10]
    assert len(row["lines"]) == 4


def test_gap_names_both_points_and_their_distances():
    row, ctx = read(spatial(chain()))
    row["curves"][1]["points"][0][2] = 11
    with pytest.raises(Unsupported, match=r"\[0.0, 0.0, 10.0\] mm to .*1 mm"):
        Path([dict(sketch="t1", curve=eid) for eid in ("w1", "w2", "w3")], ctx.sketch_entries)


def test_moved_and_turned_sketch_uses_all_three_transform_axes():
    sketch = spatial(chain())
    sketch.transform = fakes.transform((2, 3, 4), (0, 1, 0), (0, 0, 1), (1, 0, 0))
    row = exported(sketch)["timeline"][0]
    assert row["curves"][0]["points"] == [[20, 30, 40], [30, 30, 40]]
    assert row["curves"][2]["points"][0] == [30, 40, 50]


def test_suppressed_sketch_stays_suppressed():
    row = exported(spatial(chain()), suppressed=True)["timeline"][0]
    assert row["kind"] == "sketch_3d" and row["suppressed"]


def test_mixed_outline_still_extrudes_and_spatial_path_is_resolvable():
    sketch = fakes.box_sketch()
    sketch.is3D = True
    curves = chain()
    sketch.sketchCurves.sketchLines.extend(curves)
    for curve in curves:
        curve.parentSketch = sketch
    feature = obj("ExtrudeFeature", profile=fakes.profile_for(sketch), operation=3, hasTwoExtents=False,
                  extentDefinition=obj("DistanceExtentDefinition", distance=fakes.param(1)), taperAngle=fakes.param(0))
    # The profile contains only the original outline, as a real planar profile would.
    feature.profile.profileLoops[0].profileCurves = feature.profile.profileLoops[0].profileCurves[:4]
    model = exported(sketch, [fakes.timeline_object(feature, "Raise")])
    flat, space, raised = model["timeline"]
    assert flat["kind"] == "sketch" and len(flat["lines"]) == 4
    assert space["kind"] == "sketch_3d" and len(space["curves"]) == 3
    assert raised["kind"] == "extrude" and raised["sketch"] == flat["id"]
    _, ctx = read(sketch)
    assert ctx.path_curve(curves[0])[0] == "t1_3d"
    assert _loft_chain([NS(entity=c) for c in curves], ctx) == dict(sketch="t1_3d", curves=["w1", "w2", "w3"])


@pytest.mark.parametrize("suppressed", [False, True])
def test_sweep_uses_three_spatial_lines(suppressed):
    profile = fakes.box_sketch()
    curves = chain()
    path = spatial(curves)
    sweep = obj("SweepFeature", profile=fakes.profile_for(profile), path=[NS(entity=c) for c in curves],
                orientation=1, operation=3)
    design = fakes.fake_design([fakes.timeline_object(profile, "Outline"), fakes.timeline_object(path, "Way"),
                               fakes.timeline_object(sweep, "Sweep", suppressed)])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assert model["timeline"][-1]["kind"] == "sweep", model["warnings"]
    assert model["timeline"][-1]["path"] == [dict(sketch="t2", curve=f"w{i}") for i in (1, 2, 3)]
    assert model["timeline"][-1]["suppressed"] is suppressed


def test_bad_curve_property_does_not_stop_the_next_step():
    class Broken:
        objectType = "adsk::fusion::SketchFixedSpline"
        entityToken = "broken"
        isConstruction = False

        @property
        def geometry(self):
            raise RuntimeError("unreadable")
    sketch = spatial(chain())
    sketch.sketchCurves.sketchFixedSplines = [Broken()]
    following = fakes.box_sketch("later")
    model = exported(sketch, [fakes.timeline_object(following, "Later")])
    assert model["timeline"][-1]["kind"] == "sketch"
    assert "SketchFixedSpline" in model["warnings"][0]


def test_loft_chain_crossing_mixed_rows_gets_one_exact_spatial_row():
    sketch = fakes.box_sketch()
    up = line((0, 3, 0), (0, 3, 1), "up")
    # Last outline line goes from (0,3,0) back to the origin; the path may reverse it.
    sketch.sketchCurves.sketchLines.append(up)
    for c in sketch.sketchCurves.sketchLines:
        c.parentSketch = sketch
    row, ctx = read(sketch)
    made = []
    ref = _loft_chain([NS(entity=sketch.sketchCurves.sketchLines[3]), NS(entity=up)],
                      ctx, made, "loft", "Loft")
    assert made[0]["kind"] == "sketch_3d"
    assert ref == dict(sketch="loft_rail_1", curves=["w1", "w2"])
    assert made[0]["curves"][0]["points"] == [[0, 0, 0], [0, 30, 0]]
    assert made[0]["curves"][1]["points"] == [[0, 30, 0], [0, 30, 10]]


def test_spatial_rail_is_tried_only_in_a_second_reading():
    from extract.sweep_kinds import _trial_spatial_rail
    curves = chain()
    row, ctx = read(spatial(curves))
    entry = dict(name="Sweep")
    picks = [NS(entity=c) for c in curves]
    assert not _trial_spatial_rail(entry, picks, ctx, "unproven")
    assert "guide_rail" not in entry
    ctx.trying = True
    assert _trial_spatial_rail(entry, picks, ctx, "unproven")
    assert entry["guide_rail"] == dict(sketch="t1", curves=["w1", "w2", "w3"])
    assert entry["rail_fit"] == "scale"


def test_spatial_line_and_arc_can_be_cut_exactly():
    row, ctx = read(spatial([line((0, 0, 0), (0, 0, 1), "rise"), arc(),
                             line((1, 0, 2), (1, 1, 2), "away")]))
    path = Path([dict(sketch="t1", curve=eid) for eid in ("w1", "w3", "w2")], ctx.sketch_entries)
    refs, sketches = path.cut(5, 10 + 2.5 * math.pi, "cut", "Cut", {})
    assert len(sketches) == 2 and all(s["kind"] == "sketch_3d" for s in sketches)
    assert all(ref["curve"] == "w1" for ref in refs)
    assert sketches[0]["curves"][0]["points"] == [[0, 0, 5], [0, 0, 10]]
    assert sketches[1]["curves"][0]["end"] == pytest.approx(row["curves"][-1]["through"])


def test_free_spatial_point_and_unsupported_circle():
    circle = obj("SketchCircle", centerSketchPoint=obj("SketchPoint", geometry=pt(0, 0, 2)),
                 geometry=obj("Circle3D", normal=pt(0, 1, 0)), radius=1, isConstruction=False)
    sketch = spatial([*chain(), circle])
    sketch.sketchPoints.append(obj("SketchPoint", geometry=pt(2, 3, 4)))
    row, ctx = read(sketch)
    assert row["points"] == [dict(id="w4", position=[20, 30, 40])]
    assert "SketchCircle" in ctx.warnings[0]
    assert token(circle) in ctx.curve_refusals


def test_nonuniform_spline_is_refused_instead_of_refitted():
    curve = spline()
    curve.geometry.controlPoints.insert(2, pt(2, 1, 1))
    curve.geometry.knots = [0, 0, 0, 0, .4, 1, 1, 1, 1]
    row, ctx = read(spatial([curve]))
    assert row["curves"] == []
    assert token(curve) in ctx.curve_refusals


def test_unknown_curve_is_refused_by_type_without_losing_readable_curves():
    curves = chain()
    unknown = obj("SketchOtherCurve", isConstruction=False)
    sketch = spatial(curves)

    class Collection:
        def __iter__(self):
            return iter([*curves, unknown])

    collection = Collection()
    collection.__dict__.update(vars(sketch.sketchCurves))
    sketch.sketchCurves = collection
    row, ctx = read(sketch)
    assert len(row["curves"]) == 3
    assert token(unknown) in ctx.curve_refusals
    assert "SketchOtherCurve" in ctx.warnings[0]


def test_both_rows_of_a_hidden_mixed_sketch_are_hidden():
    from extract.sketch import mark_hidden_sketches
    sketch = fakes.box_sketch()
    sketch.name, sketch.isLightBulbOn = "Outline", False
    sketch.sketchCurves.sketchLines.extend(chain())
    row, ctx = read(sketch)
    # Read the name as the timeline would give it.
    row["name"] = "Outline"
    component = NS(sketches=[sketch])
    rows = [row, *row.pop("_more_sketches")]
    mark_hidden_sketches(rows, {r["id"]: component for r in rows}, [component])
    assert all(r["visible"] is False for r in rows)


def test_a_flat_sketch_with_an_unreadable_point_still_goes_to_the_flat_reader():
    class Lost:
        objectType = "adsk::fusion::SketchPoint"
        entityToken = "lost"

        @property
        def geometry(self):
            raise RuntimeError("2 : InternalValidationError : point")

    from extract import sketch_3d
    sketch = fakes.fake_sketch("flat")
    sketch.is3D = False
    sketch.sketchPoints = [Lost()]
    asked = []
    assert sketch_3d.extract(sketch, "t1", "Flat", False, Context(), lambda *a: asked.append(a) or "flat") == "flat"
    assert asked[0][0] is sketch
    sketch.is3D = True
    with pytest.raises(Unsupported, match="3D sketch Flat"):
        sketch_3d.extract(sketch, "t1", "Flat", False, Context(), lambda *a: "flat")
