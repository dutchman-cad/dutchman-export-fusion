"""A shared blend lists only the block's edges, leaving the plate's to its result faces."""

import math

import pytest

from extract import face_moves, features, unpicked_blend
from extract.common import Context
from fakes import NS, pt
from test_fillet_faces import evaluator, xyz
from test_start_shape import exported, fusion, kinds, rounding, two_parts  # noqa: F401
from test_unpicked_blend import BOX, cut, edge, finish, prism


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


def shared(kind, before, after):
    design = two_parts(rounding(kind, ('Arm', 1)))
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
