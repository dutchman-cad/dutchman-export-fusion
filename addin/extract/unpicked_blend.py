"""A fillet, chamfer, or shell whose picks Fusion doesn't give, worked out from the bodies around it.

The faces and edges of the part's bodies are compared just before and just after the step.

Fillet and chamfer: a face that stays keeps its surface, so a face on any other surface is new. An
edge is picked when it is gone, and a new face of the right shape runs along it on both of its faces.
The size is measured from that face. Every sharp edge that is gone has to have such a face, and every
new face has to be that of an edge, or the corner between the faces of edges that meet.

Shell: a face that stays closed has a wall of the step's thickness behind it, and an opened one has
none. Every new face has to be the other side of such a wall.

A step is refused when a face is gone altogether: then the edges on either side of it, with different
sizes, can explain the same change.
"""

import itertools
import math
from types import SimpleNamespace

from . import face_moves, features, geometry, units
from .common import component_key, items, native, param_value, type_name
from .features import LostInput, Unsupported

_FIT = 1e-5      # cm that a face may be from where a size puts it, and that two sizes may differ
_STROKE = 1e-4   # cm that the points along an edge may leave out of its curve
_BESIDE = 3e-4   # cm, to tell along which edge a face runs; never how large it is
_SMOOTH = 1e-3   # how much the normals beside an edge differ when there is something to cut
_AREA = 1e-6     # how much an area may differ, as a share, and still be unchanged
_ALONG = (.1, .3, .5, .7, .9)

_SETS = {"fillet": ("ConstantRadiusFilletEdgeSet",),
         "chamfer": ("EqualDistanceChamferEdgeSet", "TwoDistancesChamferEdgeSet", "DistanceAndAngleChamferEdgeSet")}
_UNREADABLE = (AttributeError, RuntimeError, TypeError)


def _refuse(why):
    raise Unsupported(why)


# What Fusion gives

def _is_lost(feature, kind):
    """Whether a pick of the step is missing, or is something other than an edge (or face, for a
    shell). False for a kind of step that has other reasons to be refused."""
    if kind == "shell":
        try:
            features.shell_walls(feature)
        except Unsupported:
            return False  # its thickness is what can't be exported
        try:
            picks = items(feature.inputEntities)
            return not picks or any(type_name(pick) != "BRepFace" or pick.pointOnFace is None for pick in picks)
        except _UNREADABLE:
            return True
    if kind == "fillet" and _value(feature, "isG2"):
        return False
    if kind == "fillet" and _value(feature, "filletFeatureType"):
        return _value(feature, "filletFeatureType") == 1 and _rule_is_lost(feature)
    try:
        sets = items(feature.edgeSets)
        if any(type_name(each) not in _SETS[kind] for each in sets):
            return False
        for each in sets:
            picks = items(getattr(each, "edges", None) or getattr(each, "entities", None))
            if not picks or any(pick.pointOnEdge is None for pick in picks):
                return True
    except _UNREADABLE:
        return True
    return not sets


def _rule_is_lost(feature):
    """The same for a rule fillet with one radius. It holds faces and features, and no edge sets."""
    try:
        settings = feature.ruleFilletSettings
        if settings.isConstantRadius is not True:
            return False
        keys = ("facesOrFeatures",) if int(settings.ruleType) == 0 else ("facesOrFeaturesOne", "facesOrFeaturesTwo")
    except _UNREADABLE:
        return False
    try:
        return not all(items(getattr(settings, key)) for key in keys)
    except _UNREADABLE:
        return True


def _value(owner, key):
    try:
        value = param_value(getattr(owner, key, None))
        return None if value is None else float(value)
    except (RuntimeError, TypeError, ValueError):
        return None


def _stated(feature, kind):
    """The sizes that Fusion still gives, in cm and radians: [radius] for a fillet, and [(kind of set,
    first distance, second distance or angle)] for a chamfer. None when one of them can't be read."""
    if kind == "fillet" and _value(feature, "filletFeatureType") == 1:
        size = _value(feature.ruleFilletSettings, "radius")
        return None if size is None else [size]
    try:
        sets = items(feature.edgeSets)
    except _UNREADABLE:
        return None
    found = []
    for each in sets:
        name = type_name(each)
        if kind == "fillet":
            weight = _value(each, "tangencyWeight")
            if _value(each, "isChordLength") or weight is not None and abs(weight - 1) > 1e-9:
                _refuse("only a plain constant radius can be worked out")
            size = _value(each, "radius")
        else:
            first = _value(each, "distance")
            first = _value(each, "distanceOne") if first is None else first
            other = _value(each, {"TwoDistancesChamferEdgeSet": "distanceTwo",
                                  "DistanceAndAngleChamferEdgeSet": "angle"}.get(name, "distance"))
            size = None if first is None or other is None else (name, first, other)
        if size is None:
            return None
        found.append(size)
    return found or None


def _plain_corner(feature, kind):
    """How many edges may meet at a vertex and still have the corner that SolidCraft gives them."""
    try:
        if kind == "chamfer":
            # The default and mitered corners, and a blended one, which only differs from three edges on.
            return {0: math.inf, 1: math.inf, 2: 2}.get(int(getattr(feature, "cornerType", 0) or 0), 1)
        return 1 if getattr(feature, "isRollingBallCorner", True) is False else math.inf
    except (RuntimeError, TypeError, ValueError):
        return 1


# The bodies around the step

def _xyz(point):
    return [float(point.x), float(point.y), float(point.z)]


def _add(a, b, scale=1.0):
    return [x + scale * y for x, y in zip(a, b)]


def _across(vector, axis):
    return _add(vector, axis, -geometry.dot(vector, axis))


def _edge(edge, keys):
    """An edge between two faces, by their numbers, with points along it in cm. None for the seam of a
    closed face, which nothing can be cut from."""
    beside = [keys[face_moves.face_key(face)] for face in items(edge.faces)]
    if len(beside) != 2 or beside[0] == beside[1]:
        return None
    evaluator = edge.evaluator
    ok, low, high = evaluator.getParameterExtents()
    samples = []
    if ok:
        for share in _ALONG:
            good, point = evaluator.getPointAtParameter(low + share * (high - low))
            ok = ok and good
            samples.append(point)
        good, line = evaluator.getStrokes(low, high, _STROKE)
        ok = ok and good
    if not ok or len(line) < 2:
        raise ValueError("an edge can't be evaluated")
    vertices = [vertex for vertex in (edge.startVertex, edge.endVertex) if vertex is not None]
    return SimpleNamespace(faces=beside, samples=[_xyz(p) for p in samples], line=[_xyz(p) for p in line],
                           ends=[_xyz(vertex.geometry) for vertex in vertices])


def _alone(edge):
    """(ends, box) of an edge whose fillet or chamfer changes nothing farther from it than its size,
    or the reason why that isn't known."""
    try:
        ends, box = features._chamfer_edge(edge)
        return ends, SimpleNamespace(minPoint=box.minPoint, maxPoint=box.maxPoint)
    except Unsupported as why:
        return str(why)
    except _UNREADABLE:
        return "an edge whose ends can't be read"


def _bodies(component, edges, before):
    """{body name: its faces, and its edges when wanted}, at the timeline's position."""
    found = {}
    for body in items(component.bRepBodies):
        if getattr(body, "isSolid", True) is False:
            continue
        name = str(body.name)
        if name in found:
            raise ValueError(f"two bodies have the name {name}")
        shape = found[name] = face_moves.body_shape(body)
        shape.edges, shape.live = [], [] if before else items(body.faces)
        for edge in items(body.edges) if edges else []:
            row = _edge(edge, shape.keys)
            if row is not None:
                row.alone = _alone(edge) if before else None
                shape.edges.append(row)
    return found


def _read(component, when, edges, before=False):
    try:
        return _bodies(component, edges, before)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError) as why:
        raise Unsupported(f"the bodies just {when} it can't be read: {why}") from why


# Surfaces

def _side(face):
    """Which way a cone's outside looks: +1 away from its axis, -1 toward it."""
    ring = _across(_add(face.point, face.apex, -1), face.axis)
    return 1.0 if geometry.dot(ring, face.normal) > 0 else -1.0


def _same(a, b):
    """Whether two faces are on one surface with the solid on the same side."""
    return face_moves._same_surface(a, b) and (a.kind != "Cone" or _side(a) == _side(b))


def _gap(face, point):
    """(how far a point is outside a face's surface, the outward direction there), or None for a
    surface whose distance isn't known exactly."""
    if face.kind == "Plane":
        return geometry.dot(face.normal, point) - face.level, face.normal
    if face.kind not in ("Cylinder", "Cone", "Sphere", "Torus"):
        return None
    if face.kind == "Sphere":
        out, size = _add(point, face.origin, -1), face.radius
    elif face.kind == "Cone":
        out = _add(point, face.apex, -1)
        ring = _across(out, face.axis)
        length = math.hypot(*ring)
        if length < _FIT:
            return None
        wide = _side(face) * math.sqrt(max(0.0, 1 - face.slope ** 2)) / length
        way = _add([wide * v for v in ring], face.axis, face.slope)
        return geometry.dot(way, out), way
    else:
        out, size = _across(_add(point, face.origin, -1), face.axis), face.radius
    length = math.hypot(*out)
    if length < _FIT:
        return None
    if face.kind == "Torus":
        out = _add(point, _add(face.origin, out, face.radius / length), -1)
        length, size = math.hypot(*out), face.minor
        if length < _FIT:
            return None
    return face.sense * (length - size), [face.sense * v / length for v in out]


def _offset(face, distance):
    """The surface of a face moved outward by `distance`, or None when nothing of it is left."""
    moved = SimpleNamespace(**vars(face))
    if face.kind == "Plane":
        moved.level = face.level + distance
    elif face.kind == "Cone":
        moved.apex = _add(face.apex, face.axis, distance / face.slope)
        moved.point = _add(face.point, face.normal, distance)
        if _side(face) != _side(moved):
            return None
    elif face.kind in ("Cylinder", "Sphere", "Torus"):
        key = "minor" if face.kind == "Torus" else "radius"
        size = getattr(face, key) + face.sense * distance
        if size <= _FIT:
            return None
        setattr(moved, key, size)
    else:
        _refuse(f"the wall behind a face on a {face.kind or 'surface of unknown type'} can't be measured")
    return moved


def _turned(face):
    """The surface of a face with the solid on its other side."""
    other = SimpleNamespace(**vars(face))
    other.normal = geometry.negate(face.normal)
    if face.kind == "Plane":
        other.level = -face.level
    elif face.kind == "Cone":
        other.slope = -face.slope
    elif face.kind in ("Cylinder", "Sphere", "Torus"):
        other.sense = -face.sense
    return other


def _unchanged(a, b):
    return (abs(a.area - b.area) <= _AREA * a.area
            and all(abs(x - y) <= _FIT for one, two in zip(a.box, b.box) for x, y in zip(one, two)))


# Fillet and chamfer

def _to_line(point, line):
    """How far a point is from a chain of points."""
    return features._clearance(point, [line])


def _surfaces(was, now, name):
    """(a number for the surface of each face before, the same for each face after, or None for a new
    face). Refuses when a face is gone or came in two."""
    before = []
    for i, face in enumerate(was.faces):
        before.append(next((j for j in range(i) if before[j] == j and _same(was.faces[j], face)), i))
    after = [next((i for i in set(before) if _same(was.faces[i], face)), None) for face in now.faces]
    for i in set(before):
        kind = was.faces[i].kind or "freeform"
        if after.count(i) < before.count(i):
            _refuse(f"a {kind} face of {name} is gone after it or changed its surface, so different picks could "
                    "have made the new faces")
        if after.count(i) > before.count(i):
            _refuse(f"{name} has more faces on the surface of a {kind} face than before, so it isn't known which "
                    "of them are new")
    return before, after


def _constant(values):
    return max(values) - min(values) <= _FIT


def _chamfer_size(new, one, other, points):
    """(distances along the two faces, in cm) of a flat or conical face as the chamfer of an edge
    through `points`, or None when it isn't one."""
    if new.kind not in ("Plane", "Cone"):
        return None
    found = []
    for point in points:
        beside = [_gap(face, point) for face in (one, other)]
        here = _gap(new, point)
        if here is None or None in beside:
            return None
        a, b = beside[0][1], beside[1][1]
        cosine, row = geometry.dot(a, b), []
        for face, own, far in ((one, a, b), (other, b, a)):
            # Along the face, away from the edge, where the edge sticks out; the other way where it goes in.
            way = geometry.normalize(_add([-v for v in far], own, cosine))
            ahead = _gap(new, _add(point, way, 1e-3))
            if ahead is None or abs(ahead[0] - here[0]) < 1e-9:
                return None
            distance = 1e-3 * here[0] / (here[0] - ahead[0])
            end = _add(point, way, distance)
            on_new, on_face = _gap(new, end), _gap(face, end)
            # Off a face that curves away from the edge, it isn't known how Fusion measures.
            if on_new is None or on_face is None or abs(on_new[0]) > _FIT or abs(on_face[0]) > _FIT:
                return None
            row.append(distance)
        out = here[0] > 0
        if any((distance > 0) != out or abs(distance) <= _FIT for distance in row):
            return None
        found.append([abs(distance) for distance in row])
    first, second = zip(*found)
    return (found[2][0], found[2][1]) if _constant(first) and _constant(second) else None


def _round_size(new, one, other, points):
    """(radius, how far its two borders are from the edge) of a cylindrical or toroidal face as the
    round of an edge through `points`, or None when it isn't one. A ball of the radius in the middle of
    the round has to touch both faces of the edge."""
    if new.kind not in ("Cylinder", "Torus"):
        return None
    radius, borders = new.radius if new.kind == "Cylinder" else new.minor, []
    for point in points:
        out = _add(point, new.origin, -1)
        if new.kind == "Cylinder":
            center = _add(new.origin, new.axis, geometry.dot(out, new.axis))
        else:
            ring = _across(out, new.axis)
            if math.hypot(*ring) < _FIT:
                return None
            center = _add(new.origin, geometry.normalize(ring), new.radius)
        row = []
        for face in (one, other):
            gap = _gap(face, center)
            if gap is None or abs(gap[0] + new.sense * radius) > _FIT:
                return None
            row.append(math.dist(point, _add(center, gap[1], -gap[0])))
        borders.append(row)
    first, second = zip(*borders)
    return (radius, borders[2]) if _constant(first) and _constant(second) else None


def _ball_center(faces, point, reach):
    """Where a ball has its center when each of two faces is `reach` inside it (negative: outside), in the
    plane across their edge at `point`, with the outward directions of the faces there."""
    beside = [_gap(face, point) for face in faces]
    if None in beside:
        return None
    a, b = (gap[1] for gap in beside)
    center = list(point)
    for _ in range(30):
        gaps = [_gap(face, center) for face in faces]
        if None in gaps:
            return None
        off = [-reach - gap[0] for gap in gaps]
        if max(map(abs, off)) < 1e-10:
            return center, gaps[0][1], gaps[1][1]
        (p, q), (r, s) = ([geometry.dot(gap[1], way) for way in (a, b)] for gap in gaps)
        scale = p * s - q * r
        if abs(scale) < 1e-9:
            return None
        center = _add(_add(center, a, (off[0] * s - off[1] * q) / scale), b, (off[1] * p - off[0] * r) / scale)
    return None


def _rolled_size(live, one, other, points, stated):
    """The stated radius with which a rolling ball leaves a freeform face along an edge through
    `points`. The surface doesn't say its radius, so without a stated one it can't be told."""
    fits = []
    for radius in stated or []:
        for sense in (1, -1):  # an edge that sticks out, and one that goes in
            hits = 0
            for point in points:
                ball = _ball_center((one, other), point, sense * radius)
                if ball is None:
                    continue
                center, a, b = ball
                way = geometry.normalize([sense * (x + y) for x, y in zip(a, b)])
                facing = [sense * v for v in way]
                hits += features._on_face(live, [units.cm_to_mm(v) for v in _add(center, way, radius)], facing)
            # The ends of the round can be cut by a corner, so not every point has to be there.
            if hits >= 2 and not any(abs(radius - known) <= _FIT for known in fits):
                fits.append(radius)
    if len(fits) > 1:
        _refuse("a freeform round fits two of the radii that Fusion states")
    return fits[0] if fits else None


def _runs_along(now, after, new, surface, away, edge):
    """Whether the new face borders on a face of `surface` at the distance `away` from an old edge, or at
    any distance when `away` is None."""
    for border in now.edges:
        if new in border.faces:
            other = border.faces[0] if border.faces[1] == new else border.faces[1]
            if after[other] == surface and (away is None or any(
                    abs(_to_line(point, edge.line) - away) <= _BESIDE for point in border.samples)):
                return True
    return False


def _facing_up(one, other, edge):
    """0 or 1 for the face of an edge that faces up most, or None when that changes along the edge or
    both do alike."""
    rises = []
    for point in edge.samples:
        a, b = _gap(one, point), _gap(other, point)
        rises.append(0.0 if a is None or b is None else a[1][2] - b[1][2])
    return 0 if min(rises) > 1e-9 else 1 if max(rises) < -1e-9 else None


def _picked_edges(was, now, name, kind, stated):
    """The edges of a body that the step cut, each with its size and the numbers of its new faces, and
    whether any of them meet in a corner."""
    before, after = _surfaces(was, now, name)
    new = [j for j, surface in enumerate(after) if surface is None]
    kept = {}
    for edge in now.edges:
        pair = frozenset(after[j] for j in edge.faces)
        if None not in pair:
            kept.setdefault(pair, []).append(edge)
    picks = []
    for edge in was.edges:
        pair = [before[i] for i in edge.faces]
        if pair[0] == pair[1] or any(_to_line(point, edge.line) <= _BESIDE for other in kept.get(frozenset(pair), ())
                                     for point in other.samples):
            continue
        one, other = (was.faces[i] for i in edge.faces)
        middle = edge.samples[2]
        beside = [_gap(face, middle) for face in (one, other)]
        at = "({}) mm".format(", ".join(f"{units.cm_to_mm(v):.6g}" for v in middle))
        if None in beside:
            _refuse(f"the edge at {at} is gone, and it is beside a freeform face, where its size can't be measured")
        if math.dist(beside[0][1], beside[1][1]) < _SMOOTH:
            continue  # a smooth edge, with nothing to cut
        sizes, own = [], []
        for j in new:
            face = now.faces[j]
            if kind == "chamfer":
                size = borders = _chamfer_size(face, one, other, edge.samples)
            elif face.kind in ("Plane", "Cylinder", "Cone", "Sphere", "Torus"):
                size, borders = _round_size(face, one, other, edge.samples) or (None, None)
            else:
                size, borders = _rolled_size(now.live[j], one, other, edge.samples, stated), (None, None)
            if size is not None and all(
                    _runs_along(now, after, j, surface, away, edge) for surface, away in zip(pair, borders)):
                sizes.append(size)
                own.append(j)
        if not own:
            _refuse(f"the edge at {at} of {name} is gone, and no new face shows a {kind} along it, so it isn't "
                    "known whether it was picked")
        if kind == "chamfer" and not all(_constant(side) for side in zip(*sizes)) or (
                kind == "fillet" and not _constant(sizes)):
            _refuse(f"new faces of different sizes run along the edge at {at} of {name}")
        picks.append(SimpleNamespace(edge=edge, size=sizes[0], new=own, high=_facing_up(one, other, edge),
                                     at=at))
    return picks, _check_new(now, new, picks, name, kind)


def _check_new(now, new, picks, name, kind):
    """Every new face has to be that of one size, or a corner. Returns whether edges meet."""
    owners = {}
    for pick in picks:
        for j in pick.new:
            owners.setdefault(j, []).append(pick)
    for j, own in owners.items():
        rows = [pick.size if kind == "chamfer" else (pick.size,) for pick in own]
        if not all(_constant(side) for side in zip(*map(sorted, rows))):
            _refuse(f"one new face of {name} fits the edges at {own[0].at} and {own[1].at} with different sizes, "
                    "so different picks could have made it")
    least = 3 if kind == "chamfer" else 2
    for j in new:
        if j in owners:
            continue
        beside = [n for n in now.faces[j].beside if n in owners]
        # The corner is at one vertex, where an edge of each round or flat beside it ends.
        corner = len(beside) >= least and not any(n in new and n not in owners for n in now.faces[j].beside) and any(
            all(any(geometry.close(vertex, end) for pick in owners[n] for end in pick.edge.ends) for n in beside)
            for pick in owners[beside[0]] for vertex in pick.edge.ends)
        if not corner or (kind == "chamfer" and now.faces[j].kind != "Plane"):
            _refuse(f"{name} has a new {now.faces[j].kind or 'freeform'} face that isn't the {kind} of an edge "
                    "that is gone, or a corner between such faces")
    return any(geometry.close(a, b) for i, pick in enumerate(picks) for other in picks[i + 1:]
               for a in pick.edge.ends for b in other.edge.ends)


def _check_radii(picks, stated):
    """Take the radius that Fusion states for each round, when it states them all."""
    if stated is None:
        return
    for pick in picks:
        near = [size for size in stated if abs(size - pick.size) <= _FIT]
        if not near:
            _refuse(f"the round along the edge at {pick.at} has a radius of {units.cm_to_mm(pick.size):.6g} mm, and "
                    "Fusion states " + ", ".join(f"{units.cm_to_mm(size):.6g}" for size in stated))
        pick.size = near[0]
    for size in stated:
        if not any(abs(pick.size - size) <= _FIT for pick in picks):
            _refuse(f"no new face shows the radius of {units.cm_to_mm(size):.6g} mm that Fusion states")


def _angle(pick, first):
    """The angle between the flat of a chamfer and the face where the distance `first` (0 or 1) is."""
    a, b = pick.size[first], pick.size[1 - first]
    return math.atan2(b * pick.sine, a - b * pick.cosine)


def _chamfer_fields(pick, stated, trial=None):
    """The sizes of one chamfer as the model states them, from the way Fusion states them if it does."""
    high = pick.high
    rows = []  # (which set, the face with the first distance, first distance, second one or angle, key)
    for number, (name, first, other) in enumerate(stated or []):
        for side in (0, 1):
            if abs(pick.size[side] - first) > _FIT:
                continue
            if name == "DistanceAndAngleChamferEdgeSet":
                if abs(_angle(pick, side) - other) <= _FIT / min(pick.size):
                    rows.append((number, side, first, units.rad_to_deg(other), "angle_deg"))
            elif abs(pick.size[1 - side] - other) <= _FIT:
                rows.append((number, side, first, units.cm_to_mm(other),
                             None if name == "EqualDistanceChamferEdgeSet" else "distance2_mm"))
    if stated and not rows:
        _refuse(f"the chamfer along the edge at {pick.at} cuts {units.cm_to_mm(pick.size[0]):.6g} mm and "
                f"{units.cm_to_mm(pick.size[1]):.6g} mm off its faces, and Fusion states other sizes")
    equal = abs(pick.size[0] - pick.size[1]) <= _FIT
    if equal:
        # Both sides are alike, so it doesn't matter which one is first.
        number, _, first, *_ = rows[0] if rows else (None, 0, pick.size[0])
        return number, {"distance_mm": units.cm_to_mm(first)}
    if high is None:
        why = (f"neither face of the edge at {pick.at} faces up more than the other all along it, so SolidCraft "
               "can't be told which of them gets which distance")
        if trial is None or not features._tries(trial[0], trial[1], why):
            _refuse(why)
        high = 0
        pick.try_sides = True
    number, side, first, other, key = rows[0] if rows else (
        None, high, pick.size[high], units.cm_to_mm(pick.size[1 - high]), "distance2_mm")
    # SolidCraft's flip=false puts the first distance on the face that faces up most.
    return number, {"distance_mm": units.cm_to_mm(first), key: other, "reference_flip": side != high}


def _alike(a, b):
    return a.keys() == b.keys() and all(
        a[key] is b[key] if isinstance(a[key], bool) else abs(a[key] - b[key]) <= 1e-4 for key in a)


def _check_apart(groups):
    """Chamfers of different sizes are one step each, so none may change an edge of another one."""
    for number, (_, picks) in enumerate(groups):
        for pick in picks if len(groups) > 1 else []:
            if isinstance(pick.edge.alone, str):
                _refuse(f"it cuts several sizes, and one of them is on {pick.edge.alone}, so it isn't proven that "
                        "each size can be cut on its own")
            ends, box = pick.edge.alone
            for _, others in groups[:number]:
                for other in others:
                    theirs, their_box = other.edge.alone
                    if any(geometry.close(a, b) for a in ends for b in theirs):
                        _refuse(f"its edges at {other.at} and {pick.at} meet and have different sizes, and their "
                                "corner depends on both being cut together")
                    if not features._box_gap(box, their_box) > max(pick.size) + max(other.size) + 1e-6:
                        _refuse(f"its edges at {other.at} and {pick.at} have different sizes and are too close "
                                "together to be cut one after the other")


def _mm(point):
    return [round(units.cm_to_mm(v), 9) for v in point]


def _tidy(value):
    """A measured size without the noise far below Fusion's own accuracy."""
    return value if isinstance(value, bool) else round(value, 6)


def _sticks_out(now, pick):
    """Whether a rounded edge stuck out: then it was outside of its round, and else it is in the material
    that the round added. None for a surface that doesn't tell."""
    gap = _gap(now.faces[pick.new[0]], pick.edge.samples[2])
    return None if gap is None or abs(gap[0]) <= _FIT else gap[0] > 0


def _flat_corners(now, picks, fields):
    """(corners, a point on what they leave of each edge), in mm, where three chamfers of one distance meet
    at a square corner and the step left the flat x + y + z = 2d there. None when that isn't proven for every
    corner where three or more meet. features._flat_corners() tells where the flat is."""
    if fields.keys() != {"distance_mm"} or any(len(pick.edge.ends) != 2 for pick in picks):
        return None
    distance, corners = picks[0].size[0], []
    for at in [end for pick in picks for end in pick.edge.ends]:
        meeting = [pick.edge for pick in picks if any(geometry.close(at, end) for end in pick.edge.ends)]
        if len(meeting) < 3 or any(geometry.close(at, known) for known in corners):
            continue
        if len(meeting) > 3 or any(_to_line(point, edge.ends) > _FIT for edge in meeting for point in edge.samples):
            return None
        ways = [geometry.normalize(_add(next(end for end in edge.ends if not geometry.close(at, end)), at, -1))
                for edge in meeting]
        if any(abs(geometry.dot(a, b)) > 1e-9 for a, b in itertools.combinations(ways, 2)):
            return None
        out = [-sum(each) / math.sqrt(3) for each in zip(*ways)]
        level = geometry.dot(out, at) - 2 * distance / math.sqrt(3)
        if not any(face.kind == "Plane" and math.dist(face.normal, out) <= _FIT and abs(face.level - level) <= _FIT
                   for face in now.faces):
            return None
        corners.append(at)
    points = []
    for edge in [pick.edge for pick in picks]:
        middle = edge.samples[2]
        if any(geometry.close(end, corner) for end in edge.ends for corner in corners):
            middle = features._past_corners(*edge.ends, corners, distance)
        if middle is None:
            return None
        points.append(_mm(middle))
    return ([_mm(at) for at in corners], points) if corners else None


def _other_points(picks):
    """(the middle of each edge, its point at 0.3 of the way) in mm, for features.name_other_points()."""
    return [(_mm(pick.edge.samples[2]), _mm(pick.edge.samples[1])) for pick in picks]


def _blend_rows(state, after):
    """[(fields, body name)] of the steps that make the same fillet or chamfer."""
    rows, used = [], set()
    cuts = []  # (row, how to cut its flat corners, or None when they aren't proven)
    everything = []  # (body name, its picks)
    for name, was in state.before.items():
        now = after[name]
        picks, meet = _picked_edges(was, now, name, state.kind, state.stated)
        if meet and (state.plain_corner < 2
                     or features._edges_meet([pick.edge.ends for pick in picks], state.plain_corner + 1)):
            _refuse("its edges meet, and Fusion doesn't say that their corner is the plain kind, the only one that "
                    "can be exported")
        _check_away(was, now, name, picks)
        # Only a corner of three or more has a flat of its own, beside those of its edges.
        state.flats |= state.kind == "chamfer" and features._edges_meet([pick.edge.ends for pick in picks], 3)
        if picks:
            everything.append((name, picks))
    if not everything:
        raise features.NothingHere("no edge of this part's solid bodies is gone after it")
    if state.kind == "fillet":
        _check_radii([pick for _, picks in everything for pick in picks], state.stated)
    for name, picks in everything:
        groups = []
        for pick in picks:
            if state.kind == "fillet":
                fields = {"radius_mm": units.cm_to_mm(pick.size)}
            else:
                a, b = (_gap(state.before[name].faces[i], pick.edge.samples[2])[1] for i in pick.edge.faces)
                # The angle between the two ways along the faces is that between the normals, turned over.
                pick.cosine = -geometry.dot(a, b)
                pick.sine = math.sqrt(max(0.0, 1 - pick.cosine ** 2))
                number, fields = _chamfer_fields(pick, state.stated, getattr(state, "trial", None))
                used.add(number)
            fields = {key: _tidy(value) for key, value in fields.items()}
            same = next((own for known, own in groups if _alike(known, fields)), None)
            if same is None:
                groups.append((fields, [pick]))
            else:
                same.append(pick)
        if state.kind == "fillet":
            # One step holds several radii, and makes their corners together, as Fusion does.
            rows.append(({"kind": "fillet", "tangent_chain": False, "edge_sets": [
                {**fields, "edges": [{"point": _mm(pick.edge.samples[2])} for pick in own]}
                for fields, own in groups], "_ways": features.rounding_ways([
                    (fields["radius_mm"], [(_mm(pick.edge.samples[2]), _sticks_out(after[name], pick)) for pick in own])
                    for fields, own in groups])}, name))
            features.name_other_points(rows[-1][0], _other_points(picks))
            continue
        _check_apart(groups)
        for fields, own in groups:
            rows.append(({"kind": "chamfer", **fields, "edges": [_mm(pick.edge.samples[2]) for pick in own]}, name))
            features.name_other_points(rows[-1][0], _other_points(own))
            if any(getattr(pick, "try_sides", False) for pick in own):
                rows[-1][0]["_try_sides"] = True
            if features._edges_meet([pick.edge.ends for pick in own], 3):
                cut = _flat_corners(after[name], own, fields) if name in state.named else None
                cuts.append((rows[-1][0], cut))
    if cuts and all(cut for _, cut in cuts):  # one note is about the whole step, so it's all or nothing
        state.flats = False
        for row, cut in cuts:
            row["_cut"] = cut
    if state.kind == "chamfer" and state.stated:
        # Sets of one size can't be told apart, and needn't be.
        for number, size in enumerate(state.stated):
            if not any(state.stated[n][0] == size[0] and all(abs(a - b) <= _FIT for a, b in zip(
                    state.stated[n][1:], size[1:])) for n in used):
                _refuse(f"no new face shows the chamfer set {number + 1} that Fusion states")
    return rows


def _check_away(was, now, name, picks):
    """A face that no new face touches has to be as it was."""
    new = {j for pick in picks for j in pick.new}
    for face in now.faces:
        if any(_same(face, old) for old in was.faces) and not face.beside & new and not any(
                _same(face, old) and _unchanged(old, face) for old in was.faces):
            _refuse(f"a {face.kind or 'freeform'} face of {name} away from the new faces changed")


# Shell

def _walls(was, now, name, inside, outside):
    """The numbers of the faces before the shell that it opened."""
    left = set(range(len(now.faces)))

    def take(surface, like=None):
        """The faces after the step on a surface, and with the outline of `like` when it's given."""
        return {j for j in left if _same(surface, now.faces[j]) and (like is None or _unchanged(like, now.faces[j]))}

    opened, used = [], set()
    for i, face in enumerate(was.faces):
        siblings = [other for other in was.faces if other is not face and _same(other, face)]
        outer, inner = _offset(face, outside), _offset(face, -inside)
        if inside and outside:
            sides = [take(outer) if outer else set(), take(_turned(inner)) if inner else set()]
        elif inside:
            sides = [take(face, face), take(_turned(inner)) if inner else set()]
        else:
            sides = [take(outer) if outer else set(), take(_turned(face), face)]
        # The side of the wall that is on the old surface itself is exact: an opened face loses area.
        whole = bool(sides[0]) if inside and not outside else bool(sides[1]) if outside and not inside else None
        gone = [side is None for side in (outer, inner)]
        if whole is None:
            if siblings:
                _refuse(f"two faces of {name} are on one surface, so it isn't known which of them it opened")
            whole = all(bool(side) or lost for side, lost in zip(sides, gone)) and any(sides)
            if not whole and any(sides):
                _refuse(f"a {face.kind} face of {name} has only one side of its wall")
        if not whole:
            if not siblings and (sides[1] if inside and not outside else sides[0] if not inside else False):
                _refuse(f"a {face.kind} face of {name} changed its outline and still has a wall")
            opened.append(i)
            continue
        if not all(bool(side) or lost for side, lost in zip(sides, gone)):
            _refuse(f"a {face.kind} face of {name} has no wall of the step's thickness, and it isn't opened")
        used |= sides[0] | sides[1]
    for i in opened:  # what is left of an opened face is the rim of the walls around it
        used |= take(was.faces[i])
    if left - used:
        kinds = sorted({now.faces[j].kind or "freeform" for j in left - used})
        _refuse(f"{name} has new faces that aren't the other side of a wall of the step's thickness: "
                + ", ".join(kinds))
    if len(opened) == len(was.faces):
        _refuse(f"no face of {name} has a wall of the step's thickness")
    return opened


def _differs(was, now):
    """Whether any face of a body changed."""
    return len(was.faces) != len(now.faces) or not all(
        any(_same(face, other) and _unchanged(face, other) for other in now.faces) for face in was.faces)


def _shell_rows(state, after):
    inside, outside = state.walls
    fields = {"kind": "shell", "thickness_mm": units.cm_to_mm(inside + outside),
              "direction": "both" if inside and outside else "inside" if inside else "outside"}
    rows = []
    for name, was in state.before.items():
        now = after[name]
        if not _differs(was, now):
            continue
        opened = _walls(was, now, name, inside, outside)
        if any(len(pair & set(opened)) == 1 for pair in state.smooth[name]):
            _refuse(features.SMOOTH_OPENING)
        # An outer wall can hold more or less than the solid it replaces, but an inner one always less.
        if not outside and now.volume >= was.volume:
            _refuse(f"the volume of {name} changes the other way than its direction says")
        rows.append(({**fields, "faces": [_mm(was.faces[i].point) for i in opened]}, name))
    if not rows:
        raise features.NothingHere("no face of this part's solid bodies differs after it")
    return rows


# The step

def _smooth_pairs(component, before):
    """{body name: the pairs of faces, by their numbers, that go over into each other smoothly}."""
    pairs = {name: [] for name in before}
    for body in items(component.bRepBodies):
        for edge in items(getattr(body, "edges", None)) if str(body.name) in before else ():
            if features.runs_smoothly(edge):
                keys = before[str(body.name)].keys
                pairs[str(body.name)].append({keys[face_moves.face_key(face)] for face in items(edge.faces)})
    return pairs


def _start(feature, tid, name, ctx, kind):
    if getattr(ctx, "read_only", False):
        _refuse("a linked design's timeline isn't rolled, so the bodies around it can't be read")
    walls = stated = None
    if kind == "shell":
        walls = features.shell_walls(feature)
    else:
        stated = _stated(feature, kind)
    component = (getattr(getattr(ctx, "starts", None), "component", None)
                 or getattr(feature, "parentComponent", None))
    before = _read(component, "before", kind != "shell", True)
    if not before:
        _refuse("this part has no solid body just before it")
    try:
        smooth = _smooth_pairs(component, before) if kind == "shell" else None
    except KeyError:
        _refuse("the edges of its bodies can't be read")
    return {"id": tid, "name": name, "kind": kind, "suppressed": False, "_lost_picks": SimpleNamespace(
        kind=kind, component=component, before=before, stated=stated, walls=walls,
        smooth=smooth, named=set(getattr(ctx, "named_bodies", None) or ()),
        plain_corner=math.inf if kind == "shell" else _plain_corner(feature, kind), flats=False)}


def _extract(kind, reader, feature, tid, name, suppressed, ctx):
    """What `reader` reads, or the step with the bodies just before it, for settle(), when Fusion
    doesn't give its picks."""
    try:
        entry = reader(feature, tid, name, suppressed, ctx)
        if kind != "shell" and not getattr(ctx, "read_only", False):
            features.note_other_points(entry, feature)
        return entry
    except features.NothingHere:
        raise
    except (Unsupported, AttributeError, RuntimeError, TypeError) as exc:
        if suppressed or not _is_lost(feature, kind):
            raise
        # Only its text: an exception holds on to the Fusion objects it passed.
        said = str(exc) if isinstance(exc, Unsupported) else (
            f"{kind}: Fusion doesn't give its picked {'faces' if kind == 'shell' else 'edges'} ({exc})")
    try:
        entry = _start(feature, tid, name, ctx, kind)
    except (Unsupported, *_UNREADABLE) as why:
        raise LostInput(_unproven(said, why)) from why
    entry["_lost_picks"].said = said
    return entry


def _unproven(said, why):
    return f"{said}; the bodies around the step don't show the picks either: {why}"


def extract_fillet(feature, tid, name, suppressed, ctx):
    return _extract("fillet", features.extract_fillet, feature, tid, name, suppressed, ctx)


def extract_chamfer(feature, tid, name, suppressed, ctx):
    return _extract("chamfer", features.extract_chamfer, feature, tid, name, suppressed, ctx)


def extract_shell(feature, tid, name, suppressed, ctx):
    return _extract("shell", features.extract_shell, feature, tid, name, suppressed, ctx)


def _check_listed(feature, state, after, ctx):
    """Compare with the faces Fusion lists for the step's result, when it lists any."""
    feature = getattr(feature, "resolvedFeature", None) or feature
    try:
        faces = [native(face) for face in items(getattr(feature, "faces", None))]
        listed = [(str(face.body.name), face_moves.face_key(face)) for face in faces]
    except _UNREADABLE:
        return
    try:
        here = component_key(state.component)
        elsewhere = any(component_key(face.body.parentComponent) != here for face in faces)
    except (AttributeError, RuntimeError):
        elsewhere = False
    if elsewhere:
        if getattr(ctx, "own_part", None) is None:
            _refuse("it changes faces of another component's body")
        return
    if not listed or state.kind == "shell":
        return
    known = {(name, after[name].keys.get(key)) for name, key in listed if name in after}
    for name, was in state.before.items():
        for j, face in enumerate(after[name].faces):
            if (name, j) not in known and not any(_same(face, old) for old in was.faces):
                _refuse(f"a new face of {name} isn't among the faces Fusion lists for the step")


def settle(entry, state, feature, ctx):
    """Make `entry` the step with the picks that its result shows. The marker is just after it, and
    `feature` is the step as it reads there. Returns the names of the bodies it changed."""
    try:
        after = _read(state.component, "after", state.kind != "shell")
        if set(after) != set(state.before):
            _refuse("bodies appeared or vanished")
        _check_listed(feature, state, after, ctx)
        rows = (_shell_rows if state.kind == "shell" else _blend_rows)(state, after)
    except features.NothingHere as why:
        raise features.NothingHere(_unproven(state.said, why)) from why
    except (Unsupported, ImportError, *_UNREADABLE, ValueError) as why:
        raise LostInput(_unproven(state.said, why)) from why
    name = entry["name"]
    if state.flats and int(getattr(feature, "cornerType", 0) or 0) != 1:
        ctx.warn(features.flat_corner_note(name))
    changed = face_moves.fill_steps(entry, rows, len(state.before) > 1)
    if len(rows) > 1:  # what a pattern or mirror of this step repeats
        getattr(ctx, "split_steps", {})[name] = [name] + [step["name"] for step in entry["_more_steps"]]
    for step, (_, body) in zip([entry, *entry.get("_more_steps", [])], rows):
        if step.get("faces") == []:
            step["body"] = changed[0] if len(rows) == 1 else step["body"]  # no picked point tells it
        features._name_ways(step, step.pop("_ways", None))
        if step.pop("_try_sides", False):
            step["other_ways"] = [{"steps": [{**step, "reference_flip": not step["reference_flip"]}]}]
        cut = step.pop("_cut", None)
        if cut:
            features.cut_corners(step, *cut, body)
    return changed


def note(entry, name):
    """What the report says about the step."""
    steps = [entry, *entry.get("_more_steps", [])]
    if entry["kind"] == "shell":
        count, what = sum(len(step["faces"]) for step in steps), "opened face"
    else:
        what = "edge"
        count = sum(len(step["edges"]) if "edges" in step else sum(len(row["edges"]) for row in step["edge_sets"])
                    for step in steps)
    return (f"Info: {name}: Fusion doesn't give its picks, so they were worked out from the shape just before and "
            f"just after the step: {count or 'no'} {what}{'' if count == 1 else 's'}")


def check_bodies(entry, known, ctx):
    """Keep the body names that SolidCraft knows. Without one it takes the body at the picked point, and
    refuses a point that is on two bodies."""
    for step in [entry, *entry.get("_more_steps", [])]:
        if "body" not in step or step["body"] in known:
            continue
        if ctx.body_copies or step.get("faces") == []:
            raise Unsupported(f"no exported step names the body it works on: {step['body']}")
        del step["body"]


def other_part_rounds(before, bodies, size):
    """Read another part's missing picks with the stated radius, for a checked trial only.

    Shared rounds can represent one tangent-chain seed or every edge. Cover every round
    with the smallest sets first; the converter checks each resulting part against Fusion.
    """
    component = SimpleNamespace(bRepBodies=bodies)
    after = _bodies(component, True, False)
    if set(before) != set(after):
        _refuse("bodies appeared or vanished")
    picks = []
    for name, was in before.items():
        own, _ = _picked_edges(was, after[name], name, "fillet", [size])
        _check_away(was, after[name], name, own)
        picks.extend((name, pick) for pick in own)
    if not picks:
        raise features.NothingHere("no edge of this part's solid bodies is gone after it")
    _check_radii([pick for _, pick in picks], [size])
    # Bound the search rather than lose any of the geometric checks for a large step.
    if len(picks) > 12:
        _refuse("too many possible edge sets")
    rounds = {(name, j) for name, pick in picks for j in pick.new}
    choices = []
    for count in range(1, len(picks) + 1):
        for subset in itertools.combinations(picks, count):
            if {(name, j) for name, pick in subset for j in pick.new} == rounds:
                choices.append([{"radius_mm": units.cm_to_mm(size), "edges": [
                    {"point": _mm(pick.edge.samples[2])} for _, pick in subset]}])
    row = {"edge_sets": choices[0], "tangent_chain": len(choices[0][0]["edges"]) < len(picks)}
    return row, [[("p" + str(n), choice)] for n, choice in enumerate(choices[1:], 1)]


def _same_border(was, old, now, matches):
    """Whether the sampled outlines of a face and its surviving surface agree."""
    before = [edge for edge in was.edges if old in edge.faces]
    after = [edge for edge in now.edges if any(j in matches for j in edge.faces)]
    return all(any(_to_line(point, other.line) <= _BESIDE for other in right)
               for left, right in ((before, after), (after, before))
               for edge in left for point in edge.samples + edge.line)


def _likely_blend_edges(was, now, kind, size):
    """Likely picks and the narrower proof for each. All geometry is from guarded snapshots.

    Unlike the exact reader, allow split faces and an edge that partly survives. Both old sides
    must have changed, and a new face of the stated size must lie between their surviving surfaces.
    """
    before = [next((j for j in range(i) if _same(was.faces[j], face)), i)
              for i, face in enumerate(was.faces)]
    after = [next((before[i] for i, old in enumerate(was.faces) if _same(old, face)), None)
             for face in now.faces]
    changed = set()
    for i, face in enumerate(was.faces):
        matches = [j for j, other in enumerate(now.faces) if _same(face, other)]
        if matches and (not any(_unchanged(face, now.faces[j]) for j in matches)
                        or not _same_border(was, i, now, matches)):
            changed.add(i)
    picks = []
    for edge in was.edges:
        if not all(i in changed for i in edge.faces):
            continue
        one, other = (was.faces[i] for i in edge.faces)
        pair = [before[i] for i in edge.faces]
        beside = [_gap(face, edge.samples[2]) for face in (one, other)]
        if pair[0] == pair[1] or None in beside or math.dist(beside[0][1], beside[1][1]) < _SMOOTH:
            continue  # no sharp edge to cut, including the borders of an earlier round
        own, proven = [], []
        for j, surface in enumerate(after):
            if surface is not None:
                continue  # an earlier round or flat isn't evidence for this step
            if kind == "fillet":
                measured, borders = _round_size(now.faces[j], one, other, edge.samples) or (None, None)
                fits = measured is not None and abs(measured - size) <= _FIT
            else:
                measured = borders = _chamfer_size(now.faces[j], one, other, edge.samples)
                fits = measured is not None and all(abs(distance - size) <= _FIT for distance in measured)
            if not fits or not all(_runs_along(now, after, j, side, None, edge) for side in pair):
                continue
            own.append(j)
            if all(_runs_along(now, after, j, side, away, edge) for side, away in zip(pair, borders)):
                proven.append(j)
        if own:
            gone = not any(_to_line(point, edge.line) <= _BESIDE
                           for remaining in now.edges for point in remaining.samples)
            unique_sides = all(before.count(i) == after.count(i) == 1 for i in pair)
            picks.append(SimpleNamespace(edge=edge, new=own,
                                         sure=gone and unique_sides and len(own) == len(proven) == 1))
    return picks


def other_part_blends(before, bodies, size, kind):
    """All likely edges first, then only the sure ones, for a trial checked against the whole part."""
    after = _bodies(SimpleNamespace(bRepBodies=bodies), True, False)
    if set(before) != set(after):
        _refuse("bodies appeared or vanished")
    picks = []
    for name, was in before.items():
        own = _likely_blend_edges(was, after[name], kind, size)
        for pick in own:
            pick.sure &= not any(other is not pick and set(pick.new) & set(other.new) for other in own)
        picks.extend(own)
    if not picks:
        raise features.NothingHere("no edge of this part's solid bodies is gone after it")

    def row(chosen):
        points = [_mm(pick.edge.samples[2]) for pick in chosen]
        if kind == "fillet":
            return {"edge_sets": [{"radius_mm": units.cm_to_mm(size), "edges": [
                {"point": point} for point in points]}], "tangent_chain": False}
        return {"distance_mm": units.cm_to_mm(size), "edges": points}

    sure = [pick for pick in picks if pick.sure]
    return row(picks), row(sure) if sure and len(sure) < len(picks) else None
