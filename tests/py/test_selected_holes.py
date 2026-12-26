"""Round face selections become finite, independent cuts only in a trial."""

import json
import math
from pathlib import Path

import pytest

import fakes
from fakes import NS, obj, pt
from extract import features, selected_holes, versions
from extract.common import Context
from extract.model import _face_seeds, _extract_part
from test_extract import box_design, _made_pocket


def circle(body, x, z, radius):
    return obj('BRepEdge', body=body, faces=[], geometry=obj(
        'Circle3D', center=pt(x, 0, z), normal=pt(0, 0, 1), radius=radius))


def face(body, kind, rims, area, center, **surface):
    result = obj('BRepFace', body=body, geometry=obj(kind, **surface), edges=rims,
                 area=area, centroid=pt(*center), isParamReversed=True)
    for rim in rims:
        rim.faces.append(result)
    return result


def hole(x=1, counterbore=False, bottom=None, radius=.2, body=None):
    """A hole along Z, from z=0 to 1 cm, optionally with a wider first segment."""
    body = body if body is not None else NS(name='Body1', isSolid=True)
    levels = [(0, radius), (1, radius)]
    if counterbore:
        levels = [(0, .4), (.3, .4), (.3, radius), (1, radius)]
    rims = [circle(body, x, z, r) for z, r in levels]
    faces = []
    for a, b in zip(rims, rims[1:]):
        za, zb = a.geometry.center.z, b.geometry.center.z
        ra, rb = a.geometry.radius, b.geometry.radius
        if za == zb:
            faces.append(face(body, 'Plane', [a, b], math.pi * abs(ra**2 - rb**2), (x, 0, za),
                              origin=pt(x, 0, za), normal=pt(0, 0, -1)))
        else:
            faces.append(face(body, 'Cylinder', [a, b], 2 * math.pi * ra * (zb - za), (x, 0, (za + zb)/2),
                              origin=pt(x, 0, za), axis=pt(0, 0, 1), radius=ra))
    if bottom == 'flat':
        faces.append(face(body, 'Plane', [rims[-1]], math.pi * radius**2, (x, 0, 1),
                          origin=pt(x, 0, 1), normal=pt(0, 0, -1)))
    elif bottom == 'cone':
        height = .1
        cone = face(body, 'Cone', [rims[-1]], math.pi * radius * math.hypot(radius, height), (x, 0, 1.03),
                    origin=pt(x, 0, 1), axis=pt(0, 0, 1))
        cone.pointOnFace = pt(x + radius/2, 0, 1 + height/2)
        cone.evaluator = NS(getNormalAtPoint=lambda point: (True, pt(-height, 0, -radius)))
        faces.append(cone)
    return faces


def rectangular(faces, count=4, **changes):
    values = dict(inputEntities=faces, patternDistanceType=1, quantityOne=fakes.param(count),
                  quantityTwo=fakes.param(1), distanceOne=fakes.param(2),
                  directionOneEntity=obj('ConstructionAxis', geometry=obj(
                      'InfiniteLine3D', origin=pt(0, 0, 0), direction=pt(1, 0, 0))),
                  suppressedElementsIds=[], patternElements=fakes.pattern_elements(
                      [fakes.shift(2 * i) for i in range(count)]))
    return obj('RectangularPatternFeature', **{**values, **changes})


def circular(faces, **changes):
    values = dict(inputEntities=faces, quantity=fakes.param(4), totalAngle=fakes.param(2 * math.pi),
                  axis=obj('ConstructionAxis', geometry=obj(
                      'InfiniteLine3D', origin=pt(0, 0, 0), direction=pt(0, 0, 1))),
                  suppressedElementsIds=[], patternElements=fakes.pattern_elements([
                      fakes.matrix(features._pattern_turn([0, 0, 0], [0, 0, 1], i * math.pi/2)) for i in range(4)]))
    values.update(changes)
    for element in values['patternElements']:
        element.faces = [obj('BRepFace', geometry=f.geometry, area=f.area, centroid=pt(*[
            geometry_dot(element.transform, row, f.centroid) for row in range(3)])) for f in faces]
    return obj('CircularPatternFeature', **values)


def geometry_dot(matrix, row, center):
    return sum(matrix.getCell(row, col) * value for col, value in enumerate(
        [center.x, center.y, center.z, 1]))


def seeds(pattern, trying=True, source_kind='BaseFeature', extra=(), earlier=None):
    source = obj(source_kind, faces=[*pattern.inputEntities, *extra])
    ctx = Context()
    ctx.place, ctx.trying = 2, trying
    ctx.face_hole_rows = []
    earlier = earlier if earlier is not None else [(NS(entity=source), source,
        dict(name='Seed', kind='base_step' if source_kind == 'BaseFeature' else 'extrude', operation='cut'))]
    result = _face_seeds(None, NS(rollTo=lambda before: True), 0, pattern, earlier, False,
                         tries=lambda why: ctx.tries('Copies', why), ctx=ctx)
    return result, ctx


def reading(pattern, **changes):
    sources, ctx = seeds(pattern, **changes)
    reader = features.extract_circular_pattern if pattern.objectType.endswith('CircularPatternFeature') else (
        features.extract_rectangular_pattern)
    entry = reader(pattern, 't3', 'Copies', False, ctx, seeds=sources)
    features.settle_pattern(pattern, entry, entry.pop('_pattern'))
    return ctx.face_hole_rows, entry, ctx


def test_through_hole_from_a_base_feature_in_a_row_of_four():
    rows, entry, ctx = reading(rectangular(hole()))
    assert len(rows) == 1 and rows[0]['kind'] == 'hole'
    assert rows[0]['extent'] == dict(type='distance', distance_mm=10)
    assert rows[0]['positions'] == [[10, 0, 0]]
    assert rows[0]['diameter_mm'] == 4 and rows[0]['tip_angle_deg'] == 180
    assert entry['parameters']['features'] == [rows[0]['name']]
    assert entry['parameters']['count1'] == 4 and entry['parameters']['spacing1'] == 20
    assert ctx.tried == ['Copies']


def test_first_reading_keeps_the_base_feature_refusal():
    with pytest.raises(features.Unsupported) as refusal:
        seeds(rectangular(hole()), trying=False)
    assert str(refusal.value) == 'pattern of faces: Seed made them, and a BaseFeature can\'t be repeated as a feature'


def test_counterbore_in_two_by_three_grid_with_one_suppressed_copy():
    faces = hole(counterbore=True)
    elements = []
    for i in range(2):
        for j in range(3):
            hidden = (i, j) == (1, 1)
            elements.append(NS(isSuppressed=hidden, transform=fakes.shift(2*i, 3*j), faces=[] if hidden else [
                obj('BRepFace', geometry=f.geometry, area=f.area,
                    centroid=pt(f.centroid.x + 2*i, 3*j, f.centroid.z)) for f in faces]))
    pattern = rectangular(faces, count=2, quantityTwo=fakes.param(3), distanceTwo=fakes.param(3),
                          directionTwoEntity=obj('ConstructionAxis', geometry=obj(
                              'InfiniteLine3D', origin=pt(0, 0, 0), direction=pt(0, 1, 0))),
                          suppressedElementsIds=['hidden'], patternElements=elements)
    rows, entry, _ = reading(pattern)
    assert [(r['diameter_mm'], r['extent']['distance_mm']) for r in rows] == [(8, 3), (4, 7)]
    assert entry['parameters']['features'] == [r['name'] for r in rows]
    assert entry['parameters']['skip'] == [5]
    assert (entry['parameters']['count1'], entry['parameters']['count2']) == (2, 3)


def test_extruded_hole_changed_by_a_cosmetic_thread_uses_its_current_radius():
    faces = hole(radius=.25)
    extrude = obj('ExtrudeFeature', faces=faces)
    thread = obj('ThreadFeature', faces=faces, isModeled=False)
    earlier = [(NS(entity=e), e, dict(name=n, kind=k, operation='cut')) for e, n, k in [
        (extrude, 'Pocket', 'extrude'), (thread, 'Thread', 'offset_faces')]]
    rows, _, ctx = reading(rectangular(faces), earlier=earlier)
    assert rows[0]['diameter_mm'] == 5
    assert 'Pocket and Thread both made or changed a selected face' in ctx.warnings[0]


@pytest.mark.parametrize('bottom', ['flat', 'cone'])
def test_circular_pattern_of_a_blind_hole(bottom):
    rows, entry, _ = reading(circular(hole(bottom=bottom)))
    assert entry['parameters']['count'] == 4
    assert entry['parameters']['axis'] == dict(origin=[0, 0, 0], dir=[0, 0, 1])
    assert rows[0]['extent'] == dict(type='distance', distance_mm=10)
    assert rows[0]['tip_angle_deg'] == pytest.approx(180 if bottom == 'flat' else math.degrees(2*math.atan(2)))


def test_two_distinct_holes_account_for_all_selected_faces():
    body = NS(name='Body1', isSolid=True)
    rows, _, _ = reading(rectangular(hole(body=body) + hole(x=2, body=body, bottom='flat')))
    assert [r['positions'] for r in rows] == [[[10, 0, 0]], [[20, 0, 0]]]
    assert len({r['name'] for r in rows}) == 2


def test_extra_flat_face_keeps_the_same_refusal():
    faces = hole()
    extra = face(faces[0].body, 'Plane', [], 1, (0, 0, 0), origin=pt(0, 0, 0), normal=pt(0, 0, 1))
    with pytest.raises(features.Unsupported) as refusal:
        seeds(rectangular([*faces, extra]))
    assert str(refusal.value) == 'pattern of faces: Seed made them, and a BaseFeature can\'t be repeated as a feature'


def test_slot_keeps_the_same_refusal():
    # Two half-round ends joined by straight walls, open at both z=0 and z=1.
    faces = hole() + hole(x=2)
    for wall in faces:
        for rim in wall.edges:
            rim.geometry.objectType = 'Arc3D'
        wall.area /= 2
    for y in (-.2, .2):
        faces.append(face(faces[0].body, 'Plane', [obj('BRepEdge', faces=[], geometry=obj(
            'Line3D', startPoint=pt(1, y, 0), endPoint=pt(2, y, 0)))], 1, (1.5, y, .5),
            origin=pt(1, y, 0), normal=pt(0, 1, 0)))
    with pytest.raises(features.Unsupported) as refusal:
        seeds(rectangular(faces))
    assert str(refusal.value) == 'pattern of faces: Seed made them, and a BaseFeature can\'t be repeated as a feature'


def test_proven_feature_reading_never_tries_holes(monkeypatch):
    faces = hole()
    source = obj('HoleFeature', name='Seed', faces=faces)
    def unexpected(*args):
        pytest.fail('the proven reading must be used')
    monkeypatch.setattr(selected_holes, 'pattern', unexpected)
    class Timeline:
        def rollTo(self, before):
            return True
    step = Timeline()
    step.entity = source
    result, ctx = seeds(rectangular(faces), earlier=[(step, source, dict(name='Seed', kind='hole'))])
    assert result == [source] and ctx.tried == [] and ctx.face_hole_rows == []


@pytest.mark.parametrize('changes', [dict(quantityOne=None), dict(distanceOne=None),
                                   dict(directionOneEntity=None), dict(quantityOne=fakes.param(1.5)),
                                   dict(distanceOne=fakes.param(float('nan')))])
def test_unreadable_pattern_values_keep_the_original_refusal(changes):
    with pytest.raises(features.Unsupported) as refusal:
        seeds(rectangular(hole(), **changes))
    assert str(refusal.value) == 'pattern of faces: Seed made them, and a BaseFeature can\'t be repeated as a feature'


@pytest.mark.parametrize('changes', [dict(axis=None), dict(quantity=None), dict(totalAngle=None)])
def test_unreadable_circular_pattern_values_keep_the_original_refusal(changes):
    with pytest.raises(features.Unsupported) as refusal:
        seeds(circular(hole(bottom='flat'), **changes))
    assert str(refusal.value) == 'pattern of faces: Seed made them, and a BaseFeature can\'t be repeated as a feature'


def test_periodic_wall_with_a_seam_is_still_a_whole_cylinder():
    faces = hole()
    faces[0].edges.append(obj('BRepEdge', faces=[faces[0]], geometry=obj('Line3D')))
    rows, _ = selected_holes.read(faces, 't3_faces')
    assert rows[0]['extent']['distance_mm'] == 10


@pytest.mark.parametrize('value', [float('nan'), float('inf'), 0, -.2])
def test_invalid_cylinder_radius_is_refused(value):
    faces = hole()
    faces[0].geometry.radius = value
    assert selected_holes.read(faces, 't3_faces') is None


def test_an_unselected_curved_continuation_is_not_a_whole_hole():
    faces = hole()
    faces[0].edges[-1].faces.append(obj('BRepFace', geometry=obj('Cylinder')))
    assert selected_holes.read(faces, 't3_faces') is None


def test_a_cylindrical_surface_body_is_not_a_hole():
    faces = hole()
    faces[0].body.isSolid = False
    assert selected_holes.read(faces, 't3_faces') is None


@pytest.mark.parametrize('change', ['shaft', 'partial', 'area', 'gap', 'ring', 'bottom', 'axis'])
def test_incomplete_or_nonround_selections_are_not_holes(change):
    faces = hole(counterbore=True, bottom='flat')
    if change == 'shaft':
        faces[0].isParamReversed = False
    elif change == 'partial':
        faces[0].edges[0].geometry.objectType = 'Arc3D'
    elif change == 'area':
        faces[0].area *= .9
    elif change == 'gap':
        faces.pop(1)
    elif change == 'ring':
        faces[1].area *= .5
    elif change == 'bottom':
        faces[-1].area *= .5
    else:
        faces[2].geometry.axis = pt(0, 1, 0)
    assert selected_holes.read(faces, 't3_faces') is None


@pytest.mark.parametrize('property_name', ['geometry', 'edges', 'area', 'isParamReversed', 'body'])
def test_refused_properties_do_not_escape_the_reader(property_name):
    original = hole()[0]
    class Bad:
        def __getattr__(self, key):
            if key == property_name:
                raise RuntimeError('unavailable')
            return getattr(original, key)
    assert selected_holes.read([Bad()], 't3_faces') is None


def test_trial_rows_reach_the_timeline_and_first_reading_stays_refused():
    faces = hole()
    pocket = _made_pocket([*faces, fakes.face('Plane', 1, (0, 0, 0))])
    design, _ = box_design([fakes.timeline_object(pocket, 'Pocket'),
                            fakes.timeline_object(rectangular(faces), 'Copies')])
    first = versions.Reading()
    part = _extract_part(fakes.fake_app(), design, reading=first)
    assert 'only some of the faces of Pocket are selected (1 of 2)' in part['timeline'][-1]['reason']
    assert first.ctx.tried == ['Copies']
    trial = _extract_part(fakes.fake_app(), design, reading=versions.Reading(trying=True))
    assert [r['kind'] for r in trial['timeline']][-2:] == ['hole', 'rectangular_pattern']
    assert trial['timeline'][-1]['parameters']['features'] == [trial['timeline'][-2]['name']]
    assert design.timeline.markerPosition == design.timeline.count
    jsonschema = pytest.importorskip('jsonschema')
    schema = json.loads((Path(__file__).parents[2] / 'model-schema' / 'model.schema.json').read_text(encoding='utf-8'))
    # The schema itself is checked elsewhere; validate this reading without
    # repeating the expensive schema check for this one stand-in part.
    jsonschema.validators.validator_for(schema)(schema).validate(trial)


def test_failed_placement_keeps_the_original_refusal_without_leaking_cuts():
    faces = hole()
    pocket = _made_pocket([*faces, fakes.face('Plane', 1, (0, 0, 0))])
    pattern = rectangular(faces, patternElements=fakes.pattern_elements([fakes.shift(0), fakes.shift(7)]))
    design, _ = box_design([fakes.timeline_object(pocket, 'Pocket'), fakes.timeline_object(pattern, 'Copies')])
    trial = _extract_part(fakes.fake_app(), design, reading=versions.Reading(trying=True))
    assert 'only some of the faces of Pocket are selected (1 of 2)' in trial['timeline'][-1]['reason']
    assert all(not r['id'].endswith('_hole1') for r in trial['timeline'])
