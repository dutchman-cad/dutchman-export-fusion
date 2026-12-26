"""Fusion's API stores lengths in centimeters, areas in cm^2, volumes in cm^3
and angles in radians. The neutral model uses millimeters and degrees."""

import math

from . import formulas

CM_TO_MM = 10.0
CM2_TO_MM2 = 100.0
CM3_TO_MM3 = 1000.0
# A millionth of a micrometer: far below what any check here looks at.
POINT_DIGITS = 9

LENGTH_UNITS = {"mm", "cm", "m", "um", "in", "ft", "yd", "mil"}
ANGLE_UNITS = {"deg", "rad", "grad"}


def cm_to_mm(value):
    return formulas.converted(value, float(value) * CM_TO_MM)


def rad_to_deg(value):
    return formulas.converted(value, math.degrees(float(value)))


def point3_mm(p):
    """A Point3D or Vector3D in cm to [x, y, z] in mm."""
    return [cm_to_mm(p.x), cm_to_mm(p.y), cm_to_mm(getattr(p, "z", 0.0))]


def point2_mm(p):
    """A sketch-space point in cm to [x, y] in mm, without the noise of Fusion's own arithmetic.

    Two lines that lie on each other in Fusion can differ by 1e-13 mm. A SolidCraft that takes them
    for two different lines finds no closed profile between them."""
    return [round(cm_to_mm(p.x), POINT_DIGITS) + 0.0, round(cm_to_mm(p.y), POINT_DIGITS) + 0.0]


def vector3(v):
    """A direction: no unit conversion."""
    return [float(v.x), float(v.y), float(v.z)]


def quantity_of(unit):
    if unit in LENGTH_UNITS:
        return "length"
    if unit in ANGLE_UNITS:
        return "angle"
    return "unitless"


def internal_to_model(value, quantity):
    """A parameter's internal value to millimeters, degrees or the plain number."""
    if quantity == "length":
        return cm_to_mm(value)
    if quantity == "angle":
        return rad_to_deg(value)
    return float(value)
