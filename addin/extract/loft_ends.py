"""A loft between two flat sections, compared with the walls that Fusion made.

**Which corners it joins.** Fusion's loft has an edge from each corner of one section to a corner of the
other. SolidCraft works the pairs out itself (`match_runs` and `Grid` in its `loft_sections.rs`): it brings
both outlines into one frame, moves them to their centers, scales them to the area 1, and takes the cheapest
pairing round both. Neither the first corner of a sketch nor its direction counts. Only `connectors` can
ask for other pairs, and the command takes none together with `continuity`.

The frame, with u and v the normals of the two planes, each on the side that the step from one center to the
other points to: the first one is (x, u cross x, u), with x the first plane's own axis. The second one is
(x', v cross x', v), with x' the axis x after the least turn that takes u onto v. By Rodrigues' formula, with
k = u cross v / |u cross v| and w the angle between u and v, that is

    x' = x cos w + (k cross x) sin w + k (k . x) (1 - cos w).

For a square on z = 0 and one on x = 0 above it, u = +Z, v = -X, and w = 90 degrees, so X goes to +Z: the
side of the first square nearest to the second one's plane pairs with the lowest side of the second. With
parallel planes w is 0, and both frames have the same axes.

**How its walls run.** With P a corner of the first section and Q the corner of the second one that it pairs
with, SolidCraft's wall runs from P to Q along the cubic

    S(t) = P h00(t) + Q h01(t) + D h10(t) + E h11(t),  t from 0 to 1,

with the Hermite polynomials h00 = 2t^3 - 3t^2 + 1, h01 = 3t^2 - 2t^3, h10 = t^3 - 2t^2 + t, h11 = t^3 - t^2.
D and E are the derivatives at the two sections. With C = Q - P, and u and v as above:

- plain ends: D = E = C, the straight line from P to Q.
- `continuity` g1: D = |C| u and E = |C| v. It has no weight. With the other end free, the wall is
  quadratic, so D + E = 2 C gives the free one.
- `leave`: C after a turn by `angle` and a scale by `strength`, see `_turned`.

Between two corners, a point at a share s of both sides runs as (1 - s) of the one corner's wall and s of
the other's, because the sides are straight. Nothing of this needs parallel planes: P and Q are points in
space, and each end has its own normal.

**The proof.** Fusion states a tangent end with a weight, and nowhere says what length that weight is
measured in. So it is never translated. The wall that SolidCraft would make is worked out, and the step is
exported only when points all over it lie on the faces of Fusion's loft. What `leave` needs is read off an
edge of that loft, and then has to pass the same comparison. In the code, `tangent` says which ends aren't
free.
"""

import math

from . import geometry, units
from .common import items, param_value, token, type_name
from .features import Unsupported

_FLAT = 1e-8  # sine of the angle between two planes that count as parallel
_TILTED = 1e-6  # the sine above which a loft with plain ends has to show its corners
_SQUARE = 1e-6  # the sine of the lean of a wall that counts as square to a section
_SAME_MM = 1e-4  # two outlines this close are one outline
_REACH_MM = 1e-3  # the most a wall may be off, for a loft of any size
_SIZE = 1e-4  # the relative difference in volume that the check of the rebuilt body accepts
_ALONG = (0, .1, .35, .5, .65, .9, 1)  # places on a curve of an outline; the same from both ends
_ACROSS = (.1, .3, .5, .7, .9)  # places between the two sections
_ALONE = .1  # what SolidCraft's pairing charges on top for a corner that it pairs with none
_STRONGEST, _STEEPEST = 3, 85  # the limits of `leave`
_CONNECTORS = 64  # the most that the loft command takes
_PLAIN = 1e-7  # an angle in degrees, and a strength's distance from 1, that change nothing


def check_end(faces, what):
    """Refuse a tangent end whose section isn't one flat face, and return by how many degrees the faces
    beside it lean from square to it, at most."""
    if len(faces) != 1 or type_name(faces[0]) != "BRepFace":
        raise Unsupported(what + "its section isn't one model face, so the faces that it is tangent to "
                                 "can't be read")
    face = faces[0]
    plane = face.geometry
    if type_name(plane) != "Plane":
        raise Unsupported(what + "its section is a curved face")
    normal = geometry.normalize(units.vector3(plane.normal))
    most = 0.0
    for loop in items(face.loops):
        for edge in items(loop.edges):
            beside = [f for f in items(edge.faces) if not (f is face or token(f) == token(face) or bool(f == face))]
            if len(beside) != 1:
                raise Unsupported(what + "an edge of its section doesn't have one face beside it")
            for point in _edge_points(edge, (.1, .5, .9), what):
                ok, facing = beside[0].evaluator.getNormalAtPoint(point)
                if not ok:
                    raise Unsupported(what + "Fusion doesn't give the direction of a face beside its section")
                most = max(most, abs(geometry.dot(geometry.normalize(units.vector3(facing)), normal)))
    return math.degrees(math.asin(min(most, 1))) if most > _SQUARE else 0.0


def stated_weight(section):
    """The tangency weight as a text for a reason, or an empty text."""
    try:
        weight = param_value(getattr(section.endCondition, "tangencyWeight", None))
        return f" with the tangency weight {float(weight):g}" if weight is not None else ""
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return ""


def prepare(sketches, sections, tangent, weights, what, leans=()):
    """What settle() needs, as plain numbers: both outlines in the frame that SolidCraft compares them in,
    and how it pairs their corners. `sketches` are the rows of the two sections. `leans` are the ends
    whose neighbor faces lean, each with the degrees."""
    outlines = [_outline(sketch, section, what) for sketch, section in zip(sketches, sections)]
    planes = [sketch["plane"] for sketch in sketches]
    straight = all(piece[0] == "lines" for outline in outlines for piece in outline)
    if any(abs(_area(outline)) < _SAME_MM ** 2 for outline in outlines):
        raise Unsupported(what + "the outline of a section encloses no area")
    centers = [_placed(plane["origin"], (plane["x_dir"], plane["y_dir"]), _middle(outline))
               for plane, outline in zip(planes, outlines)]
    tilted = _tilt(planes) > _FLAT
    frames = _frames(planes, centers, tilted, what)
    origins = [plane["origin"] for plane in planes]

    def local(outline, plane, frame):
        def moved(point):
            place = _placed(plane["origin"], (plane["x_dir"], plane["y_dir"]), point)
            return [geometry.dot(_minus(place, plane["origin"]), axis) for axis in frame[:2]]
        pieces = [(kind, [moved(p) for p in points], name, turned) for kind, points, name, turned in outline]
        # Both run counterclockwise, seen against the third axis of their frame.
        if _area(pieces) < 0:
            pieces = [(kind, points[::-1], name, not turned) for kind, points, name, turned in reversed(pieces)]
        return pieces

    first, last = (local(*row) for row in zip(outlines, planes, frames))
    areas = _area(first), _area(last)
    check = dict(what=what, origins=origins, frames=frames, outlines=(first, last), straight=straight,
                 tangent=tuple(tangent), weights=weights, leans=list(leans), plain=False, strict=True,
                 move=_minus(_middle(last), _middle(first)))
    check["turn"] = _turn(first, last, areas, tilted, what)
    around = max(sum(math.dist(a, b) for piece in outline for a, b in zip(piece[1], piece[1][1:]))
                 for outline in (first, last))
    share = 1.0
    if tilted:
        # The volume is about the area times how far the center rises off its section. The area of the
        # walls is at most the outline times the longest way between two corners. Both are the height
        # when the planes are parallel, and here the first can be much less than the second.
        before, after = (_corners(check, end) for end in range(2))
        step = _minus(centers[1], centers[0])
        rise = min(geometry.dot(step, frame[2]) for frame in frames)
        share = min(1.0, rise / max(math.dist(p, q) for p in before for q in after))
        # SolidCraft takes the side that a section leaves to from its center, and for `leave` from its corners.
        means = [[sum(axis) / len(corners) for axis in zip(*corners)] for corners in (before, after)]
        if min(geometry.dot(_minus(means[1], means[0]), frame[2]) for frame in frames) < _REACH_MM:
            raise Unsupported(what + "the middle of one section's corners isn't on the side of the other "
                                     "section's plane that its center is on, so it isn't certain which way "
                                     "SolidCraft leaves that section")
    # A wall that is off by this everywhere changes the volume by about 1e-4 of it at most.
    check["reach"] = min(_REACH_MM, _SIZE * min(areas) / around * share)
    return check


def prepare_plain(sketches, sections):
    """The same for a loft with two plain ends, or None when there is nothing to compare: its sections
    have a curve, or not the same number of corners. SolidCraft's walls are straight between the pairs, so
    only the pairs can differ. Between planes at an angle they have to be shown. Between parallel ones the
    comparison only adds connectors where Fusion's edges ask for them."""
    try:
        outlines = [_outline(sketch, section, "") for sketch, section in zip(sketches, sections)]
    except Unsupported:
        return None
    if len(outlines[0]) != len(outlines[1]) or any(piece[0] != "lines" for outline in outlines for piece in outline):
        return None
    sine = _tilt([sketch["plane"] for sketch in sketches])
    strict = sine > _TILTED
    try:
        check = prepare(sketches, sections, (False, False), [],
                        "LoftFeature between sections that aren't parallel: ")
    except Unsupported:
        if strict:
            raise
        return None
    check.update(plain=True, strict=strict)
    return check


def settle(feature, entry):
    """Write the end condition and the connectors with which SolidCraft makes the walls that Fusion made.
    The marker is just after the feature."""
    check = entry.pop("_loft")
    try:
        faces = items(getattr(feature, "faces", None))
        if not faces:
            raise Unsupported(check["what"] + "Fusion doesn't give the faces that the loft made")
        (_settle_plain if check["plain"] else _settle_shaped)(faces, check, entry)
    except (Unsupported, AttributeError, RuntimeError, TypeError, ValueError):
        if check["strict"]:
            raise


def needs_proof(entry):
    """Whether the loft is refused when the faces it made can't be read."""
    return entry["_loft"]["strict"]


def _settle_shaped(faces, check, entry):
    turn, gap = check["turn"], None
    if turn is not None:
        joined = _joined(check, turn)
        gap = _gap(faces, joined, *_square_ends(check, joined))
        if gap <= check["reach"]:
            entry["continuity"] = ["g1" if tangent else "g0" for tangent in check["tangent"]]
            return
    shown = _shown(faces, check)
    fusions = _turn_shown(shown, check)
    if fusions is None:
        fusions = turn
    ends = None
    if check["straight"] and fusions is not None:
        joined = _joined(check, fusions)
        corner, ends = _measured(check, joined, shown, fusions)
        stated = _leave(check, joined, corner, ends) if ends else None
        connect = fusions != turn
        if stated and _gap(faces, joined, *stated[1]) <= check["reach"] and (
                not connect or len(joined["corners"]) <= _CONNECTORS):
            if any(stated[0]):
                entry["leave"] = stated[0]
            if connect:
                entry["connectors"] = _connectors(check, fusions)
            return
    raise Unsupported(check["what"] + _mismatch(check, gap, shown, ends and (joined["corners"][corner], ends)))


def _settle_plain(faces, check, entry):
    what, turn, reach = check["what"], check["turn"], check["reach"]
    shown = _shown(faces, check)
    fusions = _turn_shown(shown, check)
    count = len(check["outlines"][0])

    def gap_of(turn):
        joined = _joined(check, turn)
        chords = [_minus(q, p) for p, q in joined["corners"]]
        return _gap(faces, joined, chords, chords)
    before, after = (_corners(check, end) for end in range(2))
    bend = max((_to_line(point, before[j], after[k]) for j, row in shown.items() for k, way in row.items()
                for point in way or ()), default=0)
    if bend > reach:
        raise Unsupported(what + f"an edge of the finished loft bends by {bend:.3g} mm, and SolidCraft's loft is "
                                 "straight between two plain ends")
    other = _other_pair(shown, check)
    if turn is not None and not other:
        gap = gap_of(turn)
        # A loft that cuts or joins can lose a part of its walls. Its edges then still show the pairs.
        if gap <= reach or (gap == math.inf and fusions == turn):
            return
        if gap == math.inf:
            raise Unsupported(what + f"only {len(shown)} of the {count} edges between the corners of its sections "
                                     "are left on the finished loft, so it isn't proven which corners it joins")
        raise Unsupported(what + f"its walls are off by {gap:.3g} mm from straight ones between the same corners, "
                                 "which is what SolidCraft makes")
    if fusions is None:
        raise Unsupported(what + (other or "the sections differ too much to prove which corners SolidCraft joins")
                          + f". Connectors can't state it, because the finished loft shows only {len(shown)} of "
                            f"its {count} edges between corners that go round both sections in one order")
    if count > _CONNECTORS:
        raise Unsupported(what + (other or "the sections differ too much to prove which corners SolidCraft joins")
                          + f". Its loft command takes {_CONNECTORS} connectors at most, and this needs {count}")
    gap = gap_of(fusions)
    if reach < gap < math.inf:
        raise Unsupported(what + f"its walls are off by {gap:.3g} mm from straight ones between the corners that "
                                 "Fusion joins, which is what SolidCraft makes")
    entry["connectors"] = _connectors(check, fusions)


def _mismatch(check, gap, shown, measured):
    """Why neither end condition is the one of Fusion's loft, with what was measured. `measured` is one pair
    of corners and the derivatives of Fusion's edge between them."""
    other = _other_pair(shown, check)
    if other:
        text = other + ". SolidCraft's loft takes no end that is square to its section together with connectors"
    elif gap is None:
        text = ("the sections differ too much to prove which corners SolidCraft joins, and its loft takes no end "
                "that is square to its section together with connectors")
    else:
        size = f"{gap:.3g} mm" if math.isfinite(gap) else "more than can be measured"
        text = (f"with this end square to its section, SolidCraft's loft is off from Fusion's by {size}, and only "
                f"{check['reach']:.2g} mm is accepted. Its loft command has no weight for a square end")
    if measured:
        (p, q), ends = measured
        times = []
        for place, tangent, frame, derivative in zip(("start", "end"), check["tangent"], check["frames"], ends):
            if not tangent:
                continue
            lean = math.degrees(math.acos(max(-1.0, min(1.0, geometry.dot(
                geometry.normalize(derivative), frame[2])))))
            if lean < .01:
                times.append(f"{math.hypot(*derivative) / math.dist(p, q):.4g} times")
            else:
                text += (f". At the {place}, an edge of Fusion's loft leans by {lean:.4g} degrees from square to the "
                         "section, and no one angle and strength of SolidCraft's loft gives all of its walls")
        if times:
            text += (f". Square to the section, an edge of Fusion's loft has {' and '.join(times)} the length that "
                     "SolidCraft uses")
    text += "".join(f". A face beside the {place} section leans by {lean:.4g} degrees"
                    for place, lean in check["leans"])
    return text + "".join(f". Fusion states the {place}{weight}" for place, weight in check["weights"] if weight)


def _minus(a, b):
    return [m - n for m, n in zip(a, b)]


def _scaled(vector, by):
    return [v * by for v in vector]


def _placed(origin, axes, point):
    """The point in space of a point in a plane."""
    return [o + sum(v * axis[i] for v, axis in zip(point, axes)) for i, o in enumerate(origin)]


def _tilt(planes):
    """The sine of the angle between two planes."""
    return math.hypot(*geometry.cross(*(geometry.normalize(geometry.cross(plane["x_dir"], plane["y_dir"]))
                                        for plane in planes)))


def _frames(planes, centers, tilted, what):
    """The axes in which SolidCraft compares the two outlines: two in each plane, and its normal on the
    side of the step from the first center to the last one. See the top of this file."""
    step = _minus(centers[1], centers[0])
    ups = [geometry.normalize(geometry.cross(plane["x_dir"], plane["y_dir"])) for plane in planes]
    rises = [geometry.dot(step, up) for up in ups]
    if min(map(abs, rises)) < _REACH_MM:
        raise Unsupported(what + ("the center of one section lies in the plane of the other one, so it isn't "
                                  "certain which way SolidCraft leaves that section" if tilted
                                  else "the two sections are in one plane"))
    ups = [up if rise > 0 else geometry.negate(up) for up, rise in zip(ups, rises)]
    x = geometry.normalize(planes[0]["x_dir"])
    carried = _carried(x, *ups)
    return [[axis, geometry.cross(up, axis), up] for axis, up in zip((x, carried), ups)]


def _carried(axis, start, end):
    """`axis` after the least turn that takes the unit vector `start` onto `end`."""
    around = geometry.cross(start, end)
    sine, cosine = math.hypot(*around), geometry.dot(start, end)
    if sine <= 1e-12:
        return axis
    around = _scaled(around, 1 / sine)
    beside, along = geometry.cross(around, axis), geometry.dot(around, axis) * (1 - cosine)
    turned = [a * cosine + b * sine + k * along for a, b, k in zip(axis, beside, around)]
    off = geometry.dot(turned, end)
    return geometry.normalize([a - off * b for a, b in zip(turned, end)])


def _corners(check, end):
    """The corners of a section in space, counterclockwise about its normal."""
    return [_placed(check["origins"][end], check["frames"][end][:2], piece[1][0]) for piece in check["outlines"][end]]


def _joined(check, turn):
    """The pairs of corners when the first corner of the first section joins the one `turn` places on in the
    last one, and points on the walls between them. A point is its places on both sections, the two
    corners beside it, and its share of the way between them."""
    before, after = (_corners(check, end) for end in range(2))
    inside = [i for i, share in enumerate(_ALONG) if 0 < share < 1]
    if not check["straight"]:
        # One outline moved without turning: each point goes to its own copy, all in the same way.
        def copy(point):
            return (_placed(check["origins"][0], check["frames"][0][:2], point),
                    _placed(check["origins"][1], check["frames"][1][:2], [a + b for a, b in zip(point, check["move"])]))
        pieces = check["outlines"][0]
        return dict(corners=[copy(piece[1][0]) for piece in pieces],
                    walls=[(*copy(piece[1][i]), 0, 0, 0) for piece in pieces for i in inside])
    after = after[turn:] + after[:turn]
    walls = []
    for j in range(len(before)):
        k = (j + 1) % len(before)
        for share in (_ALONG[i] for i in inside):
            walls.append((_between(before[j], before[k], share), _between(after[j], after[k], share), j, k, share))
    return dict(corners=list(zip(before, after)), walls=walls)


def _connectors(check, turn):
    """The pairs as the loft command takes them: each corner as an end of a curve of its sketch."""
    first, last = check["outlines"]
    last = last[turn:] + last[:turn]
    return [[dict(curve=name, at=1 if turned else 0) for _, _, name, turned in pair] for pair in zip(first, last)]


def _shown(faces, check):
    """The pairs of corners that an edge of the finished loft runs between: for each corner of the first
    section, those of the last one with the points of the edge, or None where only a part of it is left.
    Such a part counts only between plain ends, where the edges are straight."""
    if not check["straight"]:
        return {}
    before, after = (_corners(check, end) for end in range(2))
    shown = {}
    for j, p in enumerate(before):
        for k, q in enumerate(after):
            if math.dist(p, q) < _REACH_MM:
                shown.setdefault(j, {})[k] = None  # the sections touch here, and no edge is between them

    def at(point, corners):
        return [i for i, corner in enumerate(corners) if math.dist(point, corner) < _REACH_MM]
    for face in faces:
        for edge in items(getattr(face, "edges", None)):
            points = [units.point3_mm(point) for point in
                      _edge_points(edge, [i / 20 for i in range(21)], check["what"])]
            ends = points[0], points[-1]
            if any(all(at(end, corners) for end in ends) for corners in (before, after)):
                continue  # a side of a section
            whole = False
            for way in (points, points[::-1]):
                for j in at(way[0], before):
                    for k in at(way[-1], after):
                        shown.setdefault(j, {})[k] = way
                        whole = True
            if whole or not check["plain"] or math.dist(*ends) < 10 * _REACH_MM:
                continue
            for j, p in enumerate(before):
                for k, q in enumerate(after):
                    # Where the sections touch, a side of one can run to a corner of the other.
                    if at(p, after) or at(q, before):
                        continue
                    if all(_to_line(point, p, q) < _REACH_MM for point in (*ends, *points)):
                        shown.setdefault(j, {}).setdefault(k, None)
    return shown


def _turn_shown(shown, check):
    """How far on the corners of the last section are that Fusion's edges run to, or None when an edge is
    missing or they don't all say the same."""
    count = len(check["outlines"][0])
    turns = {(k - j) % count for j, row in shown.items() for k in row}
    return turns.pop() if len(turns) == 1 and len(shown) == count else None


def _other_pair(shown, check):
    """The first pair of Fusion's that isn't one of SolidCraft's, as a text, or an empty text."""
    turn, count = check["turn"], len(check["outlines"][0])
    if turn is None:
        return ""
    before, after = (_corners(check, end) for end in range(2))

    def place(point):
        return "(" + ", ".join(f"{round(v, 3) + 0:g}" for v in point) + ")"
    for j in sorted(shown):
        for k in sorted(shown[j]):
            if (j + turn) % count != k:
                return (f"Fusion joins the corner {place(before[j])} mm of the first section to {place(after[k])} mm, "
                        f"and SolidCraft joins it to {place(after[(j + turn) % count])} mm")
    return ""


def _square_ends(check, joined):
    """The derivatives of each corner's row at both ends for `continuity`."""
    (start, end), first, last = check["tangent"], [], []
    for p, q in joined["corners"]:
        chord, length = _minus(q, p), math.dist(p, q)
        leaves, arrives = (_scaled(frame[2], length) for frame in check["frames"])
        # With one free end the row is quadratic, so the two derivatives add up to twice the chord.
        first.append(leaves if start else [2 * m - n for m, n in zip(chord, arrives)])
        last.append(arrives if end else [2 * m - n for m, n in zip(chord, leaves)])
    return first, last


def _row(p, q, first, last, t):
    """The point at t of the cubic from p to q with these derivatives at its ends."""
    a, b = 2 * t ** 3 - 3 * t ** 2 + 1, 3 * t ** 2 - 2 * t ** 3
    c, d = t ** 3 - 2 * t ** 2 + t, t ** 3 - t ** 2
    return [a * m + b * n + c * k + d * s for m, n, k, s in zip(p, q, first, last)]


def _slope(p, q, first, last, t):
    """The derivative of _row() by t."""
    a, c, d = 6 * t - 6 * t ** 2, 3 * t ** 2 - 4 * t + 1, 3 * t ** 2 - 2 * t
    return [a * (n - m) + c * k + d * s for m, n, k, s in zip(p, q, first, last)]


def _gap(faces, joined, first, last):
    """How far in mm the walls with these derivatives are from the faces, at the worst of the points
    all over them. Infinite when one lies beside every face."""
    worst = 0.0
    for p, q, j, k, share in joined["walls"]:
        ends = [_between(row[j], row[k], share) for row in (first, last)]
        for t in _ACROSS:
            point = _row(p, q, *ends, t)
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


def _measured(check, joined, shown, turn):
    """(a corner, the derivatives at both ends of Fusion's edge from it), from the edge that bends the most,
    or (None, None). An edge is given as points, so the cubic through them is found here."""
    count, best = len(joined["corners"]), None
    for j, (p, q) in enumerate(joined["corners"]):
        way = shown.get(j, {}).get((j + turn) % count)
        if way:
            bend = max(_to_line(point, p, q) for point in way)
            if best is None or bend > best[0]:
                best = bend, j, way
    if best is None:
        return None, None
    _, j, way = best
    p, q = joined["corners"][j]
    chord = _minus(q, p)
    square = [row[j] for row in _square_ends(check, joined)]
    # What Fusion makes as a rule: an end square to its section with a weight, and beside it a free end that
    # makes the edge a parabola. Many cubics lie almost on such an edge, so this one is looked for first.
    (first, last), none = square, [0.0] * 3
    plain = {(True, True): ([*first, *last], [[*first, *none], [*none, *last]]),
             (True, False): ([*first, *_minus(_scaled(chord, 2), first)], [[*first, *_scaled(first, -1)]]),
             (False, True): ([*_minus(_scaled(chord, 2), last), *last], [[*_scaled(last, -1), *last]])}
    known = plain.get(tuple(map(bool, check["tangent"])))
    ends = known and _cubic(p, q, way[1:-1], [known[0]], check["reach"] / 1000, known[1])
    ends = ends or _cubic(p, q, way[1:-1], ([*chord, *chord], [*first, *last]), check["reach"])
    return (j, ends) if ends else (None, None)


def _cubic(p, q, marks, starts, reach, along=None):
    """The derivatives at p and q of the cubic between them that runs through the marks, or None when none
    does. Where a mark is along the curve isn't known, so each counts by its distance from the curve alone,
    and the sum of their squares is made least (Levenberg and Marquardt's method).
    `along` are the ways in which both derivatives together may change; any, when it's None."""
    along = along or [[float(a == b) for b in range(6)] for a in range(6)]
    count = len(along)
    best = None
    for start in starts:
        ends = list(start)
        misses = _misses(p, q, ends, marks)
        size = sum(geometry.dot(miss, miss) for miss, _, _ in misses)
        damping = 1e-3
        for _ in range(60):
            if size < 1e-22 or damping > 1e6:
                break
            matrix, right = [[0.0] * 6 for _ in range(6)], [0.0] * 6
            for miss, way, t in misses:
                # The curve moves by this much for each unit of the two derivatives.
                parts = t ** 3 - 2 * t ** 2 + t, t ** 3 - t ** 2
                for a in range(6):
                    right[a] -= parts[a // 3] * miss[a % 3]
                    for b in range(6):
                        # Only what is square to the curve counts.
                        across = (a % 3 == b % 3) - way[a % 3] * way[b % 3]
                        matrix[a][b] += parts[a // 3] * parts[b // 3] * across
            matrix = [[sum(u[a] * matrix[a][b] * v[b] for a in range(6) for b in range(6)) for v in along]
                      for u in along]
            right = [geometry.dot(u, right) for u in along]
            more = damping * sum(matrix[a][a] for a in range(count)) / count
            for a in range(count):
                matrix[a][a] += more
            step = _solved(matrix, right)
            if step is None:
                break
            trial = [each + sum(by * u[a] for by, u in zip(step, along)) for a, each in enumerate(ends)]
            moved = _misses(p, q, trial, marks)
            now = sum(geometry.dot(miss, miss) for miss, _, _ in moved)
            if now < size:
                ends, misses, size, damping = trial, moved, now, max(damping / 10, 1e-12)
            else:
                damping *= 10
        if best is None or size < best[0]:
            best = size, ends, max(math.hypot(*miss) for miss, _, _ in misses)
        if best[2] < reach / 1000:
            break
    return (best[1][:3], best[1][3:]) if best and best[2] <= reach else None


def _misses(p, q, ends, marks):
    """For each mark, how far the nearest point of the cubic is from it, square to the curve, with the
    direction of the curve there and its t."""
    first, last, found = ends[:3], ends[3:], []
    places = [(i / 20, _row(p, q, first, last, i / 20)) for i in range(21)]
    for mark in marks:
        t = min(places, key=lambda place: math.dist(place[1], mark))[0]
        for _ in range(20):
            way = _slope(p, q, first, last, t)
            length = geometry.dot(way, way)
            if length == 0:
                break
            step = geometry.dot(_minus(mark, _row(p, q, first, last, t)), way) / length
            before, t = t, min(max(t + step, 0.0), 1.0)
            if abs(t - before) < 1e-15:
                break
        way = geometry.normalize(_slope(p, q, first, last, t))
        miss = _minus(_row(p, q, first, last, t), mark)
        along = geometry.dot(miss, way)
        found.append(([m - along * w for m, w in zip(miss, way)], way, t))
    return found


def _solved(matrix, right):
    """The solution of a small set of linear equations, or None."""
    rows = [[*row, value] for row, value in zip(matrix, right)]
    count = len(rows)
    for i in range(count):
        pivot = max(range(i, count), key=lambda r: abs(rows[r][i]))
        if abs(rows[pivot][i]) < 1e-300:
            return None
        rows[i], rows[pivot] = rows[pivot], rows[i]
        for r in range(i + 1, count):
            factor = rows[r][i] / rows[i][i]
            rows[r] = [a - factor * b for a, b in zip(rows[r], rows[i])]
    found = [0.0] * count
    for i in reversed(range(count)):
        found[i] = (rows[i][count] - sum(rows[i][k] * found[k] for k in range(i + 1, count))) / rows[i][i]
    return found


def _to_line(point, a, b):
    along = [n - m for m, n in zip(a, b)]
    length = geometry.dot(along, along)
    share = geometry.dot([n - m for m, n in zip(a, point)], along) / length if length else 0
    return math.dist(point, [m + min(max(share, 0), 1) * n for m, n in zip(a, along)])


def _leave(check, joined, corner, ends):
    """(the angle and strength of both ends for `leave`, the derivatives that they give at every corner), or
    None when the command can't state the measured ones. `ends` are those of one corner. Each of the two
    walls that meet there leans by an angle from square to the section. SolidCraft turns both by the same
    angle from where they lean without it, so both have to ask for the same one."""
    corners, rows, fields = joined["corners"], [], []
    for index, (frame, way) in enumerate(zip(check["frames"], (1, -1))):
        # Into the loft from this end, which at the last section is against the way of the row.
        up, into = frame[2], _scaled(frame[2], way)
        chords = [_scaled(_minus(q, p), way) for p, q in corners]
        if min(geometry.dot(chord, into) for chord in chords) < _REACH_MM:
            return None
        places = [pair[index] for pair in corners]
        # The outline is counterclockwise about `up`, so this points out of it at each side.
        outward = [geometry.cross(geometry.normalize(_minus(b, a)), up)
                   for a, b in zip(places, places[1:] + places[:1])]
        leaves = _scaled(ends[index], way)
        if geometry.dot(leaves, into) <= 0:
            return None  # it would leave away from the other section
        turns = [_lean(leaves, out, into) - _lean(chords[corner], out, into)
                 for out in (outward[corner - 1], outward[corner])]
        if abs(turns[0] - turns[1]) > 1e-3:
            return None
        angle = math.degrees(sum(turns) / 2)
        angle = 0.0 if abs(angle) < _PLAIN else angle
        turned = [_turned(chord, outward[j - 1], outward[j], into, math.radians(angle))
                  for j, chord in enumerate(chords)]
        if None in turned:
            return None
        strength = math.hypot(*leaves) / math.hypot(*turned[corner])
        strength = 1.0 if abs(strength - 1) < _PLAIN else strength
        if not 0 < strength < _STRONGEST or abs(angle) > _STEEPEST:
            return None
        rows.append(None if angle == 0 and strength == 1 else dict(angle=angle, strength=strength))
        fields.append([_scaled(vector, way * strength) for vector in turned])
    return rows, fields


def _lean(vector, outward, into):
    """The angle that a wall along a side leans outward by, when it leaves that side along the vector."""
    return math.atan2(geometry.dot(vector, outward), geometry.dot(vector, into))


def _turned(chord, before, after, into, angle):
    """The direction in which SolidCraft leaves a corner with an `angle`, or None where it refuses it
    (`turned_field` in its `skin_ends.rs`). `before` and `after` point outward from the two sides there.

    A wall that leans by atan(a / h) along the chord, with a the part of the chord outward from its side and
    h the part into the loft, is turned to lean by the angle more. It then rises h' = h cos - a sin and goes
    a cos + h sin outward. The corner takes the mean m of the two h', and goes as far outward from
    each side as its wall does at that height: r = m (a cos + h sin) / h'. The part in the plane with
    these two distances is r1 n1 + (r2 - r1 n1.n2) / (e.n2) e, with e square to n1 in the plane.
    """
    cosine, sine = math.cos(angle), math.sin(angle)
    rise = geometry.dot(chord, into)
    outs = [geometry.dot(chord, out) for out in (before, after)]
    beside = geometry.cross(into, before)
    across = geometry.dot(beside, after)
    if abs(across) < 1e-9:  # one straight line goes on through the corner
        change = outs[1] * (cosine - 1) + rise * sine
        turned = [c + change * o + (rise * (cosine - 1) - outs[1] * sine) * n for c, o, n in zip(chord, after, into)]
        return turned if geometry.dot(turned, into) > 0 else None
    rises = [rise * cosine - out * sine for out in outs]
    if min(rises) <= 0:
        return None
    mean = sum(rises) / 2
    near, far = (mean * (out * cosine + rise * sine) / up for out, up in zip(outs, rises))
    rest = (far - near * geometry.dot(before, after)) / across
    return [mean * n + near * o + rest * b for n, o, b in zip(into, before, beside)]


def section_outline(sketch, section, picked, what, ctx, name):
    """Keep the whole-curve reading when possible; trimmed boundaries are trial readings."""
    try:
        return _outline(sketch, section, what)
    except Unsupported as refused:
        # Several regions, holes, and unsupported curve kinds keep their own refusal.
        if str(refused) != what + _PAST_REGION:
            raise
        outline = _profile_outline(picked, section, what)
        from .features import _tries
        if not _tries(ctx, name, str(refused)):
            raise refused
        return outline


_PAST_REGION = "a curve of a section goes on past its region, so its corners can't be compared"


def _profile_outline(picked, section, what):
    """Read the used pieces in sketch coordinates, with the existing sampling and join tolerance."""
    from . import region
    try:
        profiles = items(picked)
        if len(profiles) != 1:
            raise ValueError()
        loops = items(profiles[0].profileLoops)
        if len(loops) != 1:
            raise ValueError()
        pieces = items(loops[0].profileCurves)
        names = section["profiles"][0]["loops"][0]["curves"]
        if not pieces or len(pieces) != len(names):
            raise ValueError()
        rows = []
        for piece, name in zip(pieces, names):
            curve = piece.geometry
            kind = type_name(curve)
            if kind == "Line3D":
                ends = region._ends(curve)
                points = [_between(*ends, share) for share in _ALONG]
                kind = "lines"
            elif kind in ("Arc3D", "Circle3D"):
                points = [list(region._xy(point)) for point in _edge_points(curve, _ALONG, what)]
                kind = "circles" if kind == "Circle3D" else "arcs"
            else:
                raise ValueError()
            if not all(math.isfinite(v) for point in points for v in point):
                raise ValueError()
            rows.append((kind, points, name, False))
        return _outline_chain(rows, what)
    except Exception:
        raise Unsupported(what + _PAST_REGION) from None


def _outline(sketch, section, what):
    """The curves around a section, end to end, in the coordinates of its sketch: each as its kind, points along
    it in mm, its id, and whether the points run from its end to its start."""
    if "_outline" in section:
        return section["_outline"]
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
        pieces.append((kind, points, name, False))
    return _outline_chain(pieces, what)


def _outline_chain(pieces, what):
    if not pieces:
        raise Unsupported(what + _PAST_REGION)
    chain, left = pieces[:1], pieces[1:]
    while left:
        end = chain[-1][1][-1]
        index, turned = min(((i, turned) for i in range(len(left)) for turned in (False, True)),
                            key=lambda pick: math.dist(end, left[pick[0]][1][-1 if pick[1] else 0]))
        kind, points, name, _ = left.pop(index)
        points = points[::-1] if turned else points
        if math.dist(end, points[0]) > _SAME_MM:
            break
        chain.append((kind, points, name, turned))
    if len(chain) != len(pieces) or math.dist(chain[-1][1][-1], chain[0][1][0]) > _SAME_MM:
        raise Unsupported(what + _PAST_REGION)
    return chain


def _area(pieces):
    points = [point for piece in pieces for point in piece[1][:-1]]
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1])) / 2


def _center(pieces):
    points = [point for piece in pieces for point in piece[1][:-1]]
    x = y = twice = 0.0
    base = points[0]
    near = [[p[0] - base[0], p[1] - base[1]] for p in points]
    for a, b in zip(near, near[1:] + near[:1]):
        cross = a[0] * b[1] - b[0] * a[1]
        x, y, twice = x + (a[0] + b[0]) * cross, y + (a[1] + b[1]) * cross, twice + cross
    return [base[0] + x / (3 * twice), base[1] + y / (3 * twice)]


def _middle(outline):
    return _circle_center(outline[0][1]) if outline[0][0] == "circles" else _center(outline)


def _turn(first, last, areas, tilted, what):
    """How many places on in the last outline the corner is that SolidCraft joins to the first corner of the
    first one, or None when that isn't proven."""
    straight = all(piece[0] == "lines" for outline in (first, last) for piece in outline)
    centers = [_middle(outline) for outline in (first, last)]
    if straight or not tilted:
        # Each corner pairs with its own copy at no cost.
        same = _same_outline(first, last, _minus(centers[1], centers[0]))
        if same is not None:
            return same
    if not straight:
        raise Unsupported(what + ("a section with arcs or circles stands at an angle to the other one, and "
                                  "SolidCraft's loft then leaves each part of it with a length of its own, which isn't "
                                  "known here" if tilted else
                                  "a section with arcs or circles changes its size or shape, and SolidCraft's "
                                  "loft then leaves each part of it with a length of its own, which isn't known here"))
    if len(first) != len(last):
        raise Unsupported(what + "the sections have different numbers of sides, and it isn't proven where "
                                 "SolidCraft divides them")
    return _pairing([piece[1][0] for piece in first], [piece[1][0] for piece in last], centers, areas)


def _between(a, b, share):
    return [m + (n - m) * share for m, n in zip(a, b)]


def _same_outline(first, last, move):
    """How many places on the first curve of the first outline is in the last one, when the last one is the
    first one moved, or None."""
    if len(first) != len(last):
        return None
    if len(first) == 1:  # one circle each, which may start anywhere
        radii = [math.dist(piece[1][0], _circle_center(piece[1])) for piece in (first[0], last[0])]
        return 0 if first[0][0] == last[0][0] == "circles" and abs(radii[0] - radii[1]) < _SAME_MM else None
    for turn in range(len(last)):
        turned = last[turn:] + last[:turn]
        if all(kind == other and all(math.dist([a + b for a, b in zip(p, move)], q) < _SAME_MM
                                     for p, q in zip(points, copies))
               for (kind, points, *_), (other, copies, *_) in zip(first, turned)):
            return turn
    return None


def _circle_center(points):
    middle = points[len(points) // 2]  # opposite the start
    return [(a + b) / 2 for a, b in zip(points[0], middle)]


def _pairing(before, after, centers, areas):
    """How far the corners of the second outline have to be turned round for SolidCraft to pair each
    with the one at the same place in the first, or None when that isn't proven.

    SolidCraft moves both outlines to their centers and scales them to the area 1. A pair costs its
    distance and half of what the directions of the sides before and after it differ (1 - cos). A corner
    left alone costs 0.1, its distance from the side it lands on, and half of what the two directions
    differ from that side's. Of all pairings round both outlines it takes the cheapest. When each
    corner of the first outline costs less with its partner than alone on any side or with any other
    corner, every other pairing costs more in total.
    """
    count = len(before)

    def seen(corners, center, area):
        points = [[(a - b) / math.sqrt(area) for a, b in zip(corner, center)] for corner in corners]
        ways = [geometry.normalize([b - a for a, b in zip(p, q)]) for p, q in zip(points, points[1:] + points[:1])]
        return [(points[i], ways[i - 1], ways[i]) for i in range(count)]
    first, last = (seen(*outline) for outline in zip((before, after), centers, areas))
    cost = [[math.dist(p, q) + (2 - geometry.dot(a, c) - geometry.dot(b, d)) / 2 for q, c, d in last]
            for p, a, b in first]
    alone = [_ALONE + min((2 - geometry.dot(a, side) - geometry.dot(b, side)) / 2 for _, _, side in last)
             for _, a, b in first]
    for turn in range(count):
        own = [cost[i][(i + turn) % count] for i in range(count)]
        if all(own[i] < alone[i] - 1e-6 for i in range(count)) and all(
                cost[i][j] > own[i] + 1e-6 for i in range(count) for j in range(count) if j != (i + turn) % count):
            return turn
    return None
