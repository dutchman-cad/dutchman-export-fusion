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


def _plate_face():
    """A flat model face 40 x 30 mm, 20 mm up, that faces up."""
    corners = [pt(0, 0, 2), pt(4, 0, 2), pt(4, 3, 2), pt(0, 3, 2)]
    edges = [obj('BRepEdge', geometry=obj('Line3D', startPoint=a, endPoint=b))
             for a, b in zip(corners, corners[1:] + corners[:1])]
    return obj('BRepFace', geometry=obj('Plane', origin=pt(0, 0, 2), normal=pt(0, 0, 1)),
               loops=[obj('BRepLoop', isOuter=True, edges=edges)])


def _flat(z):
    return NS(geometry=obj('Plane', origin=pt(0, 0, z), normal=pt(0, 0, 1)))


def _extrude(operation, extent, **attrs):
    return obj('ExtrudeFeature', profile=_plate_face(), operation=operation, extentDefinition=extent,
               participantBodies=[NS(name='Plate', boundingBox=NS(minPoint=pt(0, 0, 0), maxPoint=pt(4, 3, 2)))],
               bodies=[NS(name='Block')], **attrs)


def _recorded(entry):
    """The rolls Fusion is asked for on this entry: True is just before it, False just after."""
    calls, roll = [], entry.rollTo

    def recorded(before):
        calls.append(before)
        return roll(before)
    entry.rollTo = recorded
    return calls


THROUGH = dict(objectType='adsk::fusion::ThroughAllExtentDefinition')


@pytest.mark.parametrize('operation', [0, 3])
@pytest.mark.parametrize('direction,extent', [
    # The face is at 20 mm and the ends at 50 and 5 mm: 30 mm up, 15 mm down.
    (0, {'type': 'distance', 'distance_mm': 30, 'direction': 'positive'}),
    (2, {'type': 'two_sides', 'distance_mm': 30, 'distance2_mm': 15}),
])
def test_through_all_from_a_model_face_is_measured_from_the_face_read_before(operation, direction, extent):
    feature = _extrude(operation, NS(direction=direction, **THROUGH), endFaces=[_flat(5)],
                       startFaces=[_flat(.5)])
    design = fakes.fake_design([fakes.timeline_object(feature, 'Boss')])
    ctx = Context()
    sketch, entry = extract_timeline(design, ctx)
    assert entry['kind'] == 'extrude', entry
    assert sketch['plane']['origin'] == [0, 0, 20]
    plane = sketch['plane']
    starts = [[o + line['start'][0] * x + line['start'][1] * y for o, x, y in
               zip(plane['origin'], plane['x_dir'], plane['y_dir'])] for line in sketch['lines']]
    assert starts == [[0, 0, 20], [40, 0, 20], [40, 30, 20], [0, 30, 20]]
    assert entry['extent'] == extent
    assert entry['body_name'] == ('Block' if operation == 3 else None)
    assert entry['targets'] == ['Plate']
    assert 'Extrude profile captured from a model face' in ctx.warnings
    assert design.timeline.markerPosition == 1


DISTANCE = obj('DistanceExtentDefinition', distance=fakes.param(1))


@pytest.mark.parametrize('operation,extent,rolls', [
    (0, DISTANCE, [True]),
    (1, DISTANCE, [True]),
    (2, DISTANCE, [True]),
    (3, DISTANCE, [True, False]),
    (0, NS(direction=0, **THROUGH), [True, False]),
    (1, NS(direction=1, **THROUGH), [True]),
    (3, NS(direction=0, **THROUGH), [True, False]),
])
def test_an_extrude_rolls_once_per_side_it_needs(operation, extent, rolls):
    feature = _extrude(operation, extent, endFaces=[_flat(5)])
    entry = fakes.timeline_object(feature, 'Boss')
    design = fakes.fake_design([entry])
    calls = _recorded(entry)
    assert extract_timeline(design, Context())[-1]['kind'] == 'extrude'
    assert calls == rolls


def test_a_step_read_after_itself_does_not_roll_there_again():
    entry = fakes.timeline_object(box(), 'Block')
    design = fakes.fake_design([entry])
    calls = _recorded(entry)
    assert extract_timeline(design, Context())[-1]['body_name'] == 'Block'
    assert calls == [False]


class FreshHandles:
    """A timeline entry whose feature object is only good until the timeline moves again."""

    def __init__(self, feature, name, spoiled):
        self.feature, self.name, self.isSuppressed, self.spoiled = feature, name, False, spoiled

    @property
    def entity(self):
        # The index is this entry's place in the timeline: the marker just before it.
        marker = self.timeline.markerPosition
        entry = self

        class Handle:
            def __getattr__(self, name):
                if entry.timeline.markerPosition != marker and name in entry.spoiled:
                    return entry.spoiled[name]()
                return getattr(entry.feature, name)
        return Handle()


def _refuse():
    raise RuntimeError('2 : InternalValidationError : res')


def _edge(x):
    return obj('BRepEdge', pointOnEdge=pt(x, 0, 1))


@pytest.mark.parametrize('kind', ['extrude', 'chamfer'])
def test_the_feature_is_asked_for_again_after_the_timeline_moved(kind):
    if kind == 'extrude':
        feature = _extrude(3, DISTANCE)
        spoiled = {'profile': _refuse, 'bodies': _refuse}
    else:
        chamfer_set = lambda edges: [obj('EqualDistanceChamferEdgeSet', distance=fakes.param(.1), edges=edges)]
        feature = obj('ChamferFeature', edgeSets=chamfer_set([_edge(1), _edge(2)]))
        spoiled = {'edgeSets': lambda: chamfer_set([])}
    entry = FreshHandles(feature, 'Step', spoiled)
    design = fakes.fake_design([entry])
    entry.timeline = design.timeline
    result = extract_timeline(design, Context())[-1]
    assert result['kind'] == kind, result
    if kind == 'extrude':
        assert result['body_name'] == 'Block'
        assert result['extent']['distance_mm'] == 10
    else:
        assert result['edges'] == [[10, 0, 10], [20, 0, 10]]
        assert result['distance_mm'] == 1
    assert design.timeline.markerPosition == 1


def test_chamfer_edges_are_read_before_it_with_one_roll():
    feature = obj('ChamferFeature', edgeSets=[obj('EqualDistanceChamferEdgeSet',
        distance=fakes.param(.1), edges=[_edge(x) for x in range(6)])])
    entry = fakes.timeline_object(feature, 'Chamfer')
    design = fakes.fake_design([entry])
    with pytest.raises(RuntimeError, match="Didn't roll editing feature back"):
        entry.entity.edgeSets[0].edges
    calls = _recorded(entry)
    result, = extract_timeline(design, Context())
    assert result['edges'] == [[10 * x, 0, 10] for x in range(6)]
    assert calls == [True]


@pytest.mark.parametrize('edges,reason', [
    ([], 'Fusion gave none'),
    ([_edge(1), obj('BRepFace')], 'it also selects BRepFace'),
])
def test_chamfer_refusal_says_what_the_selection_held(edges, reason):
    feature = obj('ChamferFeature', edgeSets=[obj('EqualDistanceChamferEdgeSet',
        distance=fakes.param(.1), edges=edges)])
    design = fakes.fake_design([fakes.timeline_object(feature, 'Chamfer')])
    result, = extract_timeline(design, Context())
    assert result['kind'] == 'unsupported'
    assert 'chamfer requires explicit edge selections; ' + reason in result['reason']


def test_marker_returns_after_a_result_read_fails():
    class Broken:
        objectType = 'adsk::fusion::ExtrudeFeature'
        endFaces = property(lambda self: _refuse())

        def __getattr__(self, name):
            return getattr(good, name)
    good = _extrude(0, NS(direction=0, **THROUGH))
    design = fakes.fake_design([fakes.timeline_object(Broken(), 'Boss'),
                                fakes.timeline_object(_extrude(0, DISTANCE), 'Next')])
    result = extract_timeline(design, Context())
    refused = [entry['name'] for entry in result if entry['kind'] == 'unsupported']
    assert refused == ['Boss']
    assert result[-1]['name'] == 'Next' and result[-1]['kind'] == 'extrude'
    assert design.timeline.markerPosition == 2


def test_extrude_broken_in_fusion_stays_refused():
    class Broken:
        objectType = 'adsk::fusion::ExtrudeFeature'
        profile = property(lambda self: _plate_face())
        operation = extentDefinition = extentOne = startExtent = property(lambda self: _refuse())
    design = fakes.fake_design([fakes.timeline_object(Broken(), 'Boss')])
    result, = extract_timeline(design, Context())
    assert result['kind'] == 'unsupported'
    assert design.timeline.markerPosition == 1
