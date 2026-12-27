"""A contour flange: a sheet that follows an open chain of sketch lines and arcs.

Fusion's definition names the chain, but what its direction and orientation mean isn't proven. The
finished sheet shows it. The chain lies on one face of the sheet, or in the middle of it, so there
are three possible sheets. Each one gives a complete list of flat and round faces, with the corners
of each. The step is exported only when the faces of the finished body are exactly those of one of
them. That also proves the thickness, the bend radius, the width, and the curves themselves.

Offsets across the chain are positive to the left of its travel, seen against the sketch's normal.
SolidCraft puts the material on the right, or on the left with `flip`. It runs the chain from the
free end of the first curve in the list, and a single arc counterclockwise.

A chain of lines that starts at a corner of a plain plate goes on from that plate. SolidCraft has no
contour flange on an existing edge, but an edge flange at each corner of the chain makes the same
sheet. The finished body then has to be exactly the sheet along the plate and the chain together.
"""

import math
from typing import NamedTuple, Optional, Tuple

from . import features, formulas, geometry, surfaces, units
from .common import items, native, param_value, type_name
from .features import Unsupported

_MEET = 1e-5    # mm between two curve ends that are one, as in SolidCraft
_SMOOTH = 1e-6  # radians of turn up to which SolidCraft runs the sheet on without a bend
_ON = 1e-4      # mm between a corner of the finished sheet and where it has to be
_ROLL_K = 0.5   # SolidCraft lays a drawn arc out at the middle of the thickness
_MIN_GAP = 0.01  # mm, the smallest gap that SolidCraft takes in a rule


class Piece(NamedTuple):
    """A directed line or arc in the sketch, in mm. A line has no center. The sweep is in radians,
    positive counterclockwise. A bend that the chain doesn't draw has no curve id."""
    curve: Optional[str]
    start: Tuple[float, float]
    end: Tuple[float, float]
    center: Optional[Tuple[float, float]] = None
    radius: float = 0.0
    sweep: float = 0.0


class Face(NamedTuple):
    """A face in the sketch's own axes, in mm: its corners as (x, y, height)."""
    kind: str
    corners: list
    center: Optional[Tuple[float, float]] = None
    radius: float = 0.0
    inside: Optional[Tuple[float, float]] = None  # a point on the face


class Plate(NamedTuple):
    """The plain plate that a chain goes on from, read just before the step."""
    name: str
    along: Piece  # from its far end to the corner where the chain starts, on the face with that corner
    side: str     # where the rest of its thickness is, seen along it: "left" or "right"
    bottom: float
    top: float


def _shift(point, way, by):
    return point[0] + way[0] * by, point[1] + way[1] * by


def _left(way):
    return -way[1], way[0]


def _way(piece, at_end):
    """The unit direction of travel at the start or the end of a piece."""
    if piece.center is None:
        across = piece.end[0] - piece.start[0], piece.end[1] - piece.start[1]
        length = math.hypot(*across)
        return across[0] / length, across[1] / length
    at = piece.end if at_end else piece.start
    out = (at[0] - piece.center[0]) / piece.radius, (at[1] - piece.center[1]) / piece.radius
    return _left(out) if piece.sweep > 0 else (out[1], -out[0])


def _turn(before, after):
    """How far the chain turns between two pieces, in radians, positive to the left."""
    a, b = _way(before, True), _way(after, False)
    return math.atan2(a[0] * b[1] - a[1] * b[0], a[0] * b[0] + a[1] * b[1])


def _reversed(piece):
    return piece._replace(start=piece.end, end=piece.start, sweep=-piece.sweep)


def _piece(curve, kind, row):
    """A sketch row as SolidCraft runs it: a line as drawn, an arc counterclockwise."""
    start, end = tuple(row["start"]), tuple(row["end"])
    if kind == "lines":
        return Piece(curve, start, end)
    piece = Piece(curve, start, end, tuple(row["center"]), row["radius_mm"], math.radians(row["sweep_deg"]))
    return piece if piece.sweep > 0 else _reversed(piece)


def in_order(pieces):
    """The pieces end to end from one free end to the other, each one turned the way the chain runs."""
    def meets(point, skip):
        return [i for i, other in enumerate(pieces) if i != skip
                and min(math.dist(point, other.start), math.dist(point, other.end)) <= _MEET]

    if any(math.dist(piece.start, piece.end) <= _MEET for piece in pieces):
        raise Unsupported("a curve of its profile is closed or has no length")
    ends = [(i, back, meets(point, i)) for i, piece in enumerate(pieces)
            for back, point in ((False, piece.start), (True, piece.end))]
    if any(len(others) > 1 for _, _, others in ends):
        raise Unsupported("more than two curves of its profile meet in one point")
    free = [(i, back) for i, back, others in ends if not others]
    if len(free) != 2:
        raise Unsupported("its profile is a closed loop" if not free else "its profile is in several parts")
    at, back = free[0]
    chain, used = [], set()
    while True:
        used.add(at)
        chain.append(_reversed(pieces[at]) if back else pieces[at])
        following = [i for i in meets(chain[-1].end, at) if i not in used]
        if not following:
            break
        at = following[0]
        back = math.dist(chain[-1].end, pieces[at].end) < math.dist(chain[-1].end, pieces[at].start)
    if len(chain) != len(pieces):
        raise Unsupported("its profile is in several parts")
    return chain


def check_corners(chain):
    """Refuse the corners that SolidCraft doesn't bend. Returns whether there is one that it does."""
    bends = False
    for before, after in zip(chain, chain[1:]):
        turn = abs(_turn(before, after))
        if turn <= _SMOOTH:
            continue
        if before.center or after.center:
            raise Unsupported("an arc of its profile isn't tangent to the curve beside it, and SolidCraft "
                              "only bends between two lines")
        if math.pi - turn <= _SMOOTH:
            raise Unsupported("two lines of its profile turn back on each other")
        bends = True
    return bends


def _joined(chain):
    """The chain with each run of lines on one line, or of arcs on one circle, as one piece."""
    out = [chain[0]]
    for piece in chain[1:]:
        last = out[-1]
        smooth = abs(_turn(last, piece)) <= _SMOOTH
        if smooth and last.center is None and piece.center is None:
            out[-1] = last._replace(end=piece.end)
        elif (smooth and last.center and piece.center and math.dist(last.center, piece.center) <= _MEET
              and abs(last.radius - piece.radius) <= _MEET and last.sweep * piece.sweep > 0
              and abs(last.sweep + piece.sweep) < 2 * math.pi - _SMOOTH):
            out[-1] = last._replace(end=piece.end, sweep=last.sweep + piece.sweep)
        else:
            out.append(piece)
    return out


def rails(chain, low, high, radius):
    """The two faces along the chain of a sheet between the offsets `low` and `high`, each one as
    pieces end to end, or None when the sheet has no room for its bends.

    `radius` is the inside radius of a bend. The inside of a bend to the left is the face at `high`,
    and of one to the right the face at `low`, so both faces turn around one center. A drawn arc
    keeps its center: its radius shrinks toward the center and grows away from it.
    """
    found = []
    for offset in (low, high):
        rail = []
        begin = _shift(chain[0].start, _left(_way(chain[0], False)), offset)
        for i, piece in enumerate(chain):
            here = _left(_way(piece, True))
            end, onward, bend = _shift(piece.end, here, offset), None, None
            if i + 1 < len(chain) and abs(_turn(piece, chain[i + 1])) > _SMOOTH:
                turn, there = _turn(piece, chain[i + 1]), _left(_way(chain[i + 1], False))
                middle = high + radius if turn > 0 else low - radius
                share = middle / (1.0 + here[0] * there[0] + here[1] * there[1])
                center = _shift(_shift(piece.end, here, share), there, share)
                end, onward = _shift(center, here, offset - middle), _shift(center, there, offset - middle)
                bend = Piece(None, end, onward, center, abs(offset - middle), turn)
            if piece.center:
                # The center is to the left of an arc that turns left.
                shifted = piece.radius - offset * math.copysign(1.0, piece.sweep)
                if shifted <= _ON:
                    return None
                rail.append(piece._replace(start=begin, end=end, radius=shifted))
            else:
                way = _way(piece, True)
                if (end[0] - begin[0]) * way[0] + (end[1] - begin[1]) * way[1] <= _ON:
                    return None
                rail.append(piece._replace(start=begin, end=end))
            if bend:
                rail.append(bend)
            begin = onward or end
        found.append(rail)
    return found


def sheet_faces(both, bottom, top):
    """Every face of the sheet between two rails and two heights above the sketch."""
    def raised(points, *heights):
        return [(x, y, height) for x, y in points for height in heights]

    faces = [(raised((piece.start, piece.end), bottom, top), piece) for rail in both for piece in rail]
    faces += [(raised([rail[0].start for rail in both], bottom, top), None),
              (raised([rail[-1].end for rail in both], bottom, top), None)]
    outline = [point for rail in both for point in [rail[0].start, *(piece.end for piece in rail)]]
    return faces + [(raised(outline, height), None) for height in (bottom, top)]


def _same_corners(wanted, corners):
    left = list(corners)
    for corner in wanted:
        near = next((i for i, other in enumerate(left) if math.dist(corner, other) <= _ON), None)
        if near is None:
            return False
        del left[near]
    return not left


def _is(face, corners, piece):
    """Whether a face of the finished body is this one of the sheet."""
    round_piece = piece if piece is not None and piece.center else None
    if face.kind != ("Cylinder" if round_piece else "Plane") or not _same_corners(corners, face.corners):
        return False
    if round_piece is None:
        return True
    if (face.center is None or math.dist(face.center, piece.center) > _ON
            or abs(face.radius - piece.radius) > _ON):
        return False
    # The other part of the circle has the same corners.
    begin, at = (math.atan2(point[1] - piece.center[1], point[0] - piece.center[0])
                 for point in (piece.start, face.inside))
    turned = math.copysign(1.0, piece.sweep) * (at - begin) % (2 * math.pi)
    return turned <= abs(piece.sweep) + _SMOOTH or turned >= 2 * math.pi - _SMOOTH


def fit(chain, faces, thickness, radius):
    """(side, rails, bottom, top) of the only sheet whose faces are the finished ones. The side is
    "left" or "right" of the travel, or "center"."""
    heights = [corner[2] for face in faces for corner in face.corners]
    if not heights:
        raise Unsupported("the faces of the finished sheet have no corners to compare")
    bottom, top = min(heights), max(heights)
    if top - bottom <= _ON:
        raise Unsupported("the finished sheet has no width along the normal of its sketch")
    joined, found, best = _joined(chain), [], (0, 0)
    for drawn in [chain] if len(joined) == len(chain) else [chain, joined]:
        for side, low, high in (("left", 0.0, thickness), ("right", -thickness, 0.0),
                                ("center", -thickness / 2, thickness / 2)):
            both = rails(drawn, low, high, radius)
            if both is None:
                continue
            wanted, left = sheet_faces(both, bottom, top), list(faces)
            for corners, piece in wanted:
                match = next((i for i, face in enumerate(left) if _is(face, corners, piece)), None)
                if match is not None:
                    del left[match]
            matched = len(faces) - len(left)
            if matched == len(wanted) and not left:
                found.append((side, both, bottom, top))
            best = max(best, (matched, len(wanted)))
    if len(found) == 1:
        return found[0]
    if found:
        raise Unsupported("its finished faces fit more than one side of its profile")
    raise Unsupported(f"its finished faces fit neither side of its profile, nor its middle, at a thickness of "
                      f"{thickness:g} mm and a bend radius of {radius:g} mm. At most {best[0]} of "
                      f"{best[1]} faces are where they have to be. The body has {len(faces)} faces")


def flat_length(both, thickness, bend_k, arc_k):
    """The length of the unfolded sheet along its chain."""
    total = 0.0
    for one, other in zip(*both):
        if one.center is None:
            total += math.dist(one.start, one.end)
        else:
            k = arc_k if one.curve else bend_k
            total += abs(one.sweep) * (min(one.radius, other.radius) + k * thickness)
    return total


def _get(owner, key):
    """`owner.key`, None when there is no such property. One that Fusion refuses is named."""
    try:
        return features._read(owner, key)
    except AttributeError:
        return None


def _lead(kind, name):
    return f"{kind} {name}: contour flange: "


def _named(why, lead):
    """The refusal with the step's name in front. Its type stays: it says whether Fusion's own problem
    with the step is worth telling."""
    return type(why)(lead + str(why))


def _profile_curves(definition):
    """The sketch curves that the definition names, whole."""
    curves = []
    for piece in items(_get(definition, "profiles")):
        kind = type_name(piece)
        if kind == "Profile":
            curves += [native(part.sketchEntity) for loop in items(piece.profileLoops)
                       for part in items(loop.profileCurves)]
        elif kind == "PathEntity":
            curves.append(native(piece.entity))
        elif kind in ("SketchLine", "SketchArc"):
            curves.append(piece)
        else:
            raise Unsupported(f"its profile has a {kind or 'piece of an unknown kind'}, not sketch curves")
    if not curves:
        raise features.LostInput("Fusion doesn't list the curves of its profile")
    return curves


def _read(feature, ctx):
    definition = _get(feature, "definition")
    if definition is None:
        raise Unsupported("its definition is unavailable")
    try:
        curves = _profile_curves(definition)
    except Unsupported:
        raise
    except (AttributeError, RuntimeError, TypeError) as exc:
        raise Unsupported(f"the curves of its profile can't be read: {exc}") from exc
    sketch, ids = surfaces._sketch_curves(curves, ctx, "its profile")
    row = ctx.sketch_entries.get(sketch)
    if row is None:
        raise Unsupported("its sketch isn't exported")
    pieces = []
    for curve in ids:
        kind, drawn = surfaces._drawn(row, curve)
        if kind not in ("lines", "arcs"):
            raise Unsupported("its profile has a curve that is neither a line nor an arc, and SolidCraft can't "
                              "unfold a sheet along one")
        if drawn["construction"]:
            raise Unsupported("its profile has a construction curve")
        pieces.append(_piece(curve, kind, drawn))
    chain = in_order(pieces)
    return sketch, chain, check_corners(chain)


def read(feature, tid, name, suppressed, ctx):
    """The step with its chain of curves, and the plate that it goes on from, read just before it.
    `settle` reads the rest just after it."""
    lead = _lead(type_name(feature), name)
    if suppressed:
        raise Unsupported(lead + "it is suppressed, so no finished face shows which side its sheet is on")
    try:
        sketch, chain, bends = _read(feature, ctx)
        plate, chain = _plate_before(feature, chain, ctx.sketch_entries[sketch]["plane"], ctx)
    except Unsupported as why:
        raise _named(why, lead) from why
    entry = {"id": tid, "name": name, "kind": "sheet_contour", "suppressed": False, "sketch": sketch,
             "curves": [piece.curve for piece in chain], "_contour": (lead, chain, bends, plate)}
    if plate:
        # Until the finished body shows that it isn't a sheet of its own, it works on the plate.
        entry.update(kind="sheet_flange", _on_body=plate.name)
    return entry


def plate_of(faces, corner):
    """(the line along the plate to `corner`, the side of its thickness, bottom, top) when the faces
    are those of a plain plate that stands along the normal of the sketch and has that corner. The
    line starts at the plate's far end. None for any other body. `corner` is in the sketch."""
    points = []
    for at in (at for face in faces for at in face.corners):
        if all(math.dist(at, other) > _ON for other in points):
            points.append(at)
    heights = sorted(at[2] for at in points)
    if len(faces) != 6 or any(face.kind != "Plane" or len(face.corners) != 4 for face in faces) or len(points) != 8:
        return None
    ends = [[at[:2] for at in points if abs(at[2] - height) <= 2 * _ON] for height in (heights[0], heights[-1])]
    if any(len(end) != 4 for end in ends) or any(
            min(math.dist(at, other) for other in ends[1]) > 2 * _ON for at in ends[0]):
        return None
    here = [at for at in ends[0] if math.dist(at, corner) <= 2 * _ON]
    if len(here) != 1:
        return None
    # The nearest of the others is across the thickness, and the farthest is across the corner.
    across, far, opposite = sorted((at for at in ends[0] if at != here[0]), key=lambda at: math.dist(at, here[0]))
    along = Piece(None, far, corner)
    way, width = _way(along, True), (across[0] - corner[0], across[1] - corner[1])
    square = abs(width[0] * way[0] + width[1] * way[1]) <= 3 * _ON
    whole = math.dist((far[0] + width[0], far[1] + width[1]), opposite) <= 4 * _ON
    if not square or not whole:
        return None
    left = _left(way)
    side = "left" if width[0] * left[0] + width[1] * left[1] > 0 else "right"
    return along, side, math.hypot(*width), heights[0], heights[-1]


def _plate_before(feature, chain, plane, ctx):
    """(the plate that the chain goes on from or None, the chain running away from it)."""
    if getattr(ctx, "read_only", False):
        return None, chain  # its bodies are the finished ones
    bases = {base["body_name"]: base for base in ctx.sheet_bases if base.get("body_name")}
    bodies = []
    for body in features.part_bodies(feature, ctx):
        try:
            bodies.append((str(body.name), _finished_faces(body, plane)))
        except (AttributeError, RuntimeError, TypeError, ValueError):
            continue  # not a plate; the finished body shows whether the step changed it
    found = []
    for name, faces in bodies:
        for way in (chain, [_reversed(piece) for piece in reversed(chain)]):
            plate = plate_of(faces, way[0].start) if name in bases else None
            if plate and abs(plate[2] - bases[name]["thickness_mm"]) <= 3 * _ON:
                found.append((name, plate, way))
    if not found:
        return None, chain
    if len(found) > 1:
        raise Unsupported("its profile touches more than one corner of a plate, so it isn't certain where it starts")
    name, (along, side, _, bottom, top), way = found[0]
    corner = [(*along.end, height) for height in (bottom, top)]
    if ctx.body_copies or any(math.dist(at, other) <= 3 * _ON for body, faces in bodies if body != name
                              for face in faces for other in face.corners for at in corner):
        raise Unsupported(f"another body may touch the edge of {name} where it starts, and SolidCraft finds that "
                          "edge by a point")
    if ctx.starts.active():
        raise Unsupported(f"it starts at {name}, and an earlier step couldn't be exported, so that body may be "
                          "stored without its sheet metal rule")
    return Plate(name, along, side, bottom, top), way


def _rule(feature, bends):
    """(the rule for the emitter, the bend radius of this step)."""
    try:
        return _rule_values(feature, bends)
    except Unsupported:
        raise
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        raise Unsupported(f"its sheet metal rule can't be read: {exc}") from exc


def _rule_values(feature, bends):
    rule = features._sheet_rule(feature)
    if rule is None:
        raise Unsupported("its sheet metal rule is unavailable")
    thickness, radius = features._rule_mm(rule, "thickness"), features._rule_mm(rule, "bendRadius")
    k = param_value(getattr(rule, "kFactor", None))
    for what, value, good in (("thickness", thickness, lambda v: v > 0), ("bend radius", radius, lambda v: v >= 0),
                              ("K-factor", k, lambda v: 0 <= v <= 1)):
        if value is None or not math.isfinite(value) or not good(value):
            raise Unsupported(f"the {what} of its sheet metal rule is unavailable or out of range ({value})")
    if radius == 0:
        raise Unsupported("the bend radius of its sheet metal rule is zero, and SolidCraft takes no such rule")
    values = {"thickness": thickness, "bend_radius": radius, "k_factor": float(k), "unfold_method": "k_factor"}
    gap = features._rule_mm(rule, "gap")
    if gap is not None and math.isfinite(gap):
        if gap < _MIN_GAP:
            raise Unsupported(f"the gap of its sheet metal rule is {gap:g} mm, and SolidCraft takes no rule with "
                              f"less than {_MIN_GAP:g} mm")
        values["gap"] = gap
    # This sheet has no relief of its own. The rule states it for the flanges that are added later,
    # which refuse a shape that isn't stated here.
    relief = getattr(rule, "reliefShape", None)
    if relief == features._RELIEF_TEAR:
        values["bend_relief_shape"] = "tear"
    elif relief == 0:
        width, depth = (features._rule_mm(rule, key) for key in ("reliefWidth", "reliefDepth"))
        if any(value is None or not math.isfinite(value) or value <= 0 for value in (width, depth)):
            raise Unsupported("the size of its rule's Straight bend relief is unavailable")
        values.update(bend_relief_shape="rectangular", relief_width=width, relief_depth=depth)
    try:
        override = feature.bendRadiusOverride
    except (AttributeError, RuntimeError):
        override = None  # the faces show whether the rule's radius is the right one
    if features._overridden(override):
        radius = features._rule_mm(override, "bendRadius")
        if radius is None or not math.isfinite(radius):
            raise Unsupported("the value of its bend radius override is unavailable")
    if bends and radius <= 0:
        raise Unsupported("its bend radius is zero, and SolidCraft needs one that isn't")
    return values, radius


def _finished_faces(body, plane):
    """The faces of a body in the axes of the sketch."""
    x, y = geometry.normalize(plane["x_dir"]), geometry.normalize(plane["y_dir"])
    normal = geometry.cross(x, y)

    def inside(point):
        away = [a - b for a, b in zip(units.point3_mm(point), plane["origin"])]
        return tuple(geometry.dot(away, axis) for axis in (x, y, normal))

    found = []
    for face in items(body.faces):
        surface = face.geometry
        kind, center, radius, at = type_name(surface), None, 0.0, None
        if kind == "Cylinder":
            axis = geometry.normalize(units.vector3(surface.axis))
            if abs(abs(geometry.dot(axis, normal)) - 1.0) <= 1e-9:
                center, radius = inside(surface.origin)[:2], units.cm_to_mm(surface.radius)
                at = inside(face.pointOnFace)[:2]
        found.append(Face(kind, [inside(vertex.geometry) for vertex in items(face.vertices)], center, radius, at))
    return found


def _sheet_body(feature, ctx, plate):
    bodies = items(_get(feature, "bodies"))
    if len(bodies) != 1 or not getattr(bodies[0], "name", None):
        raise Unsupported(f"it needs one finished body with a name, and Fusion lists {len(bodies)}")
    if str(bodies[0].name) in ctx.named_bodies and (plate is None or bodies[0].name != plate.name):
        raise Unsupported(f"it is built onto {bodies[0].name}, a body from an earlier step, and how Fusion "
                          "joins it to the edge there isn't proven")
    return bodies[0]


def _sketch_at(sketch, entry, chain, height):
    """The chain's own sketch on a plane `height` along the normal, where the sheet begins."""
    plane = sketch["plane"]
    x, y = plane["x_dir"], plane["y_dir"]
    normal = geometry.normalize(geometry.cross(x, y))
    origin = [at + height * along for at, along in zip(plane["origin"], normal)]
    moved = {"origin": origin, "x_dir": list(x), "y_dir": list(y)}
    standard, offset = geometry.classify_plane(origin, x, y)
    if standard:
        moved.update(standard=standard, offset_mm=offset)
    curves = {piece.curve for piece in chain}
    row = {"id": entry["id"] + "_profile", "name": f"{entry['name']} Profile", "kind": "sketch",
           "suppressed": False, "plane": moved,
           **{kind: [dict(line) for line in sketch[kind] if line["id"] in curves] for kind in ("lines", "arcs")},
           "circles": [], "points": [], "constraints": [], "dimensions": []}
    formulas.leave_out(row, "plane.offset_mm", plane.get("offset_mm"))
    return row


def bend_flanges(chain, side, bottom, top):
    """[what SolidCraft's edge flange needs, without its radius] for each corner of a chain of lines,
    with the picked point in the sketch's axes.

    Each one stands on the far edge of the line before it, on the face with the chain. It turns
    toward that face, or with `flip` toward the thickness. Then the chain is on the outside of the
    bend, so the outer faces meet at the corner; otherwise the inner ones do."""
    made = []
    for before, after in zip(chain, chain[1:]):
        turn = _turn(before, after)
        toward = (turn > 0) == (side == "left")
        made.append({"edges": [(*before.end, (bottom + top) / 2)], "height": math.dist(after.start, after.end),
                     "angle": abs(math.degrees(turn)), "position": "inside" if toward else "material_outside",
                     "height_from": "outer" if toward else "inner", "flip": toward})
    return made


def _settle_on_plate(feature, entry, chain, plate, body, plane, ctx):
    """Turn the entry into the edge flanges that go on from the plate."""
    if any(piece.center for piece in chain):
        raise Unsupported(f"it goes on from {plate.name}, and its profile has an arc. SolidCraft's edge flange "
                          "only bends at a corner of two lines")
    values, radius = _rule(feature, True)
    base = next(row for row in ctx.sheet_bases if row.get("body_name") == plate.name)
    signature = features._rule_signature(features._sheet_rule(feature))
    if signature[0] is None or getattr(ctx, "sheet_rule_records", {}).get(base["id"]) != signature:
        raise Unsupported(f"it isn't certain that {plate.name} has the same sheet metal rule, and SolidCraft bends "
                          "an existing sheet by the rule of that sheet")
    if abs(_turn(plate.along, chain[0])) <= _SMOOTH:
        raise Unsupported(f"its profile runs straight on from {plate.name}, and SolidCraft needs a bend there")
    whole = _joined([plate.along, *chain])
    check_corners(whole)
    try:
        faces = _finished_faces(body, plane)
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        raise Unsupported(f"the faces of its finished sheet can't be read: {exc}") from exc
    side, _, bottom, top = fit(whole, faces, values["thickness"], radius)
    if side != plate.side or abs(bottom - plate.bottom) > 2 * _ON or abs(top - plate.top) > 2 * _ON:
        raise Unsupported(f"its finished sheet doesn't go on from {plate.name} along that whole edge")
    x, y = geometry.normalize(plane["x_dir"]), geometry.normalize(plane["y_dir"])
    normal = geometry.cross(x, y)
    steps = []
    for number, bend in enumerate(bend_flanges(whole, side, bottom, top), 1):
        name = entry["name"] if number == 1 else f"{entry['name']} Bend {number}"
        points = [[o + u * a + v * b + h * c for o, a, b, c in zip(plane["origin"], x, y, normal)]
                  for u, v, h in bend["edges"]]
        steps.append({"id": entry["id"] if number == 1 else f"{entry['id']}_b{number}", "name": name,
                      "suppressed": False, "kind": "sheet_flange",
                      "parameters": {**bend, "type": "edge", "name": name, "edges": points, "radius": radius,
                                     "bend_relief_shape": "tear"}})
    entry.clear()
    entry.update(steps[0])
    if len(steps) > 1:
        entry["_more_steps"] = steps[1:]
        ctx.split_steps[entry["name"]] = [step["name"] for step in steps]
    ctx.warn(f"Info: {entry['name']}: it goes on from {plate.name}, so it is exported as "
             f"{'an edge flange' if len(steps) == 1 else f'{len(steps)} edge flanges'} with the sizes of its profile. "
             "A later change of its sketch doesn't change them")


def _settle(feature, entry, chain, bends, plate, ctx):
    body = _sheet_body(feature, ctx, plate)
    if plate and body.name == plate.name:
        return _settle_on_plate(feature, entry, chain, plate, body, ctx.sketch_entries[entry["sketch"]]["plane"], ctx)
    entry["kind"] = "sheet_contour"
    values, radius = _rule(feature, bends)
    sketch = ctx.sketch_entries[entry["sketch"]]
    try:
        faces = _finished_faces(body, sketch["plane"])
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        raise Unsupported(f"the faces of its finished sheet can't be read: {exc}") from exc
    side, both, bottom, top = fit(chain, faces, values["thickness"], radius)
    entry.update(rule=values, body_name=str(body.name), flip=side == "left",
                 orientation="center" if side == "center" else "side1", distance_mm=round(top - bottom, 9),
                 reverse=abs(top) <= _ON, symmetric=abs(top + bottom) <= _ON)
    if bends and radius != values["bend_radius"]:
        entry["radius_mm"] = radius
    if any(piece.center for piece in chain):
        k = values["k_factor"]
        longer = (flat_length(both, values["thickness"], k, _ROLL_K) - flat_length(both, values["thickness"], k, k))
        if abs(longer) > 1e-6:
            ctx.warn(f"Info: {entry['name']}: SolidCraft unfolds a drawn arc at the middle of the thickness, not "
                     f"at the rule's K-factor of {k:g}. The flat pattern is {abs(longer):.4f} mm "
                     f"{'longer' if longer > 0 else 'shorter'} than the K-factor gives. The folded part is the same")
    if entry["reverse"] or entry["symmetric"] or abs(bottom) <= _ON:
        return None
    row = _sketch_at(sketch, entry, chain, bottom)
    entry["sketch"] = row["id"]
    ctx.warn(f"Info: {entry['name']}: its sheet runs from {bottom:g} mm to {top:g} mm along the normal of "
             f"sketch {sketch['name']}, so its profile is copied to a sketch where the sheet begins")
    return row


def settle(feature, entry, ctx):
    """Fill in the side, width, and rule from the finished sheet, read just after the step. Returns
    the row of a sketch to write before it, or None."""
    lead, chain, bends, plate = entry.pop("_contour")
    entry.pop("_on_body", None)
    try:
        return _settle(feature, entry, chain, bends, plate, ctx)
    except Unsupported as why:
        raise _named(why, lead) from why
