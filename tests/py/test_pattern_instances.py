"""Patterns whose direction, axis, or seed only their instances or earlier steps can show.

The stand-ins here are strict about the timeline, as Fusion is: an object goes stale when the marker
moves, what a pattern takes can only be read just before it, and what a step makes only after it.
"""

import json
import math
from pathlib import Path

import pytest

import fakes
from fakes import NS, obj, pt
from extract.common import Context
from extract.model import extract_timeline

SCHEMA = json.loads((Path(__file__).parents[2] / 'model-schema' / 'model.schema.json').read_text(encoding='utf-8'))

TAKES = {'inputEntities', 'directionOneEntity', 'directionTwoEntity', 'axis', 'profile'}
MAKES = {'patternElements', 'faces', 'bodies'}


class Live:
    """What Fusion hands out: it can only be read while the marker stands where it was fetched."""

    def __init__(self, value, timeline, step=None):
        self.__dict__.update(_value=value, _timeline=timeline, _marker=timeline.markerPosition, _step=step)

    def __getattr__(self, name):
        marker = self._timeline.markerPosition
        if marker != self._marker:
            raise RuntimeError(f'2 : InternalValidationError : {name} of a stale object')
        value = getattr(self._value, name)
        if self._step is not None:
            if name in TAKES and marker != self._step:
                raise RuntimeError(f"3 : Didn't roll editing feature back: {name}")
            if name in MAKES and marker <= self._step:
                raise RuntimeError(f'3 : {name} read before the step made it')
        if isinstance(value, Refused):
            raise RuntimeError('3 : no value')
        return self._live(value)

    def _live(self, value):
        if isinstance(value, list):
            return [self._live(v) for v in value]
        return Live(value, self._timeline) if isinstance(value, NS) else value


class Refused:
    """A property that Fusion refuses to give."""


class Step:
    isSuppressed = False

    def __init__(self, feature, name):
        self.feature, self.name = feature, name

    @property
    def entity(self):
        return Live(self.feature, self.timeline, self.timeline._items.index(self))


def export(*features):
    """The exported rows of the steps, each checked against the schema."""
    steps = [Step(f, getattr(f, 'name', 'Copies')) for f in features]
    design = fakes.fake_design(steps)
    for step in steps:
        step.timeline = design.timeline
    rows = extract_timeline(design, Context())
    assert design.timeline.markerPosition == len(steps)
    jsonschema = pytest.importorskip('jsonschema')
    for row in rows:
        jsonschema.validate(row, {'$ref': '#/$defs/timelineItem', '$defs': SCHEMA['$defs']})
    return rows


def refusal(*features):
    row = export(*features)[-1]
    assert row['kind'] == 'unsupported', row
    return row['reason']


def edge(a, b):
    return obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(*a), endPoint=pt(*b)))


FLAT_FACE = obj('BRepFace', geometry=obj('Plane', origin=pt(0, 0, 0), normal=pt(0, 0, 1)))
X_EDGE = edge((0, 0, 0), (5, 0, 0))


def shifts(*vectors):
    return fakes.pattern_elements([fakes.shift(*v) for v in vectors])


def row_of(elements, **changes):
    """Three instances, 2 cm apart, along a direction that can't be read."""
    values = dict(inputEntities=[obj('ExtrudeFeature', name='Seed')], patternDistanceType=1,
                  quantityOne=fakes.param(3), quantityTwo=fakes.param(1), distanceOne=fakes.param(2),
                  directionOneEntity=None, suppressedElementsIds=[], patternElements=elements)
    return obj('RectangularPatternFeature', **{**values, **changes})


def placements(params):
    """Where a rectangular row puts its instances, in mm."""
    def offsets(k):
        count = params.get(f'count{k}', 1)
        if count == 1:
            return [(0, 0, 0)]
        step = params[f'spacing{k}'] if f'spacing{k}' in params else params[f'extent{k}'] / (count - 1)
        return [tuple(i * step * v for v in params[f'dir{k}']) for i in range(count)]
    return sorted(tuple(round(p + q, 6) + 0.0 for p, q in zip(u, v)) for u in offsets(1) for v in offsets(2))


@pytest.mark.parametrize('entity', [None, FLAT_FACE, obj('SketchArc'), Refused()], ids=['none', 'face', 'arc', 'refused'])
@pytest.mark.parametrize('mode, distance', [(1, 2), (1, -2), (0, 4)])
def test_a_direction_that_cannot_be_read_comes_from_the_instances(entity, mode, distance):
    slanted = shifts((0, 0, 0), (1.2, 1.6, 0), (2.4, 3.2, 0))
    row, = export(row_of(slanted, directionOneEntity=entity, patternDistanceType=mode, distanceOne=fakes.param(distance)))
    params = row['parameters']
    assert row['kind'] == 'rectangular_pattern', row
    assert params['dir1'] == pytest.approx([0.6, 0.8, 0])
    assert (params['features'], params['count1']) == (['Seed'], 3)
    assert params['spacing1' if mode else 'extent1'] == (20 if mode else 40)


@pytest.mark.parametrize('way', [1, -1])
def test_a_missing_second_direction_comes_from_the_instances(way):
    grid = [(3 * i, 2 * way * j) for j in range(2) for i in range(3)]
    row, = export(row_of(shifts(*grid), directionOneEntity=X_EDGE, distanceOne=fakes.param(3),
                         quantityTwo=fakes.param(2), distanceTwo=fakes.param(2)))
    params = row['parameters']
    assert (params['dir1'], params['dir2']) == ([1, 0, 0], [0, way, 0])
    assert (params['count1'], params['spacing1'], params['count2'], params['spacing2']) == (3, 30, 2, 20)


def test_two_missing_directions_give_the_same_grid():
    # The steps are equally long, so either may be called the first; the instances are the same.
    grid = [(2 * i, 2 * j) for j in range(2) for i in range(2)]
    row, = export(row_of(shifts(*grid), quantityOne=fakes.param(2), quantityTwo=fakes.param(2), distanceTwo=fakes.param(2)))
    assert placements(row['parameters']) == sorted((10.0 * x, 10.0 * y, 0.0) for x, y in grid)


def test_an_unreadable_direction_with_one_instance_is_left_out():
    row, = export(row_of(shifts((0, 0), (0, 2), (0, 4)), quantityOne=fakes.param(1), quantityTwo=fakes.param(3),
                         distanceTwo=fakes.param(2), directionTwoEntity=edge((0, 0, 0), (0, 5, 0))))
    params = row['parameters']
    assert (params['dir1'], params['count1'], params['spacing1']) == ([0, 1, 0], 3, 20)
    assert 'dir2' not in params


NOT_SHOWN = "don't show it"


@pytest.mark.parametrize('elements, changes, reason', [
    (None, {}, "doesn't give the positions"),
    (Refused(), {}, "doesn't give the positions"),
    (shifts((0, 0), (0, 0), (0, 0)), {}, "doesn't give the positions"),
    (shifts((0, 0), (2, 0), (5, 0)), {}, NOT_SHOWN),                   # uneven
    (shifts((0, 0), (2, 0), (4, 0.001)), {}, NOT_SHOWN),               # not on one line
    (shifts((0, 0), (3, 0), (6, 0)), {}, NOT_SHOWN),                   # not by its distance
    (shifts((0, 0), (2, 0)), {}, NOT_SHOWN),                           # one instance short
    (shifts((2, 0), (4, 0), (6, 0)), {}, NOT_SHOWN),                   # none at the seed
    (shifts((-2, 0), (0, 0), (2, 0)), {}, NOT_SHOWN),                  # both ways, but not symmetric
    (fakes.pattern_elements([fakes.shift(0), fakes.shift(2), fakes.matrix([[0, -1, 0, 4], [1, 0, 0, 0], [0, 0, 1, 0]])]),
     {}, NOT_SHOWN),                                                   # turned
    (shifts((0, 0)), {'quantityOne': fakes.param(1)}, 'only one instance'),
])
def test_an_unproven_direction_is_refused_with_both_reasons(elements, changes, reason):
    why = refusal(row_of(elements, directionOneEntity=FLAT_FACE, **changes))
    assert 'direction One: pattern direction requires a straight line or construction axis; Fusion gives BRepFace' in why
    assert reason in why


def test_suppressed_elements_are_refused_before_the_direction():
    elements = [NS(isSuppressed=True, transform=fakes.shift(2))]
    assert 'suppressed elements' in refusal(row_of(elements))


def test_a_suppressed_pattern_without_a_direction_is_refused():
    # The marker isn't moved for a suppressed step. Even where its values can be read, nothing proves them.
    pattern = row_of(shifts((0, 0), (2, 0), (4, 0)))
    row, = extract_timeline(fakes.fake_design([fakes.timeline_object(pattern, 'Copies', True)]), Context())
    assert row['kind'] == 'unsupported' and row['suppressed']
    assert 'which way it runs' in row['reason']


@pytest.mark.parametrize('entity', [X_EDGE, None], ids=['edge', 'unreadable'])
@pytest.mark.parametrize('ahead, behind', [(2, 1), (1, 2)])
@pytest.mark.parametrize('mode, distance', [(1, 2), (0, 6), (0, 4)],
                         ids=['spacing', 'extent over both sides', 'extent of each side'])
def test_a_symmetric_even_count_follows_its_instances(entity, ahead, behind, mode, distance):
    elements = shifts(*[(2 * i, 0) for i in [0, *range(1, ahead + 1), *range(-behind, 0)]])
    rows = export(row_of(elements, directionOneEntity=entity, quantityOne=fakes.param(4), distanceOne=fakes.param(distance),
                         patternDistanceType=mode, isSymmetricInDirectionOne=True))
    assert [r['parameters']['name'] for r in rows] == ['Copies', 'Copies (opposite)']
    placed = [p for r in rows for p in placements(r['parameters'])]
    # Each half counts the seed.
    assert sorted(placed) == sorted([(20.0 * i, 0, 0) for i in range(-behind, ahead + 1)] + [(0, 0, 0)])


@pytest.mark.parametrize('way', [1, -1])
def test_a_symmetric_pair_is_one_pattern(way):
    row, = export(row_of(shifts((0, 0), (2 * way, 0)), directionOneEntity=X_EDGE, quantityOne=fakes.param(2),
                         isSymmetricInDirectionOne=True))
    assert (row['parameters']['dir1'], row['parameters']['count1']) == ([way, 0, 0], 2)


@pytest.mark.parametrize('elements, changes, reason', [
    (shifts((-3, 0), (-1, 0), (1, 0), (3, 0)), {}, "an even count: the pattern's instances aren't where"),  # none at the seed
    (shifts((0, 0), (2, 0), (4, 0), (6, 0)), {}, "an even count: the pattern's instances aren't where"),    # one side only
    (None, {}, "an even count: Fusion doesn't give the positions"),
    (None, {'quantityTwo': fakes.param(2)}, 'with a second direction'),
])
def test_an_unproven_symmetric_even_count_is_refused(elements, changes, reason):
    why = refusal(row_of(elements, directionOneEntity=X_EDGE, quantityOne=fakes.param(4),
                         isSymmetricInDirectionOne=True, **changes))
    assert 'symmetric direction One: ' + reason in why


CYLINDER = obj('BRepFace', geometry=obj('Cylinder', origin=pt(3, 0, 0), axis=pt(0, 0, 1), radius=1))
NO_ORIGIN = obj('ConstructionAxis', geometry=NS(direction=pt(0, 0, 1)))
SEED = fakes.shift(0)
# Turns about the line x = 3 cm, y = 0 along z.
QUARTER = fakes.matrix([[0, -1, 0, 3], [1, 0, 0, -3], [0, 0, 1, 0]])
BACK = fakes.matrix([[0, 1, 0, 3], [-1, 0, 0, 3], [0, 0, 1, 0]])
HALF = fakes.matrix([[-1, 0, 0, 6], [0, -1, 0, 0], [0, 0, 1, 0]])


def ring_of(transforms, angle, **changes):
    elements = transforms if transforms is None else fakes.pattern_elements(transforms)
    values = dict(inputEntities=[obj('ExtrudeFeature', name='Seed')], axis=None, quantity=fakes.param(len(transforms or 'abc')),
                  totalAngle=fakes.param(angle), suppressedElementsIds=[], patternElements=elements)
    return obj('CircularPatternFeature', **{**values, **changes})


@pytest.mark.parametrize('axis', [None, CYLINDER, NO_ORIGIN, Refused()], ids=['none', 'cylinder', 'no origin', 'refused'])
@pytest.mark.parametrize('turned, way', [(QUARTER, 1), (BACK, -1)])
@pytest.mark.parametrize('sign', [1, -1])
def test_an_axis_that_cannot_be_read_comes_from_the_instances(axis, turned, way, sign):
    row, = export(ring_of([SEED, turned, HALF], sign * math.pi, axis=axis))
    params = row['parameters']
    assert row['kind'] == 'circular_pattern', row
    assert params['axis']['origin'] == pytest.approx([30, 0, 0])
    # The axis may point either way, as long as the turn follows it.
    assert params['axis']['dir'][2] * (-1 if params['reversed'] else 1) == pytest.approx(way)
    assert (params['count'], params['angle'], params['features']) == (3, pytest.approx(180), ['Seed'])


def test_an_axis_from_half_a_turn_and_a_slanted_axis():
    row, = export(ring_of([SEED, HALF], 2 * math.pi))
    assert row['parameters']['axis']['origin'] == pytest.approx([30, 0, 0])
    assert [abs(v) for v in row['parameters']['axis']['dir']] == pytest.approx([0, 0, 1])
    # A third of a turn about the space diagonal through (1, 0, 0) cm swaps the axes in a ring.
    third = fakes.matrix([[0, 0, 1, 1], [1, 0, 0, -1], [0, 1, 0, 0]])
    two_thirds = fakes.matrix([[0, 1, 0, 1], [0, 0, 1, 0], [1, 0, 0, -1]])
    row, = export(ring_of([SEED, third, two_thirds], 2 * math.pi))
    axis = row['parameters']['axis']
    assert [abs(v) for v in axis['dir']] == pytest.approx([3 ** -0.5] * 3)
    assert axis['origin'] == pytest.approx([20 / 3, -10 / 3, -10 / 3])


@pytest.mark.parametrize('transforms, angle, reason', [
    (None, math.pi, "doesn't give the positions"),
    ([SEED] * 3, math.pi, "doesn't give the positions"),
    ([SEED, fakes.shift(3, -3), fakes.shift(6)], math.pi, 'moved without being turned'),
    ([SEED, QUARTER, HALF], math.pi / 2, "aren't all turned about one axis by its angle"),
    ([SEED, QUARTER, fakes.matrix([[-1, 0, 0, 6.001], [0, -1, 0, 0], [0, 0, 1, 0]])], math.pi, "aren't all turned about one axis"),
    ([SEED, fakes.matrix([[0, -1, 0, 3], [1, 0, 0, -3], [0, 0, 1, 0.5]]), HALF], math.pi, "aren't all turned about one axis"),
])
def test_an_unproven_axis_is_refused_with_both_reasons(transforms, angle, reason):
    why = refusal(ring_of(transforms, angle, axis=CYLINDER))
    assert 'pattern axis requires a straight line, a round edge, or a construction axis; Fusion gives BRepFace' in why
    assert reason in why


def wall(x):
    return fakes.face('Cylinder', math.pi * 0.4, (x, 1, 0.5))


def hole(faces, name='Hole1'):
    return obj('HoleFeature', name=name, holeType=0, holePositionDefinition=obj('EdgeHolePositionDefinition'),
               position=pt(1, 1, 1), direction=pt(0, 0, -1), holeDiameter=fakes.param(0.4),
               extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)), faces=faces)


IN_A_ROW = shifts((0, 0), (2, 0), (4, 0))


@pytest.mark.parametrize('entity', [X_EDGE, None], ids=['edge', 'unreadable'])
def test_faces_that_two_steps_made_repeat_both_steps(entity):
    first, second = wall(1), wall(9)
    row = export(hole([first]), hole([second], 'Hole2'),
                 row_of(IN_A_ROW, inputEntities=[second, first], directionOneEntity=entity))[-1]
    assert row['kind'] == 'rectangular_pattern', row
    assert (row['parameters']['features'], row['parameters']['dir1']) == (['Hole1', 'Hole2'], [1, 0, 0])


def test_faces_of_a_step_about_an_unreadable_axis_repeat_the_step():
    face = wall(1)
    row = export(hole([face]), ring_of([SEED, QUARTER, HALF], math.pi, inputEntities=[face]))[-1]
    assert row['kind'] == 'circular_pattern', row
    assert row['parameters']['features'] == ['Hole1']


def test_a_pattern_of_faces_names_what_is_missing():
    first, second, flat = wall(1), wall(9), fakes.face('Plane', 1, (0, 0, 0))

    def why(faces, *steps):
        return refusal(*steps, row_of(IN_A_ROW, inputEntities=faces, directionOneEntity=X_EDGE))
    assert 'only some of the faces of Hole1 are selected (1 of 2)' in why([first], hole([first, second]))
    assert 'without a maker: 1 of 2 (Plane)' in why([first, flat], hole([first]))
    unread = why([first], hole(Refused()))
    assert 'without a maker: 1 of 1 (Cylinder)' in unread and "Fusion doesn't give the faces of Hole1" in unread


@pytest.mark.parametrize('full, distance, total', [(True, 3, 30), (False, 3, 60)])
def test_a_symmetric_extrude_is_exported(full, distance, total):
    sketch = fakes.box_sketch()
    sketch.name = 'Sketch1'
    extrude = obj('ExtrudeFeature', name='Extrude1', profile=fakes.profile_for(sketch), operation=3, hasTwoExtents=False,
                  extentOne=obj('SymmetricExtentDefinition', isFullLength=full, distance=fakes.param(distance)),
                  taperAngleOne=fakes.param(0.0), bodies=[NS(name='Body1')])
    row = export(sketch, extrude)[-1]
    assert row['kind'] == 'extrude', row
    assert row['extent'] == {'type': 'distance', 'distance_mm': total, 'direction': 'symmetric'}


def flat_second(elements, **changes):
    """Three places along x, and a second direction of three instances with no length and no line."""
    values = dict(inputEntities=[obj('ExtrudeFeature', name='Seed', operation=1)], directionOneEntity=X_EDGE,
                  quantityTwo=fakes.param(3), distanceTwo=fakes.param(0))
    return row_of(elements, **{**values, **changes})


ROW = [(0, 0), (2, 0), (4, 0)]


@pytest.mark.parametrize('times', [1, 3])
def test_a_second_direction_of_no_length_adds_nothing(times):
    row, = export(flat_second(shifts(*ROW * times)))
    params = row['parameters']
    assert row['kind'] == 'rectangular_pattern', row
    assert (params['dir1'], params['count1'], params['spacing1']) == ([1, 0, 0], 3, 20)
    assert 'dir2' not in params and 'count2' not in params


@pytest.mark.parametrize('elements, changes', [
    (shifts(*ROW, (0, 1), (2, 1), (4, 1)), {}),                             # the second direction moves
    (shifts(*ROW * 2), {}),                                                 # neither once nor three times
    (shifts(*ROW * 3), {'distanceTwo': fakes.param(0.1)}),                  # it has a length
    (shifts(*ROW * 3), {'inputEntities': [obj('ExtrudeFeature', name='Seed', operation=3)]}),  # new bodies
    (shifts(*ROW * 3), {'inputEntities': [obj('BRepBody', name='Body1')]}),
])
def test_a_second_direction_that_may_add_something_stays_out(elements, changes):
    assert 'direction Two' in refusal(flat_second(elements, **changes))


def turned_face(angle):
    """A flat face at radius 2 cm, turned about z by `angle` degrees."""
    a = math.radians(angle)
    return fakes.face('Plane', 1, (2 * math.cos(a), 2 * math.sin(a), 0))


AXIS = obj('ConstructionAxis', geometry=NS(origin=pt(0, 0, 0), direction=pt(0, 0, 1)))


def body_ring(angles):
    """A full turn of one body whose transforms say something else than a turn about the axis."""
    elements = [NS(isSuppressed=False, transform=fakes.shift(i), faces=[turned_face(a)])
                for i, a in enumerate(angles or [])]
    for element in elements:
        if angles is None:
            del element.faces
    return obj('CircularPatternFeature', inputEntities=[obj('BRepBody', name='Tool', faces=[turned_face(0)])],
               axis=AXIS, quantity=fakes.param(4), totalAngle=fakes.param(2 * math.pi), suppressedElementsIds=[],
               patternElements=elements)


def test_faces_prove_a_turn_that_the_transforms_do_not():
    row, = export(body_ring([0, 90, 180, 270]))
    assert row['kind'] == 'circular_pattern', row
    assert (row['parameters']['bodies'], row['parameters']['count']) == (['Tool'], 4)


@pytest.mark.parametrize('angles', [[0, 90, 180, 260], [0, 90, 180]])
def test_a_turn_that_neither_shows_is_refused_with_the_numbers(angles):
    why = refusal(body_ring(angles))
    assert "aren't where its distance and direction put them (rows in cm; expected 4 instances, such as " in why
    assert f'read {len(angles)}, such as [[1.0, 0.0, 0.0, 1.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]' in why


def body(name, center):
    return obj('BRepBody', name=name, physicalProperties=NS(centerOfMass=pt(*center)))


class Grows:
    """A component whose bodies are those the timeline has made by where its marker stands."""

    def __init__(self, before, made):
        self.before, self.made, self.timeline = before, made, None

    @property
    def bRepBodies(self):
        return self.before + (self.made if self.timeline.markerPosition else [])


def pattern_names(kind, feature, sources, made):
    """The rows of one pattern of the bodies `sources`, which makes the bodies `made`."""
    component = Grows(sources, made)
    feature = obj(kind, inputEntities=sources, suppressedElementsIds=[], parentComponent=component, **feature)
    step = Step(feature, 'Copies')
    design = fakes.fake_design([step])
    step.timeline = component.timeline = design.timeline
    return [row['parameters'].get('body_names') for row in extract_timeline(design, Context())]


def ring_names(made):
    turns = [fakes.matrix([[c, -s, 0, 0], [s, c, 0, 0], [0, 0, 1, 0]]) for c, s in [(1, 0), (0, 1), (-1, 0), (0, -1)]]
    feature = dict(axis=AXIS, quantity=fakes.param(4), totalAngle=fakes.param(2 * math.pi),
                   patternElements=fakes.pattern_elements(turns))
    return pattern_names('CircularPatternFeature', feature, [body('Body2', (2, 0, 0))], made)


def test_a_circular_pattern_of_a_body_states_the_names_of_its_copies():
    # Fusion's order of the component's bodies says nothing; each copy is told by where it is.
    made = [body('Body5', (0, -2, 0)), body('Body3', (0, 2, 0)), body('Body4', (-2, 0, 0))]
    assert ring_names(made) == [['Body3', 'Body4', 'Body5']]


@pytest.mark.parametrize('made', [
    [body('Body3', (0, 2, 0)), body('Body4', (-2, 0, 0))],
    [body('Body3', (0, 2, 0)), body('Body4', (-2, 0, 0)), body('Body5', (9, 9, 0))],
], ids=['one short', 'one elsewhere'])
def test_copies_that_cannot_be_told_apart_are_left_unnamed(made):
    assert ring_names(made) == [None]


def test_the_names_of_several_bodies_go_body_by_body():
    feature = dict(patternDistanceType=1, quantityOne=fakes.param(3), quantityTwo=fakes.param(1),
                   distanceOne=fakes.param(2), directionOneEntity=X_EDGE,
                   patternElements=shifts((0, 0), (2, 0), (4, 0)))
    made = [body('Body3', (2, 0, 0)), body('Body4', (2, 3, 0)), body('Body5', (4, 0, 0)), body('Body6', (4, 3, 0))]
    assert pattern_names('RectangularPatternFeature', feature, [body('Body1', (0, 0, 0)), body('Body2', (0, 3, 0))],
                         made) == [['Body3', 'Body5', 'Body4', 'Body6']]


def test_each_half_of_a_symmetric_pattern_states_its_own_names():
    feature = dict(patternDistanceType=1, quantityOne=fakes.param(4), quantityTwo=fakes.param(1),
                   distanceOne=fakes.param(2), directionOneEntity=X_EDGE, isSymmetricInDirectionOne=True,
                   patternElements=shifts((0, 0), (2, 0), (4, 0), (-2, 0)))
    made = [body('Body2', (-2, 0, 0)), body('Body3', (2, 0, 0)), body('Body4', (4, 0, 0))]
    assert pattern_names('RectangularPatternFeature', feature, [body('Body1', (0, 0, 0))], made) == [
        ['Body3', 'Body4'], ['Body2']]


def test_a_mirrored_body_states_the_name_of_its_image():
    source = body('Body1', (3, 1, 0))
    component = Grows([source], [body('Body2', (-1, 1, 0))])
    feature = obj('MirrorFeature', inputEntities=[source], parentComponent=component, isCombine=False,
                  mirrorPlane=obj('ConstructionPlane', geometry=NS(origin=pt(1, 0, 0), normal=pt(1, 0, 0))))
    step = Step(feature, 'Mirror1')
    design = fakes.fake_design([step])
    step.timeline = component.timeline = design.timeline
    row, = extract_timeline(design, Context())
    assert (row['bodies'], row['body_names']) == (['Body1'], ['Body2']), row
