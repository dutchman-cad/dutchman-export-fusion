"""Fusion source cylinder selections and lossless thread specifications."""
import math
import sys
from types import ModuleType, SimpleNamespace as NS
import pytest
import fakes
from test_extract import validate
from extract.common import Context
from extract.features import extract_thread, settle_thread, _partial_thread, Unsupported
from extract.model import MODEL_SCHEMA


def face(name='Shaft', radius=1, x=0, inside=False, axis=1):
    return NS(geometry=NS(objectType='adsk::core::Cylinder', radius=radius, origin=fakes.pt(x, 0, 0),
                          axis=fakes.pt(0, 0, axis)),
              isParamReversed=inside, body=NS(name=name), pointOnFace=fakes.pt(x + 1, 0, .1))


def thread(**kw):
    values = dict(inputCylindricalFaces=[face()], isModeled=False,
                  isFullLength=True, threadInfo=NS(threadType='ISO Metric profile',
                  threadDesignation='M20x2.5', threadClass='6g', isRightHanded=True))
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
              threadClass=cls, isRightHanded=True)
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
    after = shaft()
    after.geometry.radius = .989525
    item, = settle_thread(NS(faces=[after]), extract(partial()))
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


def test_modeled_partial_shape_refused(thread_enum):
    with pytest.raises(Unsupported, match='ThreadFeature Thread1: modeled partial thread shape is unverified'):
        extract(partial(isModeled=True))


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


def settled(before, after, **kw):
    item = extract(thread(inputCylindricalFaces=before, **kw))
    return settle_thread(NS(faces=after), item)


# Radii measured in Fusion for cylinders of the nominal diameter, 40 mm long.
@pytest.mark.parametrize('nominal,radius,volume', [
    (6, 2.942000, 1087.6651), (10, 4.925000, 3048.0517), (12, 5.916750, 4399.2263), (20, 9.895250, 12304.4840)])
def test_a_shaft_takes_the_size_fusion_gives_it(nominal, radius, volume):
    row, = settled([face(radius=nominal / 20)], [face(radius=radius / 10)])
    size = nominal / 2 + row['distance_mm']
    assert size == pytest.approx(radius, abs=5e-7)
    assert math.pi * size ** 2 * 40 == pytest.approx(volume, abs=1e-3)
    assert (row['id'], row['name'], row['faces']) == ('t', 'Thread1', [[10, 0, 1]]) and '_thread' not in row


def test_a_hole_that_gets_wider_moves_into_the_material():
    # The wall of a hole faces its axis, so a wider hole is a move against the face's outward side.
    row, = settled([face(radius=.24, inside=True)], [face(radius=.2517, inside=True)],
                   threadInfo=NS(threadType='ANSI Unified Screw Threads', threadDesignation='1/4-20 UNC',
                                 threadClass='2B', isRightHanded=True))
    assert row['distance_mm'] == pytest.approx(-.117)


def test_holes_of_different_sizes_take_one_step_each():
    before = [face(radius=.25, inside=True), face(radius=.25, x=3, inside=True), face(radius=.24, x=6, inside=True)]
    after = [face(radius=.2459, x=x, inside=True) for x in (0, 3, 6)]
    one, two = settled(before, after)
    assert one['distance_mm'] == pytest.approx(.041) and one['faces'] == [[10, 0, 1], [40, 0, 1]]
    assert two['distance_mm'] == pytest.approx(-.059) and two['faces'] == [[70, 0, 1]]
    assert (two['id'], two['name']) == ('t_2', 'Thread1 (2)')


def test_a_cylinder_that_has_the_size_already_needs_no_step():
    assert settled([face(radius=.2459, inside=True)], [face(radius=.2459, inside=True)]) == []


@pytest.mark.parametrize('after,reason', [
    ([], "doesn't give the cylinders it resized"),
    ([face(x=1)], 'not on the axis'),
    ([face(inside=True)], 'not on the axis'),
    ([NS(geometry=NS(objectType='adsk::core::Cone'))], "doesn't give the cylinders it resized"),
])
def test_a_cylinder_that_does_not_match_is_refused(after, reason):
    with pytest.raises(Unsupported, match=reason):
        settled([face()], after)


def test_a_flipped_axis_is_the_same_axis():
    assert len(settled([face()], [face(radius=.98, axis=-1)])) == 1


def test_a_thread_in_a_linked_design_is_refused():
    ctx = Context()
    ctx.read_only = True
    with pytest.raises(Unsupported, match='linked design can only be read at its end'):
        extract_thread(thread(), 't', 'Thread1', False, ctx)


def test_the_timeline_reads_the_size_just_after_the_thread():
    from extract import extract_design
    from test_extract import box_design
    design, _ = box_design()
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]

    def before(place):
        if design.timeline.markerPosition >= place:
            raise RuntimeError("3 : Didn't roll editing feature back.")
        return [face('Body1')]
    feature = type('Thread', (), {
        'objectType': 'adsk::fusion::ThreadFeature', 'isModeled': False, 'isFullLength': True,
        'threadInfo': thread().threadInfo,
        # As in Fusion: the input reads only before the step, and the faces it made only after it.
        'inputCylindricalFaces': property(lambda self: before(3)),
        'faces': property(lambda self: [face('Body1', radius=.98)] if design.timeline.markerPosition >= 3 else [])})()
    design.timeline = fakes.Timeline(entries + [fakes.timeline_object(feature, 'Thread1')])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assert model['timeline'][-1]['kind'] == 'offset_faces'
    assert model['timeline'][-1]['distance_mm'] == pytest.approx(-.2)
