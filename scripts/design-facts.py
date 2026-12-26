"""Fusion script: make disposable designs and collect open assembly and design facts.

Set OUTPUT to an existing folder, then run in Fusion. No existing design is read.
Lengths are cm, angles radians, and physical units are recorded without conversion.
All creation calls and property names are hypotheses until this runs in Fusion.
Errors are evidence of unavailable facts, never evidence that an assumption is right.
Only synthetic geometry is used: at most 60 bodies, one unsaved document at a time.
The JSON is checkpointed before and after each case; the text ends with the assumption table.
"""
import gc
import json
import math
import os
import struct
import traceback
import zlib

import adsk.core
import adsk.fusion

OUTPUT = ""  # existing absolute folder; the only output location
JOINT_CASES = ("hinge-x-offset", "hinge-tilted", "hinge-flipped-origin", "slider-x-angle",
               "pin-slot-x", "pin-slot-y", "ball-limit-turned", "planar-primary-y", "locked",
               "failed", "link-90-30", "link-reversed", "nested-twice-turned")
DATA_CASES = ("part-material", "parameters", "construction", "groups", "views", "selection",
              "configurations", "images")
RUN = JOINT_CASES + DATA_CASES
# These are source-code claims, not confirmations from the Fusion runtime.
ASSUMPTIONS = (
    ("addin/extract/joints.py:origin", "Origins and axes can be placed in design space"),
    ("addin/extract/joints.py:frame_axes", "Motion direction members select the joint frame axes"),
    ("addin/extract/joints.py:values_after", "Motion value names and their units match the joint type"),
    ("addin/extract/joints.py:limit", "Minimum, maximum, and rest flags describe independent limits"),
    ("addin/extract/joints.py:health", "healthState and errorOrWarningMessage describe joint health"),
    ("addin/extract/joints.py:is_locked", "isLocked states whether a joint is locked"),
    ("addin/extract/joints.py:check_flipped_origin", "Flipped origins may reverse positive motion"),
    ("addin/extract/joints.py:stated_directions", "Direction vectors need a confirmed coordinate space"),
    ("addin/extract/joints.py:read_joint", "Occurrence two is fixed and occurrence one moves"),
    ("addin/extract/joints.py:rebase", "As-built limits are relative to the current motion value"),
    ("addin/extract/joints.py:set_axes", "Nested joint axes need occurrence transforms"),
)
NESTED = ("jointMotion", "geometry", "geometryOrOriginOne", "geometryOrOriginTwo",
          "rotationLimits", "slideLimits", "primarySlideLimits", "secondarySlideLimits",
          "rollLimits", "pitchLimits", "yawLimits", "timelineObject")


def error(exc):
    return {"error": type(exc).__name__ + ": " + str(exc)}


def plain(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "asArray"):
        return plain(value.asArray())
    if isinstance(value, (list, tuple)):  # a transform comes as a tuple
        return [plain(item) for item in value]
    name = getattr(value, "name", None)
    return {"type": type(value).__name__, "name": name if isinstance(name, str) else None}


def read(fn):
    try:
        return plain(fn())
    except Exception as exc:
        return error(exc)


def members(obj, depth=0):
    """Every public member has a value, a method marker, or its own error."""
    result = {}
    for name in dir(obj):
        if name.startswith("_") or name in ("this", "thisown"):
            continue
        try:
            value = getattr(obj, name)
            result[name] = ({"method": True} if callable(value) else
                            members(value, depth + 1) if value is not None and name in NESTED and depth < 3
                            else plain(value))
        except Exception as exc:
            result[name] = error(exc)
    return result


def each(collection):
    return [collection.item(i) for i in range(collection.count)]


def put(owner, name, value):
    """Set a member that exists. A wrong name would only make a new Python attribute, without an error."""
    if not hasattr(type(owner), name):
        raise AttributeError(type(owner).__name__ + " has no " + name)
    setattr(owner, name, value)


def point(x=0, y=0, z=0):
    return adsk.core.Point3D.create(x, y, z)


def val(number):
    return adsk.core.ValueInput.createByReal(number)


class Case:
    def __init__(self, document, result):
        self.design = adsk.fusion.Design.cast(document.products.itemByProductType("DesignProductType"))
        self.root = self.design.rootComponent
        self.result = result

    def attempt(self, name, fn):
        try:
            obj = fn()
            self.result[name] = {"state": "read", "value": plain(obj)}
            return obj
        except Exception as exc:
            self.result[name] = {"state": "not made", **error(exc)}
            return None

    def snapshot(self, name, obj):
        self.result[name] = members(obj)
        # Missing assumed members must be visible too, even when absent from dir().
        expected = {
            "joint": ("geometryOrOriginOne", "geometryOrOriginTwo", "occurrenceOne", "occurrenceTwo",
                      "healthState", "errorOrWarningMessage", "jointMotion"),
            "physical-properties": ("mass", "volume", "density"),
        }.get(name, ())
        for member in expected:
            if member not in self.result[name]:
                self.result[name][member] = read(lambda member=member: getattr(obj, member))
        if name == "joint":
            for member in ("geometryOrOriginOne", "geometryOrOriginTwo"):
                try:
                    origin = getattr(obj, member)
                    self.result[name][member] = members(origin)
                    if hasattr(origin, "geometry"):
                        self.result[name][member]["geometry"] = members(origin.geometry)
                except Exception as exc:
                    self.result[name][member] = error(exc)

    def block(self, owner, cylinder=False):
        sketch = owner.sketches.add(owner.xYConstructionPlane)
        if cylinder:
            sketch.sketchCurves.sketchCircles.addByCenterRadius(point(), 1)
        else:
            sketch.sketchCurves.sketchLines.addTwoPointRectangle(point(), point(2, 2))
        body = owner.features.extrudeFeatures.addSimple(
            sketch.profiles.item(0), val(2), adsk.fusion.FeatureOperations.NewBodyFeatureOperation).bodies.item(0)
        return body

    def occurrence(self, owner, x=0):
        matrix = adsk.core.Matrix3D.create()
        matrix.translation = adsk.core.Vector3D.create(x, 0, 0)
        return owner.occurrences.addNewComponent(matrix)

    def free(self, name, moving, standing):
        """A new component is held in its parent, and two held parts leave a joint nothing to move."""
        for part, held in ((moving, False), (standing, True)):
            self.result[name + "-held-before-" + part.name] = read(lambda: part.isGroundToParent)
            self.attempt(name + "-hold-" + part.name, lambda: setattr(part, "isGroundToParent", held))

    def joint(self, owner, a, b, kind="revolute", axis="XAxisJointDirection", second=None):
        # Geometry is deliberately simple; record every refusal rather than substituting a different joint.
        geometry = adsk.fusion.JointGeometry
        one = geometry.createByPoint(a.component.originConstructionPoint.createForAssemblyContext(a))
        two = second or geometry.createByPoint(b.component.originConstructionPoint.createForAssemblyContext(b))
        made = owner.joints.createInput(one, two)
        direction = getattr(adsk.fusion.JointDirections, axis)
        if kind == "revolute":
            made.setAsRevoluteJointMotion(direction)
        elif kind == "slider":
            made.setAsSliderJointMotion(direction)
        elif kind == "pin":
            made.setAsPinSlotJointMotion(adsk.fusion.JointDirections.ZAxisJointDirection, direction)
        elif kind == "planar":
            made.setAsPlanarJointMotion(adsk.fusion.JointDirections.ZAxisJointDirection)
        else:
            made.setAsBallJointMotion(adsk.fusion.JointDirections.ZAxisJointDirection, direction)
        return owner.joints.add(made)

    def motion(self, joint, occurrences):
        self.snapshot("joint", joint)
        for index, occurrence in enumerate(occurrences):
            self.result["occurrence-" + str(index)] = {
                "transform": read(lambda: occurrence.transform.asArray()),
                "transform2": read(lambda: occurrence.transform2.asArray())}
        try:
            motion = joint.jointMotion
        except Exception as exc:  # a joint that went with its part
            self.result["positive-motion"] = error(exc)
            return
        trials = {}
        for name in ("rotationValue", "slideValue", "primarySlideValue", "secondarySlideValue",
                     "rollValue", "pitchValue", "yawValue"):
            trial = {}
            trials[name] = trial
            try:
                original = getattr(motion, name)
                trial["original"] = plain(original)
                trial["before"] = [read(lambda o=o: o.transform2.asArray()) for o in occurrences]
                try:
                    # No computeAll before the reading: it takes the parts back to where the joint put them.
                    setattr(motion, name, original + (0.1 if "slide" in name.lower() else math.pi / 6))
                    trial["value"] = read(lambda: getattr(motion, name))
                    trial["after"] = [read(lambda o=o: o.transform2.asArray()) for o in occurrences]
                finally:
                    setattr(motion, name, original)
                    trial["restored"] = [read(lambda o=o: o.transform2.asArray()) for o in occurrences]
            except Exception as exc:
                trial.update(error(exc))
        self.result["positive-motion"] = trials


def joint_case(c, name):
    owner = c.root
    if name == "nested-twice-turned":
        parent = c.occurrence(owner)
        owner = parent.component
    a, b = c.occurrence(owner), c.occurrence(owner, 4)
    c.block(a.component)
    c.block(b.component, True)
    c.free("parts", a, b)  # Fusion moves the first part of a joint
    kind = "slider" if name.startswith("slider") else "pin" if name.startswith("pin") else (
        "ball" if name.startswith("ball") else "planar" if name.startswith("planar") else "revolute")
    axis = "YAxisJointDirection" if name in ("pin-slot-y", "planar-primary-y") else "XAxisJointDirection"
    second = None
    if name in ("hinge-flipped-origin", "hinge-tilted"):
        # Made before the joint: Fusion doesn't let a finished joint change its origins in place.
        def origin():
            geometry = adsk.fusion.JointGeometry.createByPoint(
                b.component.originConstructionPoint.createForAssemblyContext(b))
            made = owner.jointOrigins.createInput(geometry)
            if name == "hinge-flipped-origin":
                put(made, "isFlipped", True)
            else:
                put(made, "angle", val(math.pi / 6))
            return owner.jointOrigins.add(made)
        second = c.attempt("origin", origin)
        if second is None:
            raise ValueError("The joint origin wasn't made, so the joint would show nothing about it")
    joint = c.joint(owner, a, b, kind, axis, second)
    if name == "planar-primary-y":
        c.attempt("primary-y", lambda: setattr(
            joint.jointMotion, "primarySlideDirection", adsk.fusion.JointDirections.YAxisJointDirection))  # may be read-only
    if name == "hinge-x-offset":
        c.attempt("offset", lambda: setattr(joint.offset, "expression", "1 cm"))
    if name == "slider-x-angle":
        c.attempt("angle", lambda: setattr(joint.angle, "expression", "30 deg"))
    if name == "locked":
        c.attempt("lock", lambda: setattr(joint, "isLocked", True))
    if name == "failed":
        c.attempt("invalidate-reference", lambda: b.deleteMe())
        c.result["failure-note"] = "Deletion may remove the joint instead of leaving a failed joint; inspect health."
    if name == "ball-limit-turned":
        def limit():
            limits = joint.jointMotion.rollLimits
            limits.isMaximumValueEnabled = True
            limits.maximumValue = math.pi / 3
            joint.jointMotion.rollValue = math.pi / 6
        c.attempt("ball-limit", limit)
    if name.startswith("link"):
        third = c.occurrence(owner, 8)
        c.block(third.component)
        c.free("third", third, b)
        other = c.joint(owner, third, b)
        def link():
            made = owner.motionLinks.createInput(joint, other)
            made.valueOne = val(math.pi / 2)
            made.valueTwo = val(math.pi / 6)
            put(made, "isReversed", name.endswith("reversed"))
            return owner.motionLinks.add(made)
        linked = c.attempt("link", link)
        if linked is not None:
            c.snapshot("link-members", linked)
            for member in ("motionOne", "motionTwo", "valueOne", "valueTwo", "isReversed"):
                c.result["link-" + member] = read(lambda member=member: getattr(linked, member))
    if name == "nested-twice-turned":
        matrix = adsk.core.Matrix3D.create()
        matrix.setToRotation(math.pi / 2, adsk.core.Vector3D.create(0, 0, 1), point())
        matrix.translation = adsk.core.Vector3D.create(10, 0, 0)
        c.root.occurrences.addExistingComponent(owner, matrix)
        c.result["all-occurrences"] = [members(o) for o in each(c.root.allOccurrences)]
    for member in ("geometryOrOriginOne", "geometryOrOriginTwo"):
        try:
            origin = getattr(joint, member)
            c.snapshot(member, origin)
            c.result[member + "-geometry"] = {
                field: read(lambda field=field: getattr(origin.geometry, field))
                for field in ("origin", "primaryAxisVector", "secondaryAxisVector", "thirdAxisVector")}
        except Exception as exc:
            c.result[member] = error(exc)
    c.motion(joint, (a, b, third) if name.startswith("link") else (a, b))


def data_case(c, name):
    r, d = c.root, c.design
    if name == "part-material":
        b = c.block(r)
        def steel():
            app = adsk.core.Application.get()
            for library in each(app.materialLibraries):
                for material in each(library.materials):
                    if material.name.lower() == "steel":
                        b.material = material
                        return material
            raise ValueError("No material named Steel in available libraries; density is not confirmed")
        c.attempt("steel", steel)
        for member in ("name", "partNumber", "description"):
            c.result[member] = read(lambda member=member: getattr(r, member))
        c.snapshot("material", b.material)
        c.snapshot("physical-properties", b.physicalProperties)
        c.result["density-units"] = "Assumed g/cm3; compare steel with 0.00785, not confirmed by property names"
    elif name == "parameters":
        q = d.userParameters.add("length", val(2), "cm", "synthetic favorite")
        c.attempt("favorite", lambda: setattr(q, "isFavorite", True))
        c.attempt("text", lambda: d.userParameters.add("label", adsk.core.ValueInput.createByString("'sample'"), "text", "synthetic text"))
        for q in each(d.userParameters):
            c.snapshot(q.name, q)
    elif name == "construction":
        def plane():
            made = r.constructionPlanes.createInput()
            made.setByOffset(r.xYConstructionPlane, val(2))
            return r.constructionPlanes.add(made)
        c.attempt("offset-plane", plane)
        def axis():
            made = r.constructionAxes.createInput()
            made.setByTwoPlanes(r.xYConstructionPlane, r.xZConstructionPlane)
            return r.constructionAxes.add(made)
        c.attempt("axis", axis)
        def location():
            made = r.constructionPoints.createInput()
            sketch = r.sketches.add(r.xYConstructionPlane)
            made.setByPoint(sketch.sketchPoints.add(point(1, 2)))
            return r.constructionPoints.add(made)
        c.attempt("point", location)
        for collection in ("constructionPlanes", "constructionAxes", "constructionPoints"):
            for i, obj in enumerate(each(getattr(r, collection))):
                c.snapshot(collection + str(i), obj)
                try:
                    c.snapshot(collection + str(i) + "-definition", obj.definition)
                except Exception as exc:
                    c.result[collection + str(i) + "-definition"] = error(exc)
        for member in ("isConstructionFolderLightBulbOn", "isBodiesFolderLightBulbOn", "xYConstructionPlane", "xZConstructionPlane"):
            c.result[member] = read(lambda member=member: getattr(r, member))
    elif name == "groups":
        c.block(r)
        c.block(r, True)
        t = d.timeline
        c.attempt("inner", lambda: t.timelineGroups.add(0, 1))
        c.attempt("outer", lambda: t.timelineGroups.add(0, t.count - 1))
        for i, item in enumerate(each(t)):
            c.snapshot("timeline-" + str(i), item)
        for i, group in enumerate(each(t.timelineGroups)):
            c.snapshot("group-" + str(i), group)
            c.result["group-items-" + str(i)] = [read(lambda x=x: x.name) for x in each(group)]
    elif name == "views":
        c.block(r)
        c.result["units"] = read(lambda: d.unitsManager.defaultLengthUnits)
        viewport = adsk.core.Application.get().activeViewport
        for name_, camera_type in (("perspective", "PerspectiveCameraType"), ("parallel", "OrthographicCameraType")):
            def view():
                camera = viewport.camera
                camera.cameraType = getattr(adsk.core.CameraTypes, camera_type)
                viewport.camera = camera
                return d.namedViews.add(viewport.camera, name_)
            c.attempt(name_, view)
        for i, view in enumerate(each(d.namedViews)):
            c.snapshot("view-" + str(i), view)
            c.snapshot("camera-" + str(i), view.camera)
        c.result["viewport"] = {n: read(lambda n=n: getattr(viewport, n)) for n in ("width", "height")}
        c.result["angle-meaning"] = "not shown: camera fields alone do not prove vertical field of view or zoom semantics"
    elif name == "selection":
        o = c.occurrence(r, 10)
        b = c.block(o.component)
        face = b.faces.item(0).createForAssemblyContext(o)
        c.attempt("set", lambda: d.selectionSets.add([face], "one face"))
        c.result["native-point"] = read(lambda: b.faces.item(0).pointOnFace.asArray())
        c.result["proxy-point"] = read(lambda: face.pointOnFace.asArray())
        for s in each(d.selectionSets):
            c.snapshot("selection-set", s)
            for i, entity in enumerate(s.entities):
                c.snapshot("entity-" + str(i), entity)
    elif name == "configurations":
        c.block(r)
        c.attempt("configure", lambda: d.configurationTopTable.rows.add("second"))
        c.result["configured"] = read(lambda: d.isConfiguredDesign)
        c.result["rows"] = read(lambda: [x.name for x in each(d.configurationTopTable.rows)])
        c.result["active-row"] = read(lambda: d.configurationTopTable.activeRow.name)
    elif name == "images":
        c.block(r)
        # A generated picture avoids any private or externally sourced one.
        image = os.path.join(OUTPUT, "design-facts-image.png")
        with open(image, "wb") as out:
            out.write(png())
        for collection in ("canvases", "decals"):
            def create():
                items = getattr(r, collection)
                face = r.bRepBodies.item(0).faces.item(0)
                made = (items.createInput(image, face) if collection == "canvases"
                        else items.createInput(image, [face], face.pointOnFace))
                return items.add(made)
            c.attempt("create-" + collection, create)
            def inspect():
                return [members(x) for x in each(getattr(r, collection))]
            c.attempt("read-" + collection, inspect)


def png():
    """A picture of two by two pixels: red, green, blue, and white."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"\0" + bytes((255, 0, 0, 0, 255, 0)) + b"\0" + bytes((0, 0, 255, 255, 255, 255))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def run_case(app, name):
    result, document, case = {}, None, None
    closed = True
    try:
        document = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
        case = Case(document, result)
        if name in JOINT_CASES:
            joint_case(case, name)
        elif name in DATA_CASES:
            data_case(case, name)
        else:
            raise ValueError("Unknown case: " + name)
        result["state"] = "read"
    except Exception:
        result.update(state="not made", why=traceback.format_exc())
    finally:
        if case is not None:
            case.design = case.root = None
        case = None
        gc.collect()
        if document is not None:
            try:
                closed = document.close(False) is not False
            except Exception as exc:
                result["close"] = error(exc)
                closed = False
        document = None
    return result, closed


def write(result):
    text = json.dumps(result, indent=2, default=repr)  # first, so that a refused value leaves the file whole
    with open(os.path.join(OUTPUT, "design-facts.json"), "w", encoding="utf-8") as out:
        out.write(text)
    with open(os.path.join(OUTPUT, "design-facts.txt"), "w", encoding="utf-8") as out:
        out.write("Synthetic Fusion design facts. See JSON for each member and error.\n")
        out.write("Source: runtime observations only; API names and units were assumed before this run.\n")
        for name, case in result["cases"].items():
            out.write(name + ": " + case["state"] + "\n")
            if "why" in case:
                out.write(case["why"] + "\n")
        out.write("\nSource assumption | Claim | Verdict\n")
        for source, claim in ASSUMPTIONS:
            out.write(source + " | " + claim + " | not shown\n")


def run(_context):
    app = adsk.core.Application.get()
    if not os.path.isabs(OUTPUT) or not os.path.isdir(OUTPUT):
        app.log("design-facts: set OUTPUT to an existing absolute folder")
        return
    result = {"fusion": app.version, "cases": {}, "evidence": "Runtime readings; no exporter behavior is certified"}
    for name in RUN:
        result["cases"][name] = {"state": "running"}
        write(result)
        result["cases"][name], closed = run_case(app, name)
        write(result)
        if not closed:
            app.log("design-facts: document did not close; stopping to keep one document at a time")
            break
