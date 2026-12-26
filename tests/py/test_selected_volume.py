"""Closed selections may supply a separate cut seed in a trial."""
from types import SimpleNamespace as NS

import pytest

from extract import selected_volume


def point(x, y, z):
    return NS(x=x, y=y, z=z)


def pocket():
    body = NS(name='Body1')
    floor = NS(objectType='BRepFace', entityToken='floor', body=body, edges=[],
               geometry=NS(objectType='Plane', origin=point(0, 0, 0), normal=point(0, 0, 1)))
    wall = NS(objectType='BRepFace', entityToken='wall', body=body, edges=[],
              geometry=NS(objectType='Cylinder', axis=point(0, 0, 1)))
    for label, z, adjacent in [('bottom', 0, [floor, wall]), ('mouth', 1, [wall])]:
        edge = NS(entityToken=label, faces=adjacent,
                  geometry=NS(objectType='Circle3D', center=point(0, 0, z), normal=point(0, 0, 1)))
        for face in adjacent:
            face.edges.append(edge)
    return [floor, wall]


@pytest.fixture
def outline(monkeypatch):
    monkeypatch.setattr(selected_volume.features, '_face_profile',
                        lambda face, tid: ({'id': tid + '_profile', 'kind': 'sketch'}, [{'loops': []}]))


def test_closed_pocket_from_stored_shape_supplies_independent_cut(outline):
    rows, seed = selected_volume.read(pocket(), 't3_faces')
    assert [row['kind'] for row in rows] == ['sketch', 'extrude']
    assert rows[1]['operation'] == 'cut'
    assert rows[1]['targets'] == ['Body1']
    assert seed.name == rows[1]['name']


def test_hole_selection_uses_only_selected_wall_and_floor(outline):
    selected = pocket()
    rows, seed = selected_volume.read(selected, 't4_faces')
    assert seed.faces is selected
    assert rows[1]['extent']['distance_mm'] == 10


def test_open_selection_has_no_volume(outline):
    faces = pocket()
    faces[0].edges[0].faces = [faces[0]]
    assert selected_volume.read(faces, 't4_faces') is None


def test_unreadable_property_keeps_refusal():
    class Bad:
        @property
        def geometry(self):
            raise RuntimeError('unavailable')
    assert selected_volume.read([Bad(), Bad()], 't4_faces') is None


@pytest.mark.parametrize('trying', [False, True])
def test_base_shape_selection_is_recovered_only_in_trial(outline, trying):
    from extract.model import _face_seeds
    faces = pocket()
    source = NS(objectType='BaseFeature', faces=faces)
    earlier = [(NS(entity=source), source, {'name': 'Base1', 'kind': 'base_step'})]
    pattern = NS(inputEntities=faces)
    ctx = NS(place=2, offset_makers={})
    reasons = []
    def tries(why):
        reasons.append(why)
        return trying
    if not trying:
        with pytest.raises(selected_volume.features.Unsupported, match="can't be repeated as a feature"):
            _face_seeds(None, None, 0, pattern, earlier, False, tries=tries, ctx=ctx)
    else:
        seeds = _face_seeds(None, None, 0, pattern, earlier, False, tries=tries, ctx=ctx)
        assert seeds[0].faces == faces
        assert ctx.face_volume_rows[1]['operation'] == 'cut'
    assert reasons and 'Base1' in reasons[0]


def test_larger_hole_step_does_not_supply_its_other_faces(outline):
    from extract.model import _face_seeds
    faces = pocket()
    other = NS(entityToken='other')
    source = NS(objectType='HoleFeature', faces=faces + [other])
    earlier = [(NS(entity=source), source, {'name': 'Hole1', 'kind': 'hole'})]
    ctx = NS(place=3)
    seeds = _face_seeds(None, None, 0, NS(inputEntities=faces), earlier, False,
                        tries=lambda why: True, ctx=ctx)
    assert len(seeds[0].faces) == len(faces)
    assert all(a is b for a, b in zip(seeds[0].faces, faces))
    assert other not in seeds[0].faces


def turned_pocket(*sizes, sphere=None):
    """A floor and walls about the z axis through the (radius, height) circles in `sizes` (cm)."""
    body, faces, edges = NS(name='Body1'), [], []
    for n, (radius, height) in enumerate(sizes):
        edges.append(NS(entityToken=f'edge{n}', faces=[], geometry=NS(
            objectType='Circle3D', center=point(1, 2, height), normal=point(0, 0, 1), radius=radius)))
    def face(token, surface, *own):
        made = NS(objectType='BRepFace', entityToken=token, body=body, edges=list(own), geometry=surface)
        for edge in own:
            edge.faces.append(made)
        faces.append(made)
    face('floor', NS(objectType='Plane', origin=point(1, 2, 0), normal=point(0, 0, 1)), edges[0])
    for n in range(len(edges) - 1):
        surface = NS(objectType='Cone', axis=point(0, 0, 1))
        if n == sphere:
            surface = NS(objectType='Sphere', origin=point(1, 2, 0), radius=.5)
        face(f'wall{n}', surface, edges[n], edges[n + 1])
    return faces


def test_round_pocket_supplies_a_revolved_cut():
    rows, seed = selected_volume.read(turned_pocket((.5, 0), (.4, .3), (.4, .5), sphere=0), 't5_faces')
    sketch, cut = rows
    assert cut['kind'] == 'revolve' and cut['operation'] == 'cut' and cut['targets'] == ['Body1']
    assert cut['axis']['point'] == [10, 20, 0] and cut['axis']['direction'] == [0, 0, 1]
    assert cut['profiles'][0]['loops'][0]['curves'] == ['l1', 'a1', 'l2', 'l3', 'l4']
    arc = sketch['arcs'][0]
    assert arc['center'] == [0, 0] and arc['radius_mm'] == 5 and arc['start'] == [5, 0]
    assert arc['end'] == pytest.approx([4, 3]) and arc['sweep_deg'] == pytest.approx(36.8698976)
    assert [line['end'] for line in sketch['lines']] == [[5, 0], [4, 5], [0, 5], [0, 0]]
    assert seed.objectType == 'RevolveFeature' and seed.name == cut['name']


def test_a_flat_face_beside_the_pocket_is_left_out():
    faces = turned_pocket((.5, 0), (.6, .3))
    beside = NS(objectType='BRepFace', entityToken='beside', body=faces[0].body, geometry=NS(
        objectType='Plane', origin=point(0, 0, 1), normal=point(0, 0, 1)))
    beside.edges = [NS(entityToken='far', faces=[beside], geometry=NS(objectType='Line3D'))]
    rows, seed = selected_volume.read([*faces, beside], 't5_faces')
    assert rows[1]['kind'] == 'revolve' and beside not in seed.faces


@pytest.mark.parametrize('change', ['boss', 'off the axis', 'free wall'])
def test_what_is_no_round_pocket_supplies_nothing(change):
    faces = turned_pocket((.5, 0), (.6, .3))
    if change == 'boss':
        faces[0].geometry.normal = point(0, 0, -1)
    elif change == 'off the axis':
        faces[1].edges[1].geometry.center = point(1, 2.01, .3)
    else:
        faces[1].geometry = NS(objectType='NurbsSurface')
    assert selected_volume.read(faces, 't5_faces') is None
