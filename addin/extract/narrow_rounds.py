"""Trial cuts for straight rounds that meet on a rectangular wall end.

The ordinary fillet and its existing alternatives stay first. Nothing is offered until the
finished faces show the predicted full round or the two cylinders and their common ridge.
All Fusion reads here are optional: failure leaves the original reading untouched.
"""

import itertools
import math
from types import SimpleNamespace

from . import full_round, geometry, units
from .common import items, type_name
from . import features

_UNREADABLE = (AttributeError, ImportError, RuntimeError, TypeError, ValueError, features.Unsupported)
_REASON = ("the rounds of two edges meet on a narrow wall; a different reading needs a comparison "
           "with the finished bodies")


def _world(pair, point, along=None):
    along = pair.length / 2 if along is None else along
    return [o + point[0] * x + point[1] * y + along * z
            for o, x, y, z in zip(pair.origin, pair.x, pair.y, pair.along)]


def _intersection(width, radii):
    """The outward intersection of the two quarter circles, or None outside either quarter."""
    a, b = radii
    centers = ([a, -a], [width - b, -b])
    delta = features._sub(centers[1], centers[0])
    distance = math.hypot(*delta)
    if not abs(a - b) < distance < a + b:
        return None
    along = (a * a - b * b + distance * distance) / (2 * distance)
    height = math.sqrt(max(0, a * a - along * along))
    u, v = [d / distance for d in delta]
    foot = [c + along * d for c, d in zip(centers[0], (u, v))]
    points = [[foot[0] - sign * height * v, foot[1] + sign * height * u] for sign in (-1, 1)]
    ridge = max(points, key=lambda p: p[1])
    if not (0 < ridge[0] < width and max(-a, -b) < ridge[1] < 0
            and ridge[0] < a and ridge[0] > width - b):
        return None
    return centers, ridge


def _pair(rows, i, j):
    radii = rows[i][0], rows[j][0]
    if any(not math.isfinite(r) or r <= 0 for r in radii):
        return None
    edges = rows[i][1], rows[j][1]
    faces = [items(edge.faces) for edge in edges]
    shared = [(p, q) for p in (0, 1) for q in (0, 1)
              if features._same_entity(faces[0][p], faces[1][q])] if all(len(f) == 2 for f in faces) else []
    if len(shared) != 1:
        return None
    p, q = shared[0]
    sides = faces[0][1 - p], faces[0][p], faces[1][1 - q]
    # Reuse the strict full-round outline limits, including both end planes. In particular,
    # this excludes slots and convex/concave steps, which a cut alone cannot reproduce.
    shape = full_round.shape_of(*sides)
    if shape.slot or abs(geometry.dot(full_round._plane(sides[0], "its first side face")[0],
                                      full_round._plane(sides[1], "the face to round")[0])) > full_round._TURN:
        return None
    if not (features._same_entity(shape.edges["one"], edges[0])
            and features._same_entity(shape.edges["other"], edges[1])):
        return None
    ends = [features._line_ends(edge) for edge in edges]
    if any(end is None for end in ends):
        return None
    origin = ends[0][0]
    run = features._sub(ends[0][1], origin)
    length = math.hypot(*run)
    along = geometry.normalize(run)
    if length <= full_round._NEAR:
        return None
    levels = sorted(geometry.dot(features._sub(end, origin), along) for end in ends[1])
    if abs(levels[0]) > full_round._NEAR or abs(levels[1] - length) > full_round._NEAR:
        return None
    offset = features._sub(ends[1][0], origin)
    x = geometry.normalize([d - geometry.dot(offset, along) * z for d, z in zip(offset, along)])
    y = full_round._plane(sides[1], "the face to round")[0]
    width = 2 * shape.radius
    if sum(radii) < width - full_round._NEAR:
        return None
    pair = SimpleNamespace(i=i, j=j, radii=radii, sides=sides, shape=shape,
                           origin=origin, x=x, y=y, along=along, length=length, width=width,
                           body=str(sides[1].body.name), full=abs(sum(radii) - width) <= full_round._NEAR)
    if pair.full:
        # A full round is an alternative, never a change to either input radius. The finished
        # cylinder must still prove it, and the complete part must pass the trial comparison.
        pair.fields = full_round._fields(*sides, features._CLEAR)
    else:
        intersection = _intersection(width, radii)
        if intersection is None:
            return None
        pair.centers, pair.ridge = intersection
    return pair


def prepare(feature, separate, entry, ctx):
    """Save optional geometry before the marker moves. No new reading is used here."""
    from . import step_rounds
    step_rounds.prepare(feature, separate, entry, ctx)
    if entry.get("suppressed") or getattr(ctx, "read_only", False) or entry.get("_more_steps"):
        return entry
    try:
        if full_round._is_repeated(feature, ctx):
            return entry
        rows = [(fields["edge_sets"][0]["radius_mm"], edge) for n, (es, fields) in enumerate(separate, 1)
                for edge in features._fillet_set_edges(es, feature, f"{type_name(es)} {n}", ctx)]
        pairs = []
        for i, j in itertools.combinations(range(len(rows)), 2):
            try:
                pair = _pair(rows, i, j)
            except _UNREADABLE:
                continue
            if pair is not None:
                pairs.append(pair)
        taken = [n for pair in pairs for n in (pair.i, pair.j)]
        if not pairs or len(taken) != len(set(taken)):
            return entry
        ends = [full_round._ends(edge) for _, edge in rows]
        if any(geometry.close(a, b) for pair in pairs for n in (pair.i, pair.j)
               for other in range(len(rows)) if other not in (pair.i, pair.j)
               for a in ends[n] for b in ends[other]):
            return entry
        entry["_narrow_rounds"] = rows, pairs
    except _UNREADABLE:
        pass
    return entry


def _shown_full(faces, pair):
    shape = pair.shape
    cylinders = [face for face in faces if full_round._fits(face, shape)]
    return all(any(features._on_face(face, [p + shape.radius * v for p, v in zip(shape.axis, half)], half)
                   for face in cylinders) for half in shape.halves)


def _arc(pair, number):
    center = pair.centers[number]
    start, end = (([0, -pair.radii[0]], pair.ridge) if number == 0 else
                  (pair.ridge, [pair.width, -pair.radii[1]]))
    low, high = [math.atan2(p[1] - center[1], p[0] - center[0]) for p in (start, end)]
    return {"id": f"a{number + 1}", "center": center, "radius_mm": pair.radii[number],
            "start": start, "end": end, "sweep_deg": math.degrees(high - low), "construction": False}


def _shown_ridge(faces, pair):
    cylinders = []
    for n, center in enumerate(pair.centers):
        shape = SimpleNamespace(radius=pair.radii[n], axis=_world(pair, center), along=pair.along)
        arc = _arc(pair, n)
        angle = math.atan2(arc["start"][1] - center[1], arc["start"][0] - center[0])
        angle += math.radians(arc["sweep_deg"]) / 2
        radial = [math.cos(angle), math.sin(angle)]
        sample = [c + pair.radii[n] * d for c, d in zip(center, radial)]
        normal = [radial[0] * x + radial[1] * y for x, y in zip(pair.x, pair.y)]
        cylinders.append([face for face in faces if full_round._fits(face, shape)
                          and features._on_face(face, _world(pair, sample), normal)])
    wanted = [_world(pair, pair.ridge, level) for level in (0, pair.length)]
    # The two cylinders must actually share the whole straight ridge, at the original ends.
    # Two cylinders elsewhere in the result, or a blend between them, are not evidence.
    for one, other in itertools.product(*cylinders):
        for edge in items(one.edges):
            ends = features._line_ends(edge)
            if ends is not None and any(features._same_entity(face, other) for face in items(edge.faces)):
                if all(any(math.dist(p, q) <= full_round._SHOWN for q in ends) for p in wanted):
                    return True
    return False


def _cut(entry, pair, number):
    tid, name = f"{entry['id']}_wall{number}", f"{entry['name']}_wall{number}"
    sid = tid + "_profile"
    a, b = [0, -pair.radii[0]], [pair.width, -pair.radii[1]]
    lines = [(b, [pair.width, 0]), ([pair.width, 0], [0, 0]), ([0, 0], a)]
    sketch = {"id": sid, "name": name + " profile", "kind": "sketch", "suppressed": False, "visible": False,
              "plane": {"origin": pair.origin, "x_dir": pair.x, "y_dir": pair.y},
              "lines": [{"id": f"l{n}", "start": p, "end": q, "construction": False}
                        for n, (p, q) in enumerate(lines, 1)],
              "arcs": [_arc(pair, n) for n in (0, 1)], "circles": [], "points": []}
    distance = pair.length * geometry.dot(geometry.cross(pair.x, pair.y), pair.along)
    cut = {"id": tid, "name": name, "kind": "extrude", "suppressed": False, "sketch": sid,
           "profiles": [{"loops": [{"outer": True, "curves": ["a1", "a2", "l1", "l2", "l3"]}]}],
           "operation": "cut", "extent": geometry.extrude_extent("one_side", distance),
           "taper_deg": 0.0, "start_offset_mm": 0.0, "targets": [pair.body]}
    return [sketch, cut]


def settle(feature, entry, ctx):
    """Append the new ways after all existing ones, only within a trial and after the proof."""
    rows, pairs = entry.pop("_narrow_rounds")
    try:
        faces = features._feature_faces(feature) or []
        if not all(_shown_full(faces, pair) if pair.full else _shown_ridge(faces, pair) for pair in pairs):
            return
        if not features._tries(ctx, entry["name"], _REASON):
            return
        steps, taken = [], {n for pair in pairs for n in (pair.i, pair.j)}
        for number, pair in enumerate(pairs, 1):
            if pair.full:
                steps.append({"id": f"{entry['id']}_wall{number}", "name": f"{entry['name']}_wall{number}",
                              "kind": "fillet", "suppressed": False, "body": pair.body, **pair.fields})
            else:
                steps.extend(_cut(entry, pair, number))
        sets = []
        for n, (radius, edge) in enumerate(rows):
            if n in taken:
                continue
            found = next((s for s in sets if s["radius_mm"] == radius), None)
            if found is None:
                found = {"radius_mm": radius, "edges": []}
                sets.append(found)
            found["edges"].append({"point": units.point3_mm(edge.pointOnEdge)})
        if sets:
            steps.append({"id": entry["id"] + "_free", "name": entry["name"] + "_free", "kind": "fillet",
                          "suppressed": False, "tangent_chain": False, "edge_sets": sets,
                          **({"body": entry["body"]} if entry.get("body") else {})})
        entry.setdefault("other_ways", []).append({"if_shape_differs": True, "steps": steps})
        # A same-step-count trial can still restore a fillet which the converter refuses. See versions.
        ctx.narrow_round_ways = True
    except _UNREADABLE:
        return
