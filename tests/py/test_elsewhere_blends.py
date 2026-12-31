"""A shared blend lists only the block's edges, leaving the plate's to its result faces."""

import math

import pytest

from extract import face_moves, features, shared_blends, unpicked_blend
from extract.common import Context
from fakes import NS, pt
from test_fillet_faces import evaluator, xyz
from test_start_shape import exported, fusion, kinds, rounding, two_parts  # noqa: F401
from test_unpicked_blend import BOX, LEDGE, corner, cut, disk, edge, finish, prism, ring


def split_blend(made, kind, side):
    """Split a longitudinal round or flat into two faces at x = 2 cm."""
    old = next(face for face in made.faces if (
        face.geometry.objectType.endswith('Cylinder') if kind == 'fillet' else
        face.geometry.objectType.endswith('Plane') and abs(face.pointOnFace.y - side) < .2
        and abs(face.evaluator.getNormalAtPoint(face.pointOnFace)[1].z - math.sqrt(.5)) < 1e-6)
        and (face.pointOnFace.y > 1 if side else face.pointOnFace.y < 1))
    halves = []
    for n, (low, high) in enumerate(((0, 2), (2, 4))):
        half = NS(**vars(old))
        half.tempId = max(face.tempId for face in made.faces) + n + 1
        half.area = old.area / 2
        half.pointOnFace = pt((low + high) / 2, old.pointOnFace.y, old.pointOnFace.z)
        half.boundingBox = NS(minPoint=pt(low, old.boundingBox.minPoint.y, old.boundingBox.minPoint.z),
                              maxPoint=pt(high, old.boundingBox.maxPoint.y, old.boundingBox.maxPoint.z))
        halves.append(half)
    borders, cap = [], None
    for border in made.edges:
        if old not in border.faces:
            borders.append(border)
            continue
        other = next(face for face in border.faces if face is not old)
        at = lambda t, border=border: xyz(border.evaluator.getPointAtParameter(t)[1])
        if abs(border.startVertex.geometry.x - border.endVertex.geometry.x) > 1:
            for n, half in enumerate(halves):
                along = lambda t, n=n, at=at: at((n + t) / 2)
                borders.append(edge([half, other], along,
                                    [NS(geometry=pt(*along(t)), faces=[]) for t in (0, 1)]))
        else:
            half = halves[0 if border.pointOnEdge.x == 0 else 1]
            borders.append(edge([half, other], at,
                                [NS(geometry=pt(*at(t)), faces=[]) for t in (0, 1)], count=60))
            cap = at
    across = lambda t: (2, *cap(t)[1:])
    borders.append(edge(halves, across, [NS(geometry=pt(*across(t)), faces=[]) for t in (0, 1)], count=60))
    made.faces = [face for face in made.faces if face is not old] + halves
    for face in made.faces:
        face.edges = []
    return finish(made, borders)


def evaluated(made):
    """Give analytic result faces the same nearest-point evaluator used by the exact proof."""
    for face in made.faces:
        shape = face_moves._face(face)
        low, high = xyz(face.boundingBox.minPoint), xyz(face.boundingBox.maxPoint)

        def nearest(point, shape=shape):
            gap, normal = unpicked_blend._gap(shape, point)
            return [p - gap * n for p, n in zip(point, normal)]

        face.evaluator = evaluator(nearest, lambda point, shape=shape: unpicked_blend._gap(shape, point)[1],
                                   lambda point, low=low, high=high: all(
                                       a - 1e-6 <= p <= b + 1e-6 for p, a, b in zip(point, low, high)))
    return made


def shared(kind, before, after, size=.25, chain=False):
    def step(body):
        feature = rounding(kind, ('Arm', 1))(body)
        original = feature.late['edgeSets']
        def sets():
            found = original()
            for es in found:
                value = es.radius if kind == 'fillet' else es.distance
                value.value, value.expression = size, str(size)
                es.isTangentChain = chain
            return found
        feature.late['edgeSets'] = sets
        return feature
    design = two_parts(step)
    live = design.body('Plate', 'Body1')
    live.boundingBox = before.boundingBox
    for made in (before, after):
        for face in made.faces:
            face.body = live
        for border in made.edges:
            border.body = live
    design.shapes['Plate', 'Body1'] = lambda marker: (
        (before.edges, before.faces) if marker <= 4 else (after.edges, after.faces))
    return design


def points(row):
    return ([edge['point'] for edge in row['edge_sets'][0]['edges']]
            if row['kind'] == 'fillet' else row['edges'])


@pytest.mark.parametrize('kind', ['fillet', 'chamfer'])
def test_a_shared_blend_with_split_result_faces_is_only_a_trial(kind):
    before = prism(BOX)
    after = evaluated(split_blend(prism(*cut(BOX, {2: (.25, .25)}, rounded=kind == 'fillet')), kind, 3))
    design = shared(kind, before, after)
    part = exported(design)
    assert kinds(part) == ['base_step']
    verb = 'rounds' if kind == 'fillet' else 'cuts'
    reason = (f"the edges it {verb} on this part can't be worked out: "
              "the faces of Body1 after it don't prove them")
    assert any(reason in note and 'component Arm' in note for note in part['warnings'])
    trial = part['trial']
    assert kinds(trial) == ['sketch', 'extrude', kind]
    row = trial['timeline'][-1]
    assert points(row) == [[20, 30, 10]]  # on the edge before the step, not on a new border
    assert 'other_ways' not in row
    assert trial['tries'] == ['Step1']
    assert any(reason in note and 'most likely reading' in note for note in trial['warnings'])
    assert kinds(exported(design, 'Arm')) == ['sketch', 'extrude', kind]


@pytest.mark.parametrize('kind', ['fillet', 'chamfer'])
def test_mixed_evidence_tries_all_edges_then_only_the_sure_edge(kind):
    before = prism(BOX)
    after = evaluated(split_blend(prism(*cut(BOX, {2: (.25, .25), 3: (.25, .25)},
                                              rounded=kind == 'fillet')), kind, 0))
    part = exported(shared(kind, before, after))
    assert kinds(part) == ['base_step']
    trial = part['trial']
    row = trial['timeline'][-1]
    if kind == 'fillet':
        # The stricter reading of rounds comes first. It covers both new faces with both edges.
        assert points(row) == [[20, 30, 10], [20, 0, 10]] and 'other_ways' not in row
        return
    assert points(row) == [[20, 30, 10], [20, 0, 10]]
    way, = row['other_ways']
    assert way['if_shape_differs'] is True and way['note']
    certain, = way['steps']
    assert points(certain) == [[20, 30, 10]]
    assert 'other_ways' not in certain and certain['id'] == row['id']


@pytest.mark.parametrize('kind', ['fillet', 'chamfer'])
def test_a_neighbor_that_was_already_blended_is_left_out(kind):
    before = prism(*cut(BOX, {3: (.25, .25)}, rounded=kind == 'fillet'))
    after = evaluated(split_blend(prism(*cut(BOX, {2: (.25, .25), 3: (.25, .25)},
                                              rounded=kind == 'fillet')), kind, 3))
    part = exported(shared(kind, before, after))
    assert kinds(part) == ['base_step']
    assert points(part['trial']['timeline'][-1]) == [[20, 30, 10]]


@pytest.mark.parametrize('kind', ['fillet', 'chamfer'])
def test_without_a_new_blend_of_the_stated_size_only_the_edges_that_are_gone_are_tried(kind):
    before = prism(*cut(BOX, {3: (.25, .25)}, rounded=kind == 'fillet'))
    after = evaluated(prism(*cut(BOX, {3: (.25, .25), 2: (.3, .3)}, rounded=kind == 'fillet')))
    for trying in (False, True):
        ctx = Context()
        ctx.trying = trying
        entry = features.find_rounding(rounding_feature(kind), 't5', 'Step1', kind, [before])
        if trying:
            features.settle_rounding(entry, [after], ctx)
            assert [at[1:] for at in points(entry)] == [[30, 10]] and 'other_ways' not in entry
        else:
            with pytest.raises(features.Unsupported, match="faces of Body1 after it don't prove them"):
                features.settle_rounding(entry, [after], ctx)


def rounding_feature(kind):
    from test_unpicked_blend import chamfer, equal, fillet, radius
    return fillet(radius(.25)) if kind == 'fillet' else chamfer(equal(.25))


@pytest.mark.parametrize('when', ['before', 'after'])
def test_an_unreadable_snapshot_leaves_the_older_readings(when):
    before = prism(BOX)
    after = evaluated(split_blend(prism(*cut(BOX, {2: (.25, .25)}, rounded=True)), 'fillet', 3))

    class Broken:
        name = 'Body1'

        @property
        def faces(self):
            raise RuntimeError('unavailable')

    ctx = Context()
    ctx.trying = True
    entry = features.find_rounding(rounding_feature('fillet'), 't5', 'Step1', 'fillet', [before])
    if when == 'before':
        entry.pop('_round_before')
        features.settle_rounding(entry, [after], ctx)  # the edge that is gone is all there is to try
        assert [at[1:] for at in points(entry)] == [[30, 10]] and 'other_ways' not in entry
        return
    after = Broken()
    with pytest.raises(features.Unsupported):
        features.settle_rounding(entry, [after], ctx)
    assert ctx.tried == []


@pytest.mark.parametrize('kind', ['fillet', 'chamfer'])
def test_changed_borders_are_read_even_when_area_and_box_stay_the_same(kind):
    before = prism(BOX)
    after = split_blend(prism(*cut(BOX, {2: (.25, .25)}, rounded=kind == 'fillet')), kind, 3)
    old = unpicked_blend._bodies(NS(bRepBodies=[before]), True, True)
    for face in after.faces:
        shape = face_moves._face(face)
        match = next((other for other in before.faces
                      if unpicked_blend._same(shape, face_moves._face(other))), None)
        if match is not None:
            face.area, face.boundingBox = match.area, match.boundingBox
    row, certain = unpicked_blend.other_part_blends(old, [after], .25, kind)
    assert points(dict(kind=kind, **row)) == [[20, 30, 10]]
    assert certain is None  # its round or flat is split between two new faces


@pytest.mark.parametrize('kind', ['fillet', 'chamfer'])
def test_an_exact_first_reading_keeps_its_original_edge_point(kind):
    before = prism(BOX)
    after = evaluated(prism(*cut(BOX, {2: (.25, .25)}, rounded=kind == 'fillet')))
    part = exported(shared(kind, before, after))
    assert kinds(part) == ['sketch', 'extrude', kind]
    assert points(part['timeline'][-1]) == [[16, 30, 10]]  # Fusion's pointOnEdge, as before
    assert 'trial' not in part


def additional(before, after, kind='fillet', size=.25, listed=((), False)):
    old = unpicked_blend._bodies(NS(bRepBodies=[before]), True, True)
    return shared_blends.readings(old, [after], size, kind, listed)


@pytest.mark.parametrize('kind', ['fillet', 'chamfer'])
def test_additional_reader_names_each_straight_edge_from_its_new_face(kind):
    after = prism(*cut(BOX, {2: (.25, .25), 3: (.25, .25)}, rounded=kind == 'fillet'))
    (row, certain), = additional(prism(BOX), after, kind)
    assert points(dict(kind=kind, **row)) == [[20, 30, 10], [20, 0, 10]]
    assert certain
    # Both components keep their original readings when those already prove the step.
    part = exported(shared(kind, prism(BOX), evaluated(after)))
    assert kinds(part) == ['sketch', 'extrude', kind]
    assert 'trial' not in part


@pytest.mark.parametrize('kind, surface', [('fillet', 'Torus'), ('chamfer', 'Cone')])
def test_additional_reader_measures_a_round_rim(kind, surface):
    (row, certain), = additional(disk(), disk(surface, .25), kind)
    assert points(dict(kind=kind, **row))[0] == pytest.approx([-10, 0, 10])
    assert certain
    part = exported(shared(kind, disk(), evaluated(disk(surface, .25))))
    assert kind in kinds(part.get('trial', part))


def hole_rim(surface=None, size=.25):
    """An inward cylindrical wall, with a conical or toroidal opening on top."""
    from test_face_moves import body, face, plane
    height, opening = (1, 1) if surface is None else (1 - size, 1 + size)
    faces = [plane(0, 2, 0, -1, (-2, -2, 0), (2, 2, 0), 16 - math.pi),
             plane(1, 2, 1, 1, (-2, -2, 1), (2, 2, 1), 16 - math.pi * opening ** 2),
             face(2, 'Cylinder', (1, 0, height / 2), (-1, 0, 0), 2 * math.pi * height,
                  (-1, -1, 0), (1, 1, height), dict(origin=(0, 0, 0), axis=(0, 0, 1), radius=1))]
    edges = [ring([faces[0], faces[2]], 1, 0)]
    if surface is None:
        edges.append(ring([faces[1], faces[2]], 1, 1))
    else:
        slant = math.sqrt(.5)
        middle = ((1 + size / 2, 0, 1 - size / 2) if surface == 'Cone' else
                  (opening - size * slant, 0, height + size * slant))
        shape = (dict(origin=(0, 0, 0), axis=(0, 0, 1)) if surface == 'Cone' else
                 dict(origin=(0, 0, height), axis=(0, 0, 1), majorRadius=opening, minorRadius=size))
        faces.append(face(3, surface, middle, (-slant, 0, slant), 1,
                          (-opening, -opening, height), (opening, opening, 1), shape))
        edges += [ring([faces[1], faces[3]], opening, 1), ring([faces[2], faces[3]], 1, height)]
    return finish(body(faces, [], 16 - math.pi), edges)


@pytest.mark.parametrize('kind, surface', [('fillet', 'Torus'), ('chamfer', 'Cone')])
def test_a_shared_hole_rim_uses_the_inward_wall(kind, surface):
    (row, certain), = additional(hole_rim(), hole_rim(surface), kind)
    assert certain and points(dict(kind=kind, **row))[0] == pytest.approx([-10, 0, 10])
    part = exported(shared(kind, hole_rim(), evaluated(hole_rim(surface))))
    assert kind in kinds(part.get('trial', part))


def test_a_straight_round_between_a_plane_and_a_cylinder():
    # A horizontal plane cuts a cylindrical wall at a sharp longitudinal edge.
    before = prism([(0, 0), (2, 0), (2, .6), (.2, .6)], {3: ([1, 0], 1, True)})
    cy, cz = 1 - math.sqrt(.8 ** 2 - .4 ** 2), .4
    wall = (1 + (cy - 1) / .8, cz / .8)
    after = prism([(0, 0), (2, 0), (2, .6), (cy, .6), wall],
                  {3: ([cy, cz], .2, True), 4: ([1, 0], 1, True)})
    (row, certain), = additional(before, after, size=.2)
    assert certain and points(dict(kind='fillet', **row)) == [[20, 2, 6]]
    part = exported(shared('fillet', before, evaluated(after), size=.2))
    assert 'fillet' in kinds(part.get('trial', part))


def test_meeting_rounds_name_all_edges_and_their_common_corner():
    (row, certain), = additional(corner(), corner(.25))
    assert sorted(points(dict(kind='fillet', **row))) == [[20, 30, 10], [40, 15, 10], [40, 30, 5]]
    assert not row['tangent_chain'] and certain
    part = exported(shared('fillet', corner(), evaluated(corner(.25))))
    assert len(points(part.get('trial', part)['timeline'][-1])) == 3


def test_consumed_small_face_is_explained_by_its_surviving_neighbors():
    # A short ledge is consumed by a chamfer; its adjacent wall and both caps remain.
    before = prism(LEDGE)
    after = prism([(0, 0), (3, 0), (3, .8), (2.8, 1), (2.8, 1.5), (0, 1.5)])
    (row, certain), = additional(before, after, 'chamfer', .2)
    assert row['edges'] == [[20, 30, 10]] and not certain
    feature = rounding_feature('chamfer')
    feature.edgeSets[0].distance.value = .2
    ctx = Context()
    entry = features.find_rounding(feature, 't5', 'Step1', 'chamfer', [before])
    with pytest.raises(features.Unsupported):
        features.settle_rounding(entry, [evaluated(after)], ctx)
    ctx.trying = True
    entry = features.find_rounding(feature, 't5', 'Step1', 'chamfer', [before])
    features.settle_rounding(entry, [after], ctx)
    assert 'Step1' in ctx.tried
    part = exported(shared('chamfer', before, evaluated(after), size=.2))
    assert kinds(part) == ['base_step']
    assert kinds(part['trial']) == ['sketch', 'extrude', 'chamfer']
    candidates = [part['trial']['timeline'][-1]]
    candidates += [way['steps'][0] for way in candidates[0].get('other_ways', [])]
    assert any(points(row) == [[20, 30, 10]] for row in candidates)


def test_an_unexplained_new_face_is_refused_with_its_number_kind_and_place():
    from test_face_moves import plane
    before, after = prism(BOX), prism(BOX)
    after.faces.append(plane(30, 2, 2, 1, (0, 0, 2), (4, 3, 2), 1))
    with pytest.raises(features.Unsupported, match=r'face 7 \(Plane\).*at .*no old edge'):
        additional(before, after)
    part = exported(shared('fillet', before, evaluated(after)))
    assert kinds(part) == ['base_step'] and 'trial' not in part
    assert any('face 7 (Plane)' in note for note in part['warnings'])


def test_a_consumed_face_without_a_surviving_neighbor_is_not_explained():
    before = prism(LEDGE)
    after = prism([(0, 0), (3, 0), (3, .8), (2.7, 1), (2.7, 1.5), (0, 1.5)])
    with pytest.raises(features.Unsupported, match=r'face .*\(Plane\).*disappeared without neighboring blends'):
        additional(before, after, 'chamfer', .2)


@pytest.mark.parametrize('chain', [False, True])
def test_placed_picks_on_a_tangent_chain_are_only_hints(chain):
    before = prism(BOX, mirrored=True)
    # Its placement is translated and mirrored; matching must cover whole edges.
    source = prism(BOX)
    seed = unpicked_blend._bodies(NS(bRepBodies=[source]), True, True)['Body1'].edges[6]
    target = unpicked_blend._bodies(NS(bRepBodies=[before]), True, True)['Body1'].edges[6]
    curves = [NS(**vars(seed))]
    curves[0].line = [[v + d for v, d in zip(p, (6, 7, 8))] for p in seed.line]
    curves[0].samples = [[v + d for v, d in zip(p, (6, 7, 8))] for p in seed.samples]
    placed = shared_blends._placed(curves, unpicked_blend._bodies(NS(bRepBodies=[before]), True, True)['Body1'])
    assert [target.samples[2]] in placed
    rows = additional(before, prism(*cut(BOX, {2: (.25, .25)}, rounded=True), mirrored=True),
                      listed=(curves, chain))
    assert any(not certain and row['tangent_chain'] is chain for row, certain in rows[1:])


def test_each_edge_of_a_tangent_chain_keeps_its_own_interior_pick():
    before = prism(BOX)
    old = next(e for e in before.edges if e.pointOnEdge.y == 3 and e.pointOnEdge.z == 1
               and e.startVertex.geometry.x != e.endVertex.geometry.x)
    middle = NS(geometry=pt(2, 3, 1), faces=[])
    halves = []
    for low, high, ends in ((0, 2, [old.startVertex, middle]), (2, 4, [middle, old.endVertex])):
        halves.append(edge(old.faces, lambda t, low=low, high=high: (low + t * (high - low), 3, 1), ends))
    edges = [e for e in before.edges if e is not old] + halves
    for f in before.faces:
        f.edges = []
    finish(before, edges)
    after = prism(*cut(BOX, {2: (.25, .25)}, rounded=True))
    (row, certain), = additional(before, after)
    assert points(dict(kind='fillet', **row)) == [[10, 30, 10], [30, 30, 10]]
    assert not certain and not row['tangent_chain']
    part = exported(shared('fillet', before, evaluated(after), chain=True))
    row = part['trial']['timeline'][-1]
    assert row['tangent_chain']
    assert any(len(points(way['steps'][0])) == 2 for way in row['other_ways'])


def test_a_bad_listed_edge_property_does_not_stop_the_old_proof():
    class Broken:
        @property
        def edgeSets(self):
            raise RuntimeError('unavailable')
    assert shared_blends.hints(Broken()) == ([], False)


@pytest.mark.parametrize('chain', [False, True])
def test_listed_edges_are_offered_as_trials_when_the_new_surface_is_unexplained(monkeypatch, chain):
    from fakes import obj
    before = prism(BOX)
    source = prism(BOX, mirrored=True)
    picked = next(e for e in source.edges if e.pointOnEdge.y == -3 and e.pointOnEdge.z == 1
                  and e.startVertex.geometry.x != e.endVertex.geometry.x)
    feature = rounding_feature('fillet')
    feature.edgeSets[0].edges = [picked]
    feature.edgeSets[0].isTangentChain = chain
    after = evaluated(prism(*cut(BOX, {2: (.25, .25)}, rounded=True)))
    made = next(f for f in after.faces if f.geometry.objectType.endswith('Cylinder'))
    made.geometry = obj('NurbsSurface')
    def refused(entry, bodies, ctx):
        entry.pop('_derived')
        entry.pop('_round_before')
        raise features.Unsupported('earlier reading refused')
    monkeypatch.setattr(features, '_rounding_readings', refused)
    for trying in (False, True):
        ctx = Context()
        ctx.trying = trying
        entry = features.find_rounding(feature, 't5', 'Step1', 'fillet', [before])
        if not trying:
            with pytest.raises(features.Unsupported, match='earlier reading refused'):
                features.settle_rounding(entry, [after], ctx)
            continue
        features.settle_rounding(entry, [after], ctx)
        assert 'Step1' in ctx.tried
        candidates = [entry] + [way['steps'][0] for way in entry.get('other_ways', [])]
        assert all(row['tangent_chain'] is chain for row in candidates)
        assert any(points(row) == [[20, 30, 10]] for row in candidates)


def test_a_radius_that_fusion_does_not_list_for_this_part_is_measured():
    # Two edges are rounded with 2.5 mm, and Fusion's list states that. The third has 4 mm, from a set whose
    # edges Fusion lists for another component only. Without it, the next step finds a sharp edge there.
    before = prism(BOX)
    after = evaluated(prism(*cut(BOX, {0: (.4, .4), 2: (.25, .25), 3: (.25, .25)}, rounded=True)))
    *_, (row, certain) = additional(before, after)
    assert not certain and not row['tangent_chain']
    assert [round(each['radius_mm'], 6) for each in row['edge_sets']] == [2.5, 4]
    assert [[[round(v, 6) for v in edge['point']] for edge in each['edges']] for each in row['edge_sets']] == [
        [[20, 30, 10], [20, 0, 10]], [[20, 0, 0]]]
    entry = features.find_rounding(rounding_feature('fillet'), 't5', 'Step1', 'fillet', [before])
    features.settle_rounding(entry, [after], NS(tries=lambda *args: True))
    # The converter stops at a later step then, so this reading comes before the ones that lack a round.
    assert {key: entry[key] for key in row} == row
    assert all(len(way['steps'][0]['edge_sets']) == 1 for way in entry.get('other_ways', []))
    # One radius alone gives no such reading.
    alone = evaluated(prism(*cut(BOX, {2: (.25, .25)}, rounded=True)))
    assert all(len(each['edge_sets']) == 1 for each, _ in additional(before, alone))


def test_new_readings_follow_all_older_readings(monkeypatch):
    # Order and row identity matter: the converter tries readings in this order.
    before, after = prism(BOX), evaluated(prism(*cut(BOX, {2: (.25, .25)}, rounded=True)))
    first = {'edge_sets': [{'radius_mm': 2.5, 'edges': [{'point': [20, 30, 10]}]}], 'tangent_chain': False}
    last = {'edge_sets': [{'radius_mm': 2.5, 'edges': [{'point': [12, 30, 10]}]}], 'tangent_chain': False}
    def older(entry, bodies, ctx):
        entry.pop('_derived')
        entry.pop('_round_before')
        entry.update(first)
        entry['other_ways'] = [{'steps': [{**entry, **first, 'id': 'older'}]}]
        return False
    monkeypatch.setattr(features, '_rounding_readings', older)
    monkeypatch.setattr(shared_blends, 'readings', lambda *args: [(last, False)])
    entry = features.find_rounding(rounding_feature('fillet'), 't5', 'Step1', 'fillet', [before])
    features.settle_rounding(entry, [after], Context())
    assert points(entry) == [[20, 30, 10]]
    assert entry['other_ways'][0]['steps'][0]['id'] == 'older'
    assert points(entry['other_ways'][1]['steps'][0]) == [[12, 30, 10]]


def test_a_complete_additional_proof_needs_no_trial(monkeypatch):
    before = prism(BOX)
    after = evaluated(prism(*cut(BOX, {2: (.25, .25)}, rounded=True)))
    def refused(entry, bodies, ctx):
        entry.pop('_derived')
        entry.pop('_round_before')
        raise features.Unsupported('earlier reading refused')
    monkeypatch.setattr(features, '_rounding_readings', refused)
    ctx = Context()
    entry = features.find_rounding(rounding_feature('fillet'), 't5', 'Step1', 'fillet', [before])
    features.settle_rounding(entry, [after], ctx)
    assert points(entry) == [[20, 30, 10]]
    assert ctx.tried == [] and 'other_ways' not in entry


def test_listed_edges_find_their_place_on_a_part_with_hundreds_of_edges():
    def straight(start, end):
        line = [[a + (b - a) * k / 4 for a, b in zip(start, end)] for k in range(5)]
        return NS(line=line, samples=line)
    listed = [straight((0, 0, 0), (0, 0, 2)), straight((3, 0, 0), (3, 0, 1.5))]
    others = [straight((k, 50, 0), (k + .5 + k / 1000, 50, 0)) for k in range(900)]
    mirrored = [straight((20, 7, 4), (20, 7, 6)), straight((17, 7, 4), (17, 7, 5.5))]
    placed = shared_blends._placed(listed, NS(edges=others + mirrored))
    assert placed == [[e.samples[2] for e in mirrored]]
    # One listed edge without a like on this part: there is no such placement.
    assert shared_blends._placed(listed + [straight((9, 0, 0), (9, 0, 7))], NS(edges=others + mirrored)) == []
