"""Fusion source cylinder selections and lossless thread specifications."""
from types import SimpleNamespace as NS
import pytest
import fakes
from extract.common import Context
from extract.features import extract_thread, Unsupported


def face(name='Shaft'):
    return NS(geometry=NS(objectType='adsk::core::Cylinder'),
              body=NS(name=name), pointOnFace=NS(x=1, y=0, z=.1))


def thread(**kw):
    values = dict(inputCylindricalFaces=[face()], isModeled=False,
                  isFullLength=True, threadInfo=NS(threadType='ISO Metric profile',
                  threadDesignation='M20x2.5', threadClass='6g', isRightHanded=True))
    values.update(kw)
    return NS(**values)


def extract(feature):
    return extract_thread(feature, 't', 'Thread1', False, Context())


@pytest.mark.parametrize('modeled', [False, True])
@pytest.mark.parametrize('right', [False, True])
@pytest.mark.parametrize('standard,designation,cls', [
    ('ISO Metric profile', 'M20x2.5', '6g'),
    ('ANSI Unified Screw Threads', '3/4-10 UNC', '2A'),
])
def test_source_faces_and_specification(modeled, right, standard, designation, cls):
    info = NS(threadType=standard, threadDesignation=designation,
              threadClass=cls, isRightHanded=right)
    result = extract(thread(isModeled=modeled, threadInfo=info,
                            inputCylindricalFaces=[face(), face('Shaft2')]))
    assert result['parameters'] == dict(
        faces=[dict(body=n, point=[10, 0, 1]) for n in ('Shaft', 'Shaft2')],
        designation=designation, modeled=modeled,
        hand='right' if right else 'left', **{'class': cls})


def test_legacy_faces_still_export():
    feature = thread()
    feature.threadedFaces = feature.inputCylindricalFaces
    del feature.inputCylindricalFaces
    assert extract(feature)['kind'] == 'thread'


def test_source_faces_take_precedence():
    assert extract(thread(threadedFaces=[]))['parameters']['faces']


@pytest.mark.parametrize('changes,reason', [
    ({'inputCylindricalFaces': []}, 'no threadedFaces'),
    ({'inputCylindricalFaces': [NS(geometry=NS(objectType='Plane'))]}, 'non-cylindrical'),
    ({'isModeled': 1}, 'unknown isModeled'),
    ({'isFullLength': False, 'threadLength': fakes.param(.5),
      'threadOffset': fakes.param(.1)}, 'partial length start end'),
    ({'threadInfo': NS(threadType='Unsupported profile')}, 'standard Unsupported profile'),
])
def test_named_refusals(changes, reason):
    with pytest.raises(Unsupported, match='ThreadFeature Thread1: ' + reason):
        extract(thread(**changes))
