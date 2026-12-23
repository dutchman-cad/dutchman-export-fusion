"""Plain geometry helpers. No Fusion objects in here."""

import math

TOL = 1e-9


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]


def negate(v):
    return [-x for x in v]


def normalize(v):
    n = math.sqrt(dot(v, v))
    if n < TOL:
        return list(v)
    return [x / n for x in v]


def close(a, b, tol=1e-6):
    return len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


def arc_sweep_deg(center, start, end, normal_z=1.0):
    """Signed sweep of an arc from `start` to `end` around `center`, in degrees.

    Sketch points are seen along the sketch's own axes. A Fusion arc runs
    counter-clockwise about its own normal, so with a normal pointing the other
    way (normal_z < 0) it runs clockwise as drawn: the sweep is negative.
    """
    a0 = math.atan2(start[1] - center[1], start[0] - center[0])
    a1 = math.atan2(end[1] - center[1], end[0] - center[0])
    if normal_z >= 0:
        sweep = (a1 - a0) % (2 * math.pi)
        sign = 1.0
    else:
        sweep = (a0 - a1) % (2 * math.pi)
        sign = -1.0
    if sweep < 1e-12:
        sweep = 2 * math.pi
    return sign * math.degrees(sweep)


# The standard planes in SolidCraft's convention: (x_dir, y_dir, normal).
_STANDARD = {
    "XY": ([1, 0, 0], [0, 1, 0], [0, 0, 1]),
    "XZ": ([1, 0, 0], [0, 0, -1], [0, 1, 0]),
    "YZ": ([0, 1, 0], [0, 0, 1], [1, 0, 0]),
}


def classify_plane(origin, x_dir, y_dir):
    """Return (name, offset_mm) when the plane is an origin plane, else (None, 0.0).

    The origin must lie on the plane's normal through the model origin.
    """
    x = normalize(x_dir)
    y = normalize(y_dir)
    for name, (sx, sy, sn) in _STANDARD.items():
        if close(x, sx, 1e-6) and close(y, sy, 1e-6):
            offset = dot(origin, sn)
            in_plane = [o - offset * n for o, n in zip(origin, sn)]
            if all(abs(c) < 1e-6 for c in in_plane):
                return name, offset
    return None, 0.0


def free_points(points, occupied, tol=1e-6):
    """Keep the (id, [x, y]) points that no other sketch entity uses."""
    keep = []
    for pid, pos in points:
        if not any(close(pos, o, tol) for o in occupied):
            keep.append((pid, pos))
    return keep


def extrude_extent(kind, d1_mm=None, d2_mm=None, symmetric_full_length=True, through_direction="positive"):
    """The neutral extent of an extrude.

    kind is one of: "one_side" (signed distance in d1_mm; a negative distance
    goes against the sketch normal), "symmetric", "two_sides" (d1 on the
    positive side, d2 on the other, neither of them negative), "through_all".
    Returns None for a kind that has no neutral form.
    """
    if kind == "one_side":
        if d1_mm is None or d1_mm == 0:
            return None
        return {
            "type": "distance",
            "distance_mm": abs(d1_mm),
            "direction": "positive" if d1_mm > 0 else "negative",
        }
    if kind == "symmetric":
        if d1_mm is None or d1_mm == 0:
            return None
        total = abs(d1_mm) if symmetric_full_length else 2 * abs(d1_mm)
        return {"type": "distance", "distance_mm": total, "direction": "symmetric"}
    if kind == "two_sides":
        if not d1_mm or not d2_mm or d1_mm < 0 or d2_mm < 0:
            return None
        return {"type": "two_sides", "distance_mm": d1_mm, "distance2_mm": d2_mm}
    if kind == "through_all":
        return {"type": "through_all", "direction": through_direction}
    return None
