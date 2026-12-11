"""Reads the design's parameters."""

from . import units
from .common import items


def extract_parameters(design):
    user_names = {p.name for p in items(design.userParameters)}
    out = []
    for p in items(design.allParameters):
        unit = str(getattr(p, "unit", "") or "")
        quantity = units.quantity_of(unit)
        entry = {
            "name": str(p.name),
            "kind": "user" if p.name in user_names else "model",
            "expression": str(getattr(p, "expression", "") or ""),
            "unit": unit,
            "quantity": quantity,
            "value": units.internal_to_model(p.value, quantity),
        }
        comment = getattr(p, "comment", "")
        if comment:
            entry["comment"] = str(comment)
        out.append(entry)
    return out
