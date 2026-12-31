import copy
import gc
import itertools
import json
import math
from pathlib import Path
import time
import traceback
import weakref

import pytest
import fakes
from fakes import NS
from extract import extract_design, features
from extract import model as model_module
from extract.assembly import matrix_mm
from extract.runner import (LINKED_ASKS, LINKED_MODIFIED, LINKED_UNRESTORED, MODIFIED, RECOMPUTED, extract_preserving_design,
                            has_linked)
from test_extract import _base_flange, box_design, validate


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


def test_a_sketch_of_a_component_placed_twice_keeps_its_relations_once():
    design, _ = assembly_design()
    sketch = design.timeline.item(0).entity
    lines = sketch.sketchCurves.sketchLines
    sketch.geometricConstraints = [fakes.obj('HorizontalConstraint', line=lines[0])]
    sketch.sketchDimensions = [fakes.obj(
        'SketchLinearDimension', entityOne=lines[0].startSketchPoint, entityTwo=lines[0].endSketchPoint,
        orientation=1, isDriving=True, parameter=NS(name='Width', value=4, expression='40 mm'))]
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    part, = model['assembly']['documents'].values()
    assert part['timeline'][0]['relations'] == [
        {'type': 'horizontal', 'refs': ['l1']},
        {'type': 'distance', 'refs': ['l1.start', 'l1.end'], 'value': 40, 'expression': '40 mm',
         'parameter': 'Width', 'orientation': 'horizontal'}]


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
    notes = [f"Info: {name}: captured position skipped; the placed parts give their positions"
             for name in names]
    assert model['warnings'] == notes
    expected['warnings'] = notes
    assert model == expected
    assert design.timeline.markerPosition == original_marker


def test_a_component_whose_bodies_are_gone_builds_none():
    design, leaf = assembly_design()
    leaf.bRepBodies = []
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    part = next(iter(model['assembly']['documents'].values()))
    assert [item['kind'] for item in part['timeline']] == ['sketch']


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


def test_a_component_without_steps_keeps_its_solids_beside_its_meshes(monkeypatch):
    record_steps(monkeypatch)
    design, leaf = assembly_design()
    leaf.bRepBodies, leaf.meshBodies, leaf.parentDesign = [stored_body()], [scan_mesh()], design
    design.timeline, design.exportManager = fakes.Timeline([]), 'manager'
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    part, = model['assembly']['documents'].values()
    assert [s['kind'] for s in part['timeline']] == ['base_step', 'base_mesh']
    assert [b['name'] for b in part['timeline'][0]['step_bodies']] == ['Body1']
    assert part['timeline'][1]['body_name'] == 'Scan'
    assert [b['name'] for b in part['bodies']] == ['Body1', 'Scan']
    assert 'stored' not in part  # the shapes are written once
    assert part['warnings'] == ['Block: no feature of its own makes its bodies; kept as stored geometry']


def test_an_opened_design_with_only_a_mesh_step_does_not_replace_the_solid(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    leaf.meshBodies = own.rootComponent.meshBodies = [scan_mesh()]
    host.timeline = own.timeline = fakes.Timeline([])
    model = open_and_extract(app, host)
    validate(model)
    part = linked_part(model)
    assert [s['kind'] for s in part['timeline']] == ['base_step', 'base_mesh']
    assert [b['name'] for b in part['timeline'][0]['step_bodies']] == ['Body1']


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
    assert any('mirror inputs can only be bodies and features; selected: Occurrence, BRepBody Body1' in warning for warning in part['warnings'])
    assert not any('mirror of components skipped' in warning for warning in model['warnings'])


def mirror_in_timeline(design, leaf, inputs, readable=True, stuck=False):
    """A mirror at the end of the timeline that states its inputs only just before it, as Fusion does."""
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    at = len(entries)

    class Mirror:
        objectType, entityToken, parentComponent = 'adsk::fusion::MirrorFeature', 'mirror-1', leaf
        mirrorPlane = NS(geometry=NS(origin=fakes.pt(0, 0, 0), normal=fakes.pt(1, 0, 0)))

        @property
        def inputEntities(self):
            if not readable or design.timeline.markerPosition != at:
                raise RuntimeError("3 : Didn't roll editing feature back.")
            return inputs

    class Stuck(fakes.Timeline):
        __slots__ = ('left',)

        @property
        def markerPosition(self):
            return self.left

        @markerPosition.setter
        def markerPosition(self, value):
            if getattr(self, 'left', None) == at:
                raise RuntimeError('3 : the marker stays')
            self.left = value

    design.timeline = (Stuck if stuck else fakes.Timeline)(entries + [fakes.timeline_object(Mirror(), 'Mirror1')])
    return at + 1


def test_a_mirror_states_its_inputs_just_before_it():
    design, leaf = assembly_design()
    end = mirror_in_timeline(design, leaf, [fakes.obj('BRepBody', name='Body1')])
    model = extract_design(fakes.fake_app(), design)
    part, = model['assembly']['documents'].values()
    assert [row['kind'] for row in part['timeline']] == ['sketch', 'extrude', 'mirror']
    assert part['timeline'][-1]['bodies'] == ['Body1']
    assert not any('Mirror1' in warning for warning in model['warnings'])
    assert design.timeline.markerPosition == end
    validate(model)


def test_a_mirror_of_components_states_its_inputs_just_before_it():
    design, leaf = assembly_design()
    end = mirror_in_timeline(design, leaf, [fakes.obj('Occurrence', component=leaf)])
    model = extract_design(fakes.fake_app(), design)
    part, = model['assembly']['documents'].values()
    assert [row['kind'] for row in part['timeline']] == ['sketch', 'extrude']
    assert any('Mirror1: mirror of components skipped' in warning for warning in model['warnings'])
    assert design.timeline.markerPosition == end


def test_a_mirror_whose_inputs_stay_unreadable_is_refused_in_its_component():
    design, leaf = assembly_design()
    end = mirror_in_timeline(design, leaf, [], readable=False)
    model = extract_design(fakes.fake_app(), design)
    part, = model['assembly']['documents'].values()
    assert any('Mirror1' in warning and "Didn't roll editing feature back" in warning for warning in part['warnings'])
    assert not any('the step is left out because its component could not be found' in warning for warning in model['warnings'])
    assert design.timeline.markerPosition == end


def test_an_export_stops_when_the_marker_stays_before_a_mirror():
    design, leaf = assembly_design()
    mirror_in_timeline(design, leaf, [fakes.obj('BRepBody', name='Body1')], stuck=True)
    with pytest.raises(Exception, match="couldn't put its timeline position slider back after Mirror1"):
        extract_design(fakes.fake_app(), design)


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
        'Position1: the step is left out because its component could not be found: entity unavailable']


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
    assert any('Hinge' in r and 'limits, and offsets' in r for r in model['warnings'])
    assert sum('Pin origin' in r for r in model['warnings']) == 1


def test_mirrored_placements_are_exported_with_their_reflection():
    design, leaf = assembly_design()
    mirrored = [-1,0,0,4, 0,1,0,0, 0,0,1,0, 0,0,0,1]
    design.rootComponent.occurrences[1].transform2 = NS(asArray=lambda: mirrored)
    sub = NS(name='Sub', entityToken='sub', bRepBodies=[], occurrences=[occurrence('Block:1', leaf)])
    sub.occurrences[0].transform2 = NS(asArray=lambda: mirrored)
    holder = occurrence('Sub:1', sub)
    holder.transform2 = NS(asArray=lambda: mirrored)
    design.rootComponent.occurrences.append(holder)
    design.allComponents.append(sub)
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    a = model['assembly']
    assert a['refusals'] == []
    assert a['occurrences'][1]['matrix_mm'] == [-1,0,0,40, 0,1,0,0, 0,0,1,0]
    assert a['occurrences'][2]['matrix_mm'][0] == -1
    # Both placements of the part inside a mirrored one come over; the converter composes them.
    child = a['occurrences'][2]['children'][0]
    assert child['matrix_mm'][0] == -1
    assert len({a['occurrences'][0]['document'], a['occurrences'][1]['document'], child['document']}) == 1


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
    motion = NS(jointType=kind, slideDirection=0 if kind == 4 else 2, **{key: bounds for key in (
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
    if kind == 6:  # a ball joint can't have one
        joint.offset.value = joint.geometryOrOriginOne.origin.z = 0
    row = extract_joint(joint, as_built)
    assert row['type'] == TYPES[kind]
    # Side b is the one SolidCraft moves; Fusion moves occurrenceOne.
    assert row['b']['occurrence'] == 'Block:1'
    assert row['a']['occurrence'] == 'Block:2'
    assert row['a']['z'] == [0, 0, 1]
    if not as_built:
        assert row['offset'] == (0 if kind == 6 else 2)
        assert row['angle'] == pytest.approx(0 if kind == 6 else 0.5*180/3.141592653589793)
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
    assert any('Plane1: the step is left out because Fusion does not say which component it belongs to' in r for r in a['refusals'])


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
    assert any('the step is left out because Fusion does not say which component it belongs to' in r for r in a['refusals'])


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
    with pytest.raises(ValueError, match='slider joint inside a component: the custom slide direction cannot be placed in the design with certainty'):
        extract_joint(_slider(3))
    with pytest.raises(ValueError, match='position does not match'):  # the parts stand at zero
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


@pytest.mark.parametrize('stays', [False, True])
def test_a_part_moved_back_while_the_steps_are_sorted_is_put_back_before_it_is_read(monkeypatch, stays):
    # Finding out which component a step changes rolls the timeline, and that undoes an uncaptured move.
    from extract import assembly
    design, _ = assembly_design()
    second = design.rootComponent.occurrences[1]
    on_screen, captured = [1,0,0,4, 0,1,0,0, 0,0,1,0, 0,0,0,1], [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]

    class Second:
        cells = on_screen

        @property
        def transform2(self):
            cells = list(self.cells)
            return NS(asArray=lambda: cells)

        @transform2.setter
        def transform2(self, matrix):
            if not stays:
                self.cells = matrix.asArray()

    kept = {name: value for name, value in vars(second).items() if name != 'transform2'}
    second = Second()
    vars(second).update(kept)
    design.rootComponent.occurrences[1] = second
    design.rootComponent.allOccurrences = list(design.rootComponent.occurrences)
    refuse_collapsed = assembly.refuse_collapsed

    def rolls(entry):
        second.cells = captured
        return refuse_collapsed(entry)
    monkeypatch.setattr(assembly, 'refuse_collapsed', rolls)
    model = extract_design(fakes.fake_app(), design)
    assert model['assembly']['occurrences'][1]['matrix_mm'][3] == (0 if stays else 40)
    said = [w for w in model['warnings'] if 'moved these back while their steps were read' in w]
    assert [second.name in w for w in said] == ([True] if stays else [])


def test_a_suppressed_occurrence_is_read_from_its_timeline_entry():
    design, _ = assembly_design()
    first = design.rootComponent.occurrences[0]
    del first.isSuppressed
    first.timelineObject = NS(isSuppressed=True)
    a = extract_design(fakes.fake_app(), design)['assembly']
    assert a['occurrences'][0]['suppressed'] is True


@pytest.mark.parametrize('direction,message', [
    (3, 'slider joint inside a component: the custom slide direction cannot be placed in the design with certainty'),
    (9, 'slider joint: the custom slide direction cannot be placed in the design with certainty'),
    (None, 'slider joint: Fusion does not give its slide direction')])
def test_slider_unverified_direction_refuses(direction, message):
    from extract.joints import extract_joint
    joint = slider_joint(direction)
    if direction is None:
        del joint.jointMotion.slideDirection
    with pytest.raises(ValueError, match=message):
        extract_joint(joint)


@pytest.mark.parametrize('direction,offsets,moved,stated', [
    # The slide is the joint's Z in the export. Its X and Y are the next two axes of Fusion's frame.
    (0, dict(offset=.2), (.3, 0, .2), dict(offset=0, offset_y=2)),
    (1, dict(offset=.2), (0, .3, .2), dict(offset=0, offset_x=2)),
    (0, dict(offsetX=.5), (.8, 0, 0), dict(offset=5)),
    (2, dict(offsetX=.5, offsetY=-.4), (.5, -.4, .3), dict(offset=0, offset_x=5, offset_y=-4))])
def test_a_slider_keeps_its_offset_across_the_slide(direction, offsets, moved, stated):
    from extract.joints import extract_joint
    joint = slider_joint(direction)
    joint.geometryOrOriginOne.origin = NS(**dict(zip('xyz', moved)))
    for member, value in offsets.items():
        setattr(joint, member, NS(value=value))
    row = extract_joint(joint)
    assert {key: row[key] for key in row if key.startswith('offset')} == pytest.approx(stated)
    assert row['values'] == [3]


@pytest.mark.parametrize('moved,z', [((.3, 0, 0), [1, 0, 0]), ((-.3, 0, 0), [-1, 0, 0]), ((0, .3, 0), None)])
def test_a_slider_with_a_half_turn_follows_the_side_its_travel_shows(moved, z):
    from extract.joints import extract_joint
    joint = slider_joint(0)
    joint.angle.value = math.pi
    joint.geometryOrOriginOne.origin = NS(**dict(zip('xyz', moved)))
    joint.geometryOrOriginOne.secondaryAxisVector = NS(x=-1, y=0, z=0)
    if z is None:
        with pytest.raises(ValueError, match='position does not match'):
            extract_joint(joint)
        return
    row = extract_joint(joint)
    assert row['a']['z'] == row['b']['z'] == z
    assert row['a']['x'] == row['b']['x']
    assert (row['flip'], row['angle'], row['values'], row['limits']) == (True, 0, [3], [[-7, 19]])


def test_a_slider_with_a_half_turn_at_zero_is_refused():
    from extract.joints import extract_joint
    joint = slider_joint(0)
    joint.jointMotion.slideValue = 0
    joint.geometryOrOriginOne.secondaryAxisVector = NS(x=-1, y=0, z=0)
    with pytest.raises(ValueError, match='two sides give different slide directions'):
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
    with pytest.raises(ValueError, match="planar joint: one side is on the top component itself, and such a joint can't be exported yet"):
        extract_joint(joint)


@pytest.mark.parametrize('member', ['origin', 'primaryAxisVector', 'secondaryAxisVector'])
def test_missing_joint_frame_member_named_refusal(member):
    from extract.joints import origin
    geometry = joint_geometry()
    delattr(geometry, member)
    with pytest.raises(ValueError, match=f'Fusion does not give the joint setting {member}; check the joint in Fusion and export again'):
        origin(geometry, NS(name='Endpoint'))


def test_missing_planar_limit_member_named_refusal():
    from extract.joints import extract_joint
    joint = NS(jointMotion=NS(jointType=5), occurrenceOne=NS(name='First'),
               occurrenceTwo=NS(name='Second'), geometryOrOriginOne=joint_geometry(),
               geometryOrOriginTwo=joint_geometry(), name='Connection')
    with pytest.raises(ValueError, match='Fusion does not give the joint setting primarySlideLimits; check the joint in Fusion and export again'):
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

    design.timeline._items.append(Broken())
    marker = design.timeline.markerPosition = design.timeline.count
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assert model['assembly']['refusals'] == []
    assert len(model['warnings']) == 1
    assert 'Unreadable operation: the step is left out because its component could not be found' in model['warnings'][0]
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
    assert entry['reason'] == ('Ring: circular pattern of components: Fusion does not identify the copies it made. '
                               'Repeating the pattern could place them twice, so only their finished positions are exported')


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
    assert 'design' not in a['documents'][host['document']]['source']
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
    assert any('placed part self: Block: cyclic component hierarchy' in r for r in a['refusals'])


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


def test_an_offset_in_a_linked_part_stays_a_step_with_the_place_its_face_had():
    host, leaf, linked = linked_fixture()
    # The block is 10 mm high here, after an offset of 2 mm and another of 1 mm.
    top = fakes.obj('BRepFace', pointOnFace=fakes.pt(2, 1.5, 1), geometry=fakes.obj('Plane'), edges=[],
                    evaluator=NS(getNormalAtPoint=lambda at: (True, fakes.pt(0, 0, 1))))
    for name, distance in (('Offset1', .2), ('Offset2', .1)):
        step = fakes.obj('OffsetFacesFeature', distance=fakes.param(distance), inputFaces=[top], parentComponent=leaf)
        linked.timeline.entries.append(fakes.timeline_object(step, name))
    model = extract_design(fakes.fake_app(), host)
    validate(model)
    part = linked_part(model)
    assert [(row['kind'], row.get('faces')) for row in part['timeline'][2:]] == [
        ('offset_faces', [pytest.approx([20, 15, 7])]), ('offset_faces', [pytest.approx([20, 15, 9])])]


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


def test_a_linked_part_that_keeps_bodies_removes_the_one_it_moved_down():
    """Without its design open, only the names show which body went to the component under it."""
    host, leaf, linked = linked_fixture()
    moved, kept = fakes.fake_body('Body1', 1, 6, (0, 0, 0)), fakes.fake_body('Body2', 2, 6, (5, 0, 0))
    host.timeline, extrude = fakes.Timeline([]), linked.timeline.entries[1].entity
    extrude.bodies, leaf.bRepBodies = [moved], [kept]
    child = NS(name='Cap', entityToken='cap', occurrences=[], bRepBodies=[moved], parentDesign=linked)
    leaf.occurrences = [occurrence('Cap:1', child)]
    linked.allComponents = [leaf, child]
    model = extract_design(fakes.fake_app(), host)
    part = by_name(model)['Block']
    assert [s['kind'] for s in part['timeline']] == ['sketch', 'extrude', 'remove']
    assert part['timeline'][-1]['bodies'] == ['Body1']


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


def test_nested_linked_extrude_never_reads_rollback_only_participants(monkeypatch):
    record_steps(monkeypatch)
    host, leaf, linked = linked_fixture()
    host.exportManager = 'host manager'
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
    assert not any('the step is left out because its component could not be found' in warning for warning in model['warnings'])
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
    """State the joint as Fusion does, seen through these placements of its component, the top level
    first: its occurrences and origins in the top design's space, but its axes in the component's."""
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

            def moved(v):
                return fakes.pt(*(m[i]*v.x + m[i+1]*v.y + m[i+2]*v.z + m[i+3] for i in (0, 4, 8)))
            side.origin = moved(side.origin)


def times(outer, inner):
    """The 4x4 product of two row-major matrices: the inner placement first."""
    return [sum(outer[r*4+k] * inner[k*4+c] for k in range(4)) for r in range(4) for c in range(4)]


def list_occurrences(design, moved=None):
    """List every placed part as Fusion does on the top component, with its matrix in the top
    design's space. `moved` gives the matrix in its parent of a part that stands differently there."""
    found = []

    def walk(component, context, path, world):
        for child in getattr(component, 'occurrences', None) or []:
            here = path + (child.name,)
            matrix = times(world, (moved or {}).get(here) or child.transform2.asArray())
            placed = NS(name=child.name, component=child.component, assemblyContext=context,
                        transform2=NS(asArray=lambda matrix=matrix: matrix))
            found.append(placed)
            walk(child.component, placed, here, matrix)
    walk(design.rootComponent, None, (), STILL)
    design.rootComponent.allOccurrences = found


def exported(design):
    if not hasattr(design.rootComponent, 'allOccurrences'):
        list_occurrences(design)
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
    assert refusal(mirrored) == ['Info: Frame/Hinge: joint origin positions, axes, limits, and offsets: '
                                 'mirrored placement: Frame:1/Block:1; skipped']

    def unreadable(leaf, frame, hinge):
        frame.occurrences[0].transform2 = NS(asArray=lambda: [2] + STILL[1:])
    assert refusal(unreadable) == ['Info: Frame/Hinge: joint origin positions, axes, limits, and offsets: '
                                 'placement was not exported '
                                   '(a placed part is scaled or distorted rather than only moved or turned): Frame:1/Block:1; skipped']

    def suppressed(leaf, frame, hinge):
        frame.occurrences[0].isSuppressed = True
    assert refusal(suppressed) == ['Info: Frame/Hinge: joint origin positions, axes, limits, and offsets: '
                                 'suppressed placement: Frame:1/Block:1; skipped']

    def absent(leaf, frame, hinge):
        hinge.occurrenceTwo = at('Block:9', leaf)
    assert refusal(absent) == ['Info: Frame/Hinge: joint origin positions, axes, limits, and offsets: '
                                 'missing occurrence: Frame:1/Block:9; skipped']

    def without(leaf, frame, hinge):
        hinge.occurrenceOne = None
    assert refusal(without) == ['Info: Frame/Hinge: joint origin positions, axes, limits, and offsets: '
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
        'Info: Frame/Hinge: joint origin positions, axes, limits, and offsets: cannot be tied to one placed part, '
        'two occurrences share the name: Frame:1/Block:1; skipped']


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
    # the first placement, the origins are in the top design's space, and the axes are in Frame's.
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
    # (30 - 20, 100 - 45, 37 - 30) = (10, 55, 7). The first placement keeps -Z and turns X to Y;
    # the second turns -Z to Y and keeps X.
    one = dict(z=[0, 0, -1], x=[0, 1, 0])
    two = dict(z=[0, 1, 0], x=[1, 0, 0])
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


# A joint's position in each placement. The numbers are what Fusion gave for one component placed
# twice, after its hinge was turned: only the first placement's arm moved.

TURNED = 0.4991641660703783  # radians, the hinge's value in the first placement
COS, SIN = 0.877983, 0.478692  # as Fusion's matrices show them
# A quarter turn about X, then a move by (-120, 10, 60) mm: (x, y, z) -> (x - 120, 10 - z, 60 + y).
LEANING = [1, 0, 0, -12, 0, 0, -1, 1, 0, 1, 0, 6, 0, 0, 0, 1]
# (x, y, z) -> (z - 120, x + 10, y + 60) mm.
TILTED = [0, 0, 1, -12, 1, 0, 0, 1, 0, 1, 0, 6, 0, 0, 0, 1]
ARM = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 1, 0, 0, 0, 1]
FREE = NS(isMinimumValueEnabled=False, isMaximumValueEnabled=False)


def turned_arm(angle=TURNED):
    """The arm in Frame, turned about -Z through the hinge at (10, 5) mm."""
    c, s = math.cos(angle), math.sin(angle)
    return [c, s, 0, 1 - c - .5*s, -s, c, 0, .5 + s - .5*c, 0, 0, 1, 1, 0, 0, 0, 1]


def two_frames(first, second, seen, lid, moved=None, kind=1, **motion):
    """Frame:1 and Frame:2, a hinge read at `seen` through Frame:1, and a lid's hinge at `lid`."""
    design, leaf = assembly_design()
    frame = NS(name='Frame', entityToken='frame', bRepBodies=[], occurrences=[
        at('Base:1', leaf), at('Arm:1', leaf, ARM), at('Lid:1', leaf, STILL[:7] + [5] + STILL[8:])])
    root = design.rootComponent
    root.occurrences = [at('Frame:1', frame, first), at('Frame:2', frame, second)]
    list_occurrences(design, moved)
    placed = {'+'.join(filter(None, [o.assemblyContext and o.assemblyContext.name, o.name])): o
              for o in root.allOccurrences}

    def side(*origin):
        return NS(origin=fakes.pt(*origin), primaryAxisVector=fakes.pt(0, 0, -1),
                  secondaryAxisVector=fakes.pt(1, 0, 0))

    def hinge(path, origin, **values):
        return NS(name='Hinge', jointMotion=NS(jointType=kind, **dict(
                      dict(rotationLimits=FREE, slideLimits=FREE, primarySlideLimits=FREE, secondarySlideLimits=FREE,
                           rotationValue=0, slideValue=0, primarySlideValue=0, secondarySlideValue=0,
                           rollLimits=FREE, pitchLimits=FREE, yawLimits=FREE, rollValue=0, pitchValue=0, yawValue=0),
                      **dict(motion, **values))),
                  occurrenceOne=placed[path + '+Arm:1'], occurrenceTwo=placed[path + '+Base:1'],
                  geometryOrOriginOne=side(*origin), geometryOrOriginTwo=side(*origin),
                  isFlipped=False, offset=NS(value=0), angle=NS(value=0))
    frame.joints = [hinge('Frame:1', seen)]
    frame.asBuiltJoints = [NS(name='Lid hinge', jointMotion=NS(jointType=1, rotationLimits=FREE, rotationValue=0),
                              occurrenceOne=placed['Frame:1+Lid:1'], occurrenceTwo=placed['Frame:1+Base:1'],
                              geometry=side(*lid))]
    return design, frame, hinge


def turned_hinge(entries=True):
    design, frame, hinge = two_frames(TURN_Z, LEANING, (9.5, 3, 4), (4.5, 3, 3.7), {('Frame:1', 'Arm:1'): turned_arm()},
                                      rotationValue=TURNED)
    if entries:
        design.rootComponent.allJoints = [hinge('Frame:1', (9.5, 3, 4)),
                                          hinge('Frame:2', (-11, 0, 6.5), rotationValue=0)]
    return design, frame, hinge


def check_hinges(joints, first, second):
    by_name = {j['name']: j for j in joints}
    assert sorted(by_name) == ['Frame:1/Hinge', 'Frame:1/Lid hinge', 'Frame:2/Hinge', 'Frame:2/Lid hinge']
    for path, (value, point, z, x, moving_x, lid) in (('Frame:1', first), ('Frame:2', second)):
        hinge, cover = by_name[f'{path}/Hinge'], by_name[f'{path}/Lid hinge']
        assert hinge['values'] == pytest.approx([value], abs=1e-9)
        assert (hinge['a']['occurrence'], hinge['b']['occurrence']) == (f'{path}/Base:1', f'{path}/Arm:1')
        assert hinge['a']['point'] == pytest.approx(point) and hinge['b']['point'] == pytest.approx(point)
        assert hinge['a']['z'] == pytest.approx(z) and hinge['b']['z'] == pytest.approx(z)
        assert hinge['a']['x'] == pytest.approx(x) and hinge['b']['x'] == pytest.approx(moving_x, abs=1e-6)
        assert 'values' not in cover and cover['as_built'] is True
        for side in ('a', 'b'):
            assert (cover[side]['point'], cover[side]['z'], cover[side]['x']) == (pytest.approx(lid), z, x)


# 0.4991641660703783 rad is 28.60 degrees. The arm's X after the turn is the first column of its matrix.
DEGREES = TURNED*180/3.141592653589793
LEVEL_FIRST = (DEGREES, [95, 30, 40], [0, 0, -1], [0, 1, 0], [SIN, COS, 0], [45, 30, 37])
LEANING_SECOND = (0, [-110, 0, 65], [0, 1, 0], [1, 0, 0], [1, 0, 0], [-110, 3, 115])


@pytest.mark.parametrize('entries', ['listed', 'other order and name', 'none', 'two alike'])
def test_each_placement_has_its_own_joint_position(entries):
    design, _, hinge = turned_hinge(entries != 'none')
    listed = getattr(design.rootComponent, 'allJoints', None)
    if entries == 'other order and name':
        listed.reverse()
        listed[0].name = 'Other'
    elif entries == 'two alike':  # no single entry, so the arm's own place decides
        listed.append(hinge('Frame:2', (-11, 0, 6.5), rotationValue=1))
    joints, notes = exported(design)
    assert notes == []
    check_hinges(joints, LEVEL_FIRST, LEANING_SECOND)


def test_axes_of_a_tilted_first_placement_are_the_components():
    # Fusion still gives the axis as -Z here, though the arm turned about the top design's -X.
    design, _, hinge = two_frames(TILTED, TURN_Z, (-11, 2, 6.5), (-11.3, 2, 11.5), {('Frame:1', 'Arm:1'): turned_arm()},
                                  rotationValue=TURNED)
    design.rootComponent.allJoints = [hinge('Frame:1', (-11, 2, 6.5)), hinge('Frame:2', (9.5, 3, 4), rotationValue=0)]
    joints, notes = exported(design)
    assert notes == []
    check_hinges(joints, (DEGREES, [-110, 20, 65], [-1, 0, 0], [0, 1, 0], [0, COS, -SIN], [-113, 20, 115]),
                 (0, [95, 30, 40], [0, 0, -1], [0, 1, 0], [0, 1, 0], [45, 30, 37]))


def test_parts_stand_where_each_placement_has_them():
    # The component's own list has one matrix for the arm; here it is the turned one.
    design, frame, _ = turned_hinge()
    frame.occurrences[1].transform2 = NS(asArray=turned_arm)
    root = design.rootComponent
    lists = root.allOccurrences
    next(o for o in lists if o.name == 'Arm:1' and o.assemblyContext.name == 'Frame:2').transform2 = NS(
        asArray=lambda: times(LEANING, ARM))
    joints = extract_design(fakes.fake_app(), design)['assembly']
    first, second = ([row['matrix_mm'] for row in place['children'] if row['name'] == 'Arm:1'][0]
                     for place in joints['occurrences'])
    # (10 - 10 cos - 5 sin, 5 + 10 sin - 5 cos, 10) mm in Frame.
    assert first == pytest.approx([COS, SIN, 0, -1.17329, -SIN, COS, 0, 5.397, 0, 0, 1, 10], abs=2e-5)
    assert second == pytest.approx([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 10])


def test_a_part_hidden_in_one_placement_only():
    # The part's own design shows it; the assembly hides it in the second placement.
    design, _, _ = turned_hinge()
    for placed in design.rootComponent.allOccurrences:
        placed.isLightBulbOn = not (placed.name == 'Arm:1' and placed.assemblyContext.name == 'Frame:2')
    places = extract_design(fakes.fake_app(), design)['assembly']['occurrences']
    assert [[row['visible'] for row in place['children'] if row['name'] == 'Arm:1'] for place in places] == [
        [True], [False]]


def refused(design, name):
    joints, notes = exported(design)
    assert name not in [j['name'] for j in joints]
    found = [note for note in notes if note.startswith(f'Info: {name}: ')]
    assert len(found) == 1 and found[0].endswith('; skipped')
    return found[0][len(f'Info: {name}: '):-len('; skipped')]


@pytest.mark.parametrize('change', ['value', 'origin', 'missing part'])
def test_a_position_that_does_not_fit_the_parts_is_refused(change):
    design, _, _ = turned_hinge()
    root = design.rootComponent
    if change == 'value':
        root.allJoints[1].jointMotion.rotationValue = TURNED
    elif change == 'origin':
        root.allJoints[1].geometryOrOriginOne.origin = fakes.pt(-11, .01, 6.5)
    else:
        root.allOccurrences = [o for o in root.allOccurrences
                               if o.name != 'Arm:1' or o.assemblyContext.name != 'Frame:2']
    assert refused(design, 'Frame:2/Hinge') == (
        "Fusion doesn't list where the part stands: Frame:2/Arm:1" if change == 'missing part'
        else 'joint position does not match where the parts stand')
    assert 'Frame:1/Hinge' in [j['name'] for j in exported(design)[0]]


def second_arm(kind, arm, **motion):
    """The hinge as another joint type, at rest in Frame:1, with Frame:2's arm at `arm`."""
    return two_frames(TURN_Z, LEANING, (9.5, 3, 4), (4.5, 3, 3.7), {('Frame:2', 'Arm:1'): arm}, kind, **motion)[0]


def shifted(matrix, x=0, y=0, z=0):
    return [v + {3: x, 7: y, 11: z}.get(i, 0) for i, v in enumerate(matrix)]


# In Frame the joint has Z = -Z, X = X, and so Y = Z x X = -Y. Moves are in cm, values in mm and degrees.
@pytest.mark.parametrize('kind,arm,values', [
    (1, turned_arm(math.pi/6), [30]),
    (2, shifted(ARM, z=-.3), [3]),
    (3, shifted(turned_arm(math.pi/6), z=.2), [30, -2]),
    (5, shifted(turned_arm(math.pi/6), x=.4, y=.7), [4, -7, 30])])
def test_a_position_is_worked_out_from_where_the_parts_stand(kind, arm, values):
    names = {1: 'revolute', 2: 'slider', 3: 'cylindrical', 5: 'planar'}
    joints, notes = exported(second_arm(kind, arm, slideDirection=2))
    assert notes == []
    first, second = [next(j for j in joints if j['name'] == f'{path}/Hinge') for path in ('Frame:1', 'Frame:2')]
    assert first['type'] == second['type'] == names[kind]
    assert first['values'] == [0]*len(values)
    assert second['values'] == pytest.approx(values)


@pytest.mark.parametrize('kind,arm,reason', [
    (0, shifted(ARM, x=.1), 'does not match where the parts stand'),
    (1, shifted(ARM, z=.1), 'does not match where the parts stand'),
    (1, times(ARM, TURN_X), 'does not match where the parts stand'),
    (2, turned_arm(), 'does not match where the parts stand'),
    (5, shifted(ARM, z=.1), 'does not match where the parts stand'),
    (4, shifted(ARM, y=.1), 'does not match where the parts stand'),
    (6, shifted(ARM, x=.1), 'does not match where the parts stand')])
def test_a_motion_the_joint_cannot_make_is_refused(kind, arm, reason):
    design = second_arm(kind, arm, slideDirection=0 if kind == 4 else 2)
    assert reason in refused(design, 'Frame:2/Hinge')


def test_a_pin_and_a_ball_stand_where_each_placement_has_them():
    joints, notes = exported(second_arm(4, shifted(turned_arm(math.pi/6), x=.4), slideDirection=0))
    assert notes == []
    assert next(j for j in joints if j['name'] == 'Frame:2/Hinge')['values'] == pytest.approx([30, 4])
    joints, notes = exported(second_arm(6, turned_arm(math.pi/6)))
    assert notes == []
    ball = next(j for j in joints if j['name'] == 'Frame:2/Hinge')
    assert ball['values'] == [0, 0, 0]
    assert {**ball['a'], 'occurrence': ''} == {**ball['b'], 'occurrence': ''}


@pytest.mark.parametrize('low,high,expected', [
    (0, 350, 330), (-90, 90, -30), (0, 90, "its parts stand outside the joint's limits"),
    (-360, 360, 'its limits allow more than one turn')])
def test_an_angle_from_the_parts_is_the_one_inside_the_limits(low, high, expected):
    limits = NS(isMinimumValueEnabled=True, isMaximumValueEnabled=True,
                minimumValue=math.radians(low), maximumValue=math.radians(high))
    design = second_arm(1, turned_arm(-math.pi/6), rotationLimits=limits)
    if isinstance(expected, str):
        assert expected in refused(design, 'Frame:2/Hinge')
    else:
        joint = next(j for j in exported(design)[0] if j['name'] == 'Frame:2/Hinge')
        assert joint['values'] == pytest.approx([expected])


def test_a_listed_angle_settles_the_turn():
    design, _, hinge = turned_hinge()
    wide = NS(isMinimumValueEnabled=True, isMaximumValueEnabled=True, minimumValue=-7, maximumValue=7)
    for joint in design.rootComponent.allJoints + design.rootComponent.occurrences[0].component.joints:
        joint.jointMotion.rotationLimits = wide
    design.rootComponent.allJoints[1].jointMotion.rotationValue = 2*math.pi
    joints, notes = exported(design)
    assert notes == []
    assert [j['values'] for j in joints if j['name'] == 'Frame:2/Hinge'] == [[pytest.approx(360)]]


def test_an_as_built_joint_takes_its_position_from_the_parts_only():
    # The lid turned a quarter turn about -Z through its hinge at (10, 55) mm: (x, y) -> (y - 45, 65 - x)
    # for a point of Frame, and the lid stands 50 mm along Y, so (x, y) -> (y + 5, 65 - x).
    lid = [0, 1, 0, .5, -1, 0, 0, 6.5, 0, 0, 1, 0, 0, 0, 0, 1]
    reason = 'as-built joint with nonzero motion: its axis direction (rotationAxis) is not stated'
    design, frame, _ = two_frames(TURN_Z, LEANING, (9.5, 3, 4), (4.5, 3, 3.7), {('Frame:2', 'Lid:1'): lid})
    # Fusion lists the first placement twice.
    design.rootComponent.allAsBuiltJoints = frame.asBuiltJoints*2
    assert refused(design, 'Frame:2/Lid hinge') == reason
    assert 'Frame:1/Lid hinge' in [j['name'] for j in exported(design)[0]]

    design, frame, _ = two_frames(TURN_Z, LEANING, (9.5, 3, 4), (4.5, 3, 3.7), {('Frame:1', 'Lid:1'): lid})
    motion = frame.asBuiltJoints[0].jointMotion
    motion.rotationValue, motion.rotationAxis = math.pi/2, 2
    design.rootComponent.allAsBuiltJoints = frame.asBuiltJoints*2
    joints, notes = exported(design)
    assert notes == [] and 'Frame:1/Lid hinge' in [j['name'] for j in joints]
    second = next(j for j in joints if j['name'] == 'Frame:2/Lid hinge')
    for side in ('a', 'b'):
        assert second[side]['point'] == pytest.approx([-110, 3, 115])
        assert second[side]['z'] == pytest.approx([0, 1, 0])


def test_axes_that_fit_two_spaces_are_refused():
    def export(*turned):
        design, _, frame, hinge = frame_with_hinge()
        for block in turned:  # turned about X inside Frame
            frame.occurrences[block].transform2 = NS(asArray=lambda: TURN_X)
        design.rootComponent.occurrences = [at('Frame:1', frame, TURN_Z)]
        seen_through(hinge, *design.rootComponent.occurrences)
        return design
    joints, notes = exported(export(0, 1))
    assert notes == []
    assert joints[0]['a']['z'] == pytest.approx([1, 0, 0])
    assert 'joint axes are not parallel' in refused(export(0), 'Frame:1/Hinge')


def test_a_joint_list_that_fusion_refuses_does_not_stop_the_export():
    def design(refuse):
        design, _, frame, hinge = frame_with_hinge()
        design.rootComponent.occurrences = [at('Frame:1', frame, TURN_Z)]
        seen_through(hinge, *design.rootComponent.occurrences)
        if refuse:
            class Refusing(NS):
                @property
                def allJoints(self):
                    raise RuntimeError("3 : object does not belong to the occurrence's component")
            design.rootComponent = Refusing(**vars(design.rootComponent))
        return design
    plain, _ = exported(design(False))
    joints, notes = exported(design(True))
    assert joints == plain and len(joints) == 1
    assert len(notes) == 1 and "can't list the joints of all placements" in notes[0]


def test_a_top_design_hinge_between_equally_turned_parts():
    # What Fusion gives for two parts turned the same way: the circle the hinge sits on faces along the
    # parts' own Z, which is the top design's X, and the stated axis is (0, 0, -1).
    design, leaf = assembly_design()
    root = design.rootComponent
    root.occurrences = [at('Base:1', leaf, [0, 0, 1, 20, 1, 0, 0, 1, 0, 1, 0, 6, 0, 0, 0, 1]),
                        at('Arm:1', leaf, [0, 0, 1, 21, 1, 0, 0, 1, 0, 1, 0, 6, 0, 0, 0, 1])]
    base, arm = root.occurrences
    free = NS(isMinimumValueEnabled=False, isMaximumValueEnabled=False)

    def side():
        return NS(origin=fakes.pt(21, 2, 6.5), primaryAxisVector=fakes.pt(0, 0, -1),
                  secondaryAxisVector=fakes.pt(1, 0, 0))
    root.joints = [NS(name='Top hinge', jointMotion=NS(jointType=1, rotationLimits=free, rotationValue=0),
                      occurrenceOne=arm, occurrenceTwo=base, geometryOrOriginOne=side(), geometryOrOriginTwo=side(),
                      isFlipped=False, offset=NS(value=0), angle=NS(value=0))]
    joints, notes = exported(design)
    assert notes == []
    for end in ('a', 'b'):
        assert joints[0][end]['point'] == pytest.approx([210, 20, 65])
        assert joints[0][end]['z'] == pytest.approx([-1, 0, 0])
        assert joints[0][end]['x'] == pytest.approx([0, 1, 0])


def test_top_hinge_uses_each_parts_axes():
    from extract.joints import origin, seat
    top = [0, 0, 1, 200, 1, 0, 0, 10, 0, 1, 0, 60]
    geometry = NS(origin=fakes.pt(20, 1, 6), primaryAxisVector=fakes.pt(0, 0, -1),
                  secondaryAxisVector=fakes.pt(1, 0, 0))
    frame = origin(geometry, NS(name='TopBase'), top)
    assert frame['point'] == [200, 10, 60]
    assert frame['z'] == [-1, 0, 0]
    assert frame['x'] == [0, 1, 0]
    row = dict(a=frame, b=dict(frame), type='revolute', offset=0, angle=0,
               values=[30], limits=[[-45, 60]])
    assert seat(row)['values'] == [30]
    assert row['b']['x'] == pytest.approx([0, math.cos(math.pi/6), -math.sin(math.pi/6)])


def test_joint_origin_offsets_follow_the_components_axes():
    design, _, frame, hinge = frame_with_hinge()
    design.rootComponent.occurrences = [at('Frame:1', frame, TURN_Z)]
    seen_through(hinge, *design.rootComponent.occurrences)
    # The joint origin sits 10 mm back along Frame's X, which is the top design's Y, and its offset
    # brings it to the other side's point: (80, 30, 60) - (0, 10, 0) = (80, 20, 60).
    side = hinge.geometryOrOriginOne
    side.origin = fakes.pt(8, 2, 6)
    hinge.geometryOrOriginOne = NS(geometry=side, offsetX=NS(value=1), offsetY=NS(value=0), offsetZ=NS(value=0),
                                   angle=NS(value=0), isFlipped=False)
    joints, notes = exported(design)
    assert notes == []
    assert joints[0]['b']['point'] == joints[0]['a']['point'] == [80, 30, 60]


def test_a_joint_that_names_no_placement_is_refused_for_two_placements(monkeypatch):
    import extract.joints
    monkeypatch.setattr(extract.joints, 'lies_on', lambda bodies, point: point == [10, 20, 30])
    design, _, frame, _ = frame_with_hinge()
    design.rootComponent.occurrences = [at('Frame:1', frame), at('Frame:2', frame, TURN_Z)]
    assert refused(design, 'Frame/Hinge') == (
        'it names no placement of its component, which stands in more than one place, so its '
        'position in each is unknown')


@pytest.mark.parametrize('kind', ['RigidGroup', 'MotionLink', 'TangentRelationship', 'Canvas', 'Decal', 'UserCoordinateSystem'])
@pytest.mark.parametrize('owner', ['leaf', 'root', None])
def test_items_without_shape_keep_component_features(kind, owner):
    design, leaf = assembly_design()
    expected = extract_design(fakes.fake_app(), design)
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    item = fakes.obj(kind)
    if owner:  # a canvas or decal has no owner property
        item.parentComponent = leaf if owner == 'leaf' else design.rootComponent
    design.timeline = fakes.Timeline(entries[:1] + [fakes.timeline_object(item, 'Item1')] + entries[1:])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    info, lost = model['warnings']
    assert info == f"Info: {design.rootComponent.name}/Item1: {kind} carries no geometry; skipped"
    assert lost.startswith(f"{design.rootComponent.name}/Item1: ") and "isn't carried over" in lost
    # No extra part for the root, no refusal, and the same steps in the component.
    assert model['assembly'] == expected['assembly']


def test_linked_part_with_a_rigid_group_keeps_its_features():
    design, leaf, linked = linked_fixture()
    expected = extract_design(fakes.fake_app(), design)
    group = fakes.obj('RigidGroup', parentComponent=leaf)
    linked.timeline = ReadOnlyTimeline(fakes.Timeline(
        linked.timeline.entries + [fakes.timeline_object(group, 'Group1')]))
    model = extract_design(fakes.fake_app(), design)
    assert model['assembly'] == expected['assembly']
    # A warning inside a linked part would make the converter leave the part empty.
    assert all(note.startswith('Info:') for part in model['assembly']['documents'].values()
               for note in part['warnings'])
    assert any("Group1: the rigid group isn't carried over" in w for w in model['warnings'])


def with_group(design, members, owner=None, name='Group1', **more):
    """Put a rigid group of these occurrences at the end of the design's timeline."""
    group = fakes.obj('RigidGroup', name=name, parentComponent=owner or design.rootComponent,
                      occurrences=NS(count=len(members), item=lambda i: members[i]))
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    design.timeline = fakes.Timeline(entries + [fakes.timeline_object(group, name, **more)])
    return group


def seen_in(context, occurrence):
    """An occurrence as Fusion names it from the design that places `context`."""
    return NS(name=occurrence.name, component=occurrence.component, assemblyContext=context)


def pairs(joints):
    return [(j['name'], j['a']['occurrence'], j['b']['occurrence']) for j in joints]


def lost_group(design, label='Root/Group1'):
    """The reason in the one warning about a group that isn't exported."""
    joints, notes = exported(design)
    assert joints == []
    lead = f"{label}: the rigid group isn't carried over; its components keep their places, but nothing holds them together ("
    found = [note for note in notes if note.startswith(lead)]
    assert len(found) == 1 and found[0].endswith(')')
    return found[0][len(lead):-1]


def four_blocks(grounded=None):
    design, leaf = assembly_design()
    design.rootComponent.occurrences = [
        at(f'Block:{n}', leaf, matrix, grounded=n == grounded)
        for n, matrix in enumerate((TURN_Z, STILL, TURN_X, shifted(STILL, x=9)), 1)]
    return design, leaf


def test_a_rigid_group_holds_its_parts_where_they_stand():
    design, _ = four_blocks()
    before = extract_design(fakes.fake_app(), design)['assembly']
    with_group(design, design.rootComponent.occurrences[:3])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    after = dict(model['assembly'])
    joints = after.pop('joints')
    # Nothing but the joints is new: every placement is the same.
    assert after == before
    frame = dict(point=[100, 20, 30], z=[0, 0, 1], x=[0, 1, 0])
    assert joints == [
        dict(name=name, type='rigid', as_built=True, a=dict(frame, occurrence='Block:1'), b=dict(frame, occurrence=part))
        for name, part in (('Group1', 'Block:2'), ('Group1 (2)', 'Block:3'))]
    assert model['warnings'] == ['Info: Group1: the rigid group holds 3 parts; rigid joints written for it: 2']


def test_the_grounded_part_of_a_rigid_group_is_the_fixed_side():
    design, _ = four_blocks(grounded=3)
    with_group(design, design.rootComponent.occurrences[:3])
    joints, _ = exported(design)
    assert pairs(joints) == [('Group1', 'Block:3', 'Block:1'), ('Group1 (2)', 'Block:3', 'Block:2')]
    assert joints[0]['a']['point'] == [5, 0, 0]


def test_a_part_inside_a_grounded_subassembly_is_the_fixed_side():
    design, leaf = four_blocks()
    outer = NS(name='Outer', entityToken='outer', bRepBodies=[], occurrences=[at('Block:1', leaf)])
    root = design.rootComponent
    root.occurrences.append(at('Outer:1', outer, TURN_X, grounded=True))
    with_group(design, [root.occurrences[0], seen_in(root.occurrences[-1], outer.occurrences[0])])
    assert pairs(exported(design)[0]) == [('Group1', 'Outer:1/Block:1', 'Block:1')]


@pytest.mark.parametrize('kind, expected', [
    (0, [('Fix', 'Block:2', 'Block:1'), ('Group1', 'Block:1', 'Block:3'), ('Group2', 'Block:3', 'Block:4')]),
    (1, [('Fix', 'Block:2', 'Block:1'), ('Group1', 'Block:1', 'Block:2'), ('Group1 (2)', 'Block:1', 'Block:3'),
         ('Group2', 'Block:3', 'Block:4')])])
def test_a_pair_with_a_rigid_joint_gets_no_second_one(kind, expected):
    design, _ = four_blocks()
    blocks = design.rootComponent.occurrences
    design.rootComponent.asBuiltJoints = [NS(
        name='Fix', occurrenceOne=blocks[0], occurrenceTwo=blocks[1], geometry=None if kind == 0 else frame_at(0, 0, 0, entityOne=NS(assemblyContext=blocks[1])),
        jointMotion=NS(jointType=kind, rotationLimits=FREE, rotationValue=0))]
    blocks[0].transform2 = blocks[1].transform2
    with_group(design, blocks[:3])
    with_group(design, blocks[2:], name='Group2')
    with_group(design, blocks[1::-1], name='Group3')
    assert pairs(exported(design)[0]) == expected


def test_a_rigid_group_takes_the_copy_that_fusion_names():
    design, leaf = four_blocks()
    outer = NS(name='Outer', entityToken='outer', bRepBodies=[], occurrences=[at('Block:1', leaf), at('Block:2', leaf)])
    root = design.rootComponent
    root.occurrences += [at('Outer:1', outer), at('Outer:2', outer, TURN_Z)]
    with_group(design, [root.occurrences[0], seen_in(root.occurrences[-1], outer.occurrences[1])])
    assert pairs(exported(design)[0]) == [('Group1', 'Block:1', 'Outer:2/Block:2')]


@pytest.mark.parametrize('seen', [True, False])
def test_a_rigid_group_in_a_component_holds_every_placement(seen):
    design, leaf, frame, _ = frame_with_hinge()
    frame.joints = []
    placed = [at('Frame:1', frame, TURN_X), at('Frame:2', frame, TURN_Z)]
    design.rootComponent.occurrences = placed
    # Named from the component itself, or through one placement of it.
    with_group(design, [seen_in(placed[1], o) for o in frame.occurrences] if seen else frame.occurrences, owner=frame)
    joints, _ = exported(design)
    assert pairs(joints) == [(f'{f}/Group1', f'{f}/Block:1', f'{f}/Block:2') for f in ('Frame:1', 'Frame:2')]
    assert [j['a']['point'] for j in joints] == [[5, 0, 0], [100, 20, 30]]


@pytest.mark.parametrize('own_body', [True, False])
def test_a_rigid_group_can_hold_the_component_it_is_in(own_body):
    design, leaf, frame, _ = frame_with_hinge()
    frame.joints = []
    if own_body:
        frame.bRepBodies = leaf.bRepBodies
    placed = [at('Frame:1', frame, TURN_X), at('Frame:2', frame, TURN_Z)]
    design.rootComponent.occurrences = placed
    # Fusion names the component itself through one placement of it, and so its parts.
    with_group(design, [placed[1], *(seen_in(placed[1], o) for o in frame.occurrences)], owner=frame)
    held = pairs(exported(design)[0])
    if own_body:
        assert held == [(f'{f}/Group1{more}', f'{f}/Frame geometry', f'{f}/Block:{n}') for f in ('Frame:1', 'Frame:2')
                        for n, more in ((1, ''), (2, ' (2)'))]
    else:
        assert held == [(f'{f}/Group1', f'{f}/Block:1', f'{f}/Block:2') for f in ('Frame:1', 'Frame:2')]


def test_a_rigid_group_of_a_linked_design_holds_each_copy():
    design, leaf, linked = linked_fixture()
    frame = NS(name='Frame', entityToken='frame', bRepBodies=[], occurrences=[at('Block:1', leaf), at('Block:2', leaf)])
    fakes.component_document([frame, leaf], 'linked')
    frame.parentDesign.rootComponent = frame
    group = fakes.obj('RigidGroup', name='Group1', parentComponent=frame, occurrences=frame.occurrences)
    behind = fakes.timeline_object(group, 'Group2')
    behind.isRolledBack = True
    frame.parentDesign.timeline = ReadOnlyTimeline(fakes.Timeline(
        linked.timeline.entries + [fakes.timeline_object(group, 'Group1'), behind]))
    design.rootComponent.occurrences = [at('Frame:1', frame), at('Frame:2', frame, TURN_Z)]
    joints, notes = exported(design)
    assert pairs(joints) == [(f'{f}/Group1', f'{f}/Block:1', f'{f}/Block:2') for f in ('Frame:1', 'Frame:2')]
    assert 'Info: Frame/Group2: rolled back past the timeline position slider; skipped' in notes


@pytest.mark.parametrize('seen_by_the_assembly', [True, False])
def test_an_opened_linked_design_says_a_rigid_group_once(monkeypatch, seen_by_the_assembly):
    app, host, leaf, own, _ = openable(monkeypatch)
    with_group(own, [], owner=own.rootComponent)
    if seen_by_the_assembly:
        linked = leaf.parentDesign
        group = fakes.obj('RigidGroup', name='Group1', parentComponent=leaf, occurrences=[])
        linked.timeline = ReadOnlyTimeline(fakes.Timeline(
            linked.timeline.entries + [fakes.timeline_object(group, 'Group1')]))
    said = [note for note in open_and_extract(app, host)['warnings'] if 'rigid group' in note]
    assert len(said) == 1
    assert ('Fusion names none of its members' if seen_by_the_assembly else 'only in its own design') in said[0]


def pair_of_blocks(leaf, name='Outer', own=False):
    """A component with two blocks inside, and a body of its own when asked for."""
    return NS(name=name, entityToken=name.lower(), bRepBodies=list(leaf.bRepBodies) if own else [],
              occurrences=[at('Block:1', leaf), at('Block:2', leaf)])


def warned(notes):
    return [note for note in notes if not note.startswith('Info:')]


def test_a_rigid_group_says_which_parts_of_a_subassembly_it_leaves_out():
    design, leaf = four_blocks()
    root = design.rootComponent
    outer = pair_of_blocks(leaf)
    root.occurrences.append(at('Outer:1', outer))
    placed = root.occurrences[-1]
    inner = [seen_in(placed, o) for o in outer.occurrences]
    entries = list(design.timeline._items)
    lead = ("Root/Group1: the rigid group holds Outer:1 but doesn't name every part inside it, and no joint makes "
            'these follow it: ')
    first, second = ('Group1', 'Block:1', 'Outer:1/Block:1'), ('Group1 (2)', 'Block:1', 'Outer:1/Block:2')
    for named, joints, loose in ((inner, [first, second], None), (inner[:1], [first], 'Outer:1/Block:2'),
                                 ([], [], 'Outer:1/Block:1, Outer:1/Block:2')):
        design.timeline = fakes.Timeline(entries)
        with_group(design, [root.occurrences[0], placed, *named])
        made, notes = exported(design)
        assert pairs(made) == joints
        assert warned(notes) == ([lead + loose] if loose else [])


@pytest.mark.parametrize('inner_first', [True, False])
def test_a_group_inside_a_subassembly_ties_its_parts_to_the_group_that_holds_it(inner_first):
    design, leaf = four_blocks()
    root, outer = design.rootComponent, pair_of_blocks(leaf)
    root.occurrences.append(at('Outer:1', outer))
    placed = root.occurrences[-1]

    def inside():
        with_group(design, [placed, *(seen_in(placed, o) for o in outer.occurrences)], owner=outer, name='Inside')
    if inner_first:
        inside()
    with_group(design, [root.occurrences[0], placed])
    if not inner_first:
        inside()
    joints, notes = exported(design)
    linked = {frozenset(pair[1:]) for pair in pairs(joints)}
    blocks = 'Block:1', 'Outer:1/Block:1', 'Outer:1/Block:2'
    assert len(joints) == len(linked) == 2 and set().union(*linked) == set(blocks)
    assert warned(notes) == []


def test_two_bare_subassemblies_in_one_group_are_joined_through_their_parts():
    design, leaf = four_blocks()
    root = design.rootComponent
    root.occurrences = [at(f'{name}:1', pair_of_blocks(leaf, name)) for name in ('Left', 'Right')]
    with_group(design, root.occurrences)
    for placed in root.occurrences:
        owner = placed.component
        with_group(design, [placed, seen_in(placed, owner.occurrences[0])], owner=owner, name='Inside')
    joints, notes = exported(design)
    assert [set(pair[1:]) for pair in pairs(joints)] == [{'Left:1/Block:1', 'Right:1/Block:1'}]
    # The second block of each stands free, and the outer group names the subassembly around it.
    assert [note.rpartition(': ')[2] for note in warned(notes)] == ['Left:1/Block:2', 'Right:1/Block:2']


@pytest.mark.parametrize('own', [True, False])
@pytest.mark.parametrize('nested', [True, False])
def test_a_rigid_group_holds_its_own_component_through_a_placement(own, nested):
    design, leaf = four_blocks()
    root, outer = design.rootComponent, pair_of_blocks(leaf, own=own)
    context = None
    root.occurrences = [at('Outer:1', outer, TURN_Z), at('Outer:2', outer, TURN_X)]
    if nested:
        top = NS(name='Top', entityToken='top', bRepBodies=[], occurrences=root.occurrences)
        root.occurrences = [at('Top:1', top)]
        context = root.occurrences[0]
    container = NS(name='Outer:2', component=outer, assemblyContext=context)
    with_group(design, [container, *(seen_in(container, o) for o in outer.occurrences)], owner=outer)
    joints, notes = exported(design)
    expected = []
    for name in ('Outer:1', 'Outer:2'):
        path = f'Top:1/{name}' if nested else name
        if own:
            expected += [(f'{path}/Group1', f'{path}/Outer geometry', f'{path}/Block:1'),
                         (f'{path}/Group1 (2)', f'{path}/Outer geometry', f'{path}/Block:2')]
        else:
            expected.append((f'{path}/Group1', f'{path}/Block:1', f'{path}/Block:2'))
    assert pairs(joints) == expected
    assert not any('Group1' in note for note in warned(notes))


@pytest.mark.parametrize('own', [True, False])
def test_a_rigid_group_of_only_its_component_and_one_part(own):
    design, leaf = four_blocks()
    root, outer = design.rootComponent, pair_of_blocks(leaf, own=own)
    root.occurrences = [at('Outer:1', outer)]
    with_group(design, [root.occurrences[0], seen_in(root.occurrences[0], outer.occurrences[0])], owner=outer)
    joints, notes = exported(design)
    assert pairs(joints) == ([('Outer:1/Group1', 'Outer:1/Outer geometry', 'Outer:1/Block:1')] if own else [])
    assert ('Info: Outer:1/Group1: the rigid group needs no joint of its own; without bodies of their own, these '
            'members are only places: Outer:1' in notes) is not own
    assert not any('Group1' in note for note in warned(notes))


@pytest.mark.parametrize('named', [True, False])
def test_a_part_held_to_a_grounded_subassembly_is_grounded(named):
    design, leaf = four_blocks()
    root, outer = design.rootComponent, pair_of_blocks(leaf)
    placed = at('Outer:1', outer, grounded=True)
    root.occurrences = [placed]
    members = [seen_in(placed, o) for o in outer.occurrences]
    with_group(design, [placed, *members] if named else members, owner=outer)
    list_occurrences(design)
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    children = model['assembly']['occurrences'][0]['children']
    assert [row['grounded'] for row in children] == [named, False]
    assert ('Info: Outer:1/Block:1: grounded, because a rigid group holds it to Outer:1, which is grounded in Fusion'
            in model['warnings']) is named


@pytest.mark.parametrize('grouped', ['container and part', 'part only', 'none'])
def test_a_joint_on_a_bare_subassembly_goes_to_a_part_held_to_it(grouped):
    design, leaf = four_blocks()
    root, outer = design.rootComponent, pair_of_blocks(leaf)
    root.occurrences = [at('Base:1', leaf), at('Outer:1', outer)]
    base, placed = root.occurrences
    root.joints = [free_hinge(placed, base, frame_at(1, 2, 3), frame_at(1, 2, 3))]
    blocks = [seen_in(placed, o) for o in outer.occurrences]
    if grouped != 'none':
        with_group(design, [placed, *blocks] if grouped == 'container and part' else blocks, owner=outer)
    joints, notes = exported(design)
    found = [pair for pair in pairs(joints) if pair[0] == 'Hinge']
    if grouped == 'container and part':
        assert found == [('Hinge', 'Base:1', 'Outer:1/Block:1')]
        assert joints[0]['b']['point'] == [10, 20, 30]
        assert ('Info: Root/Hinge: Outer:1 holds no bodies of its own, so the joint is on Outer:1/Block:1, '
                'which a rigid group holds to it') in notes
    else:
        assert found == []
        assert any(note.startswith('Info: Root/Hinge: cannot be tied to one placed part') for note in notes)


def linked_group(members, own=False):
    """A linked design placed twice, whose top component has a rigid group of these members."""
    design, leaf, linked = linked_fixture()
    frame = pair_of_blocks(leaf, 'Frame', own)
    fakes.component_document([frame, leaf], 'linked')
    frame.parentDesign.rootComponent = frame
    group = fakes.obj('RigidGroup', name='Group1', parentComponent=frame, occurrences=members(frame))
    entry = fakes.timeline_object(group, 'Group1')
    frame.parentDesign.timeline = ReadOnlyTimeline(fakes.Timeline(linked.timeline.entries + [entry]))
    design.rootComponent.occurrences = [at('Frame:1', frame), at('Frame:2', frame, TURN_Z)]
    return design, frame, group, entry


@pytest.mark.parametrize('own', [True, False])
def test_a_linked_group_names_its_component_when_it_is_seen_from_the_assembly(own):
    design, frame, group, _ = linked_group(lambda frame: [None, *frame.occurrences], own)
    group.createForAssemblyContext = lambda placed: NS(
        occurrences=[placed, *(seen_in(placed, o) for o in frame.occurrences)])
    joints, notes = exported(design)
    expected = []
    for path in ('Frame:1', 'Frame:2'):
        expected.append((f'{path}/Group1', f'{path}/Block:1', f'{path}/Block:2'))
        if own:
            expected.append((f'{path}/Group1 (2)', f'{path}/Block:1', f'{path}/Frame geometry'))
    assert pairs(joints) == expected
    assert not any('Group1' in note for note in warned(notes))


@pytest.mark.parametrize('seen', ['nothing', 'refused', 'still nameless', 'another member', 'two nameless'])
def test_a_linked_group_with_a_nameless_member_says_that_it_is_missing(seen):
    count = 2 if seen == 'two nameless' else 1
    design, frame, group, _ = linked_group(lambda frame: [*frame.occurrences, *[None] * count])

    def view(placed):
        if seen == 'refused':
            raise RuntimeError('Fusion refused')
        last = dict([('still nameless', None), ('another member', NS(name='Block:9', component=frame.occurrences[0].component,
                                                                     assemblyContext=placed))]).get(seen, placed)
        return NS(occurrences=[*(seen_in(placed, o) for o in frame.occurrences), last])
    if seen != 'nothing':
        group.createForAssemblyContext = view
    joints, notes = exported(design)
    assert pairs(joints) == [(f'{f}/Group1', f'{f}/Block:1', f'{f}/Block:2') for f in ('Frame:1', 'Frame:2')]
    what = '2 of them' if count == 2 else 'it'
    assert [note for note in warned(notes) if 'Group1' in note] == [
        f"Frame/Group1: in {f}: the rigid group is exported only in part, and nothing holds the rest to it "
        f"({count} of its {2 + count} members can't be told: Fusion names no part for {what}, and one without a name "
        'can be Frame itself)' for f in ('Frame:1', 'Frame:2')]


def test_a_group_that_fusion_marks_is_not_exported_in_part():
    design, _, _, entry = linked_group(lambda frame: [*frame.occurrences, None])
    entry.healthState, entry.errorOrWarningMessage = 1, 'A part is lost'
    joints, notes = exported(design)
    assert joints == []
    lost = [note for note in warned(notes) if 'Group1' in note]
    assert len(lost) == 2 and all('Fusion marks it with a warning: "A part is lost"' in note for note in lost)


def test_a_mirrored_part_is_held_but_is_not_the_part_the_others_hang_on():
    design, _ = four_blocks()
    blocks = design.rootComponent.occurrences
    blocks[0].transform2 = NS(asArray=lambda: MIRROR)
    with_group(design, blocks[:3])
    joints, notes = exported(design)
    assert pairs(joints) == [('Group1', 'Block:2', 'Block:1'), ('Group1 (2)', 'Block:2', 'Block:3')]
    assert warned(notes) == []


@pytest.mark.parametrize('case, reason, held', [
    ('gone', 'missing occurrence: Block:9', ('Block:1', 'Block:3')),
    ('same name', 'cannot be tied to one placed part, two occurrences share the name: Block:1', ('Block:2', 'Block:3')),
    ('nameless', 'Fusion names no part for it, and one without a name can be Root itself', ('Block:1', 'Block:2'))])
def test_a_rigid_group_holds_the_members_it_can_tell_and_names_the_other(case, reason, held):
    design, leaf = four_blocks()
    blocks = design.rootComponent.occurrences
    members = dict([('gone', [blocks[0], at('Block:9', leaf), blocks[2]]), ('nameless', [*blocks[:2], None])]).get(
        case, blocks[:3])
    if case == 'same name':
        blocks[3].name = 'Block:1'
    with_group(design, members)
    joints, notes = exported(design)
    assert pairs(joints) == [('Group1', *held)]
    assert ("Root/Group1: the rigid group is exported only in part, and nothing holds the rest to it "
            f"(1 of its 3 members can't be told: {reason})") in notes


@pytest.mark.parametrize('case, reason', [
    ('suppressed', "1 of its 3 members can't be told: suppressed placement: Block:2"),
    ('gone', "1 of its 2 members can't be told: missing occurrence: Block:9"),
    ('one', 'it names 1 placed part, and holding takes two'),
    ('none', 'Fusion names none of its members'),
    ('unreadable', 'its members could not be read: Fusion refused')])
def test_a_rigid_group_that_cannot_be_told_keeps_its_note(case, reason):
    design, leaf = four_blocks()
    blocks = design.rootComponent.occurrences
    members = blocks[:3]
    if case == 'suppressed':
        blocks[1].isSuppressed = True
    elif case == 'gone':
        members = [blocks[0], at('Block:9', leaf)]
    elif case in ('one', 'none'):
        members = blocks[:1] if case == 'one' else []
    group = with_group(design, members)
    if case == 'unreadable':
        class Refuses:
            objectType = group.objectType
            parentComponent = group.parentComponent

            @property
            def occurrences(self):
                raise RuntimeError('Fusion refused')
        design.timeline.item(design.timeline.count - 1).entity = Refuses()
    assert lost_group(design) == reason


@pytest.mark.parametrize('on_entry', [True, False])
def test_a_suppressed_rigid_group_holds_nothing(on_entry):
    design, _ = four_blocks()
    group = with_group(design, design.rootComponent.occurrences[:3], **({'suspended': True} if on_entry else {}))
    group.isSuppressed = not on_entry
    joints, notes = exported(design)
    assert joints == [] and notes == ['Info: Root/Group1: suppressed RigidGroup skipped']


def test_a_design_without_a_timeline_keeps_its_rigid_groups():
    design, _ = four_blocks()
    design.designType = 0
    design.rootComponent.parentDesign = design
    design.rootComponent.rigidGroups = [NS(name='Group1', parentComponent=design.rootComponent,
                                           occurrences=design.rootComponent.occurrences[:2])]
    joints, _ = exported(design)
    assert pairs(joints) == [('Group1', 'Block:1', 'Block:2')]


def free_hinge(one, two, side_one, side_two, **more):
    """A hinge of the top design between two placed parts, with a frame for each side."""
    return NS(name='Hinge', jointMotion=NS(jointType=1, rotationLimits=FREE, rotationValue=0),
              occurrenceOne=one, occurrenceTwo=two, geometryOrOriginOne=side_one, geometryOrOriginTwo=side_two,
              isFlipped=False, offset=NS(value=0), angle=NS(value=0), **more)


def frame_at(x, y, z, **more):
    return NS(origin=fakes.pt(x, y, z), primaryAxisVector=fakes.pt(0, 0, 1),
              secondaryAxisVector=fakes.pt(1, 0, 0), **more)


@pytest.mark.parametrize('member', ['offsetX', 'offsetY'])
@pytest.mark.parametrize('turn, offset, point', [
    (STILL, 1, dict(offsetX=[90, 20, 60], offsetY=[80, 30, 60])),
    (TURN_Z, 0, dict(offsetX=[80, 20, 60], offsetY=[80, 20, 60])),
    (TURN_Z, 1, None),
])
def test_a_shifted_joint_origin_needs_a_known_direction(member, turn, offset, point):
    """Turned about the hinge axis, that axis reads the same either way, but the shift doesn't."""
    design, leaf = assembly_design()
    root = design.rootComponent
    root.occurrences = [at('Base:1', leaf, turn), at('Arm:1', leaf, turn)]
    base, arm = root.occurrences

    def shifted():
        shift = dict(offsetX=NS(value=0), offsetY=NS(value=0), offsetZ=NS(value=0))
        shift[member] = NS(value=offset)
        return NS(geometry=frame_at(8, 2, 6), angle=NS(value=0), isFlipped=False, **shift)
    root.joints = [free_hinge(arm, base, shifted(), shifted())]
    joints, notes = exported(design)
    if point is None:
        assert joints == []
        assert len(notes) == 1 and 'the joint origin axes cannot be placed in the component with certainty' in notes[0]
    else:
        assert notes == []
        assert [joints[0][side]['point'] for side in ('a', 'b')] == [point[member]] * 2


@pytest.mark.parametrize('turn, exports', [(STILL, True), (TURN_X, False)])
@pytest.mark.parametrize('as_built', [False, True])
def test_a_hinge_picked_on_a_part_that_is_neither_side(as_built, turn, exports):
    design, leaf = assembly_design()
    root = design.rootComponent
    sub = NS(name='Sub', entityToken='sub', bRepBodies=[], occurrences=[
        at('Pin:1', leaf, turn), at('Lever:1', leaf)])
    root.occurrences = [at('Base:1', leaf), at('Sub:1', sub)]
    list_occurrences(design)
    base, _, pin, lever = root.allOccurrences
    assert [part.name for part in (base, pin, lever)] == ['Base:1', 'Pin:1', 'Lever:1']
    picked = frame_at(8, 2, 6, entityOne=NS(assemblyContext=pin))
    joint = free_hinge(lever, base, picked, frame_at(8, 2, 6), geometry=picked)
    setattr(root, 'asBuiltJoints' if as_built else 'joints', [joint])
    joints, notes = exported(design)
    if exports:
        assert notes == []
        assert joints[0]['a']['z'] == joints[0]['b']['z'] == [0, 0, 1]
    else:
        assert joints == []
        assert len(notes) == 1 and 'the joint axes inside the nested component cannot be placed with certainty' in notes[0]
def pasted_component_design(solids=1, steps=(), solid_type="MANIFOLD_SOLID_BREP"):
    """Block's 40 x 30 x 10 mm body, pasted into the empty component Pasted."""
    design, leaf = assembly_design()

    class Manager:
        def createSTEPExportOptions(self, path, component):
            assert component.name == 'Pasted'
            return path

        def execute(self, path):
            with open(path, 'w') as stream:
                stream.write(f"#1={solid_type}('Body1',#2);" * solids)
            return True
    props = NS(volume=12.0, area=38.0, centerOfMass=fakes.pt(2, 1.5, 0.5))
    pasted = NS(name='Pasted', entityToken='pasted', occurrences=[], bRepBodies=[],
                parentDesign=NS(exportManager=Manager()))
    source, copied = [fakes.obj('BRepBody', name='Body1', isSolid=True, faces=[NS()] * 6,
                                physicalProperties=props, parentComponent=c) for c in (leaf, pasted)]
    leaf.bRepBodies, pasted.bRepBodies = [source], [copied]
    design.allComponents.append(pasted)
    design.rootComponent.occurrences[1] = occurrence('Pasted:1', pasted)
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    paste = fakes.obj('CopyPasteBody', parentComponent=pasted, sourceBody=[source], bodies=[copied])
    entries.append(fakes.timeline_object(paste, 'CopyPasteBody1'))
    for index, step in enumerate(steps):
        step.parentComponent = pasted
        entries.append(fakes.timeline_object(step, f'Later{index + 1}'))
    design.timeline = fakes.Timeline(entries)
    return design


def pasted_part(model):
    return next(d for d in model['assembly']['documents'].values() if d['source']['document'] == 'Pasted')


def pasted_edge():
    return fakes.obj('BRepEdge', pointOnEdge=fakes.pt(4, 3, 0.5), body=NS(name='Body1'))


def test_body_copied_from_another_component_is_stored_and_later_steps_stay():
    fillet = fakes.obj('FilletFeature', edgeSets=[fakes.obj(
        'ConstantRadiusFilletEdgeSet', radius=fakes.param(0.2), edges=[pasted_edge()])])
    model = extract_design(fakes.fake_app(), pasted_component_design(steps=[fillet]))
    validate(model)
    part = pasted_part(model)
    assert [item['kind'] for item in part['timeline']] == ['base_step', 'fillet']
    assert [b['name'] for b in part['timeline'][0]['step_bodies']] == ['Body1']
    # Both components' bodies have this edge, so the fillet must say whose it rounds.
    assert part['timeline'][1]['body'] == 'Body1'
    assert part['warnings'] == []


def test_point_pick_on_a_body_copied_from_another_component_is_refused():
    chamfer = fakes.obj('ChamferFeature', edgeSets=[fakes.obj(
        'EqualDistanceChamferEdgeSet', distance=fakes.param(0.1), edges=[pasted_edge()])])
    part = pasted_part(extract_design(fakes.fake_app(), pasted_component_design(steps=[chamfer])))
    assert [item['id'] for item in part['timeline']] == ['stored1']
    assert any('which body this chamfer step picks' in warning for warning in part['warnings'])


def test_copied_body_stored_as_several_solids_is_refused():
    part = pasted_part(extract_design(fakes.fake_app(), pasted_component_design(solids=2)))
    assert any('could not be stored as one solid' in warning for warning in part['warnings'])


def test_copied_body_in_a_linked_design_is_refused():
    from extract import features
    from extract.common import Context
    ctx = Context()
    ctx.read_only = True
    with pytest.raises(features.Unsupported, match='linked design can only be read at its end'):
        features.extract_copy_body(fakes.obj('CopyPasteBody'), 't1', 'CopyPasteBody1', False, ctx)


def test_copied_body_with_an_inner_void_keeps_its_history():
    model = extract_design(fakes.fake_app(), pasted_component_design(solid_type="BREP_WITH_VOIDS"))
    part = pasted_part(model)
    assert [item["kind"] for item in part["timeline"]] == ["base_step"]
    assert part["timeline"][0]["id"] == "t1"
    assert "BREP_WITH_VOIDS(" in part["timeline"][0]["step_bodies"][0]["step_text"]
    assert part["warnings"] == []
    validate(model)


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
     'as-built planar joint with nonzero motion')])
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
    (dict(first=TURN_Z, as_built=True, motion=custom(.5)), 'Fusion does not say which part the as-built joint geometry belongs to'),
    (dict(moved=(-.4, .3, 0), motion=custom(.5)), 'joint position does not match'),
    (dict(motion=custom(vector=(0, 0, 0))), 'slideDirectionVector has no length'),
    (dict(motion=slide(bounds(-1, 1), direction=3)), 'Fusion does not give the joint setting slideDirectionVector; check the joint in Fusion and export again')])
def test_an_uncertain_custom_slide_direction_is_refused(change, reason):
    joints, notes = exported(top_joint(**dict(dict(motion=custom()), **change)))
    assert joints == []
    assert len(notes) == 1 and reason in notes[0] and notes[0].endswith('; skipped')


@pytest.mark.parametrize('motion,moved,z,x,values', [
    (NS(jointType=1, rotationAxis=0, rotationLimits=bounds(), rotationValue=degrees(20)), (0, 0, 0),
     [1, 0, 0], [0, 1, 0], [20]),
    (NS(jointType=3, rotationAxis=1, rotationLimits=bounds(), rotationValue=0, slideLimits=bounds(), slideValue=.3),
     (0, .3, 0), [0, 1, 0], [0, 0, 1], [0, 3]),
    (NS(jointType=4, rotationAxis=2, slideDirection=1, rotationLimits=bounds(), rotationValue=0,
        slideLimits=bounds(-1, 2), slideValue=.3), (0, .3, 0), [0, 0, 1], [0, 1, 0], [0, 3]),
    (NS(jointType=5, normalDirection=0, primarySlideDirection=1, primarySlideLimits=bounds(), primarySlideValue=.3,
        secondarySlideLimits=bounds(), secondarySlideValue=.4, rotationLimits=bounds(), rotationValue=0),
     (0, .3, .4), [1, 0, 0], [0, 1, 0], [3, 4, 0])])
def test_a_joint_moves_along_the_axes_fusion_names(motion, moved, z, x, values):
    joints, notes = exported(top_joint(motion, moved=moved))
    assert notes == []
    assert (joints[0]['a']['z'], joints[0]['a']['x']) == (z, x)
    assert joints[0]['values'] == pytest.approx(values)


@pytest.mark.parametrize('motion,reason', [
    (NS(jointType=4, rotationAxis=2, slideDirection=2, rotationLimits=bounds(), rotationValue=0,
        slideLimits=bounds(), slideValue=0), 'slideDirection of the pin-slot joint is its rotationAxis'),
    (NS(jointType=4, rotationAxis=2, slideDirection=3, rotationLimits=bounds(), rotationValue=0,
        slideLimits=bounds(), slideValue=0), 'custom slideDirection of a pin-slot joint'),
    (NS(jointType=5, normalDirection=2, primarySlideDirection=1, primarySlideLimits=bounds(), primarySlideValue=0,
        secondarySlideLimits=bounds(-1, 2), secondarySlideValue=0, rotationLimits=bounds(), rotationValue=0),
     'which way that slide counts as positive')])
def test_a_motion_along_axes_that_are_not_known_is_refused(motion, reason):
    joints, notes = exported(top_joint(motion))
    assert joints == [] and len(notes) == 1 and reason in notes[0]


@pytest.mark.parametrize('kind', [1, 2, 3, 4])
@pytest.mark.parametrize('axis', [0, 1])
@pytest.mark.parametrize('offset', [1.0, -1.0])
@pytest.mark.parametrize('tilted', [False, True])
@pytest.mark.parametrize('mismatch', [False, True])
def test_non_z_joint_keeps_primary_axis_offset(kind, axis, offset, tilted, mismatch):
    motion = NS(jointType=kind, rotationAxis=axis, slideDirection=(axis + 1) % 3 if kind == 4 else axis,
                rotationLimits=bounds(degrees(-30), degrees(45)), rotationValue=0,
                slideLimits=bounds(-2, 3), slideValue=0)
    primary = (0, .6, .8) if tilted else (0, 0, 1)
    moved = tuple(offset * v for v in primary)
    if mismatch:
        moved = (moved[0] + .2, moved[1], moved[2])
    design = top_joint(motion, moved=moved)
    joint = design.rootComponent.joints[0]
    joint.offset.value = offset
    for geometry in (joint.geometryOrOriginOne, joint.geometryOrOriginTwo):
        geometry.primaryAxisVector = fakes.pt(*primary)
    joints, notes = exported(design)
    if mismatch:
        assert joints == [] and 'joint position does not match where the parts stand' in notes[0]
        assert 'Travel' in notes[0]
        return
    assert notes == []
    row, = joints
    assert row['type'] == {1: 'revolute', 2: 'slider', 3: 'cylindrical', 4: 'pin_slot'}[kind]
    z, x = row['a']['z'], row['a']['x']
    y = [z[1]*x[2]-z[2]*x[1], z[2]*x[0]-z[0]*x[2], z[0]*x[1]-z[1]*x[0]]
    shift = [row.get('offset_x', 0)*x[i] + row.get('offset_y', 0)*y[i] + row['offset']*z[i]
             for i in range(3)]
    if kind == 2:
        assert shift == pytest.approx([10*offset*v for v in primary])
    else:
        # The part turns about the fixed origin, and the offset turns with it.
        assert shift == [0, 0, 0]
        assert row['b']['point'] == pytest.approx(row['a']['point'])
    expected = [[-30, 45]] if kind == 1 else [[-20, 30]] if kind == 2 else [[-30, 45], [-20, 30]]
    for actual, bounds_ in zip(row['limits'], expected):
        assert actual == pytest.approx(bounds_)
    assert row['values'] == [0]*len(expected)


@pytest.mark.parametrize('turned', [0, 30, 90])
def test_a_hinge_swings_its_part_around_the_fixed_origin(turned):
    # Measured in Fusion: a part 10 mm above a hinge about X goes to (0, -5, 8.660) at 30 degrees.
    turn = math.radians(turned)
    stands = (0, -math.sin(turn), math.cos(turn))
    motion = NS(jointType=1, rotationAxis=0, rotationLimits=bounds(), rotationValue=turn)
    design = top_joint(motion, moved=stands)
    joint = design.rootComponent.joints[0]
    joint.offset.value = 1.0
    joints, notes = exported(design)
    assert notes == []
    row, = joints
    assert row['offset'] == 0 and 'offset_x' not in row and 'offset_y' not in row
    assert row['values'] == pytest.approx([turned])
    # Both sides name the point on the axis, as the parts stand.
    assert row['a']['point'] == pytest.approx([0, 0, 0]) and row['b']['point'] == pytest.approx([0, 0, 0])


@pytest.mark.parametrize('kind', [1, 3, 4])
@pytest.mark.parametrize('axis', [0, 1])
def test_non_z_joint_angle_stays_refused(kind, axis):
    motion = NS(jointType=kind, rotationAxis=axis, slideDirection=(axis + 1) % 3 if kind == 4 else axis,
                rotationLimits=bounds(), rotationValue=0, slideLimits=bounds(), slideValue=0)
    design = top_joint(motion)
    design.rootComponent.joints[0].angle.value = degrees(15)
    joints, notes = exported(design)
    assert joints == [] and 'the direction of that angle has not been measured' in notes[0]


@pytest.mark.parametrize('stated,z', [((0, 0, 1), [0, 0, 1]), ((0, 1, 0), [0, 1, 0]), ((1, 0, 0), None), (None, None)])
def test_a_hinge_with_a_tilted_side_turns_about_the_stated_axis(stated, z):
    vector = dict(rotationAxisVector=fakes.pt(*stated)) if stated else {}
    design = top_joint(turn(bounds(), degrees(30), **vector))
    tilted_side = design.rootComponent.joints[0].geometryOrOriginOne
    tilted_side.primaryAxisVector = fakes.pt(0, 1, 0)
    joints, notes = exported(design)
    if z is None:
        assert joints == [] and 'joint axes are not parallel where the parts stand' in notes[0]
        return
    assert notes == []
    row = joints[0]
    assert row['a']['z'] == row['b']['z'] == z and row['flip'] is True
    # The moving side's X is 30 degrees further about that axis.
    assert sum(p*q for p, q in zip(row['a']['x'], row['b']['x'])) == pytest.approx(math.cos(math.pi/6))


@pytest.mark.parametrize('stated,z', [((0, 0, -1), [0, 0, -1]), ((0, 0, 1), [0, 0, 1]), (None, None)])
def test_a_flipped_joint_origin_needs_a_stated_direction(stated, z):
    vector = dict(rotationAxisVector=fakes.pt(*stated)) if stated else {}
    design = top_joint(turn(bounds(-1, 2), **vector))
    joint = design.rootComponent.joints[0]
    joint.geometryOrOriginTwo = NS(geometry=joint_geometry(), angle=NS(value=0), isFlipped=True)
    joints, notes = exported(design)
    if z is None:
        assert joints == [] and 'which way the joint counts as positive' in notes[0]
    else:
        assert notes == []
        assert joints[0]['a']['z'] == z and joints[0]['flip'] is (z == [0, 0, 1])


def test_a_flipped_joint_origin_on_the_moving_side_changes_nothing():
    design = top_joint(turn(bounds()))
    joint = design.rootComponent.joints[0]
    joint.geometryOrOriginOne = NS(geometry=joint_geometry(), angle=NS(value=.3), isFlipped=True)
    joints, notes = exported(design)
    assert notes == []
    assert (joints[0]['a']['z'], joints[0]['b']['z'], joints[0]['flip']) == ([0, 0, 1], [0, 0, -1], False)


def test_a_planar_joint_keeps_its_offset_in_the_plane():
    motion = NS(jointType=5, normalDirection=2, primarySlideLimits=bounds(), primarySlideValue=.1,
                secondarySlideLimits=bounds(), secondarySlideValue=0, rotationLimits=bounds(), rotationValue=0)
    design = top_joint(motion, moved=(.5, 0, .2))
    joint = design.rootComponent.joints[0]
    joint.offsetX, joint.offset = NS(value=.4), NS(value=.2)
    joints, notes = exported(design)
    assert notes == []
    row = joints[0]
    assert (row['values'], row['offset'], row['offset_x']) == ([1, 0, 0], 2, 4)


@pytest.mark.parametrize('as_built', [False, True])
def test_a_ball_joint_stands_at_zero_without_its_limits(as_built):
    motion = NS(jointType=6, rollLimits=bounds(), rollValue=0, pitchLimits=bounds(), pitchValue=0,
                yawLimits=bounds(-1, 1), yawValue=.5)
    joints, notes = exported(top_joint(motion, as_built, second=TURN_X))
    assert joints[0]['limits'] == [None]*3
    assert joints[0].get('values', [0]*3) == [0]*3
    assert len(notes) == 2 and 'without its roll, pitch, and yaw limits' in notes[0]
    assert 'that position counts as zero' in notes[1]


def test_an_as_built_planar_joint_without_limits_may_stand_anywhere():
    motion = NS(jointType=5, normalDirection=2, primarySlideLimits=bounds(), primarySlideValue=.5,
                secondarySlideLimits=bounds(), secondarySlideValue=0, rotationLimits=bounds(), rotationValue=.3)
    joints, notes = exported(top_joint(motion, as_built=True, first=TURN_Z))
    assert notes == [] and joints[0]['limits'] == [None]*3 and 'values' not in joints[0]


def test_a_value_past_its_own_limits_is_refused():
    joints, notes = exported(top_joint(turn(bounds(0, degrees(90)), degrees(100))))
    assert joints == [] and "its parts stand outside the joint's limits" in notes[0]
    joints, notes = exported(top_joint(slide(bounds(-1, 1), 1.5), moved=(0, 0, 1.5)))
    assert joints == [] and "its parts stand outside the joint's limits" in notes[0]
    # A whole turn away, the parts stand the same.
    joints, notes = exported(top_joint(turn(bounds(0, degrees(90)), degrees(-350))))
    assert notes == [] and joints[0]['values'] == [pytest.approx(10)]
    joints, notes = exported(top_joint(slide(bounds(.5, 1)), as_built=True))
    assert joints == [] and 'as-built joint stands outside its limits' in notes[0]


@pytest.mark.parametrize('as_built', [False, True])
def test_a_locked_joint_is_held_where_it_stands(as_built):
    design = top_joint(slide(bounds(-.7, 1.9), .3), as_built, moved=(0, 0, .3))
    collection = 'asBuiltJoints' if as_built else 'joints'
    getattr(design.rootComponent, collection)[0].isLocked = True
    joints, notes = exported(design)
    assert joints[0]['limits'] == ([[0, 0]] if as_built else [[3, 3]])
    assert notes == ['Info: Root/Travel: it is locked in Fusion, so its limits hold it where it stands; '
                     'its own limits (-7 to 19 mm) were left out']


@pytest.mark.parametrize('state,reason', [
    (2, 'Fusion shows it as failed, so what it holds is not known (The part is gone)'),
    (4, 'it is rolled back past the timeline position slider')])
def test_a_joint_that_holds_nothing_in_fusion_is_left_out(state, reason):
    design = top_joint(turn(bounds()))
    joint = design.rootComponent.joints[0]
    joint.timelineObject = NS(healthState=state)
    joint.errorOrWarningMessage = 'The part\nis gone'
    joints, notes = exported(design)
    assert joints == [] and len(notes) == 1 and reason in notes[0]


@pytest.mark.parametrize('state', [0, 1, None])
def test_a_rigid_joint_that_fusion_solved_holds_the_parts_where_they_stand(state):
    design = top_joint(NS(jointType=0), moved=(.5, 0, 0))
    joint = design.rootComponent.joints[0]
    joint.offsetX = NS(value=.5)
    if state is not None:
        joint.timelineObject = NS(healthState=state)
    joints, notes = exported(design)
    if state != 0:
        assert joints == [] and 'the joint sets an offset along X' in notes[0]
        return
    frame = dict(point=[0, 0, 0], z=[0, 0, 1], x=[1, 0, 0])
    assert joints == [dict(name='Travel', type='rigid', as_built=True, a=dict(frame, occurrence='Block:2'),
                           b=dict(frame, occurrence='Block:1'))]
    assert len(notes) == 1 and 'it holds the parts where they stand' in notes[0]


def test_contact_sets_and_tangent_relationships_are_named():
    design = top_joint(turn(bounds()))
    design.contactSets = [NS(name='Contact1'), NS(name='Contact2', isSuppressed=True)]
    design.rootComponent.tangentRelationships = [NS(name='Tangent1')]
    joints, notes = exported(design)
    assert len(joints) == 1 and len(notes) == 3
    assert any('Tangent1: the tangent relationship isn\'t carried over' in note for note in notes)
    assert any('Contact1: the contact set isn\'t carried over' in note for note in notes)
    assert any(note.startswith('Info: ') and 'Contact2: suppressed contact set skipped' in note for note in notes)


def test_a_motion_link_names_its_joints_and_what_is_missing():
    from extract.motion_links import why_left_out
    link = NS(jointOne=NS(name='Crank'), jointTwo=NS(name='Slide'))
    assert why_left_out(link).startswith('it links Crank and Slide; ')
    assert why_left_out(NS()).startswith("Fusion's values for its ratio")


@pytest.mark.parametrize('reverse,ratio,offset', [(False, .1, 1), (True, -.1, 5)])
def test_a_motion_link_keeps_both_joints_where_they_stand(reverse, ratio, offset):
    # A quarter turn moves the slider by 9 mm. They stand at 20 degrees and 3 mm.
    from extract.motion_links import link
    crank = dict(name='Crank', type='revolute', values=[20], limits=[None])
    slider = dict(name='Slide', type='slider', values=[3], limits=[None])
    row = link((crank, 0), (slider, 0), 90, 9, reverse)
    assert row == dict(a='Crank', ia=0, b='Slide', ib=0, ratio=pytest.approx(ratio), offset=pytest.approx(offset))
    with pytest.raises(ValueError, match='no motion number 2'):
        link((crank, 1), (slider, 0), 90, 9)
    with pytest.raises(ValueError, match='by nothing'):
        link((crank, 0), (slider, 0), 0, 9)


@pytest.mark.parametrize('as_built', [False, True])
def test_a_custom_slide_direction_inside_a_component_needs_one_meaning(as_built):
    def design(placement):
        design, _, frame, hinge = frame_with_hinge(as_built)
        hinge.jointMotion = custom()
        design.rootComponent.occurrences = [at('Frame:1', frame, placement)]
        seen_through(hinge, *design.rootComponent.occurrences)
        return design
    joints, notes = exported(design(STILL))  # every space gives the same direction
    assert notes == [] and joints[0]['a']['z'] == pytest.approx([.6, .8, 0])
    joints, notes = exported(design(TURN_Z))
    assert joints == []
    assert len(notes) == 1 and 'slider joint inside a component: the custom slide direction cannot be placed in the design with certainty; skipped' in notes[0]


def test_as_built_limits_are_rebased_separately_in_each_placement():
    lid = [0, 1, 0, .5, -1, 0, 0, 6.5, 0, 0, 1, 0, 0, 0, 0, 1]
    design, frame, _ = two_frames(TURN_Z, LEANING, (9.5, 3, 4), (4.5, 3, 3.7),
                                  {('Frame:2', 'Lid:1'): lid})
    motion = frame.asBuiltJoints[0].jointMotion
    motion.rotationAxis = 2
    motion.rotationLimits = bounds(degrees(-30), degrees(120))
    joints, notes = exported(design)
    assert notes == []
    by_name = {j['name']: j for j in joints}
    assert by_name['Frame:1/Lid hinge']['limits'][0] == pytest.approx([-30, 120])
    assert by_name['Frame:2/Lid hinge']['limits'][0] == pytest.approx([-120, 30])
    assert all('values' not in by_name[f'Frame:{i}/Lid hinge'] for i in (1, 2))


class NoHistory:
    """A design made with direct modeling: Fusion raises when it is asked for its timeline."""
    designType = 0

    def __init__(self, source, manager):
        self.__dict__.update({k: v for k, v in vars(source).items()
                              if k not in ('timeline', 'userParameters', 'allParameters')})
        self.exportManager = manager

    def refuse(self):
        raise RuntimeError('3 : this is not a parametric design')

    timeline = userParameters = allParameters = property(refuse)


def stored_body():
    body = fakes.fake_body('Body1', 1, 6, (0, 0, 0))
    body.entityToken, body.faces = 'b1', [1]
    return body


def record_steps(monkeypatch):
    """Notes which design's export manager writes each component's STEP file."""
    written = []
    monkeypatch.setattr(features, '_step_text',
                        lambda manager, component, path: written.append((manager, component.name)) or 'STEP')
    monkeypatch.setattr(features, '_solids', lambda text: 1)
    return written


def test_design_without_a_timeline_exports_its_parts_as_finished_shapes(monkeypatch):
    written = record_steps(monkeypatch)
    host, leaf = assembly_design()
    direct = NoHistory(host, 'host manager')
    leaf.bRepBodies = [stored_body()]
    leaf.parentDesign = direct
    model = extract_design(fakes.fake_app(), direct)
    part = model['assembly']['documents']['c1']
    assert model['assembly']['refusals'] == []
    assert [(s['kind'], [b['name'] for b in s['step_bodies']]) for s in part['timeline']] == [('base_step', ['Body1'])]
    assert part['warnings'] == ['Info: Block: the design has no timeline in Fusion (direct modeling), so its shapes are '
                                'exported without steps']
    assert model['warnings'] == [] and written == [('host manager', 'Block')]


def test_a_single_part_without_a_timeline_keeps_the_names_and_colors_of_its_bodies(monkeypatch):
    record_steps(monkeypatch)
    red, blue = ([NS(objectType='adsk::core::ColorProperty', value=NS(red=r, green=0, blue=b, opacity=255))]
                 for r, b in ((200, 0), (0, 200)))
    monkeypatch.setattr(features, '_isolated_step_text', lambda manager, design, body, path: 'STEP of ' + body.name)
    monkeypatch.setattr(features, '_colored_step_text', lambda *args: None)
    root = fakes.obj('Component', name='Block', token='root', occurrences=[])
    bodies = []
    for token, name, look in (('b1', 'Lid', red), ('b2', 'Base', blue)):
        body = fakes.fake_body(name, 1, 6, (0, 0, 0))
        body.entityToken, body.faces, body.parentComponent = token, [], root
        body.appearance = NS(name=name, id=name, appearanceProperties=look)
        body.faces = [NS(appearance=body.appearance)]
        bodies.append(body)
    root.bRepBodies = bodies
    source = fakes.obj('Design', rootComponent=root, allComponents=[root])
    direct = root.parentDesign = NoHistory(source, 'manager')
    model = extract_design(fakes.fake_app(), direct)
    assert [(row['kind'], row['step_bodies']) for row in model['timeline']] == [('base_step', [
        {'name': 'Lid', 'step_text': 'STEP of Lid'}, {'name': 'Base', 'step_text': 'STEP of Base'}])]
    assert [(row['name'], row['color']) for row in model['bodies']] == [('Lid', [200, 0, 0]), ('Base', [0, 0, 200])]
    assert model['warnings'] == ['Info: the design has no timeline in Fusion (direct modeling), so its shapes are '
                                 'exported without steps']


def test_a_component_that_fails_without_a_timeline_does_not_stop_the_others(monkeypatch):
    from extract.model import _extract_part
    written = record_steps(monkeypatch)
    parts = []
    for name in ('Good', 'Bad'):
        part = fakes.obj('Component', name=name, token=name, occurrences=[], bRepBodies=[stored_body()])
        parts.append(part)
    source = fakes.obj('Design', rootComponent=parts[0], allComponents=parts)
    parts[0].parentDesign = NoHistory(source, 'manager')  # the other one names no design to export it
    model = _extract_part(fakes.fake_app(), parts[0].parentDesign)
    assert [row['name'] for row in model['timeline']] == ['Good'] and written == [('manager', 'Good')]
    assert any(note.startswith('Bad: its finished shape could not be exported: ') for note in model['warnings'])


def test_linked_design_without_a_timeline_is_exported_through_the_open_design(monkeypatch):
    written = record_steps(monkeypatch)
    host, leaf, linked = linked_fixture()
    host.exportManager = 'host manager'
    source = NoHistory(linked, 'linked manager')
    leaf.parentDesign = source
    leaf.bRepBodies = [stored_body()]
    model = extract_design(fakes.fake_app(), host)
    part = model['assembly']['documents']['c1']
    assert [s['kind'] for s in part['timeline']] == ['base_step']
    # Without the mark the converter treats the part like any other, stored shapes included.
    assert 'linked' not in part['source']
    assert model['warnings'] == [] and written == [('host manager', 'Block')]


def test_linked_part_with_an_unreadable_feature_keeps_its_shape(monkeypatch):
    written = record_steps(monkeypatch)
    host, leaf, linked = linked_fixture()
    host.exportManager = 'host manager'
    leaf.bRepBodies = [stored_body()]
    linked.timeline.entries[1].entity = NS(objectType='adsk::fusion::NewKindFeature', parentComponent=leaf)
    model = extract_design(fakes.fake_app(), host)
    part = model['assembly']['documents']['c1']
    assert [s['kind'] for s in part['timeline']] == ['base_step'] and 'linked' not in part['source']
    assert not [note for note in part['warnings'] if not note.startswith('Info:')]
    assert model['warnings'] == ['Block is linked from another design and its features could not all be read; its shape '
                                 'is kept as stored geometry']
    assert written == [('host manager', 'Block')]


def scan_mesh(name='Scan'):
    """A mesh body of one triangle."""
    drawn = NS(nodeCoordinates=[fakes.pt(0, 0, 0), fakes.pt(1, 0, 0), fakes.pt(0, 1, 0)], triangleNodeIndices=[0, 1, 2],
               quadNodeIndices=[], polygonNodeIndices=[])
    return NS(name=name, mesh=drawn, isLightBulbOn=True)


def test_a_linked_part_left_without_steps_gets_its_finished_shape_and_look(monkeypatch):
    """The design's timeline can't be read, and a mesh stands beside the solid."""
    written = record_steps(monkeypatch)
    host, leaf, linked = linked_fixture()
    host.exportManager = 'host manager'
    leaf.bRepBodies = [stored_body()]
    overridden_in_assembly(host, leaf)
    # See-through, as Fusion shows it where the assembly places it.
    leaf.bRepBodies[0].createForAssemblyContext = lambda _: NS(appearance=None, faces=[], visibleOpacity=0.5)
    leaf.meshBodies = [scan_mesh()]

    class Unloaded:
        @property
        def count(self):
            raise RuntimeError('not loaded')

    linked.timeline = Unloaded()
    model = extract_design(fakes.fake_app(), host)
    validate(model)
    part = linked_part(model)
    assert [s['kind'] for s in part['timeline']] == ['base_step', 'base_mesh']
    assert [b['name'] for b in part['timeline'][0]['step_bodies']] == ['Body1']
    look = next(row for row in part['bodies'] if row['name'] == 'Body1')
    assert (look['color'], look['opacity']) == ([0, 200, 0], 0.5)
    assert 'linked' not in part['source']
    assert model['warnings'] == ['Block is linked from another design and its features could not all be read; its shape '
                                 'is kept as stored geometry']
    assert written == [('host manager', 'Block')]


def test_a_part_read_without_rolling_that_loses_its_steps_gets_its_finished_shape(monkeypatch):
    """Fusion fails to say which design the component is of, so its steps are read but not kept."""
    written = record_steps(monkeypatch)
    design, leaf = assembly_design()

    class Unsaid:
        name, entityToken, occurrences = 'Block', 'block', []
        bRepBodies = [stored_body()]

        @property
        def parentDesign(self):
            raise RuntimeError('unavailable')

    unsaid = Unsaid()
    overridden_in_assembly(design, unsaid)
    for placed in design.rootComponent.occurrences:
        placed.component = unsaid
    for entry in design.timeline._items:
        entry.entity.parentComponent = unsaid
    design.allComponents, design.exportManager = [design.rootComponent, unsaid], 'manager'
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    part = linked_part(model)
    assert [s['kind'] for s in part['timeline']] == ['base_step']
    # Its rows stay with the shape: they state the color, and what the shape is compared with.
    assert [(row['name'], row['volume_mm3'], row['color']) for row in part['bodies']] == [('Body1', 1000, [0, 200, 0])]
    assert model['warnings'][-1].endswith('its shape is kept as stored geometry')
    assert written == [('manager', 'Block')]


def test_part_with_steps_also_carries_its_stored_shape(monkeypatch):
    written = record_steps(monkeypatch)
    host, leaf, linked = linked_fixture()
    host.exportManager = 'host manager'
    leaf.bRepBodies = [stored_body()]
    # A clock that moves a second at each reading, so the cost is long enough to be said.
    monkeypatch.setattr(time, 'monotonic', itertools.count().__next__)
    model = extract_design(fakes.fake_app(), host)
    validate(model)
    part = model['assembly']['documents']['c1']
    assert [s['kind'] for s in part['timeline']] == ['sketch', 'extrude']
    assert part['source']['linked']
    assert part['source']['design'] == 'Untitled'
    assert part['stored']['kind'] == 'base_step'
    assert [b['name'] for b in part['stored']['step_bodies']] == ['Body1']
    assert 'Info: stored shapes written beside the steps: 1 STEP file(s) in 1.0 s' in model['warnings']
    # A linked design is only open for reading, so the open design writes the file.
    assert written == [('host manager', 'Block')]


def test_a_stored_shape_that_cannot_be_written_is_only_noted(monkeypatch):
    def refuse(manager, component, path):
        raise features.Unsupported('no STEP today')
    monkeypatch.setattr(features, '_step_text', refuse)
    design, _ = box_design()
    component = design.allComponents[0]
    component.name, component.bRepBodies = 'Block', [stored_body()]
    component.parentDesign = NS(exportManager='manager')
    part = extract_design(fakes.fake_app(), design)
    assert 'stored' not in part
    assert [s['kind'] for s in part['timeline']] == ['sketch', 'extrude']
    assert 'Info: Block: no stored shape to fall back on: no STEP today' in part['warnings']


# A linked design that is opened for its steps. From inside the assembly the extrude's profile can't
# be read; in its own design it can.

class UnreadableProfile:
    def __init__(self, extrude):
        self.extrude = extrude

    def __getattr__(self, name):
        if name == 'profile':
            raise RuntimeError('unreadable')
        return getattr(self.extrude, name)


def opened_design(component_id='block-id', body=None):
    """The linked design as it reads when it is open itself."""
    design, _ = box_design()
    component = design.allComponents[0]
    component.name, component.entityToken, component.id = 'Block', 'block-own', component_id
    component.occurrences = []
    component.bRepBodies = [body or stored_body()]
    for entry in design.timeline._items:
        entry.entity.parentComponent = component
    design.rootComponent, design.exportManager = component, 'linked manager'
    component.parentDesign = design
    return design


def reference_to(occurrence_, file_id, version, latest=None):
    data = fakes.DataFile(file_id, version)
    if latest:
        data = fakes.DataFile(file_id, latest, [data])
    occurrence_.documentReference = NS(version=version, dataFile=data)


def openable(monkeypatch, version=3, latest=None, **design):
    written = record_steps(monkeypatch)
    host, leaf, linked = linked_fixture()
    host.exportManager = 'host manager'
    linked.parentDocument.name = 'linked'
    leaf.id, leaf.bRepBodies = 'block-id', [stored_body()]
    linked.timeline.entries[1].entity = UnreadableProfile(linked.timeline.entries[1].entity)
    for placed in host.rootComponent.occurrences:
        reference_to(placed, 'linked', version, latest)
    app = fakes.fusion_app(host)
    host.parentDocument = app.activeDocument
    own = opened_design(**design)
    app.documents.cloud[('linked', version)] = ('Block v3', own)
    fakes.rolls_only_when_active(own, app)
    return app, host, leaf, own, written


def open_and_extract(app, host):
    return extract_design(app, host, open_linked=True)


def linked_part(model):
    return model['assembly']['documents']['c1']


FALLBACK = ('Block is linked from another design and its features could not all be read; its shape is kept '
            'as stored geometry; the linked design could not be used: ')


def unusable(reason, *parts, design='linked'):
    return (f'The linked design {design} could not be used: {reason}. These parts keep what the assembly '
            f"shows: {', '.join(parts or ('Block',))}")


def assert_stored(model, reason):
    assert [s['kind'] for s in linked_part(model)['timeline']] == ['base_step']
    assert model['warnings'] == [FALLBACK + reason]


def assert_unusable(model, reason):
    assert [s['kind'] for s in linked_part(model)['timeline']] == ['base_step']
    assert model['warnings'] == [unusable(reason),
                                 FALLBACK[:FALLBACK.index('; the linked design')]]


def test_a_linked_part_gets_its_steps_from_its_own_design(monkeypatch):
    app, host, leaf, own, written = openable(monkeypatch)
    assembly = app.activeDocument
    model = open_and_extract(app, host)
    validate(model)
    part = linked_part(model)
    assert [s['kind'] for s in part['timeline']] == ['sketch', 'extrude']
    assert part['parameters'][0]['name'] == 'L'
    assert part['bodies'][0]['volume_mm3'] == 1000
    assert part['source']['document'] == 'Block'
    assert part['source']['design'] == 'linked'  # what tells its parameters from another design's
    assert 'linked' not in part['source']  # so the converter treats it like any other part
    assert part['stored']['kind'] == 'base_step' and part['stored']['id'] == 'stored'
    assert model['warnings'] == [] and model['assembly']['refusals'] == []
    assert model['source']['document'] == 'Assembly'
    # Two placements, one design: opened once, closed, and the assembly is active again.
    assert app.log == [('open', 'linked', 3, False), ('close', 'Block v3')]
    assert app.activeDocument is assembly and app.documents.opened_now == [assembly]
    assert [o['document'] for o in model['assembly']['occurrences']] == ['c1', 'c1']
    assert written == [('host manager', 'Block')]
    assert own.timeline.markerPosition == own.timeline.count


def test_a_linked_part_is_read_again_only_in_its_own_design(monkeypatch):
    app, host, _, own, _ = openable(monkeypatch)
    assembly = app.activeDocument
    row = linked_part(open_and_extract(app, host))['timeline'][-1]
    asked = {'c1': {'document': 'Block', 'without': [{'step': row['id'], 'name': row['name']}]}}
    app.log.clear()
    failed = extract_design(app, host, again=asked)['failed']
    assert failed == {'c1': "it comes from a linked design, whose timeline isn't rolled from here"}
    assert app.log == []
    found = extract_design(app, host, open_linked=True, again=asked)
    # The extrude is the last step, so the reading without it has nothing to give.
    assert found['versions'] == {} and found['failed']['c1'].endswith('no step after it can be kept')
    assert app.log == [('open', 'linked', 3, False), ('close', 'Block v3')]
    assert app.activeDocument is assembly
    assert own.timeline.markerPosition == own.timeline.count


def test_the_version_the_assembly_uses_is_opened_when_a_newer_one_exists(monkeypatch):
    app, host, *_ = openable(monkeypatch, latest=5)
    part = linked_part(open_and_extract(app, host))
    assert [s['kind'] for s in part['timeline']] == ['sketch', 'extrude']
    assert app.log[0] == ('open', 'linked', 3, False)


def test_another_version_than_the_assembly_uses_keeps_the_stored_shape(monkeypatch):
    app, host, *_ = openable(monkeypatch)
    for placed in host.rootComponent.occurrences:
        placed.documentReference = NS(version=2, dataFile=fakes.DataFile('linked', 5))
    model = open_and_extract(app, host)
    assert_unusable(model, 'the assembly uses version 2, and Fusion only offers version 5')
    assert app.log == []


def test_a_document_of_another_version_than_asked_for_is_closed_unread(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    opening = app.documents.open

    def newer(data_file, visible):
        document = opening(data_file, visible)
        document.dataFile = fakes.DataFile('linked', 4)
        return document
    app.documents.open = newer
    assert_unusable(open_and_extract(app, host), 'Fusion opened something else than version 3 of it')
    assert app.log[-1] == ('close', 'Block v3') and app.activeDocument.name == 'Assembly'


@pytest.mark.parametrize('body', [(13.0, 38.0, (2.0, 1.5, 0.5)), (12.0, 39.0, (2.0, 1.5, 0.5)),
                                  (12.0, 38.0, (2.1, 1.5, 0.5)), None])
def test_other_bodies_in_the_linked_design_keep_the_stored_shape(monkeypatch, body):
    app, host, leaf, own, _ = openable(monkeypatch)
    component = own.rootComponent
    if body:
        component.bRepBodies = [fakes.fake_body('Body1', *body)]
    else:
        component.bRepBodies = [stored_body(), stored_body()]
    model = open_and_extract(app, host)
    assert [s['kind'] for s in linked_part(model)['timeline']] == ['base_step']
    assert len(model['warnings']) == 1 and model['warnings'][0].startswith(
        FALLBACK + 'its bodies differ from those of the linked component: body Body1 of part Block (')
    assert app.log[-1] == ('close', 'Block v3') and app.activeDocument.name == 'Assembly'


def test_another_component_in_the_linked_design_is_not_taken(monkeypatch):
    app, host, *_ = openable(monkeypatch, component_id='other')
    assert_stored(open_and_extract(app, host), 'it has no component with the same id')


def test_a_linked_design_that_cannot_be_opened_keeps_the_stored_shape(monkeypatch):
    app, host, *_ = openable(monkeypatch)
    app.documents.cloud.clear()
    model = open_and_extract(app, host)
    assert_unusable(model, "Fusion couldn't open it: 3 : the file can't be downloaded")
    assert app.activeDocument.name == 'Assembly'


def test_a_linked_design_the_user_has_open_stays_open(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    users = fakes.Document(app, 'Block v3', fakes.DataFile('linked', 3), own)
    own.parentDocument = users
    app.documents.opened_now.append(users)
    model = open_and_extract(app, host)
    assert [s['kind'] for s in linked_part(model)['timeline']] == ['sketch', 'extrude']
    assert app.log == [] and not users.closed
    assert app.activeDocument.name == 'Assembly'
    assert own.timeline.markerPosition == own.timeline.count


def preloaded(app, own, **how):
    """The linked design as Fusion lists it after it loaded it for the assembly, without a tab."""
    loaded = fakes.Document(app, 'Block v3', fakes.DataFile('linked', 3), own, visible=False, **how)
    own.parentDocument = loaded
    app.documents.opened_now.append(loaded)
    return loaded


def test_a_document_fusion_loaded_before_the_export_stays_loaded_with_a_note(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    loaded = preloaded(app, own)
    model = guarded(app, host)
    assert app.log == [] and not loaded.closed
    assert model['warnings'] == [LINKED_MODIFIED.format('Block v3')]


def test_a_document_the_export_opened_is_closed_without_a_note(monkeypatch):
    app, host, *_ = openable(monkeypatch)
    model = guarded(app, host)
    assert app.log == [('open', 'linked', 3, False), ('close', 'Block v3')]
    assert model['warnings'] == []


@pytest.mark.parametrize('modified', [False, True])
def test_a_loaded_document_that_refuses_to_be_active_is_reopened_only_unmodified(monkeypatch, modified):
    app, host, leaf, own, _ = openable(monkeypatch)
    preloaded(app, own, activates=False).isModified = modified
    part = linked_part(guarded(app, host))
    if modified:
        assert app.log == [] and [s['kind'] for s in part['timeline']] == ['base_step']
    else:
        assert app.log == [('close', 'Block v3'), ('open', 'linked', 3, True)]
        assert [s['kind'] for s in part['timeline']] == ['sketch', 'extrude']


def test_an_error_halfway_puts_the_marker_of_a_loaded_design_back(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    preloaded(app, own)

    def broken(before, roll=own.timeline._items[1].rollTo):
        roll(before)
        raise ValueError('broken halfway')
    own.timeline._items[1].rollTo = broken
    model = guarded(app, host)
    assert own.timeline.markerPosition == own.timeline.count
    assert LINKED_MODIFIED.format('Block v3') in model['warnings']


@pytest.mark.parametrize('visible', [True, False])
@pytest.mark.parametrize('recomputed', [False, True])
def test_a_design_with_unsaved_changes_is_never_to_be_discarded(monkeypatch, visible, recomputed):
    app, host, leaf, own, _ = openable(monkeypatch)
    loaded = preloaded(app, own)
    loaded.isVisible, loaded.isModified = visible, True
    if recomputed:
        recomputes(own, own.rootComponent.bRepBodies[0])
    model = guarded(app, host)
    assert not loaded.closed
    assert not any("Don't save" in w or 'without saving' in w for w in model['warnings'])
    asks = [w for w in model['warnings'] if w.startswith(LINKED_ASKS)]
    assert len(asks) == 1 and 'had unsaved changes' in asks[0] and 'Block v3' in asks[0]
    assert ('Use Undo in Fusion' in asks[0]) is recomputed


def test_a_check_that_fails_after_the_roll_says_the_design_was_not_left_as_it_was(monkeypatch):
    from extract import linked
    app, host, leaf, own, _ = openable(monkeypatch)
    preloaded(app, own)
    real, calls = linked.changed_bodies, []

    def fails(before, after):
        calls.append(1)
        raise RuntimeError('unreadable')
    monkeypatch.setattr(linked, 'changed_bodies', fails)
    model = guarded(app, host)
    assert calls and LINKED_UNRESTORED.format('Block v3') in model['warnings']


class FromFusion:
    """Stands for an object of Fusion's that only a reference to itself keeps."""

    def __init__(self):
        self.itself = self


@pytest.mark.parametrize('fails', [False, True])
def test_nothing_of_a_design_is_kept_when_its_document_closes(monkeypatch, fails):
    from extract import model as model_module
    app, host, *_ = openable(monkeypatch)
    original, close, left, closed = model_module._extract_part, fakes.Document.close, [], []

    def read(app_, design, **options):
        kept = FromFusion()
        left.append(weakref.ref(kept))
        if fails and app_.activeDocument.name != 'Assembly':
            raise RuntimeError('broken')
        return original(app_, design, **options)

    def closing(document, save):
        closed.append([ref() is None for ref in left])
        return close(document, save)

    monkeypatch.setattr(model_module, '_extract_part', read)
    monkeypatch.setattr(fakes.Document, 'close', closing)
    gc.disable()  # Python may also look for such objects on its own at any time
    try:
        extract_preserving_design(app, host, open_linked=True)
        after = [ref() is None for ref in left]
    finally:
        gc.enable()
    assert len(closed) == 1 and closed[0] and all(closed[0])
    assert len(after) >= len(closed[0]) and all(after)


def test_an_export_that_fails_keeps_nothing_of_the_design(monkeypatch):
    app, host, *_ = openable(monkeypatch)
    left = []

    def broken(app_, design):
        kept = FromFusion()
        left.append(weakref.ref(kept))
        raise RuntimeError('broken')

    gc.disable()
    try:
        with pytest.raises(RuntimeError, match='broken') as stopped:
            extract_preserving_design(app, host, broken)
        assert left[0]() is None
        assert 'in broken' in ''.join(traceback.format_exception(stopped.type, stopped.value, stopped.tb))
    finally:
        gc.enable()


def test_a_document_that_refuses_to_be_active_while_hidden_is_opened_visibly(monkeypatch):
    app, host, *_ = openable(monkeypatch)
    app.documents.activates = False
    part = linked_part(open_and_extract(app, host))
    assert [s['kind'] for s in part['timeline']] == ['sketch', 'extrude']
    assert app.log == [('open', 'linked', 3, False), ('close', 'Block v3'),
                       ('open', 'linked', 3, True), ('close', 'Block v3')]


@pytest.mark.parametrize('error', [RuntimeError('broken'), KeyboardInterrupt()])
def test_the_assembly_is_active_again_after_an_error(monkeypatch, error):
    from extract import model as model_module
    app, host, *_ = openable(monkeypatch)
    original = model_module._extract_part

    def fail(app_, design, **options):
        if app_.activeDocument.name != 'Assembly':
            raise error
        return original(app_, design, **options)
    monkeypatch.setattr(model_module, '_extract_part', fail)
    if isinstance(error, KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            open_and_extract(app, host)
    else:
        assert_stored(open_and_extract(app, host), 'reading it failed: broken')
    assert app.log[-1] == ('close', 'Block v3')
    assert app.activeDocument.name == 'Assembly'


def test_nothing_is_opened_for_a_linked_design_without_a_timeline(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    leaf.parentDesign = NoHistory(leaf.parentDesign, 'linked manager')
    model = open_and_extract(app, host)
    assert app.log == [] and model['warnings'] == []


def test_an_unsupported_step_in_the_opened_design_keeps_the_stored_shape_by_name(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    own.timeline._items[1].entity = NS(objectType='adsk::fusion::NewKindFeature',
                                       parentComponent=own.rootComponent)
    model = open_and_extract(app, host)
    part = linked_part(model)
    assert [s['kind'] for s in part['timeline']] == ['base_step']
    assert any('Extrude1' in note and 'kept as stored geometry' in note for note in part['warnings'])
    assert 'stored' not in part and 'linked' not in part['source']
    assert model['warnings'] == []


def test_a_linked_part_left_empty_gets_its_steps(monkeypatch):
    app, host, *_ = openable(monkeypatch)

    def refuse(manager, component, path):
        if component.parentDesign.exportManager != 'linked manager':
            raise features.Unsupported('no STEP today')
    monkeypatch.setattr(features, '_step_text', refuse)
    model = open_and_extract(app, host)
    part = linked_part(model)
    assert [s['kind'] for s in part['timeline']] == ['sketch', 'extrude']
    assert model['warnings'] == []


def test_a_component_nested_in_a_linked_design_is_found_by_its_id(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    nested = own.rootComponent
    top = NS(name='Top', entityToken='top', id='top-id', bRepBodies=[], occurrences=[], parentDesign=own)
    own.rootComponent, own.allComponents = top, [top, nested]
    model = open_and_extract(app, host)
    assert [s['kind'] for s in linked_part(model)['timeline']] == ['sketch', 'extrude']
    assert list(model['assembly']['documents']) == ['c1']


def two_designs(monkeypatch):
    """Block is linked from one design, and Deep inside it from another."""
    app, host, leaf, own, _ = openable(monkeypatch)
    child_view, _ = box_design()
    child = child_view.allComponents[0]
    child.name, child.entityToken, child.id, child.occurrences = 'Deep', 'deep', 'deep-id', []
    child.bRepBodies = [stored_body()]
    for entry in child_view.timeline._items:
        entry.entity.parentComponent = child
    child_view.timeline._items[1].entity = UnreadableProfile(child_view.timeline._items[1].entity)
    source = fakes.component_document([child], 'deep')
    source.rootComponent, source.timeline = child, ReadOnlyTimeline(child_view.timeline)
    leaf.occurrences = [occurrence('Deep:1', child)]
    reference_to(leaf.occurrences[0], 'deep', 7)
    deep = opened_design(component_id='deep-id')
    app.documents.cloud[('deep', 7)] = ('Deep v7', deep)
    fakes.rolls_only_when_active(deep, app)
    return app, host, leaf, own, child, deep


def test_a_design_linked_inside_a_linked_design_is_opened_once_too(monkeypatch):
    app, host, *_ = two_designs(monkeypatch)
    model = open_and_extract(app, host)
    parts = {d['source']['document']: [s['kind'] for s in d['timeline']]
             for d in model['assembly']['documents'].values()}
    assert parts == {'Block': ['sketch', 'extrude'], 'Deep': ['sketch', 'extrude']}
    assert sorted(row[:2] for row in app.log if row[0] == 'open') == [('open', 'deep'), ('open', 'linked')]
    assert app.documents.count == 1 and model['warnings'] == []


def test_joints_and_placements_are_the_same_with_and_without_the_opened_design(monkeypatch):
    app, host, *_ = openable(monkeypatch)
    opened = open_and_extract(app, host)['assembly']
    app.documents.cloud.clear()
    closed = open_and_extract(app, host)['assembly']
    assert opened['occurrences'] == closed['occurrences']
    assert list(opened['documents']) == list(closed['documents'])


def test_linked_designs_are_not_opened_unless_asked(monkeypatch):
    app, host, *_ = openable(monkeypatch)
    model = extract_design(app, host)
    assert app.log == []
    part = linked_part(model)
    assert [s['kind'] for s in part['timeline']] == ['base_step'] and 'stored' not in part
    assert model['warnings'] == ['Block is linked from another design and its features could not all be read; its '
                                 'shape is kept as stored geometry']
    host.rootComponent.allOccurrences = host.rootComponent.occurrences
    assert has_linked(host)
    for placed in host.rootComponent.occurrences:
        placed.isReferencedComponent = False
    assert not has_linked(host)


def recomputes(design, *bodies):
    """Rolling `design`'s timeline makes Fusion compute `bodies` anew, with another volume."""
    for entry in design.timeline._items:
        def roll(before, roll=entry.rollTo):
            done = roll(before)
            for body in bodies:
                body.physicalProperties.volume = 1.5
            return done
        entry.rollTo = roll


def guarded(app, host):
    return extract_preserving_design(app, host, open_linked=True)


def test_an_assembly_that_changes_while_linked_designs_are_read_keeps_the_export(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    recomputes(own, leaf.bRepBodies[0])
    app.activeDocument.isModified = False
    model = guarded(app, host)
    assert 'error' not in model
    assert [s['kind'] for s in linked_part(model)['timeline']] == ['sketch', 'extrude']
    said = [w for w in model['warnings'] if w.startswith(RECOMPUTED)]
    assert len(said) == 1
    assert 'body Body1 of part Block' in said[0] and said[0].endswith('Close this design without saving.')
    assert MODIFIED not in model['warnings']
    # The finished shape can be the new one, so its numbers are there too.
    row, = linked_part(model)['bodies']
    assert row['recomputed']['volume_mm3'] == 1500.0 != row['volume_mm3']


def test_an_assembly_that_changes_before_that_is_still_an_error_and_nothing_is_opened(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    host.timeline = fakes.Timeline([])

    def change(app_, design, later):
        model = extract_design(app_, design, later=later)
        leaf.bRepBodies[0].physicalProperties.volume = 2.0
        return model
    model = extract_preserving_design(app, host, change, open_linked=True)
    assert 'body mass properties' in model['error']
    assert app.log == []


def test_only_the_parts_of_a_recomputed_linked_design_keep_their_stored_shape(monkeypatch):
    app, host, leaf, own, child, deep = two_designs(monkeypatch)
    recomputes(deep, deep.rootComponent.bRepBodies[0])
    model = guarded(app, host)
    parts = {d['source']['document']: [s['kind'] for s in d['timeline']]
             for d in model['assembly']['documents'].values()}
    assert parts == {'Block': ['sketch', 'extrude'], 'Deep': ['base_step']}
    said = [w for w in model['warnings'] if w.startswith(RECOMPUTED)]
    assert len(said) == 1
    assert said[0].startswith('Fusion recomputed the linked design Deep v7 while it was read: body Body1')
    assert 'It was closed without saving.' in said[0]
    assert any(w.startswith('The linked design Untitled could not be used: Fusion recomputed it while it was read')
               and w.endswith('shows: Deep') for w in model['warnings'])
    assert app.activeDocument.name == 'Assembly' and app.documents.count == 1


def test_one_note_says_that_linked_designs_are_marked_as_modified(monkeypatch):
    app, host, leaf, own, child, deep = two_designs(monkeypatch)
    for (file_id, version), name, design in ((('linked', 3), 'Block v3', own), (('deep', 7), 'Deep v7', deep)):
        users = fakes.Document(app, name, fakes.DataFile(file_id, version), design)
        design.parentDocument = users
        app.documents.opened_now.append(users)
    model = guarded(app, host)
    assert model['warnings'] == [LINKED_MODIFIED.format('Deep v7, Block v3')]
    assert app.log == []


def test_a_recomputed_design_that_stays_open_says_to_close_it(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    users = fakes.Document(app, 'Block v3', fakes.DataFile('linked', 3), own)
    own.parentDocument = users
    app.documents.opened_now.append(users)
    recomputes(own, own.rootComponent.bRepBodies[0])
    model = guarded(app, host)
    assert [s['kind'] for s in linked_part(model)['timeline']] == ['base_step']
    assert any(w.startswith(RECOMPUTED) and w.endswith('when Fusion asks about it.') for w in model['warnings'])
    assert LINKED_MODIFIED not in model['warnings'] and not users.closed


class ChangesOnFirstRoll:
    """The assembly's timeline. The first time it rolls, Fusion computes something anew."""
    count = 1

    def __init__(self, change):
        self.entry, self.position, self.change = fakes.timeline_object(fakes.obj('Snapshot'), 'Position1'), 1, change

    def item(self, index):
        return self.entry

    @property
    def markerPosition(self):
        return self.position

    @markerPosition.setter
    def markerPosition(self, value):
        if value != self.position and self.change:
            self.change()
            self.change = None
        self.position = value


def grow(body):
    body.physicalProperties.volume = 1.5


GROWN = 'body Body1 of part Block (volume 1,000.00 to 1,500.00 mm3, +50%)'


def recomputed_notes(model):
    return [w for w in model['warnings'] if w.startswith(RECOMPUTED)]


@pytest.mark.parametrize('shape', ['shown', 'changed'])
def test_a_linked_part_is_compared_with_what_was_on_screen_before_the_first_roll(monkeypatch, shape):
    """Fusion's finished shape can be the one from before the change or the one from after it. The first
    has to pass the comparison, and the second has to fail it, so the value is the same for both."""
    app, host, leaf, own, _ = openable(monkeypatch)
    body = leaf.bRepBodies[0]
    host.timeline = ChangesOnFirstRoll(lambda: grow(body))
    monkeypatch.setattr(features, '_step_text', lambda *args: 'STEP of {}'.format(
        1.0 if shape == 'shown' else body.physicalProperties.volume))
    model = extract_preserving_design(app, host)
    part = linked_part(model)
    assert [row['step_text'] for row in part['timeline'][0]['step_bodies']] == [
        'STEP of 1.0' if shape == 'shown' else 'STEP of 1.5']
    assert part['bodies'][0]['volume_mm3'] == 1000
    said = recomputed_notes(model)
    assert len(said) == 1 and f'first rolled its timeline: {GROWN}.' in said[0]
    assert said[0].endswith('Close this design without saving.') and MODIFIED not in model['warnings']


def test_a_linked_part_that_changes_on_the_first_roll_gets_the_steps_of_what_was_on_screen(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    host.timeline = ChangesOnFirstRoll(lambda: grow(leaf.bRepBodies[0]))
    model = guarded(app, host)
    part = linked_part(model)
    assert [s['kind'] for s in part['timeline']] == ['sketch', 'extrude']  # its own design has that body
    assert part['bodies'][0]['volume_mm3'] == 1000 and len(recomputed_notes(model)) == 1


def test_a_linked_part_that_does_not_change_gets_no_note(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    host.timeline = ChangesOnFirstRoll(lambda: None)
    model = guarded(app, host)
    assert linked_part(model)['bodies'][0]['volume_mm3'] == 1000 and recomputed_notes(model) == []


def test_a_linked_part_that_changes_when_its_design_is_opened_keeps_what_was_on_screen(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    opening = app.documents.open

    def changing(data_file, visible):
        grow(own.rootComponent.bRepBodies[0])
        grow(leaf.bRepBodies[0])
        return opening(data_file, visible)
    app.documents.open = changing
    model = guarded(app, host)
    part = linked_part(model)
    assert [s['kind'] for s in part['timeline']] == ['base_step'] and part['bodies'][0]['volume_mm3'] == 1000
    assert FALLBACK + f'its bodies differ from those of the linked component: {GROWN}' in model['warnings']
    said = recomputed_notes(model)
    assert len(said) == 1 and f'while the linked designs were read: {GROWN}.' in said[0]


def test_a_linked_part_that_differs_only_while_it_is_read_is_named(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    original, props = model_module._extract_part, leaf.bRepBodies[0].physicalProperties

    def read(*args, **options):
        props.volume = 1.5
        try:
            return original(*args, **options)
        finally:
            props.volume = 1
    monkeypatch.setattr(model_module, '_extract_part', read)
    model = extract_preserving_design(app, host)
    assert linked_part(model)['bodies'][0]['volume_mm3'] == 1000
    assert recomputed_notes(model) == [f'Fusion recomputed a linked part while it was read: {GROWN}. It is compared '
                                       'with what was on screen before the export']


def test_a_linked_part_without_a_volume_on_screen_says_what_it_is_compared_with(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    props = leaf.bRepBodies[0].physicalProperties
    props.volume = 0
    host.timeline = ChangesOnFirstRoll(lambda: setattr(props, 'volume', 1))
    model = extract_preserving_design(app, host)
    assert linked_part(model)['bodies'][0]['volume_mm3'] == 1000
    assert any(w.startswith("Block: these bodies couldn't be measured before the export") and w.endswith(': Body1')
               for w in model['warnings'])


def test_the_box_and_center_of_a_linked_part_come_from_the_screen_too():
    from extract import on_screen
    leaf = NS(name='Block', entityToken='block', bRepBodies=[fakes.fake_body('Body1', 1, 6, (1, 1, 1))])
    leaf.bRepBodies[0].boundingBox = NS(minPoint=fakes.pt(0, 0, 0), maxPoint=fakes.pt(2, 2, 2))
    root = NS(name='Root', entityToken='root', bRepBodies=[], occurrences=[occurrence('Block:1', leaf)])
    fakes.component_document([root], 'host')
    fakes.component_document([leaf], 'linked')
    on_screen.take(NS(rootComponent=root, allComponents=[root]))  # the linked one is only placed
    try:
        # Turned about its own center: only its box tells.
        part = dict(warnings=[], bodies=[dict(name='Body1', volume_mm3=1000.0, area_mm2=600.0, center_of_mass_mm=[
            10.0, 10.0, 10.0], bounds_mm=[[0.0, 0.0, 5.0], [20.0, 20.0, 15.0]])])
        on_screen.settle(part, (('file', 'linked'), 'block'), 'Block')
        assert part['bodies'][0]['bounds_mm'] == [[0, 0, 0], [20, 20, 20]]
        assert len(on_screen.notes()) == 1 and '(box off by up to 5 mm)' in on_screen.notes()[0]
    finally:
        on_screen.forget()


@pytest.mark.parametrize('volume, kept', [(1000.0, True), (1001.0, False)])
def test_the_mesh_volume_of_a_linked_body_that_changed_is_dropped(volume, kept):
    from extract import on_screen
    leaf = NS(name='Block', entityToken='block', bRepBodies=[fakes.fake_body('Body1', 1, 6, (1, 1, 1))])
    root = NS(name='Root', entityToken='root', bRepBodies=[], occurrences=[occurrence('Block:1', leaf)])
    fakes.component_document([root], 'host')
    fakes.component_document([leaf], 'linked')
    on_screen.take(NS(rootComponent=root, allComponents=[root]))
    try:
        part = dict(warnings=[], bodies=[dict(name='Body1', volume_mm3=volume, mesh_volume_mm3=1000.5, mesh_area_mm2=600.1,
                                              mesh_center_mm=[10.0, 10.0, 10.0], area_mm2=600.0,
                                              center_of_mass_mm=[10.0, 10.0, 10.0])])
        on_screen.settle(part, (('file', 'linked'), 'block'), 'Block')
        assert part['bodies'][0]['volume_mm3'] == 1000
        for key in ('mesh_volume_mm3', 'mesh_area_mm2', 'mesh_center_mm'):
            assert (key in part['bodies'][0]) == kept
    finally:
        on_screen.forget()


class Nested:
    """An occurrence inside a linked design, as Fusion gives it in an assembly."""

    def __init__(self, placed):
        vars(self).update(vars(placed))
        vars(self).pop('documentReference', None)

    @property
    def documentReference(self):
        raise RuntimeError('3 : Cannot get allDocumentReferences of a non-top-level document.')


def listed(app, file_id, *versions):
    """What the assembly's document lists among its references of every depth."""
    found = [NS(version=version, dataFile=fakes.DataFile(file_id, version)) for version in versions]
    app.activeDocument.allDocumentReferences = getattr(app.activeDocument, 'allDocumentReferences', []) + found


def test_a_design_reached_only_through_another_linked_design_is_opened(monkeypatch):
    app, host, leaf, own, child, deep = two_designs(monkeypatch)
    leaf.occurrences = [Nested(leaf.occurrences[0])]
    listed(app, 'deep', 7)
    model = open_and_extract(app, host)
    parts = {d['source']['document']: [s['kind'] for s in d['timeline']]
             for d in model['assembly']['documents'].values()}
    assert parts == {'Block': ['sketch', 'extrude'], 'Deep': ['sketch', 'extrude']}
    assert ('open', 'deep', 7, False) in app.log and model['warnings'] == []


def test_of_two_listed_versions_the_one_the_component_comes_from_is_opened(monkeypatch):
    app, host, leaf, own, child, deep = two_designs(monkeypatch)
    leaf.occurrences = [Nested(leaf.occurrences[0])]
    child.parentDesign.parentDocument.dataFile.versionNumber = 7
    listed(app, 'deep', 6, 7)
    open_and_extract(app, host)
    assert ('open', 'deep', 7, False) in app.log


def test_one_warning_names_a_design_that_cannot_be_used_and_all_its_parts(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    other = NS(name='Cap', entityToken='cap', id='cap-id', occurrences=[], bRepBodies=[stored_body()],
               parentDesign=leaf.parentDesign)
    host.rootComponent.occurrences.append(occurrence('Cap:1', other))
    reference_to(host.rootComponent.occurrences[-1], 'linked', 3)
    app.documents.cloud.clear()
    model = open_and_extract(app, host)
    said = [w for w in model['warnings'] if 'could not be used' in w]
    assert said == [unusable("Fusion couldn't open it: 3 : the file can't be downloaded",
                                            'Block', 'Cap')]


def moved_down(monkeypatch, moved=0, extra=()):
    """Holder's steps make a body, which is then moved into Block below it, in a linked design."""
    app, host, leaf, own, _ = openable(monkeypatch)
    linked = leaf.parentDesign
    holder = NS(name='Holder', entityToken='holder', id='holder-id', bRepBodies=[], parentDesign=linked,
                occurrences=[Nested(occurrence('Block:1', leaf))])
    for entry in linked.timeline.entries:
        entry.entity.parentComponent = holder
    listed(app, 'linked', 3)
    host.rootComponent.occurrences = [occurrence('Holder:1', holder)]
    reference_to(host.rootComponent.occurrences[0], 'linked', 3)

    class Holder:
        name, entityToken, id, parentDesign, meshBodies = 'Holder', 'holder-own', 'holder-id', own, ()
        occurrences = [occurrence('Block:1', None, moved)]

        @property
        def bRepBodies(self):  # it has them after the extrude and before they are moved
            return [stored_body(), *extra] if own.timeline.markerPosition == 2 else []
    above = Holder()
    child = NS(name='Block', entityToken='block-own', id='block-id', occurrences=[],
               bRepBodies=[stored_body()], parentDesign=own)
    above.occurrences[0].component = child
    for entry in own.timeline._items:
        entry.entity.parentComponent = above
    own.timeline = fakes.Timeline(own.timeline._items
                                  + [fakes.timeline_object(fakes.obj('Occurrence'), 'Body->Comp1')])
    own.rootComponent, own.allComponents = above, [above, child]
    fakes.rolls_only_when_active(own, app)
    return app, host, own


def by_name(model):
    return {d['source']['document']: d for d in model['assembly']['documents'].values()}


def test_a_body_moved_into_a_component_below_takes_the_steps_that_made_it(monkeypatch):
    app, host, own = moved_down(monkeypatch)
    model = open_and_extract(app, host)
    validate(model)
    parts = by_name(model)
    assert [s['kind'] for s in parts['Block']['timeline']] == ['sketch', 'extrude']
    assert parts['Block']['bodies'][0]['volume_mm3'] == 1000
    assert [s['kind'] for s in parts['Holder']['timeline']] == ['empty_base']
    assert all(note.startswith('Info:') for note in parts['Holder']['warnings'])
    assert own.timeline.markerPosition == own.timeline.count


def box_body(name, volume, x, owner=None):
    """A body with its center and box at `x`."""
    body = fakes.fake_body(name, volume, 6, (x, 0, 0))
    body.entityToken, body.faces = f'{name}-{volume}-{x}', [1]
    body.boundingBox = NS(minPoint=fakes.pt(x - 1, -1, -1), maxPoint=fakes.pt(x + 1, 1, 1))
    body.parentComponent = owner
    return body


def moved_apart(monkeypatch, above_bodies, *children, one_step=False):
    """Holder's steps make `above_bodies`, one extrude for each unless `one_step`, then each child,
    given as (name, occurrence x, body), gets one of them."""
    app, host, own = moved_down(monkeypatch)
    above = own.rootComponent
    for body in above_bodies:
        body.parentComponent = above
    *made_by, move = own.timeline._items
    first = made_by[1].entity
    first.bodies = above_bodies if one_step else above_bodies[:1]
    for number, body in enumerate([] if one_step else above_bodies[1:], 2):
        sketch = fakes.box_sketch(f'sk{number}', 1, 1)
        extrude = fakes.obj('ExtrudeFeature', profile=fakes.profile_for(sketch), operation=3, hasTwoExtents=False,
                            extentDefinition=fakes.obj('DistanceExtentDefinition', distance=fakes.param(1.0)),
                            taperAngle=fakes.param(0.0), bodies=[body], parentComponent=above)
        sketch.parentComponent = above
        made_by += [fakes.timeline_object(sketch, f'Sketch{number}'),
                    fakes.timeline_object(extrude, f'Extrude{number}')]
    own.timeline = fakes.Timeline(made_by + [move])
    fakes.rolls_only_when_active(own, app)
    moved = own.timeline.count - 1
    type(above).bRepBodies = property(
        lambda _: above_bodies if 2 <= own.timeline.markerPosition <= moved else [])

    def child(name, body):
        class Child:
            entityToken, id, parentDesign, occurrences = f'{name}-own', f'{name}-id', own, ()

            @property
            def bRepBodies(self):
                return [body] if own.timeline.markerPosition == own.timeline.count else []
        Child.name = name
        return Child()
    made = [(child(name, body), x, name, body) for name, x, body in children]
    above.occurrences = [occurrence(f'{name}:1', part, x) for part, x, name, _ in made]
    own.allComponents = [above, *(part for part, *_ in made)]
    placed, linked = [], []
    for part, x, name, body in made:
        seen = NS(name=name, entityToken=name, id=f'{name}-id', occurrences=[], bRepBodies=[body],
                  parentDesign=host.rootComponent.occurrences[0].component.occurrences[0].component.parentDesign)
        placed.append(occurrence(f'{name}:1', seen, x))
        linked.append(Nested(placed[-1]))
    host.rootComponent.occurrences[0].component.occurrences = linked
    return app, host, own


def test_components_that_share_the_bodies_of_one_each_remove_the_others(monkeypatch):
    app, host, own = moved_apart(monkeypatch, [box_body('Body1', 1, 0), box_body('Body2', 2, 5)],
                                 ('Foot', 0, box_body('Body1', 1, 0)), ('Pad', 0, box_body('Body1', 2, 5)))
    model = open_and_extract(app, host)
    validate(model)
    parts = by_name(model)
    foot, pad = parts['Foot']['timeline'], parts['Pad']['timeline']
    assert [s['kind'] for s in foot] == ['sketch', 'extrude', 'sketch', 'extrude', 'remove']
    assert foot[-1]['bodies'] == ['Body2']
    assert [s['kind'] for s in pad] == ['sketch', 'extrude', 'sketch', 'extrude', 'remove', 'rename_body']
    assert pad[-2]['bodies'] == ['Body1']
    assert (pad[-1]['body'], pad[-1]['body_name']) == ('Body2', 'Body1')
    assert parts['Pad']['bodies'][0]['volume_mm3'] == 2000
    assert own.timeline.markerPosition == own.timeline.count


def test_bodies_that_no_step_names_cannot_be_split_between_components(monkeypatch):
    app, host, own = moved_apart(monkeypatch, [box_body('Body1', 1, 0), box_body('Body2', 2, 5)],
                                 ('Foot', 0, box_body('Body1', 1, 0)), ('Pad', 0, box_body('Body1', 2, 5)),
                                 one_step=True)
    model = open_and_extract(app, host)
    foot = by_name(model)['Foot']
    assert [s['kind'] for s in foot['timeline']] == ['base_step']
    assert any('no exported step of Holder names the body Body2' in note
               for note in foot['warnings'] + model['warnings'])


def test_a_component_moved_since_takes_the_steps_and_keeps_its_placement(monkeypatch):
    app, host, own = moved_apart(monkeypatch, [box_body('Body1', 1, 0)], ('Block', 5, box_body('Body1', 1, 0)))
    model = open_and_extract(app, host)
    validate(model)
    assert [s['kind'] for s in by_name(model)['Block']['timeline']] == ['sketch', 'extrude']
    assert model['assembly']['occurrences'][0]['children'][-1]['matrix_mm'][3] == 50


@pytest.mark.parametrize('above, body, reason', [
    # The body was moved on its own inside its component: the steps don't make it there.
    ([(1, 0)], (1, 3), 'not where Block holds them'),
    ([(1, 0)], (4, 0), "don't make exactly these bodies"),
    # Two bodies that can't be told apart, neither with the body's name.
    ([(1, 0), (1, 0)], (1, 0), "don't make exactly these bodies"),
])
def test_steps_from_above_are_only_taken_for_exactly_their_bodies(monkeypatch, above, body, reason):
    there = [box_body(f'Body{n}', *each) for n, each in enumerate(above, 2)]
    app, host, own = moved_apart(monkeypatch, there, ('Block', 0, box_body('Body1', *body)))
    model = open_and_extract(app, host)
    block = by_name(model)['Block']
    assert [s['kind'] for s in block['timeline']] == ['base_step']
    assert any('the steps of Holder' in note and reason in note
               for note in block['warnings'] + model['warnings'])
    assert own.timeline.markerPosition == own.timeline.count


def test_steps_from_above_that_work_on_the_moved_body_are_its_own(monkeypatch):
    """Until the move, Fusion says the body belongs to the component the steps stand in."""
    app, host, own = moved_down(monkeypatch)
    above = own.rootComponent
    body = stored_body()
    body.parentComponent = above
    sketch = fakes.box_sketch('sk2', 1, 1)
    cut = fakes.obj('ExtrudeFeature', profile=fakes.profile_for(sketch), operation=1, hasTwoExtents=False,
                    extentDefinition=fakes.obj('DistanceExtentDefinition', distance=fakes.param(1.0)),
                    taperAngle=fakes.param(0.0), participantBodies=[body], parentComponent=above)
    sketch.parentComponent = above
    *made, moved = own.timeline._items
    own.timeline = fakes.Timeline(made + [fakes.timeline_object(sketch, 'Sketch2'),
                                          fakes.timeline_object(cut, 'Cut1'), moved])
    fakes.rolls_only_when_active(own, app)
    type(above).bRepBodies = property(lambda _: [body] if 2 <= own.timeline.markerPosition <= 4 else [])
    made[1].entity.bodies = [body]

    class Block:  # it has the body only once it is moved there
        name, entityToken, id, parentDesign, occurrences = 'Block', 'block-own', 'block-id', own, ()

        @property
        def bRepBodies(self):
            return [stored_body()] if own.timeline.markerPosition == own.timeline.count else []
    above.occurrences[0].component = child = Block()
    own.allComponents = [above, child]
    model = open_and_extract(app, host)
    validate(model)
    block = by_name(model)['Block']
    assert [s['kind'] for s in block['timeline']] == ['sketch', 'extrude', 'sketch', 'extrude']
    assert block['timeline'][-1]['operation'] == 'cut'
    assert not [w for w in block['warnings'] if 'another component' in w]
    assert own.timeline.markerPosition == own.timeline.count


def moved_inside(monkeypatch, *children, above_bodies=None, kept=(), one_step=False, beside=False):
    """As moved_apart, with the move inside the top design: (name, occurrence x, body) under Holder,
    which keeps the `kept` bodies. With `beside`, they are moved to components next to it."""
    record_steps(monkeypatch)
    design, _ = box_design()
    bodies = [*(above_bodies or [body for _, _, body in children]), *kept]
    *made_by, = design.timeline._items
    for body in bodies:
        body.parentComponent = None
    made_by[1].entity.bodies = bodies if one_step else bodies[:1]
    for number, body in enumerate([] if one_step else bodies[1:], 2):
        sketch = fakes.box_sketch(f'sk{number}', 1, 1)
        extrude = fakes.obj('ExtrudeFeature', profile=fakes.profile_for(sketch), operation=3, hasTwoExtents=False,
                            extentDefinition=fakes.obj('DistanceExtentDefinition', distance=fakes.param(1.0)),
                            taperAngle=fakes.param(0.0), bodies=[body])
        made_by += [fakes.timeline_object(sketch, f'Sketch{number}'),
                    fakes.timeline_object(extrude, f'Extrude{number}')]
    design.timeline = fakes.Timeline(made_by + [fakes.timeline_object(fakes.obj('Occurrence'), 'Body->Comp1')])
    moved = design.timeline.count - 1

    class Holder:
        name, entityToken, meshBodies, parentDesign = 'Holder', 'holder', (), design

        @property
        def bRepBodies(self):
            return bodies if 2 <= design.timeline.markerPosition <= moved else list(kept)
    above = Holder()
    for entry in design.timeline._items:
        entry.entity.parentComponent = above
    for body in bodies:
        body.parentComponent = above

    def child(name, body):
        class Child:
            entityToken, occurrences, parentDesign = f'{name}-own', (), design

            @property
            def bRepBodies(self):
                return [body] if design.timeline.markerPosition == design.timeline.count else []
        Child.name = name
        return Child()
    parts = [child(name, body) for name, _, body in children]
    above.occurrences = [occurrence(f'{name}:1', part, x) for part, (name, x, _) in zip(parts, children)]
    placed = [occurrence('Holder:1', above)]
    if beside:
        placed, above.occurrences = placed + above.occurrences, []
    root = NS(name='Root', entityToken='root', bRepBodies=[], occurrences=placed)
    design.rootComponent = root
    design.allComponents = [root, above, *parts]
    design.exportManager = 'manager'
    return design


def test_a_body_moved_into_a_component_of_the_same_design_keeps_its_steps(monkeypatch):
    design = moved_inside(monkeypatch, ('Block', 5, box_body('Body1', 1, 0)))
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    parts = by_name(model)
    assert [s['kind'] for s in parts['Block']['timeline']] == ['sketch', 'extrude']
    assert parts['Block']['bodies'][0]['volume_mm3'] == 1000
    assert [s['kind'] for s in parts['Holder']['timeline']] == ['sketch']  # no second copy of the body
    assert model['assembly']['occurrences'][0]['children'][-1]['matrix_mm'][3] == 50
    assert design.timeline.markerPosition == design.timeline.count
    assert not any("isn't exported" in warning for warning in model['warnings'])  # the parts under it have the steps


def test_components_of_the_same_design_share_the_steps_and_remove_the_others(monkeypatch):
    design = moved_inside(monkeypatch, ('Foot', 0, box_body('Body1', 1, 0)), ('Pad', 0, box_body('Body2', 2, 5)))
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    parts = by_name(model)
    for name, other in (('Foot', 'Body2'), ('Pad', 'Body1')):
        steps = parts[name]['timeline']
        assert [s['kind'] for s in steps] == ['sketch', 'extrude', 'sketch', 'extrude', 'remove']
        assert steps[-1]['bodies'] == [other]
    assert not any("isn't exported" in warning for warning in model['warnings'])  # the parts under it have the steps


def test_a_body_moved_on_its_own_in_the_same_design_stays_a_finished_shape(monkeypatch):
    design = moved_inside(monkeypatch, ('Block', 0, box_body('Body1', 1, 3)),
                          above_bodies=[box_body('Body1', 1, 0)])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    block = by_name(model)['Block']
    assert [s['kind'] for s in block['timeline']] == ['base_step']
    assert any('Block: the steps of Holder make bodies of this size, but not where Block holds them' in note
               for note in block['warnings'])
    assert design.timeline.markerPosition == design.timeline.count


def kinds(part):
    return [s['kind'] for s in part['timeline']]


TWO_EXTRUDES = ['sketch', 'extrude', 'sketch', 'extrude']


def test_a_component_that_keeps_bodies_removes_the_one_it_moved_down(monkeypatch):
    design = moved_inside(monkeypatch, ('Block', 5, box_body('Body1', 1, 0)), kept=[box_body('Body2', 2, 5)])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    parts = by_name(model)
    for name, other in (('Holder', 'Body1'), ('Block', 'Body2')):
        assert kinds(parts[name]) == [*TWO_EXTRUDES, 'remove']
        assert parts[name]['timeline'][-1]['bodies'] == [other]
    assert [b['name'] for b in parts['Holder']['bodies']] == ['Body2']
    assert [b['name'] for b in parts['Block']['bodies']] == ['Body1']
    assert design.timeline.markerPosition == design.timeline.count


def test_a_body_moved_down_is_removed_above_when_it_stays_a_finished_shape_below(monkeypatch):
    """Moved on its own since, the component under it can't take the steps."""
    design = moved_inside(monkeypatch, ('Block', 0, box_body('Body1', 1, 3)), above_bodies=[box_body('Body1', 1, 0)],
                          kept=[box_body('Body2', 2, 5)])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    parts = by_name(model)
    assert kinds(parts['Block']) == ['base_step']
    assert any('Block: no feature of its own makes its bodies' in note for note in parts['Block']['warnings'])
    assert kinds(parts['Holder']) == [*TWO_EXTRUDES, 'remove']
    assert parts['Holder']['timeline'][-1]['bodies'] == ['Body1']


def test_a_body_moved_down_and_changed_there_is_removed_above(monkeypatch):
    before = box_body('Body1', 1, 0)
    design = moved_inside(monkeypatch, ('Block', 0, box_body('Body1', 3, 0)), above_bodies=[before],
                          kept=[box_body('Body2', 2, 5)])
    block = design.allComponents[2]
    sketch = fakes.box_sketch('own', 1, 1)
    sketch.parentComponent = block
    design.timeline = fakes.Timeline(design.timeline._items + [fakes.timeline_object(sketch, 'Own')])
    moved = design.timeline.count - 2
    type(design.allComponents[1]).bRepBodies = property(
        lambda self: [before, box_body('Body2', 2, 5)] if 2 <= design.timeline.markerPosition <= moved
        else [box_body('Body2', 2, 5)])
    # Just before its own step, the body is in Block as the steps above made it.
    type(block).bRepBodies = property(lambda _: [before] if design.timeline.markerPosition == moved + 1
                                      else [box_body('Body1', 3, 0)] if design.timeline.markerPosition > moved + 1
                                      else [])
    model = extract_design(fakes.fake_app(), design)
    holder = by_name(model)['Holder']
    assert kinds(holder) == [*TWO_EXTRUDES, 'remove']
    assert holder['timeline'][-1]['bodies'] == ['Body1']
    assert design.timeline.markerPosition == design.timeline.count


def test_a_moved_body_that_no_step_names_leaves_the_part_above_a_finished_shape(monkeypatch):
    design = moved_inside(monkeypatch, ('Block', 0, box_body('Body1', 1, 0)), kept=[box_body('Body2', 2, 5)],
                          one_step=True)
    # A component with one under it has each body written from a temporary copy.
    monkeypatch.setattr(features, '_isolated_step_text', lambda manager, home, body, path: 'STEP')
    monkeypatch.setattr(features, '_colored_step_text', lambda *_: None)
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    parts = by_name(model)
    assert kinds(parts['Block']) == ['base_step']
    assert kinds(parts['Holder']) == ['base_step']
    assert [b['name'] for b in parts['Holder']['timeline'][0]['step_bodies']] == ['Body2']
    assert any('no exported step names the body Body1' in note
               for note in parts['Holder']['warnings'] + model['warnings'])


def test_a_copy_of_a_body_that_is_still_there_is_not_removed(monkeypatch):
    kept = box_body('Body2', 1, 0)
    design = moved_inside(monkeypatch, ('Block', 0, box_body('Body1', 1, 0)), above_bodies=[box_body('Body9', 4, 9)],
                          kept=[kept])
    type(design.allComponents[1]).bRepBodies = property(lambda _: [kept])
    model = extract_design(fakes.fake_app(), design)
    parts = by_name(model)
    assert 'remove' not in kinds(parts['Holder'])
    assert kinds(parts['Block']) == ['base_step']


def test_a_body_moved_to_a_component_beside_the_one_that_made_it_arrives_once(monkeypatch):
    design = moved_inside(monkeypatch, ('Block', 5, box_body('Body1', 1, 0)), kept=[box_body('Body2', 2, 5)],
                          beside=True)
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    parts = by_name(model)
    assert kinds(parts['Holder']) == [*TWO_EXTRUDES, 'remove']
    assert parts['Holder']['timeline'][-1]['bodies'] == ['Body1']
    assert kinds(parts['Block']) == ['base_step']
    assert [b['name'] for b in parts['Block']['bodies']] == ['Body1']
    assert design.timeline.markerPosition == design.timeline.count


def test_a_body_that_may_have_been_moved_leaves_the_part_a_finished_shape(monkeypatch):
    """Another name in another place: only its volume and area are alike."""
    design = moved_inside(monkeypatch, ('Block', 0, box_body('Lid', 1, 7)), above_bodies=[box_body('Body1', 1, 0)],
                          kept=[box_body('Body2', 2, 5)], beside=True)
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    parts = by_name(model)
    assert kinds(parts['Holder']) == ['base_step']
    assert [b['name'] for b in parts['Holder']['timeline'][0]['step_bodies']] == ['Body2']
    assert kinds(parts['Block']) == ['base_step']
    assert any("Holder: it isn't certain whether the body Body1 was moved to another component" in note
               for note in parts['Holder']['warnings'] + model['warnings'])


def test_an_opened_design_removes_the_body_it_moved_down_too(monkeypatch):
    kept = box_body('Body2', 2, 5)
    app, host, own = moved_apart(monkeypatch, [box_body('Body1', 1, 0), kept],
                                 ('Block', 0, box_body('Body1', 1, 0)))
    above = own.rootComponent
    moved = own.timeline.count - 1
    bodies = above.bRepBodies
    type(above).bRepBodies = property(
        lambda _: [box_body('Body1', 1, 0, above), kept] if 2 <= own.timeline.markerPosition <= moved else [kept])
    # The assembly places the component above, with the body it keeps.
    host.rootComponent.occurrences[0].component.bRepBodies = [kept]
    assert bodies == []
    model = open_and_extract(app, host)
    validate(model)
    parts = by_name(model)
    for name, other in (('Holder', 'Body1'), ('Block', 'Body2')):
        assert kinds(parts[name]) == [*TWO_EXTRUDES, 'remove']
        assert parts[name]['timeline'][-1]['bodies'] == [other]
    assert own.timeline.markerPosition == own.timeline.count


def test_steps_after_a_step_that_cannot_be_exported_stay_in_an_opened_design(monkeypatch):
    from test_start_shape import REASON, Design, grow, odd, own_box
    app, host, leaf, own, _ = openable(monkeypatch)
    monkeypatch.undo()  # the design below writes real stand-in STEP files
    sketch, extrude = own_box('Body1')
    step = lambda entry: (entry[0], entry[1], 'Block', {('Block', key[1]): v for key, v in entry[3].items()})
    opened = Design(['Block'], [step(sketch), step(extrude), step(odd(Body1=3)(None)),
                                step(grow(4, 'Offset2')(lambda name='Body1': lambda: opened.body('Block', name)))])
    block = opened.parts['Block']
    block.id = 'block-id'
    opened.allComponents = [opened.root, block]
    app.documents.cloud[('linked', 3)] = ('Block v3', opened)
    fakes.rolls_only_when_active(opened, app)
    leaf.bRepBodies = opened.at_marker('Block')
    part = linked_part(open_and_extract(app, host))
    assert [(s['kind'], s['name']) for s in part['timeline']] == [('base_step', 'Odd1 start'),
                                                                 ('offset_faces', 'Offset2')]
    assert any(REASON in note and 'stays editable' in note for note in part['warnings'])


def test_a_rigid_as_built_joint_holds_the_parts_where_they_stand():
    # Fusion gives no geometry for a rigid as-built joint.
    design = top_joint(NS(jointType=0), as_built=True, second=TURN_Z)
    design.rootComponent.asBuiltJoints[0].geometry = None
    joints, notes = exported(design)
    assert notes == []
    frame = dict(point=[TURN_Z[3] * 10, TURN_Z[7] * 10, TURN_Z[11] * 10], z=[0, 0, 1], x=[0, 1, 0])
    assert joints == [dict(name='Travel', type='rigid', as_built=True, a=dict(frame, occurrence='Block:2'),
                           b=dict(frame, occurrence='Block:1'))]


@pytest.mark.parametrize('seen', [True, False])
def test_a_rigid_as_built_joint_in_a_component_placed_twice(seen):
    design, _, frame, hinge = frame_with_hinge(as_built=True)
    frame.occurrences[1].transform2 = NS(asArray=lambda: shifted(STILL, x=2))
    hinge.jointMotion, hinge.geometry = NS(jointType=0), None
    placed = [at('Frame:1', frame, TURN_X), at('Frame:2', frame, TURN_Z)]
    design.rootComponent.occurrences = placed if seen else placed[1:]
    if seen:
        seen_through(hinge, placed[0])
    joints, notes = exported(design)
    assert notes == []
    ends = {joint['name']: joint['a']['point'] for joint in joints}
    # Block:2 stands 20 mm along X of its frame: X stays X in the first one, and is Y in the second.
    turned = {'Frame:2/Hinge': [TURN_Z[3]*10, TURN_Z[7]*10 + 20, TURN_Z[11]*10]}
    if seen:
        turned['Frame:1/Hinge'] = [TURN_X[3]*10 + 20, TURN_X[7]*10, TURN_X[11]*10]
    assert ends == turned
    assert all('values' not in joint and joint['type'] == 'rigid' for joint in joints)


def test_another_as_built_joint_without_geometry_is_refused():
    design = top_joint(turn(bounds()), as_built=True)
    design.rootComponent.asBuiltJoints[0].geometry = None
    joints, notes = exported(design)
    assert joints == [] and 'Fusion does not give the joint setting geometry; check the joint in Fusion and export again' in notes[0]


@pytest.mark.parametrize('member, words', [('offsetX', 'an offset along X'), ('offsetY', 'an offset along Y')])
def test_a_joint_moved_across_its_axis_says_so(member, words):
    design = top_joint(turn(bounds()), moved=(.3, 0, 0))
    joint = design.rootComponent.joints[0]
    setattr(joint, member, NS(value=.3))
    joints, notes = exported(design)
    assert joints == []
    assert f'joint position does not match where the parts stand; the joint sets {words}' in notes[0]


def test_a_rigid_joint_with_a_tilt_still_holds_parts_that_meet():
    design = top_joint(NS(jointType=0))
    design.rootComponent.joints[0].angleX = NS(value=.4)
    joints, notes = exported(design)
    assert notes == [] and [joint['type'] for joint in joints] == ['rigid']
    assert not [key for key in joints[0] if key.startswith('_')]


def green():
    entry = NS(id='generic_diffuse', name='Color', value=NS(red=0, green=200, blue=0))
    return NS(id='green', name='Green', appearanceProperties=[entry])


def overridden_in_assembly(host, leaf):
    """The assembly paints its placements of the part green; the part's own design doesn't."""
    host.rootComponent.allOccurrences = host.rootComponent.occurrences
    for placed in host.rootComponent.occurrences:
        placed.appearance = green()
    for body in leaf.bRepBodies:
        body.createForAssemblyContext = lambda occurrence: NS(appearance=None, faces=[])


def test_a_color_that_the_assembly_gives_a_linked_part_is_read():
    host, leaf, _ = linked_fixture()
    overridden_in_assembly(host, leaf)
    model = extract_design(fakes.fake_app(), host)
    assert linked_part(model)['bodies'][0]['color'] == [0, 200, 0]


def test_the_looks_of_the_assembly_stay_when_the_linked_design_is_opened(monkeypatch):
    app, host, leaf, own, _ = openable(monkeypatch)
    overridden_in_assembly(host, leaf)
    leaf.sketches = [NS(name='Sketch1', isLightBulbOn=False)]
    part = linked_part(open_and_extract(app, host))
    assert [s['kind'] for s in part['timeline']] == ['sketch', 'extrude']
    assert part['bodies'][0]['color'] == [0, 200, 0]
    assert part['timeline'][0]['visible'] is False


def shade(red, green_, blue):
    entry = NS(id='generic_diffuse', name='Color', value=NS(red=red, green=green_, blue=blue))
    name = f'{red},{green_},{blue}'
    return NS(id=name, name=name, appearanceProperties=[entry])


RED, BLUE = [200, 0, 0], [0, 0, 200]


def placed_block(*looks, own=None, around=(), material=None):
    """The color of a part with the given overrides on its placements, on the occurrences around
    each, innermost first, and of its own component."""
    design, leaf = assembly_design()
    root = design.rootComponent
    placements = []
    for n, look in enumerate(looks):
        above = None
        for outer in reversed(around[n] if around else ()):
            above = NS(appearance=outer and shade(*outer), assemblyContext=above)
        placed = occurrence(f'Block:{n + 1}', leaf, 4 * n)
        placed.appearance, placed.assemblyContext = look and shade(*look), above
        placements.append(placed)
    root.occurrences = root.allOccurrences = placements
    leaf.appearance = own and shade(*own)
    leaf.parentDesign = NS(rootComponent=NS(allOccurrencesByComponent=lambda _: placements),
                           activeOccurrence=None, exportManager='manager')
    for body in leaf.bRepBodies:
        body.material = NS(appearance=material and shade(*material))
        body.createForAssemblyContext = lambda occurrence: NS(appearance=None, faces=[])
    part = linked_part(extract_design(fakes.fake_app(), design))
    return part['bodies'][0].get('color'), [n for n in part['warnings'] if 'different colors' in n]


def test_an_occurrence_color_wins_over_the_parts_own():
    assert placed_block(RED, own=BLUE, material=[1, 1, 1]) == (RED, [])
    assert placed_block(None, own=BLUE, material=[1, 1, 1]) == (BLUE, [])


def test_an_occurrence_color_wins_through_nested_assemblies():
    # Only an assembly around the part is painted.
    assert placed_block(None, own=BLUE, around=[[None, RED]]) == (RED, [])
    # The innermost override wins.
    assert placed_block(None, own=BLUE, around=[[RED, [0, 200, 0]]]) == (RED, [])
    assert placed_block(RED, own=BLUE, around=[[[0, 200, 0]]]) == (RED, [])


@pytest.mark.parametrize('looks, color', [
    ((RED, BLUE), RED),        # as many of each: the first placement's
    ((BLUE, RED), BLUE),
    ((RED, BLUE, BLUE), BLUE),
])
def test_one_part_in_two_colors_keeps_one_and_says_so(looks, color):
    shown, notes = placed_block(*looks)
    assert shown == color
    assert len(notes) == 1 and notes[0].startswith('Info: Block: ') and 'Body1' in notes[0]


def test_a_part_placed_twice_lists_its_painted_face_once():
    design, leaf = assembly_design()
    body = leaf.bRepBodies[0]
    evaluator = NS(getParameterAtPoint=lambda point: (True, point), isParameterOnFace=lambda _: True)
    body.appearance = shade(*BLUE)
    body.faces = [NS(appearance=shade(*RED), appearanceSourceType=4, pointOnFace=NS(x=1, y=2, z=3),
                     evaluator=evaluator)]
    body.faces += [NS(appearance=body.appearance, appearanceSourceType=1) for _ in range(2)]
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assert linked_part(model)['bodies'][0]['face_colors'] == [{'color': RED, 'points_mm': [[10, 20, 30]]}]


def two_colors(host, leaf):
    host.rootComponent.allOccurrences = host.rootComponent.occurrences
    for placed, color in zip(host.rootComponent.occurrences, (RED, BLUE)):
        placed.appearance = shade(*color)
    for body in leaf.bRepBodies:
        body.createForAssemblyContext = lambda occurrence: NS(appearance=None, faces=[])


def test_two_colors_of_an_opened_linked_part_are_said(monkeypatch):
    app, host, leaf, _, _ = openable(monkeypatch)
    two_colors(host, leaf)
    part = linked_part(open_and_extract(app, host))
    assert part['bodies'][0]['color'] == RED
    assert len([n for n in part['warnings'] if 'different colors' in n]) == 1
    # Its stored shape carries the look too, for a part that ends up without body rows.
    assert part['stored']['step_bodies'][0]['color'] == RED


def test_a_part_that_cannot_be_read_keeps_the_color_of_its_stored_shape(monkeypatch):
    record_steps(monkeypatch)
    design, leaf = assembly_design()
    leaf.bRepBodies = [stored_body()]
    leaf.parentDesign = NS(exportManager='manager')
    overridden_in_assembly(design, leaf)

    def fail(*args, **kwargs):
        raise RuntimeError('broken')

    monkeypatch.setattr(model_module, '_extract_part', fail)
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    part = linked_part(model)
    # The row has the color, and the values that the finished shape is compared with.
    assert [(row['name'], row['volume_mm3'], row['color']) for row in part['bodies']] == [('Body1', 1000, [0, 200, 0])]


@pytest.mark.parametrize('bulb, folder, hidden', [
    (True, True, False), (False, True, True), (True, False, True)])
def test_a_sketch_that_fusion_hides_says_so(bulb, folder, hidden):
    design, leaf = assembly_design()
    leaf.sketches = [NS(name='Sketch1', isLightBulbOn=bulb)]
    leaf.isSketchFolderLightBulbOn = folder
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    sketch = linked_part(model)['timeline'][0]
    assert sketch.get('visible') is (False if hidden else None)


def flange_beside_its_sketch(moved=(0, 0), occurrences=1, apart=0):
    """What Fusion makes of a base flange made in the component Sheet through the API: the sketch
    stays there, and the flange and its body stand in the root component."""
    sketch, flange = _base_flange(bodies=[NS(name='Body1')])
    design = fakes.fake_design([fakes.timeline_object(sketch, 'Sketch1'),
                                fakes.timeline_object(flange, 'BaseFlange1')])
    sheet = NS(name='Sheet', entityToken='sheet', bRepBodies=[], occurrences=[], parentDesign=design)
    placed = [occurrence(f'Sheet:{n}', sheet, moved[0] + apart * (n - 1)) for n in range(1, occurrences + 1)]
    for one in placed:
        values = one.transform2.asArray()
        values[11] = moved[1]
        one.transform2 = NS(asArray=lambda values=values: values)
    root = NS(name='Root', entityToken='root', occurrences=placed, allOccurrences=placed,
              bRepBodies=[fakes.fake_body('Body1', 2.4, 26.8, (2, 1.5, 0.1))], parentDesign=design,
              activeSheetMetalRule=flange.parentComponent.activeSheetMetalRule)
    sketch.parentComponent, sketch.name = sheet, 'Sketch1'
    flange.parentComponent, flange.name = root, 'BaseFlange1'
    design.rootComponent, design.allComponents = root, [root, sheet]
    return design


def part_named(model, name):
    return next(part for part in model['assembly']['documents'].values()
                if part['source']['document'] == name)


@pytest.mark.parametrize('moved,origin,offset', [
    ((0, 0), [0, 0, 0], 0), ((0, 2), [0, 0, 20], 20), ((4, 0), [40, 0, 0], None)])
def test_a_flange_whose_sketch_stands_in_another_component_is_exported(moved, origin, offset):
    model = extract_design(fakes.fake_app(), flange_beside_its_sketch(moved))
    validate(model)
    part = part_named(model, 'Root')
    sketch, face = part['timeline']
    assert (sketch['kind'], sketch['name'], face['kind'], face['name']) == (
        'sketch', 'Sketch1', 'sheet_face', 'BaseFlange1')
    assert face['sketch'] == sketch['id'] and face['body_name'] == 'Body1'
    assert sketch['plane']['origin'] == pytest.approx(origin)
    assert sketch['plane'].get('offset_mm') == offset
    assert [w for w in part['warnings'] if 'no stored shape' not in w] == [
        'Info: BaseFlange1: its sketch Sketch1 stands in component Sheet; it is exported here with the step']
    assert [item['kind'] for item in part_named(model, 'Sheet')['timeline']] == ['sketch']
    assert not any("isn't exported" in warning for warning in model['warnings'])


def test_a_flange_sketch_whose_occurrences_stand_in_one_place_has_one_placement():
    model = extract_design(fakes.fake_app(), flange_beside_its_sketch(moved=(4, 0), occurrences=2))
    sketch, face = part_named(model, 'Root')['timeline']
    assert (sketch['kind'], face['kind']) == ('sketch', 'sheet_face')
    assert sketch['plane']['origin'] == pytest.approx([40, 0, 0])


def test_a_flange_sketch_without_a_proven_placement_is_refused_by_name():
    model = extract_design(fakes.fake_app(), flange_beside_its_sketch(occurrences=2, apart=3))
    assert not any(step['kind'] == 'sheet_face' for step in part_named(model, 'Root')['timeline'])
    assert any('BaseFlange1: base flange profile: it is in another component (Sheet) and component Sheet '
               'has 2 matching occurrences' in warning for warning in part_named(model, 'Root')['warnings'])


def test_each_step_of_a_component_without_bodies_is_named_once():
    design, leaf = assembly_design()
    leaf.bRepBodies = []
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assert [w for w in model['warnings'] if 'Extrude1' in w] == [
        "Info: Block/Extrude1: ExtrudeFeature isn't exported: Block holds no body at the end of the timeline"]
    assert not any('Sketch1' in warning for warning in model['warnings'])


def test_a_step_whose_body_another_component_received_says_so():
    design, leaf = assembly_design()
    leaf.bRepBodies = []
    design.timeline.item(1).entity.bodies = [NS(name='Body1', parentComponent=design.rootComponent)]
    model = extract_design(fakes.fake_app(), design)
    assert [w for w in model['warnings'] if 'Extrude1' in w] == [
        'Block/Extrude1: ExtrudeFeature: it works on a body of another component: Body1; '
        "Block holds no body, so the step isn't exported"]


def test_a_left_out_step_gets_no_note_when_it_is_suppressed_or_named_already():
    design, leaf = assembly_design()
    leaf.bRepBodies = []
    extrude = design.timeline.item(1).entity
    fold = fakes.obj('FoldFeature', parentComponent=leaf)
    design.timeline = fakes.Timeline([design.timeline.item(0), fakes.timeline_object(fold, 'Fold1'),
                                      design.timeline.item(1),
                                      fakes.timeline_object(extrude, 'Extrude2', True)])
    model = extract_design(fakes.fake_app(), design)
    assert [w.split(':')[1].strip() for w in model['warnings'] if "isn't exported" in w] == ['Block/Extrude1']


@pytest.mark.parametrize('case', ['no occurrence', 'refused occurrence'])
def test_each_step_of_a_component_that_is_not_written_is_named(case):
    design, leaf = assembly_design()
    root = design.rootComponent
    if case == 'no occurrence':
        root.occurrences = [occurrence('Other:1', NS(name='Other', entityToken='other', occurrences=[],
                                                     bRepBodies=[]))]
    else:
        root.occurrences = [occurrence('Block:1', leaf)]
        root.occurrences[0].transform2 = NS(asArray=lambda: [2] * 16)
    model = extract_design(fakes.fake_app(), design)
    assert [w for w in model['warnings'] if "isn't exported" in w] == [
        f"Block/{name}: {kind} isn't exported: its component Block isn't written to any part"
        for name, kind in (('Sketch1', 'Sketch'), ('Extrude1', 'ExtrudeFeature'))]


def test_a_body_cut_and_pasted_into_another_component_leaves_one_part_and_is_stored_in_the_other():
    from test_placed_copies import Present, solid
    design, leaf = assembly_design()
    stays, goes = solid('Body1'), solid('Body2', fakes.shift(6))
    sketch, extrude = (design.timeline.item(i) for i in range(2))
    extrude.entity.bodies = [stays]
    second = fakes.obj('ExtrudeFeature', profile=fakes.profile_for(sketch.entity), operation=3, hasTwoExtents=False,
                       extentDefinition=fakes.obj('DistanceExtentDefinition', distance=fakes.param(1.0)),
                       taperAngle=fakes.param(0.0), bodies=[goes], parentComponent=leaf)

    class Manager:
        def createSTEPExportOptions(self, path, component):
            assert component.name == 'Pasted'
            return path

        def execute(self, path):
            with open(path, 'w') as stream:
                stream.write("#1=MANIFOLD_SOLID_BREP('Body2',#2);")
            return True
    pasted = NS(name='Pasted', entityToken='pasted', occurrences=[], parentDesign=NS(exportManager=Manager()))
    cut = fakes.obj('CutPasteBody', parentComponent=pasted, sourceBody=[])
    design.allComponents.append(pasted)
    design.rootComponent.occurrences[1] = occurrence('Pasted:1', pasted)
    design.timeline = fakes.Timeline([sketch, extrude, fakes.timeline_object(second, 'Extrude2'),
                                      fakes.timeline_object(cut, 'CutPasteBody1')])
    leaf.bRepBodies = Present(design, [[], [], [stays], [stays, goes], [stays]])
    pasted.bRepBodies = Present(design, [[], [], [], [], [goes]])

    model = extract_design(fakes.fake_app(), design)
    validate(model)
    block = next(d for d in model['assembly']['documents'].values() if d['source']['document'] == 'Block')
    assert [item['kind'] for item in block['timeline']] == ['sketch', 'extrude', 'extrude', 'remove']
    assert block['timeline'][-1]['bodies'] == ['Body2']
    assert any('component Block gives Body2 to component Pasted' in note for note in block['warnings'])
    part = pasted_part(model)
    assert [item['kind'] for item in part['timeline']] == ['base_step']
    assert [body['name'] for body in part['timeline'][0]['step_bodies']] == ['Body2']
    assert any('component Pasted gets Body2 from another component, as stored geometry' in note
               for note in part['warnings'])


@pytest.mark.parametrize('order', [(0, 1), (1, 0)])
def test_two_linked_designs_with_one_appearance_name_keep_their_own_looks(order):
    """In both orders of reading, with the same ID and name and another color and transparency."""
    host, first, _ = linked_fixture()
    second = box_design()[0].allComponents[0]
    second.name, second.entityToken, second.occurrences = 'Other', 'block', []
    source = fakes.component_document([second], 'other')
    source.rootComponent, source.timeline = second, ReadOnlyTimeline(fakes.Timeline([]))
    leaves = [first, second]
    for leaf, color, transparency in zip(leaves, (RED, BLUE), (0.0, 0.7)):
        look = shade(*color)
        look.id = look.name = 'Paint'
        look.appearanceProperties.append(NS(id='generic_transparency', name='Transparency', value=transparency))
        leaf.bRepBodies[0].appearance = look
    root = host.rootComponent
    root.occurrences = root.allOccurrences = [occurrence(f'{leaves[i].name}:1', leaves[i], 4 * i) for i in order]
    parts = extract_design(fakes.fake_app(), host)['assembly']['documents'].values()
    looks = {part['source']['document']: (part['bodies'][0]['color'], part['bodies'][0].get('opacity', 1))
             for part in parts}
    assert looks == {'Block': (RED, 1), 'Other': (BLUE, pytest.approx(0.3))}


class Refusing(NS):
    """A joint of which Fusion fails to give one value."""
    refused = None

    def __getattribute__(self, name):
        if name != 'refused' and name == object.__getattribute__(self, 'refused'):
            raise RuntimeError(f'2 : InternalValidationError : {name}')
        return super().__getattribute__(name)


def refusing(design, member):
    joints = design.rootComponent.joints
    joints[0] = Refusing(**vars(joints[0]), refused=member)
    return design


@pytest.mark.parametrize('member', ['offsetX', 'offsetY', 'angleX', 'angleY'])
def test_a_joint_is_exported_when_fusion_refuses_its_sideways_values(member):
    joints, notes = exported(refusing(top_joint(NS(jointType=0)), member))
    assert notes == [] and [joint['type'] for joint in joints] == ['rigid']


@pytest.mark.parametrize('member', ['offset', 'angle', 'isFlipped', 'jointMotion'])
def test_a_joint_that_fusion_cannot_state_is_skipped_and_the_export_goes_on(member):
    joints, notes = exported(refusing(top_joint(NS(jointType=0)), member))
    assert joints == [] and len(notes) == 1
    assert notes[0].endswith('; skipped') and 'InternalValidationError' in notes[0]


def test_the_note_of_a_skipped_joint_names_the_sideways_value_that_fusion_refuses():
    joints, notes = exported(refusing(top_joint(turn(bounds()), moved=(.3, 0, 0)), 'angleX'))
    assert joints == []
    assert notes[0].endswith("does not match where the parts stand; Fusion doesn't give its angleX; skipped")


def refused_by_solidcraft(model, name):
    key, = model['assembly']['documents']
    return {**model, 'check': {'fell_back': [{'part': key, 'refused': [{'step': 't2', 'name': name, 'why': 'no'}]}]}}


def test_a_refused_step_of_a_linked_design_is_described_in_its_own_design(monkeypatch):
    from extract import describe, runner
    app, host, leaf, own, _ = openable(monkeypatch)
    model = open_and_extract(app, host)
    step = linked_part(model)['timeline'][-1]['name']
    model = refused_by_solidcraft(model, step)
    describe.learn(model)
    notes, log = [], len(app.log)
    said = runner.reading_steps(app, host, True)(model, notes)
    row, = said['steps']
    assert row['type'] == 'ExtrudeFeature' and 'not described' not in row
    assert [event for event, *_ in app.log[log:]] == ['open', 'close'] and notes == []
    # Without the user's yes, no other design is opened, and the file says what it lacks.
    said = runner.reading_steps(app, host)(model, notes)
    assert (said['steps'], said["steps of linked designs that couldn't be opened for this"]) == ([], 1)
    assert len(app.log) == log + 2


def test_a_linked_design_whose_steps_are_all_editable_is_not_opened_again(monkeypatch):
    from extract import runner
    app, host, leaf, own, _ = openable(monkeypatch)
    model = open_and_extract(app, host)
    log = len(app.log)
    assert runner.reading_steps(app, host, True)(model, []) is None and len(app.log) == log
