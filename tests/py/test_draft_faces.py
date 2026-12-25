"""Drafts: the exported steps have to give the planes and cones that the finished faces are on.

The block is 40 x 30 x 20 mm and the cylinder has a radius of 10 mm. The volumes are worked out by
hand, with t = tan 5 degrees = 0.0874886635.
"""

import math

import pytest

import fakes
from fakes import NS, obj, pt
from extract import draft_faces, extract_design, features
from extract.features import Unsupported
from test_extract import box_design, validate
from test_face_moves import fusion  # noqa: F401

T = math.tan(math.radians(5))
SIDES = ('x1', 'y1', 'x0', 'y0')
# A point (mm) and the outside of each side of the block.
BLOCK = {'x1': ((40, 0, 0), (1, 0, 0)), 'y1': ((0, 30, 0), (0, 1, 0)),
         'x0': ((0, 0, 0), (-1, 0, 0)), 'y0': ((0, 0, 0), (0, -1, 0))}


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def unit(a):
    size = math.sqrt(dot(a, a))
    return tuple(x / size for x in a)


def minus(a, b):
    return tuple(x - y for x, y in zip(a, b))


# Stand-ins, in cm.

def an_edge(points, kind='Line3D'):
    middle = [(a + b) / 2 for a, b in zip(points[0], points[-1])] if kind == 'Line3D' else points[len(points) // 2]
    return obj('BRepEdge', geometry=obj(kind), faces=[], pointOnEdge=pt(*middle), evaluator=NS(
        getParameterExtents=lambda: (True, 0, 1), getStrokes=lambda low, high, reach: (True, [pt(*p) for p in points])))


def a_face(kind, at, normal, edges, corners, **surface):
    """`at(u, v)` is a point of the face for u and v from 0 to 1, and `normal(point)` its outside."""
    return obj('BRepFace', geometry=obj(kind, **surface), pointOnFace=pt(*at(.5, .5)), edges=edges,
               vertices=[NS(geometry=pt(*corner)) for corner in corners],
               evaluator=NS(getNormalAtPoint=lambda p: (True, pt(*normal((p.x, p.y, p.z)))),
                            getParameterAtPoint=lambda p: (True, pt(.5, .5)), isParameterOnFace=lambda p: True,
                            parametricRange=lambda: NS(minPoint=pt(0, 0), maxPoint=pt(1, 1)),
                            getPointAtParameter=lambda p: (True, pt(*at(p.x, p.y)))))


def flat(corners, inside):
    """A flat face with four corners, in order; `inside` is a point of the body."""
    a, b, c, d = corners
    normal = unit(cross(minus(b, a), minus(d, a)))
    if dot(normal, minus(a, inside)) < 0:
        normal = tuple(-v for v in normal)

    def at(u, v):
        return tuple((1 - u) * (1 - v) * p + u * (1 - v) * q + u * v * r + (1 - u) * v * s
                     for p, q, r, s in zip(a, b, c, d))
    edges = [an_edge([p, q]) for p, q in ((a, b), (b, c), (c, d), (d, a))]
    return a_face('Plane', at, lambda p: normal, edges, corners)


def walls(low=0.0, high=2.0, lean=0.0, hinge=0.0, only=SIDES):
    """Sides of the block between two heights. They lean by `lean` degrees about their lines at the
    height `hinge`: positive is in, going up."""
    def shift(side, z):
        return math.tan(math.radians(lean)) * (z - hinge) if side in only else 0.0

    def corner(x, y, z):
        return (4 - shift('x1', z) if x == 'x1' else shift('x0', z),
                3 - shift('y1', z) if y == 'y1' else shift('y0', z), z)
    ends = {'x1': (('x1', 'y0'), ('x1', 'y1')), 'y1': (('x1', 'y1'), ('x0', 'y1')),
            'x0': (('x0', 'y1'), ('x0', 'y0')), 'y0': (('x0', 'y0'), ('x1', 'y0'))}
    return [flat([corner(*one, low), corner(*other, low), corner(*other, high), corner(*one, high)], (2, 1.5, 1))
            for one, other in (ends[side] for side in only)]


def tube(lean=0.0, low=0.0, high=2.0, hinge=0.0, radius=1.0, sense=1, middle=(0.0, 0.0), turn=(0, 360), grow=0.0):
    """A round face about z with that radius at the height `hinge`. `sense` is 1 for a pin, -1 for a hole."""
    slope = math.tan(math.radians(lean))
    first, last = map(math.radians, turn)

    def place(angle, z):
        r = radius + grow - sense * slope * (z - hinge)
        return (middle[0] + r * math.cos(angle), middle[1] + r * math.sin(angle), z)

    def normal(p):
        out = unit((p[0] - middle[0], p[1] - middle[1], 0))
        return (*(sense * math.cos(math.radians(lean)) * v for v in out[:2]), math.sin(math.radians(lean)))
    rims = [an_edge([place(first + (last - first) * i / 24, z) for i in range(25)], 'Circle3D') for z in (low, high)]

    def at(u, v):
        return place(first + (last - first) * u, low + (high - low) * v)
    return a_face('Cone' if lean else 'Cylinder', at, normal, rims, [], origin=pt(*middle, 0), axis=pt(0, 0, 1))


def draft(before, made, angles=(5,), named=True, **change):
    """The model and the rows of a draft of the faces `before` that leaves the faces `made`."""
    definition = (obj('AngleExtentDefinition', angle=fakes.param(math.radians(angles[0]))) if len(angles) == 1 else
                  obj('TwoSidesAngleExtentDefinition', angleOne=fakes.param(math.radians(angles[0])),
                      angleTwo=fakes.param(math.radians(angles[1]))))
    for faces in (before, made):
        body = NS(name='Body1', faces=faces)
        for face in faces:
            face.body = body
    feature = obj('DraftFeature', draftType=0, isTangentChain=False, draftDefinition=definition,
                  plane=NS(geometry=obj('Plane', origin=pt(0, 0, 0), normal=pt(0, 0, 1))),
                  inputFaces=before, faces=made)
    for key, value in change.items():
        setattr(feature, key, value)
    design, _ = box_design([fakes.timeline_object(feature, 'Draft1')])
    if named:
        design.timeline.item(1).entity.bodies = [NS(name='Body1')]
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model, model['timeline'][2:]


def neutral(height):
    return NS(geometry=obj('Plane', origin=pt(0, 0, height), normal=pt(0, 0, 1)))


def refused(why, *args, **options):
    _, rows = draft(*args, **options)
    assert rows[-1]['kind'] == 'unsupported' and not any(row['kind'] in ('draft', 'split_face') for row in rows)
    assert why in rows[-1]['reason'] and 'Draft1' in rows[-1]['reason']


# SolidCraft's solid.draft, written from its own source and not from the add-in's.

def solid_draft(plane, step):
    """The (point, normal) of the plane that solid.draft turns `plane` into."""
    (point, n), pull = plane, unit(step['pull'])
    origin, big_n = step['neutral']['origin'], unit(step['neutral']['normal'])
    assert abs(dot(n, pull)) <= 1e-6, 'solid.draft refuses a plane that is not parallel to the pull'
    axis = unit(cross(n, big_n))
    if dot(cross(axis, n), pull) < 0:
        axis = tuple(-v for v in axis)
    lean = cross(axis, n)
    turn = math.asin(math.sin(math.radians(step['angle'])) / dot(lean, pull))
    m = tuple(b - a * dot(n, big_n) for a, b in zip(n, big_n))
    along = dot(minus(origin, point), big_n) / dot(m, big_n)
    return (tuple(p + v * along for p, v in zip(point, m)),
            tuple(a * math.cos(turn) + b * math.sin(turn) for a, b in zip(n, lean)))


def volume(rows):
    """The volume of the block (mm3) after the rows, from its cross-sections."""
    planes, cut = {side: [plane, plane] for side, plane in BLOCK.items()}, set()

    def side_at(point):
        found, = [side for side, (p, n) in BLOCK.items() if abs(dot(minus(point, p), n)) < 1e-6]
        return found
    for row in rows:
        if row['kind'] == 'split_face':
            assert row['plane']['origin'][2] == pytest.approx(10) and row['body'] == 'Body1'
            cut |= {side_at(point) for point in row['faces']}
            continue
        for point in row['parameters']['faces']:
            side = side_at(point)
            for half in (0, 1) if side not in cut else (int(point[2] > 10),):
                planes[side][half] = solid_draft(BLOCK[side], row['parameters'])

    def area(z, half):
        at = {}
        for side in SIDES:
            p, n = planes[side][half]
            k = 0 if side[0] == 'x' else 1
            at[side] = p[k] - (z - p[2]) * n[2] / n[k]
        return (at['x1'] - at['x0']) * (at['y1'] - at['y0'])
    # Simpson's rule is exact for a section that is quadratic in z.
    return sum(10 / 6 * (area(low, half) + 4 * area(low + 5, half) + area(low + 10, half))
               for half, low in ((0, 0), (1, 10)))


# Flat faces.

def test_one_side_of_the_block():
    # A wedge 20 high and 20 t thick is gone: 24000 - 30 * 20 * 20 t / 2 = 24000 - 6000 t.
    _, rows = draft(walls(only=('x1',)), walls(lean=5, only=('x1',)))
    assert [row['kind'] for row in rows] == ['draft']
    assert rows[0]['parameters']['pull'] == [0, 0, 1] and 'name' not in rows[0]['parameters']
    assert volume(rows) == pytest.approx(24000 - 6000 * T)
    assert volume(rows) == pytest.approx(23475.0680, abs=1e-3)


def test_four_sides_of_the_block():
    # The integral of (40 - 2tz)(30 - 2tz) from 0 to 20.
    _, rows = draft(walls(), walls(lean=5))
    assert len(rows) == 1 and len(rows[0]['parameters']['faces']) == 4
    assert volume(rows) == pytest.approx(24000 - 28000 * T + 32000 / 3 * T * T)
    assert volume(rows) == pytest.approx(21631.9629, abs=1e-3)


def test_four_whole_sides_about_a_plane_at_half_height():
    # The part above loses what the part below gains, except for the four corners: 24000 + 8000/3 t^2.
    _, rows = draft(walls(), walls(lean=5, hinge=1), plane=neutral(1))
    assert len(rows) == 1 and rows[0]['parameters']['neutral']['origin'] == [0, 0, 10]
    assert volume(rows) == pytest.approx(24000 + 8000 / 3 * T * T)
    assert volume(rows) == pytest.approx(24020.4114, abs=1e-3)


@pytest.mark.parametrize('kind, plane', [(0, neutral(1)), (1, neutral(0))])
def test_four_sides_that_lean_in_on_both_sides_of_a_plane(fusion, kind, plane):  # noqa: F811
    # Twice the integral of (40 - 2tz)(30 - 2tz) from 0 to 10. A parting line gives only the pull direction.
    model, rows = draft(walls(), walls(1, 2, 5, 1) + walls(0, 1, -5, 1), draftType=kind, plane=plane)
    assert [row['kind'] for row in rows] == ['split_face', 'draft', 'draft'], rows
    assert len(rows[0]['faces']) == 4 and rows[0]['plane']['normal'] == [0, 0, 1]
    assert [row['parameters']['angle'] for row in rows[1:]] == pytest.approx([5, -5])
    assert [row['parameters']['name'] for row in rows[1:]] == ['Draft1_d1', 'Draft1_d2']
    assert all(row['parameters']['body'] == 'Body1' for row in rows[1:])
    assert volume(rows) == pytest.approx(24000 - 14000 * T + 8000 / 3 * T * T)
    assert volume(rows) == pytest.approx(22795.5701, abs=1e-3)
    assert any('exported as 3 steps' in text for text in model['warnings'])


@pytest.mark.parametrize('angles', [(5, 10), (10, 5)])
def test_two_sides_with_two_angles(fusion, angles):  # noqa: F811
    # One wedge above and one below, each 10 high: 24000 - 30 * 10 * 10 (tan 5 + tan 10) / 2. Which
    # angle is the upper one is read from the faces.
    _, rows = draft(walls(only=('x1',)), walls(1, 2, 5, 1, ('x1',)) + walls(0, 1, -10, 1, ('x1',)), angles,
                    plane=neutral(1))
    assert [row['parameters']['angle'] for row in rows[1:]] == pytest.approx([5, -10])
    assert volume(rows) == pytest.approx(24000 - 1500 * (T + math.tan(math.radians(10))))
    assert volume(rows) == pytest.approx(23604.2765, abs=1e-3)


@pytest.mark.parametrize('was', [3, -3, 8])
def test_a_side_that_leaned_already_ends_at_the_angle(was):
    before, made = walls(lean=was, only=('x1',)), walls(lean=5, only=('x1',))
    model, (row,) = draft(before, made)
    step = row['parameters']
    lean = math.radians(was)
    assert step['angle'] == pytest.approx(5 - was)
    assert step['pull'] == pytest.approx([-math.sin(lean), 0, math.cos(lean)])
    point, normal = solid_draft(((40, 0, 0), (math.cos(lean), 0, math.sin(lean))), step)
    assert normal == pytest.approx((math.cos(math.radians(5)), 0, math.sin(math.radians(5))))
    assert dot(minus((40, 0, 0), point), normal) == pytest.approx(0, abs=1e-9)
    assert any('leaned already' in text for text in model['warnings'])


@pytest.mark.parametrize('was', [-3, 3, 12])
def test_a_side_that_leaned_already_turns_by_the_angle(was):
    """As Fusion does it: 3 degrees outward and a draft of 5 degrees leave 2 degrees inward."""
    definition = obj('AngleExtentDefinition', angle=NS(value=math.radians(5), expression='lean'))
    model, (row,) = draft(walls(lean=was, only=('x1',)), walls(lean=was + 5, only=('x1',)), draftDefinition=definition)
    assert row['parameters']['angle'] == pytest.approx(5)
    assert row['formulas'] == {'parameters.angle': 'lean'}
    assert not any('leaned already' in text for text in model['warnings'])


def test_sides_that_lean_differently_take_a_step_each():
    before = walls(lean=3, only=('x1',)) + walls(only=('y1',))
    _, rows = draft(before, walls(lean=5, only=('x1', 'y1')))
    assert [row['parameters']['angle'] for row in rows] == pytest.approx([2, 5])


def test_faces_that_turn_opposite_ways_take_a_step_each():
    _, rows = draft(walls(only=('x1', 'y1')), walls(lean=5, only=('x1',)) + walls(lean=-5, only=('y1',)))
    assert [row['parameters']['angle'] for row in rows] == pytest.approx([5, -5])


# Parting lines.

def test_a_slanted_parting_line(fusion):  # noqa: F811
    """The line runs from (40, 0, 5) to (40, 30, 15) across the side x = 40."""
    along, up = unit((0, 3, 1)), unit((0, -1, 3))
    made, normals = [], []
    for way, end in ((1, 2.0), (-1, 0.0)):
        turn = way * math.asin(math.sin(math.radians(5)) / up[2])
        n = tuple(a * math.cos(turn) + b * math.sin(turn) for a, b in zip((1, 0, 0), up))
        normals.append(n)

        def corner(y, z, n=n):
            return (4 - ((y - 0) * n[1] + (z - .5) * n[2]) / n[0], y, z)
        made.append(flat([(4, 0, .5), (4, 3, 1.5), corner(3, end), corner(0, end)], (2, 1.5, 1)))
    _, rows = draft(walls(only=('x1',)), made, draftType=1)
    assert [row['kind'] for row in rows] == ['split_face', 'draft', 'draft'], rows
    cut = rows[0]['plane']
    assert abs(dot(cut['normal'], along)) < 1e-6
    for point in ((40, 0, 5), (40, 30, 15)):
        assert dot(minus(point, cut['origin']), cut['normal']) == pytest.approx(0, abs=1e-4)
    for row, n in zip(rows[1:], normals):
        assert solid_draft(BLOCK['x1'], row['parameters'])[1] == pytest.approx(n, abs=1e-6)
        assert abs(row['parameters']['angle']) == pytest.approx(5)


def test_a_parting_line_at_another_height_on_each_side(fusion):  # noqa: F811
    made = [face for side, at in (('x1', .5), ('y1', 1.5))
            for face in walls(at, 2, 5, at, (side,)) + walls(0, at, -5, at, (side,))]
    _, rows = draft(walls(only=('x1', 'y1')), made, draftType=1)
    assert [row['kind'] for row in rows] == ['split_face'] * 2 + ['draft'] * 4, rows
    assert [row['plane']['origin'][2] for row in rows[:2]] == pytest.approx([5, 15])


# Round faces.

def test_a_cylinder_becomes_a_cone():
    # The integral of pi (10 - tz)^2 from 0 to 20 = pi (2000 - 4000 t + 8000/3 t^2). Its apex would be
    # at 10 / t = 114.3005 mm.
    _, (row,) = draft([tube()], [tube(5)])
    step = row['parameters']
    assert step['angle'] == pytest.approx(5) and step['pull'] == [0, 0, 1]
    t = math.tan(math.radians(step['angle']))
    assert math.pi * (2000 - 4000 * t + 8000 / 3 * t * t) == pytest.approx(5247.8946, abs=1e-3)
    assert 10 / t == pytest.approx(114.3005, abs=1e-3)


@pytest.mark.parametrize('sense', [1, -1])
@pytest.mark.parametrize('was, lean, angle', [(0, 5, 5), (0, -5, -5), (3, 5, 2), (-3, 5, 8)])
def test_pins_and_holes_turn_by_the_difference(sense, was, lean, angle):
    _, (row,) = draft([tube(was, sense=sense)], [tube(lean, sense=sense)])
    assert row['kind'] == 'draft', row.get('reason')
    assert row['parameters']['angle'] == pytest.approx(angle)


def test_a_cylinder_on_both_sides_of_a_plane(fusion):  # noqa: F811
    _, rows = draft([tube()], [tube(5, 1, 2, 1), tube(-5, 0, 1, 1)], plane=neutral(1))
    assert [row['kind'] for row in rows] == ['split_face', 'draft', 'draft'], rows
    above, below = (row['parameters']['faces'][0] for row in rows[1:])
    assert above[2] > 10 > below[2]
    assert all(math.hypot(*point[:2]) == pytest.approx(10) for point in (above, below))


def rounded(lean=0.0):
    """The sides x = 40 and y = 30 with the corner between them rounded by 10 mm."""
    slope = 2 * math.tan(math.radians(lean))
    east = flat([(4, 0, 0), (4, 2, 0), (4 - slope, 2, 2), (4 - slope, 0, 2)], (2, 1.5, 1))
    north = flat([(3, 3, 0), (0, 3, 0), (0, 3 - slope, 2), (3, 3 - slope, 2)], (2, 1.5, 1))
    corner = tube(lean, middle=(3.0, 2.0), turn=(0, 90))
    for one, spot in ((east, (4, 2, 1)), (north, (3, 3, 1))):
        seam = an_edge([(spot[0], spot[1], 0), (spot[0], spot[1], 2)])
        seam.faces, seam.pointOnEdge = [one, corner], pt(*spot)
        one.edges.append(seam)
        corner.edges.append(seam)
    return [east, corner, north]


def test_tangent_faces_come_along():
    before = rounded()
    _, rows = draft(before, rounded(5), inputFaces=before[:1], isTangentChain=True)
    assert [row['kind'] for row in rows] == ['draft'], rows
    assert len(rows[0]['parameters']['faces']) == 3


def test_a_tangent_face_that_fusion_does_not_list_is_refused():
    before, made = rounded(), rounded(5)
    refused('tangent to the drafted ones', before, made[:2], inputFaces=before[:1], isTangentChain=True)


# Refusals.

def test_a_finished_face_off_its_calculated_surface_is_refused():
    refused('turn about its line', [tube()], [tube(5, grow=.01)])
    refused('not the angle of the feature', [tube()], [tube(4)])
    refused('is not what turning one of the drafted faces', walls(), walls(lean=5, hinge=.1))


def test_a_side_that_fusion_does_not_list_is_refused():
    refused('became 1', walls(only=('x1',)), walls(1, 2, 5, 1, ('x1',)), plane=neutral(1))


def test_sides_with_an_angle_of_another_step_are_refused():
    refused('not the angle of the feature', walls(only=('x1',)),
            walls(1, 2, 5, 1, ('x1',)) + walls(0, 1, -7, 1, ('x1',)), plane=neutral(1))


def test_a_cylinder_across_the_pull_is_refused():
    face = tube()
    face.geometry.axis = pt(1, 0, 0)
    refused("doesn't run along the pull direction", [face], [tube(5)])


def test_a_face_split_needs_the_name_of_the_body(fusion):  # noqa: F811
    refused('no exported step names the body', walls(only=('x1',)),
            walls(1, 2, 5, 1, ('x1',)) + walls(0, 1, -5, 1, ('x1',)), plane=neutral(1), named=False)


def test_a_pattern_of_a_draft_with_two_sides_is_refused():
    ctx = NS(split_steps={'Draft1': "and a face split can't be repeated"})
    with pytest.raises(Unsupported, match="a face split can't be repeated"):
        features._seed_names([NS(name='Draft1')], ctx)


@pytest.mark.parametrize('was, lean', [(0, 5), (3, 5), (-20, 1), (5, -5)])
def test_the_turn_leaves_the_face_at_its_lean(was, lean):
    a, b = math.radians(was), math.radians(lean)
    turn, normal = draft_faces.turn_to([math.cos(a), 0, math.sin(a)], [-math.sin(a), 0, math.cos(a)], [0, 0, 1], b)
    assert math.degrees(turn) == pytest.approx(lean - was)
    assert normal == pytest.approx([math.cos(b), 0, math.sin(b)])


@pytest.mark.parametrize('second, texts', [('lean', ['lean', '-(lean)']), ('tilt', ['', ''])])
def test_two_equal_angles_follow_only_one_formula(fusion, second, texts):  # noqa: F811
    definition = obj('TwoSidesAngleExtentDefinition', angleOne=NS(value=math.radians(5), expression='lean'),
                     angleTwo=NS(value=math.radians(5), expression=second))
    _, rows = draft(walls(), walls(1, 2, 5, 1) + walls(0, 1, -5, 1), plane=neutral(1), draftDefinition=definition)
    assert [row['formulas'] for row in rows if row['kind'] == 'draft'] == [{'parameters.angle': t} for t in texts]


def test_a_side_that_leaned_already_keeps_its_number():
    definition = obj('AngleExtentDefinition', angle=NS(value=math.radians(5), expression='lean'))
    _, (row,) = draft(walls(lean=3, only=('x1',)), walls(lean=5, only=('x1',)), draftDefinition=definition)
    assert row['formulas'] == {'parameters.angle': ''}
