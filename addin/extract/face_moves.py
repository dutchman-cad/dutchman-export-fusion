"""Works a step that moves faces out from the bodies just before and just after it.

Fusion gives some of these steps only as a plain Feature, without any setting, and lists only the
picked faces of a press or pull that took tangent faces along. The faces of each body are compared
by the surface they lie on and by their neighbors. A step is exported only when every face
corresponds to one face, the faces keep their neighbors, and one move explains every surface that
differs. The body's volume and box, and the faces away from the move, then have to agree with it.
When trims change the neighbor graph, a separate trial matches surfaces and places for one flat
group. Split patches and unequal wall spans can also be tried as a cut and moved end. Only a
rebuild that matches the finished bodies can keep these additional readings.

A cone that moves along its axis, as a chamfer does, is offset by less than a flat face that moves
the same way, and faces that need different distances take one offset each. The solid between two
offsets has to exist, so faces that need different distances must be apart: lowering the top of a
post by 4 mm before its 0.3 mm chamfer would remove the chamfer.
Meeting flat offsets can instead be tried in two group orders, with selectors on each intermediate
solid (meeting_offset_orders). Only a rebuild that matches the finished bodies can keep that reading.

A flat face can still go with the chamfers beside it (with_chamfers), when it is wide enough.
A complete translation of those faces beside straight trimmed walls can also be tried without
claiming the intermediate offsets are safe (chamfer_along_ways).

An Offset Face states its faces and distance itself, so there a selected face may also be gone, when
it merged with a face on the surface that it reached.
"""

import math
from types import SimpleNamespace

from . import geometry, units
from .common import items, token, type_name
from .features import NothingHere, Unsupported, inner_point

_LENGTH = 1e-6   # cm
_TURN = 1e-9
_SHARE = 1e-6    # how much an area may differ, as a share, and still be unchanged
_MOST = 200      # more changed faces than this aren't one move of a few faces
_PLAIN = "Fusion gives this step only as a plain Feature, without its settings, and "


def _xyz(point):
    return [float(point.x), float(point.y), float(point.z)]


def _sub(a, b):
    return [x - y for x, y in zip(a, b)]


def _add(a, b, scale=1.0):
    return [x + scale * y for x, y in zip(a, b)]


def _length(a):
    return math.sqrt(geometry.dot(a, a))


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _across(vector, axis):
    """The part of a vector at a right angle to a unit axis."""
    return _add(vector, axis, -geometry.dot(vector, axis))


def face_key(face):
    """What tells two faces of one body apart."""
    number = getattr(face, "tempId", None)
    return number if isinstance(number, int) else token(face)


def _box(entity):
    box = entity.boundingBox
    return [_xyz(box.minPoint), _xyz(box.maxPoint)]


def _sense(normal, radial):
    return 1.0 if geometry.dot(normal, radial) > 0 else -1.0


def _face(face):
    surface = face.geometry
    kind = type_name(surface)
    at = face.pointOnFace
    ok, normal = face.evaluator.getNormalAtPoint(at)
    if not ok:
        raise ValueError("Fusion does not show which side of a moved face is outside")
    point, normal = _xyz(at), geometry.normalize(_xyz(normal))
    centroid = getattr(face, "centroid", None)
    shape = SimpleNamespace(kind=kind, point=point, normal=normal, area=float(face.area), box=_box(face),
                            centroid=point if centroid is None else _xyz(centroid), beside=set())
    if kind == "Plane":
        shape.level = geometry.dot(normal, point)
    elif kind in ("Cylinder", "Cone", "Sphere", "Torus"):
        shape.origin = _xyz(surface.origin)
    if kind in ("Cylinder", "Cone", "Torus"):
        shape.axis = geometry.normalize(_xyz(surface.axis))
    if kind == "Cylinder":
        shape.radius = float(surface.radius)
        shape.sense = _sense(normal, _across(_sub(point, shape.origin), shape.axis))
    elif kind == "Sphere":
        shape.radius = float(surface.radius)
        shape.sense = _sense(normal, _sub(point, shape.origin))
    elif kind == "Torus":
        shape.radius, shape.minor = float(surface.majorRadius), float(surface.minorRadius)
        ring = geometry.normalize(_across(_sub(point, shape.origin), shape.axis))
        shape.sense = _sense(normal, _sub(point, _add(shape.origin, ring, shape.radius)))
    elif kind == "Cone":
        # The tangent plane at any point passes through the apex, however Fusion states the cone.
        slope = geometry.dot(normal, shape.axis)
        if abs(slope) < _TURN:
            raise ValueError("a cone's apex can't be worked out")
        shape.slope = slope
        along = geometry.dot(normal, _sub(point, shape.origin)) / slope
        shape.apex = _add(shape.origin, shape.axis, along)
    return shape


def body_shape(body):
    """The faces of a body with their neighbors, and its volume, area, and box."""
    faces = items(body.faces)
    if not faces:
        raise ValueError("a body has no faces")
    keys = {face_key(face): i for i, face in enumerate(faces)}
    if len(keys) != len(faces):
        raise ValueError("the faces of a body can't be told apart")
    shapes = [_face(face) for face in faces]
    for i, face in enumerate(faces):
        for edge in items(face.edges):
            for other in items(edge.faces):
                j = keys[face_key(other)]
                if j != i:
                    shapes[i].beside.add(j)
    volume, area = getattr(body, "volume", None), getattr(body, "area", None)
    if volume is None or area is None:
        properties = body.physicalProperties
        volume, area = properties.volume, properties.area
    return SimpleNamespace(faces=shapes, keys=keys, volume=float(volume), area=float(area), box=_box(body))


def shapes_of(bodies):
    """{body name: body_shape} of the solid bodies, or ValueError when they can't be read."""
    found = {}
    try:
        for body in bodies:
            if getattr(body, "isSolid", True) is False:
                continue
            name = str(body.name)
            if name in found:
                raise ValueError(f"two bodies have the name {name}")
            found[name] = body_shape(body)
    except (AttributeError, KeyError, RuntimeError, TypeError) as exc:
        raise ValueError(f"the faces of the bodies around the face move cannot be read: {exc}") from exc
    return found


def _near(a, b, reach=_LENGTH):
    return all(abs(x - y) <= reach for x, y in zip(a, b))


def _parallel(a, b):
    return abs(geometry.dot(a, b)) > 1 - _TURN


def _same_surface(a, b):
    if a.kind != b.kind:
        return False
    if a.kind == "Plane":
        return geometry.dot(a.normal, b.normal) > 1 - _TURN and abs(a.level - b.level) <= _LENGTH
    if a.kind == "Cylinder":
        return (_parallel(a.axis, b.axis) and abs(a.radius - b.radius) <= _LENGTH and a.sense == b.sense
                and _length(_across(_sub(b.origin, a.origin), a.axis)) <= _LENGTH)
    if a.kind == "Cone":
        return (_parallel(a.axis, b.axis) and _near(a.apex, b.apex)
                and abs(abs(a.slope) - abs(b.slope)) <= 1e-7)
    if a.kind == "Sphere":
        return _near(a.origin, b.origin) and abs(a.radius - b.radius) <= _LENGTH and a.sense == b.sense
    if a.kind == "Torus":
        return (_parallel(a.axis, b.axis) and _near(a.origin, b.origin) and abs(a.radius - b.radius) <= _LENGTH
                and abs(a.minor - b.minor) <= _LENGTH and a.sense == b.sense)
    return (abs(a.area - b.area) <= _SHARE * a.area and _near(a.centroid, b.centroid)
            and _near(a.box[0], b.box[0]) and _near(a.box[1], b.box[1]))


def _match(before, after, name):
    """{face before: face after}. Faces on the same surface are paired first, the nearest ones
    first. The others are paired by their kind and by the neighbors already paired."""
    if len(before.faces) != len(after.faces):
        raise Unsupported(f"{name} has {len(before.faces)} faces before it and {len(after.faces)} after it, "
                          "so faces appeared or vanished")
    found, taken = {}, set()
    same = sorted((math.dist(a.centroid, b.centroid), i, j)
                  for i, a in enumerate(before.faces) for j, b in enumerate(after.faces) if _same_surface(a, b))
    for _, i, j in same:
        if i not in found and j not in taken:
            found[i] = j
            taken.add(j)
    if len(before.faces) - len(found) > _MOST:
        raise Unsupported(f"more than {_MOST} faces of {name} changed")
    while len(found) < len(before.faces):
        best = None
        for i, a in enumerate(before.faces):
            if i in found:
                continue
            images = {found[n] for n in a.beside if n in found}
            for j, b in enumerate(after.faces):
                if j in taken or b.kind != a.kind:
                    continue
                score = (-len(images & b.beside), -geometry.dot(a.normal, b.normal),
                         math.dist(a.centroid, b.centroid), i, j)
                if best is None or score < best:
                    best = score
        if best is None:
            raise Unsupported(f"a face of {name} changed to another kind of surface")
        found[best[3]] = best[4]
        taken.add(best[4])
    for i, j in found.items():
        if {found[n] for n in before.faces[i].beside} != after.faces[j].beside:
            raise Unsupported(f"the faces of {name} don't keep their neighbors")
    return found


def _basis(axis):
    other = [1.0, 0.0, 0.0] if abs(axis[0]) < 0.9 else [0.0, 1.0, 0.0]
    first = geometry.normalize(_across(other, axis))
    return first, _cross(axis, first)


def _motion(a, b):
    """How one surface became the other: ("offset", distance), ("shift", [(direction, distance)]),
    or ("turn",)."""
    if a.kind == "Plane":
        if geometry.dot(a.normal, b.normal) > 1 - _TURN:
            return ("offset", b.level - a.level)
        return ("turn",)
    if a.kind == "Cylinder" and _parallel(a.axis, b.axis) and a.sense == b.sense:
        move = _across(_sub(b.origin, a.origin), a.axis)
        if abs(a.radius - b.radius) <= _LENGTH:
            return ("shift", [(u, geometry.dot(u, move)) for u in _basis(a.axis)])
        if _length(move) <= _LENGTH:
            return ("offset", (b.radius - a.radius) * a.sense)
    elif a.kind == "Cone" and _parallel(a.axis, b.axis) and abs(abs(a.slope) - abs(b.slope)) <= 1e-7:
        move = _sub(b.apex, a.apex)
        if _length(_across(move, a.axis)) <= _LENGTH:
            # Every point moves the same way along its normal when the apex slides along the axis.
            return ("offset", geometry.dot(move, a.axis) * a.slope)
        return ("shift", [(u, v) for u, v in zip(([1, 0, 0], [0, 1, 0], [0, 0, 1]), move)])
    elif a.kind == "Sphere" and a.sense == b.sense:
        if _near(a.origin, b.origin):
            return ("offset", (b.radius - a.radius) * a.sense)
        if abs(a.radius - b.radius) <= _LENGTH:
            return ("shift", [(u, v) for u, v in zip(([1, 0, 0], [0, 1, 0], [0, 0, 1]), _sub(b.origin, a.origin))])
    elif a.kind == "Torus" and _parallel(a.axis, b.axis) and a.sense == b.sense and abs(a.radius - b.radius) <= _LENGTH:
        if _near(a.origin, b.origin):
            return ("offset", (b.minor - a.minor) * a.sense)
        if abs(a.minor - b.minor) <= _LENGTH:
            return ("shift", [(u, v) for u, v in zip(([1, 0, 0], [0, 1, 0], [0, 0, 1]), _sub(b.origin, a.origin))])
    raise Unsupported(f"a face on a {a.kind or 'unknown surface'} changed in a way that is neither an offset "
                      "nor a straight move")


def _kinds(faces):
    counts = {}
    for face in faces:
        counts[face.kind] = counts.get(face.kind, 0) + 1
    return ", ".join(f"{number} {kind or 'unknown surface'}" for kind, number in sorted(counts.items()))


def _reaches(a, b, distance):
    """The motion from one surface to the other when it is an offset by `distance`, else None."""
    try:
        motion = _motion(a, b) if a.kind == b.kind else None
    except Unsupported:
        return None
    return motion if motion and motion[0] == "offset" and abs(motion[1] - distance) <= 1e-5 else None


def _travels(a, b, distance):
    """Whether a round went straight by at most `distance`. _offset_fit proves what it went along with."""
    if a.kind != b.kind or a.kind not in ("Cylinder", "Sphere"):
        return False
    try:
        motion = _motion(a, b)
    except Unsupported:
        return False
    return motion[0] == "shift" and math.sqrt(sum(v * v for _, v in motion[1])) <= abs(distance) + 1e-5


def _pair_moved(was, now, distance, picks):
    """{face before: face after} for the faces that stayed, went out by `distance`, or traveled."""
    found, taken = {}, set()
    same = sorted((math.dist(a.centroid, b.centroid), i, j)
                  for i, a in enumerate(was.faces) if i not in picks
                  for j, b in enumerate(now.faces) if _same_surface(a, b))
    for _, i, j in same:
        if i not in found and j not in taken:
            found[i] = j
            taken.add(j)
    rest = [i for i in range(len(was.faces)) if i not in found]
    if len(rest) > _MOST:
        raise Unsupported(f"more than {_MOST} faces changed")
    open_pairs = []
    for i in rest:
        for j, b in enumerate(now.faces):
            if j in taken:
                continue
            offset = _reaches(was.faces[i], b, distance) is not None
            if offset or i not in picks and _travels(was.faces[i], b, distance):
                open_pairs.append((i, j, offset))
    while open_pairs:
        def score(pair):
            i, j, offset = pair
            images = {found[n] for n in was.faces[i].beside if n in found}
            return (i not in picks, not offset, -len(images & now.faces[j].beside),
                    math.dist(was.faces[i].centroid, now.faces[j].centroid), i, j)
        i, j, _ = min(open_pairs, key=score)
        found[i] = j
        open_pairs = [pair for pair in open_pairs if pair[0] != i and pair[1] != j]
    return found


def _neighbors_fit(was, now, found, gone, partner):
    """Whether faces only gained or lost a neighbor where both of them were beside the gone face."""
    loose = {found[n] for n in was.faces[gone].beside} | {found[partner]}
    for i, j in found.items():
        differ = {found[n] for n in was.faces[i].beside if n != gone} ^ now.faces[j].beside
        if differ and (j not in loose or not differ <= loose):
            return False
    return True


def _match_one_gone(was, now, name, distance, picks):
    """(_match's answer without the gone face, the gone face, its change) for a selected face that
    merged. Raises Unsupported, naming the kinds of the faces, when one isn't explained."""
    lead = (f"{name} has {len(was.faces)} faces before it and {len(now.faces)} after it, "
            "so faces appeared or vanished")
    found = _pair_moved(was, now, distance, picks)
    rest = [i for i in range(len(was.faces)) if i not in found]
    if len(rest) != 1:
        raise Unsupported(f"{lead}, and only one gone face can be explained; without a match: "
                          f"{_kinds(was.faces[i] for i in rest)}")
    gone = rest[0]
    a = was.faces[gone]
    source = {j: i for i, j in found.items()}
    # The faces that stayed on the surface which the gone face would have reached.
    landed = [j for j in source if _same_surface(was.faces[source[j]], now.faces[j])
              and _reaches(a, now.faces[j], distance)]
    if gone in picks:
        for j in landed:
            b, partner = now.faces[j], source[j]
            # What the merged face has beyond the one that stayed is where the selected one went.
            area = b.area - was.faces[partner].area
            if area > _SHARE * b.area and _neighbors_fit(was, now, found, gone, partner):
                end = SimpleNamespace(**{**vars(b), "area": area, "box": a.box})
                return found, gone, SimpleNamespace(body=name, index=gone, a=a, b=end, partner=partner, still=[],
                                                    motion=_reaches(a, b, distance))
        raise Unsupported(f"{lead}; a selected {a.kind} face is gone, and it didn't merge with a face that stayed")
    raise Unsupported(f"{lead}; a {a.kind} face that it doesn't select is gone")


def _changes_one_gone(before, after, distance, picked):
    """_changes for a step after which one face is gone, and that face as (body name, index)."""
    short = [name for name in before if len(before[name].faces) > len(after[name].faces)]
    if len(short) > 1:
        raise Unsupported("faces of several bodies appeared or vanished: " + ", ".join(short))
    name = short[0]
    others = [{key: shape for key, shape in side.items() if key != name} for side in (before, after)]
    changed, matched = _changes(*others)
    picks = {before[name].keys.get(key) for body, key in picked if body == name}
    found, gone, merged = _match_one_gone(before[name], after[name], name, distance, picks)
    matched[name] = found
    for i, j in sorted(found.items()):
        a, b = before[name].faces[i], after[name].faces[j]
        if not _same_surface(a, b):
            changed.append(SimpleNamespace(body=name, index=i, a=a, b=b, motion=_motion(a, b),
                                           still=_still(before[name], after[name], found, i)))
    changed.append(merged)
    return changed, matched, (name, gone)


def _still(was, now, found, index):
    """The (face before, face after) of each neighbor of a face that stayed where it was."""
    beside = [(was.faces[n], now.faces[found[n]]) for n in sorted(was.faces[index].beside) if n in found]
    return [pair for pair in beside if _same_surface(*pair)]


def _changes(before, after):
    """The faces whose surface differs, and the matching of each body."""
    if set(before) != set(after):
        raise Unsupported("bodies appeared or vanished")
    changed, matched = [], {}
    for name in before:
        matched[name] = _match(before[name], after[name], name)
        for i, j in sorted(matched[name].items()):
            a, b = before[name].faces[i], after[name].faces[j]
            if not _same_surface(a, b):
                changed.append(SimpleNamespace(body=name, index=i, a=a, b=b, motion=_motion(a, b),
                                               still=_still(before[name], after[name], matched[name], i)))
    return changed, matched


def _touches(face, flat):
    """Whether a round runs tangentially into a flat face's surface."""
    if face.kind == "Cylinder" and abs(geometry.dot(face.axis, flat.normal)) > 1e-6:
        return False
    if face.kind not in ("Cylinder", "Sphere"):
        return False
    return abs(abs(geometry.dot(flat.normal, face.origin) - flat.level) - face.radius) <= 1e-5


def _slid(c, flats):
    """Whether a round of unchanged radius between a pushed flat face and an unmoved one is where
    those two put it. Its axis slides along the unmoved face, so it goes further than the pushed one."""
    if c.a.kind != "Cylinder" or c.motion[0] != "shift":
        return False
    pushed = [f for f in flats if f.body == c.body and f.index in c.a.beside and _touches(c.a, f.a)]
    still = [(a, b) for a, b in c.still if a.kind == "Plane" and _touches(c.a, a)]
    if len(pushed) != 1 or not still:
        return False
    flat = pushed[0]
    for was, now in still:
        # The axis keeps its distance from both planes, each read before and after the step.
        one, other = flat.b.normal, now.normal
        cosine = geometry.dot(one, other)
        share = 1 - cosine * cosine
        if share <= 1e-6:
            return False
        out = flat.b.level + geometry.dot(flat.a.normal, c.a.origin) - flat.a.level - geometry.dot(one, c.a.origin)
        along = now.level + geometry.dot(was.normal, c.a.origin) - was.level - geometry.dot(other, c.a.origin)
        due = _add([(out - along * cosine) / share * n for n in one], other, (along - out * cosine) / share)
        if _length(_across(_sub(_sub(c.b.origin, c.a.origin), due), c.b.axis)) > 1e-5:
            return False
    return True


def _slid_by_cylinder(c, offsets):
    """The same for a round between a pushed cylinder and a flat face that stays. The round keeps its
    distance to the flat face and stays tangent to the cylinder, whose radius changed."""
    if c.a.kind != "Cylinder" or c.motion[0] != "shift":
        return False

    def gap(one, other):
        return _length(_across(_sub(one.origin, other.origin), other.axis))

    pushed = []
    for f in offsets:
        if f.body == c.body and f.a.kind == "Cylinder" and f.index in c.a.beside and _parallel(f.a.axis, c.a.axis):
            for way in (1, -1):  # beside the cylinder, or within it
                if abs(gap(c.a, f.a) - abs(f.a.radius + way * c.a.radius)) <= 1e-5:
                    pushed.append((f, way))
    still = [(a, b) for a, b in c.still if a.kind == "Plane" and _touches(c.a, a)]
    if len(pushed) != 1 or not still:
        return False
    f, way = pushed[0]
    reach = f.b.radius + way * c.b.radius
    for was, now in still:
        # Seen along the axis: `high` over the middle of the cylinder, at the round's distance from the
        # flat face, and on the side where the round was.
        high = now.level + geometry.dot(was.normal, c.a.origin) - was.level - geometry.dot(now.normal, f.b.origin)
        rest = reach * reach - high * high
        side = _across(_across(_sub(c.a.origin, f.a.origin), f.a.axis), now.normal)
        if reach <= 0 or rest <= 1e-6 or _length(side) <= 1e-3:
            return False
        due = _add(_add(f.b.origin, now.normal, high), side, math.sqrt(rest) / _length(side))
        if _length(_across(_sub(c.b.origin, due), c.b.axis)) > 1e-5:
            return False
    return True


def _joined(flat, travel):
    """The traveling faces that run on from a flat face, directly or through one another."""
    beside = {c.index: c for c in travel if c.body == flat.body}
    found, queue = set(), [flat]
    while queue:
        for n in queue.pop().a.beside:
            if n in beside and n not in found:
                found.add(n)
                queue.append(beside[n])
    return found


def _as_offset(changed):
    """(distance, the faces to offset, the rounds that travel along) when one offset explains all."""
    return _offset_fit(changed)[0]


def _gone(c):
    return f"{round(units.cm_to_mm(_moved(c)), 4):g} mm"


def _offset_fit(changed, stated=None):
    """(_as_offset's answer, None), or (None, the first face that one offset doesn't explain).
    `stated` is the step's own distance, only used to pick which face to name."""
    for c in changed:
        if c.motion[0] == "turn":
            return None, f"a {c.a.kind} face turned"
    offsets = [c for c in changed if c.motion[0] == "offset"]
    if not offsets:
        if not changed:
            return None, "no face differs"
        return None, f"no face was offset, and a {changed[0].a.kind} face moved {_gone(changed[0])}"
    distance = offsets[0].motion[1]
    wanted = distance if stated is None else stated
    odd = next((c for c in offsets if abs(c.motion[1] - wanted) > 1e-5), None)
    if abs(distance) <= _LENGTH or any(abs(c.motion[1] - distance) > _LENGTH for c in offsets):
        odd = odd or next((c for c in offsets if abs(c.motion[1] - distance) > _LENGTH), offsets[0])
        return None, f"a {odd.a.kind} face was offset by {round(units.cm_to_mm(odd.motion[1]), 4):g} mm"
    flats = [c for c in offsets if c.a.kind == "Plane"]
    travel = [c for c in changed if c.motion[0] == "shift"]
    joined = [(f, _joined(f, travel)) for f in flats]
    for c in travel:
        # A round beside a pushed flat face moves as far as that face, and stays tangent to it, or
        # slides along a neighbor that stays. So does one beside a pushed cylinder.
        # One that only happens to touch the face's plane elsewhere would stay put in SolidCraft.
        beside = [f for f, reached in joined if f.body == c.body and c.index in reached]
        touched = [f for f in beside if _touches(c.a, f.a)]
        if any(all(abs(distance * geometry.dot(u, f.a.normal) - v) <= 1e-5 for u, v in c.motion[1])
               for f in touched) or _slid(c, flats) or _slid_by_cylinder(c, offsets):
            continue
        if not beside:
            why = "doesn't run on from a pushed flat face"
        elif c.a.kind not in ("Cylinder", "Sphere"):
            why = "isn't a kind that can travel with a pushed flat face"
        elif not touched:
            why = "isn't tangent to the pushed flat face it runs on from"
        else:
            why = "moved another way than the pushed flat face beside it"
        return None, f"a {c.a.kind} face moved {_gone(c)} and {why}"
    return (distance, offsets, travel), None


def _translation(changed):
    """The one straight move, the smallest that does it, that puts every changed surface where it is."""
    rows = []
    for c in changed:
        if c.a.kind == "Plane":
            rows.append((c.a.normal, c.motion[1]))
        elif c.motion[0] == "shift":
            rows += c.motion[1]
        elif c.a.kind == "Cone":
            # It slid along its axis, so its apex shows the whole move.
            rows += zip(([1, 0, 0], [0, 1, 0], [0, 0, 1]), _sub(c.b.apex, c.a.apex))
        else:
            return None
    move, basis = [0.0, 0.0, 0.0], []
    for direction, value in rows:
        rest = list(direction)
        for unit in basis:
            rest = _add(rest, unit, -geometry.dot(rest, unit))
        size = _length(rest)
        if size > 1e-6:
            unit = [v / size for v in rest]
            move = _add(move, unit, (value - geometry.dot(direction, move)) / size)
            basis.append(unit)
    if any(abs(geometry.dot(u, move) - v) > 1e-5 for u, v in rows):
        return None
    return move


def _moved(c):
    """How far a changed face went, in cm."""
    if c.motion[0] == "offset":
        return abs(c.motion[1])
    if c.motion[0] == "shift":
        return math.sqrt(sum(v * v for _, v in c.motion[1]))
    return max(abs(geometry.dot(c.b.normal, _sub(c.a.centroid, c.b.point))),
               abs(geometry.dot(c.a.normal, _sub(c.b.centroid, c.a.point))))


def _volume_change(c):
    """(the volume a face's move adds, how far off that may be)."""
    a, b = c.a, c.b
    if c.motion[0] == "offset":
        term = (a.area + b.area) / 2 * c.motion[1]
        return term, 0.02 * abs(term)
    if c.motion[0] == "turn":
        # How far the old face's middle is from the new plane, and the new middle from the old one.
        there = geometry.dot(b.normal, _sub(b.point, a.centroid)) / geometry.dot(a.normal, b.normal)
        here = geometry.dot(a.normal, _sub(b.centroid, a.point))
        term = (a.area * there + b.area * here) / 2
        return term, 0.02 * (a.area * abs(there) + b.area * abs(here))
    # A round that travels sweeps at most its area times its way; a whole hole sweeps nothing.
    return 0.0, a.area * _moved(c)


def _prove(before, after, changed, matched, gone=None, nearby=None):
    """The finished volume, the box, and the faces away from the move have to agree with it.
    `gone` is the (body name, index) of a face that merged with another one. A topology-change
    trial can supply `nearby` indices already checked against both neighbor graphs."""
    for name in before:
        was, now = before[name], after[name]
        here = [c for c in changed if c.body == name]
        near = {c.index for c in here}
        near |= {n for c in here for n in c.a.beside}
        near |= (nearby or {}).get(name, set())
        short = gone is not None and gone[0] == name
        if short:
            near |= was.faces[gone[1]].beside
            near |= {c.partner for c in here if c.index == gone[1]}  # the face it merged with grew
        for i, j in matched[name].items():
            a, b = was.faces[i], now.faces[j]
            if i not in near and (abs(a.area - b.area) > _SHARE * a.area
                                  or not _near(a.box[0], b.box[0]) or not _near(a.box[1], b.box[1])):
                raise Unsupported(f"the area or box of a face of {name} away from the moved faces changed")
        terms = [_volume_change(c) for c in here]
        expected = sum(term for term, _ in terms)
        reach = sum(slack for _, slack in terms) + 1e-7 * abs(was.volume) + 1e-6
        found = now.volume - was.volume
        if abs(found - expected) > reach:
            raise Unsupported(f"the volume of {name} changes by {found * 1000:.4f} mm3, and the move gives "
                              f"{expected * 1000:.4f} mm3")
        limit = 1e-4 + max([2 * _moved(c) for c in here]
                           + [abs(x - y) for c in here for one, two in zip(c.a.box, c.b.box) for x, y in zip(one, two)]
                           + [0.0])
        if any(abs(x - y) > limit for one, two in zip(was.box, now.box) for x, y in zip(one, two)):
            raise Unsupported(f"the box of {name} changes by more than the move")


def _mm(point):
    return [units.cm_to_mm(v) for v in point]


def _offset_row(distance, faces):
    return {"kind": "offset_faces", "distance_mm": units.cm_to_mm(distance),
            "faces": [_mm(c.a.point) for c in faces]}


def _turn_row(c):
    a, b = c.a, c.b
    cross = _cross(a.normal, b.normal)
    sine, cosine = _length(cross), geometry.dot(a.normal, b.normal)
    if sine <= 1e-6:
        raise Unsupported("a face is turned to face the other way")
    axis = [v / sine for v in cross]
    level = geometry.dot(b.normal, b.point)
    share = 1 - cosine * cosine
    origin = _add([(a.level - level * cosine) / share * n for n in a.normal],
                  b.normal, (level - a.level * cosine) / share)
    origin = _add(origin, axis, geometry.dot(axis, a.centroid))
    return {"kind": "move_face", "face": _mm(a.point), "axis": axis, "origin": _mm(origin),
            "angle_deg": math.degrees(math.atan2(sine, cosine))}


def _apart(one, other):
    """Whether the boxes around two changed faces, each before and after the step, leave a gap."""
    (low, high), (least, most) = [([min(v) for v in zip(c.a.box[0], c.b.box[0])],
                                   [max(v) for v in zip(c.a.box[1], c.b.box[1])]) for c in (one, other)]
    return any(a - d > _LENGTH or c - b > _LENGTH for a, b, c, d in zip(low, high, least, most))


def _offset_groups(changed, refusal):
    """One group for each body and offset distance, keeping equally far faces together."""
    if any(c.a.kind not in ("Plane", "Cone") or c.motion[0] != "offset" for c in changed):
        raise Unsupported(refusal)
    groups = []  # (body, distance, faces)
    for c in changed:
        for body, distance, faces in groups:
            if body == c.body and abs(distance - c.motion[1]) <= _LENGTH:
                faces.append(c)
                break
        else:
            groups.append((c.body, c.motion[1], [c]))
    return groups


def _groups_meet(groups):
    return any(one[0] == other[0] and not _apart(a, b)
               for i, one in enumerate(groups) for other in groups[i + 1:] for a in one[2] for b in other[2])


def _spaced_offsets(before, changed, move, refusal):
    """The move as one offset for each body and distance, where the faces of different distances
    are apart. Raises `refusal` when the move isn't made of offsets alone. Meeting groups remain
    refused here; meeting_offset_orders offers two readings only for a checked trial."""
    groups = _offset_groups(changed, refusal)
    if _groups_meet(groups):
        raise Unsupported("its faces move by different distances and meet or pass each other. SolidCraft "
                          "moves one face at a time or offsets faces by one distance, so no order of steps "
                          "is known to give the same solid")
    # Each offset stays within the boxes of its faces only beside flat faces and cylinders along the move.
    moved = {(c.body, c.index) for c in changed}
    beside = (before[c.body].faces[n] for c in changed for n in c.a.beside if (c.body, n) not in moved)
    along = geometry.normalize(move)
    if len(groups) > 1 and any(
            f.kind != "Plane" and not (f.kind == "Cylinder" and _parallel(f.axis, along)) for f in beside):
        raise Unsupported("its faces move by different distances beside a curved face, so the solid between "
                          "two offsets isn't proven")
    return [(_offset_row(distance, faces), body)
            for body, distance, faces in sorted(groups, key=lambda g: -g[1])]


def _rows(before, changed):
    """(rows, body of each) for the one move that explains every changed face."""
    offset = _as_offset(changed)
    if offset:
        distance, faces, _ = offset
        return [(_offset_row(distance, [c for c in faces if c.body == body]), body)
                for body in dict.fromkeys(c.body for c in faces)]
    turned = [c for c in changed if c.motion[0] == "turn"]
    if turned:
        if len(changed) != 1 or turned[0].a.kind != "Plane":
            raise Unsupported(f"it turns a face and changes {len(changed)} faces in all, and only one turned "
                              "flat face can be stated")
        return [(_turn_row(turned[0]), turned[0].body)]
    move = _translation(changed)
    if move is None:
        raise Unsupported("its faces moved in different ways that no single offset or straight move explains")
    moved = {(c.body, c.index) for c in changed}
    touching = any((c.body, n) in moved for c in changed for n in c.a.beside)
    # A cone that slid along its axis is an offset, not a face to move on its own.
    if touching or any(c.a.kind == "Cone" and c.motion[0] == "offset" for c in changed):
        return _spaced_offsets(before, changed, move, (
            f"{len(changed)} faces that touch each other moved together, and SolidCraft moves one face at a time"
            if touching else "its faces moved in different ways that no single offset or straight move explains"))
    rows = []
    # Faces that grow the body go first, so that none is pushed past one that has yet to move.
    for c in sorted(changed, key=lambda c: -c.motion[1] if c.motion[0] == "offset" else 0.0):
        if c.a.kind == "Plane":
            rows.append((_offset_row(c.motion[1], [c]), c.body))
            continue
        own = _translation([c])
        rows.append(({"kind": "move_face", "face": _mm(c.a.point), "translate": _mm(own)}, c.body))
    return rows


def _seen(changed):
    """What differs after a step, for a refusal: how many faces of each kind went how far."""
    if not changed:
        return "no face differs"
    counts = {}
    for c in changed:
        if c.motion[0] == "offset":
            what = f"offset by {round(units.cm_to_mm(c.motion[1]), 4):g} mm"
        elif c.motion[0] == "shift":
            what = f"moved {round(units.cm_to_mm(_moved(c)), 4):g} mm"
        else:
            what = "turned"
        counts[c.a.kind, what] = counts.get((c.a.kind, what), 0) + 1
    rows = [f"{number} {kind} {what}" for (kind, what), number in sorted(counts.items())]
    more = f", and {len(rows) - 8} more sorts" if len(rows) > 8 else ""
    return ", ".join(rows[:8]) + more


def offset_faces(before, after, distance, picked, made=None):
    """(body name, point) of each face that an offset by `distance` cm moved, the `picked` ones first.
    `picked` holds (body name, face key) of the faces Fusion lists as picked. `made`, when given,
    holds the same of the faces it lists for the result, as they are after the step; every face
    that moved has to be one of them."""
    gone = None
    if set(before) == set(after) and any(len(before[n].faces) > len(after[n].faces) for n in before):
        changed, matched, gone = _changes_one_gone(before, after, distance, picked)
    else:
        changed, matched = _changes(before, after)
    found, why = _offset_fit(changed, distance)
    if not found or abs(found[0] - distance) > 1e-5:
        why = why or f"a {found[1][0].a.kind} face was offset by {round(units.cm_to_mm(found[0]), 4):g} mm"
        raise Unsupported("the faces that differ after it aren't an offset by its distance "
                          f"of {round(units.cm_to_mm(distance), 4):g} mm: {why} (in all: {_seen(changed)})")
    faces = {(c.body, c.index): c for c in found[1]}
    chosen = []
    for name, key in picked:
        index = before[name].keys.get(key) if name in before else None
        if index is None or (name, index) not in faces:
            raise Unsupported(f"a face it selects didn't move by its distance: {_seen(changed)}")
        chosen.append((name, index))
    _prove(before, after, changed, matched, gone)
    if made is not None:
        unread = [name for name, _ in made if name not in after]
        if unread:
            raise Unsupported(f"Fusion lists a face of {unread[0]} for the step, which isn't a solid body, so "
                              "it isn't compared")
        listed = {(name, after[name].keys.get(key)) for name, key in made}
        if any((name, matched[name][index]) not in listed for name, index in faces):
            raise Unsupported(f"a face that moved isn't among the faces Fusion lists for the step: {_seen(changed)}")
    others = [where for where in faces if where not in chosen]
    return [(where[0], _mm(faces[where].a.point)) for where in chosen + others]


def offset_readings(before, after, distance, picked):
    """Up to four trial selections, smallest first. These are never geometric proof.

    A surviving surface can suggest an offset even when its trimmed faces split or
    merge. Only edge neighbors connected tangentially to a pick are candidates.
    The converter must compare every body before accepting any of these readings.
    """
    chosen = [(name, before[name].keys[key]) for name, key in picked
              if name in before and key in before[name].keys]
    if len(chosen) != len(picked):
        return []
    candidates = []
    for name, was in before.items():
        if name not in after:
            return []
        connected = {i for body, i in chosen if body == name}
        pending = list(sorted(connected))
        while pending:
            i = pending.pop(0)
            a = was.faces[i]
            for j in sorted(a.beside - connected):
                b = was.faces[j]
                tangent = (_same_surface(a, b) or
                           a.kind == "Plane" and _touches(b, a) or
                           b.kind == "Plane" and _touches(a, b))
                if not tangent:
                    continue
                connected.add(j)
                pending.append(j)
                if any(_reaches(b, end, distance) for end in after[name].faces):
                    candidates.append((name, j))
    candidates = sorted(set(candidates) - set(chosen))
    # Avoid an exponential search. Single neighbors and the whole supported chain
    # give distinct readings, all ordered by how many faces they explicitly move.
    selections = [chosen, *[chosen + [one] for one in candidates]]
    if candidates:
        selections.append(chosen + candidates)
    unique = []
    for selection in sorted(selections, key=len):
        if selection not in unique:
            unique.append(selection)
        if len(unique) == 4:
            break
    return [[(name, _mm(before[name].faces[i].point)) for name, i in selection]
            for selection in unique]


def lands_on(faces, picked, distance):
    """Whether a flat face reaches the plane of another face that looks the same way."""
    level = picked.level + distance
    return any(face is not picked and face.kind == "Plane" and geometry.dot(face.normal, picked.normal) > 1 - _TURN
               and abs(geometry.dot(picked.normal, face.point) - level) <= _LENGTH for face in faces)


def merged_straight(before, after, distance, picked):
    """Whether the one picked flat face merged with another one after going straight between walls
    that are all square to it. An extrude of its outline does the same then."""
    (name, key), = picked
    was, now = before[name], after[name]
    if len(was.faces) != len(now.faces) + 1:
        return False
    face = was.faces[was.keys[key]]
    for wall in (was.faces[i] for i in face.beside):
        if wall.kind == "Plane":
            square = abs(geometry.dot(wall.normal, face.normal)) <= 1e-9
        else:
            square = wall.kind == "Cylinder" and _parallel(wall.axis, face.normal)
        if not square:
            return False
    changed = _changes_one_gone(before, after, distance, picked)[0]
    return (len(changed) == 1 and abs(changed[0].b.area - face.area) <= _SHARE * face.area
            and abs(now.volume - was.volume - face.area * distance) <= 1e-7 * abs(was.volume) + 1e-6)


def _outside(surface, point):
    """How far a point is outside a flat face's plane or a cone, in cm; negative on the solid's side."""
    if surface.kind == "Plane":
        return geometry.dot(surface.normal, point) - surface.level

    def value(at, way):
        out = _sub(at, surface.apex)
        return (way * math.sqrt(max(0.0, 1 - surface.slope ** 2)) * _length(_across(out, surface.axis))
                + surface.slope * geometry.dot(out, surface.axis))
    # Its outside looks away from the axis or toward it: one of the two is zero on the face.
    way = min((1, -1), key=lambda w: abs(value(surface.point, w)))
    return value(point, way)


NO_STEP = "no step"  # never shown: the refusal of the proven reading is


def _loose_pairs(was, now):
    """(the changed faces, those that are gone) of a body whose faces can't be matched one to one: each
    changed face goes with the nearest one of its kind that it reaches by an offset or a straight move."""
    found, taken = {}, set()
    same = sorted((math.dist(a.centroid, b.centroid), i, j)
                  for i, a in enumerate(was.faces) for j, b in enumerate(now.faces) if _same_surface(a, b))
    for _, i, j in same:
        if i not in found and j not in taken:
            found[i] = j
            taken.add(j)
    rest = [i for i in range(len(was.faces)) if i not in found]
    if not rest or len(rest) > _MOST:
        raise Unsupported(NO_STEP)
    pairs = {}
    for i in rest:
        for j, b in enumerate(now.faces):
            if j in taken or b.kind != was.faces[i].kind:
                continue
            try:
                motion = _motion(was.faces[i], b)
            except Unsupported:
                continue
            if motion[0] != "turn":
                pairs[i, j] = motion
    changed = []
    while pairs:
        def score(pair):
            i, j = pair
            images = {found[n] for n in was.faces[i].beside if n in found}
            return (-len(images & now.faces[j].beside), math.dist(was.faces[i].centroid, now.faces[j].centroid), i, j)
        i, j = min(pairs, key=score)
        changed.append(SimpleNamespace(index=i, a=was.faces[i], b=now.faces[j], motion=pairs[i, j]))
        found[i] = j
        pairs = {pair: motion for pair, motion in pairs.items() if pair[0] != i and pair[1] != j}
    # A face that landed in the plane of another one merged with it. One move of all faces shows where.
    move = _translation(changed) if changed else None
    if move is not None:
        for i in rest:
            a = was.faces[i]
            distance = geometry.dot(move, a.normal)
            if i in found or a.kind != "Plane" or abs(distance) <= _LENGTH:
                continue
            if any(b.kind == "Plane" and geometry.dot(a.normal, b.normal) > 1 - _TURN
                   and abs(b.level - a.level - distance) <= _LENGTH for b in now.faces):
                changed.append(SimpleNamespace(index=i, a=a, b=a, motion=("offset", distance)))
                found[i] = -1
    return changed, [i for i in rest if i not in found]


def _goes_along(c, way):
    """Whether a chamfer or a round moved by exactly `way`."""
    a, b = c.a, c.b
    if a.kind == "Plane":
        return abs(b.level - a.level - geometry.dot(a.normal, way)) <= _LENGTH
    if a.kind == "Cone":
        return _parallel(a.axis, b.axis) and _near(_add(a.apex, way), b.apex)
    if a.kind in ("Cylinder", "Torus") and _parallel(a.axis, b.axis) and a.sense == b.sense:
        gap = _sub(b.origin, _add(a.origin, way))
        return (abs(a.radius - b.radius) <= _LENGTH and abs(getattr(a, "minor", 0) - getattr(b, "minor", 0)) <= _LENGTH
                and _length(gap if a.kind == "Torus" else _across(gap, a.axis)) <= _LENGTH)
    return False


def _blend_again(top, c, was):
    """The row that puts the chamfer or the round `c` back once it's deleted and the flat face `top` has
    moved, or None when its edge can't be worked out: it's where the wall beside `c` meets the moved face."""
    up, at, slant = top.a.normal, c.b.point, c.b.normal
    out = _across(slant, up)
    if _length(out) < _TURN:
        return None
    out = geometry.normalize(out)
    rise = top.a.level + top.motion[1] - geometry.dot(up, at)
    best = None
    for n in c.a.beside - {top.index}:
        wall = was.faces[n]
        if wall.kind == "Plane":
            lean = geometry.dot(wall.normal, out)
            if abs(geometry.dot(wall.normal, up)) > _TURN or abs(lean) < _TURN:
                continue
            reach, normal = (wall.level - geometry.dot(wall.normal, at)) / lean, wall.normal
        elif wall.kind == "Cylinder" and _parallel(wall.axis, up):
            spoke = _across(_sub(at, wall.origin), wall.axis)
            if _length(spoke) < _LENGTH:
                continue
            away = geometry.normalize(spoke)
            lean = geometry.dot(away, out)
            reach, normal = (wall.radius - _length(spoke)) * lean, [wall.sense * v for v in away]
        else:
            continue
        # The wall that the blend runs along is the one that faces it most.
        if best is None or abs(lean) > best[0]:
            best = abs(lean), reach, normal
    if best is None or best[0] < 1 - _TURN:
        return None
    _, reach, wall_normal = best
    edge = _mm(_add(_add(at, up, rise), out, reach))
    if c.a.kind in ("Cylinder", "Torus"):
        radius = c.a.radius if c.a.kind == "Cylinder" else c.a.minor
        return {"kind": "fillet", "tangent_chain": False,
                "edge_sets": [{"radius_mm": units.cm_to_mm(radius), "edges": [{"point": edge}]}]}
    steep, flat = geometry.dot(slant, up), geometry.dot(slant, out)
    if abs(steep) < _TURN:
        return None
    on_top, on_wall = abs(reach + steep * rise / flat), abs(rise + flat * reach / steep)
    if min(on_top, on_wall) <= _LENGTH:
        return None
    row = {"kind": "chamfer", "distance_mm": units.cm_to_mm(on_top), "edges": [edge]}
    if abs(on_top - on_wall) > _LENGTH:
        if abs(up[2] - wall_normal[2]) < _TURN:
            return None  # nothing says which of the two faces is the first one
        row.update(distance2_mm=units.cm_to_mm(on_wall), reference_flip=up[2] < wall_normal[2])
    return row


def _with_blends(offsets, changed, was):
    """The moves of flat faces that took the chamfers and rounds beside them along. SolidCraft moves one
    face at a time, so the blends are deleted, the flat face moves alone, and they come back on its new
    edges. A cone that the move cuts off anyway isn't deleted: SolidCraft refuses that on imported pins. Gives the rows and the changes they cover."""
    rows, covered = [], []
    for top in offsets:
        if top.a.kind != "Plane":
            continue
        way = [top.motion[1] * v for v in top.a.normal]
        along = [c for c in changed if c.index in top.a.beside and _goes_along(c, way)]
        again = [_blend_again(top, c, was) for c in along]
        if not along or None in again or any(c is one for c in along for one in covered):
            continue
        own = {}
        for row in again:
            # Edges with the same size go into one step, as they can meet at corners.
            edges = "edges" if row["kind"] == "chamfer" else "edge_sets"
            size = [(key, round(value, 6) if isinstance(value, float) else value)
                    for key, value in row.items() if key != edges]
            same = own.setdefault(tuple(size), row)
            if same is not row:
                same[edges] += row[edges]
        # A shorter pin loses its whole chamfer when its end moves, so nothing is left to delete.
        stays = [c for c, row in zip(along, again) if not (
            c.a.kind == "Cone" and row["kind"] == "chamfer"
            and units.cm_to_mm(-top.motion[1]) > row.get("distance2_mm", row["distance_mm"]))]
        if stays:
            rows.append({"kind": "delete_faces", "faces": [_mm(c.a.point) for c in stays], "heal": True})
        rows += [_offset_row(top.motion[1], [top]), *own.values()]
        covered += [top, *along]
    return rows, covered


def _pushed(c, offsets, was, now):
    """Whether a round only went along with the faces beside it that moved, as it does in SolidCraft then.
    A hole that moved sideways while the flat face around it was offset did not."""
    c.still = [(was.faces[n],) * 2 for n in c.a.beside if any(_same_surface(was.faces[n], face) for face in now.faces)]
    beside = [top for top in offsets if top.a.kind == "Plane" and c.index in top.a.beside]
    way = _translation(beside) if beside else None
    if way is not None and (_near(_translation([c]), way) if c.a.kind == "Sphere" else _goes_along(c, way)):
        return True
    return _slid(c, offsets) or _slid_by_cylinder(c, offsets)


def flush_moves(before, after):
    """The ways, each the row and body of one flat face that moved until it is flush with another face of
    its body, which makes one face of both, or NO_STEP. The faces between the two planes are gone then, however many.

    The volume shows it: it changes by the face's area times its way, and the faces on the plane it
    reached grow by that area. It is only a trial all the same, and stated as a move of the face, because
    SolidCraft's offset refuses some faces that end flush with a corner of the body. Raising a step and
    pulling out its side can give the same body. The shorter way comes first then.
    """
    if set(before) != set(after):
        raise Unsupported(NO_STEP)
    found = []
    for name in before:
        was, now = before[name], after[name]
        grown = now.volume - was.volume
        if len(now.faces) >= len(was.faces) or abs(grown) <= 1e-7 * abs(was.volume) + 1e-6:
            if (len(now.faces) != len(was.faces) or abs(grown) > 1e-7 * abs(was.volume) + 1e-6
                    or not _near(was.box[0], now.box[0]) or not _near(was.box[1], now.box[1])):
                raise Unsupported(NO_STEP)  # another body changed as well
            continue
        flat = lambda faces, normal, level: [f for f in faces if f.kind == "Plane"
                                             and geometry.dot(f.normal, normal) > 1 - _TURN
                                             and abs(geometry.dot(normal, f.point) - level) <= _LENGTH]
        for face in was.faces:
            if face.kind != "Plane":
                continue
            levels = []
            for other in was.faces:
                if other is face or other.kind != "Plane" or geometry.dot(face.normal, other.normal) <= 1 - _TURN:
                    continue
                level = geometry.dot(face.normal, other.point)
                if abs(level - face.level) > _LENGTH and all(abs(level - one) > _LENGTH for one in levels):
                    levels.append(level)
            for level in levels:
                way = level - face.level
                there = [sum(f.area for f in flat(side.faces, face.normal, level)) for side in (was, now)]
                left = [sum(f.area for f in flat(side.faces, face.normal, face.level)) for side in (was, now)]
                if (abs(face.area * way - grown) <= 1e-5 * abs(grown)
                        and abs(there[1] - there[0] - face.area) <= 1e-5 * face.area
                        and abs(left[0] - left[1] - face.area) <= 1e-5 * face.area):
                    found.append((abs(way), name, {"kind": "move_face", "face": _mm(face.point),
                                                   "translate": _mm([v * way for v in face.normal])}))
    if not found or len({name for _, name, _ in found}) != 1:
        raise Unsupported(NO_STEP)
    return [[(row, name)] for _, name, row in sorted(found, key=lambda way: way[0])[:3]]


def _plane_patch(face, neighbors, levels):
    """Interior point and area of a convex flat patch at the given plane levels.

    Each neighbor's inside is taken from the original point on the face, including a concave
    step whose wall looks away from that face. Callers check the original patch's area first:
    a hole or a nonconvex outline cannot be replaced with its convex enclosure.
    """
    if any(f.kind != "Plane" for f in neighbors):
        raise Unsupported(NO_STEP)
    cuts = []
    for other in neighbors:
        side = geometry.dot(other.normal, face.point) - other.level
        if abs(side) <= _LENGTH:
            continue  # a coplanar neighbor doesn't bound this patch
        sign = 1 if side > 0 else -1
        cuts.append(([sign * v for v in other.normal], sign * levels.get(id(other), other.level)))
    normal, level = face.normal, levels.get(id(face), face.level)
    points = []
    for i, (one, first) in enumerate(cuts):
        for two, second in cuts[i + 1:]:
            cross = _cross(one, two)
            det = geometry.dot(normal, cross)
            if abs(det) <= _TURN:
                continue
            numerator = _add(_add([level * v for v in cross], _cross(two, normal), first),
                             _cross(normal, one), second)
            point = [v / det for v in numerator]
            if (all(geometry.dot(n, point) >= d - _LENGTH for n, d in cuts)
                    and not any(_near(point, old) for old in points)):
                points.append(point)
    if len(points) < 3:
        raise Unsupported(NO_STEP)
    center = [sum(p[k] for p in points) / len(points) for k in range(3)]
    x, y = _basis(normal)
    points.sort(key=lambda p: math.atan2(geometry.dot(_sub(p, center), y), geometry.dot(_sub(p, center), x)))
    area = abs(sum(geometry.dot(normal, _cross(_sub(p, center), _sub(q, center)))
                   for p, q in zip(points, points[1:] + points[:1]))) / 2
    if area <= _LENGTH * _LENGTH:
        raise Unsupported(NO_STEP)
    return center, area


def _current_offset_rows(before, groups):
    """Offset rows with selectors inside each intermediate flat patch, never on an old surface."""
    rows, levels = [], {}
    for body, distance, faces in groups:
        points = []
        for c in faces:
            neighbors = [before[body].faces[n] for n in sorted(c.a.beside)]
            _, original_area = _plane_patch(c.a, neighbors, {})
            if abs(original_area - c.a.area) > _SHARE * c.a.area:
                raise Unsupported(NO_STEP)
            point, _ = _plane_patch(c.a, neighbors, levels)
            points.append(_mm(point))
        row = _offset_row(distance, faces)
        row["faces"] = points
        rows.append((row, body))
        for c in faces:
            levels[id(c.a)] = c.a.level + distance
    return rows


def meeting_offset_orders(before, after):
    """Two trial orders, one offset per body and distance, when swept face boxes meet.

    For parallel planes project their old and new positions on one common normal. If A's
    interval of travel contains B's old position, B should move first; otherwise A would meet
    B before B moved. This puts an outward face ahead of the inward face that would catch it,
    and also orders two inward or two outward moves of a stepped block. Dependencies between
    distance groups are followed first, with larger outward offsets breaking ties. A cycle
    falls back to that outward-first order; no intermediate solid is claimed proven. The only
    other reading reverses the whole group order, and the rebuilt bodies must match either way.

    Selectors are recomputed separately for each order. Intersect the selected plane with its
    neighbors at their current levels, check that those planes enclose the original face's area,
    then use the interior mean of the new polygon's vertices. After each row, update the moved
    planes' levels, so a face already moved is used at its new place when locating later faces.
    A hole, a nonconvex patch, a curved neighbor, or a turned surface stays outside this reading.
    The timeline's later inner_points pass must preserve these intermediate selectors.
    """
    changed, _ = _changes(before, after)
    if any(c.a.kind != "Plane" or c.motion[0] != "offset" for c in changed):
        raise Unsupported(NO_STEP)
    groups = _offset_groups(changed, NO_STEP)
    if not _groups_meet(groups):
        raise Unsupported(NO_STEP)
    dependencies = [set() for _ in groups]
    for i, (body, _, faces) in enumerate(groups):
        for j, (other_body, _, others) in enumerate(groups):
            if i == j or body != other_body:
                continue
            for a in faces:
                for b in others:
                    if _apart(a, b) or not _parallel(a.a.normal, b.a.normal):
                        continue
                    start, end, obstacle = [geometry.dot(a.a.normal, p)
                                            for p in (a.a.point, a.b.point, b.a.point)]
                    if min(start, end) - _LENGTH <= obstacle <= max(start, end) + _LENGTH:
                        dependencies[i].add(j)
    pending = sorted(range(len(groups)), key=lambda i: -groups[i][1])
    order = []
    while pending:
        ready = next((i for i in pending if not dependencies[i].intersection(pending)), pending[0])
        pending.remove(ready)
        order.append(groups[ready])
    return [_current_offset_rows(before, order), _current_offset_rows(before, list(reversed(order)))]


def flat_move_orders(before, after):
    """Trial orders of matched flat offsets; trimmed neighbors are not moved surfaces.

    Positive offsets grow the solid, so the outermost reading puts those first.
    No intermediate solid is proven here: the whole trial must be compared.
    """
    changed, _ = _changes(before, after)
    if len(changed) < 2 or any(c.a.kind != "Plane" or c.motion[0] != "offset" for c in changed):
        raise Unsupported(NO_STEP)
    orders = [sorted(changed, key=lambda c: -c.motion[1]),
              sorted(changed, key=lambda c: abs(c.motion[1])), changed]
    ways = []
    for order in orders:
        rows = [(_offset_row(c.motion[1], [c]), c.body) for c in order]
        if rows not in ways:
            ways.append(rows)
    return ways


def reshaped_flat_moves(before, after):
    """A trial of one flat-face group when trimming changed the neighbor graph.

    Match supporting surfaces first, then parallel planes by place, without using neighbors as
    a score. Curves must keep their surfaces. A wholly new or gone patch must lie in the sweep
    of a moved plane and touch the group; every retrimmed patch must also touch it. None of this
    proves the intermediate trims: the finished bodies must be rebuilt and compared.
    """
    from .moved_end import surface_patches, unchanged
    if set(before) != set(after):
        raise Unsupported(NO_STEP)
    try:
        _changes(before, after)
    except Unsupported:
        pass
    else:
        raise Unsupported(NO_STEP)  # leave all existing strict readings first
    rows = []
    for name in before:
        was, now = map(surface_patches, (before[name], after[name]))
        found, taken = {}, set()
        pairs = sorted((math.dist(a.centroid, b.centroid), i, j)
                       for i, a in enumerate(was.faces) for j, b in enumerate(now.faces)
                       if _same_surface(a, b))
        for _, i, j in pairs:
            if i not in found and j not in taken:
                found[i] = j
                taken.add(j)
        rest = [i for i in range(len(was.faces)) if i not in found]
        if len(rest) > _MOST:
            raise Unsupported(NO_STEP)
        pairs = sorted((math.dist(a.centroid, b.centroid), i, j)
                       for i, a in enumerate(was.faces) if i not in found for j, b in enumerate(now.faces)
                       if j not in taken and a.kind == b.kind == "Plane"
                       and geometry.dot(a.normal, b.normal) > 1 - _TURN)
        changed = []
        for _, i, j in pairs:
            if i in found or j in taken:
                continue
            a, b = was.faces[i], now.faces[j]
            found[i] = j
            taken.add(j)
            changed.append(SimpleNamespace(body=name, index=i, a=a, b=b, motion=_motion(a, b)))
        if not changed:
            if len(found) == len(was.faces) == len(now.faces) and all(
                    unchanged(was.faces[i], now.faces[j]) for i, j in found.items()):
                continue
            raise Unsupported(NO_STEP)
        distance = changed[0].motion[1]
        equal = all(abs(c.motion[1] - distance) <= _LENGTH for c in changed)
        move = _translation(changed)
        if abs(distance) <= _LENGTH or not equal and move is None:
            raise Unsupported(NO_STEP)
        picked, reached = {c.index for c in changed}, {found[c.index] for c in changed}

        def swept(face):
            for c in changed:
                low = sum(min(n * a, n * b) for n, a, b in zip(c.a.normal, *face.box))
                high = sum(max(n * a, n * b) for n, a, b in zip(c.a.normal, *face.box))
                if (low >= min(c.a.level, c.b.level) - _LENGTH
                        and high <= max(c.a.level, c.b.level) + _LENGTH):
                    return True
            return False

        gone = set(range(len(was.faces))) - set(found)
        new = set(range(len(now.faces))) - taken
        for shape, loose, group in ((was, gone, picked), (now, new, reached)):
            for i in loose:
                f = shape.faces[i]
                if f.kind not in ("Plane", "Cylinder", "Cone", "Sphere", "Torus") or not swept(f):
                    raise Unsupported(NO_STEP)
                if not f.beside & group:
                    raise Unsupported(NO_STEP)
        retrimmed = set()
        for i, j in found.items():
            if i in picked or unchanged(was.faces[i], now.faces[j]):
                continue
            if not (was.faces[i].beside & (picked | gone) or now.faces[j].beside & (reached | new)):
                raise Unsupported(NO_STEP)
            retrimmed.add(i)
        _prove({name: was}, {name: now}, changed, {name: found}, nearby={name: retrimmed})
        if equal:
            # Distinct coplanar floors may remain distinct in the rebuilt solid too.
            points = [_mm(f.point) for c in changed for f in c.a.pieces]
            rows.append(({"kind": "offset_faces", "distance_mm": units.cm_to_mm(distance), "faces": points}, name))
        else:
            rows += [({"kind": "move_face", "face": _mm(f.point), "translate": _mm(move)}, name)
                     for c in changed for f in c.a.pieces]
    if not rows:
        raise Unsupported(NO_STEP)
    return [rows]


def likely_moves(before, after):
    """The rows (fields, body name) of the most likely move of faces, without a proof that they give what
    Fusion made: the faces that grow the body go first, all that go equally far in one step. A flat face that
    took a chamfer or a round along moves without it, and gets it again."""
    if set(before) != set(after):
        raise Unsupported(NO_STEP)
    rows = []
    for name in before:
        was, now = before[name], after[name]
        if (len(was.faces) == len(now.faces) and abs(was.volume - now.volume) <= 1e-9 * abs(was.volume)
                and _near(was.box[0], now.box[0]) and _near(was.box[1], now.box[1])):
            continue
        changed, _ = _loose_pairs(was, now)
        # A surface that no move leads to would be missing, and the sizes of the body needn't show that.
        known = [*was.faces, *(c.b for c in changed)]
        if any(face.kind in ("Plane", "Cylinder", "Cone", "Sphere", "Torus")
               and not any(_same_surface(face, one) for one in known) for face in now.faces):
            raise Unsupported(NO_STEP)
        offsets = [c for c in changed if c.motion[0] == "offset"]
        for c in changed:
            c.body = name
        travel = [c for c in changed if c.motion[0] == "shift"]
        again, covered = _with_blends(offsets, changed, was)
        rows += [(row, name) for row in again]
        offsets, travel = ([c for c in some if not any(c is one for one in covered)] for some in (offsets, travel))
        groups = []
        for c in sorted(offsets, key=lambda c: -c.motion[1]):
            if groups and abs(groups[-1][0].motion[1] - c.motion[1]) <= _LENGTH:
                groups[-1].append(c)
            else:
                groups.append([c])
        steps = [(_offset_row(group[0].motion[1], group), name) for group in groups]
        steps += [({"kind": "move_face", "face": _mm(c.a.point), "translate": _mm(_translation([c]))}, name)
                  for c in travel if not _pushed(c, offsets, was, now)]
        if not steps and not again:
            raise Unsupported(NO_STEP)
        rows += steps
    if not rows:
        raise Unsupported(NO_STEP)
    return rows


def _chamfer_move(before, after, distance, picked):
    """Match the picked flat face and the chamfer surfaces translated beside it."""
    changed, matched = _changes(before, after)
    name, key = picked
    index = before[name].keys.get(key) if name in before else None
    top = next((c for c in changed if c.body == name and c.index == index), None)
    if top is None or top.a.kind != "Plane" or top.motion[0] != "offset" or abs(top.motion[1] - distance) > 1e-5:
        raise Unsupported(f"the face it selects isn't a flat one that moved by its distance: {_seen(changed)}")
    chamfers = [c for c in changed if c is not top]
    way = [distance * n for n in top.a.normal]
    for c in chamfers:
        move = _translation([top, c]) if c.motion[0] == "offset" and c.a.kind in ("Plane", "Cone") else None
        if c.body != name or c.index not in top.a.beside or move is None or not _near(move, way, 1e-5):
            raise Unsupported(f"a {c.a.kind} face isn't a chamfer that moved with the face beside it: {_seen(changed)}")
    if not chamfers:
        raise Unsupported("no chamfer moved")
    return changed, matched, top, chamfers


def with_chamfers(before, after, distance, picked, point, certain=True):
    """The rows (fields, body name) of an offset by `distance` cm of one flat face that took the
    chamfers beside it along. `picked` is its (body name, face key), and `point` a point well inside it.

    A chamfer goes by less than the face, so each distance is an offset of its own. SolidCraft takes
    no chamfer along. The solid between the offsets has to exist: a face that goes out goes first,
    and one that goes in goes last, after the chamfers have cut deeper into it. That isn't looked at
    without `certain`."""
    changed, matched, top, chamfers = _chamfer_move(before, after, distance, picked)
    name, _ = picked
    # The face while the chamfers cut deepest into it: it has to be there, and what else ends on it
    # has to be clear of them.
    was = before[name]
    if distance > 0:
        cuts, there = [c.a for c in chamfers], _add(point, top.a.normal, distance)
    else:
        cuts, there = [c.b for c in chamfers], list(point)
    if certain and any(_outside(c.a, point) > -_LENGTH or _outside(cut, there) > -_LENGTH for c, cut in zip(chamfers, cuts)):
        raise Unsupported("the chamfers beside it would use up the face it selects before it moves")
    for n in top.a.beside - {c.index for c in chamfers} if certain else ():
        face = was.faces[n]
        if face.kind == "Plane" and abs(geometry.dot(face.normal, top.a.normal)) <= 1e-6 and _outside(face, point) < 0:
            continue
        corners = [[x, y, z] for x in (face.box[0][0], face.box[1][0]) for y in (face.box[0][1], face.box[1][1])
                   for z in (face.box[0][2], face.box[1][2])]
        level = geometry.dot(top.a.normal, there)
        if face.kind != "Cylinder" or face.sense > 0 or not _parallel(face.axis, top.a.normal) or any(
                _outside(cut, _add(at, top.a.normal, level - geometry.dot(top.a.normal, at))) > -_LENGTH
                for cut in cuts for at in corners):
            raise Unsupported(f"a {face.kind} face beside the face it selects is too near to a chamfer that moved")
    _prove(before, after, changed, matched)
    return _chamfer_offset_rows(top, chamfers, distance, point)


def _chamfer_offset_rows(top, chamfers, distance, point):
    """The measured chamfer offsets, in the same order as with_chamfers."""
    name = top.body
    groups = []
    for c in chamfers:
        same = next((g for g in groups if abs(g[0].motion[1] - c.motion[1]) <= _LENGTH), None)
        if same:
            same.append(c)
        else:
            groups.append([c])
    rows = [(_offset_row(group[0].motion[1], group), name) for group in groups]
    own = ({"kind": "offset_faces", "distance_mm": units.cm_to_mm(distance), "faces": [_mm(point)]}, name)
    return [own, *rows] if distance > 0 else [*rows, own]


def _wall_along(a, b, up, move):
    """A straight wall with one end translated and the other fixed.

    The box must gain or lose exactly the move at one end, and its area must gain or lose
    the same strip. Oblique boxes or a cylinder cut across a chamfer can fail this conservative
    test; they don't get this reading just because their underlying surface stayed put.
    """
    from . import moved_end
    if not moved_end._wall(a, b, up, move):
        return False
    low, high = moved_end._span(a, up)
    below, above = moved_end._span(b, up)
    distance = geometry.dot(up, move)
    at_top = abs(low - below) <= _LENGTH and abs(high + distance - above) <= _LENGTH
    at_bottom = abs(high - above) <= _LENGTH and abs(low + distance - below) <= _LENGTH
    if not (at_top or at_bottom) or min(high - low, above - below) <= _LENGTH:
        return False
    if a.kind == "Plane":
        across = geometry.normalize(_cross(a.normal, up))
        left, right = moved_end._span(a, across)
        strip = right - left
    else:
        # Square-ended cylinders (including partial ones) keep their area per unit length.
        strip = a.area / (high - low)
    expected = strip * ((above - below) - (high - low))
    return abs(b.area - a.area - expected) <= max(_SHARE * max(a.area, b.area), 1e-7)


def chamfer_along_ways(before, after, distance, picked, point, step, inside):
    """Trials of a completely accounted-for chamfer translation beside straight walls.

    Every matched face must be unchanged, a rigidly translated picked face or chamfer, or a
    wall lengthened/shortened by the move. Unlike the intermediate-solid proof in with_chamfers,
    proximity to a hole, boss, or rounded corner is irrelevant here. Only the finished bodies
    are explained: the converter must still check the rebuilt part before keeping either trial.
    A safe cut through the walls adds the existing moved_end reading as the second way.
    """
    from . import moved_end
    _, matched, top, chamfers = _chamfer_move(before, after, distance, picked)
    move = [distance * n for n in top.a.normal]
    moving = {c.index for c in [top, *chamfers]}
    name = top.body
    for body, was in before.items():
        now = after[body]
        for i, j in matched[body].items():
            a, b = was.faces[i], now.faces[j]
            if body == name and i in moving:
                fits = moved_end._equal(a, b, move)
            elif _same_surface(a, b) and moved_end.unchanged(a, b):
                continue
            else:
                fits = body == name and _wall_along(a, b, top.a.normal, move)
            if not fits:
                raise Unsupported(NO_STEP)
        # The translated faces sweep a constant section; the walls add no swept volume.
        section = moved_end._facing([c.a for c in [top, *chamfers]], top.a.normal) if body == name else 0.0
        if section is None or abs(now.volume - was.volume - distance * section) > max(1e-6 * abs(was.volume), 1e-7):
            raise Unsupported(NO_STEP)
        shift = move if body == name else [0.0, 0.0, 0.0]
        if any(abs(x - y) > _LENGTH and abs(x + d - y) > _LENGTH
               for one, other in zip(was.box, now.box) for x, y, d in zip(one, other, shift)):
            raise Unsupported(NO_STEP)
    ways = [_chamfer_offset_rows(top, chamfers, distance, point)]
    try:
        found = moved_end.read(before[name], after[name])
        if _near([found.far * n for n in found.way], move):
            ways.append([(row, name) for row in moved_end.rows(name, before[name], after[name], step, inside)])
    except (Unsupported, AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        pass  # no safe cut: the measured offsets remain a trial
    return ways


def offset_blend_ways(before, after, distance, picked, point):
    """Unproven readings of one picked wall and its traveling blends.

    Reintersecting the picked wall alone is the smallest reading. The other readings explicitly
    move the chamfers, or remove and remake the blends at the new edge. These are only trials;
    none of the intermediate-solid checks in with_chamfers are changed.
    """
    changed, _ = _changes(before, after)
    name, key = picked
    was = before.get(name)
    index = was.keys.get(key) if was is not None else None
    top = next((c for c in changed if c.body == name and c.index == index), None)
    if (top is None or top.a.kind != "Plane" or top.motion[0] != "offset"
            or abs(top.motion[1] - distance) > 1e-5):
        raise Unsupported(NO_STEP)
    way = [distance * n for n in top.a.normal]
    blends = [c for c in changed if c is not top]
    if not blends or any(c.body != name or c.index not in top.a.beside or not _goes_along(c, way)
                         for c in blends):
        raise Unsupported(NO_STEP)
    ways = []
    if all(c.motion[0] == "offset" and c.a.kind in ("Plane", "Cone") for c in blends):
        # The measured distance already includes the real angle of each chamfer.
        groups = []
        for c in blends:
            same = next((g for g in groups if abs(g[0].motion[1] - c.motion[1]) <= _LENGTH), None)
            if same is None:
                groups.append([c])
            else:
                same.append(c)
        rows = [(_offset_row(group[0].motion[1], group), name) for group in groups]
        own = ({"kind": "offset_faces", "distance_mm": units.cm_to_mm(distance), "faces": [_mm(point)]}, name)
        ways.append([own, *rows] if distance > 0 else [*rows, own])
    again, covered = _with_blends([top], changed, was)
    if len(covered) == len(changed):
        ways.append([(row, name) for row in again])
    if not ways:
        raise Unsupported(NO_STEP)
    return ways


def inner_points(entry, bodies):
    """Move the picked points of a face move well inside their faces, with the marker just before it."""
    if entry.pop("_current_face_points", False):
        return  # already inside the intermediate faces, which the rolled-back body doesn't have
    faces = [face for body in bodies for face in items(body.faces)]
    for step in [entry, *entry.get("_more_steps", [])]:
        def inside(point):
            here = [face for face in faces if math.dist(_mm(_xyz(face.pointOnFace)), point) < 1e-6]
            return _mm(_xyz(inner_point(here[0]))) if here else point
        if "face" in step:
            step["face"] = inside(step["face"])
        elif "faces" in step:
            step["faces"] = [inside(point) for point in step["faces"]]


def extract_face_move(feature, tid, name, suppressed, ctx):
    """A step Fusion gives only as a plain Feature. Its faces are read just before it, and
    settle_face_move compares them with those just after it."""
    if suppressed:
        raise Unsupported(_PLAIN + "a suppressed step has no result to compare")
    if getattr(ctx, "read_only", False):
        raise Unsupported(_PLAIN + "a linked design's timeline isn't rolled, so the bodies around it can't be read")
    component = ctx.starts.component or getattr(feature, "parentComponent", None)
    try:
        before = shapes_of(items(component.bRepBodies))
    except (AttributeError, RuntimeError, ValueError) as exc:
        raise Unsupported(f"{_PLAIN}the bodies just before it can't be read: {exc}") from exc
    return {"id": tid, "name": name, "kind": "offset_faces", "suppressed": False,
            "_face_move": (component, before, ctx)}


def settle_face_move(entry, state, feature=None):
    """Make `entry` the move that the step made, read with the marker just after it. Returns the
    names of the bodies it moved faces of."""
    component, before, ctx = state
    try:
        after = shapes_of(items(component.bRepBodies))
    except (AttributeError, RuntimeError, ValueError) as exc:
        raise Unsupported(f"{_PLAIN}the bodies just after it can't be read: {exc}") from exc
    try:
        changed, matched = _changes(before, after)
        if not changed:
            raise NothingHere(_PLAIN + "no face of this part differs after it")
        rows = _rows(before, changed)
        _prove(before, after, changed, matched)
    except NothingHere:
        raise
    except Unsupported as why:
        refusal = f"{_PLAIN}it isn't a face move that can be worked out: {why}"
        try:
            result = _moved_ends(entry["name"], component, before, after)
            rows, trial = result if result is not None else (None, False)
        except Unsupported as other:
            rows, trial, refusal = None, False, f"{refusal}; {other}"
        ends = rows if trial else None  # a try beside the others, never in place of one
        if rows is not None and not trial:
            ctx.warn(f"Info: {entry['name']}: this step moves a whole end of the body. SolidCraft moves one face "
                     "at a time, so it is exported as steps that cut the end off, move it, and join it again")
            return fill_steps(entry, rows, False)
        ways = []
        current_points = False
        try:
            try:
                ways = meeting_offset_orders(before, after)
                current_points = True
            except Unsupported:
                try:
                    ways = flush_moves(before, after)
                except Unsupported:
                    ways = flat_move_orders(before, after)
            rows = ways[0]
        except Unsupported:
            try:
                try:
                    changes, _ = _changes(before, after)
                except Unsupported:
                    changes = []  # the existing loose blend reading may handle vanished faces
                if any(c.motion[0] == "turn" or (c.a.kind in ("Cylinder", "Sphere", "Torus")
                                                and c.motion[0] == "offset") for c in changes):
                    rows = None
                else:
                    rows = likely_moves(before, after)
            except Unsupported:
                rows = None
        others = [(way, "the offset groups in the opposite order" if current_points else None) for way in ways[1:]]
        if ends is not None:
            others.append((ends, "the end cut off, moved, and joined again"))
        try:
            others += [(way, "the flat faces matched by their place") for way in reshaped_flat_moves(before, after)]
        except Unsupported:
            pass
        if rows is None and others:
            (rows, _), others = others[0], others[1:]
        others = [(way, note) for way, note in others if way != rows]
        if rows is None or not ctx.tries(entry["name"], refusal):
            raise Unsupported(refusal) from why
        alternatives = []
        for alternate, note in others:
            made = {"id": entry["id"], "name": entry["name"]}
            fill_steps(made, alternate, len(before) > 1)
            alternative = {"steps": [made, *made.pop("_more_steps", [])], "if_shape_differs": True}
            if note:
                alternative["note"] = note
            alternatives.append(alternative)
        bodies = fill_steps(entry, rows, len(before) > 1)
        if alternatives:
            entry["other_ways"] = alternatives
        if current_points:
            entry["_current_face_points"] = True
        return bodies
    return fill_steps(entry, rows, len(before) > 1)


def _moved_ends(step, component, before, after):
    """(rows (fields, body name), trial) for a step that moves a whole end of each body it changes, or None for
    one that the likely moves write in fewer steps."""
    from . import moved_end
    if set(before) != set(after):
        return None
    try:
        bodies, found = {str(body.name): body for body in items(component.bRepBodies)}, []
        trial = False
        for name, was in before.items():
            now = after[name]
            if len(was.faces) == len(now.faces) and all(map(moved_end.unchanged, was.faces, now.faces)):
                continue
            reading = moved_end.read(was, now)
            if moved_end.plain_pin(reading):
                return None
            trial = trial or reading.trial
            found += [(row, name) for row in moved_end.rows(name, was, now, step, moved_end.within(bodies[name]))]
        return (found, trial) if found else None
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return None  # the shapes don't tell


def fill_steps(entry, rows, several):
    """Make `entry` the steps of `rows`, which are (fields, body name). `several` says that the part
    has more than one body, so each step names its own. Returns the bodies they move faces of."""
    steps = []
    for number, (row, body) in enumerate(rows, start=1):
        step = {"id": entry["id"] if number == 1 else f"{entry['id']}_{number}",
                "name": entry["name"] if number == 1 else f"{entry['name']}_{number}",
                "suppressed": False, **row}
        if several:
            step["body"] = body
        steps.append(step)
    entry.clear()
    entry.update(steps[0])
    if steps[1:]:
        entry["_more_steps"] = steps[1:]
    return list(dict.fromkeys(body for _, body in rows))
