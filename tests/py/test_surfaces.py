import pytest
from extract import extract_design
from fakes import obj, pt, param, timeline_object, fake_app
from test_extract import box_design, validate


def offset(**changes):
    body = obj('BRepBody', name='Body1')
    face = obj('BRepFace', body=body, geometry=obj('Plane'), pointOnFace=pt(2, 1.5, 1))
    values = dict(inputEntities=[face], distance=param(-0.2),
                  bodies=[obj('BRepBody', name='Offset1')])
    values.update(changes)
    return obj('OffsetFeature', **values)


def exported(feature, name='Surface1'):
    design, _ = box_design([timeline_object(feature, name)])
    model = extract_design(fake_app(), design)
    validate(model)
    return model['timeline'][-1]


def test_planar_offset_signed_units_and_result_name():
    entry = exported(offset())
    assert entry['kind'] == 'surface_offset'
    assert entry['distance_mm'] == -2
    assert entry['faces'] == [[20, 15, 10]]
    assert entry['body'] == 'Body1'
    assert entry['body_name'] == 'Offset1'


@pytest.mark.parametrize('distance', [0, 0.2])
def test_copy_and_positive_offset(distance):
    assert exported(offset(distance=param(distance)))['distance_mm'] == distance * 10


@pytest.mark.parametrize('changes', [dict(inputEntities=[]), dict(distance=param(float('nan'))),
                                   dict(bodies=[]), dict(inputEntities=[obj('BRepFace', geometry=obj('Cylinder'))])])
def test_offset_refuses_unverified_inputs(changes):
    entry = exported(offset(**changes))
    assert entry['kind'] == 'unsupported'
    assert 'OffsetFeature Surface1' in entry['reason']


@pytest.mark.parametrize('kind', ['ExtendFeature', 'TrimFeature', 'UntrimFeature', 'RuledSurfaceFeature'])
def test_surface_refusal_names_feature(kind):
    entry = exported(obj(kind), 'Named surface')
    assert entry['kind'] == 'unsupported'
    assert kind + ' Named surface' in entry['reason']
