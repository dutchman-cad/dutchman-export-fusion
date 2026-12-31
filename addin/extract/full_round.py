"""Full rounds: one round that takes the place of a whole flat wall between two parallel sides.

Fusion makes one as a kind of its own, or with two rounds of half the wall's thickness, which meet in the
middle of the wall and leave nothing of it. SolidCraft's `solid.fillet` with `type: full_round` takes three
flat faces: a side, the wall, and the parallel side. The sides give the radius. The wall needs four straight
edges, and the two faces at its ends have to be flat and square to the edges that are rounded.

Other outlines are offered only as trials when each side shares an edge with the wall. After the finished
cylinder is checked, straight borders can also be tried as two successive edge rounds, with a radius
0.0005 mm below half the wall thickness. These readings need a comparison of the complete rebuilt part.

The faces are read just before the step. The finished step then has to show a cylinder of that radius with
its axis in the middle between the sides, on both halves of the round, or the step is refused.

Fusion lists the faces of its own full round in `fullRoundFilletFaceSets`, one set for each round, and gives them
only just before the step. `edgeSets` of such a fillet has an entry too, but reading it raises an error. An older
Fusion without these names has its step refused with the name that is missing.

A rectangular slot floor between parallel walls is tried as two ordinary edge rounds of half the width.
The finished cylinder must prove their radius, axis, and inward normals. Only a trial of the part gets this
reading, and it is kept only when SolidCraft builds bodies matching Fusion's volume, area, and place.
"""

import itertools
import math
from types import SimpleNamespace

from . import features, formulas, geometry, units
from .common import items, native, type_name
from .features import Unsupported, _on_face, _plane_of, _read, _same_entity, _sub, inner_point

_SETS, _WALL, _SIDES = "fullRoundFilletFaceSets", "centerFace", ("sideOneFaces", "sideTwoFaces")

_NEAR = 1e-6   # mm that the wall may be thicker or thinner than the two rounds need
_TURN = 1e-6   # how far two directions may be from parallel, or from square
_SHOWN = 1e-3  # mm that the finished cylinder may be from where the sides put it
_UNREADABLE = (AttributeError, RuntimeError, TypeError, ValueError)
_REPEATS = ("MirrorFeature", "RectangularPatternFeature", "CircularPatternFeature", "PathPatternFeature")

# What a pattern or mirror of such a step is refused with, behind "it repeats Fillet1, ".
NOT_REPEATED = "which is exported as a full round, and SolidCraft can't repeat a full round"
_SLOT = ("full round fillet: its side faces look at each other, and SolidCraft can only round "
         "the end of a wall, not the floor of a slot")


# The shape

def _way(vector):
    return geometry.normalize(units.vector3(vector))


def _plane(face, what):
    """The outward normal of a flat face, and how far along it the face is, in mm."""
    kind = type_name(getattr(face, "geometry", None))
    if kind != "Plane":
        raise Unsupported(f"full round fillet: {what} isn't flat ({kind or 'unknown surface'})")
    normal, at = _plane_of(face)
    ok, outward = face.evaluator.getNormalAtPoint(face.pointOnFace)
    if not ok:
        raise Unsupported(f"full round fillet: Fusion doesn't say which way {what} looks")
    return (normal, at) if geometry.dot(normal, _way(outward)) > 0 else (geometry.negate(normal), -at)


def shape_of(one, wall, other, allow_slot=False, trial_outline=False):
    """Where the full round of `wall` between the sides `one` and `other` has to be. The marker is just before
    the step. `allow_slot` also reads a square slot floor for a trial with two edge rounds."""
    (a, a_at), (b, b_at) = _plane(one, "its first side face"), _plane(other, "its second side face")
    up, top = _plane(wall, "the face to round")
    if math.hypot(*geometry.cross(a, b)) > _TURN:
        raise Unsupported("full round fillet: its two side faces aren't parallel, and SolidCraft's full round needs "
                          "parallel sides")
    if geometry.dot(a, b) > 0:
        raise Unsupported("full round fillet: its two side faces look the same way, so there is no wall between them")
    width = a_at + b_at  # b looks the other way, so the second side is at -b_at along a
    slot = width < -_NEAR
    if width <= _NEAR and not (slot and allow_slot):
        raise Unsupported(_SLOT)
    if slot and abs(geometry.dot(a, up)) > _TURN:
        raise Unsupported(_SLOT)
    edges = items(wall.edges)
    if not trial_outline and (len(items(wall.loops)) != 1 or len(edges) != 4 or any(
            type_name(getattr(edge, "geometry", None)) != "Line3D" for edge in edges)):
        raise Unsupported("full round fillet: the face to round doesn't have exactly four straight edges, which "
                          "SolidCraft's full round needs")
    beside, ends = {}, []
    for edge in edges:
        found = [face for face in items(edge.faces) if not _same_entity(face, wall)]
        if len(found) != 1:
            raise Unsupported("full round fillet: an edge of the face to round isn't between two faces")
        side = next((key for key, face in (("one", one), ("other", other)) if _same_entity(found[0], face)), None)
        if side is None:
            ends.append(found[0])
        elif trial_outline:
            beside[(side, len(beside))] = edge
        elif side in beside:
            raise Unsupported("full round fillet: a side face meets the face to round along two edges")
        else:
            beside[side] = edge
    lean = geometry.dot(a, up)
    if (abs(lean) > 1 - _TURN or
            (trial_outline and {key[0] for key in beside} != {"one", "other"}) or
            (not trial_outline and (len(beside) != 2 or len(ends) != 2 or _same_entity(*ends)))):
        raise Unsupported("full round fillet: the face to round doesn't meet each side face along one whole edge")
    along = geometry.normalize(geometry.cross(a, up))
    for face in ([] if trial_outline else ends):
        if type_name(getattr(face, "geometry", None)) != "Plane" or math.hypot(
                *geometry.cross(_plane_of(face)[0], along)) > _TURN:
            raise Unsupported("full round fillet: a face at the end of the round isn't flat and square to it, which "
                              "SolidCraft's full round needs")
    # Move the wall in by the radius for a wall end, or out toward the opening for a slot floor.
    radius = abs(width) / 2
    sense = -1 if slot else 1
    middle, height = a_at - sense * radius, top - sense * radius
    share = (height - lean * middle) / (1 - lean * lean)
    foot = [(middle - share * lean) * p + share * q for p, q in zip(a, up)]
    points = [units.point3_mm(edge.pointOnEdge) for edge in beside.values()]
    halfway = sum(geometry.dot(point, along) for point in points) / len(points)
    return SimpleNamespace(
        radius=radius, along=along, axis=[f + halfway * t for f, t in zip(foot, along)], slot=slot,
        # The middle of each half of the round: between the direction of a side and that of the wall.
        halves=[geometry.normalize([sense * (p + q) for p, q in zip(side, up)]) for side in (a, b)],
        # A round takes r tan(t / 2) of a side, where t is the angle between the normals of the side and the wall.
        reach=max(radius * math.dist(side, up) / math.hypot(*[p + q for p, q in zip(side, up)]) for side in (a, b)),
        edges=beside, trial_outline=trial_outline)


def _reading(faces, ctx, name):
    """Keep the strict refusal; only a trial may use a different outline."""
    try:
        return shape_of(*faces, allow_slot=True)
    except Unsupported as exc:
        why = str(exc)
        if not any(text in why for text in (
                "full round fillet: the face to round doesn't have exactly four straight edges, which "
                "SolidCraft's full round needs",
                "full round fillet: a face at the end of the round isn't flat and square to it, which "
                "SolidCraft's full round needs",
                "full round fillet: a side face meets the face to round along two edges")):
            raise
        # Read the geometry before offering it: every strip must still be readable.
        try:
            shape = shape_of(*faces, allow_slot=True, trial_outline=True)
        except Unsupported:
            raise Unsupported(why) from None
        if not features._tries(ctx, name, why):
            raise Unsupported(why) from None
        return shape


def _room(shapes):
    """How far (cm) a point on a side has to be from its edges to be there after the other rounds of the step."""
    return features._CLEAR + (max(shape.reach for shape in shapes) / units.CM_TO_MM if len(shapes) > 1 else 0)


def _fields(one, wall, other, room):
    """The three faces as SolidCraft picks them. `room` (cm) is what the points on the sides keep from the edges."""
    middle = inner_point(wall)
    try:
        points = [inner_point(one, room), middle, inner_point(other, room)]
    except Unsupported:
        raise Unsupported("full round fillet: no point of a side face is clearly on it before and after the "
                          "other rounds of the step") from None
    return {"fillet_type": "full_round", "faces": [[float(v) for v in units.point3_mm(point)] for point in points]}


def _slot_fields(shape):
    """Two floor edges with exactly half the slot width as their common radius."""
    points = [{"point": units.point3_mm(edge.pointOnEdge)} for edge in shape.edges.values()]
    return {"tangent_chain": False, "edge_sets": [{"radius_mm": shape.radius, "edges": points}]}


def _successive_fields(shape):
    """Snapshot both straight borders before the step; the trial's finished cylinder must still prove them."""
    radius = shape.radius - 0.0005  # mm, leaving a narrow strip instead of two rounds meeting at the limit
    if radius <= 0:
        return None
    borders = {"one": [], "other": []}
    try:
        for (side, _), edge in shape.edges.items():
            if type_name(getattr(edge, "geometry", None)) != "Line3D":
                return None
            ends = _ends(edge)
            if math.dist(*ends) <= _NEAR:
                return None
            along = geometry.normalize(_sub(*ends))
            if math.hypot(*geometry.cross(along, shape.along)) > _TURN:
                return None
            borders[side].append({"point": units.point3_mm(edge.pointOnEdge)})
    except _UNREADABLE:
        return None  # the full-round trial needs only the three faces, not readable straight borders
    return [{"tangent_chain": False, "edge_sets": [{"radius_mm": radius, "edges": edges}]}
            for edges in borders.values()]


# Fusion's own full round

def _named(owner, name, what):
    """The faces that `owner` has under this name."""
    try:
        found = _read(owner, name)
    except AttributeError:
        raise Unsupported(f"full round fillet: Fusion doesn't give {what}; there is no {name}") from None
    faces = [native(face) for face in items(found)]
    if not faces:
        raise Unsupported(f"full round fillet: Fusion gives nothing for {what} ({name})")
    if any(type_name(face) != "BRepFace" for face in faces):
        raise Unsupported(f"full round fillet: Fusion gives something other than faces for {what} ({name})")
    return faces


def picked(feature):
    """The faces of each round in Fusion's own full round, as (a side, the faces to round, the other side)."""
    try:
        owners = items(_read(feature, _SETS))
    except AttributeError:
        raise Unsupported(f"full round fillet: Fusion doesn't give its faces; there is no {_SETS}") from None
    if not owners:
        raise Unsupported(f"full round fillet: Fusion doesn't give its faces; {_SETS} is empty")
    return [(_named(owner, _SIDES[0], "its first side face"), _named(owner, _WALL, "the face to round"),
             _named(owner, _SIDES[1], "its second side face")) for owner in owners]


def extract(feature, tid, name, suppressed, ctx):
    """A fillet that Fusion made as a full round."""
    if suppressed:
        raise Unsupported("full round fillet: the step is suppressed, so no result shows its round")
    if getattr(ctx, "read_only", False):
        raise Unsupported("full round fillet: a linked design can only be read at its end, where the face it "
                          "rounds is gone")
    walls = []
    for found in picked(feature):
        own = [features.own_picks(faces, ctx) for faces in found]
        if not any(own):
            continue  # this round is on another part
        for faces, what in zip(own, ("first side", "place to round", "second side")):
            if len(faces) != 1:
                raise Unsupported(f"full round fillet: its {what} is {len(faces)} faces, and SolidCraft's full round "
                                  "takes one")
        walls.append([faces[0] for faces in own])
    if not walls:
        raise features.NothingHere("it rounds no face of this part")
    try:
        shapes = [_reading(faces, ctx, name) for faces in walls]
        if any(shape.slot for shape in shapes) and not features._tries(ctx, name, _SLOT):
            raise Unsupported(_SLOT)
        rows = [(_slot_fields(shape) if shape.slot else _fields(*faces, _room(shapes)))
                for faces, shape in zip(walls, shapes)]
        bodies = {str(faces[1].body.name) for faces in walls}
    except _UNREADABLE as exc:
        raise Unsupported(f"full round fillet: the faces it was made on can't be read: {exc}") from exc
    entry = {"id": tid, "name": name, "kind": "fillet", "suppressed": suppressed}
    if len(rows) == 1:
        entry.update(rows[0])
    else:
        entry = features._split_steps(entry, [(f"s{n}", row) for n, row in enumerate(rows, 1)], ctx)
    for step, shape in zip([entry, *entry.get("_more_steps", [])], shapes):
        if shape.trial_outline and not shape.slot:
            fields = _slot_fields(shape)
            step["other_ways"] = [{"if_shape_differs": True, "steps": [
                {**{key: step[key] for key in ("id", "name", "kind", "suppressed")}, **fields}]}]
            shape.successive = _successive_fields(shape) if getattr(ctx, "trying", False) else None
        if shape.slot:
            # The second edge still lies on the floor after the first round. Both radii stay exactly
            # half the width; a smaller radius would leave a flat strip and change the shape.
            edge_set = step["edge_sets"][0]
            features._name_ways(step, [[(f"e{n}", [{**edge_set, "edges": [point]}])
                                       for n, point in enumerate(edge_set["edges"], 1)]])
            step["other_ways"][0]["if_shape_differs"] = True
    entry["_full_round"] = SimpleNamespace(
        name=name, shapes=shapes, bodies=bodies, own=True,
        note=(f"Info: {name}: the slot floor is tried as two rounds of half its width"
              if any(shape.slot for shape in shapes) else
              f"Info: {name}: it's exported as a full round, and only SolidCraft 0.71 and newer has that"))
    return entry


# Two rounds that use up the wall between them

def _is_repeated(feature, ctx):
    """Whether a later pattern or mirror repeats the step, or may do so."""
    for later in getattr(ctx, "later_steps", list)():
        if type_name(later) in _REPEATS:
            try:
                if any(_same_entity(pick, feature) for pick in items(later.inputEntities)):
                    return True
            except _UNREADABLE:
                return True
    return False


def _used_up(rows):
    """The walls that two of the rounds use up, as [(number of one edge, number of the other, the faces, the
    shape)]. `rows` are (radius in mm, edge)."""
    beside = [items(getattr(edge, "faces", None)) if type_name(edge) == "BRepEdge" else [] for _, edge in rows]
    found = []
    for i, j in itertools.combinations(range(len(rows)), 2):
        radius = rows[i][0]
        if abs(radius - rows[j][0]) > _NEAR or len(beside[i]) != 2 or len(beside[j]) != 2:
            continue
        shared = [(p, q) for p in (0, 1) for q in (0, 1) if _same_entity(beside[i][p], beside[j][q])]
        if len(shared) != 1:
            continue
        p, q = shared[0]
        faces = beside[i][1 - p], beside[i][p], beside[j][1 - q]
        try:
            shape = shape_of(*faces)
        except (Unsupported, *_UNREADABLE):
            continue  # not a wall that SolidCraft could give a full round, so the two rounds stay as they are
        if (abs(2 * shape.radius - 2 * radius) <= _NEAR and _same_entity(shape.edges["one"], rows[i][1])
                and _same_entity(shape.edges["other"], rows[j][1])):
            found.append((i, j, faces, shape))
    return found


def _ends(edge):
    return [units.point3_mm(vertex.geometry) for vertex in (edge.startVertex, edge.endVertex)]


def of_two_rounds(feature, separate, entry, ctx):
    """A fillet in which two rounds of half a wall's thickness use up that wall, with a full round of the wall
    in their place and all other edges in a step after it. None when there is no such wall. The marker is just
    before the step, and `separate` holds (edge set, its fields)."""
    if entry.get("suppressed") or getattr(ctx, "read_only", False):
        return None
    try:
        rows = [(fields["edge_sets"][0]["radius_mm"], edge) for number, (es, fields) in enumerate(separate, 1)
                for edge in features._fillet_set_edges(es, feature, f"{type_name(es)} {number}", ctx)]
        walls = _used_up(rows)
        taken = [number for i, j, *_ in walls for number in (i, j)]
        if not walls or len(set(taken)) != len(taken) or _is_repeated(feature, ctx):
            return None  # an edge between two such walls belongs to no single one
        room = _room([shape for *_, shape in walls])
        full = [_fields(*faces, room) for _, _, faces, _ in walls]
        bodies = {str(faces[1].body.name) for _, _, faces, _ in walls}
        corners = [_ends(edge) for _, edge in rows]
    except (Unsupported, *_UNREADABLE):
        return None  # the two rounds stay as they are, and the finished shape is still compared
    if any(geometry.close(p, q) for i, j, *_ in walls for number, ends in enumerate(corners) if number not in (i, j)
           for p in corners[i] + corners[j] for q in ends):
        return None  # their corner needs all of its edges in one step, and a full round takes only the wall

    def picks(numbers):
        """The edges with these numbers, as the edge sets of a step."""
        sets = []
        for number in numbers:
            radius, edge = rows[number]
            point = {"point": units.point3_mm(edge.pointOnEdge)}
            if sets and sets[-1][0] is radius:
                sets[-1][1].append(point)
            else:
                sets.append((radius, [point]))
        return [{"radius_mm": radius, "edges": points} for radius, points in sets]
    rest = [number for number in range(len(rows)) if number not in taken]
    steps = [*full, *([{"tangent_chain": False, "edge_sets": picks(rest)}] if rest else [])]
    name = entry["name"]
    made = ({**entry, **steps[0]} if len(steps) == 1 else
            features._split_steps(entry, [(f"s{n}", fields) for n, fields in enumerate(steps, 1)], ctx))
    for step, (i, j, *_) in zip([made, *made.get("_more_steps", [])], walls):
        # For a SolidCraft that doesn't have the full round, or refuses it.
        step["other_ways"] = [{"if_shape_differs": True, "steps": [
            {**{key: step[key] for key in ("id", "name", "kind", "suppressed")}, "tangent_chain": False,
             "edge_sets": picks((i, j))}]}]
        formulas.leave_out(step, "radius", rows[i][0], rows[j][0])
    made["_full_round"] = SimpleNamespace(
        name=name, shapes=[shape for *_, shape in walls], bodies=bodies, own=False,
        note=f"Info: {name}: two of its rounds use up the whole wall between them, so they're exported as a full "
             "round of that wall")
    return made


# The proof

def _fits(face, shape):
    """Whether a face is a cylinder of the shape's radius around the shape's axis."""
    if type_name(getattr(face, "geometry", None)) != "Cylinder":
        return False
    axis, origin, radius = features._cylinder_of(face)
    return (abs(radius - shape.radius) <= _SHOWN and math.hypot(*geometry.cross(axis, shape.along)) <= _TURN
            and math.hypot(*geometry.cross(_sub(origin, shape.axis), shape.along)) <= _SHOWN)


def settle(feature, entry, ctx):
    """Prove from the finished step that each wall became a round of half its thickness, with its axis in the
    middle between the sides, and then say so. The marker is just after the step."""
    state = entry.pop("_full_round")
    try:
        faces = features._feature_faces(feature)
        if not faces:
            raise Unsupported("full round fillet: Fusion doesn't give the faces the fillet made")
        explained = set()
        for shape in state.shapes:
            round_ones = [i for i, face in enumerate(faces) if _fits(face, shape)]
            if shape.slot and not round_ones:
                differences = []
                for face in faces:
                    if type_name(getattr(face, "geometry", None)) == "Cylinder":
                        axis, origin, radius = features._cylinder_of(face)
                        differences.append((radius - shape.radius,
                                            math.hypot(*geometry.cross(_sub(origin, shape.axis), shape.along)),
                                            math.hypot(*geometry.cross(axis, shape.along))))
                if differences:
                    radius, offset, turn = min(differences, key=lambda row: sum(abs(v) for v in row))
                    raise Unsupported(
                        f"full round fillet: the slot's finished cylinder differs by {radius:g} mm in radius, "
                        f"{offset:g} mm in axis position, and {turn:g} in axis direction")
            for half in shape.halves:
                point = [p + shape.radius * v for p, v in zip(shape.axis, half)]
                normal = geometry.negate(half) if shape.slot else half
                hits = [i for i in round_ones if _on_face(faces[i], point, normal)]
                if not hits:
                    raise Unsupported(
                        f"full round fillet: the finished body has no cylinder of radius {shape.radius:g} mm in the "
                        f"middle between the sides at ({', '.join(f'{v:g}' for v in point)}) mm")
                explained.update(hits)
        if state.own and len(explained) != len(faces):
            raise Unsupported("full round fillet: the fillet also made a face that isn't the round of the picked wall")
    except ImportError:
        raise Unsupported("full round fillet: Fusion cannot measure the finished faces to check the full round") from None
    except _UNREADABLE as exc:
        raise Unsupported(f"full round fillet: the faces the fillet made can't be read: {exc}") from exc
    for step, shape in zip([entry, *entry.get("_more_steps", [])], state.shapes):
        fields = getattr(shape, "successive", None)
        if fields:
            base = {key: step[key] for key in ("id", "name", "kind", "suppressed", "body") if key in step}
            step.setdefault("other_ways", []).append({
                "if_shape_differs": True,
                "note": f"{step['name']}: two successive edge rounds use a radius 0.0005 mm below half the wall thickness",
                "steps": [{**base, **row, "id": f"{step['id']}_under_half_{n}",
                           "name": f"{step['name']}_under_half_{n}"} for n, row in enumerate(fields, 1)]})
    ctx.split_steps[state.name] = NOT_REPEATED
    ctx.warn(state.note)
