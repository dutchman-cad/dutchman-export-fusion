"""Fusion source cylinder selections and lossless thread specifications."""
import sys
from types import ModuleType, SimpleNamespace as NS
import pytest
import fakes
from test_extract import box_design, validate
from extract.common import Context
from extract.features import extract_thread, _partial_thread, Unsupported
from extract.model import MODEL_SCHEMA, extract_design


def face(name='Shaft'):
    return NS(geometry=NS(objectType='adsk::core::Cylinder', radius=1), isParamReversed=False,
              body=NS(name=name), pointOnFace=NS(x=1, y=0, z=.1))


def thread(**kw):
    values = dict(inputCylindricalFaces=[face()], isModeled=False,
                  isFullLength=True, threadInfo=NS(threadType='ISO Metric profile',
                  threadDesignation='M20x2.5', threadClass='6g', isRightHanded=True, isInternal=False))
    values.update(kw)
    return NS(**values)


def extract(feature):
    return extract_thread(feature, 't', 'Thread1', False, Context())


@pytest.mark.parametrize('standard,designation,cls', [
    ('ISO Metric profile', 'M10x1.5', '6g'),
    ('ANSI Unified Screw Threads', '3/4-10 UNC', '2A'),
])
def test_full_modeled_shape_refused(standard, designation, cls):
    info = NS(threadType=standard, threadDesignation=designation,
              threadClass=cls, isRightHanded=True, isInternal=False)
    with pytest.raises(Unsupported, match='ThreadFeature Thread1: modeled full-length thread shape is unverified'):
        extract(thread(isModeled=True, threadInfo=info))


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


@pytest.mark.parametrize('designation,cls', [('M20', '6g'), ('M20x?', '6g'), ('M20x0', '6g'),
    ('M20x2.5', '6H'), ('M20x2.5', '5g'), ('M20x2.5', '6a')])
def test_cosmetic_unknown_table_row_refused(designation, cls):
    info = NS(threadType='ISO Metric profile', threadDesignation=designation,
              threadClass=cls, isRightHanded=True, isInternal=False)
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


# Published ISO 965-1 external major-diameter grade-6 tolerances and g deviations
# in micrometres. These are independent table expectations, not formula output.
@pytest.mark.parametrize('pitch,td,es', [
    (.5, 106, -20), (.7, 140, -22), (.8, 150, -24), (1, 180, -26),
    (1.25, 212, -28), (1.5, 236, -32), (1.75, 265, -34),
    (2, 280, -38), (2.5, 335, -42), (3, 375, -48),
])
def test_iso_major_diameter_table(pitch, td, es):
    from extract.thread_table import external_tolerances, major_diameter
    assert external_tolerances(pitch, 6, 'g') == (es, td)
    assert major_diameter('ISO Metric profile', f'M20x{pitch}', '6g') == pytest.approx(
        20 + (es - td / 2) / 1000)


@pytest.mark.parametrize('grade,td', [(4, 212), (6, 335), (8, 530)])
@pytest.mark.parametrize('position,es', [('e', -80), ('f', -56), ('g', -42), ('h', 0)])
def test_external_grades_and_positions(grade, td, position, es):
    from extract.thread_table import external_tolerances
    assert external_tolerances(2.5, grade, position) == ((es, td) if (grade, position) == (6, 'g') else None)


def test_measured_m20_and_other_nominal_diameter():
    from extract.thread_table import major_diameter
    assert major_diameter('ISO Metric profile', 'M20x2.5', '6g') == pytest.approx(19.7905)
    assert major_diameter('ISO Metric profile', 'M21x2.5', '6g') == pytest.approx(20.7905)


@pytest.mark.parametrize('nominal,designation,cls,radius,volume', [
    (6, 'M6x1', '6g', 2.942000, 1087.6651),
    (10, 'M10x1.5', '6g', 4.925000, 3048.0517),
    (12, 'M12x1.75', '4g6g', 5.916750, 4399.2263),
    (20, 'M20x2.5', '6g', 9.895250, 12304.4840),
])
def test_live_fusion_full_cosmetic_probes(nominal, designation, cls, radius, volume):
    import math
    cylinder = face()
    cylinder.geometry.radius = nominal / 20  # Fusion uses cm.
    info = NS(threadType='ISO Metric profile', threadDesignation=designation,
              threadClass=cls, isRightHanded=True, isInternal=False)
    item = extract(thread(threadInfo=info, inputCylindricalFaces=[cylinder]))
    assert item['kind'] == 'offset_faces'
    actual_radius = nominal / 2 + item['distance_mm']
    assert actual_radius == pytest.approx(radius, abs=.0000005)
    assert math.pi * actual_radius ** 2 * 40 == pytest.approx(volume, abs=.0001)


def test_two_part_class_uses_major_diameter_second():
    from extract.thread_table import major_diameter
    assert major_diameter('ISO Metric profile', 'M12x1.75', '4g6g') == pytest.approx(11.8335)
    assert major_diameter('ISO Metric profile', 'M12x1.75', '4g6g') == major_diameter(
        'ISO Metric profile', 'M12x1.75', '6g')
    assert major_diameter('ISO Metric profile', 'M12x1.75', '6g4g') is None
    assert major_diameter('ISO Metric profile', 'M12x1.75', '4g') is None


# Published ISO 965-1 minor-diameter limits of internal threads at 6H, in mm.
@pytest.mark.parametrize('designation,low,high', [
    ('M3x0.5', 2.459, 2.599), ('M4x0.7', 3.242, 3.422), ('M5x0.8', 4.134, 4.334),
    ('M6x1', 4.917, 5.153), ('M8x1.25', 6.647, 6.912), ('M10x1.5', 8.376, 8.676),
    ('M12x1.75', 10.106, 10.441), ('M20x2.5', 17.294, 17.744),
])
def test_internal_minor_diameter_limits(designation, low, high):
    from extract.thread_table import internal_tolerances, minor_diameter
    pitch = float(designation.split('x')[1])
    assert internal_tolerances(pitch, 6, 'H') == (0, round((high - low) * 1000))
    assert minor_diameter('ISO Metric profile', designation, '6H') == pytest.approx((low + high) / 2, abs=1e-9)


@pytest.mark.parametrize('pitch,grade,td1', [
    (1, 4, 150), (1, 5, 190), (1, 6, 236), (1, 7, 300), (1, 8, 375),
    (.5, 5, 112), (.5, 7, 180), (1.5, 5, 236), (1.5, 7, 375),
])
@pytest.mark.parametrize('position', ['G', 'H'])
def test_internal_grades_and_positions(pitch, grade, td1, position):
    from extract.thread_table import internal_tolerances
    ei = {.5: 20, 1: 26, 1.5: 32}[pitch] if position == 'G' else 0
    assert internal_tolerances(pitch, grade, position) == ((ei, td1) if (grade, position) == (6, 'H') else None)


@pytest.mark.parametrize('pitch,grade', [
    (.45, 7), (.75, 8), (1.1, 6), (0, 6), (1, 3),  # not in the table
    (.25, 5), (1.5, 8), (4.5, 7), (6, 8),  # table value not confirmed
])
def test_internal_tolerance_outside_the_table_is_refused(pitch, grade):
    from extract.thread_table import internal_tolerances
    assert internal_tolerances(pitch, grade, 'H') is None


def test_two_part_internal_class_uses_minor_diameter_second():
    from extract.thread_table import minor_diameter
    # 4.917 + 0.236 / 2, and 4.917 + 0.190 / 2.
    assert minor_diameter('ISO Metric profile', 'M6x1', '5H6H') is None
    assert minor_diameter('ISO Metric profile', 'M6x1', '6H5H') is None


def hole(radius_mm, x=0, reverse=True):
    """A hole face of the given radius around an axis at x (cm)."""
    return NS(geometry=NS(objectType='adsk::core::Cylinder', radius=radius_mm / 10),
              isParamReversed=reverse, body=NS(name='Plate'),
              pointOnFace=fakes.pt(x + radius_mm / 10, 0, .5))


def tapped(faces, designation='M6x1', cls='6H', standard='ISO Metric profile', internal=True, **kw):
    info = NS(threadType=standard, threadDesignation=designation, threadClass=cls,
              isRightHanded=True, isInternal=internal)
    return thread(threadInfo=info, inputCylindricalFaces=faces, **kw)


# Hole radii read in Fusion after the thread step.
@pytest.mark.parametrize('designation,start,distance', [
    ('M6x1', 3.0, 3.0 - 2.5175), ('M6x1', 3.25, 3.25 - 2.5175), ('M5x0.8', 2.5, 2.5 - 2.117),
    ('M6x1', 2.5, 2.5 - 2.5175),  # a hole drilled under size grows
])
@pytest.mark.parametrize('count', [1, 5, 7])
def test_internal_thread_resizes_every_hole(designation, start, distance, count):
    item = extract(tapped([hole(start, x) for x in range(count)], designation))
    assert (item['id'], item['name'], item['kind']) == ('t', 'Thread1', 'offset_faces')
    assert item['distance_mm'] == pytest.approx(distance, abs=1e-9)
    assert item['faces'] == [pytest.approx([10 * x + start, 0, 5]) for x in range(count)]
    assert '_steps_before' not in item


def test_internal_thread_with_two_start_radii_gives_two_steps():
    feature = tapped([hole(3, 0), hole(3.25, 2), hole(3, 4)], objectType='adsk::fusion::ThreadFeature')
    design, _ = box_design([fakes.timeline_object(feature, 'Thread1')])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    first, second = model['timeline'][2:]
    assert (first['id'], first['name'], second['id'], second['name']) == ('t3_1', 'Thread1_1', 't3', 'Thread1_2')
    assert first['faces'] == [pytest.approx([3, 0, 5]), pytest.approx([43, 0, 5])]
    assert second['faces'] == [pytest.approx([23.25, 0, 5])]
    assert first['distance_mm'] == pytest.approx(.4825)
    assert second['distance_mm'] == pytest.approx(.7325)
    assert all(set(step) == {'id', 'name', 'kind', 'suppressed', 'faces', 'distance_mm'}
               for step in (first, second))


@pytest.mark.parametrize('feature,reason', [
    (tapped([hole(3, reverse=False)]), 'internal thread needs a verified hole face'),
    (tapped([hole(3), hole(3, 2, reverse=None)]), 'internal thread needs a verified hole face'),
    (tapped([hole(3)], cls='6g', internal=False), 'cosmetic resize needs a verified external cylinder'),
    (tapped([hole(3)], internal=None), 'threadInfo.isInternal is unavailable'),
    (tapped([hole(3)], cls='6g'), 'cosmetic thread designation/class is not in the supported ISO 965-1 internal'),
    (tapped([hole(3)], designation='M6'), 'cosmetic thread designation/class is not in the supported ISO 965-1 internal'),
    (tapped([hole(3)], isModeled=True), 'modeled internal thread shape is unverified'),
    (tapped([hole(3)], isFullLength=False), 'partial-length internal thread shape is unverified'),
    (tapped([hole(3)], '1/4-20 UNC', '2B', 'ANSI Unified Screw Threads'),
     'internal ANSI Unified Screw Threads minor diameter is unverified'),
    (tapped([hole(float('nan'))]), 'cosmetic cylinder radius is unavailable'),
])
def test_internal_thread_refusals(feature, reason):
    with pytest.raises(Unsupported, match='ThreadFeature Thread1: ' + reason):
        extract(feature)


# Independent measured expectations, including all source fields.
import json
from pathlib import Path


@pytest.mark.parametrize('row', json.loads(Path(__file__).with_name('fusion_threads.json').read_text()))
def test_measured_thread_cylinders(row):
    from extract.thread_table import major_diameter, minor_diameter
    calculate = minor_diameter if row['internal'] else major_diameter
    assert calculate('ISO Metric profile', row['d'], row['c']) == pytest.approx(
        row['diameter'], abs=.0005, rel=0)


@pytest.mark.parametrize('cls', ['6g4g', '4g', '8g', '6e', '5H6H', '6G', '8H'])
def test_unoffered_thread_classes(cls):
    from extract.thread_table import major_diameter, minor_diameter
    assert major_diameter('ISO Metric profile', 'M6x1', cls) is None
    assert minor_diameter('ISO Metric profile', 'M6x1', cls) is None


@pytest.mark.parametrize('cls', ['6g', '4g6g', '6H'])
def test_unmeasured_thread_pitch(cls):
    from extract.thread_table import major_diameter, minor_diameter
    assert major_diameter('ISO Metric profile', 'M6x1.1', cls) is None
    assert minor_diameter('ISO Metric profile', 'M6x1.1', cls) is None
