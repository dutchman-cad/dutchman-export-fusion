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
