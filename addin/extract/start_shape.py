"""Stores the shape of a body that a step works on when no exported step of the part makes it.

A part is written with the steps of its own component. Its bodies can come from somewhere else: a
feature of another component, or a component made from, mirrored from, or copied with its bodies.
SolidCraft then has no body to work on. The body is written as it is just before the first step
that uses it, never as it is at the end: the step would then be applied twice.

A step that can't be exported cuts the part's timeline in the same way: all bodies are stored as
they are just after it, and only the steps after it are exported, on top of those.
"""

import math
import re
from types import SimpleNamespace

from . import features, full_round, places, stray
from .bodies import _properties
from .common import component_key, items, native, token, type_name
from .joints import occurrence_path
from .surfaces import ON_BODIES
from .unread import body_faces

# Returned for a step that only moves or removes bodies of other components.
SKIP = object()

# The steps that another component's part can get: each selects its own edges, or cuts its own bodies.
_SHARED_EDGES = {"FilletFeature", "ChamferFeature"}
_SHARED_PICKS = _SHARED_EDGES | {"DeleteFaceFeature", "ThreadFeature"}  # each part gets its own selections
_SHARED_FACES = {"OffsetFacesFeature"}  # only to the one part whose bodies it changes
_SHARED_MOVES = {"Feature"}             # worked out from each part's own bodies
_SHARED_LOSSES = {"CutPasteBody"}       # worked out from each part's own bodies too
_SHARED_CUTS = {"ExtrudeFeature", "RevolveFeature", "SweepFeature", "HoleFeature"}
_SHARED_COMBINES = {"CombineFeature"}  # divided by combine_across
_SHARED_BODIES = {"MoveFeature"}        # each part gets the move of its own bodies, checked where they stand after it

# Rows that neither use nor make a solid.
_NO_BODY = {"sketch", "sketch_3d", "construction_plane", "empty_base", "base_wire", "base_mesh", "unsupported"}
# Rows that use bodies and never make one. The emitter skips them by name when a body is unknown.
_ONLY_USE = {"move", "remove"}

# Where each kind of row keeps its selections. The first list that isn't empty counts, as it does
# for the readers in features.py.
_FACES = ("inputFaces", "inputEntities", "entities", "faces", "inputCylindricalFaces", "threadedFaces")
_PICKS = {
    "fillet": ("edgeSets",), "chamfer": ("edgeSets",), "shell": ("inputEntities",),
    "offset_faces": _FACES, "move_face": _FACES, "delete_faces": ("deletedFaces", "faces", "inputFaces", "inputEntities"),
    "draft": ("inputFaces",), "scale": ("inputEntities",), "split_face": ("facesToSplit",), "emboss": ("inputFaces",), "sheet_hem": ("edges",),
    "mirror": ("inputEntities",), "rectangular_pattern": ("inputEntities",),
    "circular_pattern": ("inputEntities",), "path_pattern": ("inputEntities",), "move": ("inputEntities",),
    "remove": ("bodies", "entity"), "split": ("splitBodies", "splitBody", "bodies"), "hole": ("participantBodies",),
}


def _only_uses(entry):
    """Whether the row uses bodies and makes none. A move that copies makes one of each."""
    return entry["kind"] in _ONLY_USE and not entry.get("copy")


def _operation(entry):
    return entry.get("operation") or entry.get("parameters", {}).get("operation")


def _makes_only(entry):
    """Whether the row makes its own body and touches no other."""
    return (entry["kind"] in ("base_step", "sheet_face", "sheet_contour")
            or (entry["kind"] == "surface_patch" and not entry.get("body"))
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
    elif kind in ON_BODIES or (kind in ("rectangular_pattern", "circular_pattern")
                               and entry["parameters"].get("faces")):
        names = _named_inputs(entry)
        return [body for body in items(feature.parentComponent.bRepBodies) if _name(body) in names]
    elif kind == "thicken":
        picks = items(feature.inputFaces)
        if _operation(entry) != "new":
            picks = picks + (_read(feature, "participantBodies") or [])
    elif kind == "fillet" and getattr(entry.get("_full_round"), "own", False):
        picks = [face for faces in full_round.picked(feature) for face in faces[1]]
    elif kind in _PICKS:
        picks = next((found for found in (_read(feature, key) for key in _PICKS[kind]) if found), None)
        rule = getattr(feature, "ruleFilletSettings", None) if kind == "fillet" and not picks else None
        if rule is not None:
            sides = _read(rule, "facesOrFeatures") or (_read(rule, "facesOrFeaturesOne") or []) + (
                _read(rule, "facesOrFeaturesTwo") or [])
            picks = [SimpleNamespace(objectType="FilletEdgeSet", edges=sides)] if sides else None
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
    if _makes_only(entry) or _only_uses(entry):
        return False
    return (_operation(entry) in ("cut", "intersect") or entry["kind"] in _PICKS
            or entry["kind"] in ("combine", "sheet_flange", *ON_BODIES))


def _changes_body(entry):
    """Whether a row is a real step on a body, not a finished shape or something without a shape."""
    return not (entry.get("suppressed") or entry["kind"] in _NO_BODY or entry["kind"] in ("base_step", "fixed_change")
                or entry.get("parameters", {}).get("components"))


def _named_sketches(value):
    """The ids of the sketches that a row, or a part of one, works with."""
    if isinstance(value, dict):
        own = {value[key] for key in ("sketch", "path_sketch") if isinstance(value.get(key), str)}
        return own.union(*map(_named_sketches, value.values()))
    return set().union(*map(_named_sketches, value)) if isinstance(value, list) else set()


def _sketch_ids(entry):
    """The ids under which a row offers sketches to later rows."""
    if entry.get("suppressed"):
        return set()
    if entry["kind"] == "base_wire":
        return {sketch["id"] for sketch in entry["sketches"]}
    return {entry["id"]} if entry["kind"] in ("sketch", "sketch_3d") else set()


def _named_inputs(entry):
    """The names of the bodies a row states that it works on."""
    names = []
    for owner in (entry, entry.get("parameters", {})):
        names += owner.get("bodies") or []
        names += [owner.get("body"), owner.get("target")]
        names += owner.get("tools") or []
        if _operation(entry) != "new":
            names += owner.get("targets") or []
    names += [entry.get("_copies")]
    names += entry.get("_owners") or []
    faces = entry.get("source_faces") or []
    copies = {face["body_name"] for face in faces}  # thicken makes these itself
    names += [face["body"] for face in faces]
    names += [name for name in entry.get("surface_bodies") or [] if name not in copies]
    if "_split" in entry:  # a split that states its tool, or that splits several bodies
        names += [body[0] for body in entry["_split"]["bodies"]] + [entry["_split"]["tool"]]
    if entry.get("kind") in ("split", "surface_trim"):
        names.append((entry.get("tool") or {}).get("body"))
    elif entry.get("kind") == "surface_trim":  # an offset surface that trims it
        names.append((entry.get("tool") or {}).get("body"))
    elif entry.get("kind") == "extrude":  # an offset surface that it ends at
        names.append((entry.get("extent") or {}).get("body"))
    return [name for name in dict.fromkeys(names) if name]


def _sheet_edge_bodies(feature):
    """The names of the bodies whose edges a flange or hem stands on; None for one that isn't said."""
    try:
        definitions = items(getattr(getattr(feature, "definition", None), "edgeDefinitions", None))
        edges = [getattr(each, "edge", None) for each in definitions] or items(getattr(feature, "edges", None))
        return {getattr(getattr(edge, "body", None), "name", None) for edge in edges} or {None}
    except (AttributeError, RuntimeError):
        return {None}


def _count(number, what="step"):
    return f"{number} {what}{'' if number == 1 else 's'}"


def _features(rows):
    """How many timeline features the rows come from; one feature can take several rows."""
    return len({row["id"].split("_")[0] for row in rows if not row.get("suppressed")})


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


def _body_measure(body):
    """Plain numbers only: Fusion objects become stale when the marker moves. An unreadable
    measurement never proves a rename. Lengths stay in Fusion's cm for this comparison."""
    try:
        props, box = _properties(body), body.boundingBox
        point = lambda p: (float(p.x), float(p.y), float(p.z))
        values = (float(props.volume), float(props.area), *point(props.centerOfMass),
                  *point(box.minPoint), *point(box.maxPoint))
        counts = (len(items(body.faces)), len(items(body.edges)))
        if values[0] > 0 and values[1] > 0 and all(map(math.isfinite, values)):
            return values, counts
    except Exception:
        pass
    return None


def _same_measure(first, second):
    return (first is not None and second is not None and first[1] == second[1]
            and all(math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
                    for a, b in zip(first[0], second[0])))


def _doubled(timeline):
    """The (row, holder of its body name) of steps that make a new body each and state the same name. Fusion
    gives the body of an earlier step the name of the one that it was joined to later. A name that a step
    works on between the two makers is left alone, because that step meant the first body."""
    made, used = {}, set()
    for row in timeline:
        if row.get("suppressed"):
            continue
        owner = row if "body_name" in row else row.get("parameters", {})
        name = owner.get("body_name")
        for one in _named_inputs(row):
            if len(made.get(one, ())) == 1:
                used.add(one)
        if name and _makes_only(row):
            made.setdefault(name, []).append((row, owner))
    return [one for name, rows in made.items() if len(rows) == 2 and name not in used for one in rows]


def _replace_inputs(entry, names):
    """Change body references alone, never a step, sketch, or newly made body's name."""
    if not names:
        return
    for key in ("body", "target", "bodies", "tools", "targets", "surface_bodies", "_copies", "_owners"):
        value = entry.get(key)
        if isinstance(value, str):
            entry[key] = names.get(value, value)
        elif isinstance(value, list):
            entry[key] = [names.get(name, name) for name in value]
    for key in ("parameters", "tool", "extent"):
        if isinstance(entry.get(key), dict):
            _replace_inputs(entry[key], names)
    for face in entry.get("source_faces", []):
        _replace_inputs(face, names)
    if "_split" in entry:
        split = entry["_split"]
        split["bodies"] = [(names.get(body, body), *rest) for body, *rest in split["bodies"]]
        split["tool"] = names.get(split["tool"], split["tool"])


# How many steps of a part can be fixed changes. Each costs the converter several builds.
MOST_FIXED = 16
# How many seconds the fine meshes of the bodies before those steps may take in all.
BEFORE_SECONDS = 30.0
# What the shapes behind each step may take when a part is read again: seconds, and characters of STEP text.
STEP_SHAPES_SECONDS, STEP_SHAPES_TEXT = 60.0, 40_000_000


def _borrowed_cut(entity):
    """Whether a trial can borrow this operation. An unread value keeps the original refusal."""
    try:
        return int(native(entity).operation) in (1, 2)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


class StartShapes:
    """Follows the bodies of one part along its timeline."""

    def __init__(self, design, ctx, timeline, roll, read_only):
        components = items(getattr(design, "allComponents", None))
        self.component = components[0] if len(components) == 1 else None
        # The component the steps stand in, when the design moved its bodies into this one. Until
        # the move they are its bodies in Fusion, and this part's own all the same.
        self.above = getattr(design, "above", None)
        self.ctx, self.timeline, self.roll, self.read_only = ctx, timeline, roll, read_only
        self.given = getattr(design, "given", {})  # steps that another component's part gets
        self.shared = getattr(design, "shared", {})  # steps that change bodies of several components
        self.key = None if self.component is None or not self.shared else component_key(
            self.component if self.above is None else self.above)
        self.moved = False
        self.rows = []       # the exported rows that can use or make a body, in order
        self.made = set()    # names shown to come from one of those rows
        self.stored = set()  # names whose starting shape is written
        self.lent = set()    # names given to stored tools of other components
        self.notes = []
        self.cut = None      # the last step that can't be exported, when the part is cut behind it
        self.changes = []    # every such step, for the version of the part that keeps the steps before it
        self.fixed = None    # that version's rows, once they are read
        self.step_shapes = []  # the finished bodies after its editable steps, when the part is read again
        self.stopped = None  # (name, reason) of the last such step, also when nothing after it is left
        self.body_reads = {}  # on-demand before/after readings, including failures, by maker id
        self.body_aliases = {}  # a later Fusion name -> the name already given to the exported maker

    def _in_time(self):
        from . import versions
        until = getattr(self.ctx, "until", None)
        return until is None or versions.now() <= until

    def _new_body(self, row, tobj):
        """Read an earlier maker at most once, and only when a later input has no name in the export.
        A step that makes several bodies cannot give its one body_name to any one of them."""
        key = row["id"].split("_")[0]
        if key not in self.body_reads:
            self.body_reads[key] = None
            if not self._in_time() or not self.roll(tobj, True):
                return None
            before = self._names()
            if before is None or not self._in_time() or not self.roll(tobj, False):
                return None
            after = self._present()
            if after is None or not self._in_time():
                return None
            names = [_name(body) for body in after]
            if not all(names) or len(names) != len(set(names)):
                return None
            new = [body for body, name in zip(after, names) if name not in before]
            if len(new) == 1:
                self.body_reads[key] = (_name(new[0]), _body_measure(new[0]))
        return self.body_reads[key]

    def resolve_bodies(self, tobj, entry, timeline):
        """Recover missing maker names on demand. On a rename, exactly one unchanged measured pair
        must fit. All marker moves finish before any exported row is changed."""
        self.body_name_moved = False
        if self.read_only or self.component is None or entry.get("suppressed"):
            return
        known = self.named_bodies(timeline)
        aliases = {name: export for name, export in self.body_aliases.items()
                   if name not in known and export in known}
        _replace_inputs(entry, aliases)
        unknown = set(_named_inputs(entry)) - known
        if not unknown or not self._in_time():
            return
        earlier = {row.entry["id"].split("_")[0]: row.tobj for row in self.rows}
        candidates = []
        for row in timeline[self.cut.row if self.active() else 0:]:
            owner = row if "body_name" in row else row.get("parameters", {})
            key = row["id"].split("_")[0]
            standalone_join = (_operation(row) == "join" and row["kind"] in
                               ("extrude", "revolve", "sweep", "loft") and not _named_inputs(row))
            if (key in earlier and not row.get("suppressed") and "body_name" in owner
                    and not owner["body_name"] and not features.named_bodies([row])
                    and (_makes_only(row) or _operation(row) == "new" or standalone_join)):
                candidates.append((row, owner, earlier[key]))
        doubled = [] if candidates else _doubled(timeline[self.cut.row if self.active() else 0:])
        candidates += [(row, owner, earlier[row["id"].split("_")[0]]) for row, owner in doubled
                       if row["id"].split("_")[0] in earlier]
        if not candidates:
            return
        try:
            marker = self.timeline.markerPosition
        except Exception:
            return
        readings, current = [], {}
        try:
            # The consumer is read just before it, even for a reader that needs its result.
            self.body_name_moved = True
            if not self._in_time() or not self.roll(tobj, True):
                return
            for body in self._present() or []:
                if not self._in_time():
                    return
                name = _name(body)
                if name in unknown:
                    current.setdefault(name, []).append(_body_measure(body))
            for row, owner, maker in candidates:
                if not self._in_time():
                    return
                readings.append((row, owner, self._new_body(row, maker)))
        except Exception:
            return  # keep the existing refusal when Fusion can't prove the name
        finally:
            self.timeline.markerPosition = marker
        if not self._in_time():
            return
        reserved = set().union(known, *(features.named_bodies([row]) for row in timeline))
        pairs = []
        for name in sorted(unknown):
            if not self._in_time():
                return
            exact = [(row, owner, read) for row, owner, read in readings if read and read[0] == name]
            if exact:
                fitting = exact
            elif len(current.get(name, [])) == 1 and all(read for _, _, read in readings):
                fitting = [(row, owner, read) for row, owner, read in readings
                           if _same_measure(read[1], current[name][0])]
            else:
                fitting = []
            pairs.extend((name, row, owner, read[0]) for row, owner, read in fitting)
        for name, row, owner, export in pairs:
            if doubled:  # its own name is the other maker's as well, so it takes the one that the step uses
                export = name
            if (export in reserved or (owner["body_name"] and not doubled)
                    or sum(other == name for other, _, _, _ in pairs) != 1
                    or sum(other is row for _, other, _, _ in pairs) != 1):
                continue
            owner["body_name"] = export
            reserved.add(export)
            self.made.add(name)  # prepare must not store the renamed body as an outside shape
            if name != export:
                self.body_aliases[name] = export
                _replace_inputs(entry, {name: export})

    def standing(self, share):
        """What a note about a step of another component adds."""
        if share is None or self.key == share.owner or share.where in ("", "unnamed"):
            return ""
        return f" (the step stands in component {share.where})"

    def borrowed(self, share, entity, ftype, name=None):
        """What a step of another component is read against when the two components don't stand at
        the same place: this part's component, and the occurrence the step reaches it through. None
        when the step isn't such a one. Its sketch and targets are then stated in this part's own
        frame. An extrude that changes bodies of several components is moved over only when it cuts:
        each part then takes the cut on its own bodies."""
        if (share is None or ftype != "ExtrudeFeature" or self.read_only or self.component is None
                or self.above is not None or self.key == share.owner or self.key not in share.changed):
            return None
        if self.key in share.same_space and not (share.unsure or self.key in share.strayed):
            return None
        cut = _borrowed_cut(entity)
        trial = False
        if cut and (share.unsure or self.key in share.strayed or share.gained or share.blind):
            trial = self.ctx.tries(name, "the cut's bodies or uncaptured placements aren't proven; "
                                   "the placements at this step are tried")
        if (share.unsure and not trial) or (self.key in share.same_space and not trial):
            return None
        if len(share.changed) > 1 and int(native(entity).operation) not in (1, 2):
            return None
        mine = ", ".join(sorted(share.changed[self.key]))
        lead = f"it stands in component {share.where} and changes {mine} of this part"
        if share.gained and not trial:
            raise features.Unsupported(f"{lead}, and it also makes a body in component "
                                       f"{', '.join(sorted(share.gained))}")
        if share.blind and not trial:
            raise features.Unsupported(f"{lead}, and the bodies of component {', '.join(sorted(share.blind))} "
                                       "can't be read, so it isn't known that it changes no other")
        try:
            reached = self._reached(entity, lead)
        except features.Unsupported as why:
            reached = self._trial_reaches(entity, name, str(why))
            if not reached:
                raise
        choices = reached if isinstance(reached, list) else [reached]
        homes = [SimpleNamespace(parentComponent=self.component, home_at=each, timeline_placement=trial)
                 for each in choices]
        homes[0].other_homes = homes[1:]
        return homes[0]

    def _trial_reaches(self, entity, name, why):
        """Readable receiving placements, in Fusion's order, when no single one was proven."""
        if not _borrowed_cut(entity):
            return None
        try:
            placed = places.placed(self.component.parentDesign.rootComponent, self.component)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return None
        if len(placed) < 2 or not self.ctx.tries(name, why):
            return None
        found = []
        for path, _matrix in placed[:8]:
            context = None
            for part in path:
                context = SimpleNamespace(name=part, assemblyContext=context)
            found.append(context)
        return found

    def _reached(self, entity, lead):
        """The occurrence of this part's component that the step works through, when the component is
        placed several times, else None."""
        key = component_key(self.component)
        try:
            root = self.component.parentDesign.rootComponent
            if key == component_key(root):
                return None
            placed = places.placed(root, self.component)
            if len(placed) == 1:
                return None
            contexts = {}
            for body in items(getattr(entity, "participantBodies", None)):
                if component_key(body.parentComponent) != key:
                    continue
                context = getattr(body, "assemblyContext", None)
                contexts[None if context is None else occurrence_path(context)] = context
        except (AttributeError, RuntimeError, ValueError):
            raise features.Unsupported(f"{lead}, and the occurrences of this component can't be read") from None
        if len(contexts) != 1 or None in contexts:
            where = (f"reaches it through {len(contexts)} of its occurrences" if len(contexts) > 1
                     else "Fusion doesn't say through which occurrence the step reaches it")
            raise features.Unsupported(f"{lead}; the component is placed {len(placed)} times and "
                                       + ("the step " if len(contexts) > 1 else "") + where)
        return next(iter(contexts.values()))

    def check_shared(self, share, tobj, ftype, moved=False):
        """Refuse a step that changes several parts' bodies when this part's share of it can't be
        taken out. Returns this part's key, for readers that pick this part's selections."""
        self.share_names = share.changed.get(self.key, set())
        mine = ", ".join(sorted(self.share_names))
        lead = f"it stands in component {share.where} and also changes {mine} of this part"
        if share.unsure and mine and not (moved and self.ctx.trying):
            raise features.Unsupported(f"{lead}, and Fusion didn't show the bodies around each step, "
                                       "so it isn't known which step did it")
        if self.key != share.owner and self.given.get(id(tobj)) != self.key:
            alone = ftype in _SHARED_FACES and set(share.changed) == {self.key}
            if ftype in _SHARED_FACES and not alone:
                raise features.Unsupported(f"{lead}; one face offset that changes bodies of several "
                                           "components can't be split between their parts")
            if not alone and ftype not in (_SHARED_PICKS | _SHARED_MOVES | _SHARED_LOSSES | _SHARED_CUTS
                                           | _SHARED_COMBINES | _SHARED_BODIES):
                raise features.Unsupported(f"{lead}, and this kind of step can't be split")
            if ftype in _SHARED_CUTS and self.key in share.strayed and not moved:
                raise features.Unsupported(f"{lead}, and this component or the one it stands in was "
                                           f"{stray.WHY}")
            if ftype in _SHARED_CUTS and self.key not in share.same_space and not moved:
                others = sorted(name for key, name in share.names.items() if key != self.key)
                also = f"; it changes bodies of {', '.join(others)} too" if others and mine else ""
                raise features.Unsupported(f"{lead}, and the two components don't stand at the same "
                                           f"place, so its sketch can't be carried over{also}")
        return self.key if ftype in _SHARED_PICKS | _SHARED_BODIES else None

    def changed_bodies(self):
        """The part's bodies, at the timeline's position, that the shared step `share` changes."""
        return [body for body in self._present() or [] if _name(body) in self.share_names]

    def takes_cut(self, entry):
        """Whether the step cuts each body on its own, so a part takes the cut on its changed ones."""
        return entry["kind"] == "hole" or (_operation(entry) in ("cut", "intersect")
                                           and entry["kind"] not in ("combine", "thicken"))

    def cut_after(self, tobj, tid, name, reason, row, last=None):
        """Begin again behind a step that can't be exported. Its rows end before index `row`, and `last`
        is the row there, None when the part has no row yet."""
        self.stopped = (name, reason)
        self.cut = SimpleNamespace(tobj=tobj, tid=tid, name=name, reason=reason, row=row,
                                   names=None, start=None, why=None, place=self.ctx.place)
        self.cut.last = last
        self.changes.append(self.cut)
        self.rows, self.made, self.stored, self.notes = [], set(), set(), []
        self.body_aliases = {}

    def _bodies_at_cut(self):
        if self.component is None:
            raise features.Unsupported("the design has more than one component")
        if not self.roll(self.cut.tobj, False):
            raise features.Unsupported("Fusion couldn't roll its timeline to just after it")
        present = self._present()
        if present is None:
            raise features.Unsupported("Fusion couldn't show the bodies just after it")
        names = [_name(body) for body in present]
        if "" in names or len(set(names)) != len(names):
            raise features.Unsupported("the bodies just after it can't be told apart by name")
        return present, names

    def read_cut(self):
        """Read which bodies stand behind the cut, once a later item of the timeline is reached."""
        if self.cut is None or self.cut.names is not None or self.cut.why:
            return
        try:
            self.cut.names = self._bodies_at_cut()[1]
            self.stored = set(self.cut.names)
        except Exception as exc:
            self.cut.why = str(exc) or type(exc).__name__

    def active(self):
        """Whether later steps go on top of the shapes behind the cut."""
        return self.cut is not None and self.cut.names is not None and not self.cut.why

    def named_bodies(self, timeline):
        """The body names known to SolidCraft after these rows."""
        if not self.active():
            return features.named_bodies(timeline)
        stored = {"kind": "base_step", "step_bodies": [{"name": name} for name in self.cut.names]}
        return features.named_bodies([stored] + timeline[self.cut.row:])

    def check_references(self, feature, entry, timeline):
        """Refuse a step behind the cut that repeats or stands on something the cut took away."""
        if not self.active() or entry.get("suppressed"):
            return
        later = [row for row in timeline[self.cut.row:] if not row.get("suppressed")]
        steps = {row["name"] for row in later if row["kind"] not in _NO_BODY}
        repeated = [*(entry.get("features") or []), *(entry.get("parameters", {}).get("features") or [])]
        gone = [name for name in dict.fromkeys(repeated) if name not in steps]
        if gone:
            raise features.Unsupported(f"it repeats {', '.join(gone)}, which is part of the shape stored "
                                       f"after {self.cut.name}, not a step of its own")
        known = set().union(*map(_sketch_ids, timeline))
        if _named_sketches(entry) - known:
            raise features.Unsupported("a sketch it uses couldn't be exported")
        if entry["kind"] in ("sheet_flange", "sheet_hem", "sheet_unfold", "sheet_refold"):
            sheets = {row.get("body_name") for row in later if row["kind"] in ("sheet_face", "sheet_contour")}
            if not _sheet_edge_bodies(feature) <= sheets - {None}:
                raise features.Unsupported("it isn't certain that it stands on sheet metal made after "
                                           f"{self.cut.name}, and a stored shape has no sheet metal rule")

    def check_bodies(self, entry, start, timeline):
        """Refuse a step behind the cut that names a body SolidCraft doesn't have by that name."""
        if not self.active() or entry.get("suppressed"):
            return
        known = self.named_bodies(timeline + ([start] if start else []))
        unknown = [name for name in _named_inputs(entry) if name not in known]
        if unknown:
            self._tell_known(entry, known, timeline)
            raise features.Unsupported(f"it works on {', '.join(unknown)}, and neither the shape stored after "
                                       f"{self.cut.name} nor a step after that has a body of that name")

    def _tell_known(self, entry, known, timeline):
        """Note which bodies the exported steps do name there, and the last steps that make one
        without a name, so the report shows why the step's body wasn't found."""
        listed = ", ".join(sorted(known)[:8]) + (", …" if len(known) > 8 else "")
        silent = [row["name"] for row in timeline[self.cut.row:]
                  if not row.get("suppressed") and _operation(row) == "new"
                  and not features.named_bodies([row])]
        self.ctx.warn(f"Info: {entry['name']}: the bodies known at this step are {listed or 'none'}"
                      + (f"; no name was read for the body of {', '.join(silent[-4:])}" if silent else ""))

    def check_named(self, entry, start, timeline):
        """Refuse a step on a body that no exported step named: SolidCraft couldn't find it."""
        known = self.named_bodies(timeline + ([start] if start else []))
        unknown = [name for name in _named_inputs(entry) if name not in known]
        if unknown:
            raise features.Unsupported(f"no exported step names the body it works on: {', '.join(unknown)}")

    def store_cut(self, timeline):
        """Store the shapes behind the cut, when a step that works on them or makes a body is left."""
        if not self.cut or not any(map(_changes_body, timeline[self.cut.row:])):
            self.cut = None
            return
        if not self.active():
            return
        try:
            present, names = self._bodies_at_cut()
            if set(names) != set(self.cut.names):  # their order can differ
                other = sorted(set(names) ^ set(self.cut.names))
                raise features.Unsupported("Fusion showed other bodies just after it the second time: "
                                           + ", ".join(other[:4]) + (", …" if other[4:] else ""))
            if present:
                self.cut.start = self._store(present, self.cut.tid + "_start", self.cut.name + " start",
                                             ("after", self.cut.place))
        except Exception as exc:
            self.cut.why = str(exc) or type(exc).__name__

    def _bodies_after(self, change):
        """The finished bodies just after a step that can't be exported, in the form of a stored shape."""
        cut, self.cut = self.cut, change
        try:
            present, _ = self._bodies_at_cut()
            return self._store(present, change.tid + "_fixed", change.name, ("after", change.place)) if present else {
                "id": change.tid + "_fixed", "name": change.name, "suppressed": False, "step_bodies": []}
        finally:
            self.cut = cut

    def _bodies_before(self, change, meshes):
        """What Fusion says about the bodies just before a step that can't be exported. The steps up to there
        are compared with it, because the fixed change would hide what is wrong with them."""
        from .bodies import body_numbers
        if not self.roll(change.tobj, True):
            raise features.Unsupported("Fusion couldn't roll its timeline to just before it")
        present = self._present()
        if present is None:
            raise features.Unsupported("Fusion couldn't show the bodies just before it")
        solids = [body for body in present if getattr(body, "isSolid", True)]
        found = {"before": [{"name": _name(body), **body_numbers(body, self.component, meshes)[0]} for body in solids]}
        if self.ctx.tried and solids:  # a step that Fusion doesn't prove is held against the shape itself
            found["before_shapes"] = self._store(solids, change.tid + "_before", change.name,
                                                 ("before", change.place))["step_bodies"]
        return found

    def store_changes(self, timeline):
        """Read the version of the part that keeps the steps before those that can't be exported. Each of
        these is a row there with the finished bodies after it, which the converter turns into a fixed
        change. The part has no such version when no step stands before the last of them."""
        self.fixed = None
        if self.read_only or self.component is None or not self.changes or (self.cut and self.cut.why):
            return
        places = {id(row): at for at, row in enumerate(timeline)}
        ends = [None if change.last is None else places.get(id(change.last)) for change in self.changes]
        if any(change.last is not None and end is None for change, end in zip(self.changes, ends)):
            return  # a row that a later step took away
        ends = [-1 if end is None else end for end in ends]
        if not any(map(_changes_body, (row for row in timeline[:ends[-1] + 1] if row["kind"] != "unsupported"))):
            return
        first = max(0, len(self.changes) - MOST_FIXED)
        from .bodies import MeshVolumes
        rows, begin, joined, left, before, meshes = [], 0, [], [], None, MeshVolumes(seconds=BEFORE_SECONDS)
        try:
            for change, end in list(zip(self.changes, ends))[first:]:
                own = end >= 0 and timeline[end]["kind"] == "unsupported" and timeline[end]["id"] == change.tid
                between = timeline[begin:end + (0 if own else 1)]
                # Behind a step whose bodies can't be read, only what makes no body can be kept.
                rows += [row for row in between if not _changes_body(row)
                         and row["kind"] not in ("unsupported", "base_step")] if joined else between
                left += between if joined else []
                begin = end + 1
                try:
                    before = self._bodies_before(change, meshes) if before is None else before
                except Exception:
                    before = {}  # nothing can show that the steps before it are right
                try:
                    after = self._bodies_after(change)
                except Exception:
                    if change is self.changes[-1]:
                        raise
                    joined.append(change)
                    continue
                if joined:
                    owner = getattr(self.component, "name", "Component")
                    self.ctx.warn(f"Info: {owner}/{change.name}: its fixed change also has "
                                  f"{', '.join(each.name for each in joined)} and the "
                                  "steps between them, because Fusion doesn't give the bodies there")
                    after["with"] = [each.tid for each in joined] + [row["id"] for row in left if _changes_body(row)]
                    joined, left = [], []
                reason = change.reason
                if self.ctx.without:
                    reason = self.ctx.without.explain(change.tid, reason)
                rows.append({**after, **before, "kind": "fixed_change", "reason": reason})
                before = None
        except Exception as exc:
            owner = getattr(self.component, "name", "Component")
            self.ctx.warn(f"Info: {owner}/{change.name}: the steps before it couldn't be kept: "
                          f"{str(exc) or type(exc).__name__}")
            return
        rows += timeline[begin:]
        if first:  # only the last ones are fixed changes; the part begins behind the one before them
            before = self.changes[first - 1]
            at = next(at for at, row in enumerate(rows) if row is timeline[ends[first - 1]]) if ends[first - 1] >= 0 else -1
            try:
                start = {**self._bodies_after(before), "id": before.tid + "_start", "kind": "base_step",
                         "name": before.name + " start"}
            except Exception:
                return
            sketches = [row for row in rows[:at + 1] if _sketch_ids(row)]
            rows = sketches + ([start] if start["step_bodies"] else []) + rows[at + 1:]
        if any(row["kind"] == "unsupported" and not row.get("suppressed") for row in rows):
            return
        self.fixed = rows
        if self.ctx.without:
            self.step_shapes = self._shapes_of_steps(rows)

    def _shapes_of_steps(self, rows):
        """The finished bodies just after each step that stays editable, for a part in which SolidCraft
        refused a step already. When it refuses one more, the converter can make a fixed change of it without
        asking Fusion again. Steps that are often refused come first, each with the one before it."""
        from .versions import OFTEN_REFUSED, now
        steps = {}
        for row in rows:
            found = re.match(r"(t\d+)(?:_|$)", str(row.get("id", "")))
            if (found and found[1] in self.ctx.step_places and _changes_body(row) and not row.get("suppressed")
                    and row["kind"] not in ("fixed_change", "base_step")):
                steps.setdefault(found[1], []).append(row)
        order = list(steps)
        wanted = [tid for at, tid in enumerate(order)
                  if any(row["kind"] in OFTEN_REFUSED for step in order[at:at + 2] for row in steps[step])]
        until, room, shapes = now() + STEP_SHAPES_SECONDS, STEP_SHAPES_TEXT, {}
        for tid in [*wanted, *(tid for tid in order if tid not in wanted)]:
            if now() > until or room <= 0:
                break
            place = self.ctx.step_places[tid]
            try:
                shapes[tid] = self._bodies_after(SimpleNamespace(
                    tobj=self.timeline.item(place), tid=tid, name=steps[tid][0]["name"], place=place))
            except Exception:
                continue  # the step can still be right, or be read without in another round
            room -= sum(len(body["step_text"]) for body in shapes[tid]["step_bodies"])
        return [{**shapes[tid], "kind": "base_step"} for tid in order if tid in shapes]

    def after_cut(self, timeline):
        """The rows of the part from the cut on, with the earlier sketches they use, or None when
        the part has to stay its finished shape."""
        if self.cut is None:
            return None
        owner = getattr(self.component, "name", "Component")
        if self.cut.why:
            self.ctx.warn(f"Info: {owner}/{self.cut.name}: the steps after it couldn't be kept: {self.cut.why}")
            return None
        before, later = timeline[:self.cut.row], timeline[self.cut.row:]
        used = _named_sketches(later)
        kept = [row for row in before if _sketch_ids(row) & used]
        start = [self.cut.start] if self.cut.start else []
        ids = {row["id"] for row in kept}
        gone = _features([row for row in before if row["id"] not in ids])
        outcome = (("is" if gone == 1 else "are") + " kept as stored geometry" if start
                   else ("leaves" if gone == 1 else "leave") + " no body and " + ("is" if gone == 1 else "are")
                   + " left out")
        after = _features(later)
        self.ctx.warn(f"{owner}/{self.cut.name}: {self.cut.reason}; {_count(gone)} up to and including this one "
                      f"{outcome}, and the {_count(after)} after it {'stays' if after == 1 else 'stay'} editable")
        return kept + start + later

    def _present(self):
        """The component's bodies at the timeline's current position, or None."""
        try:
            found = items(self.component.bRepBodies)
            return found if self.above is None else found + items(self.above.bRepBodies)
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
        if owner is None or owner is self.component or owner is self.above:
            return False
        own = [self.component] if self.above is None else [self.component, self.above]
        return component_key(owner) not in [component_key(component) for component in own]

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

    def _store(self, bodies, tid, name, where, component=None):
        """The shapes at the current position, as the row a base feature gets. `where` names that
        position: a shape that another reading of the part wrote there isn't written again.
        `component` holds the bodies when it isn't this part's own."""
        for body in bodies:
            if getattr(body, "isSolid", True) is False:
                raise features.Unsupported(f"{_name(body)} is a surface, not a solid")
        if component is not None:  # its bodies can have the names of this part's
            where = (*where, component_key(component))
        known = {} if where[1] is None else self.ctx.shapes  # without a place, nothing can be shared
        missing = [body for body in bodies if (*where, _name(body)) not in known]
        written = {}
        if missing:
            entry = features.extract_base(SimpleNamespace(bodies=missing, parentComponent=component or self.component),
                                          tid, name, False, self.ctx)
            if entry["kind"] != "base_step":
                raise features.Unsupported("it has no solid")
            self.ctx.step_files += len(entry["step_bodies"])
            for body in entry["step_bodies"]:
                if body["step_text"].count("MANIFOLD_SOLID_BREP(") != 1:
                    raise features.Unsupported(f"the STEP file of {body['name']} doesn't hold exactly one solid")
                written[body["name"]] = known[(*where, body["name"])] = body
        return {"id": tid, "name": name, "kind": "base_step", "suppressed": False,
                "step_bodies": [dict(written.get(_name(body)) or known[(*where, _name(body))]) for body in bodies]}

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
        makers = [row for row in self.rows if not _only_uses(row.entry)]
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
        share = self.shared.get(id(tobj))
        theirs = share is not None and all(component_key(body.parentComponent) in share.changed
                                           for body in elsewhere)
        if elsewhere:
            used = [body for body in used if not any(body is other for other in elsewhere)]
            names = ", ".join(sorted({_name(body) for body in elsewhere}))
            if not used and share is not None and self.key in share.changed:
                # Its own list names only bodies of other parts, but this part's changed at the step too.
                mine = ", ".join(sorted(share.changed[self.key]))
                reason = (f"it stands in component {share.where} and also changes {mine} of this "
                          "part, but Fusion doesn't list that body among the ones it works on")
                # Bodies that move together get one placement. Whether that holds here, the rebuilt part shows.
                if (kind != "move" or entry.get("copy") or not theirs
                        or not self.ctx.tries(name, reason)):
                    raise features.Unsupported(reason)
                used = [body for body in present or [] if _name(body) in share.changed[self.key]]
                entry["bodies"] = [_name(body) for body in used]
                # Its matrix isn't stated in this part's space. Where the faces end up shows in which one it is.
                lead = "Move/Copy: it stands in another component"
                entry["_lost_move"] = (lead, body_faces(used, lead),
                                       features._move_spaces(None, entity, self.ctx, self.component), self.component)
            if not used and _only_uses(entry):
                return SKIP
            home = self.given.get(id(tobj))
            if not used and home is not None and all(component_key(body.parentComponent) == home for body in elsewhere):
                self.notes.append(f"Info: {name}: it works on a body of another component: {names}; "
                                  "the step is exported with that part")
                return SKIP
            if not used and theirs and self.key not in share.changed:
                self.notes.append(f"Info: {name}: it works on a body of another component: {names}; "
                                  "the step is exported with that part")
                return SKIP
            edges = theirs and (kind in ("fillet", "chamfer", "delete_faces")
                                or type_name(entity) == "ThreadFeature")
            cuts = self.takes_cut(entry)
            moves = theirs and kind == "move" and not entry.get("copy")
            if not used or not (edges or cuts or moves):
                if kind == "offset_faces":
                    owners = ", ".join(sorted({str(getattr(body.parentComponent, "name", "unnamed"))
                                               for body in elsewhere}))
                    why = ("one face offset that changes bodies of several components can't be split "
                           "between their parts" if share is not None and len(share.changed) > 1 else
                           "Fusion showed no body of that component change at this step, so it isn't known "
                           "that the step can be given to that part")
                    raise features.Unsupported(f"it works on a body of another component: {names}; it offsets "
                                               f"faces of component {owners}, and {why}")
                raise features.Unsupported("it works on a body of another component: " + names)
            # It works on each body on its own, so this part's bodies are the same without the others.
            if "targets" in entry:
                entry["targets"] = [_name(body) for body in used]
            if moves:
                self.notes.append(f"Info: {name}: it also moves bodies of another component ({names}); only the move "
                                  "of the bodies of this part is exported")
            else:
                what = "faces" if kind == "delete_faces" else "edges" if edges else "cut"
                self.notes.append(f"Info: {name}: it also {'changes' if edges else 'cuts'} bodies of another "
                                  f"component ({names}); only the {what} in this part "
                                  f"{'are' if edges else 'is'} exported")
        elif id(tobj) in self.given and self.ctx.body_copies:
            raise features.Unsupported("after a copied body, the model can't state which body a face offset "
                                       "of another component picks")
        if share is not None:
            unnamed = share.changed.get(self.key, set()) - {_name(body) for body in used or []}
            if unnamed:
                raise features.Unsupported(
                    f"it changes {', '.join(sorted(unnamed))} of this part without selecting anything "
                    "there, so it can't be split between the parts")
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
            start = self._store(bodies, tid + "_start", name + " start", ("before", self.ctx.place))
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
        if not (self.stored or self.cut) or not self.rows or not self.rows[0].names:
            return []
        named = set().union(self.stored, *(_named_by(row.entry) for row in self.rows))
        found = []
        for number, body in enumerate(self._present() or []):  # two of them can have one name
            if _name(body) not in self.rows[0].names or _name(body) in named:
                continue
            try:
                found.append(self._store([body], f"rest{len(found) + 1}", _name(body), ("end", number)))
                self.notes.append(f"Info: {_name(body)}: no step of this part makes or uses it; "
                                  "its finished shape is stored")
            except Exception as exc:
                self.notes.append(f"{_name(body)}: no step of this part makes or uses it: {exc}; the body is left out")
        return found
