"""Where the sides of an extrude end when that isn't one plain distance for each side.

SolidCraft (0.62 to 0.70 alike) ends the first side of an extrude on a slanted or curved face, with an
offset, and gives the second side a distance the other way. The second side can't end on such a face.
A through-all is written as a distance when it cuts, because a cut may run past the body, and up to
the last face of the model when it adds material.

What Fusion's definition leaves open is read from the finished extrude. When its faces don't show it,
the step is refused.
"""

import itertools

from . import geometry, units
from .common import items, native, type_name
from .features import (TargetGone, Unsupported, _MovedProfile, _check_end_readable, _dist_mm,
                       _extrude_to_entity, _from_other_component, _profile_frame, _profile_samples)

_LEVEL = 1e-4  # mm between two heights that are one
_STEP = 1e-3  # cm to either side of a face, to see on which side the solid is
_RAYS = 16  # points of the profile that are looked at
_MARGIN = 1.0  # mm that a cut runs past the box of its bodies
_INSIDE, _OUTSIDE = 0, 2  # adsk.fusion.PointContainment
_POINTS = ("BRepVertex", "ConstructionPoint", "SketchPoint")
SAME_WAY = "two-sided extrude: a through-all side together with a side that goes the same way"
MIXED = ("two-sided extrude: one side ends at a point and the other at a distance. SolidCraft requires a distance on both sides")


def _frame(profile):
    origin, _x, _y, normal = _profile_frame(profile)
    return units.point3_mm(origin), geometry.normalize(units.vector3(normal))


def outward_along(target, point, way, normal):
    """1 when the outside of a face lies along the extrude at this point, -1 when it lies against it.
    For a face whose normal Fusion doesn't give: the solid is on one side of the face only."""
    refusal = Unsupported("to-entity offset: Fusion doesn't show which side of the target face is outside")
    try:
        import adsk.core
        here = units.vector3(point)
        ahead, behind = (int(target.body.pointContainment(adsk.core.Point3D.create(
            *(v + way * side * _STEP * n for v, n in zip(here, normal))))) for side in (1, -1))
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
        raise refusal from None
    if (ahead, behind) == (_OUTSIDE, _INSIDE):
        return 1
    if (ahead, behind) == (_INSIDE, _OUTSIDE):
        return -1
    raise refusal


def reach(feature, ctx, profile, start_offset, read_only):
    """How far in mm the boxes of the bodies that a through-all cut works on reach from its start,
    along the profile's normal and against it. Nothing of the bodies lies farther away, so a cut of
    more than that goes through, whatever the last face looks like."""
    return _reach_of(worked_on(feature, ctx, profile, read_only), profile, start_offset)


def worked_on(feature, ctx, profile, read_only):
    """The bodies that a through-all works on, just before it."""
    # A step shared between parts may list only another part's bodies.
    bodies = getattr(ctx, "cut_bodies", None) or (
        [] if read_only else items(getattr(feature, "participantBodies", None)))
    if not bodies:
        bodies = items(getattr(getattr(feature, "parentComponent", None), "bRepBodies", None))
    if isinstance(profile, _MovedProfile):
        # The bodies are measured in the feature's component, where the sketch now is.
        for body in bodies:
            other = _from_other_component(body, getattr(ctx, "home", None) or feature,
                                          not read_only, "through-all participant", strict=True)
            if other:
                raise Unsupported(
                    f"through-all participant: it is in another component ({other[1]}), and "
                    f"the sketch is carried over from component {profile.source}")
        bodies = [native(body) for body in bodies]
    return bodies


def _reach_of(bodies, profile, start_offset):
    origin, normal = _frame(profile)
    projections = []
    for body in bodies:
        box = getattr(body, "boundingBox", None)
        if box is None:
            raise Unsupported("through-all extrude: Fusion does not give the bounds of a body it changes")
        for corner in itertools.product(*zip(units.point3_mm(box.minPoint), units.point3_mm(box.maxPoint))):
            projections.append(geometry.dot([a-b for a, b in zip(corner, origin)], normal) - start_offset)
    if not projections:
        raise Unsupported("through-all extrude: Fusion does not give the bounds of any body it changes")
    return max(projections), -min(projections)


def states_side(defn):
    """Whether Fusion's definition of a through-all says which way it goes."""
    return hasattr(defn, "isFlipDirection") or int(getattr(defn, "direction", -1)) in (0, 1, 2)


def through_cut(defn, two, ahead, behind):
    """The extent of a through-all cut whose bodies reach this far from its start."""
    if two or int(getattr(defn, "direction", 0)) == 2:
        return geometry.extrude_extent("two_sides", max(ahead, 0.0) + _MARGIN, max(behind, 0.0) + _MARGIN)
    if ahead > 1e-9 and behind > 1e-9:
        # Material on both sides of the profile: only Fusion's own side flag decides.
        if hasattr(defn, "isFlipDirection"):
            flip = bool(defn.isFlipDirection)
        elif int(getattr(defn, "direction", -1)) in (0, 1):
            flip = int(defn.direction) == 1
        else:
            raise Unsupported("a through-all cut with material on both sides and no stated side")
        return geometry.extrude_extent("one_side", -(behind + _MARGIN) if flip else ahead + _MARGIN)
    if ahead > 1e-9:
        return geometry.extrude_extent("one_side", ahead + _MARGIN)
    if behind > 1e-9:
        # All the material lies behind the profile: a through-all cut goes there.
        return geometry.extrude_extent("one_side", -(behind + _MARGIN))
    raise Unsupported("a through-all cut whose bodies don't reach past its profile")


def _target_kind(definition):
    for attribute in ("entity", "toEntity"):
        try:
            target = native(getattr(definition, attribute, None))
        except RuntimeError:
            continue
        if target is not None:
            return type_name(target)
    return ""


def two_ends(feature, ctx, profile, start_offset, suppressed, read_only):
    """How a two-sided extrude ends, unless both of its sides go through all.

    Returns (extent, sides, gone, turned, swapped). `sides` are two signed distances in mm, as Fusion counts
    them, instead of an extent. `gone` is (side, distance of the other side, why) when only the
    finished extrude can tell where one side ends. `turned` says that an object lies on the other
    side of the sketch than its side goes, so the heights of the ends have to be checked. `swapped`
    says that the second side ends on a slanted or curved face, which is SolidCraft's first side."""
    ends = (feature.extentOne, feature.extentTwo)
    names = " / ".join(type_name(end) for end in ends)
    lead = f"extrude extent {names}: "
    sides, on_face, gone, through, turned = [None, None], None, None, None, False
    for side, definition in enumerate(ends):
        kind, way = type_name(definition), 1 if side == 0 else -1
        if kind == "DistanceExtentDefinition":
            sides[side] = _dist_mm(definition)
        elif kind == "ThroughAllExtentDefinition" and int(feature.operation) == 1:
            sides[side] = max(reach(feature, ctx, profile, start_offset, read_only)[side], 0.0) + _MARGIN
            through = side
        elif kind == "ToEntityExtentDefinition":
            try:
                found = _extrude_to_entity(definition, profile, start_offset, way, rolled=not read_only)
            except TargetGone as exc:
                _check_end_readable(exc, suppressed, read_only, *ends)
                if gone is not None:
                    raise Unsupported(lead + str(exc) + ", on both sides") from None
                gone = (side, str(exc))
                continue
            except Unsupported as exc:
                raise Unsupported(lead + str(exc)) from None
            if found is None:  # the object lies where the extrude starts
                sides[side] = 0.0
                continue
            if found["type"] == "distance":
                level = found["distance_mm"] * (1 if found["direction"] == "positive" else -1)
            elif _target_kind(definition) in _POINTS:
                # SolidCraft ends at the height of a point too, so a distance is the same end.
                origin, normal = _frame(profile)
                level = geometry.dot([a - b for a, b in zip(found["point_mm"], origin)], normal) - start_offset
            elif _target_kind(definition) not in ("BRepFace", "BRepBody"):
                raise Unsupported(MIXED)
            elif on_face is not None:
                raise Unsupported("two-sided extrude: both sides end on a slanted or curved face, and "
                                  "SolidCraft can end only one side on such a face")
            else:
                on_face = (side, found)
                continue
            sides[side] = way * level
            turned = turned or sides[side] < -_LEVEL
        else:
            return None, None, None, False, False
    if turned and (suppressed or read_only):
        raise Unsupported("two-sided extrude: target plane lies opposite its stated side")
    if gone is not None:
        side, why = gone
        if on_face is not None or through is not None:
            raise Unsupported(lead + why + ", and the other side doesn't end at a distance")
        if sides[1 - side] <= 0:
            raise Unsupported("two-sided extrude: Fusion doesn't show where one side ends, and "
                              "the other side's distance isn't positive")
        return {"type": "two_sides"}, None, (side, sides[1 - side], why), False, False
    if through is not None and on_face is None and sides[1 - through] < 0:
        if suppressed or read_only or sides[through] - _MARGIN + sides[1 - through] <= _LEVEL:
            raise Unsupported(SAME_WAY)
        # `through_side.settle_start` proves both ends, so nothing is left for `check_heights`.
        turned = False
    if on_face is None:
        return None, tuple(sides), None, turned, False
    side, extent = on_face
    if not sides[1 - side] > _LEVEL:
        raise Unsupported("two-sided extrude: one side ends on a slanted or curved face, and the other one "
                          "doesn't go the opposite way")
    # SolidCraft runs the second distance the other way from the object, whichever way that is.
    return {**extent, "distance2_mm": sides[1 - side]}, None, None, False, side == 1


def end_heights(profile, start_offset, sides):
    """What `check_heights` needs: the plane of the sketch and the heights of both ends above it."""
    return {"frame": _frame(profile), "ends": sorted((start_offset + sides[0], start_offset - sides[1]))}


def either_way(definition, profile, start_offset):
    """The extents of a one-sided extrude to an object on both sides of its profile, by the way it goes,
    and what `settle_way` needs to choose between them."""
    found = {way: _extrude_to_entity(definition, profile, start_offset, way) for way in (1, -1)}
    return {**found, "frame": _frame(profile), "start": start_offset}


def settle_way(feature, entry, either):
    """Take the way that the end faces of the finished extrude lie on. Fusion doesn't state it."""
    lead = "to-entity extrude: the target lies on both sides of the profile, and "
    origin, normal = either["frame"]
    try:
        heights = [geometry.dot([a - b for a, b in zip(units.point3_mm(point), origin)], normal) - either["start"]
                   for face in _step_faces(feature, "endFaces")
                   for point in (face.pointOnFace, *(vertex.geometry for vertex in items(face.vertices)))]
    except (AttributeError, RuntimeError, TypeError, ValueError):
        raise Unsupported(lead + "the end faces of the extrude can't be read") from None
    ways = [way for way in (1, -1) if heights and all(way * height > _LEVEL for height in heights)]
    if len(ways) != 1:
        raise Unsupported(lead + "the end faces don't show which way it goes")
    entry["extent"] = either[ways[0]]


def settle_text_side(feature, entry, frame):
    """Turn a text's extrude around when its end faces lie at the distance on the other side of the sketch.
    Fusion runs such an extrude the other way than its stated distance. Where the finished step shows no
    flat end, the stated way stays, and the comparison with Fusion's body decides."""
    from .object_end import _flat_height
    extent, start = entry["extent"], entry["start_offset_mm"]
    ways = {"positive": 1, "negative": -1}
    if extent.get("type") != "distance" or extent.get("direction") not in ways:
        return False
    try:
        heights = [_flat_height(face, *frame) for face in _step_faces(feature, "endFaces")]
    except (AttributeError, RuntimeError, TypeError, ValueError, Unsupported):
        return False
    other = start - ways[extent["direction"]] * extent["distance_mm"]
    if not heights or any(height is None or abs(height - other) > _LEVEL for height in heights):
        return False
    entry["extent"] = {**extent, "direction": "negative" if extent["direction"] == "positive" else "positive"}
    return True


def _step_faces(feature, *keys):
    """The faces of the finished step, which have to be on bodies of its own component."""
    from .object_end import _of_the_step
    faces = [native(face) for key in keys for face in items(getattr(feature, key))]
    if not all(_of_the_step(face, feature) for face in faces):
        raise Unsupported("the extrude has faces on a body of another component")
    return faces


def check_heights(feature, proof):
    """Refuse the step unless the finished extrude ends at exactly the two heights it is written with."""
    from .object_end import _flat_height
    lead = "two-sided extrude: target plane lies opposite its stated side, and "
    origin, normal = proof["frame"]
    try:
        heights = [_flat_height(face, origin, normal) for face in _step_faces(feature, "endFaces", "startFaces")]
    except (AttributeError, RuntimeError, TypeError, ValueError):
        raise Unsupported(lead + "the end faces of the extrude can't be read") from None
    if (None in heights or any(min(abs(h - end) for end in proof["ends"]) > _LEVEL for h in heights)
            or any(min((abs(h - end) for h in heights), default=1.0) > _LEVEL for end in proof["ends"])):
        raise Unsupported(lead + "the end faces don't show that it runs from there to the other side's end")


def last_faces(feature, profiles, start_offset):
    """The last face of the model that lines from inside the profiles meet, both ways, read before the
    step: {way: [(point in mm, surface)]}, a string that says why a way can't be used, or {"why": ...}.

    Never raises: only a through-all that ends on a slanted or curved face needs it."""
    try:
        import adsk.core
        import adsk.fusion
        from .face_moves import _face
        component = feature.parentComponent
        # The start offset and both ways are counted along the first profile's normal.
        normal = _frame(profiles[0])[1]
        bases = []
        for profile in profiles:
            if isinstance(profile, _MovedProfile) or type_name(profile) not in ("Profile", "BRepFace"):
                return {"why": "its profile isn't a sketch region or a face of its own component"}
            origin, x, y, _own = (units.vector3(v) for v in _profile_frame(profile))
            points = list(_profile_samples(profile))
            if not points:
                return {"why": "no point inside its profile can be found"}
            for point in points[::max(1, len(points) // _RAYS)]:
                bases.append([o + point.x * a + point.y * b + start_offset / units.CM_TO_MM * c
                              for o, a, b, c in zip(origin, x, y, normal)])
        found = {}
        for way in (1, -1):
            hits = []
            for base in bases:
                points = adsk.core.ObjectCollection.create()
                faces = component.findBRepUsingRay(
                    adsk.core.Point3D.create(*base), adsk.core.Vector3D.create(*(way * v for v in normal)),
                    adsk.fusion.BRepEntityTypes.BRepFaceEntityType, -1.0, False, points)
                reached = [(way * geometry.dot([v - o for v, o in zip(units.vector3(point), base)], normal),
                            point, face) for face, point in zip(items(faces), items(points))]
                if not reached or not max(hit[0] for hit in reached) > 1e-8:
                    hits = "a part of the profile meets no face that way"
                    break
                _travel, point, face = max(reached, key=lambda hit: hit[0])
                hits.append((units.point3_mm(point), _face(face)))
            found[way] = hits
        return found
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError, Unsupported):
        return {"why": "Fusion couldn't find the last face of the model"}


def _one_surface(a, b):
    """Whether two faces lie on one surface, whichever side of it their solids are on: the end of a new
    body faces the other way than the face it ends on."""
    from types import SimpleNamespace
    from .face_moves import _same_surface
    turned = SimpleNamespace(**vars(b))
    turned.normal = geometry.negate(b.normal)
    for key in ("level", "sense"):
        if hasattr(b, key):
            setattr(turned, key, -getattr(b, key))
    return _same_surface(a, b) or _same_surface(a, turned)


def end_on_face(feature, entry, curved, flat, both, last):
    """The extent of a finished through-all extrude that ends on slanted or curved faces.

    `curved` are those faces, `flat` the heights of its other ends from the start. All of `curved` have
    to lie on one surface, and that surface has to be the last one that every looked-at point of the
    profile met before the step."""
    lead = "extrude: a through-all that ends on a slanted or curved face, and "
    if entry.get("thin"):
        raise Unsupported(lead + "it is a thin extrude")
    if entry["taper_deg"] or entry.get("taper2_deg"):
        raise Unsupported(lead + "it has a taper")
    if not last or "why" in last:
        raise Unsupported(lead + (last or {}).get("why", "the model before it wasn't read"))
    try:
        from .face_moves import _face
        from .object_end import _of_the_step
        ends = [native(face) for face in curved]
        if not all(_of_the_step(face, feature) for face in ends):
            raise Unsupported(lead + "it ends in a body of another component")
        ends = [_face(face) for face in ends]
    except (AttributeError, RuntimeError, TypeError, ValueError):
        raise Unsupported(lead + "that face can't be read") from None
    if ends[0].kind not in ("Plane", "Cylinder", "Cone", "Sphere", "Torus"):
        raise Unsupported(lead + f"SolidCraft can't end on this kind of face: {ends[0].kind or 'unknown'}")
    if not all(_one_surface(ends[0], end) for end in ends[1:]):
        raise Unsupported(lead + "it ends on more than one of them")
    ways = [way for way in (1, -1) if not isinstance(last[way], str)
            and all(_one_surface(surface, ends[0]) for _point, surface in last[way])]
    if len(ways) != 1:
        raise Unsupported(lead + ("that face isn't the last one over the whole profile" if not ways else
                                  "the face lies on both sides of the profile"))
    extent = {"type": "to_entity", "point_mm": last[ways[0]][0][0], "extend_to_face": False}
    if not both:
        if flat:
            raise Unsupported(lead + "a part of it ends elsewhere")
        return extent
    if len(flat) != 1 or not -ways[0] * min(flat) > _LEVEL:
        raise Unsupported(lead + "its other side doesn't have one flat end")
    return {**extent, "distance2_mm": abs(min(flat))}
