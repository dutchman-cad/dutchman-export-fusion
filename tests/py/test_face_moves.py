"""Steps that move faces, worked out from the bodies just before and just after them."""

import math
import sys

import pytest

import fakes
from fakes import NS, obj, pt
from extract import extract_design, face_moves, features
from extract.features import Unsupported, inner_point
from test_extract import box_design, validate


def face(number, kind, point, normal, area, low, high, shape):
    surface = {key: pt(*value) if isinstance(value, tuple) else value for key, value in shape.items()}
    return obj('BRepFace', tempId=number, geometry=obj(kind, **surface), pointOnFace=pt(*point), area=area,
               centroid=pt(*[(a + b) / 2 for a, b in zip(low, high)]),
               boundingBox=NS(minPoint=pt(*low), maxPoint=pt(*high)), edges=[],
               evaluator=NS(getNormalAtPoint=lambda at, n=normal: (True, pt(*n))))


def body(faces, pairs, volume, name='Body1'):
    for one, other in pairs:
        edge = NS(faces=[faces[one], faces[other]])
        faces[one].edges.append(edge)
        faces[other].edges.append(edge)
    low = [min(getattr(f.boundingBox.minPoint, k) for f in faces) for k in 'xyz']
    high = [max(getattr(f.boundingBox.maxPoint, k) for f in faces) for k in 'xyz']
    area = sum(f.area for f in faces)
    return NS(name=name, isSolid=True, faces=faces, volume=volume, area=area,
              boundingBox=NS(minPoint=pt(*low), maxPoint=pt(*high)),
              physicalProperties=NS(volume=volume, area=area, centerOfMass=pt(0, 0, 0)))


def plane(number, axis, level, way, low, high, area):
    """A flat face square to an axis; `way` is +1 or -1, the side its outside is on."""
    normal = [0, 0, 0]
    normal[axis] = way
    low, high = list(low), list(high)
    low[axis] = high[axis] = level
    point = [(a + b) / 2 for a, b in zip(low, high)]
    return face(number, 'Plane', point, normal, area, low, high, dict(origin=tuple(point), normal=tuple(normal)))


def block(x0=0.0, x1=4.0, y0=0.0, y1=3.0, z1=1.0, holes=(), volume=None):
    """A block with round holes through it along z; `holes` are (x, y, radius)."""
    dx, dy = x1 - x0, y1 - y0
    cut = sum(math.pi * r * r for _, _, r in holes)
    low, high = (x0, y0, 0), (x1, y1, z1)
    faces = [plane(0, 2, 0, -1, low, high, dx * dy - cut), plane(1, 2, z1, 1, low, high, dx * dy - cut),
             plane(2, 1, y0, -1, low, high, dx * z1), plane(3, 1, y1, 1, low, high, dx * z1),
             plane(4, 0, x0, -1, low, high, dy * z1), plane(5, 0, x1, 1, low, high, dy * z1)]
    pairs = [(end, side) for end in (0, 1) for side in (2, 3, 4, 5)] + [(2, 4), (2, 5), (3, 4), (3, 5)]
    for number, (x, y, r) in enumerate(holes, start=6):
        faces.append(face(number, 'Cylinder', (x + r, y, z1 / 2), (-1, 0, 0), 2 * math.pi * r * z1,
                          (x - r, y - r, 0), (x + r, y + r, z1), dict(origin=(x, y, 0), axis=(0, 0, 1), radius=r)))
        pairs += [(0, number), (1, number)]
    return body(faces, pairs, (dx * dy - cut) * z1 if volume is None else volume)


def rounded(width=4.0, depth=3.0, radius=1.0, height=1.0, east=None):
    """A block with one corner along z rounded: between the face y = depth and the face x = width."""
    end = (1 - math.pi / 4) * radius * radius
    cap = width * depth - end
    cx, cy = width - radius, depth - radius
    low, high = (0, 0, 0), (width, depth, height)
    slant = math.sqrt(.5)
    faces = [plane(0, 2, 0, -1, low, high, cap), plane(1, 2, height, 1, low, high, cap),
             plane(2, 1, 0, -1, low, high, width * height), plane(3, 0, 0, -1, low, high, depth * height),
             plane(4, 1, depth, 1, low, (cx, depth, height), cx * height),
             face(5, 'Cylinder', (cx + radius * slant, cy + radius * slant, height / 2), (slant, slant, 0),
                  radius * math.pi / 2 * height, (cx, cy, 0), (width, depth, height),
                  dict(origin=(cx, cy, 0), axis=(0, 0, 1), radius=radius)),
             plane(6, 0, width, 1, low, (width, cy, height), cy * height)]
    pairs = [(end_face, side) for end_face in (0, 1) for side in (2, 3, 4, 5, 6)]
    pairs += [(2, 3), (3, 4), (4, 5), (5, 6), (6, 2)]
    return body(faces, pairs, cap * height)


def tilted(degrees):
    """The 4 x 3 x 1 block with its top turned about the edge at x = 0."""
    rise, angle = math.tan(math.radians(degrees)), math.radians(degrees)
    made = block()
    top = made.faces[1]
    normal = (-math.sin(angle), 0, math.cos(angle))
    top.geometry = obj('Plane', origin=pt(0, 0, 1), normal=pt(*normal))
    top.pointOnFace = pt(2, 1.5, 1 + 2 * rise)
    top.centroid = pt(2, 1.5, 1 + 2 * rise)
    top.area = 12 / math.cos(angle)
    top.boundingBox = NS(minPoint=pt(0, 0, 1), maxPoint=pt(4, 3, 1 + 4 * rise))
    top.evaluator = NS(getNormalAtPoint=lambda at: (True, pt(*normal)))
    made.volume = 12 + 24 * rise
    made.boundingBox = NS(minPoint=pt(0, 0, 0), maxPoint=pt(4, 3, 1 + 4 * rise))
    return made


def stepped(step, before, after):
    """The box design with `step` as its third item; the body is `before` it and `after` it."""
    design, _ = box_design([fakes.timeline_object(step, 'Step1')])
    design.timeline._items[1].entity.bodies = [NS(name='Body1')]

    class Component:
        @property
        def bRepBodies(self):
            marker = design.timeline.markerPosition  # the extrude at index 1 makes the body
            found = after if marker > 2 else before
            return [] if marker < 2 else found if isinstance(found, list) else [found]

    design.allComponents = [Component()]
    if step.objectType.endswith('::OffsetFacesFeature'):
        step.parentComponent = design.allComponents[0]
    model = extract_design(fakes.fake_app(), design)
    assert design.timeline.markerPosition == 3
    validate(model)
    return model


def moved(before, after):
    return stepped(obj('Feature'), before, after)['timeline'][2:]


def refusal(before, after):
    rows = [row for row in moved(before, after) if row['kind'] == 'unsupported']
    assert len(rows) == 1
    return rows[0]['reason']


def test_a_pushed_flat_face_is_an_offset():
    rows = moved(block(), block(z1=1.5))
    assert rows == [{'id': 't3', 'name': 'Step1', 'kind': 'offset_faces', 'suppressed': False,
                     'distance_mm': 5.0, 'faces': [[20, 15, 10]]}]


def likely(before, after):
    return face_moves.likely_moves(*(face_moves.shapes_of([one]) for one in (before, after)))


def test_a_hole_that_moves_sideways_under_a_raised_top_is_never_left_out():
    # Both holes go from the x axis to the y axis: volume, area, center, and box don't show whether they did.
    size = dict(x0=-4, x1=4, y0=-3, y1=3)
    rows = likely(block(z1=1, holes=[(-2, 0, .2), (2, 0, .2)], **size), block(z1=1.5, holes=[(0, -2, .2), (0, 2, .2)], **size))
    moves = [row for row, _ in rows if row['kind'] == 'move_face']
    assert len(moves) == 2
    assert all(sorted(map(abs, row['translate'])) == pytest.approx([0, 20, 20]) for row in moves)


def test_a_round_that_goes_along_with_the_side_beside_it_gets_no_step_of_its_own():
    rows = likely(rounded(), rounded(width=4.5, depth=3.25))
    assert sorted(row['distance_mm'] for row, _ in rows) == pytest.approx([2.5, 5])


def test_a_surface_that_no_move_leads_to_is_refused():
    with pytest.raises(Unsupported):
        likely(block(), tilted(5))


@pytest.mark.parametrize('drop', [.4, .02, -.2])
def test_the_likely_move_of_a_chamfered_top_is_made_without_the_chamfer_which_comes_back(drop):
    *gone, (move, _), (chamfer, _) = likely(post(), post(drop=drop))
    # Moved down by more than its height, the cone is cut off with the end of the post.
    assert [(row['kind'], row['heal'], row['faces']) for row, _ in gone] == (
        [] if drop > .03 else [('delete_faces', True, [pytest.approx([1.804, 0, 15.85])])])
    assert (move['kind'], move['faces']) == ('offset_faces', [[0, 0, 16]])
    assert move['distance_mm'] == pytest.approx(-10 * drop)
    # The edge where the wall meets the moved top, not a point on the old chamfer.
    assert chamfer['kind'] == 'chamfer' and chamfer['edges'] == [pytest.approx([1.954, 0, 16 - 10 * drop])]
    assert 'distance2_mm' not in chamfer and chamfer['distance_mm'] == pytest.approx(.3)


def test_the_likely_move_leaves_out_a_face_that_is_gone():
    rows = likely(block(holes=[(1, 1, .5)]), block(z1=1.5))
    assert [(row['distance_mm'], row['faces'], name) for row, name in rows] == [(5, [[20, 15, 10]], 'Body1')]


def test_nothing_that_moved_gives_no_likely_move():
    with pytest.raises(Unsupported, match='no step'):
        likely(block(holes=[(1, 1, .5)]), block())


def test_a_round_beside_a_pushed_face_travels_along():
    rows = moved(rounded(), rounded(depth=3.5))
    assert [(row['kind'], row['distance_mm'], row['faces']) for row in rows] == [
        ('offset_faces', 5.0, [[15, 30, 5]])]


def test_a_hole_that_changes_size_is_an_offset():
    rows = moved(block(holes=[(1, 1, .5)]), block(holes=[(1, 1, .7)]))
    assert [(row['kind'], row['faces']) for row in rows] == [('offset_faces', [[15, 10, 5]])]
    assert rows[0]['distance_mm'] == pytest.approx(-2)


def test_a_hole_moved_sideways_is_a_moved_face():
    rows = moved(block(holes=[(1, 1, .5)]), block(holes=[(1.5, 1, .5)]))
    assert [row['kind'] for row in rows] == ['move_face']
    assert rows[0]['face'] == [15, 10, 5]
    assert rows[0]['translate'] == pytest.approx([5, 0, 0])
    assert 'body' not in rows[0]


def test_holes_moved_alike_are_moved_one_at_a_time():
    rows = moved(block(holes=[(1, 1, .4), (3, 1, .4)]), block(holes=[(1, 1.5, .4), (3, 1.5, .4)]))
    assert [(row['id'], row['name'], row['kind']) for row in rows] == [
        ('t3', 'Step1', 'move_face'), ('t3_2', 'Step1_2', 'move_face')]
    assert [row['translate'] for row in rows] == [pytest.approx([0, 5, 0])] * 2


def test_a_turned_flat_face_states_its_axis_and_angle():
    row, = moved(block(), tilted(5))
    assert (row['kind'], row['face']) == ('move_face', [20, 15, 10])
    assert row['axis'] == pytest.approx([0, -1, 0])
    assert row['origin'] == pytest.approx([0, 15, 10])
    assert row['angle_deg'] == pytest.approx(5)


def test_two_different_moves_at_once_are_refused():
    holed = block(holes=[(1, 1, .5)])
    assert 'its faces moved in different ways' in refusal(holed, block(holes=[(1, 1, .7)], z1=1.5))
    two = block(holes=[(1, 1, .4), (3, 1, .4)])
    assert 'its faces moved in different ways' in refusal(two, block(holes=[(1, 1.5, .4), (3.5, 1, .4)]))


def test_touching_faces_that_move_together_are_refused():
    assert 'moves one face at a time' in refusal(block(), block(x0=.5, x1=4.5, y0=.2, y1=3.2))


@pytest.mark.parametrize('after,reason', [
    (block(z1=1.5, volume=17), 'the volume of Body1 changes by 5000.0000 mm3, and the move gives 6000.0000 mm3'),
    (block(z1=1.5, holes=[(1, 1, .5)]), 'faces appeared or vanished'),
    (block(), 'no face of this part differs after it'),
])
def test_a_move_that_is_not_proven_is_refused(after, reason):
    assert reason in refusal(block(), after)


def test_a_face_away_from_the_move_must_not_change():
    after = block(z1=1.5)
    after.faces[0].area = 11
    assert 'away from the moved faces changed' in refusal(block(), after)


def test_a_box_that_grows_more_than_the_move_is_refused():
    after = block(z1=1.5)
    after.boundingBox.maxPoint.x = 9
    assert 'the box of Body1 changes by more than the move' in refusal(block(), after)


def pressed(before, after, picked=4, distance=.5):
    step = obj('OffsetFacesFeature', distance=fakes.param(distance), inputFaces=[before.faces[picked]])
    for each in before.faces:
        each.body = before
    before.pointContainment = after.pointContainment = lambda at: 0
    return stepped(step, before, after)['timeline'][-1]


def test_tangent_faces_that_points_do_not_prove_are_found_from_the_faces():
    # The picked face, its round, and the side beyond all go out by 5 mm.
    entry = pressed(rounded(), rounded(width=4.5, depth=3.5, radius=1.5))
    slant = math.sqrt(.5) * 10
    assert (entry['kind'], entry['distance_mm']) == ('offset_faces', 5)
    assert entry['faces'] == [[15, 30, 5], pytest.approx([30 + slant, 20 + slant, 5]), [40, 10, 5]]


@pytest.mark.parametrize('after,reason', [
    (rounded(depth=3.5, radius=1.5), 'a face on a Cylinder changed in a way that is neither an offset nor'),
    (rounded(width=4.2, depth=3.2, radius=1.2), "aren't an offset by its distance"),
])
def test_tangent_faces_that_nothing_proves_are_refused_by_name(after, reason):
    entry = pressed(rounded(), after)
    assert entry['kind'] == 'unsupported'
    assert 'which faces tangent to the selected ones it moved: ' in entry['reason']
    assert reason in entry['reason']


def apart(made, one, other):
    """`made` without the edge between two of its faces."""
    for first, second in ((one, other), (other, one)):
        face_ = made.faces[first]
        face_.edges = [edge for edge in face_.edges if made.faces[second] not in edge.faces]
    return made


def test_a_round_that_only_touches_the_plane_of_a_pushed_face_does_not_travel_with_it():
    before, after = apart(rounded(), 4, 5), apart(rounded(depth=3.5), 4, 5)
    entry = pressed(before, after)
    assert entry['kind'] == 'unsupported'
    assert "aren't an offset by its distance" in entry['reason']


def test_a_plain_step_states_a_round_apart_from_the_pushed_face_as_its_own_move():
    rows = moved(apart(rounded(), 4, 5), apart(rounded(depth=3.5), 4, 5))
    assert [row['kind'] for row in rows] == ['offset_faces', 'move_face']


def test_faces_that_cannot_be_read_are_named_in_the_refusal():
    before = rounded()
    before.faces[0].evaluator = NS(getNormalAtPoint=lambda at: (False, None))
    entry = pressed(before, rounded(width=4.5, depth=3.5, radius=1.5))
    assert entry['kind'] == 'unsupported'
    assert entry['reason'].endswith("it moved: the faces just before it can't be read: Fusion does not show which side of a moved face is outside")


@pytest.mark.parametrize('after,seen', [
    (rounded(width=4.2, depth=3.2, radius=1.2), '1 Cylinder offset by 2 mm, 2 Plane offset by 2 mm'),
    (rounded(), 'no face differs'),
    (rounded(depth=3.5), '1 Cylinder moved 5 mm, 1 Plane offset by 5 mm'),
])
def test_a_refused_press_or_pull_says_which_faces_differ(after, seen):
    # The picked face x = width stays where it is in the last two, so the step is not proven.
    entry = pressed(rounded(), after, picked=6)
    assert entry['kind'] == 'unsupported'
    assert seen in entry['reason']


@pytest.mark.parametrize('after,first', [
    (rounded(width=4.2, depth=3.2, radius=1.2), 'a Plane face was offset by 2 mm'),
    (rounded(), 'no face differs'),
])
def test_a_refused_press_or_pull_names_the_first_face_that_does_not_fit(after, first):
    entry = pressed(rounded(), after)
    assert entry['kind'] == 'unsupported'
    assert f'of 5 mm: {first} (in all: ' in entry['reason']


def test_a_round_that_does_not_run_on_from_the_pushed_face_is_named():
    entry = pressed(apart(rounded(), 4, 5), apart(rounded(depth=3.5), 4, 5))
    assert "a Cylinder face moved 5 mm and doesn't run on from a pushed flat face" in entry['reason']


def sunk(drop=0.0, side=None):
    """A 40 x 20 x 5 mm plate with a countersunk hole. `drop` (cm) takes the bottom face and the
    countersink that far down. `side` puts another surface in place of one side face."""
    low, high = (0, 0, -drop), (4, 2, .5)
    wide, slant = .35 + drop, math.sqrt(.5)
    deep = wide - .2
    middle = (wide + .2) / 2
    hole = math.pi * .2 * .2
    tall = .5 + drop
    volume = 8 * tall - hole * (tall - deep) - math.pi * deep / 3 * (wide * wide + wide * .2 + .2 * .2)
    faces = [plane(0, 2, -drop, -1, low, high, 8 - hole), plane(1, 2, .5, 1, low, high, 8 - math.pi * wide * wide),
             plane(2, 1, 0, -1, low, high, 4 * tall), plane(3, 1, 2, 1, low, high, 4 * tall),
             plane(4, 0, 0, -1, low, high, 2 * tall), plane(5, 0, 4, 1, low, high, 2 * tall),
             face(6, 'Cylinder', (1.2, 1, .1), (-1, 0, 0), 2 * math.pi * .2 * (tall - deep),
                  (.8, .8, -drop), (1.2, 1.2, .5 - deep), dict(origin=(1, 1, 0), axis=(0, 0, 1), radius=.2)),
             face(7, 'Cone', (1 + middle, 1, .5 - wide + middle), (-slant, 0, slant),
                  math.pi * (wide + .2) * deep * slant * 2, (1 - wide, 1 - wide, .5 - deep),
                  (1 + wide, 1 + wide, .5), dict(origin=(1, 1, .5 - wide), axis=(0, 0, 1)))]
    if side:
        kind, shape = side
        faces[5] = face(5, kind, (4, 1, .2), (1, 0, 0), 1, (4, 0, 0), (4, 2, .5), shape)
    pairs = [(end, s) for end in (0, 1) for s in (2, 3, 4, 5)] + [(2, 4), (2, 5), (3, 4), (3, 5)]
    pairs += [(0, 6), (6, 7), (7, 1)]
    return body(faces, pairs, volume)


def test_a_countersink_and_a_far_face_moved_alike_take_an_offset_each():
    # SolidCraft builds these two offsets on the countersunk plate to the volume of the moved one.
    rows = moved(sunk(), sunk(drop=.1))
    assert [(row['id'], row['kind'], row['faces']) for row in rows] == [
        ('t3', 'offset_faces', [[20, 10, 0]]), ('t3_2', 'offset_faces', [[pytest.approx(12.75), 10, 4.25]])]
    assert [row['distance_mm'] for row in rows] == [pytest.approx(1), pytest.approx(-math.sqrt(.5))]


def test_different_distances_beside_a_curved_face_are_refused():
    side = 'Sphere', dict(origin=(3, 1, .2), radius=1.0)
    assert 'different distances beside a curved face' in refusal(sunk(side=side), sunk(drop=.1, side=side))


def test_faces_that_touch_take_one_offset_when_other_distances_are_apart():
    # Two sides that meet on one body move out by 5 mm, and a face of another body moves in by 5 mm.
    other = dict(x0=10.0, x1=14.0)
    second = block(**other)
    second.name = 'Body2'
    after = block(x0=10.5, x1=14.0)
    after.name = 'Body2'
    rows = moved([block(), second], [block(x1=4.5, y1=3.5), after])
    assert [(row['kind'], row['distance_mm'], row['faces']) for row in rows] == [
        ('offset_faces', 5.0, [[20, 30, 5], [40, 15, 5]]), ('offset_faces', -5.0, [[100, 15, 5]])]


def post(drop=0.0):
    """A post of radius 1.954 mm with a 0.3 mm chamfer on its top, as measured in Fusion before
    and after the top and the chamfer moved `drop` (cm) down."""
    radius, chamfer, top, slant = .1954, .03, 1.6 - drop, math.sqrt(.5)
    foot, narrow = top - chamfer, radius - chamfer
    low, high = (-radius, -radius, 0), (radius, radius, top)
    volume = math.pi * (radius * radius * foot + chamfer / 3 * (radius * radius + radius * narrow + narrow * narrow))
    faces = [plane(0, 2, 0, -1, low, high, math.pi * radius * radius),
             face(1, 'Cylinder', (radius, 0, foot / 2), (1, 0, 0), 2 * math.pi * radius * foot,
                  low, (radius, radius, foot), dict(origin=(0, 0, 0), axis=(0, 0, 1), radius=radius)),
             face(2, 'Cone', (radius - chamfer / 2, 0, top - chamfer / 2), (slant, 0, slant), .0480898,
                  (-radius, -radius, foot), high, dict(origin=(0, 0, foot), axis=(0, 0, 1))),
             plane(3, 2, top, 1, (-narrow, -narrow, 0), (narrow, narrow, top), .0859451)]
    return body(faces, [(0, 1), (1, 2), (2, 3)], volume)


@pytest.mark.parametrize('drop', [.4, -.2])
def test_a_moved_block_face_gets_its_chamfer_or_round_again(drop):
    from extract.face_moves import _with_blends
    top = 1.0
    wall = plane(0, 0, 4, 1, (4, 0, 0), (4, 3, top - .1), 2.7)
    flat = lambda z: plane(1, 2, z, 1, (0, 0, z), (3.8, 3, z), 11.4)
    lean = 1 / math.sqrt(5)  # 1 mm down the wall and 2 mm along the top
    slope = lambda z: face(2, 'Plane', (3.9, 1.5, z - .05), (lean, 0, 2 * lean), .6, (3.8, 0, z - .1), (4, 3, z),
                           dict(origin=(3.9, 1.5, z - .05), normal=(lean, 0, 2 * lean)))
    round_ = lambda z: face(2, 'Cylinder', (4 - .2 + .2 * math.sqrt(.5), 1.5, z - .2 + .2 * math.sqrt(.5)),
                            (math.sqrt(.5), 0, math.sqrt(.5)), .6, (3.8, 0, z - .2), (4, 3, z),
                            dict(origin=(3.8, 0, z - .2), axis=(0, 1, 0), radius=.2))
    for blend in (slope, round_):
        shapes = [face_moves.body_shape(body([wall, flat(z), blend(z)], [(1, 2), (0, 2)], 12))
                  for z in (top, top - drop)]
        changed, gone = face_moves._loose_pairs(*shapes)
        assert not gone and len(changed) == 2
        (deleted, move, again), covered = _with_blends([c for c in changed if c.index == 1], changed, shapes[0])
        assert len(covered) == 2 and deleted['kind'] == 'delete_faces' and move['distance_mm'] == pytest.approx(-10 * drop)
        edge = pytest.approx([40, 15, 10 * (top - drop)])
        if blend is slope:
            assert again['edges'] == [edge] and again['reference_flip'] is False
            assert (again['distance_mm'], again['distance2_mm']) == (pytest.approx(2), pytest.approx(1))
        else:
            assert again['edge_sets'] == [{'radius_mm': pytest.approx(2), 'edges': [{'point': edge}]}]


def test_a_lowered_post_top_and_chamfer_are_refused_because_neither_offset_can_go_first():
    assert 'different distances and meet or pass each other' in refusal(post(), post(drop=.4))


@pytest.fixture
def fusion(monkeypatch):
    """Fusion's own modules, as far as a point is looked up on a body."""
    core = NS(Point3D=NS(create=pt), Point2D=NS(create=lambda x, y: NS(x=x, y=y)))
    api = NS(PointContainment=NS(PointOnPointContainment=1))
    monkeypatch.setitem(sys.modules, 'adsk', NS(core=core, fusion=api))
    monkeypatch.setitem(sys.modules, 'adsk.core', core)
    monkeypatch.setitem(sys.modules, 'adsk.fusion', api)


def named(name, *size, **options):
    """A block whose faces know their body, and which knows whether a point is on it."""
    made = block(*size, **options)
    made.name = name
    low, high = made.boundingBox.minPoint, made.boundingBox.maxPoint

    def place(p):
        gaps = [v for k in 'xyz' for v in (getattr(p, k) - getattr(low, k), getattr(high, k) - getattr(p, k))]
        return 2 if min(gaps) < -1e-9 else 1 if min(gaps) < 1e-9 else 0
    made.pointContainment = place
    for each in made.faces:
        each.body = made
    return made


def pushed(before, after, *picks):
    """An offset by 5 mm of the faces (body, number) in `picks`; the extrude named only Body1."""
    return stepped(obj('OffsetFacesFeature', distance=fakes.param(.5),
                       inputFaces=[before[i].faces[n] for i, n in picks]), before, after)['timeline'][2:]


def touching():
    return [named('Body1', 0, 4), named('Other', 4, 6)]  # both have a face at x = 4 cm


def test_an_offset_names_its_body_where_another_body_touches_the_face(fusion):
    row, = pushed(touching(), [named('Body1', 0, 4.5), named('Other', 4, 6)], (0, 5))
    assert (row['kind'], row['faces'], row['body']) == ('offset_faces', [[40, 15, 5]], 'Body1')


def test_an_offset_on_a_body_without_a_name_is_refused_only_where_another_one_touches_the_face(fusion):
    row, = pushed(touching(), [named('Body1', 0, 4), named('Other', 3.5, 6)], (1, 4))
    assert row['kind'] == 'unsupported' and 'the face it picks on Other also touches Body1' in row['reason']
    row, = pushed(touching(), [named('Body1', 0, 4), named('Other', 4, 6.5)], (1, 5))
    assert (row['kind'], row['faces'], 'body' in row) == ('offset_faces', [[60, 15, 5]], False)


def test_an_offset_of_faces_on_two_bodies_is_one_step_for_each(fusion):
    rows = pushed(touching(), [named('Body1', -.5, 4), named('Other', 4, 6.5)], (0, 4), (1, 5))
    assert [(row['id'], row['name'], row['faces'], row.get('body')) for row in rows] == [
        ('t3', 'Step1_b1', [[0, 15, 5]], 'Body1'), ('t3_b2', 'Step1_b2', [[60, 15, 5]], None)]
    assert not any(key.startswith('_') for row in rows for key in row)


def picking(kind, before, after, *picks):
    """A deletion or a shell that takes the faces (body, number) in `picks`; the extrude named only Body1."""
    faces = [before[i].faces[n] for i, n in picks]
    if kind == 'shell':
        for face in faces:
            face.edges = []  # none of them runs smoothly into another face
    feature = (obj('DeleteFaceFeature', deletedFaces=faces) if kind == 'delete_faces' else
               obj('ShellFeature', inputEntities=faces, insideThickness=fakes.param(.1),
                   outsideThickness=fakes.param(0), shellType=0, isTangentChain=False))
    return stepped(feature, before, after)['timeline'][2:]


@pytest.mark.parametrize('kind', ['delete_faces', 'shell'])
def test_a_step_that_picks_a_face_of_two_touching_bodies_names_its_body(fusion, kind):
    row, = picking(kind, touching(), [named('Body1', 0, 4.5), named('Other', 4, 6)], (0, 5))
    assert (row['kind'], row.get('body')) == (kind, 'Body1')
    # No exported step names the other one, so SolidCraft couldn't tell which body is meant.
    row, = picking(kind, touching(), [named('Body1', 0, 4), named('Other', 3.5, 6)], (1, 4))
    assert row['kind'] == 'unsupported' and 'the face it picks on Other also touches Body1' in row['reason']
    row, = picking(kind, touching(), [named('Body1', 0, 4), named('Other', 4, 6.5)], (1, 5))
    assert (row['kind'], 'body' in row) == (kind, False)


def test_a_deletion_of_faces_on_two_bodies_is_one_step_for_each(fusion):
    rows = picking('delete_faces', touching(), [named('Body1', -.5, 4), named('Other', 4, 6.5)], (0, 4), (1, 5))
    assert [(row['name'], len(row['faces']), row.get('body')) for row in rows] == [
        ('Step1_b1', 1, 'Body1'), ('Step1_b2', 1, None)]


def test_an_offset_whose_picked_face_is_not_there_before_it_is_refused(fusion):
    # Fusion gave a face as it is after the step.
    before, after = [named('Body1', 0, 4)], [named('Body1', 0, 4.5)]
    after[0].faces[5].body = before[0]
    row, = stepped(obj('OffsetFacesFeature', distance=fakes.param(.5), inputFaces=[after[0].faces[5]]),
                   before, after)['timeline'][2:]
    assert row['kind'] == 'unsupported' and "isn't on its body just before it" in row['reason']


def test_a_moved_face_of_a_body_without_a_name_is_refused_where_another_body_touches_it(fusion):
    row, = moved(touching(), [named('Body1', 0, 4), named('Other', 3.5, 6)])
    assert row['kind'] == 'unsupported' and 'the face it picks on Other also touches Body1' in row['reason']
    row, = moved(touching(), [named('Body1', 0, 4.5), named('Other', 4, 6)])
    assert (row['kind'], row['body']) == ('offset_faces', 'Body1')


def square(given, hole=None, side=4.0):
    """A flat face from (0, 0) to (4, `side`) with an optional square hole (x0, y0, x1, y1)."""
    def chain(x0, y0, x1, y1):
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        return [NS(evaluator=NS(getParameterExtents=lambda: (True, 0, 1),
                                getStrokes=lambda low, high, tolerance, a=a, b=b: (True, [pt(*a), pt(*b)])))
                for a, b in zip(corners, corners[1:] + corners[:1])]

    def on(p):
        return (0 <= p.x <= 4 and 0 <= p.y <= side
                and not (hole and hole[0] < p.x < hole[2] and hole[1] < p.y < hole[3]))
    return NS(pointOnFace=pt(*given), edges=chain(0, 0, 4, side) + (chain(*hole) if hole else []),
              evaluator=NS(getParameterAtPoint=lambda p: (True, p), isParameterOnFace=on,
                           getPointAtParameter=lambda p: (True, pt(p.x, p.y)),
                           parametricRange=lambda: NS(minPoint=NS(x=0, y=0), maxPoint=NS(x=4, y=side))))


@pytest.mark.parametrize('given, hole, kept', [
    ((1, 1), None, True), ((4, 2), None, False), ((2, 2), (1, 1, 3, 3), False), ((1, 2), (1, 1, 3, 3), False)],
    ids=['inside', 'on an edge', 'in a hole', 'on the edge of a hole'])
def test_a_picked_point_is_inside_its_face(fusion, given, hole, kept):
    found = inner_point(square(given, hole))
    assert ((found.x, found.y) == given) == kept
    assert .1 < found.x < 3.9 and .1 < found.y < 3.9
    assert not hole or not (.9 < found.x < 3.1 and .9 < found.y < 3.1)


def test_a_face_without_room_for_a_point_is_refused(fusion):
    with pytest.raises(Unsupported, match='so narrow'):
        inner_point(square((1, 0), side=1e-3))


def linked(shape, distance, picked=5, later=()):
    """An offset by `distance` cm in a linked design, whose body `shape` is as the last step left it."""
    from extract.features import extract_offset_faces
    for each in shape.faces:
        each.body = shape
        for edge in each.edges:
            edge.pointOnEdge = pt(0, 0, 0)  # every normal here is the same all over its face
    shape.pointContainment = lambda at: 1
    pick = NS(read_only=True, later_steps=lambda: [
        obj('OffsetFacesFeature', distance=fakes.param(d), inputFaces=[shape.faces[n]]) for d, n in later],
        body_copies=None)
    feature = obj('OffsetFacesFeature', distance=fakes.param(distance), inputFaces=[shape.faces[picked]],
                  parentComponent=NS(bRepBodies=[shape]))
    return extract_offset_faces(feature, 't3', 'Step1', False, pick)


@pytest.mark.parametrize('distance, x', [(.5, 35), (-.5, 45)])
def test_a_flat_face_of_a_linked_design_is_picked_where_it_was_before_its_offset(distance, x):
    entry = linked(block(), distance)
    assert (entry['distance_mm'], entry['faces']) == (distance * 10, [pytest.approx([x, 15, 5])])


def test_a_face_of_a_linked_design_goes_back_over_the_later_offsets_of_it_too():
    # The last of the three is on another face.
    entry = linked(block(), .5, later=[(.25, 5), (.1, 5), (2, 4)])
    assert (entry['distance_mm'], entry['faces']) == (5, [pytest.approx([31.5, 15, 5])])


def test_the_wall_of_a_hole_in_a_linked_design_goes_back_to_its_old_radius():
    # An offset by 2 mm takes 2 mm off the radius of a hole: 7 mm before, 5 mm now.
    entry = linked(block(holes=[(1, 1, .5)]), .2, picked=6)
    assert entry['faces'] == [pytest.approx([17, 10, 5])]


def alone(kind, point, normal, **shape):
    """A round face without sides, on a body of its own."""
    return NS(name='Body1', faces=[face(0, kind, point, normal, 1, (0, 0, 0), (1, 1, 1), shape)])


@pytest.mark.parametrize('made, before', [
    (lambda: alone('Cylinder', (.7, 0, .5), (1, 0, 0), origin=(0, 0, 0), axis=(0, 0, 1), radius=.7), [5, 0, 5]),
    (lambda: alone('Cone', (1, 0, 1), (math.sqrt(.5), 0, -math.sqrt(.5)), origin=(0, 0, 0), axis=(0, 0, 1)),
     [10 - math.sqrt(2), 0, 10 + math.sqrt(2)]),
    (lambda: alone('Sphere', (0, 0, .7), (0, 0, 1), origin=(0, 0, 0), radius=.7), [0, 0, 5]),
    (lambda: alone('Torus', (2, 0, .5), (0, 0, 1), origin=(0, 0, 0), axis=(0, 0, 1), majorRadius=2,
                   minorRadius=.5), [20, 0, 3]),
], ids=['cylinder', 'cone', 'sphere', 'torus'])
def test_a_round_face_of_a_linked_design_goes_back_along_its_normal(made, before):
    assert linked(made(), .2, picked=0)['faces'] == [pytest.approx(before)]


@pytest.mark.parametrize('made, distance, reason', [
    (lambda: alone('NurbsSurface', (0, 0, 0), (0, 0, 1)), .2, 'freeform face'),
    (lambda: alone('Cylinder', (.5, 0, 0), (1, 0, 0), origin=(0, 0, 0), axis=(0, 0, 1), radius=.5), .5, 'no size'),
    (lambda: alone('Torus', (2, 0, .5), (0, 0, 1), origin=(0, 0, 0), axis=(0, 0, 1), majorRadius=2,
                   minorRadius=.5), .6, 'no size'),
], ids=['freeform', 'cylinder that began at its axis', 'torus that began at its middle'])
def test_a_face_of_a_linked_design_that_cannot_be_traced_back_is_refused(made, distance, reason):
    with pytest.raises(Unsupported, match=reason):
        linked(made(), distance, picked=0)


def test_an_offset_with_tangent_faces_in_a_linked_design_is_still_refused():
    made = rounded()
    made.faces[5].evaluator = made.faces[4].evaluator
    with pytest.raises(Unsupported, match='runs smoothly into another one'):
        linked(made, .5, picked=4)


def test_a_later_offset_that_cannot_be_read_stops_an_earlier_one_in_a_linked_design():
    from extract.features import _moved_since
    with pytest.raises(Unsupported, match='which faces a later offset moved'):
        _moved_since(block().faces[5], [obj('OffsetFacesFeature', distance=fakes.param(1), inputFaces=[])])


def leaning(lean, side=4.0):
    """A flat face with a hole-free square outline, beside sides that lean by `lean` (the sine)."""
    top = square((.05, side / 2), side=side)
    top.objectType, top.geometry = 'adsk::fusion::BRepFace', obj('Plane')
    top.entityToken = 'top'
    top.evaluator.getNormalAtPoint = lambda at: (True, pt(0, 0, 1))
    beside = obj('BRepFace', evaluator=NS(getNormalAtPoint=lambda at: (True, pt(math.sqrt(1 - lean * lean), 0, lean))))
    for edge in top.edges:
        edge.faces = [top, beside]
    return NS(name='Body1', faces=[top])


def test_a_flat_face_between_leaning_sides_gets_a_point_that_was_inside_it_too(fusion):
    # Moved up 5 mm between sides at 45 degrees, its outline shifted by 5 mm: 0.5 mm from an edge
    # is inside the face now, and wasn't before.
    x, y, z = linked(leaning(math.sqrt(.5)), .5, picked=0)['faces'][0]
    assert 5 < x < 35 and 5 < y < 35 and z == pytest.approx(-5)
    x, y, z = linked(leaning(0), .5, picked=0)['faces'][0]
    assert (x, y, z) == pytest.approx((.5, 20, -5))
    with pytest.raises(Unsupported, match='too small to tell'):
        linked(leaning(math.sqrt(.5), side=.9), .5, picked=0)


def slanted(depth=3.0, degrees=60, radius=1.0, east=0.0, slip=0.0):
    """A 1 cm high block whose side from (4, 0) leans at `degrees` to its face y = depth, with the
    corner between the two rounded. `east` pushes the leaning side out, and `slip` puts the
    round's axis that far along x from where it belongs."""
    angle = math.radians(degrees)
    sine, cosine = math.sin(angle), math.cos(angle)
    level = 4 * sine + east
    foot = level / sine
    cy = depth - radius
    cx = (level - radius + cosine * cy) / sine
    ex, ey = cx + radius * sine, cy - radius * cosine  # where the round meets the leaning side
    corner = foot + depth / math.tan(angle)
    cap = (foot + corner) / 2 * depth - radius * radius * (1 / math.tan(angle / 2) - (math.pi - angle) / 2)
    turn = (math.pi - angle) / 2
    nx, ny = math.sin(turn), math.cos(turn)
    low, high = (0, 0, 0), (max(foot, cx + radius), depth, 1)
    side = math.hypot(ex - foot, ey)
    faces = [plane(0, 2, 0, -1, low, high, cap), plane(1, 2, 1, 1, low, high, cap),
             plane(2, 1, 0, -1, low, (foot, depth, 1), foot), plane(3, 0, 0, -1, low, high, depth),
             plane(4, 1, depth, 1, low, (cx, depth, 1), cx),
             face(5, 'Cylinder', (cx + radius * nx, cy + radius * ny, .5), (nx, ny, 0), radius * 2 * turn,
                  (cx, min(cy, ey), 0), (cx + radius, depth, 1),
                  dict(origin=(cx + slip, cy, 0), axis=(0, 0, 1), radius=radius)),
             face(6, 'Plane', ((foot + ex) / 2, ey / 2, .5), (sine, -cosine, 0), side,
                  (min(foot, ex), 0, 0), (max(foot, ex), ey, 1), dict(origin=(foot, 0, 0), normal=(sine, -cosine, 0)))]
    pairs = [(end, one) for end in (0, 1) for one in (2, 3, 4, 5, 6)]
    return body(faces, pairs + [(2, 3), (3, 4), (4, 5), (5, 6), (6, 2)], cap)


@pytest.mark.parametrize('degrees', [30, 60, 120])
def test_a_round_that_slides_along_a_slanted_neighbor_travels_with_the_pushed_face(degrees):
    before, after = slanted(degrees=degrees), slanted(depth=3.5, degrees=degrees)
    way = [getattr(after.faces[5].geometry.origin, k) - getattr(before.faces[5].geometry.origin, k) for k in 'xy']
    assert math.hypot(*way) == pytest.approx(.5 / math.sin(math.radians(degrees)))
    middle = [pytest.approx(before.faces[4].pointOnFace.x * 10), 30, 5]
    entry = pressed(before, after)
    assert (entry['kind'], entry['distance_mm'], entry['faces']) == ('offset_faces', 5, [middle])
    row, = moved(before, after)
    assert (row['kind'], row['distance_mm'], row['faces']) == ('offset_faces', pytest.approx(5), [middle])


@pytest.mark.parametrize('after,reason', [
    # 0.001 mm away from where the two planes put the round.
    (slanted(depth=3.5, slip=1e-4), 'moved another way than the pushed flat face beside it'),
    # The leaning side was pushed as well, by the same distance and by another one.
    (slanted(depth=3.5, east=.5), 'moved another way than the pushed flat face beside it'),
    (slanted(depth=3.5, east=.2), 'a Plane face was offset by 2 mm'),
    (slanted(depth=3.5, radius=1.2), 'neither an offset nor a straight move'),
])
def test_a_round_beside_a_slanted_neighbor_that_is_not_where_it_belongs_is_refused(after, reason):
    entry = pressed(slanted(), after)


def chamfered(chamfer=.2, top=1.0):
    """The 4 x 3 x 1 block with the edge between its top and the face x = 4 chamfered."""
    made = block(z1=top)
    slant = math.sqrt(.5)
    made.faces[1] = plane(1, 2, top, 1, (0, 0, 0), (4 - chamfer, 3, 0), (4 - chamfer) * 3)
    made.faces[5] = plane(5, 0, 4, 1, (0, 0, 0), (4, 3, top - chamfer), 3 * (top - chamfer))
    middle = (4 - chamfer / 2, 1.5, top - chamfer / 2)
    made.faces.append(face(6, 'Plane', middle, (slant, 0, slant), 3 * chamfer / slant,
                           (4 - chamfer, 0, top - chamfer), (4, 3, top), dict(origin=middle, normal=(slant, 0, slant))))
    for each in made.faces:
        each.edges = []
    pairs = [(0, 2), (0, 3), (0, 4), (0, 5), (1, 2), (1, 3), (1, 4), (1, 6), (6, 5), (6, 2), (6, 3),
             (2, 4), (2, 5), (3, 4), (3, 5)]
    return body(made.faces, pairs, 12 * top - 1.5 * chamfer * chamfer)


def with_edges(made):
    """Each edge gets a point, and the body knows the points that its faces give."""
    for each in made.faces:
        each.body = made
        for edge in each.edges:
            edge.pointOnEdge = pt(0, 0, 0)  # the faces here are flat, so any point does
    made.pointContainment = lambda at: int(any(
        math.dist([getattr(at, k) for k in 'xyz'], [getattr(each.pointOnFace, k) for k in 'xyz']) < 1e-6
        for each in made.faces))
    return made


def taken_along(before, after, distance, picked=1):
    step = obj('OffsetFacesFeature', distance=fakes.param(distance), inputFaces=[with_edges(before).faces[picked]])
    return stepped(step, before, with_edges(after))['timeline'][2:]


def test_a_chamfer_that_fusion_moves_with_a_lowered_face_goes_first(fusion):
    # Measured in Fusion: 7 faces before and after, and the volume goes from 11940 to 5940 mm3.
    before, after = chamfered(), chamfered(top=.5)
    assert (before.volume, after.volume) == (pytest.approx(11.94), pytest.approx(5.94))
    rows = taken_along(before, after, -.5)
    assert [(row['kind'], row['distance_mm'], row['faces']) for row in rows] == [
        ('offset_faces', pytest.approx(-5 * math.sqrt(.5)), [[39, 15, 9]]), ('offset_faces', -5, [[19, 15, 10]])]
    assert [(row['id'], row['name']) for row in rows] == [('t3', 'Step1'), ('t3_2', 'Step1_2')]


def test_a_chamfer_that_fusion_moves_with_a_raised_face_goes_last(fusion):
    rows = taken_along(chamfered(), chamfered(top=1.5), .5)
    assert [(row['distance_mm'], row['faces']) for row in rows] == [
        (5, [[19, 15, 10]]), (pytest.approx(5 * math.sqrt(.5)), [[39, 15, 9]])]


def test_a_chamfer_that_stays_is_no_step_of_its_own(fusion):
    # As when only the far end of the block is pushed.
    before, after = chamfered(), chamfered()
    after.faces[4] = plane(4, 0, -.5, -1, (0, 0, 0), (4, 3, 1), 3)
    row, = taken_along(before, after, .5, picked=4)
    assert (row['distance_mm'], row['faces']) == (5, [[0, 15, 5]])


@pytest.mark.parametrize('before,after,distance,reason', [
    # The chamfer became wider, or went along by another distance.
    (chamfered(), chamfered(.3, top=.5), -.5, "isn't a chamfer that moved with the face beside it"),
    # Before the top is lowered, the chamfer would cut past the middle of it.
    (chamfered(top=4), chamfered(top=1), -3, 'would use up the face'),
    # The chamfer is gone, and the top isn't where the step puts it.
    (chamfered(), block(z1=.6), -.5, 'faces appeared or vanished'),
    # The chamfer is gone, although the lowered top doesn't reach its lower edge.
    (chamfered(), block(z1=.9), -.1, 'faces appeared or vanished'),
])
def test_a_chamfer_beside_a_pushed_face_that_is_not_explained_is_refused(fusion, before, after, distance, reason):
    row, = taken_along(before, after, distance)
    assert row['kind'] == 'unsupported'
    assert 'whether it moved the chamfers' in row['reason'] and reason in row['reason']


def test_a_lowered_top_can_use_up_the_whole_chamfer_beside_it(fusion):
    row, = taken_along(chamfered(), block(z1=.5), -.5)
    assert (row['kind'], row['distance_mm'], len(row['faces'])) == ('offset_faces', -5, 1)


def test_the_chamfer_around_a_wide_post_goes_with_its_lowered_top(fusion):
    def wide(top):
        big, narrow, foot, slant = 1.0, .97, top - .03, math.sqrt(.5)
        low, high = (-big, -big, 0), (big, big, top)
        faces = [plane(0, 2, 0, -1, low, high, math.pi),
                 face(1, 'Cylinder', (big, 0, foot / 2), (1, 0, 0), 2 * math.pi * foot, low, (big, big, foot),
                      dict(origin=(0, 0, 0), axis=(0, 0, 1), radius=big)),
                 face(2, 'Cone', (big - .015, 0, top - .015), (slant, 0, slant), math.pi * 1.97 * .03 / slant,
                      (-big, -big, foot), high, dict(origin=(0, 0, foot), axis=(0, 0, 1))),
                 plane(3, 2, top, 1, (-narrow, -narrow, 0), (narrow, narrow, top), math.pi * narrow * narrow)]
        made = body(faces, [(0, 1), (1, 2), (2, 3)],
                    math.pi * (foot + .01 * (1 + narrow + narrow * narrow)))
        return made
    shapes = [face_moves.shapes_of([wide(top)]) for top in (1.6, 1.2)]
    rows = face_moves.with_chamfers(*shapes, -.4, ('Body1', 3), [0, 0, 1.6])
    assert [row['distance_mm'] for row, _ in rows] == [pytest.approx(-4 * math.sqrt(.5)), -4]


def compared(before, after, picked, distance):
    """What the faces before and after an offset show, or why they show nothing."""
    try:
        return face_moves.offset_faces(*(face_moves.shapes_of([shape]) for shape in (before, after)), distance,
                                       [('Body1', picked)])
    except Unsupported as why:
        return str(why)


def steps(pushed=False):
    """A block with a high half (x < 2, 20 mm) and two lower quarters, 10 and 5 mm high. `pushed`
    has the 10 mm one raised level with the high half, so that both tops are one face."""
    low, high = (0, 0, 0), (4, 3, 2)
    faces = [plane(0, 2, 0, -1, low, high, 12),
             plane(1, 2, 2, 1, low, high if pushed else (2, 3, 2), 9 if pushed else 6),
             plane(2, 2, 1, 1, (2, 0, 0), (4, 1.5, 0), 3),
             plane(3, 2, .5, 1, (2, 1.5, 0), high, 3),
             plane(4, 1, 0, -1, low, high, 8 if pushed else 6), plane(5, 1, 3, 1, low, high, 5),
             plane(6, 0, 0, -1, low, high, 6),
             plane(7, 0, 4, 1, low, high if pushed else (4, 3, 1), 3.75 if pushed else 2.25),
             plane(8, 0, 2, 1, (2, 1.5, .5) if pushed else (2, 0, .5), high, 2.25 if pushed else 3.75),
             plane(9, 1, 1.5, 1, (2, 0, .5), (4, 3, 2 if pushed else 1), 3 if pushed else 1)]
    pairs = [(0, 4), (0, 5), (0, 6), (0, 7), (1, 4), (1, 5), (1, 6), (1, 8), (3, 5), (3, 7), (3, 8), (3, 9),
             (4, 6), (5, 6), (4, 7), (5, 7), (5, 8), (7, 9), (8, 9)]
    pairs += [(1, 7), (1, 9)] if pushed else [(2, 4), (2, 7), (2, 8), (2, 9), (4, 8)]
    made = body(faces, pairs, 19.5 if pushed else 16.5)
    if pushed:
        del made.faces[2]
    return made


def test_a_selected_face_that_merges_with_a_coplanar_neighbor_keeps_its_offset():
    # Measured in Fusion: 10 faces become 9, and the volume goes from 16500 to 19500 mm3.
    assert compared(steps(), steps(pushed=True), 2, 1) == [('Body1', [30, 7.5, 10])]


def merging(before, after, distance=1):
    """(the state before the step, its picked shelf, face_moves.merged_straight's answer)"""
    face = next(f for f in before.faces if f.tempId == 2)
    was, now = face_moves.shapes_of([before]), face_moves.shapes_of([after])
    picked = [('Body1', face_moves.face_key(face))]
    assert face_moves.lands_on(was['Body1'].faces, was['Body1'].faces[was['Body1'].keys[picked[0][1]]], distance)
    return was, picked, face_moves.merged_straight(was, now, distance, picked)


def test_a_merging_face_between_square_walls_is_written_as_an_extrude():
    was, picked, straight = merging(steps(), steps(pushed=True))
    assert straight
    sketch, regions = {"id": "t3_profile"}, [{"loops": []}]
    entry = {"id": "t3", "name": "Offset1", "kind": "offset_faces", "distance_mm": 10, "faces": [[30, 7.5, 10]],
             "_tangent": {}}
    state = dict(before=was, picked=picked, distance=1, way=-1, outline=(sketch, regions), component=None)
    feature = NS(parentComponent=NS(bRepBodies=[steps(pushed=True)]))
    assert features.settle_merge(feature, entry, state) is sketch
    assert entry == {"id": "t3", "name": "Offset1", "kind": "extrude", "sketch": "t3_profile", "profiles": regions,
                     "operation": "join", "extent": {"type": "distance", "distance_mm": 10, "direction": "negative"},
                     "taper_deg": 0.0, "start_offset_mm": 0.0, "body_name": None, "targets": ["Body1"]}


def test_a_merging_face_beside_a_leaning_wall_stays_an_offset():
    before = steps()
    wall = next(f for f in before.faces if f.tempId == 7)
    normal = [math.cos(.1), 0, math.sin(.1)]
    wall.evaluator = NS(getNormalAtPoint=lambda point: (True, pt(*normal)))
    wall.geometry.normal = pt(*normal)
    face = next(f for f in before.faces if f.tempId == 2)
    was, now = face_moves.shapes_of([before]), face_moves.shapes_of([steps(pushed=True)])
    assert not face_moves.merged_straight(was, now, 1, [('Body1', face_moves.face_key(face))])


def with_faces(made, **changes):
    """`made` with values set on its faces, given as f<number>={name: value}."""
    for each in made.faces:
        for key, value in changes.get(f'f{each.tempId}', {}).items():
            setattr(each, key, value)
    return made


def shelf():
    """A block with a high half and a low half, 10 mm lower."""
    faces = [plane(0, 2, 0, -1, (0, 0, 0), (4, 3, 0), 12), plane(1, 2, 2, 1, (0, 0, 0), (2, 3, 0), 6),
             plane(2, 1, 0, -1, (0, 0, 0), (4, 0, 2), 6), plane(3, 1, 3, 1, (0, 0, 0), (4, 0, 2), 6),
             plane(4, 0, 0, -1, (0, 0, 0), (0, 3, 2), 6), plane(5, 0, 4, 1, (0, 0, 0), (0, 3, 1), 3),
             plane(6, 2, 1, 1, (2, 0, 0), (4, 3, 0), 6), plane(7, 0, 2, 1, (0, 0, 1), (0, 3, 2), 3)]
    pairs = [(0, 2), (0, 3), (0, 4), (0, 5), (1, 2), (1, 3), (1, 4), (1, 7), (6, 7), (6, 2), (6, 3), (6, 5),
             (7, 2), (7, 3), (2, 4), (2, 5), (3, 4), (3, 5)]
    return body(faces, pairs, 18)


def test_two_gone_faces_are_refused_and_named_by_kind():
    # Raised level with the high half, the shelf merges with it and the wall between them is gone too.
    assert compared(shelf(), block(z1=2), 6, 1).endswith(
        'Body1 has 8 faces before it and 6 after it, so faces appeared or vanished, and only one gone face can be '
        'explained; without a match: 2 Plane')


@pytest.mark.parametrize('before,after,picked,distance,reason', [
    # The top went down by another distance than the step states.
    (chamfered(), block(z1=.6), 1, -.5, 'without a match: 2 Plane'),
    # Fusion moves a chamfer along, so one that is gone is nothing we have seen a push do.
    (chamfered(), block(z1=.5), 1, -.5, "a Plane face that it doesn't select is gone"),
    # The volume, or a face away from the push, disagrees.
    (steps(), steps(pushed=True), 2, 1, None),
    (steps(), with_faces(steps(pushed=True), f6=dict(area=11)), 2, 1, 'away from the moved faces changed'),
    (steps(), with_faces(steps(pushed=True), f1=dict(area=6)), 2, 1, "a selected Plane face is gone, and it didn't merge"),
    (steps(), apart(steps(pushed=True), 0, 5), 2, 1, "a selected Plane face is gone, and it didn't merge"),
])
def test_a_gone_face_beside_anything_unexplained_is_refused(before, after, picked, distance, reason):
    if reason is None:
        after.volume += .1  # 3 % more than the face and its way make
        reason = 'the volume of Body1 changes'
    assert reason in compared(before, after, picked, distance)


def test_a_hole_that_reaches_its_counterbore_merges_with_the_cylinder_on_the_same_axis():
    def stub(kind, area, beside, **shape):
        return NS(kind=kind, area=area, beside=set(beside), centroid=[0, 0, 0], point=[0, 0, 0],
                  box=[[-1, -1, 0], [1, 1, 1]], normal=[1, 0, 0], **shape)

    def bore(radius, area, beside):
        return stub('Cylinder', area, beside, origin=[0, 0, 0], axis=[0, 0, 1], radius=radius, sense=-1.0)
    end = dict(level=0)
    was = NS(faces=[bore(.4, 1, [1]), bore(.5, 2, [0, 2]), stub('Plane', 5, [1], **end)])
    now = NS(faces=[bore(.5, 3.25, [1]), stub('Plane', 5, [0], **end)])
    found, gone, merged = face_moves._match_one_gone(was, now, 'Body1', -.1, {0})
    assert (found, gone) == ({1: 0, 2: 1}, 0)
    assert merged.motion == ('offset', pytest.approx(-.1)) and merged.b.area == 1.25


# How one surface became another, for each kind of surface.

def seen(kind, at, normal, area=1.0, low=(0, 0, 0), high=(1, 1, 1), **shape):
    return face_moves._face(face(0, kind, at, normal, area, low, high, shape))


def ball(radius=1.0, x=0.0, out=1):
    return seen('Sphere', (x, 0, radius), (0, 0, out), origin=(x, 0, 0), radius=radius)


def ring(major=2.0, minor=.5, x=0.0):
    return seen('Torus', (major + x, 0, minor), (0, 0, 1), origin=(x, 0, 0), axis=(0, 0, 1), majorRadius=major,
                minorRadius=minor)


def tip(x=0.0, z=0.0, hollow=False):
    """A cone that opens upward from its apex at (x, 0, z)."""
    way = math.sqrt(.5) * (-1 if hollow else 1)
    return seen('Cone', (1 + x, 0, 1 + z), (way, 0, -way), origin=(x, 0, z), axis=(0, 0, 1))


@pytest.mark.parametrize('before,after,distance', [
    (ball(), ball(1.2), .2),
    (ball(out=-1), ball(1.2, out=-1), -.2),  # a hollow that grows takes material away
    (ring(), ring(minor=.6), .1),
    (tip(), tip(z=1), -math.sqrt(.5)),
    (tip(hollow=True), tip(z=1, hollow=True), math.sqrt(.5)),
])
def test_a_round_surface_that_grew_or_slid_is_offset(before, after, distance):
    kind, found = face_moves._motion(before, after)
    assert kind == 'offset' and found == pytest.approx(distance)
    assert not face_moves._same_surface(before, after) and face_moves._same_surface(before, before)


@pytest.mark.parametrize('before,after', [(ball(), ball(x=.3)), (ring(), ring(x=.3)), (tip(), tip(x=.3))])
def test_a_round_surface_of_the_same_size_elsewhere_moved_straight(before, after):
    kind, rows = face_moves._motion(before, after)
    assert kind == 'shift' and [way for _, way in rows] == pytest.approx([.3, 0, 0])
    assert not face_moves._same_surface(before, after)


def cloth(area=1.0, kind='NurbsSurface', high=(1, 1, 1)):
    return seen(kind, (0, 0, 0), (0, 0, 1), area, high=high)


@pytest.mark.parametrize('before,after,name', [
    (ball(), ball(1.2, x=.3), 'Sphere'), (ring(), ring(major=2.5), 'Torus'),
    (cloth(), cloth(2.0), 'NurbsSurface'), (cloth(kind=''), cloth(2.0, ''), 'unknown surface'),
])
def test_a_surface_that_changed_in_another_way_is_refused_by_its_kind(before, after, name):
    with pytest.raises(Unsupported, match=f'a face on a {name} changed in a way that is neither'):
        face_moves._motion(before, after)


@pytest.mark.parametrize('after,same', [(cloth(), True), (cloth(1.1), False), (cloth(high=(1, 1, 2)), False)])
def test_a_freeform_face_is_the_same_only_with_its_area_and_box(after, same):
    assert face_moves._same_surface(cloth(), after) is same


def test_a_cone_without_an_apex_cannot_be_read():
    with pytest.raises(ValueError, match="a cone's apex can't be worked out"):
        seen('Cone', (1, 0, 1), (1, 0, 0), origin=(0, 0, 0), axis=(0, 0, 1))


@pytest.mark.parametrize('surface,out,within', [
    (tip(), [2, 0, 1], [0, 0, 1]), (tip(hollow=True), [0, 0, 1], [2, 0, 1]),
    (seen('Plane', (0, 0, 1), (0, 0, 1)), [5, 5, 2], [5, 5, 0]),
])
def test_the_outside_of_a_surface_is_away_from_the_solid(surface, out, within):
    assert face_moves._outside(surface, out) > 0 > face_moves._outside(surface, within)
    assert face_moves._outside(surface, surface.point) == pytest.approx(0)


# Bodies that can't be compared.

def test_the_bodies_are_read_by_name_without_the_surfaces():
    sheet, bare = named('Sheet1'), named('Body2')
    sheet.isSolid = False
    del bare.volume
    found = face_moves.shapes_of([block(), sheet, bare])
    assert {name: shape.volume for name, shape in found.items()} == {'Body1': 12, 'Body2': 12}


def twins():
    made = block()
    made.faces[1].tempId = 0
    return made


@pytest.mark.parametrize('bodies,why', [
    ([block(), block()], 'two bodies have the name Body1'),
    ([NS(name='Body1', faces=[])], 'a body has no faces'),
    ([twins()], "the faces of a body can't be told apart"),
    ([NS(name='Body1')], 'the faces of the bodies around the face move cannot be read: '),
])
def test_bodies_that_cannot_be_compared_say_why(bodies, why):
    with pytest.raises(ValueError, match=why):
        face_moves.shapes_of(bodies)
    with pytest.raises(Unsupported, match="the bodies just before it can't be read: " + why):
        face_moves.extract_face_move(NS(parentComponent=NS(bRepBodies=bodies)), 't3', 'Step1', False,
                                     NS(starts=NS(component=None)))
    entry = {'id': 't3', 'name': 'Step1'}
    with pytest.raises(Unsupported, match="the bodies just after it can't be read: " + why):
        face_moves.settle_face_move(entry, (NS(bRepBodies=bodies), {}, None))
    assert entry == {'id': 't3', 'name': 'Step1'}


@pytest.mark.parametrize('suppressed,read_only,why', [
    (True, False, 'a suppressed step has no result to compare'),
    (False, True, "a linked design's timeline isn't rolled"),
])
def test_a_plain_step_without_bodies_around_it_is_refused(suppressed, read_only, why):
    with pytest.raises(Unsupported, match=why):
        face_moves.extract_face_move(NS(), 't3', 'Step1', suppressed, NS(read_only=read_only))


def test_a_step_that_makes_or_removes_a_body_is_no_face_move():
    was, now = (face_moves.shapes_of(bodies) for bodies in ([block()], [block(), named('Body2')]))
    for one, other in ((was, now), (now, was)):
        with pytest.raises(Unsupported, match='bodies appeared or vanished'):
            face_moves._changes(one, other)


def test_gone_faces_on_two_bodies_are_refused_with_their_names():
    hole = [(1, 1, .4)]
    was = face_moves.shapes_of([block(holes=hole), named('Body2', holes=hole)])
    now = face_moves.shapes_of([block(), named('Body2')])
    with pytest.raises(Unsupported, match='faces of several bodies appeared or vanished: Body1, Body2'):
        face_moves.offset_faces(was, now, -.4, [])


def level(height, kind='Plane'):
    return NS(kind=kind, normal=[0, 0, 1], level=height, centroid=[0, 0, height], beside=set())


def test_more_changed_faces_than_a_few_are_no_move():
    was = NS(faces=[level(n) for n in range(face_moves._MOST + 1)])
    now = NS(faces=[level(n + 1000) for n in range(face_moves._MOST + 1)])
    with pytest.raises(Unsupported, match='more than 200 faces of Body1 changed'):
        face_moves._match(was, now, 'Body1')


def test_a_face_that_became_another_kind_of_surface_is_refused():
    with pytest.raises(Unsupported, match='a face of Body1 changed to another kind of surface'):
        face_moves._match(NS(faces=[level(1)]), NS(faces=[level(1, 'Sphere')]), 'Body1')


def test_a_face_turned_all_the_way_round_is_refused():
    with pytest.raises(Unsupported, match='a face is turned to face the other way'):
        face_moves._turn_row(NS(a=NS(normal=[0, 0, 1]), b=NS(normal=[0, 0, -1])))


def test_a_refusal_lists_only_the_first_sorts_of_changes():
    changed = [NS(a=NS(kind='Plane'), motion=('offset', n / 10)) for n in range(1, 11)]
    text = face_moves._seen(changed + changed[:1])
    assert text.startswith('2 Plane offset by 1 mm, ')
    assert text.count('Plane') == 8 and text.endswith(', and 2 more sorts')


@pytest.mark.parametrize('distance,normal,lands', [(1, [0, 0, 1], True), (.9, [0, 0, 1], False), (1, [0, 0, -1], False)])
def test_a_pushed_face_lands_only_on_a_face_that_looks_the_same_way(distance, normal, lands):
    picked = NS(kind='Plane', normal=[0, 0, 1], point=[0, 0, 1], level=1)
    other = NS(kind='Plane', normal=normal, point=[5, 0, 2], level=2)
    assert face_moves.lands_on([picked, other], picked, distance) is lands


# What is written for a move.

def test_the_steps_of_a_move_replace_the_entry_and_name_their_bodies():
    entry = {'id': 't3', 'name': 'Step1', '_face_move': 'state'}
    rows = [({'kind': 'offset_faces', 'faces': [[1, 2, 3]]}, 'B'), ({'kind': 'move_face', 'face': [4, 5, 6]}, 'A'),
            ({'kind': 'move_face', 'face': [7, 8, 9]}, 'B')]
    assert face_moves.fill_steps(entry, rows, True) == ['B', 'A']
    more = entry.pop('_more_steps')
    assert entry == {'id': 't3', 'name': 'Step1', 'suppressed': False, 'kind': 'offset_faces', 'faces': [[1, 2, 3]],
                     'body': 'B'}
    assert [(row['id'], row['name'], row['body']) for row in more] == [('t3_2', 'Step1_2', 'A'), ('t3_3', 'Step1_3', 'B')]


def test_the_picked_points_go_inside_their_own_faces(monkeypatch):
    monkeypatch.setattr(face_moves, 'inner_point', lambda chosen: pt(1, 1, 1))
    entry = {'faces': [[20, 15, 10], [99, 99, 99]], '_more_steps': [{'face': [20, 15, 0]}]}
    face_moves.inner_points(entry, [block()])
    # A point that is on none of the faces stays as it is.
    assert entry == {'faces': [[10, 10, 10], [99, 99, 99]], '_more_steps': [{'face': [10, 10, 10]}]}


def drilled(x, top=1.0):
    """The chamfered block with a 5 mm hole along z, `x` cm from its left side."""
    made, cut = chamfered(top=top), math.pi * .25 * .25
    bore = face(7, 'Cylinder', (x + .25, 1.5, top / 2), (-1, 0, 0), 2 * math.pi * .25 * top, (x - .25, 1.25, 0),
                (x + .25, 1.75, top), dict(origin=(x, 1.5, 0), axis=(0, 0, 1), radius=.25))
    for end in made.faces[:2]:
        end.area -= cut
        edge = NS(faces=[end, bore])
        end.edges.append(edge)
        bore.edges.append(edge)
    made.faces.append(bore)
    made.volume -= cut * top
    return made


def lowered(x):
    was, now = (face_moves.shapes_of([drilled(x, top)]) for top in (1.0, .5))
    return face_moves.with_chamfers(was, now, -.5, ('Body1', 1), [2, 1.5, 1])


def test_a_hole_far_from_a_chamfer_goes_with_the_lowered_face():
    assert [row['distance_mm'] for row, _ in lowered(1)] == [pytest.approx(-5 * math.sqrt(.5)), -5]


def test_a_hole_that_the_chamfer_would_cut_into_is_refused():
    with pytest.raises(Unsupported, match='a Cylinder face beside the face it selects is too near to a chamfer'):
        lowered(3.5)


def blend_trial(before, after, distance=-.5, trying=True, point=None):
    from extract.common import Context
    ctx = Context()
    ctx.trying = trying
    entry = dict(id='t3', name='Step1', kind='offset_faces', suppressed=False,
                 distance_mm=10 * distance, faces=[point or [20, 15, 10]], body='Body1')
    state = dict(before=face_moves.shapes_of([before]), keys=[('Body1', 1)],
                 distance=distance, ctx=ctx)
    features._settle_chamfers(entry, state, {'Body1': after})
    return entry, ctx


def test_a_plate_with_a_chamfer_and_a_nearby_hole_has_both_readings():
    before, after = drilled(3.5), drilled(3.5, .5)
    with pytest.raises(Unsupported, match='too near to a chamfer that moved'):
        blend_trial(before, after, trying=False)
    entry, ctx = blend_trial(before, after)
    assert ctx.tried == ['Step1']
    assert 'too near to a chamfer that moved' in ctx.warnings[0]
    # Every trim fits the translation, so the measured offsets are the first trial.
    steps = [entry, *entry.pop('_more_steps')]
    assert [row['distance_mm'] for row in steps] == [pytest.approx(-5 * math.sqrt(.5)), -5]
    assert [(row['id'], row['name'], row['body']) for row in steps] == [
        ('t3', 'Step1', 'Body1'), ('t3_2', 'Step1_2', 'Body1')]
    moved, = entry['other_ways']
    assert moved['if_shape_differs']
    assert [row['kind'] for row in moved['steps']] == ['split', 'split', 'remove', 'move', 'combine']
    design, _ = box_design()
    model = extract_design(fakes.fake_app(), design)
    model['timeline'] += steps
    validate(model)


def angled_drilled(top, two=False):
    made = drilled(3.5, top)
    lean = 1 / math.sqrt(5)
    slope = made.faces[6]
    slope.geometry = obj('Plane', origin=pt(3.9, 1.5, top - .05), normal=pt(lean, 0, 2 * lean))
    slope.pointOnFace = pt(3.9, 1.5, top - .05)
    slope.evaluator = NS(getNormalAtPoint=lambda at: (True, pt(lean, 0, 2 * lean)))
    if two:
        other = face(8, 'Plane', (.1, 1.5, top - .1), (-math.sqrt(.5), 0, math.sqrt(.5)), .8,
                     (0, 0, top - .2), (.2, 3, top),
                     dict(origin=(.1, 1.5, top - .1), normal=(-math.sqrt(.5), 0, math.sqrt(.5))))
        made.faces.append(other)
        for neighbor in (1, 2, 3, 4):
            edge = NS(faces=[made.faces[neighbor], other])
            made.faces[neighbor].edges.append(edge)
            other.edges.append(edge)
    return made


@pytest.mark.parametrize('two', [False, True])
def test_blend_trials_use_each_chamfers_real_angle(two):
    entry, _ = blend_trial(angled_drilled(1, two), angled_drilled(.5, two))
    steps = entry['other_ways'][0]['steps']
    expected = [-10 / math.sqrt(5)] + ([-5 * math.sqrt(.5)] if two else []) + [-5]
    assert [row['distance_mm'] for row in steps] == pytest.approx(expected)
    assert len({row['id'] for row in steps}) == len(steps)


def test_an_unexplained_chamfer_keeps_its_refusal_even_in_a_trial():
    before, after = drilled(3.5), drilled(3.5, .5)
    after.faces[6].geometry.origin.z += .1
    after.faces[6].pointOnFace.z += .1
    with pytest.raises(Unsupported, match="isn't a chamfer that moved with the face beside it"):
        blend_trial(before, after)


def test_a_traveling_round_can_be_rebuilt_in_an_offset_trial():
    def rounded_top(z):
        wall = plane(0, 0, 4, 1, (4, 0, 0), (4, 3, z - .2), 2.4)
        top = plane(1, 2, z, 1, (0, 0, z), (3.8, 3, z), 11.4)
        slant = math.sqrt(.5)
        blend = face(2, 'Cylinder', (3.8 + .2 * slant, 1.5, z - .2 + .2 * slant),
                     (slant, 0, slant), .6, (3.8, 0, z - .2), (4, 3, z),
                     dict(origin=(3.8, 0, z - .2), axis=(0, 1, 0), radius=.2))
        return body([wall, top, blend], [(1, 2), (0, 2)], 12)
    entry, _ = blend_trial(rounded_top(1), rounded_top(.5))
    way, = entry['other_ways']
    assert way['if_shape_differs']
    assert [row['kind'] for row in way['steps']] == ['delete_faces', 'offset_faces', 'fillet']
    assert way['steps'][-1]['edge_sets'] == [{'radius_mm': pytest.approx(2),
                                           'edges': [{'point': pytest.approx([40, 15, 5])}]}]


@pytest.mark.parametrize('picked,why', [(1, 'no chamfer moved'), (2, "the face it selects isn't a flat one that moved")])
def test_a_face_without_a_moved_chamfer_is_not_taken_along(picked, why):
    was, now = face_moves.shapes_of([block()]), face_moves.shapes_of([block(z1=1.5)])
    with pytest.raises(Unsupported, match=why):
        face_moves.with_chamfers(was, now, .5, ('Body1', picked), [2, 1.5, 1])


def test_offset_readings_follow_split_cylinder_surface_neighbors():
    was = face_moves.shapes_of([rounded()])
    shape = was['Body1']
    round_index = next(i for i, f in enumerate(shape.faces) if f.kind == 'Cylinder')
    original = shape.faces[round_index]
    # Two trimmed halves of the same cylinder; the result has one round.
    half = NS(**{**vars(original), 'area': original.area / 2,
                 'beside': set(original.beside) | {round_index}})
    original.area /= 2
    original.beside = set(original.beside) | {len(shape.faces)}
    shape.faces.append(half)
    shape.keys[99] = len(shape.faces) - 1
    now = face_moves.shapes_of([rounded()])
    now['Body1'].faces[round_index].radius += .2
    readings = face_moves.offset_readings(was, now, .2, [('Body1', round_index)])
    assert len(readings) == 2
    assert list(map(len, readings)) == [1, 2]
    assert readings[1][0] == readings[0][0]


def test_offset_readings_do_not_guess_an_unexplained_surface_change():
    was = face_moves.shapes_of([block()])
    now = face_moves.shapes_of([block(holes=[(2, 1, .2)])])
    assert len(face_moves.offset_readings(was, now, .1, [('Body1', 1)])) == 1
    with pytest.raises(Unsupported, match='faces appeared or vanished'):
        face_moves.offset_faces(was, now, .1, [('Body1', 1)])


def test_offset_readings_are_bounded_and_smallest_first():
    was = face_moves.shapes_of([rounded()])
    shape = was['Body1']
    index = next(i for i, f in enumerate(shape.faces) if f.kind == 'Cylinder')
    for n in range(6):
        shape.faces.append(NS(**{**vars(shape.faces[index]), 'beside': {index}}))
        shape.faces[index].beside.add(len(shape.faces) - 1)
    now = face_moves.shapes_of([rounded()])
    now['Body1'].faces[index].radius += .2
    readings = face_moves.offset_readings(was, now, .2, [('Body1', index)])
    assert len(readings) == 4
    assert [len(row) for row in readings] == sorted(len(row) for row in readings)


def test_a_split_tangent_face_is_proven_in_the_first_timeline_reading(monkeypatch):
    from test_tangent_offset import split

    before, after = rounded(), rounded(width=4.5, depth=3.5, radius=1.5)
    original = face_moves.shapes_of

    def saved(bodies):
        bodies = list(bodies)
        found = original(bodies)
        return split(found, 5) if len(bodies) == 1 and bodies[0] is after else found

    monkeypatch.setattr(features, '_tangent_faces', lambda faces: [before.faces[5], before.faces[6]])
    monkeypatch.setattr(face_moves, 'shapes_of', saved)
    entry = pressed(before, after)
    assert (entry['kind'], entry['distance_mm'], len(entry['faces'])) == ('offset_faces', 5, 3)
    assert 'other_ways' not in entry


@pytest.mark.parametrize('after,holes', [
    (dict(x0=-.2, x1=4.5), ()),  # opposite walls, different distances
    (dict(x1=4.5, z1=1.2), ()),  # neighbors moving in different directions
    (dict(x1=4.5, z1=1.2), ((1, 1, .2),)),  # the top surrounds a through hole
    (dict(x1=3.5, z1=.8), ()),  # unchanged surfaces only shrink
])
def test_matched_flat_trial_orders_leave_trimmed_surfaces_alone(after, holes):
    was, now = [face_moves.shapes_of([b]) for b in (block(holes=holes), block(holes=holes, **after))]
    ways = face_moves.flat_move_orders(was, now)
    assert 1 <= len(ways) <= 3
    changed, _ = face_moves._changes(was, now)
    expected = sorted((c.motion[1] * 10, face_moves._mm(c.a.point)) for c in changed)
    assert len(expected) == 2
    for rows in ways:
        assert sorted((r['distance_mm'], r['faces'][0]) for r, _ in rows) == expected
        assert all(len(r['faces']) == 1 for r, _ in rows)


def test_flat_orders_refuse_a_turn_and_a_changed_hole_radius():
    for before, after in ((block(), tilted(5)),
                          (block(holes=[(1, 1, .2)]), block(z1=1.5, holes=[(1, 1, .3)]))):
        with pytest.raises(Unsupported):
            face_moves.flat_move_orders(face_moves.shapes_of([before]), face_moves.shapes_of([after]))


def test_sequential_orders_are_only_attached_to_the_trial():
    from extract.common import Context
    before, after = block(), block(x1=4.5, z1=1.2)
    ctx = Context()
    state = (NS(bRepBodies=[after]), face_moves.shapes_of([before]), ctx)
    with pytest.raises(Unsupported, match='different distances'):
        face_moves.settle_face_move(dict(id='t3', name='Step1'), state)
    ctx.trying = True
    entry = dict(id='t3', name='Step1')
    face_moves.settle_face_move(entry, state)
    assert ctx.tried == ['Step1']
    assert len(entry['_more_steps']) == 1
    assert 1 <= len(entry['other_ways']) <= 2
    assert all(way['if_shape_differs'] for way in entry['other_ways'])




def step_down(high=2.0, low=1.0, wide=4.0, split=1.0, deep=3.0):
    """A block whose top is `high` up to x = split and `low` beyond it, or one flat top when both are alike."""
    faces = [plane(0, 0, 0.0, -1, (0, 0, 0), (0, deep, high), deep * high),
             plane(1, 0, wide, 1, (wide, 0, 0), (wide, deep, low), deep * low),
             plane(2, 1, 0.0, -1, (0, 0, 0), (wide, 0, high), split * high + (wide - split) * low),
             plane(3, 1, deep, 1, (0, deep, 0), (wide, deep, high), split * high + (wide - split) * low),
             plane(4, 2, 0.0, -1, (0, 0, 0), (wide, deep, 0), wide * deep)]
    volume = deep * (split * high + (wide - split) * low)
    pairs = [(i, j) for i in (0, 1) for j in (2, 3, 4)] + [(2, 4), (3, 4)]
    if high == low:
        return body([*faces, plane(5, 2, low, 1, (0, 0, low), (wide, deep, low), wide * deep)],
                    pairs + [(5, i) for i in range(4)], volume)
    return body([*faces, plane(5, 2, high, 1, (0, 0, high), (split, deep, high), split * deep),
                 plane(6, 2, low, 1, (split, 0, low), (wide, deep, low), (wide - split) * deep),
                 plane(7, 0, split, 1, (split, 0, low), (split, deep, high), deep * (high - low))],
                pairs + [(5, 0), (5, 2), (5, 3), (5, 7), (6, 1), (6, 2), (6, 3), (6, 7), (7, 2), (7, 3)], volume)


def meeting_trial(before, after, trying=True):
    from extract.common import Context
    ctx = Context()
    ctx.trying = trying
    entry = dict(id='t3', name='Step1')
    state = (NS(bRepBodies=[after]), face_moves.shapes_of([before]), ctx)
    face_moves.settle_face_move(entry, state)
    # The timeline rolls back and runs this before publishing the rows.
    face_moves.inner_points(entry, [before])
    return entry, ctx


@pytest.mark.parametrize('high,low,end_high,end_low,first,volumes', [
    (.6, .5, 1.1, .8, 5, [6300, 7800, 10500, 9000]),
    (1.1, 1.0, .8, .5, 6, [12300, 7800, 6900, 11400]),
])
def test_parallel_faces_that_pass_an_old_place_have_two_grouped_trial_orders(
        high, low, end_high, end_low, first, volumes):
    before, after = step_down(high=high, low=low), step_down(high=end_high, low=end_low)
    # Widths are 10 and 30 mm, depth 30 mm. For the outward move:
    # V0 = 10*30*6 + 30*30*5 = 6300; high +5 gives 7800; low +3 gives 10500.
    # Reversed, low +3 gives 9000, then high +5 gives the same 10500 mm3.
    # For the inward move: V0 = 10*30*11 + 30*30*10 = 12300;
    # low -5 gives 7800, high -3 gives 6900. Reversed: 11400, then 6900 mm3.
    with pytest.raises(Unsupported, match='its faces moved in different ways'):
        meeting_trial(before, after, trying=False)
    entry, ctx = meeting_trial(before, after)
    assert ctx.tried == ['Step1']
    assert 'its faces moved in different ways' in ctx.warnings[0]
    primary = [entry, *entry['_more_steps']]
    alternate, = entry['other_ways']
    assert alternate['if_shape_differs']
    assert alternate['note'] == 'the offset groups in the opposite order'
    changed, _ = face_moves._changes(face_moves.shapes_of([before]), face_moves.shapes_of([after]))
    by_index = {c.index: c for c in changed}
    order = [first, 11 - first]  # the high and low faces have indices 5 and 6
    for rows, indices, middle in ((primary, order, volumes[1]),
                                  (alternate['steps'], list(reversed(order)), volumes[3])):
        heights = [high * 10, low * 10]
        assert len(rows) == 2
        assert [r['kind'] for r in rows] == ['offset_faces', 'offset_faces']
        assert [r['id'] for r in rows] == ['t3', 't3_2']
        assert [r['name'] for r in rows] == ['Step1', 'Step1_2']
        for n, (row, index) in enumerate(zip(rows, indices)):
            c = by_index[index]
            assert row['faces'] == [pytest.approx(face_moves._mm(c.a.point))]
            assert row['distance_mm'] == pytest.approx(10 * c.motion[1])
            heights[index - 5] += row['distance_mm']
            volume = 10 * 30 * heights[0] + 30 * 30 * heights[1]
            assert volume == pytest.approx(middle if n == 0 else volumes[2])
        assert heights == pytest.approx([end_high * 10, end_low * 10])
        assert volume == pytest.approx(after.volume * 1000)
    design, _ = box_design()
    model = extract_design(fakes.fake_app(), design)
    entry.pop('_more_steps')
    model['timeline'].extend(primary)
    validate(model)


def test_meeting_offsets_keep_equal_distances_together_and_relocate_later_points(monkeypatch):
    before, after = block(), block(x1=4.5, y1=3.5, z1=1.2)
    with pytest.raises(Unsupported, match='different distances and meet or pass each other'):
        meeting_trial(before, after, trying=False)
    # A recentering on the rolled-back body must not overwrite intermediate selectors.
    monkeypatch.setattr(face_moves, 'inner_point', lambda face: pytest.fail('old face was used'))
    entry, _ = meeting_trial(before, after)
    first, second = entry, entry['_more_steps'][0]
    assert (first['distance_mm'], second['distance_mm']) == (5, pytest.approx(2))
    assert first['faces'] == [[20, 30, 5], [40, 15, 5]]
    assert second['faces'] == [[22.5, 17.5, 10]]
    alternate, = entry['other_ways']
    top, sides = alternate['steps']
    assert top['faces'] == [[20, 15, 10]]
    assert sides['faces'] == [[20, 30, 6], [40, 15, 6]]
    # 40*30*10 = 12000 mm3; the grouped sides give 45*35*10 = 15750;
    # top +2 then gives 45*35*12 = 18900. Reversed: 14400, then 18900.
    for rows, expected in (([first, second], [15750, 18900]),
                           (alternate['steps'], [14400, 18900])):
        size = [40, 30, 10]
        for row, volume in zip(rows, expected):
            for point in row['faces']:
                axis = next(k for k, v in enumerate(point) if v == size[k])
                size[axis] += row['distance_mm']
            assert math.prod(size) == pytest.approx(volume)
        assert math.prod(size) == pytest.approx(after.volume * 1000)
    assert '_current_face_points' not in entry


def test_a_turned_face_with_other_offsets_stays_refused_in_a_trial():
    before, after = block(), tilted(5)
    after.faces[5].pointOnFace.x += .3
    after.faces[5].geometry.origin.x += .3
    with pytest.raises(Unsupported, match='it turns a face and changes 2 faces'):
        meeting_trial(before, after)
    with pytest.raises(Unsupported):
        face_moves.meeting_offset_orders(face_moves.shapes_of([before]), face_moves.shapes_of([after]))


def test_intermediate_face_points_follow_slanted_planes_too():
    was, now = [face_moves.shapes_of([one]) for one in (block(), block(x1=4.5, y1=3.5, z1=1.2))]
    angle = math.radians(30)

    def turn(point):
        x, y, z = point
        return [math.cos(angle) * x - math.sin(angle) * y,
                math.sin(angle) * x + math.cos(angle) * y, z]

    for shape in (was['Body1'], now['Body1']):
        for face in shape.faces:
            face.point, face.centroid, face.normal = map(turn, (face.point, face.centroid, face.normal))
            corners = [turn([x, y, z]) for x in (face.box[0][0], face.box[1][0])
                       for y in (face.box[0][1], face.box[1][1]) for z in (face.box[0][2], face.box[1][2])]
            face.box = [[min(p[k] for p in corners) for k in range(3)],
                        [max(p[k] for p in corners) for k in range(3)]]
    primary, alternate = face_moves.meeting_offset_orders(was, now)
    assert primary[1][0]['faces'] == [pytest.approx(turn([22.5, 17.5, 10]))]
    assert alternate[1][0]['faces'] == [pytest.approx(turn([20, 30, 6])), pytest.approx(turn([40, 15, 6]))]


def test_intermediate_point_reading_does_not_replace_a_hole_with_a_convex_patch():
    was, now = [face_moves.shapes_of([one])
                for one in (block(holes=[(1, 1, .2)]), block(x1=4.5, z1=1.2, holes=[(1, 1, .2)]))]
    with pytest.raises(Unsupported):
        face_moves.meeting_offset_orders(was, now)


def flush(before, after):
    return face_moves.flush_moves(*(face_moves.shapes_of([one]) for one in (before, after)))


def test_a_face_moved_flush_with_another_one_is_a_move_of_that_face():
    ((row, name),), = flush(step_down(), step_down(high=1.0))
    assert name == 'Body1' and row["kind"] == "move_face"
    assert row["translate"] == pytest.approx([0, 0, -10])
    assert row["face"][2] == pytest.approx(20)


def test_a_low_face_raised_flush_or_its_side_pulled_out_are_both_named():
    ((row, _),), ((other, _),) = flush(step_down(), step_down(high=2.0, low=2.0))
    assert other["translate"] == pytest.approx([30, 0, 0])
    assert row["translate"] == pytest.approx([0, 0, 10])
    assert row["face"][2] == pytest.approx(10)


@pytest.mark.parametrize("after", [step_down(high=1.5), step_down(high=1.0, wide=4.1), step_down(high=1.0, low=1.0, deep=2.9)])
def test_a_face_that_is_not_flush_or_not_alone_is_no_flush_move(after):
    with pytest.raises(Unsupported):
        flush(step_down(), after)


def test_a_plain_step_that_ends_flush_is_only_tried():
    before, after = step_down(), step_down(high=1.0)
    component = NS(bRepBodies=[after])
    for trying in (False, True):
        ctx = NS(tries=lambda name, why: trying)
        entry = {"id": "t5", "name": "Move1"}
        state = (component, face_moves.shapes_of([before]), ctx)
        if not trying:
            with pytest.raises(Unsupported, match="so faces appeared or vanished"):
                face_moves.settle_face_move(entry, state)
            continue
        assert face_moves.settle_face_move(entry, state) == ['Body1']
        assert entry["kind"] == "move_face" and "other_ways" not in entry


def test_a_frame_floor_moves_when_small_patches_change_its_neighbors():
    from face_move_bodies import enclosed_volume, frame
    before, after = frame(seam=-.3, floors=True), frame(floor=-.2, split=True, floors=True)
    for solid in (before, after):
        assert enclosed_volume(solid) == pytest.approx(solid.volume)
    assert len(before.faces) == len(after.faces)
    with pytest.raises(Unsupported, match="don't keep their neighbors"):
        face_moves._changes(face_moves.shapes_of([before]), face_moves.shapes_of([after]))
    # Integrate the area removed between -.4 and -.2. The outer rectangle contributes
    # 12*.2, the opening contributes (2-(4-pi)*.2^2)*.2, and the four corner triangles
    # contribute 2*(c_low^3-c_high^3)/(3*sqrt(2)).
    root = math.sqrt(2)
    lost = .2*(12-(2-(4-math.pi)*.2**2))
    lost -= 2*((.2+root*.4)**3-(.2+root*.2)**3)/(3*root)
    assert before.volume-after.volume == pytest.approx(lost)
    with pytest.raises(Unsupported):
        meeting_trial(before, after, trying=False)
    entry, ctx = meeting_trial(before, after)
    assert ctx.tried == ['Step1']
    assert entry['kind'] == 'offset_faces'
    assert entry['distance_mm'] == pytest.approx(-2)
    assert entry['faces'] == [[15, 7.5, -4], [-15, 7.5, -4], [-15, -7.5, -4], [15, -7.5, -4]]
    assert '_more_steps' not in entry and 'other_ways' not in entry


def test_a_frame_floor_can_use_up_the_last_small_sloping_faces():
    from face_move_bodies import frame
    before, after = frame(floor=-.2), frame(floor=0)
    with pytest.raises(Unsupported):
        meeting_trial(before, after, trying=False)
    entry, ctx = meeting_trial(before, after)
    assert ctx.tried == ['Step1']
    assert entry['kind'] == 'offset_faces' and entry['distance_mm'] == pytest.approx(-2)
    assert '_more_steps' not in entry


def test_a_changed_corner_radius_is_not_explained_by_the_frame_floor():
    from face_move_bodies import frame
    with pytest.raises(Unsupported):
        face_moves.reshaped_flat_moves(face_moves.shapes_of([frame(seam=-.3)]),
                                      face_moves.shapes_of([frame(floor=-.2, split=True, radius=.15)]))
