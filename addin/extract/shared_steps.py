"""Finds the steps that change bodies of more than one component.

A step stands in one component's timeline, and its `bodies` list only that component's bodies, even
when it also rounded, cut, or moved another component's. Only the bodies show it, so those of every
component are compared just before and just after each step, in one pass forward over the
timeline. Each part whose body a step changed gets the step too.
"""

import math
from types import SimpleNamespace

from . import places, progress, stray
from .common import component_key, items, native, type_name

# Items that make and change no shape of a body that is already there.
_NO_SHAPE = {"Sketch", "ConstructionPlane", "ConstructionAxis", "ConstructionPoint", "Occurrence",
             "Joint", "AsBuiltJoint", "JointOrigin", "Snapshot", "RigidGroup", "MotionLink", "Canvas", "Decal",
             "UserCoordinateSystem", "TangentRelationship"}
_SAME = 1e-7  # how much a volume or area may differ, as a share, and still be unchanged

_MOVED = 1e-5  # cm that a center of mass may differ and still be in place; Fusion's vary by less than 1e-6
_TURNED = 1e-4  # the same for the corners of a box, which are less exact on curved bodies
_SHARE = 1e-6  # and what both may differ at least, as a share of the box's diagonal

_IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]


def _numbers(point):
    return tuple(float(value) for value in (point.x, point.y, point.z))


def _place(body):
    """(center of mass, box corners) of a body in its component's own space, so a moved occurrence
    doesn't change them. Each is None when Fusion doesn't give it."""
    center = box = None
    try:
        center = _numbers(body.physicalProperties.centerOfMass)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass
    try:
        box = _numbers(body.boundingBox.minPoint) + _numbers(body.boundingBox.maxPoint)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass
    return center, box


def _signature(body):
    """(volume, area, faces, center of mass, box corners) of a body."""
    volume, area = getattr(body, "volume", None), getattr(body, "area", None)
    if volume is None or area is None:
        properties = body.physicalProperties
        volume, area = properties.volume, properties.area
    faces = getattr(body, "faces", None)
    count = getattr(faces, "count", None)
    if not isinstance(count, int) and faces is not None:
        count = len(faces)
    return float(volume), float(area), count, *_place(body)


def _mark(body):
    """Fusion's change mark of a body, or None. It stays the same through the steps that don't touch
    the body while the timeline moves forward, and means nothing in another pass."""
    try:
        return getattr(body, "revisionId", None) or None
    except RuntimeError:
        return None


def _has_bodies(component):
    try:
        return bool(items(component.bRepBodies))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False  # nothing can be compared with it


def _read(component, known):
    """(signatures by body name, signatures by (name, mark)) of the component's bodies, or None when
    they can't be read. Names and revision marks need not identify a unique body, so
    measure each body at this marker, including replacements with the same mark."""
    found, marked = {}, {}
    try:
        for raw in items(component.bRepBodies):
            body = native(raw)
            name, mark = str(body.name), _mark(body)
            signature = _signature(body)
            if mark:
                marked[name, mark] = signature
            found.setdefault(name, []).append(signature)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return None
    return found, marked


def _in_place(x, y):
    """Whether two signatures state the same place, as far as both state one."""
    size = max((math.dist(box[:3], box[3:]) for box in (x[4], y[4]) if box), default=0)
    return all(max(abs(p - q) for p, q in zip(x[at], y[at])) <= max(least, _SHARE * size)
               for at, least in ((3, _MOVED), (4, _TURNED)) if x[at] and y[at])


def _unchanged(x, y):
    return (x[2] == y[2] and all(abs(p - q) <= _SAME * max(abs(p), abs(q)) for p, q in zip(x[:2], y[:2]))
            and _in_place(x, y))


def _alike(a, b):
    """Whether two lists of bodies with one name hold the same bodies, in any order."""
    left = list(b)
    for x in a:
        match = next((index for index, y in enumerate(left) if _unchanged(x, y)), None)
        if match is None:
            return False
        del left[match]
    return not left


def _changed(before, after):
    """The names of the bodies that were there before and are now different or gone."""
    return {name for name, rows in before.items() if name not in after or not _alike(rows, after[name])}


def _same_space(design):
    """A test for whether two components' own coordinates are the same place in the design: each
    stands there once, or is the root, and both at the same transform. The places are those at the
    timeline's position, and only the two components' occurrences are read."""
    root = component_key(design.rootComponent)

    def stands(component):
        if component_key(component) == root:
            return [_IDENTITY]
        return [matrix for _path, matrix in places.placed(design.rootComponent, component)]

    def same(one, other):
        if component_key(one) == component_key(other):
            return True
        try:
            a, b = stands(one), stands(other)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return False
        return len(a) == len(b) == 1 and all(abs(x - y) <= 1e-9 for x, y in zip(a[0], b[0]))
    return same


def _holds_below(component):
    """Whether a component right below this one holds bodies."""
    try:
        return any(items(getattr(each.component, "bRepBodies", None))
                   for each in items(getattr(component, "occurrences", None)))
    except (AttributeError, RuntimeError):
        return False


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
    with_bodies = {key for key, component in at_end.items() if _has_bodies(component)}
    owners = {component_key(owner) for _, _, owner in steps if owner is not None}
    if not steps or len(at_end) < 2 or not with_bodies or len(with_bodies | owners) < 2:
        return {}
    position = {id(entry): index for index, entry in enumerate(entries)}
    # Parts that are built from steps of their own. Any other part keeps its finished shape anyway.
    built = owners & with_bodies
    # The bodies that a component made can be in one below it at the end (Create Components from
    # Bodies). That one is built from these steps, so it needs what other components' steps did too.
    handed_down = {key for key in owners - with_bodies if key in at_end and _holds_below(at_end[key])}

    last = {}      # component key -> signatures at the last position that could be read
    marks = {}     # component key -> signatures by change mark, at that position
    missed = set()  # components that couldn't be read since then
    shared = {}

    names_of, gained, blind = {}, set(), set()  # of the last comparison, but for the names
    seen = {}  # component key -> component, as last listed

    def compare():
        changes, unsure = {}, set()
        gained.clear()
        blind.clear()
        for key, component in components().items():
            names_of[key] = str(getattr(component, "name", "unnamed"))
            seen[key] = component
            read = _read(component, marks.get(key, {}))
            if read is None:
                blind.add(key)
                if key in last:
                    missed.add(key)
                continue
            now, marks[key] = read
            if key in last:
                if any(len(rows) > len(last[key].get(name, ())) for name, rows in now.items()):
                    gained.add(key)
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
        for number, (index, entry, owner) in enumerate(steps):
            progress.current().step(number, len(steps))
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
            # A body that is gone was handed down just before this step, which didn't change it.
            receivers = [key for key in others if key in built
                         or (key in handed_down and changes[key] & set(last[key]))]
            # The marker is just after the step, so these are the places it was made with. After a
            # step that couldn't be rolled to, they can be a later step's, and aren't used.
            same_space = _same_space(design) if receivers and not late else None
            info = SimpleNamespace(owner=here, where=str(getattr(owner, "name", "unnamed")), changed=changes,
                                   unsure=late or bool(unsure),
                                   gained={names_of[key] for key in gained if key not in changes},
                                   blind={names_of[key] for key in blind},
                                   names={key: names_of[key] for key in changes},
                                   same_space={key for key in others if same_space and same_space(owner, seen[key])},
                                   strayed={key for key in others
                                            if stray.apart(design.rootComponent, here, key)})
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
