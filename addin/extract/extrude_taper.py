"""Tapers that SolidCraft takes only in another form than Fusion states them.

Two cases: a taper on a through-all, and a taper on a two-sided extrude that lies on one side of its
sketch, because one of its distances is negative or 0. SolidCraft drafts each side from the plane where
the extrude starts, and refuses two sides that end on one side of it. So such an extrude is written with
one side, from the outline that its walls have where it starts.

An outline of lines and arcs grows by distance times tan(taper): a line moves over in parallel, an arc
changes its radius, and corners stay where the moved curves meet. Which of the stated tapers Fusion gave
to which side, and from which plane, isn't assumed: points on the side faces of the finished extrude have
to lie on the outline of exactly one of the possibilities. An outline with a spline is refused.
"""

import copy
import math

from . import geometry, units
from .common import items, native, type_name
from .features import Unsupported, _MovedProfile, _profile_frame

LEAD = "extrude with a taper: "
_JOIN = 1e-4  # mm between two curve ends that are one corner
_SMOOTH = 1e-5  # sine of the angle between two curves that run on smoothly
_ON_WALL = 1e-3  # mm that a point of a side face may lie off the outline
_SAME = 1e-4  # mm between two outlines that are one
_LEVEL = 1e-6  # mm
_STEPS = 16  # a corner is followed in this many steps, so that it can't jump to another meeting point

# A loop is a list of pieces with the material on their left. A piece is a line {"a", "b"}, an arc
# {"a", "b", "center", "radius", "turn"} (turn 1 is counterclockwise), or a whole circle without "a".


def _sweep(piece, end=None):
    """The angle in radians that an arc covers from its start to `end`, always positive."""
    end = piece["b"] if end is None else end
    return abs(math.radians(geometry.arc_sweep_deg(piece["center"], piece["a"], end, piece["turn"])))


def _tangent(piece, point):
    if "center" not in piece:
        dx, dy = piece["b"][0] - piece["a"][0], piece["b"][1] - piece["a"][1]
    else:
        dx = -(point[1] - piece["center"][1]) * piece["turn"]
        dy = (point[0] - piece["center"][0]) * piece["turn"]
    size = math.hypot(dx, dy)
    if size < 1e-12:
        raise Unsupported(LEAD + "a curve of its profile has no direction")
    return dx / size, dy / size


def _turned_round(piece):
    back = {**piece, "a": piece["b"], "b": piece["a"]}
    if "turn" in piece:
        back["turn"] = -piece["turn"]
    return back


def _area(loop):
    """The area a loop encloses in mm2, positive when it runs counterclockwise."""
    if "a" not in loop[0]:
        return math.pi * loop[0]["radius"] ** 2
    total = 0.0
    for piece in loop:
        (ax, ay), (bx, by) = piece["a"], piece["b"]
        total += (ax * by - bx * ay) / 2
        if "center" in piece:
            sweep = _sweep(piece)
            total += piece["turn"] * piece["radius"] ** 2 * (sweep - math.sin(sweep)) / 2
    return total


def _loop(pieces, outer):
    """The pieces in the order and direction they are run through, with the material on the left."""
    if len(pieces) == 1 and "a" not in pieces[0]:
        return pieces
    if any("a" not in piece for piece in pieces):
        raise Unsupported(LEAD + "an outline of its profile has a circle and other curves")
    order, left = [pieces[0]], list(pieces[1:])
    while left:
        at = order[-1]["b"]
        near = [(n, end) for n, piece in enumerate(left) for end in ("a", "b")
                if math.dist(piece[end], at) <= _JOIN]
        if len(near) != 1:
            raise Unsupported(LEAD + "the curves of its profile don't form one simple outline")
        piece = left.pop(near[0][0])
        order.append(piece if near[0][1] == "a" else _turned_round(piece))
    if math.dist(order[-1]["b"], order[0]["a"]) > _JOIN:
        raise Unsupported(LEAD + "an outline of its profile doesn't close")
    if (_area(order) > 0) != outer:
        order = [_turned_round(piece) for piece in reversed(order)]
    return order


def _piece(curve):
    """A piece of a region's outline, from the geometry Fusion gives in the sketch's axes."""
    kind = type_name(curve)
    if kind == "Line3D":
        return {"a": units.point2_mm(curve.startPoint), "b": units.point2_mm(curve.endPoint)}
    if kind not in ("Arc3D", "Circle3D"):
        raise Unsupported(LEAD + f"its profile has a {kind or 'curve of an unknown kind'}, and only an outline "
                          "of lines and arcs can be moved over exactly")
    round_ = {"center": units.point2_mm(curve.center), "radius": units.cm_to_mm(curve.radius)}
    if kind == "Circle3D":
        return round_
    return {**round_, "a": units.point2_mm(curve.startPoint), "b": units.point2_mm(curve.endPoint),
            "turn": 1 if curve.normal.z >= 0 else -1}


def _row_piece(row, eid):
    """The same from the sketch row that a model face was written as."""
    for line in row["lines"]:
        if line["id"] == eid:
            return {"a": list(line["start"]), "b": list(line["end"])}
    for arc in row["arcs"]:
        if arc["id"] == eid:
            return {"center": list(arc["center"]), "radius": arc["radius_mm"], "a": list(arc["start"]),
                    "b": list(arc["end"]), "turn": 1 if arc["sweep_deg"] >= 0 else -1}
    for circle in row["circles"]:
        if circle["id"] == eid:
            return {"center": list(circle["center"]), "radius": circle["radius_mm"]}
    raise Unsupported(LEAD + "a curve of its profile isn't a line or an arc")


def region_of(profile, face_row, ref):
    """[(whether it is the outer one, loop)] of one profile, in mm in the axes of its sketch."""
    found = []
    if face_row is not None:
        for loop in ref["loops"]:
            found.append((loop["outer"], [_row_piece(face_row, eid) for eid in loop["curves"]]))
    else:
        for loop in items(profile.profileLoops):
            found.append((bool(loop.isOuter), [_piece(piece.geometry) for piece in items(loop.profileCurves)]))
    region = []
    for outer, pieces in found:
        pieces = [p for p in pieces if "a" not in p or "center" in p or math.dist(p["a"], p["b"]) > _JOIN]
        if not pieces:
            raise Unsupported(LEAD + "an outline of its profile has no curves")
        region.append((outer, _loop(pieces, outer)))
    if [outer for outer, _loop_ in region].count(True) != 1:
        raise Unsupported(LEAD + "its profile doesn't have one outer outline")
    return region


def _carrier(piece, grow):
    """The whole line or circle that a piece lies on after the material grew by `grow` mm."""
    if "center" in piece:
        return "circle", piece["center"], piece["radius"] + piece["turn"] * grow
    tx, ty = _tangent(piece, None)
    return "line", (piece["a"][0] + grow * ty, piece["a"][1] - grow * tx), (tx, ty)


def _meeting_points(one, other):
    if one[0] == "circle" and other[0] == "line":
        one, other = other, one
    if one[0] == "line":
        (px, py), (dx, dy) = one[1], one[2]
        if other[0] == "line":
            (qx, qy), (ex, ey) = other[1], other[2]
            t = ((qx - px) * ey - (qy - py) * ex) / (dx * ey - dy * ex)
            return [(px + t * dx, py + t * dy)]
        (cx, cy), radius = other[1], other[2]
        middle = (cx - px) * dx + (cy - py) * dy
        half = radius ** 2 - (px + middle * dx - cx) ** 2 - (py + middle * dy - cy) ** 2
        if half < 0 or radius <= 0:
            return []
        return [(px + (middle + s * math.sqrt(half)) * dx, py + (middle + s * math.sqrt(half)) * dy)
                for s in (1, -1)]
    (ax, ay), r = one[1], one[2]
    (bx, by), s = other[1], other[2]
    apart = math.hypot(bx - ax, by - ay)
    if apart < 1e-9 or r <= 0 or s <= 0:
        return []
    along = (apart ** 2 + r ** 2 - s ** 2) / (2 * apart)
    half = r ** 2 - along ** 2
    if half < 0:
        return []
    ux, uy = (bx - ax) / apart, (by - ay) / apart
    return [(ax + along * ux - k * math.sqrt(half) * uy, ay + along * uy + k * math.sqrt(half) * ux)
            for k in (1, -1)]


def _corner(piece, following, grow):
    """Where the corner between two pieces is after the material grew by `grow` mm."""
    at = piece["b"]
    (tx, ty), (ux, uy) = _tangent(piece, at), _tangent(following, following["a"])
    if abs(tx * uy - ty * ux) < _SMOOTH:
        if tx * ux + ty * uy < 0:
            raise Unsupported(LEAD + "its profile has a corner that turns straight back")
        return [at[0] + grow * ty, at[1] - grow * tx]
    for step in range(1, _STEPS + 1):
        near = _meeting_points(_carrier(piece, grow * step / _STEPS), _carrier(following, grow * step / _STEPS))
        if not near:
            raise Unsupported(LEAD + "two curves of its profile no longer meet where it starts or ends")
        at = min(near, key=lambda point: math.dist(point, at))
    return list(at)


def _grown_loop(loop, outer, grow):
    if "a" not in loop[0]:
        radius = loop[0]["radius"] + (grow if outer else -grow)
        if radius <= _JOIN:
            raise Unsupported(LEAD + "it closes a circle of its profile")
        return [{**loop[0], "radius": radius}]
    corners = [_corner(piece, loop[(n + 1) % len(loop)], grow) for n, piece in enumerate(loop)]
    grown = []
    for n, piece in enumerate(loop):
        moved = {**piece, "a": corners[n - 1], "b": corners[n]}
        kept = math.dist(moved["a"], moved["b"]) > _JOIN
        if "center" in piece:
            moved["radius"] = piece["radius"] + piece["turn"] * grow
            kept = moved["radius"] > _JOIN and kept and abs(_sweep(moved) - _sweep(piece)) < math.pi
        elif kept:
            kept = sum(a * b for a, b in zip(_tangent(piece, None), _tangent(moved, None))) > 0
        if not kept:
            raise Unsupported(LEAD + "it closes a side of its profile")
        grown.append(moved)
    if (_area(grown) > 0) != outer:
        raise Unsupported(LEAD + "it closes its profile")
    return grown


def grown(region, grow):
    """The region after its material grew by `grow` mm on every side (shrank, when negative)."""
    if abs(grow) <= 1e-12:
        return region
    return [(outer, _grown_loop(loop, outer, grow)) for outer, loop in region]


def area(region):
    """The area of a region in mm2."""
    return sum(abs(_area(loop)) * (1 if outer else -1) for outer, loop in region)


def _stroke(loop):
    points = []
    for piece in loop:
        if "center" not in piece:
            points.append(piece["a"])
            continue
        whole = "a" not in piece
        (cx, cy), radius = piece["center"], piece["radius"]
        start = 0.0 if whole else math.atan2(piece["a"][1] - cy, piece["a"][0] - cx)
        sweep = 2 * math.pi if whole else piece["turn"] * _sweep(piece)
        count = max(4, math.ceil(abs(sweep) / math.radians(5)))
        points += [(cx + radius * math.cos(start + sweep * k / count),
                    cy + radius * math.sin(start + sweep * k / count)) for k in range(count)]
    return points


def _check_simple(region):
    """Refuse an outline whose curves cross each other: a narrow place closed or two loops met."""
    segments = []
    for _outer, loop in region:
        points = _stroke(loop)
        segments += list(zip(points, points[1:] + points[:1]))

    def side(a, b, p):
        return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    segments.sort(key=lambda segment: min(segment[0][0], segment[1][0]))
    for n, (a, b) in enumerate(segments):
        for c, d in segments[n + 1:]:
            if min(c[0], d[0]) > max(a[0], b[0]):
                break
            if max(a[1], b[1]) < min(c[1], d[1]) or max(c[1], d[1]) < min(a[1], b[1]):
                continue
            if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
                raise Unsupported(LEAD + "its outline crosses itself where it starts or ends")


def _off(region, point):
    """How far a point lies from the outline of a region, in mm."""
    nearest = math.inf
    for _outer, loop in region:
        for piece in loop:
            if "center" in piece:
                away = abs(math.dist(point, piece["center"]) - piece["radius"])
                if "a" in piece and _sweep(piece, point) > _sweep(piece):
                    away = min(math.dist(point, piece["a"]), math.dist(point, piece["b"]))
            else:
                (ax, ay), (bx, by) = piece["a"], piece["b"]
                dx, dy = bx - ax, by - ay
                t = ((point[0] - ax) * dx + (point[1] - ay) * dy) / (dx * dx + dy * dy)
                t = max(0.0, min(1.0, t))
                away = math.hypot(point[0] - ax - t * dx, point[1] - ay - t * dy)
            nearest = min(nearest, away)
    return nearest


def before(profiles, face_row, refs, start_offset, tapers, bare=()):
    """What `settle` needs, read with the marker just before the extrude.

    `tapers` are the stated ones in degrees. `bare` are the ways (1 along the sketch's normal, -1
    against it) in which the bodies of a cut don't reach at all."""
    if any(isinstance(profile, _MovedProfile) for profile in profiles):
        raise Unsupported(LEAD + "its sketch is in another component, so its side faces can't be compared")
    try:
        regions = [region_of(profile, face_row, ref) for profile, ref in zip(profiles, refs)]
        origin, x, y, normal = _profile_frame(profiles[0])
        frame = (units.point3_mm(origin), units.vector3(x), units.vector3(y),
                 geometry.normalize(units.vector3(normal)))
    except (AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
        raise Unsupported(LEAD + "the curves of its profile can't be read") from None
    return {"regions": regions, "frame": frame, "start": start_offset, "bare": tuple(bare),
            "tapers": [t for t in dict.fromkeys(tapers) if t is not None]}


def _wall_points(feature, proof):
    """[(x, y, height above the drafting plane)] in mm of points on the side faces of the extrude."""
    from .object_end import _of_the_step
    origin, x, y, normal = proof["frame"]
    found = []
    for face in items(feature.sideFaces):
        face = native(face)
        if not _of_the_step(face, feature):
            raise Unsupported(LEAD + "it has side faces on a body of another component")
        for point in [face.pointOnFace, *(vertex.geometry for vertex in items(getattr(face, "vertices", None)))]:
            away = [a - b for a, b in zip(units.point3_mm(point), origin)]
            found.append((geometry.dot(away, x), geometry.dot(away, y),
                          geometry.dot(away, normal) - proof["start"]))
    return found


def _between(extent, start):
    """The heights between which an extent runs, from the plane its side is drafted from."""
    if extent["type"] == "two_sides":
        return start - extent["distance2_mm"], start + extent["distance_mm"]
    length = extent["distance_mm"]
    return {"positive": (start, start + length), "negative": (start - length, start),
            "symmetric": (start - length / 2, start + length / 2)}[extent["direction"]]


def _side(proof, points, near, far):
    """(taper in degrees away from the sketch, growth of the outline at `near`) of the side between two
    distances from the drafting plane, which the points on its walls prove."""
    fits = []
    stated = [*proof["tapers"], *(-t for t in proof["tapers"]), 0.0]
    for base in dict.fromkeys((0.0, near, far) if near > _LEVEL else (0.0,)):
        for taper in dict.fromkeys(stated):
            slope, outlines = math.tan(math.radians(taper)), {}
            at_ends = ((near - base) * slope, (far - base) * slope)
            if any(abs(a - b) <= _SAME and abs(c - d) <= _SAME for _t, (a, c) in fits for b, d in [at_ends]):
                continue
            try:
                for u, v, height in points:
                    grow = round((height - base) * slope, 7)
                    if grow not in outlines:
                        outlines[grow] = [grown(region, grow) for region in proof["regions"]]
                    if min(_off(region, (u, v)) for region in outlines[grow]) > _ON_WALL:
                        break
                else:
                    fits.append((taper, at_ends))
            except Unsupported:
                continue  # with this taper the outline closes before a wall that is there
    if len(fits) != 1:
        raise Unsupported(LEAD + ("its side faces don't lie where any of its tapers puts them" if not fits else
                                  "its side faces don't show how it is drafted"))
    taper, (grow, end) = fits[0]
    for amount in (grow, end):
        for region in proof["regions"]:
            _check_simple(grown(region, amount))
    return taper, grow


def _section(tid, name, region, plane):
    """(a sketch row with this outline, its region)."""
    row = {"kind": "sketch", "id": tid + "_section", "name": f"{name} start outline", "suppressed": False,
           "visible": False, "plane": copy.deepcopy(plane), "lines": [], "arcs": [], "circles": [], "points": []}
    loops, count = [], 0
    for outer, loop in region:
        curves = []
        for piece in loop:
            count += 1
            eid = f"e{count}"
            curves.append(eid)
            if "center" not in piece:
                row["lines"].append({"id": eid, "start": list(piece["a"]), "end": list(piece["b"]),
                                     "construction": False})
                continue
            round_ = {"id": eid, "center": list(piece["center"]), "radius_mm": piece["radius"],
                      "construction": False}
            if "a" in piece:
                row["arcs"].append({**round_, "start": list(piece["a"]), "end": list(piece["b"]),
                                    "sweep_deg": piece["turn"] * math.degrees(_sweep(piece))})
            else:
                row["circles"].append(round_)
        loops.append({"outer": outer, "curves": curves})
    return row, [{"loops": loops}]


def settle(feature, entry, proof, plane):
    """Give the entry the tapers that the finished extrude has. Returns the sketch row to add when the
    extrude starts away from its profile, else None. `plane` is the plane of its sketch row."""
    try:
        points = _wall_points(feature, proof)
        if not points:
            raise Unsupported(LEAD + "it has no side faces that show how it is drafted")
        if entry["extent"]["type"] not in ("two_sides", "distance"):
            raise Unsupported(LEAD + "it doesn't end at a distance")
        low, high = _between(entry["extent"], entry["start_offset_mm"] - proof["start"])
        sides = {}
        for way, reach in ((1, high), (-1, -low)):
            if reach <= _LEVEL:
                continue
            near = max(0.0, low if way > 0 else -high)
            walls = [(u, v, way * z) for u, v, z in points if way * z > _LEVEL]
            if not walls and way in proof["bare"]:
                # Nothing of the bodies is there, so this side takes nothing away, whatever its taper.
                sides[way] = (near, reach, (0.0, 0.0))
                continue
            if not walls:
                raise Unsupported(LEAD + "one of its sides has no side faces that show how it is drafted")
            sides[way] = (near, reach, _side(proof, walls, near, reach))
        if any(not low - _ON_WALL <= z <= high + _ON_WALL for _u, _v, z in points):
            raise Unsupported(LEAD + "it has side faces outside of its two ends")
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
        raise Unsupported(LEAD + "its side faces can't be read") from None
    if len(sides) == 2:
        (_near, up, (taper, _grow)), (_near2, down, (taper2, _grow2)) = sides[1], sides[-1]
        entry.update(extent=geometry.extrude_extent("two_sides", up, down), taper_deg=taper, taper2_deg=taper2,
                     start_offset_mm=proof["start"])
        return None
    (way, (near, far, (taper, grow))), = sides.items()
    entry.pop("taper2_deg", None)
    entry.update(extent=geometry.extrude_extent("one_side", way * (far - near)), taper_deg=taper,
                 start_offset_mm=proof["start"] + way * near)
    if abs(grow) <= _SAME:
        return None
    if len(proof["regions"]) != 1:
        raise Unsupported(LEAD + "it starts away from its sketch, and it has more than one region")
    row, entry["profiles"] = _section(entry["id"], entry["name"], grown(proof["regions"][0], grow), plane)
    entry["sketch"] = row["id"]
    return row
