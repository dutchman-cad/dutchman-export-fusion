"""Fusion script: what does Fusion say about the path patterns and mirrors of the active design?

Run it from Fusion's Scripts and Add-Ins dialog with a small made-up test design open. It only reads:
it moves no timeline marker, opens no dialog, and saves nothing. The numbers go to the Text Commands
window, without any names. Lengths are in cm.

It settles these assumptions of addin/extract/path_patterns.py and mirror_proof.py:
- startPoint is a part of the path's length, from 0 to 1, and from which end it counts.
- Where a whole circle starts as a path, and whether curve pieces are listed end to end.
- Whether an extent covers both sides of a symmetric pattern, and the whole of a closed path.
- Whether the transform and the faces of an instance show where it is when it turns with the path.
- Whether the quantity counts suppressed copies, and what a suppressed instance still shows.
- What a mirror of faces, or of bodies with features, leaves behind.
"""
import traceback

import adsk.core
import adsk.fusion

VALUES = ("startPoint", "distance", "quantity", "patternDistanceType", "isSymmetric", "isFlipDirection",
          "isOrientationAlongPath")


def spot(point):
    return [round(v, 6) for v in (point.x, point.y, point.z)]


def each(collection):
    if hasattr(collection, "item"):
        return [collection.item(i) for i in range(collection.count)]
    return list(collection or [])


def tell(log, what, read):
    try:
        log(f"  {what}: {read()}")
    except Exception as problem:
        log(f"  {what}: can't be read ({problem})")


def plain(value):
    return getattr(value, "value", value)


def kind(entity):
    return entity.objectType.split("::")[-1]


def curve(entity):
    shape = entity.geometry if kind(entity) == "BRepEdge" else entity.worldGeometry
    _, start, end = shape.evaluator.getEndPoints()
    _, low, high = shape.evaluator.getParameterExtents()
    _, length = shape.evaluator.getLengthAtParameter(low, high)
    return kind(shape), spot(start), spot(end), round(length, 6)


def faces(entity):
    return [(kind(f.geometry), round(f.area, 6), spot(f.centroid)) for f in each(entity.faces)]


def run(context):
    app = adsk.core.Application.get()
    log = app.log
    try:
        design = adsk.fusion.Design.cast(app.activeProduct)
        for component in each(design.allComponents):
            for number, step in enumerate(each(component.features.pathPatternFeatures), 1):
                log(f"path pattern {number}")
                for key in VALUES:
                    tell(log, key, lambda: plain(getattr(step, key)))
                tell(log, "suppressed ids", lambda: [str(i) for i in each(step.suppressedElementsIds)])
                for piece in each(step.path):
                    tell(log, "piece", lambda: (curve(piece.entity), piece.isOpposedToEntity))
                for entity in each(step.inputEntities):
                    tell(log, "seed faces", lambda: faces(entity))
                for element in each(step.patternElements):
                    tell(log, "instance suppressed", lambda: element.isSuppressed)
                    tell(log, "instance", lambda: [round(v, 6) for v in element.transform.asArray()])
                    tell(log, "instance faces", lambda: faces(element))
            for number, step in enumerate(each(component.features.mirrorFeatures), 1):
                log(f"mirror {number}")
                tell(log, "isCombine", lambda: step.isCombine)
                tell(log, "inputs", lambda: [kind(entity) for entity in each(step.inputEntities)])
            for number, body in enumerate(each(component.bRepBodies), 1):
                tell(log, f"body {number}", lambda: (round(body.volume, 6), faces(body)))
    except Exception:
        log(traceback.format_exc())
