"""Fusion native component definitions and parent-local placements in the shared schema."""
import math
import re
from types import SimpleNamespace

from .common import (DIRECT, NOT_CARRIED_OVER, component_key, is_direct, items, native, no_shape_notes,
                     refuse_collapsed, timeline_entries, timeline_of, type_name)
from .start_shape import _NO_BODY

CONSTRUCTION_KINDS = ('ConstructionPlane', 'ConstructionAxis', 'ConstructionPoint')
IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]


def matrix_mm(matrix):
    values = [float(v) for v in matrix.asArray()]
    if len(values) != 16 or not all(math.isfinite(v) for v in values):
        raise ValueError("the placement matrix of a component isn't 4 by 4 numbers")
    if any(abs(values[i] - v) > 1e-9 for i, v in zip((12, 13, 14, 15), (0, 0, 0, 1))):
        raise ValueError("the placement matrix of a component doesn't end in 0, 0, 0, 1")
    # Scale is refused. A reflection is kept: the converter places a mirrored part for it.
    for i in range(3):
        for j in range(3):
            dot = sum(values[k*4+i] * values[k*4+j] for k in range(3))
            if abs(dot - (1 if i == j else 0)) > 1e-7:
                raise ValueError("a placed part is scaled or distorted rather than only moved or turned")
    for i in (3, 7, 11):
        values[i] *= 10
    return values[:12]


def reflected(matrix):
    """Whether a rigid row-major 3x4 placement shows the mirror image."""
    a, b, c, _, d, e, f, _, g, h, i = matrix[:11]
    return a*(e*i-f*h)-b*(d*i-f*g)+c*(d*h-e*g) < 0


def compose(parent, child):
    """The row-major 3x4 placement of `child`, stated in `parent`, seen from outside `parent`."""
    return [sum(parent[r*4+k] * child[k*4+c] for k in range(3)) + (parent[r*4+3] if c == 3 else 0)
            for r in range(3) for c in range(4)]


def _suppressed(occurrence):
    """Fusion states it on the occurrence's timeline entry; the occurrence itself has no flag."""
    if getattr(occurrence, 'isSuppressed', False):
        return True
    try:
        return bool(getattr(occurrence.timelineObject, 'isSuppressed', False))
    except (AttributeError, RuntimeError):  # no timeline entry of its own
        return False


_SAID_OF = re.compile(r'^(?:Info: )?(?:[^:]*/)?([^:]+): ')


def _left_out(entry, component):
    """What to say for a step of a component that holds no body, which isn't written."""
    where = str(getattr(component, 'name', 'unnamed'))
    kind, elsewhere = 'Unknown', []
    try:
        entity = native(entry.entity)
        kind = type_name(entity) or kind
        elsewhere = sorted({str(body.name) for body in items(getattr(entity, 'bodies', None))
                            if component_key(body.parentComponent) != component_key(component)})
    except (AttributeError, RuntimeError):
        pass  # what it made can't be read; the step is still named
    if elsewhere:
        return (f"{where}/{entry.name}: {kind}: it works on a body of another component: "
                f"{', '.join(elsewhere)}; {where} holds no body, so the step isn't exported")
    return (f"Info: {where}/{entry.name}: {kind} isn't exported: {where} holds no body "
            "at the end of the timeline")


def _unwritten(entry):
    """What to say for a step of a component that no document was written for."""
    kind, where = 'Unknown', 'unnamed'
    try:
        entity = native(entry.entity)
        kind = type_name(entity) or kind
        owner = getattr(entity, 'parentComponent', None) or getattr(entity, 'component', None)
        where = str(getattr(owner, 'name', where))
    except (AttributeError, RuntimeError):
        pass  # the step is still named
    return f"{where}/{entry.name}: {kind} isn't exported: its component {where} isn't written to any part"


def _offset_home(feature, owner):
    """The one component whose faces a face offset moved, when that isn't the component it was made
    in, else None. Only a component of the same design can take the step."""
    try:
        homes = {component_key(native(face.body).parentComponent) for face in items(getattr(feature, 'faces', None))}
    except (AttributeError, RuntimeError):
        return None
    here = component_key(owner)
    home = homes.pop() if len(homes) == 1 else here
    return home if home != here and home[0] == here[0] else None


class MarkerStuck(Exception):
    """Fusion didn't put the timeline position slider back, so nothing after it shows the whole design."""


def _mirror_inputs(entry, entity, timeline):
    """What a mirror repeats, or None when Fusion doesn't give it. Fusion can refuse to state it
    anywhere but just before the step. `timeline` is None for one that must not be rolled."""
    from .model import _roll
    if timeline is None:
        try:
            return items(entity.inputEntities)
        except RuntimeError:
            return None
    marker = timeline.markerPosition
    try:
        if _roll(timeline, entry, True, marker):
            entity = native(entry.entity)  # the older object goes stale when the marker moves
        return items(entity.inputEntities)
    except RuntimeError:
        return None
    finally:
        try:
            timeline.markerPosition = marker
        except RuntimeError as exc:
            raise MarkerStuck(f"Fusion couldn't put its timeline position slider back after {entry.name}: {exc}") from exc


class ComponentTimeline:
    """Filter the design timeline while forwarding rollback to Fusion's real marker."""
    def __init__(self, timeline, entries):
        self.timeline, self.entries = timeline, entries
        self.count = len(entries)

    def item(self, index):
        return self.entries[index]

    @property
    def markerPosition(self):
        return self.timeline.markerPosition

    @markerPosition.setter
    def markerPosition(self, value):
        self.timeline.markerPosition = value


def extract_assembly(app, design, later=None, again=None):
    """With a list as `later`, linked designs may be opened: what does that is put in the list, to be
    called with the model once everything of the assembly has been read and checked.

    With `again`, only the parts that it names are read, without the steps that SolidCraft refused, and
    their versions come back in place of the model (see model.extract_design)."""
    from . import on_screen, progress, versions
    from .features import Unsupported
    from .linked import References, Unusable, body_names, identity, made_above, moved_out, read_linked, steps_above
    from .motion_links import left_out as relations_left_out, why_left_out
    from .shared_steps import share_steps
    from .bodies import MeshVolumes, apply_looks, placed_looks, uneven_note
    from .screen_colors import ScreenColors
    from .sketch import hidden_sketches
    from .features import named_bodies
    from .model import STORED_ONLY, _extract_part, _fusion_problem, _roll, attach_stored, note_stored_cost, MODEL_SCHEMA
    from .rigid_groups import Held, group_members, some, untold_text
    from .runner import joint_poses, placements as standing_now, restore_joint_poses, restore_placements
    progress.current().stage(progress.STEPS)
    root = design.rootComponent
    # Rolling the timeline undoes a move that was never captured and puts joints to rest. What is
    # read first may roll it, so where everything stands on screen is noted before.
    poses, stood = joint_poses(design), standing_now(design)
    documents, refusals, definitions = {}, [], {}
    stored_costs = []  # (STEP files, seconds) for each part's stored shape
    budget = versions.Budget()  # reads the parts' other versions, once every part was read
    unfinished = []  # (part, component) of the parts that still get versions
    notes = []
    warnings = []
    timeline = timeline_of(design)
    # Steps behind the marker have no effect on what Fusion shows, so no part gets them. A part's own
    # list of steps has other positions than the timeline, so it can't tell this itself.
    marker = timeline.markerPosition
    entries = [timeline.item(i) for i in range(min(marker, timeline.count))]
    for index in range(marker, timeline.count):
        entry = timeline.item(index)
        if not getattr(entry, 'isGroup', False):
            warnings.append(f"{root.name}/{entry.name}: rolled back past the timeline position slider; not part of the design as shown")
    for entry in entries:
        refuse_collapsed(entry)
    # Component maps cross document boundaries; sketch and entity token maps in
    # each extracted part remain local to that document and still use token().
    owned = {}
    given = {}  # id of a face offset's timeline entry -> the other component whose part gets the step

    # Rigid groups: (document key, name, label, the group, whether it is suppressed, what Fusion says is
    # wrong with it). Whether one is exported is known only once every part's place is, so what is
    # said about it waits until then.
    groups = []

    def collect(entries, owner_root, owned, notes, warnings, refusals, given=None, rolls=None, groups=groups):
        """`rolls` is the timeline of the entries when it may be rolled."""
        for entry in entries:
            if getattr(entry, 'isGroup', False):
                notes.append(f"Info: {owner_root.name}/{entry.name}: timeline group skipped")
                continue
            try:
                entity = native(entry.entity)
                kind = type_name(entity)
                if kind in ('Occurrence', 'Joint', 'AsBuiltJoint', 'JointOrigin'):
                    notes.append(f"Info: {owner_root.name}/{entry.name}: {kind} timeline item skipped; part positions and joints are read separately")
                    continue
                if kind == 'MirrorFeature':
                    # Without them the step stays with its component, where it is read again or refused.
                    selections = _mirror_inputs(entry, entity, rolls)
                    if rolls is not None:
                        entity = native(entry.entity)
                    if selections and all(type_name(e) == 'Occurrence' for e in selections):
                        # Component mirrors create occurrences with their own component
                        # bodies. contents() exports those evaluated placements; this
                        # timeline entry must not be replayed as a part geometry edit.
                        # Mixed body/component inputs still need geometry extraction.
                        notes.append(f"Info: {entry.name}: mirror of components skipped; the mirrored components are exported as their own parts")
                        continue
                if kind == 'Snapshot':
                    notes.append(f"Info: {entry.name}: captured position skipped; the placed parts give their positions")
                    continue
                if kind == 'RigidGroup':
                    if getattr(entry, 'isRolledBack', False):  # in a linked design, past its own marker
                        notes.append(f"Info: {owner_root.name}/{entry.name}: rolled back past the timeline position slider; skipped")
                        continue
                    groups.append((component_key(owner_root)[0], str(entry.name), f"{owner_root.name}/{entry.name}",
                                   entity, bool(getattr(entry, 'isSuppressed', False)), _fusion_problem(entry)))
                    continue
                if kind in NOT_CARRIED_OVER:
                    # Said for the assembly, not in the part: a canvas or decal names no owner, and
                    # a warning inside a linked part makes the converter leave that part empty.
                    info, lost = no_shape_notes(kind, f"{owner_root.name}/{entry.name}",
                                                bool(getattr(entry, 'isSuppressed', False)),
                                                why_left_out(entity) if kind == 'MotionLink' else None)
                    notes.append(info)
                    if lost:
                        warnings.append(lost)
                    continue
                if kind in ('ConstructionAxis', 'ConstructionPoint'):
                    notes.append(f"Info: {entry.name}: {kind} skipped; this construction geometry is not exported on its own")
                    continue
                owner = getattr(entity, 'parentComponent', None)
                if owner is None and kind in CONSTRUCTION_KINDS:
                    # Construction planes, axes and points name their owner with
                    # `component`, not `parentComponent` as features do.
                    owner = getattr(entity, 'component', None)
                    # Without that attribute at all, a construction plane has evaluated
                    # geometry but no owner in Fusion's assembly timeline: keep it in the
                    # root part. An owner that is present but empty is still refused.
                    if owner is None and kind == 'ConstructionPlane' and not hasattr(entity, 'component'):
                        owner = owner_root
                if owner is None:
                    refusals.append(f"{entry.name}: the step is left out because Fusion does not say which component it belongs to")
                    continue
                owned.setdefault(component_key(owner), []).append(entry)
                if given is not None and kind == 'OffsetFacesFeature' and not getattr(entry, 'isSuppressed', False):
                    # Fusion lets a step of one component move the faces of another one's body. It
                    # belongs to the part with that body. The part it was made in checks that it
                    # loses nothing by leaving it out.
                    home = _offset_home(entity, owner)
                    if home is not None:
                        owned.setdefault(home, []).append(entry)
                        given[id(entry)] = home
            except MarkerStuck:
                raise
            except Exception as exc:
                warnings.append(f"{entry.name}: the step is left out because its component could not be found: {exc}")

    collect(entries, root, owned, notes, warnings, refusals, given, timeline)
    external_designs = {}
    unreadable = set()
    said_by_file = {}  # linked design's file id -> what collecting its timeline said
    references = References(app.activeDocument)
    reopen = []  # linked parts that can't be read from here: their own designs are opened for them

    def source_design(component):
        # Use document identity rather than Fusion wrapper identity to deduplicate links.
        key = component_key(component)[0]
        try:
            source = component.parentDesign
            if source is design or key == component_key(root)[0]:
                return design, timeline, False
            if key not in external_designs:
                external_designs[key] = None
                tl = timeline_of(source)
                linked_entries = timeline_entries(tl)
                said = ([], [], [])
                collect(linked_entries, source.rootComponent, owned, *said)
                for all_said, new in zip((notes, warnings, refusals), said):
                    all_said.extend(new)
                said_by_file[component_key(component)[0][1]] = said
                external_designs[key] = (source, tl)
            if external_designs[key] is not None:
                source, tl = external_designs[key]
                return source, tl, True
        except AttributeError:
            if not hasattr(component, "parentDesign"):
                return design, timeline, False
        except Exception:
            pass
        if component_key(component) not in unreadable:
            unreadable.add(component_key(component))
        return design, timeline, True

    def design_name(component):
        """The name of the design that a component was made in, or None when Fusion doesn't say it."""
        try:
            return str(component.parentDesign.parentDocument.name) or None
        except Exception:
            return None

    def part_proxy(source, source_timeline, entries, component, given=None, shared=None, above=None):
        """The design as one component's part is read from it."""
        proxy = SimpleNamespace(timeline=ComponentTimeline(source_timeline, entries),
                                allComponents=[component],
                                # Fusion raises for the parameters of a design without a timeline, too.
                                userParameters=[] if is_direct(source) else getattr(source, 'userParameters', []),
                                allParameters=[] if is_direct(source) else getattr(source, 'allParameters', []))
        proxy.given = given or {}
        proxy.shared = shared or {}
        proxy.above = above
        proxy.findEntityByToken = getattr(source, 'findEntityByToken', lambda _: [])
        return proxy

    def refuse_component_patterns(part):
        # Assembly occurrences are exported at their evaluated placements. Replaying
        # their pattern as a part edit would duplicate instances and lose identity.
        for item in [row for each in versions.every(part) for row in each['timeline']]:
            if item.get('parameters', {}).get('components'):
                item.update(kind='unsupported', reason=(
                    item['name'] + ': circular pattern of components: Fusion does not identify the copies it made. Repeating the pattern could place them twice, so only their finished positions are exported'))

    documented = {}  # (file id, component id) -> document key
    # component key -> its occurrences in this assembly, which show what the assembly overrides
    placements_of = {}
    screen = ScreenColors(design)
    meshes = MeshVolumes()  # one for all parts, so that they share its time limit

    def linked_row(did, component, warning):
        """Everything about a linked part that must be read while the assembly is open."""
        row = dict(did=did, name=str(component.name), warning=warning, key=component_key(component),
                   bodies=body_names(component))
        row['design'] = design_name(component) or row['name']
        part = documents[did]
        shapes = [item for item in part['timeline'] if item.get('kind') != 'base_mesh']
        if 'stored' in part:
            row['stored'] = part['stored']
        elif len(shapes) == 1 and shapes[0].get('kind') == 'base_step':
            row['stored'] = dict(shapes[0], id='stored', name=row['name'])
        else:
            probe = dict(timeline=[dict(kind='unsupported')], warnings=[])
            stored_costs.append(attach_stored(probe, component, design))
            row['stored'] = probe.get('stored')
        try:
            # Read while the assembly is open: what it shows wins over the linked design's own.
            where = placements_of.get(component_key(component))
            row['looks'], row['uneven'] = placed_looks(component, where, screen) if where else ({}, [])
            # The stored shape keeps them too, for a part that ends up without body rows.
            apply_looks((row['stored'] or {}).get('step_bodies', []), row['looks'])
            row['hidden_sketches'] = hidden_sketches(component)
            row['id'], row['shape'] = identity(component)
            row['reference'] = references.find(component)
        except Unusable as why:
            row['why'] = str(why)
        return row

    def color_stored(part, component):
        """A part without body rows still has its stored shapes shown as Fusion shows them."""
        if any(row.get('kind') != 'mesh' for row in part['bodies']):
            return
        every = versions.every(part)
        shapes = [shape for item in [part.get('stored'), *(row for each in every for row in each['timeline'])]
                  if item and item.get('kind') == 'base_step' for shape in item.get('step_bodies', [])]
        if not shapes:
            return
        looks, uneven = placed_looks(component, placements_of.get(component_key(component)), screen)
        apply_looks(shapes, looks)
        if uneven:
            for each in every:
                each['warnings'].append(uneven_note(component.name, uneven))

    took = set()  # components whose steps went to a component under them, which now holds their bodies
    carried = set()  # ids of those steps' timeline entries: the component under writes them
    left_out = {}  # id of a timeline entry that no part writes -> what to say for it
    read_at = {}  # what stood in a component at a position of the timeline, so it is read once

    def moved_in(component, key):
        """(the steps the component takes from the one above it, as a Taken, or None; why it can't)"""
        if not items(getattr(component, 'bRepBodies', None)):
            return None, None
        try:
            return steps_above(design, ComponentTimeline(timeline, entries), owned, given, component,
                               read_at), None
        except Unusable as why:
            return None, str(why)
        except Exception as exc:
            return None, f'the steps of the component above it could not be read: {exc}'

    def drop_moved_out(source, part, component, owned, marked=None, read=None, host=None):
        """Take out of a part's result the bodies its steps make that now stand in another component,
        which exports them. A part that keeps nothing of its own loses its steps instead."""
        fixed = versions.with_fixed(part)
        for each in fixed:
            drop_moved_out(source, each, component, owned, marked, read, host)
        # One without a fixed change lost its steps.
        versions.set_fixed(part, [each for each in fixed
                                  if any(item['kind'] == 'fixed_change' for item in each['timeline'])])
        steps = part['timeline']
        if (all(item.get('kind') in STORED_ONLY for item in steps)
                or not (items(getattr(component, 'bRepBodies', None))
                        or items(getattr(component, 'meshBodies', None)))):
            return
        try:
            gone, unsure = moved_out(getattr(source, 'allComponents', None), steps, component, owned, marked, read)
            unnamed = sorted(set(gone) - named_bodies(steps))
        except Exception as exc:
            part['warnings'].append(f'{component.name}: whether bodies were moved to another component '
                                    f'could not be checked: {exc}; they may be there twice')
            return
        if unsure:
            lead = (f"{component.name}: it isn't certain whether the body {', '.join(unsure)} was moved to "
                    "another component")
        elif unnamed:
            lead = (f"{component.name}: no exported step names the body {', '.join(unnamed)}, which was moved "
                    "to another component")
        else:
            if gone:
                steps.append(dict(id='moved_out', name='Bodies moved to other components', kind='remove',
                                  suppressed=False, bodies=gone))
            return
        try:
            part['timeline'] = [finished_shape(component, host),
                                *(item for item in steps if item.get('kind') == 'base_mesh')]
            part['warnings'].append(f'{lead}; it is kept as stored geometry')
        except Exception as exc:
            part['warnings'].append(f'{lead}, and its shape could not be exported: {exc}; it may be there twice')

    def finished_shape(component, host):
        """The component's bodies as the row a base feature gets. `host` is the design that shows a
        linked component."""
        from .common import Context
        from .features import extract_base
        ctx = Context()
        ctx.host_design = host
        return extract_base(SimpleNamespace(bodies=component.bRepBodies, parentComponent=component),
                            'stored', str(component.name), False, ctx)

    def measured_rows(component):
        """What the finished shape of a part without readable steps is compared with: its body rows, its
        surface rows, and what was said about them."""
        from .bodies import extract_bodies, extract_surface_bodies
        from .common import Context
        ctx = Context()
        proxy = SimpleNamespace(allComponents=[component], placements=placements_of, screen=screen,
                                mesh_volumes=meshes)
        try:
            return extract_bodies(proxy, ctx), extract_surface_bodies(proxy, ctx), ctx.warnings
        except Exception as exc:
            return [], [], [f"{component.name}: its bodies couldn't be measured, so its finished shape isn't "
                            f"compared with Fusion: {exc}"]

    def definition(component):
        key = component_key(component)
        if key in definitions:
            return definitions[key]
        did = f"c{len(definitions) + 1}"
        definitions[key] = did
        if again is not None and did not in again:
            return did
        progress.current().part()
        source, source_timeline, read_only = source_design(component)
        documented[(key[0][1], str(getattr(component, 'id', None)))] = did
        if again is not None and read_only:
            if later is None:
                raise Unsupported("it comes from a linked design, whose timeline isn't rolled from here")
            # Its own design is opened for it, and the assembly only shows which one that is.
            documents[did] = dict(source={}, timeline=[], bodies=[], stored={},
                                  warnings=["its linked design couldn't be used"])
            reopen.append(linked_row(did, component, None))
            return did
        def read_part(steps, above=None, reading=None):
            proxy = part_proxy(source, source_timeline, steps, component, given,
                               None if read_only else shared, above)
            proxy.placements, proxy.screen, proxy.mesh_volumes = placements_of, screen, meshes
            return _extract_part(app, proxy, read_only=read_only, host=design, reading=reading,
                                 without=again[did]['without'] if again else None)

        # A body made in one component and moved into one under it keeps its steps there.
        taken, not_taken, first = None, None, versions.Reading()
        if source is design and not read_only and not is_direct(design):
            taken, not_taken = moved_in(component, key)
        try:
            if taken:
                part = read_part(taken.entries, taken.above, first)
                not_taken = taken.finish(part)
                if not not_taken:
                    took.add(component_key(taken.above))
                    carried.update(map(id, taken.entries))
            handed = taken.entries if taken and not not_taken else owned.get(key, [])
            if not taken or not_taken:
                first = versions.Reading()
                part = read_part(handed, reading=first)
            documents[did] = part
        except Exception as exc:
            if again is not None:
                raise  # the part keeps what the first reading gave
            from .common import Context
            from .features import extract_base
            first = versions.Reading()  # it gave no steps to read again
            ctx = Context()
            ctx.host_design = design if read_only else None
            rows, surfaces, said = [], [], []
            try:
                stored = extract_base(SimpleNamespace(bodies=component.bRepBodies,
                    parentComponent=component), 'stored', str(component.name), False, ctx)
                history, outcome = [stored], 'kept as stored geometry'
                rows, surfaces, said = measured_rows(component)
            except Exception as stored_error:
                history, outcome = [], f'the component is left out because its finished shape could not be stored: {stored_error}'
            documents[did] = dict(schema=MODEL_SCHEMA, source=dict(app='fusion', app_version=str(app.version)),
                units='mm',
                parameters=[], timeline=history, bodies=rows, surface_bodies=surfaces,
                warnings=[f'{component.name}: component unreadable: {exc}; {outcome}', *said])
        part = documents[did]
        direct = is_direct(source) and key not in unreadable
        if not direct:
            marked = None
            if not read_only:
                marked = ComponentTimeline(timeline, entries)
            drop_moved_out(source, part, component, owned, marked, read_at, design if read_only else None)
        # A mesh is a finished shape of its own, not a step that makes a solid.
        without_steps = all(item.get('kind') == 'base_mesh' for item in part['timeline'])
        lost, open_helps = None, False  # what to say for the assembly, and whether opening its design can help
        if without_steps and items(getattr(component, 'bRepBodies', None)):
            # A component mirror gives its copy bodies without any feature in that component, a design
            # made with direct modeling has no features at all, and a linked design may not say them.
            # The shape has no other source then, so a part without steps would come out empty.
            from .common import Context
            from .features import extract_base
            ctx = Context()
            ctx.host_design = design if read_only else None
            try:
                part['timeline'].insert(0, extract_base(SimpleNamespace(bodies=component.bRepBodies,
                    parentComponent=component), 'stored', str(component.name), False, ctx))
                if direct:
                    part['warnings'].append(f'Info: {component.name}: {DIRECT}')
                elif not read_only:
                    part['warnings'].append(f'{component.name}: no feature of its own makes its bodies; kept as stored geometry')
            except Exception as exc:
                outcome = 'the solids are left out' if part['timeline'] else 'it is left empty'
                part['warnings'].append(f'{component.name}: no feature of its own makes its bodies, and their shape could not be exported: {exc}; {outcome}')
        part['source']['document'] = str(component.name)
        if source is not design and design_name(component):
            # Two linked designs can have different parameters of one name. This tells them apart.
            part['source']['design'] = design_name(component)
        if not_taken:
            part['warnings'].append(f'Info: {component.name}: {not_taken}')
        if read_only:
            steps = part['timeline']
            kinds = {item.get('kind') for item in steps}
            stored = 'base_step' in kinds and kinds <= {'base_step', 'base_mesh'}
            unread = key in unreadable or any(not note.startswith('Info:') for note in part['warnings'])
            if stored:
                # Finished shapes need nothing more from the linked design, so the part is
                # converted like any other. What was lost is said once, for the assembly.
                part['warnings'][:] = [note for note in part['warnings'] if note.startswith('Info:')]
                if unread:
                    lost = f"{component.name} is linked from another design and its features could not all be read; its shape is kept as stored geometry"
                open_helps = unread or without_steps
            else:
                part['source']['linked'] = True
                if key in unreadable or any(item.get('kind') == 'unsupported' and not item.get('suppressed')
                                            for item in steps):
                    # Its steps go, and it gets the shape that the assembly shows. Meshes are
                    # finished shapes already, and stay.
                    measured = part['bodies'], part.pop('surface_bodies', [])
                    part.update(timeline=[item for item in steps if item.get('kind') == 'base_mesh'],
                                bodies=[row for row in part['bodies'] if row.get('kind') == 'mesh'], warnings=[])
                    outcome = 'it is left empty'
                    if items(getattr(component, 'bRepBodies', None)):
                        try:
                            part['timeline'].insert(0, finished_shape(component, design))
                            del part['source']['linked']
                            # The shape is compared with the bodies it was made from.
                            part['bodies'], part['surface_bodies'] = measured
                            outcome = 'its shape is kept as stored geometry'
                        except Exception as exc:
                            part['warnings'].append(f'Info: {component.name}: no stored shape to fall back on: {exc}')
                    lost = f"{component.name} is linked from another design and one of its features could not be read; {outcome}"
                    open_helps = True
                else:
                    # The converter also keeps the finished shape of a linked part that has a warning
                    # or a stored body among its steps.
                    open_helps = any(not note.startswith('Info:') for note in part['warnings']) or any(
                        item.get('kind') in STORED_ONLY for item in steps)

        refuse_component_patterns(part)
        if not items(getattr(component, 'bRepBodies', None)) and not items(getattr(component, 'meshBodies', None)):
            # Its bodies were moved, removed, or pasted into another component. Building them
            # here as well would put a second copy into the design.
            dropped = {item.get('name') for item in part['timeline'] if item.get('kind') not in _NO_BODY}
            part['timeline'] = [item for item in part['timeline'] if item.get('kind') in _NO_BODY]
            if dropped and not read_only:
                said = {found.group(1) for found in map(_SAID_OF.match, part['warnings']) if found}
                for entry in handed:
                    share = shared.get(id(entry))
                    if share is not None and share.owner != key:
                        continue  # the component it stands in says what became of it
                    if entry.name in dropped - said and not getattr(entry, 'isSuppressed', False):
                        left_out[id(entry)] = _left_out(entry, component)

        if again is not None:
            color_stored(part, component)
            return did
        # Last, so it follows what was decided about the steps above.
        stored_costs.append(attach_stored(documents[did], component, design if read_only else None))

        if read_only:
            # Fusion can compute a linked body anew once a timeline rolls, and the finished shape can
            # still be the one from before. Both are held to what the person saw.
            on_screen.settle(documents[did], key, str(component.name))

        def read_version(reading):
            from_above = taken if taken and not not_taken else None
            version = read_part(handed, from_above and from_above.above, reading)
            why = from_above.finish(version) if from_above else None
            if why:
                raise Unsupported(why)
            drop_moved_out(source, version, component, owned, ComponentTimeline(timeline, entries), read_at)
            refuse_component_patterns(version)
            return version
        if (not read_only and items(getattr(component, 'bRepBodies', None))
                and budget.add(part, component, first, read_version)):
            unfinished.append((part, component))
            return did
        color_stored(documents[did], component)

        if not items(getattr(component, 'bRepBodies', None)):
            lost = None  # nothing to lose, and no shape to check an opened design against
        elif later is not None and open_helps and not direct:
            reopen.append(linked_row(did, component, lost))
            return did
        versions.share_texts(part)
        if lost:
            warnings.append(lost)
        return did

    # Placements and joints are read below, both from what is on screen. Nothing there rolls the timeline.
    unmoved = sorted(set(restore_joint_poses(poses) + restore_placements(stood)))
    if unmoved:
        warnings.append(f"Fusion moved these back while their steps were read, and they couldn't be put back: "
                        f"{', '.join(unmoved)}. Check where they stand.")

    # Fusion gives a placed component's joints a position in each placement, so a part inside it can
    # stand differently in each one. Only the top design's own list has the matrix of every one.
    from .joints import inverse, occurrence_path
    listed = {}  # occurrence names from the top -> matrix to the top, or None if two entries differ
    seen_at = {}  # occurrence names from the top -> Fusion's occurrence there
    shown = {}   # occurrence names from the top -> shown there; a design can hide a part of a placed component
    for occurrence in items(getattr(root, 'allOccurrences', None)):
        try:
            placements_of.setdefault(component_key(occurrence.component), []).append(occurrence)
        except Exception:
            pass  # that placement's appearance overrides are not read
        try:
            names, matrix = occurrence_path(occurrence), matrix_mm(occurrence.transform2)
        except Exception:
            continue  # the placement is read, or refused by name, from its component below
        listed[names] = matrix if listed.get(names, matrix) == matrix else None
        seen_at[names] = occurrence
        shown[names] = bool(getattr(occurrence, 'isLightBulbOn', True))

    inspected = {}  # component key -> the component
    joints = []
    # The model states joints for the top design only. Fusion lists a joint inside a component once,
    # seen through one placement of the component. It is written once for every place it stands, at
    # the position it has there.
    root_joints = []       # (joint, as built, {side: occurrence names})
    component_joints = {}  # component key -> [(component name, joint, as built, {side: occurrence names})]
    placements = []        # (component key, occurrence names from the top, matrix to the top or None)
    placed = {}            # occurrence names from the top -> (name of its own part or None, refusal or None)
    stands = {}            # occurrence names from the top -> (matrix to the top, component)
    rows_of = {}           # name of an exported part -> its row

    def listing(component, collection):
        try:
            return items(getattr(component, collection, None))
        except RuntimeError as exc:
            # A design without a timeline has none, and says so with an error.
            if not is_direct(getattr(component, 'parentDesign', design)):
                notes.append(f"Info: {component.name}: its {collection} could not be read: {exc}; skipped")
            return []

    def inspect(component):
        key = component_key(component)
        if key in inspected:
            return
        inspected[key] = component
        from .joints import extract_joint, side_path
        if key in unreadable or is_direct(getattr(component, 'parentDesign', design)):
            # No timeline names its groups then.
            for group in listing(component, 'rigidGroups'):
                groups.append((key[0], str(group.name), f"{component.name}/{group.name}", group, False, ''))
        for collection in ('joints', 'asBuiltJoints'):
            for joint in listing(component, collection):
                try:
                    if getattr(joint, 'isSuppressed', False):
                        notes.append(f"Info: {component.name}/{joint.name}: suppressed joint skipped")
                        continue
                    as_built = collection == 'asBuiltJoints'
                    # Side `a` is Fusion's second occurrence, as in extract_joint.
                    sides = dict(a=side_path(joint, 'occurrenceTwo'), b=side_path(joint, 'occurrenceOne'))
                    if component is root:
                        root_joints.append((joint, as_built, sides))
                        continue
                    component_joints.setdefault(key, []).append((
                        str(component.name), joint, as_built, sides))
                except Exception as exc:
                    notes.append(f"Info: {component.name}/{joint.name}: joint origin positions, axes, limits, and offsets: {exc}; skipped")
        for joint_origin in listing(component, 'jointOrigins'):
            # A joint origin is the frame joints reference; derive it once so one that cannot be
            # read exactly is still refused by name.
            try:
                from .joints import origin
                origin(joint_origin, SimpleNamespace(name=component.name))
            except Exception as exc:
                notes.append(f"Info: {component.name}/{joint_origin.name}: joint origin position and axes: {exc}; skipped")

    # Reading a part rolls the timeline back, and that puts posed joints back to rest. So every
    # placement and joint is read first, and the parts afterwards.
    parts = []

    def unplaced(component, path, ancestry):
        """Name the joints below a placement that could not be exported, so each is refused aloud."""
        key = component_key(component)
        if key in ancestry:
            return
        inspect(component)
        placements.append((key, path, None))
        for occurrence in items(getattr(component, 'occurrences', None)):
            unplaced(occurrence.component, path + (str(occurrence.name),), ancestry | {key})

    def contents(component, ancestry, nested_in=False, path=(), world=IDENTITY):
        key = component_key(component)
        if key in ancestry:
            raise ValueError(f"{component.name}: cyclic component hierarchy")
        source_design(component)
        inspect(component)
        if path:
            placements.append((key, path, world))
        rows = []
        for occurrence in items(getattr(component, 'occurrences', None)):
            row = dict(name=str(occurrence.name),
                       suppressed=_suppressed(occurrence),
                       visible=shown.get(path + (str(occurrence.name),), bool(occurrence.isLightBulbOn)),
                       # Fusion has no isGrounded for a sub-component occurrence; only the top level can be.
                       grounded=False if nested_in else bool(occurrence.isGrounded))
            rows.append(row)
            here, mark = path + (row['name'],), len(placements)
            refusal = 'suppressed placement' if row['suppressed'] else None
            if here in placed:
                refusal = 'cannot be tied to one placed part, two occurrences share the name'
            own_part = None
            try:
                row['matrix_mm'] = matrix_mm(occurrence.transform2)
                child = occurrence.component
                if later is not None:
                    references.note(occurrence, child)
                stands[here] = (compose(world, row['matrix_mm']), child)
                real = listed.get(here)
                if real and any(abs(p - q) > 1e-6 for p, q in zip(real, stands[here][0])):
                    row['matrix_mm'] = compose(inverse(world), real)
                    stands[here] = (real, child)
                if reflected(row['matrix_mm']):
                    # The part comes over, but the frames of a joint on it aren't confirmed.
                    refusal = refusal or 'mirrored placement'
                nested = contents(child, ancestry | {key}, True, here, stands[here][0])
                has_part = bool(owned.get(component_key(child))) or bool(items(getattr(child, 'bRepBodies', None))) or bool(items(getattr(child, 'meshBodies', None)))
                if nested:
                    row['children'] = nested
                    if has_part:
                        own = dict(name=str(child.name) + ' geometry', matrix_mm=IDENTITY.copy(),
                                   suppressed=False, visible=True, grounded=False)
                        row['children'].insert(0, own)
                        parts.append((occurrence, own, child))
                        own_part = '/'.join(here + (own['name'],))
                else:
                    parts.append((occurrence, row, child))
                    own_part = '/'.join(here)
                if own_part:
                    rows_of[own_part] = row['children'][0] if nested else row
            except Exception as exc:
                rows.remove(row)
                refusals.append(f"{component.name}/placed part {occurrence.name}: {exc}; its placement is left out")
                refusal = f'placement was not exported ({exc})'
                del placements[mark:]
                try:
                    unplaced(occurrence.component, here, ancestry | {key})
                except Exception:
                    pass  # the component itself cannot be read; the refusal above names it
            placed[here] = (own_part, refusal)
        return rows

    def standing(path, mirrored=False):
        """The exported name of the part at `path`, None without geometry of its own, or a refusal.
        `mirrored` takes a mirrored part too: that needs no frame Fusion states on it."""
        for depth in range(1, len(path) + 1):
            name = '/'.join(path[:depth])
            if path[:depth] not in placed:
                raise ValueError(f'missing occurrence: {name}')
            part, refusal = placed[path[:depth]]
            if refusal and not (mirrored and refusal == 'mirrored placement'):
                raise ValueError(f'{refusal}: {name}')
        return part

    planned = []     # each rigid group that is exported, once for every placement of its component
    frames = Held()  # what those groups hold together

    def placed_part(path):
        """The exported name of the one part that stands at `path`, or the reason there is none. For a
        subassembly without bodies of its own it is a part that a rigid group holds to it."""
        part = standing(path) or frames.part_of(path)
        if part is None:
            raise ValueError('cannot be tied to one placed part, the subassembly has no geometry '
                             f"of its own: {'/'.join(path)}")
        return part

    def joint_ends(chains):
        """The part of each side, and a note for a side that stands on another part's place."""
        ends = {side: placed_part(chain) for side, chain in chains.items()}
        if ends['a'] == ends['b'] and chains['a'] != chains['b']:
            raise ValueError('a rigid group already holds both of its sides together')
        return ends, [f"{'/'.join(chain)} holds no bodies of its own, so the joint is on {ends[side]}, "
                      'which a rigid group holds to it'
                      for side, chain in chains.items() if placed[chain][0] is None]

    placement_sets = {}

    def reference(key, chain):
        """The longest start of a side's occurrence chain that is a placement of the component."""
        paths = placement_sets[key]
        return next((chain[:depth] for depth in range(len(chain), 0, -1) if chain[:depth] in paths), None)

    def prove_component_space(key, row, sides):
        """Refuse a joint that names no placement, unless its points fit only the component's space."""
        from .joints import lies_on, place

        def fits(path, frames):
            for side, below in sides.items():
                matrix, component = stands[path + below]
                if not lies_on(items(getattr(component, 'bRepBodies', None)),
                               place(frames[side], inverse(matrix))['point']):
                    return False
            return True

        usable = []
        for placed_key, path, world in placements:
            if placed_key == key:
                try:
                    for below in sides.values():
                        placed_part(path + below)
                except ValueError:
                    continue  # refused by name when the joint is written for this placement
                usable.append((path, world))
        for path, world in usable:
            if not fits(path, {side: place(row[side], world) for side in sides}):
                raise ValueError("it names no placement of its component, and its frames can't be "
                                 "shown to be in the component's space")
            if world != IDENTITY and fits(path, row):
                raise ValueError('it names no placement of its component, and its frames fit both the '
                                 "component's space and the top design's")

    def axis_reader(joint, prefix=(), back=None):
        """Resolve proven part axes; refuse unproven competing frames by name. `prefix` is the placement
        the joint is read through, and `back` undoes it for a joint stated in the component's space."""
        from .joints import _param, axes_used, occurrence_path, turned, vector
        rigid = int(joint.jointMotion.jointType) == 0

        def placement(occurrence):
            chain = occurrence_path(occurrence)
            path = prefix + chain if back else chain
            standing(path)
            return compose(back, stands[path][0]) if back else stands[path][0]

        def resolve(geometry, occurrence, other=None):
            primary = placement(occurrence)
            # Only an as-built joint has one frame for both sides, and then `other` is given.
            uses_z, uses_x = axes_used(joint, other is not None)
            candidates = []
            reason = None
            shifted = False
            raw = geometry
            if hasattr(geometry, 'geometry'):
                reason = 'the joint origin axes cannot be placed in the component with certainty'
                candidates.append(stands[prefix][0] if prefix and not back else IDENTITY)
                raw = geometry.geometry
                # These move the frame along X and Y, on both sides alike, so the parts can't show
                # a wrong direction.
                shifted = any(abs(_param(getattr(geometry, name, None), 10)) > 0
                              for name in ('offsetX', 'offsetY') + (() if uses_z else ('offsetZ',)))
            try:
                entity = getattr(raw, 'entityOne', None)
                context = getattr(entity, 'assemblyContext', None)
            except Exception:
                context = None
            if context is not None:
                entity_matrix = placement(context)
                if other is not None:
                    # Picked on a part that is neither side: nothing shows whose axes these are.
                    if occurrence_path(context) not in (occurrence_path(occurrence), occurrence_path(other)):
                        candidates += [primary, placement(other)]
                    primary = entity_matrix
                else:
                    candidates.append(entity_matrix)
                reason = reason or 'the joint axes inside the nested component cannot be placed with certainty'
            elif other is not None:
                candidates.append(placement(other))
                reason = reason or 'Fusion does not say which part the as-built joint geometry belongs to'
            axes = (([vector(raw.primaryAxisVector)] if uses_z or shifted else [])
                    + ([vector(raw.secondaryAxisVector)] if uses_x or shifted else []))
            if not rigid and any(math.dist(turned(primary, axis), turned(candidate, axis)) > 1e-6
                                 for candidate in candidates for axis in axes):
                raise ValueError(reason)
            return primary
        resolve.placement = placement
        # The placement of the joint's component, or what undoes it for a joint read in its space.
        resolve.through = back or (stands[prefix][0] if prefix else None)
        return resolve

    def read_through(key, joint, as_built, sides):
        """The joint in the top design's space, the placement it was read through, and its sides
        named from there."""
        from .joints import holds_only, inverse, only_joint_origins, place, read_joint

        left_out = []

        def read(through, back=None):
            try:
                return read_joint(joint, as_built, axis_reader(joint, through, back), notes=left_out)
            except Exception as exc:
                raise ValueError(f'joint origin positions, axes, limits, and offsets: {exc}') from None
        paths = {side: reference(key, chain) for side, chain in sides.items()}
        if paths['a'] != paths['b']:
            one, two = ('/'.join(paths[side] or ()) or 'none' for side in ('b', 'a'))
            raise ValueError(f'its sides name different placements of the component: {one} and {two}')
        path = paths['a']
        if path is None:
            places = [placed_path for placed_key, placed_path, _ in placements if placed_key == key]
            if len(places) != 1:
                raise ValueError('it names no placement of its component, which stands in more than '
                                 'one place, so its position in each is unknown')
            standing(places[0])
            world = stands[places[0]][0]
            row = read(places[0], inverse(world))
            if not holds_only(joint, as_built):  # its frame was taken from where the part stands
                prove_component_space(key, row, sides)
            return dict(row, **{side: place(row[side], world) for side in sides}), places[0], sides, left_out
        standing(path)
        world = stands[path][0]
        if world != IDENTITY and only_joint_origins(joint, as_built):
            # Picked geometry is known to have its origin in the top design's space, and seat() holds
            # a joint origin on the other side to it. Two joint origins have nothing to be held to.
            raise ValueError('its frames come from joint origins only, and their space is not confirmed')
        return read(path), path, {side: chain[len(path):] for side, chain in sides.items()}, left_out

    def part_matrices(path, sides):
        """Where the part of each side really stands in one placement of the joint's component."""
        found = {}
        for side, below in sides.items():
            standing(path + below)
            if not listed.get(path + below):
                raise ValueError(f"Fusion doesn't list where the part stands: {'/'.join(path + below)}")
            found[side] = stands[path + below][0]
        return found

    def joint_at(path, world, row, seen, sides, entries):
        """The joint as it stands in the placement `path`; `seen` is the one it was read through."""
        from .joints import (ANGLE, MISMATCH, agrees, finish, inside_limits, place,
                             read_joint, values_after)
        ends, moved_ends = joint_ends({side: path + below for side, below in sides.items()})
        then, now = part_matrices(seen, sides), part_matrices(path, sides)
        # Each side's frame stays on its part. What is left when side `a` is held still is the
        # motion of the joint between the two placements.
        moves = {side: compose(now[side], inverse(then[side])) for side in sides}
        values = values_after(row, compose(inverse(moves['a']), moves['b']))
        here = dict(row, **{side: dict(row[side] if path == seen else place(row[side], moves[side]),
                                       occurrence=part) for side, part in ends.items()})
        if values:
            here['values'] = values
        if row['as_built']:
            if values != (row.get('values') or []):
                here['values'] = inside_limits(row, values)
            if row['type'] == 'revolute' and abs(values[0]) <= ANGLE:
                here['values'] = [0.0]
            here['b'] = dict(here['a'], occurrence=ends['b'])
            return finish(here), moved_ends
        matches = entries.get((row['type'], path + sides['a'], path + sides['b']), [])
        if len(matches) == 1:
            try:
                stated = read_joint(matches[0], False, axis_reader(matches[0], path))
            except Exception as exc:
                raise ValueError(f'its position in this placement: {exc}') from None
            if stated is None:
                raise ValueError('suppressed in this placement')
            if not agrees(here, stated):
                raise ValueError(MISMATCH)
            if values:
                here['values'] = stated['values']
        elif values != (row.get('values') or []):
            here['values'] = inside_limits(row, values)
        return finish(here), moved_ends

    def place_joints():
        from .joints import TYPES, side_path, has_custom_slide, confirm_slide_space
        for key, path, _ in placements:
            placement_sets.setdefault(key, set()).add(path)
        for joint, as_built, sides in root_joints:
            row = dict(name=joint.name)
            try:
                from .joints import read_joint, finish
                left_out = []
                row = finish(read_joint(joint, as_built, axis_reader(joint), top=True, notes=left_out))
                if has_custom_slide(joint):
                    confirm_slide_space(row, [stands[chain][0] for chain in sides.values()])
                ends, moved_ends = joint_ends(sides)
                joints.append(dict(row, **{side: dict(row[side], occurrence=part) for side, part in ends.items()}))
                notes.extend(f"Info: {root.name}/{row['name']}: {text}" for text in left_out + moved_ends)
            except (ValueError, RuntimeError) as exc:
                notes.append(f"Info: {root.name}/{row['name']}: {exc}; skipped")
        # Every placement's entry of a joint, under its type and the full chains of both sides. As-built
        # joints are left out: Fusion lists the first placement again instead of the second.
        entries = {}
        listed = []
        if component_joints:
            try:
                listed = items(getattr(root, 'allJoints', None))
            except Exception:
                # Fusion refuses the whole list when one joint in it is broken. The position in
                # each placement is then derived from where the parts stand.
                notes.append(f"Info: {root.name}: Fusion can't list the joints of all placements; "
                             'their positions are derived from the parts')
        for joint in listed:
            try:
                kind = TYPES[int(joint.jointMotion.jointType)]
                chains = side_path(joint, 'occurrenceTwo'), side_path(joint, 'occurrenceOne')
            except Exception:
                continue  # it names no placement; the position is derived from the parts
            entries.setdefault((kind, *chains), []).append(joint)
        local = {}
        for key, found in component_joints.items():
            for owner, joint, as_built, sides in found:
                try:
                    local.setdefault(key, []).append(read_through(key, joint, as_built, sides))
                except (ValueError, RuntimeError) as exc:
                    notes.append(f"Info: {owner}/{joint.name}: {exc}; skipped")
        used = {row['name'] for row in joints}
        for key, path, world in placements:
            for row, seen, sides, left_out in local.get(key, []):
                base = '/'.join(path + (row['name'],))
                try:
                    here, moved_ends = joint_at(path, world, row, seen, sides, entries)
                except (ValueError, RuntimeError) as exc:
                    notes.append(f"Info: {base}: {exc}; skipped")
                    continue
                name, number = base, 1
                while name in used:
                    number += 1
                    name = f'{base} ({number})'
                used.add(name)
                joints.append(dict(here, name=name))
                notes.extend(f"Info: {name}: {text}" for text in left_out + moved_ends)

    def is_out(path):
        """Whether a part isn't exported because it, or something above it, is suppressed."""
        return any(placed.get(path[:depth], (None, None))[1] == 'suppressed placement'
                   for depth in range(1, len(path) + 1))

    def held_members(path, members):
        """What the group holds in one placement of its component: (place -> its part or None, the parts
        it leaves unnamed inside each subassembly it holds, a reason for each member that can't be told)."""
        nodes, inside, untold = {}, {}, []
        named = {path + member for member in members}
        for member in members:
            here = path + member
            try:
                if not here:
                    raise ValueError('it is the top component')
                part = standing(here, mirrored=True)
                if here in listed and listed[here] is None:
                    raise ValueError(f"Fusion doesn't list where the part stands: {'/'.join(here)}")
            except ValueError as exc:
                untold.append(str(exc))
                continue
            nodes[here] = part
            # The group holds the place of a subassembly. A part in it can still move there, unless
            # the group names it too. The component that owns the group isn't meant to name them all.
            loose = [inner for inner in parts_inside.get(here, ()) if inner not in named and not is_out(inner)]
            if member and loose:
                inside[here] = loose
        return nodes, inside, untold

    def is_mirrored(path):
        return reflected(stands[path][0])

    def plan_groups():
        """Read every rigid group. Joints come after this: one can be on a subassembly that a group
        holds to its parts."""
        for _, name, label, group, suppressed, problem in groups:
            refused = []  # (occurrence names of the placement, why)
            try:
                suppressed = suppressed or bool(getattr(group, 'isSuppressed', False))
                if not suppressed:
                    owner = component_key(group.parentComponent)
                    places = [()] if owner == component_key(root) else [
                        path for key, path, _ in placements if key == owner]
                    members, nameless = group_members(group, owner, [seen_at.get(path) for path in places])
                    total = len(members) + nameless
                    if not total:
                        raise ValueError('Fusion names none of its members')
                    if not places:
                        raise ValueError('its component stands nowhere in this design')
                    for path in places:
                        nodes, inside, untold = held_members(path, members)
                        missing = (untold_text(untold, nameless, total, str(group.parentComponent.name))
                                   if untold or nameless else None)
                        # Any members of a group that holds are held together, whatever the others are.
                        # Nothing shows that it still holds with a suppressed one, or when Fusion
                        # marks the group itself.
                        if missing and problem:
                            refused.append((path, f'{missing}; {problem}'))
                        elif missing and (len(nodes) < 2 or any(is_out(path + member) for member in members)):
                            refused.append((path, missing))
                        elif len(nodes) < 2:
                            count = sum(part is not None for part in nodes.values())
                            refused.append((path, f'it names {count} placed part{"" if count == 1 else "s"}, '
                                                  'and holding takes two'))
                        else:
                            where = f"{label}: in {'/'.join(path)}" if path else label
                            planned.append((path + (name,), where, nodes, inside))
                            hold_together(frames, nodes)
                            if missing:
                                warnings.append(f'{where}: the rigid group is exported only in part, and nothing holds '
                                                f'the rest to it ({missing})')
            except Exception as exc:
                refused.append(((), str(exc) if isinstance(exc, ValueError)
                                else f'its members could not be read: {exc}'))
            if suppressed:
                notes.append(no_shape_notes('RigidGroup', label, True)[0])
            for path, why in refused:
                info, lost = no_shape_notes('RigidGroup', label, False,
                                            f"in {'/'.join(path)}: {why}" if path else why)
                if info not in notes:
                    notes.append(info)
                warnings.append(lost)

    def hold_together(held, nodes):
        first = next(iter(nodes))
        for place, part in nodes.items():
            if part:
                # The converter can leave a mirrored part out, so another one stands for the set.
                held.add(place, part, second=is_mirrored(place))
            held.join(first, place)

    def place_groups():
        """Each rigid group as rigid as-built joints from one of its parts to each other one."""
        from .joints import standing_frame
        where = {part: path for path, (part, _) in placed.items() if part}
        used = {row['name'] for row in joints}
        rigid, held, left_loose = set(), Held(), []
        for row in joints:
            if row['type'] == 'rigid':
                pair = [row[side]['occurrence'] for side in ('a', 'b')]
                rigid.add(frozenset(pair))
                hold_together(held, {where[part]: part for part in pair})
        for full, label, nodes, inside in planned:
            holds = {part: place for place, part in nodes.items() if part}
            # SolidCraft gets the parts of a subassembly without the subassembly. One without bodies
            # of its own is held by a part that another group holds to it.
            joined = {held.top(place) for place in holds.values()}
            for place, part in nodes.items():
                stand_in = None if part else held.part_of(place)
                if stand_in and held.top(place) not in joined:
                    joined.add(held.top(place))
                    holds[stand_in] = where[stand_in]
            hold_together(held, nodes)
            if inside:
                left_loose.append((label, inside, next(iter(nodes))))
            base = '/'.join(full)
            if len(holds) < 2:
                bare = some('/'.join(place) for place, part in nodes.items() if part is None)
                notes.append(f'Info: {base}: the rigid group needs no joint of its own; without bodies of '
                             f'their own, these members are only places: {bare}')
                continue
            # SolidCraft holds side `a` still, so a grounded part is on that side.
            first = next((part for part, place in holds.items() if place[:1] in grounded), None) or next(
                (part for part, place in holds.items() if not is_mirrored(place)), next(iter(holds)))
            frame, made = standing_frame(stands[holds[first]][0], SimpleNamespace(name=first)), 0
            for part in holds:
                pair = frozenset((first, part))
                if part == first or pair in rigid:
                    continue
                rigid.add(pair)
                title, number = base, 1
                while title in used:
                    number += 1
                    title = f'{base} ({number})'
                used.add(title)
                joints.append(dict(name=title, type='rigid', as_built=True, a=dict(frame),
                                   b=dict(frame, occurrence=part)))
                made += 1
            notes.append(f'Info: {base}: the rigid group holds {len(holds)} parts; rigid joints written for it: {made}')
        ground_frames(held)
        # What a group leaves unnamed can still follow it, through another group or a joint.
        linked = Held()
        for row in joints:
            linked.join(*(where[row[side]['occurrence']] for side in ('a', 'b')))
        for label, inside, member in left_loose:
            part = held.part_of(member)  # joints connect all parts that are held together with it
            reached = part and linked.top(where[part])
            for place, inner in inside.items():
                loose = ['/'.join(path) for path in inner if linked.top(path) != reached]
                if loose:
                    warnings.append(f"{label}: the rigid group holds {'/'.join(place)} but doesn't name every part "
                                    f'inside it, and no joint makes these follow it: {some(loose)}')

    def ground_frames(held):
        """Ground a part that a group holds to a grounded subassembly. SolidCraft gets the parts of the
        subassembly without it, so nothing would stand still."""
        still = {held.top(path) for path, (part, _) in placed.items() if part and rows_of[part]['grounded']}
        for place in dict.fromkeys(place for _, _, nodes, _ in planned for place in nodes):
            part = held.part_of(place)
            if place in grounded and part and held.top(place) not in still:
                still.add(held.top(place))
                rows_of[part]['grounded'] = True
                notes.append(f"Info: {part}: grounded, because a rigid group holds it to {'/'.join(place)}, "
                             'which is grounded in Fusion')

    occurrences = contents(root, set())
    grounded = {(row['name'],) for row in occurrences if row['grounded']}
    parts_inside = {}  # occurrence names from the top -> those of every part below it
    for inner, (own_part, _) in placed.items():
        for depth in range(1, len(inner)) if own_part else ():
            parts_inside.setdefault(inner[:depth], []).append(inner)
    plan_groups()
    place_joints()
    place_groups()
    if not is_direct(design):
        for said, new in zip((notes, warnings), relations_left_out(design, inspected.values(), notes + warnings)):
            said.extend(new)

    marker = timeline.markerPosition
    shared = share_steps(design, timeline, entries, owned, given,
                         lambda item, before: _roll(timeline, item, before, marker), warnings.append)
    root_is_part = bool(owned.get(component_key(root)) or items(getattr(root, 'bRepBodies', None))
                        or items(getattr(root, 'meshBodies', None)))
    progress.current().parts(len(again) if again is not None
                             else len({component_key(child) for _, _, child in parts}) + root_is_part)
    failed = {}  # document key -> why the part couldn't be read again
    for occurrence, row, child in parts:
        try:
            row['document'] = definition(child)
        except Exception as exc:
            refusals.append(f"Occurrence {occurrence.name}: {exc}")
            failed[definitions.get(component_key(child))] = str(exc) or type(exc).__name__
    if root_is_part:
        try:
            own = definition(root)
        except Exception as exc:
            if again is None:
                raise
            own = definitions[component_key(root)]
            failed[own] = str(exc) or type(exc).__name__
        occurrences.insert(0, dict(name=str(root.name), document=own,
            matrix_mm=IDENTITY.copy(), suppressed=False, visible=True, grounded=False))
    budget.run()
    for waiting, owner in unfinished:
        try:
            color_stored(waiting, owner)
        except Exception as exc:
            waiting['warnings'].append(f"{owner.name}: the colors of its stored shapes couldn't be read: {exc}")
        versions.share_texts(waiting)
    notes.extend(budget.notes())
    # A component whose bodies were moved into another one has no shape of its own, so what was
    # said about its steps has no use once that part has them.
    for key in took:
        above = documents.get(definitions.get(key))
        if above and not above['bodies']:
            above['warnings'][:] = [note for note in above['warnings'] if note.startswith('Info:')]
    # No step goes without a word: the ones whose component was never written, and the ones left
    # out of a component without bodies.
    written = {key for key, did in definitions.items() if did in documents}
    unwritten = {id(entry) for key, found in owned.items() if key not in written for entry in found}
    unwritten -= {id(entry) for key in written for entry in owned.get(key, [])}
    for entry in entries:
        if id(entry) in carried or getattr(entry, 'isSuppressed', False):
            continue
        if id(entry) in unwritten:
            warnings.append(_unwritten(entry))
        elif id(entry) in left_out:
            text = left_out[id(entry)]
            (notes if text.startswith('Info:') else warnings).append(text)
    note_stored_cost(warnings, stored_costs)
    warnings.extend(screen.notes())
    model = dict(schema=MODEL_SCHEMA, source=dict(app='fusion', app_version=str(app.version),
                 document=str(app.activeDocument.name)), units='mm', parameters=[], timeline=[],
                 bodies=[], warnings=notes + warnings, assembly=dict(documents=documents,
                     occurrences=occurrences, refusals=refusals, **(dict(joints=joints) if joints else {})))

    # Opening another document comes after everything that is read from the assembly.
    def reader(source):
        tl = timeline_of(source)
        marker = tl.markerPosition
        linked_owned, linked_given, said, linked_groups = {}, {}, ([], [], []), []
        entries_read = [tl.item(i) for i in range(marker)]
        for entry in entries_read:
            refuse_collapsed(entry)
        collect(entries_read, source.rootComponent, linked_owned, *said, linked_given, tl, linked_groups)
        # The assembly has dealt with the groups it saw; only one it could not see is news.
        known = {(document, name) for document, name, *_ in groups}
        for document, name, label, group, suppressed, _ in linked_groups:
            if (document, name) not in known:
                info, lost = no_shape_notes('RigidGroup', label, suppressed,
                                            'it could be read only in its own design')
                said[0].append(info)
                if lost:
                    said[1].append(lost)
        linked_shared = share_steps(source, tl, entries_read, linked_owned, linked_given,
                                    lambda item, before: _roll(tl, item, before, marker), said[1].append)

        # The entries made_above() looks up by identity are the ones collected.
        marked = ComponentTimeline(tl, entries_read)
        marked.count = marker
        linked_read_at = {}
        unread = []  # the parts that still get versions

        def read(component):
            entries = linked_owned.get(component_key(component), [])
            taken = steps_above(source, marked, linked_owned, linked_given, component, linked_read_at)
            if taken:
                entries = taken.entries
            elif not entries:
                made_above(source, marked, linked_owned, component)  # says why there are none
            above = taken.above if taken else None
            proxy = part_proxy(source, tl, entries, component, linked_given, linked_shared, above)
            proxy.screen = ScreenColors(picture_colors=screen.picture_colors)  # the assembly has told the colors that need a file
            proxy.mesh_volumes = meshes

            asked = None
            if again is not None:
                asked = again[documented[(component_key(component)[0][1], str(getattr(component, 'id', None)))]]

            def read_steps(reading):
                part = _extract_part(app, proxy, reading=reading, without=asked and asked['without'])
                why = taken.finish(part) if taken else None
                if why:
                    raise Unusable(why)
                drop_moved_out(source, part, component, linked_owned, marked, linked_read_at)
                return part
            first = versions.Reading()
            part = read_steps(first)
            if again is None and items(getattr(component, 'bRepBodies', None)):
                budget.add(part, component, first, read_steps)
            unread.append(part)
            return part, above

        def finish():
            """Called once every part of this design was read, while it is still open."""
            budget.run()
            if tl.count > marker:
                for part in unread:
                    for each in versions.every(part):
                        each['warnings'].append(f"{tl.count - marker} timeline features after the current timeline position are not part of the current body")
            unread.clear()
        read.finish = finish
        return read, said

    def open_linked(model):
        said_now = model['warnings']
        results, said, taken = read_linked(app, reopen, reader, said_now)
        said_now.extend(budget.notes())
        for row in reopen:
            outcome, value = results[row['did']]
            if outcome == 'part':
                value['source'].update(document=row['name'], design=row['design'])
                on_screen.settle(value, row['key'], row['name'])
                refuse_component_patterns(value)
                apply_looks(value['bodies'], row.get('looks', {}))
                if row.get('uneven'):
                    note = uneven_note(row['name'], row['uneven'])
                    for each in versions.every(value):
                        if note not in each['warnings']:
                            each['warnings'].append(note)
                hidden = row.get('hidden_sketches')
                if hidden is not None:
                    for item in [item for each in versions.every(value) for item in each['timeline']]:
                        # A profile taken from a face is no sketch of the design and stays hidden.
                        if item.get('kind') == 'sketch' and item['name'] != 'Model face profile':
                            item.pop('visible', None)
                            if item['name'] in hidden:
                                item['visible'] = False
                if row['stored'] and not all(item.get('kind') in STORED_ONLY for item in value['timeline']):
                    value['stored'] = row['stored']
                versions.share_texts(value)
                documents[row['did']] = value
                continue
            if outcome == 'closed':
                if row['warning']:
                    said_now.append(row['warning'])
                continue
            why = f"the linked design could not be used: {value}" if value else None
            if row['warning']:
                said_now.append(f"{row['warning']}; {why}" if why else row['warning'])
            elif why:
                documents[row['did']]['warnings'].append(f"Info: {row['name']}: {why}")
        # A component whose bodies were moved into another one has no shape of its own, so what
        # was said about its steps has no use once that part has them.
        for file_id, above, did in taken:
            from_above = documents.get(documented.get((file_id, above)))
            if from_above and not from_above['bodies'] and results[did][0] == 'part':
                from_above['warnings'][:] = [note for note in from_above['warnings'] if note.startswith('Info:')]
        # What was said about a design from inside the assembly gives way to what its own reading said.
        for file_id, new in said:
            for all_said, old in zip((said_now, refusals), said_by_file.get(file_id, ([], [], []))[1:]):
                for text in old:
                    if text in all_said:
                        all_said.remove(text)
            for all_said, opened in zip((said_now, said_now, refusals), new):
                all_said.extend(text for text in opened if text not in all_said)

    if reopen:
        later.append(open_linked)
    if again is not None:
        # Placements, joints, and what is to say about them are in the model of the first reading.
        found = dict(warnings=[], versions={}, failed={key: why for key, why in failed.items() if key in again})
        if reopen:
            later.append(lambda _: versions.collect(found, documents, again))
        else:
            versions.collect(found, documents, again)
        return found
    return model
