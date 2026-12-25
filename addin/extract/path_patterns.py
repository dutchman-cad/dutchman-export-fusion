"""Reads a Pattern on Path whose path is curved, has several pieces, or both.

The places of the copies are worked out from the length along the path, and then compared with the
instances that Fusion shows just after the step. Nothing is written that they don't prove.

A path of lines, arcs, and circles in one exported sketch is written as SolidCraft's own Pattern on
Path (`solid.pattern.path`). SolidCraft measures from the end of the path that `flip` picks, puts
the original at `start`, and turns the copies about the normal of the sketch when `orientation` is
`path`. It follows a spline or an ellipse along straight lines within 0.01 mm, so for these, and for
a path of model edges, each copy is written as a move or a turn of its own, which is exact. So are
the copies that are left when some are suppressed, because that pattern can't skip any.

Lengths are in cm here, like Fusion's API, until a row is written.
"""

import math

from . import features, formulas, geometry, units
from .common import component_key, curve_weights, items, native, param_value, type_name
from .features import Unsupported
from .path_curves import Arc, Chain, Line, Nurbs, chain, placement
from .region import JOIN_MM

_MEET = 1e-5  # cm between the ends of two pieces of a path that meet
_SKETCH_MEET = 1e-7  # cm; SolidCraft joins the curves of a path within 1e-5 mm


def _refuse(why):
    raise Unsupported("PathPatternFeature " + why)


def extract(feature, tid, name, suppressed, ctx):
    path = items(getattr(feature, "path", None))
    if not path:
        _refuse("path placement: Fusion lists no path")
    shapes = [_shape(piece) for piece in path]
    skips = features._suppressed_count(feature)
    if len(path) == 1 and type_name(shapes[0]) == "Line3D" and not skips:
        return features.extract_path_pattern(feature, tid, name, suppressed, ctx)

    mode = getattr(feature, "patternDistanceType", None)
    if mode not in (features._PATTERN_EXTENT, features._PATTERN_SPACING):
        _refuse("patternDistanceType")
    distance = param_value(getattr(feature, "distance", None))
    if distance is None or not math.isfinite(distance) or not distance:
        _refuse("distance: missing, zero, or non-finite")
    count = features._pattern_count(feature.quantity)
    if count == 1:
        _refuse("quantity: a single instance makes no copy")
    params = {**features._pattern_selection(feature, ctx, allow_suppressed=True), "name": name}
    along = getattr(feature, "isOrientationAlongPath", None)
    if not isinstance(along, bool):
        _refuse("orientation: Fusion doesn't say whether the copies turn with the path")

    chains = []  # (chain, the exported sketch and the curves in it, or None)
    sketched = _sketch_chain(feature, path, ctx, suppressed)
    if sketched:
        chains.append(sketched)
    try:
        chains.append((_read_chain(feature, path, shapes, ctx, suppressed), None))
    except Unsupported:
        if not chains:
            raise
    symmetric = bool(getattr(feature, "isSymmetric", False))
    ways, why = [], "the copies would run past the end of the path"
    for one, source in chains:
        normal = one.normal() if along else None
        if along and normal is None:
            why = ("the path isn't flat, and how Fusion turns copies along such a path isn't known, "
                   "so they can't be compared")
            continue
        for way in _ways(one, _starts(feature, one), abs(distance), mode, count, symmetric):
            if along and any(one.on_corner(s) for s in (way["start"], *way["ahead"], *way["behind"])):
                why = "a copy stands on a corner of the path, so the direction it turns to isn't stated"
                continue
            places = [placement(one, float(way["start"]), s, normal)
                      for s in (way["start"], *way["ahead"], *way["behind"])]
            ways.append({**way, "along": along, "chain": one, "source": source, "places": places})
    check = {"settle": settle, "needs_proof": True, "ways": ways, "why": why, "along": along, "ctx": ctx, "skips": skips,
             # Fusion's own values. An extent leaves the step to the number of copies, so only a
             # spacing lets that number follow its formula alone.
             "distance": distance, "count": count, "start": _stated_start(feature),
             "follows": mode == features._PATTERN_SPACING and not symmetric and not skips,
             "what": "PathPatternFeature " + ("symmetric " if symmetric else "") + "placement",
             "seed": features._seed_faces(feature),
             "faces_before": None if getattr(ctx, "read_only", False) else features._part_faces(feature)}
    return {"id": tid, "name": name, "kind": "path_pattern", "suppressed": suppressed,
            "parameters": params, "_pattern": check}


def _shape(piece):
    """The geometry of one piece of the path in its component's space, or None."""
    curve = native(getattr(piece, "entity", None))
    try:
        # A sketch curve's `geometry` is in the sketch's own axes.
        return getattr(curve, "geometry" if type_name(curve) == "BRepEdge" else "worldGeometry", None)
    except RuntimeError:
        return None


def _stated_start(feature):
    """Where the pattern starts, as a part of the path's length."""
    try:
        part = param_value(getattr(feature, "startPoint", None))
    except RuntimeError:
        part = None
    if part is None:
        _refuse("startPoint: Fusion doesn't give where on the path the pattern starts")
    if not 0 <= part <= 1:
        _refuse(f"startPoint: {part:g} isn't a part of the path's length from 0 to 1")
    return part


def _starts(feature, path):
    """Where the original can stand. Fusion states a part of the length, but not from which end of
    the pieces as they are chained here, so both are tried."""
    part = _stated_start(feature)
    return list(dict.fromkeys([part * path.length, (1 - part) * path.length]))


def distances(distance, start, mode, symmetric):
    """The lengths the pattern's distance can stand for: itself first. Fusion measures it from the
    beginning of the path, so for an original at `start` the copies share what lies between the two.
    A symmetric extent has that much on each side."""
    left = abs(distance - float(start))
    if not start or left <= 1e-9:
        return [distance]
    whole = 2 * left if symmetric and mode == features._PATTERN_EXTENT else left
    return [distance, formulas.unstated(whole)]


def _ways(path, starts, distance, mode, count, symmetric):
    """The ways the copies can stand on the path: the step, which way it runs, and the stations of
    the copies ahead of the original and behind it."""
    more, fewer = count // 2, (count - 1) // 2
    lengths = distances(distance, starts[0], mode, symmetric)
    if mode == features._PATTERN_SPACING:
        steps = lengths
    else:
        # Fusion doesn't say whether one that goes around a closed path keeps a place for the
        # original, so the instances decide.
        steps = [length / (count - 1) for length in lengths]
        if symmetric:
            steps.append(distance / more)
        if path.closed and abs(distance - path.length) <= _MEET:
            # That holds only while the extent is as long as the path.
            steps.append(formulas.unstated(distance / count))
    sides = [(more, fewer), (fewer, more)] if symmetric else [(count - 1, 0)]
    found = []
    for start in starts:
        for sign in (1, -1):
            for step in dict.fromkeys(steps):
                for ahead, behind in dict.fromkeys(sides):
                    stations = [[path.station(float(start) + sign * side * i * float(step)) for i in range(1, n + 1)]
                                for side, n in ((1, ahead), (-1, behind))]
                    if all(s is not None for side in stations for s in side):
                        found.append({"start": start, "sign": sign, "step": step,
                                      "ahead": stations[0], "behind": stations[1]})
    return found


def _sketch_chain(feature, path, ctx, suppressed):
    """The path as SolidCraft follows it in an exported sketch of this part, with the sketch's id and
    its curves, or None when it isn't one of lines, arcs, and circles there."""
    sid, ids = None, []
    for piece in path:
        curve = native(getattr(piece, "entity", None))
        parent = getattr(curve, "parentSketch", None)
        found = ctx.resolve(ctx.sketch_ids, parent) if parent is not None else None
        eid = ctx.resolve(ctx.entity_ids, curve) if found is not None else None
        if eid is None or sid not in (None, found) or eid in ids:
            return None
        if features._reference(piece.entity, feature, ctx, "pattern path", suppressed):
            return None
        sid = found
        ids.append(eid)
    row = ctx.sketch_entries.get(sid)
    if row is None or row.get("suppressed") or sid in ctx.copied_sketches:
        return None
    owner, home = ctx.sketch_owners.get(sid), getattr(feature, "parentComponent", None)
    if owner is not None and home is not None and component_key(owner) != component_key(home):
        return None
    pieces = [_drawn(row, eid) for eid in ids]
    if any(piece is None or piece.length * units.CM_TO_MM < JOIN_MM for piece in pieces):
        return None
    drawn = chain(pieces, _SKETCH_MEET)
    return (drawn, (sid, ids)) if drawn else None


def _drawn(row, eid):
    """A curve of an exported sketch as SolidCraft holds it: an arc always runs counter-clockwise in
    the sketch, and a circle starts on the sketch's x axis. None for other curves."""
    plane = row["plane"]
    x, y = geometry.normalize(plane["x_dir"]), geometry.normalize(plane["y_dir"])
    normal = geometry.cross(x, y)

    def there(point):
        return [(o + point[0] * a + point[1] * b) / units.CM_TO_MM for o, a, b in zip(plane["origin"], x, y)]
    for line in row.get("lines", []):
        if line["id"] == eid:
            return Line(there(line["start"]), there(line["end"]))
    for arc in row.get("arcs", []):
        if arc["id"] == eid:
            sweep = math.radians(arc["sweep_deg"])
            drawn = Arc(there(arc["center"]), there(arc["start"]), normal, abs(sweep))
            if sweep > 0:
                return drawn
            end = Arc(drawn.center, drawn.start, geometry.negate(normal), abs(sweep)).at(drawn.length)[0]
            return Arc(drawn.center, end, normal, abs(sweep))
    for circle in row.get("circles", []):
        if circle["id"] == eid:
            (u, v), radius = circle["center"], circle["radius_mm"]
            return Arc(there((u, v)), there((u + radius, v)), normal, 2 * math.pi)
    return None


def _read_chain(feature, path, shapes, ctx, suppressed) -> Chain:
    """The path as Fusion gives it, in the space of the pattern's part."""
    pieces = []
    for number, (piece, shape) in enumerate(zip(path, shapes), 1):
        entity = getattr(piece, "entity", None)
        relative = features._reference(entity, feature, ctx, "pattern path", suppressed)

        def there(point, relative=relative):
            return units.vector3(features._xyz_there(relative, point) if relative else point)

        def way(vector, relative=relative):
            return units.vector3(features._way_there(relative, vector) if relative else vector)
        try:
            pieces.append(_read_piece(shape, there, way))
        except (AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
            pieces.append(None)
        if pieces[-1] is None:
            _refuse(f"path placement: the shape of curved path piece {number} can't be read "
                    f"({type_name(shape) or type_name(native(entity)) or 'nothing'})")
    joined = chain(pieces, _MEET)
    if joined is None:
        _refuse("path placement: its pieces don't meet end to end in the order that Fusion lists them")
    return joined


def _read_piece(shape, there, way):
    kind = type_name(shape)
    if kind == "Line3D":
        return Line(there(shape.startPoint), there(shape.endPoint))
    if kind in ("Arc3D", "Circle3D"):
        center, axis = there(shape.center), geometry.normalize(way(shape.normal))
        start, end = getattr(shape, "startPoint", None), getattr(shape, "endPoint", None)
        if start is None:
            ok, start, end = shape.evaluator.getEndPoints()
            if not ok:
                return None
        start = there(start)
        if kind == "Circle3D":
            return Arc(center, start, axis, 2 * math.pi)
        # A Fusion arc runs counter-clockwise about its own normal.
        out, last = ([p - c for p, c in zip(point, center)] for point in (start, there(end)))
        sweep = math.atan2(geometry.dot(geometry.cross(out, last), axis), geometry.dot(out, last)) % (2 * math.pi)
        return Arc(center, start, axis, sweep if sweep > 1e-12 else 2 * math.pi)
    nurbs = shape if kind == "NurbsCurve3D" else getattr(shape, "asNurbsCurve", None)
    if nurbs is None:
        return None
    points, degree, knots = [there(p) for p in items(nurbs.controlPoints)], int(nurbs.degree), list(nurbs.knots)
    if (degree < 1 or len(points) <= degree or len(knots) != len(points) + degree + 1 or knots != sorted(knots)
            or not all(map(math.isfinite, knots)) or not knots[degree] < knots[len(points)]):
        return None
    weights = curve_weights(nurbs) if nurbs.isRational else None
    if weights is not None and (len(weights) != len(points) or not all(w > 0 for w in weights)):
        return None
    return Nurbs(points, degree, knots, weights)


def settle(feature, entry, check):
    """Find the way that puts every copy where Fusion's instance of it is, read just after the step,
    and write it. Returns the further rows the pattern needs."""
    try:
        elements = items(getattr(feature, "patternElements", None))
        live = [e for e in elements if getattr(e, "isSuppressed", False) is not True]
    except (AttributeError, RuntimeError, TypeError):
        elements = live = []
    declared, hidden = check["skips"], len(elements) - len(live)
    if declared and hidden and declared != hidden:
        _refuse(f"suppressed elements: the pattern lists {declared} and its elements show {hidden}")
    skips = declared or hidden
    if skips:
        fits, shown = _fit_faces(feature, live, check, skips)
        fits = fits or _measured(feature, live, check, skips)
        if not fits:
            _refuse(f"suppressed elements: the faces after the step don't show exactly {skips} of the copies "
                    "missing and every other one in its place" + shown)
    else:
        fits, shown = (_fit_faces if check["along"] else _fit_transforms)(feature, elements, check)
        fits = fits or _measured(feature, elements, check)
    if not fits and not check["ways"]:
        _refuse("path placement: " + check["why"])
    if not fits:
        raise Unsupported(check["what"] + (
            ": the pattern's instances aren't where the length along the path puts them" + shown if shown else
            ": Fusion doesn't give the positions of the pattern's instances"))
    if not all(features._same_placements(way["places"], fits[0]["places"]) for way in fits[1:]):
        raise Unsupported(check["what"] + ": the copies' faces fit more than one way along the path, so it "
                          "can't be told")
    way, params = fits[0], entry["parameters"]
    copies = way["places"][1:]
    if not copies:
        _refuse("suppressed elements: every copy is suppressed, so the step makes nothing")
    names = (features._copy_names(feature, check["before"], params["bodies"], copies)
             if check.get("before") else None)
    rows = _path_rows(entry, way, names) if way["source"] else _single_rows(entry, copies, names)
    if way["source"] and check["follows"] and rows[0]["parameters"]["count"] == check["count"]:
        rows[0]["parameters"]["count"] = check["count"]
    else:
        formulas.fixed_count(check["count"], entry["name"], check["ctx"],
                             "this pattern along a path" if way["source"] else "a copy that is a step of its own")
    if not way["source"]:
        formulas.leave_out(rows[0], "distance", check["distance"])
        formulas.leave_out(rows[0], "startPoint", check["start"])
        why = "can't skip copies along a path" if skips else "has no exact pattern along this path"
        check["ctx"].warn(f"Info: {entry['name']}: SolidCraft {why}, so each copy ({len(copies)}) is a step of "
                          "its own")
    first, *others = rows
    entry.clear()
    entry.update(first)
    return others


def _fit_transforms(feature, elements, check):
    """The ways that agree with the instances, and what they show for a warning. Copies that keep
    their orientation are placed by the `transform` of their instances, or else by their faces."""
    try:
        placed = [[[float(e.transform.getCell(r, c)) for c in range(4)] for r in range(3)] for e in elements]
    except (AttributeError, RuntimeError, TypeError):
        placed = []
    if any(not features._is_seed(p) for p in placed):
        fits = [way for way in check["ways"] if features._same_placements(placed, way["places"])]
        expected = [(None, way["places"]) for way in check["ways"][:1]]
        return fits, features._placement_numbers(expected, placed)
    return _fit_faces(feature, elements, check)


def _fit_faces(feature, elements, check, skips=0):
    """As _fit_transforms, by the faces of the copies. The `transform` of a turned instance is a turn
    that isn't where the copy is, as for a circular pattern, so it never places one. With `skips`
    suppressed copies, the ways come back with only the places of the others."""
    seed, read = check["seed"], []
    if not seed:
        return [], ""
    try:
        read = [face for e in elements for face in features._pattern_faces(e.faces)]
    except (AttributeError, RuntimeError, TypeError):
        read = []
    after = None if check["faces_before"] is None else features._part_faces(feature)
    new = features._new_faces(after, check["faces_before"]) if after else []
    for found, part in ((read, False), (new, True)):
        fits = []
        for way in check["ways"] if found else ():
            missing = features._copies_missing(seed, found, way["places"], part)
            if missing is not None and len(missing) == skips:
                fits.append({**way, "source": None, "places": [
                    place for i, place in enumerate(way["places"]) if i not in missing]} if skips else way)
        if fits:
            return fits, ""
    read = read or new
    ways = check["ways"]
    return [], features._face_numbers(seed, ways[0]["places"], read) if read and ways else ""


def _measured(feature, elements, check, skips=0):
    """The copies where their instances' `transform` puts them, when the faces after the step stand
    exactly there too. Fusion turns a copy about the point of the path nearest to the original, which
    is seldom where the path's start is, so no pattern of SolidCraft's places it."""
    seed = check["seed"]
    if not seed or len(elements) != check["count"] - skips:
        return []
    try:
        places = [[[float(e.transform.getCell(r, c)) for c in range(4)] for r in range(3)] for e in elements]
    except (AttributeError, RuntimeError, TypeError):
        return []
    if not features._is_seed(places[0]) or not all(map(_rigid, places)):
        return []
    try:
        read = [face for e in elements for face in features._pattern_faces(e.faces)]
    except (AttributeError, RuntimeError, TypeError):
        read = []
    after = None if check["faces_before"] is None else features._part_faces(feature)
    new = features._new_faces(after, check["faces_before"]) if after else []
    if not any(found and features._copies_missing(seed, found, places, part) == []
               for found, part in ((read, False), (new, True))):
        return []
    return [{"source": None, "places": places}]


def _rigid(place):
    """Whether the rows turn and move, and neither mirror nor scale."""
    a, b, c = (row[:3] for row in place)
    return (all(abs(geometry.dot(u, v) - (u is v)) <= 1e-9 for u in (a, b, c) for v in (a, b, c))
            and geometry.dot(geometry.cross(a, b), c) > 0)


def _share(names, sources, total, first, count):
    """The names of `count` copies from number `first` on, source by source, out of those of `total`."""
    if names is None:
        return {}
    return {"body_names": [name for at in range(sources) for name in
                           names[at * total + first:at * total + first + count]]}


def _path_rows(entry, way, names):
    """The pattern as SolidCraft's own: one, or one each way from the original when it is symmetric."""
    sketch, curves = way["source"]
    params = {key: value for key, value in entry["parameters"].items() if key != "join"}
    name, total = entry["name"], len(way["ahead"]) + len(way["behind"])
    rows, first = [], 0
    for sign, copies in ((way["sign"], way["ahead"]), (-way["sign"], way["behind"])):
        if not copies:
            continue
        half = f"{name} (opposite)" if rows else name
        # A flipped path is measured from its other end.
        start = way["start"] if sign > 0 else way["chain"].length - way["start"]
        rows.append({
            "id": entry["id"] + ("_opposite" if rows else ""), "name": half, "kind": "path_pattern",
            "suppressed": entry["suppressed"], "sketch": sketch, "path": list(curves),
            "parameters": {**params, "name": half, "count": len(copies) + 1, "spacing": units.cm_to_mm(way["step"]),
                           "start": units.cm_to_mm(start), "flip": sign < 0,
                           "orientation": "path" if way["along"] else "identical",
                           **_share(names, len(params.get("bodies", ())), total, first, len(copies))}})
        first += len(copies)
    return rows


def _single_rows(entry, copies, names):
    rows = []
    for number, place in enumerate(copies):
        kind, params = _single(place)
        name = f"{entry['name']} (copy {number + 1})" if rows else entry["name"]
        rows.append({"id": entry["id"] + (f"_copy{number + 1}" if rows else ""), "name": name, "kind": kind,
                     "suppressed": entry["suppressed"],
                     "parameters": {**entry["parameters"], **params, "name": name,
                                    **_share(names, len(entry["parameters"].get("bodies", ())), len(copies),
                                             number, 1)}})
    return rows


def _single(place):
    """One copy at exactly this placement, as a pattern of two: a move, or a turn about a line."""
    move = [row[3] for row in place]
    if all(geometry.close(row[:3], [float(i == j) for j in range(3)], 1e-12) for i, row in enumerate(place)):
        length = math.sqrt(geometry.dot(move, move))
        way = [v / length for v in move] if length > 1e-9 else [1.0, 0.0, 0.0]
        return "rectangular_pattern", {"dir1": way, "count1": 2, "distance1": "count_spacing",
                                       "spacing1": units.cm_to_mm(length if length > 1e-9 else 0.0)}
    found = features._measured_axis([place])
    if found is not None:
        axis, origin = found
        skew = [place[2][1] - place[1][2], place[0][2] - place[2][0], place[1][0] - place[0][1]]
        angle = math.atan2(abs(geometry.dot(skew, axis)), sum(place[i][i] for i in range(3)) - 1)
        turn = features._pattern_turn(origin, axis, angle)
        if all(geometry.close(a[:3], b[:3], 1e-10) and abs(a[3] - b[3]) <= 1e-7
                             for a, b in zip(turn, place)):
            return "circular_pattern", {"axis": {"origin": [units.cm_to_mm(v) for v in origin], "dir": axis},
                                        "count": 2, "angle": units.rad_to_deg(angle), "reversed": False}
    raise Unsupported("PathPatternFeature placement: a copy is turned so little, or is moved along the line it "
                      "turns about, so SolidCraft has no single step that puts it there exactly")
