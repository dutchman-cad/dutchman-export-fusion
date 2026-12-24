"""Parts whose first step works on a body that no step of the part makes.

The design here has a real rollback: a body has the shape it had at the marker, and a STEP file says
which shape it holds. Component and body changes are counted, so a leftover one is seen.
"""

import math
import sys

import pytest

import fakes
from extract import extract_design, features, shared_steps, versions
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


REASON = 'SomethingFeature: no geometry-preserving timeline translation is available'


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


# SolidCraft can refuse a face offset that the exporter wrote, so the part is read again without it.

def rounded(volume, name, target='Body1'):
    """A fillet of one edge of the body, which it leaves at `volume`."""
    return lambda body: (name, Late('FilletFeature', edgeSets=lambda: [obj(
        'ConstantRadiusFilletEdgeSet', radius=fakes.param(.25), isTangentChain=False,
        edges=[obj('BRepEdge', body=body(target)(), pointOnEdge=pt(1, 0, 0))])]),
        'Plate', {('Plate', target): volume})


def without(name, gone, after):
    """The note about the cut in a version that does without the step."""
    return (f"Plate/{name}: OffsetFacesFeature {name}: {versions.WITHOUT}; {gone} step{'s' * (gone != 1)} up to and "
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


@pytest.mark.parametrize('steps', [
    [grow(2)], [rounded(2, 'Round1'), grow(3)], [rounded(2, 'Round1'), rounded(3, 'Round2')],
    [grow(2), lambda body: ('Sketch2', fakes.box_sketch('late'), 'Plate', {})]])
def test_a_part_without_a_step_after_an_offset_gets_no_version(steps):
    part = exported(plate(*steps))
    assert 'other' not in part
    assert not any('timeline moves' in note for note in part['warnings'])


def test_two_offsets_give_a_version_behind_each_with_the_most_steps_first():
    part = exported(plate(grow(2), rounded(3, 'Round1'), grow(4, 'Offset2'), rounded(5, 'Round2')))
    first, second = part['other']
    assert (first['without'], second['without']) == (['Offset1'], ['Offset1', 'Offset2'])
    assert rows(first) == [('base_step', 'Offset1 start'), ('fillet', 'Round1'), ('offset_faces', 'Offset2'),
                           ('fillet', 'Round2')]
    assert rows(second) == [('base_step', 'Offset2 start'), ('fillet', 'Round2')]
    assert [volumes(version['timeline'][0]) for version in (first, second)] == [[('Body1', '2')], [('Body1', '4')]]
    assert without('Offset1', 1, 3) in first['warnings']
    assert without('Offset2', 3, 1) in second['warnings']


def test_of_many_offsets_the_versions_that_lose_the_fewest_steps_are_read():
    cuts = [(place, f'Offset{place}', left) for place, left in enumerate((10, 9, 8, 2, 1))]
    assert [cut[0] for cut in versions._chosen(cuts)] == [0, 2, 4]
    assert versions._chosen(cuts[:3]) == cuts[:3]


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
        if self.ctx.without:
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
    versions.add(part, design.parts['Plate'], first, lambda _: pytest.fail('a linked design was read again'))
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


def test_a_body_that_a_step_of_another_component_moves_is_stored_where_it_moved_to():
    design = moved_there(At(1, 5))
    arm = exported(design, 'Arm')
    assert volumes(arm['timeline'][-1]) == [('Body1', '1 at 5')]
    assert any("Move1: it stands in component Plate and also changes Body1 of this part" in note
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


def test_a_cut_between_components_that_stand_apart_keeps_the_finished_shape():
    design = two_parts(through, 3.5, 2.5)
    apart = [1, 0, 0, 5, *CELLS[4:]]
    design.root.occurrences[1].transform2 = NS(asArray=lambda: apart)
    part = exported(design)
    assert kinds(part) == ['base_step']
    assert volumes(part['timeline'][0]) == [('Body1', '3.5')]
    assert any('same place' in note and 'component Arm' in note for note in part['warnings'])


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
def test_a_body_is_measured_again_only_when_its_change_mark_changes(marks, monkeypatch):
    design = two_parts(rounding('fillet', ('Arm', 1), ('Plate', 2)))
    design.marks = marks
    measured, signature = [], shared_steps._signature
    monkeypatch.setattr(shared_steps, '_signature', lambda body: measured.append(body.name) or signature(body))
    exported(design)
    # Each body once when it appears and once when the step changes it; without marks, at every one
    # of the positions it stands at: three for Plate's and two for Arm's.
    assert len(measured) == (4 if marks else 5)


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


def test_a_step_that_changes_two_moved_parts_is_refused_by_name():
    sketch = top_sketch()
    design, _ = from_top(('Cut1', top_cut(sketch, 'Arm', 'Plate'), {'Arm': 2.5, 'Plate': 3.5}),
                         sketch=sketch, turned=('Arm', 'Plate'))
    for document, other in (('Plate', 'Arm'), ('Arm', 'Plate')):
        part = exported(design, document)
        assert kinds(part) == ['base_step']
        assert any('Cut1' in note and f'changes bodies of {other} too' in note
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


def test_parts_that_stand_together_only_later_do_not_share_a_cut():
    apart = [1, 0, 0, 5, *CELLS[4:]]
    design = stand(two_parts(through, 3.5, 2.5, later=[
        lambda body: ('Round2', rounding('fillet', ('Plate', 5))(body), 'Plate', {('Plate', 'Body1'): 3.4})]),
        Arm=moved_after(5, apart, CELLS))
    part = guarded(design)
    assert any('Step1' in note and 'same place' in note for note in part['warnings']), part['warnings']


def test_a_shared_cut_of_a_part_moved_without_a_captured_position_is_refused():
    design = stand(two_parts(through, 3.5, 2.5), loose={'Arm': AT_END})
    part = guarded(design)
    assert any('Step1' in note and 'without a captured position' in note for note in part['warnings']), \
        part['warnings']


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
