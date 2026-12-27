"""Thin extrudes: walls along the outline of a profile, or along open sketch curves.

SolidCraft (read in its source, 0.62.0 and 0.72.0 alike: crates/sketch/src/thin.rs) walks curves that
meet end to end as one chain. A closed chain runs counterclockwise, and an open one runs so that it bends
to the left. A straight one runs the way its first listed curve was drawn. "inside" is to the left of the
chain and "outside" to its right. The ends of an open wall are square, and its corners are sharp.

Fusion names its sides One and Two, and nothing here knows which is which. The side faces of the finished
step tell: all of them have to lie where SolidCraft's wall has them on one side, and not on the other.
Lengths are in mm.
"""

import math
from types import SimpleNamespace

from . import formulas, geometry, units
from .common import items, native, param_value, type_name
from .features import Unsupported, _tries

SAME = 1e-3       # mm between a face and the place where the wall has it
_MEET = 1e-6      # mm between two ends that SolidCraft takes for one
_STRAIGHT = 1e-9  # SolidCraft: a chain is straight below this area, as a share of its squared length
_SHARP = 3.9      # wall thicknesses to the tip of a corner. SolidCraft cuts corners off at 4
_NAMES = {"center": "in the middle of its curves", "inside": "inside its curves", "outside": "outside its curves"}


# ---- the step's own values

def _locations():
    """The values of Fusion's enum for the place of the wall, by our names for them."""
    try:
        import adsk.fusion
    except ImportError:
        raise Unsupported("thin extrude: Fusion does not list the choices for which side of the profile has the wall") from None
    values = {}
    for enum_name in ("ThinExtrudeWallLocation", "ThinExtrudeWallLocations"):
        enum = getattr(adsk.fusion, enum_name, None)
        for side, members in (
            ("center", ("Center", "CenterThinExtrudeWallLocation")),
            ("side_one", ("Side1", "Side1ThinExtrudeWallLocation")),
            ("side_two", ("Side2", "Side2ThinExtrudeWallLocation")),
        ):
            for member in members:
                value = getattr(enum, member, None)
                if value is not None:
                    values.setdefault(side, []).append(value)
    if not values:
        raise Unsupported("thin extrude: Fusion does not list the choices for which side of the profile has the wall")
    return values


def read(feature):
    """The row's `thin`: its thickness, and "center", or "side_one" or "side_two" until `settle` finds
    the side. These are the feature's evaluated properties, not those of an input or an extent."""
    thickness = units.cm_to_mm(param_value(getattr(feature, "thinExtrudeWallThicknessOne", None), 0.0))
    location = getattr(feature, "thinExtrudeWallLocationOne", None)
    if location is None:
        raise Unsupported("thin extrude: Fusion does not give which side of the profile has the wall")
    values = _locations()

    def named(value):
        return next((side for side, known in values.items() if value in known), None)
    side = named(location)
    if side is None:
        raise Unsupported("thin extrude: Fusion gives an unknown choice for which side of the profile has the wall")
    if thickness <= 0:
        raise Unsupported("thin extrude: Fusion gives no wall thickness greater than zero")
    if bool(getattr(feature, "hasTwoExtents", False)):
        second = units.cm_to_mm(param_value(getattr(feature, "thinExtrudeWallThicknessTwo", None), 0.0))
        other = named(getattr(feature, "thinExtrudeWallLocationTwo", None))
        # Two one-sided walls may still be one: only the faces show whether both are on the same side.
        if second != thickness or other is None or (side == "center") != (other == "center"):
            raise Unsupported("thin extrude: different walls on the two sides of the sketch cannot be exported")
        thickness = formulas.only((thickness, second))
    return {"thickness_mm": thickness, "side": side}


def _picked(feature):
    """Flatten Paths using the same collection reader as bare PathEntity selections."""
    return [entity for piece in items(feature.profile)
            for entity in (items(piece) if type_name(piece) == "Path" else [piece])]


def is_open(feature):
    """Whether the wall runs along picked curves instead of the outline of a region."""
    return any(type_name(piece) == "PathEntity" for piece in _picked(feature))


def open_profile(feature, ctx):
    """(sketch id, curve ids, the curves, a stand-in with the frame of a profile) of such a wall."""
    from . import surfaces
    if any(type_name(piece) != "PathEntity" for piece in _picked(feature)):
        raise Unsupported("a thin extrude of regions and single curves together")
    curves = [native(piece.entity) for piece in _picked(feature)]
    sketch, ids = surfaces._sketch_curves(curves, ctx, "the profile")
    stand_in = SimpleNamespace(objectType="adsk::fusion::Profile", parentSketch=curves[0].parentSketch)
    _check_ends(feature, stand_in)
    return sketch, ids, curves, stand_in


def _check_ends(feature, stand_in):
    """Refuse an end that is found with points inside a region: open curves have none."""
    from .features import _profile_frame
    normal = geometry.normalize(units.vector3(_profile_frame(stand_in)[3]))
    ends = ([feature.extentOne, feature.extentTwo] if bool(getattr(feature, "hasTwoExtents", False))
            else [getattr(feature, "extentOne", None) or getattr(feature, "extentDefinition", None)])
    for end in ends:
        if type_name(end) != "ToEntityExtentDefinition":
            continue
        try:
            target = native(getattr(end, "entity", None) or getattr(end, "toEntity", None))
        except RuntimeError:
            continue  # the target reader says so
        plane = getattr(target, "geometry", None)
        if type_name(target) not in ("BRepFace", "BRepBody"):
            continue
        if (type_name(plane) != "Plane"
                or abs(abs(geometry.dot(geometry.normalize(units.vector3(plane.normal)), normal)) - 1) > 1e-8):
            raise Unsupported("a thin extrude along open curves that ends on a body, or on a slanted or curved face")


# ---- the curves

def _piece(points, center=None, radius=None, free=False):
    piece = SimpleNamespace(points=points, center=center, radius=radius, free=free, left_turn=None)
    if center is not None:
        a, b = (_minus(point, center) for point in points[:2])
        piece.left_turn = _cross(a, b) > 0
    return piece


def _minus(a, b):
    return [a[0] - b[0], a[1] - b[1]]


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _unit(v):
    size = math.hypot(*v)
    if size <= 1e-12:
        raise Unsupported("thin extrude: a curve of its profile has no length")
    return [v[0] / size, v[1] / size]


def _row_piece(sketch, eid, curve=None):
    """A whole curve of a sketch row."""
    from . import surfaces
    kind, row = surfaces._drawn(sketch, eid)
    if row is None and curve is None:
        raise Unsupported("thin extrude: a curve of its profile can't be read")
    points = [[float(v) for v in point] for point in surfaces._along(sketch, eid, curve)[0]]
    if kind in ("arcs", "circles"):
        return _piece(points, [float(v) for v in row["center"]], float(row["radius_mm"]))
    return _piece(points, free=kind == "splines")


def _shape_piece(shape):
    """A piece of a region's outline, which can be a part of its sketch curve."""
    from .cuts import curve_points
    points = [[v * units.CM_TO_MM for v in point[:2]] for point in curve_points(shape)]
    kind = type_name(shape)
    if kind in ("Arc3D", "Circle3D"):
        return _piece(points, [shape.center.x * units.CM_TO_MM, shape.center.y * units.CM_TO_MM],
                      float(shape.radius) * units.CM_TO_MM)
    return _piece(points, free=kind != "Line3D")


def _loop_pieces(sketch, profile, ref):
    """The pieces of each outline of one region."""
    if type_name(profile) != "Profile":  # the outline of a model face was drawn into the row
        return [[_row_piece(sketch, eid) for eid in loop["curves"]] for loop in ref["loops"]]
    found = []
    for loop, named in zip(items(profile.profileLoops), ref["loops"]):
        parts = items(loop.profileCurves)
        shapes = [getattr(part, "geometry", None) for part in parts]
        if all(shape is not None for shape in shapes):
            found.append([_shape_piece(shape) for shape in shapes])
        elif len(named["curves"]) == len(parts):
            found.append([_row_piece(sketch, eid) for eid in named["curves"]])
        else:
            raise Unsupported("thin extrude: a curve of its profile can't be read")
    return found


def _turned(piece):
    other = SimpleNamespace(**vars(piece))
    other.points = piece.points[::-1]
    other.left_turn = None if piece.left_turn is None else not piece.left_turn
    return other


def _chains(pieces, near):
    """The pieces end to end, each chain in SolidCraft's direction. Ends within `near` are one."""
    spots, at, ends = [], {}, []
    for n, piece in enumerate(pieces):
        pair = []
        for point in (piece.points[0], piece.points[-1]):
            apart = [math.dist(point, spot) for spot in spots]
            spot = next((i for i, gap in enumerate(apart) if gap <= near), None)
            if spot is None:
                if any(gap <= SAME for gap in apart):
                    raise Unsupported("thin extrude: two of its curves nearly meet, so it isn't known whether "
                                      "SolidCraft joins their walls")
                spot = len(spots)
                spots.append(point)
            at.setdefault(spot, []).append(n)
            pair.append(spot)
        ends.append(pair)
    if any(len(users) > 2 for users in at.values()):
        raise Unsupported("thin extrude: more than two of its curves meet in one point")
    left, runs = set(range(len(pieces))), []

    def follow(n, spot):
        run = []
        while n is not None:
            left.discard(n)
            first, last = ends[n]
            run.append((n, first != spot))
            spot = last if first == spot else first
            n = next((other for other in at[spot] if other in left), None)
        return run
    for spot, users in at.items():
        if len(users) == 1 and users[0] in left:
            runs.append((follow(users[0], spot), False))
    while left:
        n = min(left)
        runs.append((follow(n, ends[n][0]), True))
    return [_directed(pieces, run, closed) for run, closed in runs]


def _directed(pieces, run, closed):
    chain = [_turned(pieces[n]) if back else pieces[n] for n, back in run]
    start = chain[0].points[0]
    around = [_minus(point, start) for piece in chain for point in piece.points]
    area = sum(_cross(a, b) for a, b in zip(around, around[1:])) / 2
    length = sum(math.dist(a, b) for a, b in zip(around, around[1:]))
    bend = abs(area) / length ** 2 if length else 0.0
    if closed and bend <= _STRAIGHT * 1e3:
        raise Unsupported("thin extrude: an outline of its profile has no inside")
    if not closed and _STRAIGHT / 100 < bend < _STRAIGHT * 1000:
        raise Unsupported("thin extrude: its open curves bend so little that it isn't known to which side")
    backward = area < 0 if bend > _STRAIGHT else min(run)[1]
    if backward:
        chain = [_turned(piece) for piece in reversed(chain)]
    return SimpleNamespace(pieces=chain, closed=closed)


def _check_apart(chains):
    """Regions that share a curve or a corner get one wall in SolidCraft, along another outline."""
    corners = [[piece.points[0] for piece in chain.pieces] for chain in chains]
    for n, chain in enumerate(corners):
        for other in corners[:n]:
            if any(math.dist(a, b) <= SAME for a in chain for b in other):
                raise Unsupported("a thin extrude of regions that touch each other")


def before(thin, sketch, refs, profiles, curves, suppressed):
    """What `settle` needs, read just before the step. `curves` are those of an open wall."""
    if suppressed:
        raise Unsupported("a suppressed thin extrude has no faces that show where its wall is")
    if curves:
        chains = _chains([_row_piece(sketch, eid, curve) for eid, curve in zip(refs, curves)], _MEET)
    else:
        chains = []
        for profile, ref in zip(profiles, refs):
            for pieces in _loop_pieces(sketch, profile, ref):
                found = _chains(pieces, SAME)
                if len(found) != 1 or not found[0].closed:
                    raise Unsupported("thin extrude: an outline of its profile isn't one closed chain of curves")
                chains += found
        _check_apart(chains)
    plane, size = sketch["plane"], float(thin["thickness_mm"])
    origin, x, y = ([float(v) for v in plane[key]] for key in ("origin", "x_dir", "y_dir"))
    # How thick the wall is to the left of the chains and to their right.
    walls = ({"center": (size / 2, size / 2)} if thin["side"] == "center"
             else {"inside": (size, 0.0), "outside": (0.0, size)})
    return {"chains": chains, "walls": walls, "size": size, "level": 0.0, "halves": (),
            "frame": (origin, x, y, geometry.normalize(geometry.cross(x, y)))}


# ---- the finished faces

def _side_faces(feature, frame):
    from .extrude_ends import _step_faces
    origin, x, y, normal = frame

    def flat(point):
        away = [a - b for a, b in zip(units.point3_mm(point), origin)]
        return [float(geometry.dot(away, axis)) for axis in (x, y, normal)]

    def lean(vector):
        return abs(geometry.dot(geometry.normalize(units.vector3(vector)), normal))
    found = []
    try:
        faces = _step_faces(feature, "sideFaces")
        # Of a wall along open curves, Fusion lists the bottom and the top among the side faces as well.
        faces = [face for face in faces or _step_faces(feature, "faces")
                 if type_name(face.geometry) != "Plane" or lean(face.geometry.normal) < 1 - 1e-8]
        for face in faces:
            shape = face.geometry
            row = SimpleNamespace(kind=type_name(shape), spots=[flat(point) for point in (
                face.pointOnFace, *(vertex.geometry for vertex in items(face.vertices)),
                *(edge.pointOnEdge for edge in items(face.edges)))])
            if row.kind == "Plane" and lean(shape.normal) > 1e-6:
                row.kind = "slanted"
            elif row.kind == "Cylinder":
                if abs(lean(shape.axis) - 1) > 1e-8:
                    row.kind = "slanted"
                row.center, row.radius = flat(shape.origin)[:2], float(shape.radius) * units.CM_TO_MM
            found.append(row)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        raise Unsupported("thin extrude: the side faces that it left can't be read") from None
    if not found:
        raise Unsupported("thin extrude: it left no side face that shows where its wall is")
    return found


def _beside(face, piece, left, size):
    """Whether a face is the one that a wall has `left` to the left of a piece."""
    if piece.center is not None:
        radius = piece.radius - left if piece.left_turn else piece.radius + left
        return (face.kind == "Cylinder" and radius > SAME and math.dist(face.center, piece.center) <= SAME
                and abs(face.radius - radius) <= SAME)
    if piece.free:
        if face.kind == "slanted":
            return False
        away, side = _off(face.spots[0], piece.points)
        return abs(away - abs(left)) <= SAME and (not left or side * left > 0)
    if face.kind != "Plane":
        return False
    start, end = piece.points[0], piece.points[-1]
    way = _unit(_minus(end, start))
    places = [_minus(spot, start) for spot in face.spots]
    if any(abs(_cross(way, place) - left) > SAME for place in places):
        return False
    # A corner can carry the face past the ends of its line.
    along, reach = [geometry.dot(place, way) for place in places], _SHARP * size
    return max(along) > -reach and min(along) < math.dist(start, end) + reach


def _off(spot, points):
    """(how far a place is from a chain of points, 1 to its left or -1 to its right)."""
    best = (math.inf, 0)
    for a, b in zip(points, points[1:]):
        way, to = _minus(b, a), _minus(spot, a)
        square = geometry.dot(way, way)
        if square <= 0:
            continue
        share = max(0.0, min(1.0, geometry.dot(to, way) / square))
        gap = math.hypot(to[0] - share * way[0], to[1] - share * way[1])
        if gap < best[0]:
            best = (gap, math.copysign(1, _cross(way, to)))
    return best


def _way(piece, at_end):
    """The direction of a piece at its start or its end."""
    if piece.center is None:
        a, b = piece.points[-2:] if at_end else piece.points[:2]
        return _unit(_minus(b, a))
    out = _unit(_minus(piece.points[-1 if at_end else 0], piece.center))
    return [-out[1], out[0]] if piece.left_turn else [out[1], -out[0]]


def _ends_wall(face, chain, inside, outside):
    """Whether a face is the square end of an open wall."""
    if chain.closed or face.kind != "Plane":
        return False
    for piece, at_end in ((chain.pieces[0], False), (chain.pieces[-1], True)):
        way, corner = _way(piece, at_end), piece.points[-1 if at_end else 0]
        places = [_minus(spot, corner) for spot in face.spots]
        # The direction of a spline is that of its last short straight piece.
        near = SAME + (5e-3 * max(inside, outside) if piece.free else 0.0)
        if all(abs(geometry.dot(place, way)) <= near
               and -outside - SAME <= _cross(way, place) <= inside + SAME for place in places):
            return True
    return False


def _found(faces, chains, inside, outside, size):
    """(how many of the faces the wall has, {(chain, piece, side): the faces there})."""
    fit, there = 0, {}
    for face in faces:
        keys = [(c, p, side) for c, chain in enumerate(chains) for p, piece in enumerate(chain.pieces)
                for side, left in (("left", inside), ("right", -outside)) if _beside(face, piece, left, size)]
        for key in keys:
            there.setdefault(key, []).append(face)
        fit += bool(keys) or any(_ends_wall(face, chain, inside, outside) for chain in chains)
    return fit, there


def _shown(there, chains, inside, outside, whole):
    """Whether the faces show the wall along every chain. A new body has a face on both sides of each
    curve. A step that joins or cuts can lose some, so one that is off the curve is enough there."""
    thick = {"left": inside, "right": outside}
    for c, chain in enumerate(chains):
        if whole:
            if any((c, p, side) not in there for p in range(len(chain.pieces)) for side in thick):
                return False
        elif not any((c, p, side) in there for p in range(len(chain.pieces)) for side in thick if thick[side]):
            return False
    return True


def _reaching(there, level, way):
    """The same faces, without those that don't reach past the start of the step on one side of it."""
    kept = {key: [face for face in faces if any(way * (spot[2] - level) > SAME for spot in face.spots)]
            for key, faces in there.items()}
    return {key: faces for key, faces in kept.items() if faces}


def _check_corners(chains, inside, outside):
    for chain in chains:
        pairs = list(zip(chain.pieces, chain.pieces[1:]))
        if chain.closed and len(chain.pieces) > 1:
            pairs.append((chain.pieces[-1], chain.pieces[0]))
        for one, other in pairs:
            before_it, after_it = _way(one, True), _way(other, False)
            half = math.sqrt(max(0.0, (1 + geometry.dot(before_it, after_it)) / 2))
            # The wall is longer on the outer side of a corner: the right one where it turns left.
            if (outside if _cross(before_it, after_it) > 0 else inside) and half * _SHARP < 1:
                raise Unsupported("thin extrude: a corner is so sharp that SolidCraft cuts off the tip of its wall")


def settle(feature, entry, proof, ctx=None):
    """Take the side that all side faces of the finished step lie on.

    A wall that ends inside other material has no face left along some of its curves. When all faces
    that are left fit only one side, a trial takes that one, and the rebuilt shape decides."""
    if any(getattr(body, "isSolid", True) is False for body in items(getattr(feature, "bodies", None))):
        raise Unsupported("thin extrude: Fusion left a surface instead of a wall")
    if proof.get("infer"):
        _infer_finished(feature, entry, proof)
    if proof.get("trial"):
        return
    chains, faces = proof["chains"], _side_faces(feature, proof["frame"])
    whole, right, told, fits = entry["operation"] == "new", [], [], []
    for side, (inside, outside) in proof["walls"].items():
        fit, there = _found(faces, chains, inside, outside, proof["size"])
        words = f"{fit} of {len(faces)} fit a wall {_NAMES[side]}"
        if faces and fit == len(faces):
            fits.append(side)
        if fit == len(faces):
            if not _shown(there, chains, inside, outside, whole):
                words += ", but not every curve has its faces"
            elif not all(_shown(_reaching(there, proof["level"], way), chains, inside, outside, whole)
                         for way in proof["halves"]):
                words += ", but they don't show the walls of both extents"
            else:
                right.append(side)
        told.append(words)
    if len(right) != 1:
        reason = ("thin extrude: its finished side faces "
                  + ("fit a wall on either side of its curves" if right
                     else "don't show where its wall is: " + "; ".join(told)))
        if len(fits) != 1 or not _tries(ctx, entry.get("name"), reason):
            raise Unsupported(reason)
        right = fits
    _check_corners(chains, *proof["walls"][right[0]])
    entry["thin"] = {**entry["thin"], "side": right[0]}


def _infer_finished(feature, entry, proof):
    """Read a centered straight wall only when both parallel sides show its width."""
    faces = _side_faces(feature, proof["frame"])
    widths = []
    for chain in proof["chains"]:
        for piece in chain.pieces:
            if piece.center is not None or piece.free:
                raise Unsupported("thin extrude: missing wall values need two flat parallel side faces per line")
            way = _unit(_minus(piece.points[-1], piece.points[0]))
            offsets = []
            for face in faces:
                if face.kind != "Plane":
                    continue
                values = [_cross(way, _minus(spot, piece.points[0])) for spot in face.spots]
                offset = values[0]
                if abs(offset) > SAME and all(abs(value - offset) <= SAME for value in values):
                    if _beside(face, piece, offset, abs(offset) * 2):
                        offsets.append(offset)
            pairs = [a - b for a in offsets for b in offsets
                     if a > SAME and b < -SAME and abs(a + b) <= SAME]
            if not pairs or max(pairs) - min(pairs) > SAME:
                raise Unsupported("thin extrude: missing wall values need two flat parallel side faces per line")
            widths.append(pairs[0])
    if not widths or max(widths) - min(widths) > SAME:
        raise Unsupported("thin extrude: its side faces disagree about wall thickness")
    size = widths[0]
    proof.update(size=size, walls={"center": (size / 2, size / 2)})
    entry["thin"] = {"thickness_mm": size, "side": "center"}
    if proof.get("distance"):
        from .extrude_ends import _step_faces
        origin, x, y, normal = proof["frame"]
        levels = []
        try:
            for face in _step_faces(feature, "startFaces", "endFaces"):
                shape = face.geometry
                if type_name(shape) != "Plane" or abs(abs(geometry.dot(
                        geometry.normalize(units.vector3(shape.normal)), normal)) - 1) > 1e-8:
                    raise ValueError()
                levels.append(geometry.dot([a - b for a, b in zip(units.point3_mm(shape.origin), origin)], normal))
        except (AttributeError, RuntimeError, TypeError, ValueError):
            raise Unsupported("thin extrude: its end faces don't show the missing distance") from None
        low, high = min(levels, default=0), max(levels, default=0)
        if high - low <= SAME or any(min(abs(h - low), abs(h - high)) > SAME for h in levels):
            raise Unsupported("thin extrude: its end faces don't show the missing distance")
        entry["extent"] = geometry.extrude_extent("one_side", high - low)
        entry["start_offset_mm"] = low
    # The side check still applies in full; only its failed proof can be tried.
    candidate = dict(entry)
    check = {k: v for k, v in proof.items() if k != "infer"}
    try:
        settle(feature, candidate, check)
    except Unsupported as exc:
        if not proof["ctx"].tries(entry["name"], str(exc)):
            raise
        proof["trial"] = True
