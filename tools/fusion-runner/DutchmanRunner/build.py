"""The action "build": draw a small made-up part in Fusion from a fixed list of steps.

A job never brings code. It names steps from STEPS below, with numbers in mm and degrees; anything
else is refused with the reason. The part is saved only as a .f3d file on this computer. It stays
open, so that it can be exported next.
"""
import math
import os
import re

NEAR_CM = 1e-3          # how far a given point may be off its face, edge, or plane
MOST_STEPS = 200
MOST_CURVES = 500
LARGEST_MM = 10000.0
OPERATIONS = {"new": "NewBodyFeatureOperation", "join": "JoinFeatureOperation",
              "cut": "CutFeatureOperation", "intersect": "IntersectFeatureOperation"}
PLANES = {"xy": "xYConstructionPlane", "xz": "xZConstructionPlane", "yz": "yZConstructionPlane"}
AXES = {"x": "xConstructionAxis", "y": "yConstructionAxis", "z": "zConstructionAxis"}
# What a sketch can hold: how many entries each curve needs, or None for as many as are given.
CURVES = {"line": 2, "rectangle": 2, "circle": 2, "arc": 3, "ellipse": 3, "polygon": 3, "slot": 3, "spline": None}

# How a loft can leave its first or last section, by what that section is.
LOFT_ENDS = {"sketch": {"free": "setFreeEndCondition", "direction": "setDirectionEndCondition"},
             "face": {"free": "setFreeEndCondition", "tangent": "setTangentEndCondition", "smooth": "setSmoothEndCondition"},
             "point": {"sharp": "setPointSharpEndCondition", "tangent": "setPointTangentEndCondition"}}

# Joints: what sets the motion, the fields for its directions with their defaults, and the limits it can have.
JOINTS = {
    "rigid": ("setAsRigidJointMotion", {}, {}),
    "revolute": ("setAsRevoluteJointMotion", {"axis": "z"}, {"rotation": "rotationLimits"}),
    "slider": ("setAsSliderJointMotion", {"axis": "z"}, {"slide": "slideLimits"}),
    "cylindrical": ("setAsCylindricalJointMotion", {"axis": "z"}, {"rotation": "rotationLimits", "slide": "slideLimits"}),
    "pin-slot": ("setAsPinSlotJointMotion", {"axis": "z", "slide": "x"},
                 {"rotation": "rotationLimits", "slide": "slideLimits"}),
    "planar": ("setAsPlanarJointMotion", {"axis": "z"},
               {"rotation": "rotationLimits", "primary": "primarySlideLimits", "secondary": "secondarySlideLimits"}),
    "ball": ("setAsBallJointMotion", {"pitch": "z", "yaw": "x"},
             {"roll": "rollLimits", "pitch": "pitchLimits", "yaw": "yawLimits"}),
}
DIRECTIONS = {"x": "XAxisJointDirection", "y": "YAxisJointDirection", "z": "ZAxisJointDirection"}
SLIDES = ("slide", "primary", "secondary")  # limits in mm; the others are angles


class Refused(Exception):
    """Why the job isn't done."""


# Reading a step

def number(value, what, low=-LARGEST_MM, high=LARGEST_MM):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise Refused(f"{what} has to be a number from {low:g} to {high:g}")
    return float(value)


def size(value, what):
    if number(value, what, 0.0) <= 0:
        raise Refused(f"{what} has to be more than 0")
    return float(value)


def count(value, what, low=1, high=200):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise Refused(f"{what} has to be a whole number from {low} to {high}")
    return value


def flag(value, what):
    if not isinstance(value, bool):
        raise Refused(f"{what} has to be true or false")
    return value


def words(value, what, most=60):
    """A short text that is drawn, or that Fusion looks up in a list of its own. It's never a path."""
    if not isinstance(value, str) or not value.strip() or len(value) > most or not value.isprintable():
        raise Refused(f"{what} has to be a text of 1 to {most} printable characters")
    return value


def fields(value, what, needed, also=()):
    """An object that has all of `needed`, and beside them nothing but some of `also`."""
    if not isinstance(value, dict) or not set(needed) <= set(value) <= set(needed) | set(also):
        raise Refused(f"{what} has to be an object with the fields: {', '.join(needed) or 'none'}"
                      + (f"; it can also have: {', '.join(also)}" if also else ""))
    return value


def point(value, what):
    if not isinstance(value, list) or len(value) != 3:
        raise Refused(f"{what} has to be a point [x, y, z] in mm")
    return [number(part, what) / 10.0 for part in value]


def choice(value, options, what):
    if not isinstance(value, str) or value not in options:
        raise Refused(f"{what} has to be one of: {', '.join(options)}")
    return options[value]


def entries(value, what, most=MOST_CURVES):
    if not isinstance(value, list) or not 1 <= len(value) <= most:
        raise Refused(f"{what} has to be a list with 1 to {most} entries")
    return value


def target_path(job, base_folder):
    name = job.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,79}", name) or name.endswith("."):
        raise Refused("name may have only letters, digits, -, _, and ., at most 80 of them")
    output = job.get("output", "made")
    if not isinstance(output, str) or not output:
        raise Refused("output has to be a folder below the base folder")
    if output.replace("\\", "/").startswith("//"):  # Windows asks that computer as soon as the path is resolved
        raise Refused("a job can't name another computer")
    base = os.path.realpath(base_folder)
    path = os.path.realpath(os.path.join(base, output.replace("\\", "/"), name + ".f3d"))
    try:
        inside = os.path.normcase(os.path.commonpath([base, path])) == os.path.normcase(base)
    except ValueError:  # another drive
        inside = False
    if not inside:
        raise Refused("output has to be a folder below the base folder")
    if os.path.lexists(path):
        raise Refused(f"{output}/{name}.f3d is there already; give the part another name")
    return base, path


class Builder:
    """Draws the steps into one new design."""

    def __init__(self, core, fusion, design):
        self.core, self.fusion, self.design = core, fusion, design
        self.components = {None: design.rootComponent}
        self.sketches, self.features, self.planes, self.axes = {}, {}, {}, {}
        self.placed, self.joints = {}, {}  # placed: (the placement, its component) by id
        self.named = [self.components, self.sketches, self.features, self.planes, self.axes, self.placed, self.joints]

    # What a step points at

    def component(self, step):
        name = step.get("in")
        return self.components[None] if name is None else self.known(self.components, name, "component")

    @staticmethod
    def known(table, name, what):
        if not isinstance(name, str) or name not in table:
            raise Refused(f"there is no {what} {name!r} before this step")
        return table[name]

    def own(self, table, name, what, component):
        """Something that an earlier step of the same component made."""
        item, owner = self.known(table, name, what)
        if owner is not component:
            raise Refused(f"the {what} {name!r} is in another component")
        return item

    def keep(self, step, table, item, component):
        name = step.get("id")
        if name is None:
            return
        if not isinstance(name, str) or any(name in one for one in self.named):
            raise Refused(f"the id {name!r} is not a text, or another step has it")
        if (table is self.planes or table is self.axes) and (name in PLANES or name in AXES):
            raise Refused(f"every design has {name!r} already; give the step another id")
        table[name] = item if component is None else (item, component)

    def at(self, xyz):
        return self.core.Point3D.create(*xyz)

    def real(self, value):
        return self.core.ValueInput.createByReal(value)

    @staticmethod
    def put(owner, name, value):
        """Set an option. Python would take a name that Fusion doesn't have without a word."""
        try:
            there = hasattr(owner, name)
        except RuntimeError:  # it is there, and has no value yet
            there = True
        if not there:
            raise Refused(f"this version of Fusion doesn't let an add-in set {name}")
        setattr(owner, name, value)

    def angle(self, degrees):
        return self.core.ValueInput.createByString(f"{degrees!r} deg")

    def collection(self, items):
        found = self.core.ObjectCollection.create()
        for item in items:
            found.add(item)
        return found

    def plane(self, component, given, what):
        """A plane by its name or the id of its step, or a flat face by a point inside it."""
        if isinstance(given, str) and given in self.planes:
            return self.own(self.planes, given, "plane", component)
        if isinstance(given, dict) and set(given) == {"face"}:
            return self.flat_face(component, point(given["face"], what))
        return getattr(component, choice(given, PLANES, what))

    def beside(self, component, base, distance):
        """A new plane, `distance` cm from another."""
        make = component.constructionPlanes.createInput()
        if not make.setByOffset(base, self.real(distance)):
            raise Refused("Fusion refused that plane")
        return component.constructionPlanes.add(make)

    def anchor(self, component, xyz):
        """Something of the design at a point: the origin, a body's corner, or else the point of a new sketch."""
        spot = self.at(xyz)
        if not any(xyz):
            return component.originConstructionPoint
        for body in component.bRepBodies:
            for corner in body.vertices:
                if corner.geometry.distanceTo(spot) <= 1e-7:
                    return corner
        return self.dot(component, xyz)

    def dot(self, component, xyz):
        """The point of a new sketch."""
        place = component.xYConstructionPlane
        sketch = component.sketches.addWithoutEdges(self.beside(component, place, xyz[2]) if xyz[2] else place)
        return sketch.sketchPoints.add(self.flat(sketch, xyz))

    def axis(self, component, given, what):
        """An axis by its name or the id of its step, or a straight edge or sketch line by a point on it."""
        if isinstance(given, str) and given in self.axes:
            return self.own(self.axes, given, "axis", component)
        if isinstance(given, dict):
            return self.curves(component, [given], what)[0]
        return getattr(component, choice(given, AXES, what))

    def on_surface(self, face, spot):
        """Whether a point is on a face, inside its edges."""
        measure = face.evaluator
        ok, where = measure.getParameterAtPoint(spot)
        if not ok or not measure.isParameterOnFace(where):
            return False
        ok, back = measure.getPointAtParameter(where)
        return ok and back.distanceTo(spot) <= NEAR_CM

    @staticmethod
    def on_curve(curve, spot):
        """Whether a point is on an edge, or on the geometry of a sketch curve."""
        measure = curve.evaluator
        ok, where = measure.getParameterAtPoint(spot)
        if not ok:
            return False
        ok, low, high = measure.getParameterExtents()
        if not ok or not min(low, high) - 1e-9 <= where <= max(low, high) + 1e-9:
            return False
        ok, back = measure.getPointAtParameter(where)
        return ok and back.distanceTo(spot) <= NEAR_CM

    def flat_face(self, component, xyz):
        spot = self.at(xyz)
        found = [face for body in component.bRepBodies for face in body.faces
                 if face.geometry.surfaceType == self.core.SurfaceTypes.PlaneSurfaceType and self.on_surface(face, spot)]
        if len(found) != 1:
            raise Refused(f"{len(found)} flat faces are at {self.mm(xyz)}; give a point inside exactly one")
        return found[0]

    def face(self, component, xyz):
        """A face of any kind."""
        spot = self.at(xyz)
        found = [face for body in component.bRepBodies for face in body.faces if self.on_surface(face, spot)]
        if len(found) != 1:
            raise Refused(f"{len(found)} faces are at {self.mm(xyz)}; give a point inside exactly one")
        return found[0]

    def faces(self, component, step, key="faces"):
        found = []
        for given in entries(step.get(key), key):
            face = self.face(component, point(given, "a point on a face"))
            if face not in found:
                found.append(face)
        return found

    def body(self, component, xyz):
        """A solid by a point inside or on it, or a surface body by a point on it."""
        spot, kinds = self.at(xyz), self.fusion.PointContainment
        touching = (kinds.PointInsidePointContainment, kinds.PointOnPointContainment)
        found = [body for body in component.bRepBodies
                 if (body.pointContainment(spot) in touching if body.isSolid
                     else any(self.on_surface(face, spot) for face in body.faces))]
        if len(found) != 1:
            raise Refused(f"{len(found)} bodies are at {self.mm(xyz)}; give a point of exactly one")
        return found[0]

    def bodies(self, component, step, key="bodies"):
        found = []
        for given in entries(step.get(key), key):
            body = self.body(component, point(given, "a point of a body"))
            if body in found:
                raise Refused(f"two points of {key} are in the same body")
            found.append(body)
        return found

    def sketch_curve(self, component, given):
        """One curve of a sketch, by a point on it: {"sketch": id, "at": point}."""
        fields(given, "a sketch curve", ("sketch", "at"))
        sketch = self.own(self.sketches, given["sketch"], "sketch", component)
        xyz = point(given["at"], "at")
        spot = self.flat(sketch, xyz)
        found = [curve for curve in sketch.sketchCurves if self.on_curve(curve.geometry, spot)]
        if len(found) != 1:
            raise Refused(f"{len(found)} curves of the sketch {given['sketch']!r} are at {self.mm(xyz)}; "
                          "give a point on exactly one, not where two meet")
        return found[0]

    def tool(self, component, given, what="tool"):
        """What cuts: a plane, a flat face, a body, or a sketch curve."""
        if isinstance(given, dict) and set(given) == {"body"}:
            return self.body(component, point(given["body"], what))
        if isinstance(given, dict) and "sketch" in given:
            return self.sketch_curve(component, given)
        return self.plane(component, given, what)

    def edges(self, component, step):
        found = []
        for given in entries(step.get("edges"), "edges"):
            edge = self.edge(component, point(given, "a point on an edge"))
            if edge not in found:
                found.append(edge)
        return self.collection(found)

    def edge(self, component, xyz):
        here = [edge for body in component.bRepBodies for edge in body.edges if self.on_curve(edge, self.at(xyz))]
        if len(here) != 1:
            raise Refused(f"{len(here)} edges are at {self.mm(xyz)}; give a point on exactly one, not at a corner")
        return here[0]

    def curves(self, component, given, what):
        """Edges and sketch curves, each by a point on it."""
        found = []
        for one in entries(given, what, 100):
            curve = (self.edge(component, point(one["edge"], "edge")) if isinstance(one, dict) and set(one) == {"edge"}
                     else self.sketch_curve(component, one))
            if curve in found:
                raise Refused(f"two entries of {what} are the same curve")
            found.append(curve)
        return found

    def path(self, component, given, what="path"):
        picked = self.curves(component, given, what)
        made = component.features.createPath(picked[0] if len(picked) == 1 else self.collection(picked), False)
        if made is None or made.count != len(picked):
            raise Refused(f"the curves of {what} aren't one path that goes from end to end")
        return made

    @staticmethod
    def mm(xyz):
        return "[" + ", ".join(f"{part * 10:g}" for part in xyz) + "]"

    def shape(self, step):
        """(what to extrude, revolve, or sweep, the component it's in, whether that makes a surface)."""
        component, surface = self.component(step), flag(step.get("surface", False), "surface")
        if "curves" not in step:
            return self.area(component, step), component, surface
        if "sketch" in step or "profile" in step:
            raise Refused("give either curves, or a sketch and its profile")
        if surface == ("wall" in step):
            raise Refused("curves make either a surface, with \"surface\": true, or a thin wall, with wall")
        picked = self.curves(component, step["curves"], "curves")
        return component.createOpenProfile(picked[0] if len(picked) == 1 else self.collection(picked), False), component, surface

    def area(self, component, given):
        """The areas or the text that the fields sketch and profile name."""
        name = given.get("sketch")
        sketch = self.own(self.sketches, name, "sketch", component)
        have, wanted = sketch.profiles, given.get("profile", 0)
        if wanted == "text":
            texts = sketch.sketchTexts
            if not texts.count:
                raise Refused(f"the sketch {name!r} has no text")
            return self.collection([texts.item(n) for n in range(texts.count)])
        if not have.count:
            raise Refused(f"the sketch {name!r} has no closed area")
        if wanted == "all":
            return self.collection([have.item(n) for n in range(have.count)])
        if isinstance(wanted, list):
            spot = self.flat(sketch, point(wanted, "profile"))
            inside = [have.item(n) for n in range(have.count) if self.in_profile(have.item(n), spot)]
            if len(inside) != 1:
                raise Refused(f"{len(inside)} areas of the sketch are at that point")
            return inside[0]
        if isinstance(wanted, bool) or not isinstance(wanted, int) or not 0 <= wanted < have.count:
            raise Refused(f"profile has to be \"all\", \"text\", a point, or a number from 0 to {have.count - 1}")
        return have.item(wanted)

    def in_profile(self, profile, spot):
        """Inside the outer loop and outside of the holes: count the crossings of a line to the right."""
        crossings = 0
        for loop in profile.profileLoops:
            for part in loop.profileCurves:
                measure = part.geometry.evaluator
                ok, low, high = measure.getParameterExtents()
                ok2, points = measure.getStrokes(low, high, 1e-3)
                if not ok or not ok2:
                    raise Refused("Fusion can't measure that area; give its number")
                for a, b in zip(points, points[1:]):
                    if (a.y > spot.y) != (b.y > spot.y) and spot.x < a.x + (spot.y - a.y) / (b.y - a.y) * (b.x - a.x):
                        crossings += 1
        return crossings % 2 == 1

    def flat(self, sketch, xyz):
        """A point of the component in the sketch's own space, on its plane."""
        spot = sketch.modelToSketchSpace(self.at(xyz))
        if abs(spot.z) > NEAR_CM:
            raise Refused(f"{self.mm(xyz)} is {abs(spot.z) * 10:g} mm away from the sketch's plane")
        return self.paper(spot.x, spot.y)

    def paper(self, x, y):
        """A point of a sketch, in the sketch's own space and in cm."""
        return self.core.Point3D.create(x, y, 0.0)

    # The steps

    def do_component(self, step):
        self.on_top(step)
        where, _ = self.matrix(step.get("turn"), point(step.get("at", [0, 0, 0]), "at"))
        made = self.design.rootComponent.occurrences.addNewComponent(where)
        self.keep(step, self.components, made.component, None)
        if step.get("id") is not None:
            self.placed[step["id"]] = (made, made.component)

    def do_place(self, step):
        """Another placement of a component that is there already."""
        self.on_top(step)
        component = self.known(self.components, step.get("component"), "component")
        where, _ = self.matrix(step.get("turn"), point(step.get("at", [0, 0, 0]), "at"))
        made = self.design.rootComponent.occurrences.addExistingComponent(component, where)
        if made is None:
            raise Refused("Fusion didn't place the component")
        self.keep(step, self.placed, made, component)

    @staticmethod
    def on_top(step):
        if step.get("in") is not None:
            raise Refused("this step can only be in the top design")

    def do_sketch(self, step):
        component, on = self.component(step), step.get("on")
        if isinstance(on, dict) and set(on) == {"plane", "offset"}:
            distance = number(on["offset"], "offset") / 10.0
            place = self.beside(component, self.plane(component, on["plane"], "plane"), distance)
        else:
            place = self.plane(component, on, "on")
        # Without the outline of the face: the job says what is drawn.
        sketch = component.sketches.addWithoutEdges(place)
        for shape in entries(step.get("draw"), "draw"):
            self.draw(sketch, shape)
        self.keep(step, self.sketches, sketch, component)

    def draw(self, sketch, shape):
        kinds = [key for key in shape if key != "construction"] if isinstance(shape, dict) else []
        if len(kinds) != 1:
            raise Refused("each entry of draw has to be an object with one curve, point, or text")
        kind, given = kinds[0], shape[kinds[0]]
        if kind in ("point", "text"):
            if "construction" in shape:
                raise Refused(f"a {kind} can't be construction geometry")
            if kind == "text":
                self.write(sketch, given)
            else:
                sketch.sketchPoints.add(self.flat(sketch, point(given, "point")))
            return
        if kind not in CURVES:
            raise Refused(f"draw doesn't know {kind!r}; it knows {', '.join(CURVES)}, point, and text")
        helps = flag(shape.get("construction", False), "construction")
        drawn = self.curve(sketch, kind, given)
        if helps:
            for curve in drawn:
                curve.isConstruction = True

    def curve(self, sketch, kind, given):
        """Draw one entry. Gives the curves that Fusion made of it."""
        curves, needed = sketch.sketchCurves, CURVES[kind]
        if needed is None:
            if len(entries(given, kind, 100)) < 2:
                raise Refused(f"{kind} needs 2 to 100 points")
        elif not isinstance(given, list) or len(given) != needed:
            raise Refused(f"{kind} needs {needed} entries")
        places = given[:-1] if kind in ("circle", "polygon", "slot") else given
        spots = [self.flat(sketch, point(one, kind)) for one in places]
        if any(a.distanceTo(b) <= NEAR_CM for n, a in enumerate(spots) for b in spots[:n]):
            raise Refused(f"two points of a {kind} are the same")
        if kind == "circle":
            return [curves.sketchCircles.addByCenterRadius(spots[0], size(given[1], "radius") / 10.0)]
        if kind == "line":
            # Lines that meet share a point: only then Fusion sees a closed area.
            return [curves.sketchLines.addByTwoPoints(*[self.end_at(sketch, spot) for spot in spots])]
        if kind == "rectangle":
            return curves.sketchLines.addTwoPointRectangle(*spots)
        if kind == "arc":
            return [curves.sketchArcs.addByThreePoints(self.end_at(sketch, spots[0]), spots[1], self.end_at(sketch, spots[2]))]
        if kind == "spline":
            ends = [self.end_at(sketch, spots[0]), *spots[1:-1], self.end_at(sketch, spots[-1])]
            return [curves.sketchFittedSplines.add(self.collection(ends))]
        if kind == "ellipse":
            return [self.ellipse(curves, *spots)]
        if kind == "polygon":
            return self.polygon(curves.sketchLines, *spots, count(given[2], "the number of sides", 3, 100))
        return self.slot(curves, *spots, size(given[2], "width") / 20.0)

    @staticmethod
    def ellipse(curves, center, end, through):
        half = center.distanceTo(end)
        x, y = (end.x - center.x) / half, (end.y - center.y) / half
        along = (through.x - center.x) * x + (through.y - center.y) * y
        across = (through.y - center.y) * x - (through.x - center.x) * y
        if abs(along) >= half - NEAR_CM or abs(across) <= NEAR_CM:
            raise Refused("no ellipse with that axis goes through the third point")
        return curves.sketchEllipses.add(center, end, through)

    def polygon(self, lines, center, corner, sides):
        x, y = corner.x - center.x, corner.y - center.y
        corners = []
        for n in range(1, sides):
            turn = 2 * math.pi * n / sides
            corners.append(self.paper(center.x + x * math.cos(turn) - y * math.sin(turn),
                                      center.y + x * math.sin(turn) + y * math.cos(turn)))
        drawn = [lines.addByTwoPoints(corner, corners[0])]
        for spot in corners[1:]:
            drawn.append(lines.addByTwoPoints(drawn[-1].endSketchPoint, spot))
        return [*drawn, lines.addByTwoPoints(drawn[-1].endSketchPoint, drawn[0].startSketchPoint)]

    def slot(self, curves, one, two, radius):
        """Two lines and two half circles around the centers `one` and `two`."""
        long = one.distanceTo(two)
        x, y = (two.x - one.x) / long * radius, (two.y - one.y) / long * radius
        there = curves.sketchLines.addByTwoPoints(self.paper(one.x + y, one.y - x), self.paper(two.x + y, two.y - x))
        back = curves.sketchLines.addByTwoPoints(self.paper(two.x - y, two.y + x), self.paper(one.x - y, one.y + x))
        return [there, back,
                curves.sketchArcs.addByThreePoints(there.endSketchPoint, self.paper(two.x + x, two.y + y), back.startSketchPoint),
                curves.sketchArcs.addByThreePoints(back.endSketchPoint, self.paper(one.x - x, one.y - y), there.startSketchPoint)]

    def write(self, sketch, given):
        """Text in a box, from its left end and its top."""
        fields(given, "text", ("text", "font", "height", "at", "to"))
        said, font = words(given["text"], "text", 200), words(given["font"], "font")
        if re.search(r"[/\\:]", font):
            raise Refused("font has to be the name of a font, not a file")
        one, two = self.flat(sketch, point(given["at"], "at")), self.flat(sketch, point(given["to"], "to"))
        if min(abs(one.x - two.x), abs(one.y - two.y)) <= NEAR_CM:
            raise Refused("at and to have to be opposite corners of the box that the text is in")
        make = sketch.sketchTexts.createInput2(said, size(given["height"], "height") / 10.0)
        across, up = self.core.HorizontalAlignments, self.core.VerticalAlignments
        if make.setAsMultiLine(one, two, across.LeftHorizontalAlignment, up.TopVerticalAlignment, 0) is False:
            raise Refused("Fusion refused the box of the text")
        self.put(make, "fontName", font)
        drawn = sketch.sketchTexts.add(make)
        if drawn is None:
            raise Refused("Fusion made nothing of the text")
        if drawn.fontName != font:
            raise Refused(f"Fusion took the font {drawn.fontName!r} instead of {font!r}")
        if drawn.text != said:
            raise Refused("Fusion wrote another text than the one given")

    def end_at(self, sketch, spot):
        curves = sketch.sketchCurves
        for group in (curves.sketchLines, curves.sketchArcs, curves.sketchFittedSplines):
            for curve in group:
                for end in (curve.startSketchPoint, curve.endSketchPoint):
                    if end.geometry.distanceTo(spot) <= NEAR_CM:
                        return end
        return spot

    def operation(self, step):
        return getattr(self.fusion.FeatureOperations, choice(step.get("operation", "new"), OPERATIONS, "operation"))

    def do_extrude(self, step):
        profile, component, surface = self.shape(step)
        if len({"distance", "through", "to"} & set(step)) != 1:
            raise Refused("an extrude needs exactly one of distance, to, and \"through\": true")
        if "distance" not in step and {"distance2", "symmetric"} & set(step):
            raise Refused("distance2 and symmetric need a distance")
        make = component.features.extrudeFeatures.createInput(profile, self.operation(step))
        if surface:
            self.put(make, "isSolid", False)
        if "bodies" in step:
            if step.get("operation", "new") == "new":
                raise Refused("a new body has no other bodies to work on; leave bodies out")
            self.put(make, "participantBodies", self.bodies(component, step))
        if "wall" in step:
            self.thin(make, step["wall"])
        ok = self.extent(component, make, step, self.angle(number(step.get("taper", 0), "taper", -89, 89)))
        self.made(ok, component.features.extrudeFeatures, make, step, component)

    def extent(self, component, make, step, taper):
        """How far an extrude goes. Gives whether Fusion took it."""
        ways = self.fusion.ExtentDirections
        if "distance" not in step:
            if step.get("through", True) is not True:
                raise Refused("through has to be true")
            extent = (self.fusion.ThroughAllExtentDefinition.create() if "through" in step
                      else self.fusion.ToEntityExtentDefinition.create(self.plane(component, step["to"], "to"), False))
            back = flag(step.get("flip", False), "flip")
            return make.setOneSideExtent(extent, ways.NegativeExtentDirection if back else ways.PositiveExtentDirection, taper)
        distance = number(step["distance"], "distance")
        if not distance:
            raise Refused("distance has to be other than 0")
        if "flip" in step:
            raise Refused("flip is for to and through; a negative distance goes the other way")
        symmetric = flag(step.get("symmetric", False), "symmetric")
        if "distance2" in step:
            if symmetric or distance < 0:
                raise Refused("with distance2, distance has to be more than 0, and symmetric can't be set")
            both = [self.fusion.DistanceExtentDefinition.create(self.real(value / 10.0))
                    for value in (distance, size(step["distance2"], "distance2"))]
            return make.setTwoSidesExtent(*both, taper, taper)
        if symmetric:
            return make.setSymmetricExtent(self.real(abs(distance) / 10.0), True, taper)
        extent = self.fusion.DistanceExtentDefinition.create(self.real(abs(distance) / 10.0))
        way = ways.PositiveExtentDirection if distance > 0 else ways.NegativeExtentDirection
        return make.setOneSideExtent(extent, way, taper)

    def thin(self, make, given):
        """Only a wall along the outline."""
        fields(given, "wall", ("thickness",), ("side",))
        sides = {"one": "Side1", "two": "Side2", "center": "Center"}
        where = getattr(self.fusion.ThinExtrudeWallLocation, choice(given.get("side", "one"), sides, "side"))
        if make.setThinExtrude(where, self.real(size(given["thickness"], "thickness") / 10.0)) is False:
            raise Refused("Fusion refused that wall")

    def do_revolve(self, step):
        profile, component, surface = self.shape(step)
        features = component.features.revolveFeatures
        make = features.createInput(profile, self.axis(component, step.get("axis"), "axis"), self.operation(step))
        if surface:
            self.put(make, "isSolid", False)
        turn = number(step.get("angle", 360), "angle", -360, 360)
        if not turn:
            raise Refused("angle has to be other than 0")
        self.made(make.setAngleExtent(False, self.angle(turn)), features, make, step, component)

    def do_fillet(self, step):
        component, radius = self.component(step), size(step.get("radius"), "radius")
        features = component.features.filletFeatures
        make = features.createInput()
        ok = make.addConstantRadiusEdgeSet(self.edges(component, step), self.real(radius / 10.0), True)
        self.made(ok is not False, features, make, step, component)

    def do_chamfer(self, step):
        component, first = self.component(step), self.real(size(step.get("distance"), "distance") / 10.0)
        features = component.features.chamferFeatures
        make, edges = features.createInput2(), self.edges(component, step)
        if "distance2" in step:
            second = self.real(size(step["distance2"], "distance2") / 10.0)
            ok = make.chamferEdgeSets.addTwoDistancesChamferEdgeSet(edges, first, second, False, True)
        else:
            ok = make.chamferEdgeSets.addEqualDistanceChamferEdgeSet(edges, first, True)
        self.made(ok is not False, features, make, step, component)

    def do_hole(self, step):
        component, xyz = self.component(step), point(step.get("at"), "at")
        wide = size(step.get("diameter"), "diameter")
        if len({"depth", "through", "to"} & set(step)) != 1 or step.get("through", True) is not True:
            raise Refused("a hole needs exactly one of depth, to, and \"through\": true")
        if "counterbore" in step and "countersink" in step:
            raise Refused("a hole can have either a counterbore or a countersink")
        face = self.flat_face(component, xyz)
        end = self.plane(component, step["to"], "to") if "to" in step else None
        sketch = component.sketches.addWithoutEdges(face)
        dot = sketch.sketchPoints.add(self.flat(sketch, xyz))
        features = component.features.holeFeatures
        make = self.hole_input(features, step, wide)
        if "tip" in step:
            self.put(make, "tipAngle", self.angle(number(step["tip"], "tip", 1, 180)))
        ok = make.setPositionBySketchPoint(dot)
        if "depth" in step:
            ok = ok and make.setDistanceExtent(self.real(size(step["depth"], "depth") / 10.0))
        elif end is not None:
            ok = ok and make.setOneSideToExtent(end, False)
        else:
            ok = ok and make.setAllExtent(self.fusion.ExtentDirections.PositiveExtentDirection)
        before = sum(body.volume for body in component.bRepBodies)
        self.made(ok, features, make, step, component)
        if sum(body.volume for body in component.bRepBodies) >= before:
            raise Refused("the hole takes nothing away")

    def hole_input(self, features, step, wide):
        head = "counterbore" if "counterbore" in step else "countersink"
        if head not in step:
            return features.createSimpleInput(self.real(wide / 10.0))
        second = "depth" if head == "counterbore" else "angle"
        given = fields(step[head], head, ("diameter", second))
        across = size(given["diameter"], f"the diameter of the {head}")
        if across <= wide:
            raise Refused(f"the {head} has to be wider than the hole")
        if head == "counterbore":
            return features.createCounterboreInput(self.real(wide / 10.0), self.real(across / 10.0),
                                                   self.real(size(given["depth"], "the depth of the counterbore") / 10.0))
        return features.createCountersinkInput(self.real(wide / 10.0), self.real(across / 10.0),
                                               self.angle(number(given["angle"], "the angle of the countersink", 1, 179)))

    def do_thread(self, step):
        component = self.component(step)
        faces = self.faces(component, step)
        if any(face.geometry.surfaceType != self.core.SurfaceTypes.CylinderSurfaceType for face in faces):
            raise Refused("a thread needs round faces: holes or shafts")
        inside = {bool(face.isParamReversed) for face in faces}
        if len(inside) != 1:
            raise Refused("a thread can be on holes or on shafts, not on both at once")
        features, wanted = component.features.threadFeatures, [words(step.get(key), key) for key in ("type", "size", "class")]
        known = list(features.threadDataQuery.allThreadTypes)
        if wanted[0] not in known:
            raise Refused(f"type has to be one of: {', '.join(known)}")
        info = features.createThreadInfo(inside.pop(), *wanted)
        if info is None:
            raise Refused(f"Fusion knows no thread {' '.join(wanted[1:])} of that type here")
        make = features.createInput(self.collection(faces), info)
        self.put(make, "isModeled", flag(step.get("modeled", False), "modeled"))
        self.put(make, "isRightHanded", not flag(step.get("left", False), "left"))
        self.put(make, "isFullLength", "length" not in step)
        if "length" in step:
            ends = {"high": "HighEndThreadLocation", "low": "LowEndThreadLocation"}
            end = choice(step.get("from", "high"), ends, "from")
            self.put(make, "threadLocation", getattr(self.fusion.ThreadLocations, end))
            self.put(make, "threadLength", self.real(size(step["length"], "length") / 10.0))
            self.put(make, "threadOffset", self.real(number(step.get("offset", 0), "offset", 0) / 10.0))
        elif "from" in step or "offset" in step:
            raise Refused("from and offset need a length")
        got = self.made(True, features, make, step, component).threadInfo
        if [got.threadType, got.threadDesignation, got.threadClass] != wanted:
            raise Refused(f"Fusion made the thread {got.threadDesignation} {got.threadClass} instead")

    def of(self, step, component):
        found = []
        for name in entries(step.get("of"), "of"):
            if not isinstance(name, str) or name not in self.features:
                raise Refused(f"there is no step with the id {name!r} that makes a shape before this one")
            if self.features[name][1] is not component:
                raise Refused(f"the step {name!r} is in another component")
            found.append(self.features[name][0])
        return self.collection(found)

    def do_rectangular_pattern(self, step):
        component = self.component(step)
        features = component.features.rectangularPatternFeatures
        spacing = self.fusion.PatternDistanceType.SpacingPatternDistanceType
        make = features.createInput(self.of(step, component), self.axis(component, step.get("axis"), "axis"),
                                    self.real(count(step.get("count"), "count")),
                                    self.real(number(step.get("spacing"), "spacing") / 10.0), spacing)
        ok = True
        second = [key for key in ("axis2", "count2", "spacing2") if key in step]
        if second:
            if len(second) != 3:
                raise Refused("a second direction needs axis2, count2, and spacing2")
            ok = make.setDirectionTwo(self.axis(component, step["axis2"], "axis2"), self.real(count(step["count2"], "count2")),
                                      self.real(number(step["spacing2"], "spacing2") / 10.0))
        self.made(ok, features, make, step, component)

    def do_circular_pattern(self, step):
        component = self.component(step)
        features = component.features.circularPatternFeatures
        make = features.createInput(self.of(step, component), self.axis(component, step.get("axis"), "axis"))
        make.quantity = self.real(count(step.get("count"), "count"))
        make.totalAngle = self.angle(number(step.get("angle", 360), "angle", -360, 360))
        make.isSymmetric = False
        self.made(True, features, make, step, component)

    def do_path_pattern(self, step):
        component = self.component(step)
        seeds, path = self.of(step, component), self.path(component, step.get("path"))
        features = component.features.pathPatternFeatures
        make = features.createInput(seeds, path, self.real(count(step.get("count"), "count")),
                                    self.real(number(step.get("spacing"), "spacing") / 10.0),
                                    self.fusion.PatternDistanceType.SpacingPatternDistanceType)
        self.put(make, "startPoint", self.real(number(step.get("start", 0), "start", 0, 1)))
        self.put(make, "isOrientationAlongPath", flag(step.get("turn", False), "turn"))
        self.put(make, "isFlipDirection", flag(step.get("flip", False), "flip"))
        self.put(make, "isSymmetric", flag(step.get("symmetric", False), "symmetric"))
        self.made(True, features, make, step, component)

    def way(self, step, ways):
        """Which way of making something the step's fields are, exactly."""
        given = set(step) - {"do", "id", "in"}
        for way in ways:
            if given == set(way.split()):
                return way
        raise Refused("this step needs the fields of exactly one way: " + "; ".join(way.replace(" ", ", ") for way in ways))

    def pair(self, given, what, pick, most=2):
        """`most` different things of a kind, each found by `pick`."""
        if not isinstance(given, list) or len(given) != most:
            raise Refused(f"{what} has to be a list with {most} entries")
        if any(one == other for n, one in enumerate(given) for other in given[:n]):
            raise Refused(f"two entries of {what} are the same")
        return [pick(one) for one in given]

    def do_plane(self, step):
        component = self.component(step)
        way = self.way(step, ("from offset", "from axis angle", "from round angle", "between", "points", "edges", "curve part"))
        planes = component.constructionPlanes
        base = self.plane(component, step["from"], "from") if "from" in step else None
        turn = self.angle(number(step["angle"], "angle", -360, 360)) if "angle" in step else None
        # What the plane goes by is found first: a point can need a new sketch.
        if way == "from offset":
            how, by = "setByOffset", [base, self.real(number(step["offset"], "offset") / 10.0)]
        elif way == "from axis angle":
            how, by = "setByAngle", [self.axis(component, step["axis"], "axis"), turn, base]
        elif way == "from round angle":
            how, by = "setByTangent", [self.face(component, point(step["round"], "round")), turn, base]
        elif way == "between":
            how, by = "setByTwoPlanes", self.pair(step["between"], "between", lambda one: self.plane(component, one, "between"))
        elif way == "points":
            corner = lambda one: self.anchor(component, point(one, "points"))
            how, by = "setByThreePoints", self.pair(step["points"], "points", corner, 3)
        elif way == "edges":
            how, by = "setByTwoEdges", self.pair(step["edges"], "edges", lambda one: self.edge(component, point(one, "edges")))
        else:
            curve = self.curves(component, [step["curve"]], "curve")[0]
            how, by = "setByDistanceOnPath", [curve, self.real(number(step["part"], "part", 0, 1))]
        make = planes.createInput()
        self.made(getattr(make, how)(*by), planes, make, step, component, table=self.planes)

    def do_axis(self, step):
        component = self.component(step)
        way = self.way(step, ("edge", "points", "between", "round", "square_to"))
        if way == "edge":
            how, by = "setByEdge", [self.edge(component, point(step["edge"], "edge"))]
        elif way == "points":
            corner = lambda one: self.anchor(component, point(one, "points"))
            how, by = "setByTwoPoints", self.pair(step["points"], "points", corner)
        elif way == "between":
            how, by = "setByTwoPlanes", self.pair(step["between"], "between", lambda one: self.plane(component, one, "between"))
        elif way == "round":
            how, by = "setByCircularFace", [self.face(component, point(step["round"], "round"))]
        else:
            xyz = point(step["square_to"], "square_to")
            how, by = "setByPerpendicularAtPoint", [self.face(component, xyz), self.anchor(component, xyz)]
        axes = component.constructionAxes
        make = axes.createInput()
        self.made(getattr(make, how)(*by), axes, make, step, component, table=self.axes)

    def do_mirror(self, step):
        component = self.component(step)
        features = component.features.mirrorFeatures
        make = features.createInput(self.of(step, component), self.plane(component, step.get("plane"), "plane"))
        self.made(True, features, make, step, component)

    def do_shell(self, step):
        component = self.component(step)
        if ("faces" in step) == ("bodies" in step):
            raise Refused("a shell needs either faces to open, or bodies to hollow without an opening")
        picked = self.faces(component, step) if "faces" in step else self.bodies(component, step)
        walls = {side: size(step[side], side) / 10.0 for side in ("inside", "outside") if side in step}
        if not walls:
            raise Refused("a shell needs the thickness of its wall: inside, outside, or both")
        features = component.features.shellFeatures
        make = features.createInput(self.collection(picked), False)
        for side, thickness in walls.items():
            self.put(make, side + "Thickness", self.real(thickness))
        self.made(True, features, make, step, component)

    def do_draft(self, step):
        component = self.component(step)
        faces, base = self.faces(component, step), self.plane(component, step.get("plane"), "plane")
        lean = number(step.get("angle"), "angle", -89, 89)
        if not lean:
            raise Refused("angle has to be other than 0")
        features = component.features.draftFeatures
        make = features.createInput(faces, base, False)
        self.put(make, "isDirectionFlipped", flag(step.get("flip", False), "flip"))
        self.made(make.setSingleAngle(False, self.angle(lean)), features, make, step, component)

    def do_split_body(self, step):
        component = self.component(step)
        bodies, tool = self.bodies(component, step), self.tool(component, step.get("tool"))
        features = component.features.splitBodyFeatures
        make = features.createInput(self.collection(bodies), tool, flag(step.get("extend", True), "extend"))
        self.made(True, features, make, step, component)

    def do_split_face(self, step):
        component = self.component(step)
        faces, tool = self.faces(component, step), self.tool(component, step.get("tool"))
        features = component.features.splitFaceFeatures
        make = features.createInput(self.collection(faces), tool, flag(step.get("extend", True), "extend"))
        self.made(True, features, make, step, component)

    def do_combine(self, step):
        component = self.component(step)
        target, tools = self.body(component, point(step.get("target"), "target")), self.bodies(component, step, "tools")
        if target in tools:
            raise Refused("the target is one of the tools")
        how = {name: OPERATIONS[name] for name in ("join", "cut", "intersect")}
        features = component.features.combineFeatures
        make = features.createInput(target, self.collection(tools))
        operation = choice(step.get("operation", "join"), how, "operation")
        self.put(make, "operation", getattr(self.fusion.FeatureOperations, operation))
        self.put(make, "isKeepToolBodies", flag(step.get("keep_tools", False), "keep_tools"))
        self.made(True, features, make, step, component)

    def do_scale(self, step):
        component, factor = self.component(step), step.get("factor")
        each = factor if isinstance(factor, list) else [factor]
        if len(each) not in (1, 3):
            raise Refused("factor has to be one number, or three for x, y, and z")
        each = [self.real(number(one, "factor", 0.01, 100)) for one in each]
        bodies = self.collection(self.bodies(component, step))
        features = component.features.scaleFeatures
        make = features.createInput(bodies, self.anchor(component, point(step.get("at", [0, 0, 0]), "at")), each[0])
        self.made(len(each) == 1 or make.setToNonUniform(*each), features, make, step, component)

    def do_sweep(self, step):
        profile, component, surface = self.shape(step)
        path = self.path(component, step.get("path"))
        rail = self.path(component, step["rail"], "rail") if "rail" in step else None
        features, ways = component.features.sweepFeatures, self.fusion.SweepOrientationTypes
        make = features.createInput(profile, path, self.operation(step))
        if surface:
            self.put(make, "isSolid", False)
        for key, option in (("twist", "twistAngle"), ("taper", "taperAngle")):
            if key in step:
                self.put(make, option, self.angle(number(step[key], key)))
        names = {"perpendicular": "PerpendicularOrientationType", "parallel": "ParallelOrientationType"}
        if "orientation" in step:
            self.put(make, "orientation", getattr(ways, choice(step["orientation"], names, "orientation")))
        if rail is not None:
            self.put(make, "guideRail", rail)
        self.made(True, features, make, step, component)

    def do_loft(self, step):
        component, sections = self.component(step), entries(step.get("sections"), "sections", 50)
        if len(sections) < 2:
            raise Refused("a loft needs at least two sections")
        if "rails" in step and "center_line" in step:
            raise Refused("a loft can have either rails or a center line")
        features = component.features.loftFeatures
        make = features.createInput(self.operation(step))
        if flag(step.get("surface", False), "surface"):
            self.put(make, "isSolid", False)
        for place, given in enumerate(sections, 1):
            self.section(component, make, given, place, place in (1, len(sections)))
        guides = make.centerLineOrRails
        if "center_line" in step:
            guides.addCenterLine(self.path(component, step["center_line"], "center_line"))
        for rail in entries(step["rails"], "rails", 50) if "rails" in step else []:
            guides.addRail(self.path(component, rail, "a rail"))
        self.made(True, features, make, step, component)

    def section(self, component, make, given, place, outer):
        """Add one section of a loft, with how the loft leaves it when it's the first or the last one."""
        what = f"section {place}"
        kinds = [kind for kind in LOFT_ENDS if isinstance(given, dict) and kind in given]
        if len(kinds) != 1:
            raise Refused(f"{what} has to have exactly one of: {', '.join(LOFT_ENDS)}")
        kind = kinds[0]
        fields(given, what, (kind,), ("end", "weight", "angle") + (("profile",) if kind == "sketch" else ()))
        if not outer and (kind == "point" or {"end", "weight", "angle"} & set(given)):
            raise Refused(f"{what}: only the first and the last section can be a point or have an end")
        if kind == "sketch":
            if given.get("profile") in ("all", "text"):
                raise Refused(f"{what} has to be one area")
            entity = self.area(component, given)
        else:
            spot = point(given[kind], kind)
            entity = self.face(component, spot) if kind == "face" else self.dot(component, spot)
        added = make.loftSections.add(entity)
        if added is None:
            raise Refused(f"Fusion refused {what}")
        end = given.get("end", "sharp" if kind == "point" else "free")
        how, values = choice(end, LOFT_ENDS[kind], "end"), []
        if end == "direction":
            values.append(self.angle(number(given.get("angle", 0), "angle", -180, 180)))
        elif "angle" in given:
            raise Refused(f"{what}: only the end \"direction\" has an angle")
        if end not in ("free", "sharp"):
            values.append(self.real(number(given.get("weight", 1), "weight", 0.01, 100)))
        elif "weight" in given:
            raise Refused(f"{what}: the end {end!r} has no weight")
        if outer and (values or "end" in given) and getattr(added, how)(*values) is False:
            raise Refused(f"Fusion refused the end of {what}")

    def do_patch(self, step):
        component = self.component(step)
        picked = self.curves(component, step.get("curves"), "curves")
        features = component.features.patchFeatures
        make = features.createInput(picked[0] if len(picked) == 1 else self.collection(picked), self.operation(step))
        names = {"connected": "ConnectedSurfaceContinuityType", "tangent": "TangentSurfaceContinuityType",
                 "curvature": "CurvatureSurfaceContinuityType"}
        if "meets" in step:
            self.put(make, "continuity", getattr(self.fusion.SurfaceContinuityTypes, choice(step["meets"], names, "meets")))
        self.made(True, features, make, step, component)

    def do_trim(self, step):
        component = self.component(step)
        spots = [point(given, "a point on a piece") for given in entries(step.get("remove"), "remove")]
        tool, features = self.tool(component, step.get("tool")), component.features.trimFeatures
        make = features.createInput(tool)

        def holds(piece, spot):
            return any(self.on_surface(face, spot) for face in piece.faces)
        self.choose(make, spots, holds, whole=False)
        self.made(True, features, make, step, component)

    def do_boundary_fill(self, step):
        component = self.component(step)
        spots = [point(given, "a point in a space") for given in entries(step.get("fill"), "fill")]
        tools = [self.tool(component, given) for given in entries(step.get("tools"), "tools", 50)]
        features, inside = component.features.boundaryFillFeatures, self.fusion.PointContainment.PointInsidePointContainment
        make = features.createInput(self.collection(tools), self.operation(step))
        self.choose(make, spots, lambda space, spot: space.pointContainment(spot) == inside, whole=True)
        self.made(True, features, make, step, component)

    def choose(self, make, spots, holds, whole):
        """Select the cells that have the given points, and no others."""
        try:
            cells = [make.bRepCells.item(n) for n in range(make.bRepCells.count)]
            chosen = []
            for xyz in spots:
                here = [cell for cell in cells if holds(cell.cellBody, self.at(xyz))]
                if len(here) != 1:
                    raise Refused(f"{len(here)} pieces are at {self.mm(xyz)}; give a point of exactly one")
                chosen.append(here[0])
            if not whole and all(cell in chosen for cell in cells):
                raise Refused("this would take every piece away")
            for cell in cells:
                cell.isSelected = cell in chosen
        except BaseException:
            make.cancel()  # Fusion holds the design until the step is made or given up
            raise

    def do_extend(self, step):
        component = self.component(step)
        names = {"natural": "NaturalSurfaceExtendType", "tangent": "TangentSurfaceExtendType",
                 "perpendicular": "PerpendicularSurfaceExtendType"}
        how = getattr(self.fusion.SurfaceExtendTypes, choice(step.get("way", "natural"), names, "way"))
        edges, distance = self.edges(component, step), self.real(size(step.get("distance"), "distance") / 10.0)
        features = component.features.extendFeatures
        self.made(True, features, features.createInput(edges, distance, how, False), step, component)

    def do_remove(self, step):
        component = self.component(step)
        self.made(True, component.features.removeFeatures, self.body(component, point(step.get("body"), "body")), step, component)

    def do_stitch(self, step):
        component = self.component(step)
        bodies = self.bodies(component, step)
        if any(body.isSolid for body in bodies):
            raise Refused("only surface bodies can be stitched")
        near = self.real(size(step.get("tolerance", 0.1), "tolerance") / 10.0)
        features = component.features.stitchFeatures
        self.made(True, features, features.createInput(self.collection(bodies), near, self.operation(step)), step, component)

    def do_thicken(self, step):
        component = self.component(step)
        if ("faces" in step) == ("bodies" in step):
            raise Refused("a thicken needs either faces or whole surface bodies")
        picked = self.faces(component, step) if "faces" in step else self.bodies(component, step)
        if "bodies" in step and any(body.isSolid for body in picked):
            raise Refused("only a surface body can be thickened whole; give the faces of a solid one by one")
        thick = number(step.get("thickness"), "thickness")
        if not thick:
            raise Refused("thickness has to be other than 0")
        features = component.features.thickenFeatures
        make = features.createInput(self.collection(picked), self.real(thick / 10.0),
                                    flag(step.get("symmetric", False), "symmetric"), self.operation(step), False)
        self.made(True, features, make, step, component)

    @staticmethod
    def sizes(component):
        return [(body.volume, body.area) for body in component.bRepBodies]

    def do_offset_face(self, step):
        component = self.component(step)
        faces, distance = self.faces(component, step), number(step.get("distance"), "distance")
        if not distance:
            raise Refused("distance has to be other than 0")
        features, before = component.features.offsetFacesFeatures, self.sizes(component)
        make = features.createInput(self.collection(faces), self.real(distance / 10.0))
        self.made(True, features, make, step, component)
        if self.sizes(component) == before:
            raise Refused("the step moves no face")

    def do_delete_face(self, step):
        component = self.component(step)
        faces = self.collection(self.faces(component, step))
        self.made(True, component.features.deleteFaceFeatures, faces, step, component)

    def side(self, given, what):
        """(the placement, where the joint holds it): a flat face's center, an edge, or a point of a placed component."""
        kinds = [kind for kind in ("face", "edge", "point") if isinstance(given, dict) and kind in given]
        if len(kinds) != 1:
            raise Refused(f"{what} has to have of, and exactly one of face, edge, and point")
        fields(given, what, ("of", kinds[0]))
        placement, component = self.known(self.placed, given["of"], "placed component")
        spot = point(given[kinds[0]], what)
        geometry, keys = self.fusion.JointGeometry, self.fusion.JointKeyPointTypes
        if kinds[0] == "face":
            face = self.flat_face(component, spot).createForAssemblyContext(placement)
            made = geometry.createByPlanarFace(face, None, keys.CenterKeyPoint)
        elif kinds[0] == "edge":
            edge, curves = self.edge(component, spot), self.core.Curve3DTypes
            straight = edge.geometry.curveType == curves.Line3DCurveType
            made = geometry.createByCurve(edge.createForAssemblyContext(placement),
                                          keys.MiddleKeyPoint if straight else keys.CenterKeyPoint)
        else:
            made = geometry.createByPoint(self.anchor(component, spot).createForAssemblyContext(placement))
        if made is None:
            raise Refused(f"Fusion can't put a joint at {what}")
        return placement, made

    def motion(self, make, step):
        """Set how the parts can move. Gives the limits to set once the joint is there."""
        kind = step.get("kind", "rigid")
        choice(kind, JOINTS, "kind")
        how, needed, channels = JOINTS[kind]
        strange = {"axis", "slide", "pitch", "yaw"} & set(step) - set(needed)
        if strange:
            raise Refused(f"a {kind} joint has no {', '.join(sorted(strange))}")
        ways = [choice(step.get(key, usual), DIRECTIONS, key) for key, usual in needed.items()]
        if len(set(ways)) != len(ways):
            raise Refused(f"{' and '.join(needed)} have to be different directions")
        limits, wanted = step.get("limits", {}), []
        fields(limits, "limits", (), tuple(channels))
        for channel, ends in limits.items():
            if not isinstance(ends, list) or len(ends) != 2 or ends == [None, None]:
                raise Refused(f"the limits of {channel} have to be [lowest, highest]; one of them can be null")
            low, high = [None if end is None else number(end, channel) for end in ends]
            if None not in (low, high) and low >= high:
                raise Refused(f"the lowest {channel} has to be below the highest")
            wanted.append((channels[channel], [None if end is None else end / 10.0 if channel in SLIDES else math.radians(end)
                                               for end in (low, high)]))
        if getattr(make, how)(*[getattr(self.fusion.JointDirections, way) for way in ways]) is False:
            raise Refused("Fusion refused that motion")
        return wanted

    def limit(self, joint, wanted):
        for channel, ends in wanted:
            limits = getattr(joint.jointMotion, channel)
            for name, end in zip(("Minimum", "Maximum"), ends):
                if end is None:
                    continue
                value = name.lower() + "Value"
                self.put(limits, f"is{name}ValueEnabled", True)
                self.put(limits, value, end)
                if getattr(limits, f"is{name}ValueEnabled") is not True or abs(getattr(limits, value) - end) > 1e-9:
                    raise Refused(f"Fusion didn't take the {name.lower()} of {channel}")

    def do_joint(self, step):
        """The first side moves to the second one, as in Fusion's own dialog."""
        self.on_top(step)
        (one, first), (two, second) = self.side(step.get("one"), "one"), self.side(step.get("two"), "two")
        if one == two:
            raise Refused("one and two are the same placed component")
        joints = self.design.rootComponent.joints
        make = joints.createInput(first, second)
        wanted = self.motion(make, step)
        self.put(make, "isFlipped", flag(step.get("flip", False), "flip"))
        self.put(make, "offset", self.real(number(step.get("offset", 0), "offset") / 10.0))
        self.put(make, "angle", self.angle(number(step.get("angle", 0), "angle", -360, 360)))
        self.limit(self.made(True, joints, make, step, self.design.rootComponent, table=self.joints), wanted)

    def do_as_built_joint(self, step):
        """A joint that leaves the parts where they are."""
        self.on_top(step)
        rigid = step.get("kind", "rigid") == "rigid"
        one, _ = self.known(self.placed, step.get("one"), "placed component")
        if rigid == ("at" in step):
            raise Refused("an as-built joint needs at, but not when it's rigid")
        two, _ = self.known(self.placed, step.get("two"), "placed component")
        if one == two:
            raise Refused("one and two are the same placed component")
        where = None if rigid else self.side(step["at"], "at")[1]
        joints = self.design.rootComponent.asBuiltJoints
        make = joints.createInput(one, two, where)
        wanted = self.motion(make, step)
        self.limit(self.made(True, joints, make, step, self.design.rootComponent, table=self.joints), wanted)

    def do_rigid_group(self, step):
        self.on_top(step)
        found = []
        for name in entries(step.get("of"), "of"):
            placement, _ = self.known(self.placed, name, "placed component")
            if placement in found:
                raise Refused("a placed component is in the group twice")
            found.append(placement)
        if len(found) < 2:
            raise Refused("a rigid group needs at least two placed components")
        if self.design.rootComponent.rigidGroups.add(self.collection(found), True) is None:
            raise Refused("Fusion made nothing of it")

    # Sheet metal. The repository shows what Fusion states about these steps once they are there, but
    # not the calls that make them. So the fields are read and checked, and then the step is refused.

    @staticmethod
    def unproven(what):
        raise Refused(f"the fields are fine, but the call with which an add-in makes {what} isn't confirmed yet, "
                      "so it can't be drawn here; draw it by hand")

    def do_base_flange(self, step):
        self.area(self.component(step), step)
        choice(step.get("side", "one"), {"one": 0, "two": 1}, "side")
        self.unproven("a base flange")

    def do_edge_flange(self, step):
        self.edges(self.component(step), step)
        size(step.get("height"), "height")
        number(step.get("angle", 90), "angle", 1, 179)
        choice(step.get("position", "inside"), {"outside": 1, "inside": 2, "start-edge": 3, "tangent": 4}, "position")
        flag(step.get("flip", False), "flip")
        self.unproven("an edge flange")

    def do_bend(self, step):
        component = self.component(step)
        self.flat_face(component, point(step.get("face"), "face"))
        self.sketch_curve(component, step.get("line"))
        number(step.get("angle", 90), "angle", 1, 179)
        flag(step.get("flip", False), "flip")
        self.unproven("a bend")

    def do_unfold(self, step):
        component = self.component(step)
        self.flat_face(component, point(step.get("face"), "face"))
        if any(face.geometry.surfaceType != self.core.SurfaceTypes.CylinderSurfaceType
               for face in self.faces(component, step, "bends")):
            raise Refused("bends has to have points on the round faces of bends")
        self.unproven("an unfold")

    def do_refold(self, step):
        self.own(self.features, step.get("of"), "unfold", self.component(step))
        self.unproven("a refold")

    def matrix(self, turn, by):
        """A turn about x, y, or z through a point, then a shift by `by` cm: (Fusion's matrix, its rows)."""
        rows = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        around = [0.0, 0.0, 0.0]
        if turn is not None:
            fields(turn, "turn", ("axis", "angle"), ("at",))
            choice(turn["axis"], AXES, "axis")
            angle = math.radians(number(turn["angle"], "angle", -360, 360))
            around = point(turn.get("at", [0, 0, 0]), "at")
            one = ("xyz".index(turn["axis"]) + 1) % 3
            two = (one + 1) % 3
            rows[one][one] = rows[two][two] = math.cos(angle)
            rows[one][two], rows[two][one] = -math.sin(angle), math.sin(angle)
        for n, row in enumerate(rows):
            row.append(by[n] + around[n] - sum(row[k] * around[k] for k in range(3)))
        placed = self.core.Matrix3D.create()
        for n, row in enumerate(rows):
            for k, cell in enumerate(row):
                if not placed.setCell(n, k, cell):
                    raise Refused("Fusion refused that placement")
        return placed, rows

    def center(self, body):
        found = body.getPhysicalProperties(self.fusion.CalculationAccuracy.VeryHighCalculationAccuracy).centerOfMass
        return [found.x, found.y, found.z]

    def do_move(self, step):
        component = self.component(step)
        bodies, copies = self.bodies(component, step), flag(step.get("copy", False), "copy")
        moves = "by" in step or "turn" in step
        if not moves and not copies:
            raise Refused("a move needs by, turn, or both")
        where, rows = self.matrix(step.get("turn"), point(step.get("by", [0, 0, 0]), "by"))
        if copies:
            pasted = self.made(True, component.features.copyPasteBodies, self.collection(bodies), step, component, not moves)
            bodies = [pasted.bodies.item(n) for n in range(pasted.bodies.count)]
        if not moves:
            return
        solids = [body for body in bodies if body.isSolid]
        before = [self.center(body) for body in solids]
        features = component.features.moveFeatures
        make = features.createInput2(self.collection(bodies))
        self.made(make.defineAsFreeMove(where), features, make, step, component)
        for body, old in zip(solids, before):
            wanted = [sum(row[k] * old[k] for k in range(3)) + row[3] for row in rows]
            if math.dist(self.center(body), wanted) > NEAR_CM:
                raise Refused("Fusion moved a body to another place than the step says")

    def made(self, ok, features, make, step, component, keep=True, table=None):
        """Add a step to the timeline, and refuse it when Fusion doesn't draw it."""
        if not ok:
            raise Refused("Fusion refused these values")
        feature = features.add(make)
        if feature is None:
            raise Refused("Fusion made nothing of it")
        if getattr(feature, "healthState", None) == self.fusion.FeatureHealthStates.ErrorFeatureHealthState:
            raise Refused("Fusion marks the step as failed: " + (feature.errorOrWarningMessage or "it gave no reason"))
        if keep:
            self.keep(step, self.features if table is None else table, feature, component)
        return feature


STEPS = {  # name: (what draws it, the fields it can have beside do, id, and in)
    "component": (Builder.do_component, {"at", "turn"}),
    "place": (Builder.do_place, {"component", "at", "turn"}),
    "sketch": (Builder.do_sketch, {"on", "draw"}),
    "extrude": (Builder.do_extrude, {"sketch", "distance", "operation", "taper", "symmetric", "profile", "curves", "surface",
                                       "distance2", "through", "to", "flip", "bodies", "wall"}),
    "revolve": (Builder.do_revolve, {"sketch", "axis", "angle", "operation", "profile", "curves", "surface"}),
    "fillet": (Builder.do_fillet, {"edges", "radius"}),
    "chamfer": (Builder.do_chamfer, {"edges", "distance", "distance2"}),
    "hole": (Builder.do_hole, {"at", "diameter", "depth", "through", "to", "tip", "counterbore", "countersink"}),
    "thread": (Builder.do_thread, {"faces", "type", "size", "class", "modeled", "left", "length", "offset", "from"}),
    "rectangular-pattern": (Builder.do_rectangular_pattern, {"of", "axis", "count", "spacing", "axis2", "count2", "spacing2"}),
    "circular-pattern": (Builder.do_circular_pattern, {"of", "axis", "count", "angle"}),
    "mirror": (Builder.do_mirror, {"of", "plane"}),
    "path-pattern": (Builder.do_path_pattern, {"of", "path", "count", "spacing", "start", "turn", "flip", "symmetric"}),
    "plane": (Builder.do_plane, {"from", "offset", "axis", "round", "angle", "between", "points", "edges", "curve", "part"}),
    "axis": (Builder.do_axis, {"edge", "points", "between", "round", "square_to"}),
    "shell": (Builder.do_shell, {"faces", "bodies", "inside", "outside"}),
    "draft": (Builder.do_draft, {"faces", "plane", "angle", "flip"}),
    "split-body": (Builder.do_split_body, {"bodies", "tool", "extend"}),
    "split-face": (Builder.do_split_face, {"faces", "tool", "extend"}),
    "combine": (Builder.do_combine, {"target", "tools", "operation", "keep_tools"}),
    "scale": (Builder.do_scale, {"bodies", "at", "factor"}),
    "move": (Builder.do_move, {"bodies", "by", "turn", "copy"}),
    "sweep": (Builder.do_sweep, {"sketch", "profile", "path", "rail", "operation", "twist", "taper", "orientation", "curves",
                                   "surface"}),
    "loft": (Builder.do_loft, {"sections", "rails", "center_line", "operation", "surface"}),
    "patch": (Builder.do_patch, {"curves", "meets", "operation"}),
    "trim": (Builder.do_trim, {"tool", "remove"}),
    "extend": (Builder.do_extend, {"edges", "distance", "way"}),
    "boundary-fill": (Builder.do_boundary_fill, {"tools", "fill", "operation"}),
    "remove": (Builder.do_remove, {"body"}),
    "stitch": (Builder.do_stitch, {"bodies", "tolerance", "operation"}),
    "thicken": (Builder.do_thicken, {"faces", "bodies", "thickness", "symmetric", "operation"}),
    "offset-face": (Builder.do_offset_face, {"faces", "distance"}),
    "delete-face": (Builder.do_delete_face, {"faces"}),
    "joint": (Builder.do_joint, {"one", "two", "kind", "axis", "slide", "pitch", "yaw", "limits", "flip", "offset", "angle"}),
    "as-built-joint": (Builder.do_as_built_joint, {"one", "two", "at", "kind", "axis", "slide", "pitch", "yaw", "limits"}),
    "rigid-group": (Builder.do_rigid_group, {"of"}),
    "base-flange": (Builder.do_base_flange, {"sketch", "profile", "side"}),
    "edge-flange": (Builder.do_edge_flange, {"edges", "height", "angle", "position", "flip"}),
    "bend": (Builder.do_bend, {"face", "line", "angle", "flip"}),
    "unfold": (Builder.do_unfold, {"face", "bends"}),
    "refold": (Builder.do_refold, {"of"}),
}


def look_over(steps):
    """Refuse what can be told without Fusion before a design is opened for it."""
    for place, step in enumerate(entries(steps, "steps", MOST_STEPS), 1):
        kind = step.get("do") if isinstance(step, dict) else None
        if not isinstance(kind, str) or kind not in STEPS:
            raise Refused(f"step {place}: {kind!r} is not a step this can draw; it can draw: {', '.join(STEPS)}")
        unknown = set(step) - STEPS[kind][1] - {"do", "id", "in"}
        if unknown:
            raise Refused(f"step {place} ({kind}): unknown field {', '.join(sorted(unknown))}")


def measured(design):
    rows = []
    for component in design.allComponents:
        for body in component.bRepBodies:
            rows.append({"component": component.name, "name": body.name, "volume_mm3": round(body.volume * 1000, 4),
                         "area_mm2": round(body.area * 100, 4)})
    return rows


def build(app, job, base_folder):
    """Draw the job's steps in a new design and save it as a .f3d file below the base folder.

    Returns {"file", "steps", "bodies"}. The new design is app.activeDocument and stays open. Raises
    Refused with the reason; then the new design is closed again and there is no file.
    """
    import adsk.core as core
    import adsk.fusion as fusion
    look_over(job.get("steps"))
    base, path = target_path(job, base_folder)
    document = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        design = fusion.Design.cast(document.products.itemByProductType("DesignProductType"))
        design.designType = fusion.DesignTypes.ParametricDesignType
        builder = Builder(core, fusion, design)
        for place, step in enumerate(job["steps"], 1):
            try:
                STEPS[step["do"]][0](builder, step)
            except Refused as why:
                raise Refused(f"step {place} ({step['do']}): {why}") from None
            except (AttributeError, TypeError) as why:  # a call that this version doesn't have, or that takes other things
                raise Refused(f"step {place} ({step['do']}): this version of Fusion doesn't take the step from an add-in: "
                              + " ".join(str(why).split())) from None
            except RuntimeError as why:  # how Fusion says no
                raise Refused(f"step {place} ({step['do']}): Fusion says: {' '.join(str(why).split())}") from None
        bodies = measured(design)
        if not bodies:
            raise Refused("the steps leave no body")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        export = design.exportManager
        if not export.execute(export.createFusionArchiveExportOptions(path)) or not os.path.isfile(path):
            raise Refused("Fusion did not write the .f3d file")
        return {"file": os.path.relpath(path, base).replace(os.sep, "/"), "steps": design.timeline.count, "bodies": bodies}
    except BaseException:
        document.close(False)
        raise
