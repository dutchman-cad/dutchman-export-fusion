"""A trial of an uncomputed extrude, measured in the part it changes."""

import itertools
import math
from types import SimpleNamespace

from . import extrude_ends, extrude_taper, failed_step, features, geometry, units, unread
from .common import items, native, token, type_name
from .object_end import _flat_height
from .shared_steps import _read, _unchanged

_UNREAD = (AttributeError, RuntimeError, TypeError, ValueError, ArithmeticError, features.Unsupported)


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
    """Read the likeliest candidate, with its other ends under `other_ways`. The caller keeps the original
    refusal on any failure."""
    if (feature.isSolid is not True or feature.hasTwoExtents or feature.isThinExtrude):
        raise features.Unsupported("only a solid, one-sided extrude can be measured")
    profiles = items(feature.profile)
    sid, refs = features._profile_refs(profiles, ctx)
    profiles = [features._in_feature_space(p, feature, ctx) for p in profiles]
    outlines = [extrude_taper.region_of(profile, None, None) for profile in profiles]
    if not profiles:
        raise features.Unsupported("its new faces don't show side walls")
    profile = profiles[0]
    raw_origin, x, y, _normal = features._profile_frame(profile)
    frame = {"origin": units.point3_mm(raw_origin),
             "x_dir": units.vector3(x), "y_dir": units.vector3(y)}
    origin, normal = frame["origin"], geometry.normalize(units.vector3(_normal))
    read = _read(starts.component, {})
    if read is None:
        raise features.Unsupported("the bodies before it can't be measured")
    before = read[0]
    old = {token(face) for body in starts._present() for face in items(body.faces)}
    try:
        if not starts.roll(tobj, False):
            raise features.Unsupported("the bodies after it can't be measured")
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
                caps.append(height)
        if not walls:
            raise features.Unsupported("its new faces don't show side walls")
        heights = []
        for face in walls:
            spots = [units.point3_mm(v.geometry) for v in items(face.vertices)]
            # Curved closed faces may have no vertices. Their box still bounds travel.
            if not spots:
                box = face.boundingBox
                spots = list(itertools.product(*zip(units.point3_mm(box.minPoint),
                                                     units.point3_mm(box.maxPoint))))
            heights.extend(geometry.dot([a-b for a, b in zip(p, origin)], normal) for p in spots)
            if not _fits(face, outlines, frame, normal, spots):
                raise features.Unsupported("its side faces don't fit the profile")
        low, high = min(heights), max(heights)
        if any(min(abs(h-low), abs(h-high)) > 1e-4 for h in caps):
            raise features.Unsupported("its new faces don't show the ends of a join")
        ends = [any(abs(h-end) <= 1e-4 for h in caps) for end in (low, high)]
        if op == "join" and not all(ends):
            raise features.Unsupported("its new faces don't show the ends of a join")
        if high-low <= 1e-4:
            raise features.Unsupported("its side walls have no travel")
        alternatives = []
        if not all(ends):
            ahead, behind = extrude_ends._reach_of(bodies, profile, 0.0)
            bounds = (-behind-1.0, ahead+1.0)
            if not any(ends):
                if abs(low) <= 1e-4:
                    alternatives.append(bounds)
                    low, high = 0.0, bounds[1]
                elif abs(high) <= 1e-4:
                    alternatives.append(bounds)
                    low, high = bounds[0], 0.0
                else:
                    low, high = bounds
            elif ends[0]:
                high = 0.0 if high >= -1e-4 and low < -1e-4 else bounds[1]
                if high == 0.0:
                    alternatives.append((low, bounds[1]))
            else:
                low = 0.0 if low <= 1e-4 and high > 1e-4 else bounds[0]
                if low == 0.0:
                    alternatives.append((bounds[0], high))
        extent = geometry.extrude_extent("one_side", high-low)
        row = {"id": tid, "name": name, "kind": "extrude", "suppressed": False,
                "sketch": sid, "profiles": refs, "operation": op, "extent": extent,
                "start_offset_mm": low, "taper_deg": 0.0,
                "body_name": None, "targets": [body_name]}
        if alternatives:
            row["other_ways"] = [{"if_shape_differs": True, "steps": [{**row, "start_offset_mm": a,
                "extent": geometry.extrude_extent("one_side", b-a)}]} for a, b in alternatives]
        return row
    finally:
        if not starts.roll(tobj, True):
            raise features.Unsupported("the timeline couldn't return to before it")


def _fits(face, outlines, frame, normal, spots):
    """Compare a wall's carrier and bounded points with individual outline curves."""
    shape = face.geometry
    kind = type_name(shape)
    origin = frame["origin"]
    def flat(p):
        delta = [a-b for a, b in zip(p, origin)]
        return [geometry.dot(delta, frame[k]) for k in ("x_dir", "y_dir")]
    if kind == "Plane":
        if abs(geometry.dot(geometry.normalize(units.vector3(shape.normal)), normal)) > 1e-6:
            return False
    elif kind == "Cylinder":
        if abs(abs(geometry.dot(geometry.normalize(units.vector3(shape.axis)), normal))-1) > 1e-8:
            return False
    else:
        return False
    for outline in outlines:
        for _, loop in outline:
            for piece in loop:
                if ("center" in piece) != (kind == "Cylinder"):
                    continue
                if kind == "Cylinder" and (
                        math.dist(flat(units.point3_mm(shape.origin)), piece["center"]) > extrude_taper._SAME
                        or abs(units.cm_to_mm(shape.radius)-piece["radius"]) > extrude_taper._SAME):
                    continue
                # Box corners are only travel bounds, never points on a cylinder.
                points = [units.point3_mm(v.geometry) for v in items(face.vertices)]
                sample = getattr(face, "pointOnFace", None)
                if sample is not None:
                    points.append(units.point3_mm(sample))
                for edge in items(getattr(face, "edges", None)):
                    sample = getattr(edge, "pointOnEdge", None)
                    if sample is not None:
                        points.append(units.point3_mm(sample))
                if not points:
                    return False
                if kind == "Plane":
                    points = spots
                if all(extrude_taper._off([(True, [piece])], flat(p)) <= extrude_taper._SAME
                       for p in points):
                    return True
    return False


def from_faces(feature, tid, name, ctx, starts, tobj):
    """Try a missing operation and profile from a new flat end, in this part's coordinates.

    The volume gives its travel and the center must agree, as in unread.py. Ambiguous ends
    remain refused. The rebuilt part must still pass the usual comparison.
    """
    if feature.isSolid is not True or feature.hasTwoExtents or feature.isThinExtrude:
        raise features.Unsupported("only a solid, one-sided extrude can be measured")
    before = unread._measured(starts.component)
    signatures = _read(starts.component, {})
    if signatures is None:
        raise features.Unsupported("the bodies before it can't be measured")
    levels = unread._levels(starts.component)
    old = {str(body.name): failed_step.face_shapes(body) for body in starts._present()}
    if not starts.roll(tobj, False):
        raise features.Unsupported("the bodies after it can't be measured")
    after = unread._measured(starts.component)
    if any(not all(map(math.isfinite, (volume, *center))) or volume <= 0
           for volume, center in (*before.values(), *after.values())):
        raise features.Unsupported("its measurements aren't numbers of a real body")
    current = _read(starts.component, {})
    if current is None:
        raise features.Unsupported("the bodies after it can't be measured")
    # Only a single existing body with a clear gain or loss is recoverable here.
    body_name, op = operation(signatures[0], current[0])
    body, = [body for body in starts._present() if str(body.name) == body_name]
    added = failed_step.face_shapes(body) - old[body_name]
    faces = []
    for face in items(body.faces):
        shape = failed_step.face_shape(face)
        if added[shape] > 0:
            added[shape] -= 1
            faces.append(face)
    groups = {}
    for face in faces:
        if type_name(face.geometry) != "Plane":
            continue
        try:
            frame = features._profile_frame(face)
            normal = geometry.normalize(units.vector3(frame[3]))
            height = geometry.dot(normal, units.point3_mm(frame[0]))
            key = tuple(round(value, 6) for value in (*normal, height))
        except _UNREAD:
            continue
        groups.setdefault(key, []).append(face)
    candidates = []
    for ends in groups.values():
        area = sum(float(face.area) for face in ends)
        distance = abs(after[body_name][0] - before[body_name][0]) / area * units.CM_TO_MM
        row = {"id": tid, "name": name, "kind": "extrude", "suppressed": False, "sketch": tid + "_profile",
               "profiles": [], "operation": op, "taper_deg": 0.0, "start_offset_mm": 0.0,
               "body_name": None, "targets": []}
        state = {"before": before, "levels": levels, "distance": distance, "ctx": ctx, "trial": False}
        proxy = SimpleNamespace(parentComponent=starts.component, endFaces=ends, sideFaces=[], startFaces=[])
        try:
            unread._settle_extrude(proxy, row, state)
        except _UNREAD:
            continue
        candidates.append(row)
    if len(candidates) != 1:
        raise features.Unsupported("its new faces don't show one profile and travel")
    return candidates[0]


def read(entity, tid, name, ctx, starts, tobj, share, refused, *, faces_only=False):
    if starts.read_only or starts.component is None:
        raise refused
    try:
        marker = starts.timeline.markerPosition
        try:
            if not starts.roll(tobj, True):
                raise refused
            try:
                if faces_only:
                    raise refused
                row = measured(features.Reads(native(tobj.entity)), tid, name, ctx, starts, tobj)
            except _UNREAD:
                if not starts.roll(tobj, True):
                    raise refused
                row = from_faces(features.Reads(native(tobj.entity)), tid, name, ctx, starts, tobj)
        finally:
            starts.timeline.markerPosition = marker
    except _UNREAD:
        raise refused from None
    if not ctx.tries(name, str(refused)):
        raise refused
    return row
