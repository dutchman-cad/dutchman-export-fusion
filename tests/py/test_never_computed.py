"""A step's effect belongs to each part, regardless of where its timeline item stands."""

import copy

import pytest

import fakes
from fakes import NS, obj, pt
from extract import describe, failed_step, uncomputed_extrude
from extract.features import Unsupported
from test_describe import plane_face
from test_unread import Refusing, PLATE, POCKET, POST, flat, joined


def body(face):
    return NS(name='Body', isSolid=True, faces=[face], edges=[None] * 4, vertices=[None] * 4,
              boundingBox=NS(minPoint=pt(-2, -2, -2), maxPoint=pt(2, 2, 2)),
              physicalProperties=NS(volume=8., area=24., centerOfMass=pt(.5, 0, 0)))


def assembly(changes, unread=False):
    timeline = fakes.Timeline([fakes.timeline_object(obj('ExtrudeFeature'), 'Step')])
    # Stand-ins reject reads anywhere but the two markers beside this step.
    class Component:
        def __init__(self, name, changed):
            self.name, self.changed = name, changed

        @property
        def bRepBodies(self):
            assert timeline.markerPosition in (0, 1)
            if unread and self.name == 'Second' and timeline.markerPosition == 1:
                return [Refusing(body(plane_face((0, 0, 0), 4)), 'faces')]
            return [body(plane_face((0, 0, int(self.changed and timeline.markerPosition == 1)), 4))]

    components = [Component(name, changed) for name, changed in zip(('First', 'Second'), changes)]
    timeline.item(0).entity.parentComponent = components[0]
    timeline.item(0).healthState = 4
    timeline.item(0).errorOrWarningMessage = ''
    design = NS(timeline=timeline, allComponents=components, rootComponent=components[0], allParameters=[],
                parentDocument=NS(name='Assembly', dataFile=None))
    def roll(step, before):
        timeline.markerPosition = 0 if before else 1
        return True
    return design, roll


@pytest.mark.parametrize('changes', [(False, True), (True, True), (False, False)])
def test_each_part_is_compared_even_when_the_shared_summary_says_it_changed(changes):
    design, roll = assembly(changes)
    step = design.timeline.item(0)
    for component, changed in zip(design.allComponents, changes):
        starts = NS(read_only=False, component=component, timeline=design.timeline, roll=roll,
                    key=component.name, _present=lambda: component.bRepBodies)
        design.timeline.markerPosition = 7
        why = failed_step.why_kept(starts, step, NS(changed={component.name: {'Body'}}), 4)
        assert (why is not None) == changed
        assert design.timeline.markerPosition == 7


@pytest.mark.parametrize('change', ['geometry', 'area', 'centroid', 'boundingBox', 'count', 'order', 'unreadable'])
def test_every_face_measurement_counts_even_with_identical_body_properties(change):
    before = plane_face((0, 0, 0), 4)
    after = copy.deepcopy(before)
    if change == 'geometry':
        after.geometry = obj('Cylinder')
    elif change == 'area':
        after.area += 1
    elif change == 'centroid':
        after.centroid = pt(.5, 0, 0)
    elif change == 'boundingBox':
        after.boundingBox.maxPoint.x += 1
    elif change == 'unreadable':
        after = Refusing(after, 'centroid')
    timeline = NS(markerPosition=9)
    def roll(step, before):
        timeline.markerPosition = 0 if before else 1
        return True
    old, new = body(before), body(after)
    if change == 'count':
        new.faces.append(copy.deepcopy(after))
    if change == 'order':
        other = plane_face((0, 0, 1), 4)
        old.faces.append(other)
        new.faces.insert(0, other)
    starts = NS(read_only=False, component=NS(), timeline=timeline, roll=roll,
                _present=lambda: [old if timeline.markerPosition == 0 else new])
    why = failed_step.why_kept(starts, NS(healthState=4), None, 4)
    assert (why is not None) == (change != 'order')
    assert timeline.markerPosition == 9


@pytest.mark.parametrize('changes,unread', [((False, True), False), ((True, True), False),
                                          ((False, False), False), ((False, True), True)])
@pytest.mark.parametrize('by', ['exporter', 'builder'])
def test_one_description_includes_each_refusing_part_and_restores_marker(changes, unread, by):
    design, _ = assembly(changes, unread)
    parts = {str(i): {'source': {'document': component.name}, 'timeline': []}
             for i, component in enumerate(design.allComponents)}
    model = {'assembly': {'documents': parts}, 'check': {'fell_back': [
        {'part': key, 'refused': [{'name': 'Step', 'why': 'refused'}]} for key in parts]}}
    if by == 'exporter':
        model.pop('check')
        for component in design.allComponents:
            describe.note(design, 0, 'Step', 'ExtrudeFeature', 'refused', component)
    else:
        describe.learn(model)
    design.timeline.markerPosition = 7
    report = describe.Report(fakes.fake_app(), model)
    report.read(design)
    row, = report.said()['steps']
    assert 'not described' not in row
    described_parts = row['parts in which it was refused']
    assert len(described_parts) == 2
    for i, (part, changed) in enumerate(zip(described_parts, changes)):
        effect = part['what it did']
        assert part['part'] == i + 1
        if unread and i == 1:
            assert 'not described' in effect
        elif changed:
            changed_body, = effect
            assert changed_body['before']['faces'] == changed_body['after']['faces'] == 1
            assert changed_body['faces that are gone'] and changed_body['faces that are new']
        else:
            assert effect == 'nothing to the bodies of this part'
    text = describe.text_of(report.said())
    assert all(name not in text for name in ('First', 'Second', 'Assembly', '"Step"'))
    assert design.timeline.markerPosition == 7


def test_a_step_editable_in_its_home_is_still_described_in_the_other_part(monkeypatch):
    design, _ = assembly((False, True))
    first, second = design.allComponents
    describe.note(design, 0, 'Step', 'ExtrudeFeature', 'refused', second)
    model = {'assembly': {'documents': {
        'a': {'source': {'document': first.name}, 'timeline': [{'kind': 'extrude', 'name': 'Step'}]},
        'b': {'source': {'document': second.name}, 'timeline': []}}}}
    design.timeline.markerPosition = 7
    report = describe.Report(fakes.fake_app(), model)
    report.read(design)
    row, = report.said()['steps']
    assert len(row['parts in which it was refused']) == 1
    assert row['what it did'] == 'nothing to the bodies of its own component'
    assert row['parts in which it was refused'][0]['what it did'][0]['faces that are new']
    assert design.timeline.markerPosition == 7
    def fail(*args):
        raise RuntimeError('unreadable')
    monkeypatch.setattr(describe._Reader, 'settings', fail)
    report = describe.Report(fakes.fake_app(), model)
    report.read(design)
    assert report.said()['steps'][0]['not described'] == 'unreadable'
    assert design.timeline.markerPosition == 7


@pytest.mark.parametrize('op', ['cut', 'join'])
@pytest.mark.parametrize('try_it', [False, True])
@pytest.mark.parametrize('unreadable', [False, True])
def test_missing_operation_and_profile_use_only_the_changed_parts_new_end(op, try_it, unreadable):
    face, _, volume, center = POCKET if op == 'cut' else POST
    face = copy.deepcopy(face)
    face.boundingBox = NS(minPoint=pt(1, .5, center[2]), maxPoint=pt(2, 2.5, center[2]))
    old_face = flat(0, 4, 0, 3, 1)
    old_face.boundingBox = NS(minPoint=pt(0, 0, 1), maxPoint=pt(4, 3, 1))
    before, after = copy.deepcopy(PLATE), joined(PLATE, volume, center, -1 if op == 'cut' else 1)
    before.faces, after.faces = [old_face], [face]
    if unreadable:
        after.faces = [Refusing(face, 'centroid')]
    for b in (before, after):
        b.boundingBox = NS(minPoint=pt(0, 0, 0), maxPoint=pt(4, 3, 3))
    timeline = NS(markerPosition=7)
    class Component:
        @property
        def bRepBodies(self):
            assert timeline.markerPosition in (0, 1)
            return [before if timeline.markerPosition == 0 else after]
    def roll(step, before):
        timeline.markerPosition = 0 if before else 1
        return True
    starts = NS(read_only=False, component=Component(), timeline=timeline, roll=roll)
    starts._present = lambda: starts.component.bRepBodies
    feature = Refusing(NS(isSolid=True, hasTwoExtents=False, isThinExtrude=False), 'operation', 'profile')
    step = NS(entity=feature)
    tried = []
    ctx = NS(tries=lambda *args: tried.append(args) or try_it)
    refusal = Unsupported('original refusal')
    if try_it and not unreadable:
        row = uncomputed_extrude.read(feature, 't1', 'Step', ctx, starts, step, None, refusal)
        assert row['kind'] == 'extrude' and row['operation'] == op
        assert row['targets'] == ['Body1'] and row['_path_sketches']
    else:
        with pytest.raises(Unsupported) as caught:
            uncomputed_extrude.read(feature, 't1', 'Step', ctx, starts, step, None, refusal)
        assert caught.value is refusal
    assert tried == ([] if unreadable else [('Step', 'original refusal')])
    assert timeline.markerPosition == 7
