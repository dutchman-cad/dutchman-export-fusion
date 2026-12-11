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
    a = extract_design(fakes.fake_app(), design)['assembly']
    assert any('Block:1' in r for r in a['refusals'])
    assert any('Hinge' in r and 'limits and offsets' in r for r in a['refusals'])
    assert sum('Pin origin' in r for r in a['refusals']) == 1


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
    motion = NS(jointType=kind, **{key: bounds for key in (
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
    row = extract_joint(joint, as_built)
    assert row['type'] == TYPES[kind]
    assert row['a']['occurrence'] == 'Block:1'
    assert row['a']['z'] == [0, 0, 1]
    if not as_built:
        assert row['offset'] == 2
        assert row['angle'] == pytest.approx(0.5*180/3.141592653589793)
    setattr(design.rootComponent, 'asBuiltJoints' if as_built else 'joints', [joint])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assert model['assembly']['refusals'] == []
    assert model['assembly']['joints'] == [row]


def test_joint_one_sided_limit_refuses():
    from extract.joints import limit
    with pytest.raises(ValueError, match='one-sided'):
        limit(NS(isMinimumValueEnabled=True, isMaximumValueEnabled=False), 10)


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
