"""Parts whose first step works on a body that no step of the part makes.

The design here has a real rollback: a body has the shape it had at the marker, and a STEP file says
which shape it holds. Component and body changes are counted, so a leftover one is seen.
"""

import sys

import pytest

import fakes
from extract import extract_design, features
from extract.runner import extract_preserving_design
from fakes import NS, obj, pt
from test_extract import validate

CELLS = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


class Design:
    """An assembly with the components in `parts`. Each step is (name, feature, owner, changes), where
    `changes` maps (component, body) to the body's volume after the step, or None when it is gone."""

    def __init__(self, parts, steps):
        self.steps, self.temporary, self.stored, self.fail = steps, [], [], None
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
                    return NS(volume=design.volume(part, name), area=1.0, centerOfMass=pt(0, 0, 0))
            self.bodies[part, name] = body = Body()
            body.name = name
        return self.bodies[part, name]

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
    core = NS(Matrix3D=NS(create=lambda: None))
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
    made = ('Extrude1', elsewhere(), 'Arm', {('Plate', 'Body1'): 1, ('Plate', 'Body2'): 5})
    part = exported(plate(
        lambda body: ('Remove1', remove(body('Body1')), 'Plate', {('Plate', 'Body1'): None}),
        lambda body: ('Remove2', remove(body('Body2')), 'Plate', {('Plate', 'Body2'): None}), first=made))
    assert kinds(part) == ['base_step', 'remove', 'base_step', 'remove']
    assert volumes(part['timeline'][2]) == [('Body2', '5')]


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
    # A pattern of faces is refused with its own reason; the part is its finished shape, as before.
    bad = Late('RectangularPatternFeature', inputEntities=lambda: [obj('BRepFace')])
    part = exported(plate(lambda body: ('Pattern1', bad, 'Plate', {}), grow(2)))
    assert kinds(part) == ['base_step']
    assert volumes(part['timeline'][0]) == [('Body1', '2')]
    assert notes(part) == []


def test_removing_a_body_of_another_component_changes_nothing_here():
    sketch, extrude = own_box()
    away = ('Remove1', None, 'Plate', {('Arm', 'Body1'): None})
    first = ('Extrude1', elsewhere(), None, {('Arm', 'Body1'): 1})
    part = exported(plate(lambda body: (away[0], remove(body('Body1', 'Arm')), *away[2:]),
                          lambda body: sketch, lambda body: extrude, first=first))
    assert kinds(part) == ['sketch', 'extrude']
    assert any('only changes bodies of other components' in note for note in part['warnings'])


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
