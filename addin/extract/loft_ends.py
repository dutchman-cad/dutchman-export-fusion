"""A loft with a tangent or direction end, proven from the walls that Fusion made.

Fusion states such an end with a weight, and nowhere says what length that weight is
measured in. SolidCraft's end is known exactly. With P a corner of the first section, Q the corner
of the second one that it pairs with, and n the normal of the section, the wall runs along
S(t) = P + t D0 + ... to Q for t from 0 to 1, and

- `continuity` g1 leaves with D = |Q - P| n. It has no weight. The wall is cubic with two such ends,
  and quadratic when the other end is free.
- `leave` turns and scales D = Q - P. Between sections with straight sides that all move out by the
  same distance d over the height H, turning by -atan(d / H) gives n exactly, and `strength` is then
  the weight against the length sqrt(d^2 + H^2). The wall is cubic.

So Fusion's weight is never translated. The wall that SolidCraft would make is worked out, and the
step is exported only when points all over it lie on the faces of Fusion's loft. The strength for
`leave` is read off an edge of that loft, and then has to pass the same comparison. The two kinds of
end need no telling apart for that. In the code, `tangent` says which ends aren't free.
"""

import math

from . import geometry, units
from .common import items, param_value, token, type_name
from .features import Unsupported

_FLAT = 1e-8  # sine of the angle between two planes that count as parallel
_SQUARE = 1e-6  # the same for a wall beside a section
_SAME_MM = 1e-4  # two outlines this close are one outline
_REACH_MM = 1e-3  # the most a wall may be off, for a loft of any size
_SIZE = 1e-4  # the relative difference in volume that the check of the rebuilt body accepts
_ALONG = (0, .1, .35, .5, .65, .9, 1)  # places on a curve of an outline; the same from both ends
_ACROSS = (.1, .3, .5, .7, .9)  # places between the two sections
_ALONE = .1  # what SolidCraft's pairing charges for a corner that it pairs with none
_STRONGEST, _STEEPEST = 3, 85  # the limits of `leave`


def check_end(faces, what):
    """Refuse a tangent end whose section isn't one flat face with square walls beside it. SolidCraft
    leaves a section along its normal, so walls that lean ask for another direction."""
    if len(faces) != 1 or type_name(faces[0]) != "BRepFace":
        raise Unsupported(what + "its section isn't one model face, so the faces that it is tangent to "
                                 "can't be read")
    face = faces[0]
    plane = face.geometry
    if type_name(plane) != "Plane":
        raise Unsupported(what + "its section is a curved face")
    normal = geometry.normalize(units.vector3(plane.normal))
    for loop in items(face.loops):
        for edge in items(loop.edges):
            beside = [f for f in items(edge.faces) if not (f is face or token(f) == token(face) or bool(f == face))]
            if len(beside) != 1:
                raise Unsupported(what + "an edge of its section doesn't have one face beside it")
            for point in _edge_points(edge, (.1, .5, .9), what):
                ok, facing = beside[0].evaluator.getNormalAtPoint(point)
                if not ok:
                    raise Unsupported(what + "Fusion doesn't give the direction of a face beside its section")
                lean = abs(geometry.dot(geometry.normalize(units.vector3(facing)), normal))
                if lean > _SQUARE:
                    raise Unsupported(
                        what + f"a face beside its section leans by {math.degrees(math.asin(min(lean, 1))):.4g} "
                        "degrees, and SolidCraft's loft command can only leave a section square to its plane")


def stated_weight(section):
    """The tangency weight as a text for a reason, or an empty text."""
    try:
        weight = param_value(getattr(section.endCondition, "tangencyWeight", None))
        return f" with the tangency weight {float(weight):g}" if weight is not None else ""
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return ""


def prepare(sketches, sections, tangent, weights, what):
    """What settle() needs, as plain numbers: how the two outlines pair, in a frame on the first
    section with the third axis toward the second one. `sketches` are the rows of the two sections."""
    first, last = (_outline(sketch, section, what) for sketch, section in zip(sketches, sections))
    plane, other = (sketch["plane"] for sketch in sketches)
    x = geometry.normalize(plane["x_dir"])
    up = geometry.normalize(geometry.cross(x, plane["y_dir"]))
    facing = geometry.normalize(geometry.cross(other["x_dir"], other["y_dir"]))
    if math.sqrt(sum(c * c for c in geometry.cross(up, facing))) > _FLAT:
        raise Unsupported(what + "the planes of the two sections aren't parallel, and it isn't proven how "
                                 "SolidCraft pairs the corners of such sections")
    origin = plane["origin"]
    height = geometry.dot([a - b for a, b in zip(other["origin"], origin)], up)
    if height < 0:
        up, height = geometry.negate(up), -height
    if height < _REACH_MM:
        raise Unsupported(what + "the two sections are in one plane")
    frame = [x, geometry.cross(up, x), up]

    def local(outline):
        pieces = [(kind, [[geometry.dot([a - b for a, b in zip(p, origin)], axis) for axis in frame[:2]]
                          for p in points]) for kind, points in outline]
        # Both run counterclockwise, seen against the third axis.
        if _area(pieces) < 0:
            pieces = [(kind, points[::-1]) for kind, points in reversed(pieces)]
        return pieces

    first, last = local(first), local(last)
    areas = _area(first), _area(last)
    if min(areas) <= 0:
        raise Unsupported(what + "the outline of a section encloses no area")
    corners, walls, straight = _pair(first, last, what)
    around = max(sum(math.dist(a, b) for _, points in outline for a, b in zip(points, points[1:]))
                 for outline in (first, last))
    return dict(what=what, origin=origin, frame=frame, height=height, corners=corners, walls=walls,
                straight=straight, tangent=tuple(tangent), weights=weights,
                # A wall that is off by this everywhere changes the volume by 1e-4 of it at most.
                reach=min(_REACH_MM, _SIZE * min(areas) / around))


def settle(feature, entry):
    """Write the end condition with which SolidCraft makes the walls that Fusion made. The marker is
    just after the feature."""
    check = entry.pop("_loft")
    what = check["what"]
    faces = items(getattr(feature, "faces", None))
    if not faces:
        raise Unsupported(what + "Fusion doesn't give the faces that the loft made")
    square = [_apart(corner, check["height"]) for corner in check["corners"]]
    gap = _gap(faces, check, *_square_ends(check, square))
    if gap <= check["reach"]:
        entry["continuity"] = ["g1" if tangent else "g0" for tangent in check["tangent"]]
        return
    fits = _fits(faces, check)
    for slopes in fits:
        leave = _leave(check, slopes)
        if leave and _gap(faces, check, *_sloped_ends(check, slopes)) <= check["reach"]:
            entry["leave"] = leave
            return
    raise Unsupported(what + _mismatch(check, gap, fits, square))


def _mismatch(check, gap, fits, square):
    """Why neither end condition is the one of Fusion's loft, with what was measured."""
    size = f"{gap:.3g} mm" if math.isfinite(gap) else "more than can be measured"
    text = (f"with this end square to its section, SolidCraft's loft is off from Fusion's by {size}, and only "
            f"{check['reach']:.2g} mm is accepted. Its loft command has no weight for a square end")
    # An edge shows the weight only when the wall is of the kind that the fit assumes.
    good = next((slopes for slopes in fits if _edge_gap(check, slopes) <= check["reach"]), None)
    if good:
        j = check["edge"]["corner"]
        shown = [f"{slope[1] * check['height'] / square[j]:.4g} times" for slope, tangent
                 in zip(good, check["tangent"]) if tangent]
        text += f", and Fusion's leaves with {' and '.join(shown)} the length that SolidCraft uses"
    return text + "".join(f". Fusion states the {place}{weight}" for place, weight in check["weights"] if weight)


def _apart(corner, height):
    (a, b), (c, d) = corner
    return math.sqrt((c - a) ** 2 + (d - b) ** 2 + height ** 2)


def _square_ends(check, lengths):
    """The derivatives of each corner's row at both ends for `continuity`."""
    height, (start, end) = check["height"], check["tangent"]
    first, last = [], []
    for ((a, b), (c, d)), length in zip(check["corners"], lengths):
        up, chord = [0, 0, length], [c - a, d - b, height]
        # With one free end the row is quadratic, so the two derivatives add up to twice the chord.
        free = [2 * m - n for m, n in zip(chord, up)]
        first.append(up if start else free)
        last.append(up if end else free)
    return first, last


def _sloped_ends(check, slopes):
    """The same for `leave`: `slopes` are what part of the way sideways, and of the height, a row
    makes for each unit of t at the first and the last section."""
    height = check["height"]
    return [[[side * (c - a), side * (d - b), rise * height] for (a, b), (c, d) in check["corners"]]
            for side, rise in slopes]


def _row(p, q, height, first, last, t):
    """The point at t of the cubic from p to q with these derivatives at its ends, in the frame."""
    p, q = [*p, 0], [*q, height]
    a, b = 2 * t ** 3 - 3 * t ** 2 + 1, 3 * t ** 2 - 2 * t ** 3
    c, d = t ** 3 - 2 * t ** 2 + t, t ** 3 - t ** 2
    return [a * m + b * n + c * k + d * s for m, n, k, s in zip(p, q, first, last)]


def _placed(check, point):
    return [o + sum(v * axis[i] for v, axis in zip(point, check["frame"])) for i, o in enumerate(check["origin"])]


def _gap(faces, check, first, last):
    """How far in mm the walls with these derivatives are from the faces, at the worst of the points
    all over them. Infinite when one lies beside every face."""
    worst = 0.0
    for p, q, j, k, share in check["walls"]:
        ends = [[(1 - share) * m + share * n for m, n in zip(row[j], row[k])] for row in (first, last)]
        for t in _ACROSS:
            point = _placed(check, _row(p, q, check["height"], *ends, t))
            worst = max(worst, min(_off(face, point) for face in faces))
            if worst == math.inf:
                return worst
    return worst


def _off(face, point):
    """The distance in mm from a point to the face, or infinity when the nearest point of its surface
    is outside its edges."""
    import adsk.core
    evaluator = face.evaluator
    ok, parameter = evaluator.getParameterAtPoint(
        adsk.core.Point3D.create(*[v / units.CM_TO_MM for v in point]))
    if not ok or not evaluator.isParameterOnFace(parameter):
        return math.inf
    # Off the surface, Fusion gives the parameter of the nearest point on it.
    ok, nearest = evaluator.getPointAtParameter(parameter)
    return math.dist(units.point3_mm(nearest), point) if ok else math.inf


def _edge_points(edge, shares, what):
    evaluator = edge.evaluator
    ok, low, high = evaluator.getParameterExtents()
    found = [evaluator.getPointAtParameter(low + (high - low) * share) for share in shares] if ok else [(False, None)]
    if not all(ok for ok, _ in found):
        raise Unsupported(what + "Fusion doesn't give the points of an edge")
    return [point for _, point in found]


def _fits(faces, check):
    """The slopes at both ends that an edge between two corners of Fusion's loft shows, one pair for
    each kind of wall. Empty when no corner moves sideways: every weight then gives the same wall."""
    sideways = [math.dist(p, q) for p, q in check["corners"]]
    j = max(range(len(sideways)), key=sideways.__getitem__, default=None)
    if j is None or sideways[j] < _REACH_MM:
        return []
    p, q = check["corners"][j]
    height, span = check["height"], sideways[j]
    ends = _placed(check, [*p, 0]), _placed(check, [*q, height])
    points = None
    for face in faces:
        for edge in items(getattr(face, "edges", None)):
            found = [units.point3_mm(point) for point in
                     _edge_points(edge, [i / 20 for i in range(21)], check["what"])]
            for way in (found, found[::-1]):
                if math.dist(way[0], ends[0]) < _REACH_MM and math.dist(way[-1], ends[1]) < _REACH_MM:
                    points = way
    if points is None:
        return []
    marks = []
    for point in points[1:-1]:
        away = [a - b for a, b in zip(point, ends[0])]
        a, b, c = (geometry.dot(away, axis) for axis in check["frame"])
        marks.append((((q[0] - p[0]) * a + (q[1] - p[1]) * b) / span ** 2, c / height))
    check["edge"] = dict(corner=j, marks=marks)
    if all(check["tangent"]):
        both = _least([(t ** 3 - 2 * t ** 2 + t, t ** 3 - t ** 2, rise - side) for t, side, rise in
                       ((_when(lambda t: 3 * t ** 2 - 2 * t ** 3, side), side, rise) for side, rise in marks)])
        return [((0, both[0]), (0, both[1]))] if both else []
    # Seen from the tangent end. The free end of a quadratic wall, and of a cubic one that arrives
    # along the straight line between the corners as SolidCraft's does.
    turned = not check["tangent"][0]
    marks = [(1 - side, 1 - rise) for side, rise in marks] if turned else marks
    found = []
    for path, shape, far in (
            (lambda t: t ** 2, lambda t: t - t ** 2, lambda s: (2, 2 - s)),
            (lambda t: 2 * t ** 2 - t ** 3, lambda t: t ** 3 - 2 * t ** 2 + t, lambda s: (1, 1))):
        rows = [(shape(t), rise - side) for t, side, rise in ((_when(path, side), side, rise) for side, rise in marks)]
        weight = sum(a * a for a, _ in rows)
        if weight > 0:
            near = sum(a * b for a, b in rows) / weight
            slopes = ((0, near), far(near))
            found.append(slopes[::-1] if turned else slopes)
    return found


def _when(path, value):
    """The t from 0 to 1 at which a rising path has the value."""
    low, high = 0.0, 1.0
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (middle, high) if path(middle) < value else (low, middle)
    return (low + high) / 2


def _least(rows):
    """The two factors that fit a s + b r = c best over the rows, or None."""
    aa, ab, bb = (sum(m * n for m, n in pairs) for pairs in (
        [(a, a) for a, _, _ in rows], [(a, b) for a, b, _ in rows], [(b, b) for _, b, _ in rows]))
    ac, bc = sum(a * c for a, _, c in rows), sum(b * c for _, b, c in rows)
    size = aa * bb - ab * ab
    return ((ac * bb - bc * ab) / size, (aa * bc - ab * ac) / size) if size > 1e-12 else None


def _edge_gap(check, slopes):
    """How far in mm the edge that the slopes came from is from the row that they describe, at most."""
    p, q = check["corners"][check["edge"]["corner"]]
    first, last = _sloped_ends({**check, "corners": [(p, q)]}, slopes)
    row = [_row(p, q, check["height"], first[0], last[0], i / 2000) for i in range(2001)]
    points = [[p[0] + side * (q[0] - p[0]), p[1] + side * (q[1] - p[1]), rise * check["height"]]
              for side, rise in check["edge"]["marks"]]

    def beside(point):
        return min(_to_line(point, a, b) for a, b in zip(row, row[1:]))
    return max(map(beside, points))


def _to_line(point, a, b):
    along = [n - m for m, n in zip(a, b)]
    length = geometry.dot(along, along)
    share = geometry.dot([n - m for m, n in zip(a, point)], along) / length if length else 0
    return math.dist(point, [m + min(max(share, 0), 1) * n for m, n in zip(a, along)])


def _leave(check, slopes):
    """The slopes as SolidCraft's angle and strength at each end, or None when it can't state them
    exactly: the sides have to be straight and to move out by one distance."""
    out = _moves_out(check)
    if out is None:
        return None
    height, chord, ends = check["height"], math.hypot(out, check["height"]), []
    for (side, rise), way in zip(slopes, (1, -1)):
        if rise <= 0:
            return None  # it would leave away from the other section
        # Into the loft from this end, outward is the opposite way at the last section.
        angle = math.degrees(math.atan2(way * side * out, rise * height) - math.atan2(way * out, height))
        strength = math.hypot(side * out, rise * height) / chord
        if not strength < _STRONGEST or abs(angle) > _STEEPEST:
            return None
        plain = abs(angle) < 1e-9 and abs(strength - 1) < 1e-9
        ends.append(None if plain else dict(angle=angle, strength=strength))
    return ends


def _moves_out(check):
    """The distance that every side moves outward from the first section to the last, or None."""
    if not check["straight"]:
        return None
    corners, moves = check["corners"], []
    for (p, q), (p2, q2) in zip(corners, corners[1:] + corners[:1]):
        length = math.dist(p, p2)
        outward = (p2[1] - p[1]) / length, (p[0] - p2[0]) / length  # the outline is counterclockwise
        moves += [(b[0] - a[0]) * outward[0] + (b[1] - a[1]) * outward[1] for a, b in ((p, q), (p2, q2))]
    return sum(moves) / len(moves) if max(moves) - min(moves) < _SAME_MM / 10 else None


def _outline(sketch, section, what):
    """The curves around a section, end to end, each as its kind and points along it in mm."""
    regions = section["profiles"]
    if len(regions) != 1 or len(regions[0]["loops"]) != 1:
        raise Unsupported(what + "a section has several regions or a hole, and only one outline can be compared")
    rows = {row["id"]: (kind, row) for kind in ("lines", "arcs", "circles") for row in sketch.get(kind, [])}
    pieces = []
    for name in regions[0]["loops"][0]["curves"]:
        if name not in rows:
            raise Unsupported(what + "a section has a curve that is not a line, an arc, or a circle")
        kind, row = rows[name]
        if kind == "lines":
            points = [[a + (b - a) * share for a, b in zip(row["start"], row["end"])] for share in _ALONG]
        else:
            center = row["center"]
            start = row["start"] if kind == "arcs" else [center[0] + row["radius_mm"], center[1]]
            sweep = math.radians(row["sweep_deg"]) if kind == "arcs" else 2 * math.pi
            x, y = start[0] - center[0], start[1] - center[1]
            points = [[center[0] + x * math.cos(sweep * share) - y * math.sin(sweep * share),
                       center[1] + x * math.sin(sweep * share) + y * math.cos(sweep * share)] for share in _ALONG]
        pieces.append((kind, points))
    chain, left = pieces[:1], pieces[1:]
    while left:
        end = chain[-1][1][-1]
        index, turned = min(((i, turned) for i in range(len(left)) for turned in (False, True)),
                            key=lambda pick: math.dist(end, left[pick[0]][1][-1 if pick[1] else 0]))
        kind, points = left.pop(index)
        points = points[::-1] if turned else points
        if math.dist(end, points[0]) > _SAME_MM:
            break
        chain.append((kind, points))
    if len(chain) != len(pieces) or math.dist(chain[-1][1][-1], chain[0][1][0]) > _SAME_MM:
        raise Unsupported(what + "a curve of a section goes on past its region, so its corners can't be compared")
    origin, x, y = (sketch["plane"][key] for key in ("origin", "x_dir", "y_dir"))
    return [(kind, [[o + a * m + b * n for o, m, n in zip(origin, x, y)] for a, b in points])
            for kind, points in chain]


def _area(pieces):
    points = [point for _, piece in pieces for point in piece[:-1]]
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1])) / 2


def _center(pieces):
    points = [point for _, piece in pieces for point in piece[:-1]]
    x = y = twice = 0.0
    base = points[0]
    near = [[p[0] - base[0], p[1] - base[1]] for p in points]
    for a, b in zip(near, near[1:] + near[:1]):
        cross = a[0] * b[1] - b[0] * a[1]
        x, y, twice = x + (a[0] + b[0]) * cross, y + (a[1] + b[1]) * cross, twice + cross
    return [base[0] + x / (3 * twice), base[1] + y / (3 * twice)]


def _pair(first, last, what):
    """(the corners that SolidCraft pairs, points on the walls between them, whether all sides are
    straight). A point is its places on both sections, the two corners beside it, and its share of
    the way between them."""
    kinds, others = ([kind for kind, _ in outline] for outline in (first, last))
    centers = [_circle_center(outline[0][1]) if outline[0][0] == "circles" else _center(outline)
               for outline in (first, last)]
    move = [b - a for a, b in zip(*centers)]
    straight = set(kinds + others) == {"lines"}
    inside = [i for i, share in enumerate(_ALONG) if 0 < share < 1]
    if _same_outline(first, last, move):
        # Every point moves alike, and each corner pairs with its own copy at no cost.
        copies = [(points[0], [a + b for a, b in zip(points[0], move)]) for _, points in first]
        walls = [(points[i], [a + b for a, b in zip(points[i], move)], 0, 0, 0) for _, points in first for i in inside]
        return copies, walls, straight
    if not straight:
        raise Unsupported(what + "a section with arcs or circles changes its size or shape, and SolidCraft's "
                                 "loft then leaves each part of it with a length of its own, which isn't known here")
    if len(first) != len(last):
        raise Unsupported(what + "the sections have different numbers of sides, and it isn't proven where "
                                 "SolidCraft divides them")
    before, after = ([points[0] for _, points in outline] for outline in (first, last))
    turn = _pairing(before, after, centers, (_area(first), _area(last)))
    if turn is None:
        raise Unsupported(what + "the sections differ too much to prove which corners SolidCraft joins")
    after = after[turn:] + after[:turn]
    count = len(before)
    walls = []
    for j in range(count):
        k = (j + 1) % count
        walls += [(_between(before[j], before[k], _ALONG[i]), _between(after[j], after[k], _ALONG[i]), j, k, _ALONG[i])
                  for i in inside]
    return list(zip(before, after)), walls, True


def _between(a, b, share):
    return [m + (n - m) * share for m, n in zip(a, b)]


def _same_outline(first, last, move):
    if len(first) != len(last):
        return False
    if len(first) == 1:  # one circle each, which may start anywhere
        radii = [math.dist(points[0], _circle_center(points)) for _, points in (first[0], last[0])]
        return first[0][0] == last[0][0] == "circles" and abs(radii[0] - radii[1]) < _SAME_MM
    for turn in range(len(last)):
        turned = last[turn:] + last[:turn]
        if all(kind == other and all(math.dist([a + b for a, b in zip(p, move)], q) < _SAME_MM
                                     for p, q in zip(points, copies))
               for (kind, points), (other, copies) in zip(first, turned)):
            return True
    return False


def _circle_center(points):
    middle = points[len(points) // 2]  # opposite the start
    return [(a + b) / 2 for a, b in zip(points[0], middle)]


def _pairing(before, after, centers, areas):
    """How far the corners of the second outline have to be turned round for SolidCraft to pair each
    with the one at the same place in the first, or None when that isn't proven.

    SolidCraft moves both outlines to their centers and scales them to the area 1. A pair costs its
    distance and half of what the directions of the sides before and after it differ (1 - cos), and
    a corner left alone costs more than 0.1. Of all pairings round both outlines it takes the
    cheapest. When each corner costs less with its partner than alone or with any other corner,
    every other pairing costs more in total.
    """
    count = len(before)

    def seen(corners, center, area):
        points = [[(a - b) / math.sqrt(area) for a, b in zip(corner, center)] for corner in corners]
        ways = [geometry.normalize([b - a for a, b in zip(p, q)]) for p, q in zip(points, points[1:] + points[:1])]
        return [(points[i], ways[i - 1], ways[i]) for i in range(count)]
    first, last = (seen(*outline) for outline in zip((before, after), centers, areas))
    cost = [[math.dist(p, q) + (2 - geometry.dot(a, c) - geometry.dot(b, d)) / 2 for q, c, d in last]
            for p, a, b in first]
    for turn in range(count):
        own = [cost[i][(i + turn) % count] for i in range(count)]
        if max(own) < _ALONE * .9 and all(cost[i][j] > own[i] + 1e-6 for i in range(count) for j in range(count)
                                          if j != (i + turn) % count):
            return turn
    return None
