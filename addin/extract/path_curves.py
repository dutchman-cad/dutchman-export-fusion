"""A chain of curves measured by its true length: lines, arcs, and NURBS curves.

No Fusion objects in here. Every length has the unit of the points that go in.
"""

import bisect
import math

from . import geometry

# The points and weights of the 8-point Gauss rule on [-1, 1], for one half of it.
_GAUSS = ((0.1834346424956498, 0.3626837833783620), (0.5255324099163290, 0.3137066458778873),
          (0.7966664774136267, 0.2223810344533745), (0.9602898564975363, 0.1012285362903763))


def _along(a, b, t):
    return [p + t * (q - p) for p, q in zip(a, b)]


class Line:
    def __init__(self, a, b):
        self.a, self.b = list(a), list(b)
        self.length = math.dist(a, b)

    def at(self, s):
        """The point and the unit tangent `s` along the piece."""
        way = geometry.normalize([q - p for p, q in zip(self.a, self.b)])
        return [p + s * v for p, v in zip(self.a, way)], way

    def reversed(self):
        return Line(self.b, self.a)


class Arc:
    """A right-hand turn by `sweep` (positive, in radians) from `start` about `axis` through `center`."""

    def __init__(self, center, start, axis, sweep):
        self.center, self.start, self.axis, self.sweep = list(center), list(start), geometry.normalize(axis), sweep
        self.out = [p - c for p, c in zip(start, center)]
        self.radius = math.sqrt(geometry.dot(self.out, self.out))
        self.side = geometry.cross(self.axis, self.out)
        self.length = self.radius * sweep

    def at(self, s):
        c, d = math.cos(s / self.radius), math.sin(s / self.radius)
        point = [m + c * u + d * v for m, u, v in zip(self.center, self.out, self.side)]
        return point, geometry.normalize([c * v - d * u for u, v in zip(self.out, self.side)])

    def reversed(self):
        return Arc(self.center, self.at(self.length)[0], geometry.negate(self.axis), self.sweep)


class Nurbs:
    """A NURBS curve over the whole range that its knots give it."""

    def __init__(self, points, degree, knots, weights=None):
        weights = weights or [1.0] * len(points)
        self.degree, self.knots, self.backward = degree, list(knots), False
        self.points = [[w * v for v in p] + [w] for p, w in zip(points, weights)]
        low, high = knots[degree], knots[len(points)]
        breaks = sorted({k for k in knots if low <= k <= high})
        # Parameter and length at the start of each part, short enough for one step of the rule.
        self.stops, self.lengths = [low], [0.0]
        for a, b in zip(breaks, breaks[1:]):
            self._measure(a, b, self._gauss(a, b), 0)
        self.length = self.lengths[-1]

    def _measure(self, a, b, whole, depth):
        middle = (a + b) / 2
        halves = self._gauss(a, middle), self._gauss(middle, b)
        # A cusp converges slowly, so the parts stop getting shorter at some depth.
        if depth >= 30 or depth >= 2 and abs(sum(halves) - whole) <= 1e-13 + 1e-12 * whole:
            for stop, length in zip((middle, b), halves):
                self.stops.append(stop)
                self.lengths.append(self.lengths[-1] + length)
            return
        self._measure(a, middle, halves[0], depth + 1)
        self._measure(middle, b, halves[1], depth + 1)

    def _gauss(self, a, b):
        middle, half = (a + b) / 2, (b - a) / 2
        return half * sum(w * (self._speed(middle - x * half) + self._speed(middle + x * half)) for x, w in _GAUSS)

    def _speed(self, t):
        _, d = self._point(t)
        return math.sqrt(geometry.dot(d, d))

    def _point(self, t):
        """The point at parameter `t` and its derivative, by de Boor's rule."""
        p, u = self.degree, self.knots
        k = min(max(bisect.bisect_right(u, t) - 1, p), len(self.points) - 1)
        while u[k] == u[k + 1]:  # at the very end, take the last part that has a length
            k -= 1
        d = [list(self.points[j + k - p]) for j in range(p + 1)]
        slope = [[0.0] * 4 for _ in d]
        for r in range(1, p + 1):
            for j in range(p, r - 1, -1):
                low, high = u[j + k - p], u[j + 1 + k - r]
                f = (t - low) / (high - low)
                slope[j] = [(1 - f) * a + f * b + (y - x) / (high - low)
                            for a, b, x, y in zip(slope[j - 1], slope[j], d[j - 1], d[j])]
                d[j] = [(1 - f) * x + f * y for x, y in zip(d[j - 1], d[j])]
        (*above, w), (*rise, dw) = d[p], slope[p]
        point = [v / w for v in above]
        return point, [(v - dw * q) / w for v, q in zip(rise, point)]

    def at(self, s):
        s = min(max(self.length - s if self.backward else s, 0.0), self.length)
        i = min(max(bisect.bisect_right(self.lengths, s) - 1, 0), len(self.stops) - 2)
        low, high = self.stops[i], self.stops[i + 1]
        part = self.lengths[i + 1] - self.lengths[i]
        t = low + (high - low) * ((s - self.lengths[i]) / part if part else 0.0)
        a, b = low, high
        for _ in range(60):
            off = self.lengths[i] + self._gauss(low, t) - s
            if abs(off) <= 1e-13 * max(self.length, 1.0):
                break
            if off > 0:
                b = t
            else:
                a = t
            speed = self._speed(t)
            step = t - off / speed if speed else a
            t = step if a < step < b else (a + b) / 2
        point, way = self._point(t)
        way = geometry.normalize(way)
        return point, geometry.negate(way) if self.backward else way

    def reversed(self):
        other = object.__new__(Nurbs)
        other.__dict__.update(self.__dict__, backward=not self.backward)
        return other


def _ends(piece):
    return piece.at(0.0)[0], piece.at(piece.length)[0]


def chain(pieces, tol):
    """The pieces in the order they are listed, each turned to start where the one before it ends,
    or None when they don't meet. The first one runs toward the second one, and as it is drawn when
    that doesn't tell, which is SolidCraft's rule."""
    if not pieces or not all(math.isfinite(p.length) and p.length > tol for p in pieces):
        return None
    pieces = list(pieces)
    if len(pieces) > 1:
        start, end = _ends(pieces[0])
        touches = [any(math.dist(point, other) <= tol for other in _ends(pieces[1])) for point in (start, end)]
        if touches == [True, False]:
            pieces[0] = pieces[0].reversed()
    for i in range(1, len(pieces)):
        last = _ends(pieces[i - 1])[1]
        a, b = _ends(pieces[i])
        if math.dist(b, last) < math.dist(a, last):
            pieces[i], a = pieces[i].reversed(), b
        if math.dist(a, last) > tol:
            return None
    return Chain(pieces, tol)


class Chain:
    def __init__(self, pieces, tol):
        self.pieces, self.tol = pieces, tol
        self.starts = [0.0]
        for piece in pieces:
            self.starts.append(self.starts[-1] + piece.length)
        self.length = self.starts[-1]
        self.closed = math.dist(pieces[0].at(0.0)[0], pieces[-1].at(pieces[-1].length)[0]) <= tol
        self.corners = [start for start, before, after in zip(self.starts[1:], pieces, pieces[1:])
                        if self._bends(before, after)]
        if self.closed and self._bends(pieces[-1], pieces[0]):
            self.corners += [0.0, self.length]

    @staticmethod
    def _bends(before, after):
        return not geometry.close(before.at(before.length)[1], after.at(0.0)[1], 1e-7)

    def station(self, s):
        """`s` as a place on the chain: around a closed one as often as it takes, and None beyond an
        end of an open one."""
        slack = self.tol + 1e-9 * self.length
        if self.closed:
            s = math.fmod(s, self.length)
            s = s + self.length if s < 0 else s
            return 0.0 if self.length - s <= 1e-12 * self.length else s
        return min(max(s, 0.0), self.length) if -slack <= s <= self.length + slack else None

    def at(self, s):
        i = min(max(bisect.bisect_left(self.starts, s) - 1, 0), len(self.pieces) - 1)
        return self.pieces[i].at(s - self.starts[i])

    def on_corner(self, s):
        """Whether the direction at `s` is that of either of two pieces."""
        return any(abs(s - corner) <= 1e-6 + self.tol for corner in self.corners)

    def normal(self):
        """The unit normal of the plane that every direction of the chain lies in: any one square to
        a straight chain, and None when there is no such plane."""
        ways = [piece.at(piece.length * i / 16)[1] for piece in self.pieces for i in range(17)]
        first = ways[0]
        normal = max((geometry.cross(first, way) for way in ways), key=lambda v: geometry.dot(v, v))
        if geometry.dot(normal, normal) <= 1e-14:
            least = min(range(3), key=lambda i: abs(first[i]))
            normal = geometry.cross(first, [float(i == least) for i in range(3)])
        normal = geometry.normalize(normal)
        return normal if all(abs(geometry.dot(normal, way)) <= 1e-7 for way in ways) else None


def placement(path, start, station, normal=None):
    """The rows of the 3 x 4 matrix that moves what stands at `start` of the path to `station`. With
    the `normal` of a flat path it also turns with the path's direction."""
    (a, from_way), (b, to_way) = path.at(start), path.at(station)
    if normal is None:
        return [[float(i == j) for j in range(3)] + [b[i] - a[i]] for i in range(3)]
    angle = math.atan2(geometry.dot(geometry.cross(from_way, to_way), normal), geometry.dot(from_way, to_way))
    c, s = math.cos(angle), math.sin(angle)
    x, y, z = normal
    skew = [[0, -z, y], [z, 0, -x], [-y, x, 0]]
    rows = [[c * (i == j) + s * skew[i][j] + (1 - c) * normal[i] * normal[j] for j in range(3)] for i in range(3)]
    return [row + [b[i] - geometry.dot(row, a)] for i, row in enumerate(rows)]
