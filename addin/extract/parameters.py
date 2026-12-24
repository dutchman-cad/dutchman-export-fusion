"""Reads the design's parameters."""

from . import design_data, units
from .common import items


def extract_parameters(design, warn=lambda text: None):
    """The parameters as rows. A user parameter that can't be stated is left out and named; it must
    not take the others along."""
    # Fusion lists the user parameters in the order of its Change Parameters window.
    user_names = {p.name for p in items(design.userParameters)}
    out = []
    for p in items(design.allParameters):
        name, user = str(p.name), p.name in user_names
        unit = str(getattr(p, "unit", "") or "")
        quantity = units.quantity_of(unit)
        if user and unit and quantity == "unitless":
            # An area, a mass, or a speed: its number is in Fusion's own units, and the model has no field
            # for them. A parameter that uses it gets its value.
            warn(f"Info: parameter {name}: a parameter in {unit} can't be exported; left out")
            continue
        try:
            value = units.internal_to_model(p.value, quantity)
        except (RuntimeError, TypeError, ValueError):  # Fusion raises for the value of a text parameter
            stated = design_data.text_parameter(p) if user else None
            if stated is not None:
                out.append(design_data.note_parameter(
                    {"name": name, "kind": "user", "expression": stated, "unit": "", "quantity": "text"}, p))
            elif user:
                warn(f"Info: parameter {name}: it holds no number, such as a text parameter; left out")
            continue
        entry = {
            "name": name,
            "kind": "user" if user else "model",
            "expression": str(getattr(p, "expression", "") or ""),
            "unit": unit,
            "quantity": quantity,
            "value": value,
        }
        out.append(design_data.note_parameter(entry, p))
    return out
