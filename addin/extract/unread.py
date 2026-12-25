"""Steps for which Fusion refuses one property, worked out from what the step did.

A step whose face, sketch region, or component is gone from the design still shows its shape, from
Fusion's cache, but Fusion raises when the lost property is read. The rest of the step can be read.
What takes the place of the lost property is compared with the part's bodies just before and just
after the step, and the step is refused when they don't agree.
"""

import math

from . import geometry, units
from .bodies import _properties
from .common import items, type_name
from .features import (LostInput, Unsupported, _dist_mm, _face_profile, _faces_fit, _operation, _pattern_faces,
                       _profile_frame, param_value)

# How far Fusion's volumes are trusted, as a share of the body's.
_SHARE = 1e-6
# The answer for a step that Fusion couldn't make, so that no body shows it.
NOTHING = object()
# How much larger than that error a step has to be, to be measured at all.
_CLEAR = 1000


def _measured(component):
    """{name: (volume in cm3, center in cm)} of the component's solid bodies at the marker."""
    found = {}
    for body in items(component.bRepBodies):
        if getattr(body, "isSolid", True) is False:
            continue
        name = str(body.name)
        if name in found:
            raise Unsupported(f"two bodies have the name {name}")
        properties = _properties(body)
        found[name] = float(properties.volume), units.vector3(properties.centerOfMass)
    return found


def _levels(component):
    """{name: the flat faces of the body, as (normal, distance from the origin in cm)} at the marker."""
    found = {}
    for body in items(component.bRepBodies):
        planes = found.setdefault(str(body.name), [])
        for face in items(getattr(body, "faces", None)):
            if type_name(face.geometry) == "Plane":
                normal = geometry.normalize(units.vector3(face.geometry.normal))
                planes.append((normal, geometry.dot(normal, units.vector3(face.geometry.origin))))
    return found


def _differs(a, b):
    """Whether the volume or the center of a body changed."""
    slack = _SHARE * max(a[0], b[0])
    return abs(a[0] - b[0]) > slack or not geometry.close(a[1], b[1], 1e-6)


def _start_extrude(feature, tid, name, ctx, shared):
    if getattr(ctx, "read_only", False):
        raise Unsupported("a linked design's timeline isn't rolled, so the faces it left can't be compared")
    if shared:
        raise Unsupported("it reaches bodies of several components")
    operation = _operation(feature, ctx, name)
    if operation == "intersect":
        raise Unsupported("an intersect leaves no faces that show its profile")
    if bool(getattr(feature, "isThinExtrude", False)) or getattr(feature, "isSolid", True) is False:
        raise Unsupported("the faces of a thin or surface extrude don't show its profile")
    if bool(getattr(feature, "hasTwoExtents", False)) or bool(getattr(feature, "isSymmetric", False)):
        raise Unsupported("its faces show its profile only when it goes to one side")
    extent = getattr(feature, "extentOne", None) or feature.extentDefinition
    if type_name(extent) != "DistanceExtentDefinition":
        raise Unsupported(f"its {type_name(extent) or 'extent'} doesn't state a distance to compare its faces with")
    distance = abs(_dist_mm(extent))
    if not distance > 0:
        raise Unsupported("its distance is zero")
    for key in ("taperAngleOne", "taperAngle"):
        if abs(param_value(getattr(feature, key, None), 0.0)) > 1e-12:
            raise Unsupported("with a taper its end face isn't its profile")
    return {"id": tid, "name": name, "kind": "extrude", "suppressed": False, "sketch": tid + "_profile",
            "profiles": [], "operation": operation, "taper_deg": 0.0, "start_offset_mm": 0.0,
            "extent": geometry.extrude_extent("one_side", distance), "body_name": None, "targets": [],
            "_lost_profile": {"before": _measured(feature.parentComponent), "distance": distance,
                              "levels": _levels(feature.parentComponent)}}


def start_extrude(feature, tid, name, lost, ctx, shared):
    """The row of an extrude without its profile, read just before it. `settle_extrude` adds the
    profile. `lost` is the refusal of the profile."""
    try:
        return _start_extrude(feature, tid, name, ctx, shared)
    except (Unsupported, AttributeError, RuntimeError, TypeError, ValueError) as why:
        raise LostInput(f"{lost}, and its faces can't stand in for it: {why}") from why


def _changed_body(operation, before, after):
    """The one body the extrude made or changed."""
    made, gone = after.keys() - before.keys(), before.keys() - after.keys()
    changed = {name for name in before.keys() & after.keys() if _differs(before[name], after[name])}
    found, others = (made, changed) if operation == "new" else (changed, made)
    if len(found) != 1 or others or gone:
        raise Unsupported(f"the bodies don't show which one it worked on: {len(made)} new, {len(changed)} "
                          f"changed, and {len(gone)} gone")
    return found.pop()


def _did_nothing(feature, before, after):
    """Whether Fusion couldn't make the step: it has no face of its own, and every body is as before."""
    return (before.keys() == after.keys() and not any(_differs(before[name], after[name]) for name in before)
            and not any(items(getattr(feature, key)) for key in ("endFaces", "sideFaces", "startFaces")))


def _settle_extrude(feature, entry, state):
    before, after = state["before"], _measured(feature.parentComponent)
    if entry["operation"] in ("join", "cut") and _did_nothing(feature, before, after):
        return NOTHING
    cuts = entry["operation"] == "cut"
    if entry["operation"] == "join" and len(after.keys() - before.keys()) == 1:
        # Without the face it was drawn on, Fusion joins to nothing and leaves a body of its own.
        entry["operation"] = "new"
    name = _changed_body(entry["operation"], before, after)
    faces = items(getattr(feature, "endFaces", None))
    if not faces:
        raise Unsupported("it left no end face")
    frames = [_profile_frame(face) for face in faces]
    origin, normal = units.point3_mm(frames[0][0]), units.vector3(frames[0][3])
    for other in frames[1:]:
        gap = [a - b for a, b in zip(units.point3_mm(other[0]), origin)]
        if geometry.dot(normal, units.vector3(other[3])) < 1 - 1e-8 or abs(geometry.dot(gap, normal)) > 1e-6:
            raise Unsupported("its end faces aren't in one plane")
    # The outside of the end face is ahead of added material, and is the hollow of a cut. So the
    # extrude came from behind the face in the one case, and from its front in the other.
    way = 1 if cuts else -1
    back = way * state["distance"]
    try:
        _fits(faces, normal, back, name, before, after, cuts)
    except Unsupported:
        # A join may start inside the body, and a cut outside it. Only the part between the end face and
        # a flat face of the body then shows, and it alone has the volume and the center that changed.
        end = geometry.dot(normal, origin)
        for plane, level in state["levels"].get(name, []):
            side = geometry.dot(plane, normal)
            depth = way * (math.copysign(level, level * side) * units.CM_TO_MM - end)
            if abs(side) < 1 - 1e-10 or not 1e-3 < depth < state["distance"]:
                continue
            try:
                _fits(faces, normal, way * depth, name, before, after, cuts)
            except Unsupported:
                continue
            back = way * depth
            entry["_shows"] = depth
            break
        else:
            raise

    sketch, regions = None, []
    for face in faces:
        sketch, found = _face_profile(face, entry["id"], frames[0], sketch)
        regions += found
    sketch["plane"]["origin"] = [o + back * n for o, n in zip(origin, normal)]
    entry["profiles"], entry["_path_sketches"] = regions, [sketch]
    entry["extent"] = geometry.extrude_extent("one_side", -back)
    if entry["operation"] == "new":
        entry["body_name"] = name
        return None
    entry["targets"] = [name]
    return [name]


def _fits(faces, normal, back, name, before, after, cuts):
    """What the end faces make on the way `back` (mm) has to be what the body gained or lost."""
    depth, sign = abs(back) / units.CM_TO_MM, -1 if cuts else 1
    area = sum(float(face.area) for face in faces)
    center = [sum(float(face.area) * units.vector3(face.centroid)[k] for face in faces) / area
              + normal[k] * back / units.CM_TO_MM / 2 for k in range(3)]
    old, new = before.get(name, (0.0, [0.0] * 3)), after[name]
    slack = _SHARE * max(old[0], new[0])
    if area * depth < _CLEAR * slack:
        raise Unsupported("it is too small beside its body to be measured")
    if abs(new[0] - old[0] - sign * area * depth) > slack:
        raise Unsupported(f"its end faces and its distance make {area * depth * 1000:.6g} mm3, and the volume of "
                          f"{name} changed by {(new[0] - old[0]) * 1000:.6g} mm3")
    reach = max(1.0, *(abs(v) for v in (*old[1], *new[1], *center)))
    if any(abs(new[0] * new[1][k] - old[0] * old[1][k] - sign * area * depth * center[k]) > 2 * slack * reach
           for k in range(3)):
        raise Unsupported(f"the center of {name} isn't where its end faces and its distance put it")


def settle_extrude(feature, entry, lost):
    """Take the profile from the end faces, with the marker just after the extrude. Returns the names
    of the bodies it changed, None when it made one, or NOTHING when Fusion couldn't make it."""
    try:
        return _settle_extrude(feature, entry, entry.pop("_lost_profile"))
    except (Unsupported, AttributeError, RuntimeError, TypeError, ValueError) as why:
        raise LostInput(f"{lost}, and its faces can't stand in for it: {why}") from why


def body_faces(bodies, lead):
    """{name: its faces} of the bodies a move takes, read just before it."""
    try:
        return {str(body.name): _pattern_faces(body.faces) for body in bodies}
    except (AttributeError, RuntimeError, TypeError) as why:
        raise LostInput(f"{lead}, and the faces of its bodies can't be read to check it: {why}") from why


def settle_move(feature, entry, state):
    """With the marker just after a move that Fusion doesn't state in full, every face of its bodies has
    to be where the step's own matrix puts it. This also decides in which space the matrix is stated:
    the part's own, or one of `spaces`. The entry then gets it in the part's own space."""
    from .assembly import compose
    from .joints import inverse
    lead, before, spaces = state
    after = body_faces([body for body in items(feature.parentComponent.bRepBodies) if str(body.name) in before], lead)
    stated = [v for row in entry["matrix"][:3] for v in row]
    wrong = None
    for space in [None, *spaces]:
        matrix = stated if space is None else compose(compose(space, stated), inverse(space))
        rows = [matrix[at:at + 4] for at in (0, 4, 8)]
        placement = [[*row[:3], row[3] / units.CM_TO_MM] for row in rows]
        off = next((name for name, faces in before.items()
                    if not faces or not after.get(name) or len(after[name]) != len(faces)
                    or not _faces_fit(faces, after[name], [placement])), None)
        if off is None:
            if space is not None:
                entry["matrix"] = [*rows, [0.0, 0.0, 0.0, 1.0]]
            return
        wrong = wrong or off
    raise LostInput(f"{lead}, and the faces of {wrong} aren't where its matrix puts them")
