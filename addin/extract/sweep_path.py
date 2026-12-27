"""The path of a sweep, measured by true arc length and cut where a partial sweep ends.

A path is a chain of exported sketch curves, each on the plane of its own sketch. SolidCraft has no
start or end along a path, so a sweep over a part of one gets a curve that is only that part. Lines
and arcs are cut exactly. A spline is cut by adding knots, which doesn't change its shape. Lengths
are in mm.
"""

import math

from . import geometry
from .features import Unsupported

JOINT = 1e-5  # SolidCraft joins the curves of a path that are this near, in mm
_KINDS = ("lines", "arcs", "splines")
_STEPS = 64  # directions read along each curve
_SPANS = 16  # parts of a knot span that are measured on their own
# Gauss-Legendre with five points on -1..1
_GAUSS = ((0.0, 0.5688888888888889), (-0.5384693101056831, 0.4786286704993665),
          (0.5384693101056831, 0.4786286704993665), (-0.9061798459386640, 0.2369268850561891),
          (0.9061798459386640, 0.2369268850561891))


def add(a, b, times=1.0):
    return [x + times * y for x, y in zip(a, b)]


def sub(a, b):
    return [x - y for x, y in zip(a, b)]


def turned(vector, axis, angle):
    """`vector` turned about the unit `axis`, right-handed, by `angle` in radians."""
    along = geometry.dot(vector, axis)
    cos, sin = math.cos(angle), math.sin(angle)
    side = geometry.cross(axis, vector)
    return [v * cos + s * sin + a * along * (1 - cos) for v, s, a in zip(vector, side, axis)]


def world(plane, point):
    return [o + point[0] * x + point[1] * y
            for o, x, y in zip(plane["origin"], plane["x_dir"], plane["y_dir"])]


def _blend(degree, knots, controls, t):
    """The point at `t` of a B-spline with these controls, by de Boor's algorithm."""
    span = degree
    while span < len(controls) - 1 and knots[span + 1] <= t:
        span += 1
    d = [list(controls[j]) for j in range(span - degree, span + 1)]
    for r in range(1, degree + 1):
        for j in range(degree, r - 1, -1):
            low = knots[j + span - degree]
            a = (t - low) / (knots[j + 1 + span - r] - low)
            d[j] = [(1 - a) * p + a * q for p, q in zip(d[j - 1], d[j])]
    return d[degree]


class _Spline:
    """A clamped spline in its sketch, by its length."""

    def __init__(self, row):
        self.degree, self.knots = row["degree"], [float(k) for k in row["knots"]]
        weights = row.get("weights") or [1.0] * len(row["points"])
        self.rational = bool(row.get("weights"))
        self.controls = [[*(v * w for v in p), w] for p, w in zip(row["points"], weights)]
        n = self.degree
        # Where an inner knot repeats `degree` times, the span between two equal knots is empty.
        self.slopes = [[n * (b - a) / (self.knots[i + n + 1] - self.knots[i + 1]) for a, b in zip(p, q)]
                       if self.knots[i + n + 1] > self.knots[i + 1] else [0.0] * len(p)
                       for i, (p, q) in enumerate(zip(self.controls, self.controls[1:]))]
        self.parts, before = [], 0.0
        ends = sorted(set(self.knots))
        for low, high in zip(ends, ends[1:]):
            for i in range(_SPANS):
                a = low + (high - low) * i / _SPANS
                b = low + (high - low) * (i + 1) / _SPANS
                size = self._size(a, b)
                middle = (a + b) / 2
                if abs(self._size(a, middle) + self._size(middle, b) - size) > 1e-7:
                    raise Unsupported("the length of a spline in its path can't be measured closely enough")
                self.parts.append((a, b, before, size))
                before += size
        self.length = before

    def _both(self, t):
        value = _blend(self.degree, self.knots, self.controls, t)
        slope = _blend(self.degree - 1, self.knots[1:-1], self.slopes, t)
        w, dw = value[-1], slope[-1]
        point = [v / w for v in value[:-1]]
        return point, [(d - dw * p) / w for d, p in zip(slope[:-1], point)]

    def _size(self, a, b):
        half, middle = (b - a) / 2, (a + b) / 2
        return half * sum(weight * math.hypot(*self._both(middle + half * node)[1]) for node, weight in _GAUSS)

    def parameter(self, s):
        """The parameter where the spline has the length `s` behind it."""
        a, b, before, size = next((p for p in self.parts if s <= p[2] + p[3]), self.parts[-1])
        want = min(max(s - before, 0.0), size)
        low, high = a, b
        for _ in range(60):
            middle = (low + high) / 2
            if self._size(a, middle) < want:
                low = middle
            else:
                high = middle
        return (low + high) / 2

    def at(self, s):
        point, slope = self._both(self.parameter(s))
        size = math.hypot(*slope)
        if size < 1e-12:
            raise Unsupported("a spline in its path has no direction at one point")
        return point, [v / size for v in slope]

    def _split(self, knots, controls, t):
        """The (knots, controls) before and after `t`: the knot is added until the curve can part there."""
        n = self.degree
        while knots.count(t) < n:
            k = max(i for i, knot in enumerate(knots) if knot <= t)
            fresh = []
            for i in range(len(controls) + 1):
                if i <= k - n:
                    fresh.append(controls[i])
                elif i > k:
                    fresh.append(controls[i - 1])
                else:
                    a = (t - knots[i]) / (knots[i + n] - knots[i])
                    fresh.append([a * p + (1 - a) * q for p, q in zip(controls[i], controls[i - 1])])
            knots, controls = knots[:k + 1] + [t] + knots[k + 1:], fresh
        first = knots.index(t)
        return ((knots[:first] + [t] * (n + 1), controls[:first]),
                ([t] * (n + 1) + knots[first + n:], controls[first - 1:]))

    def cut(self, s0, s1):
        knots, controls = self.knots, self.controls
        if s1 < self.length:
            knots, controls = self._split(knots, controls, self.parameter(s1))[0]
        if s0 > 0:
            knots, controls = self._split(knots, controls, self.parameter(s0))[1]
        row = {"degree": self.degree, "knots": knots, "points": [[x / w, y / w] for x, y, w in controls]}
        if self.rational:
            row["weights"] = [w for _x, _y, w in controls]
        return row


class Piece:
    """One curve of a path, run along in the path's direction."""

    def __init__(self, sketch, kind, row):
        self.sketch, self.plane, self.kind, self.row = sketch["id"], sketch["plane"], kind, row
        self.flipped = False
        self.spline = _Spline(row) if kind == "splines" else None
        if kind == "lines":
            self.length = math.dist(row["start"], row["end"])
        elif kind == "arcs":
            self.length = row["radius_mm"] * math.radians(abs(row["sweep_deg"]))
        else:
            self.length = self.spline.length
        if not self.length > JOINT:
            raise Unsupported("a curve of its path has no length")

    def _own(self, s):
        """The point and direction in the sketch, `s` along the curve as it is drawn."""
        row, part = self.row, s / self.length
        if self.kind == "lines":
            way = sub(row["end"], row["start"])
            return add(row["start"], way, part), [v / self.length for v in way]
        if self.kind == "arcs":
            out = sub(row["start"], row["center"])
            turn = math.radians(row["sweep_deg"])
            angle = math.atan2(out[1], out[0]) + turn * part
            way = math.copysign(1.0, turn)
            return ([row["center"][0] + row["radius_mm"] * math.cos(angle),
                     row["center"][1] + row["radius_mm"] * math.sin(angle)],
                    [-way * math.sin(angle), way * math.cos(angle)])
        return self.spline.at(s)

    def at(self, s):
        """The point and unit direction in the part, `s` along the path from the piece's start."""
        point, way = self._own(self.length - s if self.flipped else s)
        sign = -1.0 if self.flipped else 1.0
        plane = self.plane
        return world(plane, point), geometry.normalize(
            [sign * (way[0] * x + way[1] * y) for x, y in zip(plane["x_dir"], plane["y_dir"])])

    def cut(self, s0, s1):
        """The sketch row of the curve between two lengths along the path."""
        if self.flipped:
            s0, s1 = self.length - s1, self.length - s0
        if self.kind == "splines":
            return {**self.row, **self.spline.cut(s0 if s0 > JOINT else 0.0,
                                                  s1 if s1 < self.length - JOINT else self.length)}
        start, end = self._own(s0)[0], self._own(s1)[0]
        row = {**self.row, "start": start, "end": end}
        if self.kind == "arcs":
            row["sweep_deg"] = self.row["sweep_deg"] * (s1 - s0) / self.length
        return row


class SpatialPiece(Piece):
    """The same measured path interface for component-space 3D curves."""

    def __init__(self, sketch, row):
        self.sketch, self.plane, self.row = sketch["id"], None, row
        self.kind, self.flipped = {"line": "lines", "arc": "arcs", "spline": "splines"}[row["type"]], False
        self.spline = None
        if self.kind == "lines":
            self.length = math.dist(*row["points"])
        elif self.kind == "splines":
            degree = min(3, len(row["points"]) - 1)
            spans = len(row["points"]) - degree
            knots = [0.0] * (degree + 1) + [i / spans for i in range(1, spans)] + [1.0] * (degree + 1)
            self.spline = _Spline(dict(points=row["points"], degree=degree, knots=knots))
            self.length = self.spline.length
        else:
            a, b, c = row["start"], row["through"], row["end"]
            u, v = sub(b, a), sub(c, a)
            cross = geometry.cross(u, v)
            square = geometry.dot(cross, cross)
            if square <= 1e-24:
                raise Unsupported("a 3D arc in its path has collinear points")
            offset = [(geometry.dot(u, u) * x + geometry.dot(v, v) * y) / (2 * square)
                      for x, y in zip(geometry.cross(v, cross), geometry.cross(cross, u))]
            self.center = add(a, offset)
            self.radius = math.dist(a, self.center)
            self.x = geometry.normalize(sub(a, self.center))
            self.y = geometry.cross(geometry.normalize(cross), self.x)
            angle = lambda p: math.atan2(geometry.dot(sub(p, self.center), self.y),
                                         geometry.dot(sub(p, self.center), self.x)) % (2 * math.pi)
            self.sweep = angle(c)
            if angle(b) > self.sweep:
                self.sweep -= 2 * math.pi
            self.length = self.radius * abs(self.sweep)
        if not self.length > JOINT:
            raise Unsupported("a curve of its path has no length")

    def _own(self, s):
        if self.kind == "lines":
            a, b = self.row["points"]
            return add(a, sub(b, a), s / self.length), [v / self.length for v in sub(b, a)]
        if self.kind == "splines":
            return self.spline.at(s)
        angle = self.sweep * s / self.length
        sign = math.copysign(1.0, self.sweep)
        return ([c + self.radius * (x * math.cos(angle) + y * math.sin(angle))
                 for c, x, y in zip(self.center, self.x, self.y)],
                [sign * (-x * math.sin(angle) + y * math.cos(angle)) for x, y in zip(self.x, self.y)])

    def at(self, s):
        point, way = self._own(self.length - s if self.flipped else s)
        return point, [-v for v in way] if self.flipped else way

    def cut(self, s0, s1):
        if self.flipped:
            s0, s1 = self.length - s1, self.length - s0
        start, end = self._own(s0)[0], self._own(s1)[0]
        if self.kind == "lines":
            return {**self.row, "points": [start, end]}
        if self.kind == "arcs":
            return {**self.row, "start": start, "through": self._own((s0 + s1) / 2)[0], "end": end}
        # A trimmed uniform spline is generally no longer uniform. Never silently refit it.
        raise Unsupported("a partial 3D spline path can't be written exactly with the available 3D sketch commands")


class Path:
    """The curves of a path from end to end."""

    def __init__(self, refs, sketches):
        self.pieces = [self._piece(ref, sketches) for ref in refs]
        pieces = self.pieces
        near = lambda p, q: math.dist(p, q) <= JOINT
        ends = lambda piece: (piece.at(0.0)[0], piece.at(piece.length)[0])
        if len(pieces) > 1:
            following = ends(pieces[1])
            start, end = ends(pieces[0])
            if not any(near(end, p) for p in following) and any(near(start, p) for p in following):
                pieces[0].flipped = True
        for before, piece in zip(pieces, pieces[1:]):
            last = before.at(before.length)[0]
            start, end = ends(piece)
            if not near(last, start):
                if not near(last, end):
                    raise Unsupported("the curves of its path don't meet end to end in the order Fusion lists them"
                                      f". The gap from {last} mm to {start} mm is {math.dist(last, start):g} mm; "
                                      f"to {end} mm is {math.dist(last, end):g} mm")
                piece.flipped = True
        self.length = sum(piece.length for piece in pieces)
        self.closed = near(self.point(0.0), self.point(self.length))

    @staticmethod
    def _piece(ref, sketches):
        sketch = sketches.get(ref["sketch"])
        if sketch and sketch.get("kind") == "sketch_3d":
            for row in sketch["curves"]:
                if row["id"] == ref["curve"]:
                    return SpatialPiece(sketch, row)
        for kind in _KINDS:
            for row in (sketch or {}).get(kind, []):
                if row["id"] == ref["curve"]:
                    return Piece(sketch, kind, row)
        if any(row["id"] == ref["curve"] for row in (sketch or {}).get("circles", [])):
            raise Unsupported("its path is a whole circle, which has no end to measure from")
        raise Unsupported("a curve of its path isn't among the exported sketches")

    def reverse(self):
        self.pieces.reverse()
        for piece in self.pieces:
            piece.flipped = not piece.flipped

    def refs(self):
        return [{"sketch": piece.sketch, "curve": piece.row["id"]} for piece in self.pieces]

    def _spans(self, low, high):
        """(piece, from, to) for the part of the path between two lengths."""
        found, before = [], 0.0
        for piece in self.pieces:
            a, b = max(low - before, 0.0), min(high - before, piece.length)
            if b - a > JOINT:
                found.append((piece, a, b))
            before += piece.length
        return found

    def _at(self, s):
        before = 0.0
        for piece in self.pieces[:-1]:
            if s < before + piece.length:
                return piece.at(max(s - before, 0.0))
            before += piece.length
        last = self.pieces[-1]
        return last.at(min(max(s - before, 0.0), last.length))

    def point(self, s):
        return self._at(s)[0]

    def direction(self, s):
        return self._at(s)[1]

    def samples(self):
        """(length, point) all along the path, with both ends of every curve."""
        found, before = [], 0.0
        for piece in self.pieces:
            found += [(before + piece.length * i / _STEPS, piece.at(piece.length * i / _STEPS)[0])
                      for i in range(_STEPS + 1)]
            before += piece.length
        return found

    def straight(self):
        """Whether the whole path is one straight line."""
        way = self.direction(0.0)
        return all(piece.kind == "lines" and geometry.close(piece.at(0.0)[1], way, 1e-7) for piece in self.pieces)

    def turning(self, start, end):
        """How a section square to the path turns between two lengths along it: the turns, each an
        axis and an angle, to apply in order. SolidCraft turns a section the same way, by the least
        turn from one direction to the next, which is exact on a flat path."""
        ways = []
        for piece, a, b in self._spans(min(start, end), max(start, end)):
            steps = 1 if piece.kind == "lines" else _STEPS
            ways += [piece.at(a + (b - a) * i / steps)[1] for i in range(steps + 1)]
        if end < start:
            ways.reverse()
        turns = []
        for a, b in zip(ways, ways[1:]):
            axis = geometry.cross(a, b)
            size = math.sqrt(geometry.dot(axis, axis))
            if size < 1e-12:
                if geometry.dot(a, b) < 0:
                    raise Unsupported("its path doubles back on itself")
                continue
            turns.append(([v / size for v in axis], math.atan2(size, geometry.dot(a, b))))
        return turns

    def cut(self, low, high, tid, name, own):
        """(path entries, new sketches) for the part of the path between two lengths. A curve that
        is whole keeps its sketch. A cut curve goes into a sketch of its own, except one of the
        sketches `own`, which the step made for one path edge: that is redrawn."""
        entries, sketches = [], []
        for piece, a, b in self._spans(low, high):
            eid = piece.row["id"]
            if a <= JOINT and piece.length - b <= JOINT:
                entries.append({"sketch": piece.sketch, "curve": eid})
                continue
            row = {**piece.cut(a, b), "id": eid}
            if isinstance(piece, SpatialPiece):
                number = len(sketches) + 1
                row["id"] = "w1"
                sketches.append({"id": f"{tid}_cut_{number}", "name": f"{name} path cut {number}",
                                 "kind": "sketch_3d", "suppressed": False, "curves": [row], "points": []})
                entries.append({"sketch": sketches[-1]["id"], "curve": "w1"})
                continue
            if piece.sketch in own:
                own[piece.sketch][piece.kind] = [row]
                entries.append({"sketch": piece.sketch, "curve": eid})
                continue
            number = len(sketches) + 1
            sketches.append({"id": f"{tid}_cut_{number}", "name": f"{name} path cut {number}", "kind": "sketch",
                             "suppressed": False, "plane": dict(piece.plane),
                             "lines": [], "arcs": [], "circles": [], "points": [],
                             "constraints": [], "dimensions": [], piece.kind: [row]})
            entries.append({"sketch": sketches[-1]["id"], "curve": eid})
        if not entries:
            raise Unsupported("the stated part of its path has no length")
        return entries, sketches
