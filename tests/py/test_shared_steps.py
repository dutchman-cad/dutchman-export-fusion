"""The parts of extract/shared_steps.py on their own. test_start_shape.py runs them through whole exports."""

import pytest

import fakes
from fakes import NS, obj, pt
from extract import places, shared_steps
from extract.common import component_key


def body(name, volume=1.0, x=0.0, faces=6, mark=None):
    made = NS(name=name, volume=volume, area=6.0, faces=NS(count=faces),
              physicalProperties=NS(centerOfMass=pt(x, 0, 0)),
              boundingBox=NS(minPoint=pt(x - .5, 0, 0), maxPoint=pt(x + .5, 1, 1)))
    if mark:
        made.revisionId = mark
    return made


class Broken:
    """An object that raises for every property."""

    def __getattr__(self, name):
        raise RuntimeError('2 : InternalValidationError')


# What a body looks like, and when it counts as changed.

def test_a_body_is_known_by_its_size_its_faces_and_its_place():
    assert shared_steps._signature(body('A', 2, 1)) == (2.0, 6.0, 6, (1.0, 0.0, 0.0), (.5, 0.0, 0.0, 1.5, 1.0, 1.0))


def test_a_body_without_volume_of_its_own_is_measured_by_its_mass():
    bare = NS(physicalProperties=NS(volume=2, area=9), faces=[1, 2])
    assert shared_steps._signature(bare) == (2.0, 9.0, 2, None, None)


def test_a_change_mark_that_fusion_does_not_give_is_none():
    assert shared_steps._mark(body('A', mark='r1')) == 'r1'
    assert shared_steps._mark(body('A')) is None
    assert shared_steps._mark(NS(revisionId='')) is None
    assert shared_steps._mark(Broken()) is None


def test_a_body_with_a_known_mark_is_measured_again():
    # The volume differs, so this shows which of the two was taken.
    old = shared_steps._signature(body('A', 5))
    found, marked = shared_steps._read(NS(bRepBodies=[body('A', 1, mark='r1')]), {('A', 'r1'): old})
    assert found['A'][0][0] == 1.0 and marked == {('A', 'r1'): found['A'][0]}
    found, marked = shared_steps._read(NS(bRepBodies=[body('A', 1, mark='r2')]), {('A', 'r1'): old})
    assert found['A'][0][0] == 1.0 and list(marked) == [('A', 'r2')]


def test_two_bodies_with_one_name_are_both_kept():
    found, marked = shared_steps._read(NS(bRepBodies=[body('A', 1), body('A', 2)]), {})
    assert [row[0] for row in found['A']] == [1.0, 2.0] and marked == {}


@pytest.mark.parametrize('component', [Broken(), NS(bRepBodies=[NS(name='A')]), NS()],
                         ids=['broken', 'bare body', 'no bodies'])
def test_a_component_that_cannot_be_read_gives_nothing(component):
    assert shared_steps._read(component, {}) is None


@pytest.mark.parametrize('after,changed', [
    ([body('A'), body('B', 2)], set()),
    ([body('B', 2), body('A')], set()),
    ([body('A'), body('B', 2), body('C')], set()),  # a new body changes none that was there
    ([body('A')], {'B'}),
    ([body('A', 1 + 1e-9), body('B', 2)], set()),
    ([body('A', 1.001), body('B', 2)], {'A'}),
    ([body('A', faces=7), body('B', 2)], {'A'}),
    ([body('A', x=.01), body('B', 2)], {'A'}),
    ([body('A'), body('A'), body('B', 2)], {'A'}),
])
def test_the_bodies_that_differ_or_are_gone_have_changed(after, changed):
    def rows(*bodies):
        return shared_steps._read(NS(bRepBodies=list(bodies)), {})[0]
    assert shared_steps._changed(rows(body('A'), body('B', 2)), rows(*after)) == changed


# Which items of the timeline are looked at.

def test_only_items_that_can_change_a_body_are_compared():
    def item(kind, name, **more):
        return NS(entity=obj(kind, parentComponent='owner'), name=name, **more)
    entries = [item('Sketch', 'Sketch1'), item('ExtrudeFeature', 'Extrude1'),
               item('FilletFeature', 'Off', isSuppressed=True), item('Folder', 'Group1', isGroup=True),
               NS(name='Lost'), item('Joint', 'Joint1'), NS(entity=obj('ShellFeature'), name='Shell1'),
               item('FilletFeature', 'After the marker')]
    steps = shared_steps._shape_steps(entries, 7)
    assert [(index, entry.name, owner) for index, entry, owner in steps] == [
        (1, 'Extrude1', 'owner'), (6, 'Shell1', None)]


# Whether the coordinates of two components are the same place.

def occurrence(name, component, cells):
    return NS(name=name, component=component, transform2=NS(asArray=lambda: [*cells, 0, 0, 0, 1]))


HOME = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
AWAY = [1, 0, 0, 5, 0, 1, 0, 0, 0, 0, 1, 0]


@pytest.mark.parametrize('arm,plate,same', [
    ([HOME], [HOME], True),
    ([AWAY], [AWAY], True),
    ([HOME], [AWAY], False),
    ([HOME, AWAY], [HOME], False),  # placed twice, so no one place is its own
    ([], [HOME], False),
    ([[2, *HOME[1:]]], [HOME], False),  # a placement that isn't rigid
])
def test_two_components_share_a_space_when_each_stands_once_in_the_same_place(arm, plate, same):
    one, other = NS(name='Arm', entityToken='arm'), NS(name='Plate', entityToken='plate')
    root = NS(name='Root', entityToken='root')
    root.occurrences = ([occurrence(f'Arm:{n}', one, cells) for n, cells in enumerate(arm)]
                        + [occurrence(f'Plate:{n}', other, cells) for n, cells in enumerate(plate)])
    shares = shared_steps._same_space(NS(rootComponent=root))
    assert shares(one, other) is same and shares(other, one) is same
    assert shares(one, one) is True
    assert shares(root, other) is (plate == [HOME])


# The pass over the timeline.

class Part:
    """A component whose bodies are those of the marker's position; None can't be read there."""

    def __init__(self, token, design, stages):
        self.entityToken, self.name, self.design, self.stages = token, token.title(), design, stages

    @property
    def bRepBodies(self):
        found = self.stages[self.design.timeline.markerPosition]
        if found is None:
            raise RuntimeError('2 : InternalValidationError')
        return found


def shared(steps, given=None, refuse=(), marker=None, **stages):
    """Run share_steps on components with these bodies at each position. `steps` name the component
    each step stands in, `given` the steps by index that already go to another one, and `refuse` the
    (index, before) that Fusion doesn't roll to."""
    design = NS()
    parts = {name: Part(name, design, found) for name, found in stages.items()}
    root = NS(name='Root', entityToken='root', bRepBodies=[],
              occurrences=[occurrence(name + ':1', part, HOME) for name, part in parts.items()])
    parts['root'] = root
    design.rootComponent, design.allComponents = root, list(parts.values())
    entries = [fakes.timeline_object(obj('ShellFeature', parentComponent=parts.get(owner)), f'Step{n}')
               for n, owner in enumerate(steps, 1)]
    timeline = design.timeline = fakes.Timeline(entries)
    if marker is not None:
        timeline.markerPosition = marker
    start = timeline.markerPosition
    owned, notes = {}, []
    for entry, owner in zip(entries[:start], steps):
        if owner:
            owned.setdefault(component_key(parts[owner]), []).append(entry)

    def roll(entry, before):
        return (entries.index(entry), before) not in refuse and entry.rollTo(before)
    keys = {id(entries[n]): component_key(parts[name]) for n, name in (given or {}).items()}
    kept = places.begin()
    try:
        found = shared_steps.share_steps(design, timeline, entries, owned, keys, roll, notes.append)
    finally:
        places.end(kept)
    assert timeline.markerPosition == start
    order = {name: [entry.name for entry in owned.get(component_key(part), [])] for name, part in parts.items()}
    return {entry.name: found[id(entry)] for entry in entries if id(entry) in found}, order, notes


ARM = [[], [body('A')], [body('A')], [body('A')]]


def test_a_step_goes_to_the_other_component_that_it_changed_at_its_place():
    plate = [[], [], [body('P')], [body('P', .5)]]
    found, owned, notes = shared(['arm', 'plate', 'arm'], arm=ARM, plate=plate)
    assert owned == {'arm': ['Step1', 'Step3'], 'plate': ['Step2', 'Step3'], 'root': []}
    info = found['Step3']
    assert (info.where, info.unsure, list(info.names.values())) == ('Arm', False, ['Plate'])
    assert list(info.changed.values()) == [{'P'}]
    assert len(info.same_space) == 1 and info.strayed == set() and info.blind == set()
    assert list(found) == ['Step3'] and notes == []


def test_a_step_is_put_before_the_later_steps_of_the_other_component():
    arm = [[], [body('A')], [body('A')], [body('A')], [body('A')]]
    plate = [[], [], [body('P')], [body('P', .5)], [body('P', .25)]]
    _found, owned, _notes = shared(['arm', 'plate', 'arm', 'plate'], arm=arm, plate=plate)
    assert owned['plate'] == ['Step2', 'Step3', 'Step4']


def test_a_step_that_changes_only_its_own_component_is_not_shared():
    arm = [[], [body('A')], [body('A')], [body('A', 2)]]
    plate = [[], [], [body('P')], [body('P')]]
    found, owned, notes = shared(['arm', 'plate', 'arm'], arm=arm, plate=plate)
    assert (found, owned['plate'], notes) == ({}, ['Step2'], [])


def test_a_step_that_already_goes_to_that_component_is_not_shared_again():
    plate = [[], [], [body('P')], [body('P', .5)]]
    found, owned, _notes = shared(['arm', 'plate', 'arm'], given={2: 'plate'}, arm=ARM, plate=plate)
    assert found == {} and owned['plate'] == ['Step2']


def test_a_component_without_steps_keeps_its_finished_shape_and_the_step_is_still_noted():
    plate = [[body('P')], [body('P')], [body('P', .5)]]
    found, owned, _notes = shared(['arm', 'arm'], arm=ARM[:3], plate=plate)
    assert owned['plate'] == []
    assert list(found) == ['Step2'] and found['Step2'].same_space == set()


def test_a_body_that_a_step_adds_to_another_component_is_no_change_but_is_said():
    plate = [[], [], [body('P')], [body('P', .5)]]
    lid = [[], [], [], [body('L')]]
    found, _owned, _notes = shared(['arm', 'plate', 'arm'], arm=ARM, plate=plate, lid=lid)
    assert found['Step3'].gained == {'Lid'}
    assert list(found['Step3'].names.values()) == ['Plate']


def test_a_component_that_could_not_be_read_makes_the_next_change_unsure():
    arm = [[], [body('A')], [body('A')], [body('A')], [body('A')]]
    plate = [[], [], [body('P')], None, [body('P', .5)]]
    found, _owned, _notes = shared(['arm', 'plate', 'arm', 'arm'], arm=arm, plate=plate)
    assert list(found) == ['Step4'] and found['Step4'].unsure


def test_a_component_that_cannot_be_read_after_the_step_is_named():
    arm = [*ARM, [body('A')]]
    plate = [[], [], [body('P')], [body('P', .5)], [body('P', .5)]]
    lid = [[], [], [body('L')], None, [body('L')]]
    found, _owned, _notes = shared(['arm', 'plate', 'arm', 'arm'], arm=arm, plate=plate, lid=lid)
    assert list(found) == ['Step3'] and found['Step3'].blind == {'Lid'}


def test_a_change_across_a_step_that_was_not_rolled_to_is_unsure_and_its_place_is_not_used():
    arm = [[], [body('A')], [body('A')], [body('A')], [body('A')]]
    plate = [[], [], [body('P')], [body('P')], [body('P', .5)]]
    found, _owned, notes = shared(['arm', 'plate', 'arm', 'arm'], refuse=[(2, False)], arm=arm, plate=plate)
    assert found['Step4'].unsure and found['Step4'].same_space == set()
    assert notes == []


def test_a_roll_that_fails_at_either_end_is_said_by_the_name_of_the_step():
    plate = [[], [], [body('P')], [body('P', .5)]]
    found, _owned, notes = shared(['arm', 'plate', 'arm'], refuse=[(0, True), (2, False)], arm=ARM, plate=plate)
    assert found == {}
    first, last = notes
    assert first.startswith("Step1: Fusion couldn't roll its timeline to just before it")
    assert last.startswith("Step3: Fusion couldn't roll its timeline to just after it")


def test_steps_after_the_marker_are_not_looked_at():
    plate = [[], [], [body('P')], [body('P', .5)]]
    found, owned, _notes = shared(['arm', 'plate', 'arm'], marker=2, arm=ARM, plate=plate)
    assert found == {} and owned['plate'] == ['Step2']


def test_a_step_without_a_component_is_compared_and_shared_with_none():
    plate = [[], [], [body('P')], [body('P', .5)]]
    found, owned, _notes = shared(['arm', 'plate', None], arm=ARM, plate=plate)
    assert found == {} and owned['plate'] == ['Step2']


def test_a_design_with_one_component_is_not_rolled():
    def roll(*_):
        raise AssertionError('there is nothing to compare')
    design = NS(rootComponent=NS(name='Root', entityToken='root', bRepBodies=[body('A')]))
    design.allComponents = [design.rootComponent]
    entry = fakes.timeline_object(obj('ShellFeature', parentComponent=design.rootComponent), 'Step1')
    timeline = fakes.Timeline([entry])
    assert shared_steps.share_steps(design, timeline, [entry], {}, {}, roll, None) == {}


def test_the_marker_goes_back_when_the_pass_is_stopped():
    parts = [NS(name=name, entityToken=name, bRepBodies=[body('A')]) for name in ('Arm', 'Plate')]
    entry = fakes.timeline_object(obj('ShellFeature', parentComponent=parts[0]), 'Step1')
    timeline = fakes.Timeline([entry])

    def roll(item, before):
        timeline.markerPosition = 0
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        shared_steps.share_steps(NS(rootComponent=parts[0], allComponents=parts), timeline, [entry], {}, {}, roll, None)
    assert timeline.markerPosition == 1


def test_a_component_that_cannot_be_read_at_the_end_does_not_stop_the_others():
    plate = [[], [], [body('P')], [body('P', .5)]]
    found, _owned, _notes = shared(['arm', 'plate', 'arm'], arm=ARM, plate=plate, lid=[[], [], [body('L')], None])
    assert found['Step3'].blind == {'Lid'}


@pytest.mark.parametrize('field', ['volume', 'area', 'center', 'faces'])
def test_a_reused_mark_cannot_hide_a_change(field):
    a, b = body('A', mark='r'), body('A', mark='r')
    if field == 'volume':
        b.volume = 2
    elif field == 'area':
        b.area = 7
    elif field == 'center':
        b.physicalProperties.centerOfMass = pt(.1, 0, 0)
    else:
        b.faces.count = 7
    was, marks = shared_steps._read(NS(bRepBodies=[a, body('B')]), {})
    now, _ = shared_steps._read(NS(bRepBodies=[b, body('B')]), marks)
    assert shared_steps._changed(was, now) == {'A'}


def test_same_name_and_mark_do_not_merge_two_bodies():
    was, marks = shared_steps._read(NS(bRepBodies=[body('A', 1, mark='r'), body('A', 2, mark='r')]), {})
    now, _ = shared_steps._read(NS(bRepBodies=[body('A', 1, mark='r'), body('A', 3, mark='r')]), marks)
    assert shared_steps._changed(was, now) == {'A'}


@pytest.mark.parametrize('count', [1, 2])
def test_occurrence_bodies_are_measured_in_native_space(count):
    original = body('A')
    proxy = obj('BRepBody', assemblyContext=NS(), nativeObject=original)
    was, _ = shared_steps._read(NS(bRepBodies=[original] * count), {})
    now, _ = shared_steps._read(NS(bRepBodies=[proxy] * count), {})
    assert shared_steps._changed(was, now) == set()


def test_renamed_replacement_does_not_change_an_untouched_body():
    was, _ = shared_steps._read(NS(bRepBodies=[body('A'), body('B')]), {})
    now, _ = shared_steps._read(NS(bRepBodies=[body('C', 2), body('B')]), {})
    assert shared_steps._changed(was, now) == {'A'}
