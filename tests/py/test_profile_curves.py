"""Exact resolved sketch geometry and profile identity."""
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
    # Two lines over the piece don't say which one it is: Fusion's name stays.
    sketch.sketchCurves.sketchLines.append(obj('SketchLine', isConstruction=False,
        startSketchPoint=lines[4].startSketchPoint, endSketchPoint=lines[4].endSketchPoint, geometry=lines[4].geometry))
    assert names()[4] == 'l1'
