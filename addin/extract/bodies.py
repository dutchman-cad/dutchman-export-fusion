"""Reads each solid body's mass properties from Fusion's physicalProperties, and each surface body's
area."""

import math
import time
from array import array
from types import SimpleNamespace

from . import progress, units
from .appearance import PICTURES, MAX_FACE_COLORS, body_look, body_texture_note, colored_faces, face_looks
from .common import component_key, items, type_name
from .screen_colors import ScreenColors

BLACK = (0, 0, 0)

# For some solids with spline faces Fusion's volume is off by up to about 7e-4 at every accuracy, and
# fine meshes of them settle on another one. Some imported solids have edges without a curve; there it was off by
# 4e-3. These are the limits for measuring that.
MESH_TOLERANCES = 1e-5, 1e-6  # in cm, the coarse one first
MESHES_AGREE = 1e-4           # how far apart the two may be, as a part of the volume
MESH_MATTERS = 2e-5           # a mesh that is no further from Fusion's volume tells nothing new
MESH_SECONDS = 60.0           # for all bodies of a design together
EDGE_SECONDS = 240.0          # beside that, for solids with an edge without a curve, whose numbers are often wrong
CENTER_MATTERS = 1e-4         # the same for its center, as a part of the body's size
SAME_BOX = 1e-6               # in cm, how far the boxes of two copies may differ in size
MESH_TRIANGLES = 2_000_000    # the most that the coarse mesh may have


def _properties(body):
    """Mass properties at the highest accuracy Fusion offers, else its default.

    For some solid bodies Fusion states the area at the highest accuracy, and a volume of zero.
    Zero isn't a measurement: the volume and the center then come from the next accuracy that
    gives a volume, and the area stays the most accurate one."""
    try:
        import adsk.fusion  # type: ignore

        levels = adsk.fusion.CalculationAccuracy
        best = body.getPhysicalProperties(levels.VeryHighCalculationAccuracy)
    except Exception:
        return body.physicalProperties
    if not getattr(body, "isSolid", False) or best.volume > 0:
        return best
    for name in ("HighCalculationAccuracy", "MediumCalculationAccuracy", "LowCalculationAccuracy"):
        try:
            props = body.getPhysicalProperties(getattr(levels, name))
            if props.volume > 0:
                return SimpleNamespace(volume=props.volume, area=best.area, centerOfMass=props.centerOfMass)
        except Exception:
            continue
    return best


def _bounds(body):
    """The body's box in its component's own space, or None when Fusion doesn't give one."""
    try:
        box = body.boundingBox
        return [units.point3_mm(box.minPoint), units.point3_mm(box.maxPoint)]
    except Exception:
        return None


def _mesh_center(body, tolerance, most=None, check=lambda: None):
    """(volume, center, area) of the body's triangle mesh in cm, in the same space as its mass properties.

    Raises ValueError for a mesh of more than `most` triangles. `check` is called now and then, and
    can raise to stop a long one."""
    check()
    calculator = body.meshManager.createMeshCalculator()
    calculator.surfaceTolerance = tolerance
    mesh = calculator.calculate()
    check()
    # Arrays, because a fine mesh has millions of numbers.
    corners = array("q", mesh.nodeIndices)
    if most is not None and len(corners) // 3 > most:
        raise ValueError(most)
    flat = array("d", mesh.nodeCoordinatesAsDouble)
    base = flat[:3]  # near the body, so that a body far from the origin loses no digits
    for k in range(3):
        flat[k::3] = array("d", (value - base[k] for value in flat[k::3]))
    volume, moment, area = 0.0, [0.0, 0.0, 0.0], 0.0
    for i in range(0, len(corners), 3):
        if i % 300_000 == 0:
            check()
        a, b, c = (flat[3 * n:3 * n + 3] for n in corners[i:i + 3])
        part = (a[0] * (b[1] * c[2] - b[2] * c[1]) + a[1] * (b[2] * c[0] - b[0] * c[2])
                + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
        volume += part
        u, v = [q - p for p, q in zip(a, b)], [q - p for p, q in zip(a, c)]
        area += math.hypot(u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]) / 2.0
        for k in range(3):
            moment[k] += part * (a[k] + b[k] + c[k]) / 4.0
    return abs(volume), [base[k] + moment[k] / volume for k in range(3)], area


class MeshVolumes:
    """The volume, center, and area that fine meshes give for solids with spline faces, where they show that
    Fusion's own volume is imprecise, and for solids that have an edge without a curve. One of these serves a whole export: it measures no shape twice, and stops after
    MESH_SECONDS in all, and after EDGE_SECONDS for the solids with such an edge."""

    def __init__(self, clock=time.monotonic, seconds=None):
        self._clock = clock
        self._left = {False: MESH_SECONDS, True: EDGE_SECONDS} if seconds is None else {False: seconds, True: seconds}
        self._known = {}  # component, volume, and area -> [(the body's box, what was found)]

    def of(self, body, component, props):
        """(volume, center, area) in cm to compare with beside the stated ones, or None. Never raises an error."""
        began, bare = self._clock(), False
        try:
            stated = float(props.volume)
            if not stated > 0:
                return None
            # Copies of a body in one component have the same numbers up to rounding.
            key = component_key(component), f"{stated:.9g}", f"{float(props.area):.9g}"
            box, center = _corners(body), _point(props.centerOfMass)
            known = self._known.setdefault(key, [])
            for other, found in known:
                if found is None:
                    return None
                middle = _center_of_copy(other, box, found[1], center)
                if middle is not None:
                    return found[0], middle, found[2]
            known.append((box, None))  # also when it fails below
            bare = has_edge_without_curve(body)
            if self._left[bare] > 0 and (bare or _has_spline_face(body)):
                known[-1] = box, self._measure(body, stated, center, began, began + self._left[bare])
            return known[-1][1]
        except Exception:  # Fusion makes no mesh of it, or it takes too long
            return None
        finally:
            self._left[bare] -= self._clock() - began

    def _measure(self, body, stated, center, began, until):
        def check():
            progress.current().check()
            if self._clock() > until:
                raise TimeoutError
        coarse, fine = MESH_TOLERANCES
        first, *_ = _mesh_center(body, coarse, MESH_TRIANGLES, check)
        # The number of triangles grows as the tolerance shrinks, and nothing stops Fusion within a mesh.
        now = self._clock()
        if now + (now - began) * coarse / fine > until:
            return None
        second, *rest = _mesh_center(body, fine, check=check)
        if abs(first - second) > MESHES_AGREE * second:
            return None
        if abs(second - stated) <= MESH_MATTERS * stated and math.dist(rest[0], center) <= CENTER_MATTERS * _size(body):
            return None
        return (second, *rest)


def _point(point):
    return [float(point.x), float(point.y), float(point.z)]


def _corners(body):
    return _point(body.boundingBox.minPoint), _point(body.boundingBox.maxPoint)


def _size(body):
    return math.dist(*_corners(body))


def _center_of_copy(box, other, center, stated):
    """The center that a measured body with the box `box` has as the copy with the box `other`, or None when the
    copy is turned another way. A copy can be mirrored or turned by half a turn too. Its box doesn't show that,
    so on each axis the side counts on which Fusion's own center is."""
    (low, high), (low2, high2) = box, other
    if any(abs((b - a) - (d - c)) > SAME_BOX for a, b, c, d in zip(low, high, low2, high2)):
        return None
    return [min((c + at - a, d - (at - a)), key=lambda place: abs(place - said))
            for a, c, d, at, said in zip(low, low2, high2, center, stated)]


def _has_spline_face(body):
    return any(type_name(getattr(face, "geometry", None)) == "NurbsSurface"
               for face in items(getattr(body, "faces", None)))


def has_edge_without_curve(body):
    """Whether an edge of the solid has no curve. The faces beside it don't meet there, and the volume that Fusion
    states can then be off by more than for spline faces."""
    return any(getattr(edge, key, True) is None for edge in items(getattr(body, "edges", None))
               for key in ("evaluator", "geometry"))


def _center(body, props):
    """(center of mass in cm, what to say about it or None).

    For some solids Fusion states the component's origin at every accuracy, wherever they are, while
    volume and area are right. A center outside the body's box is wrong for certain. One at the origin
    is compared with a coarse mesh, which tells such a solid from one that really lies around it."""
    stated = [float(props.centerOfMass.x), float(props.centerOfMass.y), float(props.centerOfMass.z)]
    try:
        low, high = ([float(p.x), float(p.y), float(p.z)] for p in (body.boundingBox.minPoint, body.boundingBox.maxPoint))
    except Exception:  # without its box, nothing speaks against the center
        return stated, None
    size = math.dist(low, high)
    outside = any(v < a - 1e-3 * size or v > b + 1e-3 * size for v, a, b in zip(stated, low, high))
    if not outside and max(abs(v) for v in stated) > 1e-6:
        return stated, None
    try:
        if not outside and math.dist(_mesh_center(body, 1e-3 * size)[1], stated) <= 1e-2 * size:
            return stated, None
        volume, center, _ = _mesh_center(body, 1e-5 * size)
        # A mesh of another size than the body proves nothing.
        if abs(volume - props.volume) <= 1e-3 * props.volume:
            return center, "Fusion states a center of mass where it can't be; it was measured on a mesh of the body instead"
    except Exception:  # Fusion makes no mesh of it
        pass
    return stated, "the center of mass that Fusion states couldn't be confirmed with a mesh of the body, and may be wrong"


def uneven_note(component_name, bodies):
    return (f"Info: {component_name}: the placed copies of {', '.join(bodies)} show different "
            "colors. A part has one color, so the most frequent one is used.")


def _face_colors(body, component, color, opacity, opacities, colors, placements):
    """The `face_colors` of a body row, and what to say about the colors that are lost."""
    name = getattr(body, "name", "body")
    try:
        entries, lost, over, unsaid = face_looks(body, component, color, opacity, opacities, colors, placements)
    except Exception as exc:
        return [], [f"Info: {name}: the colors of single faces are not exported: {exc}"]
    notes = [f"Info: {name}: the colors of {count} {'face' if count == 1 else 'faces'} with an appearance "
             f"of their own are not exported: {reason}" for reason, count in lost.items()]
    if over:
        notes.append(f"Info: {name}: only {MAX_FACE_COLORS:,} faces get a color of their own; "
                     f"{over:,} more get the body's color")
    if unsaid and colored_faces(body):
        notes.append(f"Info: {name}: some of its faces have an appearance of their own; "
                     "a body rebuilt from its steps gets one color")
    return entries, notes


def _look(body, component, opacities, colors, placements, screen):
    """(opacity, color, whether placements differ, face colors, notes, whether the colors come from
    the screen) of a body. `screen` has the colors that Fusion's API can't tell."""
    opacity, color, differs = body_look(body, component, opacities, colors, placements)
    api_color = color
    read = screen.unsure(body, component, placements)
    if not read:
        faces, notes = _face_colors(body, component, color, opacity, opacities, colors, placements)
    else:
        color, found, notes, differs = screen.look(body, component, placements, colors)
        has_picture = body_texture_note(body, component, placements) is not None
        if (color == BLACK or any(shown == BLACK for shown, _ in found)) and has_picture:
            # The file has black for everything that a picture colors.
            color = api_color if color == BLACK else color
            found = [(shown, points) for shown, points in found if shown != BLACK]
        faces = [{"color": list(shown), "points_mm": points, **({"opacity": opacity} if opacity < 1 else {})}
                 for shown, points in found]
        # Keep the API's face colors, including picture averages and real
        # black, when the screen file used black for pictures.
        if has_picture:
            api_faces, _ = _face_colors(body, component, api_color, opacity, opacities, colors, placements)
            faces.extend(entry for entry in api_faces if entry not in faces)
        # A readable picture wins over the material reported by the screen
        # file. A gray fallback only fills a color that is still unknown.
        picture_note = body_texture_note(body, component, placements, colors=colors, color=api_color, include_gray=False)
        if picture_note or color is None:
            color = api_color
    note = body_texture_note(body, component, placements, colors=colors, color=color)
    if note:
        notes.append(note)
    return opacity, color, differs, faces, notes, read


def placed_looks(component, placements, screen):
    """Each solid body's (opacity, color, face colors, whether these are from the screen) as the
    exported assembly shows it, by name, and the names of the bodies whose placed copies show
    different colors."""
    looks, uneven, opacities = {}, [], {}
    colors = {PICTURES: getattr(screen, "picture_colors", {})}
    for body in items(getattr(component, "bRepBodies", None)):
        try:
            if getattr(body, "isSolid", True):
                opacity, color, differs, faces, _, read = _look(body, component, opacities, colors, placements, screen)
                looks[str(body.name)] = opacity, color, faces, read
                note = body_texture_note(body, component, placements, colors=colors, color=color)
                if note:
                    screen.picture_note(note)
                if differs:
                    uneven.append(str(body.name))
        except Exception:
            continue  # what was read from its own design stays
    return looks, uneven


def apply_looks(rows, looks):
    """Give body rows, or the bodies of a stored shape, the looks that the assembly shows."""
    for row in rows:
        if row.get("kind") == "mesh" or row.get("name") not in looks:
            continue
        opacity, color, faces, *read = looks[row["name"]]
        # Which faces differ depends on the body's look. A stored shape's faces aren't listed.
        before = row.get("opacity", 1), tuple(row.get("color") or ())
        if "step_text" not in row and (any(read) or before != (opacity, tuple(color or before[1]))):
            row.pop("face_colors", None)
            if faces:
                row["face_colors"] = faces
        row.pop("opacity", None)
        if opacity < 1:
            row["opacity"] = opacity
        if color:
            row["color"] = list(color)


def body_numbers(body, component, meshes):
    """What a body of the rebuilt part is compared with, in the component's own space, and what to say
    about its center or None."""
    props = _properties(body)
    center, doubt = _center(body, props)
    row = {
        "volume_mm3": float(props.volume) * units.CM3_TO_MM3,
        "area_mm2": float(props.area) * units.CM2_TO_MM2,
        "center_of_mass_mm": [units.cm_to_mm(v) for v in center],
    }
    bounds = _bounds(body)
    if bounds:
        row["bounds_mm"] = bounds
    meshed = meshes.of(body, component, props)
    if meshed is not None:
        volume, middle, area = meshed
        row["mesh_volume_mm3"] = volume * units.CM3_TO_MM3
        row["mesh_center_mm"] = [units.cm_to_mm(v) for v in middle]
        row["mesh_area_mm2"] = area * units.CM2_TO_MM2
        if has_edge_without_curve(body):
            row["edge_without_curve"] = True
    return row, doubt


def extract_bodies(design, ctx):
    components = items(design.allComponents)
    if len(components) > 1:
        ctx.warn("the design has more than one component; body properties are in each component's own space")
    out = []
    # Two designs can each have an appearance with the same ID and name, so each gets its own caches.
    caches = {}
    # A part of an assembly states where the assembly places it, by component key.
    placements = getattr(design, "placements", None)
    # The parts of an assembly share the files that the colors on screen are read from.
    shared = getattr(design, "screen", None)
    screen = shared or ScreenColors(design)
    # They share the time for fine meshes too.
    meshes = getattr(design, "mesh_volumes", None) or MeshVolumes()
    if getattr(ctx, "without", None):  # the first reading has measured them, and its bodies stay
        meshes = MeshVolumes(seconds=0.0)
    for comp in components:
        here = placements.get(component_key(comp)) if placements else None
        opacities, colors = caches.setdefault(component_key(comp)[0], ({}, {PICTURES: getattr(screen, "picture_colors", {})}))
        uneven = []
        for body in items(comp.bRepBodies):
            if not getattr(body, "isSolid", True):
                continue
            try:
                numbers, doubt = body_numbers(body, comp, meshes)
                row = {
                    "name": str(body.name),
                    # A hidden body is still part of the design: it is written, then hidden.
                    "visible": bool(getattr(body, "isLightBulbOn", True)),
                    **numbers,
                }
                opacity, color, differs, faces, notes, _ = _look(body, comp, opacities, colors, here, screen)
                if opacity < 1:
                    row["opacity"] = opacity
                if color:
                    row["color"] = list(color)
                if differs:
                    uneven.append(row["name"])
                if faces:
                    row["face_colors"] = faces
                out.append(row)
                if doubt:
                    ctx.warn(f"Info: {getattr(comp, 'name', 'part')}/{row['name']}: {doubt}")
                for note in notes:
                    ctx.warn(note)
            except Exception as exc:
                ctx.warn(f"{comp.name}/{getattr(body, 'name', 'body')}: its body measurements could not be exported: {exc}; its measurements are left out")
        if uneven:
            ctx.warn(uneven_note(comp.name, uneven))
    if shared is None:
        for note in screen.notes():
            ctx.warn(note)
    return out


def extract_surface_bodies(design, ctx):
    """Each surface body, listed apart from the solids: it has no volume and no center. A body
    without faces is loose curves, which come over as sketch curves."""
    out = []
    for comp in items(design.allComponents):
        for body in items(comp.bRepBodies):
            if getattr(body, "isSolid", True) or not items(getattr(body, "faces", None)):
                continue
            try:
                row = {"name": str(body.name), "visible": bool(getattr(body, "isLightBulbOn", True)),
                       "area_mm2": float(body.area) * units.CM2_TO_MM2}
            except Exception as exc:
                ctx.warn(f"Info: {getattr(comp, 'name', 'Component')}/{getattr(body, 'name', 'body')}: surface body not measured: {exc}")
                continue
            bounds = _bounds(body)
            if bounds:
                row["bounds_mm"] = bounds
            out.append(row)
    return out
