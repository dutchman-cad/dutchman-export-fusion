"""Which face beside an edge gets the first size of a chamfer with two distances, or a distance and an angle.

Fusion puts the first size on the face whose boundary runs the same way as the edge, and `isFlipped`
moves it to the other one. The order of `edge.faces` says nothing about it.

SolidCraft can't be told a face, neither for the step nor for an edge. `solid.chamfer` has one `flip` for
the whole step. Its rule, read in SolidCraft 0.72 (github.com/tangency-labs/solidcraft):

- `flip` in `ChamferParams`, crates/engine/src/schema/features.rs: the face that faces up most is first,
  and with `flip` the other one.
- `faces_along`, solidcore/crates/solidcore-blend/src/blend/chamfer_side.rs: how far a face looks up is the
  z of its outward normal in the middle of the edge.
- `sides_kept_along_chains` in the same file: where one edge of the step goes on into another with a turn
  of less than 2 degrees, and the two share a face, the side is kept. The first edge of the step whose
  faces differ by more than 1e-9 decides it for its whole chain.
- A tie that no such chain decides goes by the order of the faces in SolidCraft's own body (`first_faces`
  and `first_directions`, crates/kernel-solidcore/src/blend.rs). Fusion can't show that order, so such an
  edge is refused, unless both sizes are the same anyway.

A chamfer with its two sizes swapped has the same volume, often the same area, and the same box, so the
comparison with Fusion can't be relied on to notice one. `prove` looks at the finished faces instead.
"""

import math
from types import SimpleNamespace

from . import formulas, geometry, units
from .common import items, type_name
from .features import Unsupported, _feature_faces, _same_entity

_APART = 1e-9             # how much more a face has to look up to be the first one
_GOES_ON = math.pi / 90   # below this turn one edge goes on into the next
_MEET = 1e-6              # cm between the ends of edges that meet
_FIT = 1e-5               # cm that a measured size may differ from the stated one
_ALONG = (.1, .3, .5, .7, .9)
_UNREADABLE = (AttributeError, RuntimeError, TypeError, ValueError)


def _place(point):
    """A point in cm as text in mm."""
    return "(" + ", ".join(f"{round(float(v) * units.CM_TO_MM, 6) + 0.0:g}" for v in point) + ")"


def _points(edge):
    """Points along the edge, or only its own sample point when Fusion can't evaluate it."""
    try:
        ok, low, high = edge.evaluator.getParameterExtents()
        found = [edge.evaluator.getPointAtParameter(low + share * (high - low)) for share in _ALONG] if ok else []
        if found and all(good for good, _ in found):
            return [point for _, point in found]
    except _UNREADABLE:
        pass
    return [edge.pointOnEdge]


def _ends(edge):
    """The points where the edge ends, none for a closed edge without a vertex, or None if unreadable."""
    try:
        vertices = [edge.startVertex, edge.endVertex]
        if all(vertex is None for vertex in vertices):
            return []
        return [units.vector3(vertex.geometry) for vertex in vertices]
    except _UNREADABLE:
        return None


def _kind(owner):
    try:
        return type_name(owner.geometry)
    except _UNREADABLE:
        return ""


def _second_distance(row, distance, angle):
    """How far (cm) a chamfer at `angle` from the first face cuts along the second one, or None when it
    isn't the same all along the edge or a face curves away from it.

    The edge, and the two borders of the chamfer, are a triangle: `wedge` at the edge, `angle` at the
    border on the first face, and `distance` between those two."""
    kinds = {_kind(face) for face in row.faces}
    if kinds != {"Plane"} and not (
            _kind(row.edge) in ("Circle3D", "Arc3D") and kinds <= {"Plane", "Cylinder", "Cone"}):
        return None
    turns = [math.acos(max(-1.0, min(1.0, geometry.dot(*pair)))) for pair in row.normals]
    if max(turns) - min(turns) > 1e-7:
        return None
    wedge = math.pi - turns[0]
    if not (wedge > 1e-6 and wedge + angle < math.pi - 1e-6):
        return None
    return distance * math.sin(angle) / math.sin(wedge + angle)


def _read(edge, label, flipped, distance, second, angle):
    """An edge with its two faces, Fusion's first one first."""
    co_edges = items(getattr(edge, "coEdges", None))
    if len(co_edges) != 2 or bool(co_edges[0].isOpposedToEdge) == bool(co_edges[1].isOpposedToEdge):
        raise Unsupported(label + ": two adjacent faces required")
    faces = [co_edge.loop.face for co_edge in sorted(co_edges, key=lambda own: bool(own.isOpposedToEdge))]
    if flipped:
        faces.reverse()
    points, normals = _points(edge), []
    for point in points:
        pair = []
        for face in faces:
            ok, normal = face.evaluator.getNormalAtPoint(point)
            if not ok:
                raise Unsupported(label + ": Fusion doesn't show which side of a face is outside")
            pair.append(geometry.normalize(units.vector3(normal)))
        normals.append(pair)
    row = SimpleNamespace(edge=edge, faces=faces, normals=normals, points=[units.vector3(p) for p in points],
                          at=units.vector3(edge.pointOnEdge), ends=_ends(edge))
    # Whether both sizes are the same, and stay so when a parameter changes.
    if angle is None:
        row.second = float(second)
        row.alike = abs(second - distance) <= _APART and not (formulas.follows(distance) or formulas.follows(second))
    else:
        row.second = _second_distance(row, float(distance), float(angle))
        row.alike = (row.second is not None and abs(row.second - distance) <= _APART
                     and not formulas.follows(angle))
    ways = {0 if abs(a[2] - b[2]) <= _APART else 1 if a[2] > b[2] else -1 for a, b in normals}
    if len(ways) > 1 and not row.alike:
        raise Unsupported(f"{label}: neither face of the edge at {_place(row.at)} mm faces up more than the other "
                          "all along it, so it isn't known which one SolidCraft takes first")
    row.way = ways.pop() if len(ways) == 1 else 0
    return row


def _leaving(row, at):
    """The direction in which an edge leaves its end `at`, or None when that isn't known."""
    start, end = row.ends
    if geometry.close(start, end, _MEET):
        return None
    if _kind(row.edge) == "Line3D":
        far = end if geometry.close(at, start, _MEET) else start
        return geometry.normalize([b - a for a, b in zip(at, far)])
    try:
        evaluator = row.edge.evaluator
        ok, low, high = evaluator.getParameterExtents()
        for tip, inner in ((low, low + 1e-4 * (high - low)), (high, high - 1e-4 * (high - low))) if ok else ():
            (good, a), (fine, b) = evaluator.getPointAtParameter(tip), evaluator.getPointAtParameter(inner)
            if good and fine and geometry.close(units.vector3(a), at, _MEET):
                return geometry.normalize([q - p for p, q in zip(units.vector3(a), units.vector3(b))])
    except _UNREADABLE:
        pass
    return None


def smooth_joint(a, b, at):
    """Prove opposite outgoing directions at a line/circular-arc joint, without the chain turn allowance."""
    def direction(row):
        if _kind(row.edge) == "Line3D":
            return _leaving(row, at)
        if _kind(row.edge) not in ("Arc3D", "Circle3D"):
            return None
        ev = row.edge.evaluator
        ok, low, high = ev.getParameterExtents()
        if not ok:
            return None
        samples = [ev.getPointAtParameter(low + t * (high - low)) for t in (0, .5, 1)]
        if not all(ok for ok, _ in samples):
            return None
        p, q, r = [units.vector3(p) for _, p in samples]
        u, v = [[y - x for x, y in zip(p, tip)] for tip in (q, r)]
        n = geometry.cross(u, v)
        nn = geometry.dot(n, n)
        if nn <= 1e-24:
            return None
        # Circumcenter relative to p; circular geometry makes these samples sufficient.
        x, y = geometry.cross(v, n), geometry.cross(n, u)
        center = [p[i] + (geometry.dot(u, u) * x[i] + geometry.dot(v, v) * y[i]) / (2 * nn)
                  for i in range(3)]
        tangent = geometry.normalize(geometry.cross(n, [at[i] - center[i] for i in range(3)]))
        return tangent if geometry.close(at, p, _MEET) else geometry.negate(tangent)
    try:
        one, other = direction(a), direction(b)
        return one is not None and other is not None and geometry.dot(one, other) < -1 + 1e-9
    except (*_UNREADABLE, ZeroDivisionError):
        return False


def _meeting(a, b):
    """The points where two edges with known ends meet."""
    return [at for at in a.ends if any(geometry.close(at, end, _MEET) for end in b.ends)]


def _goes_on(a, b):
    """Whether one edge goes on into the other as SolidCraft sees it, or None when that isn't known."""
    if a.ends is None or b.ends is None:
        return None
    known = True
    for at in _meeting(a, b):
        one, other = _leaving(a, at), _leaving(b, at)
        if one is None or other is None:
            known = False
            continue
        arrives = geometry.negate(one)
        turn = math.atan2(math.hypot(*geometry.cross(arrives, other)), geometry.dot(arrives, other))
        if abs(turn - _GOES_ON) <= 1e-4:
            known = False
        elif turn < _GOES_ON:
            return True
    return False if known else None


def _numbered(rows):
    """The two faces of each edge as numbers, the same number for the same face."""
    known, found = [], []
    for row in rows:
        pair = []
        for face in row.faces:
            number = next((i for i, other in enumerate(known) if _same_entity(face, other)), len(known))
            if number == len(known):
                known.append(face)
            pair.append(number)
        found.append(pair)
    return found


def _flips(rows, label):
    """The `flip` with which SolidCraft puts the first size of each edge where Fusion has it, or None
    where a tie decides. The edges have to be in the order in which the step lists them."""
    faces = _numbered(rows)
    # Whether SolidCraft's first face, without `flip`, is Fusion's first one.
    same = [None if not row.way else row.way > 0 for row in rows]
    done = [False] * len(rows)
    for root, row in enumerate(rows):
        if done[root] or not row.way:
            continue
        done[root], chain = True, [root]
        for i in chain:  # grows with the edges that go on from it
            first, second = faces[i] if same[i] else faces[i][::-1]
            for j, own in enumerate(faces):
                if done[j] or not (first in own or second in own):
                    continue
                kept = own[0] == first if first in own else own[0] != second
                goes_on = _goes_on(rows[i], rows[j])
                if goes_on is None and same[j] is not kept and not rows[j].alike:
                    raise Unsupported(f"{label}: it can't be read whether the edge at {_place(rows[j].at)} mm goes on "
                                      "smoothly from another one, so it isn't known which face SolidCraft takes first")
                if goes_on:
                    same[j], done[j] = kept, True
                    chain.append(j)
    return [None if own is None else not own for own in same]


def _groups(rows, label, ctx=None, name=None, split=False):
    """[(flip, edges)]: one reference group, or two with joint proof or trial permission."""
    flips = _flips(rows, label)
    if None not in flips and len(set(flips)) == 1:
        return [(flips[0], rows)]
    flips = [None if row.alike else flip for row, flip in zip(rows, flips)]
    for row, flip in zip(rows, flips):
        if flip is None and not row.alike:
            raise Unsupported(f"{label}: the side that gets the first chamfer size is uncertain: neither face of the edge at {_place(row.at)} mm "
                              "faces up more than the other. SolidCraft then goes by the order of the faces in its own "
                              "body, which Fusion doesn't show")
    first = next((flip for flip in flips if flip is not None), False)
    if (not first) not in flips:
        return [(first, rows)]
    if any(row.ends is None for row in rows):
        raise Unsupported(f"{label}: different edges need the first chamfer size on opposite sides. Their ends cannot be read to check whether they meet")
    left = list(range(len(rows)))
    while left:
        unit = [left.pop(0)]
        for i in unit:  # grows with the edges that meet one of it
            unit += [j for j in left if _meeting(rows[i], rows[j])]
            left = [j for j in left if j not in unit]
        wanted = {flips[i] for i in unit} - {None}
        if len(wanted) > 1:
            corners = [at for i in unit for j in unit if flips[i] is True and flips[j] is False
                       for at in _meeting(rows[i], rows[j])]
            # Between the two there can be an edge that fits both.
            corners += [at for i in unit if flips[i] is not None for at in rows[i].ends]
            why = (f"{label}: the edges that meet at {_place(corners[0])} mm "
                   "need the first size on faces that SolidCraft takes in opposite order. One step cannot give those sizes to the right sides. Their corner depends on all of them being cut together")
            smooth = all(smooth_joint(rows[i], rows[j], at)
                         for i in unit for j in unit if flips[i] is not flips[j]
                         for at in _meeting(rows[i], rows[j]))
            if not (split and smooth) and not (hasattr(ctx, "tries") and ctx.tries(name, why)):
                raise Unsupported(why)
            for i in unit:
                if flips[i] is None:
                    flips[i] = first
            continue
        for i in unit:
            flips[i] = next(iter(wanted), first)
    return [(flip, [row for row, own in zip(rows, flips) if own is flip]) for flip in (first, not first)]


def _proof(row, distance):
    """What the finished chamfer has to show beside this edge, or None when Fusion can't show it."""
    from . import face_moves
    if row.alike or row.second is None or len(row.points) != len(_ALONG):
        return None
    try:
        faces = [face_moves._face(face) for face in row.faces]
    except _UNREADABLE:
        return None
    return SimpleNamespace(at=row.at, faces=faces, points=row.points, sizes=(float(distance), row.second))


def parts(edges, label, flipped, distance, second=None, angle=None, ctx=None, name=None):
    """The steps that cut these edges with `distance` on Fusion's first face, and `second` (cm) on the other
    or `angle` (radians) from the first. Gives [(flip, edges, how far each cut reaches, proofs)]. The reach
    is in cm, and None where it isn't known."""
    rows = [_read(edge, label, flipped, distance, second, angle) for edge in edges]
    found = []
    for flip, own in _groups(rows, label, ctx, name, second is not None):
        reaches = [None if row.second is None else max(float(distance), row.second) for row in own]
        proofs = [proof for proof in (_proof(row, distance) for row in own) if proof is not None]
        found.append((flip, [row.edge for row in own], reaches, proofs))
    return found


def _fits(sizes, wanted):
    return all(abs(a - b) <= _FIT for a, b in zip(sizes, wanted))


def prove(feature, entry):
    """Compare the finished chamfer in Fusion with the sizes on each face. The marker is just after the
    step. Refuses what is certainly wrong, and says nothing where Fusion doesn't show it."""
    from . import face_moves, unpicked_blend
    proofs, made = entry.pop("_sides"), []
    faces = _feature_faces(feature) or []
    for face in faces:
        try:
            made.append(face_moves._face(face))
        except _UNREADABLE:
            continue
    alone = (len(faces) == 1 and len(entry["edges"]) == 1
             and not entry.get("_more_steps") and not entry.get("opposite_edges"))
    for proof in proofs:
        try:
            shown = [unpicked_blend._chamfer_size(face, *proof.faces, proof.points) for face in made]
        except _UNREADABLE:
            continue
        shown = [sizes for sizes in shown if sizes is not None]
        if any(_fits(sizes, proof.sizes) for sizes in shown):
            continue
        if any(_fits(sizes, proof.sizes[::-1]) for sizes in shown):
            raise Unsupported(f"at the edge at {_place(proof.at)} mm, the finished chamfer in Fusion has its two sizes "
                              "the other way around than its settings say, so it isn't proven which face gets which")
        if alone and shown:
            (a, b), (c, d) = ([units.cm_to_mm(v) for v in sizes] for sizes in (shown[0], proof.sizes))
            raise Unsupported(f"the finished chamfer in Fusion cuts {a:.6g} mm and {b:.6g} mm off the faces of the "
                              f"edge at {_place(proof.at)} mm, but its settings give {c:.6g} mm and {d:.6g} mm")
