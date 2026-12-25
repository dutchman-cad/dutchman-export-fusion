"""Reads a Fusion Sketch."""

import copy
import math

from . import formulas, geometry, region, units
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
    if bool(curve.isConstruction):
        return no("it is construction geometry")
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
    return result, None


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
    for entry in timeline:
        if entry.get("kind") != "sketch":
            continue
        owner = owners.get(entry.get("id")) or (components[0] if len(components) == 1 else None)
        if owner is None:
            continue
        key = component_key(owner)
        if key not in read:
            read[key] = hidden_sketches(owner)
        if read[key] and entry["name"] in read[key]:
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
    """Return the neutral sketch item and register its entity ids in ctx."""
    # Sketch coordinates in this exporter are two dimensional. Never discard Z.
    if bool(getattr(sketch, "is3D", False)):
        from .features import Unsupported
        raise Unsupported("a 3D sketch: SolidCraft's sketches are flat")
    ids = {}
    flat = 1e-7  # cm

    def in_plane(*ends):
        if any(abs(getattr(p.geometry, "z", 0.0)) > flat for p in ends):
            from .features import Unsupported
            raise Unsupported("a 3D sketch (a curve leaves the sketch plane) is not supported yet")

    lines, arcs, circles, points = [], [], [], []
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
        occupied.append(center)
        ends.append((eid, center))

    splines = []
    for collection in _SPLINE_KINDS:
        for curve in items(getattr(sketch.sketchCurves, collection, None)):
            eid = f"s{len(splines)+1}"
            spline, why = _exact_spline(curve, eid)
            if spline is None:
                ctx.curve_refusals[token(curve)] = why
                _left_out(curve, why, name, ctx)
                continue
            splines.append(spline)
            ids[token(curve)] = eid
            # A fixed spline's inner control points are no sketch points, so one there is free.
            points_of = spline["points"]
            occupied.extend([points_of[0], points_of[-1]] if collection == "sketchFixedSplines" else points_of)
            ends += [(eid, points_of[0]), (eid, points_of[-1])]

    for curve in _other_curves(sketch, ids, ctx):
        why = "the exporter doesn't know this kind of curve"
        ctx.curve_refusals[token(curve)] = why
        _left_out(curve, why, name, ctx)

    candidates = []
    origin_pt = getattr(sketch, "originPoint", None)
    for i, pt in enumerate(items(sketch.sketchPoints), 1):
        if origin_pt is not None and token(pt) == token(origin_pt):
            continue
        candidates.append((f"p{i}", units.point2_mm(pt.geometry)))
    for pid, pos in geometry.free_points(candidates, occupied):
        points.append({"id": pid, "position": pos})
        ends.append((pid, pos))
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

    ctx.entity_ids.update(ids)
    ctx.sketch_ids[token(sketch)] = tid
    ctx.sketch_owners[tid] = getattr(sketch, "parentComponent", None)
    return {
        "id": tid, "name": name, "kind": "sketch", "suppressed": suppressed,
        "plane": _plane(sketch),
        "lines": lines, "arcs": arcs, "circles": circles, "points": points,
        "constraints": constraints, "dimensions": dimensions,
        **({"splines": splines} if splines else {}),
    }
