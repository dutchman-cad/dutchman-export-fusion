"""Steps that move a whole end of a body, as cutting it off, moving it, and joining it again."""

import math

import pytest

from extract import face_moves, moved_end
from extract.features import Unsupported
from test_face_moves import body, face, moved, plane, refusal


def bar(length=6.0, hole=5.4, near=.8, width=2.0, thick=.8, bevel=.3, volume=None):
    """A bar along x. Its far end has a beveled top edge and a cross hole; another hole stands still."""
    r, x1, low, high = .2, length, (0, 0, 0), (length, width, thick)
    slope = 1 / math.sqrt(2)
    circle = math.pi * r * r
    faces = [plane(0, 2, 0, -1, low, high, x1 * width - 2 * circle),
             plane(1, 2, thick, 1, low, (x1 - bevel, width, thick), (x1 - bevel) * width - 2 * circle),
             plane(2, 1, 0, -1, low, high, x1 * thick - bevel * bevel / 2),
             plane(3, 1, width, 1, low, high, x1 * thick - bevel * bevel / 2),
             plane(4, 0, 0, -1, low, high, width * thick),
             plane(5, 0, x1, 1, low, (x1, width, thick - bevel), width * (thick - bevel)),
             face(6, 'Plane', (x1 - bevel / 2, width / 2, thick - bevel / 2), (slope, 0, slope),
                  width * bevel / slope, (x1 - bevel, 0, thick - bevel), (x1, width, thick),
                  dict(origin=(x1, 0, thick - bevel), normal=(slope, 0, slope)))]
    pairs = [(0, i) for i in (2, 3, 4, 5)] + [(1, i) for i in (2, 3, 4, 6)] + [(2, 4), (2, 5), (2, 6), (3, 4), (3, 5),
                                                                               (3, 6), (5, 6)]
    for number, x in ((7, near), (8, hole)):
        faces.append(face(number, 'Cylinder', (x + r, width / 2, thick / 2), (-1, 0, 0), 2 * math.pi * r * thick,
                          (x - r, width / 2 - r, 0), (x + r, width / 2 + r, thick),
                          dict(origin=(x, width / 2, 0), axis=(0, 0, 1), radius=r)))
        pairs += [(0, number), (1, number)]
    size = x1 * width * thick - bevel * bevel / 2 * width - 2 * circle * thick
    return body(faces, pairs, size if volume is None else volume)


def shapes(*bodies):
    return [face_moves.body_shape(one) for one in bodies]


def in_bar(length):
    return lambda point: all(0 < v < size for v, size in zip(point, (length, 2.0, .8)))


def test_a_longer_end_is_cut_off_moved_and_joined_and_the_rest_follows():
    split, move, longer, join = moved_end.rows('Body1', *shapes(bar(), bar(7.0, 6.4)), 'Step1', in_bar(7.0))
    x = split['plane']['origin'][0]
    assert 10 < x < 52 and split['plane']['normal'] == pytest.approx([1, 0, 0])
    assert split['keep_name_at'][0] < x
    assert [row['name'] for row in split['result_bodies']] == ['Body1', 'Body1 end (Step1)']
    assert move['bodies'] == ['Body1 end (Step1)'] and [row[3] for row in move['matrix']] == pytest.approx([10, 0, 0, 1])
    assert (longer['kind'], longer['body'], longer['distance_mm']) == ('offset_faces', 'Body1', pytest.approx(10))
    assert longer['faces'][0][0] == pytest.approx(x)
    assert 0 < longer['faces'][0][1] < 20 and 0 < longer['faces'][0][2] < 8
    assert join == {'kind': 'combine', 'target': 'Body1', 'tools': ['Body1 end (Step1)'], 'operation': 'join',
                    'keep_tools': False}


def test_a_shorter_end_loses_the_piece_before_it():
    first, second, gone, move, join = moved_end.rows('Body1', *shapes(bar(), bar(4.0, 3.4)), 'Step1', None)
    high, low = (row['plane']['origin'][0] for row in (first, second))
    assert high - low == pytest.approx(20) and 10 < low and high < 52
    assert gone == {'kind': 'remove', 'bodies': ['Body1 piece (Step1)']}
    assert move['matrix'][0][3] == pytest.approx(-20) and join['tools'] == ['Body1 end (Step1)']


def test_the_near_end_can_move_too():
    # Seen from the far end, nothing but the origin differs: the wall at x = 0 and its hole moved by 5 mm.
    was, now = shapes(bar(), bar(6.5, 5.9, 1.3))
    for one in now.faces:
        for point in (one.point, one.centroid, *one.box, *([one.origin] if hasattr(one, 'origin') else [])):
            point[0] -= .5
        if one.kind == 'Plane':
            one.level = sum(a * b for a, b in zip(one.normal, one.point))
    now.box = [[v - (.5 if i == 0 else 0) for i, v in enumerate(corner)] for corner in now.box]
    now.faces[7].point, now.faces[7].centroid = ([v + shift for v, shift in zip(p, (-.5, 0, 0))]
                                                 for p in (was.faces[7].point, was.faces[7].centroid))
    now.faces[7].box = [[corner[0] - .5, *corner[1:]] for corner in was.faces[7].box]
    now.faces[7].origin = [was.faces[7].origin[0] - .5, *was.faces[7].origin[1:]]
    found = moved_end.read(was, now)
    assert found.way == pytest.approx([-1, 0, 0]) and found.far == pytest.approx(.5)


@pytest.mark.parametrize('after,why', [
    (bar(7.0, 6.4, bevel=.2), 'no end of the body moved as a whole'),       # the bevel changed as well
    (bar(7.0, 6.4, volume=9.0), "the volume or the box of the body doesn't fit"),
    (bar(1.7, 1.1), 'right up to the faces that stand still'),  # the two holes would overlap
    (bar(1.80002, 1.20002), 'right up to the faces that stand still'),
    (bar(), 'no end of the body moved as a whole'),
])
def test_anything_else_is_no_moved_end(after, why):
    with pytest.raises(Unsupported, match=why):
        moved_end.read(*shapes(bar(), after))


def test_a_hole_that_stays_counts_to_the_rest_and_the_cut_goes_behind_it():
    found = moved_end.read(*shapes(bar(), bar(7.0, 5.4)))
    assert (found.still, found.end) == (pytest.approx(5.6), pytest.approx(5.7))


def test_a_cut_without_a_point_inside_is_refused():
    with pytest.raises(Unsupported, match='no point inside the cut'):
        moved_end.rows('Body1', *shapes(bar(), bar(7.0, 6.4)), 'Step1', lambda point: False)


def test_the_design_gets_the_steps_and_a_note():
    rows = moved(bar(), bar(4.0, 3.4))
    assert [row['kind'] for row in rows] == ['split', 'split', 'remove', 'move', 'combine']
    assert [row['name'] for row in rows] == ['Step1', 'Step1_2', 'Step1_3', 'Step1_4', 'Step1_5']


def test_a_body_that_got_shorter_than_its_volume_says_stays_refused():
    assert "isn't a face move" in refusal(bar(), bar(4.0, 3.4, volume=9.0))


def test_a_round_pin_keeps_its_two_plain_steps():
    from test_face_moves import post
    assert moved_end.plain_pin(moved_end.read(*shapes(post(), post(drop=.4))))


def end_trial(before, after, monkeypatch, trying=True):
    from extract.common import Context
    from fakes import NS
    ctx = Context()
    ctx.trying = trying
    entry = dict(id='t3', name='Step1')
    monkeypatch.setattr(moved_end, 'within', lambda body: body.contains_for_test)
    face_moves.settle_face_move(entry, (NS(bRepBodies=[after]), face_moves.shapes_of([before]), ctx))
    return entry, ctx


def ends_of(entry):
    """The steps of the reading that cuts the end off, wherever it stands among the tries."""
    ways = [[entry, *entry.get('_more_steps', [])], *(way['steps'] for way in entry.get('other_ways', []))]
    return next(steps for steps in ways if steps[0]['kind'] == 'split')


def test_a_beveled_plate_end_takes_its_slot_without_deleting_faces(monkeypatch):
    from face_move_bodies import enclosed_volume, plate
    before, after = plate(), plate(length=3.2, low=-1.7, pocket_y=-1, split=True)
    for solid in (before, after):
        assert enclosed_volume(solid) == pytest.approx(solid.volume)
    # Added length .2 times the wall cross-section integral: w*h - 2*c^2.
    assert after.volume-before.volume == pytest.approx(.2*(4*.4-2*.04**2))
    with pytest.raises(Unsupported):
        end_trial(before, after, monkeypatch, trying=False)
    entry, ctx = end_trial(before, after, monkeypatch)
    rows = ends_of(entry)
    assert ctx.tried == ['Step1']
    assert [r['kind'] for r in rows] == ['split', 'move', 'offset_faces', 'combine']
    assert [r[3] for r in rows[1]['matrix']] == pytest.approx([0, -2, 0, 1])
    cut = rows[0]['plane']['origin'][1]
    assert -6.6 < cut < 11
    assert rows[2]['distance_mm'] == pytest.approx(2)
    assert rows[2]['faces'][0][1] == pytest.approx(cut)
    assert after.contains_for_test([v/10 for v in rows[2]['faces'][0]])


def test_a_thicker_plate_can_have_round_walls_of_different_heights(monkeypatch):
    from face_move_bodies import enclosed_volume, plate
    before, after = plate(unequal=True), plate(height=.7, split=True)
    for solid in (before, after):
        assert enclosed_volume(solid) == pytest.approx(solid.volume)
    # Only the straight middle grows: rounded rectangle area minus capsule area.
    section = 4*3-(4-math.pi)*.4**2 - (2*.1*.4+math.pi*.1**2)
    assert after.volume-before.volume == pytest.approx(.3*section)
    rounds = [f for f in before.faces if f.geometry.objectType.endswith('::Cylinder')]
    assert len({round(f.area, 6) for f in rounds}) > 2
    variable = before.faces[-1]  # the small round's edge above it is cut by a sloping plane
    height = variable.boundingBox.maxPoint.z-variable.boundingBox.minPoint.z
    assert variable.area != pytest.approx(.1*math.pi/2*height)
    with pytest.raises(Unsupported):
        end_trial(before, after, monkeypatch, trying=False)
    entry, ctx = end_trial(before, after, monkeypatch)
    rows = ends_of(entry)
    assert ctx.tried == ['Step1']
    assert [r['kind'] for r in rows] == ['split', 'move', 'offset_faces', 'combine']
    assert [r[3] for r in rows[1]['matrix']] == pytest.approx([0, 0, 3, 1])
    assert .4 < rows[0]['plane']['origin'][2] < 3.6
    assert rows[2]['distance_mm'] == pytest.approx(3)
    assert after.contains_for_test([v/10 for v in rows[2]['faces'][0]])


def test_a_split_surface_never_hides_an_unrelated_change(monkeypatch):
    from face_move_bodies import plate
    before, after = plate(), plate(length=3.2, low=-1.7, pocket_y=-.9, split=True)
    with pytest.raises(Unsupported):
        moved_end.read(*shapes(before, after))
    after = plate(length=3.2, low=-1.7, pocket_y=-1, split=True)
    after.volume += 1
    with pytest.raises(Unsupported, match='volume or the box'):
        moved_end.read(*shapes(before, after))


def test_an_unreadable_containment_property_refuses_the_new_end_try(monkeypatch):
    from face_move_bodies import plate
    from extract.common import Context
    from fakes import NS
    def broken(body):
        def inside(point):
            raise RuntimeError('unreadable')
        return inside
    monkeypatch.setattr(moved_end, 'within', broken)
    ctx = Context()
    ctx.trying = True
    before, after = plate(), plate(length=3.2, low=-1.7, pocket_y=-1, split=True)
    assert face_moves._moved_ends('Step1', NS(bRepBodies=[after]),
                                 face_moves.shapes_of([before]), face_moves.shapes_of([after])) is None


def test_a_new_reading_never_takes_the_place_of_an_older_one(monkeypatch):
    from face_move_bodies import plate
    before, after = plate(), plate(length=3.2, low=-1.7, pocket_y=-1, split=True)
    older = [({"kind": "offset_faces", "distance_mm": 2, "faces": [[1, 2, 3]]}, "Body1")]
    monkeypatch.setattr(face_moves, 'flush_moves', lambda *shapes: [older])
    entry, _ = end_trial(before, after, monkeypatch)
    assert entry['kind'] == 'offset_faces' and entry['faces'] == [[1, 2, 3]]
    assert '_more_steps' not in entry
    ends = entry['other_ways'][0]
    assert ends['if_shape_differs'] and ends['note'] == 'the end cut off, moved, and joined again'
    assert [s['kind'] for s in ends['steps']] == ['split', 'move', 'offset_faces', 'combine']
