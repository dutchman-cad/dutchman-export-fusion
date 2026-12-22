"""Fusion native component definitions and parent-local placements in the shared schema."""
import math
from types import SimpleNamespace

from .common import component_key, items, native, type_name

CONSTRUCTION_KINDS = ('ConstructionPlane', 'ConstructionAxis', 'ConstructionPoint')
IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]


def matrix_mm(matrix):
    values = [float(v) for v in matrix.asArray()]
    if len(values) != 16 or not all(math.isfinite(v) for v in values):
        raise ValueError("occurrence transform is not a finite 4x4 matrix")
    if any(abs(values[i] - v) > 1e-9 for i, v in zip((12, 13, 14, 15), (0, 0, 0, 1))):
        raise ValueError("occurrence transform is not affine row-major")
    # SolidCraft placements must be rigid, not scaled or reflected.
    for i in range(3):
        for j in range(3):
            dot = sum(values[k*4+i] * values[k*4+j] for k in range(3))
            if abs(dot - (1 if i == j else 0)) > 1e-7:
                raise ValueError("occurrence transform is not rigid")
    a, b, c, _, d, e, f, _, g, h, i = values[:11]
    if abs(a*(e*i-f*h)-b*(d*i-f*g)+c*(d*h-e*g)-1) > 1e-7:
        raise ValueError("occurrence transform is reflected")
    for i in (3, 7, 11):
        values[i] *= 10
    return values[:12]


def _suppressed(occurrence):
    """Fusion states it on the occurrence's timeline entry; the occurrence itself has no flag."""
    if getattr(occurrence, 'isSuppressed', False):
        return True
    try:
        return bool(getattr(occurrence.timelineObject, 'isSuppressed', False))
    except (AttributeError, RuntimeError):  # no timeline entry of its own
        return False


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


def extract_assembly(app, design):
    from .model import _extract_part, MODEL_SCHEMA
    root = design.rootComponent
    documents, refusals, definitions = {}, [], {}
    notes = []
    warnings = []
    timeline = design.timeline
    entries = [timeline.item(i) for i in range(timeline.count)]
    # Component maps cross document boundaries; sketch and entity token maps in
    # each extracted part remain local to that document and still use token().
    owned = {}

    def collect(entries, owner_root):
        for entry in entries:
            if getattr(entry, 'isGroup', False):
                notes.append(f"Info: {owner_root.name}/{entry.name}: timeline group skipped")
                continue
            try:
                entity = native(entry.entity)
                kind = type_name(entity)
                if kind in ('Occurrence', 'Joint', 'AsBuiltJoint', 'JointOrigin'):
                    notes.append(f"Info: {owner_root.name}/{entry.name}: {kind} timeline item skipped; placements and joints read separately")
                    continue
                if kind == 'MirrorFeature':
                    selections = items(entity.inputEntities)
                    if selections and all(type_name(e) == 'Occurrence' for e in selections):
                        # Component mirrors create occurrences with their own component
                        # bodies. contents() exports those evaluated placements; this
                        # timeline entry must not be replayed as a part geometry edit.
                        # Mixed body/component inputs still need geometry extraction.
                        notes.append(f"Info: {entry.name}: mirror of components skipped; the mirrored components are exported as their own parts")
                        continue
                if kind == 'Snapshot':
                    notes.append(f"Info: {entry.name}: captured position skipped; occurrence positions are read from the occurrences")
                    continue
                if kind in ('ConstructionAxis', 'ConstructionPoint'):
                    notes.append(f"Info: {entry.name}: {kind} skipped; the model schema has no construction item for it")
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
                    refusals.append(f"{entry.name}: timeline feature has no component owner; timeline item refused: component owner is unavailable")
                    continue
                owned.setdefault(component_key(owner), []).append(entry)
            except Exception as exc:
                warnings.append(f"{entry.name}: timeline item refused: component ownership is unavailable: {exc}")

    collect(entries, root)
    external_designs = {}
    unreadable = set()

    def source_design(component):
        # Use document identity rather than Fusion wrapper identity to deduplicate links.
        key = component_key(component)[0]
        try:
            source = component.parentDesign
            if source is design or key == component_key(root)[0]:
                return design, timeline, False
            if key not in external_designs:
                external_designs[key] = None
                tl = source.timeline
                linked_entries = [tl.item(i) for i in range(tl.count)]
                collect(linked_entries, source.rootComponent)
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
            warnings.append(f"{component.name} is linked from another design and its features could not be read; open that design once and export again.")
        return design, timeline, True

    def definition(component):
        key = component_key(component)
        if key in definitions:
            return definitions[key]
        did = f"c{len(definitions) + 1}"
        definitions[key] = did
        source, source_timeline, read_only = source_design(component)
        proxy = SimpleNamespace(timeline=ComponentTimeline(source_timeline, owned.get(key, [])),
                                allComponents=[component],
                                userParameters=getattr(source, 'userParameters', []),
                                allParameters=getattr(source, 'allParameters', []))
        proxy.findEntityByToken = getattr(source, 'findEntityByToken', lambda _: [])
        try:
            documents[did] = _extract_part(app, proxy, read_only=read_only)
        except Exception as exc:
            if read_only:
                unreadable.add(key)
            from .common import Context
            from .features import extract_base
            ctx = Context()
            try:
                if read_only:
                    raise RuntimeError("linked history unavailable")
                stored = extract_base(SimpleNamespace(bodies=component.bRepBodies,
                    parentComponent=component), 'stored', str(component.name), False, ctx)
                history, outcome = [stored], 'kept as stored geometry'
            except Exception as stored_error:
                history, outcome = [], f'left native: {stored_error}'
            documents[did] = dict(schema=MODEL_SCHEMA, source={}, units='mm',
                parameters=[], timeline=history, bodies=[],
                warnings=[f'{component.name}: component unreadable: {exc}; {outcome}'])
        part = documents[did]
        if not read_only and not part['timeline'] and items(getattr(component, 'bRepBodies', None)):
            # A component mirror gives its copy bodies without any feature in that component.
            # Its shape has no other source, so a part without steps would come out empty.
            from .common import Context
            from .features import extract_base
            try:
                part['timeline'] = [extract_base(SimpleNamespace(bodies=component.bRepBodies,
                    parentComponent=component), 'stored', str(component.name), False, Context())]
                part['warnings'].append(f'{component.name}: no feature of its own makes its bodies; kept as stored geometry')
            except Exception as exc:
                part['warnings'].append(f'{component.name}: no feature of its own makes its bodies, and their shape could not be exported: {exc}; it is left empty')
        documents[did]['source']['document'] = str(component.name)
        if read_only:
            documents[did]['source']['linked'] = True
            stopped = next((item for item in documents[did]['timeline']
                            if item.get('kind') == 'unsupported' and not item.get('suppressed')), None)
            # A linked part can get its bodies from a component mirror: no steps, nothing refused.
            stepless = not documents[did]['timeline'] and bool(items(getattr(component, 'bRepBodies', None)))
            if key in unreadable or stopped or stepless:
                from .common import Context
                from .bodies import extract_bodies
                from .features import extract_meshes
                ctx = Context()
                reason = (f"{stopped['name']}: {stopped.get('reason', 'unreadable feature')}"
                          if stopped else 'source design could not be read' if key in unreadable
                          else 'no feature of its own makes its bodies')
                history = []
                try:
                    history = [export_linked_shape(design, component)]
                    failures = history[0].pop('body_failures', [])
                    if failures:
                        reason += '; ' + '; '.join(failures)
                except Exception as exc:
                    reason += f'; BRep export unavailable: {exc}'
                meshes = extract_meshes(component, ctx)
                history.extend(meshes)
                bodies = extract_bodies(proxy, ctx)
                bodies.extend(dict(name=m['body_name'], visible=m['visible'], kind='mesh') for m in meshes)
                outcome = ('kept as stored geometry (final shape)' if history else
                           'left empty: no readable body could be exported')
                documents[did].update(timeline=history, bodies=bodies if history else [],
                    warnings=[f'{component.name}: linked; {outcome}; {reason}'])
                warnings[:] = [w for w in warnings if not w.startswith(
                    f"{component.name} is linked from another design")]

        # Assembly occurrences are exported at their evaluated placements. Replaying
        # their pattern as a part edit would duplicate instances and lose identity.
        for item in documents[did]['timeline']:
            if item.get('parameters', {}).get('components'):
                item.update(kind='unsupported', reason=(
                    item['name'] + ': circular pattern Occurrence selections: '
                    'generated occurrence identities are unavailable; cannot replay '
                    'a component pattern alongside evaluated assembly placements'))

        return did

    inspected = set()
    joints = []

    def inspect(component):
        key = component_key(component)
        if key in inspected:
            return
        inspected.add(key)
        from .joints import extract_joint
        for collection in ('joints', 'asBuiltJoints'):
            for joint in items(getattr(component, collection, None)):
                try:
                    if getattr(joint, 'isSuppressed', False):
                        notes.append(f"Info: {component.name}/{joint.name}: suppressed joint skipped")
                        continue
                    if component is not root:
                        raise ValueError('nested-component joint frames require placement context')
                    joints.append(extract_joint(joint, collection == 'asBuiltJoints'))
                except Exception as exc:
                    notes.append(f"Info: {component.name}/{joint.name}: origin frames, limits and offsets: {exc}; skipped")
        for joint_origin in items(getattr(component, 'jointOrigins', None)):
            # A joint origin is the frame joints reference; derive it once so one that cannot be
            # read exactly is still refused by name.
            try:
                from .joints import origin
                origin(joint_origin, SimpleNamespace(name=component.name))
            except Exception as exc:
                notes.append(f"Info: {component.name}/{joint_origin.name}: JointOrigin frame: {exc}; skipped")

    # Reading a part rolls the timeline back, and that puts posed joints back to rest. So every
    # placement and joint is read first, and the parts afterwards.
    parts = []

    def contents(component, ancestry, nested_in=False):
        key = component_key(component)
        if key in ancestry:
            raise ValueError(f"{component.name}: cyclic component hierarchy")
        source_design(component)
        inspect(component)
        rows = []
        for occurrence in items(getattr(component, 'occurrences', None)):
            row = dict(name=str(occurrence.name),
                       suppressed=_suppressed(occurrence),
                       visible=bool(occurrence.isLightBulbOn),
                       # Fusion has no isGrounded for a sub-component occurrence; only the top level can be.
                       grounded=False if nested_in else bool(occurrence.isGrounded))
            rows.append(row)
            try:
                row['matrix_mm'] = matrix_mm(occurrence.transform2)
                child = occurrence.component
                nested = contents(child, ancestry | {key}, True)
                has_part = bool(owned.get(component_key(child))) or bool(items(getattr(child, 'bRepBodies', None))) or bool(items(getattr(child, 'meshBodies', None)))
                if nested:
                    row['children'] = nested
                    if has_part:
                        own = dict(name=str(child.name) + ' geometry', matrix_mm=IDENTITY.copy(),
                                   suppressed=False, visible=True, grounded=False)
                        row['children'].insert(0, own)
                        parts.append((occurrence, own, child))
                else:
                    parts.append((occurrence, row, child))
            except Exception as exc:
                rows.remove(row)
                refusals.append(f"{component.name}/Occurrence {occurrence.name}: {exc}; left native")
        return rows

    occurrences = contents(root, set())
    for occurrence, row, child in parts:
        try:
            row['document'] = definition(child)
        except Exception as exc:
            refusals.append(f"Occurrence {occurrence.name}: {exc}")
    if owned.get(component_key(root)) or items(getattr(root, 'bRepBodies', None)) or items(getattr(root, 'meshBodies', None)):
        occurrences.insert(0, dict(name=str(root.name), document=definition(root),
            matrix_mm=IDENTITY.copy(), suppressed=False, visible=True, grounded=False))
    return dict(schema=MODEL_SCHEMA, source=dict(app='fusion', app_version=str(app.version),
                document=str(app.activeDocument.name)), units='mm', parameters=[], timeline=[],
                bodies=[], warnings=notes + warnings, assembly=dict(documents=documents,
                    occurrences=occurrences, refusals=refusals, **(dict(joints=joints) if joints else {})))


def export_linked_shape(host, component):
    """Copy native bodies, with no occurrence transform, into a host-only scratch component.

    Direct component STEP export is the alternative when Fusion can guarantee that
    it excludes nested components. Copies keep nested definitions separate here.
    """
    import os
    import tempfile
    bodies = items(component.bRepBodies)
    if not bodies:
        raise ValueError('no readable BRep body')
    import adsk.core
    import adsk.fusion
    temporary = host.rootComponent.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    base = None
    try:
        isolated = temporary.component
        # A design without a timeline has no base features; its bodies are added directly.
        direct = getattr(getattr(adsk.fusion, 'DesignTypes', None), 'DirectDesignType', None)
        if direct is None or getattr(host, 'designType', None) != direct:
            base = isolated.features.baseFeatures.add()
            base.startEdit()
        names, failures = [], []
        for body in bodies:
            try:
                copied = adsk.fusion.TemporaryBRepManager.get().copy(native(body))
                if base:
                    isolated.bRepBodies.add(copied, base)
                else:
                    isolated.bRepBodies.add(copied)
                names.append(str(body.name))
            except Exception as exc:
                failures.append(f"{getattr(body, 'name', 'Body')}: body unreadable: {exc}")
        if not names:
            raise ValueError('; '.join(failures))
        if base:
            base.finishEdit()
            base = None
        # Fusion drops a name given during the edit, and it changes one that another body
        # still has. So free every default name first, then give the real ones.
        copies = items(isolated.bRepBodies)
        if len(copies) != len(names):
            raise ValueError(f'{len(names)} bodies copied, {len(copies)} found')
        for index, copy in enumerate(copies):
            copy.name = f'dutchman-{index}'
        for copy, name in zip(copies, names):
            copy.name = name
        with tempfile.TemporaryDirectory(prefix='linked-step-') as directory:
            path = os.path.join(directory, 'shape.step')
            manager = host.exportManager
            if not manager.execute(manager.createSTEPExportOptions(path, isolated)):
                raise ValueError('STEP export failed')
            with open(path, encoding='utf-8') as stream:
                text = stream.read()
        return dict(id='stored', name=str(component.name), kind='base_step', suppressed=False,
                    step_bodies=[dict(name=names[0], names=names, step_text=text)],
                    body_failures=failures)
    finally:
        try:
            if base is not None:
                base.finishEdit()
        finally:
            temporary.deleteMe()
