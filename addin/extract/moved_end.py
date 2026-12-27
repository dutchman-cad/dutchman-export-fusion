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
from .face_moves import _LENGTH, _SHARE, _across, _add, _length, _near, _parallel, _same_surface, _sub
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


def _patch_equal(a, b, move=(0.0, 0.0, 0.0)):
    """A grouped patch must keep its supporting surface as well as its measured extent."""
    if not _equal(a, b, move):
        return False
    shifted = SimpleNamespace(**vars(a))
    for key in ("point", "origin", "apex", "centroid"):
        if hasattr(a, key):
            setattr(shifted, key, _add(getattr(a, key), move))
    shifted.box = [_add(p, move) for p in a.box]
    if a.kind == "Plane":
        shifted.level += geometry.dot(a.normal, move)
    return _same_surface(shifted, b)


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
    if found.trial and not all(math.isfinite(v) and v > 0 for v in (was.volume, now.volume)):
        return False
    section = _facing(moved, found.way)
    if section is None:
        section = _facing(found.rest, [-v for v in found.way])
    if grown * found.far <= 0 or (section is not None and abs(grown - found.far * section) > 1e-6 * was.volume):
        return False
    if section is None and found.trial:
        # A trimmed cone needn't tell its mean normal. Bound its projected area instead of
        # silently accepting any volume of the right sign. A cylinder or sphere's normal is
        # linear in its radial position, so its area centroid gives the exact mean normal.
        for faces, way in ((moved, found.way), (found.rest, [-v for v in found.way])):
            known, slack = 0.0, 0.0
            for face in faces:
                value = _facing([face], way)
                if value is None and face.kind in ("Cylinder", "Sphere"):
                    if not math.isfinite(face.radius) or face.radius <= 0:
                        return False
                    radial = _sub(face.centroid, face.origin)
                    if face.kind == "Cylinder":
                        radial = _across(radial, face.axis)
                    value = face.area * face.sense * geometry.dot(radial, way) / face.radius
                if value is None:
                    slack += face.area
                else:
                    known += value
            if abs(grown / found.far - known) > slack + 1e-6 * was.volume / abs(found.far):
                return False
    return all(abs(x - y) <= _REACH or abs(x + step - y) <= _REACH
               for one, other in zip(was.box, now.box) for x, y, step in zip(one, other, move))


def surface_patches(shape):
    """Coalesce pieces of the same supporting surface for a trial, without changing the live faces.

    Area, area-weighted centroid, and the union box must still fit. This does not prove that the
    trims tile the same patch; only a rebuild can keep a reading that uses these groups.
    """
    groups = []
    for face in shape.faces:
        group = next((g for g in groups if _same_surface(g[0], face)), None)
        if group is None:
            groups.append([face])
        else:
            group.append(face)
    faces, indices = [], {}
    for group in groups:
        area = sum(f.area for f in group)
        if area <= 0 or not math.isfinite(area):
            raise Unsupported(_REFUSED)
        patch = SimpleNamespace(**vars(group[0]))
        patch.pieces = list(group)
        patch.area = area
        patch.centroid = [sum(f.area * f.centroid[k] for f in group) / area for k in range(3)]
        patch.box = [[min(f.box[0][k] for f in group) for k in range(3)],
                     [max(f.box[1][k] for f in group) for k in range(3)]]
        for f in group:
            indices[id(f)] = len(faces)
        faces.append(patch)
    for group, patch in zip(groups, faces):
        patch.beside = {indices[id(shape.faces[n])] for f in group for n in f.beside}
        patch.beside.discard(indices[id(group[0])])
    return SimpleNamespace(**{**vars(shape), "faces": faces})


def read(was, now):
    """Keep the existing reading first; split patches and unequal wall spans are trial readings."""
    try:
        return _read(was, now)
    except Unsupported:
        return _read(surface_patches(was), surface_patches(now), trial=True)


def _read(was, now, trial=False):
    """What moved between two shapes of one body (see face_moves.body_shape): `way`, the unit vector from the
    faces that stand still to the end that moved; `far`, how far it moved along it; `still` and `end`, how far
    the two reach towards each other; `walls` and `rest`, faces of `was`."""
    ones, others = dict(enumerate(was.faces)), dict(enumerate(now.faces))
    if len(ones) != len(others):
        raise Unsupported(_REFUSED)
    equal = _patch_equal if trial else _equal
    still = [was.faces[i] for i in _pairs(ones, others, equal)]
    moves = Counter()
    for a in ones.values():
        for b in others.values():
            move = _sub(b.centroid, a.centroid)
            if _length(move) > _ROOM and equal(a, b, move):
                moves[tuple(round(v, 4) for v in move)] += 1
    if not still or not moves:
        raise Unsupported(_REFUSED)
    about = min(moves, key=lambda move: (-moves[move], _length(move), move))
    exact = [_sub(b.centroid, a.centroid) for a in ones.values() for b in others.values()
             if _near(_sub(b.centroid, a.centroid), about, 1e-4) and equal(a, b, _sub(b.centroid, a.centroid))]
    move = [sum(column) / len(exact) for column in zip(*exact)]
    far = _length(move)
    way = [v / far for v in move]
    moved = [was.faces[i] for i in _pairs(ones, others, lambda a, b: equal(a, b, move))]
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
    if trial:
        # Only the cut (and, for shortening, the second cut) needs to cross every wall.
        # A wall may start later or end earlier than another, as at a sloping trim.
        top = max(top, max(_span(face, along)[0] for face in walls))
        end = min(end, min(_span(face, along)[1] for face in walls))
    found = SimpleNamespace(way=along, far=sign * far, still=top, end=end, walls=walls, rest=still,
                            trial=trial)
    if end - top + min(found.far, 0.0) < _ROOM:
        raise Unsupported("the end moved right up to the faces that stand still")
    if not trial and any(low > top + _LENGTH or high < end - _LENGTH
                         for low, high in (_span(face, along) for face in walls)):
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
