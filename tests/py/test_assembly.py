import copy
import json
from pathlib import Path

import pytest
import fakes
from fakes import NS
from extract import extract_design
from extract.assembly import matrix_mm
from test_extract import box_design, validate


def occurrence(name, component, x=0, **flags):
    values = [1,0,0,x, 0,1,0,0, 0,0,1,0, 0,0,0,1]
    return NS(name=name, component=component, transform2=NS(asArray=lambda: values),
              isLightBulbOn=flags.get('visible', True), isSuppressed=flags.get('suppressed', False),
              isGrounded=flags.get('grounded', False), isReferencedComponent=True)


def assembly_design():
    design, _ = box_design()
    leaf = design.allComponents[0]
    leaf.name, leaf.entityToken, leaf.occurrences = 'Block', 'block', []
    for index in range(design.timeline.count):
        design.timeline.item(index).entity.parentComponent = leaf
    root = NS(name='Root', entityToken='root', bRepBodies=[], occurrences=[
        occurrence('Block:1', leaf, grounded=True), occurrence('Block:2', leaf, 4)])
    design.rootComponent = root
    design.allComponents = [root, leaf]
    return design, leaf


def test_shared_assembly_reuses_component_part_path():
    design, leaf = assembly_design()
    original_marker = design.timeline.markerPosition
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    a = model['assembly']
    assert a['refusals'] == []
    assert len(a['documents']) == 1
    part = next(iter(a['documents'].values()))
    assert [t['kind'] for t in part['timeline']] == ['sketch', 'extrude']
    assert part['bodies'][0]['volume_mm3'] == 12000
    assert a['occurrences'][0]['grounded']
    assert a['occurrences'][1]['matrix_mm'][3] == 40
    assert a['occurrences'][0]['document'] == a['occurrences'][1]['document']
    assert design.timeline.markerPosition == original_marker


def test_captured_positions_skipped_without_changing_model():
    design, _ = assembly_design()
    expected = extract_design(fakes.fake_app(), design)
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    names = ['Position1', 'Position2']
    for index, name in enumerate(names):
        entries.insert(index * 2, fakes.timeline_object(fakes.obj('Snapshot'), name))
    design.timeline = fakes.Timeline(entries)
    original_marker = design.timeline.markerPosition

    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assert model['assembly']['refusals'] == []
    notes = [f"Info: {name}: captured position skipped; occurrence positions are read from the occurrences"
             for name in names]
    assert model['warnings'] == notes
    expected['warnings'] = notes
    assert model == expected
    assert design.timeline.markerPosition == original_marker


@pytest.mark.parametrize('separate_component', [False, True])
def test_component_mirror_exports_evaluated_occurrences(separate_component):
    design, leaf = assembly_design()
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    if separate_component:
        mirrored = copy.deepcopy(leaf)
        mirrored.name, mirrored.entityToken = 'Mirrored', 'mirrored'
        design.allComponents.append(mirrored)
        design.rootComponent.occurrences[1].component = mirrored
        for entry in list(entries):
            mirrored_entry = copy.deepcopy(entry)
            mirrored_entry.entity.parentComponent = mirrored
            entries.append(mirrored_entry)
        design.timeline = fakes.Timeline(entries)
    expected = extract_design(fakes.fake_app(), design)
    mirror = fakes.obj('MirrorFeature', inputEntities=[
        fakes.obj('Occurrence', component=leaf)])
    # No owner or plane is needed for an assembly creation record.
    design.timeline = fakes.Timeline(entries + [fakes.timeline_object(mirror, 'MirrorComponents')])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    expected['warnings'] = [
        'Info: MirrorComponents: mirror of components skipped; the mirrored components are exported as their own parts']
    assert model == expected
    assert model['assembly']['refusals'] == []
    assert len(model['assembly']['documents']) == (2 if separate_component else 1)
    assert all(part['bodies'] for part in model['assembly']['documents'].values())


@pytest.mark.parametrize('readable', [True, False])
def test_mirrored_component_without_steps_keeps_its_shape(monkeypatch, readable):
    from extract import features
    design, leaf = assembly_design()
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    mirrored = copy.deepcopy(leaf)
    mirrored.name, mirrored.entityToken = 'Mirrored', 'mirrored'
    design.allComponents.append(mirrored)
    design.rootComponent.occurrences[1].component = mirrored
    mirror = fakes.obj('MirrorFeature', inputEntities=[fakes.obj('Occurrence', component=leaf)])
    design.timeline = fakes.Timeline(entries + [fakes.timeline_object(mirror, 'MirrorComponents')])
    asked = []

    def stored(feature, tid, name, suppressed, ctx):
        asked.append(feature.parentComponent.name)
        if not readable:
            raise ValueError('STEP export failed')
        return dict(id=tid, name=name, kind='empty_base', suppressed=suppressed)
    monkeypatch.setattr(features, 'extract_base', stored)
    model = extract_design(fakes.fake_app(), design)
    part = next(d for d in model['assembly']['documents'].values() if d['source']['document'] == 'Mirrored')
    assert asked == ['Mirrored']
    assert [item['id'] for item in part['timeline']] == (['stored'] if readable else [])
    assert ('kept as stored geometry' if readable else 'it is left empty') in part['warnings'][-1]


def test_mixed_component_body_mirror_still_refused():
    design, leaf = assembly_design()
    mirror = fakes.obj('MirrorFeature', parentComponent=leaf,
                       mirrorPlane=NS(geometry=NS(origin=fakes.pt(0, 0, 0), normal=fakes.pt(1, 0, 0))),
                       inputEntities=[fakes.obj('Occurrence', component=leaf),
                                      fakes.obj('BRepBody', name='Body1')])
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    design.timeline = fakes.Timeline(entries + [fakes.timeline_object(mirror, 'MixedMirror')])
    model = extract_design(fakes.fake_app(), design)
    part = next(iter(model['assembly']['documents'].values()))
    assert any('mirror requires all bodies or all features' in warning for warning in part['warnings'])
    assert not any('mirror of components skipped' in warning for warning in model['warnings'])


def test_unreadable_captured_position_keeps_warning():
    class UnreadableEntry:
        name = 'Position1'

        @property
        def entity(self):
            raise RuntimeError('entity unavailable')

    design, _ = assembly_design()
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    design.timeline = fakes.Timeline(entries + [UnreadableEntry()])
    model = extract_design(fakes.fake_app(), design)
    assert model['warnings'] == [
        'Position1: timeline item refused: component ownership is unavailable: entity unavailable']


def test_nested_placements_and_container_geometry():
    design, leaf = assembly_design()
    parent = copy.copy(leaf)
    parent.name, parent.entityToken = 'Parent', 'parent'
    parent.occurrences = [occurrence('nested', leaf, 2)]
    design.rootComponent.occurrences = [occurrence('parent', parent, 6)]
    a = extract_design(fakes.fake_app(), design)['assembly']
    children = a['occurrences'][0]['children']
    assert len(children) == 2  # parent geometry and nested component
    assert children[1]['matrix_mm'][3] == 20
    assert a['occurrences'][0]['matrix_mm'][3] == 60


def test_named_joint_origin_and_placement_refusals():
    design, leaf = assembly_design()
    leaf.joints = [fakes.obj('Joint', name='Hinge')]
    leaf.jointOrigins = [fakes.obj('JointOrigin', name='Pin origin')]  # no readable frame
    design.rootComponent.occurrences[0].transform2 = NS(asArray=lambda: [1]*16)
    model = extract_design(fakes.fake_app(), design)
    a = model['assembly']
    assert any('Block:1' in r for r in a['refusals'])
    assert any('Hinge' in r and 'limits and offsets' in r for r in model['warnings'])
    assert sum('Pin origin' in r for r in model['warnings']) == 1


def test_visibility_suppression_and_cycles():
    design, leaf = assembly_design()
    o = design.rootComponent.occurrences[1]
    o.isSuppressed, o.isLightBulbOn = True, False
    a = extract_design(fakes.fake_app(), design)['assembly']
    assert a['occurrences'][1]['suppressed']
    assert not a['occurrences'][1]['visible']
    leaf.occurrences = [occurrence('cycle', design.rootComponent)]
    assert any('cyclic' in r for r in extract_design(fakes.fake_app(), design)['assembly']['refusals'])


def test_rotation_units_and_invalid_matrices():
    assert matrix_mm(NS(asArray=lambda: [0,-1,0,2, 1,0,0,3, 0,0,1,4, 0,0,0,1])) == [0,-1,0,20,1,0,0,30,0,0,1,40]
    for values in ([1]*16, [float('nan')]*16, [2,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]):
        with pytest.raises(ValueError):
            matrix_mm(NS(asArray=lambda: values))


def test_fusion_assembly_fixture():
    design, _ = assembly_design()
    actual = extract_design(fakes.fake_app(), design)
    expected = json.loads((Path(__file__).parents[1] / 'models' / 'fusion_assembly.json').read_text())
    assert actual == expected
    validate(actual)


def joint_geometry():
    return NS(origin=NS(x=0, y=0, z=0), primaryAxisVector=NS(x=0, y=0, z=1),
              secondaryAxisVector=NS(x=1, y=0, z=0))


@pytest.mark.parametrize('kind', range(7))
@pytest.mark.parametrize('as_built', [False, True])
def test_joint_types_frames_and_limits(kind, as_built):
    from extract.joints import extract_joint, TYPES
    design, _ = assembly_design()
    bounds = NS(isMinimumValueEnabled=True, isMaximumValueEnabled=True,
                minimumValue=-1, maximumValue=1)
    motion = NS(jointType=kind, slideDirection=2, **{key: bounds for key in (
        'rotationLimits', 'slideLimits', 'primarySlideLimits', 'secondarySlideLimits',
        'rollLimits', 'pitchLimits', 'yawLimits')})
    for key in ('rotationValue', 'slideValue', 'primarySlideValue', 'secondarySlideValue',
                'rollValue', 'pitchValue', 'yawValue'):
        setattr(motion, key, 0)
    joint = NS(name='Connection', jointMotion=motion,
               occurrenceOne=design.rootComponent.occurrences[0],
               occurrenceTwo=design.rootComponent.occurrences[1],
               geometry=joint_geometry(), geometryOrOriginOne=joint_geometry(),
               geometryOrOriginTwo=joint_geometry(), isFlipped=True,
               offset=NS(value=0.2), angle=NS(value=0.5))
    joint.geometryOrOriginOne.origin = NS(x=0, y=0, z=0.2)  # where the 2 mm offset puts it
    row = extract_joint(joint, as_built)
    assert row['type'] == TYPES[kind]
    # Side b is the one SolidCraft moves; Fusion moves occurrenceOne.
    assert row['b']['occurrence'] == 'Block:1'
    assert row['a']['occurrence'] == 'Block:2'
    assert row['a']['z'] == [0, 0, 1]
    if not as_built:
        assert row['offset'] == 2
        assert row['angle'] == pytest.approx(0.5*180/3.141592653589793)
    setattr(design.rootComponent, 'asBuiltJoints' if as_built else 'joints', [joint])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assert model['assembly']['refusals'] == []
    assert model['assembly']['joints'] == [row]


@pytest.mark.parametrize('owned', [False, True])
def test_assembly_construction_items_and_plane_joint_frame(owned):
    design, leaf = assembly_design()
    plane = fakes.obj('ConstructionPlane', geometry=NS(
        origin=fakes.pt(0, 0, 2), normal=fakes.pt(0, 0, 1)))
    entities = [plane, fakes.obj('ConstructionAxis'), fakes.obj('ConstructionPoint')]
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    for entity in entities:
        if owned:
            entity.parentComponent = leaf
        entries.append(fakes.timeline_object(entity, entity.objectType.split('::')[-1]))
    design.timeline = fakes.Timeline(entries)
    frame = joint_geometry()
    frame.origin = plane.geometry.origin
    frame.primaryAxisVector = plane.geometry.normal
    frame.entityOne = plane
    design.rootComponent.asBuiltJoints = [NS(
        name='Plane joint', jointMotion=NS(jointType=0),
        occurrenceOne=design.rootComponent.occurrences[0],
        occurrenceTwo=design.rootComponent.occurrences[1], geometry=frame)]
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assembly = model['assembly']
    assert assembly['refusals'] == []
    planes = [entry for part in assembly['documents'].values()
              for entry in part['timeline'] if entry['kind'] == 'construction_plane']
    assert len(planes) == 1
    assert planes[0]['plane']['origin'] == [0, 0, 20]
    assert len(model['warnings']) == 2
    assert all(note.startswith('Info:') for note in model['warnings'])
    assert assembly['joints'][0]['a']['point'] == [0, 0, 20]
    assert assembly['joints'][0]['a']['z'] == [0, 0, 1]


def test_nested_occurrence_does_not_read_grounded():
    class NestedOccurrence:
        @property
        def isGrounded(self):
            raise RuntimeError('isGrounded property is not available for a sub component')

    design, leaf = assembly_design()
    nested = NestedOccurrence()
    for key, value in vars(occurrence('nested', leaf)).items():
        if key != 'isGrounded':
            setattr(nested, key, value)
    parent = NS(name='Parent', entityToken='parent', occurrences=[nested], bRepBodies=[])
    design.rootComponent.occurrences = [occurrence('parent', parent, grounded=True)]
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assert model['assembly']['refusals'] == []
    row = model['assembly']['occurrences'][0]
    assert row['grounded'] is True
    assert row['children'][0]['grounded'] is False


def plane_assembly(owner):
    """Block with a part body plus a construction plane; owner is 'root', 'leaf' or None."""
    plane = fakes.obj('ConstructionPlane', geometry=NS(origin=fakes.pt(0, 0, 2), normal=fakes.pt(0, 0, 1)))
    design, _ = box_design([fakes.timeline_object(plane, 'Plane1')])
    leaf = design.allComponents[0]
    leaf.name, leaf.entityToken, leaf.occurrences = 'Block', 'block', []
    root = NS(name='Root', entityToken='root', bRepBodies=[], occurrences=[occurrence('Block:1', leaf)])
    for index in range(design.timeline.count - 1):
        design.timeline.item(index).entity.parentComponent = leaf
    # Construction geometry names its owner with `component`; Fusion gives it no parentComponent.
    plane.parentComponent = None
    plane.component = {'root': root, 'leaf': leaf, None: None}[owner]
    design.rootComponent = root
    design.allComponents = [root, leaf]
    return design, root


def test_root_plane_owned_by_its_component():
    design, root = plane_assembly('root')
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    a = model['assembly']
    assert a['refusals'] == []
    root_occ = a['occurrences'][0]
    assert root_occ['name'] == 'Root' and root_occ['matrix_mm'] == [1,0,0,0, 0,1,0,0, 0,0,1,0]
    part = a['documents'][root_occ['document']]
    assert [t['kind'] for t in part['timeline']] == ['construction_plane']
    assert part['timeline'][0]['plane']['origin'] == [0, 0, 20]


def test_plane_with_no_owner_still_refused():
    design, root = plane_assembly(None)
    a = extract_design(fakes.fake_app(), design)['assembly']
    assert any('Plane1: timeline feature has no component owner' in r for r in a['refusals'])


def test_root_plane_used_by_joint():
    design, root = plane_assembly('root')
    leaf = design.allComponents[1]
    root.occurrences = [occurrence('Block:1', leaf, grounded=True), occurrence('Block:2', leaf, 4)]
    bounds = NS(isMinimumValueEnabled=False, isMaximumValueEnabled=False, minimumValue=0, maximumValue=0)
    motion = NS(jointType=0)
    joint = NS(name='Fix', jointMotion=motion, occurrenceOne=root.occurrences[0],
               occurrenceTwo=root.occurrences[1], geometry=joint_geometry(),
               geometryOrOriginOne=joint_geometry(), geometryOrOriginTwo=joint_geometry(),
               isFlipped=False, offset=NS(value=0), angle=NS(value=0))
    root.joints, root.asBuiltJoints = [joint], []
    a = extract_design(fakes.fake_app(), design)['assembly']
    assert a['refusals'] == []
    assert len(a['joints']) == 1
    assert a['occurrences'][0]['name'] == 'Root'


def test_sub_component_plane_unchanged():
    design, root = plane_assembly('leaf')
    a = extract_design(fakes.fake_app(), design)['assembly']
    assert a['refusals'] == []
    assert a['occurrences'][0]['name'] == 'Block:1'
    part = a['documents'][a['occurrences'][0]['document']]
    assert [t['kind'] for t in part['timeline']] == ['sketch', 'extrude', 'construction_plane']


def test_unowned_non_construction_feature_still_refused():
    design, root = plane_assembly('root')
    design.timeline.item(1).entity.parentComponent = None
    a = extract_design(fakes.fake_app(), design)['assembly']
    assert any('no component owner' in r for r in a['refusals'])


def _slider(direction, **extra):
    design, _ = assembly_design()
    b = NS(isMinimumValueEnabled=True, isMaximumValueEnabled=True, minimumValue=-1, maximumValue=1)
    motion = NS(jointType=2, slideDirection=direction, slideLimits=b, slideValue=0)
    joint = NS(name='S', jointMotion=motion, occurrenceOne=design.rootComponent.occurrences[0],
               occurrenceTwo=design.rootComponent.occurrences[1], geometryOrOriginOne=joint_geometry(),
               geometryOrOriginTwo=joint_geometry(), isFlipped=False,
               offset=NS(value=extra.get('offset', 0)), angle=NS(value=0))
    return joint


def test_slider_along_x_and_y_rotates_frame():
    from extract.joints import extract_joint
    for direction, z, x in ((0, [1, 0, 0], [0, 1, 0]), (1, [0, 1, 0], [0, 0, 1])):
        row = extract_joint(_slider(direction))
        assert row['a']['z'] == z and row['a']['x'] == x and row['b']['z'] == z
        assert row['limits'] == [[-10, 10]]


def test_slider_custom_or_offset_refuses():
    from extract.joints import extract_joint
    with pytest.raises(ValueError, match='slideDirection'):
        extract_joint(_slider(3))
    with pytest.raises(ValueError, match='offset'):
        extract_joint(_slider(0, offset=0.1))


def test_joint_origin_frame_with_offsets():
    from extract.joints import origin
    jo = NS(geometry=joint_geometry(), offsetX=NS(value=1), offsetY=NS(value=2), offsetZ=NS(value=3),
            angle=NS(value=0), isFlipped=False)
    got = origin(jo, NS(name='o'))
    assert got['point'] == [10, 20, 30] and got['z'] == [0, 0, 1] and got['x'] == [1, 0, 0]
    jo.isFlipped = True
    with pytest.raises(ValueError, match='flip'):
        origin(jo, NS(name='o'))


def test_nested_occurrence_grounded_is_false():
    design, leaf = assembly_design()
    parent = copy.copy(leaf)
    parent.name, parent.entityToken = 'Parent', 'parent'
    inner = occurrence('nested', leaf, 2)
    del inner.isGrounded  # Fusion raises for sub-component occurrences
    parent.occurrences = [inner]
    design.rootComponent.occurrences = [occurrence('parent', parent, 6, grounded=True)]
    a = extract_design(fakes.fake_app(), design)['assembly']
    assert a['refusals'] == []
    assert a['occurrences'][0]['grounded']
    assert not a['occurrences'][0]['children'][1]['grounded']
def slider_joint(direction):
    return NS(name='Travel', jointMotion=NS(
        jointType=2, slideDirection=direction, slideValue=0.3,
        slideLimits=NS(isMinimumValueEnabled=True, isMaximumValueEnabled=True,
                       minimumValue=-0.7, maximumValue=1.9)),
        occurrenceOne=NS(name='Rail'), occurrenceTwo=NS(name='Carriage'),
        geometry=joint_geometry(), geometryOrOriginOne=joint_geometry(),
        geometryOrOriginTwo=joint_geometry(), isFlipped=False,
        offset=NS(value=0), angle=NS(value=0))


@pytest.mark.parametrize('direction,z,x', [
    (0, [1, 0, 0], [0, 1, 0]), (1, [0, 1, 0], [0, 0, 1]),
    (2, [0, 0, 1], [1, 0, 0])])
@pytest.mark.parametrize('as_built', [False, True])
def test_slider_axis_and_signed_limits(direction, z, x, as_built):
    from extract.joints import extract_joint
    joint = slider_joint(direction)
    if as_built:
        joint.jointMotion.slideValue = 0
    else:
        joint.geometryOrOriginOne.origin = [NS(x=0.3, y=0, z=0), NS(x=0, y=0.3, z=0), NS(x=0, y=0, z=0.3)][direction]
    row = extract_joint(joint, as_built)
    for side in ('a', 'b'):
        assert row[side]['z'] == z
        assert row[side]['x'] == x
    assert row['a']['point'] == [0, 0, 0]
    assert row['limits'] == [[-7, 19]]
    if not as_built:
        assert row['values'] == [3]


def test_slider_rotated_endpoint_frames():
    from extract.joints import extract_joint
    joint = slider_joint(1)
    joint.geometryOrOriginOne = NS(origin=NS(x=1.3, y=2, z=3),
                                   primaryAxisVector=NS(x=0, y=1, z=0),
                                   secondaryAxisVector=NS(x=0, y=0, z=1))
    joint.geometryOrOriginTwo = NS(origin=NS(x=1, y=2, z=3),
                                   primaryAxisVector=NS(x=0, y=1, z=0),
                                   secondaryAxisVector=NS(x=0, y=0, z=1))
    row = extract_joint(joint)
    assert row['a']['z'] == row['b']['z'] == [1, 0, 0]
    assert row['a']['x'] == row['b']['x'] == [0, 1, 0]
    assert row['a']['point'] == [10, 20, 30]
    assert row['b']['point'] == [13, 20, 30]


def seated(kind, values, moving, facing=1, offset=0.0, angle=0.0):
    from extract.joints import seat
    return seat(dict(type=kind, offset=offset, angle=angle, values=values,
                     a=dict(occurrence='fixed', point=[0, 0, 0], x=[1, 0, 0], z=[0, 0, 1]),
                     b=dict(occurrence='moving', point=moving, x=[1, 0, 0], z=[0, 0, facing])))


def test_a_joint_is_flipped_when_its_axes_agree():
    assert seated('revolute', [0], [0, 0, 0])['flip'] is True
    assert seated('planar', [0, 0, 0], [0, 0, 5], facing=-1, offset=5)['flip'] is False


def test_a_posed_joint_keeps_its_parts_in_place():
    row = seated('cylindrical', [90, 35], [0, 0, 35])
    assert row['values'] == [90, 35]
    assert row['b']['x'] == pytest.approx([0, 1, 0])


@pytest.mark.parametrize('args,reason', [
    (('cylindrical', [0, 35], [0, 0, 30]), 'position does not match'),
    (('planar', [0, 0, 0], [4, 0, 0]), 'position does not match'),
    (('ball', [0, 0, 30], [0, 0, 0]), 'ball joint away from its rest position'),
    (('revolute', [0], [0, 0, 0], .5), 'not parallel')])
def test_a_joint_that_would_move_the_parts_is_refused(args, reason):
    with pytest.raises(ValueError, match=reason):
        seated(*args)


def test_placements_are_read_before_any_part_rolls_the_timeline_back():
    # Rolling back puts posed joints to rest (A15b, A17b).
    design, _ = assembly_design()
    second = design.rootComponent.occurrences[1]
    posed, rest = [1,0,0,4, 0,1,0,0, 0,0,1,0, 0,0,0,1], [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]
    item = design.timeline.item(0)
    roll = item.rollTo
    second.transform2 = NS(asArray=lambda: posed)

    def rolled(before):
        second.transform2 = NS(asArray=lambda: rest)
        return roll(before)
    item.rollTo = rolled
    a = extract_design(fakes.fake_app(), design)['assembly']
    assert a['occurrences'][1]['matrix_mm'][3] == 40


def test_a_suppressed_occurrence_is_read_from_its_timeline_entry():
    design, _ = assembly_design()
    first = design.rootComponent.occurrences[0]
    del first.isSuppressed
    first.timelineObject = NS(isSuppressed=True)
    a = extract_design(fakes.fake_app(), design)['assembly']
    assert a['occurrences'][0]['suppressed'] is True


@pytest.mark.parametrize('direction,message', [
    (3, 'custom slide direction coordinate mapping'),
    (9, 'custom slide direction coordinate mapping'),
    (None, 'slideDirection is unavailable')])
def test_slider_unverified_direction_refuses(direction, message):
    from extract.joints import extract_joint
    joint = slider_joint(direction)
    if direction is None:
        del joint.jointMotion.slideDirection
    with pytest.raises(ValueError, match=message):
        extract_joint(joint)


@pytest.mark.parametrize('attribute', ['flip', 'offset', 'angle'])
def test_non_z_slider_origin_adjustment_refuses(attribute):
    from extract.joints import extract_joint
    joint = slider_joint(0)
    if attribute == 'flip':
        joint.isFlipped = True
    else:
        getattr(joint, attribute).value = 0.2
    with pytest.raises(ValueError, match='non-Z slider with flip, origin offset, or angle'):
        extract_joint(joint)


@pytest.mark.parametrize('collection', ['joints', 'asBuiltJoints'])
@pytest.mark.parametrize('nested', [False, True])
def test_suppressed_joint_skipped_before_frame_access(collection, nested):
    design, _ = assembly_design()
    component = (design.rootComponent.occurrences[0].component
                 if nested else design.rootComponent)
    setattr(component, collection, [NS(name='Inactive connection', isSuppressed=True)])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assert model['assembly']['refusals'] == []
    assert not model['assembly'].get('joints')
    assert model['warnings'] == [
        f'Info: {component.name}/Inactive connection: suppressed joint skipped']


def test_planar_root_frame_named_refusal():
    from extract.joints import extract_joint
    joint = NS(jointMotion=NS(jointType=5), occurrenceOne=None, occurrenceTwo=NS())
    with pytest.raises(ValueError, match='planar joint root-component endpoint: root-local origin frames are not mapped yet'):
        extract_joint(joint)


@pytest.mark.parametrize('member', ['origin', 'primaryAxisVector', 'secondaryAxisVector'])
def test_missing_joint_frame_member_named_refusal(member):
    from extract.joints import origin
    geometry = joint_geometry()
    delattr(geometry, member)
    with pytest.raises(ValueError, match=f'joint API member {member} is unavailable'):
        origin(geometry, NS(name='Endpoint'))


def test_missing_planar_limit_member_named_refusal():
    from extract.joints import extract_joint
    joint = NS(jointMotion=NS(jointType=5), occurrenceOne=NS(name='First'),
               occurrenceTwo=NS(name='Second'), geometryOrOriginOne=joint_geometry(),
               geometryOrOriginTwo=joint_geometry(), name='Connection')
    with pytest.raises(ValueError, match='joint API member primarySlideLimits is unavailable'):
        extract_joint(joint)


@pytest.mark.parametrize("failure", ["entity", "parentComponent"])
def test_timeline_ownership_exception_refuses_only_named_item(failure):
    design, leaf = assembly_design()

    class Broken:
        name = 'Unreadable operation'
        isGroup = False
        objectType = 'adsk::fusion::ExtrudeFeature'

        def __getattr__(self, attr):
            if attr == failure:
                raise RuntimeError('InternalValidationError referenceKey')
            if attr == 'entity':
                return self
            raise AttributeError(attr)

    marker = design.timeline.markerPosition
    design.timeline._items.append(Broken())
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assert model['assembly']['refusals'] == []
    assert len(model['warnings']) == 1
    assert 'Unreadable operation: timeline item refused' in model['warnings'][0]
    assert 'InternalValidationError referenceKey' in model['warnings'][0]
    part = next(iter(model['assembly']['documents'].values()))
    assert [row['kind'] for row in part['timeline']] == ['sketch', 'extrude']
    assert design.timeline.markerPosition == marker


def test_component_ring_refuses_duplicate_evaluated_placements():
    from test_extract import obj, pt
    design, leaf = assembly_design()
    seed = obj('Occurrence', name='Block:1')
    pattern = obj('CircularPatternFeature', parentComponent=design.rootComponent,
                  inputEntities=[seed], quantity=fakes.param(4),
                  totalAngle=fakes.param(6.283185307179586),
                  axis=obj('ConstructionAxis', geometry=NS(
                      direction=pt(0, 0, 1), origin=pt(0, 0, 0))))
    entries = list(design.timeline._items) if hasattr(design.timeline, '_items') else [
        design.timeline.item(i) for i in range(design.timeline.count)]
    entries.append(fakes.timeline_object(pattern, 'Ring'))
    design.timeline = fakes.Timeline(entries)
    model = extract_design(fakes.fake_app(), design)
    root_part = next(d for d in model['assembly']['documents'].values()
                     if d['source']['document'] == 'Root')
    entry = root_part['timeline'][-1]
    assert entry['kind'] == 'unsupported'
    assert 'generated occurrence identities' in entry['reason']


def test_linked_root_token_matches_host_root():
    design, leaf = assembly_design()
    root = design.rootComponent
    leaf.entityToken = root.entityToken
    root.bRepBodies = [fakes.fake_body('Host body', 1, 6, (0, 0, 0))]
    fakes.component_document([root], 'host')
    source = fakes.component_document([leaf], 'linked')
    source.rootComponent, source.timeline = leaf, ReadOnlyTimeline(design.timeline)
    design.timeline = fakes.Timeline([])
    design.timeline.markerPosition = 1
    a = extract_design(fakes.fake_app(), design)['assembly']
    assert a['refusals'] == []
    assert len(a['documents']) == 2
    host, linked = a['occurrences'][:2]
    assert host['document'] != linked['document']
    assert a['documents'][host['document']]['timeline'] == []
    part = a['documents'][linked['document']]
    assert [entry['kind'] for entry in part['timeline']] == ['sketch', 'extrude']
    assert part['bodies'][0]['volume_mm3'] == 12000


@pytest.mark.parametrize("same_document", [False, True])
def test_linked_copies_keep_equal_subassembly_tokens_and_placements(same_document):
    design, leaf = assembly_design()
    root = design.rootComponent
    fakes.component_document([root], 'host')
    parents = []
    for index in range(2):
        child = copy.copy(leaf)
        child.name = f'Block {index}'
        parent = NS(name=f'Linked {index}', entityToken='root', bRepBodies=[],
                    occurrences=[occurrence('sub', child, index + 2)])
        # Copies have equal component tokens and ids across documents.
        child.id = parent.id = 1
        fakes.component_document([parent, child], 'linked' if same_document else f'copy-{index}')
        parents.append(parent)
    design.rootComponent.occurrences = [
        occurrence('copy:1', parents[0], 4), occurrence('copy:2', parents[1], 8)]
    a = extract_design(fakes.fake_app(), design)['assembly']
    assert a['refusals'] == []
    assert len(a['documents']) == (1 if same_document else 2)
    first, second = a['occurrences']
    assert [first['matrix_mm'][3], second['matrix_mm'][3]] == [40, 80]
    first, second = first['children'][0], second['children'][0]
    assert [first['matrix_mm'][3], second['matrix_mm'][3]] == [20, 30]
    assert (first['document'] == second['document']) is same_document


def test_document_scoped_component_self_cycle_is_refused():
    design, leaf = assembly_design()
    fakes.component_document([design.rootComponent], 'host')
    fakes.component_document([leaf], 'linked')
    leaf.occurrences = [occurrence('self', leaf)]
    a = extract_design(fakes.fake_app(), design)['assembly']
    assert any('Occurrence self: Block: cyclic component hierarchy' in r for r in a['refusals'])


def test_component_key_saved_unsaved_and_missing_api():
    from extract.common import component_key
    first, second = NS(entityToken='same'), NS(entityToken='same')
    fakes.component_document([first], 'saved')
    fakes.component_document([second], 'saved')
    assert component_key(first) == component_key(second) == (('file', 'saved'), 'same')
    fakes.component_document([first, second])
    assert component_key(first) == component_key(second)
    fakes.component_document([second], name='Other')
    assert component_key(first) != component_key(second)
    assert component_key(NS())

    class Unavailable:
        def __getattr__(self, name):
            raise RuntimeError('API member is unavailable')

    broken = Unavailable()
    assert component_key(broken) == (('open design', ''), id(broken))


def test_component_key_is_stable_when_fusion_returns_new_wrappers():
    # Fusion hands back a new wrapper object on every property read; the key must not change.
    from extract.common import component_key

    class Component:
        entityToken = 'root'

        @property
        def parentDesign(self):
            return NS(parentDocument=NS(name='Untitled', dataFile=None))

    component = Component()
    assert component_key(component) == component_key(component) == (('name', 'Untitled'), 'root')


class ReadOnlyTimeline:
    def __init__(self, timeline):
        self.entries = list(timeline._items)
        self.reads = 0
        for entry in self.entries:
            entry.rollTo = self.forbidden

    def forbidden(self, *args):
        raise AssertionError('external timeline must never roll')

    @property
    def markerPosition(self):
        raise AssertionError('external marker must not be read or written')

    @property
    def count(self):
        return len(self.entries)

    def item(self, index):
        self.reads += 1
        return self.entries[index]


def linked_fixture():
    host, leaf = assembly_design()
    fakes.component_document([host.rootComponent], 'host')
    linked = fakes.component_document([leaf], 'linked')
    linked.rootComponent = leaf
    linked.timeline = ReadOnlyTimeline(host.timeline)
    host.timeline = fakes.Timeline([])
    return host, leaf, linked


def test_linked_twice_reads_own_timeline_once_without_rollback():
    host, leaf, linked = linked_fixture()
    a = extract_design(fakes.fake_app(), host)['assembly']
    assert a['refusals'] == []
    assert linked.timeline.reads == 2
    assert len(a['documents']) == 1
    assert [t['kind'] for t in a['documents']['c1']['timeline']] == ['sketch', 'extrude']


def test_nested_linked_revolve_reads_each_design_once():
    host, leaf, linked = linked_fixture()
    nested, _ = box_design()
    child = nested.allComponents[0]
    child.name, child.entityToken, child.occurrences = 'Turned', 'turned', []
    sketch = nested.timeline.item(0).entity
    rev = fakes.obj('RevolveFeature', profile=fakes.profile_for(sketch), operation=3,
                    axis=fakes.obj('ConstructionAxis', geometry=fakes.obj('InfiniteLine3D',
                        direction=fakes.pt(0, 1, 0), origin=fakes.pt(0, 0, 0))),
                    extentDefinition=fakes.obj('AngleExtentDefinition', angle=fakes.param(6.283185307179586)))
    nested.timeline = fakes.Timeline([nested.timeline.item(0), fakes.timeline_object(rev, 'Revolve')])
    for entry in nested.timeline._items:
        entry.entity.parentComponent = child
    source = fakes.component_document([child], 'nested')
    source.rootComponent, source.timeline = child, ReadOnlyTimeline(nested.timeline)
    leaf.occurrences = [occurrence('turned', child)]
    a = extract_design(fakes.fake_app(), host)['assembly']
    assert a['refusals'] == []
    assert linked.timeline.reads == source.timeline.reads == 2
    kinds = {d['source']['document']: [t['kind'] for t in d['timeline']] for d in a['documents'].values()}
    assert kinds == {'Block': ['sketch', 'extrude'], 'Turned': ['sketch', 'revolve']}


def test_unreadable_linked_timeline_keeps_bodies_and_names_component():
    host, leaf, linked = linked_fixture()

    class Unloaded:
        @property
        def count(self):
            raise RuntimeError('not loaded')

    linked.timeline = Unloaded()
    model = extract_design(fakes.fake_app(), host)
    assert model['assembly']['refusals'] == []
    part = model['assembly']['documents']['c1']
    assert part['timeline'] == [] and part['bodies'] == []
    assert model['warnings'] == [
        'Block is linked from another design and one of its features could not be read; it is left empty']


def test_nested_linked_extrude_never_reads_rollback_only_participants():
    host, leaf, linked = linked_fixture()
    nested, _ = box_design()
    child = nested.allComponents[0]
    child.name, child.entityToken, child.occurrences = 'Nested', 'nested', []
    original = nested.timeline.item(1).entity

    class Extrude:
        def __getattr__(self, name):
            if name == 'participantBodies':
                raise AssertionError("Didn't roll editing feature back")
            return getattr(original, name)

    nested.timeline.item(1).entity = Extrude()
    for entry in nested.timeline._items:
        entry.entity.parentComponent = child
    source = fakes.component_document([child], 'nested')
    source.rootComponent, source.timeline = child, ReadOnlyTimeline(nested.timeline)
    leaf.occurrences = [occurrence('nested', child)]
    a = extract_design(fakes.fake_app(), host)['assembly']
    assert a['refusals'] == []
    part = next(d for d in a['documents'].values() if d['source']['document'] == 'Nested')
    assert [t['kind'] for t in part['timeline']] == ['sketch', 'extrude']
    assert len([w for w in part['warnings'] if w.startswith('Info:')]) == 1


def test_unreadable_linked_feature_leaves_only_its_part_empty():
    host, leaf, linked = linked_fixture()
    host.rootComponent.bRepBodies = [fakes.fake_body('Host body', 1, 6, (0, 0, 0))]
    host.timeline.markerPosition = 1
    original = linked.timeline.entries[1].entity

    class Broken:
        def __getattr__(self, name):
            if name == 'profile':
                raise RuntimeError('unreadable')
            return getattr(original, name)

    linked.timeline.entries[1].entity = Broken()
    model = extract_design(fakes.fake_app(), host)
    assert model['assembly']['refusals'] == []
    part = model['assembly']['documents']['c1']
    assert model['assembly']['documents']['c2']['bodies'][0]['name'] == 'Host body'
    assert part['timeline'] == [] and part['bodies'] == []
    assert model['warnings'] == [
        'Block is linked from another design and one of its features could not be read; it is left empty']


def test_mirror_proxy_uses_native_component_owner():
    design, leaf = assembly_design()
    mirror = fakes.obj('MirrorFeature', parentComponent=leaf,
                       mirrorPlane=NS(geometry=NS(origin=fakes.pt(0, 0, 0), normal=fakes.pt(1, 0, 0))),
                       inputEntities=[fakes.obj('BRepBody', name='Body1')])

    class Proxy:
        objectType = mirror.objectType
        nativeObject = mirror
        assemblyContext = design.rootComponent.occurrences[0]

        @property
        def parentComponent(self):
            raise RuntimeError('proxy owner unavailable')

        @property
        def inputEntities(self):
            raise RuntimeError('proxy inputs unavailable')

    entries = list(design.timeline._items)
    design.timeline = fakes.Timeline(entries + [fakes.timeline_object(Proxy(), 'Mirror')])
    model = extract_design(fakes.fake_app(), design)
    assert model['assembly']['refusals'] == []
    part = next(iter(model['assembly']['documents'].values()))
    assert part['timeline'][-1]['kind'] == 'mirror'
    assert not any('ownership is unavailable' in warning for warning in model['warnings'])
    validate(model)


# Joints inside a component. Fusion's lengths are in cm, the model's in mm.

STILL = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
# A quarter turn about Z, then a move by (100, 20, 30) mm: (x, y, z) -> (100 - y, 20 + x, 30 + z).
TURN_Z = [0, -1, 0, 10, 1, 0, 0, 2, 0, 0, 1, 3, 0, 0, 0, 1]
# A quarter turn about X, then a move by (5, 0, 0) mm: (x, y, z) -> (5 + x, -z, y).
TURN_X = [1, 0, 0, .5, 0, 0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1]
MIRROR = [-1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def at(name, component, values=STILL, **flags):
    placed = occurrence(name, component, **flags)
    placed.transform2 = NS(asArray=lambda: values)
    return placed


def frame_with_hinge(as_built=False):
    """A component Frame with two blocks, and a hinge between them at (10, 20, 30) mm in Frame."""
    design, leaf = assembly_design()
    frame = NS(name='Frame', entityToken='frame', bRepBodies=[], occurrences=[
        at('Block:1', leaf), at('Block:2', leaf)])
    limits = NS(isMinimumValueEnabled=True, isMaximumValueEnabled=True, minimumValue=0, maximumValue=0)
    sides = [NS(origin=fakes.pt(1, 2, 3), primaryAxisVector=fakes.pt(0, 0, 1),
                secondaryAxisVector=fakes.pt(1, 0, 0)) for _ in range(2)]
    hinge = NS(name='Hinge', jointMotion=NS(jointType=1, rotationLimits=limits, rotationValue=0),
               occurrenceOne=frame.occurrences[0], occurrenceTwo=frame.occurrences[1],
               geometry=sides[0], geometryOrOriginOne=sides[0], geometryOrOriginTwo=sides[1],
               isFlipped=False, offset=NS(value=0), angle=NS(value=0))
    setattr(frame, 'asBuiltJoints' if as_built else 'joints', [hinge])
    return design, leaf, frame, hinge


def seen_through(joint, *placements):
    """State the joint as Fusion does: its occurrences and frames in the top design's space, seen
    through these placements of its component, the top level first."""
    context = None
    for placement in placements:
        context = NS(name=placement.name, component=placement.component, assemblyContext=context)

    def proxy(side):
        above = getattr(side, 'assemblyContext', None)
        return NS(name=side.name, component=side.component, assemblyContext=proxy(above) if above else context)
    for member in ('occurrenceOne', 'occurrenceTwo'):
        if getattr(joint, member) is not None:
            setattr(joint, member, proxy(getattr(joint, member)))
    for side in (joint.geometryOrOriginOne, joint.geometryOrOriginTwo):
        for placement in reversed(placements):
            m = placement.transform2.asArray()

            def moved(v, w):
                return fakes.pt(*(m[i]*v.x + m[i+1]*v.y + m[i+2]*v.z + w*m[i+3] for i in (0, 4, 8)))
            side.origin = moved(side.origin, 1)
            side.primaryAxisVector = moved(side.primaryAxisVector, 0)
            side.secondaryAxisVector = moved(side.secondaryAxisVector, 0)


def exported(design):
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model['assembly'].get('joints', []), model['warnings']


@pytest.mark.parametrize('as_built', [False, True])
def test_a_joint_in_a_moved_and_turned_component(as_built):
    design, _, frame, hinge = frame_with_hinge(as_built)
    design.rootComponent.occurrences = [at('Frame:1', frame, TURN_Z)]
    seen_through(hinge, *design.rootComponent.occurrences)
    joints, notes = exported(design)
    assert notes == []
    assert [j['name'] for j in joints] == ['Frame:1/Hinge']
    # (10, 20, 30) -> (100 - 20, 20 + 10, 30 + 30), X -> Y, and Z stays.
    assert joints[0]['a'] == dict(occurrence='Frame:1/Block:2', point=[80, 30, 60], z=[0, 0, 1], x=[0, 1, 0])
    assert joints[0]['b'] == dict(occurrence='Frame:1/Block:1', point=[80, 30, 60], z=[0, 0, 1], x=[0, 1, 0])
    assert joints[0]['as_built'] is as_built
    assert joints[0]['limits'] == [[0, 0]]


def test_a_joint_in_a_component_placed_twice():
    design, _, frame, hinge = frame_with_hinge()
    design.rootComponent.occurrences = [at('Frame:1', frame), at('Frame:2', frame, TURN_Z)]
    seen_through(hinge, design.rootComponent.occurrences[0])
    joints, notes = exported(design)
    assert notes == []
    assert [(j['name'], j['a']['occurrence'], j['b']['occurrence']) for j in joints] == [
        ('Frame:1/Hinge', 'Frame:1/Block:2', 'Frame:1/Block:1'),
        ('Frame:2/Hinge', 'Frame:2/Block:2', 'Frame:2/Block:1')]
    assert [j['a']['point'] for j in joints] == [[10, 20, 30], [80, 30, 60]]
    assert [j['a']['x'] for j in joints] == [[1, 0, 0], [0, 1, 0]]


def test_joint_names_stay_unique():
    design, _, frame, hinge = frame_with_hinge()
    design.rootComponent.occurrences = [at('Frame:1', frame)]
    seen_through(hinge, *design.rootComponent.occurrences)
    frame.joints = [hinge, copy.copy(hinge)]
    assert [j['name'] for j in exported(design)[0]] == ['Frame:1/Hinge', 'Frame:1/Hinge (2)']


def test_a_joint_two_levels_down():
    design, _, frame, hinge = frame_with_hinge()
    outer = NS(name='Outer', entityToken='outer', bRepBodies=[], occurrences=[at('Frame:1', frame, TURN_X)])
    design.rootComponent.occurrences = [at('Outer:1', outer, TURN_Z)]
    seen_through(hinge, design.rootComponent.occurrences[0], outer.occurrences[0])
    joints, notes = exported(design)
    assert notes == []
    assert [j['name'] for j in joints] == ['Outer:1/Frame:1/Hinge']
    # The inner placement first: (10, 20, 30) -> (15, -30, 20), X stays, and Z -> -Y.
    # Then the outer one: (15, -30, 20) -> (130, 35, 50), X -> Y, and -Y -> X.
    # In the other order the point would be (85, -60, 30).
    for side, block in (('a', 'Block:2'), ('b', 'Block:1')):
        assert joints[0][side] == dict(occurrence=f'Outer:1/Frame:1/{block}',
                                       point=[130, 35, 50], z=[1, 0, 0], x=[0, 1, 0])


def test_a_joint_side_deeper_than_its_component():
    design, leaf, frame, hinge = frame_with_hinge()
    arm = NS(name='Arm', entityToken='arm', bRepBodies=[], occurrences=[at('Block:1', leaf)])
    frame.occurrences.append(at('Arm:1', arm))
    hinge.occurrenceOne = NS(name='Block:1', component=leaf, assemblyContext=frame.occurrences[2])
    design.rootComponent.occurrences = [at('Frame:1', frame)]
    seen_through(hinge, *design.rootComponent.occurrences)
    joints, notes = exported(design)
    assert notes == []
    assert joints[0]['b']['occurrence'] == 'Frame:1/Arm:1/Block:1'


def test_a_joint_side_on_a_subassembly_uses_its_own_geometry():
    design, leaf, frame, hinge = frame_with_hinge()
    arm = copy.copy(leaf)
    arm.name, arm.entityToken, arm.occurrences = 'Arm', 'arm', [at('Block:1', leaf)]
    arm.bRepBodies = [fakes.obj('BRepBody', name='Bar')]
    frame.occurrences.append(at('Arm:1', arm))
    hinge.occurrenceOne = frame.occurrences[2]
    design.rootComponent.occurrences = [at('Frame:1', frame)]
    seen_through(hinge, *design.rootComponent.occurrences)
    joints, _ = exported(design)
    assert joints[0]['b']['occurrence'] == 'Frame:1/Arm:1/Arm geometry'


def test_a_joint_in_a_mirrored_placement_is_refused():
    design, _, frame, hinge = frame_with_hinge()
    outer = NS(name='Outer', entityToken='outer', bRepBodies=[], occurrences=[at('Frame:1', frame)])
    design.rootComponent.occurrences = [
        at('Frame:1', frame), at('Frame:2', frame, MIRROR), at('Outer:1', outer, MIRROR)]
    seen_through(hinge, design.rootComponent.occurrences[0])
    joints, notes = exported(design)
    assert [j['name'] for j in joints] == ['Frame:1/Hinge']  # the placement that isn't mirrored
    assert notes == ['Info: Frame:2/Hinge: mirrored placement: Frame:2; skipped',
                     'Info: Outer:1/Frame:1/Hinge: mirrored placement: Outer:1; skipped']


def test_a_joint_side_that_cannot_be_placed_is_refused():
    def refusal(change):
        design, leaf, frame, hinge = frame_with_hinge()
        change(leaf, frame, hinge)
        design.rootComponent.occurrences = [at('Frame:1', frame)]
        seen_through(hinge, *design.rootComponent.occurrences)
        joints, notes = exported(design)
        assert joints == []
        return [note for note in notes if 'Hinge' in note]

    def mirrored(leaf, frame, hinge):
        frame.occurrences[0].transform2 = NS(asArray=lambda: MIRROR)
    assert refusal(mirrored) == ['Info: Frame:1/Hinge: mirrored placement: Frame:1/Block:1; skipped']

    def unreadable(leaf, frame, hinge):
        frame.occurrences[0].transform2 = NS(asArray=lambda: [2] + STILL[1:])
    assert refusal(unreadable) == ['Info: Frame:1/Hinge: placement was not exported '
                                   '(occurrence transform is not rigid): Frame:1/Block:1; skipped']

    def suppressed(leaf, frame, hinge):
        frame.occurrences[0].isSuppressed = True
    assert refusal(suppressed) == ['Info: Frame:1/Hinge: suppressed placement: Frame:1/Block:1; skipped']

    def absent(leaf, frame, hinge):
        hinge.occurrenceTwo = at('Block:9', leaf)
    assert refusal(absent) == ['Info: Frame:1/Hinge: missing occurrence: Frame:1/Block:9; skipped']

    def without(leaf, frame, hinge):
        hinge.occurrenceOne = None
    assert refusal(without) == ['Info: Frame/Hinge: origin frames, limits and offsets: '
                                'missing occurrence: the joint has no occurrenceOne; skipped']

    def subassembly(leaf, frame, hinge):
        pair = NS(name='Pair', entityToken='pair', bRepBodies=[],
                  occurrences=[at('Block:1', leaf), at('Block:2', leaf)])
        frame.occurrences.append(at('Pair:1', pair))
        hinge.occurrenceOne = frame.occurrences[2]
    assert refusal(subassembly) == [
        'Info: Frame:1/Hinge: cannot be tied to one placed part, the subassembly has no geometry '
        'of its own: Frame:1/Pair:1; skipped']

    def twins(leaf, frame, hinge):
        frame.occurrences[1].name = 'Block:1'
    assert refusal(twins) == [
        'Info: Frame:1/Hinge: cannot be tied to one placed part, two occurrences share the name: '
        'Frame:1/Block:1; skipped']


def test_a_joint_in_a_component_keeps_the_parallel_axes_check():
    design, _, frame, hinge = frame_with_hinge()
    hinge.geometryOrOriginOne.primaryAxisVector = fakes.pt(0, 1, 0)
    design.rootComponent.occurrences = [at('Frame:1', frame, TURN_Z)]
    seen_through(hinge, *design.rootComponent.occurrences)
    joints, notes = exported(design)
    assert joints == []
    assert len(notes) == 1 and 'joint axes are not parallel where the parts stand' in notes[0]


def test_joints_read_from_a_component_as_fusion_states_them():
    # The values Fusion gives for a component placed twice: every occurrence chain runs through
    # the first placement, and the frames are in the top design's space.
    design, leaf = assembly_design()
    frame = NS(name='Frame', entityToken='frame', bRepBodies=[], occurrences=[
        at('Base:1', leaf), at('Arm:1', leaf, STILL[:11] + [1] + STILL[12:]),
        at('Lid:1', leaf, STILL[:7] + [5] + STILL[8:])])
    first = at('Frame:1', frame, TURN_Z)
    # A quarter turn about X, then a move by (-120, 10, 60) mm: (x, y, z) -> (x - 120, 10 - z, 60 + y).
    second = at('Frame:2', frame, [1, 0, 0, -12, 0, 0, -1, 1, 0, 1, 0, 6, 0, 0, 0, 1])
    design.rootComponent.occurrences = [first, second]

    def side(name):
        return NS(name=name, component=leaf, fullPathName='Frame:1+' + name, assemblyContext=first)

    def seen(*origin):
        return NS(origin=fakes.pt(*origin), primaryAxisVector=fakes.pt(0, 0, -1),
                  secondaryAxisVector=fakes.pt(1, 0, 0))
    free = NS(isMinimumValueEnabled=False, isMaximumValueEnabled=False)
    motion = NS(jointType=1, rotationLimits=free, rotationValue=0)
    frame.joints = [NS(name='Hinge', jointMotion=motion, occurrenceOne=side('Arm:1'), occurrenceTwo=side('Base:1'),
                       geometryOrOriginOne=seen(9.5, 3, 4), geometryOrOriginTwo=seen(9.5, 3, 4),
                       isFlipped=False, offset=NS(value=0), angle=NS(value=0))]
    frame.asBuiltJoints = [NS(name='Lid hinge', jointMotion=motion, occurrenceOne=side('Lid:1'),
                              occurrenceTwo=side('Base:1'), geometry=seen(4.5, 3, 3.7))]
    joints, notes = exported(design)
    assert notes == []
    # In Frame's space the hinge is at (30 - 20, 100 - 95, 40 - 30) = (10, 5, 10) and the lid's at
    # (30 - 20, 100 - 45, 37 - 30) = (10, 55, 7). Both have Z = -Z and X = -Y there.
    one = dict(z=[0, 0, -1], x=[1, 0, 0])
    two = dict(z=[0, 1, 0], x=[0, 0, -1])
    expected = [('Frame:1', 'Hinge', 'Arm:1', [95, 30, 40], one),
                ('Frame:1', 'Lid hinge', 'Lid:1', [45, 30, 37], one),
                ('Frame:2', 'Hinge', 'Arm:1', [-110, 0, 65], two),
                ('Frame:2', 'Lid hinge', 'Lid:1', [-110, 3, 115], two)]
    assert [(j['name'], j['a'], j['b']) for j in joints] == [
        (f'{path}/{name}', dict(axes, occurrence=f'{path}/Base:1', point=point),
         dict(axes, occurrence=f'{path}/{part}', point=point))
        for path, name, part, point, axes in expected]


def test_the_longest_start_of_the_chain_is_the_placement_a_joint_is_read_through():
    design, _, frame, hinge = frame_with_hinge()
    outer = NS(name='Outer', entityToken='outer', bRepBodies=[], occurrences=[at('Frame:1', frame, TURN_X)])
    top = design.rootComponent.occurrences = [at('Frame:1', frame), at('Outer:1', outer, TURN_Z)]
    seen_through(hinge, top[1], outer.occurrences[0])
    joints, notes = exported(design)
    assert notes == []
    assert [(j['name'], j['a']['point']) for j in joints] == [
        ('Frame:1/Hinge', [10, 20, 30]), ('Outer:1/Frame:1/Hinge', [130, 35, 50])]


def test_a_joint_read_through_an_unusable_placement_is_refused():
    def refusal(change):
        design, _, frame, hinge = frame_with_hinge()
        top = design.rootComponent.occurrences = [at('Frame:1', frame), at('Frame:2', frame)]
        seen_through(hinge, top[0])
        change(hinge, top)
        joints, notes = exported(design)
        assert joints == []
        return [note for note in notes if 'Hinge' in note]

    def two_placements(hinge, top):
        hinge.occurrenceTwo.assemblyContext = top[1]
    assert refusal(two_placements) == [
        'Info: Frame/Hinge: its sides name different placements of the component: Frame:1 and Frame:2; skipped']

    def one_placement(hinge, top):
        hinge.occurrenceTwo.assemblyContext = None
    assert refusal(one_placement) == [
        'Info: Frame/Hinge: its sides name different placements of the component: Frame:1 and none; skipped']

    def mirrored(hinge, top):
        top[0].transform2 = NS(asArray=lambda: MIRROR)
    assert refusal(mirrored) == ['Info: Frame/Hinge: mirrored placement: Frame:1; skipped']

    def suppressed(hinge, top):
        top[0].isSuppressed = True
    assert refusal(suppressed) == ['Info: Frame/Hinge: suppressed placement: Frame:1; skipped']

    def joint_origins(hinge, top):
        top[0].transform2 = NS(asArray=lambda: TURN_Z)
        for member in ('geometryOrOriginOne', 'geometryOrOriginTwo'):
            setattr(hinge, member, NS(geometry=getattr(hinge, member)))
    assert refusal(joint_origins) == ['Info: Frame/Hinge: its frames come from joint origins only, '
                                      'and their space is not confirmed; skipped']


@pytest.mark.parametrize('height,placement,refused', [
    (3, TURN_Z, None),  # on the parts in Frame's space; the top design's reading gives (0, 90, 0), off them
    (1, TURN_Z, "can't be shown to be in the component's space"),
    (3, [1, 0, 0, 1] + STILL[4:], "fit both the component's space and the top design's"),
    (None, TURN_Z, 'could not tell whether the joint lies on its part')])
def test_a_joint_that_names_no_placement_needs_proof_of_its_space(monkeypatch, height, placement, refused):
    import sys
    kinds = NS(PointInsidePointContainment='in', PointOnPointContainment='on', PointOutsidePointContainment='out')
    core, fusion = NS(Point3D=NS(create=fakes.pt)), NS(PointContainment=kinds)
    for name, module in (('adsk', NS(core=core, fusion=fusion)), ('adsk.core', core), ('adsk.fusion', fusion)):
        monkeypatch.setitem(sys.modules, name, module)
    design, leaf, frame, _ = frame_with_hinge()
    if height is not None:  # the block is 40 x 30 mm, and this high in cm
        leaf.bRepBodies[0].pointContainment = lambda p: (
            'on' if 0 <= p.x <= 4 and 0 <= p.y <= 3 and 0 <= p.z <= height else 'out')
    design.rootComponent.occurrences = [at('Frame:1', frame, placement)]
    joints, notes = exported(design)
    if refused:
        assert joints == []
        assert [note for note in notes if 'Info: Frame/Hinge: ' in note and refused in note]
    else:
        assert [(j['name'], j['a']['point']) for j in joints] == [('Frame:1/Hinge', [80, 30, 60])]


def test_a_joint_of_the_top_component_names_the_full_path_of_a_deeper_side():
    design, leaf = assembly_design()
    outer = NS(name='Outer', entityToken='outer', bRepBodies=[], occurrences=[at('Block:1', leaf)])
    root = design.rootComponent
    root.occurrences.append(at('Outer:1', outer))
    root.asBuiltJoints = [NS(name='Fix', jointMotion=NS(jointType=0), geometry=joint_geometry(),
                             occurrenceOne=NS(name='Block:1', assemblyContext=root.occurrences[2]),
                             occurrenceTwo=root.occurrences[1])]
    joints, notes = exported(design)
    assert notes == []
    assert [(j['a']['occurrence'], j['b']['occurrence']) for j in joints] == [('Block:2', 'Outer:1/Block:1')]
    # A subassembly without geometry of its own is not a part to hold.
    root.asBuiltJoints[0].occurrenceOne = root.occurrences[2]
    joints, notes = exported(design)
    assert joints == []
    assert notes == ['Info: Root/Fix: cannot be tied to one placed part, the subassembly has no '
                     'geometry of its own: Outer:1; skipped']


def tilted(kind='rigid', gap=0.0, offset=0.0, angle=0.0):
    """Two sides at (10, 20, 30) mm whose axes are square to each other."""
    from extract.joints import seat
    return seat(dict(type=kind, offset=offset, angle=angle,
                     a=dict(occurrence='fixed', point=[10, 20, 30], x=[0, 1, 0], z=[1, 0, 0]),
                     b=dict(occurrence='moving', point=[10, 20, 30 + gap], x=[1, 0, 0], z=[0, 0, 1])))


@pytest.mark.parametrize('gap', [0.0, 0.0005])
def test_a_rigid_joint_with_other_axes_holds_the_parts_where_they_stand(gap):
    row = tilted(gap=gap)
    # Equal frames, axes kept the same way (flip), and no offset or angle: nothing moves.
    assert row['a'] == dict(occurrence='fixed', point=[10, 20, 30], x=[0, 1, 0], z=[1, 0, 0])
    assert row['b'] == dict(row['a'], occurrence='moving')
    assert (row['flip'], row['offset'], row['angle']) == (True, 0, 0)


@pytest.mark.parametrize('change', [
    dict(gap=0.002), dict(offset=2.0), dict(angle=15.0), dict(kind='slider'), dict(kind='revolute')])
def test_other_joints_with_axes_that_are_not_parallel_stay_refused(change):
    with pytest.raises(ValueError, match='joint axes are not parallel where the parts stand'):
        tilted(**change)


def test_a_rigid_joint_with_parallel_axes_keeps_its_own_frames():
    row = seated('rigid', [], [0, 0, 5], facing=-1, offset=5)
    assert row['b'] == dict(occurrence='moving', point=[0, 0, 5], x=[1, 0, 0], z=[0, 0, -1])
    assert (row['flip'], row['offset']) == (False, 5)


# Limits, rest values, and motion. Fusion's values are in cm and radians, the model's in mm and degrees.

def bounds(low=None, high=None, rest=None):
    return NS(isMinimumValueEnabled=low is not None, minimumValue=low or 0,
              isMaximumValueEnabled=high is not None, maximumValue=high or 0,
              isRestValueEnabled=rest is not None, restValue=rest or 0)


def degrees(value):
    return value * 3.141592653589793 / 180


def top_joint(motion, as_built=False, moved=(0, 0, 0), first=STILL, second=STILL):
    """A design with one joint, on its top component, whose moving side stands `moved` cm away."""
    design, leaf = assembly_design()
    root = design.rootComponent
    root.occurrences = [at('Block:1', leaf, first), at('Block:2', leaf, second)]
    moving = joint_geometry()
    moving.origin = NS(**dict(zip('xyz', moved)))
    joint = NS(name='Travel', jointMotion=motion, occurrenceOne=root.occurrences[0],
               occurrenceTwo=root.occurrences[1], geometry=joint_geometry(), geometryOrOriginOne=moving,
               geometryOrOriginTwo=joint_geometry(), isFlipped=False, offset=NS(value=0), angle=NS(value=0))
    setattr(root, 'asBuiltJoints' if as_built else 'joints', [joint])
    return design


def slide(limits, value=0, direction=2, **extra):
    return NS(jointType=2, slideDirection=direction, slideLimits=limits, slideValue=value, **extra)


def turn(limits, value=0, **extra):
    return NS(jointType=1, rotationAxis=2, rotationLimits=limits, rotationValue=value, **extra)


@pytest.mark.parametrize('as_built', [False, True])
@pytest.mark.parametrize('motion,left_out', [
    (slide(bounds(low=-.7)), 'slide limits: only the minimum (-7 mm)'),
    (slide(bounds(high=1.9)), 'slide limits: only the maximum (19 mm)'),
    (turn(bounds(low=degrees(-30))), 'rotation limits: only the minimum (-30 degrees)'),
    (turn(bounds(high=degrees(90))), 'rotation limits: only the maximum (90 degrees)')])
def test_a_one_sided_limit_is_left_out_by_name(motion, left_out, as_built):
    joints, notes = exported(top_joint(motion, as_built))
    assert [j['limits'] for j in joints] == [[None]]
    assert notes == [f'Info: Root/Travel: exported without {left_out} is set, and a joint limit needs both sides']


def test_a_one_sided_limit_leaves_the_other_motion_limited():
    motion = NS(jointType=3, rotationAxis=2, rotationLimits=bounds(low=0), rotationValue=0,
                slideLimits=bounds(-.7, 1.9), slideValue=0)
    joints, notes = exported(top_joint(motion))
    assert joints[0]['limits'] == [None, [-7, 19]]
    assert len(notes) == 1 and 'without rotation limits: only the minimum (0 degrees)' in notes[0]


@pytest.mark.parametrize('limits,expected', [(bounds(-.7, 1.9, rest=.4), [-7, 19]), (bounds(rest=.4), None)])
def test_a_rest_value_is_left_out_by_name_and_the_limits_stay(limits, expected):
    joints, notes = exported(top_joint(slide(limits)))
    assert joints[0]['limits'] == [expected]
    assert notes == ['Info: Root/Travel: the rest value (4 mm) of the slide limits was left out']


def test_what_was_left_out_is_named_for_each_placement_of_a_component():
    design, _, frame, hinge = frame_with_hinge()
    hinge.jointMotion.rotationLimits = bounds(high=degrees(90))
    design.rootComponent.occurrences = [at('Frame:1', frame), at('Frame:2', frame, TURN_Z)]
    seen_through(hinge, design.rootComponent.occurrences[0])
    joints, notes = exported(design)
    assert [j['limits'] for j in joints] == [[None], [None]]
    assert [note.split(': exported without rotation limits')[0] for note in notes] == [
        'Info: Frame:1/Hinge', 'Info: Frame:2/Hinge']


@pytest.mark.parametrize('motion,expected', [
    # The parts stand at 20 degrees: -30 - 20 = -50 and 90 - 20 = 70.
    (turn(bounds(degrees(-30), degrees(90)), degrees(20)), [[-50, 70]]),
    # The parts stand at -20 degrees: -30 + 20 = -10 and 90 + 20 = 110.
    (turn(bounds(degrees(-30), degrees(90)), degrees(-20)), [[-10, 110]]),
    # The parts stand at 3 mm: -7 - 3 = -10 and 19 - 3 = 16.
    (slide(bounds(-.7, 1.9), .3), [[-10, 16]]),
    # The parts stand at -4 mm: -7 + 4 = -3 and 19 + 4 = 23.
    (slide(bounds(-.7, 1.9), -.4), [[-3, 23]]),
    (slide(bounds(-.7, 1.9), .3, direction=0), [[-10, 16]]),
    # At the upper stop: -7 - 19 = -26 and 19 - 19 = 0.
    (slide(bounds(-.7, 1.9), 1.9), [[-26, 0]]),
    (slide(bounds(), .3), [None]),
    (NS(jointType=3, rotationAxis=2, rotationLimits=bounds(degrees(-30), degrees(90)),
        rotationValue=degrees(20), slideLimits=bounds(-.7, 1.9), slideValue=.3), [[-50, 70], [-10, 16]])])
def test_as_built_limits_count_from_where_the_parts_stand(motion, expected):
    joints, notes = exported(top_joint(motion, as_built=True))
    assert notes == []
    assert len(joints[0]['limits']) == len(expected)
    for got, want in zip(joints[0]['limits'], expected):
        assert got == (want and pytest.approx(want, abs=1e-9))
    assert 'values' not in joints[0]


def unstated(motion, member):
    delattr(motion, member)
    return motion


@pytest.mark.parametrize('motion,reason', [
    (unstated(turn(bounds(-1, 1), .5), 'rotationAxis'), r'axis direction \(rotationAxis\) is not stated'),
    (unstated(slide(bounds(-1, 1), .5), 'slideDirection'), r'axis direction \(slideDirection\) is not stated'),
    (slide(bounds(-1, 1), 1.5), 'stands outside its limits'),
    (NS(jointType=4, rotationAxis=2, slideDirection=2, rotationLimits=bounds(), rotationValue=0,
        slideLimits=bounds(-1, 1), slideValue=.5), 'as-built pin_slot joint with nonzero motion'),
    (NS(jointType=5, normalDirection=2, primarySlideLimits=bounds(-1, 1), primarySlideValue=.5,
        secondarySlideLimits=bounds(), secondarySlideValue=0, rotationLimits=bounds(), rotationValue=0),
     'as-built planar joint with nonzero motion'),
    (NS(jointType=6, rollLimits=bounds(), rollValue=0, pitchLimits=bounds(), pitchValue=0,
        yawLimits=bounds(-1, 1), yawValue=.5), 'ball joint away from its rest position')])
def test_an_as_built_joint_that_cannot_be_rebased_is_refused(motion, reason):
    from extract.joints import extract_joint
    joint = top_joint(motion, as_built=True).rootComponent.asBuiltJoints[0]
    with pytest.raises(ValueError, match=reason):
        extract_joint(joint, True)


def custom(value=0, limits=None, vector=(.6, .8, 0)):
    return slide(limits or bounds(-1, 2), value, direction=3, slideDirectionVector=fakes.pt(*vector))


@pytest.mark.parametrize('vector', [(.6, .8, 0), (3, 4, 0)])
def test_a_custom_slide_direction_becomes_the_joint_axis(vector):
    # 5 mm along (0.6, 0.8, 0) is (3, 4, 0) mm. Block:1 is turned, but in its space the same numbers
    # would be the direction (-0.8, 0.6, 0), and the part would stand at (-4, 3, 0) mm.
    joints, notes = exported(top_joint(custom(.5, vector=vector), moved=(.3, .4, 0), first=TURN_Z))
    assert notes == []
    row = joints[0]
    for side in ('a', 'b'):
        assert row[side]['z'] == pytest.approx([.6, .8, 0])
        assert row[side]['x'] == pytest.approx([0, 0, 1])
    assert (row['a']['point'], row['b']['point']) == ([0, 0, 0], pytest.approx([3, 4, 0]))
    assert (row['values'], row['limits'], row['flip']) == ([5], [[-10, 20]], True)


def test_an_as_built_custom_slide_direction_with_motion():
    joints, notes = exported(top_joint(custom(.5), as_built=True))
    assert notes == []
    assert joints[0]['a']['z'] == pytest.approx([.6, .8, 0])
    assert joints[0]['limits'] == [[-15, 15]]  # -10 - 5 and 20 - 5


@pytest.mark.parametrize('change,reason', [
    (dict(first=TURN_Z), "can't be shown to be in the top design's space"),
    (dict(second=TURN_Z), "can't be shown to be in the top design's space"),
    (dict(first=TURN_Z, as_built=True, motion=custom(.5)), "can't be shown to be in the top design's space"),
    (dict(moved=(-.4, .3, 0), motion=custom(.5)), 'joint position does not match'),
    (dict(motion=custom(vector=(0, 0, 0))), 'slideDirectionVector has no length'),
    (dict(motion=slide(bounds(-1, 1), direction=3)), 'slideDirectionVector is unavailable')])
def test_an_uncertain_custom_slide_direction_is_refused(change, reason):
    joints, notes = exported(top_joint(**dict(dict(motion=custom()), **change)))
    assert joints == []
    assert len(notes) == 1 and reason in notes[0] and notes[0].endswith('; skipped')


@pytest.mark.parametrize('as_built', [False, True])
def test_a_custom_slide_direction_inside_a_component_is_refused(as_built):
    design, _, frame, hinge = frame_with_hinge(as_built)
    hinge.jointMotion = custom()
    design.rootComponent.occurrences = [at('Frame:1', frame)]
    seen_through(hinge, *design.rootComponent.occurrences)
    joints, notes = exported(design)
    assert joints == []
    assert len(notes) == 1 and 'not supported yet for a joint inside a component; skipped' in notes[0]
