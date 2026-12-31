"""Leaves out a step that failed in Fusion and changed no body of the part.

Fusion keeps a step that it couldn't make in the timeline and marks it with an error, and it never computes
some others, which then stay "rolled back" even just after their place. Such a step often
refuses to be read, and a step that can't be exported costs the part the steps before it (see
start_shape.py). When the bodies just before and just after the step are the same, there is nothing to
export: the steps on both sides go on as if it weren't there. Whatever isn't proven keeps the step.
"""

import math
from collections import Counter

from .bodies import _center, _properties
from .common import NOT_CARRIED_OVER, items, type_name
from .shared_steps import _NO_SHAPE, _numbers, _unchanged

# Items whose loss the part's bodies don't show, such as a sketch, a plane, or the curves of a base
# feature. "Unknown" stands for an item that Fusion doesn't give, which can be one of them.
_KEPT = {*_NO_SHAPE, *NOT_CARRIED_OVER, "BaseFeature", "AssemblyConstraintSet", "Unknown"}

# What a pattern or mirror of such a step is refused with (see features._seed_names).
NOT_REPEATED = "which failed in Fusion and was left out"

# ErrorFeatureHealthState and RolledBackFeatureHealthState.
FAILED, NOT_COMPUTED = 2, 4

# What reading a property that Fusion doesn't give can raise.
_UNREAD = (AttributeError, RuntimeError, TypeError, ValueError)


class _NotProven(Exception):
    """Why it isn't known that the step changed nothing."""


def failed(tobj, health=FAILED):
    """Whether Fusion shows the feature as failed, or with another `health`."""
    try:
        return int(tobj.healthState) == health
    except Exception:
        return False


def can_be_left_out(ftype):
    """Whether the part's bodies show all that a step of this type does."""
    return ftype not in _KEPT


def _count(body, key):
    """How many faces, edges, or vertices the body has."""
    collection = getattr(body, key, None)
    if collection is None:
        raise ValueError(f"Fusion doesn't list its {key}")
    count = getattr(collection, "count", None)
    return count if isinstance(count, int) else len(items(collection))


def _measure(body):
    """What is compared of a body, as plain numbers: Fusion's objects go stale when the timeline moves.
    ((volume, area, faces, center of mass, box corners), (whether it is solid, edges, vertices))"""
    solid = getattr(body, "isSolid", True) is not False
    properties = _properties(body)
    center, doubt = _center(body, properties)
    if doubt:  # a wrong center is the same before and after, whatever the step did
        raise ValueError("its center of mass can't be trusted")
    # The mass properties of a surface don't show every change of it. Its own area does.
    volume, area = float(properties.volume), float(properties.area if solid else body.area)
    box = _numbers(body.boundingBox.minPoint) + _numbers(body.boundingBox.maxPoint)
    if not all(map(math.isfinite, (volume, area, *center, *box))) or area <= 0 or (solid and volume <= 0):
        raise ValueError("its measurements aren't numbers of a real body")
    return ((volume, area, _count(body, "faces"), tuple(center), box),
            (solid, _count(body, "edges"), _count(body, "vertices")))


def face_shape(face):
    """A face's plain signature at the current marker; no live object survives a roll."""
    kind = type_name(face.geometry)
    area = float(face.area)
    center = _numbers(face.centroid)
    box = _numbers(face.boundingBox.minPoint) + _numbers(face.boundingBox.maxPoint)
    if not kind or not all(map(math.isfinite, (area, *center, *box))) or area <= 0:
        raise ValueError("its measurements aren't numbers of a real body")
    # Rounded, as Fusion can state a face that no step touched with other last digits after a roll.
    return kind, round(area, 6), tuple(round(v, 5) for v in center), tuple(round(v, 5) for v in box)


def face_shapes(body):
    faces = getattr(body, "faces", None)
    if faces is None:
        raise ValueError("Fusion doesn't list its faces")
    return Counter(face_shape(face) for face in items(faces))


def _bodies(present, when):
    """{name: measurements} of the part's bodies, which stand just before or just after the step."""
    if present is None:
        raise _NotProven(f"Fusion couldn't show the bodies just {when} it")
    found = {}
    for body in present:
        name = str(getattr(body, "name", "") or "")
        if not name or name in found:
            raise _NotProven(f"the bodies just {when} it can't be told apart by name")
        try:
            found[name] = _measure(body), face_shapes(body)
        except _UNREAD as why:
            raise _NotProven(f"{name} can't be measured just {when} it: {why}") from why
    return found


def _difference(before, after):
    """What the step did to the bodies, in words, or None when they are the same."""
    if before.keys() != after.keys():
        return "it makes or removes " + ", ".join(sorted(before.keys() ^ after.keys()))
    for name, ((measured, counts), faces) in before.items():
        (now, now_counts), now_faces = after[name]
        # The limits are those that tell which step changed a body of another component.
        if faces != now_faces or counts != now_counts or not _unchanged(measured, now):
            return f"it changes {name}"
    return None


def why_kept(starts, tobj, share, health=FAILED):
    """Why a step with this `health` in Fusion can't be left out, or None when it changes no body of
    the part. The marker is restored, including after a failed read."""
    if starts.read_only:
        return "a linked design's timeline isn't rolled, so the bodies around it can't be compared"
    if starts.component is None:
        return "the design has more than one component"
    try:
        marker = starts.timeline.markerPosition
    except _UNREAD as why:
        return f"the bodies around it can't be read: {why}"
    restored = True
    try:
        reason = _compare(starts, tobj, health)
    except _NotProven as why:
        reason = str(why)
    except _UNREAD as why:
        reason = f"the bodies around it can't be read: {why}"
    finally:
        try:
            starts.timeline.markerPosition = marker
        except _UNREAD:
            restored = False
    return reason if restored else "the timeline couldn't return to its earlier position"


def _compare(starts, tobj, health):
    # Forward, as Fusion then computes nothing again that the step doesn't touch.
    if not starts.roll(tobj, True):
        return "Fusion couldn't roll its timeline to just before it"
    before = _bodies(starts._present(), "before")
    if not starts.roll(tobj, False):
        return "Fusion couldn't roll its timeline to just after it"
    # Fusion states a step's health where it is computed, not before it.
    if not failed(tobj, health):
        return ("Fusion no longer shows it as failed once it is computed again" if health == FAILED
                else "Fusion computes it once the timeline stands just after it")
    return _difference(before, _bodies(starts._present(), "after"))
