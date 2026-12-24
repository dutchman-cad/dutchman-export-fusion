"""A Combine whose target and tools are bodies of different components.

Fusion changes the target in the target's component and takes the tools from wherever they are. A
part holds only its own bodies, so the step is written once in each part that it changes:

- The part with the target gets the Combine. Each tool of another component arrives just before it
  as a stored copy, moved to where the tool stands from the target. The copy is a tool like any
  other, and the step uses it up.
- A part that only lent a tool keeps it when Fusion keeps the tools, and has nothing of the step.
  Otherwise its body is removed at this place of its timeline.

A tool is read with the timeline's marker just before the step. There it has the shape and the place
that the step was made with, whatever later steps did to it. A linked design can't be rolled from
the design that shows it, so a tool of one is refused.
"""

from types import SimpleNamespace

from . import places, stray
from .common import component_key, native

_IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
_SAME_PLACE = 1e-6  # how much two placements may differ, in mm and as a share of a turn

# Why no pattern or mirror can repeat such a step, after its name.
_NOT_REPEATED = "a Combine with a body of another component, which only fits the one place it was made at"


def _refuse(why):
    from .features import Unsupported
    raise Unsupported(why)


def _title(component):
    return str(getattr(component, "name", None) or "unnamed")


def _owner(body):
    try:
        return getattr(body, "parentComponent", None)
    except RuntimeError:
        return None


def path_of(raw):
    """The occurrence names a selection was reached through, or None when it doesn't say."""
    from .joints import occurrence_path
    try:
        context = getattr(raw, "assemblyContext", None)
        return None if context is None else occurrence_path(context)
    except (AttributeError, RuntimeError, ValueError):
        return None


def same_name_twice(raws):
    """Whether two of the bodies can't be told apart: one name in one component, seen through the
    same occurrence."""
    seen = set()
    for raw in raws:
        body = native(raw)
        owner = _owner(body)
        key = (None if owner is None else component_key(owner), path_of(raw), str(body.name))
        if key in seen:
            return True
        seen.add(key)
    return False


def _spots(root, component, path, step_paths, step_owner):
    """Where the component can stand for this step: {placement of the step's own component:
    (occurrence names, matrix)}. The key None holds for every placement of the step's component."""
    if component_key(component) == component_key(root):
        return {None: (None, _IDENTITY)}
    found = places.placed(root, component)
    if len(found) == 1:
        return {None: found[0]}
    if path is None:
        # A body of the step's own component is seen from inside it, in each of its placements.
        own = component_key(component) == component_key(step_owner) if step_owner is not None else False
        return {row[0]: row for row in found} if own else {}
    exact = [row for row in found if row[0] == path]
    # A step inside a subassembly states the occurrences from there on.
    inside = {above: row for above in step_paths for row in found if row[0] == above + path}
    if len(exact) != 1:
        return inside
    if any(abs(a - b) > _SAME_PLACE for row in inside.values() for a, b in zip(exact[0][1], row[1])):
        # The same path also leads to another place from the top, and nothing says which one is meant.
        return {}
    return inside or {None: exact[0]}


def _carried(target, target_path, tool, tool_path, step_owner, lead):
    """The placement in mm that carries the tool's component into the target's at the marker."""
    from .assembly import compose
    from .joints import inverse
    try:
        root = target.parentDesign.rootComponent
        step_paths = ([] if step_owner is None or component_key(step_owner) == component_key(root)
                      else [row[0] for row in places.placed(root, step_owner)])
        mine = _spots(root, target, target_path, step_paths, step_owner)
        theirs = _spots(root, tool, tool_path, step_paths, step_owner)
        for component, spots in ((target, mine), (tool, theirs)):
            if not spots:
                count = len(places.placed(root, component))
                _refuse(f"{lead}; component {_title(component)} is placed {count} times, and Fusion doesn't say "
                        "through which occurrence the step reaches it" if count else
                        f"{lead}; component {_title(component)} isn't placed in the design at this step")
        keys = set(mine) | set(theirs)
        if len(keys) > 1:
            keys.discard(None)
        pairs = [(mine.get(key, mine.get(None)), theirs.get(key, theirs.get(None))) for key in keys]
        pairs = [pair for pair in pairs if None not in pair]
        found = [compose(inverse(here[1]), there[1]) for here, there in pairs]
        if not found or any(abs(a - b) > _SAME_PLACE for each in found[1:] for a, b in zip(found[0], each)):
            _refuse(f"{lead}; the two components don't stand to each other in one single way, and Fusion "
                    "doesn't say which of their occurrences the step uses")
        if any(stray.apart(root, component_key(target), component_key(tool), here[0], there[0])
               for here, there in pairs):
            _refuse(f"{lead}, and component {_title(tool)} or {_title(target)} was {stray.WHY}")
    except (AttributeError, RuntimeError, TypeError, ValueError):
        _refuse(f"{lead}, and the places of their occurrences can't be read")
    return found[0]


def _placing(tid, name, stored, raw_name, matrix):
    """The rows that bring a stored tool from its own component's space to where it stands in the
    part. `raw_name` is its name until then, when it has to be mirrored."""
    from .assembly import reflected
    rows = []
    if reflected(matrix):
        # A move can't reflect. The mirror image about the YZ plane, moved, is the same shape.
        rows.append({"id": f"{tid}_image", "name": f"{name} image", "kind": "mirror", "suppressed": False,
                     "bodies": [raw_name], "plane": {"origin": [0, 0, 0], "normal": [1, 0, 0]},
                     "combine": False, "body_names": [stored]})
        rows.append({"id": f"{tid}_original", "name": f"{name} original", "kind": "remove", "suppressed": False,
                     "bodies": [raw_name]})
        matrix = [-value if index % 4 == 0 else value for index, value in enumerate(matrix)]
    if any(abs(a - b) > 1e-9 for a, b in zip(matrix, _IDENTITY)):
        rows.append({"id": f"{tid}_place", "name": f"{name} place", "kind": "move", "suppressed": False,
                     "bodies": [stored], "matrix": [*(list(matrix[r * 4:r * 4 + 4]) for r in range(3)),
                                                    [0.0, 0.0, 0.0, 1.0]]})
    return rows


def _free_name(wanted, taken):
    """`wanted`, with a number when a body has that name already."""
    name, number = wanted, 1
    while name in taken:
        number += 1
        name = f"{wanted} {number}"
    taken.add(name)
    return name


def _lent(starts, bodies, target, share, entry):
    """This part's share of a step that changes a body of another component: the rows and the names
    of its bodies that the step uses up, or None when it uses up none."""
    names = list(dict.fromkeys(str(body.name) for body in bodies))
    where = _owner(target)
    goes = set() if share is None else share.changed.get(component_key(where), set())
    lead = f"it changes {target.name} of component {_title(where)}"
    if str(target.name) not in goes:
        _refuse(f"{lead}, and Fusion showed no change of that body at this step, so it isn't known that the "
                "step can be given to that part")
    if entry["keep_tools"] or not names:
        starts.notes.append(f"Info: {entry['name']}: it works on a body of another component: {target.name}; the "
                            "step is exported with that part" + (
                                f", and this part keeps {', '.join(names)}" if names else ""))
        return None
    left = sorted(set(names) - share.changed.get(starts.key, set()))
    if left:
        _refuse(f"{lead} and uses up its tools, but Fusion still shows {', '.join(left)} after it")
    starts.notes.append(f"Info: {entry['name']}: it combines {', '.join(names)} into a body of another component: "
                        f"{target.name}; the step is exported with that part, and here it only removes the tool")
    return {"id": entry["id"], "name": entry["name"], "kind": "remove", "suppressed": False,
            "bodies": names}, names


def divide(starts, feature, entry, share, ctx, known):
    """What this part gets of a Combine: (the rows before it, its own row, the names of the bodies
    of this part it works on), or None when the part has nothing of the step.

    The marker is just before the step. `known` holds the names that bodies of this part have. The
    names are None for a step whose bodies are all in this part, which stays as it is.
    """
    from .assembly import reflected
    from .features import Unsupported, _raw
    raws = _raw(getattr(feature, "targetBody", None)) + _raw(getattr(feature, "toolBodies", None))
    bodies = [native(raw) for raw in raws]
    if starts.component is None:
        if len({str(body.name) for body in bodies}) != len(bodies):
            _refuse("Combine: two of its bodies have the same name")
        return [], entry, None
    foreign = [starts._elsewhere(body) for body in bodies]
    paths = [path_of(raw) for raw in raws]
    own = [body for body, other in zip(bodies, foreign) if not other]
    own_names = [str(body.name) for body in own]
    # A part that only lends a tool can lend it through several of its occurrences.
    if not foreign[0] and len(set(own_names)) != len(own_names):
        _refuse("Combine: two of its bodies have the same name")
    placed = {path for path, other in zip(paths, foreign) if not other and path is not None}
    if not foreign[0] and len(placed) > 1:
        _refuse("it combines bodies that it reaches through different occurrences of one component")
    if not any(foreign):
        return [], entry, None
    elsewhere = ", ".join(sorted({f"{body.name} ({_title(_owner(body))})"
                                  for body, other in zip(bodies, foreign) if other}))
    if starts.read_only:
        _refuse(f"it works on a body of another component: {elsewhere}, and a linked design's timeline is never "
                "rolled back to read that body as it was just before this step")
    present = [str(body.name) for body in starts._present() or []]
    unclear = sorted(name for name in set(own_names) if present.count(name) != 1)
    if unclear:
        _refuse(f"just before it, the name {', '.join(unclear)} doesn't stand for exactly one body of this part")
    ctx.split_steps[entry["name"]] = _NOT_REPEATED
    target, name, tid = bodies[0], entry["name"], entry["id"]
    if foreign[0]:
        lent = _lent(starts, own, target, share, entry)
        return None if lent is None else ([], *lent)

    # Everything Fusion has to say is read before the first file is written, as that can make its
    # objects stale.
    home, step_owner = _owner(target), _owner(feature)
    plans, taken = [], {*present, *known, *starts.lent}
    for body, path, other in zip(bodies[1:], paths[1:], foreign[1:]):
        if not other:
            plans.append((str(body.name), None))
            continue
        owner = _owner(body)
        lead = f"it works on a body of another component: {body.name} of {_title(owner)}"
        if component_key(owner)[0] != component_key(home)[0]:
            _refuse(f"{lead}, which is linked from another design; that design's timeline can't be rolled back "
                    "from here, so the shape the body had at this step can't be read")
        matrix = _carried(home, paths[0], owner, path, step_owner, lead)
        stored = _free_name(f"{_title(owner)} {body.name} tool", taken)
        plans.append((stored, SimpleNamespace(body=body, owner=owner, matrix=matrix, label=str(body.name),
                                              where=_title(owner))))
    before, copies, number = [], [], 0
    for stored, tool in plans:
        if tool is None:
            continue
        number += 1
        raw_name = _free_name(f"{stored} original", taken) if reflected(tool.matrix) else stored
        row_id, row_name = f"{tid}_tool{number}", f"{name} tool {number}"
        try:
            row = starts._store([tool.body], row_id, row_name, ("before", ctx.place), tool.owner)
        except Exception as exc:
            raise Unsupported(f"it works on a body of another component: {tool.label} of {tool.where}, and the "
                              f"shape of that body just before this step couldn't be stored: {exc}") from exc
        (shape,) = row["step_bodies"]
        shape["label"], shape["name"] = shape["name"], raw_name
        before += [row, *_placing(row_id, row_name, stored, raw_name, tool.matrix)]
        copies.append(stored)
        starts.notes.append(f"Info: {name}: its tool {tool.label} is a body of component {tool.where}; the shape it "
                            f"has just before this step is stored in this part as {stored}, and it doesn't "
                            "follow later changes of that component")
    starts.lent.update(copies)
    own_tools = [stored for stored, tool in plans if tool is None]
    entry["tools"] = [stored for stored, _tool in plans]
    if entry["keep_tools"]:
        if own_tools:  # one setting holds for all tools, and only this part's own stay
            entry["_more_steps"] = [{"id": f"{tid}_done", "name": f"{name} tools done", "kind": "remove",
                                     "suppressed": False, "bodies": copies}]
        else:
            entry["keep_tools"] = False
        used_up = set()
    else:
        used_up = set(own_tools)
    entry["_combined"] = sorted(set(present) - used_up)
    return before, entry, own_names


def settle(starts, entry):
    """With the marker just after the step, this part has to hold the bodies that the exported step
    leaves. A cut that parts its target can leave two in Fusion."""
    expected = entry.pop("_combined")
    present = starts._present()
    found = None if present is None else sorted(str(body.name) for body in present)
    if found != expected:
        _refuse("it combines a body with one of another component, and after it Fusion shows "
                + ("no bodies that can be read" if found is None else
                   f"the bodies {', '.join(found) or 'none'} where {', '.join(expected)} would be left"))
