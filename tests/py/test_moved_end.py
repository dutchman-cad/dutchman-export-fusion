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


def padded(pad=.3, hole=True):
    """A plate of 3 x 4 x .5 with a pad of .8 x 1 on it that a hole of radius .15 may go through."""
    low, high, r, top = (0, 0, 0), (3, 4, .5), .15, .5 + pad
    ring = math.pi * r * r if hole else 0
    faces = [plane(0, 2, 0, -1, low, high, 12 - ring), plane(1, 2, .5, 1, low, high, 12 - (.8 if pad else ring)),
             plane(2, 1, 0, -1, low, high, 1.5), plane(3, 1, 4, 1, low, high, 1.5),
             plane(4, 0, 0, -1, low, high, 2), plane(5, 0, 3, 1, low, high, 2)]
    pairs = [(end, side) for end in (0, 1) for side in (2, 3, 4, 5)]
    if hole:
        faces.append(face(6, 'Cylinder', (1.4 + r, 2, top / 2), (-1, 0, 0), 2 * math.pi * r * top, (1.4 - r, 2 - r, 0),
                          (1.4 + r, 2 + r, top), dict(origin=(1.4, 2, 0), axis=(0, 0, 1), radius=r)))
        pairs.append((0, 6))
    if pad:
        a, b, at = (1, 1.5, .5), (1.8, 2.5, top), len(faces)
        faces += [plane(at, 2, top, 1, a, b, .8 - ring), plane(at + 1, 1, 1.5, -1, a, b, .8 * pad),
                  plane(at + 2, 1, 2.5, 1, a, b, .8 * pad), plane(at + 3, 0, 1, -1, a, b, pad), plane(at + 4, 0, 1.8, 1, a, b, pad)]
        pairs += [(1, at + i) for i in range(1, 5)] + [(at, at + i) for i in range(1, 5)]
    return body(faces, pairs, 6 + .8 * pad - ring * top)


def test_a_pad_pushed_flush_is_a_flat_cut_of_the_body():
    split, gone = moved_end.cut_flat('Body1', *shapes(padded(), padded(0)), 'Step1')
    assert split['plane']['origin'][2] == pytest.approx(5) and split['plane']['normal'] == [0, 0, 1]
    assert split['keep_name_at'][2] < 5 and gone == {'kind': 'remove', 'bodies': ['Body1 top (Step1)']}


def test_a_flat_cut_is_only_tried():
    assert "faces before it and" in refusal(padded(), padded(0))


@pytest.mark.parametrize('before,after', [
    (padded(), padded()),             # nothing changed
    (padded(0), padded()),            # it got higher
    (padded(), bar()),  # another body altogether
])
def test_other_changes_are_no_flat_cut(before, after):
    with pytest.raises(Unsupported, match='no end of the body'):
        moved_end.cut_flat('Body1', *shapes(before, after), 'Step1')
