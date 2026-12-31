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
from extract import formulas
from extract.common import Context
from extract.features import extract_move
from extract.model import _extract_timeline, extract_timeline
from extract.start_shape import used_bodies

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


def export(*features, trying=False):
    """The exported rows of the steps, each checked against the schema."""
    steps = [Step(f, getattr(f, 'name', 'Copies')) for f in features]
    design = fakes.fake_design(steps)
    for feature in features:
        component = getattr(feature, 'parentComponent', None)
        if component is not None:
            design.allComponents[0].entityToken = component.entityToken
    for step in steps:
        step.timeline = design.timeline
    ctx = Context()
    ctx.trying = trying
    rows = extract_timeline(design, ctx)
    assert design.timeline.markerPosition == len(steps)
    jsonschema = pytest.importorskip('jsonschema')
    validator = jsonschema.Draft202012Validator({'$ref': '#/$defs/timelineItem', '$defs': SCHEMA['$defs']})
    for row in rows:
        validator.validate(row)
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


RING_FACE = (4, 1, 0)


def moved(matrix, point):
    return [sum(matrix.getCell(r, c) * point[c] for c in range(3)) + matrix.getCell(r, 3) for r in range(3)]


def ring_of(transforms, angle, **changes):
    """A pattern whose elements have their transforms and, as Fusion's do, faces where the copies are."""
    elements = transforms if transforms is None else fakes.pattern_elements(transforms)
    seed = obj('ExtrudeFeature', name='Seed', faces=[fakes.face('Plane', 1, RING_FACE)])
    values = dict(inputEntities=[seed], axis=None, quantity=fakes.param(len(transforms or 'abc')),
                  totalAngle=fakes.param(angle), suppressedElementsIds=[], patternElements=elements)
    values.update(changes)
    picked = values['inputEntities'][0]
    kind, center = ('Plane', RING_FACE)
    if hasattr(picked, 'centroid'):
        kind, center = 'Cylinder', (picked.centroid.x, picked.centroid.y, picked.centroid.z)
    for element, matrix in zip(elements or [], transforms or []):
        element.faces = [fakes.face(kind, math.pi * 0.4 if kind == 'Cylinder' else 1, moved(matrix, center))]
    return obj('CircularPatternFeature', **values)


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
    ([SEED, QUARTER, HALF], math.pi / 2, "aren't where its angle and count put them"),
    ([SEED, QUARTER, fakes.matrix([[-1, 0, 0, 6.001], [0, -1, 0, 0], [0, 0, 1, 0]])], math.pi, "aren't where its angle and count put them"),
    ([SEED, fakes.matrix([[0, -1, 0, 3], [1, 0, 0, -3], [0, 0, 1, 0.5]]), HALF], math.pi, "aren't where its angle and count put them"),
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
    assert "aren't where its angle and count put them (face centers in cm; expected 3, such as [0.0, " in why
    assert f'read {len(angles)}, such as [2.0, 0.0, 0.0]' in why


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


def about_z(angle, radius=2, z=0):
    a = math.radians(angle)
    return (radius * math.cos(a), radius * math.sin(a), z)


class PartFaces:
    """A component with one body, whose faces are those the timeline has made by its marker."""

    def __init__(self, before, made):
        self.before, self.made, self.timeline = before, made, None

    @property
    def bRepBodies(self):
        return [NS(name='Plate', faces=self.before + (self.made if self.timeline.markerPosition else []))]


def turn_rows(feature_changes, made=(), elements=None, angle=360, quantity=4, **changes):
    """The row of a pattern, about z, of a boss whose flat face is 2 cm out along x. `made` holds the
    angles where the part has a new face after the pattern, and `elements` those of each element."""
    seed = fakes.face('Plane', 1, about_z(0))
    component = PartFaces([seed], [fakes.face('Plane', 1, about_z(a)) for a in made])
    listed = [NS(isSuppressed=a is None, faces=[] if a is None else [fakes.face('Plane', 1, about_z(a))],
                 transform=fakes.shift(9 * i)) for i, a in enumerate(elements or [None] * 0)]
    values = dict(inputEntities=[obj('ExtrudeFeature', name='Seed', faces=[seed])], axis=AXIS,
                  quantity=fakes.param(quantity), totalAngle=fakes.param(math.radians(angle)),
                  suppressedElementsIds=[], patternElements=listed, parentComponent=component)
    values.update(changes)
    step = Step(obj('CircularPatternFeature', **{**values, **feature_changes}), 'Copies')
    design = fakes.fake_design([step])
    step.timeline = component.timeline = design.timeline
    row, = extract_timeline(design, Context())
    jsonschema = pytest.importorskip('jsonschema')
    jsonschema.validate(row, {'$ref': '#/$defs/timelineItem', '$defs': SCHEMA['$defs']})
    return row


PLAIN = {'features': ['Seed'], 'join': True, 'name': 'Copies',
         'axis': {'origin': [0, 0, 0], 'dir': [0, 0, 1]}}


def places(params):
    """The angles SolidCraft puts the copies at, by its number and alignment rules."""
    count, total, skip = params['count'], params['angle'], params.get('skip', [])
    step = total / count if total == 360 else total / (count - 1)
    center = params.get('alignment') == 'center'
    out = []
    for i in range(1, count):
        place = ((i + 1) // 2 if i % 2 else -(i // 2)) if center else i
        if i + 1 not in skip:
            out.append(round(place * step * (-1 if params['reversed'] else 1), 6) % 360)
    return sorted(out)


# Fusion's angle, quantity, and where the copies are: over both sides or each one, for an odd count,
# and with the odd copy of an even count on either side.
@pytest.mark.parametrize('angle, quantity, copies, total', [
    (90, 3, [45, -45], 90),
    (60, 3, [60, -60], 120),
    (90, 4, [30, -30, 60], 90),
    (90, 4, [30, -30, -60], 90),
    (60, 4, [30, -30, 60], 90),
    (80, 5, [20, -20, 40, -40], 80),
    (80, 5, [40, -40, 80, -80], 160),
    (90, 2, [90], 90),
    (90, 2, [-90], 90),
])
@pytest.mark.parametrize('evidence', ['part', 'elements'])
def test_a_symmetric_turn_is_one_centered_pattern_that_the_faces_prove(angle, quantity, copies, total, evidence):
    given = {'made': copies} if evidence == 'part' else {'elements': [0, *copies]}
    row = turn_rows({'isSymmetric': True}, angle=angle, quantity=quantity, **given)
    assert row['kind'] == 'circular_pattern', row
    params = row['parameters']
    assert places(params) == sorted(a % 360 for a in copies)
    assert params == {**PLAIN, 'count': quantity, 'angle': pytest.approx(total), 'alignment': 'center',
                      'reversed': params['reversed']}


def test_a_symmetric_full_turn_is_a_plain_one():
    row = turn_rows({'isSymmetric': True}, made=[90, 180, 270])
    assert row['parameters'] == {**PLAIN, 'count': 4, 'angle': 360, 'reversed': False}


@pytest.mark.parametrize('given, reason', [
    ({}, "Fusion doesn't give the faces"),
    ({'made': [30, 60]}, "aren't where its angle and count put them"),
    ({'made': [45, -45, 135]}, "aren't where its angle and count put them"),
])
def test_a_symmetric_turn_that_the_faces_do_not_prove_is_refused(given, reason):
    row = turn_rows({'isSymmetric': True}, angle=90, quantity=3, **given)
    assert row['kind'] == 'unsupported', row
    assert row['reason'].startswith('CircularPatternFeature Copies: circular pattern symmetric distribution: ')
    assert reason in row['reason']


@pytest.mark.parametrize('angle, quantity, made, hidden, skip, reverse', [
    (360, 4, [90, 270], 1, [3], None),
    (360, 6, [60, 120, 300], 2, [4, 5], None),
    (360, 6, [300, 240, 60], 2, [4, 5], None),
    (180, 4, [60, 180], 1, [3], False),
    (-180, 4, [-60, -180], 1, [3], True),
])
@pytest.mark.parametrize('listed', ['ids', 'elements', 'both'])
def test_suppressed_copies_are_the_ones_without_faces(angle, quantity, made, hidden, skip, reverse, listed):
    changes = {'suppressedElementsIds': list(range(1, hidden + 1))} if listed != 'elements' else {}
    elements = [0, *made, *[None] * hidden] if listed != 'ids' else None
    row = turn_rows(changes, made=made, elements=elements, angle=angle, quantity=quantity)
    assert row['kind'] == 'circular_pattern', row
    params = row['parameters']
    assert places(params) == sorted(a % 360 for a in made)
    assert len(params['skip']) == hidden
    if reverse is not None:  # a full turn may number the same copies either way round
        assert (params['skip'], params['reversed']) == (skip, reverse)


def test_suppressed_copies_of_a_symmetric_turn():
    row = turn_rows({'isSymmetric': True, 'suppressedElementsIds': [2]}, made=[30, 60], angle=90, quantity=4)
    params = row['parameters']
    assert places(params) == [30, 60]
    assert (params['skip'], params['alignment']) == ([3], 'center')


@pytest.mark.parametrize('changes, given, reason', [
    ({'suppressedElementsIds': [1]}, {}, "Fusion doesn't give the faces"),
    ({'suppressedElementsIds': [1]}, {'made': [90, 180, 270]}, "aren't where"),
    ({'suppressedElementsIds': [1]}, {'made': [90]}, "aren't where"),
    ({'suppressedElementsIds': [1, 2]}, {'elements': [0, 90, 180, None]}, 'the pattern lists 2 and its elements show 1'),
    # Which half of the turn about the edge of a part ring isn't told by a copy that is missing.
    ({'suppressedElementsIds': [1, 2], 'totalAngle': fakes.param(math.pi), 'quantity': fakes.param(3)},
     {'made': [90]}, "aren't where"),
])
def test_suppressed_copies_that_the_faces_do_not_show_are_refused(changes, given, reason):
    row = turn_rows(changes, **given)
    assert row['kind'] == 'unsupported' and reason in row['reason'], row


@pytest.mark.parametrize('way', [1, -1])
@pytest.mark.parametrize('transforms', [None, [0, 180, -90, 360]], ids=['unread', 'turns'])
def test_a_part_turn_takes_its_direction_from_the_faces_not_the_transforms(way, transforms):
    elements = [NS(isSuppressed=False, faces=[]) for _ in range(4)]
    for element, angle in zip(elements, transforms or []):
        a = math.radians(angle)
        element.transform = fakes.matrix([[math.cos(a), -math.sin(a), 0, 0], [math.sin(a), math.cos(a), 0, 0],
                                          [0, 0, 1, 0]])
    edge_axis = obj('BRepEdge', geometry=obj('Line3D', startPoint=pt(0, 0, 0), endPoint=pt(0, 0, 1)))
    row = turn_rows({'axis': edge_axis, 'patternElements': elements},
                    made=[30 * way, 60 * way, 90 * way], angle=90)
    assert places(row['parameters']) == sorted(a * way % 360 for a in (30, 60, 90))


def test_faces_that_fit_two_directions_are_refused():
    # The seed is two faces, one the mirror of the other, so a copy either way has its faces in the
    # same places as one of the two.
    seed = [fakes.face('Plane', 1, about_z(a)) for a in (15, -15)]
    elements = [NS(isSuppressed=False, faces=[fakes.face('Plane', 1, about_z(a)) for a in (75, 45, -45, -75)])]
    row = turn_rows({'isSymmetric': False, 'patternElements': elements,
                     'inputEntities': [obj('ExtrudeFeature', name='Seed', faces=seed)]},
                    angle=60, quantity=2)
    assert row['kind'] == 'unsupported', row


def test_a_seed_on_the_axis_shows_no_direction():
    seed = [fakes.face('Plane', 1, (0, 0, 1))]
    elements = [NS(isSuppressed=False, faces=[fakes.face('Plane', 1, (0, 0, 1))]) for _ in range(4)]
    row = turn_rows({'isSymmetric': True, 'patternElements': elements,
                     'inputEntities': [obj('ExtrudeFeature', name='Seed', faces=seed)]}, angle=90, quantity=4)
    assert row['kind'] == 'unsupported' and 'more than one direction' in row['reason'], row


@pytest.mark.parametrize('changes, reason', [
    ({'isSymmetric': True}, 'circular pattern of components: symmetric distribution'),
    ({'suppressedElementsIds': [1]}, 'circular pattern of components: suppressed elements'),
])
def test_copies_of_components_stay_plain(changes, reason):
    occurrence = obj('Occurrence', name='Pin:1')
    row = turn_rows({**changes, 'inputEntities': [occurrence]})
    assert row['kind'] == 'unsupported' and reason in row['reason'], row


@pytest.mark.parametrize('hidden, names', [([], ['Body3', 'Body4', 'Body5']), ([2], ['Body3', '', 'Body5'])])
def test_a_body_pattern_names_its_copies_around_the_suppressed_ones(hidden, names):
    at = {'Body3': (0, 2, 0), 'Body4': (-2, 0, 0), 'Body5': (0, -2, 0)}
    made = [n for i, n in enumerate(at) if i + 1 not in hidden]
    source = body('Body2', (2, 0, 0))
    source.faces = [fakes.face('Plane', 1, (2, 0, 0))]
    new = [body(n, at[n]) for n in made]
    for one in new:
        c = one.physicalProperties.centerOfMass
        one.faces = [fakes.face('Plane', 1, (c.x, c.y, c.z))]
    component = Grows([source], new)
    feature = obj('CircularPatternFeature', inputEntities=[source], axis=AXIS, quantity=fakes.param(4),
                  totalAngle=fakes.param(2 * math.pi), suppressedElementsIds=hidden, patternElements=[],
                  parentComponent=component)
    step = Step(feature, 'Copies')
    design = fakes.fake_design([step])
    step.timeline = component.timeline = design.timeline
    row, = extract_timeline(design, Context())
    assert row['parameters']['body_names'] == names, row
    assert row['parameters'].get('skip', []) == [i + 1 for i in hidden]


def turned(angle, about=(0, 0)):
    """The rows of a turn about z through `about`, in degrees and cm."""
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    x, y = about
    return [[c, -s, 0, x - c * x + s * y], [s, c, 0, y - s * x - c * y], [0, 0, 1, 0]]


def slid(x, y=0, z=0):
    return [[1, 0, 0, x], [0, 1, 0, y], [0, 0, 1, z]]


SEED_FACES = (('Plane', 1.0, (2, 0, 1)), ('Plane', 0.5, (2.4, 0.3, 0.5)))


def instances(places):
    """Fusion's instances at these placements, with the faces of the seed there."""
    made = []
    for rows in places:
        at = fakes.matrix(rows)
        made.append(NS(isSuppressed=False, transform=at,
                       faces=[fakes.face(kind, area, moved(at, center)) for kind, area, center in SEED_FACES]))
    return made


def elsewhere(places):
    """Instances whose faces stand at these placements, and whose transform says something else."""
    made = instances(places)
    for element in made[1:]:
        element.transform = fakes.shift(7)
    return made


def on_path(curves, places, sketch=None, **changes):
    """The rows of a pattern along `curves` whose instances stand at `places`."""
    seed = obj('ExtrudeFeature', name='Seed', faces=[fakes.face(*face) for face in SEED_FACES])
    values = dict(inputEntities=[seed], path=[obj('PathEntity', entity=c) for c in curves], startPoint=fakes.param(0),
                  isOrientationAlongPath=False, isSymmetric=False, suppressedElementsIds=[], patternDistanceType=1,
                  quantity=fakes.param(len(places)), patternElements=instances(places))
    feature = obj('PathPatternFeature', **{**values, **changes})
    steps = [fakes.timeline_object(sketch, 'Path')] if sketch else []
    context = Context()
    rows = extract_timeline(fakes.fake_design([*steps, fakes.timeline_object(feature, 'Copies')]), context)
    jsonschema = pytest.importorskip('jsonschema')
    for row in rows:
        jsonschema.validate(row, {'$ref': '#/$defs/timelineItem', '$defs': SCHEMA['$defs']})
    return rows[len(steps):], context.warnings


def circle_sketch(radius=2.0):
    circle = obj('SketchCircle', token='ring', centerSketchPoint=fakes.sketch_point(0, 0, 'middle'), radius=radius,
                 isConstruction=False, worldGeometry=obj('Circle3D', center=pt(0, 0, 0), normal=pt(0, 0, 1), radius=radius))
    sketch = fakes.fake_sketch('path', circles=[circle])
    circle.parentSketch = sketch
    return sketch, circle


def corner_sketch():
    """A line of 3 cm along x, and then a quarter turn of 2 cm to the left."""
    ends = [fakes.sketch_point(*at, token) for at, token in (((0, 0), 'a'), ((3, 0), 'b'), ((5, 2), 'c'))]
    line = obj('SketchLine', token='line', startSketchPoint=ends[0], endSketchPoint=ends[1], isConstruction=False,
               worldGeometry=obj('Line3D', startPoint=pt(0, 0, 0), endPoint=pt(3, 0, 0)))
    arc = obj('SketchArc', token='arc', centerSketchPoint=fakes.sketch_point(3, 2, 'm'), startSketchPoint=ends[1],
              endSketchPoint=ends[2], radius=2.0, isConstruction=False, geometry=NS(normal=pt(0, 0, 1)),
              worldGeometry=obj('Arc3D', center=pt(3, 2, 0), normal=pt(0, 0, 1), startPoint=pt(3, 0, 0),
                                endPoint=pt(5, 2, 0)))
    sketch = fakes.fake_sketch('path', lines=[line], arcs=[arc])
    line.parentSketch = arc.parentSketch = sketch
    return sketch, [line, arc]


@pytest.mark.parametrize('way', [1, -1])
def test_copies_along_a_circle_are_solidcrafts_own_path_pattern(way):
    sketch, circle = circle_sketch()
    places = [slid(2 * math.cos(way * i * math.pi / 2) - 2, 2 * math.sin(way * i * math.pi / 2)) for i in range(3)]
    (row,), warnings = on_path([circle], places, sketch, distance=fakes.param(math.pi))
    assert (row['kind'], row['sketch'], row['path'], warnings) == ('path_pattern', 't1', ['c1'], [])
    params = row['parameters']
    assert params['spacing'] == pytest.approx(10 * math.pi)
    assert (params['count'], params['start'], params['orientation']) == (
        3, pytest.approx(0 if way > 0 else 40 * math.pi), 'identical')
    assert params['flip'] is (way < 0)
    assert 'join' not in params


@pytest.mark.parametrize('distance, gaps', [(4 * math.pi, 4), (3 * math.pi, 3)], ids=['whole circle', 'part of it'])
def test_an_extent_around_a_circle_follows_the_instances(distance, gaps):
    sketch, circle = circle_sketch()
    step = distance / gaps
    places = [slid(2 * math.cos(i * step / 2) - 2, 2 * math.sin(i * step / 2)) for i in range(4)]
    (row,), _ = on_path([circle], places, sketch, distance=fakes.param(distance), patternDistanceType=0)
    assert row['parameters']['spacing'] == pytest.approx(10 * step)


def test_copies_that_turn_with_the_path_are_placed_by_their_faces():
    sketch, circle = circle_sketch()
    elements = instances([turned(90 * i) for i in range(4)])
    for element in elements:  # Fusion's transform of a turned instance isn't where the copy is.
        element.transform = fakes.shift(7)
    (row,), _ = on_path([circle], [turned(90 * i) for i in range(4)], sketch, patternElements=elements,
                        distance=fakes.param(math.pi), isOrientationAlongPath=True)
    assert (row['kind'], row['parameters']['orientation']) == ('path_pattern', 'path')


def test_a_path_of_two_pieces_is_measured_through_both():
    sketch, curves = corner_sketch()
    # 2 cm and 4 cm along: the first copy is on the line, the second one 1 cm into the arc.
    places = [slid(0), slid(2), slid(3 + 2 * math.sin(0.5), 2 - 2 * math.cos(0.5))]
    (row,), _ = on_path(curves, places, sketch, distance=fakes.param(2))
    assert (row['path'], row['parameters']['spacing'], row['parameters']['start']) == (['l1', 'a1'], 20, 0)


def test_a_symmetric_path_pattern_is_one_each_way():
    sketch, curves = corner_sketch()
    places = [slid(0), slid(1), slid(-1)]
    part = 2 / (3 + math.pi)
    rows, _ = on_path(curves, places, sketch, distance=fakes.param(1), isSymmetric=True, startPoint=fakes.param(part))
    ahead, behind = [row['parameters'] for row in rows]
    assert [p['name'] for p in (ahead, behind)] == ['Copies', 'Copies (opposite)']
    assert [p['count'] for p in (ahead, behind)] == [2, 2]
    assert ahead['flip'] is not behind['flip']
    assert ahead['start'] + behind['start'] == pytest.approx(10 * (3 + math.pi))


def quarter_edge():
    """A model edge that is an exact quarter circle about the origin, as a rational curve."""
    return obj('BRepEdge', geometry=fakes.nurbs(
        controlPoints=[pt(2, 0, 0), pt(2, 2, 0), pt(0, 2, 0)], degree=2, knots=[0, 0, 0, 1, 1, 1], isRational=True,
        isPeriodic=False, weights=[1, math.sqrt(0.5), 1]))


def test_each_copy_along_another_curve_is_a_step_of_its_own():
    angles = [0, 30, 60]
    places = [slid(*(b - a for a, b in zip(about_z(0), about_z(angle)))) for angle in angles]
    (one, two), warnings = on_path([quarter_edge()], places, distance=fakes.param(math.pi / 3))
    assert [one['kind'], two['kind']] == ['rectangular_pattern'] * 2
    assert [one['name'], two['name']] == ['Copies', 'Copies (copy 2)']
    for row, place in zip((one, two), places[1:]):
        params = row['parameters']
        assert params['count1'] == 2
        assert [params['spacing1'] * v for v in params['dir1']] == pytest.approx([10 * r[3] for r in place], abs=1e-6)
    assert any('a step of its own' in warning for warning in warnings)


def test_each_turned_copy_along_another_curve_is_a_turn():
    rows, _ = on_path([quarter_edge()], [turned(a) for a in (0, 30, 60)], distance=fakes.param(math.pi / 3),
                      isOrientationAlongPath=True)
    assert [row['kind'] for row in rows] == ['circular_pattern'] * 2
    assert [row['parameters']['angle'] for row in rows] == pytest.approx([30, 60])
    for row in rows:
        axis, z = row['parameters']['axis'], row['parameters']['axis']['dir'][2]
        assert abs(z) == pytest.approx(1) and axis['origin'] == pytest.approx([0, 0, 0], abs=1e-6)


@pytest.mark.parametrize('changes, places, reason', [
    ({'patternElements': elsewhere([slid(0), slid(2), slid(4)])}, None, "aren't where the length along the path puts them"),
    ({'distance': fakes.param(4), 'patternElements': elsewhere([slid(0)] * 3)}, None, 'run past the end of the path'),
    ({'startPoint': None}, None, "doesn't give where on the path"),
    ({'startPoint': fakes.param(3)}, None, "isn't a share of the path's length"),
    ({'isOrientationAlongPath': None}, None, "doesn't say whether the copies turn"),
    ({'patternElements': None}, None, "doesn't give the positions"),
    ({'suppressedElementsIds': ['1']}, None, "don't show exactly 1 of the copies missing"),
    ({'suppressedElementsIds': ['1', '2'], 'quantity': fakes.param(3)}, [slid(0)], 'every copy is suppressed'),
])
def test_an_unproven_path_pattern_is_refused(changes, places, reason):
    sketch, curves = corner_sketch()
    right = [slid(0), slid(2), slid(3 + 2 * math.sin(0.5), 2 - 2 * math.cos(0.5))]
    (row,), _ = on_path(curves, places or right, sketch, **{'distance': fakes.param(2), **changes})
    assert row['kind'] == 'unsupported' and reason in row['reason'], row


@pytest.mark.parametrize('listed', [True, False], ids=['listed', 'only shown by the elements'])
def test_a_suppressed_copy_on_a_path_is_left_out(listed):
    sketch, circle = circle_sketch()
    elements = instances([turned(90 * i) for i in range(3)])
    elements[1].isSuppressed, elements[1].faces = True, []
    (row,), warnings = on_path([circle], [turned(90 * i) for i in range(3)], sketch, patternElements=elements,
                               distance=fakes.param(math.pi), isOrientationAlongPath=True,
                               suppressedElementsIds=['2'] if listed else [])
    assert row['kind'] == 'circular_pattern' and row['parameters']['angle'] == pytest.approx(180)
    assert any("can't skip copies along a path" in warning for warning in warnings)


def test_a_suppressed_copy_on_a_straight_path_is_left_out():
    elements = instances([slid(0), slid(1), slid(2)])
    elements[1].isSuppressed, elements[1].faces = True, []
    (row,), _ = on_path([edge((0, 0, 0), (5, 0, 0))], [slid(0), slid(1), slid(2)], patternElements=elements,
                        distance=fakes.param(1), suppressedElementsIds=['2'])
    params = row['parameters']
    assert (row['kind'], params['count1'], params['spacing1']) == ('rectangular_pattern', 2, pytest.approx(20))
    assert params['dir1'] == pytest.approx([1, 0, 0])


def test_the_two_counts_of_suppressed_copies_have_to_agree():
    sketch, curves = corner_sketch()
    elements = instances([slid(0), slid(1), slid(2)])
    elements[1].isSuppressed, elements[1].faces = True, []
    (row,), _ = on_path(curves, [slid(0)] * 3, sketch, patternElements=elements, distance=fakes.param(1),
                        suppressedElementsIds=['1', '2'])
    assert 'the pattern lists 2 and its elements show 1' in row['reason']


def test_a_turned_copy_on_a_corner_of_the_path_stands_where_fusion_put_it():
    lines = [edge((0, 0, 0), (2, 0, 0)), edge((2, 0, 0), (2, 4, 0))]
    places = [slid(0), slid(2), turned(90, (0, 2))]
    changes = dict(distance=fakes.param(2), isOrientationAlongPath=True)
    rows, _ = on_path(lines, places, **changes)
    assert [row['kind'] for row in rows] == ['rectangular_pattern', 'circular_pattern']
    (row,), _ = on_path(lines, places, patternElements=elsewhere(places), **changes)
    assert 'on a corner of the path' in row['reason']


def test_copies_turn_about_the_point_of_the_path_nearest_to_the_original():
    """Measured in Fusion: an arc of radius 5 from (1, 1) about (1, 6), and an original 0.05 off the start."""
    arc = obj('SketchArc', worldGeometry=obj('Arc3D', center=pt(1, 6, 0), normal=pt(0, 0, 1), startPoint=pt(1, 1, 0),
                                             endPoint=pt(6, 6, 0)))
    near, places = 0.0099996667, [slid(0)]
    pivot = (1 + 5 * math.sin(near), 6 - 5 * math.cos(near))
    for i in (1, 2, 3):
        turn, move = turned(math.degrees(0.2 * i - near), pivot), (5 * math.sin(0.2 * i), 5 - 5 * math.cos(0.2 * i))
        places.append([[*row[:3], row[3] + step] for row, step in zip(turn, (*move, 0))])
    assert [places[1][0][3], places[1][1][3]] == pytest.approx([1.201149, -0.080634], abs=1e-6)  # Fusion's numbers
    rows, _ = on_path([arc], places, distance=fakes.param(3), patternDistanceType=0, isOrientationAlongPath=True)
    assert [row['kind'] for row in rows] == ['circular_pattern'] * 3
    assert [row['parameters']['angle'] for row in rows] == pytest.approx(
        [math.degrees(0.2 * i - near) for i in (1, 2, 3)])


@pytest.mark.parametrize('mode, distance, count, step', [(0, 3, 5, 0.5), (0, 3, 4, 2 / 3), (1, 0.8, 5, 3.2)])
def test_a_symmetric_pattern_from_the_middle_of_a_line_is_measured_from_its_beginning(mode, distance, count, step):
    """Measured in Fusion on a line of 8 cm: the distance counts from the line's beginning, not from the original."""
    places = [slid(((i + 1) // 2 if i % 2 else -(i // 2)) * step) for i in range(count)]
    rows, _ = on_path([edge((1, 1, 0), (9, 1, 0))], places, distance=fakes.param(distance), patternDistanceType=mode,
                      startPoint=fakes.param(0.5), isSymmetric=True)
    assert [row['kind'] for row in rows] == ['rectangular_pattern'] * 2, rows
    assert [row['parameters']['spacing1'] for row in rows] == pytest.approx([10 * step] * 2)
    assert sum(row['parameters']['count1'] - 1 for row in rows) == count - 1


def test_a_pattern_that_starts_along_a_line_ends_where_its_distance_does():
    """Measured in Fusion: from a quarter of 8 cm to 3 cm, four instances stand 1/3 cm apart."""
    (row,), _ = on_path([edge((1, 1, 0), (9, 1, 0))], [slid(i / 3) for i in range(4)], distance=fakes.param(3),
                        patternDistanceType=0, startPoint=fakes.param(0.25))
    assert (row['kind'], row['parameters']['extent1']) == ('rectangular_pattern', pytest.approx(10))


def test_a_grid_that_is_symmetric_both_ways_is_one_centered_pattern():
    grid = [(3 * i, 2 * j) for i in (0, 1, -1) for j in (0, 1, -1, 2)]
    row, = export(row_of(shifts(*grid), directionOneEntity=X_EDGE, distanceOne=fakes.param(3), quantityTwo=fakes.param(4),
                         directionTwoEntity=edge((0, 0, 0), (0, 5, 0)), distanceTwo=fakes.param(2),
                         isSymmetricInDirectionOne=True, isSymmetricInDirectionTwo=True))
    params = row['parameters']
    assert (params['alignment'], params['alignment2']) == ('center', 'center')
    assert (params['count1'], params['spacing1'], params['count2'], params['spacing2']) == (3, 30, 4, 20)
    assert (params['reversed'], params['reversed2']) == (False, False)


def row_seed(x=0, y=0):
    return fakes.face('Plane', 1, (x, y, 0))


def skipped_rows(made, seed=None, **changes):
    """The rows of a pattern of a boss at the origin. `made` holds where the part has a new face after it."""
    seed = seed or row_seed()
    component = PartFaces([seed], [row_seed(*at) for at in made])
    values = dict(inputEntities=[obj('ExtrudeFeature', name='Seed', faces=[seed])], patternDistanceType=1,
                  suppressedElementsIds=[], patternElements=[], parentComponent=component)
    step = Step(obj('RectangularPatternFeature', **{**values, **changes}), 'Copies')
    design = fakes.fake_design([step])
    step.timeline = component.timeline = design.timeline
    rows = extract_timeline(design, Context())
    jsonschema = pytest.importorskip('jsonschema')
    for row in rows:
        jsonschema.validate(row, {'$ref': '#/$defs/timelineItem', '$defs': SCHEMA['$defs']})
    return rows


GRID = dict(quantityOne=fakes.param(3), distanceOne=fakes.param(3), directionOneEntity=X_EDGE,
            quantityTwo=fakes.param(4), distanceTwo=fakes.param(2), directionTwoEntity=edge((0, 0, 0), (0, 5, 0)))
# The first number is the step along direction one. Numbered column by column, these would be 8 and 3.
GONE = [(1, 2), (2, 0)]


@pytest.mark.parametrize('mode, one, two', [(1, 3, 2), (0, 6, 6)], ids=['spacing', 'extent'])
@pytest.mark.parametrize('listed', [False, True], ids=['faces of the part', 'elements'])
def test_suppressed_elements_of_a_grid_are_numbered_as_solidcraft_does(mode, one, two, listed):
    every = [(i, j) for j in range(4) for i in range(3)]  # not in SolidCraft's order
    made = [(3 * i, 2 * j) for i, j in every if (i, j) not in GONE and (i, j) != (0, 0)]
    changes = dict(GRID, patternDistanceType=mode, distanceOne=fakes.param(one), distanceTwo=fakes.param(two),
                   suppressedElementsIds=['a', 'b'])
    if listed:
        changes['patternElements'] = [
            NS(isSuppressed=at in GONE, transform=fakes.shift(3 * at[0], 2 * at[1]),
               faces=[] if at in GONE else [row_seed(3 * at[0], 2 * at[1])]) for at in every]
    row, = skipped_rows(made, **changes)
    assert row['kind'] == 'rectangular_pattern', row
    params = row['parameters']
    assert (params['count1'], params['count2'], params['skip']) == (3, 4, [7, 9])
    # The same places, worked out from SolidCraft's rule: the original is 1, and direction two runs first.
    left = [(i, j) for number, (i, j) in enumerate(((i, j) for i in range(3) for j in range(4)), 1)
            if number not in params['skip']]
    assert sorted((3 * i, 2 * j) for i, j in left) == sorted([(0, 0), *made])


def test_the_skipped_copies_of_an_edge_pattern_follow_the_way_it_runs():
    row, = skipped_rows([(-2, 0), (-6, 0)], directionOneEntity=X_EDGE, quantityOne=fakes.param(4),
                        distanceOne=fakes.param(2), suppressedElementsIds=[1])
    assert (row['parameters']['dir1'], row['parameters']['skip']) == ([-1, 0, 0], [3])


def test_each_half_of_a_symmetric_pattern_skips_its_own_copies():
    rows = skipped_rows([(2, 0), (4, 0), (-2, 0)], directionOneEntity=X_EDGE, quantityOne=fakes.param(5),
                        distanceOne=fakes.param(2), isSymmetricInDirectionOne=True, suppressedElementsIds=[1])
    placed = [(row['parameters']['dir1'], row['parameters'].get('skip')) for row in rows]
    assert sorted(placed) == [([-1, 0, 0], [3]), ([1, 0, 0], None)]


@pytest.mark.parametrize('way', [1, -1])
def test_a_half_without_any_copy_left_is_not_written(way):
    row, = skipped_rows([(2 * way, 0)], directionOneEntity=X_EDGE, quantityOne=fakes.param(3),
                        distanceOne=fakes.param(2), isSymmetricInDirectionOne=True, suppressedElementsIds=[1])
    params = row['parameters']
    assert (params['dir1'], params['count1'], params['name']) == ([way, 0, 0], 2, 'Copies')
    assert 'skip' not in params


def test_the_skipped_copies_of_a_centered_grid_are_numbered_from_the_middle():
    every = [(i, j) for i in (0, 1, -1) for j in (0, 1, -1, 2)]  # SolidCraft's order when centered
    gone = [(1, -1), (-1, 0)]
    row, = skipped_rows([(3 * i, 2 * j) for i, j in every if (i, j) not in gone and (i, j) != (0, 0)],
                        **dict(GRID, isSymmetricInDirectionOne=True, isSymmetricInDirectionTwo=True,
                               suppressedElementsIds=['a', 'b']))
    params = row['parameters']
    assert (params['alignment'], params['alignment2']) == ('center', 'center')
    assert params['skip'] == [every.index(at) + 1 for at in gone] == [7, 9]


@pytest.mark.parametrize('made, changes, reason', [
    ([], {}, "doesn't give the faces that show"),
    ([(2, 0), (4, 0), (6, 0)], {}, "aren't where"),                      # none is missing
    ([(2, 0)], {}, "aren't where"),                                      # two are missing
    ([(2, 0), (5, 0)], {}, "aren't where"),                              # one stands elsewhere
    ([(2, 0), (6, 0)], {'patternElements': [NS(isSuppressed=True, faces=[])] * 2}, 'lists 1 and its elements show 2'),
    ([(2, 0), (6, 0)], {'patternElements': [NS(isSuppressed=False, transform=fakes.shift(x), faces=[row_seed(x)])
                                            for x in (0, 2, 6)][:2]
                        + [NS(isSuppressed=True, transform=fakes.shift(4), faces=[])]}, "don't agree"),
])
def test_suppressed_elements_that_the_faces_do_not_show_are_refused(made, changes, reason):
    row, = skipped_rows(made, **{**dict(directionOneEntity=X_EDGE, quantityOne=fakes.param(4),
                                        distanceOne=fakes.param(2), suppressedElementsIds=[1]), **changes})
    assert row['kind'] == 'unsupported' and reason in row['reason'], row
    assert 'suppressed elements' in row['reason']


def test_a_row_of_bodies_names_its_copies_around_the_skipped_one():
    def there(name, x):
        one = body(name, (x, 0, 0))
        one.faces = [row_seed(x)]
        return one
    feature = dict(patternDistanceType=1, quantityOne=fakes.param(4), distanceOne=fakes.param(2),
                   directionOneEntity=X_EDGE, patternElements=[])
    source = there('Body1', 0)
    component = Grows([source], [there('Body5', 6), there('Body3', 2)])
    step = Step(obj('RectangularPatternFeature', inputEntities=[source], suppressedElementsIds=[2],
                    parentComponent=component, **feature), 'Copies')
    design = fakes.fake_design([step])
    step.timeline = component.timeline = design.timeline
    row, = extract_timeline(design, Context())
    assert (row['parameters']['skip'], row['parameters']['body_names']) == ([3], ['Body3', '', 'Body5'])


def sized(value, text):
    return NS(value=value, expression=text)


@pytest.mark.parametrize('mode, distance, stated', [
    (1, 2, {'parameters.count': 'copies', 'parameters.spacing': 'gap'}),
    (0, 4, {'parameters.spacing': '(gap) / 2'})], ids=['spacing', 'extent'])
def test_a_path_pattern_keeps_its_formulas(mode, distance, stated):
    sketch, curves = corner_sketch()
    places = [slid(0), slid(2), slid(3 + 2 * math.sin(0.5), 2 - 2 * math.cos(0.5))]
    (row,), warnings = on_path(curves, places, sketch, patternDistanceType=mode, distance=sized(distance, 'gap'),
                               quantity=sized(3, 'copies'))
    assert formulas.state([row])[0]['formulas'] == stated
    # An extent leaves its spacing to the number of copies.
    assert any('its number of copies follows a formula' in text for text in warnings) is (mode == 0)


def test_suppressed_copies_hold_for_one_number_of_copies():
    every = [(i, j) for j in range(4) for i in range(3)]
    made = [(3 * i, 2 * j) for i, j in every if (i, j) not in GONE and (i, j) != (0, 0)]
    row, = skipped_rows(made, **dict(GRID, quantityOne=sized(3, 'n'), distanceOne=sized(3, 'gap'),
                                     suppressedElementsIds=['a', 'b']))
    assert formulas.state([row])[0]['formulas'] == {'parameters.spacing1': 'gap'}


@pytest.mark.parametrize('mode', [0, 1])
def test_a_readable_direction_with_one_instance_and_no_length_is_left_out(mode):
    # SolidCraft refuses a direction without a length, also when it has only one instance.
    row, = export(row_of(shifts((0, 0), (0, 2), (0, 4)), quantityOne=fakes.param(1), quantityTwo=fakes.param(3),
                         distanceOne=fakes.param(0), distanceTwo=fakes.param(2 if mode else 4), patternDistanceType=mode,
                         directionOneEntity=X_EDGE, directionTwoEntity=edge((0, 0, 0), (0, 5, 0))))
    params = row['parameters']
    assert (params['dir1'], params['count1'], params['spacing1' if mode else 'extent1']) == ([0, 1, 0], 3, 20 if mode else 40)
    assert 'dir2' not in params


def moves_row(made, move=None, *, ctx=None, kind='RectangularPatternFeature', **changes):
    """The row for a pattern of a step that moved the body `Pan`."""
    source = body('Pan', (0, 0, 0))
    component = Grows([source], made)
    move = move or obj('MoveFeature', name='Move1', isCopy=False, inputEntities=[source])
    values = dict(inputEntities=[move], directionOneEntity=X_EDGE,
                  parentComponent=component, suppressedElementsIds=[])
    feature = row_of(shifts((0, 0), (2, 0), (4, 0)), **{**values, **changes})
    feature.objectType = 'adsk::fusion::' + kind
    step = Step(feature, 'Copies')
    design = fakes.fake_design([step])
    step.timeline = component.timeline = design.timeline
    row, = extract_timeline(design, ctx if ctx is not None else Context())
    assert design.timeline.markerPosition == 1
    jsonschema = pytest.importorskip('jsonschema')
    jsonschema.validate(row, {'$ref': '#/$defs/timelineItem', '$defs': SCHEMA['$defs']})
    return row


def test_a_pattern_of_a_move_copies_the_body_it_moved():
    params = moves_row([body('Right pan', (2, 0, 0)), body('Third', (4, 0, 0))])['parameters']
    assert (params['bodies'], params['join'], params['body_names']) == (['Pan'], False, ['Right pan', 'Third'])
    assert 'features' not in params


def test_the_moved_body_is_also_found_when_fusion_does_not_give_what_the_move_takes():
    move = obj('MoveFeature', name='Move1', isCopy=False, inputEntities=[], bodies=[body('Pan', (0, 0, 0))])
    assert moves_row([body('A', (2, 0, 0)), body('B', (4, 0, 0))], move)['parameters']['bodies'] == ['Pan']


def test_a_pattern_of_a_move_that_made_no_body_is_refused():
    row = moves_row([])
    assert row['kind'] == 'unsupported' and 'Fusion made no new body for it' in row['reason']


NO_MOVE_COPIES = 'RectangularPatternFeature Copies: it repeats a move, and Fusion made no new body for it'


def translating_move(transform=None, **changes):
    values = dict(name='Move1', isCopy=False, inputEntities=[body('Pan', (0, 0, 0))],
                  definition=NS(transform=transform if transform is not None else fakes.shift(0.5)))
    return obj('MoveFeature', **{**values, **changes})


@pytest.mark.parametrize('translation, count1, further', [
    ((0.5, 0, 0), 3, [40, 0, 0]),
    ((0, 2, 0), 2, [0, 100, 0]),
])
def test_a_rectangular_pattern_repeats_a_translation_only_in_a_trial(translation, count1, further):
    # The API uses cm: +5 mm or +20 mm, 20 mm spacing along x, and 3 at zero in direction two.
    # The body of a Move can also have come from a paste; its name still selects the same body.
    move = translating_move(fakes.shift(*translation))
    values = dict(quantityOne=fakes.param(count1), quantityTwo=fakes.param(3),
                  distanceOne=fakes.param(2), distanceTwo=fakes.param(0), directionTwoEntity=None)
    first = Context()
    if translation[1]:
        first.body_copies = 'same component'
    row = moves_row([], move, ctx=first, **values)
    assert row['kind'] == 'unsupported' and row['reason'] == NO_MOVE_COPIES
    assert first.tried == ['Copies']
    assert not any('most likely reading is used' in warning for warning in first.warnings)
    trial = Context()
    trial.trying = True
    trial.body_copies = first.body_copies
    row = moves_row([], move, ctx=trial, **values)
    assert row == dict(id='t1', name='Copies', kind='move', suppressed=False, bodies=['Pan'],
                       matrix=[[1, 0, 0, further[0]], [0, 1, 0, further[1]], [0, 0, 1, further[2]], [0, 0, 0, 1]])
    assert trial.tried == ['Copies']
    assert any('most likely reading is used' in warning for warning in trial.warnings)


def test_a_repeated_move_is_known_from_its_own_step():
    # With the marker behind a Move, Fusion gives the bodies it moved, but not what it took.
    values = dict(quantityOne=fakes.param(3), quantityTwo=fakes.param(3), distanceOne=fakes.param(2),
                  distanceTwo=fakes.param(0), directionTwoEntity=None)
    move = translating_move(fakes.shift(0.5))
    ctx = Context()
    ctx.trying = True
    read = extract_move(move, 't0', 'Move1', False, ctx)
    move.bodies, move.inputEntities = move.inputEntities, None
    row = moves_row([], move, ctx=ctx, **values)
    assert row['kind'] == 'move' and row['bodies'] == ['Pan'] and row['matrix'][0] == [1, 0, 0, 40]
    assert read['matrix'][0] == [1, 0, 0, 5]  # the Move's own step stays as it is
    fresh = Context()
    fresh.trying = True
    assert moves_row([], move, ctx=fresh, **values)['kind'] == 'unsupported'


@pytest.mark.parametrize('transform', [QUARTER, Refused(), fakes.matrix([[2, 0, 0, 0.5], [0, 1, 0, 0], [0, 0, 1, 0]])],
                         ids=['turn', 'unreadable', 'not rigid'])
def test_a_move_that_is_not_a_readable_translation_is_not_tried(transform):
    ctx = Context()
    ctx.trying = True
    row = moves_row([], translating_move(transform), ctx=ctx)
    assert row['reason'] == NO_MOVE_COPIES
    assert ctx.tried == []


@pytest.mark.parametrize('changes', [
    {'suppressedElementsIds': ['one']},
    {'suppressedElements': ['one']},
    {'patternElements': [NS(isSuppressed=True, transform=fakes.shift(2))]},
    {'patternElements': Refused()},
    {'patternElements': [NS(isSuppressed=Refused())]},
    {'suppressedElementsIds': Refused()},
    {'quantityOne': Refused()},
    {'quantityTwo': Refused()},
    {'quantityOne': fakes.param(0)},
    {'quantityTwo': fakes.param(1.5)},
    {'quantityTwo': None},
])
def test_an_unreadable_count_or_suppressed_instance_keeps_the_move_refusal(changes):
    ctx = Context()
    ctx.trying = True
    row = moves_row([], translating_move(), ctx=ctx, **changes)
    assert row['kind'] == 'unsupported' and row['reason'] == NO_MOVE_COPIES
    assert ctx.tried == []


@pytest.mark.parametrize('seeds', [
    [translating_move(), translating_move(name='Move2')],
    [translating_move(), obj('ExtrudeFeature', name='Seed')],
    [translating_move(isCopy=True)],
    [translating_move(isSuppressed=True)],
])
def test_several_steps_or_a_copy_keep_the_move_refusal(seeds):
    ctx = Context()
    ctx.trying = True
    row = moves_row([], ctx=ctx, inputEntities=seeds)
    assert row['reason'] == NO_MOVE_COPIES
    assert ctx.tried == []


def test_a_trial_keeps_a_pattern_of_new_bodies_as_a_pattern():
    ctx = Context()
    ctx.trying = True
    row = moves_row([body('A', (2, 0, 0)), body('B', (4, 0, 0))], translating_move(), ctx=ctx)
    assert row['kind'] == 'rectangular_pattern'
    assert row['parameters']['body_names'] == ['A', 'B']
    assert ctx.tried == []


def test_new_bodies_keep_an_existing_direction_refusal():
    row = moves_row([body('A', (2, 0, 0))], translating_move(), distanceOne=None)
    assert row['reason'] == 'RectangularPatternFeature Copies: rectangular pattern missing distance One'


@pytest.mark.parametrize('kind, values', [
    ('CircularPatternFeature', dict(axis=AXIS, quantity=fakes.param(3), totalAngle=fakes.param(math.pi))),
    ('PathPatternFeature', dict(path=[NS(entity=X_EDGE)], quantity=fakes.param(3), distance=fakes.param(2))),
])
def test_unmeasured_pattern_kinds_of_a_move_stay_refused(kind, values):
    ctx = Context()
    ctx.trying = True
    row = moves_row([], translating_move(), ctx=ctx, kind=kind, **values)
    assert row['kind'] == 'unsupported'
    assert row['reason'] == kind + ' Copies: it repeats a move, and Fusion made no new body for it'
    assert ctx.tried == []


def test_a_pattern_of_a_move_of_faces_stays_one_of_the_step():
    move = obj('MoveFeature', name='Move1', isCopy=False, inputEntities=[obj('BRepFace')])
    row, = export(row_of(shifts((0, 0), (2, 0), (4, 0)), inputEntities=[move], directionOneEntity=X_EDGE))
    assert row['parameters']['features'] == ['Move1']


def picked_face(body=None, center=(1, 1, .5)):
    """A measured flat face with a 2 cm square boundary and an interior API point."""
    component = obj('Component', bRepBodies=[])
    body = body or obj('BRepBody', name='Body1', isSolid=True, parentComponent=component, faces=[])
    component = body.parentComponent
    x, y, z = center
    corners = [(x-1, y-1, z), (x+1, y-1, z), (x+1, y+1, z), (x-1, y+1, z)]
    edges = [obj('BRepEdge', evaluator=NS(getParameterExtents=lambda: (True, 0, 1),
                getStrokes=lambda low, high, tolerance, a=a, b=b: (True, [pt(*a), pt(*b)])))
             for a, b in zip(corners, corners[1:] + corners[:1])]
    face = fakes.face('Plane', 4, center)
    face.body, face.edges, face.pointOnFace = body, edges, pt(*center)
    face.evaluator = NS(getParameterAtPoint=lambda p: (True, p), isParameterOnFace=lambda p: True)
    body.faces.append(face)
    component.bRepBodies = [body]
    return face


def export_faces(*features, trying=False):
    """A named stock body whose earlier extrude lists none of the selected faces."""
    pattern = features[-1]
    body = pattern.inputEntities[0].body
    sketch = fakes.box_sketch()
    sketch.name = 'Sketch1'
    seed = obj('ExtrudeFeature', name='Stock', profile=fakes.profile_for(sketch), operation=3,
               hasTwoExtents=False, taperAngle=fakes.param(0), bodies=[body], faces=[],
               extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(2)))
    return export(sketch, seed, *features, trying=trying)[2:]


@pytest.mark.parametrize('circular', [False, True])
def test_native_face_trial_from_a_body_without_a_maker(circular):
    face = picked_face()
    pattern = (ring_of(None, math.pi, axis=AXIS) if circular else row_of(None, directionOneEntity=X_EDGE))
    pattern.inputEntities, pattern.parentComponent = [face], face.body.parentComponent
    row, = export_faces(pattern, trying=True)
    assert row['kind'] == ('circular_pattern' if circular else 'rectangular_pattern'), row
    assert row['parameters']['faces'] == [{'body': 'Body1', 'point': [10, 10, 5]}]
    assert row['parameters']['body'] == 'Body1'
    assert 'features' not in row['parameters'] and 'bodies' not in row['parameters']
    if circular:
        assert row['parameters']['count'] == 3 and row['parameters']['angle'] == 180
        assert row['parameters']['axis'] == {'origin': [0, 0, 0], 'dir': [0, 0, 1]}
    else:
        assert row['parameters']['count1'] == 3 and row['parameters']['spacing1'] == 20


@pytest.mark.parametrize('source_kind', ['BaseFeature', 'ThreadFeature', 'HoleFeature'])
def test_native_face_trial_after_a_maker_that_cannot_be_repeated(source_kind):
    from extract import features
    from extract.model import _face_seeds
    face, ctx = picked_face(), Context()
    ctx.trying, ctx.place = True, 2
    source = obj(source_kind, name='Seed', faces=[face])
    pattern = row_of(None, inputEntities=[face], directionOneEntity=X_EDGE,
                     parentComponent=face.body.parentComponent)
    sources = _face_seeds(None, NS(name='Copies'), 0, pattern,
        [(NS(entity=source), source, {'name': 'Seed', 'kind': 'unsupported'})], False,
        tries=lambda why: ctx.tries('Copies', why), ctx=ctx)
    row = features.extract_rectangular_pattern(pattern, 't3', 'Copies', False, ctx, sources)
    features.settle_pattern(pattern, row, row.pop('_pattern'))
    assert row['kind'] == 'rectangular_pattern', row
    assert row['parameters']['faces'][0]['point'] == [10, 10, 5]


def test_native_face_reading_follows_the_older_whole_feature_reading():
    face = picked_face()
    row = export_faces(hole([face]), row_of(IN_A_ROW, inputEntities=[face], directionOneEntity=X_EDGE,
                 parentComponent=face.body.parentComponent), trying=True)[-1]
    assert row['parameters']['features'] == ['Hole1']
    assert row['other_ways'][0]['steps'][0]['parameters']['faces'] == [
        {'body': 'Body1', 'point': [10, 10, 5]}]


def test_native_face_trial_replaces_a_failed_instance_proof():
    face = picked_face()
    row = export_faces(hole([face]), row_of(None, inputEntities=[face], directionOneEntity=X_EDGE,
                 parentComponent=face.body.parentComponent), trying=True)[-1]
    assert row['kind'] == 'rectangular_pattern' and 'faces' in row['parameters'], row


@pytest.mark.parametrize('change', ['second body', 'other component', 'edge point', 'unmeasurable edge'])
def test_native_face_trial_keeps_unreadable_or_foreign_selections_refused(change):
    face = picked_face()
    faces = [face]
    if change == 'second body':
        other = picked_face()
        # Even identical names do not make two bodies the same body.
        other.body.parentComponent = face.body.parentComponent
        faces.append(other)
    elif change == 'other component':
        pass
    elif change == 'edge point':
        face.pointOnFace = pt(0, 0, .5)
    else:
        face.edges[0].evaluator.getStrokes = lambda *args: (False, [])
    component = obj('Component') if change == 'other component' else face.body.parentComponent
    row, = export_faces(row_of(None, inputEntities=faces, directionOneEntity=X_EDGE,
                        parentComponent=component), trying=True)
    assert row['kind'] == 'unsupported', row


def test_a_suppressed_face_pattern_is_never_tried():
    face = picked_face()
    ctx = Context()
    ctx.trying = True
    pattern = row_of(None, inputEntities=[face], directionOneEntity=X_EDGE,
                     parentComponent=face.body.parentComponent)
    design = fakes.fake_design([fakes.timeline_object(pattern, 'Copies', True)])
    design.allComponents[0].entityToken = face.body.parentComponent.entityToken
    row, = extract_timeline(design, ctx)
    assert row['kind'] == 'unsupported' and row['suppressed']
    assert 'pattern face selections are not supported' in row['reason']
    assert ctx.tried == []


def test_native_face_first_reading_still_refuses_without_a_maker():
    face = picked_face()
    row, = export_faces(row_of(None, inputEntities=[face], directionOneEntity=X_EDGE,
                                  parentComponent=face.body.parentComponent))
    why = row['reason']
    assert why.endswith("pattern of faces: no earlier feature in this component made all the selected faces, "
                   "and the first reading doesn't repeat faces on their own; without a maker: 1 of 1 (Plane)")


def test_direct_pattern_reader_can_try_a_face_only_selection():
    from extract import features
    face, ctx = picked_face(), Context()
    ctx.trying = True
    pattern = row_of(None, inputEntities=[face], directionOneEntity=X_EDGE,
                     parentComponent=face.body.parentComponent)
    row = features.extract_rectangular_pattern(pattern, 't1', 'Copies', False, ctx)
    features.settle_pattern(pattern, row, row.pop('_pattern'))
    assert row['parameters']['faces'] == [{'body': 'Body1', 'point': [10, 10, 5]}]
    assert 'pattern face selections are not supported' in ctx.warnings[0]


@pytest.mark.parametrize('circular', [False, True])
def test_native_face_trial_reuses_suppressed_copy_numbers(circular):
    face = picked_face(center=(2, 0, 0))
    if circular:
        pattern = ring_of([SEED, QUARTER, HALF], math.pi, axis=NO_ORIGIN)
        # A known axis through x = 3 gives the existing turn candidates.
        pattern.axis = obj('ConstructionAxis', geometry=NS(origin=pt(3, 0, 0), direction=pt(0, 0, 1)))
    else:
        pattern = row_of(shifts((0, 0), (2, 0), (4, 0)), directionOneEntity=X_EDGE)
    pattern.inputEntities, pattern.parentComponent = [face], face.body.parentComponent
    pattern.suppressedElementsIds = [10]
    for i, element in enumerate(pattern.patternElements):
        element.isSuppressed = i == 1
        element.faces = [fakes.face('Plane', 4, moved(element.transform, (2, 0, 0)))]
    row, = export_faces(pattern, trying=True)
    assert row['kind'] == ('circular_pattern' if circular else 'rectangular_pattern'), row
    assert row['parameters']['skip'] == [2]
    assert row['parameters']['faces'][0]['point'] == [20, 0, 0]


def test_native_face_trial_reuses_the_two_halves_of_a_symmetric_row():
    face = picked_face()
    rows = export_faces(row_of(shifts((0, 0), (2, 0), (4, 0), (-2, 0), (-4, 0)), inputEntities=[face],
                         directionOneEntity=X_EDGE, quantityOne=fakes.param(5),
                         isSymmetricInDirectionOne=True, parentComponent=face.body.parentComponent), trying=True)
    assert len(rows) == 2
    assert [row['parameters']['dir1'] for row in rows] == [[1, 0, 0], [-1, 0, 0]]
    assert all(row['parameters']['count1'] == 3 and row['parameters']['spacing1'] == 20 for row in rows)
    assert all(row['parameters']['faces'] == [{'body': 'Body1', 'point': [10, 10, 5]}] for row in rows)
    assert all(not row.get('other_ways') for row in rows)


def test_native_face_trial_is_not_used_in_a_linked_component():
    face, ctx = picked_face(), Context()
    ctx.trying = True
    pattern = row_of(None, inputEntities=[face], directionOneEntity=X_EDGE,
                     parentComponent=face.body.parentComponent)
    design = fakes.fake_design([fakes.timeline_object(pattern, 'Copies')])
    design.allComponents[0].entityToken = face.body.parentComponent.entityToken
    row = _extract_timeline(design, ctx, design.timeline.markerPosition, read_only=True)[-1]
    assert row['kind'] == 'unsupported' and "a linked design's timeline isn't rolled" in row['reason']
    assert ctx.tried == []


def test_a_pattern_of_picked_faces_works_on_the_body_it_names():
    face = picked_face()
    row = {'kind': 'rectangular_pattern',
           'parameters': {'faces': [{'body': 'Body1', 'point': [10, 10, 5]}], 'body': 'Body1'}}
    pattern = row_of(None, inputEntities=[face], parentComponent=face.body.parentComponent)
    assert used_bodies(pattern, row) == [face.body]
