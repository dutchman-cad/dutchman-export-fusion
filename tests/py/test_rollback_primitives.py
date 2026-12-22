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
    if failures == 2:
        assert result[0]['kind'] == 'unsupported'
        assert "FilletFeature Round: Fusion couldn't roll its timeline to just before" in result[0]['reason']
    else:
        assert result[0]['kind'] == 'fillet'
        assert result[0]['edge_sets'][0]['radius_mm'] == 2
    assert calls == [1, 1]
    assert design.timeline.markerPosition == 1


def test_restore_after_refused_read():
    entries = [fakes.timeline_object(obj('FilletFeature', edgeSets=[]), 'Empty'),
               fakes.timeline_object(obj('FilletFeature', edgeSets=[]), 'Next')]
    design = fakes.fake_design(entries)
    original = entries[1].rollTo
    positions = []
    def roll(before):
        positions.append(design.timeline.markerPosition)
        if design.timeline.markerPosition != 2:
            return False
        return original(before)
    entries[1].rollTo = roll
    result = extract_timeline(design, Context())
    assert all(e['kind'] == 'unsupported' for e in result)
    assert positions == [0, 2]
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


def test_split_refused_when_both_rolls_fail():
    feature = obj('SplitBodyFeature', splitBody=NS(name='Stock'),
                  splittingTool=NS(geometry=NS(origin=pt(1, 0, 0), normal=pt(1, 0, 0))), bodies=[])
    entry = fakes.timeline_object(feature, 'Divide')
    design = fakes.fake_design([entry])
    def fail(before):
        design.timeline.markerPosition = 0
        raise RuntimeError("Didn't roll editing feature back")
    entry.rollTo = fail
    result, = extract_timeline(design, Context())
    assert result['kind'] == 'unsupported'
    assert "SplitBodyFeature Divide: Fusion couldn't roll its timeline to just before" in result['reason']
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


def framed_box(operation=3):
    import math
    axes = [(math.sqrt(.5), math.sqrt(.5), 0), (-math.sqrt(.5), math.sqrt(.5), 0), (0, 0, 1)]
    def world(p):
        return pt(*(sum(v*a[i] for v, a in zip(p, axes)) for i in range(3)))
    faces = []
    for i, axis in enumerate(axes):
        for end in (0, 2):
            corners = [p for p in itertools.product((0, 2), repeat=3) if p[i] == end]
            faces.append(NS(geometry=obj('Plane', normal=pt(*axis), origin=world(corners[0])),
                            vertices=[NS(geometry=world(p)) for p in corners]))
    return obj('BoxFeature', operation=operation, faces=faces, bodies=[])


@pytest.mark.parametrize('operation', [3, 1])
def test_rotated_box_operand(operation):
    result = features.extract_box(framed_box(operation), 't1', 'Block', False, Context())
    assert result['operation'] == ('new' if operation == 3 else 'cut')
    assert result['extent']['distance_mm'] == pytest.approx(20)


def test_mismatching_operand_faces():
    feature = framed_box()
    feature.faces[0].vertices[0].geometry = pt(9, 8, 7)
    with pytest.raises(features.Unsupported, match='mismatching'):
        features.extract_box(feature, 't1', 'Block', False, Context())


@pytest.mark.parametrize('kind', ['CylinderFeature', 'SphereFeature', 'TorusFeature'])
def test_curved_primitive_schema(kind):
    if kind == 'CylinderFeature':
        geometries = [obj('Cylinder', origin=pt(0, 0, 0), axis=pt(0, 1, 0), radius=2),
                      obj('Plane', origin=pt(0, 0, 0), normal=pt(0, 1, 0)),
                      obj('Plane', origin=pt(0, 3, 0), normal=pt(0, -1, 0))]
    elif kind == 'SphereFeature':
        geometries = [obj('Sphere', origin=pt(1, 2, 3), radius=2)]
    else:
        geometries = [obj('Torus', origin=pt(1, 2, 3), axis=pt(0, 1, 0), majorRadius=4, minorRadius=1)]
    feature = obj(kind, operation=0 if kind == 'CylinderFeature' else 3,
                  faces=[NS(geometry=g) for g in geometries], bodies=[])
    result = features.extract_primitive(feature, 't1', 'Primitive', False, Context())
    assert result['operation'] == ('join' if kind == 'CylinderFeature' else 'new')
    import json
    from pathlib import Path
    schema = json.loads((Path(__file__).parents[2] / 'model-schema/model.schema.json').read_text())
    jsonschema = pytest.importorskip('jsonschema')
    sketch, = result.pop('_path_sketches')
    for entry in (result, sketch):
        jsonschema.validate(entry, {'$ref': '#/$defs/timelineItem', '$defs': schema['$defs']})


@pytest.mark.parametrize('fields,reason', [
    ({'body_name': ''}, 'the name of the body it makes'),
    ({'_ends_on_model': True}, 'where its through-all side ends'),
    ({'kind': 'sheet_face'}, 'its sheet metal rule'),
    ({'kind': 'sheet_contour'}, 'its sheet metal rule'),
    ({'_width': True}, 'its flange width'),
    ({'kind': 'split'}, 'the bodies it makes'),
])
def test_result_reads_require_roll_after(monkeypatch, fields, reason):
    from extract import model
    entry = fakes.timeline_object(obj('ExtrudeFeature'), 'Result')
    design = fakes.fake_design([entry])
    calls = []
    def roll(before):
        calls.append(before)
        return before
    entry.rollTo = roll
    monkeypatch.setitem(model._FEATURES, 'ExtrudeFeature',
                        lambda *args: dict({'kind': 'extrude'}, **fields))
    result, = extract_timeline(design, Context())
    assert result['kind'] == 'unsupported'
    assert "Fusion couldn't roll its timeline to just after this feature" in result['reason']
    assert reason in result['reason']
    assert calls == [True, False, False]


@pytest.mark.parametrize('kind', ['Sketch', 'ConstructionPlane'])
def test_self_contained_reads_survive_refused_roll(kind):
    entity = (fakes.box_sketch() if kind == 'Sketch' else
              obj(kind, geometry=NS(origin=pt(0, 0, 2), normal=pt(0, 0, 1))))
    entry = fakes.timeline_object(entity, 'Self contained')
    design = fakes.fake_design([entry])
    entry.rollTo = lambda before: False
    ctx = Context()
    result, = extract_timeline(design, ctx)
    assert result['kind'] == ('sketch' if kind == 'Sketch' else 'construction_plane')
    assert any(note.startswith('Info: Self contained:') and
               'where it is the same' in note for note in ctx.warnings)


@pytest.mark.parametrize('count', [1, 20])
def test_successful_walk_only_resets_marker_at_end(count):
    from extract import model
    entries = [fakes.timeline_object(obj('FilletFeature', edgeSets=[]), str(i))
               for i in range(count)]
    design = fakes.fake_design(entries)
    class Timeline(fakes.Timeline):
        @property
        def markerPosition(self):
            return self.position
        @markerPosition.setter
        def markerPosition(self, value):
            self.position = value
            self.moves = getattr(self, 'moves', 0) + 1
    design.timeline = Timeline(entries)
    # Model timeline rolls separately from explicit marker assignments.
    for i, entry in enumerate(entries):
        def roll(before, i=i):
            design.timeline.position = i if before else i + 1
            return True
        entry.rollTo = roll
    design.timeline.moves = 0
    model.extract_timeline(design, Context())
    assert design.timeline.moves == 1
