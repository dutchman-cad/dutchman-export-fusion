"""Reads each solid body's mass properties from Fusion's physicalProperties."""

from . import units
from .common import items


def _properties(body):
    """Mass properties at the highest accuracy Fusion offers, else its default."""
    try:
        import adsk.fusion  # type: ignore

        accuracy = adsk.fusion.CalculationAccuracy.VeryHighCalculationAccuracy
        return body.getPhysicalProperties(accuracy)
    except Exception:
        return body.physicalProperties


def extract_bodies(design, ctx):
    components = items(design.allComponents)
    if len(components) > 1:
        ctx.warn("the design has more than one component; body properties are in each component's own space")
    out = []
    for comp in components:
        for body in items(comp.bRepBodies):
            if not getattr(body, "isSolid", True):
                continue
            try:
                props = _properties(body)
                out.append({
                    "name": str(body.name),
                    # A hidden body is still part of the design: it is written, then hidden.
                    "visible": bool(getattr(body, "isLightBulbOn", True)),
                    "volume_mm3": float(props.volume) * units.CM3_TO_MM3,
                    "area_mm2": float(props.area) * units.CM2_TO_MM2,
                    "center_of_mass_mm": units.point3_mm(props.centerOfMass),
                })
            except Exception as exc:
                ctx.warn(f"{comp.name}/{getattr(body, 'name', 'body')}: {exc}; left native")
    return out
