"""Hole snapshots use evaluated geometry and retain cosmetic tap metadata."""
from types import SimpleNamespace as NS
import math
import pytest
import fakes
from extract.features import extract_hole, Unsupported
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


def test_cosmetic_tapped_hole():
    info = NS(threadType='ISO Metric profile', threadDesignation='M6x1',
              threadClass='6H', isRightHanded=True)
    item = extract(hole(tapInfo=info, isModeled=False))
    assert item['thread']['designation'] == 'M6x1'
    assert item['thread']['modeled'] is False
    assert item['diameter_mm'] == 5


@pytest.mark.parametrize('modeled', [True, None])
def test_modeled_tapped_hole_refused(modeled):
    with pytest.raises(Unsupported, match='Tap1: modeled or unknown tapped thread'):
        extract(hole(tapInfo=NS(), isModeled=modeled))


def test_oblique_to_object_refused():
    plane = NS(origin=NS(x=0, y=0, z=0), normal=NS(x=1, y=0, z=1))
    with pytest.raises(Unsupported, match='Tap1: oblique to-entity'):
        extract(hole(extentDefinition=obj('ToEntityHoleExtentDefinition', entity=NS(geometry=plane))))


@pytest.mark.parametrize('kind,expected', [(0, 'simple'), (1, 'counterbore'), (2, 'countersink')])
def test_shapes_keep_tip_angle(kind, expected):
    item = extract(hole(holeType=kind, tipAngle=fakes.param(math.radians(118)),
                        counterboreDiameter=fakes.param(1), counterboreDepth=fakes.param(.2),
                        countersinkDiameter=fakes.param(1), countersinkAngle=fakes.param(math.pi / 2)))
    assert item['hole_type'] == expected
    assert item['tip_angle_deg'] == pytest.approx(118)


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
    with pytest.raises(Unsupported, match='SketchPointHolePositionDefinition has no sketchPoint'):
        extract(hole('SketchPointHolePositionDefinition'))


def test_unknown_hole_type_refuses_by_name():
    with pytest.raises(Unsupported, match='Tap1: holeType 99'):
        extract(hole(holeType=99))
