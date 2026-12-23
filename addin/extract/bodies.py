"""Reads each solid body's mass properties from Fusion's physicalProperties."""

from . import units
from .appearance import body_look, colored_faces
from .common import component_key, items


def _properties(body):
    """Mass properties at the highest accuracy Fusion offers, else its default."""
    try:
        import adsk.fusion  # type: ignore

        accuracy = adsk.fusion.CalculationAccuracy.VeryHighCalculationAccuracy
        return body.getPhysicalProperties(accuracy)
    except Exception:
        return body.physicalProperties


def _bounds(body):
    """The body's box in its component's own space, or None when Fusion doesn't give one."""
    try:
        box = body.boundingBox
        return [units.point3_mm(box.minPoint), units.point3_mm(box.maxPoint)]
    except Exception:
        return None


def uneven_note(component_name, bodies):
    return (f"Info: {component_name}: the placed copies of {', '.join(bodies)} show different "
            "colors. A part has one color, so the most frequent one is used.")


def placed_looks(component, placements):
    """Each solid body's (opacity, color) as the exported assembly shows it, by name, and the names
    of the bodies whose placed copies show different colors."""
    looks, uneven, opacities, colors = {}, [], {}, {}
    for body in items(getattr(component, "bRepBodies", None)):
        try:
            if getattr(body, "isSolid", True):
                opacity, color, differs = body_look(body, component, opacities, colors, placements)
                looks[str(body.name)] = opacity, color
                if differs:
                    uneven.append(str(body.name))
        except Exception:
            continue  # what was read from its own design stays
    return looks, uneven


def apply_looks(rows, looks):
    """Give body rows, or the bodies of a stored shape, the looks that the assembly shows."""
    for row in rows:
        if row.get("kind") == "mesh" or row.get("name") not in looks:
            continue
        opacity, color = looks[row["name"]]
        row.pop("opacity", None)
        if opacity < 1:
            row["opacity"] = opacity
        if color:
            row["color"] = list(color)


def extract_bodies(design, ctx):
    components = items(design.allComponents)
    if len(components) > 1:
        ctx.warn("the design has more than one component; body properties are in each component's own space")
    out = []
    opacities, colors = {}, {}
    # A part of an assembly states where the assembly places it, by component key.
    placements = getattr(design, "placements", None)
    for comp in components:
        here = placements.get(component_key(comp)) if placements else None
        uneven = []
        for body in items(comp.bRepBodies):
            if not getattr(body, "isSolid", True):
                continue
            try:
                props = _properties(body)
                row = {
                    "name": str(body.name),
                    # A hidden body is still part of the design: it is written, then hidden.
                    "visible": bool(getattr(body, "isLightBulbOn", True)),
                    "volume_mm3": float(props.volume) * units.CM3_TO_MM3,
                    "area_mm2": float(props.area) * units.CM2_TO_MM2,
                    "center_of_mass_mm": units.point3_mm(props.centerOfMass),
                }
                opacity, color, differs = body_look(body, comp, opacities, colors, here)
                if opacity < 1:
                    row["opacity"] = opacity
                if color:
                    row["color"] = list(color)
                if differs:
                    uneven.append(row["name"])
                bounds = _bounds(body)
                if bounds:
                    row["bounds_mm"] = bounds
                out.append(row)
                if colored_faces(body):
                    ctx.warn(f"Info: {body.name}: some of its faces have an appearance of their own; "
                             "a body rebuilt from its steps gets one color")
            except Exception as exc:
                ctx.warn(f"{comp.name}/{getattr(body, 'name', 'body')}: {exc}; left native")
        if uneven:
            ctx.warn(uneven_note(comp.name, uneven))
    return out
