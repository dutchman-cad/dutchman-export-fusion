"""Parts whose first step works on a body that no step of the part makes.

The design here has a real rollback: a body has the shape it had at the marker, and a STEP file says
which shape it holds. Component and body changes are counted, so a leftover one is seen.
"""

import copy
import json
import math
import os
import sys

import pytest

import fakes
from extract import extract_design, features, runner, shared_steps, versions, try_log
from extract.runner import extract_preserving_design
from fakes import NS, obj, pt
from test_extract import validate
from test_fillet_faces import FRONT, LEFT, RIGHT, SIZE, TOP, Block, evaluator, xyz

CELLS = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


class At(float):
    """A body's volume, with where the body stands on the x axis in its component."""

    def __new__(cls, volume, x):
        self = super().__new__(cls, volume)
        self.x = x
        return self

    def __str__(self):
        return f'{float(self):g} at {self.x}'


class Design:
    """An assembly with the components in `parts`. Each step is (name, feature, owner, changes), where
    `changes` maps (component, body) to the body's volume after the step, or None when it is gone."""

    def __init__(self, parts, steps):
        self.steps, self.temporary, self.stored, self.fail = steps, [], [], None
        self.shapes, self.marks = {}, True  # (edges, faces) of a body by the marker's position
        self.root = self.component('Root')
        self.parts = {'Root': self.root, **{name: self.component(name) for name in parts}}
        self.bodies = {}
        self.root.occurrences = Occurrences(self, [
            NS(name=name + ':1', component=self.parts[name], transform2=NS(asArray=lambda: CELLS),
               isLightBulbOn=True, isGrounded=False) for name in parts])
        entries = []
        for name, feature, owner, _changes in steps:
            if owner is not None:
                feature.parentComponent = self.parts[owner]
            entries.append(fakes.timeline_object(feature, name))
        self.timeline = fakes.Timeline(entries)
        for index, entry in enumerate(entries):
            entry.index = index
        self.rootComponent = self.root
        self.allComponents = list(self.parts.values())
        self.userParameters = self.allParameters = []
        self.exportManager = NS(createSTEPExportOptions=lambda path, component: (path, component),
                                execute=self.export)

    def component(self, name):
        design = self

        class Component:
            entityToken = 'component-' + name
            parentDesign = self
            occurrences = ()

            @property
            def bRepBodies(self):
                return design.at_marker(name)
        component = Component()
        component.name = name
        return component

    def body(self, part, name):
        """The live body: its volume is the one at the marker."""
        if (part, name) not in self.bodies:
            design = self

            class Body:
                objectType = 'adsk::fusion::BRepBody'
                entityToken = f'body-{part}-{name}'
                isSolid = True

                @property
                def parentComponent(self):
                    return design.parts[part]

                @property
                def physicalProperties(self):
                    volume = design.volume(part, name)
                    return NS(volume=volume, area=1.0, centerOfMass=pt(getattr(volume, 'x', 0), 0, 0))

                @property
                def revisionId(self):
                    if not design.marks:
                        raise AttributeError('revisionId')
                    return f'{part}-{design.volume(part, name)}'

                @property
                def edges(self):
                    return design.shape(part, name, 0)

                @property
                def faces(self):
                    return design.shape(part, name, 1)
            self.bodies[part, name] = body = Body()
            body.name = name
        return self.bodies[part, name]

    def shape(self, part, name, which):
        """The body's edges or faces at the marker; only a body that was given a shape has them."""
        if (part, name) not in self.shapes:
            raise AttributeError('edges' if which == 0 else 'faces')
        return self.shapes[part, name](self.timeline.markerPosition)[which]

    def volume(self, part, name):
        value = None
        for _name, _feature, _owner, changes in self.steps[:self.timeline.markerPosition]:
            value = changes.get((part, name), value)
        return value

    def at_marker(self, part):
        names = dict.fromkeys(key for step in self.steps for key in step[3] if key[0] == part)
        return [self.body(*key) for key in names if self.volume(*key) is not None]

    def export(self, options):
        path, component = options
        if self.fail:
            raise self.fail
        solids = [f"#1=MANIFOLD_SOLID_BREP('{b.name}',#2); volume {b.physicalProperties.volume}"
                  for b in component.bRepBodies]
        self.stored += solids
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write('\n'.join(solids))
        return True


class Occurrences(list):
    def __init__(self, design, found):
        super().__init__(found)
        self.design = design

    def addNewComponent(self, _matrix):
        bodies = type('Bodies', (list,), {'add': lambda self, body, _base: self.append(body)})()
        base = NS(startEdit=lambda: None, finishEdit=lambda: None)
        temporary = NS(component=NS(bRepBodies=bodies, features=NS(baseFeatures=NS(add=lambda: base))))
        temporary.deleteMe = lambda: self.design.temporary.remove(temporary)
        self.design.temporary.append(temporary)
        return temporary


@pytest.fixture(autouse=True)
def fusion(monkeypatch):
    core = NS(Matrix3D=NS(create=lambda: None), Point3D=NS(create=pt))
    copy = lambda body: NS(name='copy', physicalProperties=NS(volume=body.physicalProperties.volume))
    api = NS(TemporaryBRepManager=NS(get=lambda: NS(copy=copy)))
    monkeypatch.setitem(sys.modules, 'adsk', NS(core=core, fusion=api))
    monkeypatch.setitem(sys.modules, 'adsk.core', core)
    monkeypatch.setitem(sys.modules, 'adsk.fusion', api)
    monkeypatch.setattr(versions, 'now', lambda: 0.0)  # no version runs out of time here


class Late:
    """A feature whose selections are looked up when they are read, after the design exists."""

    def __init__(self, kind, **attrs):
        self.objectType, self.entityToken = 'adsk::fusion::' + kind, f'late-{id(self)}'
        self.late = attrs

    def __getattr__(self, name):
        if name == 'late' or name not in self.late:
            raise AttributeError(name)
        value = self.late[name]
        return value() if callable(value) else value


def elsewhere(name='Body1', maker='Arm'):
    """An extrude of another component, which makes the body in Plate."""
    return Late('ExtrudeFeature', operation=4, bodies=lambda: [])


def offset(body, distance=.1):
    return Late('OffsetFacesFeature', distance=fakes.param(distance), inputFaces=lambda: [
        obj('BRepFace', body=body(), pointOnFace=pt(1, 1, 1))])


def pattern(body):
    return Late('RectangularPatternFeature', inputEntities=lambda: [body()], patternDistanceType=1,
                quantityOne=fakes.param(3), distanceOne=fakes.param(2), directionOneEntity=NS(
                    geometry=NS(direction=pt(1, 0, 0))))


def remove(body):
    return Late('RemoveFeature', bodies=lambda: [body()])


def plate(*steps, first=None, parts=('Plate', 'Arm')):
    """A design whose Plate gets Body1 (volume 1) from a step of Arm, then the given steps."""
    holder = []
    body = lambda name='Body1', part='Plate': lambda: holder[0].body(part, name)
    made = first or ('Extrude1', elsewhere(), 'Arm', {('Plate', 'Body1'): 1})
    holder.append(Design(parts, [made] + [step(body) for step in steps]))
    return holder[0]


def grow(volume, name='Offset1'):
    return lambda body: (name, offset(body()), 'Plate', {('Plate', 'Body1'): volume})


def exported(design, document='Plate'):
    """The part's model, after checking that the export left the design as it was."""
    before = (design.timeline.markerPosition, design.timeline.count, len(design.root.occurrences))
    model = extract_preserving_design(fakes.fake_app(), design)
    validate(model)
    assert (design.timeline.markerPosition, design.timeline.count, len(design.root.occurrences)) == before
    assert design.temporary == []
    return next(part for part in model['assembly']['documents'].values()
                if part['source']['document'] == document)


def kinds(part):
    return [row['kind'] for row in part['timeline']]


def volumes(row):
    return [(body['name'], body['step_text'].split('volume ')[1]) for body in row['step_bodies']]


def test_the_shape_just_before_the_step_is_stored_not_the_final_one():
    part = exported(plate(grow(2)))
    assert kinds(part) == ['base_step', 'offset_faces']
    assert volumes(part['timeline'][0]) == [('Body1', '1')]
    assert part['bodies'][0]['volume_mm3'] == 2000


def test_a_pattern_as_the_first_step():
    copies = {('Plate', f'Body{i}'): 1 for i in (2, 3)}
    part = exported(plate(lambda body: ('Pattern1', pattern(body()), 'Plate', copies)))
    assert kinds(part) == ['base_step', 'rectangular_pattern']
    assert volumes(part['timeline'][0]) == [('Body1', '1')]
    assert part['timeline'][1]['parameters']['bodies'] == ['Body1']


def test_two_steps_on_one_body_store_one_shape():
    part = exported(plate(grow(2), grow(3, 'Offset2')))
    assert kinds(part) == ['base_step', 'offset_faces', 'offset_faces']
    assert volumes(part['timeline'][0]) == [('Body1', '1')]


def test_two_removes_of_the_parts_own_bodies():
    made = ('Extrude1', elsewhere(), 'Arm', {('Plate', 'Body1'): 1, ('Plate', 'Body2'): 5,
                                          ('Plate', 'Body3'): 3})
    part = exported(plate(
        lambda body: ('Remove1', remove(body('Body1')), 'Plate', {('Plate', 'Body1'): None}),
        lambda body: ('Remove2', remove(body('Body2')), 'Plate', {('Plate', 'Body2'): None}), first=made))
    # Body3 stays, and nothing the part exports makes it, so its shape is added last.
    assert kinds(part) == ['base_step', 'remove', 'base_step', 'remove', 'base_step']
    assert volumes(part['timeline'][2]) == [('Body2', '5')]
    assert volumes(part['timeline'][4]) == [('Body3', '3')]


def test_a_sketch_before_the_step_makes_no_body():
    sketch = fakes.box_sketch()
    part = exported(plate(lambda body: ('Sketch1', sketch, 'Plate', {}), grow(2)))
    assert kinds(part) == ['sketch', 'base_step', 'offset_faces']


def notes(part):
    return [note for note in part['warnings'] if 'no earlier step of this part makes' in note]


@pytest.mark.parametrize('feature,owner,reason', [
    # Made by a step of another component, which the note names.
    (lambda body: Late('ExtrudeFeature', operation=4, bodies=lambda: [body()]), 'Arm',
     'Extrude1 in Arm makes it'),
    # Listed for no component at all.
    (lambda body: Late('PipeFeature', bodies=lambda: [body()]), None,
     'Extrude1 makes it, a step without a component of its own'),
    # A component made from, mirrored from, or copied with its bodies: only an occurrence is listed.
    (lambda body: obj('Occurrence'), None, 'moved, copied, mirrored, or inserted'),
    (lambda body: obj('MirrorFeature', inputEntities=[obj('Occurrence')]), None,
     'moved, copied, mirrored, or inserted'),
])
def test_where_the_body_comes_from_is_named(feature, owner, reason):
    holder = []
    first = ('Extrude1', feature(lambda: holder[0].body('Plate', 'Body1')), owner, {('Plate', 'Body1'): 1})
    holder.append(plate(grow(2), first=first))
    part = exported(holder[0])
    assert kinds(part) == ['base_step', 'offset_faces']
    note, = notes(part)
    assert note.startswith('Info: Offset1:') and reason in note


def own_box(body='Body1', volume=1):
    """Two steps of Plate itself that make a body."""
    sketch = fakes.box_sketch()
    extrude = Late('ExtrudeFeature', profile=fakes.profile_for(sketch), operation=3, hasTwoExtents=False,
                   bodies=lambda: [NS(name=body)], taperAngle=fakes.param(0),
                   extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)))
    return [('Sketch1', sketch, 'Plate', {}), ('Own', extrude, 'Plate', {('Plate', body): volume})]


def missing_box(body='Body2', volume=3):
    """The body's result list has been lost, although the body stands behind its maker."""
    sketch, made = own_box(body, volume)
    made[1].late['bodies'] = lambda: []
    return ('Extrude2', made[1], *made[2:])


@pytest.mark.parametrize('use', ['combine', 'remove'])
@pytest.mark.parametrize('operation', [3, 0])
def test_a_consumed_body_gets_its_name_in_the_emitted_maker(use, operation):
    def consume(body):
        if use == 'remove':
            return ('Remove1', remove(body('Body2')), 'Plate', {('Plate', 'Body2'): None})
        feature = Late('CombineFeature', targetBody=body('Body1'), toolBodies=lambda: [body('Body2')()],
                       operation=0, isKeepToolBodies=False)
        return ('Combine1', feature, 'Plate', {('Plate', 'Body1'): 5, ('Plate', 'Body2'): None})

    design, sketch = boxed(odd(Body1=2), lambda body: missing_box(), consume, grow(6))
    design.steps[3][1].late['profile'] = fakes.profile_for(sketch)
    design.steps[3][1].late['operation'] = operation
    design.steps[3][1].late['participantBodies'] = []
    part = exported(design)
    assert rows(part) == [('sketch', 'Sketch1'), ('base_step', 'Odd1 start'), ('extrude', 'Extrude2'),
                          (use, 'Combine1' if use == 'combine' else 'Remove1'), ('offset_faces', 'Offset1')]
    assert part['timeline'][2]['body_name'] == 'Body2'
    assert part['timeline'][3]['tools' if use == 'combine' else 'bodies'] == ['Body2']
    assert not any('no name was read' in note for note in part['warnings'])


def test_a_renamed_consumed_body_reaches_the_model_with_the_original_name():
    design, sketch = boxed(odd(Body1=2), lambda body: missing_box(),
                           lambda body: ('Rename1', obj('Snapshot'), 'Plate',
                                         {('Plate', 'Body2'): None, ('Plate', 'Renamed'): 3}),
                           lambda body: ('Remove1', remove(body('Renamed')), 'Plate', {('Plate', 'Renamed'): None}),
                           grow(6))
    design.steps[3][1].late['profile'] = fakes.profile_for(sketch)
    for name in ('Body2', 'Renamed'):
        design.body('Plate', name).boundingBox = NS(minPoint=pt(0, 0, 0), maxPoint=pt(1, 1, 1))
        design.shapes['Plate', name] = lambda marker: ([None] * 12, [None] * 6)
    part = exported(design)
    made = next(row for row in part['timeline'] if row['name'] == 'Extrude2')
    removed = next(row for row in part['timeline'] if row['name'] == 'Remove1')
    assert made['body_name'] == 'Body2'
    assert removed['bodies'] == ['Body2']
    assert not any('no name was read' in note for note in part['warnings'])


def body_resolver(made, standing, *, rows=None):
    """A component with a marker and plain snapshots; every rollback is counted."""
    from extract.start_shape import StartShapes

    def body(name, volume=1, area=6, center=(0, 0, 0), low=(0, 0, 0), high=(1, 1, 1), faces=6, edges=12):
        return obj('BRepBody', name=name, physicalProperties=NS(volume=volume, area=area, centerOfMass=pt(*center)),
                   boundingBox=NS(minPoint=pt(*low), maxPoint=pt(*high)), faces=[None] * faces, edges=[None] * edges)

    class Component:
        @property
        def bRepBodies(self):
            return [body(*values) if isinstance(values, tuple) else values
                    for values in snapshots[timeline.markerPosition]]

    entries = [fakes.timeline_object(obj('ExtrudeFeature'), f'Make{n}') for n in range(len(made))]
    later = fakes.timeline_object(obj('RemoveFeature'), 'Remove1')
    timeline = fakes.Timeline(entries + [later])
    snapshots = [[]]
    for added in made:
        snapshots.append(snapshots[-1] + added)
    snapshots.append(standing)
    # A rename is between the makers and the consumer, and has no exported row of its own.
    before_consumer = len(made) + 1
    later.rollTo = lambda before: roll_consumer(before)

    def roll_consumer(before):
        timeline.markerPosition = before_consumer
        return True

    moves = []

    def roll(tobj, before):
        moves.append((tobj.name, before))
        return tobj.rollTo(before)

    component = Component()
    ctx = NS(until=None)
    starts = StartShapes(NS(allComponents=[component]), ctx, timeline, roll, False)
    rows = rows or [dict(id=f't{n}', name=f'Make{n}', kind='extrude', operation='new', body_name=None)
                    for n in range(len(made))]
    starts.rows = [NS(tobj=tobj, entry=row) for tobj, row in zip(entries, rows)]
    return starts, rows, later, moves, snapshots, body


def test_a_rename_uses_the_makers_name_and_keeps_aliases_for_later_inputs():
    starts, rows, later, moves, _, _ = body_resolver([[('Before',)]], [('After',)])
    entry = dict(kind='remove', name='Remove1', bodies=['After'])
    marker = starts.timeline.markerPosition
    starts.resolve_bodies(later, entry, rows)
    assert starts.timeline.markerPosition == marker
    assert rows[0]['body_name'] == 'Before'
    assert entry['bodies'] == ['Before']
    assert starts.made == {'After'}
    count = len(moves)
    next_entry = dict(kind='scale', parameters=dict(bodies=['After']))
    starts.resolve_bodies(later, next_entry, rows)
    assert next_entry['parameters']['bodies'] == ['Before']
    assert len(moves) == count


def twice(*names):
    return [dict(id=f't{n}', name=f'Make{n}', kind='extrude', operation='new', body_name=name)
            for n, name in enumerate(names)]


@pytest.mark.parametrize('first', ['Body5', 'Body3'])
def test_a_maker_that_states_the_name_of_the_body_it_was_joined_to_gets_its_own(first):
    """Whether Fusion names the body as it was called then, or as it is called at the end."""
    made = [[(first,)], [('Body3', 2) if first == 'Body5' else ('Body9', 2)]]
    starts, rows, later, _, _, _ = body_resolver(made, [('Body5',), ('Body3', 2)], rows=twice('Body3', 'Body3'))
    entry = dict(kind='combine', name='Combine1', target='Body3', tools=['Body5'], operation='join', keep_tools=False)
    starts.resolve_bodies(later, entry, rows)
    assert [row['body_name'] for row in rows] == ['Body5', 'Body3']
    assert (entry['target'], entry['tools']) == ('Body3', ['Body5'])


def test_two_alike_makers_with_one_name_are_left_as_they_are():
    starts, rows, later, _, _, _ = body_resolver([[('First',)], [('Second',)]], [('Body5',), ('Body3',)],
                                                 rows=twice('Body3', 'Body3'))
    starts.resolve_bodies(later, dict(kind='combine', target='Body3', tools=['Body5']), rows)
    assert [row['body_name'] for row in rows] == ['Body3', 'Body3']


def test_a_doubled_name_that_a_step_between_the_makers_uses_is_left_as_it_is():
    from extract.start_shape import _doubled
    first, second = twice('Body3', 'Body3')
    between = dict(id='t9', name='Shell1', kind='shell', body='Body3')
    assert [row['id'] for row, _ in _doubled([first, second, between])] == ['t0', 't1']
    assert _doubled([first, between, second]) == []
    assert _doubled([first, dict(second, suppressed=True)]) == []


def test_two_alike_nameless_makers_keep_the_existing_refusal():
    starts, rows, later, _, _, _ = body_resolver([[('First',)], [('Second',)]], [('Renamed',)])
    starts.ctx.warn = lambda note: None
    starts.cut = NS(row=0, names=[], why=None, name='Odd1')
    entry = dict(kind='remove', name='Remove1', bodies=['Renamed'])
    starts.resolve_bodies(later, entry, rows)
    assert [row['body_name'] for row in rows] == [None, None]
    with pytest.raises(features.Unsupported, match='^it works on Renamed, and neither the shape stored after '
                       'Odd1 nor a step after that has a body of that name$'):
        starts.check_bodies(entry, None, rows)


def test_one_maker_cannot_be_paired_with_two_alike_renamed_bodies():
    starts, rows, later, _, _, _ = body_resolver([[('Before',)]], [('After1',), ('After2',)])
    entry = dict(kind='remove', bodies=['After1', 'After2'])
    starts.resolve_bodies(later, entry, rows)
    assert rows[0]['body_name'] is None
    assert entry['bodies'] == ['After1', 'After2']


@pytest.mark.parametrize('values', [
    ('After', 2), ('After', 1, 7), ('After', 1, 6, (1, 0, 0)),
    ('After', 1, 6, (0, 0, 0), (-1, 0, 0)),
    ('After', 1, 6, (0, 0, 0), (0, 0, 0), (2, 1, 1)),
    ('After', 1, 6, (0, 0, 0), (0, 0, 0), (1, 1, 1), 7),
    ('After', 1, 6, (0, 0, 0), (0, 0, 0), (1, 1, 1), 6, 13),
    ('After', math.nan), ('After', 1, math.inf),
])
def test_every_measurement_must_be_unchanged_for_a_rename(values):
    starts, rows, later, _, _, _ = body_resolver([[('Before',)]], [values])
    starts.resolve_bodies(later, dict(kind='remove', bodies=['After']), rows)
    assert rows[0]['body_name'] is None


def test_a_step_that_makes_two_bodies_is_not_given_either_name():
    starts, rows, later, _, _, _ = body_resolver([[('First',), ('Second',)]], [('First',), ('Second',)])
    starts.resolve_bodies(later, dict(kind='remove', bodies=['First']), rows)
    assert rows[0]['body_name'] is None


def test_body_readings_including_failures_are_cached():
    starts, rows, later, moves, _, _ = body_resolver([[('First',), ('Second',)]], [('First',), ('Second',)])
    starts.resolve_bodies(later, dict(kind='remove', bodies=['First']), rows)
    starts.resolve_bodies(later, dict(kind='remove', bodies=['Second']), rows)
    assert moves.count(('Make0', True)) == moves.count(('Make0', False)) == 1


def test_a_successful_read_is_reused_for_a_later_demand():
    starts, rows, later, moves, _, _ = body_resolver([[('First',)]], [('Different', 2)])
    starts.resolve_bodies(later, dict(kind='remove', bodies=['Different']), rows)
    assert rows[0]['body_name'] is None
    starts.resolve_bodies(later, dict(kind='remove', bodies=['First']), rows)
    assert rows[0]['body_name'] == 'First'
    assert moves.count(('Make0', True)) == moves.count(('Make0', False)) == 1


def test_known_names_need_zero_extra_marker_moves():
    named = [dict(id=f't{n}', name=f'Make{n}', kind='extrude', operation='new', body_name=f'Body{n}')
             for n in range(1000)]
    starts, _, later, moves, _, _ = body_resolver([], [], rows=named)
    for row in named:
        starts.resolve_bodies(later, dict(kind='remove', bodies=[row['body_name']]), named)
    assert moves == []


def test_the_marker_is_restored_after_a_body_property_throws():
    class BadBody:
        @property
        def name(self):
            raise RuntimeError('unreadable')

    starts, rows, later, _, _, _ = body_resolver([[BadBody()]], [('Wanted',)])
    marker = starts.timeline.markerPosition
    starts.resolve_bodies(later, dict(kind='remove', bodies=['Wanted']), rows)
    assert starts.timeline.markerPosition == marker
    assert rows[0]['body_name'] is None
    assert starts.body_reads == {'t0': None}


def test_a_failed_measurement_still_allows_an_exact_name():
    starts, rows, later, _, snapshots, body = body_resolver([[('Wanted',)]], [('Wanted',)])
    unreadable = body('Wanted')
    del unreadable.boundingBox
    snapshots[1] = [unreadable]
    starts.resolve_bodies(later, dict(kind='remove', bodies=['Wanted']), rows)
    assert rows[0]['body_name'] == 'Wanted'


def test_no_recovery_past_the_time_limit(monkeypatch):
    starts, rows, later, moves, _, _ = body_resolver([[('Wanted',)]], [('Wanted',)])
    starts.ctx.until = 1
    monkeypatch.setattr(versions, 'now', lambda: 2)
    starts.resolve_bodies(later, dict(kind='remove', bodies=['Wanted']), rows)
    assert rows[0]['body_name'] is None
    assert moves == []


def test_expiring_during_recovery_restores_the_marker(monkeypatch):
    starts, rows, later, moves, _, _ = body_resolver([[('Wanted',)]], [('Wanted',)])
    starts.ctx.until = 1
    monkeypatch.setattr(versions, 'now', lambda: 2 if len(moves) >= 2 else 0)
    marker = starts.timeline.markerPosition
    starts.resolve_bodies(later, dict(kind='remove', bodies=['Wanted']), rows)
    assert starts.timeline.markerPosition == marker
    assert rows[0]['body_name'] is None
    assert len(moves) == 2


@pytest.mark.parametrize('operation', ['new_component', 'join', None])
def test_makers_without_the_new_operation_are_considered(operation):
    starts, rows, later, _, _, _ = body_resolver([[('Wanted',)]], [('Wanted',)])
    rows[0].update(kind='sheet_face' if operation is None else 'extrude', operation=operation)
    starts.resolve_bodies(later, dict(kind='remove', bodies=['Wanted']), rows)
    assert rows[0]['body_name'] == 'Wanted'


def test_a_name_in_parameters_reaches_the_exported_row():
    starts, rows, later, _, _, _ = body_resolver([[('Wanted',)]], [('Wanted',)])
    rows[0]['parameters'] = dict(operation=rows[0].pop('operation'), body_name=rows[0].pop('body_name'))
    starts.resolve_bodies(later, dict(kind='remove', bodies=['Wanted']), rows)
    assert rows[0]['parameters']['body_name'] == 'Wanted'
    assert features.named_bodies(rows) == {'Wanted'}


def test_a_linked_timeline_is_never_rolled_for_name_recovery():
    starts, rows, later, moves, _, _ = body_resolver([[('Wanted',)]], [('Wanted',)])
    starts.read_only = True
    starts.resolve_bodies(later, dict(kind='remove', bodies=['Wanted']), rows)
    assert rows[0]['body_name'] is None
    assert moves == []


def test_a_name_read_from_a_maker_is_never_overwritten():
    starts, rows, later, moves, _, _ = body_resolver([[('Before',)]], [('After',)])
    rows[0]['body_name'] = 'Already'
    starts.resolve_bodies(later, dict(kind='remove', bodies=['After']), rows)
    assert rows[0]['body_name'] == 'Already'
    assert moves == []


def test_two_makers_never_receive_the_same_name_even_after_it_is_removed():
    starts, rows, later, _, _, _ = body_resolver([[('Wanted',)]], [('Wanted',)])
    earlier = [dict(kind='extrude', id='old', body_name='Wanted'), dict(kind='remove', id='gone', bodies=['Wanted'])]
    starts.resolve_bodies(later, dict(kind='remove', bodies=['Wanted']), earlier + rows)
    assert rows[0]['body_name'] is None


def test_a_body_that_an_earlier_step_makes_is_not_stored():
    sketch, extrude = own_box()
    design = plate(lambda body: extrude, grow(2), first=sketch)
    part = exported(design)
    assert kinds(part) == ['sketch', 'extrude', 'offset_faces']
    assert part['warnings'] == []


def test_the_copies_a_pattern_makes_are_not_stored():
    sketch, extrude = own_box()
    design = plate(lambda body: extrude,
                   lambda body: ('Pattern1', pattern(body()), 'Plate', {('Plate', 'Body2'): 1}),
                   lambda body: ('Pause', obj('Snapshot'), None, {}),
                   lambda body: ('Offset1', offset(body('Body2')), 'Plate', {('Plate', 'Body2'): 2}),
                   first=sketch)
    assert kinds(exported(design)) == ['sketch', 'extrude', 'rectangular_pattern', 'offset_faces']


def test_a_body_that_arrives_between_two_steps_is_stored():
    sketch, extrude = own_box('Own body')
    design = plate(lambda body: extrude,
                   lambda body: ('Extrude1', elsewhere(), 'Arm', {('Plate', 'Body1'): 1}),
                   grow(2), first=sketch)
    part = exported(design)
    assert kinds(part) == ['sketch', 'extrude', 'base_step', 'offset_faces']
    assert volumes(part['timeline'][2]) == [('Body1', '1')]


def test_another_body_without_a_step_is_kept_too():
    made = ('Extrude1', elsewhere(), 'Arm', {('Plate', 'Body1'): 1, ('Plate', 'Other'): 7})
    part = exported(plate(grow(2), first=made))
    assert kinds(part) == ['base_step', 'offset_faces', 'base_step']
    assert volumes(part['timeline'][2]) == [('Other', '7')]


def test_a_skipped_step_stores_no_starting_shape():
    # A pattern of faces is refused with its own reason; the part is its finished shape.
    bad = Late('RectangularPatternFeature', inputEntities=lambda: [obj('BRepFace')])
    part = exported(plate(grow(2), lambda body: ('Pattern1', bad, 'Plate', {})))
    assert kinds(part) == ['base_step']
    assert volumes(part['timeline'][0]) == [('Body1', '2')]
    assert notes(part) == []


REASON = 'SomethingFeature: this kind of step cannot be rebuilt from its settings yet'


def odd(name='Odd1', **changes):
    """A step of a kind that can't be exported. It gives each body in `changes` the volume there."""
    return lambda body: (name, obj('SomethingFeature'), 'Plate',
                         {('Plate', key): volume for key, volume in changes.items()})


def rows(part):
    return [(row['kind'], row['name']) for row in part['timeline']]


def said(part):
    """The part's notes, without the one each refused step gets where it is read, and without what
    another reading of the part cost."""
    return [note for note in part['warnings']
            if not note.endswith(' is not supported yet') and ' timeline moves and ' not in note]


def boxed(*steps, body='Body1'):
    """A design whose Plate makes a body of volume 1 with its own sketch and extrude first."""
    sketch, extrude = own_box(body)
    return plate(lambda _: extrude, *steps, first=sketch), sketch[1]


def finished(part, *bodies):
    """The part is one finished shape, as it is without any step after the refused one."""
    assert rows(part) == [('base_step', 'Plate')]
    assert volumes(part['timeline'][0]) == list(bodies)
    assert 'stored' not in part


def test_steps_after_a_refused_first_step_are_kept():
    part = exported(plate(odd(Body1=2), grow(3), grow(4, 'Offset2')))
    assert rows(part) == [('base_step', 'Odd1 start'), ('offset_faces', 'Offset1'), ('offset_faces', 'Offset2')]
    assert volumes(part['timeline'][0]) == [('Body1', '2')]
    assert said(part) == [f'Plate/Odd1: {REASON}; 1 step up to and including this one is kept as stored geometry, '
                          'and the 2 steps after it stay editable']
    assert volumes(part['stored']) == [('Body1', '4')]


def test_steps_after_a_refused_step_in_the_middle_are_kept():
    design, _ = boxed(grow(2), odd(Body1=3), grow(4, 'Offset2'))
    part = exported(design)
    assert rows(part) == [('base_step', 'Odd1 start'), ('offset_faces', 'Offset2')]
    assert volumes(part['timeline'][0]) == [('Body1', '3')]
    assert said(part) == [f'Plate/Odd1: {REASON}; 4 steps up to and including this one are kept as stored geometry, '
                          'and the 1 step after it stays editable']
    assert volumes(part['stored']) == [('Body1', '4')]


def test_a_refused_last_step_keeps_the_finished_shape():
    design, _ = boxed(grow(2), odd(Body1=3))
    part = exported(design)
    finished(part, ('Body1', '3'))
    assert said(part) == [f'Plate/Odd1: {REASON}; kept as stored geometry']


@pytest.mark.parametrize('last', [
    lambda body: ('Sketch2', fakes.box_sketch('late'), 'Plate', {}),
    lambda body: ('Base1', Late('BaseFeature', bodies=lambda: [body('Body1')()]), 'Plate', {}),
])
def test_what_changes_no_body_after_the_refused_step_keeps_the_finished_shape(last):
    design, _ = boxed(odd(Body1=3), last)
    part = exported(design)
    finished(part, ('Body1', '3'))
    assert said(part) == [f'Plate/Odd1: {REASON}; kept as stored geometry']


def test_only_the_last_of_two_refused_steps_counts():
    design, _ = boxed(odd(Body1=2), grow(3), odd('Odd2', Body1=4), grow(5, 'Offset2'))
    part = exported(design)
    assert rows(part) == [('base_step', 'Odd2 start'), ('offset_faces', 'Offset2')]
    assert volumes(part['timeline'][0]) == [('Body1', '4')]
    assert said(part) == [f'Plate/Odd2: {REASON}; 5 steps up to and including this one are kept as stored geometry, '
                          'and the 1 step after it stays editable']
    # The first refused step is still named, where it was read.
    assert 'Odd1: SomethingFeature is not supported yet' in part['warnings']


def test_a_suppressed_step_that_cannot_be_exported_cuts_nothing():
    design, _ = boxed(odd(), grow(2))
    design.timeline.item(2).isSuppressed = True
    part = exported(design)
    assert kinds(part) == ['sketch', 'extrude', 'unsupported', 'offset_faces']


def test_an_earlier_sketch_that_a_later_step_uses_is_kept():
    sketch = fakes.box_sketch('shared')
    design, _ = boxed(lambda body: ('Shared', sketch, 'Plate', {}), odd(Body1=2),
                      lambda body: ('Cut1', cut(body('Body1'), sketch=sketch), 'Plate', {('Plate', 'Body1'): 1.5}))
    part = exported(design)
    assert rows(part) == [('sketch', 'Shared'), ('base_step', 'Odd1 start'), ('extrude', 'Cut1')]
    kept, start, last = part['timeline']
    assert last['sketch'] == kept['id'] and last['targets'] == ['Body1']
    assert volumes(start) == [('Body1', '2')]
    # The first sketch, the extrude, and the refused step; the kept sketch isn't one of them.
    assert said(part) == [f'Plate/Odd1: {REASON}; 3 steps up to and including this one are kept as stored geometry, '
                          'and the 1 step after it stays editable']


def repeat(*names):
    return Late('RectangularPatternFeature', patternDistanceType=1, quantityOne=fakes.param(3),
                distanceOne=fakes.param(2), directionOneEntity=NS(geometry=NS(direction=pt(1, 0, 0))),
                inputEntities=lambda: [obj('ExtrudeFeature', name=name) for name in names])


def test_a_later_pattern_of_an_earlier_feature_moves_the_cut_behind_it():
    design, _ = boxed(odd(Body1=2), grow(3), lambda body: ('Pattern1', repeat('Own'), 'Plate', {('Plate', 'Body1'): 4}),
                      grow(5, 'Offset2'))
    part = exported(design)
    assert rows(part) == [('base_step', 'Pattern1 start'), ('offset_faces', 'Offset2')]
    assert volumes(part['timeline'][0]) == [('Body1', '4')]
    reason = 'it repeats Own, which is part of the shape stored after Odd1, not a step of its own'
    assert said(part) == [
        f'Pattern1: RectangularPatternFeature skipped: {reason}',
        f'Plate/Pattern1: RectangularPatternFeature Pattern1: {reason}; 5 steps up to and including this one are '
        'kept as stored geometry, and the 1 step after it stays editable']


def test_a_later_pattern_of_a_later_feature_is_kept():
    sketch = fakes.box_sketch('shared')
    design, _ = boxed(lambda body: ('Shared', sketch, 'Plate', {}), odd(Body1=2),
                      lambda body: ('Cut1', cut(body('Body1'), sketch=sketch), 'Plate', {('Plate', 'Body1'): 1.5}),
                      lambda body: ('Pattern1', repeat('Cut1'), 'Plate', {('Plate', 'Body1'): 1}))
    part = exported(design)
    assert rows(part) == [('sketch', 'Shared'), ('base_step', 'Odd1 start'), ('extrude', 'Cut1'),
                          ('rectangular_pattern', 'Pattern1')]
    assert part['timeline'][-1]['parameters']['features'] == ['Cut1']


def test_both_bodies_are_stored_when_the_refused_step_touched_one():
    first = ('Extrude1', elsewhere(), 'Arm', {('Plate', 'Body1'): 1, ('Plate', 'Body2'): 7})
    part = exported(plate(odd(Body1=2), lambda body: ('Offset1', offset(body('Body2')), 'Plate', {('Plate', 'Body2'): 8}),
                          first=first))
    assert rows(part) == [('base_step', 'Odd1 start'), ('offset_faces', 'Offset1')]
    assert volumes(part['timeline'][0]) == [('Body1', '2'), ('Body2', '7')]
    assert said(part) == [f'Plate/Odd1: {REASON}; 1 step up to and including this one is kept as stored geometry, '
                          'and the 1 step after it stays editable']


def test_a_body_that_arrives_after_the_refused_step_is_stored_where_it_is_used():
    part = exported(plate(odd(Body1=2), lambda body: ('Extrude2', elsewhere(), 'Arm', {('Plate', 'Late'): 5}),
                          lambda body: ('Offset1', offset(body('Late')), 'Plate', {('Plate', 'Late'): 6})))
    assert rows(part) == [('base_step', 'Odd1 start'), ('base_step', 'Offset1 start'), ('offset_faces', 'Offset1')]
    assert [volumes(row) for row in part['timeline'][:2]] == [[('Body1', '2')], [('Late', '5')]]


def test_a_name_that_no_kept_row_gives_moves_the_cut_behind_the_step():
    # Fusion names the copy Body2, and no row says so; a cut that names it can't be told to work.
    sketch = fakes.box_sketch('shared')
    design, _ = boxed(lambda body: ('Shared', sketch, 'Plate', {}), odd(Body1=2),
                      lambda body: ('Pattern1', pattern(body('Body1')), 'Plate', {('Plate', 'Body2'): 2}),
                      lambda body: ('Cut1', cut(body('Body2'), sketch=sketch), 'Plate', {('Plate', 'Body2'): 1}),
                      grow(3))
    part = exported(design)
    assert rows(part) == [('base_step', 'Cut1 start'), ('offset_faces', 'Offset1')]
    assert volumes(part['timeline'][0]) == [('Body1', '2'), ('Body2', '1')]
    assert any('Cut1: ' in note and 'it works on Body2, and neither the shape stored after Odd1 nor a step after '
               'that has a body of that name' in note for note in part['warnings'])
    assert any(note.startswith('Info: Cut1: the bodies known at this step are ') and 'Body2' not in note
               for note in part['warnings'])


def test_a_hem_on_a_stored_shape_moves_the_cut_behind_it(monkeypatch):
    from extract import model
    monkeypatch.setitem(model._FEATURES, 'HemFeature', lambda feature, tid, name, suppressed, ctx: dict(
        id=tid, name=name, kind='sheet_hem', suppressed=suppressed,
        parameters=dict(name=name, edges=[[0, 0, 0]], length=5, gap=0, flip=False)))
    design, _ = boxed(odd(Body1=2), lambda body: (
        'Hem1', Late('HemFeature', edges=lambda: [obj('BRepEdge', body=body('Body1')())]), 'Plate',
        {('Plate', 'Body1'): 3}), grow(4))
    part = exported(design)
    assert rows(part) == [('base_step', 'Hem1 start'), ('offset_faces', 'Offset1')]
    assert volumes(part['timeline'][0]) == [('Body1', '3')]
    assert any("a stored shape has no sheet metal rule" in note for note in part['warnings'])


def test_a_refused_step_before_any_body_needs_no_stored_shape():
    sketch, extrude = own_box()
    part = exported(plate(lambda body: sketch, lambda body: extrude,
                          first=('Odd1', obj('SomethingFeature'), 'Plate', {})))
    assert kinds(part) == ['sketch', 'extrude']
    assert said(part) == [f'Plate/Odd1: {REASON}; 1 step up to and including this one leaves no body and is left out, '
                          'and the 2 steps after it stay editable']


@pytest.mark.parametrize('raises', [False, True])
def test_a_refused_roll_to_the_cut_keeps_the_finished_shape(raises):
    design, _ = boxed(odd(Body1=2), grow(3))
    entry = design.timeline.item(2)
    plain = entry.rollTo

    def roll(before):
        if before:
            return plain(before)
        if raises:
            raise RuntimeError("Didn't roll editing feature back")
        return False
    entry.rollTo = roll
    part = exported(design)
    finished(part, ('Body1', '3'))
    assert said(part) == [
        "Info: Plate/Odd1: the steps after it couldn't be kept: Fusion couldn't roll its timeline to just after it",
        f'Plate/Odd1: {REASON}; kept as stored geometry']


def test_a_shape_that_cannot_be_stored_at_the_cut_keeps_the_finished_shape():
    design, _ = boxed(odd(Body1=2), grow(3))
    export = design.export

    def fail_when_rolled_back(options):
        if design.timeline.markerPosition != design.timeline.count:
            raise RuntimeError('no STEP file')
        return export(options)
    design.exportManager.execute = fail_when_rolled_back
    part = exported(design)
    finished(part, ('Body1', '3'))
    assert said(part) == ["Info: Plate/Odd1: the steps after it couldn't be kept: no STEP file",
                          f'Plate/Odd1: {REASON}; kept as stored geometry']


# A refused step as a fixed change: a second version of the part keeps the steps before it.

def fixed(part):
    return [(row['kind'], row['name']) for row in part['fixed']['timeline'] if not row['kind'].startswith('sketch')]


def shapes(part, change):
    """The volumes in a fixed change. A shape that the part has already is only named there."""
    known = {row['id']: row for row in [*part['timeline'], part.get('stored') or {'id': None}]}
    return [(body['name'], dict(volumes(known[body['same_as']['row']]))[body['same_as']['body']]
             if 'same_as' in body else volumes({'step_bodies': [body]})[0][1]) for body in change['step_bodies']]


def test_the_steps_before_a_refused_one_stay_in_a_version_with_a_fixed_change():
    part = exported(boxed(grow(2), odd(Body1=3), grow(4, 'Offset2'))[0])
    # The part itself is as it was: the shape behind the refused step, and the steps after that.
    assert rows(part) == [('base_step', 'Odd1 start'), ('offset_faces', 'Offset2')]
    assert fixed(part) == [('extrude', 'Own'), ('offset_faces', 'Offset1'), ('fixed_change', 'Odd1'),
                           ('offset_faces', 'Offset2')]
    change = next(row for row in part['fixed']['timeline'] if row['kind'] == 'fixed_change')
    assert shapes(part, change) == [('Body1', '3')]  # as it is just after the refused step
    assert REASON in change['reason']
    assert not any('kept as stored geometry' in note for note in part['fixed']['warnings'])


def test_a_refused_last_step_no_longer_costs_every_step():
    part = exported(boxed(grow(2), odd(Body1=3))[0])
    finished_rows = [row for row in part['timeline'] if row['kind'] != 'base_step']
    assert finished_rows == []
    assert fixed(part) == [('extrude', 'Own'), ('offset_faces', 'Offset1'), ('fixed_change', 'Odd1')]


def test_each_refused_step_is_a_fixed_change_with_its_own_shape():
    part = exported(boxed(odd(Body1=2), grow(3), odd('Odd2', Body1=4), grow(5, 'Offset2'))[0])
    assert fixed(part) == [('extrude', 'Own'), ('fixed_change', 'Odd1'), ('offset_faces', 'Offset1'),
                           ('fixed_change', 'Odd2'), ('offset_faces', 'Offset2')]
    assert [shapes(part, row) for row in part['fixed']['timeline'] if row['kind'] == 'fixed_change'] == [
        [('Body1', '2')], [('Body1', '4')]]


def test_only_the_last_refused_steps_are_fixed_changes(monkeypatch):
    monkeypatch.setattr('extract.start_shape.MOST_FIXED', 1)
    part = exported(boxed(odd(Body1=2), grow(3), odd('Odd2', Body1=4), grow(5, 'Offset2'))[0])
    assert fixed(part) == [('base_step', 'Odd1 start'), ('offset_faces', 'Offset1'), ('fixed_change', 'Odd2'),
                           ('offset_faces', 'Offset2')]


def test_a_refused_step_whose_bodies_cannot_be_read_joins_the_next_one():
    design, _ = boxed(odd(Body1=2), grow(3), odd('Odd2', Body1=4), grow(5, 'Offset2'))
    export, after_first = design.export, [entry.name for entry in design.timeline._items].index('Odd1') + 1

    def fail_there(options):
        if design.timeline.markerPosition == after_first:
            raise RuntimeError('InternalValidationError')
        return export(options)
    design.exportManager.execute = fail_there
    part = exported(design)
    assert fixed(part) == [('extrude', 'Own'), ('fixed_change', 'Odd2'), ('offset_faces', 'Offset2')]
    assert any("Plate/Odd2: its fixed change also has Odd1 and the steps between them" in note
               for note in part['fixed']['warnings'])


def test_a_fixed_change_says_what_fusion_has_just_before_it():
    part = exported(boxed(grow(2), odd(Body1=3))[0])
    change = part['fixed']['timeline'][-1]
    assert [(body['name'], body['volume_mm3']) for body in change['before']] == [('Body1', 2000.0)]
    assert 'before_shapes' not in change and 'tries' not in part['fixed']  # every step before it is proven


def test_a_fixed_change_without_the_bodies_before_it_says_nothing_about_them():
    design, _ = boxed(grow(2), odd(Body1=3))
    entry = next(entry for entry in design.timeline._items if entry.name == 'Odd1')
    plain = entry.rollTo
    entry.rollTo = lambda before: False if before else plain(before)
    part = exported(design)
    assert fixed(part)[-1] == ('fixed_change', 'Odd1') and 'before' not in part['fixed']['timeline'][-1]


def test_steps_that_are_tried_stay_before_a_refused_one():
    part = exported(moved_faces(rounded(3, 'Round1'), odd('Odd2', Body1=4)))
    tried, own = part['fixed']  # the one with the most steps comes first
    assert rows(tried) == [('sketch', 'Sketch1'), ('extrude', 'Own'), ('offset_faces', 'MoveFace1'),
                           ('chamfer', 'MoveFace1_2'), ('fillet', 'Round1'), ('fixed_change', 'Odd2')]
    assert tried['tries'] == ['MoveFace1'] and 'trial' not in part
    # Fusion's own shape there has to prove the step that was tried.
    assert [body['name'] for body in tried['timeline'][-1]['before_shapes']] == ['Body1']
    assert [row for row in rows(own) if row[0] == 'fixed_change'] == [('fixed_change', 'MoveFace1'),
                                                                     ('fixed_change', 'Odd2')]
    record = next(record for record in part['tries'] if record['id'] in tried['try_ids'])
    assert record['step'] == 'MoveFace1' and record['pending']
    assert not any('keeps no more steps editable' in note for note in part['warnings'])


def test_a_part_has_no_fixed_change_when_nothing_stands_before_it():
    assert 'fixed' not in exported(plate(odd(Body1=2), grow(3)))
    assert 'fixed' not in exported(boxed(grow(2), grow(3, 'Offset2'))[0])


def test_a_body_that_the_refused_step_removes_or_makes_shows_in_its_shape():
    part = exported(boxed(odd(Body1=None, Body2=7))[0])
    change = next(row for row in part['fixed']['timeline'] if row['kind'] == 'fixed_change')
    assert [body['name'] for body in change['step_bodies']] == ['Body2']
    # The finished part has the same shape, so the text is there only once.
    assert change['step_bodies'][0]['same_as'] == {'row': part['timeline'][0]['id'], 'body': 'Body2'}


# SolidCraft can refuse a step that the exporter wrote, so the part is read again from behind it.

class Counted:
    """A collection of a body whose entries say nothing about themselves."""

    def __init__(self, count):
        self.count = count

    def __iter__(self):
        return iter([obj('BRepFace', geometry=obj('Plane'), area=1, centroid=pt(0, 0, 0),
                         boundingBox=NS(minPoint=pt(0, 0, 0), maxPoint=pt(1, 1, 0))) for _ in range(self.count)])

    def item(self, index):
        return list(self)[index]


def failing(name='Failed1', volume=None):
    """An extrude that Fusion couldn't make: its definition can't be read. With a volume it did
    something to Body1 all the same."""
    def lost():
        raise RuntimeError('2 : InternalValidationError : res')
    return lambda body: (name, Late('ExtrudeFeature', operation=1, profile=lost), 'Plate',
                         {('Plate', 'Body1'): volume} if volume else {})


def with_failed(step, *later, health=2, name='Failed1', faces=lambda marker: 6):
    """Plate with a body of its own, a cut, the given step with this health in Fusion, and a later cut."""
    sketch = fakes.box_sketch('shared')

    def taking(name, volume):
        return lambda body: (name, cut(body('Body1'), sketch=sketch), 'Plate', {('Plate', 'Body1'): At(volume, 5)})
    design, _ = boxed(lambda body: ('Shared', sketch, 'Plate', {}), taking('Cut1', .9), step, *later,
                      taking('Cut2', .5))
    body = design.body('Plate', 'Body1')
    body.boundingBox = NS(minPoint=pt(0, -1, -1), maxPoint=pt(10, 1, 1))
    body.vertices = Counted(8)
    design.shapes['Plate', 'Body1'] = lambda marker: (Counted(12), Counted(faces(marker)))
    marked(design, name, health)
    return design


def marked(design, name, health):
    for index in range(design.timeline.count):
        if design.timeline.item(index).name == name:
            design.timeline.item(index).healthState = health


LEFT_OUT = 'Info: Failed1: it failed in Fusion and changes no body of this part there, so it is left out'
AROUND = [('sketch', 'Sketch1'), ('extrude', 'Own'), ('sketch', 'Shared'), ('extrude', 'Cut1'), ('extrude', 'Cut2')]


def test_a_failed_step_that_changes_nothing_costs_no_other_step():
    part = exported(with_failed(failing()))
    assert rows(part) == AROUND
    assert [row['id'] for row in part['timeline']] == ['t1', 't2', 't3', 't4', 't5']
    assert part['warnings'] == [LEFT_OUT]


def test_a_failed_step_that_can_be_read_is_left_out_too():
    # SolidCraft would make the cut that Fusion couldn't.
    part = exported(with_failed(lambda body: ('Failed1', cut(body('Body1'), sketch=fakes.box_sketch('own')),
                                              'Plate', {})))
    assert rows(part) == AROUND
    assert part['warnings'] == [LEFT_OUT]


@pytest.mark.parametrize('volume, faces, why', [
    (At(.8, 5), lambda marker: 6, 'it changes Body1'),
    (At(.9, 5.1), lambda marker: 6, 'it changes Body1'),   # only its center of mass
    (None, lambda marker: 6 if marker < 5 else 7, 'it changes Body1'),
    (At(.9, 20), lambda marker: 6, "Body1 can't be measured just after it: its center of mass can't be trusted"),
])
def test_a_failed_step_that_changes_a_body_is_stored_as_before(volume, faces, why):
    part = exported(with_failed(failing(volume=volume), faces=faces))
    assert rows(part) == [('sketch', 'Shared'), ('base_step', 'Failed1 start'), ('extrude', 'Cut2')]
    assert volumes(part['timeline'][1]) == [('Body1', str(volume or At(.9, 5)))]
    assert f"Info: Failed1: it failed in Fusion, but it can't be left out: {why}" in part['warnings']
    assert LEFT_OUT not in part['warnings']


@pytest.mark.parametrize('missing', ['boundingBox', 'vertices'])
def test_a_failed_step_is_kept_when_a_body_cannot_be_read(missing):
    design = with_failed(failing())
    delattr(design.body('Plate', 'Body1'), missing)
    part = exported(design)
    assert rows(part) == [('sketch', 'Shared'), ('base_step', 'Failed1 start'), ('extrude', 'Cut2')]
    assert any(note.startswith("Info: Failed1: it failed in Fusion, but it can't be left out: Body1 can't be "
                               'measured just before it: ') for note in part['warnings'])


@pytest.mark.parametrize('health', [0, 1])
def test_an_unreadable_step_without_an_error_in_fusion_is_not_left_out(health):
    part = exported(with_failed(failing(), health=health))
    assert rows(part) == [('sketch', 'Shared'), ('base_step', 'Failed1 start'), ('extrude', 'Cut2')]
    assert not any('it failed in Fusion' in note for note in part['warnings'])


def test_a_step_that_fusion_never_computed_is_left_out_when_it_changes_nothing():
    said = 'Info: Failed1: Fusion never computed it and it changes no body of this part there, so it is left out'
    part = exported(with_failed(failing(), health=4))
    assert (rows(part), part['warnings']) == (AROUND, [said])
    part = exported(with_failed(failing(volume=At(.8, 5)), health=4))
    assert rows(part) == [('sketch', 'Shared'), ('base_step', 'Failed1 start'), ('extrude', 'Cut2')]
    assert "Info: Failed1: Fusion never computed it, but it can't be left out: it changes Body1" in part['warnings']


def test_a_step_that_fusion_computes_just_after_it_is_not_left_out():
    design = with_failed(failing(), health=4)
    step = next(item for item in map(design.timeline.item, range(design.timeline.count)) if item.name == 'Failed1')
    roll = step.rollTo

    def computed(before):
        step.healthState = 4 if before else 0
        return roll(before)
    step.rollTo = computed
    part = exported(design)
    assert rows(part) == [('sketch', 'Shared'), ('base_step', 'Failed1 start'), ('extrude', 'Cut2')]
    assert any('Fusion computes it once the timeline stands just after it' in note for note in part['warnings'])


def test_a_pattern_of_a_failed_step_is_refused():
    part = exported(with_failed(failing(), lambda body: ('Pattern1', repeat('Failed1'), 'Plate',
                                                         {('Plate', 'Body1'): At(.7, 5)})))
    assert rows(part) == [('sketch', 'Shared'), ('base_step', 'Pattern1 start'), ('extrude', 'Cut2')]
    assert part['warnings'].count(LEFT_OUT) == 1
    assert any('it repeats Failed1, which failed in Fusion and was left out' in note for note in part['warnings'])


def test_a_failed_first_step_is_left_out():
    sketch, extrude = own_box()
    design = plate(lambda body: sketch, lambda body: extrude, first=failing()(None))
    marked(design, 'Failed1', 2)
    part = exported(design)
    assert rows(part) == [('sketch', 'Sketch1'), ('extrude', 'Own')]
    assert part['warnings'] == [LEFT_OUT]


def test_a_healthy_step_that_changes_nothing_is_still_written():
    own = fakes.box_sketch('own')
    # Its sketch stands in the timeline too, or it couldn't be exported.
    part = exported(with_failed(lambda body: ('Own1', own, 'Plate', {}),
                                lambda body: ('Idle1', cut(body('Body1'), sketch=own), 'Plate', {}),
                                name='Idle1', health=0))
    assert ('extrude', 'Idle1') in rows(part)
    assert not any('left out' in note for note in part['warnings'])


def test_a_failed_sketch_is_handled_as_before():
    part = exported(with_failed(lambda body: ('Failed1', fakes.box_sketch('late'), 'Plate', {})))
    assert ('sketch', 'Failed1') in rows(part)
    assert not any('it failed in Fusion' in note for note in part['warnings'])


def rounded(volume, name, target='Body1'):
    """A fillet of one edge of the body, which it leaves at `volume`."""
    return lambda body: (name, Late('FilletFeature', edgeSets=lambda: [obj(
        'ConstantRadiusFilletEdgeSet', radius=fakes.param(.25), isTangentChain=False,
        edges=[obj('BRepEdge', body=body(target)(), pointOnEdge=pt(1, 0, 0))])]),
        'Plate', {('Plate', target): volume})


def without(name, gone, after, kind='OffsetFacesFeature'):
    """The note about the cut in a version that does without the step."""
    return (f"Plate/{name}: {kind} {name}: {versions.WITHOUT}; {gone} step{'s' * (gone != 1)} up to and "
            f"including this one {'is' if gone == 1 else 'are'} kept as stored geometry, and the {after} "
            f"step{'s' * (after != 1)} after it {'stays' if after == 1 else 'stay'} editable")


def test_a_part_with_an_offset_and_a_later_step_gets_a_version_without_the_offset():
    part = exported(plate(grow(2), rounded(3, 'Round1')))
    assert kinds(part) == ['base_step', 'offset_faces', 'fillet']
    other = part['other']
    assert other['without'] == ['Offset1']
    assert rows(other) == [('base_step', 'Offset1 start'), ('fillet', 'Round1')]
    assert volumes(other['timeline'][0]) == [('Body1', '2')]  # as it is just after the offset
    assert without('Offset1', 1, 1) in other['warnings']
    # The part itself says nothing of that, only what the second reading cost.
    assert not any(versions.WITHOUT in note for note in part['warnings'])
    cost, = [note for note in part['warnings'] if 'timeline moves' in note]
    assert cost.startswith('Info: Plate: its steps were read 1 more time(s)') and '1 STEP file(s)' in cost
    assert cost in other['warnings']


def moved_faces(*later):
    """Plate makes a post, moves its top and the chamfer around that down, and goes on with `later`."""
    from test_face_moves import post
    sketch, extrude = own_box()
    design = plate(lambda body: extrude,
                   lambda body: ('MoveFace1', obj('Feature'), 'Plate', {('Plate', 'Body1'): 2}), *later, first=sketch)
    was, now = post(), post(drop=.4)
    design.shapes['Plate', 'Body1'] = lambda marker: ([], (was if marker <= 2 else now).faces)
    design.body('Plate', 'Body1').boundingBox = was.boundingBox
    return design


def test_a_step_that_fusion_does_not_prove_is_tried():
    part = exported(moved_faces(rounded(3, 'Round1')))
    assert rows(part) == [('base_step', 'MoveFace1 start'), ('fillet', 'Round1')]
    assert any('MoveFace1' in note and 'meet or pass each other' in note for note in part['warnings'])
    trial = part['trial']
    assert rows(trial) == [('sketch', 'Sketch1'), ('extrude', 'Own'), ('offset_faces', 'MoveFace1'),
                           ('chamfer', 'MoveFace1_2'), ('fillet', 'Round1')]
    assert trial['tries'] == ['MoveFace1']
    said, = [note for note in trial['warnings'] if note.startswith('Info: MoveFace1:')]
    assert 'meet or pass each other' in said and "matches Fusion's" in said


def test_a_trial_that_goes_wrong_costs_nothing_else(monkeypatch):
    first = versions.Reading
    monkeypatch.setattr(versions, 'Reading', lambda *args, trying=False, **more: (
        1 / 0 if trying else first(*args, **more)))
    part = exported(moved_faces(rounded(3, 'Round1')))
    assert 'trial' not in part and rows(part)[-1] == ('fillet', 'Round1')
    assert any("its steps that Fusion doesn't prove couldn't be tried" in note for note in part['warnings'])


@pytest.mark.parametrize('steps', [
    [grow(2)], [rounded(2, 'Round1')], [grow(2), lambda body: ('Sketch2', fakes.box_sketch('late'), 'Plate', {})]])
def test_a_part_without_a_step_after_the_one_that_can_be_refused_gets_no_version(steps):
    part = exported(plate(*steps))
    assert 'other' not in part
    assert not any('timeline moves' in note for note in part['warnings'])


def test_each_step_that_can_be_refused_gives_a_version_with_the_most_steps_first():
    part = exported(plate(grow(2), rounded(3, 'Round1'), grow(4, 'Offset2'), rounded(5, 'Round2')))
    first, middle, last = part['other']
    assert [version['without'] for version in part['other']] == [
        ['Offset1'], ['Offset1', 'Round1'], ['Offset1', 'Round1', 'Offset2']]
    assert rows(first) == [('base_step', 'Offset1 start'), ('fillet', 'Round1'), ('offset_faces', 'Offset2'),
                           ('fillet', 'Round2')]
    assert rows(middle) == [('base_step', 'Round1 start'), ('offset_faces', 'Offset2'), ('fillet', 'Round2')]
    assert rows(last) == [('base_step', 'Offset2 start'), ('fillet', 'Round2')]
    assert [volumes(version['timeline'][0]) for version in part['other']] == [
        [('Body1', '2')], [('Body1', '3')], [('Body1', '4')]]
    assert without('Offset1', 1, 3) in first['warnings']
    assert without('Round1', 2, 2, 'FilletFeature') in middle['warnings']
    assert without('Offset2', 3, 1) in last['warnings']


@pytest.mark.parametrize('refused, gone, after', [(0, 1, 4), (1, 2, 3), (3, 4, 1)])  # early, middle, late
def test_a_fillet_that_is_refused_early_in_the_middle_or_late_has_a_version_behind_it(refused, gone, after):
    names = [f'Round{n}' for n in range(1, 6)]
    part = exported(plate(*[rounded(n, name) for n, name in enumerate(names, 2)]))
    assert kinds(part) == ['base_step'] + ['fillet'] * 5
    version = part['other'][refused]
    assert version['without'] == names[:gone]
    assert rows(version) == [('base_step', names[refused] + ' start'), *[('fillet', name) for name in names[gone:]]]
    assert volumes(version['timeline'][0]) == [('Body1', str(refused + 2))]  # as it is just after that fillet
    assert without(names[refused], gone, after, 'FilletFeature') in version['warnings']


def test_a_version_does_not_read_the_steps_before_it_again(monkeypatch):
    seen, before, resume = [], [], versions.resume

    def round1(body):
        name, feature, owner, changes = rounded(2, 'Round1')(body)
        edge_sets = feature.late['edgeSets']
        feature.late['edgeSets'] = lambda: seen.append(name) or edge_sets()
        return name, feature, owner, changes

    def resumed(ctx, mark):
        before.append(len(seen))
        return resume(ctx, mark)
    monkeypatch.setattr(versions, 'resume', resumed)
    part = exported(plate(round1, rounded(3, 'Round2'), rounded(4, 'Round3')))
    assert [version['without'] for version in part['other']] == [['Round1'], ['Round1', 'Round2']]
    assert len(before) == 2 and before[0] > 0 and len(seen) == before[0]


def cuts(*found):
    """Places to begin a part at, as (steps left, weight, seconds)."""
    return [NS(place=place, name=f'Step{place}', left=left, weight=weight, cost=cost)
            for place, (left, weight, cost) in enumerate(found)]


def places(chosen):
    return [cut.place for cut in chosen]


def test_of_many_steps_the_versions_that_lose_the_fewest_are_read():
    lefts = (10, 8, 7, 4, 1)
    # Without a version behind the second step, its refusal costs one step; any other costs two or more.
    assert places(versions.choose(cuts(*[(left, 1, 0) for left in lefts]), 0)) == [0, 2, 3, 4]
    # When the second step is refused far more often, the first one goes without.
    assert places(versions.choose(cuts(*[(left, 8 if n == 1 else 1, 0) for n, left in enumerate(lefts)]), 0)) == [
        1, 2, 3, 4]
    assert places(versions.choose(cuts((3, 1, 0), (2, 1, 0)), 0)) == [0, 1]
    assert versions.choose([], 60) == []


@pytest.mark.parametrize('seconds, chosen', [
    (10, [0, 1, 2, 3]), (9, [1, 2, 3]), (5, [1, 3]), (3, [2, 3]), (1, [3]), (.5, [])])
def test_the_choice_keeps_to_the_time_and_always_has_the_last_step(seconds, chosen):
    # Five steps of one second each. A version costs the steps that it has.
    each = cuts((4, 1, 4), (3, 1, 3), (2, 1, 2), (1, 1, 1))
    assert places(versions.choose(each, seconds)) == chosen


class Clock:
    """The clock of versions.py, which goes on only when a step is read."""

    def __init__(self, monkeypatch):
        self.time, self.read = 0.0, []  # (part, the step that the version begins behind)
        monkeypatch.setattr(versions, 'now', lambda: self.time)

    def part(self, budget, name, steps, seconds=1.0, slower=1.0, kinds=None):
        """Plan the versions of a part with this many steps, fillets by default, that took `seconds`
        each to read. A step of a version takes `slower` times as long."""
        timeline = [dict(id=f't{n}', name=f'{name}{n}', kind=kinds[n - 1] if kinds else 'fillet')
                    for n in range(1, steps + 1)]
        part, at = dict(timeline=timeline, warnings=[]), {row['id']: n for n, row in enumerate(timeline)}
        first = versions.Reading()
        first.took = seconds * steps
        first.ctx = NS(read_only=False, starts=NS(component=NS(name=name)), step_places=at)
        first.marks.at = {n: NS(place=n, at=seconds * (n + 1)) for n in range(steps)}

        def read(reading):
            reading.ctx = NS(step_places=at, step_files=1)
            self.read.append((name, timeline[reading.mark.place]['name']))
            later = timeline[reading.mark.place + 1:]
            for _ in later:
                if versions.now() > reading.until:
                    raise versions.OutOfTime
                self.time += seconds * slower
            return dict(timeline=later, warnings=[])
        budget.add(part, NS(name=name, parentDesign=NS()), first, read)
        return part


def begins(part):
    """The steps that the versions of a part begin behind."""
    return [version['without'][-1] for version in versions.of(part)]


def test_the_versions_take_four_times_the_first_reading_at_most(monkeypatch):
    clock, budget = Clock(monkeypatch), versions.Budget()
    # Five seconds to read, so twenty for the versions. Their steps take five times as long.
    part = clock.part(budget, 'Block', 5, slower=5)
    budget.run()
    assert versions.TIMES == 4
    assert clock.read == [('Block', 'Block4'), ('Block', 'Block3'), ('Block', 'Block2')]
    assert begins(part) == ['Block3', 'Block4'] and clock.time == budget.used <= 20 + 5


def test_the_versions_of_a_part_never_take_more_than_five_minutes(monkeypatch):
    clock, budget = Clock(monkeypatch), versions.Budget()
    part = clock.part(budget, 'Block', 5, seconds=200)
    budget.run()
    assert versions.LONGEST == 300
    assert begins(part) == ['Block4'] and clock.time == 200


def test_a_part_loses_no_version_to_the_other_parts(monkeypatch):
    alone, budget = Clock(monkeypatch), versions.Budget()
    part = alone.part(budget, 'Block', 5)
    budget.run()
    wanted = begins(part)
    assert wanted == ['Block1', 'Block2', 'Block3', 'Block4']
    clock, budget = Clock(monkeypatch), versions.Budget()
    first = clock.part(budget, 'Big', 9, seconds=100)
    parts = [clock.part(budget, 'Block', 5) for _ in range(3)]
    budget.run()
    assert begins(first) and [begins(part) for part in parts] == [wanted] * 3


def test_the_part_with_the_most_steps_to_save_comes_first_and_those_without_a_version_are_counted(monkeypatch):
    clock, budget = Clock(monkeypatch), versions.Budget()
    small = clock.part(budget, 'Small', 2, seconds=301)
    big = clock.part(budget, 'Big', 5)
    budget.run()
    assert [name for name, _ in clock.read] == ['Big'] * 4
    assert begins(big) == ['Big1', 'Big2', 'Big3', 'Big4']
    assert 'other' not in small and small['warnings'] == []
    assert budget.notes() == [
        'Info: 1 part(s) got no version for a SolidCraft that refuses one of their steps. Reading the versions of '
        'a part may take 4 times as long as reading its steps did, and 5 minutes at most']
    assert budget.notes() == []  # each part is counted once


def test_a_version_that_takes_too_long_is_dropped_and_its_part_counted(monkeypatch):
    clock, budget = Clock(monkeypatch), versions.Budget()
    part = clock.part(budget, 'Block', 3, kinds=['fillet', 'extrude', 'extrude'], slower=13)
    budget.run()
    assert clock.read == [('Block', 'Block1')]
    assert 'other' not in part
    note, = budget.notes()
    assert note.startswith('Info: 1 part(s) got no version')
    assert not any('it has no version without' in said for said in part['warnings'])


def test_the_note_about_the_time_is_with_the_design(monkeypatch):
    monkeypatch.setattr(versions, 'choose', lambda cuts, seconds: [])
    design = plate(rounded(2, 'Round1'), rounded(3, 'Round2'))
    model = extract_preserving_design(fakes.fake_app(), design)
    validate(model)
    assert sum(note.startswith('Info: 1 part(s) got no version') for note in model['warnings']) == 1
    assert not any('other' in part for part in model['assembly']['documents'].values())


@pytest.mark.parametrize('kind, gets', [
    ('offset_faces', True), ('move_face', True), ('fillet', True), ('chamfer', True), ('delete_faces', True),
    ('shell', True), ('combine', True), ('extrude', False), ('mirror', False)])
def test_the_kinds_of_steps_that_get_a_version(kind, gets, monkeypatch):
    clock, budget = Clock(monkeypatch), versions.Budget()
    part = clock.part(budget, 'Block', 3, kinds=['extrude', kind, 'extrude'])
    budget.run()
    assert begins(part) == (['Block2'] if gets else [])


def test_what_changes_no_body_is_no_step_that_a_version_saves(monkeypatch):
    clock, budget = Clock(monkeypatch), versions.Budget()
    none = clock.part(budget, 'Flat', 3, kinds=['fillet', 'sketch', 'construction_plane'])
    # Two steps on a body are behind the first fillet, not three.
    some = clock.part(budget, 'Block', 4, kinds=['fillet', 'sketch', 'fillet', 'extrude'])
    assert [cut.left for cut in budget._waiting[0].cuts] == [2, 1]
    budget.run()
    assert 'other' not in none and begins(some) == ['Block1', 'Block3']


def test_a_sketch_from_before_the_offset_stays_in_the_version_that_uses_it():
    sketch = fakes.box_sketch()
    part = exported(plate(lambda body: ('Sketch1', sketch, 'Plate', {}), grow(2),
                          lambda body: ('Cut1', cut(body(), sketch=sketch), 'Plate', {('Plate', 'Body1'): 1.5})))
    assert kinds(part) == ['sketch', 'base_step', 'offset_faces', 'extrude']
    assert kinds(part['other']) == ['sketch', 'base_step', 'extrude']
    assert part['other']['timeline'][2]['sketch'] == part['other']['timeline'][0]['id']


def test_a_shape_that_both_versions_store_is_written_once():
    design = plate(grow(2), lambda body: ('Extrude2', elsewhere(), 'Arm', {('Plate', 'Late'): 7}),
                   rounded(8, 'Round1', 'Late'))
    part = exported(design)
    assert kinds(part) == ['base_step', 'offset_faces', 'base_step', 'fillet']
    start, late, _ = part['other']['timeline']
    # No later step changes Body1, so behind the offset it has its finished shape already.
    assert start['step_bodies'] == [{'name': 'Body1', 'same_as': {'row': 'stored', 'body': 'Body1'}}]
    assert ('Body1', '2') in volumes(part['stored'])
    assert late['step_bodies'] == [{'name': 'Late', 'same_as': {'row': part['timeline'][2]['id'], 'body': 'Late'}}]
    assert sum(text.endswith('volume 7') for text in design.stored) == 1


def test_a_problem_in_the_second_reading_costs_only_the_version(monkeypatch):
    from extract.start_shape import StartShapes
    store = StartShapes.store_cut

    def busy(self, timeline):
        if self.ctx.until is not None:
            raise RuntimeError('Fusion is busy')
        return store(self, timeline)
    monkeypatch.setattr(StartShapes, 'store_cut', busy)
    part = exported(plate(grow(2), rounded(3, 'Round1')))
    assert kinds(part) == ['base_step', 'offset_faces', 'fillet']
    assert 'other' not in part
    assert 'Info: Plate: it has no version without Offset1: Fusion is busy' in part['warnings']


def test_a_part_without_components_inside_gets_its_version_too():
    design = plate(lambda body: ('Offset1', offset(body('Body1', 'Root')), 'Root', {('Root', 'Body1'): 2}),
                   lambda body: ('Offset2', offset(body('Body1', 'Root')), 'Root', {('Root', 'Body1'): 3}),
                   first=('Occurrence1', obj('Occurrence'), None, {('Root', 'Body1'): 1}), parts=())
    design.timeline._items[0].entity = obj('Snapshot')
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assert model['other']['without'] == ['Offset1']
    assert rows(model['other']) == [('base_step', 'Offset1 start'), ('offset_faces', 'Offset2')]


def test_a_linked_design_that_is_only_read_in_place_gets_no_version():
    from extract.model import _extract_part
    design = plate(grow(2), rounded(3, 'Round1'), parts=('Plate', 'Arm'))
    proxy = NS(timeline=design.timeline, allComponents=[design.parts['Plate']], userParameters=[], allParameters=[])
    first = versions.Reading()
    part = _extract_part(fakes.fake_app(), proxy, read_only=True, reading=first)
    assert not versions.Budget().add(part, design.parts['Plate'], first,
                                     lambda _: pytest.fail('a linked design was read again'))
    assert 'other' not in part


def test_a_linked_design_that_is_only_read_in_place_is_not_cut():
    from extract.model import _extract_part
    design = plate(odd(Body1=2), grow(3), parts=('Plate', 'Arm'))
    proxy = NS(timeline=design.timeline, allComponents=[design.parts['Plate']], userParameters=[], allParameters=[])
    for entry in design.timeline._items:
        entry.rollTo = lambda before: pytest.fail('a linked timeline was rolled')
    part = _extract_part(fakes.fake_app(), proxy, read_only=True, host=design)
    assert rows(part) == [('base_step', 'Plate')]
    assert not any('stay editable' in note or "couldn't be kept" in note for note in part['warnings'])


# What SolidCraft refuses is known only after the converter has run. The part is then read once more.

class Converter:
    """Stands in for both programs. `complete` stops at the steps in `refused`, gives another shape while one
    of `differs` is there, and finds a wrong body in the run with the number `spoiled`. It takes the version
    with the most steps that works, or else the finished shape, as the real one does."""

    def __init__(self, refused=(), differs=(), spoiled=None):
        self.refused, self.differs, self.spoiled = refused, differs, spoiled
        self.models, self.tried = [], False

    def settle(self, key, part):
        """Put the part's trial in the place of its steps, or say which step of it is refused."""
        trial = part.pop('trial', None)
        records = [record for record in part.get('tries', []) if record['id'] in (trial or {}).get('try_ids', [])]
        self.tried = self.tried or trial is not None
        for row in trial['timeline'] if trial else ():
            if row['name'] in self.refused:
                try_log.finish(records, 'refused', f"SolidCraft refused {row['name']}: no solid")
                return dict(part=key, refused=[dict(step=row['id'], name=row['name'], why='no solid')])
            if row['name'] in self.differs:
                try_log.finish(records, 'refused', 'volume is 5, not 4 (25% off)')
                return dict(part=key, refused=[dict(why='volume is 5, not 4 (25% off)')])
        if trial:
            try_log.finish(records, 'kept')
            part.update(timeline=trial['timeline'], warnings=trial['warnings'])
        return None

    def build(self, key, part):
        said = []
        for at, each in [(None, part), *enumerate(versions.of(part))]:
            records = [record for record in part.get('tries', []) if record['id'] in each.get('try_ids', [])]
            names = {row['name']: row.get('id') for row in each['timeline'] if row['kind'] == 'fillet'}
            if any(found.get('name') in names for found in said):
                try_log.finish(records, 'not reached', 'a previously refused step is still present')
                continue
            place = {} if at is None else {'version': at}
            stopped = next((name for name in names if name in self.refused), None)
            if stopped:
                try_log.finish(records, 'refused', f'SolidCraft refused {stopped}: no solid')
                said.append(dict(place, step=names[stopped], name=stopped, why='no solid'))
            elif any(name in names for name in self.differs):
                try_log.finish(records, 'refused', 'its steps give another shape: x')
                said.append(dict(place, why='its steps give another shape: x'))
            else:
                try_log.finish(records, 'kept')
                part.update(timeline=each['timeline'], warnings=each['warnings'])
                part.pop('other', None)
                return len(names), said and dict(place, part=key, refused=said)
        part['timeline'] = [part['stored']]
        part.pop('other', None)
        return 0, dict(part=key, refused=said)

    def __call__(self, args, **_):
        if args[1] == '--version':
            return NS(returncode=0, stdout='solidcraft-cli 0.70.0', stderr='')
        assert args[1] == 'complete'
        path, script = args[2], args[4]
        with open(path, encoding='utf-8') as source:
            model = json.load(source)
        validate(model)
        self.models.append(copy.deepcopy(model))
        trials = [said for key, part in model['assembly']['documents'].items() if (said := self.settle(key, part))]
        built = [self.build(key, part) for key, part in model['assembly']['documents'].items()]
        lost = [said for _, said in built if said]
        wrong = [0] if len(self.models) == self.spoiled else []
        if lost or trials or self.tried:
            model['check'] = dict(compared=True, wrong_bodies=wrong, extra_bodies=[],
                                  editable_steps=sum(steps for steps, _ in built), fell_back=lost,
                                  trials=trials)
        try_log.sync(model)
        with open(path, 'w', encoding='utf-8') as target:
            json.dump(model, target)
        name = os.path.basename(script)
        os.makedirs(script + '.bodies')
        with open(os.path.join(script + '.bodies', f'run{len(self.models)}.step'), 'w') as target:
            target.write('shape')
        with open(script, 'w', encoding='utf-8') as target:
            json.dump({'run': len(self.models), 'commands': [{'command': 'file.insert_step', 'params': {
                'path': f'{name}.bodies/run{len(self.models)}.step'}}]}, target)
        return NS(returncode=1 if wrong else 0, stdout='', stderr='')


@pytest.fixture
def looked(monkeypatch, tmp_path):
    """Exports a Plate with six fillets, and gives what came of it. The first reading gives it no version,
    as when its time has run out."""
    monkeypatch.setattr(versions, 'OFTEN_REFUSED', {})

    def look(converter, theirs=(), steps=None):
        for name in theirs:
            (tmp_path / name).mkdir()
            (tmp_path / name / 'notes.txt').write_text('mine')
        app = fakes.fake_app()
        document = app.activeDocument
        design = plate(*(steps or [rounded(n + 1, f'Round{n}') for n in range(1, 7)]))
        before = (design.timeline.markerPosition, design.timeline.count, len(design.root.occurrences))
        model = extract_preserving_design(app, design)
        result = runner.export_files(model, str(tmp_path / 'part.solidcraft.json'), runner=converter, environ={},
                                     which=lambda name: '/bin/' + name, again=runner.reading_again(app, design))
        assert (design.timeline.markerPosition, design.timeline.count, len(design.root.occurrences)) == before
        assert app.activeDocument is document and design.temporary == []
        part = next(each for each in model['assembly']['documents'].values()
                    if each['source']['document'] == 'Plate')
        with open(result['script_path'], encoding='utf-8') as source:
            run = json.load(source)['run']
        # Only the files of the result that stays are there, and the saved model is the one in memory.
        assert sorted(os.listdir(tmp_path)) == sorted([
            'part.model.json', 'part.solidcraft.json', 'part.solidcraft.json.bodies', *theirs])
        assert all((tmp_path / name / 'notes.txt').read_text() == 'mine' for name in theirs)
        assert os.listdir(tmp_path / 'part.solidcraft.json.bodies') == [f'run{run}.step']
        with open(result['model_path'], encoding='utf-8') as source:
            assert json.load(source) == model
        return NS(result=result, model=model, part=part, run=run,
                  steps=[row['name'] for row in part['timeline'] if row['kind'] == 'fillet'])
    return look


def test_a_refused_step_in_the_middle_gives_the_steps_behind_it_back(looked):
    converter = Converter(refused=['Round3'])
    made = looked(converter)
    assert made.steps == ['Round4', 'Round5', 'Round6']
    assert volumes(made.part['timeline'][0]) == [('Body1', '4')]  # as it is just after the refused fillet
    assert without('Round3', 3, 3, 'FilletFeature') in made.part['warnings']
    assert (made.result['validated'], made.run, len(converter.models)) == (True, 2, 2)
    assert any('keeps 3 more step(s) editable' in line for line in made.result['messages'])
    # Everything else in the model is as it was read the first time.
    first, second = converter.models
    for part in second['assembly']['documents'].values():
        part.pop('other', None)
        part.pop('fixed', None)  # the refused fillet as a fixed change
    for each in (first, second):
        for part in each['assembly']['documents'].values():
            part.pop('tries', None)
    assert first == second


@pytest.mark.parametrize('refused, runs', [(['Round3'], 2), ([], 1)])
def test_a_folder_that_was_there_before_the_export_is_never_deleted(looked, refused, runs):
    made = looked(Converter(refused=refused), theirs=['part.solidcraft.json.again', 'part.solidcraft.json.before'])
    assert (made.run, made.result['validated']) == (runs, True)


def test_the_note_about_a_file_error_holds_no_path(looked, monkeypatch):
    from extract import second_look

    def full(script_path):
        raise OSError(28, 'No space left on device', script_path)
    monkeypatch.setattr(second_look, '_own_folder', full)
    said = '\n'.join(looked(Converter(refused=['Round3'])).model['warnings'])
    assert 'is kept: No space left on device' in said and 'part.solidcraft.json' not in said


def test_two_refused_steps_in_one_part_take_two_more_rounds(looked):
    converter = Converter(refused=['Round2', 'Round4'])
    made = looked(converter)
    assert made.steps == ['Round5', 'Round6']
    assert (made.run, len(converter.models)) == (3, 3)
    # The version that still had the second refused step isn't built again.
    part = next(each for each in converter.models[-1]['assembly']['documents'].values() if 'other' in each)
    assert part['other']['without'] == ['Round2', 'Round4']


def unproven(monkeypatch, name):
    """The rounding `name` is one that Fusion doesn't prove, so only a trial of the part has it."""
    from extract import features, model
    read = model._FEATURES['FilletFeature']

    def reader(feature, tid, called, suppressed, ctx, **options):
        if called == name and not ctx.tries(called, 'nothing proves it'):
            raise features.Unsupported('nothing proves it')
        return read(feature, tid, called, suppressed, ctx, **options)
    monkeypatch.setitem(model._FEATURES, 'FilletFeature', reader)


def test_a_trial_is_read_again_from_behind_a_step_that_solidcraft_refuses(looked, monkeypatch):
    unproven(monkeypatch, 'Round5')
    converter = Converter(refused=['Round1', 'Round2'])
    made = looked(converter)
    # Without the trial only Round6 is left. The two refused steps cost one more run each.
    assert made.steps == ['Round3', 'Round4', 'Round5', 'Round6']
    assert (made.result['validated'], made.run, len(converter.models)) == (True, 3, 3)
    assert any('keeps 3 more step(s) editable' in line for line in made.result['messages'])


def test_a_trial_may_always_take_longer_than_the_first_reading():
    # A part that took ten minutes to read had only five for its trial, which could never be done.
    limits = [(0.1, 4), (10, 40), (75, 300), (100, 300), (110, 330), (576, 1728), (700, 1800)]
    assert [(took, versions._trial_time(took)) for took, _ in limits] == limits


def endings():
    """Each way in which the reading for a trial can go, and what the part then says."""
    def raising(error):
        def read(reading):
            raise error
        return read

    def giving(names, *more):
        def read(reading):
            reading.ctx = NS(tried=list(names), step_places={'t1': 1, 't2': 2})
            return dict(timeline=[dict(id='t1', kind='fillet', name='Round1'), *more], warnings=[])
        return read
    second = dict(id='t2', kind='fillet', name='Round2')
    return [
        (raising(versions.OutOfTime()), "couldn't be tried: it would take too long"),
        (raising(ValueError('no point')), "couldn't be tried: no point"),
        (giving([]), "couldn't be tried: an earlier step can't be exported"),
        (giving(['Round2']), 'trying the most likely reading of Round2 keeps no more steps editable'),
        (giving(['Round2'], dict(second, kind='unsupported')), 'keeps no more steps editable'),
        (giving(['Round2'], second), None),
    ]


@pytest.mark.parametrize('read, said', endings())
def test_no_reading_for_a_trial_ends_without_a_word(read, said):
    part = dict(timeline=[dict(id='t1', kind='fillet', name='Round1')], warnings=[])
    first = NS(took=1.0, shapes=None, said=[], ctx=NS(tried=['Round2'], step_places={'t1': 1, 't2': 2}))
    versions._read_trial(NS(part=part, first=first, read=read, name='Plate'), versions.Budget())
    if said is None:
        assert part['trial']['tries'] == ['Round2'] and part['warnings'] == []
    else:
        note, = part['warnings']
        assert 'trial' not in part and note.startswith('Info: Plate: ') and said in note


@pytest.mark.parametrize('refused, runs', [(['Round5'], 1), (['Round2', 'Round6'], 1)])
def test_a_trial_that_would_keep_no_more_steps_than_the_part_is_not_built_again(looked, monkeypatch, refused, runs):
    unproven(monkeypatch, 'Round5')
    converter = Converter(refused=refused)
    made = looked(converter)
    assert made.steps == ([] if 'Round6' in refused else ['Round6'])
    assert 'trial' not in made.part and len(converter.models) >= runs


def test_a_design_that_takes_long_to_check_is_not_read_again(looked, monkeypatch):
    from extract import second_look
    monkeypatch.setattr(second_look, '_limit', lambda took: -1.0)
    converter = Converter(refused=['Round3'])
    made = looked(converter)
    assert made.steps == [] and len(converter.models) == 1
    # The window says how many steps weren't tried, and each of them has that as its reason.
    assert "Info: Plate: not tried, because the time ran out: Round1, Round2, Round4, Round5, Round6" in made.model['warnings']
    line, = [line for line in made.result['messages'] if line.startswith('The time ran out: ')]
    assert "5 steps weren't tried, so they aren't editable." in line and 'Time Limit...' in line
    told = {each['step']: (each['outcome'], each['reason']) for each in made.model['check']['tries']}
    assert all(told[f'Round{number}'] == ('not reached', 'time ran out') for number in (1, 2, 4, 5, 6))


def test_a_design_with_a_long_first_run_still_gets_a_second_look():
    from extract import second_look
    # A run of 78 minutes had no time left for a second look, whatever that could have brought back.
    assert [second_look._limit(took) for took in (0, 60, 600, 4692)] == [1800, 1800, 1800, 14076]


def test_without_a_time_limit_nothing_ends_the_second_look_or_a_trial(monkeypatch):
    from extract import new_version, second_look
    monkeypatch.setattr(new_version, 'checker', lambda: NS(no_time_limit=True))
    assert second_look._limit(60) == versions._trial_time(60) == math.inf


def test_the_converter_runs_only_so_often(looked, monkeypatch):
    from extract import second_look
    monkeypatch.setattr(second_look, "RUNS", 4)
    converter = Converter(refused=[f'Round{n}' for n in range(1, 6)])
    made = looked(converter)
    assert (made.steps, made.run, len(converter.models)) == ([], 1, 4)


def test_a_result_that_makes_another_body_wrong_is_thrown_away(looked):
    converter = Converter(refused=['Round3'], spoiled=2)
    made = looked(converter)
    assert (made.steps, made.result['validated'], made.run, len(converter.models)) == ([], True, 1, 2)
    assert any('not every body that was right before is right then' in note for note in made.model['warnings'])


def test_nothing_is_read_again_when_nothing_was_refused(looked):
    converter = Converter()
    made = looked(converter)
    assert len(made.steps) == 6 and (made.run, len(converter.models)) == (1, 1)
    assert made.result['messages'] == []


def test_another_shape_is_tried_without_the_last_steps_twice(looked):
    converter = Converter(differs=['Round2'])
    made = looked(converter)
    # The first try begins behind the last step that has one behind it, and the second one step earlier.
    assert made.steps == ['Round5', 'Round6']
    assert (made.run, len(converter.models)) == (3, 3)


def test_another_shape_that_stays_is_tried_once(looked):
    converter = Converter(differs=['Round6'])
    made = looked(converter)
    assert (made.steps, made.run, len(converter.models)) == ([], 1, 2)


def test_an_error_in_the_second_reading_keeps_the_first_result(looked, monkeypatch):
    from extract import model as reading
    read = reading.extract_design

    def fails(app, design, *args, **options):
        if options.get('again'):
            design.timeline.markerPosition = 2
            raise RuntimeError('the design went away')
        return read(app, design, *args, **options)
    monkeypatch.setattr(reading, 'extract_design', fails)
    converter = Converter(refused=['Round3'])
    made = looked(converter)  # it checks the marker and the document
    assert (made.steps, made.result['validated'], made.run, len(converter.models)) == ([], True, 1, 1)
    assert 'the design went away' in made.result['messages'][-1]


def test_cancel_in_the_second_reading_keeps_the_first_result(looked):
    from extract import progress
    from test_runner import Window
    told, converter = [], Converter(refused=['Round3'])
    ui = NS(createProgressDialog=lambda: Window(told, cancel_at='again without'))
    with progress.reporting(progress.Dialog(ui)) as dialog:
        made = looked(converter)
        dialog.check()  # the export goes on
    assert any(line.startswith('Reading 1 part again without the steps that SolidCraft refused') for line in told)
    # From the second reading on, and not before it, the window says that nothing is lost by a click.
    first = next(n for n, line in enumerate(told) if 'again without' in line)
    assert told[first].endswith('\n' + progress.CANCEL_KEEPS)
    assert not any(progress.CANCEL_KEEPS in line for line in told[:first])
    assert (made.steps, made.result['validated'], made.run, len(converter.models)) == ([], True, 1, 1)
    assert 'was canceled' in made.result['messages'][-1]


def test_a_step_that_is_not_there_any_more_gives_no_version():
    design = plate(rounded(2, 'Round1'), rounded(3, 'Round2'))
    app = fakes.fake_app()
    model = extract_preserving_design(app, design)
    key = next(key for key, part in model['assembly']['documents'].items()
               if part['source']['document'] == 'Plate')
    ask = lambda name, document='Plate': runner.reading_again(app, design)(
        {key: {'document': document, 'without': [{'step': 't9', 'name': name}]}})
    assert list(ask('Round1')['versions']) == [key]  # the name is enough when only one step has it
    assert ask('Gone')['failed'][key] == 'its timeline has no step that is certainly Gone'
    assert ask('Round2')['failed'][key] == 'no step after it can be kept'
    assert ask('Round1', 'Lid')['failed'][key] == 'another part stands in its place now'


def test_a_part_that_is_read_again_brings_its_shape_after_each_step():
    design, _ = boxed(grow(2), rounded(3, 'Round1'), rounded(4, 'Round2'), odd(Body1=5), rounded(6, 'Round3'))
    app = fakes.fake_app()
    model = extract_preserving_design(app, design)
    key, part = next((key, part) for key, part in model['assembly']['documents'].items() if part.get('fixed'))
    assert 'step_shapes' not in part['fixed']  # one that is read for the first time doesn't need them
    found = runner.reading_again(app, design)({key: {'document': part['source']['document'], 'without': [
        {'step': 't4', 'name': 'Round1', 'why': 'the fillet is too large'}]}})
    version = found['fixed'][key]
    changes = {row['name']: row['reason'] for row in version['timeline'] if row['kind'] == 'fixed_change'}
    assert 'SolidCraft refused it: the fillet is too large' in changes['Round1'] and REASON in changes['Odd1']
    editable = [row['name'] for row in version['timeline'] if row['kind'] in ('extrude', 'offset_faces', 'fillet')]
    assert [row['name'] for row in version['step_shapes']] == editable
    assert editable[-2:] == ['Round2', 'Round3']


def test_removing_a_body_of_another_component_changes_nothing_here():
    sketch, extrude = own_box()
    away = ('Remove1', None, 'Plate', {('Arm', 'Body1'): None})
    first = ('Extrude1', elsewhere(), None, {('Arm', 'Body1'): 1})
    part = exported(plate(lambda body: (away[0], remove(body('Body1', 'Arm')), *away[2:]),
                          lambda body: sketch, lambda body: extrude, first=first))
    assert kinds(part) == ['sketch', 'extrude']
    assert any('only changes bodies of other components' in note for note in part['warnings'])


def moved_there(after, **placed):
    """A design whose Plate makes a body and then moves Arm's, which stands as `after` says."""
    sketch, extrude = own_box()
    matrix = [[1, 0, 0, 5], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]

    def move(body):
        return Late('MoveFeature', inputEntities=lambda: [body('Body1', 'Arm')()],
                    transform=NS(getCell=lambda row, column: matrix[row][column]))
    first = ('Extrude1', elsewhere(), 'Arm', {('Arm', 'Body1'): At(1, 0)})
    return plate(lambda body: sketch, lambda body: extrude,
                 lambda body: ('Move1', move(body), 'Plate', {('Arm', 'Body1'): after}), first=first)


@pytest.mark.parametrize('arm_goes, kept', [(5, True), (6, False)])
def test_a_move_of_bodies_of_two_components_is_divided_between_them(arm_goes, kept):
    sketch, extrude = own_box()
    matrix = [[1, 0, 0, 5], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    move = lambda body: Late('MoveFeature', inputEntities=lambda: [body('Body1')(), body('Body1', 'Arm')()],
                             transform=NS(getCell=lambda row, column: matrix[row][column]))
    design = plate(lambda body: sketch, lambda body: extrude,
                   lambda body: ('Move1', move(body), 'Plate', {('Plate', 'Body1'): At(1, 5), ('Arm', 'Body1'): At(2, arm_goes)}),
                   first=('Extrude1', elsewhere(), 'Arm', {('Arm', 'Body1'): At(2, 0)}))
    for part, goes in (('Plate', 5), ('Arm', arm_goes)):
        design.shapes[part, 'Body1'] = lambda marker, goes=goes: ([], [
            fakes.face('Plane', area, (x + (goes if marker > 3 else 0), y, 0)) for area, x, y in ((3, 0, 1), (4, 2, 0))])
    arm, own = exported(design, 'Arm'), exported(design)
    assert kinds(own) == ['sketch', 'extrude', 'move']
    assert (own['timeline'][-1]['bodies'], own['timeline'][-1]['matrix'][0]) == (['Body1'], [1, 0, 0, 50])
    if kept:
        assert kinds(arm) == ['base_step', 'move']
        assert (arm['timeline'][-1]['bodies'], arm['timeline'][-1]['matrix'][0]) == (['Body1'], [1, 0, 0, 50])
        assert any('it also moves bodies of another component (Body1)' in note for note in arm['warnings'])
    else:
        assert volumes(arm['timeline'][-1]) == [('Body1', '2 at 6')]
        assert any("the faces of Body1 aren't where its matrix puts them" in note for note in arm['warnings'])


def test_a_move_that_takes_a_body_along_without_listing_it_is_not_left_out():
    """Fusion names only the Plate's body, but the Arm's stands elsewhere after the step. Left out of the
    Arm, its body would silently stay where it was before."""
    sketch, extrude = own_box()
    matrix = [[1, 0, 0, 5], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    move = lambda body: Late('MoveFeature', inputEntities=lambda: [body('Body1')()],
                             transform=NS(getCell=lambda row, column: matrix[row][column]))
    design = plate(lambda body: sketch, lambda body: extrude,
                   lambda body: ('Move1', move(body), 'Plate', {('Plate', 'Body1'): At(1, 5), ('Arm', 'Body1'): At(2, 5)}),
                   first=('Extrude1', elsewhere(), 'Arm', {('Arm', 'Body1'): At(2, 0)}))
    arm = exported(design, 'Arm')
    assert volumes(arm['timeline'][-1]) == [('Body1', '2 at 5')]
    assert any("also changes Body1 of this part, but Fusion doesn't list that body" in note
               for note in arm['warnings']), arm['warnings']
    assert not any('only changes bodies of other components' in note for note in arm['warnings'])


def test_a_move_that_lists_only_a_body_that_stays_put_is_not_left_out():
    """Fusion names only the Plate's body, which stays where it is, and the Arm's moves."""
    sketch, extrude = own_box()
    matrix = [[1, 0, 0, 5], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    move = lambda body: Late('MoveFeature', inputEntities=lambda: [body('Body1')()],
                             transform=NS(getCell=lambda row, column: matrix[row][column]))
    design = plate(lambda body: sketch, lambda body: extrude,
                   lambda body: ('Move1', move(body), 'Plate', {('Arm', 'Body1'): At(2, 5)}),
                   first=('Extrude1', elsewhere(), 'Arm', {('Arm', 'Body1'): At(2, 0)}))
    arm = exported(design, 'Arm')
    assert volumes(arm['timeline'][-1]) == [('Body1', '2 at 5')]
    assert any("also changes Body1 of this part, but Fusion doesn't list that body" in note
               for note in arm['warnings']), arm['warnings']


def test_a_body_that_a_step_of_another_component_moves_is_stored_where_it_moved_to():
    design = moved_there(At(1, 5))
    arm = exported(design, 'Arm')
    assert volumes(arm['timeline'][-1]) == [('Body1', '1 at 5')]
    assert any("Move1: Move/Copy: it stands in another component, and the faces of its bodies can't be read" in note
               for note in arm['warnings']), arm['warnings']
    part = exported(design)
    assert kinds(part) == ['sketch', 'extrude']
    assert any('Move1: it only changes bodies of other components' in note for note in part['warnings'])


@pytest.mark.parametrize('before, after, same', [
    (((0, 0, 0), (0, 0, 0, 4, 3, 1)), ((2, 0, 0), (2, 0, 0, 6, 3, 1)), False),
    (((0, 0, 0), (-2, -1, 0, 2, 1, 1)), ((0, 0, 0), (-1, -2, 0, 1, 2, 1)), False),  # turned about its center
    (((0, 0, 0), (0, 0, 0, 4, 3, 1)), ((3e-7, 0, 0), (0, 0, 0, 4, 3, 1.00001)), True),
    ((None, None), ((2, 0, 0), None), True),  # nothing to compare
])
def test_a_body_that_only_moved_counts_as_changed(before, after, same):
    row = lambda place: {'Body1': [(1.0, 6.0, 6, *place)]}
    assert shared_steps._changed(row(before), row(after)) == (set() if same else {'Body1'})
    twins = lambda *places: {'Body1': [(1.0, 6.0, 6, *place) for place in places]}
    assert shared_steps._changed(twins(before, after), twins(after, before)) == set()


def test_a_step_on_a_body_of_another_component_keeps_the_finished_shape():
    first = ('Extrude1', elsewhere(), None, {('Arm', 'Body1'): 1, ('Plate', 'Body1'): 4})
    part = exported(plate(lambda body: ('Offset1', offset(body('Body1', 'Arm')), 'Plate', {}), first=first))
    assert kinds(part) == ['base_step']
    assert volumes(part['timeline'][0]) == [('Body1', '4')]
    assert any('works on a body of another component: Body1' in note for note in part['warnings'])


def offset_there(holder, *picks, seen=None):
    """A face offset made in Plate. Just before it Fusion gives the picked faces, and at the end
    of the timeline only the faces it made, `seen`."""
    faces = lambda chosen: lambda: [obj('BRepFace', body=holder[0].body(*pick), pointOnFace=pt(1, 1, 1))
                                    for pick in chosen]
    return Late('OffsetFacesFeature', distance=fakes.param(.1), inputFaces=faces(picks),
                faces=faces(picks if seen is None else seen))


def with_offset_there(*picks, seen=None):
    holder = []
    first = ('Extrude1', elsewhere(), None, {('Arm', 'Body1'): 1, ('Plate', 'Body1'): 4})
    changes = {pick: 9 for pick in picks}
    holder.append(plate(lambda body: ('Offset1', offset_there(holder, *picks, seen=seen), 'Plate', changes), first=first))
    return holder[0]


def test_a_face_offset_goes_to_the_part_whose_body_it_moves():
    part = exported(with_offset_there(('Arm', 'Body1')), 'Arm')
    assert kinds(part) == ['base_step', 'offset_faces']
    assert volumes(part['timeline'][0]) == [('Body1', '1')]
    assert part['timeline'][1]['faces'] == [[10, 10, 10]]
    # The part it was made in keeps its own body and says where the step went.
    part = exported(with_offset_there(('Arm', 'Body1')))
    assert kinds(part) == ['base_step']
    assert volumes(part['timeline'][0]) == [('Body1', '4')]
    assert not any(row['kind'] == 'unsupported' for row in part['timeline'])
    assert any('the step is exported with that part' in note for note in part['warnings'])


def test_a_face_offset_on_two_components_is_refused_in_both():
    # At the end only one of the two bodies still shows a face the step made.
    picks = ('Arm', 'Body1'), ('Plate', 'Body1')
    for document, other in (('Plate', 'Arm'), ('Arm', 'Plate')):
        part = exported(with_offset_there(*picks, seen=picks[:1]), document)
        assert kinds(part) == ['base_step']
        assert volumes(part['timeline'][0]) == [('Body1', '9')]
        assert any('works on a body of another component: Body1' in note for note in part['warnings'])


def cut(*bodies, operation=1, sketch=None):
    return Late('ExtrudeFeature', profile=fakes.profile_for(sketch), operation=operation, hasTwoExtents=False,
                participantBodies=lambda: [body() for body in bodies], taperAngle=fakes.param(0),
                extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)))


@pytest.mark.parametrize('operation,expected', [(1, ['sketch', 'base_step', 'extrude']), (0, ['base_step'])])
def test_a_cut_through_two_components_is_exported_for_this_part(operation, expected):
    sketch = fakes.box_sketch()
    first = ('Extrude1', elsewhere(), None, {('Arm', 'Body1'): 3, ('Plate', 'Body1'): 4})
    part = exported(plate(
        lambda body: ('Sketch1', sketch, 'Plate', {}),
        lambda body: ('Cut1', cut(body('Body1'), body('Body1', 'Arm'), operation=operation, sketch=sketch),
                      'Plate', {('Plate', 'Body1'): 2}), first=first))
    assert kinds(part) == expected
    if operation:
        assert part['timeline'][2]['targets'] == ['Body1']
        assert volumes(part['timeline'][1]) == [('Body1', '4')]
        assert any('also cuts bodies of another component (Body1)' in note for note in part['warnings'])
    else:  # a join would merge the two
        assert volumes(part['timeline'][0]) == [('Body1', '2')]
        assert any('works on a body of another component: Body1' in note for note in part['warnings'])


def test_two_bodies_with_one_name_are_refused():
    sketch, extrude = own_box()
    first = ('Extrude1', elsewhere(), 'Arm', {('Plate', 'Body1'): 1})
    part = exported(plate(lambda body: sketch, lambda body: extrude, grow(2), first=first))
    assert kinds(part) == ['base_step']
    assert any('two bodies of this part have the name Body1' in note for note in part['warnings'])


def test_children_of_the_component_stay_out_of_the_stored_shape():
    design = plate(grow(2))
    design.parts['Plate'].occurrences = [NS(name='Inner:1', component=design.component('Inner'),
        transform2=NS(asArray=lambda: CELLS), isLightBulbOn=True, isGrounded=False)]
    seen = []
    export = design.exportManager.execute
    design.exportManager.execute = lambda options: seen.append(options[1]) or export(options)
    assert kinds(exported(design)) == ['base_step', 'offset_faces']
    assert seen and all(component is not design.parts['Plate'] for component in seen)


@pytest.mark.parametrize('raises', [False, True])
def test_a_refused_roll_keeps_the_finished_shape(raises):
    design = plate(grow(2))

    def roll(before):
        design.timeline.markerPosition = 0
        if raises:
            raise RuntimeError("Didn't roll editing feature back")
        return False
    design.timeline.item(1).rollTo = roll
    part = exported(design)
    assert kinds(part) == ['base_step']
    assert volumes(part['timeline'][0]) == [('Body1', '2')]
    assert any("couldn't roll its timeline to just before" in note for note in part['warnings'])


def test_a_refused_roll_while_looking_for_the_maker_keeps_the_finished_shape():
    sketch, extrude = own_box('Own body')
    design = plate(lambda body: extrude,
                   lambda body: ('Extrude1', elsewhere(), 'Arm', {('Plate', 'Body1'): 1}),
                   lambda body: ('Hold', offset(body('Own body')), 'Plate', {}),
                   lambda body: ('Extrude2', elsewhere(), 'Arm', {('Plate', 'Late body'): 1}),
                   lambda body: ('Offset1', offset(body('Late body')), 'Plate', {('Plate', 'Late body'): 2}),
                   first=sketch)
    hold = design.timeline.item(3)
    plain = hold.rollTo
    hold.rollTo = lambda before: plain(before) if before else False
    part = exported(design)
    assert kinds(part) == ['base_step']
    assert ('Late body', '2') in volumes(part['timeline'][0])
    assert any('bodies just after Hold' in note for note in part['warnings'])


@pytest.mark.parametrize('other', [{}, {('Plate', 'Other'): 7}])
def test_a_shape_that_cannot_be_read_keeps_the_finished_shape(other):
    design = plate(grow(2), first=('Extrude1', elsewhere(), 'Arm', {('Plate', 'Body1'): 1, **other}))
    export = design.export

    def fail_when_rolled_back(options):
        if design.timeline.markerPosition != design.timeline.count:
            raise RuntimeError('no STEP file')
        return export(options)
    design.exportManager.execute = fail_when_rolled_back
    part = exported(design)
    assert kinds(part) == ['base_step']
    assert volumes(part['timeline'][0])[0] == ('Body1', '2')
    assert any('no earlier step of this part makes Body1' in note and 'no STEP file' in note
               for note in part['warnings'])


@pytest.mark.parametrize('other', [{}, {('Plate', 'Other'): 7}])
def test_a_cancel_halfway_leaves_the_design_unchanged(other):
    # With a second body the shape goes through a temporary component, which must be gone again.
    design = plate(grow(2), first=('Extrude1', elsewhere(), 'Arm', {('Plate', 'Body1'): 1, **other}))
    design.fail = KeyboardInterrupt()
    before = (design.timeline.markerPosition, design.timeline.count, len(design.root.occurrences))
    with pytest.raises(KeyboardInterrupt):
        extract_preserving_design(fakes.fake_app(), design)
    assert (design.timeline.markerPosition, design.timeline.count, len(design.root.occurrences)) == before
    assert design.temporary == []


def test_a_surface_is_not_stored_as_a_solid():
    design = plate(grow(2))
    type(design.body('Plate', 'Body1')).isSolid = False
    part = exported(design)
    assert any('Body1 is a surface, not a solid' in note for note in part['warnings'])


@pytest.mark.parametrize('kind', ['offset_faces', 'remove'])
def test_a_linked_design_is_never_rolled(kind):
    from extract.common import Context
    from extract.start_shape import StartShapes
    design = NS(allComponents=[NS(name='Plate', entityToken='plate')])

    def roll(*_):
        raise AssertionError('a linked timeline was rolled')
    starts = StartShapes(design, Context(), NS(), roll, True)
    entry = dict(kind=kind, suppressed=False)
    if kind == 'remove':  # the emitter skips it by name and goes on, as before
        assert starts.prepare(NS(), NS(), 't1', 'Step', entry, False) is None
    else:
        with pytest.raises(features.Unsupported, match='linked design'):
            starts.prepare(NS(), NS(), 't1', 'Step', entry, False)


def test_a_part_without_components_inside_uses_the_same_rule():
    design = plate(lambda body: ('Offset1', offset(body('Body1', 'Root')), 'Root', {('Root', 'Body1'): 2}),
                   first=('Occurrence1', obj('Occurrence'), None, {('Root', 'Body1'): 1}), parts=())
    design.timeline._items[0].entity = obj('Snapshot')
    model = extract_design(fakes.fake_app(), design)
    assert [row['kind'] for row in model['timeline']] == ['base_step', 'offset_faces']
    assert volumes(model['timeline'][0]) == [('Body1', '1')]


@pytest.mark.parametrize('raises', [False, True])
def test_a_first_cut_that_names_no_body_stores_every_body_there(raises):
    def unstated():
        if raises:
            raise RuntimeError('participants are unavailable')
        return []
    sketch = fakes.box_sketch()
    feature = cut(sketch=sketch)
    feature.late['participantBodies'] = unstated
    first = ('Extrude1', elsewhere(), 'Arm', {('Plate', 'Body1'): 1, ('Plate', 'Other'): 7})
    design = plate(lambda body: ('Sketch1', sketch, 'Plate', {}),
                   lambda body: ('Cut1', feature, 'Plate', {('Plate', 'Body1'): .5}), first=first)
    if raises:  # the extrude reader needs the list itself, so the finished shape stays
        assert volumes(exported(design)['timeline'][0]) == [('Body1', '0.5'), ('Other', '7')]
    else:
        part = exported(design)
        assert kinds(part) == ['sketch', 'base_step', 'extrude']
        assert volumes(part['timeline'][1]) == [('Body1', '1'), ('Other', '7')]


def test_a_box_cut_without_an_operation_starts_from_the_body_it_changed():
    # A box of 8 cm3 inside a body of 64 cm3 that a step of another component made.
    corners = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    faces = [NS(geometry=obj('Plane', origin=pt(*[end * (i == axis) for i in range(3)]),
                             normal=pt(*[int(i == axis) for i in range(3)])),
                vertices=[NS(geometry=pt(*p)) for p in corners if p[axis] == end])
             for axis in range(3) for end in (-1, 1)]
    design = plate(lambda body: ('Box1', obj('BoxFeature', faces=faces), 'Plate', {('Plate', 'Body1'): 56}),
                   first=('Extrude1', elsewhere(), 'Arm', {('Plate', 'Body1'): 64}))
    design.body('Plate', 'Body1').vertices = []
    part = exported(design)
    assert kinds(part) == ['sketch', 'base_step', 'extrude']
    assert volumes(part['timeline'][1]) == [('Body1', '64')]
    assert part['timeline'][-1]['operation'] == 'cut'
    assert part['timeline'][-1]['targets'] == ['Body1']


# A step stands in one component but can change the bodies of others too. Each part gets its share.

def two_parts(step, plate_after=3.9, arm_after=2.9, later=()):
    """Plate (volume 4) and Arm (volume 3), each made by steps of its own, then `step`, which stands
    in Arm and leaves them at the given volumes; None leaves a body as it was."""
    holder = []
    body = lambda part: holder[0].body(part, 'Body1')
    made = own_box(volume=4)
    other = fakes.box_sketch('sk2')
    arm = Late('ExtrudeFeature', profile=fakes.profile_for(other), operation=3, hasTwoExtents=False,
               bodies=lambda: [NS(name='Body1')], taperAngle=fakes.param(0),
               extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)))
    changes = {(part, 'Body1'): volume for part, volume in (('Plate', plate_after), ('Arm', arm_after))
               if volume is not None}
    holder.append(Design(('Plate', 'Arm'), made + [
        ('Sketch2', other, 'Arm', {}), ('Own2', arm, 'Arm', {('Arm', 'Body1'): 3}),
        ('Step1', step(body), 'Arm', changes), *[make(body) for make in later]]))
    return holder[0]


def edge(body, part, x):
    return obj('BRepEdge', body=body(part), pointOnEdge=pt(x, 0, 0))


def rounding(kind, *picks):
    """A fillet or chamfer with one edge set; `picks` are (component, x) of its edges."""
    def make(body):
        edges = lambda: [edge(body, part, x) for part, x in picks]
        if kind == 'fillet':
            return Late('FilletFeature', edgeSets=lambda: [obj(
                'ConstantRadiusFilletEdgeSet', radius=fakes.param(.25), edges=edges(), isTangentChain=False)])
        return Late('ChamferFeature', edgeSets=lambda: [obj(
            'EqualDistanceChamferEdgeSet', distance=fakes.param(.25), edges=edges(), isTangentChain=False)])
    return make


def points(row):
    edges = row['edge_sets'][0]['edges'] if row['kind'] == 'fillet' else row['edges']
    return [(e['point'] if isinstance(e, dict) else e)[0] for e in edges]


@pytest.mark.parametrize('kind', ['fillet', 'chamfer'])
def test_each_part_gets_its_own_edges_of_a_rounding(kind):
    step = rounding(kind, ('Arm', 1), ('Plate', 2))
    for document, x in (('Plate', 20), ('Arm', 10)):
        part = exported(two_parts(step), document)
        assert kinds(part) == ['sketch', 'extrude', kind]
        assert points(part['timeline'][2]) == [x]


def test_a_part_whose_edges_the_step_does_not_list_keeps_its_finished_shape_and_says_why():
    design = two_parts(rounding('fillet', ('Arm', 1)))
    part = exported(design)
    assert kinds(part) == ['base_step']
    assert volumes(part['timeline'][0]) == [('Body1', '3.9')]
    assert any('Step1' in note and 'component Arm' in note for note in part['warnings'])
    assert kinds(exported(design, 'Arm')) == ['sketch', 'extrude', 'fillet']


def test_a_step_that_changes_one_part_stays_with_it():
    design = two_parts(rounding('fillet', ('Arm', 1)), plate_after=None)
    assert kinds(exported(design)) == ['sketch', 'extrude']
    assert kinds(exported(design, 'Arm')) == ['sketch', 'extrude', 'fillet']


def test_a_rounding_of_the_other_part_only_is_left_to_that_part():
    design = two_parts(rounding('fillet', ('Plate', 2)), arm_after=None)
    assert kinds(exported(design)) == ['sketch', 'extrude', 'fillet']
    arm = exported(design, 'Arm')
    assert kinds(arm) == ['sketch', 'extrude']
    assert any('Step1' in note and 'exported with' in note for note in arm['warnings'])


@pytest.mark.parametrize('health, said', [(2, 'it failed in Fusion'), (4, 'Fusion never computed it')])
def test_an_uncomputed_step_costs_only_the_part_that_it_changes(health, said):
    design = two_parts(lambda body: failing()(body)[1], arm_after=None)
    for name in ('Plate', 'Arm'):
        design.body(name, 'Body1').boundingBox = NS(minPoint=pt(0, -1, -1), maxPoint=pt(10, 1, 1))
        design.body(name, 'Body1').vertices = Counted(8)
        design.shapes[name, 'Body1'] = lambda marker: (Counted(12), Counted(6))
    for *_, changes in design.steps:
        changes.update({key: At(volume, 5) for key, volume in changes.items()})
    marked(design, 'Step1', health)
    arm = exported(design, 'Arm')
    assert kinds(arm) == ['sketch', 'extrude']
    assert arm['warnings'] == [f'Info: Step1: {said} and changes no body of this part there, so it is left out'
                               if health == 2 else
                               f'Info: Step1: {said} and it changes no body of this part there, so it is left out']
    plate = exported(design)
    assert kinds(plate) == ['base_step']
    assert volumes(plate['timeline'][0]) == [('Body1', str(At(3.9, 5)))]
    assert any(f"{said}, but it can't be left out: it changes Body1" in note
               for note in plate['warnings'])


@pytest.mark.parametrize('changes', [(True, False), (True, True), (False, False)])
def test_uncomputed_step_is_left_out_separately_in_each_part(changes):
    design = two_parts(lambda body: failing()(body)[1],
                       plate_after=3.5 if changes[0] else None, arm_after=2.5 if changes[1] else None)
    for name in ('Plate', 'Arm'):
        design.body(name, 'Body1').boundingBox = NS(minPoint=pt(0, -1, -1), maxPoint=pt(10, 1, 1))
        design.body(name, 'Body1').vertices = Counted(8)
        design.shapes[name, 'Body1'] = lambda marker: (Counted(12), Counted(6))
    for *_, changed_bodies in design.steps:
        changed_bodies.update({key: At(volume, 5) for key, volume in changed_bodies.items()})
    marked(design, 'Step1', 4)
    for name, changed in zip(('Plate', 'Arm'), changes):
        part = exported(design, name)
        assert kinds(part) == (['base_step'] if changed else ['sketch', 'extrude'])
        if changed or name == 'Arm' or any(changes):
            assert any(('but it can\'t be left out' if changed else 'so it is left out') in note
                       for note in part['warnings'])


TURNED = (0, -1, 0, 7, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)  # a quarter turn about Z, and moved


@pytest.mark.parametrize('cells', [CELLS, TURNED])
def test_each_changed_part_gets_a_trial_from_its_own_faces(cells):
    from test_unread import Refusing
    feature = Refusing(obj('ExtrudeFeature', isSolid=True, hasTwoExtents=False, isThinExtrude=False),
                       'operation', 'profile')
    design = two_parts(lambda body: feature)
    design.root.occurrences[0].transform2 = NS(asArray=lambda: cells)
    def cap(x):
        corners = [pt(x, y, z) for y, z in ((-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5))]
        edges = [NS(geometry=obj('Line3D', startPoint=a, endPoint=b))
                 for a, b in zip(corners, corners[1:] + corners[:1])]
        return obj('BRepFace', geometry=obj('Plane', normal=pt(1, 0, 0), origin=pt(x, 0, 0)),
                   area=1., centroid=pt(x, 0, 0), pointOnFace=pt(x, 0, 0),
                   boundingBox=NS(minPoint=pt(x, -.5, -.5), maxPoint=pt(x, .5, .5)),
                   loops=[NS(isOuter=True, edges=edges)])
    for *_, changes in design.steps:
        changes.update({key: At(volume, 5 if volume in (3, 4) else
                                ((4 if key[0] == 'Plate' else 3) * 5 - .1 * 7.05) / volume)
                        for key, volume in changes.items()})
    for name in ('Plate', 'Arm'):
        design.body(name, 'Body1').boundingBox = NS(minPoint=pt(0, -1, -1), maxPoint=pt(10, 1, 1))
        design.body(name, 'Body1').vertices = Counted(8)
        design.shapes[name, 'Body1'] = lambda marker: (Counted(12), [cap(8 if marker <= 4 else 7)])
    marked(design, 'Step1', 4)
    for name in ('Plate', 'Arm'):
        part = exported(design, name)
        assert kinds(part) == ['base_step']
        assert 'trial' in part, part['warnings']
        trial = part['trial']
        assert trial['tries'] == ['Step1']
        assert kinds(trial) == ['sketch', 'extrude', 'sketch', 'extrude']
        assert trial['timeline'][-1]['operation'] == 'cut'
        assert trial['timeline'][-1]['targets'] == ['Body1']


@pytest.mark.parametrize('cells, went', [(CELLS, (2, 0)), (TURNED, (0, -2)), (TURNED, (2, 0))])
def test_a_trial_moves_the_bodies_that_a_move_in_another_component_changes(monkeypatch, cells, went):
    """The step's matrix is stated in its own component. Each part gets the move as its own space shows it."""
    move = lambda body: Late('MoveFeature', inputEntities=lambda: [body('Arm')], isCopy=False, definition=obj(
        'MoveFeatureFreeMoveDefinition', transform=fakes.matrix([[1, 0, 0, 2], [0, 1, 0, 0], [0, 0, 1, 0]])))
    design = two_parts(move)
    design.root.occurrences[0].transform2 = NS(asArray=lambda: cells)
    design.shapes['Plate', 'Body1'] = lambda marker: ([], [
        fakes.face('Plane', area, (x + (went[0] if marker > 4 else 0), y + (went[1] if marker > 4 else 0), 0))
        for area, x, y in ((3, 0, 1), (4, 2, 0))])
    plate = exported(design)
    assert any("Step1" in note and "doesn't list that body" in note for note in plate['warnings']), plate['warnings']
    monkeypatch.setattr('extract.common.Context.tries', lambda ctx, name, why: True)
    plate = exported(design)
    if cells is TURNED and went == (2, 0):  # no space puts the faces there
        assert 'move' not in kinds(plate)
        assert any("the faces of Body1 aren't where its matrix puts them" in note for note in plate['warnings'])
        return
    assert kinds(plate) == ['sketch', 'extrude', 'move'], plate['warnings']
    step = plate['timeline'][-1]
    assert step['bodies'] == ['Body1']
    assert [row[3] for row in step['matrix'][:3]] == [10 * went[0], 10 * went[1], 0]


def through(body):
    sketch = fakes.box_sketch('sk3')
    sketch.name = 'Sketch3'
    return cut(lambda: body('Arm'), lambda: body('Plate'), sketch=sketch)


def test_a_cut_through_two_parts_cuts_each_in_its_own_part():
    for document in ('Plate', 'Arm'):
        part = exported(two_parts(through, 3.5, 2.5), document)
        assert [row['kind'] for row in part['timeline'] if row['kind'] != 'sketch'] == ['extrude', 'extrude']
        assert part['timeline'][-1]['operation'] == 'cut'
        assert part['timeline'][-1]['targets'] == ['Body1']


def drawn_in_arm(design):
    """The sketch of `through` as one of the component the step stands in."""
    design.steps[-1][1].profile.parentSketch.parentComponent = design.parts['Arm']
    return design


def test_a_cut_between_components_that_stand_apart_is_moved_over_with_its_sketch():
    design = drawn_in_arm(two_parts(through, 3.5, 2.5))
    apart = [1, 0, 0, 5, *CELLS[4:]]
    design.root.occurrences[1].transform2 = NS(asArray=lambda: apart)
    for document, x in (('Plate', 50), ('Arm', 0)):
        part = exported(design, document)
        assert kinds(part) == ['sketch', 'extrude', 'sketch', 'extrude'], part['warnings']
        assert part['timeline'][2]['plane']['origin'] == pytest.approx([x, 0, 0])
        assert part['timeline'][3]['targets'] == ['Body1']


def test_deleted_faces_on_two_parts_go_to_the_part_each_is_on():
    def deleting(*picks):
        return lambda body: Late('DeleteFaceFeature', deletedFaces=lambda: [
            obj('BRepFace', body=body(part), pointOnFace=pt(x, 1, 1)) for part, x in picks])
    design = two_parts(deleting(('Plate', 1), ('Arm', 2)))
    for document, x in (('Plate', 10), ('Arm', 20)):
        part = exported(design, document)
        assert kinds(part) == ['sketch', 'extrude', 'delete_faces'], part['warnings']
        assert part['timeline'][2]['faces'] == [[x, 10, 10]]
    notes = exported(two_parts(deleting(('Arm', 2))))['warnings']
    assert any('Step1' in note and 'none of its faces is on this part' in note for note in notes), notes


def test_a_step_that_cannot_be_split_is_named_and_later_steps_stay():
    shell = lambda body: Late('ShellFeature', inputEntities=lambda: [body('Arm')])
    later = lambda body: ('Round2', rounding('fillet', ('Plate', 5))(body), 'Plate', {('Plate', 'Body1'): 3.4})
    part = exported(two_parts(shell, later=[later]))
    assert kinds(part) == ['base_step', 'fillet']
    assert volumes(part['timeline'][0]) == [('Body1', '3.9')]
    assert any('Step1' in note and "can't be split" in note and 'component Arm' in note
               for note in part['warnings'])


# Fusion lists the edges of one part only, so the other part's are worked out from its own shape.

def line(edge):
    """Give an edge of the block the curve evaluator of a straight line."""
    a, b = (xyz(v.geometry) for v in (edge.startVertex, edge.endVertex))
    at = lambda t: pt(*[p + t * (q - p) for p, q in zip(a, b)])
    edge.evaluator = NS(getParameterExtents=lambda: (True, 0, 1), getPointAtParameter=lambda t: (True, at(t)),
                        getStrokes=lambda low, high, _: (True, [at(low), at(high)]))


def flat(block, a, b, distance):
    """The face a chamfer makes of the edge between two faces of the block."""
    normal = [0, 0, 0]
    middle = [size / 2 for size in SIZE]
    for axis, end in (a, b):
        normal[axis] = (1 if end else -1) / math.sqrt(2)
        middle[axis] = end * SIZE[axis] - (1 if end else -1) * distance / 2
    return obj('BRepFace', geometry=obj('Plane'), edges=[],
               evaluator=evaluator(lambda p: tuple(middle), lambda p: tuple(normal), lambda p: True))


def shaped(design, at_step, kind, *sides, proven=True):
    """Give Plate's body the shape of a block before the step, and with the edges between `sides`
    rounded or cut after it."""
    block = Block()
    for one in block.edges.values():
        line(one)
    for face in block.faces.values():
        face.geometry = obj('Plane')
    pairs = [(TOP, side) for side in sides]
    made = []
    for a, b in pairs:
        if kind == 'fillet':
            face = block.round(a, b, .25)
            face.geometry = obj('Cylinder', radius=.25 if proven else .3)
        else:
            face = flat(block, a, b, .25)
        made.append(face)
    gone = [block.edge(a, b) for a, b in pairs]
    before = list(block.edges.values()), list(block.faces.values())
    after = [one for one in before[0] if one not in gone], before[1] + made
    design.shapes['Plate', 'Body1'] = lambda marker: before if marker <= at_step else after
    return [[10 * c for c in xyz(one.pointOnEdge)] for one in gone]


@pytest.mark.parametrize('kind', ['fillet', 'chamfer'])
@pytest.mark.parametrize('sides', [[LEFT], [LEFT, RIGHT]])
def test_the_edges_fusion_does_not_list_are_worked_out_and_proven(kind, sides):
    design = two_parts(rounding(kind, ('Arm', 1)))
    wanted = shaped(design, 4, kind, *sides)
    part = exported(design)
    assert kinds(part) == ['sketch', 'extrude', kind]
    row = part['timeline'][2]
    edges = [e['point'] for e in row['edge_sets'][0]['edges']] if kind == 'fillet' else row['edges']
    assert [v for e in sorted(edges) for v in e] == pytest.approx([v for e in sorted(wanted) for v in e])
    assert (row['edge_sets'][0]['radius_mm'] if kind == 'fillet' else row['distance_mm']) == 2.5
    assert any('worked out from its faces' in note and 'component Arm' in note for note in part['warnings'])


def test_edges_that_the_new_faces_do_not_prove_keep_the_finished_shape():
    design = two_parts(rounding('fillet', ('Arm', 1)))
    shaped(design, 4, 'fillet', LEFT, proven=False)
    part = exported(design)
    assert kinds(part) == ['base_step']
    assert any("don't prove them" in note and 'Step1' in note and 'component Arm' in note
               for note in part['warnings'])


def with_on(step, **attrs):
    def make(body):
        feature = step(body)
        for name, value in attrs.items():
            setattr(feature, name, value)
        return feature
    return make


@pytest.mark.parametrize('corner, sides, kept', [
    (2, [LEFT, RIGHT], True), (2, [LEFT, FRONT], True), (3, [LEFT, RIGHT], True), (3, [LEFT, FRONT], False)])
def test_worked_out_chamfer_edges_that_meet_need_a_corner_that_can_be_made(corner, sides, kept):
    design = two_parts(with_on(rounding('chamfer', ('Arm', 1)), cornerType=corner))
    shaped(design, 4, 'chamfer', *sides)
    part = exported(design)
    assert kinds(part) == (['sketch', 'extrude', 'chamfer'] if kept else ['base_step'])
    assert any("neither the default nor the mitered kind" in note for note in part['warnings']) is not kept


def test_a_rule_fillet_of_the_other_part_only_gives_this_part_no_empty_fillet():
    def rule(body):
        return Late('FilletFeature', filletFeatureType=1, edgeSets=None, ruleFilletSettings=lambda: NS(
            isConstantRadius=True, topologyType=0, ruleType=0, radius=fakes.param(.25),
            facesOrFeatures=[obj('BRepFace', body=body('Arm'), edges=[])]))
    part = exported(two_parts(rule))
    assert kinds(part) == ['base_step']
    assert any('Step1' in note and "can't be worked out" in note for note in part['warnings'])


def test_a_cut_that_lists_one_part_goes_to_every_part_it_changes():
    sketch = fakes.box_sketch('sk3')
    sketch.name = 'Sketch3'
    design = two_parts(lambda body: cut(lambda: body('Arm'), sketch=sketch), 3.5, 2.5)
    for document in ('Plate', 'Arm'):
        row = exported(design, document)['timeline'][-1]
        assert (row['kind'], row['operation'], row['targets']) == ('extrude', 'cut', ['Body1'])


@pytest.mark.parametrize('marks', [True, False])
def test_a_body_is_measured_at_each_marker_even_with_change_marks(marks, monkeypatch):
    design = two_parts(rounding('fillet', ('Arm', 1), ('Plate', 2)))
    design.marks = marks
    measured, signature = [], shared_steps._signature
    monkeypatch.setattr(shared_steps, '_signature', lambda body: measured.append(body.name) or signature(body))
    exported(design)
    # Three positions for the first body's part, two for the second, regardless of marks.
    assert len(measured) == 5


def lost_offset(*parts):
    """An offset, standing in Arm, whose faces are gone at the end of the timeline, so only the
    bodies around it tell where it went."""
    def make(body):
        faces = lambda: [obj('BRepFace', body=body(part), pointOnFace=pt(1, 1, 1)) for part in parts]
        return Late('OffsetFacesFeature', distance=fakes.param(.1), inputFaces=faces, faces=lambda: [])
    return make


def test_a_face_offset_goes_to_the_one_part_whose_body_it_changes():
    design = two_parts(lost_offset('Plate'), arm_after=None)
    plate_part = exported(design)
    assert kinds(plate_part) == ['sketch', 'extrude', 'offset_faces']
    assert plate_part['timeline'][2]['distance_mm'] == 1
    arm = exported(design, 'Arm')
    assert kinds(arm) == ['sketch', 'extrude']
    assert any('the step is exported with that part' in note for note in arm['warnings'])


def test_a_face_offset_that_shows_no_change_on_the_picked_body_says_why():
    design = two_parts(lost_offset('Plate'), plate_after=None, arm_after=None)
    assert any('it offsets faces of component Plate, and Fusion showed no body of that component change'
               in note for note in exported(design, 'Arm')['warnings'])


def test_one_face_offset_across_two_components_says_it_cannot_be_split():
    design = two_parts(lost_offset('Plate', 'Arm'))
    for document in ('Plate', 'Arm'):
        notes = exported(design, document)['warnings']
        assert any("can't be split between their parts" in note for note in notes), notes


# A step of the top component on a part that is moved and turned: read in the part's own frame.

# A quarter turn about Z, then moved by (50, 20, 30) mm; Fusion's numbers are in cm.
TURNED = [0, -1, 0, 5, 1, 0, 0, 2, 0, 0, 1, 3, 0, 0, 0, 1]


def top_sketch():
    sketch = fakes.box_sketch('top')
    sketch.name = 'TopSketch'
    return sketch


def from_top(*steps, sketch=None, turned=('Arm',)):
    """Plate (volume 4) and Arm (volume 3), each made by steps of its own, then `steps` of the top
    component, which holds no body. A step is (name, make(body), changes)."""
    holder = []
    body = lambda part: holder[0].body(part, 'Body1')
    arm_sketch = fakes.box_sketch('sk2')
    arm = Late('ExtrudeFeature', profile=fakes.profile_for(arm_sketch), operation=3, hasTwoExtents=False,
               bodies=lambda: [NS(name='Body1')], taperAngle=fakes.param(0),
               extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)))
    sketch = sketch or top_sketch()
    holder.append(Design(('Plate', 'Arm'), own_box(volume=4) + [
        ('Sketch2', arm_sketch, 'Arm', {}), ('Own2', arm, 'Arm', {('Arm', 'Body1'): 3}),
        ('TopSketch', sketch, 'Root', {}),
        *[(name, make(body), 'Root', {(part, 'Body1'): volume for part, volume in changes.items()})
          for name, make, changes in steps]]))
    design = holder[0]
    design.root.allOccurrences = design.root.occurrences
    for occurrence in design.root.occurrences:
        if occurrence.component.name in turned:
            occurrence.transform2 = NS(asArray=lambda: TURNED)
    return design, sketch


def top_cut(sketch, *parts, **attrs):
    def make(body):
        feature = cut(*[lambda part=part: body(part) for part in parts], sketch=sketch)
        feature.late.update(attrs)
        return feature
    return make


def assert_moved_into_the_turned_part(row):
    assert row['plane']['origin'] == pytest.approx([-20, 50, -30])
    assert row['plane']['x_dir'] == pytest.approx([0, -1, 0])
    assert row['plane']['y_dir'] == pytest.approx([1, 0, 0])


def test_a_cut_from_the_top_component_into_a_turned_part_is_moved_over_with_its_later_steps():
    sketch = top_sketch()
    design, _ = from_top(('Cut1', top_cut(sketch, 'Arm'), {'Arm': 2.5}),
                         ('Round1', rounding('fillet', ('Arm', 1)), {'Arm': 2.4}),
                         ('Offset1', lost_offset('Arm'), {'Arm': 2.6}), sketch=sketch)
    part = exported(design, 'Arm')
    assert kinds(part) == ['sketch', 'extrude', 'sketch', 'extrude', 'fillet', 'offset_faces']
    own, moved, row = part['timeline'][0], part['timeline'][2], part['timeline'][3]
    assert_moved_into_the_turned_part(moved)
    assert own['plane']['origin'] == pytest.approx([0, 0, 0])
    assert (row['sketch'], row['operation'], row['targets']) == (moved['id'], 'cut', ['Body1'])
    assert row['extent'] == part['timeline'][1]['extent']
    assert points(part['timeline'][4]) == [10]
    assert part['timeline'][5]['faces'] == [[10, 10, 10]]
    assert any('sketch TopSketch stands in component Root' in note for note in part['warnings'])
    assert kinds(exported(design)) == ['sketch', 'extrude']


def placed_twice(design):
    occurrences = design.root.occurrences
    occurrences.append(NS(name='Arm:2', component=design.parts['Arm'], transform2=NS(asArray=lambda: TURNED),
                          isLightBulbOn=True, isGrounded=False))
    occurrences[1].transform2 = NS(asArray=lambda: CELLS)
    return occurrences[2]


@pytest.mark.parametrize('through', [1, 2, 0])
def test_a_part_placed_twice_takes_the_placement_the_cut_reaches_it_through(through):
    sketch, seen = top_sketch(), []
    proxy = lambda occurrence: NS(name='Body1', parentComponent=occurrence.component, assemblyContext=occurrence)
    reached = lambda: [proxy(occurrence) for occurrence in seen]
    design, _ = from_top(('Cut1', top_cut(sketch, 'Arm', participantBodies=reached), {'Arm': 2.5}),
                         sketch=sketch, turned=())
    second = placed_twice(design)
    seen += {1: [second], 2: [design.root.occurrences[1], second], 0: []}[through]
    part = exported(design, 'Arm')
    if through == 1:
        assert kinds(part) == ['sketch', 'extrude', 'sketch', 'extrude']
        assert_moved_into_the_turned_part(part['timeline'][2])
        return
    assert kinds(part) == ['base_step']
    why = 'reaches it through 2 of its occurrences' if through else "doesn't say through which occurrence"
    assert any('Cut1' in note and why in note for note in part['warnings']), part['warnings']


def test_a_sketch_that_two_parts_use_is_copied_into_each():
    sketch = top_sketch()
    design, _ = from_top(('Cut1', top_cut(sketch, 'Arm'), {'Arm': 2.5}),
                         ('Cut2', top_cut(sketch, 'Plate'), {'Plate': 3.5}), sketch=sketch)
    plate_part, arm = exported(design), exported(design, 'Arm')
    for part in (plate_part, arm):
        assert kinds(part) == ['sketch', 'extrude', 'sketch', 'extrude']
    assert plate_part['timeline'][2]['plane']['origin'] == pytest.approx([0, 0, 0])
    assert_moved_into_the_turned_part(arm['timeline'][2])


def test_a_cut_through_two_moved_parts_is_a_cut_of_its_own_in_each():
    sketch = top_sketch()
    design, _ = from_top(('Cut1', top_cut(sketch, 'Arm', 'Plate'), {'Arm': 2.5, 'Plate': 3.5}),
                         ('Round1', rounding('fillet', ('Arm', 1)), {'Arm': 2.4}),
                         sketch=sketch, turned=('Arm', 'Plate'))
    for document in ('Plate', 'Arm'):
        part = exported(design, document)
        assert kinds(part) == ['sketch', 'extrude', 'sketch', 'extrude'] + ['fillet'] * (document == 'Arm')
        moved, row = part['timeline'][2:4]
        assert_moved_into_the_turned_part(moved)
        assert (row['sketch'], row['operation'], row['targets']) == (moved['id'], 'cut', ['Body1'])
        assert any('only its cut is exported' in note for note in part['warnings'])


@pytest.mark.parametrize('operation', [1, 2])
def test_a_cut_of_its_owner_and_two_other_parts_keeps_each_parts_frame(operation):
    sketch = top_sketch()
    design = combined(
        ('CutSketch', lambda body: sketch, 'Arm', {}),
        ('Cut1', top_cut(sketch, 'Arm', 'Plate', 'Rib', operation=operation), 'Arm',
         {('Arm', 'Body1'): 2, ('Plate', 'Body1'): 3, ('Rib', 'Body1'): 4}),
        bodies=(('Arm', 'Body1', 3), ('Plate', 'Body1', 4), ('Rib', 'Body1', 5)),
        parts=('Arm', 'Plate', 'Rib'), Plate=TURNED, Rib=AT_END)
    for document, origin in [('Arm', [0, 0, 0]), ('Plate', [-20, 50, -30]), ('Rib', [-90, 0, 0])]:
        part = exported(design, document)
        row = part['timeline'][-1]
        moved = next(s for s in part['timeline'] if s['id'] == row['sketch'])
        assert moved['plane']['origin'] == pytest.approx(origin)
        assert row['operation'] == {1: 'cut', 2: 'intersect'}[operation]
        assert row['targets'] == ['Body1']


@pytest.mark.parametrize('count', [2, 10])
def test_a_trial_tries_receiving_occurrences_in_fusions_order(count):
    sketch = top_sketch()
    design, _ = from_top(('Cut1', top_cut(sketch, 'Arm', participantBodies=lambda: []), {'Arm': 2}),
                         sketch=sketch, turned=())
    for index in range(2, count + 1):
        cells = [1, 0, 0, index, *CELLS[4:]]
        design.root.occurrences.append(NS(name=f'Arm:{index}', component=design.parts['Arm'],
                                          transform2=NS(asArray=lambda cells=cells: cells),
                                          isLightBulbOn=True, isGrounded=False))
    part = exported(design, 'Arm')
    assert kinds(part) == ['base_step']
    why = (f'it stands in component Root and changes Body1 of this part; the component is placed {count} '
           "times and Fusion doesn't say through which occurrence the step reaches it")
    assert any(why in note for note in part['warnings'])
    trial = part['trial']
    assert trial['tries'] == ['Cut1']
    assert kinds(trial) == ['sketch', 'extrude', 'sketch', 'extrude']
    cut = trial['timeline'][-1]
    assert cut['targets'] == ['Body1']
    assert trial['timeline'][-2]['plane']['origin'] == [0, 0, 0]
    ways = cut['other_ways']
    assert len(ways) == min(count, 8) - 1
    for index, way in enumerate(ways, 2):
        moved, row = way['steps']
        assert moved['plane']['origin'] == [-10 * index, 0, 0]
        assert row['sketch'] == moved['id'] and row['targets'] == ['Body1']
        assert row['extent'] == cut['extent'] and way['if_shape_differs']
        assert 'other_ways' not in row


def test_an_uncertain_shared_cut_is_borrowed_only_in_the_trial(monkeypatch):
    first = shared_steps.share_steps
    def unsure(*args, **kwargs):
        shared = first(*args, **kwargs)
        for share in shared.values():
            share.unsure = True
        return shared
    monkeypatch.setattr(shared_steps, 'share_steps', unsure)
    sketch = top_sketch()
    design, _ = from_top(('Cut1', top_cut(sketch, 'Arm'), {'Arm': 2}), sketch=sketch)
    part = exported(design, 'Arm')
    assert any("it stands in component Root and also changes Body1 of this part, and Fusion didn't show "
               "the bodies around each step, so it isn't known which step did it" in note
               for note in part['warnings'])
    trial = part['trial']
    assert trial['tries'] == ['Cut1']
    assert_moved_into_the_turned_part(trial['timeline'][-2])
    assert trial['timeline'][-1]['targets'] == ['Body1']


@pytest.mark.parametrize('through_all', [False, True])
def test_occurrence_readings_recompute_the_end_in_the_receiving_parts_space(through_all):
    sketch = top_sketch()
    design, _ = from_top(('Cut1', top_cut(sketch, 'Arm'), {'Arm': 2}), sketch=sketch, turned=())
    cells = [*CELLS[:11], 2, *CELLS[12:]]
    design.root.occurrences.append(NS(name='Arm:2', component=design.parts['Arm'],
                                      transform2=NS(asArray=lambda: cells),
                                      isLightBulbOn=True, isGrounded=False))
    face = obj('BRepFace', body=design.body('Arm', 'Body1'),
               geometry=NS(origin=pt(0, 0, 1), normal=pt(0, 0, 1)), pointOnFace=pt(0, 0, 1))
    if through_all:
        design.body('Arm', 'Body1').boundingBox = NS(minPoint=pt(-1, -1, 0), maxPoint=pt(1, 1, 2))
    design.steps[-1][1].late['extentDefinition'] = (
        obj('ThroughAllExtentDefinition', direction=0, isFlipDirection=False) if through_all
        else obj('ToEntityExtentDefinition', entity=face))
    part = exported(design, 'Arm')
    cut = part['trial']['timeline'][-1]
    assert cut['extent']['distance_mm'] == pytest.approx(21 if through_all else 10)
    moved, other = cut['other_ways'][0]['steps']
    assert moved['plane']['origin'] == [0, 0, -20]
    assert other['extent']['distance_mm'] == pytest.approx(41 if through_all else 30)


def test_receiving_occurrence_readings_follow_existing_sketch_placement_readings():
    sketch = top_sketch()
    design = combined(
        ('CutSketch', lambda body: sketch, 'Arm', {}),
        ('Cut1', top_cut(sketch, 'Arm', 'Plate', participantBodies=lambda: []), 'Arm',
         {('Arm', 'Body1'): 2, ('Plate', 'Body1'): 3}),
        bodies=(('Arm', 'Body1', 3), ('Plate', 'Body1', 4)), parts=('Arm', 'Plate'))
    for part, x in [('Arm', 2), ('Plate', 5)]:
        cells = [1, 0, 0, x, *CELLS[4:]]
        design.root.occurrences.append(NS(name=part + ':2', component=design.parts[part],
                                          transform2=NS(asArray=lambda cells=cells: cells),
                                          isLightBulbOn=True, isGrounded=False))
    part = exported(design)
    trial = part['trial']
    copied, cut = trial['timeline'][-2:]
    older, newer = cut['other_ways']
    assert copied['plane']['origin'] == [0, 0, 0]
    assert older['steps'][0]['plane']['origin'] == [20, 0, 0]
    assert newer['steps'][0]['plane']['origin'] == [-50, 0, 0]
    assert all(way['steps'][-1]['targets'] == ['Body1'] for way in (older, newer))
    assert all('other_ways' not in way['steps'][-1] for way in (older, newer))


def test_a_suppressed_shared_cut_does_not_try_receiving_occurrences():
    sketch = top_sketch()
    design, _ = from_top(('Cut1', top_cut(sketch, 'Arm'), {}), sketch=sketch)
    placed_twice(design)
    design.timeline.item(CUT).isSuppressed = True
    part = exported(design, 'Arm')
    assert kinds(part) == ['sketch', 'extrude']
    assert 'trial' not in part


def test_a_linked_part_does_not_try_to_borrow_an_uncertain_cut():
    from extract.common import Context, component_key
    from extract.start_shape import StartShapes
    sketch = top_sketch()
    design, _ = from_top(('Cut1', top_cut(sketch, 'Arm'), {'Arm': 2}), sketch=sketch)
    key = component_key(design.parts['Arm'])
    share = NS(owner=component_key(design.root), changed={key: {'Body1'}}, unsure=True)
    ctx = Context()
    ctx.trying = ctx.read_only = True
    part = NS(allComponents=[design.parts['Arm']], shared={1: share})
    starts = StartShapes(part, ctx, design.timeline, lambda *_: False, True)
    assert starts.borrowed(share, design.steps[-1][1], 'ExtrudeFeature', 'Cut1') is None
    assert ctx.tried == []


def test_a_join_that_changes_two_moved_parts_is_refused_by_name():
    sketch = top_sketch()
    design, _ = from_top(('Join1', top_cut(sketch, 'Arm', 'Plate', operation=0), {'Arm': 3.5, 'Plate': 4.5}),
                         sketch=sketch, turned=('Arm', 'Plate'))
    for document, other in (('Plate', 'Arm'), ('Arm', 'Plate')):
        part = exported(design, document)
        assert kinds(part) == ['base_step']
        assert any('Join1' in note and f'changes bodies of {other} too' in note
                   for note in part['warnings']), part['warnings']


@pytest.mark.parametrize('attrs, why', [
    (dict(operation=0, extentDefinition=obj('ThroughAllExtentDefinition')), 'through-all end'),
    (dict(extentDefinition=obj('ToEntityExtentDefinition', entity=obj(
        'BRepBody', parentComponent=NS(name='Elsewhere', entityToken='component-Elsewhere')))),
     'body or a curved face of another component'),
])
def test_an_end_that_cannot_be_moved_over_is_refused(attrs, why):
    sketch = top_sketch()
    design, _ = from_top(('Cut1', top_cut(sketch, 'Arm', **attrs), {'Arm': 2.5}), sketch=sketch)
    part = exported(design, 'Arm')
    assert kinds(part) == ['base_step']
    assert any('Cut1' in note and why in note for note in part['warnings']), part['warnings']


def test_a_cut_that_also_makes_a_body_elsewhere_is_refused():
    sketch = top_sketch()
    design, _ = from_top(('Cut1', top_cut(sketch, 'Arm'), {'Arm': 2.5}), sketch=sketch)
    name, feature, owner, changes = design.steps[-1]
    design.steps[-1] = (name, feature, owner, {**changes, ('Plate', 'Body2'): 1})
    part = exported(design, 'Arm')
    assert kinds(part) == ['base_step']
    assert any('also makes a body in component Plate' in note for note in part['warnings']), part['warnings']
    assert part['trial']['tries'] == ['Cut1']
    assert part['trial']['timeline'][-1]['targets'] == ['Body1']


def test_a_trial_can_borrow_a_cut_when_another_components_bodies_are_unreadable(monkeypatch):
    first = shared_steps.share_steps
    def blind(*args, **kwargs):
        shared = first(*args, **kwargs)
        for share in shared.values():
            share.blind = {'Plate'}
        return shared
    monkeypatch.setattr(shared_steps, 'share_steps', blind)
    sketch = top_sketch()
    design, _ = from_top(('Cut1', top_cut(sketch, 'Arm'), {'Arm': 2}), sketch=sketch)
    part = exported(design, 'Arm')
    assert any("the bodies of component Plate can't be read, so it isn't known that it changes no other"
               in note for note in part['warnings'])
    assert part['trial']['tries'] == ['Cut1']
    assert_moved_into_the_turned_part(part['trial']['timeline'][-2])


# The places of a step are the ones at the step, not the ones at the end of the timeline.

AT_END = [1, 0, 0, 9, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


class Placed:
    """An occurrence's place by where the marker stands. `loose` is a move that was never captured,
    or a turned joint: it shows until the timeline is rolled, and again once it is put back."""

    def __init__(self, design, name, place, loose=None):
        self.design, self.place, self.loose = design, place, loose
        self.name, self.component = name + ':1', design.parts[name]
        self.isLightBulbOn, self.isGrounded = True, False

    @property
    def transform2(self):
        cells = self.loose or self.place(self.design.timeline.markerPosition)
        return NS(asArray=lambda: list(cells))

    @transform2.setter
    def transform2(self, matrix):
        self.loose = list(matrix.asArray())


class Loosening(fakes.Timeline):
    """A timeline that loses every move that was never captured when it's rolled."""

    __slots__ = ('occurrences', '_marker', 'timelineGroups')

    @property
    def markerPosition(self):
        return self._marker

    @markerPosition.setter
    def markerPosition(self, value):
        if hasattr(self, '_marker') and value != self._marker:
            for occurrence in self.occurrences:
                occurrence.loose = None
        self._marker = value


def stand(design, loose=None, **places):
    """Give parts places that depend on the marker, and moves that no step of the timeline has."""
    found = design.root.occurrences
    for index, occurrence in enumerate(found):
        name = occurrence.component.name
        still = list(occurrence.transform2.asArray())
        found[index] = Placed(design, name, places.get(name, lambda marker, still=still: still),
                              (loose or {}).get(name))
    design.root.allOccurrences = found
    timeline = Loosening([design.timeline.item(i) for i in range(design.timeline.count)])
    timeline.occurrences = found
    for index in range(timeline.count):
        entry = timeline.item(index)

        def roll(before, index=index):
            timeline.markerPosition = index if before else index + 1
            return True
        entry.rollTo = roll
    design.timeline = timeline
    return design


def moved_after(step, before, after):
    """A captured position that stands after `step` steps of the timeline."""
    return lambda marker: after if marker > step else before


def guarded(design, document='Plate'):
    """The part called `document`, through the guard that the add-in exports with."""
    app = NS(version='2.0.0', activeDocument=NS(name='assembly'))
    model = extract_preserving_design(app, design)
    validate(model)
    assert 'error' not in model, model
    documents = model['assembly']['documents'].values()
    return next(part for part in documents if part['source']['document'] == document)


def one_cut():
    sketch = top_sketch()
    return from_top(('Cut1', top_cut(sketch, 'Arm'), {'Arm': 2.5}), sketch=sketch)[0]


def moved_cut(design):
    part = guarded(design, 'Arm')
    assert kinds(part) == ['sketch', 'extrude', 'sketch', 'extrude'], part['warnings']
    return part['timeline']


# The steps of from_top: four of the parts, the top sketch at 4, the cut at 5, and what comes after.
CUT = 5
STILL = [('Later', rounding('fillet', ('Plate', 1)), {'Plate': 3.9})]


def with_later():
    sketch = top_sketch()
    return from_top(('Cut1', top_cut(sketch, 'Arm'), {'Arm': 2.5}), *STILL, sketch=sketch)[0]


class Shutter:
    """A timeline group that undoes every move that was never captured when it is opened or closed."""

    name = 'Group1'

    def __init__(self, occurrences):
        self.occurrences, self.closed = occurrences, True

    @property
    def isCollapsed(self):
        return self.closed

    @isCollapsed.setter
    def isCollapsed(self, value):
        self.closed = value
        for occurrence in self.occurrences:
            occurrence.loose = None


def test_a_move_that_opening_a_timeline_group_undoes_is_exported_and_put_back():
    design = stand(one_cut(), loose={'Arm': AT_END})
    arm = next(o for o in design.root.occurrences if o.component.name == 'Arm')
    group = Shutter(design.root.occurrences)
    design.timeline.timelineGroups = [group]
    app = NS(version='2.0.0', activeDocument=NS(name='assembly'))
    model = extract_preserving_design(app, design)
    assert 'error' not in model, model
    row = next(o for o in model['assembly']['occurrences'] if o['name'] == 'Arm:1')
    assert row['matrix_mm'][3] == 90
    assert list(arm.transform2.asArray()) == AT_END
    assert group.closed and not any('put back' in note for note in model['warnings'])


def test_a_part_that_never_moved_gives_the_same_steps_as_before():
    assert moved_cut(stand(one_cut())) == moved_cut(one_cut())


def test_a_part_moved_by_a_captured_position_after_the_cut_takes_its_place_at_the_cut():
    design = stand(with_later(), Arm=moved_after(CUT + 1, TURNED, AT_END))
    timeline = moved_cut(design)
    assert_moved_into_the_turned_part(timeline[2])
    assert timeline == moved_cut(stand(with_later()))


def test_a_part_moved_before_the_cut_only_takes_the_place_it_was_moved_to():
    design = stand(one_cut(), Arm=moved_after(1, CELLS, TURNED))
    assert_moved_into_the_turned_part(moved_cut(design)[2])


@pytest.mark.parametrize('loose', [AT_END, CELLS])
def test_a_part_moved_without_a_captured_position_is_refused_by_name(loose):
    # A turned joint shows the same way: rolling the timeline puts it to rest.
    design = stand(one_cut(), loose={'Arm': loose})
    part = guarded(design, 'Arm')
    assert kinds(part) == ['base_step']
    assert any('Cut1' in note and 'component Arm' in note and 'without a captured position' in note
               for note in part['warnings']), part['warnings']
    assert design.root.occurrences[1].transform2.asArray() == loose  # left where it was on screen


def test_parts_that_were_moved_together_keep_their_shared_cut():
    design = stand(two_parts(through, 3.5, 2.5), loose={'Plate': AT_END, 'Arm': AT_END})
    for document in ('Plate', 'Arm'):
        part = guarded(design, document)
        assert [row['kind'] for row in part['timeline'] if row['kind'] == 'extrude'] == ['extrude'] * 2, \
            part['warnings']


def test_parts_that_stand_apart_only_later_keep_their_shared_cut():
    design = stand(two_parts(through, 3.5, 2.5, later=[
        lambda body: ('Round2', rounding('fillet', ('Plate', 5))(body), 'Plate', {('Plate', 'Body1'): 3.4})]),
        Arm=moved_after(5, CELLS, AT_END))
    for document in ('Plate', 'Arm'):
        part = guarded(design, document)
        assert [row['kind'] for row in part['timeline'] if row['kind'] == 'extrude'] == ['extrude'] * 2, \
            part['warnings']


def test_parts_that_stand_together_only_later_take_the_cut_where_they_stood():
    apart = [1, 0, 0, 5, *CELLS[4:]]
    design = drawn_in_arm(two_parts(through, 3.5, 2.5))
    design = stand(design, Arm=moved_after(5, apart, CELLS))
    part = guarded(design)
    assert part['timeline'][2]['plane']['origin'] == pytest.approx([50, 0, 0]), part['warnings']


def test_a_shared_cut_of_a_part_moved_without_a_captured_position_is_refused():
    design = stand(two_parts(through, 3.5, 2.5), loose={'Arm': AT_END})
    part = guarded(design)
    assert any('Step1' in note and 'without a captured position' in note for note in part['warnings']), \
        part['warnings']


def test_a_trial_borrows_a_shared_cut_using_its_readable_timeline_placements():
    design = stand(drawn_in_arm(two_parts(through, 3, 2)), loose={'Arm': AT_END})
    part = guarded(design)
    assert kinds(part) == ['base_step']
    assert any('without a captured position' in note for note in part['warnings'])
    trial = part['trial']
    assert trial['tries'] == ['Step1']
    assert trial['timeline'][-1]['kind'] == 'extrude'
    assert trial['timeline'][-1]['targets'] == ['Body1']


# A Combine changes its target in one component and takes its tools from others.

def combine(target, *tools, operation=1, keep=True):
    """A Combine on bodies stated as (component, body name)."""
    return lambda body: Late('CombineFeature', targetBody=lambda: body(*target), operation=operation,
                             toolBodies=lambda: [body(*tool) for tool in tools], isKeepToolBodies=keep)


def maker(name, part, body, volume):
    """The two steps of `part` that make the body."""
    sketch = fakes.box_sketch('sk' + name)
    sketch.name = 'Sketch' + name
    extrude = Late('ExtrudeFeature', profile=fakes.profile_for(sketch), operation=3, hasTwoExtents=False,
                   bodies=lambda: [NS(name=body)], taperAngle=fakes.param(0),
                   extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)))
    return [('Sketch' + name, sketch, part, {}), ('Own' + name, extrude, part, {(part, body): volume})]


def combined(*steps, bodies=(('Plate', 'Body1', 4), ('Arm', 'Body1', 3)), parts=('Plate', 'Arm'), **places):
    """Parts that make their own bodies, then `steps`: (name, make(body), owner, changes)."""
    holder = []
    body = lambda part, name='Body1': holder[0].body(part, name)
    made = [row for n, (part, name, volume) in enumerate(bodies) for row in maker(str(n), part, name, volume)]
    holder.append(Design(parts, made + [(name, make(body), owner, changes) for name, make, owner, changes in steps]))
    design = holder[0]
    for occurrence in design.root.occurrences:
        cells = places.get(occurrence.component.name, CELLS)
        occurrence.transform2 = NS(asArray=lambda cells=cells: cells)
    return design


PLATE, ARM = ('Plate', 'Body1'), ('Arm', 'Body1')
COPY = 'Arm Body1 tool'


@pytest.mark.parametrize('owner', ['Plate', 'Arm', 'Root'])
@pytest.mark.parametrize('operation, word', [(0, 'join'), (1, 'cut'), (2, 'intersect')])
def test_a_combine_with_a_kept_tool_of_another_component(owner, operation, word):
    design = combined(('Combine1', combine(PLATE, ARM, operation=operation), owner, {PLATE: 3.5}))
    part = exported(design)
    assert kinds(part) == ['sketch', 'extrude', 'base_step', 'combine'], part['warnings']
    stored, row = part['timeline'][2:]
    assert volumes(stored) == [(COPY, '3')]
    assert stored['step_bodies'][0]['label'] == 'Body1'
    assert (row['target'], row['tools'], row['operation'], row['keep_tools']) == ('Body1', [COPY], word, False)
    arm = exported(design, 'Arm')
    assert kinds(arm) == ['sketch', 'extrude'], arm['warnings']


@pytest.mark.parametrize('owner', ['Plate', 'Arm', 'Root'])
def test_a_combine_that_uses_up_a_tool_removes_it_from_its_own_part(owner):
    design = combined(('Combine1', combine(PLATE, ARM, keep=False), owner, {PLATE: 3.5, ARM: None}),
                      bodies=(('Plate', 'Body1', 4), ('Arm', 'Body1', 3), ('Arm', 'Body2', 2)))
    part = exported(design)
    assert kinds(part) == ['sketch', 'extrude', 'base_step', 'combine'], part['warnings']
    arm = exported(design, 'Arm')
    assert kinds(arm) == ['sketch', 'extrude', 'sketch', 'extrude', 'remove'], arm['warnings']
    assert arm['timeline'][-1]['bodies'] == ['Body1']


def test_a_component_whose_only_body_is_used_up_is_named_without_a_warning():
    design = combined(('Combine1', combine(PLATE, ARM, keep=False), 'Arm', {PLATE: 3.5, ARM: None}))
    arm = exported(design, 'Arm')
    assert kinds(arm) == ['sketch']
    said = [note for note in arm['warnings'] if 'Combine1' in note]
    assert said and all(note.startswith('Info: ') for note in said)
    model = extract_preserving_design(fakes.fake_app(), design)
    assert not any('Combine1' in note for note in model['warnings'])


def test_the_tool_is_stored_as_it_is_just_before_the_step_for_each_combine():
    grown = lambda body: offset(lambda: body('Arm'))
    design = combined(('Combine1', combine(PLATE, ARM), 'Plate', {PLATE: 3.5}), ('Offset1', grown, 'Arm', {ARM: 5}),
                      ('Combine2', combine(PLATE, ARM), 'Plate', {PLATE: 3.2}), ('Offset2', grown, 'Arm', {ARM: 6}))
    part = exported(design)
    assert kinds(part) == ['sketch', 'extrude', 'base_step', 'combine', 'base_step', 'combine'], part['warnings']
    assert volumes(part['timeline'][2]) == [(COPY, '3')]
    assert volumes(part['timeline'][4]) == [(COPY + ' 2', '5')]
    assert part['timeline'][5]['tools'] == [COPY + ' 2']


def test_tools_of_several_components_and_of_the_part_itself():
    tools = [('Plate', 'Body2'), ARM, ('Leg', 'Body1')]
    design = combined(('Combine1', combine(PLATE, *tools), 'Plate', {PLATE: 3.5}), parts=('Plate', 'Arm', 'Leg'),
                      bodies=(('Plate', 'Body1', 4), ('Plate', 'Body2', 1), ('Arm', 'Body1', 3), ('Leg', 'Body1', 2)))
    part = exported(design)
    assert kinds(part)[4:] == ['base_step', 'base_step', 'combine', 'remove'], part['warnings']
    row, gone = part['timeline'][-2:]
    assert (row['tools'], row['keep_tools']) == (['Body2', COPY, 'Leg Body1 tool'], True)
    assert gone['bodies'] == [COPY, 'Leg Body1 tool']


def put(matrix, point):
    return [sum(matrix[r][k] * point[k] for k in range(3)) + matrix[r][3] for r in range(3)]


def test_a_tool_of_a_turned_component_is_moved_to_where_it_stands():
    part = exported(combined(('Combine1', combine(PLATE, ARM), 'Plate', {PLATE: 3.5}), Arm=TURNED))
    assert kinds(part) == ['sketch', 'extrude', 'base_step', 'move', 'combine'], part['warnings']
    move = part['timeline'][3]
    assert move['bodies'] == [COPY]
    assert put(move['matrix'], [10, 0, 0]) == pytest.approx([50, 30, 30])


def test_a_tool_is_moved_into_the_space_of_a_turned_target():
    part = exported(combined(('Combine1', combine(PLATE, ARM), 'Plate', {PLATE: 3.5}), Plate=TURNED))
    assert put(part['timeline'][3]['matrix'], [50, 30, 30]) == pytest.approx([10, 0, 0])


def test_a_tool_of_a_mirrored_placement_is_mirrored_and_then_moved():
    flipped = [1, 0, 0, 5, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    part = exported(combined(('Combine1', combine(PLATE, ARM), 'Plate', {PLATE: 3.5}), Arm=flipped))
    assert kinds(part)[2:] == ['base_step', 'mirror', 'remove', 'move', 'combine'], part['warnings']
    stored, image, original, move, row = part['timeline'][2:]
    raw = stored['step_bodies'][0]['name']
    assert (image['bodies'], image['body_names'], original['bodies']) == ([raw], [COPY], [raw])
    assert image['plane'] == {'origin': [0, 0, 0], 'normal': [1, 0, 0]}
    # A point of the tool, mirrored about the YZ plane and moved, is where the placement puts it.
    assert put(move['matrix'], [-10, 20, 30]) == pytest.approx([60, -20, 30])
    assert row['tools'] == [COPY]


@pytest.mark.parametrize('which', ['target', 'tool'])
@pytest.mark.parametrize('said', [True, False])
def test_a_component_placed_twice_needs_the_placement_the_step_works_through(which, said):
    """The step is written in the component, so every placement of a changed target shows it."""
    part_name = 'Plate' if which == 'target' else 'Arm'
    seen = []

    def make(body):
        def picked(part):
            if not said or part != part_name:
                return body(part)
            return obj('BRepBody', name='Body1', parentComponent=seen[0].component, assemblyContext=seen[0],
                       nativeObject=body(part))
        return Late('CombineFeature', targetBody=lambda: picked('Plate'), toolBodies=lambda: [picked('Arm')],
                    operation=1, isKeepToolBodies=True)
    design = combined(('Combine1', make, 'Root', {PLATE: 3.5}))
    second = NS(name=part_name + ':2', component=design.parts[part_name], transform2=NS(asArray=lambda: TURNED),
                isLightBulbOn=True, isGrounded=False)
    design.root.occurrences.append(second)
    design.root.allOccurrences = design.root.occurrences
    seen.append(second)
    part = exported(design)
    if not said:
        assert kinds(part) == ['base_step']
        assert any('Combine1' in note and f'component {part_name} is placed 2 times' in note
                   for note in part['warnings']), part['warnings']
        return
    assert kinds(part)[2:] == ['base_step', 'move', 'combine'], part['warnings']
    there, here = ([10, 0, 0], [50, 30, 30]) if which == 'tool' else ([50, 30, 30], [10, 0, 0])
    assert put(part['timeline'][3]['matrix'], there) == pytest.approx(here)


def test_a_combine_of_two_bodies_of_one_part_that_stands_in_another_component():
    design = combined(('Combine1', combine(PLATE, ('Plate', 'Body2'), keep=False), 'Arm',
                       {PLATE: 3.5, ('Plate', 'Body2'): None}),
                      bodies=(('Plate', 'Body1', 4), ('Plate', 'Body2', 1), ('Arm', 'Body1', 3)))
    part = exported(design)
    assert kinds(part) == ['sketch', 'extrude', 'sketch', 'extrude', 'combine'], part['warnings']
    assert (part['timeline'][-1]['tools'], part['timeline'][-1]['keep_tools']) == (['Body2'], False)
    assert kinds(exported(design, 'Arm')) == ['sketch', 'extrude']


def test_a_combine_that_leaves_a_second_piece_is_refused():
    design = combined(('Combine1', combine(PLATE, ARM), 'Plate', {PLATE: 2, ('Plate', 'Body1 (1)'): 1}))
    part = exported(design)
    assert kinds(part) == ['base_step']
    assert any('Combine1' in note and 'Body1 (1)' in note for note in part['warnings']), part['warnings']


def test_a_combine_whose_target_shows_no_change_is_refused_where_the_tool_is():
    arm = exported(combined(('Combine1', combine(PLATE, ARM), 'Arm', {})), 'Arm')
    assert kinds(arm) == ['base_step']
    assert any('Combine1' in note and 'showed no change of that body' in note for note in arm['warnings'])


def test_a_combine_with_a_component_moved_without_a_captured_position_is_refused():
    design = stand(combined(('Combine1', combine(PLATE, ARM), 'Plate', {PLATE: 3.5})), loose={'Arm': AT_END})
    part = guarded(design)
    assert kinds(part) == ['base_step']
    assert any('Combine1' in note and 'without a captured position' in note for note in part['warnings'])


def test_a_tool_takes_the_place_it_has_at_the_step():
    design = stand(combined(('Combine1', combine(PLATE, ARM), 'Plate', {PLATE: 3.5}),
                            ('Offset1', lambda body: offset(lambda: body('Plate')), 'Plate', {PLATE: 3.6})),
                   Arm=moved_after(5, TURNED, AT_END))
    part = guarded(design)
    assert kinds(part)[2:5] == ['base_step', 'move', 'combine'], part['warnings']
    assert put(part['timeline'][3]['matrix'], [10, 0, 0]) == pytest.approx([50, 30, 30])


@pytest.mark.parametrize('case', ['the step', 'the tool'])
def test_a_combine_across_components_in_a_linked_design_is_refused(case):
    from extract import combine_across
    from extract.common import Context
    parts = [NS(name=name, entityToken=name) for name in ('Plate', 'Arm')]
    fakes.component_document(parts[:1], 'file-a')
    fakes.component_document(parts[1:], 'file-a' if case == 'the step' else 'file-b')
    target, tool = (obj('BRepBody', name='Body1', parentComponent=part) for part in parts)
    starts = NS(component=parts[0], read_only=case == 'the step', lent=set(), notes=[], key=None,
                _elsewhere=lambda body: body is tool, _present=lambda: [target])
    feature = obj('CombineFeature', targetBody=target, toolBodies=[tool], parentComponent=parts[0])
    entry = dict(id='t1', name='Combine1', kind='combine', target='Body1', tools=['Body1'], keep_tools=True)
    with pytest.raises(features.Unsupported, match="linked design's timeline is never rolled"
                       if case == 'the step' else 'linked from another design'):
        combine_across.divide(starts, feature, entry, None, Context(), set())


@pytest.mark.parametrize('top, spots', [
    (None, {('S:1',): 5}),          # only inside the step's own subassembly
    (5, {('S:1',): 5}),             # from the top too, at the same place
    (9, {}),                        # from the top at another place: Fusion doesn't say which one it means
])
def test_a_path_that_leads_to_two_places_is_not_guessed(monkeypatch, top, spots):
    from extract import combine_across, places

    def at(x):
        return [1, 0, 0, x, 0, 1, 0, 0, 0, 0, 1, 0]
    rows = [(('S:1', 'B:1'), at(5)), (('S:1', 'B:2'), at(7))] + ([] if top is None else [(('B:1',), at(top))])
    monkeypatch.setattr(places, 'placed', lambda root, component: rows)
    root, tool, owner = (NS(name=name, entityToken=name) for name in ('Root', 'B', 'S'))
    found = combine_across._spots(root, tool, ('B:1',), [('S:1',)], owner)
    assert {above: row[1][3] for above, row in found.items()} == spots


def test_a_combine_on_a_body_that_later_moved_into_a_component_goes_with_it():
    top = ('Root', 'Body1')
    design = combined(('Combine1', combine(top, ARM), 'Arm', {top: 3.5}),
                      ('Plate:1', lambda body: obj('Occurrence'), None, {top: None, PLATE: 3.5}),
                      ('Offset1', lambda body: offset(lambda: body('Arm')), 'Arm', {ARM: 5}),
                      bodies=(('Root', 'Body1', 4), ('Arm', 'Body1', 3)))
    part = exported(design)
    assert kinds(part) == ['sketch', 'extrude', 'base_step', 'combine'], part['warnings']
    assert volumes(part['timeline'][2]) == [(COPY, '3')]
    assert kinds(exported(design, 'Arm')) == ['sketch', 'extrude', 'offset_faces']


def test_a_note_about_the_steps_before_a_trial_is_about_none_of_the_versions():
    from extract import second_look
    assert second_look._at(['one', 'two'], {'version': 1}) == 'two'
    assert second_look._at(['one', 'two'], {'version': 2}) is None  # the part's own steps, which a trial replaced
    assert second_look._at(['one', 'two'], {}) is None


def test_a_dropped_trial_says_which_step_stopped_it():
    from types import SimpleNamespace
    from extract import versions
    stopped = SimpleNamespace(starts=SimpleNamespace(stopped=('Fillet2', 'its edges branch')))
    assert versions._what_stopped(stopped) == ': in that reading, Fillet2 is refused: its edges branch'
    assert versions._what_stopped(SimpleNamespace(starts=SimpleNamespace(stopped=None))) == ''
    assert versions._what_stopped(SimpleNamespace()) == ''


@pytest.mark.parametrize('refused,differs,spoiled,limit,expected', [
    ([], [], None, False, 'kept'),
    (['Round2'], [], None, False, 'refused'),
    (['Round5'], [], None, False, 'refused'),
    ([], ['Round2'], None, False, 'refused'),
    (['Round2'], [], 2, False, 'refused'),
    (['Round2'], [], None, True, 'not reached'),
])
def test_every_started_try_survives_the_whole_flow(looked, monkeypatch, refused, differs, spoiled, limit, expected):
    from extract import second_look
    started = []
    start = try_log.start

    def counted(*args):
        record = start(*args)
        started.append(record)
        return record
    monkeypatch.setattr(try_log, 'start', counted)
    unproven(monkeypatch, 'Round5')
    if limit:
        monkeypatch.setattr(second_look, '_limit', lambda took: -1)
    made = looked(Converter(refused=refused, differs=differs, spoiled=spoiled))
    records = made.model['check']['tries']
    assert len(started) == len(records) > 0
    assert len({(record['part'], record['id']) for record in records}) == len(records)
    assert expected in {record['outcome'] for record in records}
    assert all(record['outcome'] in ('kept', 'refused', 'not reached') for record in records)
    assert all(record['outcome'] == 'kept' or record['reason'] for record in records)
    assert all(not record.get('pending') for part in try_log.parts(made.model).values()
               for record in part.get('tries', []))
    summaries = list(try_log.summaries(made.model))
    assert all(made.result['messages'].count(line) == 1 for line in summaries)
    validate(made.model)


@pytest.mark.parametrize('read,said', endings())
def test_trial_read_endings_have_exactly_one_outcome(read, said):
    part = dict(timeline=[dict(id='t1', kind='fillet', name='Round1')], warnings=[])
    first = NS(took=1.0, shapes=None, said=[], ctx=NS(tried=['Round2'], step_places={'t1': 1, 't2': 2}))
    versions._read_trial(NS(part=part, first=first, read=read, name='Plate'), versions.Budget())
    record, = part['tries']
    assert record['outcome'] in ('refused', 'not reached')
    assert record['reason']
    if said is None:
        assert part['trial']['try_ids'] == [record['id']] and record['pending']
    else:
        assert not record['pending']
    if 'no point' in (said or ''):
        assert record['outcome'] == 'refused' and record['reason'].startswith('ValueError:')
    if any(row['kind'] == 'unsupported' for row in part.get('trial', {}).get('timeline', [])):
        pytest.fail('an unsupported step was offered to the checker')


def test_a_later_refused_step_is_named_without_replacing_the_old_note():
    def read(reading):
        reading.ctx = NS(tried=['Round2'], step_places={'t1': 1, 't2': 2})
        return dict(timeline=[dict(id='t3', kind='unsupported', name='Chamfer3', reason='no edge')], warnings=[])
    part = dict(timeline=[], warnings=['original note'])
    first = NS(took=1, shapes=None, said=[], ctx=NS(tried=['Round2'], step_places={}))
    versions._read_trial(NS(part=part, first=first, read=read, name='Plate'), versions.Budget())
    assert part['tries'][0]['reason'] == 'Chamfer3: no edge'
    assert part['warnings'][0] == 'original note'


@pytest.mark.parametrize('ending', ['ready', 'duplicate', 'time', 'exception', 'blocked', 'empty', 'not chosen'])
def test_every_planned_version_survives_each_reading_end(monkeypatch, ending):
    monkeypatch.setattr(versions, 'now', lambda: 0)
    cuts = [NS(place=at, name=f'Round{at}') for at in (1, 2)]
    monkeypatch.setattr(versions, 'choose', lambda *_: [] if ending == 'not chosen' else cuts)
    part = dict(timeline=[], warnings=[])
    first = NS(took=1, shapes={}, said=[], marks=NS(at={1: 1, 2: 2}))

    def read(reading):
        if ending == 'time':
            raise versions.OutOfTime()
        if ending == 'exception':
            raise ValueError('no point')
        reading.ctx = NS(step_places={'t3': 3}, step_files=0)
        if ending == 'blocked':
            rows = [dict(id='t3', kind='unsupported', name='Chamfer3', reason='no edge')]
        elif ending == 'empty':
            rows = []
        else:
            rows = [dict(id='t3', kind='fillet', name='Round3', radius_mm=1 if ending == 'duplicate' else reading.mark)]
        return dict(timeline=rows, warnings=[])
    versions._read_versions(NS(part=part, first=first, cuts=cuts, read=read, name='Block'), versions.Budget())
    assert len(part['tries']) == len(cuts)
    assert len({record['id'] for record in part['tries']}) == len(cuts)
    for record in part['tries']:
        assert record['outcome'] in ('refused', 'not reached') and record['reason']
        if record.get('pending'):
            assert any(record['id'] in version['try_ids'] for version in versions.of(part))
    if ending == 'ready':
        assert len(versions.of(part)) == 2
    if ending == 'blocked':
        assert all(record['reason'] == 'Chamfer3: no edge' for record in part['tries'])
    if ending == 'exception':
        assert all(record['reason'].startswith('ValueError:') for record in part['tries'])


def test_a_second_look_names_the_later_block_without_changing_its_old_note():
    found = dict(versions={}, failed={})
    part = dict(source={'document': 'Block'}, warnings=[],
                timeline=[dict(id='t3', name='Chamfer3', kind='unsupported', reason='no edge')])
    versions.collect(found, {'part': part}, {'part': {'document': 'Block', 'without': []}})
    assert found['failed']['part'] == "one of the later steps can't be exported"
    assert found['try_reasons']['part'] == 'Chamfer3: no edge'


def test_whole_flow_counts_version_readings_without_starting_a_second_ledger(looked, monkeypatch):
    monkeypatch.setattr(versions, 'OFTEN_REFUSED', {'fillet': 4})
    unproven(monkeypatch, 'Round2')
    started = []
    start = try_log.start

    def counted(*args):
        record = start(*args)
        started.append(record)
        return record
    monkeypatch.setattr(try_log, 'start', counted)
    made = looked(Converter())
    assert len(made.model['check']['tries']) == len(started) > 1
