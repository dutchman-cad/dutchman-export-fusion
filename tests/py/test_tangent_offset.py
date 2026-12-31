"""Trim changes across face offsets, using only saved surface snapshots."""

from copy import deepcopy

import pytest

from fakes import NS
from extract import face_moves as fm, features, tangent_offset
from extract.features import Unsupported
from test_face_moves import block, chamfered, plane, rounded


def shapes(body):
    return fm.shapes_of([body])


def read(before, after, distance=.5, picked=(4,), tangent=(5, 6)):
    return tangent_offset.match(before, after, distance, [('Body1', i) for i in picked],
                                [('Body1', i) for i in tangent])


def split(saved, index):
    """Split a face into two trims along z, without changing its supporting surface."""
    body = saved['Body1']
    one = body.faces[index]
    two = deepcopy(one)
    middle = sum(end[2] for end in one.box) / 2
    one.box[1][2], two.box[0][2] = middle, middle
    one.area /= 2
    two.area /= 2
    other = len(body.faces)
    for n in one.beside:
        body.faces[n].beside.add(other)
    two.beside.add(index)
    one.beside.add(other)
    body.keys[99] = other
    body.faces.append(two)
    return saved


def test_a_boss_round_stays_when_the_picked_top_moves():
    before = split(shapes(rounded()), 5)
    after = shapes(rounded(height=1.5))
    found, ways, _ = read(before, after, picked=(1,), tangent=(5, 99))
    assert found == [('Body1', [20, 15, 10])]
    assert not ways


def test_bottom_rounds_can_travel_with_a_pocket_face():
    before = shapes(rounded())
    after = split(shapes(rounded(depth=3.5)), 5)
    found, ways, _ = read(before, after)
    assert found == [('Body1', [15, 30, 5])]
    assert not ways


def test_a_neighbor_used_up_at_its_axis_is_still_a_moved_face():
    before = shapes(block(holes=[(2, 1.5, .5)]))
    after = shapes(block(x1=4.5))
    found, ways, unmatched = read(before, after, picked=(5,), tangent=(6,))
    assert found == [('Body1', [40, 15, 5]), ('Body1', [25, 15, 5])]
    assert not ways and unmatched == 1


def test_a_small_chamfer_can_disappear_in_the_swept_slab():
    before, after = shapes(chamfered(chamfer=.02)), shapes(block(z1=.5))
    found, ways, unmatched = read(before, after, distance=-.5, picked=(1,), tangent=())
    assert found == [('Body1', [19.9, 15, 10])]
    assert not ways and unmatched == 1


@pytest.mark.parametrize('side', ['before', 'after'])
def test_split_and_merged_faces_keep_their_offset_classification(side):
    before, after = shapes(rounded()), shapes(rounded(width=4.5, depth=3.5, radius=1.5))
    split(before if side == 'before' else after, 5)
    neighbors = (5, 6, 99) if side == 'before' else (5, 6)
    found, ways, _ = read(before, after, tangent=neighbors)
    assert found is not None and not ways
    assert len(found) == (4 if side == 'before' else 3)
    assert found[0] == ('Body1', [15, 30, 5])


def twins():
    faces = [fm._face(plane(i, 2, 1, 1, (x, 0, 1), (x + 1, 1, 1), 1))
             for i, x in enumerate((0, 3))]
    saved = NS(faces=faces, keys={0: 0, 1: 1}, volume=2, area=2, box=[[0, 0, 1], [4, 1, 1]])
    return {'Body1': saved}


def test_mirrored_twins_at_the_same_distance_are_not_swapped():
    before, after = twins(), twins()
    # The twin is already at the target height; its trim is across the gap.
    before['Body1'].faces[1] = tangent_offset._shift(before['Body1'].faces[1], [0, 0, .5])
    after['Body1'].faces[0] = tangent_offset._shift(after['Body1'].faces[0], [0, 0, .5])
    after['Body1'].faces[1] = tangent_offset._shift(after['Body1'].faces[1], [0, 0, .5])
    after['Body1'].faces.reverse()
    after['Body1'].volume += .5
    found, ways, _ = read(before, after, picked=(0,), tangent=(1,))
    assert found == [('Body1', [5, 5, 10])]
    assert not ways


def ambiguous():
    before = shapes(rounded())
    after = shapes(rounded(width=4.5, depth=3.5, radius=1.5))
    # A trim remains on the old cylinder as well as on its offset cylinder.
    after['Body1'].faces.append(deepcopy(before['Body1'].faces[5]))
    return before, after


def settle(monkeypatch, before, after, trying):
    ctx = NS(tried=[], warnings=[])

    def tries(name, why):
        ctx.tried.append(name)
        ctx.warnings.append(why)
        return trying

    ctx.tries = tries
    state = dict(component=NS(bRepBodies=[NS(name='Body1')]), before=before, keys=[('Body1', 4)],
                 tangent_keys=[('Body1', 5), ('Body1', 6)], distance=.5, ctx=ctx, rows=None, slanted=[])
    entry = dict(id='t3', name='Offset1', kind='offset_faces', suppressed=False, distance_mm=5,
                 faces=[[15, 30, 5]])
    monkeypatch.setattr(fm, 'shapes_of', lambda bodies: after)
    features.settle_offset_faces(NS(), entry, state, False)
    return entry, ctx


def test_an_ambiguous_chain_has_three_named_trials_in_the_right_order(monkeypatch):
    before, after = ambiguous()
    found, ways, _ = read(before, after)
    assert found is None
    assert [name for name, _, _ in ways] == ['all tangent neighbors', 'no tangent neighbors',
                                            'matched tangent neighbors']
    assert [len(reading) for _, _, reading in ways] == [3, 1, 2]
    assert len({why for _, why, _ in ways}) == 3
    with pytest.raises(Unsupported, match='faces appeared or vanished'):
        settle(monkeypatch, before, after, trying=False)
    entry, ctx = settle(monkeypatch, before, after, trying=True)
    assert ctx.tried == ['Offset1']
    assert 'faces appeared or vanished' in ctx.warnings[0]
    assert [len(entry['faces']), *[len(way['steps'][0]['faces']) for way in entry['other_ways']]] == [1, 2, 3]
    assert all(way['if_shape_differs'] and way['note'] for way in entry['other_ways'])


def test_one_uncertain_neighbor_has_two_distinct_trials():
    before, after = ambiguous()
    # The other tangent plane stays, so the matched-only set equals no neighbors.
    after['Body1'].faces[6] = deepcopy(before['Body1'].faces[6])
    found, ways, _ = read(before, after)
    assert found is None and len(ways) == 2
    assert [name for name, _, _ in ways] == ['all tangent neighbors', 'no tangent neighbors']


def test_a_hopeless_change_keeps_the_refusal_and_adds_the_unmatched_count(monkeypatch):
    before, after = shapes(rounded()), shapes(block(holes=[(1, 1, .3)]))
    assert read(before, after)[0:2] == (None, [])
    after = shapes(rounded(width=4.5, depth=3.5, radius=1.5))
    extra = deepcopy(after['Body1'].faces[5])
    extra.kind = 'Unknown'
    after['Body1'].faces.append(extra)
    with pytest.raises(Unsupported, match="faces appeared or vanished.*1 faces couldn't be matched"):
        settle(monkeypatch, before, after, trying=False)
    entry, ctx = settle(monkeypatch, before, after, trying=True)
    assert entry['faces'] == [[15, 30, 5]] and not entry.get('other_ways')
    assert "1 faces couldn't be matched" in ctx.warnings[0]


def test_a_linked_design_is_refused_before_reading_bodies():
    class Unread:
        @property
        def bRepBodies(self):
            pytest.fail('a linked timeline must not be read')

    with pytest.raises(Unsupported, match="a linked design's timeline isn't rolled"):
        features.settle_offset_faces(NS(), {}, {'component': Unread()}, True)


def test_wrong_volume_and_remote_changes_are_not_proven():
    before = shapes(rounded())
    after = split(shapes(rounded(width=4.5, depth=3.5, radius=1.5)), 5)
    after['Body1'].volume += 1
    found, ways, _ = read(before, after)
    assert found is None
    assert len(ways) == 1 and ways[0][0] == 'matched tangent neighbors'
    assert len(ways[0][2]) == 3
    after = split(shapes(rounded(width=4.5, depth=3.5, radius=1.5)), 5)
    remote = fm._face(plane(77, 2, 0, -1, (8, 0, 0), (9, 1, 0), 1))
    before['Body1'].faces.append(remote)
    after['Body1'].faces.append(deepcopy(remote))
    after['Body1'].faces[-1].area += 1
    assert read(before, after)[0] is None


def test_partial_surface_matches_are_alternatives_to_the_named_picks(monkeypatch):
    before = shapes(rounded())
    after = split(shapes(rounded(width=4.5, depth=3.5, radius=1.5)), 5)
    after['Body1'].volume += 1
    with pytest.raises(Unsupported, match='faces appeared or vanished'):
        settle(monkeypatch, before, after, trying=False)
    entry, ctx = settle(monkeypatch, before, after, trying=True)
    assert entry['faces'] == [[15, 30, 5]] and ctx.tried == ['Offset1']
    other, = entry['other_ways']
    assert other['if_shape_differs'] and other['note'].startswith('matched tangent neighbors:')
    assert len(other['steps'][0]['faces']) == 3


def test_five_hundred_faces_are_compared_locally(monkeypatch):
    faces = [fm._face(plane(i, 2, 1, 1, (i * 3, 0, 1), (i * 3 + 1, 1, 1), 1))
             for i in range(500)]
    was = NS(faces=faces, keys={i: i for i in range(500)}, volume=500, area=500,
             box=[[0, 0, 1], [1498, 1, 1]])
    before, after = {'Body1': was}, {'Body1': deepcopy(was)}
    after['Body1'].faces[0] = tangent_offset._shift(faces[0], [0, 0, .5])
    after['Body1'].volume += .5
    calls = []
    same = fm._same_surface
    monkeypatch.setattr(fm, '_same_surface', lambda a, b: calls.append(1) or same(a, b))
    found, ways, _ = read(before, after, picked=(0,), tangent=())
    assert found == [('Body1', [5, 5, 10])] and not ways
    assert len(calls) < 5000


@pytest.mark.parametrize('kind', ['Plane', 'Cylinder', 'Cone', 'Torus'])
def test_each_analytic_surface_matches_at_exactly_the_stated_distance(kind):
    from test_face_moves import alone
    from math import sqrt

    if kind == 'Plane':
        made = NS(name='Body1', faces=[plane(0, 0, 1, 1, (1, 0, 0), (1, 1, 1), 1)],
                  volume=1, area=1, boundingBox=NS())
    elif kind == 'Cylinder':
        made = alone(kind, (1, 0, .5), (1, 0, 0), origin=(0, 0, 0), axis=(0, 0, 1), radius=1)
    elif kind == 'Cone':
        made = alone(kind, (1, 0, 1), (sqrt(.5), 0, -sqrt(.5)), origin=(0, 0, 0), axis=(0, 0, 1))
    else:
        made = alone(kind, (2, 0, .5), (0, 0, 1), origin=(0, 0, 0), axis=(0, 0, 1),
                     majorRadius=2, minorRadius=.5)
    a = fm._face(made.faces[0])
    a.beside = set()
    b = deepcopy(a)
    distance = .2
    if kind == 'Plane':
        b = tangent_offset._shift(a, [distance, 0, 0])
    elif kind == 'Cylinder':
        b.radius += distance
    elif kind == 'Cone':
        b = tangent_offset._shift(a, [v * distance / a.slope for v in a.axis])
    else:
        b.minor += distance
    was = NS(faces=[a], keys={0: 0}, volume=1, area=1, box=deepcopy(a.box))
    now = NS(faces=[b], keys={0: 0}, volume=1 + distance, area=1, box=deepcopy(b.box))
    before, after = {'Body1': was}, {'Body1': now}
    found, ways, _ = read(before, after, distance=distance, picked=(0,), tangent=())
    assert found == [('Body1', fm._mm(a.point))] and not ways
    assert read(before, after, distance=.3, picked=(0,), tangent=())[0:2] == (None, [])
    assert read(before, after, distance=-distance, picked=(0,), tangent=())[0:2] == (None, [])


def test_an_unreadable_after_body_is_one_refused_step():
    class Broken:
        @property
        def bRepBodies(self):
            raise RuntimeError('unavailable')

    with pytest.raises(Unsupported, match='which faces tangent to the selected ones it moved'):
        features.settle_offset_faces(NS(), {}, {'component': Broken()}, False)


def rim_and_groove(gap=.3, distance=.2, gone=1, grow_tube=False):
    """Saved analytic patches of a rounded boss meeting a shallow groove.

    The rim is tangent to its cap and cylindrical support. The narrow groove
    wall lies between another advancing plane and the rim. These stand-ins
    exercise correspondence and contact math, not a kernel's trim construction.
    All lengths here are made up, in cm.
    """
    from math import pi

    def flat(z, sense):
        return NS(kind='Plane', normal=[0, 0, sense], level=z * sense,
                  point=[1, 0, z], area=pi, box=[[-1, -1, z], [1, 1, z]], beside=set())

    def cylinder(radius, low, high):
        return NS(kind='Cylinder', normal=[1, 0, 0], origin=[0, 0, 0], axis=[0, 0, 1],
                  radius=radius, sense=1, point=[radius, 0, (low + high) / 2],
                  area=2 * pi * radius * (high - low),
                  box=[[-radius, -radius, low], [radius, radius, high]], beside=set())

    def torus(major, minor, z):
        return NS(kind='Torus', normal=[1, 0, 0], origin=[0, 0, z], axis=[0, 0, 1],
                  radius=major, minor=minor, sense=1, point=[major + minor, 0, z],
                  area=pi * pi * major * minor,
                  box=[[-major - minor, -major - minor, z], [major + minor, major + minor, z + minor]],
                  beside=set())

    faces = [flat(4, 1), cylinder(4, 1, 3), torus(3, 1, 3), flat(4 + gap, -1)]
    faces += [cylinder(3, 4, 4 + gap) for _ in range(gone)]
    for i in range(gone):
        faces[4 + i].area /= gone
        faces[4 + i].point[0] *= 1 if i % 2 == 0 else -1
    for i, j in [(0, 2), (1, 2), *[(k, n) for k in range(4, len(faces)) for n in (2, 3)]]:
        faces[i].beside.add(j)
        faces[j].beside.add(i)
    before = NS(faces=faces, keys={i: i for i in range(len(faces))}, volume=40,
                area=sum(f.area for f in faces), box=[[-4, -4, 0], [4, 4, 5]])
    new = deepcopy(faces[:4])
    new[0] = flat(4 + distance, 1)
    new[0].beside = {2}
    if grow_tube:
        new[1] = cylinder(4 + distance, 1, 3)
        new[1].beside = {2}
        new[2] = torus(3, 1 + distance, 3)
    else:
        new[2] = torus(3, 1, 3 + distance)
    new[2].beside = {0, 1, 3}
    new[3] = flat(4 + gap - distance, -1)
    new[3].beside = {2}
    after = NS(faces=new, keys={i: i for i in range(4)}, volume=41,
               area=sum(f.area for f in new), box=deepcopy(before.box))
    return {'Body1': before}, {'Body1': after}


def closing_read(before, after, distance=.2, picked=(0, 3), tangent=(1, 2)):
    return read(before, after, distance=distance, picked=picked, tangent=tangent)


def test_a_rounded_rim_can_consume_a_groove_wall_only_as_a_trial():
    before, after = rim_and_groove()
    found, ways, _ = closing_read(before, after)
    assert found is None and len(ways) == 1
    assert ways[0][0] == 'closing gap 1'
    assert ways[0][2] == [('Body1', [10, 0, 40]), ('Body1', [10, 0, 43])]


def test_a_groove_gap_that_remains_is_not_treated_as_a_consumed_face():
    before, after = rim_and_groove(gap=1)
    wall = deepcopy(before['Body1'].faces[4])
    wall.box[0][2] += .2
    wall.box[1][2] -= .2
    after['Body1'].faces.append(wall)
    after['Body1'].keys[4] = 4
    after['Body1'].faces[2].beside = {0, 1, 4}
    after['Body1'].faces[3].beside = {4}
    assert tangent_offset._consumption_readings(before['Body1'], after['Body1'], .2,
                                               {0, 3}, {1, 2}) == []
    assert closing_read(before, after) == tangent_offset._match(
        before, after, .2, [('Body1', 0), ('Body1', 3)], [('Body1', 1), ('Body1', 2)])
    # The existing surface reader still handles an ordinary surviving gap.
    before = shapes(rounded())
    after = shapes(rounded(width=4.5, depth=3.5, radius=1.5))
    found, ways, _ = read(before, after)
    assert found is not None and not ways


def test_two_narrow_faces_can_be_used_up_in_one_trial():
    before, after = rim_and_groove(gone=2)
    found, ways, _ = closing_read(before, after)
    assert found is None and len(ways) == 1
    assert len(ways[0][2]) == 2


@pytest.mark.parametrize('fault', ['wide', 'remote', 'no contact', 'no new edge', 'extra image',
                                    'wrong tube', 'wrong cylinder', 'unexplained second loss'])
def test_an_unexplained_lost_face_has_no_consumption_reading(fault):
    before, after = rim_and_groove(gone=2 if fault == 'unexplained second loss' else 1)
    was, now = before['Body1'], after['Body1']
    if fault == 'wide':
        was.faces[4].box[1][2] += 1
    elif fault == 'remote':
        was.faces[4].beside = {1}
    elif fault == 'no contact':
        now.faces[2].origin[0] += .01
    elif fault == 'no new edge':
        now.faces[3].beside.clear()
        now.faces[2].beside.remove(3)
    elif fault == 'extra image':
        now.faces.append(deepcopy(now.faces[1]))
    elif fault == 'wrong tube':
        now.faces[2].minor += .01
    elif fault == 'wrong cylinder':
        now.faces[1].radius += .01
    else:
        was.faces[5].box[1][2] += 1
    assert tangent_offset._consumption_readings(was, now, .2, {0, 3}, {1, 2}) == []
    assert closing_read(before, after)[0:2] == (None, [])


def test_a_torus_can_change_tube_radius_only_with_its_cylindrical_support():
    before, after = rim_and_groove(grow_tube=True)
    found, ways, _ = closing_read(before, after)
    assert found is None and len(ways) == 1
    assert len(ways[0][2]) == 4


def test_a_torus_can_change_ring_radius_with_an_offset_cylinder():
    before, after = rim_and_groove()
    after['Body1'].faces[1].radius += .2
    after['Body1'].faces[2].radius += .2
    found, ways, _ = closing_read(before, after)
    assert found is None and len(ways) == 1
    assert len(ways[0][2]) == 3  # The tube stays the same, so don't offset the torus.


def test_a_consumption_trial_is_gated_by_the_existing_rebuild_opt_in(monkeypatch):
    before, after = rim_and_groove()
    for face in (*before['Body1'].faces, *after['Body1'].faces):
        face.centroid = [(a + b) / 2 for a, b in zip(*face.box)]
    monkeypatch.setattr(fm, 'shapes_of', lambda bodies: after)
    ctx = NS(tries=lambda name, why: False)
    state = dict(component=NS(bRepBodies=[NS(name='Body1')]), before=before,
                 keys=[('Body1', 0), ('Body1', 3)], tangent_keys=[('Body1', 1), ('Body1', 2)],
                 distance=.2, ctx=ctx, rows=None, slanted=[])
    entry = dict(id='t1', name='Offset', kind='offset_faces', suppressed=False,
                 distance_mm=2, faces=[[10, 0, 40], [10, 0, 43]])
    with pytest.raises(Unsupported):
        features.settle_offset_faces(NS(), deepcopy(entry), state, False)
    calls = []
    ctx.tries = lambda name, why: calls.append(why) or True
    features.settle_offset_faces(NS(), entry, state, False)
    assert len(calls) == 1 and entry['faces'] == [[10, 0, 40], [10, 0, 43]]


def ambiguous_rim():
    before, after = rim_and_groove(grow_tube=True)
    was, now = before['Body1'], after['Body1']
    # Separate trims on the same supporting torus. Either trim can be the one
    # whose tube grew; no nearest-point tie breaker is allowed to choose it.
    was.faces.append(deepcopy(was.faces[2]))
    was.keys[5] = 5
    was.faces[5].point = [-4, 0, 3]
    now.faces.append(deepcopy(was.faces[2]))
    was.faces[4].beside.add(5)
    now.faces[3].beside.add(4)
    return before, after


def test_two_complete_readings_are_two_trials():
    before, after = ambiguous_rim()
    found, ways, _ = closing_read(before, after, tangent=(1, 2, 5))
    assert found is None and len(ways) == 2
    assert [label for label, _, _ in ways] == ['closing gap 1', 'closing gap 2']
    assert ways[0][2] != ways[1][2]
    selections = tangent_offset._consumption_readings(before['Body1'], after['Body1'], .2,
                                                      {0, 3}, {1, 2, 5})
    assert {frozenset(s) for s in selections} == {frozenset({0, 1, 2, 3}), frozenset({0, 1, 3, 5})}


def test_a_third_complete_correspondence_is_refused_instead_of_truncated():
    before, after = ambiguous_rim()
    was, now = before['Body1'], after['Body1']
    was.faces.append(deepcopy(was.faces[2]))
    now.faces.append(deepcopy(now.faces[4]))
    was.faces[4].beside.add(6)
    now.faces[3].beside.add(5)
    assert tangent_offset._consumption_readings(was, now, .2, {0, 3}, {1, 2, 5, 6}) == []


@pytest.mark.parametrize('degrees', [30, 60, 120])
def test_a_corner_cylinder_and_its_torus_can_travel_farther_than_the_offset(degrees):
    from test_face_moves import slanted

    was = shapes(slanted(degrees=degrees))['Body1']
    now = shapes(slanted(depth=3.5, degrees=degrees))['Body1']
    mapping = {i: i for i in range(len(was.faces))}
    assert tangent_offset._follows(5, was, now, mapping, set(mapping) - {5}, {4})
    origin = [*was.faces[5].origin[:2], .2]
    rim = NS(kind='Torus', origin=origin, axis=[0, 0, 1], sense=1,
             radius=.8, minor=.2, beside={0, 5})
    was.faces.append(rim)
    now.faces.append(NS(**{**vars(rim), 'origin': [*now.faces[5].origin[:2], .2]}))
    was.faces[0].beside.add(7)
    was.faces[5].beside.add(7)
    now.faces[0].beside.add(7)
    now.faces[5].beside.add(7)
    mapping[7] = 7
    assert tangent_offset._follows(7, was, now, mapping, set(mapping) - {7}, {4, 5})
    now.faces[7].origin[0] += .01
    assert not tangent_offset._follows(7, was, now, mapping, set(mapping) - {7}, {4, 5})



def test_a_shallow_groove_cap_can_be_wholly_swept_away():
    before, after = rim_and_groove(gap=.15)
    found, ways, _ = closing_read(before, after)
    assert found is None and len(ways) == 1


def test_a_selected_face_cannot_disappear_in_the_new_reading():
    before, after = rim_and_groove()
    assert tangent_offset._consumption_readings(before['Body1'], after['Body1'], .2,
                                               {0, 3, 4}, {1, 2}) == []
