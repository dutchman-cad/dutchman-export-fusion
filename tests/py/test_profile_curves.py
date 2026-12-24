"""Exact resolved sketch geometry and profile identity."""
import math
import sys

import pytest
from fakes import NS, nurbs, obj, pt
import fakes
from extract import extract_design
from extract.sketch import _resolved_spline


def curve(**changes):
    values = dict(isPeriodic=False, degree=2, knots=[0, 0, 0, 1, 1, 1],
                  controlPoints=[pt(0, 0), pt(1, 1), pt(2, 0)], isRational=False)
    values.update(changes)
    return obj('SketchFittedSpline', isConstruction=False,
               geometry=nurbs(**values))


def test_exact_spline_profile_identity():
    c = curve()
    sketch = fakes.fake_sketch('s')
    sketch.sketchCurves.sketchFittedSplines = [c]
    profile = obj('Profile', parentSketch=sketch, profileLoops=[NS(
        isOuter=True, profileCurves=[NS(sketchEntity=c)])])
    extrude = obj('ExtrudeFeature', profile=profile, operation=3, hasTwoExtents=False,
                  extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)),
                  taperAngle=fakes.param(0))
    result = extract_design(fakes.fake_app(), fakes.fake_design([
        fakes.timeline_object(sketch, 'Sketch'), fakes.timeline_object(extrude, 'Extrude')]))
    assert result['timeline'][0]['splines'][0]['points'] == [[0, 0], [10, 10], [20, 0]]
    assert result['timeline'][1]['profiles'][0]['loops'][0]['curves'] == ['s1']


@pytest.mark.parametrize('changes', [dict(isPeriodic=True), dict(degree=3, isRational=True),
    dict(knots=[0, 0, 1, 1, 1, 1]), dict(controlPoints=[pt(0, 0, 1)] * 3),
    dict(isRational=True, weights=[1, -1, 1])])
def test_inexact_splines_are_not_registered(changes):
    assert _resolved_spline(curve(**changes), 's1') is None


def test_resolved_conic_weights():
    c = curve(isRational=True, weights=[1, .5, 1])
    c.geometry = obj('Ellipse3D', asNurbsCurve=c.geometry)
    assert _resolved_spline(c, 's1')['weights'] == [1, .5, 1]
    c.isConstruction = True
    assert _resolved_spline(c, 's1') is None


def test_a_failed_read_says_where_it_happened():
    class Broken:
        objectType, entityToken = 'adsk::fusion::Sketch', 'broken'
        is3D = False

        @property
        def sketchCurves(self):
            raise RuntimeError('2 : InternalValidationError : res')

    result = extract_design(fakes.fake_app(), fakes.fake_design([
        fakes.timeline_object(Broken(), 'Sketch')]))
    assert any('could not be read: 2 : InternalValidationError : res (sketch.py:' in w
               for w in result['warnings']), result['warnings']


def test_a_piece_names_the_line_it_lies_on():
    # A U shape: its two feet are separate lines along one straight line, and Fusion names the
    # first of them for both pieces.
    corners = [(0, 0), (1, 0), (1, 2), (3, 2), (3, 0), (4, 0), (4, 3), (0, 3)]
    pairs = list(zip(corners, corners[1:] + corners[:1]))
    lines = [obj('SketchLine', isConstruction=False, startSketchPoint=NS(geometry=pt(*a)), endSketchPoint=NS(geometry=pt(*b)),
                 geometry=obj('Line3D', startPoint=pt(*a), endPoint=pt(*b))) for a, b in pairs]
    sketch = fakes.fake_sketch('s', lines)
    pieces = [NS(sketchEntity=line, geometry=line.geometry) for line in lines]
    assert pairs[4] == ((3, 0), (4, 0))
    pieces[4].sketchEntity = lines[0]
    profile = obj('Profile', parentSketch=sketch, profileLoops=[NS(isOuter=True, profileCurves=pieces)])

    def names():
        extrude = obj('ExtrudeFeature', profile=profile, operation=3, hasTwoExtents=False,
                      extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)),
                      taperAngle=fakes.param(0))
        result = extract_design(fakes.fake_app(), fakes.fake_design([
            fakes.timeline_object(sketch, 'Sketch'), fakes.timeline_object(extrude, 'Extrude')]))
        return result['timeline'][1]['profiles'][0]['loops'][0]['curves']

    assert names() == ['l%d' % i for i in range(1, 9)]
    # Two lines over the piece: the first of them is named, not Fusion's, which doesn't reach it.
    sketch.sketchCurves.sketchLines.append(obj('SketchLine', isConstruction=False,
        startSketchPoint=lines[4].startSketchPoint, endSketchPoint=lines[4].endSketchPoint, geometry=lines[4].geometry))
    assert names()[4] == 'l5'


def text_model(sketch, *profiles, **changes):
    from test_extract import validate
    values = dict(profile=list(profiles), operation=3, hasTwoExtents=False,
                  extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(.5)),
                  taperAngle=fakes.param(0))
    values.update(changes)
    model = extract_design(fakes.fake_app(), fakes.fake_design([
        fakes.timeline_object(sketch, 'Sketch1'),
        fakes.timeline_object(obj('ExtrudeFeature', **values), 'Extrude1')]))
    validate(model)
    return model


def refusal(model):
    entry = model['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    return entry['reason']


def loop(*curves, outer=True):
    return {'outer': outer, 'curves': list(curves)}


def test_text_word_becomes_an_outline_sketch_of_its_own():
    sketch = fakes.box_sketch()
    ell = fakes.outline((5, 0), (6, 0), (6, .2), (5.2, .2), (5.2, 1), (5, 1))
    # The curves need not come in order: they are joined by their end points.
    text = fakes.sketch_text(sketch, 'LI', ell[::2] + fakes.rectangle(7, 0, 7.2, 1) + ell[1::2])
    model = text_model(sketch, text)
    source, outlines, extrude = model['timeline']
    assert len(source['lines']) == 4  # the letters stay out of the source sketch
    assert outlines['plane'] == source['plane']
    assert outlines['name'] == 'Extrude1 text outlines "LI"'
    assert [(c['start'], c['end']) for c in outlines['lines'][:2]] == [([50, 0], [60, 0]), ([60, 2], [52, 2])]
    assert extrude['sketch'] == outlines['id']
    assert extrude['profiles'] == [{'loops': [loop('x1', 'x8', 'x2', 'x9', 'x3', 'x10')]},
                                   {'loops': [loop('x4', 'x5', 'x6', 'x7')]}]
    assert model['warnings'] == ['Info: Extrude1: text "LI" is exported as its outline curves; it keeps its '
                                 "shape but can't be edited as text"]


def test_text_letters_keep_their_holes_arcs_and_splines():
    sketch = fakes.fake_sketch('s')
    up, down = pt(0, 0, 1), pt(0, 0, -1)
    circle = lambda y, r: fakes.curve3d('Circle3D', center=pt(1, y), radius=r, normal=up)
    eight = fakes.rectangle(0, 0, 2, 4) + [circle(1, .5), circle(3, .5), circle(3, .2)]
    # A half disk whose arc runs clockwise as drawn, and a cap below a parabola.
    dee = [fakes.curve3d('Arc3D', center=pt(3, 1), radius=1, normal=down, startAngle=0, endAngle=math.pi,
                         startPoint=pt(3, 2), endPoint=pt(3, 0)),
           fakes.curve3d('Line3D', startPoint=pt(3, 0), endPoint=pt(3, 2))]
    cap = [curve(controlPoints=[pt(5, 0), pt(6, 2), pt(7, 0)]).geometry,
           fakes.curve3d('Line3D', startPoint=pt(7, 0), endPoint=pt(5, 0))]
    _source, outlines, extrude = text_model(sketch, fakes.sketch_text(sketch, '8D', eight + dee + cap))['timeline']
    assert extrude['profiles'] == [
        {'loops': [loop('x1', 'x2', 'x3', 'x4'), loop('x5', outer=False), loop('x6', outer=False)]},
        {'loops': [loop('x7')]},  # the island in the upper hole
        {'loops': [loop('x8', 'x9')]}, {'loops': [loop('s1', 'x11')]}]
    assert [(c['center'], c['radius_mm']) for c in outlines['circles']] == [([10, 10], 5), ([10, 30], 5), ([10, 30], 2)]
    [arc] = outlines['arcs']
    assert (arc['center'], arc['start'], arc['end'], arc['sweep_deg']) == ([30, 10], [30, 20], [30, 0], -180)
    [spline] = outlines['splines']
    assert (spline['points'], spline['degree'], spline['knots']) == ([[50, 0], [60, 20], [70, 0]], 2, [0, 0, 0, 1, 1, 1])


def test_two_texts_in_one_extrude():
    sketch = fakes.fake_sketch('s')
    model = text_model(sketch, fakes.sketch_text(sketch, 'I', fakes.rectangle(0, 0, 1, 4)),
                       fakes.sketch_text(sketch, 'l', fakes.rectangle(2, 0, 3, 4)))
    _source, outlines, extrude = model['timeline']
    assert outlines['name'] == 'Extrude1 text outlines "I", "l"'
    assert extrude['profiles'] == [{'loops': [loop('x1', 'x2', 'x3', 'x4')]}, {'loops': [loop('x5', 'x6', 'x7', 'x8')]}]
    assert [note.split(' is ')[0] for note in model['warnings']] == ['Info: Extrude1: text "I"', 'Info: Extrude1: text "l"']


def test_text_and_a_sketch_profile_in_one_extrude():
    sketch = fakes.box_sketch()
    sketch.sketchCurves.sketchLines.append(fakes.sketch_line((0, 1), (4, 1), 'unused'))
    profile = fakes.profile_for(sketch)
    profile.profileLoops[0].profileCurves.pop()
    text = fakes.sketch_text(sketch, 'I', fakes.rectangle(5, 0, 6, 3))
    source, outlines, extrude = text_model(sketch, text, profile)['timeline']
    # Only what the extrude uses is copied; the line across the box would split its region.
    assert [c['id'] for c in source['lines']] == ['l1', 'l2', 'l3', 'l4', 'l5']
    assert [c['id'] for c in outlines['lines']] == ['x1', 'x2', 'x3', 'x4', 'l1', 'l2', 'l3', 'l4']
    assert extrude['profiles'] == [{'loops': [loop('x1', 'x2', 'x3', 'x4')]}, {'loops': [loop('l1', 'l2', 'l3', 'l4')]}]


def test_text_and_profile_splines_are_numbered_as_drawn():
    # SolidCraft names splines s1, s2, ... in drawing order, whatever id they are given.
    def dome(x):
        return curve(controlPoints=[pt(x, 0), pt(x + 1, 2), pt(x + 2, 0)])
    sketch = fakes.fake_sketch('s', lines=[fakes.sketch_line((12, 0), (10, 0), 'base')])
    unused, top = dome(20), dome(10)
    sketch.sketchCurves.sketchFittedSplines = [unused, top]
    profile = obj('Profile', parentSketch=sketch, profileLoops=[NS(isOuter=True, profileCurves=[
        NS(sketchEntity=top), NS(sketchEntity=sketch.sketchCurves.sketchLines[0])])])
    letter = [dome(0).geometry, fakes.curve3d('Line3D', startPoint=pt(2, 0), endPoint=pt(0, 0))]
    _source, outlines, extrude = text_model(sketch, profile, fakes.sketch_text(sketch, 'D', letter))['timeline']
    assert [(c['id'], c['points'][0]) for c in outlines['splines']] == [('s1', [100, 0]), ('s2', [0, 0])]
    assert extrude['profiles'] == [{'loops': [loop('s1', 'l1')]}, {'loops': [loop('s2', 'x2')]}]


@pytest.mark.parametrize('curves,reason', [
    ([], 'Fusion gives no outline curves'),
    (fakes.rectangle(5, 0, 6, 1)[:3], "its outline isn't made of closed loops"),
    (fakes.rectangle(5, 0, 6, 1) + fakes.rectangle(6, 1, 7, 2), 'more than two outline curves meet at a point'),
    (fakes.rectangle(5, 0, 6, 1) + fakes.rectangle(5.5, .5, 7, .7), 'touch or cross'),
    (fakes.rectangle(1, 1, 2, 2), 'lies on the material of the sketch profile'),
    (fakes.rectangle(3, 1, 5, 2), 'the outlines of the sketch profile and '),
    (fakes.outline((5, 0, 0), (6, 0, 0), (6, 1, 1)), 'its outline leaves the sketch plane'),
    ([curve(isPeriodic=True).geometry], 'an outline spline has no exact SolidCraft form'),
    ([fakes.curve3d('InfiniteLine3D')], 'outline curve InfiniteLine3D has no exact translation'),
])
def test_text_outlines_that_are_refused_by_name(curves, reason):
    sketch = fakes.box_sketch()
    model = text_model(sketch, fakes.sketch_text(sketch, 'AB', curves), fakes.profile_for(sketch))
    assert 'sketch text "AB"' in refusal(model) and reason in refusal(model)
    assert not any('is exported as its outline' in note for note in model['warnings'])


def test_text_without_outlines_or_with_a_thin_wall_is_refused(monkeypatch):
    sketch = fakes.fake_sketch('s')
    text = fakes.sketch_text(sketch, 'I', fakes.rectangle(0, 0, 1, 4))
    fusion = NS(ThinExtrudeWallLocation=NS(Center=0))
    monkeypatch.setitem(sys.modules, 'adsk', NS(fusion=fusion))
    monkeypatch.setitem(sys.modules, 'adsk.fusion', fusion)
    assert 'thin extrude of a sketch text' in refusal(text_model(
        sketch, text, isThinExtrude=True, thinExtrudeWallThicknessOne=fakes.param(.1), thinExtrudeWallLocationOne=0))
    del text.asCurves
    assert "couldn't give its outline curves" in refusal(text_model(sketch, text))


def test_text_outlines_in_component_space_are_put_in_the_sketch():
    # The sketch plane is y = 2 cm; its y axis is the component's -z.
    sketch = fakes.fake_sketch('s')
    sketch.transform = fakes.transform((1, 2, 0), (1, 0, 0), (0, 0, -1), (0, 1, 0))
    corners = fakes.outline((1, 2, 0), (2, 2, 0), (2, 2, -3), (1, 2, -3))
    outlines = text_model(sketch, fakes.sketch_text(sketch, 'I', corners))['timeline'][1]
    assert [c['start'] for c in outlines['lines']] == [[0, 0], [10, 0], [10, 30], [0, 30]]


@pytest.mark.parametrize('box,start', [((5, 0, 6, 3), [50, 0]), ((4, 0, 5, 3), [40, 0]), ((20, 0, 21, 3), None), (None, None)])
def test_text_bounds_settle_which_space_its_outlines_are_in(box, start):
    # Both spaces are flat here, and they are 1 cm apart.
    sketch = fakes.fake_sketch('s')
    sketch.transform = fakes.transform((1, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1))
    bounds = NS(minPoint=pt(*box[:2]), maxPoint=pt(*box[2:])) if box else None
    model = text_model(sketch, fakes.sketch_text(sketch, 'I', fakes.rectangle(5, 0, 6, 3), boundingBox=bounds))
    if start:
        assert model['timeline'][1]['lines'][0]['start'] == start
    else:
        assert "doesn't show where its outline lies" in refusal(model)


def test_text_target_picks_lie_in_the_letter_not_in_its_hole():
    from extract.features import _profile_samples
    # An 8 x 4 frame with a hole from x = 1 to 5: the widest material at each height is x = 5 to 8.
    text = fakes.sketch_text(fakes.fake_sketch('s'), 'O', fakes.rectangle(0, 0, 8, 4) + fakes.rectangle(1, .5, 5, 3.5))
    assert [p.x for p in _profile_samples(text)] == [6.5] * 3
    assert next(_profile_samples(text)).y == 2


@pytest.mark.parametrize('weights,exported', [([1, .5, 1], True), ([1, 0, 1], False)])
def test_text_splines_take_their_weights_the_way_fusion_gives_them(weights, exported):
    # The curve has no `weights` property: they come from getData.
    cap = [curve(isRational=True, weights=weights).geometry,
           fakes.curve3d('Line3D', startPoint=pt(2, 0), endPoint=pt(0, 0))]
    sketch = fakes.fake_sketch('s')
    model = text_model(sketch, fakes.sketch_text(sketch, 'D', cap))
    if exported:
        assert model['timeline'][1]['splines'][0]['weights'] == weights
    else:
        assert 'an outline spline has no exact SolidCraft form' in refusal(model)


def test_a_projected_curve_in_a_profile_is_kept_as_its_spline():
    fixed = obj("SketchFixedSpline", isConstruction=False, geometry=nurbs(
        isPeriodic=False, degree=2, knots=[0, 0, 0, 1, 1, 1], isRational=False,
        controlPoints=[pt(0, 0), pt(1, 1), pt(2, 0)]))
    sketch = fakes.fake_sketch("s", lines=[fakes.sketch_line((0, 0), (2, 0), "l")])
    sketch.sketchCurves.sketchFixedSplines = [fixed]
    profile = obj("Profile", parentSketch=sketch, profileLoops=[NS(isOuter=True, profileCurves=[
        NS(sketchEntity=sketch.sketchCurves.sketchLines[0]), NS(sketchEntity=fixed)])])
    extrude = obj("ExtrudeFeature", profile=profile, operation=3, hasTwoExtents=False, taperAngle=fakes.param(0),
                  extentDefinition=obj("DistanceExtentDefinition", distance=fakes.param(1)))
    model = extract_design(fakes.fake_app(), fakes.fake_design([
        fakes.timeline_object(sketch, "Sketch1"), fakes.timeline_object(extrude, "Extrude1")]))
    assert model["timeline"][0]["splines"][0]["points"] == [[0, 0], [10, 10], [20, 0]]
    assert model["timeline"][1]["profiles"][0]["loops"][0]["curves"] == ["l1", "s1"]


def fixed_curve(start=(0, 0), end=(2, 0), **changes):
    values = dict(isPeriodic=False, degree=3, knots=[0, 0, 0, 0, 1, 1, 1, 1],
                  controlPoints=[pt(0, 0), pt(0, 1), pt(2, 1), pt(2, 0)], isRational=False)
    values.update(changes)
    return obj('SketchFixedSpline', name='Projected', isConstruction=False, geometry=nurbs(**values),
               startSketchPoint=NS(geometry=pt(*start)), endSketchPoint=NS(geometry=pt(*end)))


def fixed_model(c):
    sketch = fakes.fake_sketch('s', lines=[fakes.sketch_line((2, 0), (0, 0), 'base')])
    sketch.sketchCurves.sketchFixedSplines = [c]
    profile = obj('Profile', parentSketch=sketch, profileLoops=[NS(isOuter=True, profileCurves=[
        NS(sketchEntity=c), NS(sketchEntity=sketch.sketchCurves.sketchLines[0])])])
    extrude = obj('ExtrudeFeature', profile=profile, operation=3, hasTwoExtents=False,
                  extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)),
                  taperAngle=fakes.param(0))
    return extract_design(fakes.fake_app(), fakes.fake_design([
        fakes.timeline_object(sketch, 'Sketch'), fakes.timeline_object(extrude, 'Extrude')]))


@pytest.mark.parametrize('ends', [dict(), dict(start=(2, 0), end=(0, 0))])
def test_a_fixed_spline_is_exported_as_fusion_states_it(ends):
    sketch, extrude = fixed_model(fixed_curve(**ends))['timeline']
    assert sketch['splines'] == [dict(id='s1', degree=3, knots=[0, 0, 0, 0, 1, 1, 1, 1],
                                      points=[[0, 0], [0, 10], [20, 10], [20, 0]])]
    assert extrude['profiles'][0]['loops'][0]['curves'] == ['s1', 'l1']


def test_equal_weights_above_degree_two_are_the_same_curve_without_them():
    sketch, extrude = fixed_model(fixed_curve(isRational=True, weights=[2, 2, 2, 2]))['timeline']
    assert extrude['kind'] == 'extrude'
    assert 'weights' not in sketch['splines'][0]


@pytest.mark.parametrize('changes,missing', [
    (dict(isPeriodic=True), 'it is periodic'),
    (dict(knots=[0, 1, 2, 3, 4, 5, 6, 7]), 'its knot vector is not clamped'),
    (dict(degree=10), 'its degree is 10'),
    (dict(isRational=True, weights=[1, 2, 2, 1]), 'its weights differ at degree 3'),
    (dict(isRational=True, weights=[]), "doesn't give one positive weight"),
    (dict(controlPoints=[pt(0, 0), pt(0, 1, 1), pt(2, 1), pt(2, 0)]), 'off the sketch plane'),
    (dict(end=(1, .75)), 'it is a part of that curve'),
])
def test_a_refused_fixed_spline_says_what_is_missing(changes, missing):
    sketch, extrude = fixed_model(fixed_curve(**changes))['timeline']
    assert 'splines' not in sketch
    assert extrude['kind'] == 'unsupported'
    assert 'Projected (SketchFixedSpline): no exact SolidCraft' in extrude['reason']
    assert missing in extrude['reason']
