"""Finds the steps that change bodies of more than one component.

A step stands in one component's timeline, and its `bodies` list only that component's bodies, even
when it also rounded or cut another component's. Only the bodies show it, so those of every
component are compared just before and just after each step. Each part whose body a step changed
gets the step too.
"""

from types import SimpleNamespace

from .common import component_key, items, native, type_name

# Items that make and change no shape of a body that is already there.
_NO_SHAPE = {"Sketch", "ConstructionPlane", "ConstructionAxis", "ConstructionPoint", "Occurrence",
             "Joint", "AsBuiltJoint", "JointOrigin", "Snapshot", "RigidGroup", "MotionLink", "Canvas", "Decal"}
_SAME = 1e-7  # how much a volume or area may differ, as a share, and still be unchanged

_IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]


def _signature(body):
    """(volume, area, faces): one read of the mass properties, at Fusion's default accuracy, and one
    of the face count."""
    properties = body.physicalProperties
    faces = getattr(body, "faces", None)
    count = getattr(faces, "count", None)
    if count is None and faces is not None:
        count = len(faces)
    return float(properties.volume), float(properties.area), count


def _read(component):
    """The signatures of the component's bodies by name, or None when they can't be read."""
    found = {}
    try:
        for body in items(component.bRepBodies):
            found.setdefault(str(body.name), []).append(_signature(body))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return None
    return {name: sorted(rows, key=lambda row: row[:2]) for name, rows in found.items()}


def _alike(a, b):
    return len(a) == len(b) and all(
        x[2] == y[2] and all(abs(p - q) <= _SAME * max(abs(p), abs(q)) for p, q in zip(x[:2], y[:2]))
        for x, y in zip(a, b))


def _changed(before, after):
    """The names of the bodies that were there before and are now different or gone."""
    return {name for name, rows in before.items() if name not in after or not _alike(rows, after[name])}


def _same_space(design):
    """A test for whether two components' own coordinates are the same place in the design: each
    stands there once, or is the root, and both at the same transform."""
    from .assembly import matrix_mm
    root = component_key(design.rootComponent)
    places = {root: [_IDENTITY]}
    try:
        for occurrence in items(getattr(design.rootComponent, "allOccurrences", None)
                                or getattr(design.rootComponent, "occurrences", None)):
            places.setdefault(component_key(occurrence.component), []).append(matrix_mm(occurrence.transform2))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        places = {root: [_IDENTITY]}

    def same(one, other):
        a, b = places.get(one, []), places.get(other, [])
        return one == other or (len(a) == len(b) == 1 and all(abs(x - y) <= 1e-9 for x, y in zip(a[0], b[0])))
    return same


def _shape_steps(entries, marker):
    """(position, timeline item, the component it stands in) for each item that can change a body."""
    steps = []
    for index, entry in enumerate(entries[:marker]):
        try:
            if getattr(entry, "isGroup", False) or getattr(entry, "isSuppressed", False):
                continue
            entity = native(entry.entity)
            if type_name(entity) in _NO_SHAPE:
                continue
            steps.append((index, entry, getattr(entity, "parentComponent", None)))
        except (AttributeError, RuntimeError):
            continue  # refused by name where the timeline is collected
    return steps


def share_steps(design, timeline, entries, owned, given, roll, warn):
    """Add each step to `owned` of every other component whose body it changed, at its place in the
    timeline. Returns what each such step did, by the id of its timeline item.

    `roll(item, before)` moves the timeline to just before or after an item and returns whether it
    did. `given` holds the steps that already go to another component. The marker is put back.
    """
    marker = timeline.markerPosition
    steps = _shape_steps(entries, marker)
    root = component_key(design.rootComponent)

    def components():
        # Only the components of this design; a linked design's timeline is its own.
        found = {}
        for component in items(design.allComponents):
            key = component_key(component)
            if key[0] == root[0]:
                found[key] = component
        return found

    at_end = components()
    with_bodies = {key for key, component in at_end.items() if items(getattr(component, "bRepBodies", None))}
    owners = {component_key(owner) for _, _, owner in steps if owner is not None}
    if not steps or len(at_end) < 2 or not with_bodies or len(with_bodies | owners) < 2:
        return {}
    same_space = _same_space(design)  # before the timeline moves: that puts posed joints back to rest
    position = {id(entry): index for index, entry in enumerate(entries)}
    # Parts that are built from steps of their own. Any other part keeps its finished shape anyway.
    built = {component_key(owner) for _, _, owner in steps if owner is not None} & with_bodies

    last = {}      # component key -> signatures at the last position that could be read
    missed = set()  # components that couldn't be read since then
    shared = {}

    def compare():
        changes, unsure = {}, set()
        for key, component in components().items():
            now = _read(component)
            if now is None:
                if key in last:
                    missed.add(key)
                continue
            if key in last:
                names = _changed(last[key], now)
                if names:
                    changes[key] = names
                    if key in missed:
                        unsure.add(key)
            last[key] = now
            missed.discard(key)
        return changes, unsure

    try:
        if roll(steps[0][1], True):
            compare()
        else:
            warn(f"{steps[0][1].name}: Fusion couldn't roll its timeline to just before it, so a change it "
                 "makes to another component's bodies can't be seen")
        gap = []  # steps that haven't been compared yet
        for index, entry, owner in steps:
            gap.append(entry)
            if not roll(entry, False):
                continue
            changes, unsure = compare()
            if owner is None:
                gap = []
                continue
            here = component_key(owner)
            late = len(gap) > 1
            gap = []
            others = {key for key in changes if key != here}
            if not others or others == {given.get(id(entry))}:
                continue
            info = SimpleNamespace(owner=here, where=str(getattr(owner, "name", "unnamed")), changed=changes,
                                   unsure=late or bool(unsure),
                                   same_space={key for key in others if same_space(here, key)})
            receivers = [key for key in others if key in built]
            shared[id(entry)] = info
            for key in receivers:
                if all(other is not entry for other in owned.setdefault(key, [])):
                    owned[key].append(entry)
                    owned[key].sort(key=lambda item: position[id(item)])
        if gap:
            warn(f"{gap[-1].name}: Fusion couldn't roll its timeline to just after it, so a change it or a "
                 "step near it makes to another component's bodies can't be seen")
    finally:
        timeline.markerPosition = marker
    return shared
