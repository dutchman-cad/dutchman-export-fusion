"""Fillets, chamfers, and shells whose picks Fusion doesn't give, proven from the bodies around them.

A prism runs along x, with its outline in y and z. Lengths are in cm, as in Fusion.
"""

import itertools
import math
import sys

import pytest

import fakes
from fakes import NS, obj, pt
from extract import extract_design, face_moves, unpicked_blend
from extract.features import Unsupported
from test_extract import box_design, validate
from test_face_moves import body, face, plane

BOX = [(0, 0), (3, 0), (3, 1), (0, 1)]           # corner 2 is at y = 3 on top, and corner 3 at y = 0
LEDGE = [(0, 0), (3, 0), (3, 1), (2.8, 1), (2.8, 1.5), (0, 1.5)]
STEP = [(0, 0), (3, 0), (3, 1), (2, 1), (2, 2), (0, 2)]  # corner 3 goes in


# Bodies

def edge(beside, at, ends, kind='Line3D', count=2):
    """An edge along `at`, which takes 0 to 1 and gives a point."""
    line = [at(i / (count - 1)) for i in range(count)]
    low, high = ([way(p[k] for p in line) for k in range(3)] for way in (min, max))
    return obj('BRepEdge', faces=beside, pointOnEdge=pt(*at(.4)), geometry=fakes.curve3d(kind),
               startVertex=ends[0], endVertex=ends[1], boundingBox=NS(minPoint=pt(*low), maxPoint=pt(*high)),
               evaluator=NS(getParameterExtents=lambda: (True, 0, 1),
                            getPointAtParameter=lambda t: (True, pt(*at(t))),
                            getStrokes=lambda a, b, tolerance: (True, [pt(*p) for p in line])))


def finish(made, edges):
    """Attach the edges to a body and its faces."""
    made.edges = edges
    for each in edges:
        for side in each.faces:
            side.edges.append(each)
        for vertex in (each.startVertex, each.endVertex):
            vertex.faces += [side for side in each.faces if not any(side is known for known in vertex.faces)]
    return made


class Lines:
    """Straight edges that share their vertices."""

    def __init__(self):
        self.vertices, self.edges = {}, []

    def vertex(self, point):
        key = tuple(round(v, 6) for v in point)
        return self.vertices.setdefault(key, NS(geometry=pt(*point), faces=[]))

    def add(self, one, other, a, b, at=None, count=2):
        straight = at is None
        at = at or (lambda t: [p + t * (q - p) for p, q in zip(a, b)])
        self.edges.append(edge([one, other], at, [self.vertex(a), self.vertex(b)],
                               'Line3D' if straight else 'Arc3D', count))


def cut(outline, corners, rounded=False):
    """An outline whose `corners` {number: (along the side before, along the side after)} are cut off,
    and its arcs {side: (center, radius, whether the corner sticks out)}. A rounded corner is square."""
    points, arcs = [], {}
    for i, p in enumerate(outline):
        if i not in corners:
            points.append(p)
            continue
        (a, b), before, after = corners[i], outline[i - 1], outline[(i + 1) % len(outline)]
        back, on = ([(q - o) / math.dist(end, p) for q, o in zip(end, p)] for end in (before, after))
        if rounded:
            arcs[len(points)] = ([o + a * (u + v) for o, u, v in zip(p, back, on)], a,
                                 on[0] * back[1] - on[1] * back[0] > 0)
        points += [tuple(o + a * u for o, u in zip(p, back)), tuple(o + b * v for o, v in zip(p, on))]
    return points, arcs


def prism(points, arcs=None, mirrored=False, name='Body1', length=4.0):
    arcs, turn = arcs or {}, -1 if mirrored else 1

    def at(x, p):
        return (x, turn * p[0], p[1])

    count, area, sides, lines = len(points), 0, [], Lines()
    for i, (a, b) in enumerate(zip(points, points[1:] + points[:1])):
        area += (a[0] * b[1] - b[0] * a[1]) / 2
        low = [min(v) for v in zip(at(0, a), at(0, b))]
        high = [max(v) for v in zip(at(length, a), at(length, b))]
        if i in arcs:
            center, radius, out = arcs[i]
            way = [(p + q) / 2 - c for p, q, c in zip(a, b, center)]
            way = [v / math.hypot(*way) for v in way]
            area += (1 if out else -1) * radius ** 2 * (math.pi / 4 - .5)
            normal = way if out else [-v for v in way]
            sides.append(face(i + 2, 'Cylinder', at(length / 2, [c + radius * v for c, v in zip(center, way)]),
                              at(0, normal), radius * math.pi / 2 * length, low, high,
                              dict(origin=at(0, center), axis=(1, 0, 0), radius=radius)))
        else:
            size = math.dist(a, b)
            normal, middle = at(0, [(b[1] - a[1]) / size, (a[0] - b[0]) / size]), [(p + q) / 2 for p, q in zip(a, b)]
            sides.append(face(i + 2, 'Plane', at(length / 2, middle), normal, size * length, low, high,
                              dict(origin=at(0, a), normal=normal)))
    low, high = ([way(v) for v in zip(*(at(0, p) for p in points))] for way in (min, max))
    caps = [plane(0, 0, 0, -1, low, high, area), plane(1, 0, length, 1, low, high, area)]
    for i, side in enumerate(sides):
        a, b = points[i], points[(i + 1) % count]
        lines.add(sides[i - 1], side, at(0, a), at(length, a))
        for cap, x in zip(caps, (0, length)):
            arc = None
            if i in arcs:
                center, radius, _ = arcs[i]

                def arc(t, x=x, a=a, b=b, center=center, radius=radius):
                    way = [(1 - t) * p + t * q - c for p, q, c in zip(a, b, center)]
                    return at(x, [c + radius * v / math.hypot(*way) for c, v in zip(center, way)])
            lines.add(cap, side, at(x, a), at(x, b), arc, 60 if i in arcs else 2)
    return finish(body(caps + sides, [], area * length, name), lines.edges)


def ring(beside, radius, z):
    vertex = NS(geometry=pt(radius, 0, z), faces=[])
    return edge(beside, lambda t: (radius * math.cos(2 * math.pi * t), radius * math.sin(2 * math.pi * t), z),
                [vertex, vertex], 'Circle3D', 400)


def disk(rim=None, size=.2):
    """A disk of radius 1 and height 1, with the edge of its top as it is, a `Cone`, or a `Torus`."""
    top, wall = (1, 1) if rim is None else (1 - size, 1 - size)
    slant = math.sqrt(.5)
    faces = [plane(0, 2, 0, -1, (-1, -1, 0), (1, 1, 0), math.pi),
             plane(1, 2, 1, 1, (-top, -top, 1), (top, top, 1), math.pi * top ** 2),
             face(2, 'Cylinder', (1, 0, wall / 2), (1, 0, 0), 2 * math.pi * wall, (-1, -1, 0), (1, 1, wall),
                  dict(origin=(0, 0, 0), axis=(0, 0, 1), radius=1))]
    edges = [ring([faces[0], faces[2]], 1, 0)]
    if rim is None:
        edges.append(ring([faces[1], faces[2]], 1, 1))
    else:
        out = 1 - size / 2 if rim == 'Cone' else top + size * slant
        shape = (dict(origin=(0, 0, 0), axis=(0, 0, 1)) if rim == 'Cone' else
                 dict(origin=(0, 0, wall), axis=(0, 0, 1), majorRadius=top, minorRadius=size))
        faces.append(face(3, rim, (out, 0, out), (slant, 0, slant), 1.5, (-1, -1, wall), (1, 1, 1), shape))
        edges += [ring([faces[1], faces[3]], top, 1), ring([faces[2], faces[3]], 1, wall)]
    return finish(body(faces, [], 3), edges)


def corner(radius=0.0, chamfered=False):
    """The 4 x 3 x 1 block, with the three edges at its far corner rounded, or chamfered as Fusion does by
    default."""
    size, lines = (4, 3, 1), Lines()
    planes = {(axis, end): plane(2 * axis + end, axis, size[axis] * end, 1 if end else -1, (0, 0, 0), size,
                                 size[axis - 1] * size[axis - 2]) for axis in range(3) for end in (0, 1)}
    faces = list(planes.values())
    inner = [v - radius for v in size]
    if radius:
        slant = math.sqrt(1 / 3)
        out = [v + radius * (1 / 3 if chamfered else slant) for v in inner]
        ball = face(9, 'Plane' if chamfered else 'Sphere', out, (slant,) * 3, .1, inner, size,
                    dict(origin=tuple(out), normal=(slant,) * 3) if chamfered else dict(origin=tuple(inner), radius=radius))
        faces.append(ball)
    for axis in range(3):
        one, other = [k for k in range(3) if k != axis]
        for a, b in itertools.product((0, 1), repeat=2):
            start = [0, 0, 0]
            start[one], start[other] = a * size[one], b * size[other]
            end = list(start)
            end[axis] = size[axis] - (radius if a + b else 0)
            if not radius or a + b < 2:
                lines.add(planes[one, a], planes[other, b], start, end)
                continue
            origin, slant = list(inner), math.sqrt(.5)
            origin[axis] = 0
            normal = [slant] * 3
            normal[axis] = 0
            middle = [o + radius * (n and .5 if chamfered else n) for o, n in zip(origin, normal)]
            middle[axis] = inner[axis] / 2
            direction = [0, 0, 0]
            direction[axis] = 1
            tube = face(6 + axis, 'Plane' if chamfered else 'Cylinder', middle, normal, 1, origin, end,
                        dict(origin=tuple(middle), normal=tuple(normal)) if chamfered else
                        dict(origin=tuple(origin), axis=tuple(direction), radius=radius))
            faces.append(tube)
            borders = []
            for flat, across in ((one, other), (other, one)):
                p, q = list(start), list(end)
                p[across], q[across] = inner[across], inner[across]
                lines.add(tube, planes[flat, 1], p, q)
                borders.append((p, q))
            lines.add(tube, planes[axis, 0], borders[0][0], borders[1][0])
            lines.add(tube, ball, borders[0][1], borders[1][1])
    return finish(body(faces, [], 12), lines.edges)


SIZE = (4, 3, 1)


def hollow(inside=0.0, outside=0.0, opened=(), name='Body1', x=0.0):
    """The 4 x 3 x 1 block with walls inside and outside its faces, except at the `opened` ones."""
    outer = [[-outside] * 3, [v + outside for v in SIZE]]
    cavity = [[inside] * 3, [v - inside for v in SIZE]]
    for axis, end in opened:
        outer[end][axis] = cavity[end][axis] = SIZE[axis] * end
    for box in (outer, cavity):
        for side in box:
            side[0] += x

    def area(box, axis):
        return math.prod(box[1][k] - box[0][k] for k in range(3) if k != axis)

    faces, whole = [], not (inside or outside)
    for axis, end in itertools.product(range(3), (0, 1)):
        way = 1 if end else -1
        gone = area(cavity, axis) if (axis, end) in opened else 0
        faces.append(plane(len(faces), axis, outer[end][axis], way, *outer, area(outer, axis) - gone))
        if not whole and (axis, end) not in opened:
            faces.append(plane(len(faces), axis, cavity[end][axis], -way, *cavity, area(cavity, axis)))
    volume = math.prod(b - a for a, b in zip(*outer)) - (0 if whole else math.prod(b - a for a, b in zip(*cavity)))
    return finish(body(faces, [], volume, name), [])


# Steps

class Lost(NS):
    """An edge set that refuses its edges, as Fusion does in some linked designs."""

    @property
    def edges(self):
        raise RuntimeError('2 : InternalValidationError : res')


def equal(size):
    return obj('EqualDistanceChamferEdgeSet', distance=fakes.param(size), edges=[])


def radius(size):
    return obj('ConstantRadiusFilletEdgeSet', radius=fakes.param(size), edges=[])


def chamfer(*sets, **attrs):
    return obj('ChamferFeature', edgeSets=list(sets), **attrs)


def fillet(*sets, **attrs):
    return obj('FilletFeature', edgeSets=list(sets), **attrs)


def shell(inside=0.0, outside=0.0, picks=()):
    return obj('ShellFeature', insideThickness=fakes.param(inside), outsideThickness=fakes.param(outside),
               inputEntities=list(picks))


def run(feature, before, after):
    """The box design with the step as its third item, on bodies `before` and `after` it."""
    design, _ = box_design([fakes.timeline_object(feature, 'Step1')])
    design.timeline._items[1].entity.bodies = [NS(name='Body1')]

    class Component:
        name, entityToken = 'Block', 'block'

        @property
        def bRepBodies(self):
            marker = design.timeline.markerPosition  # the extrude at index 1 makes the body
            found = after if marker > 2 else before
            return [] if marker < 2 else found if isinstance(found, list) else [found]

    design.allComponents = [Component()]
    model = extract_design(fakes.fake_app(), design)
    assert design.timeline.markerPosition == 3
    validate(model)
    return model


def steps(feature, before, after):
    model = run(feature, before, after)
    rows = model['timeline'][2:]
    assert all(row['kind'] != 'unsupported' for row in rows), rows
    assert any('Step1' in note and 'worked out from the shape' in note for note in model['warnings'])
    return rows


def refusal(feature, before, after):
    row, = run(feature, before, after)['timeline'][2:]
    assert row['kind'] == 'unsupported', row
    return row['reason']


# Chamfer

@pytest.mark.parametrize('mirrored, y', [(False, 30), (True, -30)])
@pytest.mark.parametrize('sets', [
    [equal(.2)], [Lost(objectType='EqualDistanceChamferEdgeSet', entityToken='lost', distance=fakes.param(.2))], []])
def test_a_chamfer_is_found_from_its_flat(sets, mirrored, y):
    before = prism(BOX, mirrored=mirrored)
    row, = steps(chamfer(*sets), before, prism(*cut(BOX, {2: (.2, .2)}), mirrored=mirrored))
    assert row == {'id': 't3', 'name': 'Step1', 'kind': 'chamfer', 'suppressed': False,
                   'distance_mm': pytest.approx(2), 'edges': [[20, y, 10]],
                   'other_points': [{'point': [20, y, 10], 'instead': [12, y, 10]}]}


def test_a_chamfer_of_a_round_edge_is_found_from_its_cone():
    row, = steps(chamfer(equal(.2)), disk(), disk('Cone'))
    assert (row['kind'], row['distance_mm']) == ('chamfer', pytest.approx(2))
    assert row['edges'] == [pytest.approx([-10, 0, 10])]


def test_two_chamfers_of_different_size_are_one_step_each():
    first, second = steps(chamfer(equal(.2), equal(.3)), prism(BOX), prism(*cut(BOX, {2: (.2, .2), 3: (.3, .3)})))
    assert (first['name'], first['distance_mm'], first['edges']) == ('Step1', pytest.approx(2), [[20, 30, 10]])
    assert (second['name'], second['distance_mm'], second['edges']) == ('Step1_2', pytest.approx(3), [[20, 0, 10]])


def two_distances(first, second):
    return obj('TwoDistancesChamferEdgeSet', distanceOne=fakes.param(first), distanceTwo=fakes.param(second), edges=[])


@pytest.mark.parametrize('sets, fields', [
    # The wall loses 1 mm and the top 3 mm. SolidCraft puts the first distance on the top unless flipped.
    ([two_distances(.1, .3)], {'distance_mm': 1, 'distance2_mm': 3, 'reference_flip': True}),
    ([two_distances(.3, .1)], {'distance_mm': 3, 'distance2_mm': 1, 'reference_flip': False}),
    ([], {'distance_mm': 3, 'distance2_mm': 1, 'reference_flip': False}),
    ([obj('DistanceAndAngleChamferEdgeSet', distance=fakes.param(.1), angle=fakes.param(math.atan2(.3, .1)), edges=[])],
     {'distance_mm': 1, 'angle_deg': math.degrees(math.atan2(.3, .1)), 'reference_flip': True}),
])
@pytest.mark.parametrize('mirrored', [False, True])
def test_each_side_of_an_uneven_chamfer_keeps_its_distance(sets, fields, mirrored):
    row, = steps(chamfer(*sets), prism(BOX, mirrored=mirrored),
                 prism(*cut(BOX, {2: (.1, .3)}), mirrored=mirrored))
    assert {key: row[key] for key in fields} == {key: value if isinstance(value, bool) else pytest.approx(value)
                                                 for key, value in fields.items()}


def test_a_chamfer_of_an_earlier_step_is_not_taken_for_a_new_one():
    row, = steps(chamfer(equal(.2)), prism(*cut(BOX, {3: (.2, .2)})), prism(*cut(BOX, {2: (.2, .2), 3: (.2, .2)})))
    assert row['edges'] == [[20, 30, 10]]


def test_a_chamfer_that_uses_up_a_face_has_two_answers():
    # The ledge is gone, so the edge on either side of it could have been picked.
    after = [(0, 0), (3, 0), (3, .8), (2.8, 1), (2.8, 1.5), (0, 1.5)]
    assert 'different picks could have made the new faces' in refusal(chamfer(equal(.2)), prism(LEDGE), prism(after))


@pytest.mark.parametrize('feature, reason', [
    (chamfer(equal(.25)), 'Fusion states other sizes'),
    (chamfer(two_distances(.2, .3)), 'Fusion states other sizes'),
    (chamfer(equal(.2), equal(.4)), "no new face shows the chamfer set 2"),
    (fillet(radius(.2)), 'no new face shows a fillet along it'),
])
def test_a_flat_that_fusions_sizes_do_not_fit_is_refused(feature, reason):
    assert reason in refusal(feature, prism(BOX), prism(*cut(BOX, {2: (.2, .2)})))


def test_a_step_that_changed_nothing_is_refused():
    reason = refusal(chamfer(equal(.2)), prism(BOX), prism(BOX))
    assert 'Fusion gave none' in reason and 'is gone after it' in reason


def test_a_new_face_that_no_edge_explains_is_refused():
    # Corner 3 moved: its two faces are on other surfaces now.
    assert 'is gone after it or changed its surface' in refusal(
        chamfer(equal(.2)), prism(BOX), prism(*cut([(0, 0), (3, 0), (3, 1), (0, .9)], {2: (.2, .2)})))


def test_a_new_face_that_fusion_does_not_list_is_refused():
    after = prism(*cut(BOX, {2: (.2, .2)}))
    for each in after.faces:
        each.body = after
    flat = after.faces[4]
    assert "isn't among the faces Fusion lists" in refusal(
        chamfer(equal(.2), faces=[after.faces[0]]), prism(BOX), after)
    row, = steps(chamfer(equal(.2), faces=[flat]), prism(BOX), after)
    assert row['kind'] == 'chamfer'


# Fillet

@pytest.mark.parametrize('sets', [[radius(.2)], []])
@pytest.mark.parametrize('mirrored, y', [(False, 30), (True, -30)])
def test_a_fillet_is_found_from_its_round(sets, mirrored, y):
    row, = steps(fillet(*sets), prism(BOX, mirrored=mirrored),
                 prism(*cut(BOX, {2: (.2, .2)}, rounded=True), mirrored=mirrored))
    assert row == {'id': 't3', 'name': 'Step1', 'kind': 'fillet', 'suppressed': False, 'tangent_chain': False,
                   'edge_sets': [{'radius_mm': pytest.approx(2), 'edges': [{'point': [20, y, 10]}]}],
                   'other_points': [{'point': [20, y, 10], 'instead': [12, y, 10]}]}


def rule(size, constant=True):
    return obj('FilletFeature', filletFeatureType=1, edgeSets=[], ruleFilletSettings=NS(
        isConstantRadius=constant, topologyType=0, ruleType=0, facesOrFeatures=[], radius=fakes.param(size)))


def test_a_rule_fillet_that_lost_its_faces():
    after = prism(*cut(BOX, {2: (.2, .2)}, rounded=True))
    row, = steps(rule(.2), prism(BOX), after)
    assert row['edge_sets'] == [{'radius_mm': pytest.approx(2), 'edges': [{'point': [20, 30, 10]}]}]
    assert 'Fusion states 3' in refusal(rule(.3), prism(BOX), after)
    assert 'around the step' not in refusal(rule(.2, constant=False), prism(BOX), after)


def test_two_radii_of_one_fillet_stay_one_step():
    row, = steps(fillet(radius(.2), radius(.3)), prism(BOX),
                 prism(*cut(BOX, {2: (.2, .2), 3: (.3, .3)}, rounded=True)))
    assert [(each['radius_mm'], each['edges']) for each in row['edge_sets']] == [
        (pytest.approx(2), [{'point': [20, 30, 10]}]), (pytest.approx(3), [{'point': [20, 0, 10]}])]
    # Both edges stick out, so the one other way is a step for each radius.
    way, = row['other_ways']
    assert [step['name'] for step in way['steps']] == ['Step1_s1', 'Step1_s2']


def test_a_fillet_of_edges_that_go_in_and_stick_out_has_another_way():
    row, = steps(fillet(radius(.2)), prism(STEP), prism(*cut(STEP, {2: (.2, .2), 3: (.2, .2)}, rounded=True)))
    assert len(row['edge_sets'][0]['edges']) == 2
    way, = row['other_ways']
    assert [(step['name'], step['edge_sets'][0]['edges']) for step in way['steps']] == [
        ('Step1_concave', [{'point': [20, 20, 10]}]), ('Step1_convex', [{'point': [20, 30, 10]}])]


def test_a_fillet_of_an_edge_that_goes_in():
    row, = steps(fillet(radius(.2)), prism(STEP), prism(*cut(STEP, {3: (.2, .2)}, rounded=True)))
    assert row['edge_sets'][0]['edges'] == [{'point': [20, 20, 10]}]


def test_a_fillet_of_a_round_edge_is_found_from_its_torus():
    row, = steps(fillet(radius(.2)), disk(), disk('Torus'))
    own, = row['edge_sets']
    assert own['radius_mm'] == pytest.approx(2)
    assert own['edges'] == [{'point': pytest.approx([-10, 0, 10])}]


def test_the_corner_where_three_rounds_meet():
    row, = steps(fillet(radius(.2)), corner(), corner(.2))
    own, = row['edge_sets']
    assert sorted(each['point'] for each in own['edges']) == [[20, 30, 10], [40, 15, 10], [40, 30, 5]]


MITERED = [[20, 30, 10], [40, 15, 10], [40, 30, 5]]


def test_the_flat_where_three_chamfers_meet_is_cut_off_first():
    # The flat x + y + z = 2d of a corner at (40, 30, 10) mm, for a distance of 2 mm.
    model = run(chamfer(equal(.2)), corner(), corner(.2, chamfered=True))
    row, = model['timeline'][2:]
    assert (row['kind'], row['body'], row['distance_mm']) == ('chamfer', 'Body1', pytest.approx(2))
    assert row['flat_corners'] == [pytest.approx([40, 30, 10])]
    assert sorted(row['edges']) == [pytest.approx([18, 30, 10]), pytest.approx([40, 13, 10]), pytest.approx([40, 30, 3])]
    way, = row['other_ways']
    assert way['if_shape_differs'] is True and 'chamfered edges meet' in way['note']
    assert sorted(way['steps'][0]['edges']) == MITERED
    assert not any('chamfered edges meet' in text for text in model['warnings'])


def test_a_flat_that_stands_somewhere_else_has_a_note():
    after = corner(.2, chamfered=True)
    flat = next(face for face in after.faces if face.tempId == 9)
    for at in (flat.pointOnFace, flat.geometry.origin):
        at.x -= .02
    model = run(chamfer(equal(.2)), corner(), after)
    row, = model['timeline'][2:]
    assert (row['kind'], sorted(row['edges'])) == ('chamfer', MITERED)
    assert 'flat_corners' not in row and 'other_ways' not in row
    assert sum('chamfered edges meet' in text for text in model['warnings']) == 1


def test_a_corner_of_another_kind_is_refused():
    assert 'their corner is the plain kind' in refusal(
        fillet(radius(.2), isRollingBallCorner=False, setbackVertices=[]), corner(), corner(.2))


def test_a_corner_without_the_rounds_beside_it_is_refused():
    after = corner(.2)
    ball = after.faces[6]
    assert ball.geometry.objectType.endswith('Sphere')
    for each in ball.edges[1:]:
        each.faces[1] = after.faces[0]
    ball.edges = ball.edges[:1]
    assert "isn't the fillet of an edge that is gone" in refusal(fillet(radius(.2)), corner(), after)


def test_a_round_of_an_earlier_step_is_not_taken_for_a_new_one():
    row, = steps(fillet(radius(.2)), prism(*cut(BOX, {3: (.2, .2)}, rounded=True)),
                 prism(*cut(BOX, {2: (.2, .2), 3: (.2, .2)}, rounded=True)))
    assert row['edge_sets'][0]['edges'] == [{'point': [20, 30, 10]}]


def test_a_fillet_that_uses_up_a_face_has_two_answers():
    after = cut(LEDGE, {2: (.2, .2)}, rounded=True)
    points = after[0][:4] + after[0][5:]  # the round ends where the ledge did
    assert 'different picks could have made the new faces' in refusal(
        fillet(radius(.2)), prism(LEDGE), prism(points, after[1]))


def test_another_radius_than_the_stated_one_is_refused():
    assert 'has a radius of 2 mm, and Fusion states 3' in refusal(
        fillet(radius(.3)), prism(BOX), prism(*cut(BOX, {2: (.2, .2)}, rounded=True)))


def test_a_rolling_ball_face_takes_the_stated_radius(monkeypatch):
    core = NS(Point3D=NS(create=pt))
    monkeypatch.setitem(sys.modules, 'adsk', NS(core=core))
    monkeypatch.setitem(sys.modules, 'adsk.core', core)

    def way(p):
        out = (p.y - 2.8, p.z - .8)
        return [v / math.hypot(*out) for v in out]

    live = NS(evaluator=NS(  # the round of radius 0.2 at corner 2, as if it were freeform
        getParameterAtPoint=lambda p: (True, p), isParameterOnFace=lambda p: True,
        getPointAtParameter=lambda p: (True, pt(p.x, 2.8 + .2 * way(p)[0], .8 + .2 * way(p)[1])),
        getNormalAtPoint=lambda p: (True, pt(0, *way(p)))))
    wall, top = (face_moves.body_shape(prism(BOX)).faces[i] for i in (3, 4))
    points = [[x, 3, 1] for x in (1, 2, 3)]
    assert unpicked_blend._rolled_size(live, wall, top, points, [.3, .2]) == .2
    assert unpicked_blend._rolled_size(live, wall, top, points, [.3]) is None
    assert unpicked_blend._rolled_size(live, wall, top, points, None) is None


# Shell

TOP, RIGHT, LEFT = (2, 1), (0, 1), (0, 0)
MIDDLES = {TOP: [20, 15, 10], RIGHT: [40, 15, 5], LEFT: [0, 15, 5]}


@pytest.mark.parametrize('opened', [(TOP,), (RIGHT,), (LEFT,), (RIGHT, TOP)])
@pytest.mark.parametrize('inside, outside, direction, thickness', [
    (.1, 0, 'inside', 1), (0, .1, 'outside', 1), (.1, .1, 'both', 2)])
def test_the_opened_faces_of_a_shell_have_no_wall(opened, inside, outside, direction, thickness):
    row, = steps(shell(inside, outside), hollow(), hollow(inside, outside, opened))
    assert (row['kind'], row['direction'], row['thickness_mm']) == ('shell', direction, pytest.approx(thickness))
    assert row['faces'] == [MIDDLES[each] for each in opened]
    assert 'body' not in row


@pytest.mark.parametrize('inside, outside', [(.1, 0), (0, .1), (.1, .1)])
@pytest.mark.parametrize('picks', [[], [obj('BRepBody', name='Body1')]])
def test_a_closed_hollow_body_opens_no_face_and_names_its_body(inside, outside, picks):
    row, = steps(shell(inside, outside, picks), hollow(), hollow(inside, outside))
    assert (row['faces'], row['body']) == ([], 'Body1')


def test_a_hollow_body_of_an_earlier_step_stays_out():
    other = [hollow(.1, 0, (TOP,), 'Body2', x=10) for _ in range(2)]
    row, = steps(shell(.1), [hollow(), other[0]], [hollow(.1, 0, (TOP,)), other[1]])
    assert (row['body'], row['faces']) == ('Body1', [[20, 15, 10]])


def test_walls_of_another_thickness_are_refused():
    assert "no wall of the step's thickness" in refusal(shell(.15), hollow(), hollow(.1, 0, (TOP,)))


def smooth_top():
    """The block, with a side that turns up at its top edge, so that it runs smoothly into the top."""
    block = hollow()
    side, top = block.faces[1], block.faces[5]
    side.evaluator = NS(getNormalAtPoint=lambda at: (True, pt(0, 0, 1) if at.z == 1 else pt(1, 0, 0)))
    block.edges = [NS(faces=[top, side], pointOnEdge=pt(4, 1.5, 1))]
    return block


def test_an_opened_face_that_runs_smoothly_into_its_neighbor_is_refused():
    for opened in ((TOP,), (RIGHT,)):
        assert 'an opened face runs smoothly into a face that stays' in refusal(
            shell(.1), smooth_top(), hollow(.1, 0, opened))
    for opened in ((LEFT,), (RIGHT, TOP)):
        row, = steps(shell(.1), smooth_top(), hollow(.1, 0, opened))
        assert row['faces'] == [MIDDLES[each] for each in opened]


def test_a_shell_that_changed_nothing_is_refused():
    assert 'differs after it' in refusal(shell(.1), hollow(), hollow())


def test_two_faces_on_one_surface_do_not_show_which_was_opened():
    before = hollow()
    before.faces[5:] = [plane(5, 2, 1, 1, (0, 0, 1), (2, 3, 1), 6), plane(6, 2, 1, 1, (2, 0, 1), (4, 3, 1), 6)]
    assert "are on one surface, so it isn't known" in refusal(shell(.1, .1), before, hollow(.1, .1, (TOP,)))


# Every kind

@pytest.mark.parametrize('reader, feature', [
    (unpicked_blend.extract_chamfer, chamfer(equal(.2))), (unpicked_blend.extract_fillet, fillet(radius(.2))),
    (unpicked_blend.extract_shell, shell(.1))])
def test_in_a_linked_design_it_is_refused(reader, feature):
    with pytest.raises(Unsupported, match="timeline isn't rolled"):
        reader(feature, 't3', 'Step1', False, NS(read_only=True))


def test_a_suppressed_step_keeps_its_own_reason():
    with pytest.raises(Unsupported) as why:
        unpicked_blend.extract_chamfer(chamfer(equal(.2)), 't3', 'Step1', True, NS())
    assert 'around the step' not in str(why.value)


def test_other_parts_rounds_keep_the_known_radius_and_first_refusal(monkeypatch):
    from extract import features
    before = unpicked_blend._bodies(NS(bRepBodies=[prism(BOX)]), True, True)
    after = prism(*cut(BOX, {2: (.2, .2)}, rounded=True))
    text = "the edges it rounds on this part can't be worked out: the faces of Body1 after it don't prove them"

    asked = []

    def refused(entry, bodies, ctx, trying=True):
        entry.pop('_derived')
        asked.append(trying)
        raise Unsupported(text)

    monkeypatch.setattr(features, '_settle_rounding', refused)
    for trying, size in [(False, .2), (True, .3), (True, .2)]:
        entry = dict(id='t3', name='Step1', kind='fillet', suppressed=False,
                     _derived=(size, [], 0), _round_before=before)
        ctx = NS(tries=lambda name, why: trying)
        if not trying or size != .2:
            with pytest.raises(Unsupported, match="don't prove them"):
                features.settle_rounding(entry, [after], ctx)
        else:
            features.settle_rounding(entry, [after], ctx)
            assert entry['edge_sets'] == [{'radius_mm': 2, 'edges': [{'point': [20, 30, 10]}]}]
    # Where the new rounds give no reading, the edges that are gone get their own attempt as before.
    assert asked == [False, False, True, False]


def test_other_parts_untouched_body_has_no_rounding():
    from extract import features
    before = unpicked_blend._bodies(NS(bRepBodies=[prism(BOX)]), True, True)
    with pytest.raises(features.NothingHere):
        unpicked_blend.other_part_rounds(before, [prism(BOX)], .2)


def test_other_part_tangent_chain_choices_start_with_one_edge(monkeypatch):
    picks = [NS(new=[0], size=.2, edge=NS(samples=[[n, 0, 0]] * 5)) for n in (1, 2)]
    shape = NS()
    monkeypatch.setattr(unpicked_blend, '_bodies', lambda *args: {'Body1': shape})
    monkeypatch.setattr(unpicked_blend, '_picked_edges', lambda *args: (picks, False))
    monkeypatch.setattr(unpicked_blend, '_check_away', lambda *args: None)
    row, ways = unpicked_blend.other_part_rounds({'Body1': shape}, [], .2)
    assert row['tangent_chain'] is True
    assert len(row['edge_sets'][0]['edges']) == 1
    assert [len(way[0][1][0]['edges']) for way in ways] == [1, 2]


def test_second_parts_two_distance_chamfer_uses_finished_flat():
    from extract.common import Context
    feature = chamfer(obj('TwoDistancesChamferEdgeSet',
                          distanceOne=fakes.param(.2), distanceTwo=fakes.param(.4), edges=[]))
    before, after = prism(BOX), prism(*cut(BOX, {2: (.2, .4)}))
    ctx = Context()
    ctx.starts = NS(component=NS(bRepBodies=[before]))
    entry = unpicked_blend._start(feature, 't', 'Step1', ctx, 'chamfer')
    state = entry.pop('_lost_picks')
    state.said = "the edges it cuts on this part can't be worked out: only a plain constant radius or equal distance can be"
    state.component.bRepBodies = [after]
    unpicked_blend.settle(entry, state, feature, ctx)
    assert entry['distance_mm'] == pytest.approx(2)
    assert entry['distance2_mm'] == pytest.approx(4)


def test_second_parts_unresolved_chamfer_side_is_trial_only():
    from extract.common import Context
    pick = NS(high=None, size=(.2, .4), at=(0, 0, 0))
    stated = [('TwoDistancesChamferEdgeSet', .2, .4)]
    ctx = Context()
    with pytest.raises(Unsupported, match="neither face"):
        unpicked_blend._chamfer_fields(pick, stated, (ctx, 'Step1'))
    ctx.trying = True
    _, fields = unpicked_blend._chamfer_fields(pick, stated, (ctx, 'Step1'))
    assert pick.try_sides
    assert fields['distance2_mm'] == pytest.approx(4)
