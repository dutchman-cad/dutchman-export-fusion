"""The parts of extract/linked.py on their own. test_assembly.py runs them through whole exports."""

import pytest

import fakes
from fakes import NS, pt
from extract import linked
from extract.common import component_key
from extract.linked import Taken, Unusable
from extract.runner import LINKED_CHECK, LINKED_MODIFIED, LINKED_UNDO, LINKED_UNRESTORED


def solid(name, volume=1.0, x=0.0, area=6.0):
    """A cube-like body whose center is at `x` on the x axis."""
    return NS(name=name, isSolid=True, physicalProperties=NS(volume=volume, area=area, centerOfMass=pt(x, 0, 0)),
              boundingBox=NS(minPoint=pt(x - .5, -.5, -.5), maxPoint=pt(x + .5, .5, .5)))


class Unmeasured:
    """A solid that Fusion lists and can't measure."""
    name, isSolid = 'Body9', True

    @property
    def physicalProperties(self):
        raise RuntimeError('2 : InternalValidationError')


class Broken:
    """An object that raises for every property, as one does whose document is gone."""

    def __getattr__(self, name):
        raise RuntimeError('3 : object is invalid')


def in_file(token, file_id='bracket', version=3):
    """A component of a saved design."""
    part = NS(name=token.title(), entityToken=token)
    fakes.component_document([part], file_id, 'Bracket')
    part.parentDesign.parentDocument.dataFile = fakes.DataFile(file_id, version)
    return part


def reference(version=3, file_id='bracket'):
    return NS(version=version, dataFile=fakes.DataFile(file_id, version))


# Which reference leads to a component's design.

def test_a_reference_is_found_by_its_file_for_every_component_of_that_design():
    known, there = linked.References(NS(allDocumentReferences=[])), reference()
    known.note(NS(isReferencedComponent=True, documentReference=there), in_file('arm'))
    assert known.find(in_file('arm')) is there
    assert known.find(in_file('claw')) is there


def test_an_occurrence_that_is_not_linked_gives_no_reference():
    known = linked.References(NS(allDocumentReferences=[]))
    known.note(NS(isReferencedComponent=False, documentReference=reference()), in_file('arm'))
    with pytest.raises(Unusable, match='^Fusion gives no reference to the linked design$'):
        known.find(in_file('arm'))


def test_a_reference_that_cannot_be_read_says_what_fusion_said():
    class Placed:
        isReferencedComponent = True

        @property
        def documentReference(self):
            raise RuntimeError('3 : not available')
    known = linked.References(NS(allDocumentReferences=[]))
    known.note(Placed(), in_file('arm'))
    with pytest.raises(Unusable, match='no reference to the linked design: 3 : not available'):
        known.find(in_file('arm'))


def test_a_deeper_design_is_found_in_the_list_of_the_assembly():
    wanted = reference()
    known = linked.References(NS(allDocumentReferences=[reference(1, 'other'), Broken(), wanted]))
    assert known.find(in_file('arm')) is wanted


def test_of_two_versions_the_one_of_the_component_is_taken():
    old, new = reference(2), reference(3)
    known = linked.References(NS(allDocumentReferences=[old, new]))
    assert known.find(in_file('arm', version=2)) is old


@pytest.mark.parametrize('version', [7, 'unknown'])
def test_two_versions_that_the_component_does_not_tell_apart_are_refused(version):
    known = linked.References(NS(allDocumentReferences=[reference(2), reference(3)]))
    part = in_file('arm')
    part.parentDesign.parentDocument.dataFile.versionNumber = version
    with pytest.raises(Unusable, match='more than one version'):
        known.find(part)


def test_a_component_of_an_unsaved_design_has_no_reference_to_list():
    part = NS(name='Arm', entityToken='arm')
    fakes.component_document([part])
    known = linked.References(NS(allDocumentReferences=[reference()]))
    with pytest.raises(Unusable, match='no reference'):
        known.find(part)


# Whether two components are the same.

def test_the_shape_of_a_surface_without_mass_counts_as_nothing():
    assert linked.shape(NS(bRepBodies=[solid('A', 2, 1), NS(name='Sheet', isSolid=False)])) == [
        (2.0, 6.0, (1.0, 0.0, 0.0)), (0.0, 0.0, (0.0, 0.0, 0.0))]
    assert linked.shape(NS()) == []


def test_a_solid_that_cannot_be_measured_makes_the_design_unusable():
    with pytest.raises(Unusable, match="its bodies can't be measured: 2 : InternalValidationError"):
        linked.shape(NS(bRepBodies=[Unmeasured()]))


@pytest.mark.parametrize('found,same', [
    (['b', 'a'], True),
    (['a', 'a'], False),
    (['a'], False),
    (['a', 'b', 'b'], False),
])
def test_the_same_bodies_in_any_order_are_the_same_shape(found, same):
    rows = {'a': (1.0, 6.0, (0.0, 0.0, 0.0)), 'b': (2.0, 9.0, (5.0, 0.0, 0.0))}
    assert linked.same_shape([rows['a'], rows['b']], [rows[key] for key in found]) is same


def test_a_part_is_found_by_its_id_and_its_shape():
    assert linked.identity(NS(id='part-1', bRepBodies=[solid('A')])) == ('part-1', [(1.0, 6.0, (0.0, 0.0, 0.0))])
    with pytest.raises(Unusable, match='no stable id'):
        linked.identity(NS(bRepBodies=[]))


def test_a_body_without_a_box_is_compared_by_its_mass_only_with_another_one_without_a_box():
    bare = solid('A')
    del bare.boundingBox
    boxed, = linked._bodies(NS(bRepBodies=[solid('A')]))
    unboxed, = linked._bodies(NS(bRepBodies=[bare]))
    assert (unboxed[0], unboxed[2]) == ('A', None)
    assert linked._same_body(unboxed, unboxed)
    assert not linked._same_body(boxed, unboxed)


def bodies(*rows):
    return linked._bodies(NS(bRepBodies=[solid(*row) for row in rows]))


@pytest.mark.parametrize('mine,there,picked', [
    ([('A', 1), ('B', 1)], [('B', 1), ('A', 1)], [1, 0]),  # alike, so the names tell
    ([('A', 1), ('C', 1)], [('A', 1), ('X', 1)], [0, 1]),  # the one that is left
    ([('A', 1), ('B', 1)], [('X', 1), ('Y', 1)], None),  # alike, and no name tells
    ([('A', 1)], [('A', 2)], None),  # the same name on another shape
    ([('A', 1)], [('X', 2), ('Y', 1)], [1]),
    ([('A', 1), ('B', 1)], [('A', 1)], None),
])
def test_a_body_is_picked_by_its_name_or_as_the_only_one_of_its_shape(mine, there, picked):
    assert linked._pick(bodies(*mine), bodies(*there)) == picked


def test_a_body_without_volume_has_no_size_to_compare():
    nothing = (0.0, 0.0, (0, 0, 0))
    assert not linked._same_size(nothing, nothing)
    assert linked._same_size((1.0, 6.0, (0, 0, 0)), (1.0, 6.0, (9, 9, 9)))


# Steps that a component takes from the one above it.

def extrude(name, **more):
    return dict(id=name, name=name, kind='extrude', suppressed=False, body_name=name, **more)


def taken(mine, there, picked):
    return Taken(NS(name='Frame'), [], bodies(*mine), bodies(*there), picked)


def test_taken_steps_remove_the_other_bodies_and_then_rename():
    part = dict(timeline=[extrude('Body1'), extrude('Body2')])
    assert taken([('Lid', 1)], [('Body1', 1), ('Body2', 2)], [0]).finish(part) is None
    assert part['timeline'][2:] == [
        dict(id='moved_remove', name='Bodies of other components', kind='remove', suppressed=False, bodies=['Body2']),
        dict(id='moved_name1', name='Name Lid', kind='rename_body', suppressed=False, body='Body1', body_name='Lid')]


def test_taken_steps_that_fit_as_they_are_get_nothing_added():
    part = dict(timeline=[extrude('Body1')])
    assert taken([('Body1', 1)], [('Body1', 1)], [0]).finish(part) is None
    assert part['timeline'] == [extrude('Body1')]


def test_a_finished_shape_needs_no_body_removed():
    part = dict(timeline=[dict(id='stored', kind='base_step')])
    assert taken([('Lid', 1)], [('Body1', 1), ('Body2', 2)], [0]).finish(part) is None
    assert part['timeline'] == [dict(id='stored', kind='base_step')]


def test_a_body_that_no_step_names_cannot_be_removed():
    part = dict(timeline=[extrude('Body1')])
    why = taken([('Body1', 1)], [('Body1', 1), ('Body2', 2), ('Body3', 3)], [0]).finish(part)
    assert why == "no exported step of Frame names the body Body2, Body3, so it can't be removed or renamed"
    assert part['timeline'] == [extrude('Body1')]


def test_only_steps_that_run_use_up_bodies():
    steps = [dict(kind='combine', keep_tools=False, tools=['Tool']), dict(kind='combine', keep_tools=True, tools=['Kept']),
             dict(kind='remove', bodies=['Gone']), dict(kind='surface_stitch', bodies=['Sheet']),
             dict(kind='split', body='Whole'), dict(kind='remove', bodies=['Back'], suppressed=True),
             dict(kind='extrude', body_name='New')]
    assert linked._consumed(steps) == {'Tool', 'Gone', 'Sheet', 'Whole'}


class Part:
    """A component whose bodies depend on where the timeline's marker stands."""

    def __init__(self, token, holder, stages, children=()):
        self.name, self.entityToken, self.holder, self.stages = token.title(), token, holder, stages
        self.occurrences = [NS(component=child) for child in children]

    @property
    def bRepBodies(self):
        return self.stages[self.holder['timeline'].markerPosition]


def split_up(above, below, own_steps=0, siblings=()):
    """Component Frame with component Lid in it. `above` and `below` are their bodies at each of the
    marker's positions, 0 to 2. The first step is Frame's; the second is Lid's when `own_steps`."""
    holder = {}
    lid = Part('lid', holder, below)
    frame = Part('frame', holder, above, [lid])
    root = NS(name='Root', entityToken='root', bRepBodies=[],
              occurrences=[NS(component=frame), *(NS(component=lid) for _ in siblings)])
    timeline = holder['timeline'] = fakes.Timeline([fakes.timeline_object(NS(), name) for name in ('Extrude1', 'Move1')])
    owned = {component_key(frame): [timeline.item(0)]}
    if own_steps:
        owned[component_key(lid)] = [timeline.item(1)]
    design = NS(allComponents=[root, frame, lid], rootComponent=root, timeline=timeline)
    return design, timeline, owned, frame, lid


def made(above, below, **options):
    design, timeline, owned, _frame, lid = split_up(above, below, **options)
    try:
        return linked.made_above(design, timeline, owned, lid)
    finally:
        assert timeline.markerPosition == 2


def test_bodies_moved_down_take_the_steps_above_with_their_new_names():
    found = made([[], [solid('Body1'), solid('Body2', 2)], []], [[], [], [solid('Cover')]])
    assert (found.above.name, [entry.name for entry in found.entries]) == ('Frame', ['Extrude1'])
    assert (found.removed, found.renamed) == (['Body2'], {'Body1': 'Cover'})


@pytest.mark.parametrize('above,below,options', [
    ([[], [solid('A')], [solid('A')]], [[], [], [solid('A')]], {}),  # it still has it, so this is a copy
    ([[], [], []], [[], [], [solid('A')]], {}),  # it never had a body
    ([[], [solid('A')], []], [[], [], []], {}),  # nothing to look for
    ([[], [solid('A')], []], [[], [], [solid('A'), solid('A', 2)]], {}),  # two bodies with one name
    ([[], [solid('A')], []], [[], [], [solid('A')]], dict(siblings=[1])),  # two components hold it
    ([[], [solid('A'), solid('K', 3)], [solid('K', 3)]], [[], [], [solid('B', 5)]], {}),  # it keeps others
])
def test_a_component_without_clear_steps_above_takes_none(above, below, options):
    assert made(above, below, **options) is None


@pytest.mark.parametrize('above,below,why', [
    ([solid('A')], [solid('A', 1, 5)], 'make bodies of this size, but not where Lid holds them'),
    ([solid('A')], [solid('A', 4)], "don't make exactly these bodies"),
    ([solid('A', 1), solid('B', 2)], [solid('B', 1), solid('A', 2)], 'have swapped names since'),
])
def test_steps_above_that_do_not_give_these_bodies_say_why(above, below, why):
    with pytest.raises(Unusable, match=why):
        made([[], above, []], [[], [], below])


def test_a_component_with_steps_of_its_own_takes_none_from_above():
    design, timeline, owned, _frame, lid = split_up([[], [solid('A')], []], [[], [], [solid('A')]], own_steps=1)
    assert linked.steps_above(design, timeline, owned, {}, lid) is None


def test_a_face_offset_of_the_component_above_is_no_step_of_its_own():
    design, timeline, owned, _frame, lid = split_up([[], [solid('A')], []], [[], [], [solid('A')]], own_steps=1)
    given = {id(timeline.item(1)): component_key(lid)}
    # The offset came after the move, so the steps taken from above would lose it.
    assert linked.steps_above(design, timeline, owned, given, lid) is None
    owned[component_key(lid)] = [timeline.item(0)]
    given = {id(timeline.item(0)): component_key(lid)}
    assert linked.steps_above(design, timeline, owned, given, lid).above.name == 'Frame'


def test_why_the_steps_above_do_not_fit_is_only_said_for_a_component_without_steps():
    stages = [[], [solid('A')], []], [[], [], [solid('A', 4)]]
    design, timeline, owned, _frame, lid = split_up(*stages)
    with pytest.raises(Unusable):
        linked.steps_above(design, timeline, owned, {}, lid)
    design, timeline, owned, _frame, lid = split_up(*stages, own_steps=1)
    given = {id(timeline.item(1)): component_key(lid)}
    assert linked.steps_above(design, timeline, owned, given, lid) is None


# Bodies that a component's steps make and that stand in another component now.

def left(above, below, steps=(), rolled=True):
    design, timeline, owned, frame, _lid = split_up(above, below)
    try:
        return linked.moved_out(design.allComponents, list(steps), frame, owned, timeline if rolled else None)
    finally:
        assert timeline.markerPosition == 2


MADE = [solid('Kept', 3), solid('Body2')]


@pytest.mark.parametrize('below,certain,alike', [
    (solid('Body2', 1, 7), ['Body2'], []),  # the name and the size
    (solid('Cover'), ['Body2'], []),  # the shape in its place
    (solid('Cover', 1, 7), [], ['Body2']),  # only the size
    (solid('Cover', 5), [], []),
])
def test_a_body_that_moved_out_is_certain_by_its_name_or_its_place(below, certain, alike):
    assert left([[], MADE, MADE[:1]], [[], [], [below]]) == (certain, alike)


def test_a_body_that_a_step_used_up_did_not_move_out():
    steps = [dict(kind='combine', keep_tools=False, tools=['Body2'])]
    assert left([[], MADE, MADE[:1]], [[], [], [solid('Body2')]], steps) == ([], [])


def test_without_rolling_only_the_names_tell():
    steps = [extrude('Kept'), extrude('Body2'), extrude('Body3')]
    assert left([[], MADE, MADE[:1]], [[], [], [solid('Body2', 9, 9)]], steps, rolled=False) == (['Body2'], [])


def test_nothing_moves_out_of_a_component_that_is_alone():
    alone = NS(name='Only', entityToken='only', bRepBodies=[solid('A')])
    other = in_file('arm')  # of a linked design
    other.bRepBodies = [solid('B')]
    assert linked.moved_out([alone, other], [extrude('B')], alone, {}, None) == ([], [])


def test_the_marker_goes_back_when_a_body_cannot_be_measured():
    with pytest.raises(Unusable, match="can't be measured"):
        left([[], [Unmeasured()], []], [[], [], [solid('Body2')]])


# Documents and versions.

def test_the_file_of_the_wanted_version_is_found_among_the_older_ones():
    old = fakes.DataFile('bracket', 2)
    latest = fakes.DataFile('bracket', 5, [old])
    assert linked._file_of_version(latest, 5) is latest
    assert linked._file_of_version(latest, 2) is old
    with pytest.raises(Unusable, match='uses version 3, and Fusion only offers version 5'):
        linked._file_of_version(latest, 3)
    with pytest.raises(Unusable, match="its version can't be checked"):
        linked._file_of_version(NS(), 3)


def test_a_document_without_a_file_has_no_key():
    assert linked._file_key(NS(dataFile=fakes.DataFile('bracket', 5))) == ('bracket', 5)
    assert linked._file_key(NS(dataFile=None)) is None


def test_a_document_that_does_not_say_whether_it_changed_counts_as_changed():
    assert linked._modified_document(NS(isModified=False)) is False
    assert linked._modified_document(Broken()) is True


def test_a_document_without_a_fusion_design_is_unusable():
    with pytest.raises(Unusable, match='it holds no Fusion design'):
        linked._design_of(NS(products=NS(itemByProductType=lambda kind: None)))


def refusing(*_):
    raise RuntimeError('3 : not now')


@pytest.mark.parametrize('close,closed', [(lambda save: True, True), (lambda save: None, True),
                                          (lambda save: False, False), (refusing, False)])
def test_a_linked_design_that_stays_open_is_named(close, closed):
    notes = []
    assert linked._close(NS(close=close), notes, 'Bracket') is closed
    assert bool(notes) is not closed
    assert all('Bracket' in note and 'close it without saving' in note for note in notes)


def test_a_document_is_active_only_when_the_application_says_so():
    app = NS(activeDocument=None)
    document = NS(activate=lambda: None)
    assert not linked._activate(app, document)
    document.activate = lambda: setattr(app, 'activeDocument', document)
    assert linked._activate(app, document)
    assert not linked._activate(app, NS(activate=refusing))


def test_a_marker_that_cannot_be_read_is_none():
    assert linked._marker(NS(timeline=NS(markerPosition=2, count=3))) == (2, 3)
    assert linked._marker(NS(designType=0)) == (0, 0)
    assert linked._marker(Broken()) is None


# Reading the parts of an opened design.

def opened(*parts, **design):
    root = NS(name='Bracket', entityToken='root', id='root', bRepBodies=[])
    return NS(rootComponent=root, allComponents=[root, *parts], **design)


def block(ident='block', volume=1.0):
    return NS(name='Block', entityToken=ident + '-token', id=ident, bRepBodies=[solid('A', volume)])


WANTED = [dict(did='c1', id='block', name='Block', bodies=['A'], shape=[(1.0, 6.0, (0.0, 0.0, 0.0))])]


def read_with(*steps, above=None):
    return lambda design: (lambda component: (dict(timeline=list(steps)), above), ['said'])


def test_a_part_with_steps_is_read_and_says_whose_steps_it_took():
    found = linked._read_parts(None, opened(block()), WANTED, read_with(dict(kind='sketch'), above=NS(id='frame')))
    assert found == dict(warnings=[], said=['said'], taken={'c1': 'frame'},
                         results={'c1': ('part', dict(timeline=[dict(kind='sketch')]))})


def failing(design):
    def read(component):
        raise ValueError('no sketch plane')
    return read, None


@pytest.mark.parametrize('parts,reader,why', [
    ([], read_with(), 'it has no component with the same id'),
    ([block(), block()], read_with(), 'several of its components have the same id'),
    ([block(volume=2.0)], read_with(),
     'its bodies differ from those of the linked component: body A of part Block (volume 1,000.00 to 2,000.00 mm3, +100%)'),
    ([block()], read_with(), 'no step of its timeline makes this part'),
    ([block()], read_with(dict(kind='base_mesh')), 'no step of its timeline makes this part'),
    ([block()], failing, 'reading it failed: no sketch plane'),
])
def test_a_part_that_is_not_read_says_why(parts, reader, why):
    assert linked._read_parts(None, opened(*parts), WANTED, reader)['results'] == {'c1': ('kept', why)}


def test_a_design_without_a_timeline_is_not_read_at_all():
    def reader(design):
        raise AssertionError('there are no steps to read')
    assert linked._read_parts(None, opened(block(), designType=0), WANTED, reader) == dict(
        warnings=[], results={'c1': ('kept', None)}, said=None, taken={})


# What is said about them at the end.

@pytest.mark.parametrize('rolled,notes', [
    ({}, []),
    ({'A': (False, False), 'B': (False, False)}, [LINKED_MODIFIED.format('A, B')]),
    ({'A': (True, False)}, [LINKED_UNRESTORED.format('A')]),
    ({'A': (False, True)}, [LINKED_CHECK.format('A')]),
    ({'A': (False, True), 'B': (True, True)}, [LINKED_CHECK.format('A, B') + LINKED_UNDO.format('B')]),
    ({'A': (False, False), 'B': (True, False), 'C': (True, True)},
     [LINKED_MODIFIED.format('A'), LINKED_UNRESTORED.format('B'), LINKED_CHECK.format('C') + LINKED_UNDO.format('C')]),
])
def test_only_designs_without_changes_of_their_own_may_be_discarded(rolled, notes):
    assert linked._save_notes(rolled) == notes


def unusable_row(did, name, warning, **more):
    return dict(did=did, name=name, design='Bracket', warning=warning, **more)


@pytest.mark.parametrize('warnings,lead', [((None, None), 'Info: '), ((None, 'a step is missing'), '')])
def test_a_design_that_cannot_be_opened_is_named_once_with_all_its_parts(warnings, lead):
    notes = []
    rows = [unusable_row(f'c{number}', name, warning, why='it is offline')
            for number, (name, warning) in enumerate(zip(('Arm', 'Claw'), warnings))]
    # Without an application: nothing may be opened for such rows.
    assert linked.read_linked(None, rows, None, notes) == ({'c0': ('closed', None), 'c1': ('closed', None)}, [], [])
    assert notes == [f'{lead}The linked design Bracket could not be used: it is offline. These parts keep what the '
                     'assembly shows: Arm, Claw']


def test_a_reference_without_a_file_is_named():
    notes = []
    results, _, _ = linked.read_linked(None, [unusable_row('c1', 'Arm', 'lost', reference=NS())], None, notes)
    assert results == {'c1': ('closed', None)}
    note, = notes
    assert "Fusion can't say which design and version it is" in note
