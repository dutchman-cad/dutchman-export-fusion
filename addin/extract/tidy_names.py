"""Names that begin or end in a space.

Fusion keeps such a space, SolidCraft drops it. So a later step that names the body or sketch with its space
wouldn't find it, and `foo` and `foo ` would be two names in Fusion but one in SolidCraft. Therefore a model gets
its names without these spaces, and one that another body or step has too gets a number, before it's written.
"""

import re

from . import versions

# What isn't the name of a body or step, or has to stay as Fusion wrote it.
_NOT_NAMES = {"step_text", "label", "text"}
_BODY_KEYS = {"body", "bodies", "body_name", "body_names", "targets", "tools"}


def _texts(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for each in value:
            yield from _texts(each)


def _body_names(value):
    """The names of bodies in a row, or in anything below it."""
    if isinstance(value, list):
        for each in value:
            yield from _body_names(each)
    elif isinstance(value, dict):
        for key, each in value.items():
            if key in _NOT_NAMES:
                continue
            if key in _BODY_KEYS:
                yield from _texts(each)
            if key == "step_bodies":
                yield from (str(body.get("name", "")) for body in each)
            yield from _body_names(each)


def _names(part, rows):
    """(names of bodies, names of steps), each in the order in which the part has them."""
    bodies = [str(body.get("name", "")) for key in ("bodies", "surface_bodies") for body in part.get(key) or []]
    bodies += _body_names([part.get("stored") or {}, rows])
    steps = [str(row.get("name", "")) for row in rows]
    return list(dict.fromkeys(bodies)), list(dict.fromkeys(steps))


def _new_names(part, rows, known):
    """{name with a space at an end: the name it gets}. `known` are those that the part has got already."""
    found = dict(known)
    kinds = _names(part, rows)
    taken = [{name for name in names if name == name.strip()} | {found[name] for name in names if name in found}
             for names in kinds]
    for name in dict.fromkeys([*kinds[0], *kinds[1]]):
        if name == name.strip() or name in found:
            continue
        here = [used for names, used in zip(kinds, taken) if name in names]
        plain = name.strip() or "Unnamed"
        new, number = plain, 1
        while any(new in used for used in here):
            number += 1
            new = f"{plain} ({number})"
        found[name] = new
        for used in here:
            used.add(new)
    return found


def _renamed(value, new):
    if isinstance(value, str):
        return new.get(value, value)
    if isinstance(value, list):
        return [_renamed(each, new) for each in value]
    if not isinstance(value, dict):
        return value
    out = {key: each if key in _NOT_NAMES else _notes(each, new) if key == "warnings" else _renamed(each, new)
           for key, each in value.items()}
    for before, body in zip(value.get("step_bodies") or [], out.get("step_bodies") or []):
        if before.get("name") != body.get("name"):
            body.setdefault("label", before["name"])  # the name that it has in its STEP file
    return out


def _notes(warnings, new):
    """A note names its step or body before a colon."""
    for old, name in new.items():
        warnings = [note.replace(old + ":", name + ":") for note in warnings]
    return warnings


def _parts(model):
    if model.get("assembly"):
        return model["assembly"]["documents"]
    return {versions.ALONE: model}


def tidy(model):
    """Give the bodies and steps of `model` names that SolidCraft keeps. Returns what `tidy_versions` needs."""
    given = {}
    for key, part in _parts(model).items():
        if not isinstance(part, dict):
            continue
        new = _new_names(part, [row for each in versions.every(part) for row in each.get("timeline") or []], {})
        if new:
            given[key] = new
            _rename_part(part, new)
    return given


def _rename_part(part, new):
    for key in ("timeline", "bodies", "surface_bodies", "stored", "other", "trial", "fixed", "warnings", "tries"):
        if key in part:
            part[key] = _renamed({key: part[key]}, new)[key]


def tidy_versions(found, given):
    """The same for parts that were read again: a name that the first reading had gets what it got there."""
    for key, version in found.get("versions", {}).items():
        new = _new_names({}, version["timeline"], given.get(key, {}))
        if new:
            version.update(_renamed(version, new))
    for key, fixed in found.get("fixed", {}).items():
        kept = versions.with_fixed({"fixed": fixed})
        new = _new_names({}, [row for each in kept for row in each["timeline"]], given.get(key, {}))
        if new:
            found["fixed"][key] = _renamed(fixed, new)
    return found


def same(name, step):
    """Whether Fusion's `name` is that of `step`, a name that a model has after `tidy`."""
    plain = str(name).strip()
    if plain == str(name):
        return plain == step
    return re.fullmatch(re.escape(plain or "Unnamed") + r"(\s\(\d+\))?", step) is not None
