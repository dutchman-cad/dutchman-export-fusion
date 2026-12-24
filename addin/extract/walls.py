"""A rib or web as SolidCraft steps, checked against the walls that Fusion made.

SolidCraft's rib takes the curves of one sketch, so curves of several sketches become one step for
each sketch. It puts the thickness evenly on both sides of the curves, grows toward the material, and
stretches the ends only of a wall that lies in its sketch's plane. What Fusion did is read from the
faces of the step: which side the thickness is on, how deep a wall with a free end goes, and how far
its ends stretch. A copy of the sketch takes up what SolidCraft has no setting for.

The proof is the volume. Every wall is its side times the thickness. Where two walls cross, the edges
between their sides show how high the piece is that both have, and it counts once. The bodies have to
grow by exactly that. A step on one sketch that can't be checked is written as Fusion states it, and
the comparison of the finished part decides; one on several sketches is refused. Lengths are in mm.
"""

import itertools
import math

from . import formulas, geometry, units
from .common import items, type_name
from .features import Unsupported, _required, _same_entity, _split_steps, _sub, part_bodies
from .sketch import copied_row

_NEAR = 1e-4     # mm by which a face or a corner may lie off its place
_AREA = 1e-4     # share by which the two sides of a wall may differ
_VOLUME = 1e-3   # share of the change of the volume
_UNREAD = (AttributeError, ImportError, RuntimeError, TypeError, ValueError)


def watch(feature, entry, groups, ctx):
    """Keep what settle() compares with the result. `groups` holds the curves by sketch, in order."""
    lead = f"{type_name(feature)} {entry['name']}: its profile is from {len(groups)} sketches, and "
    several = len(groups) > 1
    if entry["suppressed"] or getattr(ctx, "read_only", False):
        if several:
            raise Unsupported(lead + ("a suppressed step has no walls to check" if entry["suppressed"] else
                                      "a linked design's timeline isn't rolled, so its walls can't be checked"))
        return entry
    try:
        rows = [ctx.sketch_entries[sid] for sid in groups]
        volume = _volume(feature, ctx)
    except (KeyError, Unsupported, *_UNREAD):
        if several:
            raise Unsupported(lead + "the bodies before the step can't be read") from None
        return entry
    # `uses` names every sketch, for the checks on where the sketches of a step lie.
    entry["_walls"] = dict(groups=list(groups.items()), rows=rows, volume=volume, lead=lead,
                           uses=[{"sketch": sid} for sid in groups])
    return entry


def _volume(feature, ctx):
    return sum(float(body.volume) for body in part_bodies(feature, ctx)) * units.CM3_TO_MM3


def settle(finished, entry, ctx):
    """Write the step as Fusion's walls show it. `finished` gives the feature as it reads just after
    the step. Returns the sketches to put before it."""
    check = entry.pop("_walls")
    several = len(check["groups"]) > 1
    try:
        feature = finished()
        plan = _plan(feature, entry, check, ctx)
    except Unsupported as why:
        if several:
            raise Unsupported(check["lead"] + str(why)) from None
        return []
    except _UNREAD:
        if several:
            raise Unsupported(check["lead"] + "the faces of its walls can't be read") from None
        return []
    sketches, steps = [], []
    for n, (group, fields, moved, longer) in enumerate(plan, 1):
        sid, curves = check["groups"][group]
        if moved or longer:
            row = copied_row(ctx, sid, f"{entry['id']}_wall{n}", entry["name"])
            formulas.fix_plane(row, {key: value for key, value in row["plane"].items()
                                     if key in ("origin", "x_dir", "y_dir")})
            row["plane"]["origin"] = [a + b for a, b in zip(row["plane"]["origin"], moved or [0, 0, 0])]
            for line in row["lines"]:
                line.update(longer.get(line["id"], {}))
            if longer:
                row["constraints"], row["dimensions"] = [], []  # they hold the lines at their old length
            sketches.append(row)
            sid = row["id"]
            if moved:  # by half of the thickness as it is now
                fields = dict(fields, thickness_mm=formulas.unstated(entry["thickness_mm"]))
            ctx.warn(f"Info: {entry['name']}: SolidCraft gets a copy of its sketch that shows where Fusion put the "
                     "wall; a change to the first sketch doesn't change the copy")
        steps.append((f"s{n}", dict(fields, sketch=sid, curves=curves)))
    if several:
        entry.update(_split_steps(dict(entry), steps, ctx))
    else:
        entry.update(steps[0][1])
    return sketches


def _lines(group, row, ids, upright):
    """The walls that one sketch gives. `upright` walls stand on the sketch, others lie in its plane."""
    plane, known = row["plane"], {line["id"]: line for line in row["lines"]}
    if any(i not in known for i in ids):
        raise Unsupported("a curve of it isn't a straight line, so the volume of its wall can't be worked out")
    if not upright and len(ids) > 1:
        raise Unsupported("a wall in the plane of its sketch follows several lines, so it isn't proven which way it grows")
    x, y = plane["x_dir"], plane["y_dir"]
    normal, walls = geometry.normalize(geometry.cross(x, y)), []
    for i in ids:
        ends = [[o + u * a + v * b for o, a, b in zip(plane["origin"], x, y)]
                for u, v in (known[i]["start"], known[i]["end"])]
        way = geometry.normalize(_sub(ends[1], ends[0]))
        walls.append(dict(group=group, id=i, line=known[i], ends=ends, way=way, normal=normal,
                          across=geometry.cross(way, normal) if upright else normal))
    return walls


def _face(face):
    if type_name(face.geometry) != "Plane":
        raise Unsupported("one of its walls has a curved face, so its volume can't be worked out")
    ok, out = face.evaluator.getNormalAtPoint(face.pointOnFace)
    if not ok:
        raise Unsupported("the normal of a face can't be read")
    return dict(face=face, out=geometry.normalize(units.vector3(out)), at=units.point3_mm(face.pointOnFace),
                area=float(face.area) * units.CM2_TO_MM2, points=[units.point3_mm(v.geometry) for v in items(face.vertices)])


def _find_sides(walls, faces, thickness):
    """Give each wall its two sides, and say where they lie from its line. Returns the other faces."""
    taken = []
    for wall in walls:
        fits = []
        for low, high in ((-thickness / 2, thickness / 2), (0.0, thickness), (-thickness, 0.0)):
            sides = [[face for face in faces if geometry.dot(face["out"], wall["across"]) * sign > 1 - 1e-9
                      and abs(geometry.dot(_sub(face["at"], wall["ends"][0]), wall["across"]) - place) <= _NEAR]
                     for sign, place in ((-1, low), (1, high))]
            if all(sides):
                fits.append((low, high, sides))
        if len(fits) != 1:
            raise Unsupported("the two sides of one of its walls can't be told from its faces")
        wall["low"], wall["high"], wall["sides"] = fits[0]
        taken += [face for side in wall["sides"] for face in side]
    if len({id(face) for face in taken}) != len(taken):
        raise Unsupported("one face is the side of two of its walls")
    return [face for face in faces if not any(face is other for other in taken)]


def _meetings(walls):
    """(wall, wall, the edges between their sides as (side, side, length)) for each pair that meets."""
    for a, b in itertools.combinations(walls, 2):
        edges = []
        along = geometry.cross(a["across"], b["across"])
        for i, j in itertools.product((0, 1), repeat=2):
            for one in a["sides"][i]:
                for edge in items(one["face"].edges):
                    beside = items(edge.faces)
                    if not any(_same_entity(face, two["face"]) for face in beside for two in b["sides"][j]):
                        continue
                    ends = [units.point3_mm(v.geometry) for v in (edge.startVertex, edge.endVertex)]
                    length = math.dist(*ends)
                    if type_name(edge.geometry) != "Line3D" or not length > _NEAR:
                        raise Unsupported("two of its walls meet in an edge that isn't straight")
                    edges.append((i, j, length))
        if edges:
            if max(e[2] for e in edges) - min(e[2] for e in edges) > _NEAR:
                raise Unsupported("two of its walls meet in edges of different lengths, so the piece that both "
                                  "have can't be worked out")
            yield a, b, edges, math.sqrt(geometry.dot(along, along))


def _join(walls, thickness, kind):
    """What the walls hold together, and which sketch's wall ends at which other one's."""
    areas = {id(wall): [sum(face["area"] for face in side) for side in wall["sides"]] for wall in walls}
    corners, after, twice, crossed = set(), set(), 0.0, False
    for a, b, edges, sine in _meetings(walls):
        strip = thickness / sine * edges[0][2]
        pairs = {(i, j) for i, j, _length in edges}
        apart = a["group"] != b["group"]
        if len(edges) == 4 and len(pairs) == 4:
            for wall in (a, b):
                areas[id(wall)] = [area + strip for area in areas[id(wall)]]
            twice += strip * thickness
            crossed = crossed or apart
        elif len(edges) == 2 and len(pairs) == 2 and len({i for i, _j in pairs}) == 1:
            areas[id(a)][edges[0][0]] += strip  # b ends at this side of a
            after.add((b["group"], a["group"]))
        elif len(edges) == 2 and len(pairs) == 2 and len({j for _i, j in pairs}) == 1:
            areas[id(b)][edges[0][1]] += strip
            after.add((a["group"], b["group"]))
        elif len(edges) == 2 and len(pairs) == 2 and not apart and kind == "rib":
            corners.update((id(a), id(b)))
        else:
            raise Unsupported("two of its walls meet in a corner that SolidCraft makes in another way")
    for wall in walls:
        one, other = areas[id(wall)]
        if id(wall) not in corners and abs(one - other) > _AREA * max(one, other):
            raise Unsupported("the two sides of one of its walls have different areas, so its volume can't be worked out")
    held = sum(sum(areas[id(wall)]) / 2 * thickness for wall in walls) - twice
    return held, {pair for pair in after if pair[0] != pair[1]}, crossed


def _growth(wall, others):
    """The way the wall grows: away from the free face that its line lies in."""
    tops = [face["out"] for face in others if abs(geometry.dot(face["out"], wall["across"])) < 1e-6
            and all(abs(geometry.dot(_sub(end, face["at"]), face["out"])) <= _NEAR for end in wall["ends"])]
    if not tops or not all(geometry.close(out, tops[0], 1e-7) for out in tops):
        raise Unsupported("no single face of a wall holds its line, so it isn't known which way it grows")
    return [-v for v in tops[0]]


def _depth(walls, others):
    """The distance that the walls go when Fusion ended them before the next face, else None."""
    found = []
    for face in others:
        mine = [wall for wall in walls if abs(geometry.dot(face["out"], wall["across"])) < 1e-6
                and geometry.dot(face["out"], wall["grows"]) > 1e-6
                and all(wall["low"] - _NEAR <= geometry.dot(_sub(p, wall["ends"][0]), wall["across"]) <= wall["high"] + _NEAR
                        for p in face["points"])]
        if not mine:
            if any(geometry.dot(face["out"], wall["grows"]) > 1e-6 and abs(geometry.dot(face["out"], wall["way"])) < 1e-6
                   for wall in walls):
                raise Unsupported("a free end of its walls can't be told apart, so their depth isn't known")
            continue
        for wall in mine:
            if geometry.dot(face["out"], wall["grows"]) < 1 - 1e-9:
                raise Unsupported("a wall has a slanted free end")
            found.append(geometry.dot(_sub(face["at"], wall["ends"][0]), wall["grows"]))
    if found and (max(found) - min(found) > _NEAR or not min(found) > 0):
        raise Unsupported("its walls have free ends at different depths")
    return found[0] if found else None


def _check_side(wall, bodies, depth, thickness):
    """SolidCraft grows a wall to the side where more of its line faces a body. That is Fusion's side
    when a part of the line has nothing behind it, and, for a wall with a free end, a body ahead."""
    import adsk.core
    boxes = [(units.point3_mm(b.boundingBox.minPoint), units.point3_mm(b.boundingBox.maxPoint)) for b in bodies]
    far = math.dist([min(b[0][i] for b in boxes) for i in range(3)], [max(b[1][i] for b in boxes) for i in range(3)])
    step = max(min(thickness / 2, far / 100), far / 400)

    def body_on(start, way, first):
        for n in range(int((far - first) / step) + 1):
            spot = adsk.core.Point3D.create(*((p + (first + (n + .5) * step) * w) / units.CM_TO_MM for p, w in zip(start, way)))
            if any(int(body.pointContainment(spot)) == 0 for body in bodies):  # PointContainment: 0 is inside
                return True
        return False

    # Along the middle of the wall, wherever Fusion put its thickness.
    aside = [(wall["low"] + wall["high"]) / 2 * v for v in wall["across"]]
    starts = [[a + (b - a) * share + off for a, b, off in zip(*wall["ends"], aside)] for share in (.27, .5, .77)]
    behind = [body_on(start, [-v for v in wall["grows"]], 0.0) for start in starts]
    if all(behind):
        raise Unsupported("there is material on both sides of its line, so SolidCraft could grow it the other way")
    if depth is not None and (any(behind) or not any(body_on(start, wall["grows"], depth) for start in starts)):
        raise Unsupported("a wall that goes a distance has no body ahead of its line, so SolidCraft could grow it "
                          "the other way")


def _stretch(wall, walls):
    """How far each end of the wall goes past its line, 0 where it doesn't."""
    out = []
    for end, sign in zip(wall["ends"], (-1, 1)):
        if any(other is not wall and other["group"] == wall["group"] and math.dist(end, tip) <= _NEAR
               for other in walls for tip in other["ends"]):
            out.append(0.0)
            continue
        past = [max(sign * geometry.dot(_sub(p, end), wall["way"]) for face in side for p in face["points"])
                for side in wall["sides"]]
        if max(past) <= _NEAR:
            out.append(0.0)
        elif abs(past[0] - past[1]) > _NEAR:
            raise Unsupported("an end of a wall stretches to a face that isn't square to it")
        else:
            out.append(max(past))
    return out


def _in_order(groups, after):
    """The sketches in their order, but each behind the ones whose walls its own end at."""
    left, order = list(range(groups)), []
    while left:
        ready = [g for g in left if not any((g, other) in after for other in left)]
        if not ready:
            raise Unsupported("its walls end at each other in a circle")
        order.append(ready[0])
        left.remove(ready[0])
    return order


def _plan(feature, entry, check, ctx):
    """(index of the sketch, the step's own fields, how the sketch moves, its longer lines) of each step."""
    thickness, upright = entry["thickness_mm"], entry["direction"] == "normal"
    walls = [wall for g, ((_sid, ids), row) in enumerate(zip(check["groups"], check["rows"]))
             for wall in _lines(g, row, ids, upright)]
    for a, b in itertools.combinations(walls, 2):
        if (abs(geometry.dot(a["across"], b["across"])) > 1 - 1e-9
                and abs(geometry.dot(_sub(b["ends"][0], a["ends"][0]), a["across"])) <= thickness + _NEAR):
            raise Unsupported("two of its walls lie in one plane or side by side, so their faces can't be told apart")
    others = _find_sides(walls, [_face(face) for face in items(_required(feature, "faces"))], thickness)
    held, after, crossed = _join(walls, thickness, entry["kind"])
    grown = _volume(feature, ctx) - check["volume"]
    if abs(grown - held) > _VOLUME * held:
        raise Unsupported(f"its walls hold {held:.6g} mm3 by their sides, and the bodies grew by {grown:.6g} mm3")
    for wall in walls:
        wall["grows"] = _growth(wall, others)
        wall["past"] = _stretch(wall, walls)
    depth, bodies = _depth(walls, others), part_bodies(feature, ctx)
    for wall in walls:
        _check_side(wall, bodies, depth, thickness)
    plan = []
    for group in _in_order(len(check["groups"]), after):
        mine = [wall for wall in walls if wall["group"] == group]
        moves = [[(wall["low"] + wall["high"]) / 2 * v for v in wall["across"]] for wall in mine]
        if any(not geometry.close(move, moves[0], 1e-9) for move in moves):
            raise Unsupported("the thickness is on one side of lines that run in different directions, and "
                              "SolidCraft puts it on both sides")
        longer = {}
        for wall in mine if upright else ():
            line, (first, last) = wall["line"], wall["past"]
            way = geometry.normalize(_sub(line["end"], line["start"]))
            if first or last:
                longer[wall["id"]] = dict(start=[p - first * w for p, w in zip(line["start"], way)],
                                          end=[p + last * w for p, w in zip(line["end"], way)])
        extend = entry["extend"] or (not upright and any(any(wall["past"]) for wall in mine))
        if crossed and not upright and not extend:
            raise Unsupported("its walls cross and don't stretch to the body; SolidCraft slants the foot of such a "
                              "wall where it meets another one")
        fields = dict(symmetric=False, flip=False, extend=extend)
        if depth is not None:
            fields["depth_mm"] = depth
        plan.append((group, fields, moves[0] if any(moves[0]) else None, longer))
    return plan
