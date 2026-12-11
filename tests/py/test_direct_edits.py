import pytest
from extract import features
from fakes import obj, pt, NS, param


def read(feature, reader):
    return reader(feature, 't3', 'Edit', False, None)


def matrix(dx=0, rotation=False):
    rows = [[1,0,0,dx],[0,1,0,0],[0,0,1,0],[0,0,0,1]]
    if rotation:
        rows[:2] = [[0,-1,0,dx],[1,0,0,0]]
    return NS(getCell=lambda r,c: rows[r][c])


def test_scale_body_about_evaluated_point():
    f = obj('ScaleFeature', inputEntities=[obj('BRepBody', name='Body1')],
            point=NS(geometry=pt(1,2,3)), isUniform=True, scaleFactor=param(2))
    item = read(f, features.extract_scale)
    assert item['factors'] == [2,2,2]
    assert item['origin'] == [10,20,30]
    f.isUniform = False
    f.xScale, f.yScale, f.zScale = param(2), param(3), param(4)
    assert read(f, features.extract_scale)['factors'] == [2,3,4]
    f.zScale = param(-1)
    with pytest.raises(features.Unsupported, match='positive finite'):
        read(f, features.extract_scale)


def face(z):
    return obj('BRepFace', pointOnFace=pt(2,1.5,z),
               geometry=NS(origin=pt(0,0,z), normal=pt(0,0,1)))


def test_replace_planar_face():
    f = obj('ReplaceFaceFeature', sourceFaces=[face(1)], targetFaces=[face(1.2)])
    item = read(f, features.extract_replace_face)
    assert item['faces'] == [[20,15,10]]
    assert item['target'] == {'origin':[0,0,12], 'normal':[0,0,1]}
    f.targetFaces[0].geometry = NS(radius=1)
    with pytest.raises(features.Unsupported, match='curved'):
        read(f, features.extract_replace_face)


def test_move_distinguishes_face_and_body():
    f = obj('MoveFeature', inputEntities=[face(1)], transform=matrix(0.2))
    item = read(f, features.extract_move)
    assert item['kind'] == 'move_face'
    assert item['translate'] == [2,0,0]
    f.transform = matrix(rotation=True)
    with pytest.raises(features.Unsupported, match='rotation'):
        read(f, features.extract_move)
    f.inputEntities = [obj('BRepBody', name='Body1')]
    assert read(f, features.extract_move)['kind'] == 'move'


def test_delete_face_named_refusal():
    with pytest.raises(features.Unsupported, match='DeleteFaceFeature'):
        read(obj('DeleteFaceFeature'), features.refuse_delete_face)


def test_direct_edit_models_validate():
    import json
    from pathlib import Path
    jsonschema = pytest.importorskip('jsonschema')
    root = Path(__file__).resolve().parents[2]
    schema = json.loads((root / 'model-schema/model.schema.json').read_text())
    for kind in ['scale', 'replace_face', 'move_face']:
        jsonschema.validate(json.loads((root / f'tests/models/{kind}.json').read_text()), schema)


def test_delete_refusal_preserves_timeline_feature_name():
    from extract import extract_design
    from test_extract import box_design
    import fakes
    design, _ = box_design([fakes.timeline_object(obj('DeleteFaceFeature'), 'DeleteFace1')])
    entry = extract_design(fakes.fake_app(), design)['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert entry['name'] == 'DeleteFace1'
    assert 'DeleteFaceFeature' in entry['reason']
