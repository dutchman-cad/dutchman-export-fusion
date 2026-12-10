"""Walks the timeline and builds the neutral model."""

from . import features
from .bodies import extract_bodies
from .common import Context, type_name
from .parameters import extract_parameters
from .sketch import extract_sketch

MODEL_SCHEMA = "dutchman-export.model/1"

_FEATURES = {
    "ExtrudeFeature": features.extract_extrude,
    "RevolveFeature": features.extract_revolve,
    "FilletFeature": features.extract_fillet,
    "HoleFeature": features.extract_hole,
    "ConstructionPlane": features.extract_plane,
    "BaseFeature": features.extract_base,
    "Occurrence": features.extract_occurrence,
    "MirrorFeature": features.extract_mirror,
    "MoveFeature": features.extract_move,
}


def _unsupported(tid, name, suppressed, fusion_type):
    return {
        "id": tid, "name": name, "kind": "unsupported",
        "suppressed": suppressed, "fusion_type": fusion_type,
    }


def extract_timeline(design, ctx):
    timeline = []
    tl = design.timeline
    n = 0
    for i in range(tl.count):
        tobj = tl.item(i)
        # A group is a folder in the timeline; its features are listed as items of their own.
        if bool(getattr(tobj, "isGroup", False)):
            continue
        n += 1
        tid = f"t{n}"
        name = str(tobj.name)
        suppressed = bool(getattr(tobj, "isSuspended", False))
        try:
            entity = tobj.entity
            ftype = type_name(entity) or "Unknown"
        except Exception as exc:
            timeline.append(_unsupported(tid, name, suppressed, "Unknown"))
            ctx.warn(f"{name}: its timeline entry could not be read: {exc}")
            continue
        try:
            if ftype == "Sketch":
                timeline.append(extract_sketch(entity, tid, name, suppressed, ctx))
            elif ftype in _FEATURES:
                timeline.append(_FEATURES[ftype](entity, tid, name, suppressed, ctx))
            else:
                timeline.append(_unsupported(tid, name, suppressed, ftype))
                ctx.warn(f"{name}: {ftype} is not supported yet")
        except features.Unsupported as why:
            entry = _unsupported(tid, name, suppressed, ftype)
            entry["reason"] = str(why)
            timeline.append(entry)
            ctx.warn(f"{name}: {ftype} skipped: {why}")
        except Exception as exc:  # one bad feature must not lose the rest
            timeline.append(_unsupported(tid, name, suppressed, ftype))
            ctx.warn(f"{name}: {ftype} could not be read: {exc}")
    return timeline


def extract_design(app, design):
    """Return the neutral model of `design` as a dict."""
    ctx = Context()
    timeline_obj = design.timeline
    try:
        if timeline_obj.markerPosition != timeline_obj.count:
            ctx.warn("the timeline marker is not at the end; every feature is read, rolled back or not")
    except Exception:
        pass
    parameters = extract_parameters(design)
    timeline = extract_timeline(design, ctx)
    bodies = extract_bodies(design, ctx)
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
