"""A translated chamfer can border straight holes, bosses, and rounded corners."""

import math

import pytest

import fakes
from extract import extract_design, face_moves, moved_end
from extract.features import Unsupported
from fakes import NS
from test_extract import box_design, validate
from test_face_moves import blend_trial, body, chamfered, face, plane


def plate(top=2.0, hole=False, boss=False, corner=False):
    """A made-up plate with one beveled edge and nearby vertical round walls.

    A large rounded corner leaves a narrow strip of top beside the bevel. The boss's cap
    stays at its old height, so its wall grows when the plate gets thinner.
    """
    width, depth, bevel, radius = 4.0, 3.0, .2, 2.5 if corner else 0.0
    root = math.sqrt(.5)
    low, high = (0, 0, 0), (width, depth, top)
    cut = (1 - math.pi / 4) * radius * radius
    bore = math.pi * .15 ** 2 if hole else 0.0
    post = math.pi * .2 ** 2 if boss else 0.0
    faces = [plane(0, 2, 0, -1, low, high, width * depth - cut - bore),
             plane(1, 2, top, 1, low, (width - bevel, depth, top),
                   (width - bevel) * depth - cut - bore - post),
             plane(2, 1, 0, -1, low, high, width * top - bevel ** 2 / 2),
             plane(3, 1, depth, 1, (radius, 0, 0), high, (width - radius) * top - bevel ** 2 / 2),
             plane(4, 0, 0, -1, low, (0, depth - radius, top), (depth - radius) * top),
             plane(5, 0, width, 1, low, (width, depth, top - bevel), depth * (top - bevel)),
             face(6, 'Plane', (width - bevel / 2, depth / 2, top - bevel / 2), (root, 0, root),
                  depth * bevel / root, (width - bevel, 0, top - bevel), high,
                  dict(origin=(width - bevel / 2, 0, top - bevel / 2), normal=(root, 0, root)))]
    pairs = [(0, i) for i in (2, 3, 4, 5)] + [(1, i) for i in (2, 3, 4, 6)]
    pairs += [(2, 4), (2, 5), (3, 5), (5, 6), (2, 6), (3, 6)]
    if corner:
        i = len(faces)
        faces.append(face(i, 'Cylinder', (radius * (1 - root), depth - radius + radius * root, top / 2),
                          (-root, root, 0), math.pi / 2 * radius * top, (0, depth - radius, 0),
                          (radius, depth, top), dict(origin=(radius, depth - radius, 0), axis=(0, 0, 1), radius=radius)))
        pairs += [(0, i), (1, i), (3, i), (4, i)]
    else:
        pairs.append((3, 4))
    if hole:
        i, x, y, r = len(faces), 3.5, .7, .15
        faces.append(face(i, 'Cylinder', (x + r, y, top / 2), (-1, 0, 0), 2 * math.pi * r * top,
                          (x - r, y - r, 0), (x + r, y + r, top),
                          dict(origin=(x, y, 0), axis=(0, 0, 1), radius=r)))
        pairs += [(0, i), (1, i)]
    if boss:
        i, x, y, r, cap = len(faces), 3.4, 2.2, .2, 3.5
        faces.append(face(i, 'Cylinder', (x + r, y, (top + cap) / 2), (1, 0, 0), 2 * math.pi * r * (cap - top),
                          (x - r, y - r, top), (x + r, y + r, cap),
                          dict(origin=(x, y, 0), axis=(0, 0, 1), radius=r)))
        faces.append(plane(i + 1, 2, cap, 1, (x - r, y - r, cap), (x + r, y + r, cap), post))
        pairs += [(1, i), (i, i + 1)]
    volume = (width * depth - cut - bore) * top - depth * bevel ** 2 / 2 + post * (3.5 - top)
    return body(faces, pairs, volume)


def ways(before, after, distance):
    return face_moves.chamfer_along_ways(
        face_moves.shapes_of([before]), face_moves.shapes_of([after]), distance,
        ('Body1', 1), [2, 1.5, 2], 'Step1', lambda point: True)


@pytest.mark.parametrize('distance', [-.4, .4])
@pytest.mark.parametrize('neighbors', [dict(hole=True), dict(boss=True), dict(corner=True),
                                        dict(hole=True, boss=True, corner=True)])
def test_round_neighbors_allow_measured_offsets_only_in_a_trial(monkeypatch, distance, neighbors):
    before, after = plate(**neighbors), plate(2 + distance, **neighbors)
    monkeypatch.setattr(moved_end, 'within', lambda body: lambda point: True)
    with pytest.raises(Unsupported, match='too near to a chamfer that moved'):
        blend_trial(before, after, distance, trying=False, point=[20, 15, 20])
    entry, ctx = blend_trial(before, after, distance, point=[20, 15, 20])
    assert ctx.tried == ['Step1'] and len(ctx.warnings) == 1
    steps = [entry, *entry.pop('_more_steps', [])]
    expected = [10 * distance / math.sqrt(2), 10 * distance]
    assert [row['distance_mm'] for row in steps] == pytest.approx(expected if distance < 0 else expected[::-1])
    assert all(row['kind'] == 'offset_faces' and row['body'] == 'Body1' for row in steps)
    assert steps[-1 if distance < 0 else 0]['faces'] == [[20, 15, 20]]
    if neighbors.get('boss'):
        # The unmoved cap overlaps the moving group's height: no plane can separate the two.
        assert 'other_ways' not in entry
    else:
        alternate, = entry['other_ways']
        assert alternate['if_shape_differs']
        rows = alternate['steps']
        assert [row['kind'] for row in rows] == (
            ['split', 'split', 'remove', 'move', 'combine'] if distance < 0 else
            ['split', 'move', 'offset_faces', 'combine'])
        move = next(row for row in rows if row['kind'] == 'move')
        assert [row[3] for row in move['matrix']] == pytest.approx([0, 0, 10 * distance, 1])
        assert len({row['id'] for row in rows}) == len(rows)
        assert rows[0]['result_bodies'][0]['name'] == 'Body1'
    design, _ = box_design()
    # Validate the emitted split rows and alternatives with the model contract.
    model = extract_design(fakes.fake_app(), design)
    model['timeline'] += steps
    validate(model)


def test_distant_shortened_walls_are_accounted_for():
    before, after = plate(corner=True), plate(1.6, corner=True)
    was, now = (face_moves.shapes_of([b])['Body1'] for b in (before, after))
    # The wall behind the bevel isn't a neighbor of the selected top.
    assert 5 not in was.faces[1].beside
    assert now.faces[5].area < was.faces[5].area
    assert len(ways(before, after, -.4)) == 2


@pytest.mark.parametrize('fault', ['wall area', 'wall extent', 'remote face', 'chamfer trim', 'volume', 'body box'])
def test_every_face_and_the_body_must_fit_before_the_new_trials_are_offered(fault):
    before, after = plate(hole=True, boss=True), plate(1.6, hole=True, boss=True)
    if fault == 'wall area':
        after.faces[5].area += .1
    elif fault == 'wall extent':
        after.faces[5].boundingBox.maxPoint.z += .1
    elif fault == 'remote face':
        after.faces[-1].area += .1  # the unchanged boss cap
    elif fault == 'chamfer trim':
        after.faces[6].area += .1
    elif fault == 'volume':
        after.volume += .1
    else:
        after.boundingBox.maxPoint.x += .1
    with pytest.raises(Unsupported, match=face_moves.NO_STEP):
        ways(before, after, -.4)


def test_a_chamfer_left_in_place_is_a_different_offset_reading():
    before, after = chamfered(), chamfered(.3, top=1.1)
    with pytest.raises(Unsupported, match='no chamfer moved'):
        ways(before, after, .1)
    # Offset Faces already handles a selected flat face without translating its bevel.
    found = face_moves.offset_faces(face_moves.shapes_of([before]), face_moves.shapes_of([after]), .1,
                                    [('Body1', 1)])
    assert len(found) == 1


def test_a_hole_crossing_the_bevel_is_outside_the_complete_translation_proof():
    before, after = plate(hole=True), plate(1.6, hole=True)
    # A crossing bore clips the bevel's outline and gives its wall a sloping upper edge.
    # Its trims cannot be equal translated faces or a square-ended straight wall.
    for made in (before, after):
        bore = made.faces[-1]
        bore.pointOnFace.x = 4
        bore.geometry.origin.x = 3.9
        bore.boundingBox.minPoint.x, bore.boundingBox.maxPoint.x = 3.75, 4.05
        edge = NS(faces=[bore, made.faces[6]])
        bore.edges.append(edge)
        made.faces[6].edges.append(edge)
    after.faces[6].area -= .03
    after.faces[-1].area -= .02
    with pytest.raises(Unsupported, match=face_moves.NO_STEP):
        ways(before, after, -.4)


def test_a_failed_containment_read_drops_only_the_group_alternative():
    before, after = plate(corner=True), plate(2.4, corner=True)
    def broken(point):
        raise RuntimeError('unreadable')
    found = face_moves.chamfer_along_ways(
        face_moves.shapes_of([before]), face_moves.shapes_of([after]), .4,
        ('Body1', 1), [2, 1.5, 2], 'Step1', broken)
    assert len(found) == 1 and len(found[0]) == 2


def test_an_unreadable_face_keeps_the_guarded_refusal():
    before, after = plate(corner=True), plate(1.6, corner=True)
    class Unreadable:
        @property
        def area(self):
            raise RuntimeError('unreadable')
    after.faces[-1] = Unreadable()
    with pytest.raises(Unsupported, match="faces of the bodies around the face move cannot be read"):
        blend_trial(before, after)
