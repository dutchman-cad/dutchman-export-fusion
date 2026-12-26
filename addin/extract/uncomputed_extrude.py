"""A trial of an uncomputed extrude, measured in the part it changes."""

import math

from . import extrude_taper, features, geometry, units, unread
from .common import items, native, token
from .object_end import _flat_height
from .shared_steps import _read, _unchanged

_UNREAD = (AttributeError, RuntimeError, TypeError, ValueError, features.Unsupported)


def operation(before, after):
    """Only one existing body may change; additions and removals are ambiguous."""
    if before.keys() != after.keys() or any(len(rows) != 1 for rows in (*before.values(), *after.values())):
        raise features.Unsupported("the bodies don't show one existing body changing")
    changed = [key for key in before if not _unchanged(before[key][0], after[key][0])]
    if len(changed) != 1:
        raise features.Unsupported("the bodies don't show one existing body changing")
    key = changed[0]
    a, b = before[key][0][0], after[key][0][0]
    if not all(map(math.isfinite, (a, b))) or min(a, b) <= 0 or abs(a-b) <= 1e-7 * max(a, b):
        raise features.Unsupported("its volume doesn't show a cut or a join")
    return key, "cut" if b < a else "join"


def measured(feature, tid, name, ctx, starts, tobj):
    """Read a single candidate. The caller keeps the original refusal on any failure."""
    if (feature.isSolid is not True or feature.hasTwoExtents or feature.isThinExtrude):
        raise features.Unsupported("only a solid, one-sided extrude can be measured")
    profiles = items(feature.profile)
    sid, refs = features._profile_refs(profiles, ctx)
    profiles = [features._in_feature_space(p, feature, ctx) for p in profiles]
    if len(profiles) != 1:
        raise features.Unsupported("only one profile can be measured")
    profile = profiles[0]
    outline = extrude_taper.region_of(profile, None, None)
    if any("center" in piece for _, loop in outline for piece in loop):
        raise features.Unsupported("only a profile of lines can be measured")
    raw_origin, x, y, _normal = features._profile_frame(profile)
    frame = {"origin": units.point3_mm(raw_origin),
             "x_dir": units.vector3(x), "y_dir": units.vector3(y)}
    origin, normal = frame["origin"], geometry.normalize(units.vector3(_normal))
    read = _read(starts.component, {})
    if read is None:
        raise features.Unsupported("the bodies before it can't be measured")
    before = read[0]
    old = {token(face) for body in starts._present() for face in items(body.faces)}
    if not starts.roll(tobj, False):
        raise features.Unsupported("the bodies after it can't be measured")
    try:
        read = _read(starts.component, {})
        if read is None:
            raise features.Unsupported("the bodies after it can't be measured")
        body_name, op = operation(before, read[0])
        bodies = [body for body in starts._present() if str(body.name) == body_name]
        faces = [face for body in bodies for face in items(body.faces) if token(face) not in old]
        caps, walls = [], []
        for face in faces:
            height = _flat_height(face, origin, normal)
            if height is None:
                walls.append(face)
            else:
                # Every vertex must project inside the profile, including its boundary.
                for vertex in items(face.vertices):
                    delta = [a-b for a, b in zip(units.point3_mm(vertex.geometry), origin)]
                    point = [geometry.dot(delta, frame[key]) for key in ("x_dir", "y_dir")]
                    if not _inside(outline, point):
                        raise features.Unsupported("its end faces lie outside the profile")
                caps.append(height)
        if not walls:
            raise features.Unsupported("its new faces don't show side walls")
        # Reuse the bounded-wall section reader, at a height inside the walls.
        heights = [geometry.dot([a-b for a, b in zip(units.point3_mm(v.geometry), origin)], normal)
                   for face in walls for v in items(face.vertices)]
        low, high = min(heights), max(heights)
        if any(min(abs(h-low), abs(h-high)) > 1e-4 for h in caps):
            raise features.Unsupported("its new faces don't show the ends of a join")
        plane = {**frame, "origin": [o + (low+high)/2*n for o, n in zip(origin, normal)]}
        section = unread._side_section(walls, plane, 0.0)
        for one, other in ((section, outline), (outline, section)):
            if any(extrude_taper._off(other, piece[end]) > extrude_taper._SAME
                   for _, loop in one for piece in loop for end in ("a", "b")):
                raise features.Unsupported("its side faces don't fit the profile")
        if not caps and op != "cut":
            raise features.Unsupported("its new faces don't show the ends of a join")
        # Wall bounds supply the start and end, including a cut with no new cap.
        if high-low <= 1e-4:
            raise features.Unsupported("its side walls have no travel")
        if not caps:
            low, high = low - 1.0, high + 1.0
        extent = geometry.extrude_extent("one_side", high-low)
        return {"id": tid, "name": name, "kind": "extrude", "suppressed": False,
                "sketch": sid, "profiles": refs, "operation": op, "extent": extent,
                "start_offset_mm": low, "taper_deg": 0.0,
                "body_name": None, "targets": [body_name]}
    finally:
        if not starts.roll(tobj, True):
            raise features.Unsupported("the timeline couldn't return to before it")


def _inside(outline, point):
    if extrude_taper._off(outline, point) <= extrude_taper._SAME:
        return True
    crossings = 0
    x, y = point
    for _, loop in outline:
        for piece in loop:
            ax, ay = piece["a"]
            bx, by = piece["b"]
            if (ay > y) != (by > y) and x < ax + (y-ay)*(bx-ax)/(by-ay):
                crossings += 1
    return crossings % 2 == 1


def read(entity, tid, name, ctx, starts, tobj, share, refused):
    if (starts.read_only or starts.component is None or share is None or share.unsure
            or starts.key == share.owner or starts.key not in share.changed
            or len(share.changed) != 1 or share.gained or share.blind):
        raise refused
    if not ctx.tries(name, str(refused)):
        raise refused
    try:
        return measured(features.Reads(native(entity)), tid, name, ctx, starts, tobj)
    except _UNREAD:
        raise refused from None
