"""Reads a linked component's steps in its own design, which is opened for that.

Seen from inside an assembly, a linked design can't be rolled, so some of its features can't be
read. Opened as a document of its own it reads like any other design.
"""

import sys

from . import on_screen, progress, versions
from .bodies import _properties
from .common import component_key, is_direct, items, timeline_of
from .features import named_bodies
from .runner import (LINKED_CHECK, LINKED_MODIFIED, LINKED_UNDO, LINKED_UNRESTORED, RECOMPUTED, UNRESTORED,
                     _same_bodies, changed_bodies, design_bodies, extract_preserving_design, let_go)


class Unusable(Exception):
    """Why a linked design can't give a part its steps."""


class References:
    """The document references seen on the assembly's occurrences."""

    def __init__(self, assembly=None):
        self.assembly = assembly  # its document lists the references of every depth
        self.by_file, self.by_component, self.errors = {}, {}, {}

    def note(self, occurrence, component):
        key = component_key(component)
        try:
            if not getattr(occurrence, 'isReferencedComponent', False):
                return
            reference = occurrence.documentReference
            self.by_component[key] = reference
            self.by_file[str(reference.dataFile.id)] = reference
        except Exception as exc:
            self.errors[key] = str(exc)

    def find(self, component):
        key = component_key(component)
        kind, value = key[0]
        reference = (self.by_file.get(value) if kind == 'file' else None) or self.by_component.get(key)
        if reference is None and kind == 'file':
            # Fusion gives no reference on an occurrence inside another linked design.
            reference = self._listed(component, key, value)
        if reference is None:
            why = self.errors.get(key)
            raise Unusable("Fusion gives no reference to the linked design" + (f": {why}" if why else ""))
        return reference

    def _listed(self, component, key, file_id):
        try:
            every = items(self.assembly.allDocumentReferences)
        except Exception as exc:
            self.errors[key] = str(exc)
            return None
        found = {}  # version -> reference
        for reference in every:
            try:
                if str(reference.dataFile.id) == file_id:
                    found[int(reference.version)] = reference
            except Exception as exc:
                self.errors[key] = str(exc)
        if len(found) > 1:
            try:
                return found[int(component.parentDesign.parentDocument.dataFile.versionNumber)]
            except Exception:
                raise Unusable("the assembly uses more than one version of it, and Fusion doesn't say "
                               "which one this part comes from") from None
        return next(iter(found.values()), None)


def shape(component):
    """Volume, area, and center of mass of each body, to tell whether two components are the same."""
    found = []
    for body in items(getattr(component, 'bRepBodies', None)):
        try:
            props = _properties(body)
            center = props.centerOfMass
            found.append((float(props.volume), float(props.area),
                          (float(center.x), float(center.y), float(center.z))))
        except Exception as exc:
            if getattr(body, 'isSolid', True):
                raise Unusable(f"its bodies can't be measured: {exc}") from None
            found.append((0.0, 0.0, (0.0, 0.0, 0.0)))  # a surface body without mass properties
    return found


def same_shape(wanted, found):
    """Whether both lists hold the same bodies, in any order."""
    left = list(found)
    for body in wanted:
        match = next((i for i, other in enumerate(left) if _same_bodies([body], [other])), None)
        if match is None:
            return False
        del left[match]
    return not left


def identity(component):
    """What a part in the assembly is found by in its own design, read while the assembly is open:
    its id, and its bodies as they were on screen before the export."""
    try:
        stable = str(component.id)
    except Exception as exc:
        raise Unusable(f"the component has no stable id: {exc}") from None
    return stable, on_screen.shape_of(component, shape(component))


def body_names(component):
    return [str(getattr(body, 'name', 'a body')) for body in items(getattr(component, 'bRepBodies', None))]


def _named(row, names, measured):
    """Bodies as runner.changed_bodies() takes them."""
    return [(row['name'], name, one) for name, one in zip(names, measured)]


def _bodies(component):
    """(name, mass properties, box) of each body, in the component's own space."""
    found = []
    for body, measured in zip(items(getattr(component, 'bRepBodies', None)), shape(component)):
        try:
            box = body.boundingBox
            box = tuple(float(v) for p in (box.minPoint, box.maxPoint) for v in (p.x, p.y, p.z))
        except (AttributeError, RuntimeError):
            box = None
        found.append((str(getattr(body, 'name', '') or ''), measured, box))
    return found


def _same_body(mine, other):
    boxes = mine[2], other[2]
    return _same_bodies([mine[1]], [other[1]]) and (boxes[0] == boxes[1] or (
        None not in boxes and all(abs(a - b) <= 1e-4 for a, b in zip(*boxes))))


def _pick(mine, there):
    """Which body of `there` each body of `mine` is, as a list of positions, or None when one of them
    isn't there or can't be told from another. A body keeps its name where it can."""
    picked = [None] * len(mine)
    for named in (True, False):
        for i, body in enumerate(mine):
            if picked[i] is None:
                found = [j for j, other in enumerate(there) if j not in picked and _same_body(body, other)
                         and (other[0] == body[0] or not named)]
                if len(found) == 1:
                    picked[i] = found[0]
    return None if None in picked else picked


class Taken:
    """The steps a component takes from the component above it, and what makes their bodies its own."""

    def __init__(self, above, entries, mine, there, picked):
        self.above, self.entries = above, entries
        self.removed = [body[0] for j, body in enumerate(there) if j not in picked]
        self.renamed = {there[j][0]: body[0] for body, j in zip(mine, picked) if there[j][0] != body[0]}

    def finish(self, part):
        """Remove the bodies of other components from the part's steps and give its own bodies their
        names. Returns why that can't be done."""
        versions.set_fixed(part, [each for each in versions.with_fixed(part) if not self.finish(each)])
        steps = part['timeline']
        if all(str(row.get('id', '')).startswith('stored') for row in steps):
            return None  # its finished shape, which holds only its own bodies
        unnamed = sorted({*self.removed, *self.renamed} - named_bodies(steps))
        if unnamed:
            return (f"no exported step of {self.above.name} names the body {', '.join(unnamed)}, so "
                    "it can't be removed or renamed")
        if self.removed:
            steps.append(dict(id='moved_remove', name='Bodies of other components', kind='remove',
                              suppressed=False, bodies=self.removed))
        for number, (old, new) in enumerate(self.renamed.items(), 1):
            steps.append(dict(id=f'moved_name{number}', name=f'Name {new}', kind='rename_body',
                              suppressed=False, body=old, body_name=new))
        return None


def _at(timeline, position, component, read, key):
    """_bodies() of the component with the marker at `position`. `read` keeps what was read, so
    the timeline goes to each position once for all the components that ask. The caller puts the
    marker back."""
    if (key, position) not in read:
        timeline.markerPosition = position
        read[key, position] = _bodies(component)
    return read[key, position]


def _others(components, component):
    """The other components of the component's design."""
    own, found = component_key(component), {}
    for other in items(components):
        try:
            key = component_key(other)
        except (AttributeError, RuntimeError):
            continue  # refused by name where it is placed
        if key[0] == own[0] and key != own:
            found[key] = other
    return found


def _same_size(mine, other):
    """Whether two bodies have the same volume and area, wherever they stand."""
    return mine[0] > 0 and _same_bodies([(*mine[:2], (0, 0, 0))], [(*other[:2], (0, 0, 0))])


def _consumed(steps):
    """The names of the bodies that the steps themselves take away."""
    names = set()
    for row in steps:
        if not row.get('suppressed'):
            kind = row.get('kind')
            if kind == 'combine' and not row['keep_tools']:
                names |= set(row['tools'])
            elif kind in ('remove', 'surface_stitch'):
                names |= set(row['bodies'])
            elif kind == 'split':
                names.add(row['body'])
    return names


def moved_out(components, steps, component, owned, timeline=None, read=None):
    """The bodies that the component's steps make and that now stand in another component of the
    design, as (the names of those that are certain, the names of those that may be). Fusion has no
    step for such a move, so the bodies are looked for.

    A body may be one of them when the component no longer has its name. It is certain when another
    component holds it: the same shape in the same place, or the same name, volume, and area. With
    only the volume and area alike, it isn't. It is compared with what stands there now and just
    before that component's own first step, which can change it. Without a `timeline` nothing is
    rolled, and only the names tell.
    """
    others = _others(components, component)
    if not any(items(getattr(other, 'bRepBodies', None)) or owned.get(key) for key, other in others.items()):
        return [], []
    kept = {str(body.name) for body in items(getattr(component, 'bRepBodies', None))}
    if timeline is None:
        held = {str(body.name) for other in others.values() for body in items(getattr(other, 'bRepBodies', None))}
        return sorted((named_bodies(steps) - kept - _consumed(steps)) & held), []
    key = component_key(component)
    entries = owned.get(key, [])
    marker = timeline.markerPosition
    place = {id(timeline.item(i)): i for i in range(marker)}
    read = {} if read is None else read
    certain, alike = set(), set()
    try:
        held = []
        for other_key, other in others.items():
            first = next((place[id(entry)] for entry in owned.get(other_key, []) if id(entry) in place), None)
            for position in (marker, first):
                if position is None:
                    continue
                try:
                    held += _at(timeline, position, other, read, other_key)
                except (AttributeError, RuntimeError, Unusable):
                    pass  # not there yet at that position, or its bodies can't be measured
        if held:
            for entry in reversed(entries):
                for body in _at(timeline, place[id(entry)] + 1, component, read, key):
                    if body[0] in kept:
                        continue
                    sized = [there for there in held if _same_size(body[1], there[1])]
                    if any(there[0] == body[0] for there in sized) or any(_same_body(body, there) for there in held):
                        certain.add(body[0])
                    elif sized:
                        alike.add(body[0])
    finally:
        timeline.markerPosition = marker
    consumed = _consumed(steps)
    return sorted(certain - consumed), sorted(alike - certain - consumed)


def made_above(design, timeline, owned, component, read=None):
    """The steps that made `component`'s bodies in the component above it, before the design moved
    them into it (Create Components from Bodies), as a Taken. None when the steps aren't there to
    find.

    Where the component stands doesn't matter: its bodies are compared in its own space, so the
    steps make them there, and its placement moves them with everything else in it. The component
    above can keep bodies of its own; the component's bodies must be gone from it.
    """
    key = component_key(component)
    above = [parent for parent in items(design.allComponents)
             for occurrence in items(getattr(parent, 'occurrences', None))
             if component_key(occurrence.component) == key]
    if len(above) != 1 or component_key(above[0])[0] != key[0]:
        return None
    parent = above[0]
    above_key = component_key(parent)
    entries = owned.get(above_key, [])
    if not entries:
        return None
    # A component that keeps something of its own need not have made these bodies at all.
    kept = {str(body.name) for body in items(getattr(parent, 'bRepBodies', None))}
    keeps = bool(kept or items(getattr(parent, 'meshBodies', None)))
    mine = _bodies(component)
    names = [body[0] for body in mine]
    if not mine or len(set(names)) != len(names):
        return None
    marker = timeline.markerPosition
    place = {id(timeline.item(i)): i for i in range(marker)}
    found, seen, elsewhere = None, False, False
    read = {} if read is None else read
    try:
        for last in range(len(entries), 0, -1):  # the latest step after which they were all above
            there = _at(timeline, place[id(entries[last - 1])] + 1, parent, read, above_key)
            if not there:
                continue
            seen = True
            picked = _pick(mine, there)
            apart = [body[0] for body in there]
            if picked is not None and all(apart) and len(set(apart)) == len(apart):
                if any(apart[j] in kept for j in picked):
                    return None  # it still has them, so these are copies
                found = Taken(parent, entries[:last], mine, there, picked)
                break
            elsewhere = elsewhere or all(any(
                _same_bodies([(*body[1][:2], (0, 0, 0))], [(*other[1][:2], (0, 0, 0))])
                and not _same_body(body, other) for other in there) for body in mine)
    finally:
        timeline.markerPosition = marker
    if not seen or (found is None and keeps):
        return None
    name = str(parent.name)
    if found is None:
        if elsewhere:
            raise Unusable(f"the steps of {name} make bodies of this size, but not where "
                           f"{component.name} holds them, so they were moved on their own since")
        raise Unusable(f"the steps of {name} that made its bodies don't make exactly these bodies")
    if set(found.renamed) & set(found.renamed.values()):
        raise Unusable(f"the bodies that the steps of {name} made have swapped names since")
    return found


def steps_above(design, timeline, owned, given, component, read=None):
    """made_above() for a component that has no step of its own. A face offset of the component above
    that moved faces of these bodies is no such step: it is among the steps taken from there. None
    also when the component has steps and can't take the others."""
    key = component_key(component)
    own = owned.get(key, [])
    if any(given.get(id(entry)) != key for entry in own):
        return None
    try:
        taken = made_above(design, timeline, owned, component, read)
    except Unusable:
        if own:
            return None
        raise
    if taken and any(all(entry is not other for other in taken.entries) for entry in own):
        return None  # a face offset after the move would be lost
    return taken


def _design_of(document):
    product = document.products.itemByProductType('DesignProductType')
    try:
        import adsk.fusion  # type: ignore
        product = adsk.fusion.Design.cast(product)
    except ImportError:
        pass
    if product is None:
        raise Unusable("it holds no Fusion design")
    return product


def _version(data_file):
    try:
        return int(data_file.versionNumber)
    except Exception as exc:
        raise Unusable(f"its version can't be checked: {exc}") from None


def _file_of_version(data_file, wanted):
    """The DataFile of the version the assembly uses; the reference may hand out the latest one."""
    if _version(data_file) == wanted:
        return data_file
    for other in items(getattr(data_file, 'versions', None)):
        if _version(other) == wanted:
            return other
    raise Unusable(f"the assembly uses version {wanted}, and Fusion only offers version {_version(data_file)}")


def _activate(app, document):
    try:
        document.activate()
        return app.activeDocument == document
    except RuntimeError:
        return False


def _close(document, warnings, name):
    """Whether it closed."""
    try:
        if document.close(False) is not False:
            return True
    except RuntimeError:
        pass
    warnings.append(f"Info: linked design {name} was opened for the export and could not be closed; "
                    "close it without saving")
    return False


def _file_key(document):
    """(file id, version) of a document, or None when it has no file, as an unsaved one."""
    try:
        return str(document.dataFile.id), int(document.dataFile.versionNumber)
    except Exception:
        return None


def _modified_document(document):
    try:
        return bool(document.isModified)
    except (AttributeError, RuntimeError):
        return True  # closing it could lose something


def _open(app, reference, warnings, loaded):
    """The version the assembly uses, made active, as (document, theirs, preloaded).

    `theirs`: the user has it open. `preloaded`: it was loaded before the export read any linked
    design, so it is not closed afterwards.
    """
    try:
        wanted = int(reference.version)
        data_file = reference.dataFile
        file_id = str(data_file.id)
        before = items(app.documents)
    except Exception as exc:
        raise Unusable(f"Fusion can't say which design and version it is: {exc}") from None

    def of_this_file(document):
        return _file_key(document) == (file_id, wanted)

    document = next((d for d in before if of_this_file(d)), None)
    # Fusion also lists documents it only loaded for an assembly; the user's own ones are visible.
    theirs = document is not None and getattr(document, 'isVisible', True) is not False
    preloaded = (file_id, wanted) in loaded

    def may_close(document):
        if theirs:
            return False
        return _file_key(document) not in loaded or not _modified_document(document)

    visible = False
    while True:
        if document is None:
            try:
                document = app.documents.open(_file_of_version(data_file, wanted), visible)
            except Unusable:
                raise
            except Exception as exc:
                raise Unusable(f"Fusion couldn't open it: {exc}") from None
            if document is None:
                raise Unusable("Fusion couldn't open it")
        if not of_this_file(document):
            if not theirs and _file_key(document) not in loaded:
                _close(document, warnings, str(getattr(document, 'name', 'unnamed')))
            raise Unusable(f"Fusion opened something else than version {wanted} of it")
        if _activate(app, document):
            return document, theirs, preloaded
        closable = may_close(document)
        if closable:
            _close(document, warnings, str(getattr(document, 'name', 'unnamed')))
        if visible or not closable:
            raise Unusable("Fusion couldn't make it the active document")
        document, visible = None, True  # an invisible document may refuse to become active


def _read_parts(app, design, wanted, reader):
    """Each part of `wanted` as read in the opened `design`, or why it isn't."""
    results, taken = {}, {}
    if is_direct(design):  # no timeline, so no steps to gain
        return dict(warnings=[], results={row['did']: ('kept', None) for row in wanted},
                    said=None, taken=taken)
    home = component_key(design.rootComponent)[0]
    components = items(design.allComponents)
    read, said = reader(design)
    for row in wanted:
        progress.current().part()
        did = row['did']
        try:
            matches = [c for c in components
                       if str(getattr(c, 'id', None)) == row['id'] and component_key(c)[0] == home]
            if len(matches) != 1:
                raise Unusable("it has no component with the same id" if not matches
                               else "several of its components have the same id")
            there = shape(matches[0])
            if not same_shape(row['shape'], there):
                how = changed_bodies(_named(row, row['bodies'], row['shape']),
                                     _named(row, body_names(matches[0]), there))
                raise Unusable("its bodies differ from those of the linked component" + (f": {how}" if how else ""))
            part, above = read(matches[0])
            if all(step.get('kind') == 'base_mesh' for step in part['timeline']):  # a mesh is no step
                raise Unusable("no step of its timeline makes this part")
            results[did] = ('part', part)
            if above is not None:
                taken[did] = str(getattr(above, 'id', None))
        except Unusable as why:
            results[did] = ('kept', str(why))
        except Exception as exc:
            results[did] = ('kept', f"reading it failed: {exc}")
    finish = getattr(read, 'finish', None)
    if finish is not None:  # what waits until all parts are read
        finish()
    return dict(warnings=[], results=results, said=said, taken=taken)


def _marker(design):
    try:
        timeline = timeline_of(design)
        return timeline.markerPosition, timeline.count
    except (AttributeError, RuntimeError):
        return None


def _read_design(app, reference, wanted, reader, warnings, loaded, rolled):
    """Open one linked design, read its parts, and close it again if the export opened it.

    `loaded` says, for each file loaded before, whether it had unsaved changes then. A design whose
    timeline was moved and that stays loaded is noted in `rolled`, by name, as (couldn't be left as
    it was, had unsaved changes before).
    """
    document, theirs, preloaded = _open(app, reference, warnings, loaded)
    moved = left = False
    name = str(getattr(document, 'name', 'unnamed'))
    had_changes = loaded.get(_file_key(document), False)
    try:
        design = _design_of(document)
        if is_direct(design):
            return _read_parts(app, design, wanted, reader)
        home = component_key(design.rootComponent)[0]

        def own_bodies():
            return design_bodies(design, lambda component: component_key(component)[0] == home)
        before = own_bodies()
        marker = _marker(design)
        model = failure = None
        moved = left = True
        try:
            model = extract_preserving_design(app, design, lambda a, d: _read_parts(a, d, wanted, reader),
                                              first=False)
        except (Exception, progress.Canceled) as exc:
            failure = exc
        changed = changed_bodies(before, own_bodies())
        notes = model['warnings'] if model else []
        left = bool(changed or marker is None or _marker(design) != marker or getattr(failure, 'moved', None)
                    or getattr(failure, 'marker_note', None) or (model or {}).get('error')
                    or any(note.startswith(UNRESTORED) for note in notes))
        if changed:
            # Steps read from a recomputed design may not give the shape that the assembly shows.
            closing = ("It was closed without saving." if not theirs and not preloaded else
                       "It had unsaved changes before the export. Check it yourself and use Undo in Fusion."
                       if had_changes else "Choose \"Don't save\" when Fusion asks about it.")
            warnings.append(f"{RECOMPUTED} the linked design {name} while it was read: {changed}. "
                            f"Its parts are not taken from it. {closing}")
            if not isinstance(failure, progress.Canceled):
                raise Unusable("Fusion recomputed it while it was read")
        if isinstance(failure, progress.Canceled):
            failure.notes.clear()  # they are about this design, and `warnings` says what matters
            raise failure
        if failure is not None:
            if theirs:
                warnings.append(f"Linked design {name}: {failure}")
            raise Unusable(f"reading it failed: {failure}")
        # A design that is closed without saving keeps nothing of what reading it did.
        if theirs:
            for note in model['warnings']:
                if note.startswith(UNRESTORED):
                    warnings.append(f"{note} (linked design {name})")
        if model.get('error'):
            if theirs:
                warnings.append(f"Linked design {name}: {model['error']}")
            raise Unusable("reading it changed the design")
        return model
    except Unusable:
        raise
    except Exception as exc:
        raise Unusable(f"reading it failed: {exc}") from None
    finally:
        closed = False
        if not theirs and not preloaded:
            design = failure = None
            let_go(sys.exc_info()[1])
            closed = _close(document, warnings, name)
        if moved and not closed:
            before_it = rolled.get(name, (False, False))
            rolled[name] = before_it[0] or left, before_it[1] or had_changes


def _save_notes(rolled):
    """What to do when Fusion asks to save the linked designs in `rolled`. Discarding is only
    advised for those that had no unsaved changes before the export."""
    named = {}
    for name, state in rolled.items():
        named.setdefault(state, []).append(name)
    notes = [text.format(", ".join(named[state])) for state, text in (
        ((False, False), LINKED_MODIFIED), ((True, False), LINKED_UNRESTORED)) if state in named]
    changed = named.get((False, True), []) + named.get((True, True), [])
    if changed:
        undo = LINKED_UNDO.format(", ".join(named[True, True])) if (True, True) in named else ""
        notes.append(LINKED_CHECK.format(", ".join(changed)) + undo)
    return notes


def read_linked(app, rows, reader, warnings):
    """Read `rows` (parts of linked components) from their own designs, each opened once.

    `reader(design)` returns a function that reads one component's part, and what collecting the
    design's timeline said. Returns the results by document key, and what was said for each design
    of which every part was read, and the parts whose steps come from the component above them, as
    (file id, id of that component, document key). A design that can't be used is named in one
    warning. The assembly is the active document again afterwards.
    """
    results, said, designs, taken = {}, [], {}, []
    closed = {}  # (design name, why) -> its rows

    def unusable(row, name, why):
        closed.setdefault((name, str(why)), []).append(row)
        results[row['did']] = ('closed', None)

    for row in rows:
        try:
            if 'why' in row:
                raise Unusable(row['why'])
            try:
                key = (str(row['reference'].dataFile.id), int(row['reference'].version))
            except Exception as exc:
                raise Unusable(f"Fusion can't say which design and version it is: {exc}") from None
            designs.setdefault(key, []).append(row)
        except Unusable as why:
            unusable(row, row['design'], why)
    assembly = app.activeDocument if designs else None
    # What Fusion had loaded before any of them was opened: none of it is closed at the end.
    loaded = {}
    for document in items(app.documents) if designs else []:
        key = _file_key(document)
        loaded[key] = loaded.get(key, False) or _modified_document(document)
    rolled = {}
    progress.current().parts(sum(map(len, designs.values())), "linked part")
    for (file_id, _), wanted in designs.items():
        try:
            progress.current().stage(progress.STEPS)
            model = _read_design(app, wanted[0]['reference'], wanted, reader, warnings, loaded, rolled)
            results.update(model['results'])
            taken.extend((file_id, above, did) for did, above in model['taken'].items())
            if model['said'] and all(model['results'][row['did']][0] == 'part' for row in wanted):
                said.append((file_id, model['said']))
        except Unusable as why:
            for row in wanted:
                unusable(row, wanted[0]['design'], why)
        except progress.Canceled:
            warnings.extend(_save_notes(rolled))
            raise
        finally:
            if app.activeDocument != assembly and not _activate(app, assembly):
                note = ("The export could not make the assembly the active document again; "
                        "switch back to it in Fusion")
                if note not in warnings:
                    warnings.append(note)
    warnings.extend(_save_notes(rolled))
    for (name, why), parts in closed.items():
        info = '' if any(row['warning'] for row in parts) else 'Info: '
        warnings.append(f"{info}The linked design {name} could not be used: {why}. These parts keep "
                        f"what the assembly shows: {', '.join(row['name'] for row in parts)}")
    return results, said, taken
