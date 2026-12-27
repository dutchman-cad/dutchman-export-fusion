"""Bodies that a step copies to another place, or takes from one component to another.

Move/Copy with Create Copy leaves its bodies where they are and makes one more of each. Cut and
Paste takes a body away and puts it into the component it is pasted into. Both are settled by the
part's bodies just before and just after the step: every face has to be where the step puts it, and
no other body may come, go, or change. What Fusion states about the step alone is never enough.
"""

from types import SimpleNamespace

from . import units
from .common import items
from .features import (Unsupported, _faces_fit, _is_seed, _pattern_faces, _pattern_shift, _solids,
                       _split_steps, extract_base)

_COPY = "Move/Copy with Create Copy on"
_IN_PLACE = _pattern_shift([0.0, 0.0, 0.0])


def _homes(feature, ctx):
    """The components whose bodies are the part's own: its own component, and the one above it when
    the design moved its bodies from there."""
    starts = getattr(ctx, "starts", None)
    own = [home for home in (getattr(starts, "component", None), getattr(starts, "above", None))
           if home is not None]
    return own or [feature.parentComponent]


def _bodies(homes, when):
    """{name: body} of the part's bodies where the timeline stands."""
    try:
        found = [body for home in homes for body in items(home.bRepBodies)]
        names = [str(body.name or "") for body in found]
    except (AttributeError, RuntimeError, TypeError) as why:
        raise Unsupported(f"the bodies just {when} it can't be read") from why
    if "" in names or len(set(names)) != len(names):
        raise Unsupported(f"the bodies just {when} it can't be told apart by name")
    return dict(zip(names, found))


def _shape(name, body):
    """(whether it is solid, its faces) as numbers that outlive a move of the timeline."""
    try:
        solid, faces = bool(body.isSolid), _pattern_faces(body.faces)
    except (AttributeError, RuntimeError, TypeError, ValueError) as why:
        raise Unsupported(f"the faces of {name} can't be read") from why
    if not faces:
        raise Unsupported(f"the faces of {name} can't be read")
    return solid, faces


def _is_at(shape, other, placement):
    """Whether `other` is `shape` moved by `placement`: all of its faces, and no other face."""
    return (shape[0] == other[0] and len(shape[1]) == len(other[1])
            and _faces_fit(shape[1], other[1], [placement]))


def note_copy(feature, entry, ctx):
    """Make a move a copying one, with what settle_copy needs from just before the step."""
    if getattr(ctx, "read_only", False):
        raise Unsupported(f"{_COPY}: a linked design's timeline isn't rolled, so the bodies it makes "
                          "can't be told from the others")
    names = entry["bodies"]
    if len(set(names)) != len(names):
        raise Unsupported(f"{_COPY}: two of the bodies it copies have the same name")
    homes = _homes(feature, ctx)
    before = _bodies(homes, "before")
    missing = [name for name in names if name not in before]
    if missing:
        raise Unsupported(f"{_COPY}: it copies {', '.join(missing)}, but component "
                          f"{getattr(homes[0], 'name', 'unnamed')} has no body of that name")
    sources = {name: _shape(name, before[name]) for name in names}
    return {**entry, "copy": True, "_copied": (homes, set(before), sources)}


def settle_copy(entry, state, ctx):
    """State the names of the copies, with the marker just after the step. Each copy has to have the
    faces of its source where the matrix of the step puts them. This also shows that the matrix is
    stated in the part's own space, however the step was defined."""
    homes, before, sources = state
    after = _bodies(homes, "after")
    new = [name for name in after if name not in before]
    if before - set(after) or len(new) != len(sources):
        raise Unsupported(f"{_COPY}: it copies {len(sources)} bodies, and the component went from "
                          f"{len(before)} to {len(after)}")
    for name, shape in sources.items():
        if not _is_at(shape, _shape(name, after[name]), _IN_PLACE):
            raise Unsupported(f"{_COPY}: {name}, which it copies, isn't the same after it")
    made = {name: _shape(name, after[name]) for name in new}
    placement = [[*row[:3], row[3] / units.CM_TO_MM] for row in entry["matrix"][:3]]
    names = []
    for source in entry["bodies"]:
        hits = [name for name in new if _is_at(sources[source], made[name], placement)]
        if not hits:
            raise Unsupported(f"{_COPY}: no new body has the faces of {source} where its matrix puts them")
        if len(hits) > 1 or hits[0] in names:
            raise Unsupported(f"{_COPY}: more than one new body fits, so it can't be told which one "
                              f"copies {source}")
        names += hits
    entry["body_names"] = names
    if _is_seed(placement):
        # As after a paste, a point on the copy is on its source too.
        ctx.body_copies = ctx.body_copies or "same component"


def read_cut(feature, tid, name, suppressed, ctx):
    """A Cut and Paste, with the part's bodies just before it, for settle_cut. It has no kind of its
    own yet: what it is to this part shows only after it."""
    entry = {"id": tid, "name": name, "kind": "empty_base", "suppressed": suppressed}
    if suppressed:
        return entry
    if getattr(ctx, "read_only", False):
        raise Unsupported("a cut and pasted body: a linked design's timeline isn't rolled, so it can't be "
                          "read which body moved")
    homes = _homes(feature, ctx)
    before = {body: _shape(body, found) for body, found in _bodies(homes, "before").items()}
    return {**entry, "_cut_paste": (homes, before, _owners(feature))}


def _owners(feature):
    """The names of the components of the cut bodies, for a message; empty when Fusion doesn't say."""
    try:
        return sorted({str(body.parentComponent.name) for body in items(feature.sourceBody)})
    except (AttributeError, RuntimeError, TypeError):
        return []


def taken(entry):
    """The names of the part's bodies that a settled Cut and Paste took away or renamed."""
    return [name for row in (entry, *entry.get("_more_steps", []))
            for name in (row.get("bodies") or [row.get("body")]) if name]


def settle_cut(feature, entry, state, ctx):
    """The rows of a Cut and Paste, with the marker just after it. Within one component the body only
    gets another name. Between two, it leaves the one and stands in the other as a stored shape. The
    part of each component is settled on its own, by its own bodies."""
    homes, before, owners = state
    here, name = str(getattr(homes[0], "name", "unnamed")), entry["name"]
    found = _bodies(homes, "after")
    after = {body: _shape(body, each) for body, each in found.items()}
    changed = [body for body, shape in before.items() if body in after and not _is_at(shape, after[body], _IN_PLACE)]
    if changed:
        raise Unsupported(f"a cut and pasted body: component {here} has a changed body after it: {', '.join(changed)}")
    gone = [body for body in before if body not in after]
    new = [body for body in after if body not in before]
    if not gone and not new:
        ctx.warn(f"Info: {name}: every body of component {here} is the same after it, so it changes no shape")
        return entry
    if gone and new:
        pairs = []
        for body in new:
            fits = [other for other in gone if _is_at(before[other], after[body], _IN_PLACE)]
            if len(gone) != len(new) or len(fits) != 1 or fits[0] in [old for old, _ in pairs]:
                raise Unsupported(f"a cut and pasted body: component {here} lost {', '.join(gone)} and got "
                                  f"{', '.join(new)}, and their faces don't show which is which")
            pairs.append((fits[0], body))
        rows = [{"kind": "rename_body", "body": old, "body_name": body} for old, body in pairs]
        if len(rows) == 1:
            return {**entry, **rows[0]}
        return _split_steps(entry, [(f"s{n}", row) for n, row in enumerate(rows, 1)], ctx)
    if gone:
        target = str(getattr(getattr(feature, "parentComponent", None), "name", "") or "")
        ctx.warn(f"Info: {name}: component {here} gives {', '.join(gone)} to "
                 + (f"component {target}" if target and target != here else "another component"))
        return {**entry, "kind": "remove", "bodies": gone}
    origin = " and ".join(owner for owner in owners if owner != here) or "another component"
    surfaces = [body for body in new if not after[body][0]]
    if surfaces:
        raise Unsupported(f"a cut and pasted body: {', '.join(surfaces)} came from {origin} to component {here} "
                          "with surface geometry; only solids can be stored")
    try:
        stored = extract_base(SimpleNamespace(bodies=[found[body] for body in new], parentComponent=homes[0]),
                              entry["id"], name, False, ctx)
    except Exception as exc:
        raise Unsupported(f"a cut and pasted body: {', '.join(new)} came from {origin} to component {here}, "
                          f"and the geometry couldn't be stored: {exc}") from exc
    shapes = stored.get("step_bodies", [])
    if (stored["kind"] != "base_step" or sorted(row["name"] for row in shapes) != sorted(new)
            or any(_solids(row["step_text"]) != 1 for row in shapes)):
        raise Unsupported(f"a cut and pasted body: {', '.join(new)} came from {origin} to component {here}, "
                          "and couldn't be stored as one solid each")
    ctx.warn(f"Info: {name}: component {here} gets {', '.join(new)} from {origin}, as stored geometry")
    ctx.body_copies = "other component"
    return stored
