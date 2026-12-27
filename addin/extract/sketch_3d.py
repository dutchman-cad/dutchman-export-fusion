"""Exact spatial sketch curves, in the owning part's coordinates (millimeters).

Only the clamped uniform control spline drawn by the target is accepted. Fit points
alone do not specify the same interpolant. Planarity is proved from complete curve
geometry, never from samples of a spline.
"""

import math
from types import SimpleNamespace

from . import geometry, units
from .common import curve_weights, items, token, type_name

FLAT = 1e-7  # cm, as in the planar reader
COLLECTIONS = ("sketchLines", "sketchArcs", "sketchCircles", "sketchEllipses",
               "sketchEllipticalArcs", "sketchFittedSplines", "sketchControlPointSplines",
               "sketchConicCurves", "sketchFixedSplines")


def xyz(p):
    return [float(p.x), float(p.y), float(p.z)]


def sub(a, b):
    return [x - y for x, y in zip(a, b)]


def _arc(curve):
    a, b = xyz(curve.startSketchPoint.geometry), xyz(curve.endSketchPoint.geometry)
    center = xyz(curve.centerSketchPoint.geometry)
    g = curve.geometry
    normal = geometry.normalize(xyz(g.normal))
    radial = sub(a, center)
    sweep = (float(g.endAngle) - float(g.startAngle)) % (2 * math.pi)
    if not 0 < sweep < 2 * math.pi:
        raise ValueError("arc_sweep_unavailable")
    # The signed angle from the start about the stated normal must reach the stated end.
    side = geometry.cross(normal, radial)
    at = lambda angle: [c + r * math.cos(angle) + s * math.sin(angle)
                        for c, r, s in zip(center, radial, side)]
    if math.dist(at(sweep), b) > FLAT:
        raise ValueError("arc_ends_disagree")
    return a, at(sweep / 2), b, center


def _nurbs(curve):
    g = curve.geometry
    if type_name(g) != "NurbsCurve3D":
        g = getattr(g, "asNurbsCurve", None)
    if g is None:
        raise ValueError("NURBS unavailable")
    return g


def _support(curve):
    """Points whose coplanarity proves that of the whole curve."""
    kind = type_name(curve)
    if kind == "SketchLine":
        return [xyz(curve.startSketchPoint.geometry), xyz(curve.endSketchPoint.geometry)]
    if kind == "SketchArc":
        return list(_arc(curve))
    if kind == "SketchCircle":
        center = xyz(curve.centerSketchPoint.geometry)
        normal = geometry.normalize(xyz(curve.geometry.normal))
        axis = min(([1, 0, 0], [0, 1, 0], [0, 0, 1]), key=lambda v: abs(geometry.dot(v, normal)))
        x = geometry.normalize(geometry.cross(normal, axis))
        y = geometry.cross(normal, x)
        return [center, *[[c + curve.radius * v for c, v in zip(center, way)] for way in (x, y)]]
    return [xyz(p) for p in items(_nurbs(curve).controlPoints)]


class _View:
    """A read-only view of already used API properties, in a different sketch frame."""

    def __init__(self, source, frame, **overrides):
        self.source, self.frame, self.overrides = source, frame, overrides

    def __getattr__(self, key):
        if key in self.overrides:
            return self.overrides[key]
        value = getattr(self.source, key)
        if self.frame is None:
            return value
        origin, x, y, normal = self.frame
        if key in ("startPoint", "endPoint", "center", "origin"):
            v = sub(xyz(value), origin)
            return SimpleNamespace(x=geometry.dot(v, x), y=geometry.dot(v, y), z=geometry.dot(v, normal))
        if key == "normal":
            v = xyz(value)
            return SimpleNamespace(x=geometry.dot(v, x), y=geometry.dot(v, y), z=geometry.dot(v, normal))
        if key == "geometry" and all(hasattr(value, k) for k in ("x", "y", "z")):
            v = sub(xyz(value), origin)
            return SimpleNamespace(x=geometry.dot(v, x), y=geometry.dot(v, y), z=geometry.dot(v, normal))
        if key == "controlPoints":
            return [_View(SimpleNamespace(geometry=p), self.frame).geometry for p in items(value)]
        if key in ("startSketchPoint", "endSketchPoint", "centerSketchPoint", "geometry", "asNurbsCurve"):
            return _View(value, self.frame) if value is not None else None
        return value


def _flat_view(sketch, curves, frame=None):
    # Unknown collections are explicitly empty, so they cannot leak back into this subset.
    collection = SimpleNamespace(**{key: [c for k, c in curves if k == key] for key in COLLECTIONS})
    if frame is None:
        return _View(sketch, None, sketchCurves=collection)
    origin, x, y, normal = frame
    old_o, old_x, old_y, old_z = sketch.transform.getAsCoordinateSystem()
    axes = [xyz(v) for v in (old_x, old_y, old_z)]
    vector = lambda v: [sum(a[i] * n for a, n in zip(axes, v)) for i in range(3)]
    world_o = [a + b for a, b in zip(xyz(old_o), vector(origin))]
    point = lambda v: SimpleNamespace(x=v[0], y=v[1], z=v[2])
    transform = SimpleNamespace(getAsCoordinateSystem=lambda: tuple(point(v) for v in
                                (world_o, vector(x), vector(y), vector(normal))))
    collection = SimpleNamespace(**{key: [_View(c, frame) for k, c in curves if k == key] for key in COLLECTIONS})
    return _View(sketch, frame, sketchCurves=collection, transform=transform,
                 sketchPoints=[_View(p, frame) for p in items(sketch.sketchPoints)],
                 originPoint=None)


def _frame(points):
    if not points:
        return None
    origin = points[0]
    out = next((sub(p, origin) for p in points if math.dist(p, origin) > FLAT), None)
    if out is None:
        return None
    x = geometry.normalize(out)
    normal = next((geometry.cross(x, sub(p, origin)) for p in points
                   if math.hypot(*geometry.cross(x, sub(p, origin))) > FLAT), None)
    if normal is None:
        axis = min(([1, 0, 0], [0, 1, 0], [0, 0, 1]), key=lambda v: abs(geometry.dot(v, x)))
        normal = geometry.cross(x, axis)
    normal = geometry.normalize(normal)
    if any(abs(geometry.dot(sub(p, origin), normal)) > FLAT for p in points):
        return None
    return origin, x, geometry.cross(normal, x), normal


def _spline(curve):
    g = _nurbs(curve)
    points, knots = [xyz(p) for p in items(g.controlPoints)], list(g.knots)
    degree = int(g.degree)
    if g.isPeriodic or not 3 <= len(points) <= 500 or degree != min(3, len(points) - 1):
        raise ValueError("unsupported_spline_degree")
    if g.isRational:
        weights = curve_weights(g)
        if len(weights) != len(points) or not all(math.isfinite(w) and w > 0 and w == weights[0] for w in weights):
            raise ValueError("unsupported_spline_weights")
    spans = len(points) - degree
    expected = [0.0] * (degree + 1) + [i / spans for i in range(1, spans)] + [1.0] * (degree + 1)
    if len(knots) != len(expected) or not all(math.isfinite(k) for k in knots) or knots[-1] <= knots[0]:
        raise ValueError("unsupported_spline_knots")
    # Exact equality is deliberate: a near-uniform spline is still a different curve.
    if [(k - knots[0]) / (knots[-1] - knots[0]) for k in knots] != expected:
        raise ValueError("nonuniform_spline_knots")
    if any(math.dist(a, b) < 1e-7 for a, b in zip(points, points[1:])):
        raise ValueError("coincident controls")
    for key, end in (("startSketchPoint", points[0]), ("endSketchPoint", points[-1])):
        actual = getattr(curve, key, None)
        if actual is not None and math.dist(xyz(actual.geometry), end) > FLAT:
            raise ValueError("trimmed spline")
    return points


def _leaves_its_plane(sketch):
    """Whether Fusion calls the sketch 3D, or a point that can be read is off its plane."""
    try:
        if bool(getattr(sketch, "is3D", False)):
            return True
        points = items(sketch.sketchPoints)
    except Exception:
        return False
    for point in points:
        try:
            if abs(float(point.geometry.z)) > FLAT:
                return True
        except Exception:
            continue
    return False


def extract(sketch, tid, name, suppressed, ctx, flat_reader):
    from .sketch import _left_out, _plane
    from .features import Unsupported
    try:
        every = sketch.sketchCurves
        curves = [(key, c) for key in COLLECTIONS for c in items(getattr(every, key, None))]
        supports, bad = {}, {}
        for _key, c in curves:
            try:
                supports[token(c)] = _support(c)
            except Exception:
                bad[token(c)] = c
        # An unrecognized curve has to be named even beside otherwise readable curves.
        if hasattr(every, "count") or hasattr(every, "__iter__"):
            known = {token(c) for _key, c in curves}
            for c in items(every):
                if token(c) not in known:
                    curves.append(("unknown", c))
                    bad[token(c)] = c
        all_points = [p for support in supports.values() for p in support]
        loose = items(sketch.sketchPoints)
        origin = getattr(sketch, "originPoint", None)
        all_points += [xyz(p.geometry) for p in loose if origin is None or token(p) != token(origin)]
        if any(not all(math.isfinite(v) for v in p) for p in all_points):
            raise ValueError("nonfinite_geometry")
        if all(abs(p[2]) <= FLAT for p in all_points):
            return flat_reader(sketch, tid, name, suppressed, ctx)
        frame = _frame(all_points) if not bad else None
        if frame is not None:
            return flat_reader(_flat_view(sketch, curves, frame), tid, name, suppressed, ctx)
        flat = [(k, c) for k, c in curves if token(c) in supports
                and all(abs(p[2]) <= FLAT for p in supports[token(c)])]
        spatial = [(k, c) for k, c in curves if (k, c) not in flat]
        sid = tid + "_3d" if flat else tid
        row = dict(id=sid, name=name + " 3D" if flat else name, kind="sketch_3d",
                   suppressed=suppressed, curves=[], points=[])
        plane = _plane(sketch)
        z = units.vector3(sketch.transform.getAsCoordinateSystem()[3])
        if not all(math.isfinite(v) for v in (*plane["origin"], *plane["x_dir"], *plane["y_dir"], *z)):
            raise ValueError("nonfinite_transform")
        def part(p):
            if not all(math.isfinite(v) for v in p):
                raise ValueError("nonfinite point")
            return [o + 10 * (p[0] * x + p[1] * y + p[2] * n)
                    for o, x, y, n in zip(plane["origin"], plane["x_dir"], plane["y_dir"], z)]
        occupied = []
        for _key, c in spatial:
            try:
                kind = type_name(c)
                if bool(c.isConstruction):
                    raise ValueError("construction curve")
                if kind == "SketchLine":
                    a, b = xyz(c.startSketchPoint.geometry), xyz(c.endSketchPoint.geometry)
                    if math.dist(a, b) < 1e-7:
                        raise ValueError("coincident_ends")
                    curve = dict(type="line", points=[part(a), part(b)])
                    occupied += [a, b]
                elif kind == "SketchArc":
                    a, through, b, center = _arc(c)
                    curve = dict(type="arc", start=part(a), through=part(through), end=part(b))
                    occupied += [a, b, center]
                elif kind in ("SketchFittedSpline", "SketchControlPointSpline", "SketchFixedSpline"):
                    controls = _spline(c)
                    curve = dict(type="spline", points=[part(p) for p in controls])
                    occupied += controls
                else:
                    raise ValueError("unsupported curve")
                eid = f"w{len(row['curves']) + 1}"
                curve["id"] = eid
                row["curves"].append(curve)
                ctx.spatial_curves[token(c)] = (sid, eid)
                ctx.curve_refusals[token(c)] = "it leaves the sketch plane, so it can't bound a flat profile"
            except Exception:
                why = f"the 3D curve {type_name(c)} can't be written exactly with the available 3D sketch commands"
                ctx.curve_refusals[token(c)] = why
                _left_out(c, why, name, ctx)
        origin = getattr(sketch, "originPoint", None)
        for p in loose:
            if origin is not None and token(p) == token(origin):
                continue
            at = xyz(p.geometry)
            if (flat and abs(at[2]) <= FLAT) or any(math.dist(at, q) <= FLAT for q in occupied):
                continue
            row["points"].append(dict(id=f"w{len(row['curves']) + len(row['points']) + 1}", position=part(at)))
        ctx.warn(f"Info: sketch {name}: 3D constraints and dimensions aren't written yet")
        ctx.sketch_ids[token(sketch)] = tid
        ctx.sketch_owners[sid] = getattr(sketch, "parentComponent", None)
        ctx.sketch_entries[sid] = row
        if flat:
            view = _flat_view(sketch, flat)
            view.overrides["sketchPoints"] = [p for p in loose if abs(xyz(p.geometry)[2]) <= FLAT]
            # Spatial constraints are not part of the planar solver's input.
            view.overrides.update(geometricConstraints=[], sketchDimensions=[])
            planar = flat_reader(view, tid, name, suppressed, ctx)
            planar["_more_sketches"] = [row]
            return planar
        return row
    except Unsupported:
        raise
    except Exception:
        if not _leaves_its_plane(sketch):
            return flat_reader(sketch, tid, name, suppressed, ctx)  # it refuses by name what it can't read
        raise Unsupported(f"3D sketch {name}: Fusion does not give all its curve shapes or its position and orientation") from None
