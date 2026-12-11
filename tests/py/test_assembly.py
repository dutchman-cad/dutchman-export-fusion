from types import SimpleNamespace as NS
import pytest
from extract.assembly import matrix_mm, extract_assembly
from extract.common import Context


def test_row_major_rotation_and_translation():
    matrix = NS(asArray=lambda: [0,-1,0,2, 1,0,0,3, 0,0,1,4, 0,0,0,1])
    m = matrix_mm(matrix)
    # Transform (1, 0, 0) mm: 90 degrees about Z, then (20, 30, 40) mm.
    assert [sum(m[r*4+c]*[1,0,0,1][c] for c in range(4)) for r in range(3)] == [20,31,40]


def test_non_affine_refused():
    with pytest.raises(ValueError, match='row-major'):
        matrix_mm(NS(asArray=lambda: [1]*16))


def test_recursive_repeated_linked_components():
    leaf = NS(name='Leaf', entityToken='leaf', occurrences=[])
    identity = NS(asArray=lambda: [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1])
    def occ(name, component):
        return NS(name=name, component=component, transform2=identity,
                  isLightBulbOn=False, isGrounded=True, isSuppressed=True,
                  isReferencedComponent=True)
    child = NS(name='Child', entityToken='child', occurrences=[occ('nested',leaf)])
    root = NS(name='Root', occurrences=[occ('first',child),occ('second',child)])
    a = extract_assembly(NS(rootComponent=root), Context())
    assert len(a['components']) == 2
    assert len(a['occurrences']) == 4
    assert a['occurrences'][1]['parent'] == 'o1'
    assert a['occurrences'][3]['parent'] == 'o3'
    assert all(o['linked'] and o['suppressed'] and not o['visible'] for o in a['occurrences'])
