"""Fusion probe: what can be read of a pattern just before and just after it?

Run it from Fusion's Scripts and Add-Ins dialog, after setting OUTPUT below. It opens a new, empty
design, builds one case of each kind there, and writes what each step gives with the timeline just
before it, just after it, and at the end. Cases that this Fusion can't build are listed with its error.

It never saves the design or touches another one, and it writes one file, below OUTPUT.
"""
import os
import traceback

import adsk.core
import adsk.fusion

OUTPUT = ""  # an existing, empty folder; the report is written there

PLATE = (24.0, 16.0, 1.0)  # cm
GAP = 30.0                 # cm between the plates of two cases
TURN = 6.283185307179586

DIRECTION = ("directionOneEntity", "directionTwoEntity", "directionOne", "directionTwo", "axis")
VALUES = ("patternDistanceType", "quantityOne", "distanceOne", "isSymmetricInDirectionOne", "quantityTwo", "distanceTwo",
          "isSymmetricInDirectionTwo", "quantity", "totalAngle", "isSymmetric", "suppressedElementsIds")
EXTRUDE = ("hasTwoExtents", "extentType", "extentDefinition", "extentOne", "extentTwo", "isSymmetric",
           "symmetricExtent", "startExtent", "participantBodies", "taperAngleOne")
SHAPE = ("geometry", "worldGeometry")
VECTORS = ("origin", "direction", "axis", "normal", "startPoint", "endPoint", "center")


def value(number):
    return adsk.core.ValueInput.createByReal(number)


def group(*members):
    found = adsk.core.ObjectCollection.create()
    for member in members:
        found.add(member)
    return found


def kind(thing):
    return str(getattr(thing, "objectType", type(thing).__name__)).split("::")[-1]


def show(thing):
    """A value on one line: a number, a point, a parameter, or an entity with its shape."""
    if thing is None or isinstance(thing, (bool, int, float, str, tuple, list)):
        return repr(thing)
    if all(hasattr(thing, key) for key in ("x", "y", "z")):
        return f"({thing.x:.9g}, {thing.y:.9g}, {thing.z:.9g})"
    text = kind(thing)
    if hasattr(thing, "value"):
        text += f" {thing.value!r}"
    for key in ("distance", "isFullLength"):
        if hasattr(thing, key):
            text += f" {key}={show(getattr(thing, key))}"
    for key in SHAPE:
        shape = getattr(thing, key, None)
        if shape is not None:
            text += f" {key}={kind(shape)}[" + ", ".join(
                f"{name}={show(getattr(shape, name))}" for name in VECTORS if hasattr(shape, name)) + "]"
    return text


def tell(say, owner, name, read=show):
    try:
        if not hasattr(owner, name):
            say(f"    {name}: no such property")
            return
        say(f"    {name}: " + read(getattr(owner, name)))
    except Exception as exc:
        say(f"    {name}: raises {type(exc).__name__}: {exc}")


def many(collection):
    if collection is None:
        return "None"
    count = collection.count if hasattr(collection, "count") else len(collection)
    pick = collection.item if hasattr(collection, "item") else collection.__getitem__
    return f"{count}" + "".join(f"\n      {i}: {show(pick(i))}" for i in range(min(count, 12)))


def elements(found):
    """Each element's place, its faces, and whether it is suppressed. The first should be the seed."""
    lines = [str(found.count)]
    for i in range(min(found.count, 12)):
        element = found.item(i)
        parts = [f"suppressed={element.isSuppressed}"]
        try:
            move = element.transform
            parts.append("transform=" + str([[round(move.getCell(r, c), 9) for c in range(4)] for r in range(3)]))
        except Exception as exc:
            parts.append(f"transform raises {exc}")
        try:
            faces = element.faces
            parts.append(f"{faces.count} faces" + "".join(
                f"; {kind(faces.item(k).geometry)} {faces.item(k).area:.9g} {show(faces.item(k).centroid)}"
                for k in range(min(faces.count, 6))))
        except Exception as exc:
            parts.append(f"faces raises {exc}")
        lines.append(f"      {i}: " + "; ".join(parts))
    return "\n".join(lines)


def describe(feature, say):
    if kind(feature) == "ExtrudeFeature":
        for name in EXTRUDE:
            tell(say, feature, name)
        tell(say, feature, "faces", many)
        return
    for name in DIRECTION + VALUES:
        tell(say, feature, name)
    tell(say, feature, "inputEntities", many)
    tell(say, feature, "patternElements", elements)
    tell(say, feature, "faces", many)


class Case:
    """A plate of its own with a hole and a round boss, to pick edges, faces, and features from."""

    def __init__(self, root, index):
        self.features, self.root = root.features, root
        self.y = index * GAP
        operations = adsk.fusion.FeatureOperations
        width, depth, height = PLATE
        self.plate = self.extrude(self.rectangle(0, 0, width, depth), height, operations.NewBodyFeatureOperation)
        self.body = self.plate.bodies.item(0)
        self.hole = self.extrude(self.circle(11, 7, 0.5), height, operations.CutFeatureOperation, self.body)
        self.boss = self.extrude(self.circle(12, 4, 0.5), 2 * height, operations.JoinFeatureOperation, self.body)

    def point(self, x, y):
        return adsk.core.Point3D.create(x, self.y + y, 0)

    def rectangle(self, x0, y0, x1, y1):
        sketch = self.root.sketches.add(self.root.xYConstructionPlane)
        sketch.sketchCurves.sketchLines.addTwoPointRectangle(self.point(x0, y0), self.point(x1, y1))
        return sketch.profiles.item(0)

    def circle(self, x, y, radius):
        sketch = self.root.sketches.add(self.root.xYConstructionPlane)
        sketch.sketchCurves.sketchCircles.addByCenterRadius(self.point(x, y), radius)
        return sketch.profiles.item(0)

    def extrude(self, profile, height, operation, body=None, symmetric=None):
        extrudes = self.features.extrudeFeatures
        made = extrudes.createInput(profile, operation)
        if symmetric is None:
            made.setDistanceExtent(False, value(height))
        else:
            made.setSymmetricExtent(value(height), symmetric)
        if body is not None:
            made.participantBodies = [body]
        return extrudes.add(made)

    def edge(self, axis):
        """A straight edge of the plate along x (0), y (1), or z (2)."""
        for edge in self.body.edges:
            line = adsk.core.Line3D.cast(edge.geometry)
            if line:
                a, b = line.startPoint.asArray(), line.endPoint.asArray()
                if all(abs(p - q) < 1e-6 for i, (p, q) in enumerate(zip(a, b)) if i != axis):
                    return edge
        raise RuntimeError("the plate has no such edge")

    def flat_face(self, axis):
        for face in self.body.faces:
            plane = adsk.core.Plane.cast(face.geometry)
            if plane and abs(abs(plane.normal.asArray()[axis]) - 1) < 1e-9:
                return face
        raise RuntimeError("the plate has no such face")

    def wall(self, feature):
        for face in feature.faces:
            if adsk.core.Cylinder.cast(face.geometry):
                return face
        raise RuntimeError("the step has no round face")

    def row(self, seeds, direction, count=3, distance=2.0, spacing=True, symmetric=False, second=None):
        types = adsk.fusion.PatternDistanceType
        patterns = self.features.rectangularPatternFeatures
        made = patterns.createInput(group(*seeds), direction, value(count), value(distance),
                                    types.SpacingPatternDistanceType if spacing else types.ExtentPatternDistanceType)
        if symmetric:
            made.isSymmetricInDirectionOne = True
        if second:
            made.setDirectionTwo(second[0], value(second[1]), value(second[2]))
        return patterns.add(made)

    def ring(self, seeds, axis, count=4, angle=TURN):
        patterns = self.features.circularPatternFeatures
        made = patterns.createInput(group(*seeds), axis)
        made.quantity, made.totalAngle = value(count), value(angle)
        return patterns.add(made)


def cases():
    new = adsk.fusion.FeatureOperations.NewBodyFeatureOperation
    yield "row along an edge", lambda c: c.row([c.hole], c.edge(0))
    yield "row along the normal of a flat face", lambda c: c.row([c.hole], c.flat_face(0))
    yield "row along a round face", lambda c: c.row([c.body], c.wall(c.boss))
    yield "grid, the second direction not given", lambda c: c.row([c.hole], c.edge(0), second=(None, 2, 2.0))
    yield "grid along two edges", lambda c: c.row([c.hole], c.edge(0), second=(c.edge(1), 2, 2.0))
    for count in (3, 4):
        for spacing in (True, False):
            yield (f"symmetric row of {count}, {'spacing' if spacing else 'extent'}",
                   lambda c, count=count, spacing=spacing: c.row([c.hole], c.edge(0), count, 2.0 if spacing else 6.0,
                                                                 spacing, True))
    yield "symmetric row with a second direction", lambda c: c.row(
        [c.hole], c.edge(0), symmetric=True, second=(c.edge(1), 2, 2.0))
    yield "ring about a straight edge", lambda c: c.ring([c.body], c.edge(2), 3, TURN / 2)
    yield "ring about a round face", lambda c: c.ring([c.hole], c.wall(c.boss))
    yield "row of a hole's faces", lambda c: c.row([c.wall(c.hole)], c.edge(0))
    yield "ring of a hole's faces", lambda c: c.ring([c.wall(c.hole)], c.wall(c.boss))
    for full in (True, False):
        yield (f"symmetric extrude, full length {full}",
               lambda c, full=full: c.extrude(c.circle(-3, 3, 1), 2.0, new, symmetric=full))


def probe(app, say):
    app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
    design = adsk.fusion.Design.cast(app.activeProduct)
    root = design.rootComponent
    if root.bRepBodies.count or root.occurrences.count or design.timeline.count:
        raise RuntimeError("the new design isn't empty")
    design.designType = adsk.fusion.DesignTypes.ParametricDesignType
    for name in ("RectangularPatternFeature", "CircularPatternFeature", "PatternElement"):
        members = [n for n in dir(getattr(adsk.fusion, name, None)) if not n.startswith("_")]
        say(f"{name}: " + ", ".join(members))
    timeline = design.timeline
    built = []
    for index, (title, build) in enumerate(cases()):
        try:
            made = build(Case(root, index))
            built.append((title, made.timelineObject.index))
        except Exception as exc:
            say(f"\n{title}: not built: {type(exc).__name__}: {exc}")
    for title, index in built:
        say(f"\n{title}")
        for before in (True, False, None):
            # Every move makes the older objects stale, so the step is fetched again after each one.
            item = timeline.item(index)
            try:
                if before is None:
                    timeline.moveToEnd()
                else:
                    item.rollTo(before)
                say("  " + {True: "just before", False: "just after", None: "at the end"}[before]
                    + f", marker {timeline.markerPosition}, step {index}")
                describe(timeline.item(index).entity, say)
            except Exception as exc:
                say(f"  can't be read there: {type(exc).__name__}: {exc}")
        timeline.moveToEnd()


def run(_context):
    app = adsk.core.Application.get()
    ui = app.userInterface
    if not os.path.isabs(OUTPUT) or not os.path.isdir(OUTPUT):
        ui.messageBox("Set OUTPUT at the top of the script to an existing folder first.")
        return
    lines = []
    try:
        probe(app, lines.append)
    except Exception:
        lines.append(traceback.format_exc())
    path = os.path.join(OUTPUT, "pattern-directions.txt")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    ui.messageBox("Written to " + path)
