"""Fusion source cylinder selections and lossless thread specifications."""
import sys
from types import ModuleType, SimpleNamespace as NS
import pytest
import fakes
from test_extract import validate
from extract.common import Context
from extract.features import extract_thread, _partial_thread, Unsupported
from extract.model import MODEL_SCHEMA


def face(name='Shaft'):
    return NS(geometry=NS(objectType='adsk::core::Cylinder', radius=1), isParamReversed=False,
              body=NS(name=name), pointOnFace=NS(x=1, y=0, z=.1))


def thread(**kw):
    values = dict(inputCylindricalFaces=[face()], isModeled=False,
                  isFullLength=True, threadInfo=NS(threadType='ISO Metric profile',
                  threadDesignation='M20x2.5', threadClass='6g', isRightHanded=True))
    values.update(kw)
    return NS(**values)


def extract(feature):
    return extract_thread(feature, 't', 'Thread1', False, Context())


@pytest.mark.parametrize('modeled', [True])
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
    assert extract(feature)['kind'] == 'offset_faces'


def test_source_faces_take_precedence():
    assert extract(thread(threadedFaces=[]))['faces']


@pytest.mark.parametrize('changes,reason', [
    ({'inputCylindricalFaces': []}, 'no threadedFaces'),
    ({'inputCylindricalFaces': [NS(geometry=NS(objectType='Plane'))]}, 'non-cylindrical'),
    ({'isModeled': 1}, 'unknown isModeled'),
    ({'isFullLength': False, 'threadLength': fakes.param(.5),
      'threadOffset': fakes.param(.1)}, 'partial length start end is unavailable'),
    ({'threadInfo': NS(threadType='Unsupported profile')}, 'standard Unsupported profile'),
])
def test_named_refusals(changes, reason):
    with pytest.raises(Unsupported, match='ThreadFeature Thread1: ' + reason):
        extract(thread(**changes))


HIGH, LOW = 'high-end', 'low-end'


@pytest.fixture
def thread_enum(monkeypatch):
    fusion = ModuleType('adsk.fusion')
    fusion.ThreadLocations = NS(HighEndThreadLocation=HIGH, LowEndThreadLocation=LOW)
    adsk = ModuleType('adsk')
    adsk.fusion = fusion
    monkeypatch.setitem(sys.modules, 'adsk', adsk)
    monkeypatch.setitem(sys.modules, 'adsk.fusion', fusion)


def rim(z, radius=1.0, x=0, kind='Circle3D'):
    """A rim of the cylinder at height z (cm)."""
    return NS(geometry=NS(objectType='adsk::core::' + kind, center=fakes.pt(x, 0, z), radius=radius),
              pointOnEdge=fakes.pt(x + radius, 0, z))


def shaft(edges=None, axis=1):
    return NS(geometry=NS(objectType='adsk::core::Cylinder', origin=fakes.pt(0, 0, 0),
                          axis=fakes.pt(0, 0, axis), radius=1.0),
              isParamReversed=False, body=NS(name='Shaft'), pointOnFace=fakes.pt(1, 0, 2),
              edges=[rim(4), rim(0)] if edges is None else edges)


def partial(**kw):
    values = dict(inputCylindricalFaces=[shaft()], isFullLength=False, threadLocation=HIGH,
                  threadLength=fakes.param(1.5), threadOffset=fakes.param(.5))
    values.update(kw)
    return thread(**values)


@pytest.mark.parametrize('location,axis,start', [
    (HIGH, 1, 40), (LOW, 1, 0), (HIGH, -1, 0), (LOW, -1, 40),
])
def test_partial_length_starts_at_the_named_end(thread_enum, location, axis, start):
    feature = partial(threadLocation=location, inputCylindricalFaces=[shaft(axis=axis)])
    p = _partial_thread(feature, 'Thread1', feature.inputCylindricalFaces)
    assert (p['extent'], p['length'], p['offset'], p['from']) == ('length', 15, 5, [10, 0, start])
    assert extract(feature)['distance_mm'] == pytest.approx(-.10475)


def test_partial_length_ignores_other_edges_and_accepts_split_rims(thread_enum):
    edges = [rim(2, radius=.2, x=1), rim(2, kind='NurbsCurve3D'), rim(0, kind='Arc3D'),
             rim(0, kind='Arc3D'), rim(4)]
    feature = partial(inputCylindricalFaces=[shaft(edges)])
    assert _partial_thread(feature, 'Thread1', feature.inputCylindricalFaces)['from'] == [10, 0, 40]


def test_partial_length_end_is_verified(thread_enum):
    ctx = Context()
    extract_thread(partial(), 't', 'Thread1', False, ctx)
    assert ctx.warnings == []


def test_partial_length_passes_model_schema(thread_enum):
    item = extract(partial())
    validate(dict(schema=MODEL_SCHEMA, source=dict(app='fusion', app_version='test', document='thread'),
                  units='mm', parameters=[], timeline=[item], bodies=[], warnings=[]))


@pytest.mark.parametrize('changes,reason', [
    (dict(inputCylindricalFaces=[shaft(), shaft()]), 'on several faces'),
    (dict(threadLength=fakes.param(0)), 'needs a positive length'),
    (dict(threadOffset=fakes.param(-.1)), 'needs a positive length'),
    (dict(threadLocation=None), 'start end is unavailable'),
    (dict(threadLocation=7), 'start end is not a recognized'),
    (dict(inputCylindricalFaces=[shaft([rim(0)])]), 'needs a cylinder with two circular ends'),
    (dict(inputCylindricalFaces=[shaft([])]), 'needs a cylinder with two circular ends'),
    (dict(inputCylindricalFaces=[shaft([rim(0), rim(2), rim(4)])]), 'needs a cylinder with two circular ends'),
])
def test_partial_length_refusals(thread_enum, changes, reason):
    with pytest.raises(Unsupported, match='ThreadFeature Thread1: partial length ' + reason):
        extract(partial(**changes))


def test_partial_length_without_fusion_enum_is_refused(monkeypatch):
    monkeypatch.setitem(sys.modules, 'adsk', None)
    with pytest.raises(Unsupported, match='partial length start end enum is unavailable'):
        extract(partial())


@pytest.mark.parametrize('full', [True, False])
def test_cosmetic_class_diameter_and_volume(thread_enum, full):
    import math
    item = extract(partial(isFullLength=full))
    assert item['kind'] == 'offset_faces'
    radius = 10 + item['distance_mm']
    assert radius == pytest.approx(9.8953, abs=.00005)
    assert math.pi * radius ** 2 * 40 == pytest.approx(12304.4840, abs=.0001)
    assert item['faces'] == [[10, 0, 20]]


@pytest.mark.parametrize('designation,cls', [('M21x2.5', '6g'), ('M20x2.5', '6H')])
def test_cosmetic_unknown_table_row_refused(designation, cls):
    info = NS(threadType='ISO Metric profile', threadDesignation=designation,
              threadClass=cls, isRightHanded=True)
    with pytest.raises(Unsupported, match='ThreadFeature Thread1: cosmetic thread designation/class'):
        extract(thread(threadInfo=info))


def test_modeled_partial_shape_refused(thread_enum):
    with pytest.raises(Unsupported, match='ThreadFeature Thread1: modeled partial thread shape is unverified'):
        extract(partial(isModeled=True))


def test_cosmetic_internal_face_refused():
    cylinder = shaft()
    cylinder.isParamReversed = True
    with pytest.raises(Unsupported, match='verified external cylinder'):
        extract(thread(inputCylindricalFaces=[cylinder]))


def test_full_cosmetic_never_reads_partial_properties():
    class FullThread:
        def __init__(self):
            self.__dict__.update(thread().__dict__)

        @property
        def threadLength(self):
            raise AssertionError('full length has no length')

        @property
        def threadOffset(self):
            raise AssertionError('full length has no offset')

    assert extract(FullThread())['kind'] == 'offset_faces'
