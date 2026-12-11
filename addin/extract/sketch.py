"""Reads a Fusion Sketch."""

from . import geometry, units
from .common import items, token, type_name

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
        plane["offset_mm"] = offset
    return plane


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


def _spline_curves(sketch):
    curves = getattr(sketch, "sketchCurves", None)
    for attribute in ("sketchFittedSplines", "sketchControlPointSplines"):
        yield from items(getattr(curves, attribute, None))


def _read_splines(sketch, ids, occupied, ctx):
    """Exact B-spline curves, clamped. One that cannot be read exactly gets no id, so a
    profile that uses it is refused by name later."""
    out = []
    for spline in _spline_curves(sketch):
        if bool(getattr(spline, "isConstruction", False)):
            continue  # a construction curve bounds no region and SolidCraft would draw it
        label = str(getattr(spline, "name", "") or type_name(spline))
        try:
            curve = spline.geometry
            degree = int(curve.degree)
            points = [[units.cm_to_mm(p.x), units.cm_to_mm(p.y)] for p in items(curve.controlPoints)]
            weights = list(curve.weights) if bool(getattr(curve, "isRational", False)) else None
            points, knots, weights = geometry.clamp_nurbs(points, degree, list(curve.knots), weights)
            if not 1 <= degree <= 9:
                raise ValueError("degree outside 1..9")
            if any(knots.count(k) > degree for k in set(knots[degree + 1:-degree - 1])):
                raise ValueError("interior knot multiplicity above the degree")
            if any(abs(p.z) > 1e-9 for p in items(curve.controlPoints)):
                raise ValueError("control points leave the sketch plane")
        except (ValueError, TypeError, AttributeError, RuntimeError) as exc:
            ctx.warn(f"{label} ({type_name(spline)}): not exported as an exact spline: {exc}")
            continue
        eid = f"s{len(out) + 1}"
        ids[token(spline)] = eid
        entry = {"id": eid, "degree": degree, "points": points, "knots": knots}
        if weights is not None:
            entry["weights"] = weights
        out.append(entry)
        occupied += points  # control points and fit points are also sketch points
        for fit in items(getattr(spline, "fitPoints", None)):
            occupied.append(units.point2_mm(fit.geometry))
    return out


def extract_sketch(sketch, tid, name, suppressed, ctx):
    """Return the neutral sketch item and register its entity ids in ctx."""
    ids = {}
    lines, arcs, circles, points = [], [], [], []
    occupied = []

    for i, ln in enumerate(items(sketch.sketchCurves.sketchLines), 1):
        a = units.point2_mm(ln.startSketchPoint.geometry)
        b = units.point2_mm(ln.endSketchPoint.geometry)
        eid = f"l{i}"
        ids[token(ln)] = eid
        lines.append({"id": eid, "start": a, "end": b, "construction": bool(ln.isConstruction)})
        occupied += [a, b]

    for i, arc in enumerate(items(sketch.sketchCurves.sketchArcs), 1):
        center = units.point2_mm(arc.centerSketchPoint.geometry)
        a = units.point2_mm(arc.startSketchPoint.geometry)
        b = units.point2_mm(arc.endSketchPoint.geometry)
        try:
            normal_z = arc.geometry.normal.z
        except Exception:
            normal_z = 1.0
        eid = f"a{i}"
        ids[token(arc)] = eid
        arcs.append({
            "id": eid, "center": center, "start": a, "end": b,
            "radius_mm": units.cm_to_mm(arc.radius),
            "sweep_deg": geometry.arc_sweep_deg(center, a, b, normal_z),
            "construction": bool(arc.isConstruction),
        })
        occupied += [center, a, b]

    for i, circ in enumerate(items(sketch.sketchCurves.sketchCircles), 1):
        center = units.point2_mm(circ.centerSketchPoint.geometry)
        eid = f"c{i}"
        ids[token(circ)] = eid
        circles.append({
            "id": eid, "center": center,
            "radius_mm": units.cm_to_mm(circ.radius),
            "construction": bool(circ.isConstruction),
        })
        occupied.append(center)

    splines = _read_splines(sketch, ids, occupied, ctx)

    candidates = []
    origin_pt = getattr(sketch, "originPoint", None)
    for i, pt in enumerate(items(sketch.sketchPoints), 1):
        if origin_pt is not None and token(pt) == token(origin_pt):
            continue
        candidates.append((f"p{i}", units.point2_mm(pt.geometry)))
    for pid, pos in geometry.free_points(candidates, occupied):
        points.append({"id": pid, "position": pos})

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
    return {
        "id": tid, "name": name, "kind": "sketch", "suppressed": suppressed,
        "plane": _plane(sketch),
        "lines": lines, "arcs": arcs, "circles": circles, "points": points,
        **({"splines": splines} if splines else {}),
        "constraints": constraints, "dimensions": dimensions,
    }
