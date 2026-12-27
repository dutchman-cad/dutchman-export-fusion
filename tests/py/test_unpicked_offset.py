"""Offset Face steps whose picked faces Fusion doesn't give, proven from the bodies around them."""

import math

import pytest

import fakes
from fakes import NS, obj
from extract import extract_design, face_moves, features, unpicked_offset
from extract.common import Context
from extract.features import Unsupported, extract_offset_faces
from test_assembly import occurrence
from test_extract import box_design, validate
from test_face_moves import block, body, chamfered, face, plane, rounded

_WHY = "Offset Face: Fusion doesn't give the picked faces, and "


class Step(NS):
    """An offset that lists no faces just before it, and `made` just after it."""

    @property
    def faces(self):
        return self.made if self.timeline.markerPosition > 2 else []


def run(before, after, distance, made=(), in_component=False, press_pull=False):
    """The box design with the offset as its third item, on bodies `before` and `after` it."""
    step = Step(objectType='adsk::fusion::OffsetFacesFeature', distance=fakes.param(distance),
                made=list(made))
    feature = obj('PressPullFeature', resolvedFeature=step) if press_pull else step
    design, _ = box_design([fakes.timeline_object(feature, 'Offset1')])
    step.timeline = design.timeline
    design.timeline._items[1].entity.bodies = [NS(name='Body1')]

    class Component:
        name, entityToken, occurrences = 'Block', 'block', []

        @property
        def bRepBodies(self):
            marker = design.timeline.markerPosition  # the extrude at index 1 makes the body
            found = after if marker > 2 else before
            return [] if marker < 2 else found if isinstance(found, list) else [found]

    component = Component()
    step.parentComponent = feature.parentComponent = component
    design.allComponents = [component]
    if in_component:
        for index in range(design.timeline.count):
            design.timeline.item(index).entity.parentComponent = component
        root = NS(name='Root', entityToken='root', bRepBodies=[],
                  occurrences=[occurrence('Block:1', component, 4)])
        design.rootComponent = root
        design.allComponents = [root, component]
    model = extract_design(fakes.fake_app(), design)
    assert design.timeline.markerPosition == 3
    validate(model)
    return model


def steps(model):
    return model['timeline'][2:]


def on(body, number):
    """A face of `body` as a step lists it, naming its body."""
    face = body.faces[number]
    face.body = NS(name=body.name)
    return face


def refusal(before, after, distance, **options):
    row, = steps(run(before, after, distance, **options))
    assert row['kind'] == 'unsupported' and _WHY in row['reason'], row
    return row['reason']


@pytest.mark.parametrize('height, distance', [(1.5, .5), (.7, -.3)])
def test_the_one_flat_face_that_moved_is_offset(height, distance):
    row, = steps(run(block(), block(z1=height), distance))
    assert row == {'id': 't3', 'name': 'Offset1', 'kind': 'offset_faces', 'suppressed': False,
                   'distance_mm': pytest.approx(distance * 10), 'faces': [[20, 15, 10]]}


def test_two_faces_that_moved_by_the_distance_are_one_step():
    row, = steps(run(block(), block(x1=4.5, z1=1.5), .5))
    assert (row['kind'], row['distance_mm']) == ('offset_faces', 5)
    assert sorted(row['faces']) == [[20, 15, 10], [40, 15, 5]]


def test_a_round_face_that_changed_its_radius_is_offset():
    row, = steps(run(block(holes=[(2, 1.5, .5)]), block(holes=[(2, 1.5, .4)]), .1))
    assert (row['kind'], row['distance_mm'], row['faces']) == ('offset_faces', pytest.approx(1), [[25, 15, 5]])


def test_each_body_takes_its_own_step():
    before = [block(), block(x0=6, x1=8)]
    after = [block(z1=1.5), block(x0=6, x1=8, z1=1.5)]
    after[1].name = before[1].name = 'Body2'
    first, second = steps(run(before, after, .5))
    assert [first['faces'], second['faces']] == [[[20, 15, 10]], [[70, 15, 10]]]
    assert first['name'] == 'Offset1' and second['name'] == 'Offset1_2'


def test_a_pattern_of_a_two_body_offset_repeats_both_steps():
    before = [block(), block(x0=6, x1=8)]
    after = [block(z1=1.5), block(x0=6, x1=8, z1=1.5)]
    after[1].name = before[1].name = 'Body2'
    component = NS(bRepBodies=before)
    ctx = NS(split_steps={})
    feature = obj('OffsetFacesFeature', distance=fakes.param(.5), parentComponent=component)
    entry = unpicked_offset.read(feature, 't3', 'Offset1', False, ctx)
    component.bRepBodies = after
    unpicked_offset.settle(entry, entry.pop('_unpicked'), feature)
    assert ctx.split_steps == {'Offset1': ['Offset1', 'Offset1_2']}


def test_the_point_is_moved_well_inside_the_face_as_it_was_before(monkeypatch):
    before = block()
    top = before.faces[1]
    monkeypatch.setattr(face_moves, 'inner_point',
                        lambda face: fakes.pt(1, 1, 1) if face is top else face.pointOnFace)
    row, = steps(run(before, block(z1=1.5), .5))
    assert row['faces'] == [[10, 10, 10]]


def test_a_listed_face_of_a_body_that_is_not_solid_is_refused():
    after = block(z1=1.5)
    sheet = block(x0=6, x1=8)
    sheet.name, sheet.isSolid = 'Sheet1', False
    reason = refusal([block(), sheet], [after, sheet], .5, made=[on(after, 1), on(sheet, 1)])
    assert "a face of Sheet1 for the step, which isn't a solid body" in reason


def test_it_is_read_in_the_component_that_holds_it():
    model = run(block(), block(z1=1.5), .5, in_component=True)
    part, = model['assembly']['documents'].values()
    row = part['timeline'][-1]
    assert (row['kind'], row['distance_mm'], row['faces']) == ('offset_faces', 5, [[20, 15, 10]])
    assert model['assembly']['refusals'] == []


def test_a_press_pull_that_made_an_offset_is_read_the_same_way():
    after = block(z1=1.5)
    row, = steps(run(block(), after, .5, made=[on(after, 1)], press_pull=True))
    assert (row['kind'], row['faces']) == ('offset_faces', [[20, 15, 10]])


def test_the_faces_fusion_lists_after_it_agree():
    after = block(z1=1.5)
    # The sides grew, and Fusion may list them with the face that moved.
    row, = steps(run(block(), after, .5, made=[on(after, 1), on(after, 2)]))
    assert row['faces'] == [[20, 15, 10]]


def test_a_moved_face_that_fusion_does_not_list_is_refused():
    after = block(z1=1.5)
    assert "isn't among the faces Fusion lists" in refusal(block(), after, .5, made=[on(after, 2)])


def test_faces_of_another_component_are_refused():
    after = block(z1=1.5)
    after.faces[1].body = NS(name='Body1', parentComponent=NS(name='Other', entityToken='other'))
    assert "another component's body" in refusal(block(), after, .5, made=[after.faces[1]])


def test_a_neighbor_that_vanished_is_refused():
    assert 'appeared or vanished' in refusal(block(holes=[(2, 1.5, .4)]), block(), .4)


def test_nothing_moved_is_refused():
    assert 'no face differs' in refusal(block(), block(), .5)


def test_another_distance_than_the_stated_one_is_refused():
    assert 'offset by 5 mm' in refusal(block(), block(z1=1.5), .3)


def test_the_other_side_than_the_stated_one_is_refused():
    assert 'offset by 5 mm' in refusal(block(), block(z1=1.5), -.5)


def test_a_round_that_changed_its_radius_beside_flat_faces_is_refused():
    # The radius of a fillet changed: its axis moves with it, which no offset does.
    assert 'neither an offset nor a straight move' in refusal(rounded(radius=1), rounded(radius=.5), .5)


def test_a_change_the_move_does_not_explain_is_refused():
    after = block(z1=1.5)
    after.volume += 1
    assert 'the volume' in refusal(block(), after, .5)


@pytest.mark.parametrize('distance', [None, 0])
def test_without_a_distance_it_is_refused(distance):
    assert 'distance is unavailable or zero' in refusal(block(), block(), distance)


def test_a_suppressed_step_is_refused():
    feature = obj('OffsetFacesFeature', distance=fakes.param(.5))
    design, _ = box_design([fakes.timeline_object(feature, 'Offset1', suspended=True)])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported' and 'no result to compare' in entry['reason']


def test_in_a_linked_design_it_is_refused():
    with pytest.raises(Unsupported, match="timeline isn't rolled"):
        extract_offset_faces(obj('OffsetFacesFeature', distance=fakes.param(.5)), 't3', 'Offset1', False,
                             NS(read_only=True))


@pytest.mark.parametrize('distance', [float('nan'), float('inf')])
def test_a_distance_that_is_no_number_is_refused(distance):
    with pytest.raises(Unsupported, match='distance is unavailable or zero'):
        unpicked_offset.read(obj('OffsetFacesFeature', distance=fakes.param(distance)), 't3', 'Offset1', False, NS())


@pytest.mark.parametrize('component', [None, NS(bRepBodies=[block(), block()])])
def test_bodies_that_cannot_be_read_before_it_are_refused(component):
    feature = obj('OffsetFacesFeature', distance=fakes.param(.5), parentComponent=component)
    with pytest.raises(Unsupported, match="the bodies just before it can't be read"):
        unpicked_offset.read(feature, 't3', 'Offset1', False, NS())


def test_the_part_being_read_is_compared_and_not_the_component_of_the_step():
    # A step of another component can offset faces of this part.
    here, other = NS(bRepBodies=[block()]), NS(bRepBodies=[])
    feature = obj('OffsetFacesFeature', distance=fakes.param(.5), parentComponent=other)
    entry = unpicked_offset.read(feature, 't3', 'Offset1', False, NS(starts=NS(component=here)))
    component, before, distance, _ = entry['_unpicked']
    assert component is here and list(before) == ['Body1'] and distance == .5


def test_bodies_that_cannot_be_read_after_it_are_refused():
    state = NS(bRepBodies=[block(), block()]), face_moves.shapes_of([block()]), .5, {}
    with pytest.raises(Unsupported, match="the bodies just after it can't be read: two bodies have the name Body1"):
        unpicked_offset.settle({'id': 't3', 'name': 'Offset1'}, state, obj('OffsetFacesFeature'))


class Gone:
    @property
    def faces(self):
        raise RuntimeError('2 : InternalValidationError')


@pytest.mark.parametrize('feature', [Gone(), NS(faces=[]), NS(), NS(faces=[NS(tempId=1)])])
def test_a_result_that_fusion_does_not_list_is_not_compared(feature):
    assert unpicked_offset._listed(feature, NS(entityToken='block')) is None


def boss_plate(top=.5, root_round=True):
    """A plate and round boss with a concave foot round in two trims, in cm."""
    made = block(z1=top)
    radius, fillet, height = .5, .1, 1.5
    outer = radius + fillet if root_round else radius
    foot = .5 + fillet if root_round else top
    made.faces[1].area -= math.pi * outer ** 2
    made.faces[1].pointOnFace = fakes.pt(.5, .5, top)
    sides = [face(6, 'Cylinder', (2 + radius, 1.5, (foot + height) / 2), (1, 0, 0),
                  2 * math.pi * radius * (height - foot),
                  (2 - radius, 1.5 - radius, foot), (2 + radius, 1.5 + radius, height),
                  dict(origin=(2, 1.5, 0), axis=(0, 0, 1), radius=radius)),
             plane(7, 2, height, 1, (2 - radius, 1.5 - radius, height),
                   (2 + radius, 1.5 + radius, height), math.pi * radius ** 2)]
    pairs = [(6, 7)]
    volume = 12 * top + math.pi * radius ** 2 * (height - top)
    if root_round:
        slant = math.sqrt(.5)
        for number, sign in ((8, 1), (9, -1)):
            low, high = sorted((2, 2 + sign * outer))
            sides.append(face(number, 'Torus', (2 + sign * (outer - fillet * slant), 1.5, foot - fillet * slant),
                              (sign * slant, 0, slant), math.pi * fillet * (outer * math.pi / 2 - fillet),
                              (low, 1.5 - outer, top), (high, 1.5 + outer, foot),
                              dict(origin=(2, 1.5, foot), axis=(0, 0, 1),
                                   majorRadius=outer, minorRadius=fillet)))
            pairs += [(1, number), (6, number)]
        pairs.append((8, 9))
        volume += math.pi * (outer * fillet ** 2 * (2 - math.pi / 2) - fillet ** 3 / 3)
    else:
        pairs.append((1, 6))
    # Rebuild the plate's edge list along with the added boss faces.
    pairs += [(i, j) for i, one in enumerate(made.faces) for j, other in enumerate(made.faces)
              if i < j and any(other in edge.faces for edge in one.edges)]
    for one in made.faces:
        one.edges = []
    return body(made.faces + sides, pairs, volume)


def picked_offset(before, after, trying, monkeypatch, distance=.3, picked=(1,), tangent=(8, 9), slanted=(), ctx=None):
    """Read named picks before the step, then settle their neighbors after it."""
    ctx = ctx or Context()
    ctx.trying = trying
    component = NS(bRepBodies=[before])
    for one in before.faces:
        one.body = before
    monkeypatch.setattr(features, '_tangent_faces', lambda faces: [before.faces[i] for i in tangent])
    monkeypatch.setattr(features, '_slanted_beside',
                        lambda faces: [('Body1', (0, 0, 0)) for _ in slanted])
    feature = obj('OffsetFacesFeature', inputFaces=[before.faces[i] for i in picked],
                  distance=fakes.param(distance), parentComponent=component)
    entry = extract_offset_faces(feature, 't3', 'Offset1', False, ctx)
    component.bRepBodies = [after]
    features.settle_offset_faces(feature, entry, entry.pop('_tangent'), False)
    return entry, ctx


def test_a_used_up_boss_foot_round_keeps_the_first_refusal(monkeypatch):
    before, after = boss_plate(), boss_plate(top=.8, root_round=False)
    snapshots = [face_moves.shapes_of([one]) for one in (before, after)]
    with pytest.raises(Unsupported) as original:
        face_moves.offset_faces(*snapshots, .3, [('Body1', 1)])
    assert 'only one gone face can be explained' in str(original.value)
    _, _, unmatched = features._offset_topology(dict(before=snapshots[0], distance=.3,
                                                    keys=[('Body1', 1)], tangent_keys=[('Body1', 8), ('Body1', 9)]),
                                               snapshots[1])
    suffix = f"; {unmatched} faces couldn't be matched" if unmatched is not None else ''
    ctx = Context()
    with pytest.raises(Unsupported) as refused:
        picked_offset(before, after, False, monkeypatch, ctx=ctx)
    assert str(refused.value) == f"{features._NO_TANGENT}: {original.value}{suffix}"
    assert ctx.tried == ['Offset1'] and ctx.warnings == []


def test_a_used_up_boss_foot_round_tries_only_the_named_face(monkeypatch):
    entry, ctx = picked_offset(boss_plate(), boss_plate(top=.8, root_round=False), True, monkeypatch)
    assert entry['kind'] == 'offset_faces' and entry['distance_mm'] == pytest.approx(3)
    assert entry['faces'] == [[5, 5, 5]]
    assert not entry.get('other_ways')
    assert ctx.tried == ['Offset1']
    assert 'only one gone face can be explained' in ctx.warnings[0]


@pytest.mark.parametrize('chamfer_path', [False, True])
def test_a_partial_topology_match_is_the_second_reading(monkeypatch, chamfer_path):
    partial = [('matched tangent neighbors', 'only neighbors with an offset match may have moved',
                [('Body1', [6, 6, 5]), ('Body1', [25, 15, 10])])]
    monkeypatch.setattr(features, '_offset_topology', lambda state, after: (None, partial, 1))
    entry, ctx = picked_offset(boss_plate(), boss_plate(top=.8, root_round=False), True, monkeypatch,
                               slanted=(1,) if chamfer_path else ())
    assert entry['faces'] == [[5, 5, 5]] and ctx.tried == ['Offset1']
    other, = entry['other_ways']
    assert other['if_shape_differs'] and other['note'] == f'{partial[0][0]}: {partial[0][1]}'
    assert other['steps'] == [{key: value for key, value in entry.items()
                               if not key.startswith('_') and key != 'other_ways'}
                              | {'faces': [[5, 5, 5], [25, 15, 10]]}]


@pytest.mark.parametrize('trying', [False, True])
@pytest.mark.parametrize('distance', [None, float('nan'), float('inf')])
def test_named_picks_without_a_readable_distance_are_always_refused(monkeypatch, trying, distance):
    with pytest.raises(Unsupported, match='^OffsetFaces signed distance is unavailable or non-finite$'):
        picked_offset(boss_plate(), boss_plate(top=.8, root_round=False), trying, monkeypatch,
                      distance=distance)


@pytest.mark.parametrize('trying', [False, True])
def test_a_used_up_boss_foot_round_without_named_picks_stays_refused(trying):
    before, after = boss_plate(), boss_plate(top=.8, root_round=False)
    ctx = Context()
    ctx.trying = trying
    component = NS(bRepBodies=[before])
    feature = obj('OffsetFacesFeature', distance=fakes.param(.3), parentComponent=component)
    entry = extract_offset_faces(feature, 't3', 'Offset1', False, ctx)
    component.bRepBodies = [after]
    with pytest.raises(Unsupported, match='only one gone face can be explained'):
        unpicked_offset.settle(entry, entry.pop('_unpicked'), feature)
    assert ctx.tried == []


def test_a_complete_topology_match_stays_proven_without_a_trial(monkeypatch):
    entry, ctx = picked_offset(chamfered(chamfer=.02), block(z1=.5), False, monkeypatch,
                               distance=-.5, tangent=(), slanted=(1,))
    assert entry['faces'] == [[19.9, 15, 10]]
    assert 'other_ways' not in entry and ctx.tried == []
