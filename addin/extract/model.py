"""Walks the timeline and builds the neutral model."""

import copy
import os
import re

from . import (boundary_fill, chamfer_sides, combine_across, contour_flange, describe, draft_faces, emboss,
               extrude_ends, extrude_taper, face_moves, face_split, failed_step, features, flange_options,
               formulas, full_round, loft_ends, mirror_proof, object_end, path_patterns, placed_copies,
               places, primitive_operation, progress, region, surfaces, sweep_kinds, thickening, thin_walls,
               threads, through_side, unpicked_mirror, unpicked_blend, unpicked_offset, unread, versions, walls)
from .bodies import extract_bodies, extract_surface_bodies
from .common import (DIRECT, NOT_CARRIED_OVER, Context, component_key, is_direct, native, no_shape_notes,
                     refuse_collapsed, timeline_of, type_name)
from .parameters import extract_parameters
from .sketch import extract_sketch, mark_hidden_sketches
from .start_shape import SKIP, StartShapes, _named_sketches

MODEL_SCHEMA = "dutchman-export.model/1"

_FEATURES = {
    "AssemblyConstraintSet": features.extract_assembly_constraints,
    "ExtrudeFeature": features.extract_extrude,
    "RevolveFeature": features.extract_revolve,
    "SweepFeature": features.extract_sweep,
    "FilletFeature": unpicked_blend.extract_fillet,
    "ShellFeature": unpicked_blend.extract_shell,
    "ChamferFeature": unpicked_blend.extract_chamfer,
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
    "SplitFaceFeature": face_split.extract_split_face,
    "RemoveFeature": features.extract_remove,
}

_FEATURES["PathPatternFeature"] = path_patterns.extract

_FEATURES["ThickenFeature"] = features.extract_thicken
# Fusion gives Move Face and some other direct edits only as a plain Feature.
_FEATURES["Feature"] = face_moves.extract_face_move
_FEATURES["RuleFilletFeature"] = features.extract_rule_fillet


_FEATURES.update({"LoftFeature": features.extract_loft,
                  "RibFeature": features.extract_rib, "WebFeature": features.extract_web})

_FEATURES["FlangeFeature"] = features.extract_sheet_flange
_FEATURES["ContourFlangeFeature"] = contour_flange.read
_FEATURES["HemFeature"] = features.extract_sheet_hem
for _sheet_type in features.SHEET_METAL_REFUSALS:
    _FEATURES[_sheet_type] = features.refuse_sheet_metal


def _place(exc):
    """The exporter's line that was reading, as " (features.py:12)". Fusion's message doesn't say."""
    folder, place, trace = os.path.dirname(__file__), "", exc.__traceback__
    while trace:
        file = trace.tb_frame.f_code.co_filename
        if os.path.dirname(file) == folder:
            place = f" ({os.path.basename(file)}:{trace.tb_lineno})"
        trace = trace.tb_next
    return place


# What Fusion marks a feature with, by its health: WarningFeatureHealthState and ErrorFeatureHealthState.
_MARKED = {1: "a warning", 2: "an error"}
_NOT_COMPUTED = "Fusion has not computed it"


def _fusion_problem(tobj):
    """What Fusion itself says is wrong with a feature it could not read, or "". A feature whose
    profile, face, or body is gone from the design still shows its old shape, from Fusion's cache."""
    try:
        state = int(tobj.healthState)
    except Exception:
        return ""
    if state == 4:  # RolledBackFeatureHealthState
        return _NOT_COMPUTED
    if state not in _MARKED:
        return ""
    try:
        text = str(tobj.errorOrWarningMessage or "")
    except Exception:
        text = ""
    lines = []
    for line in re.split(r"<[^<>]*>", text):
        line = " ".join(line.split()).rstrip(".")
        if line and line not in lines:
            lines.append(line)
    said = ". ".join(lines)
    if len(said) > 300:
        said = said[:300].rsplit(" ", 1)[0] + " ..."
    return "Fusion marks it with " + _MARKED[state] + (f': "{said}"' if said else "")


def _troubles(timeline, marker):
    """What Fusion says about each step before the marker that it marks with a warning or an error,
    by its place in the timeline. Asked before the marker moves, because Fusion states a step's
    health only where it is computed."""
    said = {i: _fusion_problem(timeline.item(i)) for i in range(min(timeline.count, marker))}
    return {i: words for i, words in said.items() if words}


def _says_failed(said):
    """Whether the words of `_fusion_problem` are about an error, not a warning."""
    return said.partition(":")[0].endswith(_MARKED[2])


def _says_profile_lost(said):
    """Whether Fusion's words say that a step lost one of its profiles. Such a step still shows the
    shape the profile gave, from Fusion's cache, but names only the profiles that are left.

    Fusion writes its words in the user's language and gives no code beside them, so this only
    knows English. In any language, `features.side_without_curve` finds an extrude with straight
    sides that lost a profile. A revolve, sweep, loft, or drafted or thin extrude has no such sign:
    outside English it is exported with the profiles that are left."""
    return re.search(r"\bprofile\b[^.]*\b(missing|lost)\b", said, re.IGNORECASE) is not None


def _lost_profile(said):
    return features.Unsupported("one of its profiles is gone, and Fusion shows what it made from its cache; "
                                f"{said}. Repair it in Fusion and export again to keep this step")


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

# These take sketch profiles, of which the feature names only those that still exist.
_TAKES_PROFILES = {"ExtrudeFeature", "RevolveFeature", "SweepFeature", "LoftFeature"}

# Read with the marker just after the feature, because they need the feature's own result.
_READ_AFTER = {"Sketch", "ConstructionPlane", "BaseFeature", "BoxFeature", "CylinderFeature",
               "SphereFeature", "TorusFeature", "CopyPasteBody"}


def _roll(timeline, obj, before, marker):
    """Roll to just before or just after `obj`. Fusion refuses some rolls from a rolled-back
    position, so a refused one is tried once more from the user's marker. Returns whether it
    worked; after a refusal the marker is back at the user's position when Fusion allows it."""
    for _ in range(2):
        _roll.moves += 1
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


_roll.moves = 0  # how often a timeline was rolled since Fusion loaded the add-in


def _roll_after(timeline, obj, marker, what):
    """Roll to just after `obj` to read `what` from its result. At any other position it would be
    read from the finished design, so the feature is refused instead."""
    if not _roll(timeline, obj, False, marker):
        raise features.Unsupported(f"Fusion couldn't roll its timeline to just after this feature, "
                                   f"so {what} can't be read")


def _face_seeds(timeline, obj, marker, pattern, earlier, read_only, what="pattern", tries=lambda why: False,
                ctx=None):
    from . import selected_faces
    if ctx is not None:
        ctx.face_pattern_read = True
        ctx.face_pattern_entry = (selected_faces.read(features.Reads(pattern), f't{ctx.place + 1}',
                                  str(getattr(obj, 'name', None) or getattr(pattern, 'name', 'Pattern')),
                                  False, ctx) if what == 'pattern' and not read_only else None)
    try:
        return _feature_face_seeds(timeline, obj, marker, pattern, earlier, read_only, what, tries, ctx)
    except features.Unsupported as why:
        trying = tries(str(why)) if ctx is not None and what == 'pattern' and not read_only else False
        if not trying or ctx.face_pattern_entry is None:
            raise
        if timeline is not None and not _roll(timeline, obj, True, marker):
            raise features.Unsupported(f"Fusion couldn't roll its timeline back to just before this {what}")
        ctx.face_pattern_only = True
        return ()


def _feature_face_seeds(timeline, obj, marker, pattern, earlier, read_only, what="pattern",
                        tries=lambda why: False, ctx=None):
    """The features that made exactly the faces `pattern` repeats, or () when it repeats none.
    The marker is just before the pattern, and is there again afterward. `what` says whether it is
    a pattern or a mirror."""
    faces = features.selected_pattern_faces(features.Reads(pattern))
    if not faces:
        return ()
    if read_only:
        raise features.Unsupported(f"{what} of faces: a linked design's timeline isn't rolled, "
                                   "so the features that made the faces can't be checked")
    # Refresh before reading even the component: the previous step's wrapper is stale here.
    earlier = [(made_by, native(made_by.entity), entry) for made_by, _, entry in earlier]
    component = getattr(pattern, "parentComponent", None)
    if component is not None:
        key = component_key(component)
        earlier = [step for step in earlier if getattr(step[1], "parentComponent", None) is None
                   or component_key(step[1].parentComponent) == key]
    moved = ctx.offset_makers if ctx is not None and what == "mirror" else None
    behind, rest = features.before_offsets(earlier, faces, moved) if moved else ([], faces)
    try:
        makers = features.face_makers(rest, earlier, what) if rest else []
    except features.Unsupported as refusal:
        from . import selected_holes, selected_volume
        try:
            recovered = (selected_holes.pattern(features.Reads(pattern), rest, f"t{ctx.place + 1}_faces", ctx)
                         if ctx is not None and not behind and what == "pattern" else None)
        except features.Unsupported:
            raise refusal from None
        if recovered is not None:
            if not tries(str(refusal)):
                raise
            ctx.face_hole_rows, seeds = recovered
            ctx.face_hole_refusal = str(refusal)
            return seeds
        recovered = selected_volume.read(rest, f"t{ctx.place + 1}_faces") if ctx is not None and not behind else None
        if recovered is not None and tries(str(refusal)):
            rows, seed = recovered
            ctx.face_volume_rows = rows
            return [seed]
        makers = features.face_makers(rest, earlier, what, tries) if rest else []
    for _, movers in behind:
        for step in movers:
            if all(step[2] is not known[2] for known, _ in makers):
                makers.append(((step[0], None, step[2]), []))
    if behind:
        ctx.repeated_offsets = [row for entry, _ in behind
                                for row in ctx.offset_rows.get(entry["id"], [entry])]
    for (made_by, _, entry), now in makers:
        _roll_after(timeline, made_by, marker, f"the faces {entry['name']} made")
        try:
            features.check_faces_unchanged(native(made_by.entity), entry["name"], now, what)
        except features.Unsupported as why:
            if not tries(str(why)):
                raise
    if not _roll(timeline, obj, True, marker):
        raise features.Unsupported(f"Fusion couldn't roll its timeline back to just before this {what}")
    return [native(made_by.entity) for (made_by, _, _), _ in makers]


def _settle_primitive(timeline, obj, marker, component, entry, operand, read_only):
    """Work out the operation of a primitive step from the part's bodies just after and just before
    it. The marker is just after it, and is there again afterward. Returns the bodies it changed."""
    if entry["suppressed"]:
        primitive_operation.refuse("the step is suppressed, so no body shows it")
    if read_only:
        primitive_operation.refuse("a linked design's timeline isn't rolled, so the bodies before it can't be read")
    if component is None:
        primitive_operation.refuse("it isn't known which component's bodies it changes")
    after = primitive_operation.read_bodies(component, "after")
    if not _roll(timeline, obj, True, marker):
        primitive_operation.refuse("Fusion couldn't roll its timeline to just before it to read the bodies there")
    before = primitive_operation.read_bodies(component, "before")
    changed = primitive_operation.settle(entry, operand, before, after)
    _roll_after(timeline, obj, marker, "its result")
    return changed


def _append_sketch(timeline, row, ctx):
    """Add a sketch. One that a step already has under this id was read first and is out of use: an extrude
    can have its profile's sketch, and then take its outline from the faces it left."""
    more = row.pop("_more_sketches", [])
    unused = {row["id"], row["id"] + "_3d"}
    timeline[:] = [old for old in timeline
                   if old.get("kind") not in ("sketch", "sketch_3d") or old.get("id") not in unused]
    timeline.append(row)
    ctx.sketch_entries[row["id"]] = row
    for extra in more:
        timeline.append(extra)
        ctx.sketch_entries[extra["id"]] = extra


def _append_outline(timeline, row, ctx):
    """Add a sketch that a step came to by itself, for example from the faces it left. When it takes the
    place of a copy of a Fusion sketch, a later step from that sketch has to copy it again: the row under
    this id isn't that sketch any more."""
    gone = {row["id"], row["id"] + "_3d"}
    if any(old.get("kind") in ("sketch", "sketch_3d") and old.get("id") in gone for old in timeline):
        for saved in [key for key, sid in ctx.sketch_ids.items() if sid in gone]:
            del ctx.sketch_ids[saved]
        for line in [key for key in ctx.tiny_lines if key[0] in gone]:
            del ctx.tiny_lines[line]
        for sid in gone:
            for known in (ctx.copied_sketches, ctx.copied_sources, ctx.sketch_owners):
                known.pop(sid, None)
            ctx.checked_sketches.discard(sid)
    _append_sketch(timeline, row, ctx)


def _extract_timeline(design, ctx, marker, *, read_only=False, mark=None):
    # Linked designs are evaluated at their own end; never roll their timeline.
    # With a `mark` of versions.py, only what stands behind its step is read.
    timeline = []
    done = []  # what face patterns can repeat: (timeline object, feature, exported entry)
    tl = timeline_of(design)
    n = first = 0
    rolled_back = 0
    starts = ctx.starts = StartShapes(design, ctx, tl, lambda obj, before: _roll(tl, obj, before, marker), read_only)
    refused = False  # the part is kept as finished shape, so it needs no starting shapes
    kept = None  # why the step being read can't be left out, when Fusion marks it with an error
    troubles = _troubles(tl, marker) if mark is None else mark.troubles
    progress.current().stage(progress.STEPS)
    if ctx.marks is not None:
        ctx.marks.begin(ctx, troubles)
    if ctx.without:
        ctx.without = versions.Without(ctx.without, [str(tl.item(i).name) for i in range(min(tl.count, marker))])
    if mark is not None:
        timeline.extend(versions.resume(ctx, mark))
        done.extend(mark.done)
        n, first, ctx.place = mark.number, mark.index, mark.place
        starts.lent |= mark.lent
        reason = f"{mark.ftype} {mark.name}: {versions.WITHOUT}" + starts.standing(starts.shared.get(id(mark.tobj)))
        starts.cut_after(mark.tobj, f"t{n}", mark.name, reason, len(timeline), timeline[-1] if timeline else None)

    def refuse(tobj, entry):
        """Add a step that can't be exported. The steps after it go on from the shape it leaves."""
        nonlocal refused
        timeline.append(entry)
        if entry["suppressed"]:
            return
        if not read_only and versions.WITHOUT not in entry["reason"]:
            describe.note(design, getattr(tobj, "index", ctx.place), entry["name"], entry["fusion_type"], entry["reason"],
                          starts.component)
        if kept:
            ctx.warn(f"Info: {entry['name']}: it failed in Fusion, but it can't be left out: {kept}"
                     if health == failed_step.FAILED else
                     f"Info: {entry['name']}: Fusion never computed it, but it can't be left out: {kept}")
        if read_only:
            refused = True
        else:
            starts.cut_after(tobj, entry["id"], entry["name"], entry["reason"], len(timeline), entry)
            refused = False

    for i in range(first, tl.count):
        progress.current().step(i, tl.count)
        if ctx.until is not None and versions.now() > ctx.until:
            raise versions.OutOfTime
        tobj = tl.item(i)
        # A group is a folder in the timeline; its features are listed as items of their own.
        if bool(getattr(tobj, "isGroup", False)):
            refuse_collapsed(tobj)
            continue
        if i >= marker:
            rolled_back += 1
            ctx.warn(f"{tobj.name}: rolled back past the timeline position slider; not part of the current body")
            continue
        if ctx.marks is not None:
            ctx.marks.keep(ctx, i, n, timeline, done)
            ctx.marks.step(ctx, i)
        n += 1
        kept = None
        starts.read_cut()
        refused = refused or bool(starts.cut and starts.cut.why)
        tid = f"t{n}"
        ctx.place = ctx.step_places[tid] = i
        name = str(tobj.name)
        suppressed = bool(getattr(tobj, "isSuppressed", False))
        try:
            entity = native(tobj.entity)
            ftype = type_name(entity) or "Unknown"
        except Exception as exc:
            entry = _unsupported(tid, name, suppressed, "Unknown")
            entry["reason"] = "Fusion could not give the feature at this timeline step"
            refuse(tobj, entry)
            ctx.warn(f"{name}: its feature in the timeline could not be read: {exc}")
            continue
        rolled_after = False

        def finished(what):
            """The feature with the marker just after it, to read `what` from its result. The
            marker moves there once, however many results are read."""
            nonlocal entity, rolled_after
            if not read_only and not rolled_after:
                _roll_after(tl, tobj, marker, what)
                rolled_after = True
                entity = native(tobj.entity)
            return features.Reads(entity)

        share = None if suppressed else starts.shared.get(id(tobj))
        ctx.own_part = ctx.cut_bodies = ctx.offset_part = ctx.home = ctx.placement_ways = None
        ctx.checked_sketches = set()
        ctx.later_steps = lambda first=i + 1: [
            native(item.entity) for item in map(tl.item, range(first, min(marker, tl.count)))
            if not getattr(item, "isGroup", False) and not getattr(item, "isSuppressed", False)]

        said = troubles.get(i, "")
        health = (failed_step.FAILED if _says_failed(said) else
                  failed_step.NOT_COMPUTED if said == _NOT_COMPUTED else None)
        if not suppressed and health is not None and failed_step.can_be_left_out(ftype):
            kept = failed_step.why_kept(starts, tobj, share, health)
            if kept is None:
                if health == failed_step.FAILED:
                    ctx.warn(f"Info: {name}: it failed in Fusion and changes no body of this part there, so it is "
                             "left out")
                else:
                    ctx.warn(f"Info: {name}: Fusion never computed it and it changes no body of this part there, "
                             "so it is left out")
                ctx.split_steps[name] = failed_step.NOT_REPEATED
                n -= 1
                continue

        if ctx.without and not suppressed and ctx.without.takes(tid, name):
            entry = _unsupported(tid, name, False, ftype)
            entry["reason"] = f"{ftype} {name}: {versions.WITHOUT}" + starts.standing(share)
            refuse(tobj, entry)
            done.append((tobj, entity, entry))
            continue

        try:
            if (ftype in _FEATURES or ftype == "Sketch") and not suppressed:
                before = ftype not in _READ_AFTER
                rolled = not read_only and _roll(tl, tobj, before, marker)
                if rolled:
                    # Fusion's objects go stale when the timeline moves: the one that gave the
                    # feature's type came from the position of the step before.
                    entity = native(tobj.entity)
                    rolled_after = not before
                elif not read_only:
                    if ftype not in _READS_NO_GEOMETRY:
                        raise features.Unsupported(
                            f"Fusion couldn't roll its timeline to just {'before' if before else 'after'} "
                            "this feature, so its geometry can't be read as it was there")
                    ctx.warn(f"Info: {name}: Fusion couldn't roll its timeline to this item; "
                             "it was read at the timeline position slider, where it is the same")
            if ftype == "Sketch":
                entry = extract_sketch(entity, tid, name, suppressed, ctx)
                _append_sketch(timeline, entry, ctx)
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
                uncomputed_try = False
                setup_refusal = None
                try:
                    ctx.home = starts.borrowed(share, entity, ftype, name)
                except (features.Unsupported, AttributeError, RuntimeError, TypeError, ValueError) as why:
                    if ftype != "ExtrudeFeature" or suppressed or health != failed_step.NOT_COMPUTED or read_only:
                        raise
                    # Local result faces need neither the unread operation nor a carried sketch.
                    setup_refusal = features.LostInput(str(why))
                lost = None  # why an extrude has no profile, when its faces may stand in for it
                cached_profile = False
                if ftype in ("ExtrudeFeature", "RevolveFeature", "SweepFeature"):
                    try:
                        picked = getattr(features.Reads(entity), "profile", None)
                    except features.Unread as why:
                        if ftype != "ExtrudeFeature" or suppressed:
                            raise
                        # Only its text: an exception holds on to the Fusion objects it passed.
                        lost, picked = str(why), None
                    if (ftype == "ExtrudeFeature" and not suppressed and not lost
                            and _says_profile_lost(troubles.get(i, ""))):
                        lost, picked = str(_lost_profile(troubles[i])), None
                        cached_profile = True
                    for raw, parent in surfaces.profile_sketches(picked):
                        snapshot = features.input_sketch(entity, raw, parent, tid + "_profile", name,
                                                         "profile sketch", ctx, read_only, suppressed)
                        if snapshot:
                            _append_sketch(timeline, snapshot, ctx)
                            ctx.sketch_entries[snapshot["id"]] = snapshot
                if ftype == "FlangeFeature" and not suppressed:
                    carried = features.carried_base_sketch(features.Reads(entity), tid + "_profile", ctx, read_only)
                    if carried:
                        _append_sketch(timeline, carried, ctx)
                        ctx.sketch_entries[carried["id"]] = carried
                if ftype == "SweepFeature" and not suppressed:
                    # A path sketch may not have its own earlier timeline entry.
                    from .common import items
                    picks = [(f"{tid}_path_{index + 1}", "sweep path sketch", pick)
                             for index, pick in enumerate(items(features.Reads(entity).path))]
                    picks += [(f"{tid}_rail_{index + 1}", "sweep guide rail sketch", pick) for index, pick in
                              enumerate(items(getattr(features.Reads(entity), "guideRail", None)))]
                    for sid, what, path_entry in picks:
                        curve = getattr(path_entry, "entity", None)
                        parent = getattr(curve, "parentSketch", None)
                        if parent is not None:
                            snapshot = features.input_sketch(entity, curve, parent, sid, name, what, ctx,
                                                             read_only, suppressed)
                            if snapshot:
                                _append_sketch(timeline, snapshot, ctx)
                                ctx.sketch_entries[snapshot["id"]] = snapshot
                ctx.named_bodies = starts.named_bodies(timeline)
                if share is not None:
                    try:
                        ctx.own_part = starts.check_shared(share, tobj, ftype, ctx.home is not None)
                        ctx.cut_bodies = starts.changed_bodies() or None
                    except features.Unsupported as why:
                        if ftype != "ExtrudeFeature" or suppressed or health != failed_step.NOT_COMPUTED or read_only:
                            raise
                        setup_refusal = features.LostInput(str(why))
                    if ftype == "OffsetFacesFeature" and starts.key != share.owner:
                        ctx.offset_part = starts.component
                options = {}
                ctx.face_volume_rows = []
                ctx.face_hole_rows = []
                ctx.face_hole_refusal = None
                ctx.face_pattern_read = False
                ctx.face_pattern_entry = None
                ctx.face_pattern_only = False
                if (ftype in ("RectangularPatternFeature", "CircularPatternFeature", "MirrorFeature")
                        and not suppressed and not (ftype == "MirrorFeature" and unpicked_mirror.missing(entity))):
                    options["seeds"] = _face_seeds(tl, tobj, marker, entity, done, read_only,
                                                   "mirror" if ftype == "MirrorFeature" else "pattern",
                                                   lambda why, name=name: ctx.tries(name, why), ctx)
                    if options["seeds"] or ctx.face_pattern_entry is not None:
                        entity = native(tobj.entity)
                timeline.extend(ctx.face_volume_rows)
                try:
                    if setup_refusal is not None:
                        raise setup_refusal
                    entry = (unread.start_extrude(features.Reads(entity), tid, name, lost, ctx, share is not None)
                             if lost else
                             unpicked_mirror.read(entity, tid, name, ctx, done, _FEATURES[ftype])
                             if ftype == "MirrorFeature" and not suppressed and unpicked_mirror.missing(entity) else
                             _FEATURES[ftype](features.Reads(entity), tid, name, suppressed, ctx, **options))
                    if lost:
                        entry["_lost_profile"]["plate_only"] = cached_profile
                    if (ctx.trying and share is not None and ctx.cut_bodies and "targets" in entry
                            and starts.takes_cut(entry)):
                        entry["targets"] = [str(body.name) for body in ctx.cut_bodies]
                    features.placement_ways(entry, ctx)
                    if ctx.trying and entry.get("kind") == "offset_faces":
                        ctx.offset_makers[tid] = features.makers_of(
                            [native(face) for face in features._picked_faces(entity) or ()], done, offsets=True)
                    if ctx.repeated_offsets:
                        features.mirror_offsets(entry, ctx.repeated_offsets)
                        ctx.repeated_offsets = []
                    # The faces of an extrude that lost its whole profile are compared below instead.
                    trouble = None if suppressed or lost or ftype not in _TAKES_PROFILES else troubles.get(i)
                    if trouble and _says_profile_lost(trouble):
                        raise _lost_profile(trouble)
                    if not suppressed:
                        features.check_copied_sketches(entity, _named_sketches(entry), ctx, suppressed)
                    if not suppressed:  # again below, for names that only the result shows
                        features.check_mirror_links(entry, ctx)
                except features.LostInput as uncomputed_refusal:
                    if (ftype != "ExtrudeFeature" or suppressed
                            or not failed_step.failed(tobj, failed_step.NOT_COMPUTED)):
                        raise
                    from . import uncomputed_extrude
                    entry = uncomputed_extrude.read(entity, tid, name, ctx, starts, tobj, share, uncomputed_refusal,
                                                   faces_only=setup_refusal is not None)
                    uncomputed_try = True
                except features.NothingHere:
                    # Fusion lists the edges of one component only. Work out this part's.
                    if not ctx.cut_bodies:
                        raise
                    if ctx.body_copies:
                        raise features.Unsupported("after a copied body, the model can't state which "
                                                   "body it picks")
                    try:
                        entry = features.find_rounding(entity, tid, name,
                                                       "fillet" if ftype == "FilletFeature" else "chamfer",
                                                       ctx.cut_bodies)
                    except features.Unsupported as why:
                        if (ftype != "ChamferFeature" or not any(
                                type_name(es) in ("TwoDistancesChamferEdgeSet", "DistanceAndAngleChamferEdgeSet")
                                for es in features.items(getattr(entity, "edgeSets", None)))):
                            raise
                        said = str(why)
                        try:
                            entry = unpicked_blend._start(entity, tid, name, ctx, "chamfer")
                        except (features.Unsupported, AttributeError, RuntimeError, TypeError, ValueError):
                            raise features.Unsupported(said) from None
                        entry["_lost_picks"].said = said
                        entry["_lost_picks"].trial = (ctx, name)
                if (ftype in ("FilletFeature", "ChamferFeature") and share is None and not suppressed
                        and not read_only and features.only_smooth_edges(entity)):
                    finished("whether Fusion could make it")
                    if failed_step.failed(tobj):
                        ctx.warn(f"Info: {name}: Fusion shows it as failed, and its edges are smooth, so it "
                                 "changes no shape; skipped")
                        n -= 1
                        continue
                    # What follows reads the bodies as they were before the step.
                    if not _roll(tl, tobj, True, marker):
                        raise features.Unsupported("Fusion couldn't roll its timeline back to just before "
                                                   "this feature")
                    rolled_after, entity = False, native(tobj.entity)
                ctx.step_files += sum(len(row.get("step_bodies", ())) for row in (entry, *entry.get("_more_steps", [])))
                changed = (entry.get("targets") if uncomputed_try else
                           [entry["_on_body"]] if "_on_body" in entry else None)
                operand = entry.pop("_operand", None)
                if ftype == "CombineFeature" and not suppressed:
                    part = combine_across.divide(starts, entity, entry, share, ctx, ctx.named_bodies)
                    if part is None:
                        n -= 1
                        continue
                    lent, entry, changed = part
                    timeline.extend(lent)
                    if lent:
                        entity = native(tobj.entity)
                if "_face_move" in entry or "_unpicked" in entry:
                    settle = (unpicked_offset.settle if "_unpicked" in entry
                              else face_moves.settle_face_move)
                    state = entry.pop("_unpicked" if "_unpicked" in entry else "_face_move")
                    after = finished("which faces it moved")
                    changed = settle(entry, state, after)
                    if not _roll(tl, tobj, True, marker):
                        raise features.Unsupported("Fusion couldn't roll its timeline back to just before "
                                                   "this feature")
                    rolled_after, entity = False, native(tobj.entity)
                    face_moves.inner_points(entry, features.items(state[0].bRepBodies))
                if "_cut_paste" in entry:
                    state = entry.pop("_cut_paste")
                    entry = placed_copies.settle_cut(finished("where the body went"), entry, state, ctx)
                    changed = placed_copies.taken(entry)
                    if not _roll(tl, tobj, True, marker):
                        raise features.Unsupported("Fusion couldn't roll its timeline back to just before "
                                                   "this feature")
                    rolled_after, entity = False, native(tobj.entity)
                proven = "_lost_picks" in entry
                if proven:
                    state = entry.pop("_lost_picks")
                    changed = unpicked_blend.settle(entry, state, finished("what it changed"), ctx)
                    if not _roll(tl, tobj, True, marker):
                        raise features.Unsupported("Fusion couldn't roll its timeline back to just before "
                                                   "this feature")
                    rolled_after, entity = False, native(tobj.entity)
                    if entry["kind"] == "shell":
                        face_moves.inner_points(entry, features.items(state.component.bRepBodies))
                if "_lost_profile" in entry:
                    changed = unread.settle_extrude(finished("the faces it left"), entry, lost)
                    problem = troubles.get(i)
                    if problem:
                        ctx.warn(f"Info: {name}: {problem}. Repair it in Fusion and export again to keep this step")
                    if changed is unread.NOTHING:
                        ctx.warn(f"Info: {name}: {lost}, and Fusion couldn't make it without that, so it changes "
                                 "no body; skipped")
                        n -= 1
                        continue
                    shows = entry.pop("_shows", None)
                    profile_try, plate = entry.pop("_profile_try", False), entry.pop("_plate", None)
                    if plate:
                        ctx.warn(f"Info: {name}: {lost}; its sketch and its depth of {plate:g} mm are taken from the "
                                 "opening it left in the plate. If the plate gets thicker, make this cut deeper, or "
                                 "it no longer goes through")
                    if not profile_try:
                        ctx.warn(f"Info: {name}: {lost}; its sketch is taken from the faces it left, which agree "
                                 "with the volume and the center of its body"
                                 + (f". Only {shows:g} mm of its length show, so it starts at the face of the body "
                                    "there" if shows else ""))
                    if not _roll(tl, tobj, True, marker):
                        raise features.Unsupported("Fusion couldn't roll its timeline back to just before "
                                                   "this feature")
                    rolled_after, entity = False, native(tobj.entity)
                if share is not None and ctx.cut_bodies and ("_derived" in entry or starts.takes_cut(entry)):
                    changed = [str(body.name) for body in ctx.cut_bodies]
                    if "targets" in entry:
                        entry["targets"] = changed
                    if starts.key != share.owner:
                        what = ("its edges are worked out from its faces" if "_derived" in entry
                                else "only its cut is exported")
                        starts.notes.append(f"Info: {name}: it stands in component {share.where}; "
                                            f"on this part {what}")
                if operand:
                    changed = _settle_primitive(tl, tobj, marker, starts.component, entry, operand, read_only)
                    entity = native(tobj.entity)
                if "_derived" not in entry:
                    features.settle_copied_bodies(entity, entry, ctx)
                if "_pattern" in entry and not suppressed and not read_only:
                    features.note_pattern_bodies(entity, entry, entry["_pattern"])
                for snapshot in entry.pop("_path_sketches", []):
                    _append_outline(timeline, snapshot, ctx)
                    ctx.sketch_entries[snapshot["id"]] = snapshot
                # Independent face-hole seeds belong to this step and are only
                # appended once its placement has passed. A stored start must
                # nevertheless see them while checking the pattern's inputs.
                starts.check_references(entity, entry, timeline + ctx.face_hole_rows)
                if "_feature_mirror" in entry:
                    starts.check_references(entity, entry["_feature_mirror"], timeline)
                    if "_derived" not in entry:
                        features.settle_copied_bodies(entity, entry["_feature_mirror"], ctx)
                starts.resolve_bodies(tobj, entry, timeline)
                if starts.body_name_moved:
                    entity = native(tobj.entity)
                for step in entry.get("_more_steps", []):
                    starts.resolve_bodies(tobj, step, timeline)
                    if starts.body_name_moved:
                        entity = native(tobj.entity)
                ctx.named_bodies = starts.named_bodies(timeline)
                start = None if refused else starts.prepare(
                    tobj, entity, tid, name, entry, ftype in _READ_AFTER, changed)
                if start is SKIP:
                    ctx.warn(f"Info: {name}: it only changes bodies of other components, so it does "
                             "nothing in this part; skipped")
                    n -= 1
                    continue
                if starts.moved:
                    rolled_after = False
                for step in [entry, *entry.get("_more_steps", [])]:
                    copied = step.pop("_copies", None)
                    if copied and copied not in starts.named_bodies(timeline + ([start] if start else [])):
                        raise features.Unsupported(f"no exported step names its source body {copied}")
                if entry["kind"] in features.PICKS_FACES and not proven:
                    features.check_face_bodies(entry, starts.named_bodies(timeline + ([start] if start else [])), ctx,
                                               [] if suppressed or rolled_after
                                               else features.part_bodies(entity, ctx))
                if entry["kind"] in ("fillet", "chamfer") and not (proven or suppressed or rolled_after):
                    features.name_edge_body(
                        entry, entity, starts.named_bodies(timeline + ([start] if start else [])), ctx)
                if proven:
                    unpicked_blend.check_bodies(
                        entry, starts.named_bodies(timeline + ([start] if start else [])), ctx)
                    ctx.warn(unpicked_blend.note(entry, name))
                starts.check_bodies(entry, start, timeline)
                if entry["kind"] in surfaces.ON_BODIES or "_split" in entry or "_copied" in entry:
                    starts.check_named(entry, start, timeline)
                if ftype == "CutPasteBody":
                    for step in [entry, *entry.get("_more_steps", [])]:
                        starts.check_named(step, start, timeline)
                if start is not None:
                    timeline.append(start)
                if ("body_name" in entry and not suppressed and operand is None and ftype != "CutPasteBody"
                        and entry.get("operation") not in ("join", "cut", "intersect")):
                    # Rolled to just before the feature, it has no bodies yet: read the body it
                    # makes with the marker just after it, so later targets can name that body.
                    # The other operations make no body to name, so they need no move.
                    entry["body_name"] = (features._body_name(finished("the name of the body it makes"))
                                          or entry["body_name"])
                proof = entry.pop("_object_end", None)
                if proof:
                    object_end.fill(finished("where it ends"), entry, proof)
                    lost_end = ("Fusion doesn't give the object it ends at" if proof["why"] == object_end.GONE
                                else "Fusion doesn't say which way its offset from a point goes")
                    ctx.warn(f"Info: {name}: {lost_end}; its flat end covers "
                             "the whole profile, so it is exported as a distance")
                if "_sweep" in entry:
                    for snapshot in sweep_kinds.settle(finished("where it ends"), entry, entry.pop("_sweep"), ctx):
                        _append_outline(timeline, snapshot, ctx)
                        ctx.sketch_entries[snapshot["id"]] = snapshot
                frame, last = entry.pop("_ends_on_model", None), entry.pop("_last_faces", None)
                if frame and not suppressed:
                    features.fill_through_all_end(finished("where its through-all side ends"), entry, frame, last)
                either = entry.pop("_either_way", None)
                if either:
                    extrude_ends.settle_way(finished("which way it goes to its object"), entry, either)
                sided = entry.pop("_through_side", None)
                if sided:
                    through_side.settle(finished("which way it goes through all"), entry, sided, ctx)
                started = entry.pop("_through_start", None)
                if started:
                    through_side.settle_start(finished("where its two sides end"), entry, started, ctx)
                lettered = entry.pop("_text_side", None)
                if lettered:
                    extrude_ends.settle_text_side(finished("which way its text goes"), entry, lettered)
                heights = entry.pop("_end_heights", None)
                if heights:
                    extrude_ends.check_heights(finished("where its two sides end"), heights)
                if "_thin_wall" in entry:
                    thin_walls.settle(finished("where its wall is"), entry, entry.pop("_thin_wall"), ctx)
                leaning = entry.pop("_walls", None)
                if leaning:
                    snapshot = extrude_taper.settle(finished("which way its side faces lean"), entry,
                                                    leaning, ctx.sketch_entries[entry["sketch"]]["plane"])
                    if snapshot:
                        _append_outline(timeline, snapshot, ctx)
                        ctx.sketch_entries[snapshot["id"]] = snapshot
                        ctx.warn(f"Info: {name}: with its taper it starts away from its sketch, so it is exported "
                                 "from the outline it has there, which doesn't follow the sketch")
                if entry.get("kind") == "sheet_face" and not suppressed:
                    # The sheet metal rule may only exist once the base flange has been made.
                    features.fill_sheet_face_rule(finished("its sheet metal rule"), entry)
                    ctx.sheet_bases.append(entry)
                    if not hasattr(ctx, 'sheet_rule_records'):
                        ctx.sheet_rule_records = {}
                    ctx.sheet_rule_records[entry['id']] = features._rule_signature(features._sheet_rule(entity))
                if "_contour" in entry:
                    snapshot = contour_flange.settle(finished("its sheet metal rule and faces"), entry, ctx)
                    if snapshot:
                        _append_outline(timeline, snapshot, ctx)
                        ctx.sketch_entries[snapshot["id"]] = snapshot
                if "_width" in entry and not suppressed:
                    # The bend that shows its width and its place only exists after the feature.
                    entry = flange_options.settle(finished("the bend it makes"), entry, ctx)
                entry.pop("_width", None)
                if (entry.get("kind") == "extrude" and not suppressed and not read_only
                        and entry.get("operation") == "new" and entry.get("body_name") is None
                        and len(entry.get("profiles", ())) > 1):
                    entry = features.split_extrude_bodies(finished("which body each region made"), entry,
                                                          ctx.sketch_entries.get(entry["sketch"]), ctx)
                if "_lost_mirror" in entry:
                    unpicked_mirror.settle(finished("whether its copies are joined"), entry,
                                           entry.pop("_lost_mirror"), ctx)
                if "_mirrored" in entry:
                    before_names = entry.pop("_mirrored")
                    if not suppressed:
                        features.settle_mirror(finished("whether its copies are joined"), entry,
                                               before_names, read_only)
                if "_mirrored_faces" in entry:
                    mirrored = entry.pop("_mirrored_faces")
                    mirror_proof.settle_faces(finished("the faces it makes"), entry, mirrored, ctx)
                if "_combined" in entry:
                    finished("the bodies it leaves")
                    combine_across.settle(starts, entry)
                if entry.pop("_combine_pieces", False):
                    try:
                        features.settle_combine(finished("the pieces of its target"), entry)
                    except (features.Unsupported, AttributeError, RuntimeError):
                        pass  # This optional reading must leave older rows unchanged when unavailable.
                if "_merge" in entry:
                    snapshot = features.settle_merge(finished("whether its face merged"), entry, entry.pop("_merge"))
                    if snapshot:
                        _append_outline(timeline, snapshot, ctx)
                        ctx.sketch_entries[snapshot["id"]] = snapshot
                        ctx.warn(f"Info: {name}: the face it moves merges with another one, so it is exported as "
                                 "an extrude of that face")
                if "_tangent" in entry:
                    tangent = entry.pop("_tangent")
                    features.settle_offset_faces(finished("which faces it moved"), entry, tangent, read_only)
                if "_owners" in entry:
                    entry = features.split_by_body(entry, starts.named_bodies(timeline), ctx)
                if "_tapped" in entry:
                    tapped = entry.pop("_tapped")
                    features.settle_tapped_hole(finished("the diameter it cut"), entry, tapped, read_only)
                lost_hole = entry.pop("_lost_hole_position", None)
                if lost_hole is not None:
                    entry = features.settle_lost_hole_position(
                        finished("where the hole starts"), entry, ctx, lost_hole)
                hole_name = entry.pop("_hole_mouth", None)
                if hole_name is not None:
                    entry = features.settle_hole_mouth(finished("where the hole starts"), entry, ctx, hole_name)
                # A sketch on a face proves that the hole starts on it, so only a trial looks there too.
                if (entry["kind"] == "hole" and not suppressed and not read_only and "thread" not in entry
                        and (hole_name is not None or getattr(ctx, "trying", False))):
                    from . import edge_holes
                    try:
                        made = finished("where the hole starts")
                    except features.Unsupported:
                        pass
                    else:
                        edge_holes.settle(made, entry)
                moved = entry.pop("_moved_faces", None)
                if moved:
                    features.check_moved_faces(finished("where it moved the faces"), moved)
                if "_lost_move" in entry:
                    unread.settle_move(finished("where it moved the bodies"), entry, entry.pop("_lost_move"))
                if "_copied" in entry:
                    finished("the copies it made")
                    placed_copies.settle_copy(entry, entry.pop("_copied"), ctx)
                if "_thicken" in entry:
                    thickening.settle(finished("the body it makes"), entry, entry.pop("_thicken"))
                if "_surface" in entry:
                    surfaces.settle(finished("the surface it leaves"), entry, ctx)
                    if entry["kind"] == "surface_offset":
                        ctx.offset_surfaces.update(row["body_name"] for row in (entry, *entry.get("_more_steps", [])))
                if "_fill" in entry:
                    boundary_fill.settle_boundary_fill(finished("the body it makes"), entry)
                if "_loft" in entry:
                    try:
                        made = finished("the walls it makes")
                    except features.Unsupported:
                        if loft_ends.needs_proof(entry):
                            raise
                        del entry["_loft"]  # the comparison could only have added connectors
                    else:
                        loft_ends.settle(made, entry)
                if "_emboss" in entry:
                    for note in features.settle_emboss(finished("where the emboss landed"), entry):
                        ctx.warn(note)
                if "_laid" in entry:
                    laid, notes = emboss.settle(finished("where the emboss landed"), entry, ctx)
                    timeline.extend(laid)
                    for note in notes:
                        ctx.warn(note)
                if "_ribs" in entry:
                    timeline.extend(walls.settle(lambda: finished("the walls it made"), entry, ctx))
                if "_shell" in entry:
                    features.settle_shell(finished("the box of the shelled body"), entry)
                if "_split_face" in entry:
                    face_split.settle_split_face(finished("the pieces it made"), entry)
                if "_split" in entry:
                    features.settle_split(finished("the pieces it made"), entry, ctx)
                if "_plane" in entry:
                    features.settle_plane_split(finished("the pieces it made"), entry, ctx,
                                                previous=timeline[-1] if timeline else None)
                if entry.get("kind") == "split":
                    # A face that is written as the tool is on a body that a step has to name.
                    for row in (entry, *entry.get("_more_steps", [])):
                        if "tool" in row:
                            starts.check_named(row, start, timeline)
                if "_arc_split" in entry:
                    snapshot = features.settle_split_arc(finished("the pieces it made"), entry)
                    if snapshot:
                        _append_outline(timeline, snapshot, ctx)
                        ctx.sketch_entries[snapshot["id"]] = snapshot
                if "_scale" in entry:
                    features.settle_scale(finished("the bodies it scaled"), entry)
                if "_draft" in entry:
                    entry = draft_faces.settle(finished("which way its faces lean"), entry, ctx,
                                               starts.named_bodies(timeline))
                if "_derived" in entry:
                    finished("which edges it changed")
                    features.settle_rounding(entry, starts.changed_bodies(), ctx)
                if any("_law" in row for row in (entry, *entry.get("_more_steps", []))):
                    for note in features.settle_variable_fillets(finished("where its radii are"), entry, ctx):
                        ctx.warn(note)
                features.guess_variable_fillets(entry)
                if "_sides" in entry:
                    try:
                        made = finished("which face gets which size")
                    except features.Unsupported:
                        del entry["_sides"]  # the finished faces could only have shown a mistake
                    else:
                        chamfer_sides.prove(made, entry)
                if "_rounded" in entry:
                    features.settle_fillet(finished("which edges it rounds"), entry)
                if "_full_round" in entry:
                    full_round.settle(finished("the round it made"), entry, ctx)
                if "_round_order" in entry:
                    from . import round_order
                    try:
                        made = finished("which round it built first")
                    except features.Unsupported:
                        del entry["_round_order"]
                    else:
                        round_order.settle(made, entry)
                if "_narrow_rounds" in entry:
                    from . import narrow_rounds
                    try:
                        made = finished("the round it made")
                    except features.Unsupported:
                        del entry["_narrow_rounds"]
                    else:
                        narrow_rounds.settle(made, entry, ctx)
                if "_step_rounds" in entry:
                    from . import step_rounds
                    try:
                        made = finished("the round it made")
                    except features.Unsupported:
                        del entry["_step_rounds"]
                    else:
                        step_rounds.settle(made, entry, ctx)
                if "_thread" in entry:
                    label, sized = entry.pop("_label", None), finished("the size of its cylinder")
                    rows = features.settle_thread(sized, entry)
                    labels = [threads.label_step(sized, entry, label, bool(rows), ctx)] if label else []
                    labels = [row for row in labels if row]
                    # What a pattern or mirror of this thread repeats: the shape, not the label.
                    ctx.split_steps[name] = [row["name"] for row in rows]
                    if not rows and not labels:
                        ctx.warn(f"Info: {name}: the cylinder already has the size of the thread, so it "
                                 "changes no shape; skipped")
                        n -= 1
                        continue
                    known = starts.named_bodies(timeline)
                    for row in rows:
                        if row.get("body") and row["body"] not in known:
                            del row["body"]
                    entry, *others = rows + labels
                    timeline.append(entry)
                    timeline.extend(others)
                    done.append((tobj, entity, entry))
                    continue
                check = entry.pop("_pattern", None)
                others = []
                if check and suppressed and check["needs_proof"]:
                    raise features.Unsupported("a suppressed pattern has no instances that show which way it runs")
                if check and not suppressed:
                    # Only its instances show which way a pattern along an edge runs.
                    try:
                        if check["needs_proof"] or read_only:
                            others = features.settle_pattern(finished("where its instances are"), entry, check)
                        elif _roll(tl, tobj, False, marker):
                            rolled_after, entity = True, native(tobj.entity)
                            others = features.settle_pattern(entity, entry, check)
                    except features.Unsupported:
                        if ctx.face_hole_refusal:
                            raise features.Unsupported(ctx.face_hole_refusal) from None
                        raise
                named = entry.get("features") or entry.get("parameters", {}).get("features") or []
                split = [n for n in named if n in ctx.split_patterns]
                if split:
                    raise features.Unsupported(f"it repeats {split[0]}, a pattern that is exported as several steps")
                if entry.get("kind") == "split" and not suppressed and "result_bodies" not in entry:
                    entry["result_bodies"] = features.split_result_bodies(finished("the bodies it makes"))
                # A step shared between parts may have its faces in another component than its sketch.
                if (ftype == "ExtrudeFeature" and i in troubles and not suppressed and not read_only
                        and not lost and not uncomputed_try and share is None and ctx.home is None):
                    row = next(iter(entry.get("_path_sketches", [])), None) or ctx.sketch_entries.get(entry.get("sketch"))
                    if row and features.side_without_curve(finished("the faces it made"), entry, row):
                        raise _lost_profile(troubles[i])
                if ftype == "ExtrudeFeature" and getattr(ctx.home, "other_homes", None):
                    at, was_after = tl.markerPosition, rolled_after
                    def read_borrowed(before):
                        nonlocal entity, rolled_after
                        if before:
                            if not _roll(tl, tobj, True, marker):
                                raise features.Unsupported("Fusion couldn't roll its timeline back to just before "
                                                           "this feature")
                            entity, rolled_after = native(tobj.entity), False
                            return features.Reads(entity)
                        return finished("where it ends")
                    try:
                        features.borrowed_ways(read_borrowed, tid, name, entry, ctx)
                    finally:
                        tl.markerPosition = at
                        entity, rolled_after = native(tobj.entity), was_after
                more_steps = entry.pop("_more_steps", [])
                if ctx.trying and entry.get("kind") == "offset_faces":
                    ctx.offset_rows[entry["id"]] = [entry, *more_steps]
                if not suppressed:
                    for row in (entry, *more_steps, *others):
                        features.check_mirror_links(row, ctx)
                feature_mirror = entry.pop("_feature_mirror", None)
                bodies_before, order = entry.pop("_bodies_before", None), "bodies"
                state = entry.pop("_order", None)
                if bodies_before is not None:
                    order = features.record_mixed_mirror(finished("the bodies it makes"), entry, bodies_before,
                                                         ctx, state)
                if feature_mirror is not None and order == "features":
                    timeline.append(feature_mirror)
                timeline.extend(ctx.face_hole_rows)
                timeline.append(entry)
                timeline.extend(more_steps)
                if order == "joined":
                    ctx.warn(f"Info: {name}: its inputs are bodies and features; written as a mirror of the "
                             "bodies, because mirroring the features too changes nothing")
                elif feature_mirror is not None:
                    if order == "bodies":
                        timeline.append(feature_mirror)
                    if not suppressed:
                        ctx.warn(f"Info: {name}: its inputs are bodies and features; written as two mirrors, "
                                 + ("the bodies first and then the features" if order == "bodies" else
                                    "the features first and then the bodies"))
                if others:
                    timeline.extend(others)
                    ctx.split_patterns.add(name)
            else:
                entry = _unsupported(tid, name, suppressed, ftype)
                entry["reason"] = (f"{ftype}: this kind of step cannot be rebuilt from its settings yet"
                                   + starts.standing(share))
                refuse(tobj, entry)
                ctx.warn(f"{name}: {ftype} is not supported yet")
        except features.Unsupported as why:
            if isinstance(why, features.NothingHere) and share is not None and starts.key not in share.changed:
                ctx.warn(f"Info: {name}: {why}; the step is exported with the parts it changes")
                n -= 1
                continue
            entry = _unsupported(tid, name, suppressed, ftype)
            # Most refusals already start with "<type> <name>: "; never repeat it.
            reason, lead = str(why), f"{ftype} {name}: "
            if (isinstance(why, features.LostInput) and not read_only and not suppressed
                    and _roll(tl, tobj, False, marker)):
                # Fusion states a feature's health where it is computed, not before it.
                problem = _fusion_problem(tobj)
                if problem and problem not in reason:
                    reason += f"; {problem}. Repair it in Fusion and export again to keep this step"
            entry["reason"] = (reason if reason.startswith(lead) else lead + reason) + starts.standing(share)
            refuse(tobj, entry)
            if suppressed and isinstance(why, features.Unread):
                ctx.warn(f"Info: {name}: {reason}; the step is suppressed, so no shape is missing")
            else:
                ctx.warn(f"{name}: {ftype} skipped: {reason}")
        except Exception as exc:  # one bad feature must not lose the rest
            if ctx.trying:
                ctx.try_failures[name] = f"{type(exc).__name__}: {exc}"
            entry = _unsupported(tid, name, suppressed, ftype)
            problem = _fusion_problem(tobj)
            entry["reason"] = (f"{ftype}: {problem}. Repair it in Fusion and export again to keep this step" if problem
                               else f"{ftype}: Fusion could not give the shape made by this step")
            entry["reason"] += starts.standing(share)
            refuse(tobj, entry)
            ctx.warn(f"{name}: {ftype} could not be read: {exc}{_place(exc)}")
        if not suppressed:
            done.append((tobj, entity, entry))
    if rolled_back:
        ctx.warn(f"{rolled_back} timeline features after the current timeline position are not part of the current body")
    region.drop_tiny_lines(timeline, ctx)
    starts.store_cut(timeline)
    if mark is None:  # a later reading of the part is only for the steps behind its mark
        starts.store_changes(timeline)
    return timeline


def extract_timeline(design, ctx, mark=None):
    timeline = timeline_of(design)
    marker = timeline.markerPosition
    if marker == 0 and timeline.count:
        raise ValueError("timeline position slider is at the very start: nothing to export; move the timeline position slider forward and export again")
    try:
        entries = _extract_timeline(design, ctx, marker, mark=mark)
    except BaseException:
        try:
            timeline.markerPosition = marker
        except RuntimeError:
            pass  # keep the first error; the export guard restores the marker, or says that it couldn't
        raise
    # The bodies are measured next, so an export can't go on from another position.
    timeline.markerPosition = marker
    if timeline.markerPosition != marker:
        raise RuntimeError("Fusion didn't put the timeline position slider back after the features were read")
    return entries


def _extract_part(app, design, *, read_only=False, host=None, reading=None, without=None):
    """Return the neutral model of `design` as a dict.

    `reading` is a versions.Reading, which learns what a later reading of the same part needs. One that
    has a part already gives the timeline and the warnings of that part from behind one of its steps on:
    only the steps after it are read again. It raises Unsupported when no step could be kept.

    `without` are steps that SolidCraft refused (see versions.Without). The part then begins behind the
    last of them. That raises Unsupported too when no step could be kept, or when one isn't found."""
    from .common import items
    ctx = Context()
    if reading is not None:
        ctx.shapes, ctx.until, ctx.trying = reading.shapes, reading.until, reading.trying
        reading.ctx = ctx
    ctx.design = design
    ctx.without = without
    ctx.trying = ctx.trying or bool(without)  # that version is held against Fusion's bodies as well
    ctx.read_only = read_only
    ctx.host_design = host if read_only else None
    if reading is not None and reading.part is not None:
        timeline = extract_timeline(design, ctx, reading.mark)
        after_cut = ctx.starts.after_cut(timeline)
        if after_cut is None:
            raise features.Unsupported(ctx.starts.cut.why if ctx.starts.cut else "no step after it can be kept")
        timeline = after_cut + ctx.starts.leftovers()
        for note in ctx.starts.notes:
            ctx.warn(note)
        timeline += [dict(row) for row in reading.part["timeline"] if row.get("kind") == "base_mesh"]
        mark_hidden_sketches(timeline, ctx.sketch_owners, items(design.allComponents))
        # The enclosing version owns this reading's record; it must not start a second ledger.
        return {"timeline": formulas.state(timeline, ctx.still_sketches), "warnings": ctx.warnings}
    try:
        parameters = [] if is_direct(design) else extract_parameters(design, ctx.warn)
    except Exception as exc:
        parameters = []
        ctx.warn(f"parameters: their names, formulas, or values could not be read: {exc}; they are left out")
    said, began = len(ctx.warnings), versions.now()
    if reading is not None and not read_only and not reading.trying:
        ctx.marks = reading.marks
    timeline = (_extract_timeline(design, ctx, timeline_of(design).count, read_only=True)
                if read_only else extract_timeline(design, ctx))
    if reading is not None:
        reading.took = versions.now() - began
    if without:
        missing = ctx.without.missing()
        if missing:
            raise features.Unsupported(f"its timeline has no step that is certainly {', '.join(missing)}")
    of_steps = ctx.warnings[said:]
    progress.current().stage(progress.SHAPES)
    bodies = extract_bodies(design, ctx)
    said = len(ctx.warnings)
    refused = [item for item in timeline if item.get("kind") == "unsupported"
               and not item.get("suppressed")]
    from .step_counts import numbers_of
    numbers = numbers_of(timeline)
    fixed, said_before = copy.deepcopy(ctx.starts.fixed) if refused else None, len(ctx.warnings)
    after_cut = ctx.starts.after_cut(timeline) if refused else None
    leftovers = ctx.starts.leftovers() if fixed is not None or after_cut is not None else []
    if fixed is not None:  # its notes are those of the steps, without what the cut costs
        fixed = {"timeline": fixed + copy.deepcopy(leftovers),
                 **({"step_shapes": ctx.starts.step_shapes} if ctx.starts.step_shapes else {}),
                 "warnings": ctx.warnings[:said_before] + ctx.starts.notes,
                 **({"tries": list(ctx.tried)} if ctx.tried else {})}
    if after_cut is not None:
        timeline = after_cut + leftovers
        for note in ctx.starts.notes:
            ctx.warn(note)
    elif without and not ctx.starts.fixed:
        raise features.Unsupported(ctx.starts.cut.why if ctx.starts.cut else "no step after it can be kept")
    elif refused:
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
                outcome = f"its steps are left out, and its finished shape could not be stored: {exc}"
            for item in refused:
                ctx.warn(f"{getattr(component, 'name', 'Component')}/{item['name']}: {item.get('reason', 'unreadable feature')}; {outcome}")
        # Never replay a partial feature history alongside the evaluated final shape.
        if stored:
            timeline = stored
    elif is_direct(design):
        from types import SimpleNamespace
        timeline, lost = [], []
        for component in items(design.allComponents):
            if not items(component.bRepBodies):
                continue
            name = str(getattr(component, "name", "Component"))
            ctx.left_out = []
            try:
                entry = features.extract_base(
                    SimpleNamespace(bodies=component.bRepBodies, parentComponent=component),
                    f"stored{len(timeline) + 1}" if timeline else "stored", name, False, ctx)
                if not ctx.left_out or entry.get("step_bodies"):
                    timeline.append(entry)
                for body, why in ctx.left_out:
                    ctx.warn(f"{name}: {body} is left out, as its shape could not be exported: {why}")
                    lost.append(f"{name}/{body}")
            except Exception as exc:  # the other components still come over
                ctx.warn(f"{name}: its finished shape could not be exported: {exc}; left out")
                lost.append(name)
            finally:
                ctx.left_out = None
        if lost and not timeline and not any(items(getattr(c, "meshBodies", None))
                                             for c in items(design.allComponents)):
            raise features.Unsupported(f"no body's shape could be exported: {', '.join(lost)}")
        ctx.warn(f"Info: {DIRECT}")
    else:
        timeline += ctx.starts.leftovers()
        for note in ctx.starts.notes:
            ctx.warn(note)
    if reading is not None:
        reading.said = of_steps + ctx.warnings[said:]
    for component in items(design.allComponents):
        for mesh in features.extract_meshes(component, ctx):
            timeline.append(mesh)
            bodies.append({"name": mesh["body_name"], "visible": mesh["visible"], "kind": "mesh"})
    mark_hidden_sketches(timeline, ctx.sketch_owners, items(design.allComponents))
    if fixed is not None:
        fixed["timeline"] += [dict(row) for row in timeline if row.get("kind") == "base_mesh"]
        mark_hidden_sketches(fixed["timeline"], ctx.sketch_owners, items(design.allComponents))
        fixed["timeline"] = formulas.state(fixed["timeline"], ctx.still_sketches)
    try:
        document = str(app.activeDocument.name)
    except Exception:
        document = ""
    from .try_log import from_context
    tries = from_context(ctx)
    return {
        **({"tries": tries} if tries else {}),
        "schema": MODEL_SCHEMA,
        "source": {"app": "fusion", "app_version": str(app.version), "document": document},
        "units": "mm",
        "parameters": parameters,
        "timeline": formulas.state(timeline, ctx.still_sketches),
        "bodies": bodies,
        "surface_bodies": extract_surface_bodies(design, ctx),
        "warnings": ctx.warnings,
        **({"fixed": fixed} if fixed is not None else {}),
        **({"step_numbers": numbers} if numbers else {}),
    }


STORED_ONLY = ("base_step", "base_mesh", "base_wire", "empty_base")


def attach_stored(part, component, host=None):
    """Give a part with real steps its final bodies as stored geometry too, under "stored", for the
    converter to use when a step can't be rebuilt. Writes one STEP file per body, so it returns how
    many it wrote and the seconds that took. `host` is the open design that shows a linked part."""
    import time
    from types import SimpleNamespace
    from .common import items
    if all(item.get("kind") in STORED_ONLY for item in part["timeline"]):
        return 0, 0.0
    bodies = items(getattr(component, "bRepBodies", None))
    # Loose curves have no faces, and come over as sketch curves.
    if not any(getattr(body, "isSolid", True) or items(getattr(body, "faces", None)) for body in bodies):
        return 0, 0.0
    # STEP files are written by the export manager of a design; without one there is nothing to try.
    if host is None and getattr(component, "parentDesign", None) is None:
        return 0, 0.0
    ctx = Context()
    ctx.host_design = host
    name = str(getattr(component, "name", "Component"))
    started = time.monotonic()
    try:
        stored = features.extract_base(SimpleNamespace(bodies=component.bRepBodies, parentComponent=component),
                                       "stored", name, False, ctx)
        if stored["kind"] != "base_step":
            return 0, time.monotonic() - started
    except Exception as exc:
        part["warnings"].append(f"Info: {name}: no stored shape to fall back on: {exc}")
        return 0, time.monotonic() - started
    part["stored"] = stored
    return len(stored["step_bodies"]), time.monotonic() - started


def note_stored_cost(warnings, costs):
    """Say once what the stored shapes added to the export, when it is long enough to notice."""
    files = sum(cost[0] for cost in costs)
    seconds = sum(cost[1] for cost in costs)
    if seconds >= 1:
        warnings.append(f"Info: stored shapes written beside the steps: {files} STEP file(s) in {seconds:.1f} s")


def extract_design(app, design, open_linked=False, later=None, again=None):
    """Keep the part path unchanged unless the root contains occurrences.

    `open_linked` opens linked designs for the steps that can't be read from the assembly. Fusion may
    recompute them in memory. A caller that checks the assembly first gives a list as `later` instead,
    and calls what is put there with the model.

    `again` names parts of a model that was read before, by their keys, with the steps that SolidCraft
    refused (see second_look.py). Only those parts are read then, without these steps. In place of a model
    that gives their "versions", and under "failed" why a part has none.
    """
    before = places.begin()
    try:
        return _extract_design(app, design, open_linked, later, again)
    finally:
        places.end(before)


def _extract_design(app, design, open_linked, later, again=None):
    from .common import items
    root = getattr(design, "rootComponent", None)
    if root is None and hasattr(design, "rootComponent"):
        raise ValueError("No root component. Open a readable Fusion design and export again.")
    if not items(getattr(root, "occurrences", None)):
        if again is not None:
            found, documents = {"warnings": [], "versions": {}, "failed": {}}, {}
            if versions.ALONE in again:
                try:
                    documents[versions.ALONE] = _extract_part(app, design, without=again[versions.ALONE]["without"])
                except Exception as exc:
                    found["failed"][versions.ALONE] = str(exc) or type(exc).__name__
                    found.setdefault("try_reasons", {})[versions.ALONE] = f"{type(exc).__name__}: {exc}"
            versions.collect(found, documents, again)
            return found
        reading = versions.Reading()
        part = _extract_part(app, design, reading=reading)
        owners = [c for c in items(getattr(design, "allComponents", None))
                  if items(getattr(c, "bRepBodies", None))]
        if len(owners) == 1:
            note_stored_cost(part["warnings"], [attach_stored(part, owners[0])])
            budget = versions.Budget()
            budget.add(part, owners[0], reading, lambda again: _extract_part(app, design, reading=again))
            budget.run()
            part["warnings"].extend(budget.notes())
            versions.share_texts(part)
        return part
    from .assembly import extract_assembly
    pending = [] if later is None and open_linked else later
    model = extract_assembly(app, design, pending, again)
    if later is None:
        for finish in pending or ():
            finish(model)
    return model

_FEATURES["CombineFeature"] = features.extract_combine
_FEATURES["OffsetFacesFeature"] = features.extract_offset_faces
# Explicit readers supersede the fallback refusal handlers.
_FEATURES.update(ThreadFeature=features.extract_thread, CoilFeature=features.extract_coil,
                 EmbossFeature=features.extract_emboss, DraftFeature=draft_faces.extract_draft)


_FEATURES["PressPullFeature"] = features.extract_press_pull
_FEATURES["ScaleFeature"] = features.extract_scale
_FEATURES["BoundaryFillFeature"] = boundary_fill.extract_boundary_fill
_FEATURES.update(PatchFeature=surfaces.extract_patch, StitchFeature=surfaces.extract_stitch,
                 TrimFeature=surfaces.extract_trim, ExtendFeature=surfaces.extract_extend,
                 OffsetFeature=surfaces.extract_offset)

_FEATURES.update(CopyPasteBody=features.extract_copy_body, CutPasteBody=placed_copies.read_cut)

_FEATURES["DeleteFaceFeature"] = features.extract_delete_faces

_FEATURES.update(BoxFeature=features.extract_box,
                 CylinderFeature=features.extract_primitive,
                 SphereFeature=features.extract_primitive,
                 TorusFeature=features.extract_primitive)
