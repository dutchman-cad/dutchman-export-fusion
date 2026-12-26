"""The curve list of a region is complete, or the step says why it isn't written."""
import math

import pytest
from fakes import NS, obj, pt
import fakes
from extract import extract_design, region as checks
from extract.common import Context


def seg(a, b):
    middle = [(u + v) / 2 for u, v in zip(a, b)]
    points = [pt(*a), pt(*middle), pt(*b)]
    return fakes.curve3d('Line3D', startPoint=pt(*a), endPoint=pt(*b), evaluator=NS(
        getParameterExtents=lambda: (True, 0.0, 1.0),
        getStrokes=lambda low, high, tolerance: (True, points),
        getPointAtParameter=lambda t: (True, points[round(t * 2)])))


def line(a, b, token, **changes):
    made = fakes.sketch_line(a, b, token)
    made.geometry = seg(a, b)
    for key, value in changes.items():
        setattr(made, key, value)
    return made


def square(extra=()):
    corners = [(0, 0), (4, 0), (4, 3), (0, 3)]
    lines = [line(a, b, f'q{n}') for n, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1]))]
    sketch = fakes.fake_sketch('s', lines + list(extra))
    sketch.name = 'Outline'
    sketch.profiles = []
    return sketch


def piece(curve, a=None, b=None):
    """The part of a line that a region uses."""
    geometry = curve.geometry if a is None else seg(a, b)
    return NS(sketchEntity=curve, geometry=geometry)


def region(sketch, pieces, area=None, holes=()):
    loops = [NS(isOuter=True, profileCurves=list(pieces))]
    loops += [NS(isOuter=False, profileCurves=list(hole)) for hole in holes]
    made = obj('Profile', parentSketch=sketch, profileLoops=loops)
    if area is not None:
        made.areaProperties = lambda: NS(area=area, centroid=pt(2, 1.5))
    sketch.profiles = [made]
    return made


def model(sketch, profile, **changes):
    values = dict(profile=profile, operation=3, hasTwoExtents=False, taperAngle=fakes.param(0),
                  extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)))
    values.update(changes)
    return extract_design(fakes.fake_app(), fakes.fake_design([
        fakes.timeline_object(sketch, 'Outline'),
        fakes.timeline_object(obj('ExtrudeFeature', **values), 'Extrude1')]))


def outline(result):
    return result['timeline'][1]['profiles'][0]['loops'][0]['curves']


def refused(result):
    entry = result['timeline'][1]
    assert entry['kind'] == 'unsupported'
    assert any(w.startswith('Extrude1: ExtrudeFeature skipped') for w in result['warnings'])
    return entry['reason']


def test_a_closed_region_with_its_area_is_written():
    sketch = square()
    lines = sketch.sketchCurves.sketchLines
    result = model(sketch, region(sketch, [piece(c) for c in lines], area=12))
    assert outline(result) == ['l1', 'l2', 'l3', 'l4']
    assert result['warnings'] == []


def test_a_region_that_misses_a_curve_is_refused_with_the_gap():
    sketch = square()
    lines = sketch.sketchCurves.sketchLines
    reason = refused(model(sketch, region(sketch, [piece(c) for c in lines[:3]], area=12)))
    assert "sketch Outline: the curves that Fusion lists for a region don't close" in reason
    assert 'a gap of 30 mm' in reason


@pytest.mark.parametrize('short,closes', [(5e-6, True), (5e-4, False)])
def test_a_gap_is_measured_against_the_corner_tolerance(short, closes):
    sketch = square()
    lines = sketch.sketchCurves.sketchLines
    pieces = [piece(c) for c in lines[:3]] + [piece(lines[3], (0, 3), (0, short / 10))]
    result = model(sketch, region(sketch, pieces))
    assert (result['timeline'][1]['kind'] == 'extrude') is closes


def test_pieces_in_any_order_and_direction_close():
    sketch = square()
    a, b, c, d = sketch.sketchCurves.sketchLines
    pieces = [piece(c), piece(a, (4, 0), (0, 0)), piece(d), piece(b)]
    assert outline(model(sketch, region(sketch, pieces, area=12))) == ['l3', 'l1', 'l4', 'l2']


def test_a_region_with_another_area_is_refused():
    sketch = square()
    lines = sketch.sketchCurves.sketchLines
    reason = refused(model(sketch, region(sketch, [piece(c) for c in lines], area=10)))
    assert 'enclose 1200 mm2, and Fusion states 1000 mm2' in reason


def test_a_hole_that_is_missing_from_the_loops_shows_in_the_area():
    sketch = square()
    lines = sketch.sketchCurves.sketchLines
    reason = refused(model(sketch, region(sketch, [piece(c) for c in lines], area=12 - math.pi)))
    assert 'incomplete or wrong' in reason


def test_a_curve_used_in_part_is_listed_whole():
    across = line((2, -1), (2, 4), 'across')
    sketch = square([across])
    a, b, c, d = sketch.sketchCurves.sketchLines[:4]
    pieces = [piece(a, (0, 0), (2, 0)), piece(across, (2, 0), (2, 3)), piece(c, (2, 3), (0, 3)), piece(d)]
    assert outline(model(sketch, region(sketch, pieces, area=6))) == ['l1', 'l5', 'l3', 'l4']


def test_an_arc_named_for_a_piece_of_another_arc_is_replaced():
    # Two arcs of one circle; Fusion names the first for the piece of the second.
    def arc(start, end, token):
        return obj('SketchArc', token=token, centerSketchPoint=NS(geometry=pt(0, 0)),
                   startSketchPoint=NS(geometry=pt(*start)), endSketchPoint=NS(geometry=pt(*end)),
                   radius=1, isConstruction=False, geometry=NS(normal=pt(0, 0, 1)))
    upper, lower = arc((1, 0), (-1, 0), 'up'), arc((-1, 0), (1, 0), 'down')
    across = line((-1, 0), (1, 0), 'across')
    sketch = fakes.fake_sketch('s', [across], arcs=[upper, lower])
    sketch.name = 'Outline'
    # Both halves have the same ends: only the middle of the piece tells them apart.
    lower_half = NS(getParameterExtents=lambda: (True, 0.0, 2.0), getPointAtParameter=lambda t: (True, pt(0, -1)),
                    getStrokes=lambda low, high, tolerance: (True, [pt(math.cos(math.pi * (1 + n / 90)),
                                                                       math.sin(math.pi * (1 + n / 90)))
                                                                    for n in range(91)]))
    half = fakes.curve3d('Arc3D', startPoint=pt(-1, 0), endPoint=pt(1, 0), evaluator=lower_half)
    pieces = [NS(sketchEntity=upper, geometry=half), piece(across)]
    assert outline(model(sketch, region(sketch, pieces))) == ['a2', 'l1']


@pytest.mark.parametrize('off', [0, 5e-6])  # cm that Fusion's piece lies beside the line
def test_a_side_of_two_lines_that_fusion_names_as_one_lists_both(off):
    # A bottom of two lines in one row, the first of them drawn twice. Fusion gave one name for both pieces.
    right, again, left = (line(a, b, t) for a, b, t in (
        ((4, 0), (2.5, 0), 'right'), ((4, 0), (2.5, 0), 'again'), ((2.5, 0), (0, 0), 'left')))
    rest = [line(a, b, t) for a, b, t in (((0, 0), (0, 3), 'west'), ((0, 3), (4, 3), 'north'),
                                          ((4, 3), (4, 0), 'east'))]
    sketch = fakes.fake_sketch('s', [left, right, again, *rest])
    sketch.name = 'Outline'
    pieces = [piece(right), NS(sketchEntity=right, geometry=seg((2.5, off), (0, off))), *map(piece, rest)]
    result = model(sketch, region(sketch, pieces, area=12))
    assert sorted(outline(result)) == ['l1', 'l2', 'l4', 'l5', 'l6']


def test_the_corner_beside_a_disc_lists_the_circle_that_fusion_names_as_the_side_it_touches():
    # A disc of radius 0.3 touches the top side and reaches over the right one; the corner between
    # them is a region. Fusion named the top side for its round piece.
    top, again, side = (line(a, b, t) for a, b, t in (
        ((-1, .3), (.2, .3), 'top'), ((-.4, .3), (.2, .3), 'again'), ((.2, .3), (.2, -1), 'side')))
    disc = obj('SketchCircle', token='disc', centerSketchPoint=fakes.sketch_point(0, 0, 'middle'), radius=.3,
               isConstruction=False)
    sketch = fakes.fake_sketch('s', [top, again, side], circles=[disc])
    sketch.name = 'Outline'
    turn = math.acos(.2 / .3)
    arc = [(.3 * math.cos(a), .3 * math.sin(a)) for a in (turn + (math.pi / 2 - turn) * n / 90 for n in range(91))]
    low = arc[0]
    round_piece = NS(sketchEntity=again, geometry=evaluated(arc, 'Arc3D', startPoint=pt(*low), endPoint=pt(*arc[-1])))
    pieces = [piece(top, (0, .3), (.2, .3)), round_piece, piece(side, (.2, .3), low)]
    result = model(sketch, region(sketch, pieces))
    assert sorted(outline(result)) == ['c1', 'l1', 'l3']


def test_a_piece_that_no_exported_curve_holds_is_refused():
    sketch = square()
    a, b, c, d = sketch.sketchCurves.sketchLines
    pieces = [piece(a), piece(b), piece(c), piece(d, (0, 3), (-1, 1)), piece(d, (-1, 1), (0, 0))]
    reason = refused(model(sketch, region(sketch, pieces)))
    assert 'lies on none of the curves' in reason


def split_side(*parts):
    """The square with its lower side made of several lines, and Fusion's outline with one piece there."""
    extra = [line(a, b, f'part{n}') for n, (a, b) in enumerate(parts)]
    sketch = square(extra)
    whole, b, c, d, *extra = sketch.sketchCurves.sketchLines
    del sketch.sketchCurves.sketchLines[0]
    return sketch, [NS(sketchEntity=extra[0], geometry=whole.geometry), piece(b), piece(c), piece(d)]


def test_a_piece_along_two_lines_that_continue_each_other_lists_both():
    sketch, pieces = split_side(((3, 0), (0, 0)), ((3, 0), (4, 0)))
    assert outline(model(sketch, region(sketch, pieces, area=12))) == ['l4', 'l5', 'l1', 'l2', 'l3']


@pytest.mark.parametrize('parts', [(((0, 0), (2, 0)), ((3, 0), (4, 0))), (((0, 0), (3, 0)), ((2, 0), (4, 0))),
                                   (((0, 0), (2, 0)), ((2, 0), (3, 0)))])
def test_a_piece_along_lines_with_a_gap_or_an_overlap_is_refused(parts):
    sketch, pieces = split_side(*parts)
    assert 'lies on none of the curves' in refused(model(sketch, region(sketch, pieces)))


def test_a_construction_line_named_for_a_piece_is_replaced_by_the_line_that_bounds():
    guide = line((-1, 0), (5, 0), 'guide', isConstruction=True)
    sketch = square([guide])
    a, b, c, d = sketch.sketchCurves.sketchLines[:4]
    pieces = [NS(sketchEntity=guide, geometry=a.geometry), piece(b), piece(c), piece(d)]
    assert outline(model(sketch, region(sketch, pieces, area=12))) == ['l1', 'l2', 'l3', 'l4']


def test_a_piece_on_construction_geometry_alone_is_refused():
    guide = line((0, 0), (4, 0), 'guide', isConstruction=True)
    sketch = square()
    lines = sketch.sketchCurves.sketchLines
    lines[0] = guide
    reason = refused(model(sketch, region(sketch, [piece(c) for c in lines])))
    assert 'lies on none of the curves' in reason


def test_a_region_without_curves_is_refused():
    sketch = square()
    assert 'Fusion lists no curves' in refused(model(sketch, region(sketch, [])))
    empty = obj('Profile', parentSketch=sketch, profileLoops=[])
    assert 'Fusion lists no outline' in refused(model(sketch, empty))


def test_a_piece_without_a_sketch_curve_is_refused():
    class Lost:
        geometry = seg((0, 0), (1, 0))

        @property
        def sketchEntity(self):
            raise RuntimeError('3 : object is invalid')

    sketch = square()
    assert "doesn't say which curve" in refused(model(sketch, region(sketch, [Lost()])))


def ring(center, radius, token):
    points = [pt(center[0] + radius * math.cos(a), center[1] + radius * math.sin(a))
              for a in (math.tau * n / 720 for n in range(721))]
    made = fakes.sketch_line((0, 0), (1, 0), token)
    made.geometry = fakes.curve3d('Circle3D', center=pt(*center), radius=radius, evaluator=NS(
        getParameterExtents=lambda: (True, 0.0, math.tau),
        getStrokes=lambda low, high, tolerance: (True, points),
        getPointAtParameter=lambda t: (True, points[round(t / math.tau * 720)])))
    return made


@pytest.mark.parametrize("reached", [True, False])
def test_a_line_that_ends_inside_a_region_is_no_part_of_its_outline(reached):
    # Fusion lists the outline, the line from its corner, and the hole the line leads to in one loop.
    spur = line((0, 0), (1, 1), 'spur')
    sketch = square([spur])
    profile = region(sketch, [piece(c) for c in sketch.sketchCurves.sketchLines], area=12 if reached else 9)
    result = model(sketch, profile)
    if not reached:
        assert "a curve is missing" in refused(result)
        return
    ref, = result["timeline"][-1]["profiles"]
    assert [len(loop["curves"]) for loop in ref["loops"]] == [4]
    x, y = ref["pick_point"]
    assert 0 < x < 40 and 0 < y < 30


def test_a_hole_that_such_a_line_leads_to_is_a_loop_of_its_own():
    hole = NS(geometry=ring((2, 1.5), .5, 'ring').geometry)
    sides = [NS(geometry=seg(a, b)) for a, b in (((0, 0), (4, 0)), ((4, 0), (4, 3)), ((4, 3), (0, 3)), ((0, 3), (0, 0)))]
    spur = NS(geometry=seg((0, 0), (1.6, 1.2)))
    area = 12 - math.pi / 4
    found = checks.untangle(NS(areaProperties=lambda: NS(area=area)), [(True, [spur, hole, *sides])])
    assert [(outer, len(pieces)) for outer, pieces in found] == [(True, 4), (False, 1)]
    assert checks.untangle(NS(areaProperties=lambda: NS(area=12)), [(True, [spur, hole, *sides])]) is None


def test_a_curve_that_cant_be_read_is_said():
    class Dim:
        def __init__(self, curve):
            self.sketchEntity = curve

        @property
        def geometry(self):
            raise RuntimeError('2 : InternalValidationError')

    sketch = square()
    result = model(sketch, region(sketch, [Dim(c) for c in sketch.sketchCurves.sketchLines]))
    assert outline(result) == ['l1', 'l2', 'l3', 'l4']
    assert any("isn't checked that its curves close" in w for w in result['warnings'])


def test_a_refused_curve_is_named_with_its_sketch():
    ring = fakes.nurbs(isPeriodic=True, degree=2, knots=[0, 1, 2], controlPoints=[], isRational=False)
    sketch = square()
    sketch.sketchCurves.sketchFittedSplines = [
        obj('SketchFittedSpline', name='Loose', isConstruction=False, geometry=ring),
        obj('SketchFittedSpline', name='Guide', isConstruction=True, geometry=ring)]
    result = model(sketch, region(sketch, [piece(c) for c in sketch.sketchCurves.sketchLines]))
    assert "sketch Outline: the curve Loose isn't written: it is construction geometry" not in result['warnings']
    assert any(w.startswith("sketch Outline: the curve Loose isn't written: it is periodic")
               for w in result['warnings'])
    assert any(w.startswith("Info: sketch Outline: the construction curve Guide isn't written")
               for w in result['warnings'])


def test_a_curve_of_an_unknown_kind_is_named():
    class Curves(list):
        pass

    sketch = square()
    every = Curves(sketch.sketchCurves.sketchLines)
    every.sketchLines = list(every)
    every.sketchArcs, every.sketchCircles = [], []
    every.append(obj('SketchNewCurve', name='Helix', isConstruction=False))
    sketch.sketchCurves = every
    result = model(sketch, region(sketch, [piece(c) for c in every.sketchLines]))
    assert any("the curve Helix isn't written: the exporter doesn't know this kind" in w
               for w in result['warnings'])


def evaluated(points, kind, **ends):
    """A piece's geometry that Fusion can evaluate: `points` run from one end to the other."""
    points = [pt(*p) for p in points]
    last = len(points) - 1
    return fakes.curve3d(kind, evaluator=NS(
        getParameterExtents=lambda: (True, 0.0, 1.0),
        getStrokes=lambda low, high, tolerance: (True, points),
        getPointAtParameter=lambda t: (True, points[round(t * last)])), **ends)


def half_disc(extra_line):
    """A half disc of 10 mm radius, with a line beside it."""
    base = line((-1, 0), (1, 0), 'base')
    dome = obj('SketchArc', token='dome', centerSketchPoint=NS(geometry=pt(0, 0)),
               startSketchPoint=NS(geometry=pt(1, 0)), endSketchPoint=NS(geometry=pt(-1, 0)),
               radius=1, isConstruction=False, geometry=NS(normal=pt(0, 0, 1)))
    sketch = fakes.fake_sketch('s', [base, extra_line], arcs=[dome])
    sketch.name = 'Outline'
    over = [(math.cos(math.pi * n / 90), math.sin(math.pi * n / 90)) for n in range(91)]
    pieces = [NS(sketchEntity=dome, geometry=evaluated(over, 'Arc3D', startPoint=pt(1, 0), endPoint=pt(-1, 0))),
              NS(sketchEntity=base, geometry=evaluated([(-1, 0), (0, 0), (1, 0)], 'Line3D',
                                                       startPoint=pt(-1, 0), endPoint=pt(1, 0)))]
    return sketch, pieces


def chord(half_angle, token='chord'):
    """A line with both ends on the half disc's arc, at its top."""
    x, y = math.sin(half_angle), math.cos(half_angle)
    return line((x, y), (-x, y), token)


@pytest.mark.parametrize('half_angle', [0.005, 2e-6])  # 0.1 mm and 4e-5 mm long
def test_a_leftover_line_on_an_arc_picks_the_region_by_a_point(half_angle):
    sketch, pieces = half_disc(chord(half_angle))
    result = model(sketch, region(sketch, pieces))
    assert outline(result) == ['a1', 'l1']
    assert ids(result) == ['l1', 'l2']  # the line stays
    x, y = result['timeline'][1]['profiles'][0]['pick_point']
    assert math.hypot(x, y) < 9 and y > 1
    assert result['warnings'] == []


def test_a_line_across_the_region_away_from_its_sides_keeps_the_curve_pick():
    sketch, pieces = half_disc(chord(0.6))
    result = model(sketch, region(sketch, pieces))
    assert 'pick_point' not in result['timeline'][1]['profiles'][0]


def test_an_arc_that_fusion_names_as_the_leftover_line_is_listed_as_the_arc():
    bit = chord(0.005)
    sketch, pieces = half_disc(bit)
    pieces[0].sketchEntity = bit
    result = model(sketch, region(sketch, pieces))
    assert outline(result) == ['a1', 'l1']
    assert 'pick_point' in result['timeline'][1]['profiles'][0]


@pytest.mark.parametrize('half_angle,listed', [(0.005, ['a1', 'l2', 'a1', 'l1']),  # 0.1 mm
                                                (2e-6, ['a1', 'a1', 'a1', 'l1'])])  # 4e-5 mm
def test_a_straight_piece_that_fusion_names_as_the_arc_is_listed_as_its_line(half_angle, listed):
    # The outline runs along the leftover line, and Fusion names the arc for that piece too.
    bit = chord(half_angle)
    sketch, (dome, base) = half_disc(bit)
    x, y = math.sin(half_angle), math.cos(half_angle)

    def part(start, end):
        turn = [math.atan2(p[1], p[0]) for p in (start, end)]
        along = [(math.cos(a), math.sin(a)) for a in (turn[0] + (turn[1] - turn[0]) * n / 90 for n in range(91))]
        along[0], along[-1] = start, end
        return NS(sketchEntity=dome.sketchEntity,
                  geometry=evaluated(along, 'Arc3D', startPoint=pt(*start), endPoint=pt(*end)))

    straight = NS(sketchEntity=dome.sketchEntity,
                  geometry=evaluated([(x, y), (0, y), (-x, y)], 'Line3D', startPoint=pt(x, y), endPoint=pt(-x, y)))
    result = model(sketch, region(sketch, [part((1, 0), (x, y)), straight, part((-x, y), (-1, 0)), base]))
    assert outline(result) == listed
    assert 'pick_point' in result['timeline'][1]['profiles'][0]


def speck(length_mm, at=(4, 0), token='speck'):
    x, y = at
    return line((x, y), (x + length_mm / 10, y), token)


def ids(result):
    return [row['id'] for row in result['timeline'][0]['lines']]


def rectangle_region(sketch):
    return region(sketch, [piece(c) for c in sketch.sketchCurves.sketchLines[:4]], area=12)


def test_a_speck_on_a_corner_that_nothing_uses_is_left_out():
    sketch = square([speck(5e-5)])
    result = model(sketch, rectangle_region(sketch))
    assert ids(result) == ['l1', 'l2', 'l3', 'l4']
    assert outline(result) == ['l1', 'l2', 'l3', 'l4']
    [note] = result['warnings']
    assert note.startswith('Info: sketch Outline: the line of 5e-05 mm at (40, 0) mm is left out')
    assert len(sketch.sketchCurves.sketchLines) == 5  # the design is as it was


@pytest.mark.parametrize('extra', [
    speck(5e-4),            # longer than the tolerance
    speck(5e-5, (6, 1)),    # on no other point
])
def test_a_line_that_may_mean_something_is_kept(extra):
    sketch = square([extra])
    result = model(sketch, rectangle_region(sketch))
    assert ids(result) == ['l1', 'l2', 'l3', 'l4', 'l5']
    assert result['warnings'] == []


def test_a_speck_on_a_corner_in_a_region_still_closes():
    # The region goes round by the speck, which is part of the corner.
    bit = speck(5e-5)
    sketch = square([bit])
    pieces = [piece(c) for c in sketch.sketchCurves.sketchLines]
    result = model(sketch, region(sketch, pieces, area=12))
    assert outline(result) == ['l1', 'l2', 'l3', 'l4', 'l5']
    assert ids(result) == ['l1', 'l2', 'l3', 'l4', 'l5']


def test_a_speck_that_a_region_uses_is_kept():
    bit = speck(5e-5)
    sketch = square([bit])
    profile = rectangle_region(sketch)
    other = obj('Profile', parentSketch=sketch, profileLoops=[NS(isOuter=True, profileCurves=[piece(bit)])])
    sketch.profiles = [profile, other]
    assert ids(model(sketch, profile)) == ['l1', 'l2', 'l3', 'l4', 'l5']


def test_a_line_too_short_to_draw_is_left_out_wherever_it_is():
    sketch = square([speck(5e-7, (6, 1))])
    result = model(sketch, rectangle_region(sketch))
    assert ids(result) == ['l1', 'l2', 'l3', 'l4']
    assert 'shorter than SolidCraft can draw' in result['warnings'][0]


def test_a_step_that_lists_a_line_too_short_to_draw_is_written_without_it():
    bit = speck(5e-7)
    sketch = square([bit])
    pieces = [piece(c) for c in sketch.sketchCurves.sketchLines]
    result = model(sketch, region(sketch, pieces, area=12))
    assert ids(result) == ['l1', 'l2', 'l3', 'l4']
    assert outline(result) == ['l1', 'l2', 'l3', 'l4']
    [warning] = result['warnings']
    assert warning.startswith('sketch Outline:') and 'a step listed it' in warning


# The checks on their own.

def loop(*pairs):
    return [NS(geometry=seg(a, b)) for a, b in pairs]


TRIANGLE = (((0, 0), (4, 0)), ((4, 0), (0, 3)), ((0, 3), (0, 0)))
NO_ENDS = fakes.curve3d('NurbsCurve3D', evaluator=NS(getEndPoints=lambda: (False, None, None)))


def test_a_closed_loop_gives_its_corners_in_order():
    wrong, points, note = checks.check_loop(loop(*TRIANGLE), 'Outline')
    assert wrong is None and note is None
    assert points == [(0, 0), (40, 0), (40, 0), (0, 30), (0, 30), (0, 0)]
    turned = [TRIANGLE[2], TRIANGLE[0][::-1], TRIANGLE[1]]
    assert checks.check_loop(loop(*turned), 'Outline')[0] is None


def test_the_widest_gap_is_the_one_that_is_named():
    open_loop = [((0, 0), (4, 0)), ((4.001, 0), (0, 3)), ((0, 2.9), (0, 0))]
    wrong, points, note = checks.check_loop(loop(*open_loop), 'Outline')
    assert (points, note) == (None, None)
    assert "sketch Outline: the curves that Fusion lists for a region don't close: there is a gap of 1 mm" in wrong
    assert '(0, 29)' in wrong and '(0, 30)' in wrong and wrong.endswith('so a curve is missing')


def test_an_outline_that_touches_itself_is_closed_but_has_no_one_way_round():
    two = [*TRIANGLE, ((0, 0), (-4, 0)), ((-4, 0), (0, -3)), ((0, -3), (0, 0))]
    assert checks.check_loop(loop(*two), 'Outline') == (None, None, None)


def test_a_loop_shorter_than_a_corner_is_refused():
    wrong, _, _ = checks.check_loop(loop(((0, 0), (5e-6, 0))), 'Outline')
    assert wrong == 'sketch Outline: an outline of a region is shorter than a corner is wide'


def test_a_whole_circle_is_a_loop_of_its_own():
    round_ = evaluated([(math.cos(a), math.sin(a)) for a in (math.pi * n / 45 for n in range(91))], 'Circle3D')
    wrong, points, note = checks.check_loop([NS(geometry=round_)], 'Outline')
    assert (wrong, len(points), note) == (None, 91, None)
    # Beside other curves it is no chain, so the area isn't compared.
    assert checks.check_loop([NS(geometry=round_), *loop(*TRIANGLE)], 'Outline') == (None, None, None)


def test_a_loop_that_fusion_cannot_state_is_not_judged():
    assert checks.check_loop([NS()], 'Outline') == (None, None, None)
    wrong, points, note = checks.check_loop([NS(geometry=NO_ENDS)], 'Outline')
    assert (wrong, points) == (None, None) and note.startswith("Info: sketch Outline: Fusion couldn't give the ends")


def test_a_curve_without_strokes_leaves_the_area_open():
    pieces = loop(*TRIANGLE)
    ends = dict(startPoint=pt(4, 0), endPoint=pt(0, 3))
    pieces[1] = NS(geometry=fakes.curve3d('Arc3D', evaluator=NS(getParameterExtents=lambda: (False, 0, 0)), **ends))
    assert checks.check_loop(pieces, 'Outline') == (None, None, None)


def test_the_points_of_a_piece_are_its_ends_and_its_middle():
    assert checks.piece_points(loop(TRIANGLE[0])[0]) == [(0, 0), (40, 0), (20, 0)]
    dome = evaluated([(1, 0), (0, 1), (-1, 0)], 'Arc3D', startPoint=pt(1, 0), endPoint=pt(-1, 0))
    dome.evaluator.getPointAtParameter = lambda t: (True, pt(0, 1))
    assert checks.piece_points(NS(geometry=dome)) == [(10, 0), (-10, 0), (0, 10)]
    dome.evaluator = NS()
    assert checks.piece_points(NS(geometry=dome)) == [(10, 0), (-10, 0)]
    assert checks.piece_points(NS()) == checks.piece_points(NS(geometry=NO_ENDS)) == []


BOX = [(0, 0), (40, 0), (40, 30), (0, 30)]
HOLE = [(10, 10), (20, 10), (20, 20), (10, 20)]


@pytest.mark.parametrize('stated,chains,wrong', [
    (12, [(True, BOX)], None), (12.05, [(True, BOX)], None), (11, [(True, BOX), (False, HOLE)], None),
    (12, [(True, BOX), (False, HOLE)], 'enclose 1100 mm2, and Fusion states 1200 mm2'),
    (12, [(True, BOX), (False, None)], None), (12, [], None),
])
def test_the_loops_have_to_enclose_the_stated_area(stated, chains, wrong):
    found = checks.check_area(NS(areaProperties=lambda: NS(area=stated)), chains, 'Outline')
    assert found is None if wrong is None else wrong in found


def test_without_a_stated_area_nothing_is_compared():
    assert checks.check_area(NS(), [(True, HOLE)], 'Outline') is None


def test_the_lines_that_a_region_uses_are_found_or_unknown():
    sketch = square([speck(5e-4)])
    region(sketch, [piece(c) for c in sketch.sketchCurves.sketchLines[:4]])
    lines = [(f'l{n}', each) for n, each in enumerate(sketch.sketchCurves.sketchLines, 1)]
    assert checks.lines_of_profiles(sketch, lines, Context()) == {'l1', 'l2', 'l3', 'l4'}
    assert checks.lines_of_profiles(NS(), lines, Context()) is None


def test_a_dropped_line_leaves_the_constraints_and_only_its_own_sketch():
    notes = []

    def picked(sketch):
        return {'sketch': sketch, 'loops': [{'curves': ['l1', 'l5']}]}
    drawn = {'id': 't1', 'kind': 'sketch', 'name': 'Outline',
             'lines': [{'id': 'l1', 'start': [0, 0]}, {'id': 'l5', 'start': [40, 0]}],
             'constraints': [{'entities': ['l1', 'l5']}], 'dimensions': [{'entities': ['l5']}]}
    loft = {'id': 't3', 'kind': 'loft', 'sections': [picked('t1'), picked('t2')]}
    ctx = NS(tiny_lines={('t1', 'l5'): (5e-7, True, True), ('t1', 'l9'): (5e-7, True, False),
                         ('t8', 'l5'): (5e-7, True, False)}, warn=notes.append)
    checks.drop_tiny_lines([drawn, loft], ctx)
    assert [row['id'] for row in drawn['lines']] == ['l1']
    assert (drawn['constraints'], drawn['dimensions']) == ([{'entities': ['l1']}], [{'entities': []}])
    # The other sketch has a line with the same id, which stays.
    assert [row['loops'][0]['curves'] for row in loft['sections']] == [['l1'], ['l1', 'l5']]
    assert notes == ['sketch Outline: the line of 5e-07 mm at (40, 0) mm is left out: it is shorter than SolidCraft '
                     'can draw; a step listed it, and is written without it']
