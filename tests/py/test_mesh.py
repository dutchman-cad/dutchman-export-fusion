from types import SimpleNamespace as NS

from addin.extract.features import extract_meshes
from addin.extract.common import Context


def test_hidden_mesh_keeps_name_visibility_and_millimeters():
    mesh = NS(nodeCoordinates=[NS(x=0,y=0,z=0), NS(x=1,y=0,z=0), NS(x=0,y=1,z=0)],
              nodeIndices=[0,1,2])
    ctx = Context()
    result = extract_meshes(NS(meshBodies=[NS(name='Mesh', mesh=mesh, isLightBulbOn=False)]), ctx)
    assert not ctx.warnings
    assert result[0]['body_name'] == 'Mesh'
    assert result[0]['visible'] is False
    assert 'v 10.0 0.0 0.0' in result[0]['obj_text']
    assert 'f 1 2 3' in result[0]['obj_text']


def test_bad_mesh_does_not_drop_sibling():
    ctx = Context()
    good = NS(name='Mesh', mesh=NS(nodeCoordinates=[NS(x=0,y=0,z=0)], nodeIndices=[0,0,0]))
    result = extract_meshes(NS(meshBodies=[NS(name='Broken'),good]), ctx)
    assert len(result) == 1
    assert 'mesh unavailable' in ctx.warnings[0]
