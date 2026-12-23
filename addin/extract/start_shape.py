"""Stores the shape of a body that a step works on when no exported step of the part makes it.

A part is written with the steps of its own component. Its bodies can come from somewhere else: a
feature of another component, or a component made from, mirrored from, or copied with its bodies.
SolidCraft then has no body to work on. The body is written as it is just before the first step
that uses it, never as it is at the end: the step would then be applied twice.
"""

from types import SimpleNamespace

from . import features
from .common import component_key, items, native, token, type_name

# Returned for a step that only moves or removes bodies of other components.
SKIP = object()

# Rows that neither use nor make a solid.
_NO_BODY = {"sketch", "construction_plane", "empty_base", "base_wire", "base_mesh", "unsupported"}
# Rows that use bodies and never make one. The emitter skips them by name when a body is unknown.
_ONLY_USE = {"move", "remove"}

# Where each kind of row keeps its selections. The first list that isn't empty counts, as it does
# for the readers in features.py.
_FACES = ("inputFaces", "inputEntities", "entities", "faces", "inputCylindricalFaces", "threadedFaces")
_PICKS = {
    "fillet": ("edgeSets",), "chamfer": ("edgeSets",), "shell": ("inputEntities",),
    "offset_faces": _FACES, "delete_faces": ("deletedFaces", "faces", "inputFaces", "inputEntities"),
    "draft": ("inputFaces",), "scale": ("inputEntities",), "split_face": ("facesToSplit",), "emboss": ("inputFaces",), "sheet_hem": ("edges",),
    "mirror": ("inputEntities",), "rectangular_pattern": ("inputEntities",),
    "circular_pattern": ("inputEntities",), "move": ("inputEntities",),
    "remove": ("bodies", "entity"), "split": ("splitBody", "bodies"), "hole": ("participantBodies",),
}


def _operation(entry):
    return entry.get("operation") or entry.get("parameters", {}).get("operation")


def _makes_only(entry):
    """Whether the row makes its own body and touches no other."""
    return (entry["kind"] in ("base_step", "sheet_face", "sheet_contour")
            or bool(entry.get("parameters", {}).get("components"))
            or (entry["kind"] != "thicken" and _operation(entry) in ("new", "new_component")))


def _read(feature, key):
    """The selections under `key`; None when Fusion doesn't offer them here."""
    try:
        return items(getattr(feature, key, None))
    except RuntimeError:
        return None


def _bodies_of(pick):
    """The bodies a selection belongs to, or None when it doesn't say."""
    kind = type_name(pick)
    if kind == "BRepBody":
        return [pick]
    if kind == "Occurrence":
        return _read(pick, "bRepBodies") or None
    if kind.endswith("EdgeSet"):
        found = []
        for edge in _read(pick, "edges") or _read(pick, "entities") or [None]:
            # A fillet can also round a whole feature, which is on the bodies of its faces.
            faces = _read(edge, "faces") if type_name(edge).endswith("Feature") else None
            for pick in faces or [edge]:
                below = _bodies_of(pick)
                if below is None:
                    return None
                found += below
        return found
    try:
        body = native(getattr(pick, "body", None))
    except RuntimeError:
        body = None
    return None if body is None else [body]


def used_bodies(feature, entry):
    """The bodies a step works on, read just before it, or None when it doesn't say which."""
    if _makes_only(entry):
        return []
    kind = entry["kind"]
    if type_name(feature) == "PressPullFeature":
        feature = native(feature.resolvedFeature)
    if type_name(feature) == "CopyPasteBody":
        return items(feature.sourceBody)
    if kind == "combine":
        return items(feature.targetBody) + items(feature.toolBodies)
    elif kind == "thicken":
        picks = items(feature.inputFaces)
        if _operation(entry) != "new":
            picks = picks + (_read(feature, "participantBodies") or [])
    elif kind in _PICKS:
        picks = next((found for found in (_read(feature, key) for key in _PICKS[kind]) if found), None)
        if kind in ("split", "hole"):
            return picks  # these are the bodies themselves
    elif _operation(entry) is not None:
        picks = _read(feature, "participantBodies")
        if picks == [] and (_operation(entry) == "join" or not hasattr(feature, "participantBodies")):
            return []  # joined to nothing it makes its own body; without the list nothing is known
        return picks or None
    else:
        return None
    if not picks:
        return None
    found = []
    for pick in picks:
        below = _bodies_of(pick)
        if below is None:
            return None
        found += below
    return found


def _needs_body(entry):
    """Whether a step can't do anything without a body, told from its row alone."""
    if _makes_only(entry) or entry["kind"] in _ONLY_USE:
        return False
    return (_operation(entry) in ("cut", "intersect") or entry["kind"] in _PICKS
            or entry["kind"] in ("combine", "sheet_flange"))


def _name(body):
    return str(getattr(body, "name", "") or "")


def _same(a, b):
    return a is b or token(a) == token(b) or a == b


def _named_by(entry):
    """The names of the bodies a row states that it makes."""
    names = {entry.get("body_name")}
    for key in ("step_bodies", "result_bodies"):
        names.update(row["name"] for row in entry.get(key, []))
    return names - {None, ""}


class StartShapes:
    """Follows the bodies of one part along its timeline."""

    def __init__(self, design, ctx, timeline, roll, read_only):
        components = items(getattr(design, "allComponents", None))
        self.component = components[0] if len(components) == 1 else None
        self.ctx, self.timeline, self.roll, self.read_only = ctx, timeline, roll, read_only
        self.given = getattr(design, "given", {})  # steps that another component's part gets
        self.moved = False
        self.rows = []       # the exported rows that can use or make a body, in order
        self.made = set()    # names shown to come from one of those rows
        self.stored = set()  # names whose starting shape is written
        self.notes = []

    def _present(self):
        """The component's bodies at the timeline's current position, or None."""
        try:
            return items(self.component.bRepBodies)
        except (AttributeError, RuntimeError):
            return None

    def _names(self):
        present = self._present()
        return None if present is None else {_name(body) for body in present}

    def _names_at(self, tobj, before):
        self.rolled = True
        names = self._names() if self.roll(tobj, before) else None
        if names is None:
            raise features.Unsupported(
                f"Fusion couldn't show the bodies just {'before' if before else 'after'} "
                f"{tobj.name}, so it isn't known which step makes the body this one works on")
        return names

    def _elsewhere(self, body):
        try:
            owner = getattr(body, "parentComponent", None)
        except RuntimeError:
            return False
        return (owner is not None and owner is not self.component
                and component_key(owner) != component_key(self.component))

    def _made_by(self, row, later, name):
        """Whether `row` makes the body. It isn't there before `row`, and it is before `later`."""
        first, second = (getattr(tobj, "index", None) for tobj in (row.tobj, later))
        if first is not None and second is not None and second == first + 1:
            return True  # nothing stands between the two
        if name in {_name(body) for body in _read(row.entity, "bodies") or []}:
            return True
        return name in self._names_at(row.tobj, False)

    def _unmade(self, name, tobj):
        """Whether no earlier row makes the body that has this name just before `tobj`."""
        if name in self.made or name in self.stored:
            return False
        if any(name in _named_by(row.entry) for row in self.rows):
            if self.rows[0].names and name in self.rows[0].names:
                raise features.Unsupported(
                    f"two bodies of this part have the name {name}, and only one of them is made by "
                    "a step of this part")
            self.made.add(name)
            return False
        later = tobj
        for row in reversed(self.rows):
            if row.names is None:
                row.names = self._names_at(row.tobj, True)
            if name in row.names:
                later = row.tobj
            elif self._made_by(row, later, name):
                self.made.add(name)
                return False
            else:
                return True
        return True

    def _source(self, body):
        """Which feature outside this part's own steps makes the body, for the note."""
        whole = getattr(self.timeline, "timeline", self.timeline)
        try:
            for index in range(whole.count):
                tobj = whole.item(index)
                try:
                    if getattr(tobj, "isGroup", False):
                        continue
                    entity = native(tobj.entity)
                    if not any(_same(body, other) for other in items(getattr(entity, "bodies", None))):
                        continue
                    owner = getattr(entity, "parentComponent", None)
                    if owner is None:
                        return f"{tobj.name} makes it, a step without a component of its own"
                    if component_key(owner) != component_key(self.component):
                        return f"{tobj.name} in {getattr(owner, 'name', 'another component')} makes it"
                except (AttributeError, RuntimeError):
                    continue
        except (AttributeError, RuntimeError):
            pass
        return "it was moved, copied, mirrored, or inserted into this part"

    def _store(self, bodies, tid, name):
        """The shapes at the current position, as the row a base feature gets."""
        for body in bodies:
            if getattr(body, "isSolid", True) is False:
                raise features.Unsupported(f"{_name(body)} is a surface, not a solid")
        entry = features.extract_base(SimpleNamespace(bodies=bodies, parentComponent=self.component),
                                      tid, name, False, self.ctx)
        if entry["kind"] != "base_step":
            raise features.Unsupported("it has no solid")
        for body in entry["step_bodies"]:
            if body["step_text"].count("MANIFOLD_SOLID_BREP(") != 1:
                raise features.Unsupported(f"the STEP file of {body['name']} doesn't hold exactly one solid")
        return entry

    def prepare(self, tobj, entity, tid, name, entry, read_after, changed=None):
        """Called for each row that was read, before it is added to the part's timeline. `changed`
        names the bodies it works on when they are known from what the step did.

        Returns the row to put before it, None when it needs none, or SKIP. Raises Unsupported when
        the part can't be rebuilt from its steps.
        """
        self.moved = False  # whether the marker left the place where the row was read
        kind = entry["kind"]
        if self.component is None or kind in _NO_BODY or entry.get("suppressed"):
            return None
        makers = [row for row in self.rows if row.entry["kind"] not in _ONLY_USE]
        row = SimpleNamespace(tobj=tobj, entity=entity, entry=entry, names=None)
        if self.read_only:
            if not makers and _needs_body(entry):
                raise features.Unsupported(
                    "no earlier step of this part makes the body it works on, and a linked design's "
                    "timeline is never rolled back to read it")
            self.rows.append(row)
            return None
        if read_after and _makes_only(entry):
            self.rows.append(row)  # its own body is already there; nothing to look for
            return None
        self.moved = read_after
        if read_after and not self.roll(tobj, True):
            raise features.Unsupported("Fusion couldn't roll its timeline to just before this feature, "
                                       "so the bodies it works on can't be read")
        self.rolled = False
        present = self._present()
        row.names = None if present is None else {_name(body) for body in present}
        used = ([body for body in present or [] if _name(body) in changed] if changed
                else used_bodies(entity, entry))
        elsewhere = [body for body in used or [] if self._elsewhere(body)]
        if elsewhere:
            used = [body for body in used if not any(body is other for other in elsewhere)]
            names = ", ".join(sorted({_name(body) for body in elsewhere}))
            if not used and kind in _ONLY_USE:
                return SKIP
            home = self.given.get(id(tobj))
            if not used and home is not None and all(component_key(body.parentComponent) == home for body in elsewhere):
                self.notes.append(f"Info: {name}: it works on a body of another component: {names}; "
                                  "the step is exported with that part")
                return SKIP
            if not used or not (kind == "hole" or (_operation(entry) in ("cut", "intersect")
                                                   and kind not in ("combine", "thicken"))):
                raise features.Unsupported("it works on a body of another component: " + names)
            # It cuts each body on its own, so this part's bodies are the same without the others.
            if "targets" in entry:
                entry["targets"] = [_name(body) for body in used]
            self.notes.append(f"Info: {name}: it also cuts bodies of another component ({names}); "
                              "only the cut in this part is exported")
        elif id(tobj) in self.given and self.ctx.body_copies:
            raise features.Unsupported("after a copied body, the model can't state which body a face offset "
                                       "of another component picks")
        if used is None:
            # Every body that is there belongs to the part, so storing one more is harmless. After
            # a step that makes bodies, it isn't known whether this one uses any other.
            chosen = [] if makers else [
                _name(body) for body in present or [] if getattr(body, "isSolid", True)]
        else:
            chosen = []
            for body in used:
                owned = getattr(body, "parentComponent", None) is not None
                if any(_same(body, other) for other in present or []) or (
                        owned and _name(body) in (row.names or ())):
                    chosen.append(_name(body))
                elif owned and not makers:
                    raise features.Unsupported(
                        f"no earlier step of this part makes {_name(body)}, and it can't be found "
                        "among the bodies just before this step")
        wanted = [body for body in dict.fromkeys(chosen) if self._unmade(body, tobj)]
        if self.rolled:
            if not self.roll(tobj, True):
                raise features.Unsupported("Fusion couldn't roll its timeline back to just before this feature")
            present = self._present() or []
        self.rows.append(row)
        if not wanted:
            return None
        bodies = [body for body in present if _name(body) in wanted]
        if sorted(_name(body) for body in bodies) != sorted(wanted):
            raise features.Unsupported("the bodies just before this step can't be told apart by name: "
                                       + ", ".join(sorted(wanted)))
        notes = [f"Info: {name}: no earlier step of this part makes {_name(body)}; its shape just "
                 f"before this step is stored ({self._source(body)})" for body in bodies]
        try:
            start = self._store(bodies, tid + "_start", name + " start")
        except Exception as exc:
            raise features.Unsupported(
                f"no earlier step of this part makes {', '.join(wanted)}, and the shape just before "
                f"this step couldn't be read: {exc}") from exc
        self.stored.update(wanted)
        self.notes += notes
        return start

    def leftovers(self):
        """In a part that starts from stored shapes: its other bodies that no step makes or uses,
        as they are at the end. Without them the part would come out without those bodies."""
        if not self.stored or not self.rows[0].names:
            return []
        named = set().union(self.stored, *(_named_by(row.entry) for row in self.rows))
        found = []
        for body in self._present() or []:
            if _name(body) not in self.rows[0].names or _name(body) in named:
                continue
            try:
                found.append(self._store([body], f"rest{len(found) + 1}", _name(body)))
                self.notes.append(f"Info: {_name(body)}: no step of this part makes or uses it; "
                                  "its finished shape is stored")
            except Exception as exc:
                self.notes.append(f"{_name(body)}: no step of this part makes or uses it: {exc}; left native")
        return found
