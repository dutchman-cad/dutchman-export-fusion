"""Which of two rounds that overlap on a wall Fusion built first.

Where the rounds of a convex and a concave edge don't both fit on the wall between them, the first one
keeps its place and the other one gives way. Fusion mostly builds them in the order of the picks, and
sometimes not. A round in its place touches the face beside the wall at a known line, so the finished
round shows it. What can't be read leaves the order of the picks.
"""

import math

from . import features, geometry, units
from .common import items, type_name

_UNREADABLE = (AttributeError, KeyError, RuntimeError, TypeError, ValueError, features.Unsupported)
_IN_PLACE_MM = 1e-3  # a round that gives way by less than this has the same shape


def turns(count, pairs):
    """The step of each pick, when `pairs` holds (the sooner pick, the later one). None for a circle."""
    turn = [0] * count
    for _ in range(count + 1):
        after = list(turn)
        for sooner, later in pairs:
            after[later] = max(after[later], after[sooner] + 1)
        if after == turn:
            return turn
        turn = after
    return None


def _touch(edge, radius, wall_neighbor, its_radius):
    """The point (mm) where a round in its place touches the flat face beside the wall, at the middle of
    the part of `edge` that has the other edge beside it."""
    faces = items(edge.faces)
    beside = [items(wall_neighbor.faces)[n] for n in (0, 1)]
    wall, = [face for face in faces if any(features._same_entity(face, other) for other in beside)]
    outer, = [face for face in faces if face is not wall]
    if type_name(outer.geometry) != "Plane":
        return None
    start, end = features._line_ends(edge)
    way = geometry.normalize(features._sub(end, start))
    along = sorted(geometry.dot(features._sub(p, start), way) for p in features._line_ends(wall_neighbor))
    middle = (max(0.0, along[0]) + min(math.dist(start, end), along[1])) / 2
    facing, other = (features._outward(face, edge.pointOnEdge) for face in (wall, outer))
    lean = geometry.dot(facing, other)
    reach = radius * math.dist(facing, other) / math.hypot(*[a + b for a, b in zip(facing, other)])
    # On the outer face, square to the edge. The wall looks away from it at a convex edge.
    across = geometry.normalize([a - lean * b for a, b in zip(facing, other)])
    _, convex, _ = features._low_wall(edge, radius, wall_neighbor, its_radius, sides=True)
    sign = -1 if convex else 1
    return [s + middle * w + sign * reach * a for s, w, a in zip(start, way, across)]


def note(entry, picks, pairs):
    """Remember what `settle` needs. `picks` holds (number of the set, radius, edges), and each of
    `pairs` is (the sooner pick, its edge, the later pick, its edge)."""
    known = []
    for sooner, a, later, b in pairs:
        try:
            radii = picks[sooner][1], picks[later][1]
            places = _touch(a, radii[0], b, radii[1]), _touch(b, radii[1], a, radii[0])
        except _UNREADABLE:
            continue
        if None not in places:
            known.append((sooner, later, places))
    if known:
        entry["_round_order"] = (
            [(number, radius, [units.point3_mm(edge.pointOnEdge) for edge in edges])
             for number, radius, edges in picks],
            {(sooner, later) for sooner, _, later, _ in pairs}, known)


def settle(feature, entry):
    """Put the rounds in the order that the finished ones show. The marker is just after the step."""
    picks, pairs, known = entry.pop("_round_order")
    rows = [entry, *entry.get("_more_steps", [])]
    try:
        lines = [features._edge_line(edge)[0] for face in features._feature_faces(feature) or []
                 for edge in items(face.edges)]
    except _UNREADABLE:
        return
    shown = {}
    for sooner, later, places in known:
        first, second = (any(_apart(place, line) <= _IN_PLACE_MM for line in lines) for place in places)
        if first != second:
            shown.setdefault((sooner, later), set()).add(first)
    turned = {pair for pair, first in shown.items() if first == {False}}
    turn = turns(len(picks), [(b, a) if (a, b) in turned else (a, b) for a, b in pairs])
    if not turned or turn is None or max(turn) + 1 != len(rows) or len({row.get("body") for row in rows}) > 1:
        return
    others = {tuple(each["point"]): each for row in rows for each in row.get("other_points", [])}
    whole = all(row.get("whole_chains") for row in rows)
    for at, row in enumerate(rows):
        sets = []
        for number in sorted({number for number, _, _ in picks}):
            mine = [(radius, points) for (own, radius, points), step in zip(picks, turn) if own == number and step == at]
            if mine:
                sets.append({"radius_mm": mine[0][0],
                             "edges": [{"point": point} for _, points in mine for point in points]})
        row["edge_sets"] = sets
        row.pop("other_points", None)
        row.pop("whole_chains", None)
        mine = [others[key] for each in sets for edge in each["edges"] if (key := tuple(edge["point"])) in others]
        if mine:
            row["other_points"] = mine
        if whole:
            row["whole_chains"] = True


def _apart(point, line):
    """How far (mm) a point is from a line of points."""
    found = math.inf
    for a, b in zip(line, line[1:]):
        along = features._sub(b, a)
        length = geometry.dot(along, along)
        share = max(0.0, min(1.0, geometry.dot(features._sub(point, a), along) / length)) if length else 0.0
        found = min(found, math.dist(point, [p + share * q for p, q in zip(a, along)]))
    return found
