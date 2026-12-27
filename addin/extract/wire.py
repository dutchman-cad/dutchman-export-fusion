"""Exact planar base-feature edges; never approximate a spatial path."""
import math
from . import geometry, units
from .common import curve_weights, items, token, type_name
from .features import Unsupported


def cross(a, b):
    return [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]]


def frame(points):
    origin = points[0]
    delta = [[a-b for a, b in zip(p, origin)] for p in points[1:]]
    axis = next((v for v in delta if geometry.dot(v, v) > 1e-20), None)
    if axis is None:
        raise Unsupported("degenerate base-feature path")
    x = geometry.normalize(axis)
    normal = next((cross(x, v) for v in delta if geometry.dot(cross(x, v), cross(x, v)) > 1e-18), None)
    if normal is None:
        normal = cross(x, [1, 0, 0] if abs(x[0]) < .9 else [0, 1, 0])
    normal = geometry.normalize(normal)
    if any(abs(geometry.dot(v, normal)) > 1e-7 for v in delta):
        raise Unsupported("non-planar base-feature path")
    y = cross(normal, x)
    return {"origin": origin, "x_dir": x, "y_dir": y}


def extract_wires(bodies, tid, name, suppressed, ctx):
    sketches, refs = [], {}
    for body in bodies:
        for edge in items(body.edges):
            curve = edge.geometry
            kind = type_name(curve)
            sid = f"{tid}-edge-{len(sketches)+1}"
            item = {"kind": "sketch", "id": sid, "name": f"{name} path {len(sketches)+1}",
                    "lines": [], "arcs": [], "circles": [], "points": []}
            if kind == "NurbsCurve3D":
                points = [units.point3_mm(p) for p in items(curve.controlPoints)]
                degree, knots = int(curve.degree), list(curve.knots)
                if curve.isPeriodic or not 1 <= degree <= 9 or len(knots) != len(points)+degree+1 or knots != sorted(knots) or len(set(knots[:degree+1])) != 1 or len(set(knots[-degree-1:])) != 1:
                    raise Unsupported("base-feature path requires a clamped nonperiodic spline")
                if any(knots.count(k) > degree for k in set(knots[degree+1:-degree-1])):
                    raise Unsupported("base-feature path: an inner spline knot repeats more often than its degree, which cannot be exported")
                try:
                    plane = frame(points)
                except Unsupported as exc:
                    raise Unsupported("base-feature path geometry NurbsCurve3D: " + str(exc) +
                                      "; a path along a spline that isn't flat can't be exported yet") from exc
                # SolidCraft names a spline itself, and this is the sketch's first.
                spline = {"id": "s1", "degree": degree, "knots": knots}
                if curve.isRational:
                    if degree != 2:
                        raise Unsupported("base-feature rational path requires degree 2")
                    weights = curve_weights(curve)
                    if len(weights) != len(points) or any(not math.isfinite(w) or w <= 0 for w in weights):
                        raise Unsupported("base-feature path: Fusion must give one finite positive weight for each spline control point")
                    spline["weights"] = weights
                item["splines"] = [spline]
            elif kind == "Line3D":
                points = [units.point3_mm(curve.startPoint), units.point3_mm(curve.endPoint)]
                plane = frame(points)
                item["lines"] = [{"id": "e1"}]
            elif kind == "Arc3D":
                center = units.point3_mm(curve.center)
                start = units.point3_mm(curve.startPoint)
                x = geometry.normalize([a-b for a,b in zip(start, center)])
                y = cross(geometry.normalize(units.vector3(curve.normal)), x)
                plane = {"origin": center, "x_dir": x, "y_dir": y}
                item["arcs"] = [{"id": "e1", "center": [0,0], "start": [units.cm_to_mm(curve.radius),0], "radius_mm": units.cm_to_mm(curve.radius), "sweep_deg": units.rad_to_deg(curve.endAngle-curve.startAngle)}]
                angle = curve.endAngle - curve.startAngle
                radius = units.cm_to_mm(curve.radius)
                item["arcs"][0]["end"] = [radius*math.cos(angle), radius*math.sin(angle)]
                points = []
            else:
                raise Unsupported("base-feature path geometry " + kind)
            def project(p):
                v = [a-b for a,b in zip(p, plane["origin"])]
                return [geometry.dot(v, plane[axis]) for axis in ("x_dir", "y_dir")]
            if item.get("splines"):
                spline["points"] = [project(p) for p in points]
            if item.get("lines"):
                item["lines"][0].update(start=project(points[0]), end=project(points[1]))
            item["plane"] = plane
            sketches.append(item)
            refs[token(edge)] = (sid, "s1" if item.get("splines") else "e1")
    if not sketches:
        raise Unsupported("base-feature wire has no edges")
    if not hasattr(ctx, "base_edge_refs"):
        ctx.base_edge_refs = {}
    ctx.base_edge_refs.update(refs)
    return {"kind": "base_wire", "id": tid, "name": name, "suppressed": suppressed, "sketches": sketches}
