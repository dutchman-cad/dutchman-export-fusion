"""What the bodies measured on screen, before the export moved anything.

Fusion can compute a body anew the first time a timeline rolls, or when a linked design is opened. The
values of a linked part and its finished shape are read one after the other, so they could come from
before and after such a change. The person exported what was on screen, so that is what a linked part
is compared with, whichever of the two its shape shows: a shape from before the change passes, and a
changed one is reported.
"""

import math
from types import SimpleNamespace

from . import units
from .bodies import _bounds, _center
from .common import component_key, items
from .runner import (RECOMPUTED, _same_bodies, body_changes, body_label, how_much, measure_body, name_changes)

_shown = None


def forget():
    global _shown
    _shown = None


def take(design):
    """Measure every body. Only plain values are kept, nothing of Fusion's."""
    global _shown
    _shown = SimpleNamespace(rows=[], linked={}, why=None, said=set(), notes=[])
    try:
        _measure(design, _shown.rows, _shown.linked)
    except Exception as exc:
        _shown.rows, _shown.linked, _shown.why = None, None, str(exc) or type(exc).__name__


def _measure(design, rows, linked):
    """`rows` gets what runner.design_bodies() gives, and `linked` the bodies of each component of
    another design, by component key."""
    root = getattr(design, "rootComponent", None)
    own = component_key(root)[0]

    def read(component, key, listed):
        bodies = []
        for body in items(component.bRepBodies if listed else getattr(component, "bRepBodies", None)):
            measured, props = measure_body(body)
            if listed:
                rows.append((*body_label(component, body), measured))
            if key[0] != own:
                bodies.append(_body(body, measured, props))
        if key[0] != own:
            linked.setdefault(key, bodies)

    every = items(design.allComponents)
    for component in every:
        read(component, component_key(component), True)
    # Every component that is placed gets a part, also one that Fusion doesn't list for the design.
    queue, seen = [root, *every], set()
    while queue:
        component = queue.pop()
        if component is None or component_key(component) in seen:
            continue
        key = component_key(component)
        seen.add(key)
        if key[0] != own and key not in linked:
            read(component, key, False)
        for occurrence in items(getattr(component, "occurrences", None)):
            try:
                queue.append(occurrence.component)
            except (AttributeError, RuntimeError):
                continue  # refused by name where it is placed


def _body(body, measured, props):
    """One body: `row` has the values of its row in the model, or is None when it can't be measured."""
    solid = bool(getattr(body, "isSolid", True))
    row = doubt = None
    try:
        if solid and measured[0] > 0:  # Fusion can state 0 for a solid, which is no measurement
            center, doubt = _center(body, props)
            row = {"volume_mm3": measured[0] * units.CM3_TO_MM3, "area_mm2": measured[1] * units.CM2_TO_MM2,
                   "center_of_mass_mm": [units.cm_to_mm(v) for v in center]}
        elif not solid and measured[1] > 0:
            row = {"area_mm2": measured[1] * units.CM2_TO_MM2}
    except Exception:
        row = None
    if row is not None:
        bounds = _bounds(body)
        if bounds:
            row["bounds_mm"] = bounds
    return SimpleNamespace(name=body_label(None, body)[1], solid=solid, measured=measured, row=row, doubt=doubt)


def after_first_roll(now):
    """The bodies that differ in `now`, from runner.design_bodies(), in words, or None."""
    if _shown is None:
        return None
    if _shown.rows is None:
        _shown.notes.append(f"The bodies couldn't be measured before the export rolled the timeline: {_shown.why}. "
                            "So it isn't known whether Fusion changed one of them then")
        return None
    changed = body_changes(_shown.rows, now)
    _shown.said.update((part, body) for part, body, _ in changed)
    return name_changes(changed)


def notes():
    """What there is to say about linked parts that differed from the screen when they were read."""
    return [] if _shown is None else list(_shown.notes)


def _values(row):
    """A row of the model as runner.measure_body() measures it, in cm."""
    center = row.get("center_of_mass_mm") or (0.0, 0.0, 0.0)
    return (row.get("volume_mm3", 0.0) / units.CM3_TO_MM3, row.get("area_mm2", 0.0) / units.CM2_TO_MM2,
            tuple(v / units.CM_TO_MM for v in center))


def _find(seen, used, name, solid, fits):
    """The position of the body with this name. Of several, the first that `fits`."""
    same = [i for i, body in enumerate(seen) if i not in used and body.name == name and body.solid == solid]
    return next((i for i in same if fits(seen[i])), same[0] if same else None)


def _apart(body, row):
    """In what the row differs from the body on screen, in words, or None."""
    before, after = _values(body.row), _values(row)
    if body.solid and not after[0] > 0:
        return None  # no measurement, so it shows no change
    if body.doubt:
        after = (*after[:2], before[2])  # neither center is certain
    found = [how_much(before, after)]
    boxes = body.row.get("bounds_mm"), row.get("bounds_mm")
    if all(boxes):
        off = max(abs(a - b) for one, other in zip(*boxes) for a, b in zip(one, other))
        # As much as the comparison with SolidCraft allows.
        if off > max(0.1, 1e-3 * math.dist(*boxes[0])):
            found.append(f"box off by up to {off:.3g} mm")
    return "; ".join(filter(None, found)) or None


def settle(part, key, name):
    """Give the body rows of a linked part the values that were on screen, and note each body that
    differed when it was read. `key` is the component's key in the assembly. Without an export's
    snapshot nothing changes."""
    rows = [(row, True) for row in part.get("bodies", ()) if row.get("kind") != "mesh"]
    rows += [(row, False) for row in part.get("surface_bodies", ())]
    if _shown is None or _shown.linked is None or not rows:
        return
    seen = _shown.linked.get(key)
    if seen is None:
        _shown.notes.append(f"{name}: this linked part wasn't found before the export rolled the timeline, so it is "
                            "compared with what Fusion gave after that")
        return
    used, changed, unknown = set(), [], []
    for row, solid in rows:
        at = _find(seen, used, row["name"], solid, lambda body: body.row is not None and not _apart(body, row))
        if at is None:
            changed.append((name, row["name"], "not there before the export"))
            continue
        used.add(at)
        body = seen[at]
        if body.row is None:
            if row.get("volume_mm3" if solid else "area_mm2", 0.0) > 0:
                unknown.append(row["name"])
            continue
        how = _apart(body, row)
        if how:
            changed.append((name, row["name"], how))
            for key in ("mesh_volume_mm3", "mesh_center_mm", "mesh_area_mm2",
                        "edge_without_curve"):  # the mesh shows the body after the change
                row.pop(key, None)
        row.update(body.row)
        doubt = f"Info: {name}/{row['name']}: {body.doubt}"
        if body.doubt and doubt not in part["warnings"]:
            part["warnings"].append(doubt)
    if any(solid for _, solid in rows):
        changed += [(name, body.name, "not given any more") for i, body in enumerate(seen)
                    if i not in used and body.solid and body.row is not None]
    new = [one for one in changed if one[:2] not in _shown.said]
    _shown.said.update(one[:2] for one in new)
    if new:
        _shown.notes.append(f"{RECOMPUTED} a linked part while it was read: {name_changes(new)}. It is compared with "
                            "what was on screen before the export")
    if unknown:
        text = (f"{name}: these bodies couldn't be measured before the export, so they are compared with what "
                f"Fusion gave later: {', '.join(unknown)}")
        if text not in _shown.notes:
            _shown.notes.append(text)


def shape_of(component, now):
    """`now`, from linked.shape(), with each solid as it was on screen where that is known."""
    seen = None if _shown is None or _shown.linked is None else _shown.linked.get(component_key(component))
    if not seen:
        return now
    used, found = set(), []
    for body, measured in zip(items(getattr(component, "bRepBodies", None)), now):
        at = None
        if getattr(body, "isSolid", True):
            at = _find(seen, used, body_label(None, body)[1], True,
                       lambda one: _same_bodies([one.measured], [measured]))
        if at is None or seen[at].row is None:
            found.append(measured)
            continue
        used.add(at)
        found.append(seen[at].measured)
    return found
