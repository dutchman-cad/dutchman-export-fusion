"""Reads a Fusion design into the neutral Dutchman model (dutchman-export.model/1).

Everything here works on plain objects with the attribute names of Fusion's
adsk.fusion API, so the logic can be tested without Fusion.
"""

from .model import MODEL_SCHEMA, extract_design

__all__ = ["MODEL_SCHEMA", "extract_design"]
