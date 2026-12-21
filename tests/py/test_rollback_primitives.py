import itertools

import pytest
import fakes
from fakes import obj, pt, NS
from extract.common import Context
from extract.model import extract_timeline
from extract import features


@pytest.mark.parametrize('failures', [1, 2])
@pytest.mark.parametrize('raises', [False, True])
def test_fillet_roll_retry_and_definition(failures, raises):
    feature = obj('FilletFeature', edgeSets=[obj('ConstantRadiusFilletEdgeSet',
        radius=fakes.param(.2), edges=[NS(pointOnEdge=pt(1, 2, 3))])])
    entry = fakes.timeline_object(feature, 'Round')
    design = fakes.fake_design([entry])
    calls = []
    def roll(before):
        calls.append(design.timeline.markerPosition)
        design.timeline.markerPosition = 0
        if len(calls) <= failures:
            if raises:
                raise RuntimeError("Didn't roll editing feature back")
            return False
        return True
    entry.rollTo = roll
    result = extract_timeline(design, Context())
    assert result[0]['kind'] == 'fillet'
    assert result[0]['edge_sets'][0]['radius_mm'] == 2
    assert calls == [1, 1]
    assert design.timeline.markerPosition == 1


def test_restore_after_refused_read():
    entries = [fakes.timeline_object(obj('FilletFeature', edgeSets=[]), 'Empty'),
               fakes.timeline_object(obj('FilletFeature', edgeSets=[]), 'Next')]
    design = fakes.fake_design(entries)
    original = entries[1].rollTo
    def roll(before):
        assert design.timeline.markerPosition == 2
        return original(before)
    entries[1].rollTo = roll
    result = extract_timeline(design, Context())
    assert all(e['kind'] == 'unsupported' for e in result)
    assert design.timeline.markerPosition == 2


def box(operation=3):
    body = obj('BRepBody', name='Block',
        faces=[NS(geometry=obj('Plane')) for _ in range(6)],
        edges=[NS(geometry=obj('Line3D')) for _ in range(12)],
        vertices=[NS(geometry=pt(*p)) for p in itertools.product((1, 3), (2, 5), (0, 4))])
    return obj('BoxFeature', operation=operation, bodies=[body])


def test_box_exact_new_body():
    design = fakes.fake_design([fakes.timeline_object(box(), 'Block')])
    sketch, extrusion = extract_timeline(design, Context())
    assert sketch['plane']['origin'] == [10, 20, 0]
    assert sketch['lines'][1]['end'] == [20, 30]
    assert extrusion['kind'] == 'extrude'
    assert extrusion['extent']['distance_mm'] == 40
    assert extrusion['operation'] == 'new'
    assert extrusion['body_name'] == 'Block'
    import json
    from pathlib import Path
    jsonschema = pytest.importorskip('jsonschema')
    schema = json.loads((Path(__file__).parents[2] / 'model-schema' / 'model.schema.json').read_text())
    for item in (sketch, extrusion):
        jsonschema.validate(item, {'$ref': '#/$defs/timelineItem', '$defs': schema['$defs']})


@pytest.mark.parametrize('operation', [0, 1, 2])
def test_box_boolean_does_not_guess_operand(operation):
    with pytest.raises(features.Unsupported, match='original box operand'):
        features.extract_box(box(operation), 't1', 'Block', False, Context())


@pytest.mark.parametrize('kind', ['CylinderFeature', 'SphereFeature', 'TorusFeature'])
def test_unavailable_primitive_definition_names_missing_data(kind):
    design = fakes.fake_design([fakes.timeline_object(obj(kind), 'Primitive')])
    entry, = extract_timeline(design, Context())
    assert kind in entry['reason']
    assert 'operand dimensions and placement' in entry['reason']


def test_split_reads_definition_when_both_rolls_fail():
    feature = obj('SplitBodyFeature', splitBody=NS(name='Stock'),
                  splittingTool=NS(geometry=NS(origin=pt(1, 0, 0), normal=pt(1, 0, 0))), bodies=[])
    entry = fakes.timeline_object(feature, 'Divide')
    design = fakes.fake_design([entry])
    def fail(before):
        design.timeline.markerPosition = 0
        raise RuntimeError("Didn't roll editing feature back")
    entry.rollTo = fail
    result, = extract_timeline(design, Context())
    assert result['kind'] == 'split'
    assert result['body'] == 'Stock'
    assert result['plane'] == {'origin': [10, 0, 0], 'normal': [-1, 0, 0]}
    assert design.timeline.markerPosition == 1


def test_coil_missing_definition_remains_precise():
    design = fakes.fake_design([fakes.timeline_object(obj('CoilFeature'), 'Spring')])
    entry, = extract_timeline(design, Context())
    assert 'taperAngle' in entry['reason']


def test_box_rotated_corners_are_refused():
    feature = box()
    feature.bodies[0].vertices[0].geometry = pt(1.1, 2, 0)
    with pytest.raises(features.Unsupported, match='rotated operand placement'):
        features.extract_box(feature, 't1', 'Block', False, Context())
