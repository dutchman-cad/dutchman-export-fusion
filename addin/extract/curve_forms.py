"""Finds the plain form of an exact spline: an ellipse, a conic, or a curve through fit points.

SolidCraft can draw such a curve the way people draw it. The form is stated only when it gives the
curve that Fusion's NURBS gives; else the exact spline stays. No Fusion objects are changed here.
"""

import math

from . import units
from .common import items, type_name

# Fusion's own point tolerance, in mm.
SAME_MM = 1e-5


def weighted_lines(spline, weights):
    """Elevate each rational degree-one span to degree two in homogeneous coordinates.

    This preserves the parameterization as well as the curve. The target accepts unequal
    weights at degree two. No samples or fitted points take the place of the original curve.
    """
    points = spline["points"]
    if 2 * len(points) - 1 > 500:
        return None
    elevated, values = [points[0]], [weights[0]]
    for a, b, wa, wb in zip(points, points[1:], weights, weights[1:]):
        total = wa + wb
        if not math.isfinite(total):
            return None
        middle = [wa / total * x + wb / total * y for x, y in zip(a, b)]
        if not all(math.isfinite(v) for v in middle):
            return None
        elevated.extend([middle, b])
        values.extend([total / 2, wb])
    knots = spline["knots"]
    return dict(spline, degree=2, points=elevated, weights=values,
                knots=[knots[0]] * 3 + [k for k in knots[2:-2] for _ in range(2)] + [knots[-1]] * 3)


def _samples(spline):
    from .text import _samples as along
    return along("splines", spline)


def ellipse(curve, spline, failed=None):
    """{center, major, minor_radius} of a whole ellipse, or None."""
    if type_name(curve) != "SketchEllipse":
        return None
    try:
        center = units.point2_mm(curve.centerSketchPoint.geometry)
        major, minor = units.cm_to_mm(curve.majorAxisRadius), units.cm_to_mm(curve.minorAxisRadius)
        axis = curve.majorAxis
        length = math.hypot(axis.x, axis.y)
        ux, uy = axis.x / length, axis.y / length
    except Exception as why:  # Fusion may refuse any of these; the spline is still exact.
        if failed:
            failed(str(why))
        return None
    if not all(math.isfinite(v) for v in (major, minor, ux, uy)) or not major >= minor > SAME_MM:
        return None
    points = _samples(spline)
    if math.dist(points[0], points[-1]) > SAME_MM:
        return None
    turned = 0.0
    before = None
    for x, y in points:
        dx, dy = x - center[0], y - center[1]
        u, v = (dx * ux + dy * uy) / major, (dy * ux - dx * uy) / minor
        if abs(math.hypot(u, v) - 1) * major > SAME_MM:
            return None
        angle = math.atan2(v, u)
        if before is not None:
            turned += math.remainder(angle - before, 2 * math.pi)
        before = angle
    if abs(abs(turned) - 2 * math.pi) > 1e-6:
        return None
    return {"center": center, "major": [center[0] + major * ux, center[1] + major * uy], "minor_radius": minor}


def conic(curve, spline):
    """{start, end, apex, rho} of a conic curve, or None. A rational quadratic with one inner
    control point is that conic: the point is its apex, and its weight gives rho."""
    if type_name(curve) != "SketchConicCurve" or spline["degree"] != 2 or len(spline["points"]) != 3:
        return None
    start, apex, end = spline["points"]
    first, middle, last = spline.get("weights") or [1.0, 1.0, 1.0]
    weight = middle / math.sqrt(first * last)
    rho = weight / (1 + weight)
    if not 1e-6 < rho < 1 - 1e-6 or min(math.dist(start, apex), math.dist(apex, end), math.dist(start, end)) <= SAME_MM:
        return None
    return {"start": start, "end": end, "apex": apex, "rho": rho}


def _natural(points):
    """The curve SolidCraft draws through fit points, as a function of the piece and the part of it:
    cubic pieces with the chord lengths as parameters, and no bend at the two ends."""
    n = len(points) - 1
    h = [math.dist(a, b) for a, b in zip(points, points[1:])]
    if n < 1 or min(h) <= SAME_MM:
        return None
    bend = []
    for axis in (0, 1):
        p = [q[axis] for q in points]
        c, d = [0.0] * (n + 1), [0.0] * (n + 1)
        for i in range(1, n):
            right = 6 * ((p[i + 1] - p[i]) / h[i] - (p[i] - p[i - 1]) / h[i - 1])
            pivot = 2 * (h[i - 1] + h[i]) - h[i - 1] * c[i - 1]
            c[i], d[i] = h[i] / pivot, (right - h[i - 1] * d[i - 1]) / pivot
        m = [0.0] * (n + 1)
        for i in range(n - 1, 0, -1):
            m[i] = d[i] - c[i] * m[i + 1]
        bend.append(m)

    def at(i, part):
        out = []
        for axis in (0, 1):
            m, a, b = bend[axis], points[i][axis], points[i + 1][axis]
            left = 1 - part
            out.append(left * a + part * b
                       + h[i] ** 2 / 6 * ((left ** 3 - left) * m[i] + (part ** 3 - part) * m[i + 1]))
        return out
    return at


def fit_points(curve, spline, failed=None):
    """The fit points of a fitted spline when SolidCraft draws the same curve through them, else None."""
    if type_name(curve) != "SketchFittedSpline":
        return None
    try:
        points = [units.point2_mm(p.geometry) for p in items(curve.fitPoints)]
    except Exception as why:
        if failed:
            failed(str(why))
        return None
    if not 2 <= len(points) <= 50 or (math.dist(points[0], spline["points"][0]) > SAME_MM
                                      or math.dist(points[-1], spline["points"][-1]) > SAME_MM):
        return None
    at = _natural(points)
    if at is None:
        return None
    return points if _same_pieces(at, len(points) - 1, spline) else None


def _same_pieces(at, count, spline):
    """Whether each piece between two fit points is one piece of the exact spline, point for point."""
    from .text import _pieces
    pieces = list(_pieces("splines", spline))
    if len(pieces) != count:
        return False
    for i, (low, high, exact) in enumerate(pieces):
        for part in range(9):
            if math.dist(at(i, part / 8), exact(low + (high - low) * part / 8)[:2]) > SAME_MM:
                return False
    return True
