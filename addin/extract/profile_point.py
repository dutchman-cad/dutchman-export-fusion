"""Interior profile picks in sketch centimeters, using trimmed curve strokes."""

import heapq
import math

from .common import items, type_name

# Allow for the stroke's chord error both in clearance and containment.
ERROR = 1e-6  # cm (0.00001 mm)
KEEP = 0.005  # cm (0.05 mm)
MINIMUM = 0.0001  # cm (0.001 mm)


def boundary(profile):
    """Read closed loops; an unavailable evaluator leaves the existing pick alone."""
    segments, error = [], 0.0
    try:
        for loop in items(profile.profileLoops):
            ends = []
            for curve in items(loop.profileCurves):
                geometry = curve.geometry
                error = max(error, 0 if type_name(geometry) == "Line3D" else ERROR)
                evaluator = geometry.evaluator
                ok, low, high = evaluator.getParameterExtents()
                if not ok:
                    return None
                ok, points = evaluator.getStrokes(low, high, ERROR)
                if not ok or len(points) < 2:
                    return None
                points = [(float(p.x), float(p.y)) for p in points]
                if not all(math.isfinite(v) for p in points for v in p):
                    return None
                segments.extend(zip(points, points[1:]))
                ends.extend((points[0], points[-1]))
            if not ends or any(not any(i != j and math.dist(a, b) <= ERROR
                                       for j, b in enumerate(ends)) for i, a in enumerate(ends)):
                return None
    except Exception:  # Fusion can refuse any property while a profile is rolled back.
        return None
    return Boundary(segments, error) if segments else None


class Boundary(list):
    """A small bounding tree keeps curved profiles cheap to query."""

    def __init__(self, segments, error):
        super().__init__(segments)
        self.error = error
        self.tree = self._tree(segments)

    @staticmethod
    def _tree(segments):
        xs = [p[0] for segment in segments for p in segment]
        ys = [p[1] for segment in segments for p in segment]
        bounds = (min(xs), min(ys), max(xs), max(ys))
        if len(segments) <= 8:
            return bounds, segments, None
        axis = 0 if bounds[2] - bounds[0] >= bounds[3] - bounds[1] else 1
        segments = sorted(segments, key=lambda pair: pair[0][axis] + pair[1][axis])
        middle = len(segments) // 2
        return bounds, Boundary._tree(segments[:middle]), Boundary._tree(segments[middle:])


def clearance(segments, point):
    """Signed distance to all boundaries; even-odd parity includes holes."""
    x, y = point

    def box_distance(node):
        left, bottom, right, top = node[0]
        return max(left - x, 0, x - right) ** 2 + max(bottom - y, 0, y - top) ** 2

    def nearest(node, best):
        if box_distance(node) >= best:
            return best
        if node[2] is not None:
            first, second = sorted(node[1:], key=box_distance)
            return nearest(second, nearest(first, best))
        for (ax, ay), (bx, by) in node[1]:
            dx, dy = bx - ax, by - ay
            length2 = dx * dx + dy * dy
            t = max(0, min(1, ((x - ax) * dx + (y - ay) * dy) / length2)) if length2 else 0
            best = min(best, (x - ax - t * dx) ** 2 + (y - ay - t * dy) ** 2)
        return best

    def crossings(node):
        left, bottom, right, top = node[0]
        if y < bottom or y >= top or x >= right:
            return 0
        if node[2] is not None:
            return crossings(node[1]) + crossings(node[2])
        return sum(1 for (ax, ay), (bx, by) in node[1]
                   if (ay > y) != (by > y) and x < ax + (bx - ax) * (y - ay) / (by - ay))

    return math.sqrt(nearest(segments.tree, math.inf)) * (1 if crossings(segments.tree) % 2 else -1)


def choose(profile, preferred=None):
    """Return (point, too_narrow). Preserve a safe preferred point exactly.

    A best-first subdivision searches the bounding rectangle for maximum signed
    clearance. Distance changes by at most the distance traveled, so a cell's
    half diagonal bounds how much better it could be. Stop within one percent of the best clearance, or the
    stroke error for very narrow regions. Tie order is fixed by coordinates.
    Failure to read a boundary is different from finding a region too narrow.
    """
    segments = boundary(profile)
    if segments is None:
        return preferred, False
    if preferred is not None and clearance(segments, preferred) - segments.error >= KEEP:
        return preferred, False
    xs = [p[0] for segment in segments for p in segment]
    ys = [p[1] for segment in segments for p in segment]
    best, point, cells = -math.inf, None, []
    # No inscribed circle can be wider than the profile's bounding rectangle.
    ceiling = min(max(xs) - min(xs), max(ys) - min(ys)) / 2

    def cell(left, bottom, right, top):
        nonlocal best, point
        x, y = (left + right) / 2, (bottom + top) / 2
        room = clearance(segments, (x, y))
        if room > best:
            best, point = room, [x, y]
        bound = min(ceiling, room + math.hypot(right - left, top - bottom) / 2)
        heapq.heappush(cells, (-bound, left, bottom, right, top))

    cell(min(xs), min(ys), max(xs), max(ys))
    while cells:
        negative, left, bottom, right, top = heapq.heappop(cells)
        if -negative <= best + max(ERROR, best * 0.01):
            continue
        # Rectangular cells avoid a large grid just to find a long, thin slot.
        if right - left >= top - bottom:
            middle = (left + right) / 2
            cell(left, bottom, middle, top)
            cell(middle, bottom, right, top)
        else:
            middle = (bottom + top) / 2
            cell(left, bottom, right, middle)
            cell(left, middle, right, top)
    if best - segments.error < MINIMUM:
        return preferred, True
    return point, False
