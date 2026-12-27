"""Reads a Fusion Sketch."""

import copy
import math

from . import curve_forms, formulas, geometry, region, relations, units
from .common import component_key, curve_weights, items, native, param_value, token, type_name

_CONSTRAINT_REFS = (
    "line", "lineOne", "lineTwo", "curve", "curveOne", "curveTwo",
    "entity", "entityOne", "entityTwo", "circleOrArc", "midPointCurve",
)
_DIMENSION_REFS = (
    "entityOne", "entityTwo", "line", "lineOne", "lineTwo", "circle", "arc",
    "circleOrArc", "curve",
)


def _plane(sketch):
    origin, x_axis, y_axis, _z = sketch.transform.getAsCoordinateSystem()
    o = units.point3_mm(origin)
    x = units.vector3(x_axis)
    y = units.vector3(y_axis)
    standard, offset = geometry.classify_plane(o, x, y)
    plane = {"origin": o, "x_dir": x, "y_dir": y}
    if standard:
        plane["standard"] = standard
        plane["offset_mm"] = _with_formula(sketch, offset)
    return plane


def _with_formula(sketch, offset):
    """A sketch's distance from its origin plane in mm. It keeps the formula of the construction plane
    that the sketch lies on, when that plane is stated as a distance from an origin plane."""
    try:
        definition = sketch.referencePlane.definition
        if type_name(definition) != "ConstructionPlaneOffsetDefinition":
            return offset
        size = units.cm_to_mm(param_value(definition.offset))
        if not formulas.follows(size):
            return offset
        owner = sketch.parentComponent
        origins = {token(owner.xYConstructionPlane), token(owner.xZConstructionPlane),
                   token(owner.yZConstructionPlane)}
        if token(native(definition.planarEntity)) in origins:
            # The origin plane may face the other way than SolidCraft's.
            for stated in (size, -size):
                if math.isclose(stated, offset, rel_tol=1e-9):
                    return formulas.converted(stated, offset)
        return formulas.converted(formulas.unstated(size), offset)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return offset  # the place counts, also when Fusion doesn't say what it comes from


def _refs(obj, names, ids):
    out = []
    for name in names:
        ref = getattr(obj, name, None)
        if ref is None:
            continue
        found = ids.get(token(ref))
        if found:
            out.append(found)
    return out


def _resolved_spline(curve, eid):
    """Use Fusion's exact NURBS, never fit sampled points or fit points."""
    return _exact_spline(curve, eid)[0]


def _exact_spline(curve, eid):
    """(spline, None) for a curve that sketch.spline.control_knots holds exactly, else
    (None, what stands in the way)."""
    def no(why):
        return None, why

    takes = "sketch.spline.control_knots takes"
    g = curve.geometry
    if type_name(g) != "NurbsCurve3D":
        g = getattr(g, "asNurbsCurve", None)
    if g is None:
        return no("Fusion gives no NURBS curve for it")
    if g.isPeriodic:
        return no(f"it is periodic, and {takes} only a clamped knot vector")
    points = list(items(g.controlPoints))
    degree, knots = int(g.degree), list(g.knots)
    if not 1 <= degree <= 9:
        return no(f"its degree is {degree}, and {takes} 1 to 9")
    if not 2 <= len(points) <= 500:
        return no(f"it has {len(points)} control points, and {takes} 2 to 500")
    if (len(knots) != len(points) + degree + 1
            or not all(math.isfinite(k) for k in knots)
            or knots != sorted(knots) or knots[0] == knots[-1]
            or len(set(knots[:degree+1])) != 1
            or len(set(knots[-degree-1:])) != 1):
        return no(f"its knot vector is not clamped, and {takes} only a clamped one")
    if any(knots.count(k) > degree for k in set(knots[degree+1:-degree-1])):
        return no(f"an inner knot repeats more often than the degree, which sketch.spline.control_knots doesn't take")
    if any(not all(math.isfinite(v) for v in (p.x, p.y, p.z)) or abs(p.z) > 1e-8 for p in points):
        return no("a control point is off the sketch plane, and a sketch spline is flat")
    if type_name(curve) == "SketchFixedSpline" and not _ends_match(curve, points):
        return no("its ends are not the ends of the NURBS curve that Fusion gives, so it is a part of "
                  "that curve, and where it is cut isn't stated")
    result = dict(id=eid, points=[units.point2_mm(p) for p in points],
                  degree=degree, knots=knots)
    if g.isRational:
        weights = curve_weights(g)
        if len(weights) != len(points) or any(not math.isfinite(w) or w <= 0 for w in weights):
            return no("Fusion doesn't give one positive weight for each control point")
        if degree == 2:
            result["weights"] = weights
        elif any(w != weights[0] for w in weights):
            # Equal weights say the same curve as none.
            return no(f"its weights differ at degree {degree}, and {takes} unequal weights only at degree 2")
    if not _keep_apart(result):
        return no("two control points in a row are in one place, which sketch.spline.control_knots doesn't take")
    if bool(curve.isConstruction):
        result["construction"] = True
    return result, None


_APART = 1e-6  # mm: SolidCraft refuses two control points in a row that are nearer than a billionth


def _together(points):
    """How many control points are in the place of the one before."""
    return sum(math.dist(a, b) < _APART for a, b in zip(points, points[1:]))


def _keep_apart(row):
    """Write the spline `row` so that no two control points in a row are in one place, without changing the
    curve. Gives whether that was possible: at an end of the curve it isn't, unless the curve is straight."""
    # At degree 2, the only one with weights, no further knot helps: such a curve stands still at that point.
    while (count := _together(row["points"])) and row["degree"] > 2 and len(row["points"]) < 500:
        ends = sorted(set(row["knots"]))
        ways = [_with_knot(row, (a + b) / 2) for a, b in zip(ends, ends[1:])]
        best = min(ways, key=lambda way: _together(way["points"]))
        if _together(best["points"]) >= count:
            break
        row.update(best)
    if not count:
        return True
    first, last = row["points"][0], row["points"][-1]
    length = math.dist(first, last)
    if length < _APART:
        return False
    way = [(b - a) / length for a, b in zip(first, last)]
    along = [sum((v - a) * w for v, a, w in zip(point, first, way)) for point in row["points"]]
    if along != sorted(along) or any(math.dist(point, [a + at * w for a, w in zip(first, way)]) > _APART
                                     for point, at in zip(row["points"], along)):
        return False
    row.update(points=[first, last], degree=1, knots=[0.0, 0.0, 1.0, 1.0])
    row.pop("weights", None)
    return True


def _with_knot(row, at):
    """The same curve with one more knot, `at`, and so with one more control point."""
    degree, knots = row["degree"], row["knots"]
    held = row["points"]
    span = max(i for i, knot in enumerate(knots) if knot <= at)
    made = []
    for i in range(len(held) + 1):
        if i <= span - degree:
            made.append(held[i])
        elif i > span:
            made.append(held[i - 1])
        else:
            part = (at - knots[i]) / (knots[i + degree] - knots[i])
            made.append([(1 - part) * a + part * b for a, b in zip(held[i - 1], held[i])])
    return {"points": made, "knots": [*knots[:span + 1], at, *knots[span + 1:]]}


def _ends_match(curve, points):
    """Whether the sketch curve's end points are the ends of the NURBS curve. A clamped one ends
    on its first and last control points. A curve without end points has nothing to compare."""
    ends = [getattr(getattr(curve, name, None), "geometry", None)
            for name in ("startSketchPoint", "endSketchPoint")]
    if any(end is None for end in ends):
        return True

    def near(end, point):
        return math.hypot(end.x - point.x, end.y - point.y) <= 1e-6  # cm

    (a, b), first, last = ends, points[0], points[-1]
    return near(a, first) and near(b, last) or near(a, last) and near(b, first)


def _switched_off(entity, name):
    try:
        return getattr(entity, name, True) is False
    except Exception:
        return False


def hidden_sketches(component):
    """The names of the sketches that Fusion hides in `component`, by their own light bulb or that
    of the Sketches folder. None when the component's sketches can't be read."""
    try:
        sketches = items(component.sketches)
        every = _switched_off(component, "isSketchFolderLightBulbOn")
        return {str(s.name) for s in sketches if every or _switched_off(s, "isLightBulbOn")}
    except Exception:
        return None


def mark_hidden_sketches(timeline, owners, components):
    """State "visible": false on the sketch items that Fusion hides. Call it with the timeline
    marker where the user left it: rolled back before the feature that uses a sketch, Fusion shows
    the sketch again. `owners` maps a timeline id to the sketch's component; `components` are the
    design's, for a sketch that doesn't name its own."""
    read = {}
    names = {row["id"]: row["name"] for row in timeline if row.get("kind") == "sketch"}
    for entry in timeline:
        if entry.get("kind") not in ("sketch", "sketch_3d"):
            continue
        owner = owners.get(entry.get("id")) or (components[0] if len(components) == 1 else None)
        if owner is None:
            continue
        key = component_key(owner)
        if key not in read:
            read[key] = hidden_sketches(owner)
        source_name = names.get(entry["id"].removesuffix("_3d"), entry["name"])
        if read[key] and source_name in read[key]:
            entry["visible"] = False


_SPLINE_KINDS = ("sketchEllipses", "sketchEllipticalArcs", "sketchFittedSplines",
                 "sketchControlPointSplines", "sketchConicCurves", "sketchFixedSplines")


def _other_curves(sketch, ids, ctx):
    """The curves of the sketch that are in none of the collections read above."""
    every = sketch.sketchCurves
    if not (hasattr(every, "count") or hasattr(every, "__iter__")):
        return []
    known = sum(len(items(getattr(every, collection, None)))
                for collection in ("sketchLines", "sketchArcs", "sketchCircles", *_SPLINE_KINDS))
    found = items(every)
    if len(found) <= known:
        return []
    return [curve for curve in found
            if ctx.resolve(ids, curve) is None and ctx.resolve(ctx.curve_refusals, curve) is None]


def _left_out(curve, why, name, ctx):
    """Name a curve that isn't written."""
    label = str(getattr(curve, "name", "") or type_name(curve) or "a curve")
    built = bool(getattr(curve, "isConstruction", False))
    ctx.warn(f"{'Info: ' if built else ''}sketch {name}: the "
             f"{'construction curve' if built else 'curve'} {label} isn't written: {why}")


def _plain_form(curve, spline, drawn):
    """State how people draw this exact spline, where SolidCraft draws the same curve that way.

    SolidCraft names an ellipse, a conic, and a spline itself, with a letter and a number each. The
    id has to be the one it gives, so each kind is numbered in the order it is written in.
    """
    found = curve_forms.ellipse(curve, spline)
    if found:
        drawn["e"] += 1
        spline.update(id=f"e{drawn['e']}", ellipse=found)
        return
    found = curve_forms.conic(curve, spline)
    if found:
        drawn["n"] += 1
        spline.update(id=f"n{drawn['n']}", conic=found)
        return
    drawn["s"] += 1
    spline["id"] = f"s{drawn['s']}"
    points = curve_forms.fit_points(curve, spline)
    if points:
        spline["fit_points"] = points


def _spline_places(curve, spline):
    """The sketch points at the ends of a spline, or at the center of an ellipse, with their names."""
    if "ellipse" in spline:
        return [(getattr(curve, "centerSketchPoint", None), "center", spline["ellipse"]["center"])]
    places = []
    for name in ("startSketchPoint", "endSketchPoint"):
        point = getattr(curve, name, None)
        if point is None:
            continue
        at = units.point2_mm(point.geometry)
        for end, place in (("start", spline["points"][0]), ("end", spline["points"][-1])):
            if math.dist(at, place) <= curve_forms.SAME_MM and all(end != known[1] for known in places):
                places.append((point, end, place))
                break
    fitted = items(getattr(curve, "fitPoints", None)) if len(places) < 2 else []
    for point, end, place in ((fitted[0], "start", spline["points"][0]),
                              (fitted[-1], "end", spline["points"][-1])) if fitted else ():
        if (all(end != known[1] for known in places)
                and math.dist(units.point2_mm(point.geometry), place) <= curve_forms.SAME_MM):
            places.append((point, end, place))
    return places


def _note_exact_splines(name, splines, ctx):
    exact = sum("fitted" in spline for spline in splines)
    for spline in splines:
        spline.pop("fitted", None)
    if exact:
        ctx.warn(f"Info: sketch {name}: {exact} fit point spline{'' if exact == 1 else 's'} "
                 f"come{'s' if exact == 1 else ''} over with control points instead of fit points and handles, "
                 "because SolidCraft would draw another curve through the fit points")


def _mark_center_lines(sketch, name, center, ctx):
    """Mark the center lines. SolidCraft never bounds a region by one, so a line that does stays plain."""
    solid = [(row["id"], line) for row, line in center if not row["construction"]]
    used = region.lines_of_profiles(sketch, solid, ctx) if solid else set()
    kept = 0
    for row, _line in center:
        if row["construction"] or (used is not None and row["id"] not in used):
            row["centerline"] = True
        else:
            kept += 1
    if kept:
        ctx.warn(f"Info: sketch {name}: {kept} center line{'' if kept == 1 else 's'} may bound a region, which a "
                 "center line can't in SolidCraft, so a plain line stands there")


def _note_tiny_lines(sketch, tiny, ends, tid, ctx):
    """Keep what drop_tiny_lines needs to know about the lines that are next to nothing."""
    if not tiny:
        return
    used = region.lines_of_profiles(sketch, [(eid, line) for eid, line, *_rest in tiny], ctx)
    for eid, _line, a, b in tiny:
        on_point = any(math.dist(point, a) <= region.JOIN_MM and math.dist(point, b) <= region.JOIN_MM
                       for owner, point in ends if owner != eid)
        ctx.tiny_lines[tid, eid] = (math.dist(a, b), on_point, used is None or eid in used)


def copied_row(ctx, sid, new_id, step):
    """A second row of an exported sketch, for one step that needs it somewhere else. Its curves keep
    their ids, so a step picks the same regions and curves in it."""
    row = copy.deepcopy(ctx.sketch_entries[sid])
    row.update(id=new_id, name=f"{step} sketch from {row['name']}", suppressed=False)
    ctx.sketch_entries[new_id] = row
    ctx.sketch_owners[new_id] = ctx.sketch_owners.get(sid)
    for (owner, eid), found in list(ctx.tiny_lines.items()):
        if owner == sid:
            ctx.tiny_lines[new_id, eid] = found
    return row


def extract_sketch(sketch, tid, name, suppressed, ctx):
    from .sketch_3d import extract
    return extract(sketch, tid, name, suppressed, ctx, _extract_flat)


def _extract_flat(sketch, tid, name, suppressed, ctx):
    """Read a sketch whose complete geometry has been proved planar."""
    ids = {}
    flat = 1e-7  # cm

    def in_plane(*ends):
        if any(abs(getattr(p.geometry, "z", 0.0)) > flat for p in ends):
            from .features import Unsupported
            raise Unsupported("a 3D sketch (a curve leaves the sketch plane) is not supported yet")

    lines, arcs, circles, points = [], [], [], []
    places, center_lines = relations.Places(), []
    occupied = []
    # (curve id, point) for every end and center, and the lines that are next to nothing.
    ends, tiny = [(None, [0.0, 0.0])], []

    for i, ln in enumerate(items(sketch.sketchCurves.sketchLines), 1):
        in_plane(ln.startSketchPoint, ln.endSketchPoint)
        a = units.point2_mm(ln.startSketchPoint.geometry)
        b = units.point2_mm(ln.endSketchPoint.geometry)
        eid = f"l{i}"
        ids[token(ln)] = eid
        lines.append({"id": eid, "start": a, "end": b, "construction": bool(ln.isConstruction)})
        places.curve(ln, lines[-1], [(ln.startSketchPoint, "start", a), (ln.endSketchPoint, "end", b)])
        if relations.flag(ln, "isCenterLine"):
            center_lines.append((lines[-1], ln))
        occupied += [a, b]
        ends += [(eid, a), (eid, b)]
        if math.dist(a, b) < region.JOIN_MM:
            tiny.append((eid, ln, a, b))

    for i, arc in enumerate(items(sketch.sketchCurves.sketchArcs), 1):
        in_plane(arc.centerSketchPoint, arc.startSketchPoint, arc.endSketchPoint)
        center = units.point2_mm(arc.centerSketchPoint.geometry)
        a = units.point2_mm(arc.startSketchPoint.geometry)
        b = units.point2_mm(arc.endSketchPoint.geometry)
        try:
            normal_z = arc.geometry.normal.z
        except Exception:
            normal_z = 1.0
            ctx.warn(f"sketch {name}: Fusion couldn't say which way arc a{i} at {center} mm turns, "
                     "so it may be written as the rest of its circle")
        eid = f"a{i}"
        ids[token(arc)] = eid
        arcs.append({
            "id": eid, "center": center, "start": a, "end": b,
            "radius_mm": units.cm_to_mm(arc.radius),
            "sweep_deg": geometry.arc_sweep_deg(center, a, b, normal_z),
            "construction": bool(arc.isConstruction),
        })
        places.curve(arc, arcs[-1], [(arc.startSketchPoint, "start", a), (arc.endSketchPoint, "end", b),
                                     (arc.centerSketchPoint, "center", center)])
        occupied += [center, a, b]
        ends += [(eid, a), (eid, b), (eid, center)]

    for i, circ in enumerate(items(sketch.sketchCurves.sketchCircles), 1):
        in_plane(circ.centerSketchPoint)
        center = units.point2_mm(circ.centerSketchPoint.geometry)
        eid = f"c{i}"
        ids[token(circ)] = eid
        circles.append({
            "id": eid, "center": center,
            "radius_mm": units.cm_to_mm(circ.radius),
            "construction": bool(circ.isConstruction),
        })
        places.curve(circ, circles[-1], [(circ.centerSketchPoint, "center", center)])
        occupied.append(center)
        ends.append((eid, center))

    splines, drawn = [], {"e": 0, "n": 0, "s": 0}
    for collection in _SPLINE_KINDS:
        for curve in items(getattr(sketch.sketchCurves, collection, None)):
            spline, why = _exact_spline(curve, None)
            if spline is None:
                ctx.curve_refusals[token(curve)] = why
                _left_out(curve, why, name, ctx)
                continue
            _plain_form(curve, spline, drawn)
            eid = spline["id"]
            splines.append(spline)
            ids[token(curve)] = eid
            places.curve(curve, spline, _spline_places(curve, spline))
            if collection == "sketchFittedSplines" and "fit_points" not in spline:
                spline["fitted"] = True
            # A fixed spline's inner control points are no sketch points, so one there is free.
            points_of = spline["points"]
            if "ellipse" in spline:
                occupied.append(spline["ellipse"]["center"])
            occupied.extend([points_of[0], points_of[-1]] if collection == "sketchFixedSplines" else points_of)
            ends += [(eid, points_of[0]), (eid, points_of[-1])]

    _note_exact_splines(name, splines, ctx)

    for curve in _other_curves(sketch, ids, ctx):
        why = "the exporter doesn't know this kind of curve"
        ctx.curve_refusals[token(curve)] = why
        _left_out(curve, why, name, ctx)

    candidates, free = [], {}
    origin_pt = getattr(sketch, "originPoint", None)
    for i, pt in enumerate(items(sketch.sketchPoints), 1):
        if origin_pt is not None and token(pt) == token(origin_pt):
            continue
        candidates.append((f"p{i}", units.point2_mm(pt.geometry)))
        free[f"p{i}"] = pt
    if origin_pt is not None and math.dist(units.point2_mm(origin_pt.geometry), [0.0, 0.0]) <= relations.SAME_MM:
        places.origin(origin_pt)
    for pid, pos in geometry.free_points(candidates, occupied):
        points.append({"id": pid, "position": pos})
        ends.append((pid, pos))
        places.point(free[pid], pid, pos)
    _note_tiny_lines(sketch, tiny, ends, tid, ctx)

    constraints = []
    for c in items(getattr(sketch, "geometricConstraints", None)):
        kind = type_name(c)
        if kind.endswith("Constraint"):
            kind = kind[: -len("Constraint")]
        constraints.append({"type": kind.lower(), "entities": _refs(c, _CONSTRAINT_REFS, ids)})

    dimensions = []
    for d in items(getattr(sketch, "sketchDimensions", None)):
        kind = type_name(d)
        param = getattr(d, "parameter", None)
        entry = {"type": kind, "entities": _refs(d, _DIMENSION_REFS, ids)}
        if param is not None:
            raw = param.value
            entry["value"] = units.rad_to_deg(raw) if "Angular" in kind else units.cm_to_mm(raw)
            entry["expression"] = str(param.expression)
        dimensions.append(entry)

    _mark_center_lines(sketch, name, center_lines, ctx)
    held = relations.read(sketch, name, places, ctx)

    ctx.entity_ids.update(ids)
    ctx.sketch_ids[token(sketch)] = tid
    ctx.sketch_owners[tid] = getattr(sketch, "parentComponent", None)
    return {
        "id": tid, "name": name, "kind": "sketch", "suppressed": suppressed,
        "plane": _plane(sketch),
        "lines": lines, "arcs": arcs, "circles": circles, "points": points,
        "constraints": constraints, "dimensions": dimensions,
        **({"splines": splines} if splines else {}),
        **({"relations": held} if held else {}),
    }
