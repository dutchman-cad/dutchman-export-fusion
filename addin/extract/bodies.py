"""Reads each solid body's mass properties from Fusion's physicalProperties, and each surface body's
area."""

from types import SimpleNamespace

from . import units
from .appearance import MAX_FACE_COLORS, body_look, colored_faces, face_looks
from .common import component_key, items
from .screen_colors import ScreenColors


def _properties(body):
    """Mass properties at the highest accuracy Fusion offers, else its default.

    For some solid bodies Fusion states the area at the highest accuracy, and a volume of zero.
    Zero isn't a measurement: the volume and the center then come from the next accuracy that
    gives a volume, and the area stays the most accurate one."""
    try:
        import adsk.fusion  # type: ignore

        levels = adsk.fusion.CalculationAccuracy
        best = body.getPhysicalProperties(levels.VeryHighCalculationAccuracy)
    except Exception:
        return body.physicalProperties
    if not getattr(body, "isSolid", False) or best.volume > 0:
        return best
    for name in ("HighCalculationAccuracy", "MediumCalculationAccuracy", "LowCalculationAccuracy"):
        try:
            props = body.getPhysicalProperties(getattr(levels, name))
            if props.volume > 0:
                return SimpleNamespace(volume=props.volume, area=best.area, centerOfMass=props.centerOfMass)
        except Exception:
            continue
    return best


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


def _face_colors(body, component, color, opacity, opacities, colors, placements):
    """The `face_colors` of a body row, and what to say about the colors that are lost."""
    name = getattr(body, "name", "body")
    try:
        entries, lost, over, unsaid = face_looks(body, component, color, opacity, opacities, colors, placements)
    except Exception as exc:
        return [], [f"Info: {name}: the colors of single faces are not exported: {exc}"]
    notes = [f"Info: {name}: the colors of {count} {'face' if count == 1 else 'faces'} with an appearance "
             f"of their own are not exported: {reason}" for reason, count in lost.items()]
    if over:
        notes.append(f"Info: {name}: only {MAX_FACE_COLORS:,} faces get a color of their own; "
                     f"{over:,} more get the body's color")
    if unsaid and colored_faces(body):
        notes.append(f"Info: {name}: some of its faces have an appearance of their own; "
                     "a body rebuilt from its steps gets one color")
    return entries, notes


def _look(body, component, opacities, colors, placements, screen):
    """(opacity, color, whether placements differ, face colors, notes, whether the colors come from
    the screen) of a body. `screen` has the colors that Fusion's API can't tell."""
    opacity, color, differs = body_look(body, component, opacities, colors, placements)
    if not screen.unsure(body, component, placements):
        faces, notes = _face_colors(body, component, color, opacity, opacities, colors, placements)
        return opacity, color, differs, faces, notes, False
    color, found, notes, differs = screen.look(body, component, placements, colors)
    faces = [{"color": list(shown), "points_mm": points, **({"opacity": opacity} if opacity < 1 else {})}
             for shown, points in found]
    return opacity, color, differs, faces, notes, True


def placed_looks(component, placements, screen):
    """Each solid body's (opacity, color, face colors, whether these are from the screen) as the
    exported assembly shows it, by name, and the names of the bodies whose placed copies show
    different colors."""
    looks, uneven, opacities, colors = {}, [], {}, {}
    for body in items(getattr(component, "bRepBodies", None)):
        try:
            if getattr(body, "isSolid", True):
                opacity, color, differs, faces, _, read = _look(body, component, opacities, colors, placements, screen)
                looks[str(body.name)] = opacity, color, faces, read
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
        opacity, color, faces, *read = looks[row["name"]]
        # Which faces differ depends on the body's look. A stored shape's faces aren't listed.
        before = row.get("opacity", 1), tuple(row.get("color") or ())
        if "step_text" not in row and (any(read) or before != (opacity, tuple(color or before[1]))):
            row.pop("face_colors", None)
            if faces:
                row["face_colors"] = faces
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
    # The parts of an assembly share the files that the colors on screen are read from.
    shared = getattr(design, "screen", None)
    screen = shared or ScreenColors(design)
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
                opacity, color, differs, faces, notes, _ = _look(body, comp, opacities, colors, here, screen)
                if opacity < 1:
                    row["opacity"] = opacity
                if color:
                    row["color"] = list(color)
                if differs:
                    uneven.append(row["name"])
                bounds = _bounds(body)
                if bounds:
                    row["bounds_mm"] = bounds
                if faces:
                    row["face_colors"] = faces
                out.append(row)
                for note in notes:
                    ctx.warn(note)
            except Exception as exc:
                ctx.warn(f"{comp.name}/{getattr(body, 'name', 'body')}: {exc}; left native")
        if uneven:
            ctx.warn(uneven_note(comp.name, uneven))
    if shared is None:
        for note in screen.notes():
            ctx.warn(note)
    return out


def extract_surface_bodies(design, ctx):
    """Each surface body, listed apart from the solids: it has no volume and no center. A body
    without faces is loose curves, which come over as sketch curves."""
    out = []
    for comp in items(design.allComponents):
        for body in items(comp.bRepBodies):
            if getattr(body, "isSolid", True) or not items(getattr(body, "faces", None)):
                continue
            try:
                row = {"name": str(body.name), "visible": bool(getattr(body, "isLightBulbOn", True)),
                       "area_mm2": float(body.area) * units.CM2_TO_MM2}
            except Exception as exc:
                ctx.warn(f"Info: {getattr(comp, 'name', 'Component')}/{getattr(body, 'name', 'body')}: surface body not measured: {exc}")
                continue
            bounds = _bounds(body)
            if bounds:
                row["bounds_mm"] = bounds
            out.append(row)
    return out
