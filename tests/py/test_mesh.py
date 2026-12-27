from types import SimpleNamespace as NS

from addin.extract.features import extract_meshes
from addin.extract.common import Context


def polygon_mesh(points, triangles=(), quads=(), polygons=()):
    return NS(nodeCoordinates=[NS(x=x, y=y, z=z) for x, y, z in points], triangleNodeIndices=list(triangles),
              quadNodeIndices=list(quads), polygonNodeIndices=list(polygons))


def test_hidden_mesh_keeps_name_visibility_and_millimeters():
    mesh = polygon_mesh([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [0, 1, 2])
    ctx = Context()
    result = extract_meshes(NS(meshBodies=[NS(name='Mesh', mesh=mesh, isLightBulbOn=False)]), ctx)
    assert not ctx.warnings
    assert result[0]['body_name'] == 'Mesh'
    assert result[0]['visible'] is False
    assert 'v 10.0 0.0 0.0' in result[0]['obj_text']
    assert 'f 1 2 3' in result[0]['obj_text']


def test_bad_mesh_does_not_drop_sibling():
    ctx = Context()
    good = NS(name='Mesh', mesh=polygon_mesh([(0, 0, 0)], [0, 0, 0]))
    result = extract_meshes(NS(meshBodies=[NS(name='Broken'),good]), ctx)
    assert len(result) == 1
    assert 'its mesh could not be read' in ctx.warnings[0]


def test_a_mesh_with_quads_comes_as_the_triangles_fusion_draws():
    square = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
    drawn = NS(nodeCoordinates=[NS(x=x, y=y, z=z) for x, y, z in square], nodeIndices=[0, 1, 2, 0, 2, 3])
    ctx = Context()
    body = NS(name='Mesh', mesh=polygon_mesh(square, quads=[0, 1, 2, 3]), displayMesh=drawn)
    result, = extract_meshes(NS(meshBodies=[body]), ctx)
    assert not ctx.warnings
    assert [line for line in result['obj_text'].splitlines() if line.startswith('f')] == ['f 1 2 3', 'f 1 3 4']
