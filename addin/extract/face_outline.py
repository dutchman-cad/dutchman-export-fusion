"""The outline of a flat model face as exact sketch curves.

An edge of a flat face can be a spline, an ellipse, or a part of either. A spline keeps its own
degree, knots, control points, and weights, cut to the part that the edge uses. A part of an ellipse
is a rational spline of degree 2, which holds it exactly. The curves of every loop then have to
close, and the loops have to enclose the area that Fusion states for the face.
"""

import math
from bisect import bisect_left, bisect_right
from types import SimpleNamespace

from . import geometry, region, units
from .common import curve_weights, items, type_name
from .features import _FUSION_POINT_MM, Unsupported
from .sketch import _exact_spline
from .text import _arc_point, _integrals, _on_curve

ELLIPSES = ("Ellipse3D", "EllipticalArc3D")
FREE = (*ELLIPSES, "NurbsCurve3D")
_KINDS = ("lines", "arcs", "circles", "splines")
_TURN = 2 * math.pi
# How far the enclosed area may be from the one that Fusion states, as a share of it.
_AREA_SHARE = 1e-4
_READ_ERRORS = (AttributeError, RuntimeError, TypeError, ValueError)


def _refuse(kind, why):
    raise Unsupported(f"model face profile boundary geometry {kind}: {why}")


def _ends(edge, project):
    """Both ends of the edge in the sketch, or None when Fusion gives none."""
    try:
        ends = [edge.startVertex.geometry, edge.endVertex.geometry]
    except _READ_ERRORS:
        try:
            ok, *ends = edge.evaluator.getEndPoints()
        except _READ_ERRORS:
            return None
        if not ok:
            return None
    return [project(point) for point in ends]


def _middle(edge, project):
    """A point on the edge in the sketch, or None when Fusion gives none."""
    try:
        point = edge.pointOnEdge
    except _READ_ERRORS:
        return None
    return None if point is None else project(point)


def _sweep(edge, project, kind, angle_at, first, last):
    """The signed angle from `first` to `last` on the side where the edge's own point lies."""
    middle = _middle(edge, project)
    if middle is None:
        _refuse(kind, "Fusion gives no point on the edge, so it isn't known which part of the curve it is")
    whole, at = (last - first) % _TURN, (angle_at(middle) - first) % _TURN
    if min(at, _TURN - at, abs(whole - at)) < 1e-9:
        _refuse(kind, "the point that Fusion gives on the edge is one of its ends, so it isn't known "
                      "which part of the curve it is")
    return whole if at < whole else whole - _TURN


# Circles

def circle_part(edge, center, radius, project, reach):
    """The start, end, and sweep of an edge that is only a part of its circle, or None for a whole one."""
    ends = _ends(edge, project)
    if ends is None or math.dist(*ends) <= region.JOIN_MM:
        return None

    def angle_at(point):
        off = abs(math.dist(point, center) - radius)
        if off > reach:
            _refuse("Circle3D", f"a point of the edge is {off:.2g} mm off the circle")
        return math.atan2(point[1] - center[1], point[0] - center[0])

    first, last = map(angle_at, ends)
    sweep = _sweep(edge, project, "Circle3D", angle_at, first, last)
    start, end = ([center[0] + radius * math.cos(a), center[1] + radius * math.sin(a)] for a in (first, last))
    return {"start": start, "end": end, "sweep_deg": math.degrees(sweep)}


# Ellipses

def _ellipse(edge, curve, kind, project, axes, reach):
    """The control points, weights, and knots of an edge on an ellipse.

    Its ends come from the edge and not from the curve's angles, which could be counted along the
    ellipse or as seen from its center.
    """
    x, y, normal = axes
    try:
        center = project(curve.center)
        across = geometry.normalize(units.vector3(curve.normal))
        along = geometry.normalize(units.vector3(curve.majorAxis))
        major, minor = units.cm_to_mm(curve.majorRadius), units.cm_to_mm(curve.minorRadius)
    except _READ_ERRORS:
        _refuse(kind, "Fusion doesn't give its center, axes, and radii")
    if not (math.isfinite(major) and math.isfinite(minor) and major > 0 and minor > 0):
        _refuse(kind, f"its radii are {major:g} and {minor:g} mm")
    if abs(abs(geometry.dot(across, normal)) - 1) > 1e-8 or abs(geometry.dot(along, normal)) > 1e-8:
        _refuse(kind, "it leaves the plane of the face")
    u = geometry.normalize([geometry.dot(along, x), geometry.dot(along, y)])

    def point_at(angle, out=1.0):
        a, b = major * math.cos(angle) * out, minor * math.sin(angle) * out
        return [center[0] + a * u[0] - b * u[1], center[1] + a * u[1] + b * u[0]]

    def angle_at(point):
        dx, dy = point[0] - center[0], point[1] - center[1]
        angle = math.atan2((dy * u[0] - dx * u[1]) / minor, (dx * u[0] + dy * u[1]) / major)
        off = math.dist(point, point_at(angle))
        if off > reach:
            _refuse(kind, f"a point of the edge is {off:.2g} mm off the ellipse")
        return angle

    ends = _ends(edge, project)
    if ends is None and kind != "Ellipse3D":
        _refuse(kind, "Fusion doesn't give the ends of the edge")
    closed = ends is None or math.dist(*ends) <= region.JOIN_MM
    first = angle_at(ends[0]) if ends else 0.0
    sweep = _TURN if closed else _sweep(edge, project, kind, angle_at, first, angle_at(ends[1]))
    # A conic of at most a quarter turn: its middle control point is where the tangents meet.
    count = max(1, math.ceil(abs(sweep) / (math.pi / 2) - 1e-9))
    step = sweep / count
    weight = math.cos(step / 2)
    points, weights = [point_at(first)], [1.0]
    for i in range(count):
        points += [point_at(first + step * (i + 0.5), 1 / weight), point_at(first + step * (i + 1))]
        weights += [weight, 1.0]
    if closed:
        points[-1] = list(points[0])
    knots = [0.0] * 3 + [float(i) for i in range(1, count) for _ in range(2)] + [float(count)] * 3
    return 2, knots, points, weights


# Splines. Control points are homogeneous here: [x * w, y * w, w].

def _repeat(degree, knots, control, u):
    """Insert the knot `u` until it repeats `degree` times (Boehm). The curve stays the same."""
    while knots.count(u) < degree:
        last, there = bisect_right(knots, u) - 1, knots.count(u)

        def mixed(i):
            part = (u - knots[i]) / (knots[i + degree] - knots[i])
            return [(1 - part) * a + part * b for a, b in zip(control[i - 1], control[i])]

        control = [control[i] if i <= last - degree else control[i - 1] if i > last - there else mixed(i)
                   for i in range(len(control) + 1)]
        knots = knots[:last + 1] + [u] + knots[last + 1:]
    return knots, control


def _cut(degree, knots, control, low, high):
    """The part of a spline from `low` to `high`, with a clamped knot vector."""
    near = 1e-10 * (knots[-1] - knots[0])
    low, high = (min(knots, key=lambda k: abs(k - u)) if min(abs(k - u) for k in knots) <= near else u
                 for u in (low, high))
    for u in (low, high):
        knots, control = _repeat(degree, knots, control, u)
    first, last = bisect_right(knots, low) - 1, bisect_left(knots, high)
    return ([low] * (degree + 1) + knots[first + 1:last] + [high] * (degree + 1),
            control[first - degree:last])


def _flat(control):
    return [control[0] / control[2], control[1] / control[2]]


def _joined(degree, one, other):
    """Two clamped parts as one spline. The second one starts where the first one ends."""
    (knots, control), (knots2, control2) = one, other
    scale, shift = control[-1][2] / control2[0][2], knots[-1] - knots2[0]
    return (knots[:-1] + [k + shift for k in knots2[degree + 1:]],
            control + [[v * scale for v in point] for point in control2[1:]])


def _lowered(piece):
    """A Bezier piece as the one of a degree less that it was raised from, or None when it's not one."""
    degree = len(piece) - 1
    found = [piece[0]]
    for i in range(1, degree):
        found.append([(degree * p - i * q) / (degree - i) for p, q in zip(piece[i], found[-1])])
    scale = max(abs(v) for point in piece for v in point)
    return found if geometry.close(found[-1], piece[-1], 1e-10 * scale) else None


def _as_conics(degree, knots, control):
    """The same weighted spline at degree 2, which SolidCraft holds, or None when it has no such form.
    A part of a circle or an ellipse can be stated at a higher degree than it needs."""
    marks = sorted(set(knots))
    for u in marks[1:-1]:
        knots, control = _repeat(degree, knots, control, u)
    if len(control) != degree * (len(marks) - 1) + 1:
        return None
    points = control[:1]
    for at in range(0, len(control) - 1, degree):
        piece = control[at:at + degree + 1]
        if degree == 1:
            piece = [piece[0], [(a + b) / 2 for a, b in zip(*piece)], piece[1]]
        while piece is not None and len(piece) > 3:
            piece = _lowered(piece)
        if piece is None or piece[1][2] <= 0:
            return None
        points = points + [piece[1], control[at + degree]]
    return 2, marks[:1] * 3 + [u for u in marks[1:-1] for _ in range(2)] + marks[-1:] * 3, points


def _gap(control, ends):
    """How far the ends of the spline are from the ends of the edge, whichever way it runs."""
    first, last = _flat(control[0]), _flat(control[-1])
    return min(max(math.dist(first, a), math.dist(last, b)) for a, b in (ends, ends[::-1]))


def _spline(edge, curve, kind, project, reach):
    """The degree, knots, control points, and weights of an edge on a spline, cut to the edge."""
    points = [project(point) for point in items(curve.controlPoints)]
    degree, knots = int(curve.degree), [float(k) for k in curve.knots]
    count = len(points)
    if degree < 1 or count <= degree or len(knots) != count + degree + 1:
        _refuse(kind, f"Fusion gives {len(knots)} knots for {count} control points of degree {degree}, "
                      f"and only {count + degree + 1} knots state the curve")
    if (not all(math.isfinite(v) for v in (*knots, *(v for point in points for v in point)))
            or knots != sorted(knots) or not knots[degree] < knots[count]):
        _refuse(kind, "its knots or control points aren't usable numbers")
    weights = curve_weights(curve) if curve.isRational else [1.0] * count
    if len(weights) != count or any(not math.isfinite(w) or w <= 0 for w in weights):
        _refuse(kind, "Fusion doesn't give one positive weight for each control point")
    control = [[x * w, y * w, w] for (x, y), w in zip(points, weights)]
    ends = _ends(edge, project)
    if ends is None:
        _refuse(kind, "Fusion doesn't give the ends of the edge, so it isn't known which part of the spline it is")
    # An unclamped spline, such as a periodic one, is stated from the first of these knots to the second.
    low, high = knots[degree], knots[count]
    found = _cut(degree, knots, control, low, high)
    if _gap(found[1], ends) > reach:
        found = _part(edge, kind, degree, knots, control, low, high, found[1])
        gap = _gap(found[1], ends)
        if gap > reach:
            _refuse(kind, f"cut to the range of the edge, its ends are {gap:.2g} mm from the ends of the edge")
    knots, control = found
    uneven = any(w != weights[0] for w in weights)
    if uneven and degree != 2:
        degree, knots, control = _as_conics(degree, knots, control) or (degree, knots, control)
    return degree, knots, [_flat(point) for point in control], [p[2] for p in control] if uneven else None


def _part(edge, kind, degree, knots, control, low, high, whole):
    """The spline cut to the parameter range that Fusion states for the edge."""
    try:
        ok, start, end = edge.evaluator.getParameterExtents()
        start, end = float(start), float(end)
    except _READ_ERRORS:
        ok = False
    if not ok:
        _refuse(kind, "the edge is a part of the spline, and Fusion doesn't state which one")
    turn = high - low
    near = 1e-9 * turn
    closed = math.dist(_flat(whole[0]), _flat(whole[-1])) <= _FUSION_POINT_MM
    if closed:  # The range may be stated a turn further on.
        shift = -turn if start >= high - near else turn if start < low - near else 0.0
        start, end = start + shift, end + shift
    if not (low - near <= start < min(end, high) - near
            and (end <= high + near or closed and end - start <= turn + near)):
        _refuse(kind, f"the edge runs from {start:g} to {end:g}, and the spline from {low:g} to {high:g}")
    start = max(start, low)
    if end <= high + near:
        return _cut(degree, knots, control, start, min(end, high))
    # The edge runs on over the seam of a closed spline.
    return _joined(degree, _cut(degree, knots, control, start, high),
                   _cut(degree, knots, control, low, end - turn))


def free_curve(edge, curve, project, axes, reach, eid):
    """The sketch spline for an edge on a spline or an ellipse. `project` takes a point of the face
    into the sketch, whose x, y, and normal are `axes`."""
    kind = type_name(curve)
    if kind in ELLIPSES:
        degree, knots, points, weights = _ellipse(edge, curve, kind, project, axes, reach)
    else:
        degree, knots, points, weights = _spline(edge, curve, kind, project, reach)
    if any(math.dist(a, b) < 1e-9 for a, b in zip(points, points[1:])):
        _refuse(kind, "two control points in a row are in one place, which sketch.spline.control_knots doesn't take")
    # The same limits as for a spline that is drawn in a sketch.
    stated = SimpleNamespace(
        objectType="adsk::core::NurbsCurve3D", degree=degree, knots=knots, isPeriodic=False,
        isRational=weights is not None, getData=lambda: (True, None, None, None, True, weights, False),
        controlPoints=[SimpleNamespace(x=x / units.CM_TO_MM, y=y / units.CM_TO_MM, z=0.0) for x, y in points])
    row, why = _exact_spline(SimpleNamespace(geometry=stated, isConstruction=False), eid)
    if row is None:
        _refuse(kind, why)
    middle = _middle(edge, project)
    if middle is not None and not _on_curve(middle, "splines", row):
        _refuse(kind, "the point that Fusion gives on the edge isn't on the curve that would be written")
    return row


# The whole outline

def _row_ends(kind, row):
    """Both ends of a sketch curve, or () for a closed one."""
    if kind == "circles":
        return ()
    if kind == "splines":
        ends = tuple(row["points"][0]), tuple(row["points"][-1])
        return () if math.dist(*ends) <= _FUSION_POINT_MM else ends
    # The end that the sweep leads to, which is the one that is drawn.
    return tuple(row["start"]), tuple(row["end"] if kind == "lines" else _arc_point(row, 1.0))


def _chain(curves):
    """The curves of one loop as (kind, row, whether it runs from its start to its end), in order.
    None when lines, arcs, and circles touch in a way that doesn't tell the order."""
    free = any(kind == "splines" for kind, _row in curves)
    ends = [_row_ends(kind, row) for kind, row in curves]
    if len(curves) == 1 and not ends[0]:
        return [(*curves[0], True)]
    partner, left, crowded = region._pair(ends)
    # SolidCraft joins the ends of lines and arcs over a wider gap than the end of a spline.
    gaps = [math.dist(ends[i][at], ends[j][at2]) for (i, at), (j, at2) in partner.items()
            if "splines" in (curves[i][0], curves[j][0])]
    gaps = [gap for gap in gaps if gap > _FUSION_POINT_MM]
    gaps += [min(math.dist((x, y), (u, v)) for u, v, j, at2 in left if (j, at2) != (i, at))
             for x, y, i, at in left]
    if gaps:
        raise Unsupported(f"model face profile: the edges of a loop don't meet: there is a gap of {max(gaps):.3g} mm")
    found, i, at = [], 0, 0
    if not crowded and all(ends):
        seen = set()
        while i not in seen:
            seen.add(i)
            found.append((*curves[i], at == 0))
            i, at = partner[i, 1 - at]
    if len(found) == len(curves):
        return found
    if free:
        raise Unsupported("model face profile: a loop with a spline or an ellipse touches itself, so it isn't "
                          "certain which way round it goes")
    return None


def _area(chain):
    """The area that a chain of curves encloses, in mm2 (Green's theorem along the exact curves)."""
    total, corners = 0.0, []
    for kind, row, forward in chain:
        part = _integrals(kind, row)[0]
        total += part if forward else -part
        ends = _row_ends(kind, row)
        corners.append(ends if forward else ends[::-1])
    if all(corners):  # what the tiny gaps between the ends add
        for (_start, a), (b, _end) in zip(corners, corners[1:] + corners[:1]):
            total += (a[0] * b[1] - b[0] * a[1]) / 2
    return abs(total)


def check(face, sketch, loops):
    """Refuse an outline whose loops don't close, or don't enclose the area Fusion states for the face."""
    rows = {row["id"]: (kind, row) for kind in _KINDS for row in sketch.get(kind, [])}
    chains = [(loop["outer"], _chain([rows[eid] for eid in loop["curves"]])) for loop in loops]
    free = any(rows[eid][0] == "splines" for loop in loops for eid in loop["curves"])
    try:
        stated = float(face.area) * units.CM2_TO_MM2
    except _READ_ERRORS:
        if free:
            raise Unsupported("model face profile: Fusion doesn't state the area of the face, so its outline "
                              "with a spline or an ellipse can't be checked") from None
        return
    if any(chain is None for _outer, chain in chains):
        return
    area = sum(_area(chain) if outer else -_area(chain) for outer, chain in chains)
    if not abs(area - stated) <= max(_AREA_SHARE * abs(stated), 1e-6):
        raise Unsupported(f"model face profile: its outline encloses {area:.9g} mm2, and Fusion states {stated:.9g} mm2 "
                          f"for the face, a difference of {abs(area - stated):.3g} mm2")


# Outlines of several faces in one sketch

def _same(one, other):
    """Whether two rows are the same spline, in either direction."""
    if one["degree"] != other["degree"] or len(one["points"]) != len(other["points"]):
        return False
    knots, points = other["knots"], other["points"]
    weights = other.get("weights") or [1.0] * len(points)
    turned = [knots[0] + knots[-1] - k for k in reversed(knots)], points[::-1], weights[::-1]
    own = one.get("weights") or [1.0] * len(points)
    return any(geometry.close(one["knots"], k, 1e-9) and geometry.close(own, w, 1e-9)
               and all(geometry.close(a, b, 1e-9) for a, b in zip(one["points"], p))
               for k, p, w in ((knots, points, weights), turned))


def merge_splines(sketch):
    """Keep a spline that two faces share once. Returns the new id of every spline: SolidCraft takes
    no id for a spline with its own knots, and names them s1, s2, and so on as they are drawn."""
    kept, stands_for = [], {}
    for row in sketch.get("splines", []):
        same = next((other for other in kept if _same(other, row)), None)
        if same is None:
            kept.append(row)
            same = row
        stands_for[row["id"]] = same
    for number, row in enumerate(kept, 1):
        row["id"] = f"s{number}"
    if kept:
        sketch["splines"] = kept
    return {eid: row["id"] for eid, row in stands_for.items()}
