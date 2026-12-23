"""An offset whose picked faces Fusion doesn't give, worked out from the bodies around it.

The faces of the part's bodies are compared just before and just after the step. It is exported only
when each face corresponds to one face with the same neighbors, every surface that differs is offset
by the step's own distance along its normal (or is a round that travels with such a face), and the
volume, the box, and the faces away from the move agree. A face that moved no longer lies on its old
surface, so the surfaces that differ are the faces to offset.
"""

import math

from . import face_moves, units
from .common import component_key, items, native, param_value
from .features import Unsupported

_WHY = "Offset Face: Fusion doesn't give the picked faces, and "


def read(feature, tid, name, suppressed, ctx):
    """The step with the faces of each body as they are just before it, for settle()."""
    if suppressed:
        raise Unsupported(_WHY + "a suppressed step has no result to compare")
    if getattr(ctx, "read_only", False):
        raise Unsupported(_WHY + "a linked design's timeline isn't rolled, so the bodies around it can't be read")
    distance = param_value(getattr(feature, "distance", None))
    if distance is None or not math.isfinite(distance) or not distance:
        raise Unsupported(_WHY + "its distance is unavailable or zero")
    component = (getattr(getattr(ctx, "starts", None), "component", None)
                 or getattr(feature, "parentComponent", None))
    try:
        before = face_moves.shapes_of(items(component.bRepBodies))
    except (AttributeError, RuntimeError, ValueError) as exc:
        raise Unsupported(f"{_WHY}the bodies just before it can't be read: {exc}") from exc
    return {"id": tid, "name": name, "kind": "offset_faces", "suppressed": False,
            "_unpicked": (component, before, distance, getattr(ctx, "split_steps", {}))}


def _listed(feature, component):
    """(body name, face key) of the faces Fusion lists for the step's result, or None when it lists
    none. A face of another component's body refuses the step: this part would lose that change."""
    feature = getattr(feature, "resolvedFeature", None) or feature
    try:
        faces = [native(face) for face in items(getattr(feature, "faces", None))]
        found = [(str(face.body.name), face_moves.face_key(face)) for face in faces]
    except (AttributeError, RuntimeError, TypeError):
        return None
    try:
        here = component_key(component)
        elsewhere = any(component_key(face.body.parentComponent) != here for face in faces)
    except (AttributeError, RuntimeError):
        elsewhere = False  # a face of another component then isn't found among this part's bodies
    if elsewhere:
        raise Unsupported(_WHY + "it changes faces of another component's body")
    return found or None


def settle(entry, state, feature):
    """Make `entry` the offset that the step made, read with the marker just after it. `feature` is
    the step as it reads there. Returns the names of the bodies it moved faces of."""
    component, before, distance, split_steps = state
    try:
        after = face_moves.shapes_of(items(component.bRepBodies))
    except (AttributeError, RuntimeError, ValueError) as exc:
        raise Unsupported(f"{_WHY}the bodies just after it can't be read: {exc}") from exc
    try:
        found = face_moves.offset_faces(before, after, distance, [], _listed(feature, component))
    except Unsupported as why:
        if str(why).startswith(_WHY):
            raise
        raise Unsupported(f"{_WHY}they can't be worked out: {why}") from why
    bodies = {}
    for body, point in found:
        bodies.setdefault(body, []).append(point)
    rows = [({"kind": "offset_faces", "distance_mm": units.cm_to_mm(distance), "faces": points}, body)
            for body, points in bodies.items()]
    name = entry["name"]
    changed = face_moves.fill_steps(entry, rows, len(before) > 1)
    if len(rows) > 1:  # what a pattern or mirror of this step repeats
        split_steps[name] = [name] + [step["name"] for step in entry["_more_steps"]]
    return changed
