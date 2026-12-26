"""Checks a region's curve list against the pieces of it that Fusion states.

A piece is a `ProfileCurve`: its `geometry` is the used part of a sketch curve, in sketch
coordinates. The curve list that is written has to hold a curve under every piece, the pieces of a
loop have to close, and the loops have to enclose the area that Fusion states for the region.
"""

import math

from . import relations, units
from .common import items, type_name

# SolidCraft joins curve ends this far apart into one corner (ENDPOINT_JOIN_TOL), in mm.
JOIN_MM = 1e-4
# SolidCraft refuses to draw a line whose ends are nearer than this (CONNECT_TOL), in mm.
DRAW_MM = 1e-6

_CLOSED = ("Circle3D", "Ellipse3D")


def _xy(point):
    return (units.cm_to_mm(point.x), units.cm_to_mm(point.y))


def _ends(geometry):
    """The two ends of a piece in mm, () for a whole circle or ellipse, or None."""
    if type_name(geometry) in _CLOSED:
        return ()
    start, end = getattr(geometry, "startPoint", None), getattr(geometry, "endPoint", None)
    if start is None or end is None:
        ok, start, end = geometry.evaluator.getEndPoints()
        if not ok:
            return None
    return _xy(start), _xy(end)


def _stroke(geometry):
    """Points along a piece in mm, from one end to the other, or None."""
    if type_name(geometry) == "Line3D":
        return [_xy(geometry.startPoint), _xy(geometry.endPoint)]
    evaluator = geometry.evaluator
    ok, low, high = evaluator.getParameterExtents()
    if not ok:
        return None
    ok, points = evaluator.getStrokes(low, high, 1e-5)  # cm
    return [_xy(p) for p in points] if ok and len(points) > 1 else None


def piece_points(piece):
    """Points that the exported curve under a piece has to hold: its ends and, where Fusion can
    evaluate it, its middle. Empty when they can't be read."""
    try:
        geometry = piece.geometry
        ends = _ends(geometry)
        points = list(ends or ())
        if ends and type_name(geometry) == "Line3D":
            points.append(tuple((a + b) / 2 for a, b in zip(*ends)))
            return points
    except Exception:  # check_closed says when a piece can't be read
        return []
    try:
        evaluator = geometry.evaluator
        ok, low, high = evaluator.getParameterExtents()
        ok2, middle = evaluator.getPointAtParameter((low + high) / 2)
        if ok and ok2:
            points.append(_xy(middle))
    except Exception:  # The middle only tells an arc from the rest of its circle.
        pass
    return points


def _pair(ends):
    """Join the ends of pieces that lie within the tolerance, the nearest first. Returns the
    partner of each (piece, end), the ends left open, and whether more than two ends meet
    somewhere."""
    order = sorted((point[0], point[1], i, at) for i, pair in enumerate(ends) for at, point in enumerate(pair))
    near = []
    for n, (x, y, i, at) in enumerate(order):
        for x2, y2, j, at2 in order[n + 1:]:
            if x2 - x > JOIN_MM:
                break
            apart = math.hypot(x2 - x, y2 - y)
            if i != j and apart <= JOIN_MM:
                near.append((apart, (i, at), (j, at2)))
    partner = {}
    for _apart, one, other in sorted(near):
        if one not in partner and other not in partner:
            partner[one], partner[other] = other, one
    left = [(x, y, i, at) for x, y, i, at in order if (i, at) not in partner]
    return partner, left, len(near) > len(partner) // 2


def _at(point):
    return f"({point[0]:.6g}, {point[1]:.6g})"


def check_loop(pieces, sketch_name):
    """Look at one loop. Returns (what is wrong or None, the closed chain's points or None,
    a note when the loop couldn't be looked at or None)."""
    ends, long = [], []
    try:
        for piece in pieces:
            if not hasattr(piece, "geometry"):
                return None, None, None
            found = _ends(piece.geometry)
            if found is None:
                raise ValueError("no ends")
            if found and math.dist(*found) <= JOIN_MM:
                # A piece shorter than a corner is wide is part of the corner: the curves beside
                # it have to meet without it. A closed spline or a full arc ends where it starts.
                if type_name(piece.geometry) == "Line3D":
                    continue
                found = ()
            ends.append(found)
            long.append(piece)
    except Exception:
        return None, None, (f"Info: sketch {sketch_name}: Fusion couldn't give the ends of a curve of a "
                            "region, so it isn't checked that its curves close")
    if not long:
        return f"sketch {sketch_name}: an outline of a region is shorter than a corner is wide", None, None
    partner, left, crowded = _pair(ends)
    if left:
        gap, here, there = max(
            (min(((math.hypot(x - u, y - v), (x, y), (u, v)) for u, v, j, at2 in left if (j, at2) != (i, at)),
                 default=(math.dist(ends[i][0], ends[i][1]), ends[i][0], ends[i][1]))
             for x, y, i, at in left), key=lambda found: found[0])
        return (f"sketch {sketch_name}: the curves that Fusion lists for a region don't close: there is a "
                f"gap of {gap:.3g} mm between {_at(here)} and {_at(there)} mm, so a curve is missing"), None, None
    # Where an outline touches itself, the joined ends don't say which way round it goes.
    return None, None if crowded else _chain(long, ends, partner), None


def _chain(pieces, ends, partner):
    """The points of a loop that is one simple chain, else None."""
    try:
        strokes = [_stroke(piece.geometry) for piece in pieces]
    except Exception:  # Fusion can't always evaluate a curve.
        return None
    if any(stroke is None for stroke in strokes):
        return None
    if len(pieces) == 1:
        return strokes[0]
    if any(not pair for pair in ends):
        return None
    polygon, used, i, at = [], set(), 0, 0
    while i not in used:
        used.add(i)
        stroke = strokes[i]
        if math.dist(stroke[0], ends[i][at]) > math.dist(stroke[-1], ends[i][at]):
            stroke = stroke[::-1]
        polygon.extend(stroke)
        i, at = partner[i, 1 - at]
    return polygon if len(used) == len(pieces) else None


def _parts(pieces):
    """The simple closed chains of a loop without the pieces that lead nowhere: [(indexes, points)],
    and whether there were such pieces. None when something other than closed chains is left."""
    ends = []
    for piece in pieces:
        found = _ends(piece.geometry)
        if found is None:
            return None
        ends.append(() if found and math.dist(*found) <= JOIN_MM else found)
    kept = set(range(len(pieces)))
    while True:
        # A piece whose end meets no other one bounds nothing: it lies inside the region.
        loose = {i for i in kept if ends[i] and any(
            not any(j != i and math.dist(end, other) <= JOIN_MM for j in kept for other in ends[j])
            for end in ends[i])}
        if not loose:
            break
        kept -= loose
    order = sorted(kept)
    partner, left, crowded = _pair([ends[i] for i in order])
    if left or crowded or not order:
        return None
    chains, seen = [], set()
    for first in range(len(order)):
        if first in seen:
            continue
        chain, at = [first], 0
        if ends[order[first]]:
            following, at = partner[first, 1]
            while following != first:
                chain.append(following)
                following, at = partner[following, 1 - at]
        seen.update(chain)
        rows = [order[i] for i in chain]
        there = [ends[i] for i in rows]
        points = _chain([pieces[i] for i in rows], there, _pair(there)[0])
        if points is None:
            return None
        chains.append((rows, points))
    return chains, len(order) < len(pieces)


def untangle(profile, loops):
    """The real outlines of a region whose loops hold a line that ends inside it, or None.

    Fusion lists such a line with the outline that it starts from, and a hole that it leads to as
    well, all in one loop. `loops` holds (outer, pieces). Without the line the outer curve and the
    holes have to enclose the area that Fusion states. Returns [(outer, pieces)].
    """
    try:
        stated = float(profile.areaProperties().area) * units.CM2_TO_MM2
        if not math.isfinite(stated) or stated <= 0:
            return None
        rows, spurs = [], False
        for outer, pieces in loops:
            found = _parts(pieces)
            if found is None:
                return None
            spurs = spurs or found[1]
            rows += [(outer, [pieces[i] for i in chain], points) for chain, points in found[0]]
    except Exception:  # Fusion can't always evaluate a curve or an area.
        return None

    def size(points):
        return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))) / 2
    around = [row for row in rows if row[0]]
    if not spurs or not around:
        return None
    outline = max(around, key=lambda row: size(row[2]))
    area = size(outline[2]) - sum(size(row[2]) for row in rows if row is not outline)
    length = sum(math.dist(a, b) for row in rows for a, b in zip(row[2], row[2][1:] + row[2][:1]))
    if abs(area - stated) > max(0.001 * stated, 0.002 * length):
        return None
    return [(row is outline, row[1]) for row in sorted(rows, key=lambda row: row is not outline)]


def check_area(profile, chains, sketch_name):
    """What is wrong when the loops don't enclose the area Fusion states, else None.

    `chains` holds (whether the loop is the outer one, its points) for every loop.
    """
    if not chains or any(points is None for _outer, points in chains):
        return None
    try:
        stated = float(profile.areaProperties().area) * units.CM2_TO_MM2
    except Exception:  # Fusion can't state it while some profiles are rolled back.
        return None
    area, around = 0.0, 0.0
    for outer, points in chains:
        closed = list(zip(points, points[1:] + points[:1]))
        inside = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in closed)) / 2
        area += inside if outer else -inside
        around += sum(math.dist(a, b) for a, b in closed)
    # Fusion's quick area and the strokes are both approximate.
    if abs(area - stated) <= max(0.01 * stated, 0.002 * around, 1e-4):
        return None
    return (f"sketch {sketch_name}: the curves that Fusion lists for a region enclose {area:.6g} mm2, and "
            f"Fusion states {stated:.6g} mm2 for it, so the curve list is incomplete or wrong")


def drop_tiny_lines(timeline, ctx):
    """Leave out of the exported sketches the lines that are too short to mean anything.

    A line that SolidCraft can draw is left out only when both of its ends are on one other point
    and no region or step uses it. A shorter one can't be drawn at all. The design in Fusion
    isn't touched.
    """
    rows = {entry["id"]: entry for entry in timeline if entry.get("kind") == "sketch"}
    for (tid, eid), (length, on_point, in_region) in ctx.tiny_lines.items():
        sketch = rows.get(tid)
        line = next((ln for ln in (sketch or {}).get("lines", []) if ln["id"] == eid), None)
        if line is None:
            continue
        users = [entry for entry in timeline if entry is not sketch and _holds(entry, tid) and _holds(entry, eid)]
        drawable = length >= DRAW_MM
        if drawable and (not on_point or in_region or users):
            continue
        sketch["lines"].remove(line)
        for key in ("constraints", "dimensions"):
            for row in sketch.get(key, []):
                row["entities"] = [ref for ref in row["entities"] if ref != eid]
        relations.leave_out(sketch, eid, line)
        for entry in users:
            _unlist(entry, tid, eid)
        where = f"the line of {length:.2g} mm at {_at(line['start'])} mm"
        why = ("both of its ends are on one point, and no region or step uses it" if drawable and on_point
               else "it is shorter than SolidCraft can draw")
        used = "; a step listed it, and is written without it" if users else ""
        kind = "" if users else "Info: "
        ctx.warn(f"{kind}sketch {sketch['name']}: {where} is left out: {why}{used}")


def _holds(value, text):
    if isinstance(value, dict):
        return any(_holds(v, text) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_holds(v, text) for v in value)
    return value == text


def _unlist(value, tid, eid):
    """Take the line out of the curve lists that a step has for this sketch."""
    if isinstance(value, dict):
        if value.get("sketch") == tid:
            _strip(value, eid)
        else:
            for child in value.values():
                _unlist(child, tid, eid)
    elif isinstance(value, list):
        for child in value:
            _unlist(child, tid, eid)


def _strip(value, eid):
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "curves" and isinstance(child, list):
                value[key] = [c for c in child if c != eid]
            else:
                _strip(child, eid)
    elif isinstance(value, list):
        for child in value:
            _strip(child, eid)


def lines_of_profiles(sketch, lines, ctx):
    """Which of these sketch lines a region of the sketch uses, or None when Fusion can't say."""
    try:
        used = set()
        for profile in items(sketch.profiles):
            for loop in items(profile.profileLoops):
                for piece in items(loop.profileCurves):
                    for eid, line in lines:
                        if ctx.resolve({_key(line): eid}, piece.sketchEntity):
                            used.add(eid)
        return used
    except Exception:
        return None


def _key(entity):
    return getattr(entity, "entityToken", None) or id(entity)
