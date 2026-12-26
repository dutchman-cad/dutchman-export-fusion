"""A step that moves a whole end of a body, with everything on it, along the straight walls behind it.

Fusion gives such a step only as a plain Feature. SolidCraft moves one face at a time, so a hole, a chamfer,
and the end they are on can't go together. The same solid comes from ordinary steps, though: cut the body
between the end and the rest, move the end, and join it again. When the body gets longer, the cut face of the
rest follows the end; when it gets shorter, the piece between the two is removed.

The faces of the body before and after the step prove it. Each one has to be the same as before, or the same
one step further, or a wall along the way of the move that got longer or shorter. A cut has to fit between
the faces that moved and those that didn't, so that only walls run through it.
"""

import math
from collections import Counter
from types import SimpleNamespace

from . import geometry, units
from .face_moves import _LENGTH, _SHARE, _add, _length, _near, _parallel, _same_surface, _sub
from .features import Unsupported

_REFUSED = "no end of the body moved as a whole"
_REACH = 1e-5     # cm, how well the places of two equal faces have to agree
_ROOM = 1e-3      # cm, less room than this between the faces that moved and the others is none
_DEEP = (.1, .03, .01, .003, .001)  # cm, how far inside a wall the cut face is picked


def _equal(a, b, move=(0.0, 0.0, 0.0)):
    """Whether face `b` is face `a` moved by `move`."""
    if a.kind != b.kind or abs(a.area - b.area) > max(_SHARE * a.area, 1e-7):
        return False
    if a.kind == "Plane" and geometry.dot(a.normal, b.normal) < 1 - 1e-9:
        return False
    if any(abs(getattr(a, key, 0.0) - getattr(b, key, 0.0)) > _LENGTH for key in ("radius", "minor", "sense")):
        return False
    return (_near(_add(a.centroid, move), b.centroid, _REACH)
            and all(_near(_add(one, move), other, _REACH) for one, other in zip(a.box, b.box)))


def unchanged(a, b):
    return _equal(a, b)


def within(body):
    """Says whether a point (cm) is inside a Fusion body."""
    def inside(point):
        import adsk.core
        import adsk.fusion
        return (body.pointContainment(adsk.core.Point3D.create(*point))
                == adsk.fusion.PointContainment.PointInsidePointContainment)
    return inside


def _wall(a, b, way, move):
    """Whether `b` is the wall `a` along the way of the move, longer or shorter at one end."""
    if not (a.kind == "Plane" and abs(geometry.dot(a.normal, way)) < 1e-9
            or a.kind == "Cylinder" and _parallel(a.axis, way)):
        return False
    return _same_surface(a, b) and all(
        abs(x - y) <= _REACH or abs(x + step - y) <= _REACH
        for one, other in zip(a.box, b.box) for x, y, step in zip(one, other, move))


def _pairs(ones, others, fits):
    """{index: index} of the faces that fit one another, the nearest ones first. Takes them out of both."""
    found = {}
    near = sorted((math.dist(a.centroid, b.centroid), i, j)
                  for i, a in ones.items() for j, b in others.items() if fits(a, b))
    for _, i, j in near:
        if i in ones and j in others:
            found[i] = j
            del ones[i], others[j]
    return found


def _span(face, way):
    """How far a face reaches along a unit vector, at most."""
    reach = [sorted((low * w, high * w)) for low, high, w in zip(*face.box, way)]
    return sum(low for low, _ in reach), sum(high for _, high in reach)


def _all_around(face):
    """Whether a cylinder is a whole one with square ends, which looks to all sides alike."""
    low, high = _span(face, face.axis)
    return abs(face.area - 2 * math.pi * face.radius * (high - low)) <= 1e-6 * face.area


def _facing(faces, way):
    """The area with which faces look along `way`, or None when one of them doesn't tell it."""
    whole = 0.0
    for face in faces:
        if face.kind == "Plane":
            whole += face.area * geometry.dot(face.normal, way)
        elif face.kind == "Cone" and _parallel(face.axis, way):
            whole += face.area * face.slope * geometry.dot(face.axis, way)
        elif not (face.kind == "Cylinder" and (_parallel(face.axis, way) or _all_around(face))):
            return None
    return whole


def _fits_body(was, now, found, moved, move):
    """Whether the volume and the box of the finished body agree with the move."""
    grown = now.volume - was.volume
    section = _facing(moved, found.way)
    if section is None:
        section = _facing(found.rest, [-v for v in found.way])
    if grown * found.far <= 0 or (section is not None and abs(grown - found.far * section) > 1e-6 * was.volume):
        return False
    return all(abs(x - y) <= _REACH or abs(x + step - y) <= _REACH
               for one, other in zip(was.box, now.box) for x, y, step in zip(one, other, move))


def read(was, now):
    """What moved between two shapes of one body (see face_moves.body_shape): `way`, the unit vector from the
    faces that stand still to the end that moved; `far`, how far it moved along it; `still` and `end`, how far
    the two reach towards each other; `walls` and `rest`, faces of `was`."""
    ones, others = dict(enumerate(was.faces)), dict(enumerate(now.faces))
    if len(ones) != len(others):
        raise Unsupported(_REFUSED)
    still = [was.faces[i] for i in _pairs(ones, others, _equal)]
    moves = Counter()
    for a in ones.values():
        for b in others.values():
            move = _sub(b.centroid, a.centroid)
            if _length(move) > _ROOM and _equal(a, b, move):
                moves[tuple(round(v, 4) for v in move)] += 1
    if not still or not moves:
        raise Unsupported(_REFUSED)
    about = min(moves, key=lambda move: (-moves[move], _length(move), move))
    exact = [_sub(b.centroid, a.centroid) for a in ones.values() for b in others.values()
             if _near(_sub(b.centroid, a.centroid), about, 1e-4) and _equal(a, b, _sub(b.centroid, a.centroid))]
    move = [sum(column) / len(exact) for column in zip(*exact)]
    far = _length(move)
    way = [v / far for v in move]
    moved = [was.faces[i] for i in _pairs(ones, others, lambda a, b: _equal(a, b, move))]
    walls = [was.faces[i] for i in _pairs(ones, others, lambda a, b: _wall(a, b, way, move))]
    if ones or others or not moved or not walls:
        raise Unsupported(_REFUSED)
    for sign in (1.0, -1.0):
        along = [sign * v for v in way]
        top = max(_span(face, along)[1] for face in still)
        end = min(_span(face, along)[0] for face in moved)
        if top <= end + _LENGTH:
            break
    else:
        raise Unsupported(_REFUSED)
    found = SimpleNamespace(way=along, far=sign * far, still=top, end=end, walls=walls, rest=still)
    if end - top + min(found.far, 0.0) < _ROOM:
        raise Unsupported("the end moved right up to the faces that stand still")
    if any(low > top + _LENGTH or high < end - _LENGTH for low, high in (_span(face, along) for face in walls)):
        raise Unsupported(_REFUSED)
    if not _fits_body(was, now, found, moved, move):
        raise Unsupported("the volume or the box of the body doesn't fit that")
    return found


def _at(point, way, height):
    """The point at this height along the way, beside the given one."""
    return _add(point, way, height - geometry.dot(point, way))


def _on_cut(found, height, inside):
    """A point on the face of the cut at `height`, well inside the body. The walls run straight through the
    cut, so it is looked for just behind each of them."""
    for deep in _DEEP:
        for wall in sorted(found.walls, key=lambda face: -face.area):
            point = _at(_add(wall.point, wall.normal, -deep), found.way, height)
            if inside(point):
                return point
    raise Unsupported("no point inside the cut between the end and the rest was found")


def rows(name, was, now, step, inside):
    """The steps, without ids, that move the end of body `name` as the step did. `step` is its name, and
    `inside` says whether a point (cm) is inside the finished body."""
    found = read(was, now)
    end, between = f"{name} end ({step})", f"{name} piece ({step})"
    shorter = found.far < 0
    # Shortening takes out the piece just before the end, and both cuts keep clear of all other faces.
    cut = (found.still + found.end - (found.far if shorter else 0.0)) / 2
    keep = [units.cm_to_mm(v) for v in min(found.rest, key=lambda face: _span(face, found.way)[0]).point]

    def split(height, other):
        origin = [units.cm_to_mm(v) for v in _at(found.rest[0].point, found.way, height)]
        return {"kind": "split", "body": name, "plane": {"origin": origin, "normal": list(found.way)},
                "keep_name_at": keep, "result_bodies": [{"name": name}, {"name": other}]}
    far = [units.cm_to_mm(found.far * v) for v in found.way]
    move = {"kind": "move", "bodies": [end],
            "matrix": [[float(r == c) if c < 3 else far[r] if r < 3 else 1.0 for c in range(4)] for r in range(4)]}
    join = {"kind": "combine", "target": name, "tools": [end], "operation": "join", "keep_tools": False}
    if shorter:
        return [split(cut, end), split(cut + found.far, between), {"kind": "remove", "bodies": [between]}, move, join]
    point = _on_cut(found, cut, inside)
    return [split(cut, end), move, {"kind": "offset_faces", "body": name, "distance_mm": units.cm_to_mm(found.far),
                                    "faces": [[units.cm_to_mm(v) for v in point]]}, join]


def plain_pin(found):
    """Whether only one wall runs to the end. A flat end and its chamfer are two steps then, and no cut."""
    return len(found.walls) == 1


def cut_flat(name, was, now, step):
    """The steps, without ids, that cut body `name` off flat where the highest face on one side was pushed in to.
    That is the same as the push when nothing else stood out there. The faces that vanished and those that
    are left have to agree with it; whether nothing else changed is for the finished part to show."""
    others = dict(enumerate(now.faces))
    kept = _pairs(dict(enumerate(was.faces)), others, _equal)
    for top in sorted((face for i, face in enumerate(was.faces) if i not in kept and face.kind == "Plane"),
                      key=lambda face: -face.area):
        way = list(top.normal)
        high = max(_span(face, way)[1] for face in was.faces)
        level = max(_span(face, way)[1] for face in now.faces)
        if top.level < high - _LENGTH or level > high - _ROOM:
            continue
        flat = [face for face in now.faces if face.kind == "Plane" and geometry.dot(face.normal, way) > 1 - 1e-9
                and abs(face.level - level) <= _LENGTH]
        below = [face for face in was.faces if _span(face, way)[1] < level - _ROOM]
        # Each face that is left was there before, maybe longer, or is the flat one.
        if not flat or not below or not all(any(_same_surface(face, one) for one in was.faces)
                                            for j, face in enumerate(now.faces) if j in others and face not in flat):
            continue
        off = f"{name} top ({step})"
        origin = [units.cm_to_mm(v) for v in _at(top.point, way, level)]
        low = min(below, key=lambda face: _span(face, way)[1])
        return [{"kind": "split", "body": name, "plane": {"origin": origin, "normal": way},
                 "keep_name_at": [units.cm_to_mm(v) for v in low.point],
                 "result_bodies": [{"name": name}, {"name": off}]}, {"kind": "remove", "bodies": [off]}]
    raise Unsupported(_REFUSED)
