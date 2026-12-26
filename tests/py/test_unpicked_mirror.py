from types import SimpleNamespace as NS

import pytest

from addin.extract import features, unpicked_mirror as recovery


def body(x):
    return NS(faces=[('Plane', 2., [x, 1., 0.])], measures=(3., [x, 0., 0.]))


def settle(monkeypatch, before, after, plane=None, selected=(), trying=True, makers=()):
    monkeypatch.setattr(recovery.mirror_proof, '_read', lambda _: after)
    tried = []
    ctx = NS(tries=lambda name, why: tried.append(name) or trying)
    entry = {'name': 'reflection', 'kind': 'mirror'}
    recovery.settle(None, entry, (before, selected, plane, makers), ctx)
    return entry, tried


PLANE = {'origin': [0., 0., 0.], 'normal': [1., 0., 0.]}


def test_lost_inputs(monkeypatch):
    row, tried = settle(monkeypatch, {'a': body(-2)}, {'a': body(-2), 'b': body(2)}, PLANE)
    assert row['bodies'] == ['a']
    assert row['body_names'] == ['b']
    assert tried == ['reflection']


@pytest.mark.parametrize('selected', [(), ['a']])
def test_missing_plane(monkeypatch, selected):
    row, _ = settle(monkeypatch, {'a': body(-2)}, {'a': body(-2), 'b': body(2)}, selected=selected)
    assert row['plane'] == PLANE


def test_first_reading_refuses(monkeypatch):
    with pytest.raises(features.Unsupported, match='unique boundary'):
        settle(monkeypatch, {'a': body(-2)}, {'a': body(-2), 'b': body(2)}, PLANE, trying=False)


def test_unmatched_face(monkeypatch):
    after = {'a': body(-2), 'b': body(2)}
    after['b'].faces.append(('Plane', 1., [2., 0., 3.]))
    with pytest.raises(features.Unsupported, match='2 new face'):
        settle(monkeypatch, {'a': body(-2)}, after, PLANE)


def test_feature_faces(monkeypatch):
    before = {'a': body(-2)}
    after = {'a': body(-2)}
    after['a'].faces += body(2).faces
    row, _ = settle(monkeypatch, before, after, PLANE, makers=[('pocket', body(-2).faces)])
    assert row['features'] == ['pocket']


def test_two_planes_with_both_lost_refused(monkeypatch):
    before = {'a': body(-2), 'c': body(2)}
    after = dict(before, b=body(0))
    with pytest.raises(features.Unsupported, match='no proven partner'):
        settle(monkeypatch, before, after)


def test_joined_disjoint_interiors(monkeypatch):
    before = {'a': body(-2)}
    joined = body(0)
    joined.faces = body(-2).faces + body(2).faces
    joined.measures = (6., [0., 0., 0.])
    row, _ = settle(monkeypatch, before, {'a': joined}, PLANE)
    assert row['combine'] is True
    assert row['bodies'] == ['a']
