"""Fusion job: what does Fusion still give of a step whose profile or reference is gone?

It opens a new design with made-up parts, deletes what some steps were made from, and reads each of
those steps with the timeline just before it and just after it. It closes the design without saving,
shows no message, and writes the results as JSON to OUTPUT.
"""
import json
import os
import tempfile
import traceback

import adsk.core
import adsk.fusion

OUTPUT = os.path.join(tempfile.gettempdir(), "lost-references.json")
EXTRUDE = ("profile", "operation", "hasTwoExtents", "isSymmetric", "isThinExtrude", "isSolid", "extentOne",
           "startExtent", "taperAngleOne", "participantBodies", "startFaces", "endFaces", "sideFaces", "bodies")
MOVE = ("inputEntities", "definition", "transform", "bodies")


def point(p):
    return [p.x, p.y, p.z]


def shown(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    face = adsk.fusion.BRepFace.cast(value)
    if face:
        return {"type": "BRepFace", "area": face.area, "centroid": point(face.centroid),
                "normal": point(face.geometry.normal) if hasattr(face.geometry, "normal") else None,
                "reversed": face.isParamReversed}
    body = adsk.fusion.BRepBody.cast(value)
    if body:
        return {"type": "BRepBody", "name": body.name, "volume": body.volume}
    matrix = adsk.core.Matrix3D.cast(value)
    if matrix:
        return list(matrix.asArray())
    if hasattr(value, "distance"):
        return {"type": value.objectType, "distance": value.distance.value}
    if hasattr(value, "value"):
        return value.value
    if hasattr(value, "count") and hasattr(value, "item"):
        return [shown(value.item(i)) for i in range(value.count)]
    if isinstance(value, (list, tuple)):
        return [shown(each) for each in value]
    return value.objectType


def read(owner, keys):
    found = {}
    for key in keys:
        try:
            found[key] = shown(getattr(owner, key))
        except Exception as exc:
            found[key] = {"refused": str(exc)}
    return found


def bodies(root):
    return [{"name": b.name, "volume": b.physicalProperties.volume, "center": point(b.physicalProperties.centerOfMass),
             "faces": [shown(f) for f in b.faces]} for b in root.bRepBodies]


def rectangle(sketch, x0, y0, x1, y1):
    make = adsk.core.Point3D.create
    return sketch.sketchCurves.sketchLines.addTwoPointRectangle(make(x0, y0, 0), make(x1, y1, 0))


def extrude(root, profile, distance, operation):
    return root.features.extrudeFeatures.addSimple(profile, adsk.core.ValueInput.createByReal(distance), operation)


def top(feature):
    return max((feature.endFaces.item(i) for i in range(feature.endFaces.count)), key=lambda f: f.centroid.z)


def build(design):
    root, kinds = design.rootComponent, adsk.fusion.FeatureOperations
    sketch = root.sketches.add(root.xYConstructionPlane)
    rectangle(sketch, 0, 0, 40, 30)
    extrude(root, sketch.profiles.item(0), 1, kinds.NewBodyFeatureOperation)
    steps, lose = [], []
    cases = [("join", 1, kinds.JoinFeatureOperation), ("cut", -.5, kinds.CutFeatureOperation),
             ("new", 1, kinds.NewBodyFeatureOperation), ("suppressed", 1, kinds.JoinFeatureOperation)]
    for index, (label, distance, operation) in enumerate(cases):
        # A post whose top face is the profile of the next step. The post is deleted afterwards.
        outline = root.sketches.add(root.xYConstructionPlane)
        rectangle(outline, 2 + index * 9, 2, 6 + index * 9, 6)
        post = extrude(root, outline.profiles.item(0), 3, kinds.JoinFeatureOperation)
        steps.append(("face, " + label, extrude(root, top(post), distance, operation), EXTRUDE))
        lose.append(post)
        # A sketch region that is gone once one of its lines is deleted.
        region = root.sketches.add(root.xYConstructionPlane)
        lines = rectangle(region, 2 + index * 9, 12, 5 + index * 9, 15)
        steps.append(("region, " + label, extrude(root, region.profiles.item(0), .5 if label == "cut" else 2, operation),
                      EXTRUDE))
        lose.append(lines.item(0))
    return steps, lose


def add_move(root, steps, lose):
    kinds = adsk.fusion.FeatureOperations
    sketch = root.sketches.add(root.xYConstructionPlane)
    rectangle(sketch, 60, 0, 63, 2)
    block = extrude(root, sketch.profiles.item(0), 1, kinds.NewBodyFeatureOperation)
    guide = root.sketches.add(root.xYConstructionPlane)
    make = adsk.core.Point3D.create
    line = guide.sketchCurves.sketchLines.addByTwoPoints(make(60, 10, 0), make(65, 10, 0))
    picked = adsk.core.ObjectCollection.create()
    picked.add(block.bodies.item(0))
    given = root.features.moveFeatures.createInput2(picked)
    given.defineAsTranslateAlongEntity(line, adsk.core.ValueInput.createByReal(4))
    steps.append(("move along a line", root.features.moveFeatures.add(given), MOVE))
    lose.append(line)


def run(context):
    result, document = {"steps": []}, None
    try:
        app = adsk.core.Application.get()
        result["version"] = app.version
        document = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
        design = adsk.fusion.Design.cast(app.activeProduct)
        design.designType = adsk.fusion.DesignTypes.ParametricDesignType
        root = design.rootComponent
        steps, lose = build(design)
        try:
            add_move(root, steps, lose)
        except Exception:
            result["move"] = traceback.format_exc()
        names = []
        for number, (label, feature, keys) in enumerate(steps):
            feature.name = f"Case{number}"
            names.append((feature.name, label, keys))
        for thing in lose:
            thing.deleteMe()
        timeline = design.timeline
        design.computeAll()
        places = {timeline.item(i).name: i for i in range(timeline.count)}
        for name, label, keys in names:
            row = {"case": label}
            result["steps"].append(row)
            if name not in places:
                row["gone"] = True
                continue
            item = timeline.item(places[name])
            if "suppressed" in label:
                item.isSuppressed = True
            row["health"], row["message"] = item.healthState, item.errorOrWarningMessage
            row["at the end"] = read(item.entity, keys)
            for when, before in (("just before", True), ("just after", False)):
                try:
                    item.rollTo(before)
                    row[when] = {"health": item.healthState, "reads": read(item.entity, keys), "bodies": bodies(root)}
                except Exception as exc:
                    row[when] = {"refused": str(exc)}
            timeline.moveToEnd()
    except Exception:
        result["error"] = traceback.format_exc()
    finally:
        if document is not None:
            document.close(False)
        with open(OUTPUT, "w", encoding="utf-8") as stream:
            json.dump(result, stream, indent=1)
