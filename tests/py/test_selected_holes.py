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
from test_start_shape import Design, fusion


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


def grid(faces, count1, count2=1, spacing=2):
    return rectangular(faces, count=count1, distanceOne=fakes.param(spacing),
                       quantityTwo=fakes.param(count2), distanceTwo=fakes.param(3),
                       directionTwoEntity=obj('ConstructionAxis', geometry=obj(
                           'InfiniteLine3D', origin=pt(0, 0, 0), direction=pt(0, 1, 0))),
                       patternElements=fakes.pattern_elements([
                           fakes.shift(spacing*i, 3*j) for i in range(count1) for j in range(count2)]))


@pytest.mark.parametrize('count1,count2,spacing', [(5, 1, 3), (7, 1, 2), (3, 2, 4)])
def test_thin_wall_holes_changed_by_thread(count1, count2, spacing):
    body = NS(name='Body1', isSolid=True)
    faces = hole(body=body) + hole(x=2, body=body)
    for wall in faces:
        wall.edges[-1].geometry.center.z = .2
        wall.area *= .2
    sources = [obj('ExtrudeFeature', faces=faces), obj('ThreadFeature', faces=faces, isModeled=False)]
    earlier = [(NS(entity=e), e, dict(name=n, kind=k, operation='cut')) for e, n, k in zip(
        sources, ['Pocket', 'Thread'], ['extrude', 'offset_faces'])]
    rows, entry, _ = reading(grid(faces, count1, count2, spacing), earlier=earlier)
    assert len(rows) == 2
    assert all(r['extent'] == dict(type='distance', distance_mm=2) for r in rows)
    assert (entry['parameters']['count1'], entry['parameters'].get('count2', 1)) == (count1, count2)


def test_near_and_far_walls_of_tube_stay_separate_finite_cuts():
    body = NS(name='Body1', isSolid=True)
    near, far = hole(body=body), hole(body=body)
    for edge in far[0].edges:
        edge.geometry.center.z += 2
    far[0].geometry.origin.z += 2
    rows, _, _ = reading(rectangular(near + far))
    assert [r['positions'] for r in rows] == [[[10, 0, 0]], [[10, 0, 20]]]
    assert all(r['extent'] == dict(type='distance', distance_mm=10) for r in rows)


def chamfered_hole(body=None, x=1):
    faces = hole(body=body, x=x, counterbore=True)
    mouth = faces[0].edges[0]
    outer = circle(faces[0].body, x, -.1, .5)
    cone = face(faces[0].body, 'Cone', [outer, mouth], math.pi * (.5 + .4) * math.hypot(.1, .1),
                (x, 0, -.05), origin=pt(x, 0, -.1), axis=pt(0, 0, 1))
    cone.pointOnFace = pt(x + .45, 0, -.05)
    cone.evaluator = NS(getNormalAtPoint=lambda point: (True, pt(-1, 0, -1)))
    return [cone, *faces]


def test_stepped_hole_with_small_mouth_chamfer_from_base_shape():
    rows, entry, _ = reading(rectangular(chamfered_hole()))
    assert len(rows) == 2
    assert rows[0]['hole_type'] == 'countersink'
    assert rows[0]['countersink_diameter_mm'] == 10
    assert rows[0]['countersink_angle_deg'] == pytest.approx(90)
    assert rows[0]['positions'][0] == pytest.approx([10, 0, -1])
    assert rows[0]['extent']['distance_mm'] == pytest.approx(4)
    assert entry['parameters']['features'] == [r['name'] for r in rows]


def test_two_blind_holes_in_small_selection_from_base_shape():
    body = NS(name='Body1', isSolid=True)
    faces = hole(body=body, bottom='flat') + hole(body=body, x=2, bottom='flat')
    rows, _, _ = reading(rectangular(faces), extra=[obj('BRepFace') for _ in range(30)])
    assert len(rows) == 2
    assert all(r['tip_angle_deg'] == 180 for r in rows)


def test_four_stepped_holes_from_an_unexported_step():
    body = NS(name='Body1', isSolid=True)
    faces = [f for x in range(1, 5) for f in hole(x=x, body=body, counterbore=True)]
    source = obj('BaseFeature', faces=[*faces, *[obj('BRepFace') for _ in range(20)]])
    rows, _, _ = reading(rectangular(faces), earlier=[
        (NS(entity=source), source, dict(name='Seed', kind='unsupported'))])
    assert len(rows) == 8
    assert len({r['name'] for r in rows}) == 8


def trimmed_holes():
    body = NS(name='Body1', isSolid=True)
    faces = [hole(x=x, body=body)[0] for x in (1, 2, 3)]
    wall = faces[-1]
    wall.area *= 1.05
    edge = wall.edges[-1]
    edge.geometry = obj('NurbsCurve3D')
    edge.faces.append(obj('BRepFace', geometry=obj('Cylinder', axis=pt(1, 0, 0))))
    edge.boundingBox = NS(minPoint=pt(2.8, -.2, .9), maxPoint=pt(3.2, .2, 1.1))
    wall.boundingBox = NS(minPoint=pt(2.8, -.2, 0), maxPoint=pt(3.2, .2, 1.1))
    return faces


def test_three_holes_one_opening_trimmed_by_round_tube_wall():
    rows, _, _ = reading(rectangular(trimmed_holes()))
    assert len(rows) == 3
    assert rows[-1]['extent'] == dict(type='distance', distance_mm=11)


def test_curved_opening_can_be_at_the_other_end_of_the_wall():
    faces = trimmed_holes()
    wall = faces[-1]
    wall.edges[0].geometry.center.z = 1.1
    wall.edges[-1].boundingBox = NS(minPoint=pt(2.8, -.2, 0), maxPoint=pt(3.2, .2, .2))
    rows, _, _ = reading(circular(faces))
    assert rows[-1]['positions'] == [[30, 0, 0]]
    assert rows[-1]['extent'] == dict(type='distance', distance_mm=11)


def test_chamfered_holes_can_be_repeated_about_an_axis():
    rows, entry, ctx = reading(circular(chamfered_hole()))
    assert rows[0]['hole_type'] == 'countersink'
    assert entry['parameters']['features'] == [row['name'] for row in rows]
    assert ctx.tried == ['Copies']


@pytest.mark.parametrize('stored', [False, True])
def test_part_trial_carries_both_face_patterns_and_their_holes(stored):
    # A real rollback stand-in also exercises checks against a stored starting shape.
    body = NS(name='Body1', isSolid=True)
    a, b = hole(body=body), hole(body=body, x=2, bottom='flat')
    source = obj('BaseFeature', faces=a + b) if stored else _made_pocket(a + b)
    if not stored:
        source.profile.parentSketch.name = 'Profile'
    design = Design([], [('Seed', source, 'Root', {('Root', 'Body1'): 10}),
                         ('Copies1', rectangular(a), 'Root', {('Root', 'Body1'): 9}),
                         ('Copies2', rectangular(b), 'Root', {('Root', 'Body1'): 8})])
    first = versions.Reading()
    part = _extract_part(fakes.fake_app(), design, reading=first)
    readings = []
    def read(reading):
        readings.append(reading)
        return _extract_part(fakes.fake_app(), design, reading=reading)
    versions._read_trial(NS(part=part, first=first, read=read, name='Part'), versions.Budget())
    trial = part['trial']
    patterns = [r for r in trial['timeline'] if r['kind'] == 'rectangular_pattern']
    assert [r['name'] for r in patterns] == ['Copies1', 'Copies2'], trial['warnings']
    names = {r['name'] for r in trial['timeline'] if r['kind'] == 'hole'}
    assert all(set(r['parameters']['features']) <= names for r in patterns)
    assert readings[0].ctx.tried == trial['tries'] == ['Copies1', 'Copies2']
    assert all(record['pending'] for record in part['tries'])
    assert not any(r['kind'] == 'rectangular_pattern' for r in part['timeline'])


@pytest.mark.parametrize('blind,reverse', [(False, False), (True, False), (True, True), (False, True)])
def test_chamfer_mouth_can_be_at_either_end_with_or_without_a_floor(blind, reverse):
    faces = chamfered_hole()
    if blind:
        rim = faces[-1].edges[-1]
        faces.append(face(faces[-1].body, 'Plane', [rim], math.pi * .2**2, (1, 0, 1),
                          origin=pt(1, 0, 1), normal=pt(0, 0, -1)))
    if reverse:
        # Reverse every surface axis, without changing the actual topology.
        for f in faces:
            if f.geometry.objectType.endswith(('Cone', 'Cylinder')):
                f.geometry.axis = pt(0, 0, -1)
    rows, _ = selected_holes.read(list(reversed(faces)), 't3_faces')
    assert rows[0]['hole_type'] == 'countersink'
    assert rows[0]['positions'][0] == pytest.approx([10, 0, -1])
    assert rows[0]['direction'] == [0, 0, 1]
    assert rows[0]['extent']['distance_mm'] == pytest.approx(4)


@pytest.mark.parametrize('change', ['area', 'slope', 'outward', 'partial', 'missing_ring'])
def test_incomplete_chamfer_keeps_the_original_refusal(change):
    faces = chamfered_hole()
    if change == 'area':
        faces[0].area *= .9
    elif change == 'slope':
        faces[0].evaluator = NS(getNormalAtPoint=lambda point: (True, pt(-1, 0, -.5)))
    elif change == 'outward':
        faces[0].evaluator = NS(getNormalAtPoint=lambda point: (True, pt(1, 0, 1)))
    elif change == 'partial':
        faces[0].edges[0].geometry.objectType = 'Arc3D'
    else:
        faces.pop(2)
    with pytest.raises(features.Unsupported) as refusal:
        seeds(rectangular(faces))
    assert str(refusal.value) == "pattern of faces: Seed made them, and a BaseFeature can't be repeated as a feature"


@pytest.mark.parametrize('change', ['no_bound', 'axis', 'rim', 'surface', 'area', 'continuation', 'bounds',
                                   'closed', 'radius', 'selected_neighbor'])
def test_trimmed_wall_without_a_finite_round_cut_keeps_the_original_refusal(change):
    faces = trimmed_holes()
    wall = faces[-1]
    if change == 'no_bound':
        del wall.boundingBox
    elif change == 'axis':
        wall.geometry.axis = pt(1, 0, 1)
    elif change == 'rim':
        wall.edges[0].geometry.objectType = 'Arc3D'
    elif change == 'surface':
        wall.edges[-1].faces[-1].geometry.objectType = 'Plane'
    elif change == 'area':
        wall.area *= 2
    elif change == 'continuation':
        wall.edges[-1].faces[-1].geometry.axis = pt(0, 0, 1)
    elif change == 'closed':
        wall.edges[0].faces.append(obj('BRepFace', geometry=obj('Cone')))
    elif change == 'radius':
        wall.edges[0].geometry.radius = float('nan')
    elif change == 'selected_neighbor':
        faces.append(wall.edges[-1].faces[-1])
    else:
        wall.boundingBox.maxPoint.z = .8
    with pytest.raises(features.Unsupported) as refusal:
        seeds(rectangular(faces))
    assert str(refusal.value) == "pattern of faces: Seed made them, and a BaseFeature can't be repeated as a feature"


@pytest.mark.parametrize('variant', ['chamfer', 'trimmed'])
@pytest.mark.parametrize('trying', [False, True])
def test_new_hole_readings_stay_trials_and_failed_placement_leaks_no_seed(variant, trying):
    faces = chamfered_hole() if variant == 'chamfer' else trimmed_holes()
    design, _ = box_design([fakes.timeline_object(_made_pocket(faces + [obj('BRepFace')]), 'Pocket'),
                            fakes.timeline_object(rectangular(faces, patternElements=fakes.pattern_elements(
                                [fakes.shift(0), fakes.shift(7)])), 'Copies')])
    part = _extract_part(fakes.fake_app(), design, reading=versions.Reading(trying=trying))
    assert part['timeline'][-1]['kind'] == 'unsupported'
    assert 'only some of the faces of Pocket are selected' in part['timeline'][-1]['reason']
    assert not any(row['kind'] == 'hole' for row in part['timeline'])


@pytest.mark.parametrize('property_name', ['boundingBox', 'evaluator'])
def test_new_hole_property_failures_remain_guarded(property_name):
    faces = trimmed_holes() if property_name == 'boundingBox' else chamfered_hole()
    original = faces[-1] if property_name == 'boundingBox' else faces[0]
    class Bad:
        def __getattr__(self, key):
            if key == property_name:
                raise RuntimeError('unavailable')
            return getattr(original, key)
    faces[faces.index(original)] = Bad()
    assert selected_holes.read(faces, 't3_faces') is None
