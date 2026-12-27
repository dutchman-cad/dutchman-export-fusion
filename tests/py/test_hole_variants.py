"""Hole snapshots use evaluated geometry and retain cosmetic tap metadata."""
from types import SimpleNamespace as NS
import math
import pytest
import fakes
from extract.features import extract_hole, settle_tapped_hole, Unsupported
from extract.common import Context


def obj(kind, **kw):
    return NS(objectType='adsk::fusion::' + kind, **kw)


def hole(placement='PointHolePositionDefinition', **kw):
    values = dict(holeType=0, holePositionDefinition=obj(placement),
                  position=NS(x=1, y=2, z=3), direction=NS(x=0, y=0, z=-1),
                  extentDefinition=obj('DistanceHoleExtentDefinition', distance=fakes.param(1)),
                  holeDiameter=fakes.param(.5), tipAngle=fakes.param(math.pi))
    values.update(kw)
    return NS(**values)


def extract(feature):
    return extract_hole(feature, 'h', 'Tap1', False, Context())


@pytest.mark.parametrize('placement', ['PointHolePositionDefinition', 'ConcentricHolePositionDefinition', 'EdgeHolePositionDefinition'])
def test_evaluated_placement(placement):
    item = extract(hole(placement))
    assert item['positions'] == [[10, 20, 30]]
    assert item['direction'] == [0, 0, -1]
    assert item['extent']['distance_mm'] == 10


def test_unknown_placement_refuses_by_name():
    with pytest.raises(Unsupported, match='Tap1: placement FutureHolePositionDefinition'):
        extract(hole('FutureHolePositionDefinition'))


def tapped(radii, read_only=False, minor=.8526, **kw):
    """A tapped M10x1.5 hole whose side faces have `radii` (cm), extracted and settled."""
    info = NS(threadType='ISO Metric profile', threadDesignation='M10x1.5',
              threadClass='6H', isRightHanded=True, minorDiameter=minor)
    feature = hole(holeTapType=2, tappedHoleInfo=info, isModeled=False,
                   sideFaces=[NS(geometry=obj('Cylinder', radius=r)) for r in radii], **kw)
    feature.holeDiameter = fakes.param(.85)
    item = extract(feature)
    settle_tapped_hole(feature, item, item.pop('_tapped'), read_only)
    return item


@pytest.mark.parametrize('read_only', [False, True])
def test_cosmetic_tapped_hole_takes_the_diameter_it_cut(read_only):
    item = tapped([.4263], read_only)
    assert item['thread']['designation'] == 'M10x1.5'
    assert item['thread']['modeled'] is False
    assert item['diameter_mm'] == pytest.approx(8.526, abs=1e-9)


def test_tapped_counterbore_leaves_out_the_counterbore_face():
    item = tapped([.7, .4263], holeType=1, counterboreDiameter=fakes.param(1.4), counterboreDepth=fakes.param(.2))
    assert item['diameter_mm'] == pytest.approx(8.526, abs=1e-9)


@pytest.mark.parametrize('kwargs', [dict(radii=[]), dict(radii=[.425, .4263]),
                                    dict(radii=[.425], read_only=True),
                                    dict(radii=[.4263], read_only=True, minor=None)])
def test_tapped_hole_with_unproven_diameter_refused(kwargs):
    with pytest.raises(Unsupported, match='Tap1: the diameter Fusion cut'):
        tapped(**kwargs)


def test_modeled_tapped_hole_refused():
    with pytest.raises(Unsupported, match='Tap1: modeled or unknown tapped thread'):
        extract(hole(holeTapType=2, isModeled=True))


def unstated(kinds, read_only=False, suppressed=False):
    """A tapped hole on which Fusion gives no isModeled, with faces of the `kinds`."""
    info = NS(threadType='ISO Metric profile', threadDesignation='M10x1.5',
              threadClass='6H', isRightHanded=True, minorDiameter=.8526)
    faces = [NS(geometry=obj(kind, radius=.4263)) for kind in kinds]
    feature = hole(holeTapType=2, tappedHoleInfo=info, faces=faces, sideFaces=faces)
    item = extract_hole(feature, 't1', 'Tap1', suppressed, NS(read_only=read_only))
    settle_tapped_hole(feature, item, item.pop('_tapped'), read_only)
    return item


@pytest.mark.parametrize('read_only', [False, True])
def test_an_unstated_thread_on_plain_faces_is_cosmetic(read_only):
    item = unstated(['Cylinder', 'Cone'], read_only)
    assert item['thread']['modeled'] is False
    assert item['diameter_mm'] == pytest.approx(8.526, abs=1e-9)


@pytest.mark.parametrize('kinds, options, reason', [
    (['Cylinder', 'NurbsSurface'], {}, 'its faces are Cylinder, NurbsSurface'),
    ([], {}, 'the diameter|its faces are not given'),
    (['Cylinder', 'NurbsSurface'], {'read_only': True}, 'its faces are Cylinder, NurbsSurface'),
    (['Cylinder'], {'suppressed': True}, 'modeled or unknown'),
])
def test_an_unstated_thread_that_nothing_shows_is_cosmetic_is_refused(kinds, options, reason):
    with pytest.raises(Unsupported, match=reason):
        unstated(kinds, **options)


def cut_volume(item, thickness):
    """The volume in mm3 that the hole of `item` takes out of a block, worked out from its own numbers."""
    r = item['diameter_mm'] / 2
    through = item['extent']['type'] == 'through_all'
    deep = thickness if through else item['extent']['distance_mm']  # to where the hole is still full width
    volume = math.pi * r * r * deep
    if not through and item['tip_angle_deg'] < 180:
        volume += math.pi * r ** 3 / math.tan(math.radians(item['tip_angle_deg'] / 2)) / 3
    if 'counterbore_diameter_mm' in item:
        wide = item['counterbore_diameter_mm'] / 2
        volume += math.pi * (wide * wide - r * r) * item['counterbore_depth_mm']
    if 'countersink_diameter_mm' in item:
        wide = item['countersink_diameter_mm'] / 2
        tall = (wide - r) / math.tan(math.radians(item['countersink_angle_deg'] / 2))
        volume += math.pi * tall * (wide * wide + wide * r + r * r) / 3 - math.pi * r * r * tall
    return volume


BLIND = obj('DistanceExtentDefinition', distance=fakes.param(1.2))
THROUGH = obj('AllExtentDefinition')
M6, M10 = ('M6x1', .5, .5035, .25175), ('M10x1.5', .85, .8526, .4263)


@pytest.mark.parametrize('size, faces, options, before, after', [
    # Fusion's own faces and volumes (cm3) of a 12 x 3 x 2 cm block, one hole after the other.
    (M6, [('Cylinder', .25175), ('Cone', .12546421238256236)], dict(extentDefinition=BLIND), 72.0, 71.75103086310507),
    (M6, [('Plane', None), ('Cylinder', .25175)], dict(extentDefinition=BLIND, tipAngle=fakes.param(math.pi)),
     71.75103086310507, 71.51210119644655),
    (M10, [('Cylinder', .4263)], dict(extentDefinition=THROUGH), 71.51210119644655, 70.37024731198959),
    (M6, [('Cylinder', .5), ('Plane', None), ('Cylinder', .25175)],
     dict(extentDefinition=THROUGH, holeType=1, counterboreDiameter=fakes.param(1.0), counterboreDepth=fakes.param(.4)),
     70.37024731198959, 69.73751515775257),
    (M6, [('Cone', .375), ('Cylinder', .25175)],
     dict(extentDefinition=THROUGH, holeType=2, countersinkDiameter=fakes.param(1.0),
          countersinkAngle=fakes.param(math.pi / 2)), 69.73751515775257, 69.27453641187356),
], ids=['drill tip', 'flat bottom', 'through', 'counterbore', 'countersink'])
@pytest.mark.parametrize('read_only', [False, True])
def test_a_tapped_hole_takes_out_what_fusion_takes_out(size, faces, options, before, after, read_only):
    name, drill, minor, radius = size
    made = [NS(geometry=obj(kind, **({} if r is None else {'radius': r}))) for kind, r in faces]
    feature = hole(**{'tipAngle': fakes.param(math.radians(118)), **options}, holeTapType=2, faces=made,
                   sideFaces=[f for f in made if getattr(f.geometry, 'radius', None) == radius],
                   tappedHoleInfo=NS(threadType='ISO Metric profile', threadDesignation=name, threadClass='6H',
                                     isRightHanded=True, minorDiameter=minor))
    feature.holeDiameter = fakes.param(drill)  # the tap drill, which Fusion doesn't cut
    context = Context()
    context.read_only = read_only
    item = extract_hole(feature, 't1', 'Tap1', False, context)
    settle_tapped_hole(feature, item, item.pop('_tapped'), read_only)
    assert item['diameter_mm'] == pytest.approx(20 * radius, abs=1e-9)
    assert cut_volume(item, 20) == pytest.approx((before - after) * 1000, rel=1e-8)


def test_taper_tapped_hole_refused():
    with pytest.raises(Unsupported, match='Tap1: taper tapped hole'):
        extract(hole(holeTapType=3))


def test_oblique_to_object_refused():
    plane = NS(origin=NS(x=0, y=0, z=0), normal=NS(x=1, y=0, z=1))
    with pytest.raises(Unsupported, match='Tap1: oblique to-entity'):
        extract(hole(extentDefinition=obj('ToEntityHoleExtentDefinition', entity=NS(geometry=plane))))


@pytest.mark.parametrize('kind,expected', [(0, 'simple'), (1, 'counterbore'), (2, 'countersink')])
def test_shapes_keep_tip_angle(kind, expected):
    # A counterbore only has a flat bottom in the script, so its tip is 180 degrees here.
    angle = 180 if kind == 1 else 118
    item = extract(hole(holeType=kind, tipAngle=fakes.param(math.radians(angle)),
                        counterboreDiameter=fakes.param(1), counterboreDepth=fakes.param(.2),
                        countersinkDiameter=fakes.param(1), countersinkAngle=fakes.param(math.pi / 2)))
    assert item['hole_type'] == expected
    assert item['tip_angle_deg'] == pytest.approx(angle)


@pytest.mark.parametrize('placement', ['SketchPointHolePositionDefinition', 'SketchPointsHolePositionDefinition'])
@pytest.mark.parametrize('kind', [0, 1, 2])
@pytest.mark.parametrize('extent', ['DistanceHoleExtentDefinition', 'AllHoleExtentDefinition', 'ToEntityHoleExtentDefinition'])
def test_sketch_point_holes(placement, kind, extent):
    sketch = NS(transform=fakes.transform((2, 3, 4), (0, 1, 0), (0, 0, 1), (1, 0, 0)))
    points = [NS(worldGeometry=fakes.pt(2, 3, 4), parentSketch=sketch),
              NS(worldGeometry=fakes.pt(2, 5, 6), parentSketch=sketch)]
    definition = (obj(placement, sketchPoint=points[0]) if placement.startswith('SketchPointHole')
                  else obj(placement, sketchPoints=points))
    feature = hole(holePositionDefinition=definition, holeType=kind,
                   extentDefinition=obj(extent, distance=fakes.param(1),
                       entity=NS(geometry=NS(origin=fakes.pt(1, 0, 0), normal=fakes.pt(1, 0, 0)))),
                   counterboreDiameter=fakes.param(1), counterboreDepth=fakes.param(.2),
                   countersinkDiameter=fakes.param(1), countersinkAngle=fakes.param(math.pi / 2))
    del feature.direction
    item = extract(feature)
    assert item['positions'] == ([[20, 30, 40]] if placement.startswith('SketchPointHole')
                                 else [[20, 30, 40], [20, 50, 60]])
    assert item['direction'] == [-1, 0, 0]
    assert item['diameter_mm'] == 5
    assert item['tip_angle_deg'] == pytest.approx(180)
    assert item['extent'] == ({'type': 'through_all'} if extent == 'AllHoleExtentDefinition'
                              else {'type': 'distance', 'distance_mm': 10})
    if kind == 1:
        assert item['counterbore_diameter_mm'] == 10
        assert item['counterbore_depth_mm'] == 2
    if kind == 2:
        assert item['countersink_diameter_mm'] == 10
        assert item['countersink_angle_deg'] == pytest.approx(90)


def test_single_sketch_point_missing_refuses_by_name():
    with pytest.raises(Unsupported, match='hole Tap1: its SketchPointHolePositionDefinition position gives no sketch point'):
        extract(hole('SketchPointHolePositionDefinition'))


def test_unknown_hole_type_refuses_by_name():
    with pytest.raises(Unsupported, match='hole Tap1: hole type 99 is not supported'):
        extract(hole(holeType=99))


def counterbore(**kw):
    return hole(holeType=1, tipAngle=fakes.param(math.radians(118)),
                counterboreDiameter=fakes.param(1), counterboreDepth=fakes.param(.2), **kw)


def test_blind_counterbore_keeps_its_drill_tip():
    ctx = Context()
    item = extract_hole(counterbore(), 'h', 'Tap1', False, ctx)
    assert item['extent']['type'] == 'distance'
    assert item['tip_angle_deg'] == pytest.approx(118)
    assert (item['diameter_mm'], item['counterbore_diameter_mm'], item['counterbore_depth_mm']) == (5, 10, 2)
    assert not any('drill tip' in warning for warning in ctx.warnings)


def test_blind_counterbores_at_two_depths_each_keep_the_drill_tip():
    drill = to_plane([(0, 0, 3), (1, 0, 2)], holeType=1,
                     counterboreDiameter=fakes.param(1), counterboreDepth=fakes.param(.2))
    item = extract(drill)
    steps = [item, *item['_more_steps']]
    assert [step['extent']['distance_mm'] for step in steps] == [10, 20]
    for step in steps:
        assert step['hole_type'] == 'counterbore'
        assert step['tip_angle_deg'] == pytest.approx(118)


def test_through_counterbore_leaves_the_drill_tip_out_and_says_so():
    ctx = Context()
    item = extract_hole(counterbore(extentDefinition=obj('AllHoleExtentDefinition')), 'h', 'Tap1', False, ctx)
    assert item['extent'] == {'type': 'through_all'}
    assert 'tip_angle_deg' not in item
    assert (item['diameter_mm'], item['counterbore_diameter_mm'], item['counterbore_depth_mm']) == (5, 10, 2)
    assert any('118 degree drill tip' in warning for warning in ctx.warnings)


def to_plane(points, offset=None, **kw):
    """Holes drilled down (-z) from `points` (cm) to the plane z = 1 cm."""
    sketch = NS(transform=fakes.transform((0, 0, 3), (1, 0, 0), (0, 1, 0), (0, 0, 1)))
    target = NS(geometry=NS(origin=fakes.pt(0, 0, 1), normal=fakes.pt(0, 0, 1)))
    return hole(objectType='adsk::fusion::HoleFeature', name='Drill',
                holePositionDefinition=obj('SketchPointsHolePositionDefinition', sketchPoints=[
                    NS(worldGeometry=fakes.pt(*p), parentSketch=sketch) for p in points]),
                tipAngle=fakes.param(math.radians(118)),
                extentDefinition=obj('OneSideToExtentDefinition', toEntity=target, toEntityOffset=offset), **kw)


def drill_model(points, *after):
    from extract import extract_design
    from test_extract import box_design
    drill = to_plane(points)
    entries = [fakes.timeline_object(drill, 'Drill')]
    entries += [fakes.timeline_object(make(drill), name) for name, make in after]
    return extract_design(fakes.fake_app(), box_design(entries)[0])


@pytest.mark.parametrize('points', [[(0, 0, 3), (1, 0, 2), (2, 0, 3)], [(1, 0, 2), (0, 0, 3), (2, 0, 3)]])
def test_positions_with_different_depths_become_one_step_per_depth(points):
    from test_extract import validate
    model = drill_model(points)
    first, second = model['timeline'][2:]
    # 2 cm down to 1 cm is 10 mm; 3 cm down to 1 cm is 20 mm.
    assert (first['id'], first['name']) == ('t3', 'Drill_d1')
    assert first['extent'] == {'type': 'distance', 'distance_mm': 10}
    assert first['positions'] == [[10, 0, 20]]
    assert (second['id'], second['name']) == ('t3_d2', 'Drill_d2')
    assert second['extent'] == {'type': 'distance', 'distance_mm': 20}
    assert second['positions'] == [[0, 0, 30], [20, 0, 30]]
    for step in (first, second):
        assert step['kind'] == 'hole' and step['hole_type'] == 'simple'
        assert step['diameter_mm'] == 5
        assert step['tip_angle_deg'] == pytest.approx(118)
        assert step['direction'] == [0, 0, -1]
    validate(model)


def test_position_at_or_past_the_target_refuses_by_name():
    with pytest.raises(Unsupported, match='Tap1: to-entity hole with a position at or past its target'):
        extract(to_plane([(0, 0, 3), (1, 0, 1)]))


@pytest.mark.parametrize('offset', [fakes.param(.2), fakes.param(-.2)])
def test_offset_from_the_target_refuses_by_name(offset):
    with pytest.raises(Unsupported, match='Tap1: to-entity hole with an offset from its target'):
        extract(to_plane([(0, 0, 3)], offset))


def test_zero_offset_from_the_target_is_exported():
    assert extract(to_plane([(0, 0, 3)], fakes.param(0)))['extent']['distance_mm'] == 20


def mirror(seed):
    plane = NS(geometry=NS(origin=fakes.pt(5, 0, 0), normal=fakes.pt(1, 0, 0)))
    return obj('MirrorFeature', mirrorPlane=plane, inputEntities=[seed])


def pattern(seed):
    axis = NS(geometry=NS(direction=fakes.pt(0, 1, 0)))
    return obj('RectangularPatternFeature', inputEntities=[seed], patternDistanceType=1,
               directionOneEntity=axis, quantityOne=fakes.param(2), distanceOne=fakes.param(1),
               quantityTwo=fakes.param(1))


def test_mirror_and_pattern_repeat_every_step_of_a_split_hole():
    model = drill_model([(0, 0, 3), (1, 0, 2)], ('Mirror', mirror), ('Pattern', pattern))
    mirrored, patterned = model['timeline'][-2:]
    assert mirrored['features'] == ['Drill_d1', 'Drill_d2']
    assert patterned['parameters']['features'] == ['Drill_d1', 'Drill_d2']


@pytest.mark.parametrize('make', [mirror, pattern])
def test_repeating_a_split_hole_with_several_holes_in_a_step_refuses_by_name(make):
    model = drill_model([(0, 0, 3), (1, 0, 2), (2, 0, 3)], ('Copy', make))
    assert model['timeline'][-1]['kind'] == 'unsupported'
    assert 'it repeats Drill, which is exported as one step per depth' in model['timeline'][-1]['reason']


@pytest.mark.parametrize('kw,message', [
    (dict(position=None), 'gives no hole position or direction'),
    (dict(holePositionDefinition=obj('SketchPointsHolePositionDefinition', sketchPoints=[])), 'a hole with no position'),
    (dict(extentDefinition=obj('OneSideToExtentDefinition')), 'did not provide a target entity'),
    (dict(extentDefinition=obj('ToEntityHoleExtentDefinition', entity=NS(geometry=obj('Cylinder')))),
     'hole up to an object: Fusion does not give the plane it ends at'),
    (dict(extentDefinition=obj('ToEntityHoleExtentDefinition', entity=NS(geometry=NS(
        origin=fakes.pt(5, 0, 0), normal=fakes.pt(1, 0, 0))))), 'direction is parallel to target'),
    (dict(extentDefinition=obj('FutureExtentDefinition')), 'this hole extent: FutureExtentDefinition'),
])
def test_holes_that_stay_refused(kw, message):
    with pytest.raises(Unsupported, match=message):
        extract(hole(**kw))


def point(x, y, z):
    return NS(x=x, y=y, z=z)


def at_center(edge_geometry, position=(1, 1, 1), edges=1):
    """A hole placed at center: the circle is below the face the hole starts on."""
    named = {f'named{i}': fakes.obj('BRepEdge', geometry=edge_geometry) for i in range(edges)}
    definition = obj('AtCenterHolePositionDefinition', planarEntity=obj('BRepFace'), **named)
    return obj('HoleFeature', holeType=0, holePositionDefinition=definition, position=point(*position),
               direction=point(0, 0, -1), holeDiameter=fakes.param(0.4),
               extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)))


def circle(center=(1, 1, 0.5), normal=(0, 0, 1), kind='Circle3D'):
    return obj(kind, center=point(*center), normal=point(*normal))


@pytest.mark.parametrize('kind', ['Circle3D', 'Arc3D'])
def test_a_hole_at_center_takes_the_center_of_the_edge_it_names(kind):
    feature = at_center(circle(kind=kind))
    entry = extract_hole(feature, 'h1', 'Hole1', False, Context())
    assert (entry['positions'], entry['direction']) == ([[10, 10, 10]], [0, 0, -1])


@pytest.mark.parametrize('feature, suppressed, reason', [
    (at_center(circle(), position=(1.1, 1, 1)), False, "isn't at the center"),
    (at_center(circle(normal=(0, 1, 0))), False, "doesn't run along the axis"),
    (at_center(circle(kind='Ellipse3D')), False, 'is Ellipse3D, not circular'),
    (at_center(circle(), edges=0), False, "doesn't name one edge"),
    (at_center(circle(), edges=2), False, "doesn't name one edge"),
    (at_center(circle()), True, 'just before the step'),
])
def test_a_hole_at_center_that_is_not_proven_stays_out(feature, suppressed, reason):
    with pytest.raises(Unsupported) as refused:
        extract_hole(feature, 'h1', 'Hole1', suppressed, Context())
    assert 'AtCenterHolePositionDefinition' in str(refused.value) and reason in str(refused.value)


def by_offsets(position=(1, 0.5, 2), direction=(0, 0, -1), **changed):
    """A hole on the plane z = 2 cm, 1 cm from an edge along Y and 0.5 cm from one along X."""
    def edge(a, b, kind='Line3D'):
        return obj('BRepEdge', geometry=obj(kind, startPoint=point(*a), endPoint=point(*b)))
    names = {'planarEntity': obj('BRepFace', geometry=obj('Plane', origin=point(3, 3, 2), normal=point(0, 0, 1))),
             'edgeOne': edge((0, 0, 2), (0, 4, 2)), 'offsetOne': fakes.param(1),
             'edgeTwo': edge((0, 0, 2), (4, 0, 2)), 'offsetTwo': fakes.param(-0.5), **changed}
    definition = obj('PlaneAndOffsetsHolePositionDefinition',
                     **{key: value for key, value in names.items() if value is not None})
    return obj('HoleFeature', holeType=0, holePositionDefinition=definition, position=point(*position),
               direction=point(*direction), holeDiameter=fakes.param(0.4),
               extentDefinition=obj('DistanceExtentDefinition', distance=fakes.param(1)))


@pytest.mark.parametrize('changed', [
    {}, {'edgeTwo': None, 'offsetTwo': None},
    {'planarEntity': obj('ConstructionPlane', geometry=obj('Plane', origin=point(0, 0, 2), normal=point(0, 0, -1)))},
])
def test_a_hole_by_offsets_is_placed_where_they_put_it(changed):
    entry = extract_hole(by_offsets(**changed), 'h1', 'Hole1', False, Context())
    assert (entry['positions'], entry['direction']) == ([[10, 5, 20]], [0, 0, -1])


SLANTED = obj('BRepEdge', geometry=obj('Line3D', startPoint=point(0, 0, 2), endPoint=point(0, 4, 3)))
ROUND = obj('BRepEdge', geometry=circle())


@pytest.mark.parametrize('feature, suppressed, reason', [
    (by_offsets(position=(1.1, 0.5, 2)), False, "stated distance from the first edge"),
    (by_offsets(position=(1, 0.6, 2)), False, "stated distance from the second edge"),
    (by_offsets(position=(1, 0.5, 1)), False, "isn't on the plane"),
    (by_offsets(direction=(1, 0, 0)), False, "square to the plane"),
    (by_offsets(edgeOne=ROUND), False, "first edge isn't straight"),
    (by_offsets(edgeOne=SLANTED), False, "first edge isn't parallel"),
    (by_offsets(planarEntity=obj('BRepFace', geometry=obj('Cylinder'))), False, "isn't flat"),
    (by_offsets(planarEntity=None), False, "doesn't give the plane"),
    (by_offsets(edgeOne=None), False, "doesn't give its first edge"),
    (by_offsets(offsetTwo=None), False, "doesn't give the distance from its second edge"),
    (by_offsets(), True, 'just before the step'),
])
def test_a_hole_by_offsets_that_is_not_proven_stays_out(feature, suppressed, reason):
    with pytest.raises(Unsupported) as refused:
        extract_hole(feature, 'h1', 'Hole1', suppressed, Context())
    assert 'PlaneAndOffsetsHolePositionDefinition' in str(refused.value) and reason in str(refused.value)


def mouth_face(x, low, high, slanted=False, kind='Cylinder', radius=.2):
    class Evaluator:
        def getParameterExtents(self):
            return True, 0, 1

        def getPointAtParameter(self, at):
            return True, fakes.pt(x + .2, 0, low)

        def getStrokes(self, *args):
            return True, [fakes.pt(x + .2, 0, low),
                          fakes.pt(x - .2, 0, low + (.1 if slanted else 0))]
    class Bottom(Evaluator):
        def getStrokes(self, *args):
            return True, [fakes.pt(x + .2, 0, high), fakes.pt(x - .2, 0, high)]
    return NS(geometry=obj(kind, origin=fakes.pt(x, 0, 0), axis=fakes.pt(0, 0, 1), radius=radius),
              edges=[NS(evaluator=Evaluator()), NS(evaluator=Bottom())])


def mouth_read(positions, faces, **fields):
    from extract.features import settle_hole_mouth
    entry = dict(id='t1', name='Drill', kind='hole', suppressed=False, hole_type='simple',
                 direction=[0, 0, 1], positions=positions, diameter_mm=4,
                 extent={'type': 'distance', 'distance_mm': 8}, **fields)
    return settle_hole_mouth(NS(sideFaces=faces), entry, Context())


def test_air_before_hole_is_removed_from_depth():
    item = mouth_read([[0, 0, 0]], [mouth_face(0, .4, .8)])
    assert item['positions'] == [[0, 0, 4]]
    assert item['extent']['distance_mm'] == 4


@pytest.mark.parametrize('z,slanted', [(4, False), (5, False), (0, True)])
def test_on_inside_and_slanted_mouth_keep_existing_reading(z, slanted):
    item = mouth_read([[0, 0, z]], [mouth_face(0, .4, .8, slanted)])
    assert item['positions'] == [[0, 0, z]]
    assert item['extent']['distance_mm'] == 8


def test_air_gaps_split_positions_by_remaining_depth():
    item = mouth_read([[0, 0, 0], [10, 0, 0]], [mouth_face(0, .4, .8), mouth_face(1, .2, .8)])
    assert [s['extent']['distance_mm'] for s in [item, *item['_more_steps']]] == [4, 6]


def test_counterbore_depth_loses_air_gap():
    from extract.features import settle_hole_mouth
    entry = mouth_read([[0, 0, 0]], [])
    entry.update(hole_type='counterbore', counterbore_depth_mm=6, counterbore_diameter_mm=8)
    item = settle_hole_mouth(NS(sideFaces=[mouth_face(0, .4, .8, radius=.4), mouth_face(0, .8, 1)]), entry, Context())
    assert item['counterbore_depth_mm'] == 2
    entry['counterbore_depth_mm'] = 3
    with pytest.raises(Unsupported, match='no remaining counterbore depth'):
        settle_hole_mouth(NS(sideFaces=[mouth_face(0, .4, .8, radius=.4), mouth_face(0, .8, 1)]), entry, Context())


@pytest.mark.parametrize('head', [True, False])
@pytest.mark.parametrize('hole_type,fields', [
    ('counterbore', {'counterbore_depth_mm': 3, 'counterbore_diameter_mm': 8}),
    ('countersink', {'countersink_diameter_mm': 8, 'countersink_angle_deg': 90}),
])
def test_a_head_on_the_part_is_not_a_gap(hole_type, fields, head):
    """The narrow cylinder starts below the head, whether or not Fusion lists the head's face."""
    from extract.features import settle_hole_mouth
    entry = {**mouth_read([[0, 0, 0]], []), 'hole_type': hole_type, **fields}
    kind = 'Cone' if hole_type == 'countersink' else 'Cylinder'
    tip = mouth_face(0, .8, .8, kind='Cone')
    tip.edges.pop()
    faces = [mouth_face(0, .3, .8), tip] + ([mouth_face(0, 0, .3, kind=kind, radius=.4)] if head else [])
    assert settle_hole_mouth(NS(sideFaces=faces), dict(entry), Context()) == entry


def test_a_countersink_in_the_air_is_refused():
    from extract.features import settle_hole_mouth
    entry = {**mouth_read([[0, 0, 0]], []), 'hole_type': 'countersink'}
    with pytest.raises(Unsupported, match='a countersink starts in the air'):
        settle_hole_mouth(NS(sideFaces=[mouth_face(0, .1, .3, kind='Cone')]), entry, Context())


def test_supporting_sketch_face_proves_no_roll_needed():
    from extract.features import _hole_on_sketch_face
    evaluator = NS(getParameterAtPoint=lambda p: (True, 0), isParameterOnFace=lambda p: True)
    face = obj('BRepFace', geometry=obj('Plane', origin=fakes.pt(0, 0, 0), normal=fakes.pt(0, 0, 1)),
               evaluator=evaluator)
    assert _hole_on_sketch_face([NS(worldGeometry=fakes.pt(0, 0, 0),
                                        parentSketch=NS(referencePlane=face))])


class LostPosition:
    def __init__(self, **fields):
        self.__dict__.update(hole().__dict__)
        self.__dict__.update(fields)

    @property
    def holePositionDefinition(self):
        raise RuntimeError('2 : InternalValidationError : holePostionDef')


@pytest.mark.parametrize('kind,fields', [
    (0, {}),
    (0, {'extentDefinition': obj('AllHoleExtentDefinition')}),
    (1, {'counterboreDiameter': fakes.param(.8), 'counterboreDepth': fakes.param(.2)}),
    (2, {'countersinkDiameter': fakes.param(.8), 'countersinkAngle': fakes.param(math.pi / 2)}),
])
def test_lost_definition_faces_can_be_tried(kind, fields):
    from extract.features import settle_lost_hole_position
    faces = [mouth_face(0, 0, 1, radius=.25)]
    if kind == 1:
        faces = [mouth_face(0, .2, 1, radius=.25), mouth_face(0, 0, .2, radius=.4)]
    if kind == 2:
        faces.append(mouth_face(0, 0, .2, kind='Cone'))
    for face in faces:
        for edge in face.edges:
            edge.geometry = obj('Arc3D')
    feature = LostPosition(holeType=kind, sideFaces=faces, direction=fakes.pt(0, 0, 1), **fields)
    entry = extract(feature)
    why = entry.pop('_lost_hole_position')
    ctx = Context()
    with pytest.raises(Unsupported, match="Fusion doesn't give how the hole is positioned"):
        settle_lost_hole_position(feature, dict(entry), ctx, why)
    ctx.trying = True
    result = settle_lost_hole_position(feature, entry, ctx, why)
    assert result['positions'] == [[0, 0, 0]]


def test_lost_definition_three_axes_and_wrong_diameter():
    from extract.features import settle_lost_hole_position
    faces = [mouth_face(x, 0, 1, radius=.25) for x in (0, 1, 2)]
    for face in faces:
        for edge in face.edges:
            edge.geometry = obj('Circle3D')
    feature = LostPosition(sideFaces=faces, direction=fakes.pt(0, 0, 1))
    entry = extract(feature)
    result = settle_lost_hole_position(feature, entry, Context(), entry.pop('_lost_hole_position'))
    assert result['positions'] == [[0, 0, 0], [10, 0, 0], [20, 0, 0]]
    result['diameter_mm'] = 6
    ctx = Context()
    ctx.trying = True
    with pytest.raises(Unsupported):
        settle_lost_hole_position(feature, result, ctx, 'unreadable position')


def test_suppressed_lost_definition_keeps_evaluated_position():
    item = extract_hole(LostPosition(), 'h', 'Hole1', True, Context())
    assert item['suppressed'] and item['positions'] == [[10, 20, 30]]
    assert '_lost_hole_position' not in item


def test_lost_definition_tapped_hole_retains_thread():
    from extract.features import settle_lost_hole_position
    face = mouth_face(0, 0, 1, radius=.25)
    for edge in face.edges:
        edge.geometry = obj('Circle3D')
    feature = LostPosition(direction=fakes.pt(0, 0, 1), sideFaces=[face],
                           holeTapType=2, isModeled=False,
                           tappedHoleInfo=NS(threadType='Metric', threadDesignation='M6x1',
                                             threadClass='6H', isRightHanded=True))
    entry = extract(feature)
    settle_tapped_hole(feature, entry, entry.pop('_tapped'), False)
    result = settle_lost_hole_position(feature, entry, Context(), entry.pop('_lost_hole_position'))
    assert result['thread']['designation'] == 'M6x1'


def test_lost_definition_without_evaluated_direction_requires_trial():
    from extract.features import settle_lost_hole_position
    face = mouth_face(0, 0, 1, radius=.25)
    for edge in face.edges:
        edge.geometry = obj('Circle3D')
    feature = LostPosition(position=None, direction=None, sideFaces=[face])
    entry = extract(feature)
    ctx = Context()
    ctx.trying = True
    result = settle_lost_hole_position(feature, entry, ctx, entry.pop('_lost_hole_position'))
    assert result['positions'] == [[0, 0, 0]]


def edge_drill(whole, **fields):
    from extract import edge_holes
    face = mouth_face(0, .4, .8)
    for edge in face.edges:
        edge.geometry = obj('Circle3D' if whole else 'Arc3D')
    entry = dict(id='t1', name='Drill', kind='hole', suppressed=False, hole_type='simple', direction=[0, 0, 1],
                 positions=[[0, 0, 0]], diameter_mm=4, extent={'type': 'distance', 'distance_mm': 8},
                 tip_angle_deg=118, **fields)
    edge_holes.settle(NS(sideFaces=[face]), entry)
    return entry


def test_a_hole_across_the_edge_of_a_plate_is_also_a_turned_cut():
    way, = edge_drill(False)['other_ways']
    sketch, cut = way['steps']
    assert way['if_shape_differs'] and cut['name'] == 'Drill' and cut['operation'] == 'cut'
    corners = [line['start'] for line in sketch['lines']]
    # The tip is a cone of 118 degrees below the full depth of 8 mm.
    assert corners[1] == pytest.approx([8 + 2 / math.tan(math.radians(59)), 0])
    assert corners[2:] == [[8, 2], [0, 2]]
    plane = sketch['plane']
    assert plane['origin'] == [0, 0, 0] and plane['x_dir'] == [0, 0, 1]
    assert sum(a * b for a, b in zip(plane['x_dir'], plane['y_dir'])) == 0
    assert cut['axis']['entity'] == 'l1' and cut['axis']['direction'] == [0, 0, 1]


def test_a_hole_with_a_whole_mouth_needs_no_other_way():
    assert 'other_ways' not in edge_drill(True)


def test_two_holes_across_an_edge_are_a_cut_each():
    from extract import edge_holes
    steps = edge_drill(False)
    steps = {**{k: v for k, v in steps.items() if k != 'other_ways'}, 'positions': [[0, 0, 0], [0, 0, 1]]}
    face = mouth_face(0, .4, .8)
    for edge in face.edges:
        edge.geometry = obj('Arc3D')
    edge_holes.settle(NS(sideFaces=[face]), steps)
    assert [s['name'] for s in steps['other_ways'][0]['steps'] if s['kind'] == 'revolve'] == ['Drill_1', 'Drill_2']


@pytest.mark.parametrize('radius, center, other', [(.1, (0, 0, .8), True), (.2, (0, 0, .8), False), (.1, (.05, 0, .8), False),
                                                    (.1, (0, 0, 0), False)])
def test_a_hole_around_a_narrower_one_is_also_a_turned_cut(radius, center, other):
    from extract import edge_holes
    entry = {k: v for k, v in edge_drill(True).items() if k != 'other_ways'}
    wall = mouth_face(0, 0, .8)
    rim = NS(geometry=obj('Circle3D', radius=radius, center=fakes.pt(*center)))
    floor = NS(geometry=obj('Plane'), edges=[rim])
    for edge in wall.edges:
        edge.faces, edge.geometry = [wall, floor], obj('Circle3D', radius=.2, center=fakes.pt(0, 0, 0))
    edge_holes.settle(NS(sideFaces=[wall]), entry)
    assert ('other_ways' in entry) is other
