"""Measures, on made-up parts in a new unsaved design, what an Offset Face leaves behind.

1. chamfer: a 40 x 30 x 10 mm block with a 2 mm chamfer; its top goes down 5 mm.
2. merge:   an L-shaped pair of heights 20, 10, and 5 mm; the 10 mm top goes up 10 mm.
3. copy:    a pasted body; the top of the copy goes up 2 mm.
For each: the faces just before and just after the step, and the body Fusion names for the picked
face just before it. The result is JSON; no message boxes; the design is closed without saving.
Set OUTPUT to a file path. If the API can't create an Offset Face, "error" says so for each case.
"""
import json
import os
import tempfile
import traceback

import adsk.core
import adsk.fusion

OUTPUT = os.path.join(tempfile.gettempdir(), "offset-face-gone.json")


def real(value):
    return adsk.core.ValueInput.createByReal(value)


def box(root, x0, y0, x1, y1, height, operation):
    sketch = root.sketches.add(root.xYConstructionPlane)
    sketch.sketchCurves.sketchLines.addTwoPointRectangle(
        adsk.core.Point3D.create(x0, y0, 0), adsk.core.Point3D.create(x1, y1, 0))
    made = root.features.extrudeFeatures.addSimple(sketch.profiles.item(0), real(height), operation)
    return made.bodies.item(0)


def flat_at(body, height):
    """The upward flat face at a height in cm."""
    found = [f for f in body.faces if f.geometry.objectType.endswith("::Plane")
             and abs(f.pointOnFace.z - height) < 1e-6 and abs(f.boundingBox.maxPoint.z - f.boundingBox.minPoint.z) < 1e-6]
    if len(found) != 1:
        raise RuntimeError(f"{len(found)} flat faces at that height")
    return found[0]


def faces(root):
    return {body.name: {"count": body.faces.count, "volume_cm3": body.physicalProperties.volume,
                        "faces": sorted([f.geometry.objectType.split("::")[-1], round(f.area, 6),
                                         [round(v, 6) for v in f.centroid.asArray()]] for f in body.faces)}
            for body in root.bRepBodies}


def offset(design, root, face, distance):
    collection = getattr(root.features, "offsetFacesFeatures", None)
    if collection is None or not hasattr(collection, "createInput"):
        raise RuntimeError("the API has no way to create an Offset Face: "
                           + ", ".join(n for n in dir(root.features) if "ffset" in n or "ress" in n))
    say = {"createInput": str(collection.createInput.__doc__)}
    made = collection.add(collection.createInput([face], real(distance)))
    item = made.timelineObject
    item.rollTo(True)
    before = item.entity
    say["before"] = faces(root)
    picked = list(before.inputFaces) if getattr(before, "inputFaces", None) else list(before.faces)
    say["picked"] = [{"body": f.body.name, "area": f.area} for f in picked]
    item.rollTo(False)
    say["after"] = faces(root)
    design.timeline.moveToEnd()
    return say


def chamfer(design, root):
    body = box(root, 0, 0, 4, 3, 1, adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
    edges = adsk.core.ObjectCollection.create()
    for edge in body.edges:
        low, high = edge.boundingBox.minPoint, edge.boundingBox.maxPoint
        if min(low.x, high.x) > 3.999 and min(low.z, high.z) > .999:
            edges.add(edge)
    chamfers = root.features.chamferFeatures
    made = chamfers.createInput2()
    made.chamferEdgeSets.addEqualDistanceChamferEdgeSet(edges, real(.2), False)
    chamfers.add(made)
    return offset(design, root, flat_at(root.bRepBodies.item(0), 1), -.5)


def merge(design, root):
    kinds = adsk.fusion.FeatureOperations
    box(root, 0, 0, 2, 3, 2, kinds.NewBodyFeatureOperation)
    box(root, 2, 0, 4, 1.5, 1, kinds.JoinFeatureOperation)
    box(root, 2, 1.5, 4, 3, .5, kinds.JoinFeatureOperation)
    return offset(design, root, flat_at(root.bRepBodies.item(0), 1), 1)


def copy(design, root):
    body = box(root, 0, 0, 4, 3, 1, adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
    root.features.copyPasteBodies.add(body)
    return offset(design, root, flat_at(root.bRepBodies.item(1), 1), .2)


def run(_context):
    app, result = adsk.core.Application.get(), {}
    for case in (chamfer, merge, copy):
        document = None
        try:
            document = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
            design = adsk.fusion.Design.cast(app.activeProduct)
            design.designType = adsk.fusion.DesignTypes.ParametricDesignType
            result[case.__name__] = case(design, design.rootComponent)
        except Exception:
            result[case.__name__] = {"error": traceback.format_exc()}
        finally:
            if document is not None:
                document.close(False)
    with open(OUTPUT, "w", encoding="utf-8") as stream:
        json.dump(result, stream, indent=1)
