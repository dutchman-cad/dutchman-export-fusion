"""Read drawing products without changing the active document or sheet.

Fusion lengths (including paper coordinates) are centimetres. References must
resolve to a readable design: a Fusion data-file name is not a SolidCraft path.
"""
import math

from .common import items, type_name
from .model import MODEL_SCHEMA


def _enum(value, namespace, names):
    for member, result in names.items():
        if value == member or (namespace is not None and
                              value == getattr(namespace, member, object())):
            return result
    raise ValueError("unsupported value " + str(value))


def _positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError("expected a positive finite number")
    return number


def extract_drawing(app, document, drawing, extract_reference, enums=None):
    """Extract one Drawing product; extract_reference preserves design state.

    enums is adsk.drawing in Fusion. String enum members keep the adapter
    testable without loading Autodesk libraries.
    """
    def enum(value, group, names):
        return _enum(value, getattr(enums, group, None), names)

    name = document.name
    model = {"schema": MODEL_SCHEMA,
             "source": {"app": "fusion", "app_version": str(app.version), "document": name},
             "units": "mm", "parameters": [], "timeline": [], "bodies": [], "warnings": []}
    result = {"name": name, "projection": "third", "source_model": "current",
              "sheets": [], "refusals": []}
    refusals = result["refusals"]
    try:
        result["projection"] = enum(drawing.projectionAngle, "ProjectionAngleTypes", {
            "FirstAngleProjection": "first", "ThirdAngleProjection": "third"})
    except (AttributeError, ValueError) as exc:
        refusals.append(f"{name}: unreadable drawing projection: {exc}")
    reference = None
    for sheet in items(drawing.sheets):
        sheet_name = sheet.name
        out = {"name": sheet_name, "views": [], "dimensions": []}
        result["sheets"].append(out)
        try:
            out["width_mm"] = _positive(sheet.width) * 10
            out["height_mm"] = _positive(sheet.height) * 10
            if max(out["width_mm"], out["height_mm"]) > 5000:
                raise ValueError("paper exceeds 5000 mm")
        except (AttributeError, ValueError, TypeError) as exc:
            refusals.append(f"{sheet_name}: invalid drawing paper dimensions: {exc}")
        for view in items(sheet.drawingViews):
            view_name = getattr(view, "name", "unnamed view")
            label = f"{sheet_name}/{view_name}"
            kind = type_name(view).removesuffix("DrawingView").lower()
            if kind != "base":
                refusals.append(f"{label}: drawing view {kind or 'unknown'} refused; dependent views require generated parent IDs; other view kinds have no shared mapping")
                continue
            try:
                source = view.referencedDocument
                if source is None:
                    raise ValueError("missing referenced design document")
                if reference is None:
                    extracted = extract_reference(source)
                    model = extracted
                    reference = source
                elif source != reference:
                    raise ValueError("drawing source model mismatch")
                orientation = enum(view.orientation, "ViewOrientations", {
                    key + "ViewOrientation": val for key, val in {
                        "Front": "front", "Back": "back", "Top": "top", "Bottom": "bottom",
                        "Left": "left", "Right": "right", "Iso": "iso"}.items()})
                scale = _positive(view.scale)
                if not 0.00001 <= scale <= 1000:
                    raise ValueError("invalid drawing scale")
                position = [float(view.position.x) * 10, float(view.position.y) * 10]
                if any(not math.isfinite(v) or abs(v) >= 1e9 for v in position):
                    raise ValueError("invalid drawing position_mm")
                out["views"].append({"name": view_name, "kind": "base", "source_model": "current",
                                     "orientation": orientation, "scale": format(scale, '.15f').rstrip('0').rstrip('.') + ":1",
                                     "position_mm": position})
            except (AttributeError, ValueError, TypeError, RuntimeError) as exc:
                refusals.append(f"{label}: base view refused: {exc}")
        for dimension in items(getattr(sheet, "drawingDimensions", None)):
            dim_name = getattr(dimension, "name", "unnamed dimension")
            kind = type_name(dimension) or "unknown"
            out["dimensions"].append({"name": dim_name, "kind": kind})
            refusals.append(f"{sheet_name}/{dim_name}: drawing dimension {kind} refused; associative dimensions require generated view IDs")
    if not result["sheets"]:
        refusals.append(f"{name}: sheets must be a nonempty array")
    model["drawing"] = result
    return model
