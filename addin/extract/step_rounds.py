"""Optional exact S-curves on low walls, read from the finished cylinders.

The ordinary fillet readings remain first. Before the marker moves we save only
plain geometry; afterwards every independent pair must have exactly one proof.
"""

import itertools
import math
from types import SimpleNamespace

from . import features, full_round, geometry, units
from .common import items, type_name

_NEAR, _TURN, _SHOWN = full_round._NEAR, full_round._TURN, full_round._SHOWN
_UNREADABLE = (AttributeError, ImportError, RuntimeError, TypeError, ValueError,
               ZeroDivisionError, features.Unsupported)
_REASON = ("the rounds of a convex and a concave edge replace a low wall; a different reading needs "
           "a comparison with the finished bodies")


def _world(pair, point, level):
    return [o + point[0] * x + point[1] * y + level * z
            for o, x, y, z in zip(pair.origin, pair.x, pair.y, pair.along)]


def _local(pair, point):
    offset = features._sub(point, pair.origin)
    return [geometry.dot(offset, v) for v in (pair.x, pair.y)]


def _strip(face, pair):
    """A single rectangular flat strip between the same two square end planes.

    Return its cross-section ends and outward normal, without retaining Fusion objects.
    Holes, split outlines, and steps in an end plane are deliberately not inferred.
    """
    normal, _ = full_round._plane(face, "its side")
    if abs(geometry.dot(normal, pair.along)) > _TURN or len(items(face.loops)) != 1:
        return None
    edges, runs, caps = items(face.edges), [], []
    if len(edges) != 4:
        return None
    for edge in edges:
        ends = features._line_ends(edge)
        if ends is None:
            return None
        levels = [geometry.dot(features._sub(p, pair.origin), pair.along) for p in ends]
        local = [_local(pair, p) for p in ends]
        if math.dist(*local) <= _NEAR:
            if max(abs(a - b) for a, b in zip(sorted(levels), (0, pair.length))) > _NEAR:
                return None
            runs.append(local[0])
        else:
            level = min((0, pair.length), key=lambda at: abs(levels[0] - at))
            if any(abs(at - level) > _NEAR for at in levels):
                return None
            beside = [f for f in items(edge.faces) if not features._same_entity(f, face)]
            if len(beside) != 1:
                return None
            end_normal, end_at = full_round._plane(beside[0], "its end")
            if (math.hypot(*geometry.cross(end_normal, pair.along)) > _TURN
                    or abs(geometry.dot(end_normal, ends[0]) - end_at) > _NEAR):
                return None
            caps.append(level)
    if len(runs) != 2 or len(caps) != 2 or abs(caps[0] - caps[1]) < pair.length - _NEAR:
        return None
    return runs, [geometry.dot(normal, v) for v in (pair.x, pair.y)]


def _reach(face, pair, corner, way):
    """How far a flat face beside the wall reaches from its picked edge, and its outward normal.

    The face may be larger than the wall and have other edges and holes: the ends of the new pieces come
    from the wall and from the finished cylinders. `way` is 1 for the face in front of the wall and -1 for
    the one behind it.
    """
    normal, _ = full_round._plane(face, "its side")
    if abs(geometry.dot(normal, pair.along)) > _TURN:
        return None
    normal = [geometry.dot(normal, v) for v in (pair.x, pair.y)]
    run = [-normal[1], normal[0]]
    if run[1] * way < 0:
        run = [-v for v in run]
    if run[1] * way <= _TURN:
        return None
    far = max(geometry.dot(features._sub(_local(pair, p), corner), run)
              for edge in items(face.edges) for p in full_round._ends(edge))
    return ([c + far * v for c, v in zip(corner, run)], normal) if far > _NEAR else None


def _pair(rows, i, j):
    radii = rows[i][0], rows[j][0]
    if any(not math.isfinite(r) or r <= 0 for r in radii):
        return None
    edges = rows[i][1], rows[j][1]
    if features._low_wall(edges[0], radii[0], edges[1], radii[1]) is None:
        return None
    faces = [items(edge.faces) for edge in edges]
    shared = [(p, q) for p in (0, 1) for q in (0, 1)
              if features._same_entity(faces[0][p], faces[1][q])]
    if len(shared) != 1:
        return None
    p, q = shared[0]
    sides = faces[0][1 - p], faces[0][p], faces[1][1 - q]
    ends = [features._line_ends(edge) for edge in edges]
    origin = ends[0][0]
    along = geometry.normalize(features._sub(ends[0][1], origin))
    length = math.dist(*ends[0])
    if length <= _NEAR:
        return None
    offset = features._sub(ends[1][0], origin)
    x = geometry.normalize([a - geometry.dot(offset, along) * b for a, b in zip(offset, along)])
    normal, _ = full_round._plane(sides[0], "its side")
    if geometry.dot(normal, x) > 0:
        # All subsequent paths run from the convex edge toward the concave edge.
        return _pair(rows, j, i)
    y, _ = full_round._plane(sides[1], "its wall")
    if abs(geometry.dot(x, y)) > _TURN or abs(geometry.dot(along, y)) > _TURN:
        return None
    pair = SimpleNamespace(i=i, j=j, radii=radii, origin=origin, along=along, length=length, x=x, y=y,
                           body=str(sides[1].body.name))
    wall = _strip(sides[1], pair)
    if wall is None:
        return None
    pair.a, pair.b = [0.0, 0.0], _local(pair, ends[1][0])
    if not all(any(math.dist(p, corner) <= _NEAR for p in wall[0]) for corner in (pair.a, pair.b)):
        return None
    # Both outer faces start at the picked edge: the convex one goes back from the wall, the other forward.
    pair.sides = []
    for face, corner, way in ((sides[0], pair.a, -1), (sides[2], pair.b, 1)):
        reach = _reach(face, pair, corner, way)
        if reach is None:
            return None
        pair.sides.append((corner, *reach))
    return pair


def prepare(feature, separate, entry, ctx):
    """Save optional input geometry; preserve every existing reading and refusal."""
    if entry.get("suppressed") or getattr(ctx, "read_only", False) or entry.get("_more_steps"):
        return
    try:
        if full_round._is_repeated(feature, ctx):
            return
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
            return
        ends = [full_round._ends(edge) for _, edge in rows]
        if any(geometry.close(a, b) for pair in pairs for n in (pair.i, pair.j)
               for other in range(len(rows)) if other not in (pair.i, pair.j)
               for a in ends[n] for b in ends[other]):
            return
        # Free selections are saved before the marker moves too.
        free = [(r, units.point3_mm(edge.pointOnEdge)) for n, (r, edge) in enumerate(rows) if n not in taken]
        entry["_step_rounds"] = pairs, free
    except _UNREADABLE:
        return


# Exact planar paths. Each primitive has start/end and, for an arc, center/radius/sweep.

def _line(a, b):
    return dict(start=a, end=b)


def _arc(center, radius, start, end, sense):
    a, b = [math.atan2(p[1] - center[1], p[0] - center[0]) for p in (start, end)]
    sweep = (b - a) % (2 * math.pi) if sense > 0 else -((a - b) % (2 * math.pi))
    if abs(sweep) <= _TURN or abs(sweep) >= math.pi - _TURN:
        return None
    return dict(start=start, end=end, center=center, radius_mm=radius, sweep=sweep)


def _at(curve, t):
    if t == 0:
        return curve["start"]
    if t == 1:
        return curve["end"]
    if "center" not in curve:
        return [a + t * (b - a) for a, b in zip(curve["start"], curve["end"])]
    c, r = curve["center"], curve["radius_mm"]
    angle = math.atan2(curve["start"][1] - c[1], curve["start"][0] - c[0]) + t * curve["sweep"]
    return [c[0] + r * math.cos(angle), c[1] + r * math.sin(angle)]


def _share(arc, point):
    c = arc["center"]
    a, b = [math.atan2(p[1] - c[1], p[0] - c[0]) for p in (arc["start"], point)]
    if math.dist(point, arc["start"]) <= _NEAR:
        return 0.0
    if math.dist(point, arc["end"]) <= _NEAR:
        return 1.0
    angle = (b - a) % (2 * math.pi) if arc["sweep"] > 0 else -((a - b) % (2 * math.pi))
    return angle / arc["sweep"]


def _crossings(line, arc):
    """All intersections of a finite line and a finite circular arc, from the quadratic."""
    d = features._sub(line["end"], line["start"])
    p = features._sub(line["start"], arc["center"])
    aa, bb = geometry.dot(d, d), 2 * geometry.dot(p, d)
    cc = geometry.dot(p, p) - arc["radius_mm"] ** 2
    discriminant = bb * bb - 4 * aa * cc
    # A tangent has a double root. Remove only floating point cancellation in
    # that discriminant, not a geometric gap between the line and circle.
    if abs(discriminant) <= 1e-14 * max(bb * bb, abs(4 * aa * cc), 1):
        discriminant = 0.0
    if discriminant < 0:
        return []
    hits = []
    for t in ((-bb - math.sqrt(discriminant)) / (2 * aa), (-bb + math.sqrt(discriminant)) / (2 * aa)):
        if 0 <= t <= 1:
            point = _at(line, t)
            s = _share(arc, point)
            if 0 <= s <= 1:
                hits.append((t, s, point))
    return hits


def _piece(curve, low, high):
    made = {**curve, "start": _at(curve, low), "end": _at(curve, high)}
    if "sweep" in made:
        made["sweep"] *= high - low
    return made


def _portion(path, low, high):
    return [_piece(curve, max(0, low - n), min(1, high - n)) for n, curve in enumerate(path)
            if min(1, high - n) - max(0, low - n) > 1e-12]


def _area(path):
    total = 0.0
    for curve in path:
        a, b = curve["start"], curve["end"]
        if "center" in curve:
            c = curve["center"]
            total += c[0] * (b[1] - a[1]) - c[1] * (b[0] - a[0]) + curve["radius_mm"] ** 2 * curve["sweep"]
        else:
            total += a[0] * b[1] - a[1] * b[0]
    return total / 2


def _regions(old, new):
    """Split at exact crossings, then close each new piece along the old outline.

    Both paths must encounter the crossings in the same order. More complicated
    arrangements are refused rather than guessing which region belongs to the body.
    """
    hits = [(0.0, 0.0, new[0]["start"]), (float(len(old)), float(len(new)), new[-1]["end"])]
    for i, line in enumerate(old):
        for j, arc in enumerate(new):
            hits.extend((i + t, j + s, p) for t, s, p in _crossings(line, arc))
    unique = []
    for hit in hits:
        if any(abs(hit[0] - h[0]) < 1e-8 and abs(hit[1] - h[1]) < 1e-8 for h in unique):
            continue
        unique.append(hit)
    ordered = sorted(unique)
    if any(b[0] <= a[0] or b[1] <= a[1] for a, b in zip(ordered, ordered[1:])):
        return None
    regions = []
    for a, b in zip(ordered, ordered[1:]):
        curves = _portion(new, a[1], b[1])
        back = _portion(old, a[0], b[0])
        curves += [{**c, "start": c["end"], "end": c["start"]} for c in reversed(back)]
        # Use the same computed crossing on both pieces, avoiding two nearly equal vertices.
        curves[0]["start"], curves[-1]["end"] = a[2], a[2]
        seam = len(curves) - len(back)
        curves[seam - 1]["end"], curves[seam]["start"] = b[2], b[2]
        area = _area(curves)
        if abs(area) > _NEAR:
            regions.append(("cut" if area > 0 else "join", curves))
    return regions


def _whole_edge(face, pair, point, other=None):
    wanted = [_world(pair, point, level) for level in (0, pair.length)]
    for edge in items(face.edges):
        ends = features._line_ends(edge)
        if ends is not None and all(any(math.dist(p, q) <= _SHOWN for q in ends) for p in wanted):
            if other is None or any(features._same_entity(f, other) for f in items(edge.faces)):
                return True
    return False


def _shown(pair, faces):
    choices = []
    for n, (radius, (corner, far, normal)) in enumerate(zip(pair.radii, pair.sides)):
        found = []
        for face in faces:
            if type_name(getattr(face, "geometry", None)) != "Cylinder":
                continue
            axis, origin, shown = features._cylinder_of(face)
            if (abs(shown - radius) > _NEAR or math.hypot(*geometry.cross(axis, pair.along)) > _TURN
                    or str(face.body.name) != pair.body):
                continue
            center = _local(pair, origin)
            # Convex centers lie inside their outer face; concave centers lie outside it.
            sign = 1 if n == 0 else -1
            tangent = [c + sign * radius * v for c, v in zip(center, normal)]
            run = features._sub(far, corner)
            t = geometry.dot(features._sub(tangent, corner), run) / geometry.dot(run, run)
            foot = [a + t * d for a, d in zip(corner, run)]
            if not 0 <= t <= 1 or math.dist(tangent, foot) > _NEAR:
                continue
            if not _whole_edge(face, pair, tangent):
                continue
            found.append((face, center, tangent))
        choices.append(found)
    matches = []
    for one, other in itertools.product(*choices):
        if features._same_entity(one[0], other[0]):
            continue
        c, d = one[1], other[1]
        a, b = pair.radii
        # These coordinates become arc geometry, not just evidence at a sample.
        # Do not bridge a gap using the looser finished-face recognition tolerance.
        if abs(math.dist(c, d) - a - b) > _NEAR:
            continue
        touch = [x + a / (a + b) * (y - x) for x, y in zip(c, d)]
        if not _whole_edge(one[0], pair, touch, other[0]):
            continue
        arcs = [_arc(c, a, one[2], touch, -1), _arc(d, b, touch, other[2], 1)]
        if any(arc is None for arc in arcs):
            continue
        valid = True
        for n, (arc, face) in enumerate(zip(arcs, (one[0], other[0]))):
            sample = _at(arc, .5)
            radial = [(p - q) / arc["radius_mm"] * (1 if n == 0 else -1)
                      for p, q in zip(sample, arc["center"])]
            normal = [radial[0] * x + radial[1] * y for x, y in zip(pair.x, pair.y)]
            if not features._on_face(face, _world(pair, sample, pair.length / 2), normal):
                valid = False
        if not valid:
            continue
        points = [one[2], pair.a, pair.b, other[2]]
        old = [_line(p, q) for p, q in zip(points, points[1:]) if math.dist(p, q) > _NEAR]
        regions = _regions(old, arcs)
        if regions:
            matches.append(regions)
    return matches[0] if len(matches) == 1 else None


def _steps(entry, pair, number, regions):
    steps = []
    for operation in ("join", "cut"):
        own = [curves for op, curves in regions if op == operation]
        if not own:
            continue
        tid = f"{entry['id']}_step{number}_{operation}"
        name, sid = f"{entry['name']}_step{number}_{operation}", tid + "_profile"
        sketch = dict(id=sid, name=name + " profile", kind="sketch", suppressed=False, visible=False,
                      plane=dict(origin=pair.origin, x_dir=pair.x, y_dir=pair.y), lines=[], arcs=[], circles=[], points=[])
        profiles = []
        for curves in own:
            ids = []
            for curve in curves:
                arc = "center" in curve
                kind = "arcs" if arc else "lines"
                cid = ("a" if arc else "l") + str(len(sketch[kind]) + 1)
                fields = {k: v for k, v in curve.items() if k != "sweep"}
                if arc:
                    fields["sweep_deg"] = math.degrees(curve["sweep"])
                sketch[kind].append(dict(id=cid, construction=False, **fields))
                ids.append(cid)
            profiles.append({"loops": [{"outer": True, "curves": ids}]})
        distance = pair.length * geometry.dot(geometry.cross(pair.x, pair.y), pair.along)
        extrude = dict(id=tid, name=name, kind="extrude", suppressed=False, sketch=sid, profiles=profiles,
                       operation=operation, extent=geometry.extrude_extent("one_side", distance),
                       taper_deg=0.0, start_offset_mm=0.0, targets=[pair.body])
        steps.extend((sketch, extrude))
    return steps


def settle(feature, entry, ctx):
    pairs, free = entry.pop("_step_rounds")
    try:
        faces = features._feature_faces(feature) or []
        regions = [_shown(pair, faces) for pair in pairs]
        if any(region is None for region in regions):
            return
        steps = [step for n, (pair, region) in enumerate(zip(pairs, regions), 1)
                 for step in _steps(entry, pair, n, region)]
        sets = []
        for radius, point in free:
            found = next((s for s in sets if s["radius_mm"] == radius), None)
            if found is None:
                found = {"radius_mm": radius, "edges": []}
                sets.append(found)
            found["edges"].append({"point": point})
        if sets:
            steps.append(dict(id=entry["id"] + "_free", name=entry["name"] + "_free", kind="fillet",
                              suppressed=False, tangent_chain=False, edge_sets=sets,
                              **({"body": entry["body"]} if entry.get("body") else {})))
        if not features._tries(ctx, entry["name"], _REASON):
            return
        entry.setdefault("other_ways", []).append({"if_shape_differs": True, "steps": steps})
        ctx.narrow_round_ways = True
    except _UNREADABLE:
        return
