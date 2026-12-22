"""Walks the timeline and builds the neutral model."""

from . import features
from .bodies import extract_bodies
from .common import NOT_CARRIED_OVER, Context, component_key, native, no_shape_notes, type_name
from .parameters import extract_parameters
from .sketch import extract_sketch

MODEL_SCHEMA = "dutchman-export.model/1"

_FEATURES = {
    "AssemblyConstraintSet": features.extract_assembly_constraints,
    "ExtrudeFeature": features.extract_extrude,
    "RevolveFeature": features.extract_revolve,
    "SweepFeature": features.extract_sweep,
    "FilletFeature": features.extract_fillet,
    "ShellFeature": features.extract_shell,
    "ChamferFeature": features.extract_chamfer,
    "Joint": features.extract_joint,
    "AsBuiltJoint": features.extract_joint,
    "HoleFeature": features.extract_hole,
    "ConstructionPlane": features.extract_plane,
    "BaseFeature": features.extract_base,
    "Occurrence": features.extract_occurrence,
    "MirrorFeature": features.extract_mirror,
    "RectangularPatternFeature": features.extract_rectangular_pattern,
    "CircularPatternFeature": features.extract_circular_pattern,
    "MoveFeature": features.extract_move,
    "SplitBodyFeature": features.extract_split,
    "SplitFaceFeature": features.extract_split_face,
    "RemoveFeature": features.extract_remove,
}

_FEATURES["PathPatternFeature"] = features.extract_path_pattern

_FEATURES["ThickenFeature"] = features.extract_thicken
_FEATURES["RuleFilletFeature"] = features.extract_rule_fillet


_FEATURES.update({"LoftFeature": features.extract_loft,
                  "RibFeature": features.extract_rib, "WebFeature": features.extract_web})

_FEATURES["FlangeFeature"] = features.extract_sheet_flange
_FEATURES["ContourFlangeFeature"] = features.extract_sheet_contour
_FEATURES["HemFeature"] = features.extract_sheet_hem
for _sheet_type in features.SHEET_METAL_REFUSALS:
    _FEATURES[_sheet_type] = features.refuse_sheet_metal

def _unsupported(tid, name, suppressed, fusion_type):
    return {
        "id": tid, "name": name, "kind": "unsupported",
        "suppressed": suppressed, "fusion_type": fusion_type,
    }


# These hold their own evaluated result, or are refused or skipped whatever the timeline shows, so
# they read the same at the end of the timeline. Every other type reads faces, edges, points,
# profiles, or bodies, which later features can change or consume.
_READS_NO_GEOMETRY = {"Sketch", "ConstructionPlane", "Joint", "AsBuiltJoint", "Occurrence",
                      *features.SHEET_METAL_REFUSALS}

# Read with the marker just after the feature, because they need the feature's own result.
_READ_AFTER = {"Sketch", "ConstructionPlane", "BaseFeature", "BoxFeature", "CylinderFeature",
               "SphereFeature", "TorusFeature"}


def _roll(timeline, obj, before, marker):
    """Roll to just before or just after `obj`. Fusion refuses some rolls from a rolled-back
    position, so a refused one is tried once more from the user's marker. Returns whether it
    worked; after a refusal the marker is back at the user's position when Fusion allows it."""
    for _ in range(2):
        try:
            if obj.rollTo(before) is not False:
                return True
        except RuntimeError:
            pass
        try:
            timeline.markerPosition = marker
        except RuntimeError:
            return False  # the export guard restores the marker, or says that it couldn't
    return False


def _roll_after(timeline, obj, marker, what):
    """Roll to just after `obj` to read `what` from its result. At any other position it would be
    read from the finished design, so the feature is refused instead."""
    if not _roll(timeline, obj, False, marker):
        raise features.Unsupported(f"Fusion couldn't roll its timeline to just after this feature, "
                                   f"so {what} can't be read")


def _face_seeds(timeline, obj, marker, pattern, earlier, read_only):
    """The features that made exactly the faces `pattern` repeats, or () when it repeats none.
    The marker is just before the pattern, and is there again afterward."""
    faces = features.selected_pattern_faces(pattern)
    if not faces:
        return ()
    if read_only:
        raise features.Unsupported("pattern of faces: a linked design's timeline isn't rolled, "
                                   "so the features that made the faces can't be checked")
    component = getattr(pattern, "parentComponent", None)
    if component is not None:
        key = component_key(component)
        earlier = [step for step in earlier if getattr(step[1], "parentComponent", None) is None
                   or component_key(step[1].parentComponent) == key]
    makers = features.face_makers(faces, earlier)
    for (made_by, feature, entry), now in makers:
        _roll_after(timeline, made_by, marker, f"the faces {entry['name']} made")
        features.check_faces_unchanged(feature, entry["name"], now)
    if not _roll(timeline, obj, True, marker):
        raise features.Unsupported("Fusion couldn't roll its timeline back to just before this pattern")
    return [feature for (_, feature, _), _ in makers]


def _extract_timeline(design, ctx, marker, *, read_only=False):
    # Linked designs are evaluated at their own end; never roll their timeline.
    timeline = []
    done = []  # what face patterns can repeat: (timeline object, feature, exported entry)
    tl = design.timeline
    n = 0
    rolled_back = 0
    for i in range(tl.count):
        tobj = tl.item(i)
        # A group is a folder in the timeline; its features are listed as items of their own.
        if bool(getattr(tobj, "isGroup", False)):
            continue
        if i >= marker:
            rolled_back += 1
            ctx.warn(f"{tobj.name}: rolled back past the timeline marker; not part of the current body")
            continue
        n += 1
        tid = f"t{n}"
        name = str(tobj.name)
        suppressed = bool(getattr(tobj, "isSuppressed", False))
        try:
            entity = native(tobj.entity)
            ftype = type_name(entity) or "Unknown"
        except Exception as exc:
            entry = _unsupported(tid, name, suppressed, "Unknown")
            entry["reason"] = "Fusion timeline entity could not be read"
            timeline.append(entry)
            ctx.warn(f"{name}: its timeline entry could not be read: {exc}")
            continue
        try:
            if (ftype in _FEATURES or ftype == "Sketch") and not suppressed:
                before = ftype not in _READ_AFTER
                if not read_only and not _roll(tl, tobj, before, marker):
                    if ftype not in _READS_NO_GEOMETRY:
                        raise features.Unsupported(
                            f"Fusion couldn't roll its timeline to just {'before' if before else 'after'} "
                            "this feature, so its geometry can't be read as it was there")
                    ctx.warn(f"Info: {name}: Fusion couldn't roll its timeline to this item; "
                             "it was read at the timeline marker, where it is the same")
            if ftype == "Sketch":
                entry = extract_sketch(entity, tid, name, suppressed, ctx)
                timeline.append(entry)
                ctx.sketch_entries[tid] = entry
            elif ftype in ("JointOrigin", "Joint", "AsBuiltJoint", "Snapshot", "ConstructionAxis", "ConstructionPoint"):
                ctx.warn(f"Info: {name}: {ftype} carries no geometry; skipped")
                # A joint origin only defines a frame for joints (read where a joint uses it);
                # it makes no geometry, so the part path has nothing to translate.
                n -= 1
                continue
            elif ftype in NOT_CARRIED_OVER:
                for note in no_shape_notes(ftype, name, suppressed):
                    if note:
                        ctx.warn(note)
                n -= 1
                continue
            elif ftype in _FEATURES:
                if ftype in ("ExtrudeFeature", "RevolveFeature", "SweepFeature"):
                    from .common import items
                    for profile in items(getattr(entity, "profile", None)):
                        parent = getattr(profile, "parentSketch", None)
                        if parent is not None and ctx.resolve(ctx.sketch_ids, parent) is None:
                            sid = tid + "_profile"
                            snapshot = extract_sketch(parent, sid, str(parent.name), False, ctx)
                            timeline.append(snapshot)
                            ctx.sketch_entries[sid] = snapshot
                if ftype == "SweepFeature" and not suppressed:
                    # A path sketch may not have its own earlier timeline entry.
                    for index, path_entry in enumerate(items(entity.path)):
                        curve = getattr(path_entry, "entity", None)
                        parent = getattr(curve, "parentSketch", None)
                        if parent is not None and ctx.resolve(ctx.sketch_ids, parent) is None:
                            sid = f"{tid}_path_{index + 1}"
                            snapshot = extract_sketch(parent, sid, str(parent.name), False, ctx)
                            timeline.append(snapshot)
                            ctx.sketch_entries[sid] = snapshot
                options = {}
                if ftype in ("RectangularPatternFeature", "CircularPatternFeature") and not suppressed:
                    options["seeds"] = _face_seeds(tl, tobj, marker, entity, done, read_only)
                entry = _FEATURES[ftype](entity, tid, name, suppressed, ctx, **options)
                for snapshot in entry.pop("_path_sketches", []):
                    timeline.append(snapshot)
                    ctx.sketch_entries[snapshot["id"]] = snapshot
                if "body_name" in entry and not suppressed:
                    # Rolled to just before the feature, it has no bodies yet: read the body it
                    # makes with the marker just after it, so later targets can name that body.
                    if not read_only:
                        _roll_after(tl, tobj, marker, "the name of the body it makes")
                    entry["body_name"] = features._body_name(entity)
                if entry.pop("_ends_on_model", False) and not suppressed:
                    if not read_only:
                        _roll_after(tl, tobj, marker, "where its through-all side ends")
                    features.fill_through_all_end(entity, entry)
                if entry.get("kind") == "sheet_face" and not suppressed:
                    # The sheet metal rule may only exist once the base flange has been made.
                    if not read_only:
                        _roll_after(tl, tobj, marker, "its sheet metal rule")
                    features.fill_sheet_face_rule(entity, entry)
                    ctx.sheet_bases.append(entry)
                    if not hasattr(ctx, 'sheet_rule_records'):
                        ctx.sheet_rule_records = {}
                    ctx.sheet_rule_records[entry['id']] = features._rule_signature(features._sheet_rule(entity))
                if entry.get("kind") == "sheet_contour" and not suppressed:
                    if not read_only:
                        _roll_after(tl, tobj, marker, "its sheet metal rule")
                    features.fill_sheet_contour_rule(entity, entry)
                if "_width" in entry and not suppressed:
                    # The bend the width is measured from only exists after the feature.
                    if not read_only:
                        _roll_after(tl, tobj, marker, "its flange width")
                    features.fill_sheet_flange_width(entity, entry, ctx)
                entry.pop("_width", None)
                check = entry.pop("_pattern", None)
                others = []
                if check and suppressed and check["needs_proof"]:
                    raise features.Unsupported("a suppressed pattern has no instances that show which way it runs")
                if check and not suppressed:
                    # Only its instances show which way a pattern along an edge runs.
                    if check["needs_proof"] and not read_only:
                        _roll_after(tl, tobj, marker, "where its instances are")
                    if check["needs_proof"] or read_only or _roll(tl, tobj, False, marker):
                        others = features.settle_pattern(entity, entry, check)
                named = entry.get("features") or entry.get("parameters", {}).get("features") or []
                split = [n for n in named if n in ctx.split_patterns]
                if split:
                    raise features.Unsupported(f"it repeats {split[0]}, a symmetric pattern that is exported in two halves")
                if entry.get("kind") == "split" and not suppressed:
                    if not read_only:
                        _roll_after(tl, tobj, marker, "the bodies it makes")
                    entry["result_bodies"] = features.split_result_bodies(entity)
                timeline.append(entry)
                if others:
                    timeline.extend(others)
                    ctx.split_patterns.add(name)
            else:
                entry = _unsupported(tid, name, suppressed, ftype)
                entry["reason"] = f"{ftype}: no geometry-preserving timeline translation is available"
                timeline.append(entry)
                ctx.warn(f"{name}: {ftype} is not supported yet")
        except features.Unsupported as why:
            entry = _unsupported(tid, name, suppressed, ftype)
            # Most refusals already start with "<type> <name>: "; never repeat it.
            reason, lead = str(why), f"{ftype} {name}: "
            entry["reason"] = reason if reason.startswith(lead) else lead + reason
            timeline.append(entry)
            ctx.warn(f"{name}: {ftype} skipped: {why}")
        except Exception as exc:  # one bad feature must not lose the rest
            entry = _unsupported(tid, name, suppressed, ftype)
            entry["reason"] = f"{ftype}: Fusion could not provide the evaluated feature geometry"
            timeline.append(entry)
            ctx.warn(f"{name}: {ftype} could not be read: {exc}")
        if not suppressed:
            done.append((tobj, entity, entry))
    if rolled_back:
        ctx.warn(f"{rolled_back} timeline features after the marker are not part of the current body")
    return timeline


def extract_timeline(design, ctx):
    timeline = design.timeline
    marker = timeline.markerPosition
    if marker == 0 and timeline.count:
        raise ValueError("timeline marker is at the very start: nothing to export; move the marker forward and export again")
    try:
        entries = _extract_timeline(design, ctx, marker)
    except BaseException:
        try:
            timeline.markerPosition = marker
        except RuntimeError:
            pass  # keep the first error; the export guard restores the marker, or says that it couldn't
        raise
    # The bodies are measured next, so an export can't go on from another position.
    timeline.markerPosition = marker
    if timeline.markerPosition != marker:
        raise RuntimeError("Fusion didn't put the timeline marker back after the features were read")
    return entries


def _extract_part(app, design, *, read_only=False):
    """Return the neutral model of `design` as a dict."""
    from .common import items
    ctx = Context()
    ctx.design = design
    ctx.read_only = read_only
    try:
        parameters = extract_parameters(design)
    except Exception as exc:
        parameters = []
        ctx.warn(f"parameters: {exc}; left native")
    timeline = (_extract_timeline(design, ctx, design.timeline.count, read_only=True)
                if read_only else extract_timeline(design, ctx))
    bodies = extract_bodies(design, ctx)
    refused = [item for item in timeline if item.get("kind") == "unsupported"
               and not item.get("suppressed")]
    if refused:
        from types import SimpleNamespace
        from .common import items
        stored = []
        for component in items(design.allComponents):
            try:
                stored.append(features.extract_base(SimpleNamespace(
                    bodies=component.bRepBodies, parentComponent=component),
                    f"stored{len(stored) + 1}", str(component.name), False, ctx))
                outcome = "kept as stored geometry"
            except Exception as exc:
                outcome = f"left native; stored geometry unavailable: {exc}"
            for item in refused:
                ctx.warn(f"{getattr(component, 'name', 'Component')}/{item['name']}: {item.get('reason', 'unreadable feature')}; {outcome}")
        # Never replay a partial feature history alongside the evaluated final shape.
        if stored:
            timeline = stored
    for component in items(design.allComponents):
        for mesh in features.extract_meshes(component, ctx):
            timeline.append(mesh)
            bodies.append({"name": mesh["body_name"], "visible": mesh["visible"], "kind": "mesh"})
    try:
        document = str(app.activeDocument.name)
    except Exception:
        document = ""
    return {
        "schema": MODEL_SCHEMA,
        "source": {"app": "fusion", "app_version": str(app.version), "document": document},
        "units": "mm",
        "parameters": parameters,
        "timeline": timeline,
        "bodies": bodies,
        "warnings": ctx.warnings,
    }


def extract_design(app, design):
    """Keep the part path unchanged unless the root contains occurrences."""
    from .common import items
    root = getattr(design, "rootComponent", None)
    if root is None and hasattr(design, "rootComponent"):
        raise ValueError("No root component. Open a readable Fusion design and export again.")
    if not items(getattr(root, "occurrences", None)):
        return _extract_part(app, design)
    from .assembly import extract_assembly
    return extract_assembly(app, design)

_FEATURES["CombineFeature"] = features.extract_combine
_FEATURES["OffsetFacesFeature"] = features.extract_offset_faces
# Explicit readers supersede the fallback refusal handlers.
_FEATURES.update(ThreadFeature=features.extract_thread, CoilFeature=features.extract_coil,
                 EmbossFeature=features.extract_emboss, DraftFeature=features.extract_draft)


_FEATURES["PressPullFeature"] = features.extract_press_pull

_FEATURES["DeleteFaceFeature"] = features.extract_delete_faces

_FEATURES.update(BoxFeature=features.extract_box,
                 CylinderFeature=features.extract_primitive,
                 SphereFeature=features.extract_primitive,
                 TorusFeature=features.extract_primitive)
