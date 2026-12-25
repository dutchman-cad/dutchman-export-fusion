"""Reads the outlines of a Fusion SketchText as exact sketch curves.

SketchText.asCurves gives transient curves and doesn't change the design. We never explode a text.
Curves are exported exactly; the polylines here only decide which loop lies inside which, and
whether loops touch.
"""

import math
from types import SimpleNamespace

from . import geometry, units
from .common import curve_weights, items, native, type_name
from .features import Unsupported
from .sketch import _resolved_spline

_FLAT = 1e-6  # mm
_JOIN = 1e-5  # mm, Fusion's own point tolerance
_KINDS = ("lines", "arcs", "circles", "splines")


def label(text):
    """The words of a text on one line, for a sketch name or a note."""
    words = " ".join(str(getattr(text, "text", "") or "").split())
    return '"' + (words if len(words) <= 40 else words[:37] + "...") + '"'


def _near(a, b, tol=_JOIN):
    return math.dist(a, b) <= tol


def _placed_curves(curves, place, turn, what):
    """The curves in millimeters in the sketch's axes, or None when they leave its plane."""
    out = []

    def flat(point):
        x, y, z = place(point)
        if not all(math.isfinite(v) for v in (x, y, z)):
            raise Unsupported(f"{what}: an outline point isn't finite")
        return None if abs(z) > _FLAT else [x, y]

    for curve in curves:
        kind = type_name(curve)
        if kind == "Line3D":
            start, end = flat(curve.startPoint), flat(curve.endPoint)
            if start is None or end is None:
                return None
            out.append(("lines", dict(start=start, end=end, construction=False)))
        elif kind in ("Arc3D", "Circle3D"):
            center = flat(curve.center)
            tilt = turn(curve.normal)[2]
            if center is None or abs(abs(tilt) - 1) > 1e-8:
                return None
            radius = units.cm_to_mm(curve.radius)
            circle = dict(center=center, radius_mm=radius, construction=False)
            if kind == "Circle3D":
                out.append(("circles", circle))
                continue
            sweep = curve.endAngle - curve.startAngle
            sweep = sweep if tilt > 0 else -sweep
            if abs(abs(sweep) - 2 * math.pi) < 1e-9:
                out.append(("circles", circle))
                continue
            start, end = flat(curve.startPoint), flat(curve.endPoint)
            if start is None or end is None:
                return None
            arc = dict(circle, start=start, end=end, sweep_deg=units.rad_to_deg(sweep))
            if (abs(math.dist(center, start) - radius) > _JOIN
                    or not _near(_arc_point(arc, 1.0), end)):
                raise Unsupported(f"{what}: an outline arc's angles and end points don't agree")
            out.append(("arcs", arc))
        else:
            nurbs = curve if kind == "NurbsCurve3D" else getattr(curve, "asNurbsCurve", None)
            if nurbs is None:
                raise Unsupported(f"{what}: outline curve {kind or 'of unknown type'} has no exact translation")
            points = [flat(p) for p in items(nurbs.controlPoints)]
            if any(p is None for p in points):
                return None
            local = SimpleNamespace(
                objectType="adsk::core::NurbsCurve3D", degree=nurbs.degree, knots=nurbs.knots,
                isPeriodic=nurbs.isPeriodic, isRational=nurbs.isRational,
                controlPoints=[SimpleNamespace(x=p[0] / 10, y=p[1] / 10, z=0.0) for p in points])
            if nurbs.isRational:
                weights = curve_weights(nurbs)
                local.getData = lambda: (True, None, None, None, True, weights, False)
            spline = _resolved_spline(SimpleNamespace(geometry=local, isConstruction=False), None)
            if spline is None:
                raise Unsupported(f"{what}: an outline spline has no exact SolidCraft form")
            out.append(("splines", spline))
    return out


def _defining_points(curves):
    for kind, curve in curves:
        if kind == "splines":
            yield from curve["points"]
        elif kind == "circles":
            yield curve["center"]
        else:
            yield curve["start"]
            yield curve["end"]


def _box_mismatch(curves, box):
    """How far, in mm, the outline's bounds are from Fusion's bounding box of the text."""
    points = [p for kind, curve in curves for p in _samples(kind, curve)]
    found = [f(p[i] for p in points) for f in (min, max) for i in (0, 1)]
    stated = [units.cm_to_mm(v) for v in (box.minPoint.x, box.minPoint.y, box.maxPoint.x, box.maxPoint.y)]
    return max(abs(a - b) for a, b in zip(found, stated)), math.dist(stated[:2], stated[2:])


def _in_sketch_axes(text, curves, what):
    """Read the curves in the sketch's axes, or, when those don't fit, in the component's.

    Each reading must be flat in the sketch plane. When both are and they differ, the text's own
    bounding box, which Fusion states in the sketch's axes, must settle it.
    """
    origin, x, y, _z = text.parentSketch.transform.getAsCoordinateSystem()
    origin, x, y = units.vector3(origin), units.vector3(x), units.vector3(y)
    axes = (x, y, geometry.cross(x, y))

    def turned(vector):
        return [geometry.dot(units.vector3(vector), axis) for axis in axes]

    def placed(point):
        delta = [a - b for a, b in zip(units.vector3(point), origin)]
        return [units.cm_to_mm(geometry.dot(delta, axis)) for axis in axes]

    readings = [found for found in (_placed_curves(curves, units.point3_mm, units.vector3, what),
                                    _placed_curves(curves, placed, turned, what)) if found]
    if not readings:
        raise Unsupported(f"{what}: its outline leaves the sketch plane")
    if len(readings) == 1 or all(map(_near, _defining_points(readings[0]), _defining_points(readings[1]))):
        return readings[0]
    fits = []
    box = getattr(text, "boundingBox", None)
    if box is not None:
        for reading in readings:
            gap, size = _box_mismatch(reading, box)
            if gap <= size * 0.05:
                fits.append(reading)
    if len(fits) != 1:
        raise Unsupported(f"{what}: Fusion doesn't show where its outline lies in the sketch")
    return fits[0]


def _arc_point(arc, part):
    angle = math.radians(arc["sweep_deg"]) * part
    dx, dy = (arc["start"][i] - arc["center"][i] for i in (0, 1))
    return [arc["center"][0] + dx * math.cos(angle) - dy * math.sin(angle),
            arc["center"][1] + dx * math.sin(angle) + dy * math.cos(angle)]


def _spline_point(spline, span, u):
    """De Boor's algorithm in homogeneous coordinates."""
    degree, knots = spline["degree"], spline["knots"]
    weights = spline.get("weights") or [1.0] * len(spline["points"])
    d = [[spline["points"][j][0] * weights[j], spline["points"][j][1] * weights[j], weights[j]]
         for j in range(span - degree, span + 1)]
    for r in range(1, degree + 1):
        for j in range(degree, r - 1, -1):
            low = knots[j + span - degree]
            a = (u - low) / (knots[j + 1 + span - r] - low)
            d[j] = [(1 - a) * p + a * q for p, q in zip(d[j - 1], d[j])]
    return [d[degree][0] / d[degree][2], d[degree][1] / d[degree][2]]


def _samples(kind, curve):
    """Points along a curve, from its start to its end."""
    if kind == "lines":
        return [curve["start"], curve["end"]]
    if kind == "circles":
        cx, cy, r = *curve["center"], curve["radius_mm"]
        return [[cx + r * math.cos(math.radians(5 * i)), cy + r * math.sin(math.radians(5 * i))] for i in range(73)]
    if kind == "arcs":
        steps = max(2, math.ceil(abs(curve["sweep_deg"]) / 5))
        return [curve["start"], *(_arc_point(curve, i / steps) for i in range(1, steps)), curve["end"]]
    knots, degree = curve["knots"], curve["degree"]
    steps = 1 if degree == 1 else 12
    points = [curve["points"][0]]
    for span in range(degree, len(knots) - degree - 1):
        low, high = knots[span], knots[span + 1]
        if high > low:
            points += [_spline_point(curve, span, low + (high - low) * i / steps) for i in range(1, steps + 1)]
    points[-1] = curve["points"][-1]
    return points


def _loops(curves, what):
    """Chain curves end to end into closed loops of (curve ids, polygon), in any input order."""
    strokes = [_samples(kind, curve) for kind, curve in curves]
    ends = sorted((*stroke[at], i, at) for i, stroke in enumerate(strokes) for at in (0, -1))
    partner = {}
    for n, (x, y, i, at) in enumerate(ends):
        for x2, y2, j, at2 in ends[n + 1:]:
            if x2 - x > _JOIN:
                break
            if _near((x, y), (x2, y2)):
                if (i, at) in partner or (j, at2) in partner:
                    raise Unsupported(f"{what}: more than two outline curves meet at a point")
                partner[i, at], partner[j, at2] = (j, at2), (i, at)
    if len(partner) != len(ends):
        raise Unsupported(f"{what}: its outline isn't made of closed loops")
    loops, used = [], set()
    for first in range(len(curves)):
        if first in used:
            continue
        ids, polygon, i, at = [], [], first, 0
        while i not in used:
            used.add(i)
            ids.append(curves[i][1]["id"])
            stroke = strokes[i] if at == 0 else strokes[i][::-1]
            polygon += stroke[:-1]
            i, at = partner[i, -1 if at == 0 else 0]
        loops.append((ids, polygon))
    return loops


def _inside(point, polygon):
    x, y = point
    inside = False
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
    return inside


def _touch(a, b, c, d):
    """Whether segments ab and cd cross or come within the point tolerance."""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def apart(p, q, r):
        dx, dy = r[0] - q[0], r[1] - q[1]
        length2 = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((p[0] - q[0]) * dx + (p[1] - q[1]) * dy) / length2)) if length2 else 0.0
        return math.dist(p, (q[0] + t * dx, q[1] + t * dy))

    if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
        return True
    return min(apart(a, c, d), apart(b, c, d), apart(c, a, b), apart(d, a, b)) <= _JOIN


def _refuse_touching(loops):
    """`loops` is [(polygon, source, is_text)]. Sketch profiles may share edges with each other."""
    segments = []
    for n, (polygon, _source, _is_text) in enumerate(loops):
        for i, (a, b) in enumerate(zip(polygon, polygon[1:] + polygon[:1])):
            segments.append((min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1]), a, b, n, i))
    active = []
    for s in sorted(segments, key=lambda s: s[0]):
        active = [o for o in active if o[1] >= s[0] - _JOIN]
        for o in active:
            if o[2] > s[3] + _JOIN or o[3] < s[2] - _JOIN:
                continue
            (_p, source, is_text), (_q, other, other_text) = loops[s[6]], loops[o[6]]
            if not (is_text or other_text):
                continue
            if s[6] == o[6] and abs(s[7] - o[7]) in (0, 1, len(loops[s[6]][0]) - 1):
                continue
            if _touch(s[4], s[5], o[4], o[5]):
                raise Unsupported(f"the outlines of {source} touch or cross" if source == other
                                  else f"the outlines of {source} and {other} touch or cross")
        active.append(s)


def _regions(loops):
    """Even-odd fill: a loop inside an odd number of others is a hole of the innermost one."""
    boxes = [[f(p[i] for p in polygon) for f in (min, max) for i in (0, 1)] for _ids, polygon in loops]

    def holds(j, i):
        point = loops[i][1][0]
        return (i != j and boxes[j][0] < point[0] < boxes[j][2] and boxes[j][1] < point[1] < boxes[j][3]
                and _inside(point, loops[j][1]))

    around = [[j for j in range(len(loops)) if holds(j, i)] for i in range(len(loops))]
    regions = {i: [loops[i]] for i in range(len(loops)) if len(around[i]) % 2 == 0}
    for i, outside in enumerate(around):
        if i not in regions:
            regions[max(outside, key=lambda j: len(around[j]))].append(loops[i])
    return list(regions.values())


def _read(text):
    """The exact curves of a text in its sketch's axes, and what to call the text in a refusal."""
    text = native(text)
    what = "sketch text " + label(text)
    try:
        curves = items(text.asCurves())
        if not curves:
            raise Unsupported(f"{what}: Fusion gives no outline curves")
        curves = _in_sketch_axes(text, curves, what)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        raise Unsupported(f"{what}: Fusion couldn't give its outline curves") from None
    return curves, what


def _numbered(curves, start=0):
    return [(kind, dict(curve, id=f"x{start + n}")) for n, (kind, curve) in enumerate(curves, 1)]


def inner_spots(polygons):
    """Points (mm) strictly inside a region, on three lines across its outer loop, which comes first."""
    low, high = (f(p[1] for p in polygons[0]) for f in (min, max))
    for part in (0.5, 0.27, 0.77):
        y = low + (high - low) * part
        cuts = sorted((b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]
                      for polygon in polygons
                      for a, b in zip(polygon, polygon[1:] + polygon[:1]) if (a[1] > y) != (b[1] > y))
        width, x = max((right - left, (left + right) / 2) for left, right in zip(cuts[::2], cuts[1::2]))
        if width > _JOIN:
            yield [x, y]


def interior_points(text):
    """Points strictly inside the letters, in the sketch's axes in cm, one letter after another."""
    curves, what = _read(text)
    for region in _regions(_loops(_numbered(curves), what)):
        for x, y in inner_spots([polygon for _ids, polygon in region]):
            yield SimpleNamespace(x=x / 10, y=y / 10)


def text_profiles(profiles, tid, name, ctx, profile_refs):
    """A sketch of its own for an extrude of texts, or of texts and sketch profiles.

    It holds only what the extrude uses, so the letters can't split the regions other features
    pick in the source sketch. Returns (sketch, profile refs, the texts' words).
    """
    source_id = None
    drawn, refs, checked = [], [], []
    words = []
    for profile in profiles:
        parent = getattr(profile, "parentSketch", None)
        if type_name(profile) == "SketchText":
            sid = ctx.resolve(ctx.sketch_ids, parent) if parent is not None else None
            if sid is None:
                raise Unsupported("the text's sketch is not earlier in the timeline")
            curves, what = _read(profile)
            curves = _numbered(curves, sum(len(ids) for _w, text, found, _r in checked if text for ids, _p in found))
            loops = _loops(curves, what)
            words.append(label(profile))
            drawn += curves
            checked.append((what, True, loops, None))
        else:
            sid, [ref] = profile_refs(profile, ctx)
            known = {curve["id"]: (kind, curve) for kind in _KINDS
                     for curve in ctx.sketch_entries[sid].get(kind, [])}
            loops = []
            for loop in ref["loops"]:
                curves = [known[cid] for cid in loop["curves"]]
                chained = _loops(curves, "the sketch profile beside a text")
                if len(chained) != 1:
                    raise Unsupported("the sketch profile beside a text has a loop that isn't one closed chain")
                loops += chained
                drawn += [c for c in curves if all(c[1]["id"] != d[1]["id"] for d in drawn)]
            checked.append(("the sketch profile", False, loops, ref))
        if source_id not in (None, sid):
            raise Unsupported("profiles from more than one sketch")
        source_id = sid
    _refuse_touching([(polygon, what, is_text) for what, is_text, loops, _ref in checked for _ids, polygon in loops])
    for i, (what, is_text, loops, _ref) in enumerate(checked):
        for j, (other, other_text, others, _other_ref) in enumerate(checked):
            if i != j and (is_text or other_text) and any(
                    sum(_inside(polygon[0], outline) for _o, outline in others) % 2 for _ids, polygon in loops):
                raise Unsupported(f"{what} lies on the material of {other}")
    for _what, is_text, loops, ref in checked:
        if is_text:
            refs += [{"loops": [{"outer": n == 0, "curves": ids} for n, (ids, _polygon) in enumerate(region)]}
                     for region in _regions(loops)]
        else:
            refs.append(ref)
    sketch = {kind: [curve for found, curve in drawn if found == kind] for kind in _KINDS}
    # SolidCraft takes no id for a spline with its own knots: it names them s1, s2, ... as drawn.
    names = {curve["id"]: f"s{n}" for n, curve in enumerate(sketch["splines"], 1)}
    # The names of an ellipse and a conic count on their own, so here they stay plain splines.
    sketch["splines"] = [dict({key: value for key, value in curve.items()
                               if key not in ("ellipse", "conic", "fit_points")}, id=names[curve["id"]])
                         for curve in sketch["splines"]]
    refs = [dict(ref, loops=[dict(loop, curves=[names.get(cid, cid) for cid in loop["curves"]])
                             for loop in ref["loops"]]) for ref in refs]
    if not names:
        del sketch["splines"]
    source = ctx.sketch_entries[source_id]
    return dict(sketch, id=tid + "_text", name=f"{name} text outlines {', '.join(words)}", kind="sketch",
                suppressed=False, plane=source["plane"], points=[]), refs, words


# 8-point Gauss-Legendre on [-1, 1]: exact to degree 15, so for every B-spline up to degree 5.
_GAUSS = tuple((sign * node, weight) for node, weight in (
    (0.1834346424956498, 0.3626837833783620), (0.5255324099163290, 0.3137066458778873),
    (0.7966664774136267, 0.2223810344533745), (0.9602898564975363, 0.1012285362903763)) for sign in (-1, 1))


def _homogeneous(spline):
    weights = spline.get("weights") or [1.0] * len(spline["points"])
    return [[x * w, y * w, w] for (x, y), w in zip(spline["points"], weights)]


def _de_boor(degree, knots, control, span, u):
    d = [list(control[j]) for j in range(span - degree, span + 1)]
    for r in range(1, degree + 1):
        for j in range(degree, r - 1, -1):
            low = knots[j + span - degree]
            a = (u - low) / (knots[j + 1 + span - r] - low)
            d[j] = [(1 - a) * p + a * q for p, q in zip(d[j - 1], d[j])]
    return d[degree]


def _pieces(kind, curve):
    """The curve as smooth pieces (low, high, at), where at(t) is its point and its derivative."""
    if kind == "lines":
        (ax, ay), (bx, by) = curve["start"], curve["end"]
        yield 0.0, 1.0, lambda t: (ax + (bx - ax) * t, ay + (by - ay) * t, bx - ax, by - ay)
    elif kind in ("arcs", "circles"):
        cx, cy, r = *curve["center"], curve["radius_mm"]
        first, sweep = 0.0, 2 * math.pi
        if kind == "arcs":
            first = math.atan2(curve["start"][1] - cy, curve["start"][0] - cx)
            sweep = math.radians(curve["sweep_deg"])
        for n in range(8):
            yield n / 8, (n + 1) / 8, lambda t: (
                cx + r * math.cos(first + sweep * t), cy + r * math.sin(first + sweep * t),
                -r * sweep * math.sin(first + sweep * t), r * sweep * math.cos(first + sweep * t))
    else:
        degree, knots, control = curve["degree"], curve["knots"], _homogeneous(curve)
        slopes = [[degree * (b - a) / (knots[i + degree + 1] - knots[i + 1])
                   if knots[i + degree + 1] > knots[i + 1] else 0.0 for a, b in zip(control[i], control[i + 1])]
                  for i in range(len(control) - 1)]

        def on(span):
            def at(u):
                x, y, w = _de_boor(degree, knots, control, span, u)
                dx, dy, dw = _de_boor(degree - 1, knots[1:-1], slopes, span - 1, u)
                x, y = x / w, y / w
                return x, y, (dx - dw * x) / w, (dy - dw * y) / w
            return at

        # A rational span isn't a polynomial: cut it finer.
        cuts = 8 if curve.get("weights") else 1
        for span in range(degree, len(knots) - degree - 1):
            low, step = knots[span], (knots[span + 1] - knots[span]) / cuts
            if step > 0:
                for n in range(cuts):
                    yield low + step * n, low + step * (n + 1), on(span)


def _integrals(kind, curve):
    """Green's theorem along the curve: its share of the area and of both first moments."""
    total = [0.0, 0.0, 0.0]
    for low, high, at in _pieces(kind, curve):
        half = (high - low) / 2
        for node, weight in _GAUSS:
            x, y, dx, dy = at(low + half * (1 + node))
            for i, value in enumerate(((x * dy - y * dx) / 2, x * x * dy / 2, -y * y * dx / 2)):
                total[i] += half * weight * value
    return total


def _loop_integrals(curves, of=_integrals):
    """Area and first moments of a closed chain given in order, the area taken as positive. `of`
    gives a curve's share of them and of whatever else it adds behind them."""
    total, end = None, None
    for kind, curve in curves:
        sign = 1
        if kind != "circles":
            first, last = _samples(kind, curve)[0], _samples(kind, curve)[-1]
            if end is not None and not _near(first, end):
                sign, last = -1, first
            end = last
        values = [sign * v for v in of(kind, curve)]
        total = values if total is None else [t + v for t, v in zip(total, values)]
    return total if total[0] > 0 else [-v for v in total]


def outline_regions(sketch, refs):
    """Each region of the outline sketch: its curves, its exact area in mm2, and its centroid in mm."""
    known = {curve["id"]: (kind, curve) for kind in _KINDS for curve in sketch.get(kind, [])}
    regions = []
    for ref in refs:
        total, curves = [0.0, 0.0, 0.0], []
        for loop in ref["loops"]:
            # A sketch profile beside a text lists its curves in Fusion's order, which chains them.
            [(ids, _polygon)] = _loops([known[cid] for cid in loop["curves"]], "an outline loop")
            chain = [known[cid] for cid in ids]
            sign = 1 if loop["outer"] else -1
            total = [t + sign * v for t, v in zip(total, _loop_integrals(chain))]
            curves += chain
        area = total[0]
        if not area > 0:
            raise Unsupported("an outline region has no area")
        regions.append(dict(curves=curves, area=area, centroid=[total[1] / area, total[2] / area]))
    return regions


def _on_curve(point, kind, curve):
    """Whether the point is within Fusion's point tolerance, taken generously, of the curve."""
    tol = 100 * _JOIN
    if kind == "lines":
        (ax, ay), (bx, by) = curve["start"], curve["end"]
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((point[0] - ax) * dx + (point[1] - ay) * dy) / length2)) if length2 else 0.0
        return math.dist(point, (ax + t * dx, ay + t * dy)) <= tol
    if kind in ("arcs", "circles"):
        center = curve["center"]
        if abs(math.dist(point, center) - curve["radius_mm"]) > tol:
            return False
        if kind == "circles" or _near(point, curve["start"], tol) or _near(point, curve["end"], tol):
            return True
        first = math.atan2(curve["start"][1] - center[1], curve["start"][0] - center[0])
        turn = math.atan2(point[1] - center[1], point[0] - center[0]) - first
        sweep = math.radians(curve["sweep_deg"])
        return (turn if sweep > 0 else -turn) % (2 * math.pi) <= abs(sweep)
    # A spline lies inside the box of its control points.
    for i in (0, 1):
        if not min(p[i] for p in curve["points"]) - tol <= point[i] <= max(p[i] for p in curve["points"]) + tol:
            return False
    for low, high, at in _pieces(kind, curve):
        def apart(u):
            return math.dist(point, at(u)[:2])
        step = (high - low) / 32
        best = min((low + step * n for n in range(33)), key=apart)
        left, right = max(low, best - step), min(high, best + step)
        for _ in range(60):
            a, b = left + (right - left) / 3, right - (right - left) / 3
            left, right = (left, b) if apart(a) < apart(b) else (a, right)
        if apart(left) <= tol:
            return True
    return False


def check_text_faces(faces, regions, origin, x, y, normal, name):
    """One face at the depth for each outline region, with that region's area and centroid, and with
    every corner and edge of the face on that region's outline.

    `origin`, `x`, and `y` are the sketch's frame in cm. Each region's `at` is its centroid there.
    """
    if len(faces) != len(regions):
        raise Unsupported(f"EmbossFeature {name}: it made {len(faces)} faces at its depth for "
                          f"{len(regions)} outline regions")
    left = list(regions)
    for face in faces:
        area, center = float(face.area), units.vector3(face.centroid)

        def shift(region):
            apart = [c - r for c, r in zip(center, region["at"])]
            along = geometry.dot(apart, normal)
            return math.hypot(*(a - along * n for a, n in zip(apart, normal)))

        fits = [r for r in left if abs(area - r["area"] / 100) <= 1e-4 * r["area"] / 100 and shift(r) <= 1e-4]
        if not fits:
            raise Unsupported(f"EmbossFeature {name}: a face at its depth has the area and place of no "
                              "outline region")
        region = min(fits, key=shift)
        left.remove(region)
        edges = items(face.edges)
        if not edges:
            raise Unsupported(f"EmbossFeature {name}: a face at its depth has no edges to check")
        for point in [v.geometry for v in items(face.vertices)] + [e.pointOnEdge for e in edges]:
            delta = [a - b for a, b in zip(units.vector3(point), origin)]
            flat = [units.cm_to_mm(geometry.dot(delta, axis)) for axis in (x, y)]
            if not any(_on_curve(flat, kind, curve) for kind, curve in region["curves"]):
                raise Unsupported(f"EmbossFeature {name}: an edge of a face at its depth leaves the outline")
