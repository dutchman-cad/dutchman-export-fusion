"""Reads a draft and proves it from the faces it made.

What a drafted face becomes, with N the pull direction and the lean of a face the angle from N to
its plane, positive where its outside looks along N:

- Fusion turns a flat face by its angle about its hinge, the line on which it meets the neutral plane
  or the parting line. A face that leaned by p before leans by p plus the angle after it, when its
  hinge is square to N (measured: -3 and a draft of 5 degrees give 2). A face that leans by the angle
  itself in the end is taken as well, because only the finished face decides.
- A cylinder or cone about N keeps its axis and its circle at the hinge's height. Its half angle is
  the size of the lean: a pin of radius r that leans by q has the radius r - h tan q at the height h,
  and its apex at h = r / tan q.

SolidCraft's solid.draft turns a cylinder or cone by its angle about the same circle. It takes a flat
face only when the pull lies in that face, and turns it by the angle when the pull is square to the
hinge as well. So a face that leans already gets the direction in it that is square to its hinge as
the pull, and the turn as the angle. It has one angle for each step and never splits a face, so a
face with two sides is written as a face split along the hinge and one draft for each side.

Nothing about signs, sides, or the order of two angles is assumed of Fusion. Each face that the step
made has to be exactly the plane, cylinder, or cone worked out for one of the drafted faces, or the
step is refused. For a parting line the hinge is where the finished face meets the face before it.
"""

import math
from types import SimpleNamespace

from . import features, formulas, geometry, units
from .common import items, param_value, type_name
from .features import Unsupported

_SPOT = 1e-4     # mm that a finished face may be off its calculated plane or radius
_LINE = 1e-3     # mm that two hinges worked out from finished faces may be apart
_TURN = 2e-6     # radians, or the same as a share of a unit vector
_SQUARE = 1e-6   # a face that leans by less is square to the neutral plane, as solid.draft has it
_ROOM = 0.02     # mm that a picked point keeps from the hinge and from faces that tilt before it
_EDGE = 0.01     # mm of hinge that a finished face must have as its edge
_ROUND = ("Cylinder", "Cone")


def _add(a, b, scale=1.0):
    return [x + scale * y for x, y in zip(a, b)]


def _sub(a, b):
    return [x - y for x, y in zip(a, b)]


def _size(a):
    return math.sqrt(geometry.dot(a, a))


def _across(vector, axis):
    return _add(vector, axis, -geometry.dot(vector, axis))


def _place(point):
    return "(" + ", ".join(f"{v:.2f}" for v in point) + ")"


def _refuse(name, why):
    raise Unsupported(f"DraftFeature {name}: {why}")


# Reading faces.

def _strokes(edge):
    """Points (mm) along an edge, both ends included."""
    ok, low, high = edge.evaluator.getParameterExtents()
    ok, points = edge.evaluator.getStrokes(low, high, 1e-3) if ok else (False, [])
    if not ok:
        raise ValueError("an edge can't be measured")
    return [units.point3_mm(p) for p in points]


def _outline(face, name):
    """Points (mm) on the edges of a face that reach as far as it does: its corners, and points
    along each curved edge."""
    try:
        points = [units.point3_mm(vertex.geometry) for vertex in items(face.vertices)]
        for edge in items(face.edges):
            if type_name(edge.geometry) != "Line3D":
                points += _strokes(edge)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        points = []
    if not points:
        _refuse(name, f"the outline of the face at {_place(units.point3_mm(face.pointOnFace))} can't be read")
    return points


def _spots(face):
    """Points (mm) inside a face. The first is the one a step picks it by; the others are for a side of
    it, or for when that one is on a part that another face takes away."""
    spots = [units.point3_mm(features.inner_point(face))]
    try:
        import adsk.core
        evaluator = face.evaluator
        edges = [_strokes(edge) for edge in items(face.edges)]
        span = evaluator.parametricRange()
        low, high, count, found = span.minPoint, span.maxPoint, 7, []
        for i in range(count):
            for j in range(count):
                at = adsk.core.Point2D.create(low.x + (high.x - low.x) * (i + .5) / count,
                                              low.y + (high.y - low.y) * (j + .5) / count)
                if not evaluator.isParameterOnFace(at):
                    continue
                ok, point = evaluator.getPointAtParameter(at)
                if ok:
                    point = units.point3_mm(point)
                    found.append((features._clearance(point, edges), point))
        spots += [point for room, point in sorted(found, key=lambda row: -row[0]) if room >= _ROOM]
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError):
        pass  # the first point is left, and a step that needs another one is refused
    return spots


def _shape(face, pull, name):
    """The surface of a face as numbers that outlive a timeline move, with its lean to the pull."""
    kind = type_name(face.geometry)
    if kind not in ("Plane",) + _ROUND:
        _refuse(name, f"it drafts a face on a {kind or 'surface of unknown type'}, and only flat faces, cylinders, "
                      "and cones can be checked against the result")
    ok, normal = face.evaluator.getNormalAtPoint(face.pointOnFace)
    if not ok:
        _refuse(name, "Fusion doesn't show which side of a face is outside")
    point, normal = units.point3_mm(face.pointOnFace), geometry.normalize(units.vector3(normal))
    lean = math.asin(max(-1.0, min(1.0, geometry.dot(normal, pull))))
    shape = SimpleNamespace(round=kind in _ROUND, kind=kind, point=point, normal=normal, lean=lean,
                            outline=_outline(face, name), owner=None, spots=[], picked=False)
    try:
        shape.owner = str(face.body.name) or None
    except (AttributeError, RuntimeError):
        pass
    if shape.round:
        surface = face.geometry
        if abs(geometry.dot(geometry.normalize(units.vector3(surface.axis)), pull)) < 1 - 1e-9:
            _refuse(name, f"the axis of the {kind.lower()} at {_place(point)} doesn't run along the pull direction")
        shape.foot = _across(units.point3_mm(surface.origin), pull)
        out = _sub(_across(point, pull), shape.foot)
        radius = _size(out)
        if radius < _SPOT:
            _refuse(name, f"the radius of the {kind.lower()} at {_place(point)} can't be read")
        shape.sense = 1.0 if geometry.dot(out, normal) > 0 else -1.0
        level = _add([shape.sense * math.cos(lean) * v / radius for v in out], pull, math.sin(lean))
        if not geometry.close(level, normal, _TURN):
            _refuse(name, f"the {kind.lower()} at {_place(point)} doesn't agree with its own normal")
        # The radius at the height h along the pull is start + slope * h.
        shape.slope = -shape.sense * math.tan(lean)
        shape.start = radius - shape.slope * geometry.dot(point, pull)
    return shape


def _radius(shape, height):
    return shape.start + shape.slope * height


def _same(a, b, pull):
    """Whether two faces are on one surface with the same outside."""
    if a.round != b.round:
        return False
    if not a.round:
        return (geometry.close(a.normal, b.normal, _TURN)
                and abs(geometry.dot(_sub(b.point, a.point), a.normal)) <= _SPOT)
    height = geometry.dot(b.point, pull)
    return (a.sense == b.sense and geometry.close(a.foot, b.foot, _SPOT) and abs(a.lean - b.lean) <= _TURN
            and abs(_radius(a, height) - _radius(b, height)) <= _SPOT)


# The calculation.

def _uphill(normal, along, pull):
    """The direction in a flat face that is square to its hinge and climbs along the pull, or None
    when the hinge runs along the pull or the face has no such direction."""
    up = geometry.cross(normal, along)
    climb = geometry.dot(up, pull)
    if abs(climb) < 1e-6:
        return None
    return up if climb > 0 else geometry.negate(up)


def turn_to(normal, up, pull, lean):
    """(turn, normal) of a flat face turned about its hinge until it leans by `lean`, all in radians,
    or None when no turn does that. The hinge is square to `normal` and `up`; a positive turn tips
    the outside of the face toward `up`."""
    a, b = geometry.dot(normal, pull), geometry.dot(up, pull)
    share = math.sin(lean) / math.hypot(a, b)
    if abs(share) > 1:
        return None
    turn = math.asin(share) - math.atan2(a, b)
    return turn, _add([math.cos(turn) * v for v in normal], up, math.sin(turn))


def _fixed_hinge(shape, neutral, pull):
    """Where a face meets the neutral plane, which is square to the pull. None when it never does."""
    if shape.round:
        height = geometry.dot(neutral, pull)
        if _radius(shape, height) <= _SPOT:
            return None
        return SimpleNamespace(at=_add(shape.foot, pull, height), along=None, up=pull)
    along = geometry.cross(shape.normal, pull)
    if _size(along) < 1e-5:
        return None
    along = geometry.normalize(along)
    up = _uphill(shape.normal, along, pull)
    rise = geometry.dot(_sub(neutral, shape.point), pull) / geometry.dot(up, pull)
    return SimpleNamespace(at=_add(shape.point, up, rise), along=along, up=up)


def _shown_hinge(shape, made, pull):
    """Where a finished face meets the face before it, when an edge of the finished one lies there."""
    if shape.round:
        if shape.sense != made.sense or not geometry.close(shape.foot, made.foot, _SPOT) \
                or abs(shape.slope - made.slope) < 1e-9:
            return None
        height = (made.start - shape.start) / (shape.slope - made.slope)
        if _radius(shape, height) <= _SPOT:
            return None
        edge = [p for p in made.outline if abs(geometry.dot(p, pull) - height) <= _LINE]
        if not any(math.dist(a, edge[0]) > _EDGE for a in edge):
            return None
        return SimpleNamespace(at=_add(shape.foot, pull, height), along=None, up=pull)
    along = geometry.cross(shape.normal, made.normal)
    if _size(along) < 1e-6:
        return None
    along = geometry.normalize(along)
    up = _uphill(shape.normal, along, pull)
    if up is None:
        return None
    rise = geometry.dot(_sub(made.point, shape.point), made.normal) / geometry.dot(up, made.normal)
    edge = [geometry.dot(p, along) for p in made.outline
            if abs(geometry.dot(_sub(p, shape.point), shape.normal)) <= _SPOT]
    if not edge or max(edge) - min(edge) <= _EDGE:
        return None
    return SimpleNamespace(at=_add(shape.point, up, rise), along=along, up=up)


def _fit(shape, made, state):
    """How `made` comes from the surface of `shape`: the angles (degrees) that give exactly it, or
    None among them when it is the same surface, with the hinge and the turn. None when it doesn't."""
    if shape.round != made.round:
        return None
    pull, still = state.pull, _same(shape, made, state.pull)
    hinge = (_fixed_hinge(shape, state.neutral, pull) if state.neutral is not None
             else None if still else _shown_hinge(shape, made, pull))
    fit = SimpleNamespace(made=made, hinge=hinge, angles={None} if still else set(), lean=shape.lean, turn=0.0,
                          normal=shape.normal, degrees=None)
    for angle in sorted(set(state.angles)):
        for degrees, lean in ((d, start + math.radians(d)) for start in dict.fromkeys((0.0, shape.lean))
                              for d in (angle, -angle)):
            if still and abs(shape.lean - lean) <= _TURN:
                fit.angles.add(angle)
                continue
            if hinge is None:
                continue
            if shape.round:
                height = geometry.dot(hinge.at, pull)
                right = (made.sense == shape.sense and geometry.close(made.foot, shape.foot, _SPOT)
                         and abs(made.lean - lean) <= _TURN
                         and abs(_radius(made, height) - _radius(shape, height)) <= _SPOT)
                turned = lean - shape.lean, None
            else:
                turned = turn_to(shape.normal, hinge.up, pull, lean)
                right = (turned is not None and geometry.close(turned[1], made.normal, _TURN)
                         and abs(geometry.dot(_sub(hinge.at, made.point), made.normal)) <= _SPOT)
            if right and not still:
                fit.angles.add(angle)
                fit.lean, fit.degrees, (fit.turn, fit.normal) = lean, degrees, turned
    return fit if fit.angles else None


# Reading the step.

def _angles(feature, name):
    definition = features._required(feature, "draftDefinition")
    keys = {"AngleExtentDefinition": ("angle",),
            "TwoSidesAngleExtentDefinition": ("angleOne", "angleTwo")}.get(type_name(definition))
    if keys is None:
        _refuse(name, f"angle definition {type_name(definition)}")
    angles = [abs(units.rad_to_deg(param_value(features._required(definition, key)))) for key in keys]
    if not all(math.isfinite(angle) and angle < 90 for angle in angles):
        _refuse(name, "its angle isn't one below 90 degrees")
    if any(map(formulas.follows, angles)) and max(angles) - min(angles) <= 1e-9:
        angles = [formulas.only(angles)] * len(angles)  # a face can't tell which of the two it took
    return angles


def _chained(feature, faces, name):
    """Whether Fusion says that tangent faces come along (None when it doesn't say), and those faces."""
    try:
        chain = getattr(feature, "isTangentChain", None)
    except RuntimeError:
        chain = None
    if chain is False:
        return chain, []
    try:
        return chain, features._tangent_faces(faces)
    except Unsupported:
        if chain:
            _refuse(name, "it takes tangent faces along, and the faces beside the picked ones can't be read")
        return chain, []  # a face that came along then matches none of the picked ones


def extract_draft(feature, tid, name, suppressed, ctx):
    """The faces just before the step. `settle` compares them with those it made."""
    # adsk.fusion.DraftFeatureTypes: 0 is a fixed plane, 1 a parting line.
    kind = int(features._required(feature, "draftType"))
    if kind not in (0, 1):
        _refuse(name, f"it is a draft of an unknown type (number {kind})")
    if suppressed:
        _refuse(name, "a suppressed draft has no faces that show which way it leans")
    if getattr(ctx, "read_only", False):
        _refuse(name, "a linked design's timeline isn't rolled, so the faces before the draft can't be read")
    try:
        picked = features._required(feature, "plane")
    except Unsupported:
        if kind == 0:
            raise
        _refuse(name, "Fusion doesn't give the plane that sets the pull direction of this parting-line draft")
    g = getattr(features.native(picked), "geometry", None)
    if type_name(g) != "Plane":
        _refuse(name, "draft: Fusion does not give the neutral plane position and direction" if kind == 0 else
                "what sets the pull direction of this parting-line draft isn't a plane")
    g = features._plane_there(features._reference(picked, feature, ctx, "draft neutral plane"), g)
    angles = _angles(feature, name)
    faces = items(features._required(feature, "inputFaces"))
    if not faces:
        _refuse(name, "no faces")
    pull, origin = geometry.normalize(units.vector3(g.normal)), units.point3_mm(g.origin)
    chain, beside = _chained(feature, faces, name)
    shapes, strange = [], []
    for face in [*faces, *beside]:
        inside = len(shapes) + len(strange) < len(faces)
        if not inside and type_name(face.geometry) not in ("Plane",) + _ROUND:
            strange.append(type_name(face.geometry) or "surface of unknown type")
            continue
        try:
            shape = _shape(face, pull, name)
        except Unsupported:
            if inside:
                raise
            strange.append(type_name(face.geometry))
            continue
        shape.picked = inside
        try:
            shape.spots = _spots(face)
        except Unsupported:
            if inside:
                raise  # one that only comes along is refused when it turns out to tilt
        shapes.append(shape)
    entry = features._native_item(tid, name, suppressed, "draft", dict(
        faces=[shape.spots[0] for shape in shapes if shape.picked], angle=angles[0],
        neutral=dict(origin=origin, normal=pull), pull=pull))
    entry["_draft"] = SimpleNamespace(shapes=shapes, strange=strange, chain=chain, angles=angles, pull=pull,
                                      neutral=origin if kind == 0 else None)
    return entry


# Proving it.

def _surfaces(shapes, pull):
    """The faces before the step, gathered by the surface they are on."""
    groups = []
    for shape in shapes:
        group = next((g for g in groups if g.shape.owner == shape.owner and _same(g.shape, shape, pull)), None)
        if group is None:
            group = SimpleNamespace(shape=shape, faces=[], fits=[])
            groups.append(group)
        group.faces.append(shape)
    return groups


def _why_not(made, groups, state, name):
    """Refuse a finished face that isn't one of the calculated surfaces, and say what is off."""
    at = _place(made.point)
    for group in groups:
        shape = group.shape
        if shape.round != made.round:
            continue
        if shape.round:
            alike = shape.sense == made.sense and geometry.close(shape.foot, made.foot, _SPOT)
        else:
            flat, other = (geometry.normalize(_across(v.normal, state.pull)) for v in (shape, made))
            alike = geometry.dot(flat, other) > 1 - 1e-9
        if not alike:
            continue
        hinge = (_shown_hinge(shape, made, state.pull) if state.neutral is None
                 else _fixed_hinge(shape, state.neutral, state.pull))
        if hinge is None:
            continue
        if shape.round:
            height = geometry.dot(hinge.at, state.pull)
            off = abs(_radius(made, height) - _radius(shape, height))
        else:
            off = abs(geometry.dot(_sub(hinge.at, made.point), made.normal))
        if off <= _SPOT:
            _refuse(name, f"the finished face at {at} leans by {abs(math.degrees(made.lean)):.4f} degrees, "
                          "which is not the angle of the feature")
        if len(groups) == 1:
            _refuse(name, f"the finished face at {at} does not turn about its line on the neutral plane")
    line = "parting line" if state.neutral is None else "neutral plane"
    _refuse(name, f"the finished face at {at} is not what turning one of the drafted faces about its line on the "
                  f"{line} gives")


def _reach(shape, hinge):
    """(is some of the face above its hinge, is some of it below)."""
    heights = [geometry.dot(_sub(p, hinge.at), hinge.up) for p in shape.outline]
    return max(heights) > _LINE, min(heights) < -_LINE


def _one_hinge(group, name):
    """The hinge that all the finished faces on one drafted surface share. None when none turned."""
    hinges = [fit.hinge for fit in group.fits if fit.hinge is not None]
    if not hinges:
        return None
    first = hinges[0]
    for other in hinges[1:]:
        off = _sub(other.at, first.at)
        if first.along is not None:
            off = _across(off, first.along)
            if abs(geometry.dot(first.along, other.along)) < 1 - 1e-9:
                off = [math.inf]
        if _size(off) > _LINE:
            _refuse(name, f"the parting line crosses the face at {_place(group.shape.point)} along more than one line")
    return first


def _parts(group, faces, hinge):
    """Which side of which face takes which fit: [(face, side, fit)], where side is None for a whole
    face. None when the finished faces aren't the pieces of `faces`."""
    fits, before = group.fits, [_reach(face, hinge) for face in faces]
    after = [_reach(fit.made, hinge) for fit in fits]
    one = fits[0]

    def alike(a, b):
        return a.angles == b.angles and abs(a.lean - b.lean) <= _TURN
    if (len(fits) == len(faces) and all(alike(one, fit) for fit in fits)
            and sorted(before) == sorted(after)):
        return [(face, None, one) for face in faces]
    if any(all(sides) for sides in after):
        return None
    chosen = []
    for side in (0, 1):
        here = [fit for fit, sides in zip(fits, after) if sides[side]]
        if len(here) != sum(sides[side] for sides in before) or not all(alike(here[0], fit) for fit in here):
            return None
        chosen.append(here[0] if here else None)
    if sum(any(sides) for sides in after) != len(fits):
        return None
    return [(face, side if all(sides) else None, chosen[side])
            for face, sides in zip(faces, before) for side in (0, 1) if sides[side]]


def _still_there(group, made_faces, state):
    """Whether the surface of a tangent face that Fusion doesn't list is still on the body."""
    try:
        for face in items(made_faces[0].body.faces):
            if type_name(face.geometry) in ("Plane",) + _ROUND:
                try:
                    if _same(group.shape, _shape(face, state.pull, ""), state.pull):
                        return True
                except Unsupported:
                    continue
    except (AttributeError, IndexError, RuntimeError):
        pass
    return False


def _solve(feature, state, name):
    """[(surface, face, side, fit, hinge)] for every part of a face that the step tilts or keeps."""
    listed = items(features._required(feature, "faces"))
    made = [_shape(face, state.pull, name) for face in listed]
    groups = _surfaces(state.shapes, state.pull)
    for one in made:
        fits = [(group, fit) for group in groups for fit in [_fit(group.shape, one, state)] if fit]
        if one.owner is not None and len(fits) > 1:
            fits = [row for row in fits if row[0].shape.owner in (None, one.owner)]
        if not fits:
            _why_not(one, groups, state, name)
        if len(fits) > 1:
            # Two sides that meet in a corner: one tilts a little into the finished face, and the other
            # reaches it only by a turn of about 90 degrees around the corner edge. That's no draft.
            least = min(abs(fit.turn) for _, fit in fits)
            fits = [row for row in fits if abs(row[1].turn) <= max(2 * least, _TURN)]
        if len(fits) > 1:
            _refuse(name, f"the finished face at {_place(one.point)} can come from more than one of the drafted faces")
        fits[0][0].fits.append(fits[0][1])
    if state.chain and state.strange:
        _refuse(name, f"a face tangent to the drafted ones is on a {state.strange[0]}, and it can't be told what the "
                      "step does to it")
    parts, orders = [], ([(state.angles[0],) * 2, (state.angles[0], None), (None, state.angles[0])]
                         if len(state.angles) == 1 else [tuple(state.angles), tuple(reversed(state.angles))])
    for group in groups:
        at, picked = _place(group.shape.point), [face for face in group.faces if face.picked]
        if not group.fits:
            if picked:
                _refuse(name, f"Fusion doesn't list what became of the face at {at}")
            if state.chain and not _still_there(group, listed, state):
                _refuse(name, f"it can't be told what became of the face at {at}, which is tangent to the drafted ones")
            continue
        hinge = _one_hinge(group, name)
        if hinge is None:
            continue  # the step left this surface as it was
        found = _parts(group, group.faces, hinge)
        if found is None and picked and len(picked) < len(group.faces):
            found = _parts(group, picked, hinge)
        if found is None:
            _refuse(name, f"{len(group.faces)} faces on the surface at {at} became {len(group.fits)}, and they aren't "
                          "whole faces or their two sides at the "
                          + ("parting line" if state.neutral is None else "neutral plane"))
        for face, side, fit in found:
            sides = [s for s in (0, 1) if _reach(face, hinge)[s]] if side is None else [side]
            orders = [order for order in orders if all(order[s] in fit.angles for s in sides)]
            parts.append((group, face, side, fit, hinge))
    if not orders:
        _refuse(name, "the sides of its faces lean by angles that are not the angles of the feature")
    return parts


# Writing it.

def _shared_plane(hinges, pull):
    """One plane through all the hinges, or None."""
    first = hinges[0]
    level = [geometry.dot(_sub(hinge.at, first.at), pull) for hinge in hinges]
    if (max(map(abs, level)) <= _LINE
            and all(h.along is None or abs(geometry.dot(h.along, pull)) < 1e-6 for h in hinges)):
        return dict(origin=first.at, normal=pull)
    if any(hinge.along is None for hinge in hinges):
        return None
    ways = [geometry.cross(first.along, hinge.along) for hinge in hinges]
    for hinge in hinges:
        apart = _across(_sub(hinge.at, first.at), first.along)
        if _size(apart) > 1:  # mm; closer lines don't show a direction well
            ways.append(geometry.cross(first.along, geometry.normalize(apart)))
    normal = max(ways, key=_size)
    if _size(normal) < 1e-3:
        return None
    normal = geometry.normalize(normal)
    if geometry.dot(normal, pull) < 0:
        normal = geometry.negate(normal)
    for hinge in hinges:
        if (abs(geometry.dot(normal, hinge.along)) > 1e-6 or geometry.dot(normal, hinge.up) < 1e-3
                or abs(geometry.dot(normal, _sub(hinge.at, first.at))) > _LINE):
            return None
    return dict(origin=first.at, normal=normal) if geometry.dot(normal, pull) > 1e-3 else None


def _clear(point, tilted, pull):
    """Whether a point of the part is still where it was after a part of another face has tilted: it
    isn't in the wedge between that face's two surfaces."""
    group, side, fit, hinge = tilted
    height = geometry.dot(_sub(point, hinge.at), hinge.up)
    if side is not None and (height < 0 if side == 0 else height > 0):
        return True
    shape = group.shape
    if shape.round:
        level = geometry.dot(point, pull)
        away = _size(_sub(_across(point, pull), shape.foot))
        at = _radius(shape, geometry.dot(hinge.at, pull))
        was = away - _radius(shape, level)
        now = away - (at - shape.sense * math.tan(fit.lean) * height)
    else:
        was = geometry.dot(_sub(point, shape.point), shape.normal)
        now = geometry.dot(_sub(point, hinge.at), fit.normal)
    return was * now > 0 and min(abs(was), abs(now)) >= _ROOM


def _pick(face, side, hinge, tilted, pull, name):
    """A point of the face, on the wanted side of its hinge, that no earlier step takes away."""
    for spot in face.spots:
        height = geometry.dot(_sub(spot, hinge.at), hinge.up)
        if side is not None and (height if side == 0 else -height) < _ROOM:
            continue
        if all(_clear(spot, row, pull) for row in tilted):
            return spot
    _refuse(name, f"no point of the face at {_place(face.point)} is certain to stay on it "
                  + ("on each side of its line" if side is not None else "while the other faces tilt"))


def _steps(parts, state, name):
    """The face splits and drafts, as (kind, body name, fields), in the order they are made."""
    if not any(abs(part[3].turn) > 1e-9 for part in parts):
        _refuse(name, "it leaves every face as it was, so it changes nothing")
    pull, hinges = state.pull, [part[4] for part in parts]
    shared = (dict(origin=state.neutral, normal=pull) if state.neutral is not None else _shared_plane(hinges, pull))

    def plane(hinge):
        return shared or dict(origin=hinge.at, normal=hinge.up)

    def key(*vectors):
        return tuple(round(v, 7) + 0.0 for vector in vectors for v in vector)
    splits, drafts = {}, {}
    for group, face, side, fit, hinge in parts:
        cut = plane(hinge)
        if not face.spots:
            _refuse(name, f"no point is clearly inside the face at {_place(face.point)}")
        if side == 0:  # each split face is here twice, once for each side
            row = splits.setdefault((face.owner, key(cut["origin"], cut["normal"])), dict(faces=[], plane=cut))
            row["faces"].append(face.spots[0])
        if abs(fit.turn) <= 1e-9:
            continue
        leans = abs(group.shape.lean) > _SQUARE
        way = hinge.up if leans and not group.shape.round else pull
        angle = formulas.derived(math.degrees(fit.turn), *state.angles) if leans and _differs(fit) else fit.degrees
        row = drafts.setdefault((face.owner, key(cut["origin"], cut["normal"]), key(way), round(angle, 9)),
                                dict(cut=cut, way=way, angle=angle, parts=[]))
        row["parts"].append((group, face, side, fit, hinge))
    steps = [("split_face", owner, row) for (owner, _), row in splits.items()]
    tilted = []
    for (owner, *_), row in drafts.items():
        points = [_pick(face, side, hinge, tilted, pull, name) for _, face, side, _, hinge in row["parts"]]
        steps.append(("draft", owner, dict(faces=points, angle=row["angle"], neutral=row["cut"], pull=row["way"])))
        tilted += [(group, side, fit, hinge) for group, _, side, fit, hinge in row["parts"]]
    return steps


def _differs(fit):
    """Whether the face turned by something else than the angle of the feature."""
    return abs(math.degrees(fit.turn) - fit.degrees) > 1e-7


def settle(feature, entry, ctx, known):
    """The step or steps that make exactly the faces the draft made, read with the marker just after
    it. `known` holds the bodies that exported steps have named."""
    name, state = entry["name"], entry.pop("_draft")
    parts = _solve(feature, state, name)
    steps = _steps(parts, state, name)
    if any(abs(part[0].shape.lean) > _SQUARE and abs(part[3].turn) > 1e-9 and _differs(part[3]) for part in parts):
        ctx.warn(f"Info: {name}: it drafts a face that leaned already. SolidCraft's angle is how far a face turns, so "
                 "it differs from Fusion's, which is how far this face leans in the end")
    shown = [fields["angle"] for kind, _, fields in steps if kind == "draft"]
    # An angle that no face took, such as one that is 0 now.
    lost = [] if formulas.is_unstated(*shown) else [
        angle for angle in state.angles if getattr(angle, "text", None) not in [getattr(a, "text", None) for a in shown]]
    if len(steps) == 1:
        entry["parameters"].update(steps[0][2])
        formulas.leave_out(entry, "draftDefinition", *lost)
        return entry
    stated, rows, counts = entry["parameters"].get("body"), [], {"split_face": 0, "draft": 0}
    for kind, owner, fields in steps:
        owner = stated or owner
        counts[kind] += 1
        suffix = f"{'s' if kind == 'split_face' else 'd'}{counts[kind]}"
        if kind == "split_face":
            if owner not in known:
                _refuse(name, "it splits a face at its line, and no exported step names the body of that face")
            rows.append((suffix, dict(kind=kind, body=owner, **fields)))
        else:
            fields["name"] = f"{name}_{suffix}"  # a pattern or mirror that repeats the step finds it so
            if owner in known:
                fields["body"] = owner
            rows.append((suffix, dict(kind=kind, parameters=fields)))
    made = features._split_steps({key: entry[key] for key in ("id", "name", "suppressed")}, rows, ctx)
    formulas.leave_out(made, "draftDefinition", *lost)
    if counts["split_face"]:
        ctx.split_steps[name] = ("which is exported as a face split and a draft for each side, "
                                 "and a face split can't be repeated")
    return made
