"""What does RigidGroup.occurrences list? Run as a Fusion script. It makes a new unsaved design with
made-up parts, closes it without saving, shows no message box, and writes rigid-group-members.json
into the system's temporary folder."""
import json
import os
import tempfile
import traceback

import adsk.core
import adsk.fusion


def chain(occurrence):
    names = []
    while occurrence:
        names.insert(0, occurrence.name)
        occurrence = occurrence.assemblyContext
    return names


def listed(group):
    return dict(name=group.name, owner=group.parentComponent.name, context=chain(group.assemblyContext),
                suppressed=group.isSuppressed,
                members=[chain(group.occurrences.item(i)) for i in range(group.occurrences.count)])


def attempt(result, key, action):
    try:
        result[key] = action()
    except Exception as exc:
        result[key] = dict(error=str(exc))


def run(_context):
    app = adsk.core.Application.get()
    result, document = {}, None
    try:
        document = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
        design = adsk.fusion.Design.cast(app.activeProduct)
        design.designType = adsk.fusion.DesignTypes.ParametricDesignType
        root = design.rootComponent

        def placed(x):
            matrix = adsk.core.Matrix3D.create()
            matrix.translation = adsk.core.Vector3D.create(x, 0, 0)
            return matrix

        def box(parent, name, x):
            occurrence = parent.occurrences.addNewComponent(placed(x))
            component = occurrence.component
            component.name = name
            sketch = component.sketches.add(component.xYConstructionPlane)
            point = adsk.core.Point3D.create
            sketch.sketchCurves.sketchLines.addTwoPointRectangle(point(0, 0, 0), point(1, 1, 0))
            component.features.extrudeFeatures.addSimple(
                sketch.profiles.item(0), adsk.core.ValueInput.createByReal(1),
                adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
            return occurrence

        def group(owner, members, children, name):
            chosen = adsk.core.ObjectCollection.create()
            for member in members:
                chosen.add(member)
            made = owner.rigidGroups.add(chosen, children)
            made.name = name
            return listed(made)

        single = box(root, 'Single', 0)
        outer = root.occurrences.addNewComponent(placed(5))
        outer.component.name = 'Outer'
        inner = [box(outer.component, name, x) for name, x in (('InnerA', 0), ('InnerB', 2))]
        second = root.occurrences.addExistingComponent(outer.component, placed(15))
        result['version'] = app.version
        # 1. Are a subassembly's parts listed with it?
        attempt(result, 'without_children', lambda: group(root, [single, outer], False, 'WithoutChildren'))
        attempt(result, 'with_children', lambda: group(root, [single, second], True, 'WithChildren'))
        # 2. How are the members of a group inside a component that stands twice named?
        attempt(result, 'inside', lambda: group(outer.component, inner, False, 'Inside'))
        attempt(result, 'inside_again', lambda: [listed(outer.component.rigidGroups.item(i))
                                                 for i in range(outer.component.rigidGroups.count)])
        attempt(result, 'all_from_root', lambda: [listed(g) for g in root.allRigidGroups])

        def from_timeline():
            found = []
            for i in range(design.timeline.count):
                group_ = adsk.fusion.RigidGroup.cast(design.timeline.item(i).entity)
                if group_:
                    found.append(listed(group_))
            return found
        attempt(result, 'from_timeline', from_timeline)
    except Exception:
        result['error'] = traceback.format_exc()
    finally:
        if document:
            document.close(False)
        with open(os.path.join(tempfile.gettempdir(), 'rigid-group-members.json'), 'w') as out:
            json.dump(result, out, indent=1)
