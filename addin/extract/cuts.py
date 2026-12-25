"""Shows from the pieces a cut left in Fusion that SolidCraft's cut along the same tool leaves them too.

SolidCraft cuts with a surface body exactly as it is, and with sketch curves along the sketch's
normal, where an open run of curves goes on past its ends along its tangents. Two things have to
hold for the pieces to be the same: every edge that the cut made lies on the tool, and everywhere
the tool meets a piece, the piece has an edge. Lengths are in cm, like Fusion's API.
"""

import math

from . import geometry, units
from .common import items, type_name
from .features import Unsupported, _clearance, inner_point

NEAR = 1e-4   # two places that count as one
TOUCH = 2e-4  # how far a measured point may be from an edge or a tool that it is on

_UNREADABLE = (AttributeError, ImportError, RuntimeError, TypeError, ValueError)


# ---- curves as chains of points

def curve_points(curve):
    """Points along an evaluated curve, close enough to stand for it."""
    if type_name(curve) == "Line3D":
        return [units.vector3(curve.startPoint), units.vector3(curve.endPoint)]
    try:
        evaluator = curve.evaluator
        ok, low, high = evaluator.getParameterExtents()
        if ok:
            ok, points = evaluator.getStrokes(low, high, 1e-6)
    except (AttributeError, RuntimeError):
        ok = False
    if not ok or len(points) < 2:
        raise Unsupported(f"a {type_name(curve) or 'curve'} can't be evaluated")
    return [units.vector3(point) for point in points]


def edge_chains(owner):
    """The edges of a body or a face, each as a chain of points."""
    return [curve_points(edge.geometry) for edge in items(owner.edges)]


def spots(chain, count):
    """Points at equal distances along a chain, without its ends."""
    lengths = [math.dist(a, b) for a, b in zip(chain, chain[1:])]
    whole, found, passed = sum(lengths), [], 0.0
    wanted = [whole * (i + 1) / (count + 1) for i in range(count)]
    for a, b, length in zip(chain, chain[1:], lengths):
        while wanted and length > 0 and wanted[0] <= passed + length:
            share = (wanted.pop(0) - passed) / length
            found.append([p + (q - p) * share for p, q in zip(a, b)])
        passed += length
    return found


def made_edges(pieces, before):
    """The edges of the pieces that aren't on an edge from before the cut, as chains of points."""
    made = [chain for piece in pieces for chain in edge_chains(piece)
            if any(_clearance(point, before) > TOUCH for point in spots(chain, 5))]
    if not made:
        raise Unsupported("its pieces have no edge that the cut made")
    return made


# ---- faces

def on_face(face, point, outline=None):
    """Whether a point is on a face, or on its outline. None when Fusion doesn't let it be measured."""
    try:
        import adsk.core
        evaluator = face.evaluator
        ok, at = evaluator.getParameterAtPoint(adsk.core.Point3D.create(*point))
        if ok and evaluator.isParameterOnFace(at):
            ok, back = evaluator.getPointAtParameter(at)
            if ok and math.dist(units.vector3(back), point) <= NEAR:
                return True
        return _clearance(point, edge_chains(face) if outline is None else outline) <= NEAR
    except (*_UNREADABLE, Unsupported):
        return None


def on_body(body, point):
    """Whether a point is on a face of a body. None when it isn't on one that can be measured, and
    another one can't be."""
    found = [on_face(face, point) for face in items(getattr(body, "faces", None))]
    return True if True in found else (None if None in found or not found else False)


def line_hits(surface, point, way):
    """Where the straight line through `point` along the unit vector `way` meets the whole surface."""
    kind = type_name(surface)
    if kind == "Plane":
        normal = geometry.normalize(units.vector3(surface.normal))
        height = geometry.dot([o - p for o, p in zip(units.vector3(surface.origin), point)], normal)
        slope = geometry.dot(way, normal)
        if abs(slope) < 1e-9:
            return []  # `crossings` finds where a tool meets a face that stands along `way`
        steps = [height / slope]
    elif kind in ("Cylinder", "Sphere"):
        out = [p - o for p, o in zip(point, units.vector3(surface.origin))]
        across = list(way)
        if kind == "Cylinder":
            axis = geometry.normalize(units.vector3(surface.axis))
            out, across = _square_to(out, axis), _square_to(across, axis)
        radius, a = float(surface.radius), geometry.dot(across, across)
        if a < 1e-12:
            return []
        b, c = geometry.dot(out, across), geometry.dot(out, out) - radius ** 2
        inside = b * b - a * c
        if inside < 0:
            return []
        steps = [(-b + side * math.sqrt(inside)) / a for side in (-1, 1)]
    else:
        raise Unsupported(f"where the tool meets a {kind or 'face of unknown shape'} can't be worked out")
    return [[p + step * w for p, w in zip(point, way)] for step in steps]


def crossings(surface, way, a, b):
    """Where the straight piece from a to b meets a surface that stands along the unit vector `way`, so
    that a cut along `way` meets it in straight lines. None for a surface that doesn't stand so."""
    kind = type_name(surface)
    if kind == "Plane":
        normal = geometry.normalize(units.vector3(surface.normal))
        if abs(geometry.dot(normal, way)) >= 1e-9:
            return None
        first, last = (geometry.dot([p - o for p, o in zip(point, units.vector3(surface.origin))], normal)
                       for point in (a, b))
        if abs(first) <= NEAR and abs(last) <= NEAR and math.dist(a, b) > 2 * NEAR:
            raise Unsupported("its curves run along a flat face")
        shares = [first / (first - last)] if first != last else []
    elif kind == "Cylinder":
        axis = geometry.normalize(units.vector3(surface.axis))
        if abs(geometry.dot(axis, way)) < 1 - 1e-9:
            return None
        out = _square_to([p - o for p, o in zip(a, units.vector3(surface.origin))], axis)
        across = _square_to([q - p for p, q in zip(a, b)], axis)
        size = geometry.dot(across, across)
        if size < 1e-18:
            return []
        middle, radius = geometry.dot(out, across), float(surface.radius)
        if all(abs(math.hypot(*(o + t * v for o, v in zip(out, across))) - radius) <= NEAR / 10 for t in (0, .5, 1)):
            raise Unsupported("its curves run along a round face")
        inside = middle ** 2 - size * (geometry.dot(out, out) - radius ** 2)
        shares = [] if inside < 0 else [(-middle + side * math.sqrt(inside)) / size for side in (-1, 1)]
    else:
        return None
    room = NEAR / max(math.dist(a, b), NEAR)
    return [[p + t * (q - p) for p, q in zip(a, b)] for t in shares if -room <= t <= 1 + room]


def _square_to(vector, axis):
    along = geometry.dot(vector, axis)
    return [v - along * a for v, a in zip(vector, axis)]


# ---- a surface body as the tool

def prove_sheet(sheet, pieces, before):
    """Refuse a cut whose new edges aren't all on the surface body: Fusion then ran past its end."""
    for chain in made_edges(pieces, before):
        for point in spots(chain, 5):
            found = on_body(sheet, point)
            if found is None:
                raise Unsupported("Fusion doesn't let the faces of its tool be measured")
            if not found:
                raise Unsupported("it cuts past the end of its tool, and SolidCraft cuts with the tool as it is")


def prove_within(one, other, body, point):
    """Refuse a split of a solid into `one` and `other` where the extension of its tool did any of the
    cutting. The tool is the face of `body` at `point`, or all of its faces when `point` is None.

    A wall that the split made is on both pieces. It lies wholly on the tool as it is when a point
    inside it does, and no outer edge of the tool runs through it."""
    import adsk.core
    faces = items(body.faces)
    if point is None:
        bounds = [edge for edge in items(body.edges) if len(items(edge.faces)) == 1]
    else:
        faces = [face for face in faces if on_face(face, point)]
        bounds = [edge for face in faces for edge in items(face.edges)]
        if len(faces) != 1:
            raise Unsupported("its tool can't be found again just after it")
    bounds = [place for chain in (curve_points(edge.geometry) for edge in bounds)
              for place in [*chain, *spots(chain, 33)]]
    walls = 0
    for wall in items(one.faces):
        inside = units.vector3(inner_point(wall))
        if int(other.pointContainment(adsk.core.Point3D.create(*inside))) != 1:
            continue
        walls += 1
        found, outline = [on_face(face, inside) for face in faces], edge_chains(wall)
        crossed = [on_face(wall, place, outline) for place in bounds if _clearance(place, outline) > TOUCH]
        if True not in found and None in found or None in crossed:
            raise Unsupported("Fusion doesn't let the face it made be measured")
        if True not in found or True in crossed:
            raise Unsupported("it cuts past the edge of its tool")
    if not walls:
        raise Unsupported("no face shows where it cut")


# ---- sketch curves as the tool

def joined(curves):
    """The curves, each a chain of points, as the runs they make end to end: (points, is it closed)."""
    ends = [end for chain in curves if math.dist(chain[0], chain[-1]) > NEAR for end in (chain[0], chain[-1])]
    if any(sum(math.dist(end, other) <= NEAR for other in ends) > 2 for end in ends):
        raise Unsupported("more than two of its curves meet in one point")
    rest, runs = [list(chain) for chain in curves], []
    while rest:
        run = rest.pop(0)
        for _side in range(2):
            grown = True
            while grown and math.dist(run[0], run[-1]) > NEAR:
                grown = False
                for index, chain in enumerate(rest):
                    if math.dist(chain[0], chain[-1]) <= NEAR:
                        continue  # a closed curve is a run of its own
                    if math.dist(chain[0], run[-1]) <= NEAR or math.dist(chain[-1], run[-1]) <= NEAR:
                        run += (chain if math.dist(chain[0], run[-1]) <= NEAR else chain[::-1])[1:]
                        rest.pop(index)
                        grown = True
                        break
            run.reverse()
        runs.append((run, math.dist(run[0], run[-1]) <= NEAR))
    return runs


class Swept:
    """Sketch curves that cut along the normal of their sketch, as SolidCraft reads them."""

    def __init__(self, curves):
        """`curves` are native curves of one sketch."""
        place, x, y, normal = curves[0].parentSketch.transform.getAsCoordinateSystem()
        self.origin = units.vector3(place)
        self.x, self.y, self.normal = (geometry.normalize(units.vector3(way)) for way in (x, y, normal))
        # A sketch curve's own geometry is stated in the axes of its sketch.
        self.runs = joined([self._flat(curve) for curve in curves])

    @staticmethod
    def _flat(curve):
        points = curve_points(curve.geometry)
        if any(abs(point[2]) > NEAR for point in points):
            raise Unsupported("a curve leaves the plane of its sketch")
        return [point[:2] for point in points]

    def _down(self, point):
        out = [p - o for p, o in zip(point, self.origin)]
        return [geometry.dot(out, self.x), geometry.dot(out, self.y)]

    def _reaching(self, chains):
        """The runs with a straight piece on each open end, past everything in `chains`."""
        flat = [self._down(point) for chain in chains for point in chain]
        found = []
        for run, closed in self.runs:
            found.append((run, 97))
            for end, inner in () if closed else ((run[0], run[1]), (run[-1], run[-2])):
                far = 1.0 + max(math.dist(end, point) for point in flat)
                size = math.dist(end, inner)
                if size <= 0:
                    raise Unsupported("a curve has no direction at its end")
                found.append(([end, [e + (e - i) / size * far for e, i in zip(end, inner)]], 65))
        return found

    def prove(self, pieces, before):
        """Refuse a cut that SolidCraft would make in another way. `pieces` are bodies, or
        anything else with faces and edges, from after the cut. `before` are the edges from before it, as
        chains of points."""
        faces = [face for piece in pieces for face in items(piece.faces)]
        outlines = [edge_chains(face) for face in faces]
        reaching = self._reaching([chain for outline in outlines for chain in outline])
        drawn = [[[*point, 0.0] for point in run] for run, _count in reaching]
        for chain in made_edges(pieces, before):
            if any(_clearance([*self._down(point), 0.0], drawn) > TOUCH for point in spots(chain, 9)):
                raise Unsupported("an edge it makes isn't where its curves cut along the normal of their sketch")
        for run, count in reaching:
            chain = [self._up(point) for point in run]
            starts = [self._up(point) for point in spots(run, count)]
            for face, outline in zip(faces, outlines):
                for hit in self._hits(face.geometry, chain, starts, outline):
                    if _clearance(hit, outline) <= TOUCH:
                        continue
                    found = on_face(face, hit, outline)
                    if found is None:
                        raise Unsupported("Fusion doesn't let the pieces it makes be measured")
                    if found:
                        raise Unsupported("SolidCraft would also cut where Fusion didn't: its curves, or "
                                          "their straight continuation, cross a piece")

    def _up(self, point):
        return [o + point[0] * a + point[1] * b for o, a, b in zip(self.origin, self.x, self.y)]

    def _hits(self, surface, chain, starts, outline):
        """Points where the swept run meets the whole surface of a face, as high as its outline."""
        met = [crossings(surface, self.normal, a, b) for a, b in zip(chain, chain[1:])]
        if None in met:
            return [hit for start in starts for hit in line_hits(surface, start, self.normal)]
        heights = [geometry.dot(point, self.normal) for edge in outline for point in edge]
        low, high, hits = min(heights, default=0), max(heights, default=0), []
        for start in (point for points in met for point in points):
            level = geometry.dot(start, self.normal)
            hits += [[s + (low + (high - low) * n / 34 - level) * w for s, w in zip(start, self.normal)]
                     for n in range(1, 34)]
        return hits
