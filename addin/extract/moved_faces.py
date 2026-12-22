"""Reads Fusion's Move with a face selection.

Fusion's API returns such a step as a plain `Feature`: it names the moved faces, but only after the
step, and gives no distance or direction. So the faces are read just before and just after the step,
and the move is solved from where their surfaces went.

A face is a plain dict here, in mm: `t` (surface type), `area`, `box` ([low, high]), and, where the
surface has them, `o` (a point: on the plane, on the axis, the cone's tip, or the center), `n`
(the plane's normal, the axis, or the way the cone opens), `r` (radius), `r2` (a torus's tube), and
`k` (how fast a cone's radius grows along its axis). A moved face also has `out`, the outward normal
at `pick`, a point on it, both just before the step.
"""

import math

from . import units
from .common import items, native, type_name
from .features import Unsupported
from .geometry import cross, dot, normalize

TOL = 1e-4          # mm; a surface off by less is the same surface
TURN_TOL = 1e-7     # a direction off by less is the same direction (1e-4 mm over a meter)
AREA_TOL = 1e-4     # relative; Fusion measures areas again after a step
_INDEPENDENT = 1e-3  # normals closer to the ones already used say nothing new


def _norm(v):
    return math.sqrt(dot(v, v))


def _sub(a, b):
    return [x - y for x, y in zip(a, b)]


# Reading -----------------------------------------------------------------------------------------

def _surface(face):
    """The numbers that fix the face's surface, or {} for a surface that is only compared by shape."""
    geometry = face.geometry
    kind = type_name(geometry)
    if kind == "Plane":
        return {"o": units.point3_mm(geometry.origin), "n": normalize(units.vector3(geometry.normal))}
    if kind == "Sphere":
        return {"o": units.point3_mm(geometry.origin), "r": units.cm_to_mm(geometry.radius)}
    if kind not in ("Cylinder", "Cone", "Torus"):
        return {}
    origin, axis = units.point3_mm(geometry.origin), normalize(units.vector3(geometry.axis))
    if kind == "Torus":
        return {"o": origin, "n": axis, "r": units.cm_to_mm(geometry.majorRadius),
                "r2": units.cm_to_mm(geometry.minorRadius)}
    radius = units.cm_to_mm(geometry.radius)
    if kind == "Cylinder":
        return {"o": origin, "n": axis, "r": radius}
    # Which way the cone opens is measured at a point of the face, not taken from an angle's sign.
    offset = _sub(units.point3_mm(face.pointOnFace), origin)
    along = dot(offset, axis)
    slope = math.tan(abs(float(geometry.halfAngle)))
    if abs(along) < 1e-3 or slope < 1e-6:
        return {}
    grows = (_norm(_sub(offset, [along * a for a in axis])) - radius) / along
    if abs(abs(grows) - slope) > 1e-3 * max(1.0, slope):
        return {}
    way = 1 if grows > 0 else -1
    return {"o": [p - way * radius / slope * a for p, a in zip(origin, axis)],
            "n": [way * a for a in axis], "k": slope}


def _read_face(face, moved):
    box = face.boundingBox
    record = {"t": type_name(face.geometry), "area": float(face.area) * units.CM2_TO_MM2,
              "box": [units.point3_mm(box.minPoint), units.point3_mm(box.maxPoint)], **_surface(face)}
    if moved:
        ok, out = face.evaluator.getNormalAtPoint(face.pointOnFace)
        if not ok:
            raise Unsupported("the outside of a moved face can't be read")
        record.update(out=normalize(units.vector3(out)), pick=units.point3_mm(face.pointOnFace))
    numbers = [record["area"]]
    for value in record.values():
        numbers += [n for v in value for n in (v if isinstance(v, list) else [v])] if isinstance(value, list) else []
    if not all(math.isfinite(v) for v in numbers):
        raise Unsupported("a face has a size or position that isn't a number")
    return record


def _key(face):
    # A tempId is only unique within its body.
    return str(face.body.name), int(face.tempId)


def _read_faces(component, moved=()):
    faces = {}
    for body in items(component.bRepBodies):
        for face in items(body.faces):
            key = _key(face)
            if key in faces:
                raise Unsupported("two bodies have the same name, so its faces can't be told apart")
            faces[key] = _read_face(face, key in moved)
    return faces


# Solving -----------------------------------------------------------------------------------------

def _parallel(a, b):
    return _norm(cross(a, b)) <= TURN_TOL


def _same_shape(a, b):
    """The trimmed face has the same size; where it is doesn't count."""
    size = [_sub(f["box"][1], f["box"][0]) for f in (a, b)]
    return (a["t"] == b["t"] and _norm(_sub(*size)) <= TOL
            and abs(a["area"] - b["area"]) <= max(1e-3, AREA_TOL * a["area"]))


def _shift_rows(a, b):
    """What the face says about the move: rows (direction, distance along it)."""
    if a["t"] != b["t"] or ("o" in a) != ("o" in b):
        raise Unsupported("a moved face became another kind of surface")
    if "o" not in a:
        if not _same_shape(a, b) or _norm(_sub(_sub(b["box"][1], a["box"][1]), _sub(b["box"][0], a["box"][0]))) > TOL:
            raise Unsupported("a moved face changed its shape, so its move can't be read from it")
        shift = _sub(b["box"][0], a["box"][0])
    else:
        if any(abs(a[size] - b[size]) > TOL for size in ("r", "r2", "k") if size in a):
            raise Unsupported("a moved face changed its radius or angle, so it was not only moved")
        if "n" in a and (not _parallel(a["n"], b["n"]) or (a["t"] == "Cone" and dot(a["n"], b["n"]) < 0)):
            raise Unsupported("a moved face was turned; only a move along a straight line can be exported")
        shift = _sub(b["o"], a["o"])
    # A plane doesn't show a slide along itself, nor a cylinder one along its axis. The other surfaces
    # have a tip or a center, or are compared by their whole shape, and show the full shift.
    if a["t"] == "Plane" and "n" in a:
        directions = [a["n"]]
    elif a["t"] == "Cylinder" and "n" in a:
        seed = min(([1, 0, 0], [0, 1, 0], [0, 0, 1]), key=lambda v: abs(dot(v, a["n"])))
        across = normalize(cross(a["n"], seed))
        directions = [across, cross(a["n"], across)]
    else:
        directions = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    return [(d, dot(d, shift)) for d in directions]


def solve_move(pairs):
    """The shortest vector that explains every (before, after) pair of moved faces.

    The faces can leave part of the vector open: planes that all contain one direction, or cylinders
    that all run along it, slide on themselves when they move that way. The solid is bounded by those
    surfaces and by surfaces that stay, and none of them depends on that part, so every vector that
    fits gives the same solid, and the shortest one stands for all of them.
    """
    rows = [row for a, b in pairs for row in _shift_rows(a, b)]
    basis, vector = [], [0.0, 0.0, 0.0]
    while len(basis) < 3:
        # Take the direction that says most beyond the ones already used.
        best = None
        for direction, distance in rows:
            rest = list(direction)
            for used in basis:
                along = dot(rest, used)
                rest = [r - along * u for r, u in zip(rest, used)]
            if best is None or _norm(rest) > _norm(best[0]):
                best = rest, direction, distance
        if best is None or _norm(best[0]) < _INDEPENDENT:
            break
        rest, direction, distance = best
        length = _norm(rest)
        step = (distance - dot(direction, vector)) / length
        basis.append([r / length for r in rest])
        vector = [v + step * u for v, u in zip(vector, basis[-1])]
    if any(abs(dot(direction, vector) - distance) > TOL for direction, distance in rows):
        raise Unsupported("its faces didn't all move by the same distance in the same direction")
    if _norm(vector) <= TOL:
        raise Unsupported("none of its faces moved off its own surface")
    return [round(v, 9) + 0.0 for v in vector]


def _same_surface(a, b):
    """The face stayed on its own surface; it may have been extended or trimmed there."""
    if a["t"] != b["t"] or ("o" in a) != ("o" in b):
        return False
    if "o" not in a:  # nothing to compare but the face itself
        return _same_shape(a, b) and _norm(_sub(a["box"][0], b["box"][0])) <= TOL
    try:
        return all(abs(distance) <= TOL for _direction, distance in _shift_rows(a, b))
    except Unsupported:
        return False


def check_others(before, after, moved):
    """Refuse unless every face that wasn't moved is still on its own surface.

    Returns the ones that were extended or trimmed. Fusion can give a face a new id; it then has to
    lie on the surface of a face that is gone, one for one.
    """
    changed = []
    gone = [before[key] for key in before if key not in after]
    for key, face in after.items():
        if key in moved:
            continue
        old = before.get(key)
        if old is None:
            old = next((f for f in gone if _same_surface(f, face)), None)
            if old is None:
                raise Unsupported("a new face appeared that the move of the selected faces doesn't explain")
            gone = [f for f in gone if f is not old]
        elif not _same_surface(old, face):
            raise Unsupported("a face that wasn't selected changed its surface too, so this is more than a move")
        if (not _same_shape(old, face) or _norm(_sub(old["box"][0], face["box"][0])) > TOL):
            changed.append(old)
    if gone:
        raise Unsupported("a face disappeared in the move")
    return changed


# Stating it --------------------------------------------------------------------------------------

def _apart(a, b):
    """Whether the boxes around two moves, each face before and after, leave a gap."""
    return any(min(f["box"][0][i] for f in a) - max(f["box"][1][i] for f in b) > TOL
               or min(f["box"][0][i] for f in b) - max(f["box"][1][i] for f in a) > TOL for i in range(3))


def offset_groups(pairs, vector, changed):
    """The same move as offsets: [(distance, [(before, after), ...]), ...].

    SolidCraft's Offset Face moves each face along its own outward normal by one distance. That is
    the move itself where the normal makes one angle with it over the whole face: on a plane, and on a
    cone that moves along its axis. A plane or cylinder that slides on itself needs no offset.

    Several distances take several steps, and the solid between two of them has to exist: lowering
    the top of a post by 4 mm before its 0.3 mm chamfer would swallow the chamfer. So the parts of
    the solid they change must be apart. Each part lies in the box around its faces before and after
    if the faces beside them are flat, or cylinders along the move, and the boxes must not touch.
    """
    groups, unreadable = [], None
    along = normalize(vector)
    for before, after in pairs:
        kind = before["t"]
        if kind not in ("Plane", "Cylinder", "Cone"):
            raise Unsupported(f"a {kind} face was moved; the exporter can only move flat faces, and cones along their axis")
        if "n" not in before:
            unreadable = kind
            continue
        if kind != "Plane" and _norm(cross(along, before["n"])) * _norm(vector) > TOL:
            raise Unsupported(f"a {kind.lower()} was moved sideways; the exporter can only offset faces, "
                              "which would change its radius")
        if kind == "Cylinder":
            continue
        distance = dot(before["out"], vector)
        if kind == "Plane" and not _parallel(before["out"], before["n"]):
            raise Unsupported("the outside of a moved face can't be read")
        if abs(distance) <= TOL:
            continue
        for group in groups:
            if abs(group[0] - distance) <= TOL / 10 and group[1][0][0].get("body") == before.get("body"):
                group[1].append((before, after))
                break
        else:
            groups.append((distance, [(before, after)]))
    touching = any(first[1][0][0].get("body") == second[1][0][0].get("body") and not _apart(a, b)
                   for i, first in enumerate(groups) for second in groups[i + 1:]
                   for a in first[1] for b in second[1])
    if touching:
        raise Unsupported("its faces move by different distances along their normals and meet or pass each "
                          "other; the exporter can only offset them one distance at a time, and the solid "
                          "between two steps would be a different one")
    if unreadable:
        raise Unsupported(f"the axis of a moved {unreadable.lower()} can't be read")
    if len(groups) > 1 and any(
            f["t"] != "Plane" and not (f["t"] == "Cylinder" and _parallel(f["n"], along)) for f in changed):
        raise Unsupported("its faces move by different distances along their normals beside a curved face, so "
                          "the exporter can't tell whether the solid between two steps is the right one")
    if not groups:
        raise Unsupported("none of its faces moved off its own surface")
    return groups


def move_as_offsets(before, after, moved):
    """(vector, offset groups) of the move of the faces `moved`, from every face before and after it."""
    if any(key not in before for key in moved):
        raise Unsupported("a face it names isn't there before the step, so this isn't a move of faces")
    if any(key not in after for key in moved):
        raise Unsupported("a face it names can't be found after the step")
    pairs = [(before[key], after[key]) for key in moved]
    vector = solve_move(pairs)
    changed = check_others(before, after, set(moved))
    return vector, offset_groups(pairs, vector, changed)


def extract_moved_faces(feature, tid, name, roll):
    """The timeline entries of a plain `Feature` that moved faces, or None if it names no faces.

    `roll(before)` puts the timeline marker just before or just after the step.
    """
    roll(False)
    try:
        faces = items(getattr(feature, "faces", None))
    except RuntimeError:
        return None
    if not faces or any(type_name(face) != "BRepFace" for face in faces):
        return None
    component = native(getattr(feature, "parentComponent", None))
    if component is None:
        raise Unsupported("the component of the moved faces can't be read")
    moved = list(dict.fromkeys(_key(face) for face in faces))
    after = _read_faces(component)
    roll(True)
    before = _read_faces(component, set(moved))
    for key in moved:
        if key in before:
            before[key]["body"] = key[0]
    _vector, groups = move_as_offsets(before, after, moved)
    return [{"id": tid if i == 0 else f"{tid}_{i + 1}", "name": name if i == 0 else f"{name} ({i + 1})",
             "kind": "offset_faces", "suppressed": False, "distance_mm": round(distance, 9),
             "faces": [face["pick"] for face, _after in pairs]}
            for i, (distance, pairs) in enumerate(groups)]
