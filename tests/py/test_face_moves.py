"""Steps that move faces, worked out from the bodies just before and just after them."""

import math

import pytest

import fakes
from fakes import NS, obj, pt
from extract import extract_design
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
    assert entry['reason'].endswith("it moved: the faces just before it can't be read: a face's outside is unavailable")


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


def test_a_lowered_post_top_and_chamfer_are_refused_because_neither_offset_can_go_first():
    assert 'different distances and meet or pass each other' in refusal(post(), post(drop=.4))


def chamfered(chamfer=.2):
    """The 4 x 3 x 1 block with the edge between its top and the face x = 4 chamfered."""
    made = block()
    slant = math.sqrt(.5)
    made.faces[1] = plane(1, 2, 1, 1, (0, 0, 0), (4 - chamfer, 3, 0), (4 - chamfer) * 3)
    made.faces[5] = plane(5, 0, 4, 1, (0, 0, 0), (4, 3, 1 - chamfer), 3 * (1 - chamfer))
    middle = (4 - chamfer / 2, 1.5, 1 - chamfer / 2)
    made.faces.append(face(6, 'Plane', middle, (slant, 0, slant), 3 * chamfer / slant,
                           (4 - chamfer, 0, 1 - chamfer), (4, 3, 1), dict(origin=middle, normal=(slant, 0, slant))))
    for each in made.faces:
        each.edges = []
    pairs = [(0, 2), (0, 3), (0, 4), (0, 5), (1, 2), (1, 3), (1, 4), (1, 6), (6, 5), (6, 2), (6, 3),
             (2, 4), (2, 5), (3, 4), (3, 5)]
    return body(made.faces, pairs, 12 - 1.5 * chamfer * chamfer)


def test_a_chamfer_that_the_push_swallows_leaves_the_offset_of_the_selected_face():
    entry = pressed(chamfered(), block(z1=.5), picked=1, distance=-.5)
    assert (entry['kind'], entry['distance_mm'], entry['faces']) == ('offset_faces', -5, [[19, 15, 10]])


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
    entry = pressed(steps(), steps(pushed=True), picked=2, distance=1)
    assert (entry['kind'], entry['distance_mm'], entry['faces']) == ('offset_faces', 10, [[30, 7.5, 10]])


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
    entry = pressed(shelf(), block(z1=2), picked=6, distance=1)
    assert entry['kind'] == 'unsupported'
    assert entry['reason'].endswith('Body1 has 8 faces before it and 6 after it, so faces appeared or vanished, '
                                    'and only one gone face can be explained; without a match: 2 Plane')


@pytest.mark.parametrize('before,after,picked,distance,reason', [
    # The top went down by another distance than the step states.
    (chamfered(), block(z1=.6), 1, -.5, 'without a match: 2 Plane'),
    # The side x = 0, away from the push, went out as well, by its own distance.
    (chamfered(), block(x0=-.2, z1=.5), 1, -.5, 'without a match: 2 Plane'),
    # The chamfer is gone and nothing moved.
    (chamfered(), block(), 4, .5, 'without a match: 2 Plane'),
    # The bottom moved, and the chamfer isn't beside it.
    (chamfered(), with_faces(block(), f0=plane(0, 2, -.5, -1, (0, 0, 0), (4, 3, 0), 12).__dict__ | {'edges': []}),
     0, .5, "a Plane face that isn't beside a moved face is gone"),
    # The volume, or a face away from the push, disagrees.
    (chamfered(), block(z1=.5, volume=7), 1, -.5, 'the volume of Body1 changes'),
    (chamfered(), with_faces(block(z1=.5), f0=dict(area=11)), 1, -.5, 'away from the moved faces changed'),
    (steps(), with_faces(steps(pushed=True), f1=dict(area=6)), 2, 1, "a selected Plane face is gone, and it didn't merge"),
    (steps(), apart(steps(pushed=True), 0, 5), 2, 1, "a selected Plane face is gone, and it didn't merge"),
])
def test_a_gone_face_beside_anything_unexplained_is_refused(before, after, picked, distance, reason):
    entry = pressed(before, after, picked=picked, distance=distance)
    assert entry['kind'] == 'unsupported'
    assert reason in entry['reason']


def test_a_hole_that_reaches_its_counterbore_merges_with_the_cylinder_on_the_same_axis():
    from extract import face_moves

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
