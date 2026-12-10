"""Helpers for reading Fusion objects by their attribute names."""


def type_name(obj):
    """The short Fusion type name, e.g. "ExtrudeFeature" for "adsk::fusion::ExtrudeFeature"."""
    return str(getattr(obj, "objectType", "")).split("::")[-1]


def token(obj):
    """A stable key for an entity: its entityToken, else its identity."""
    t = getattr(obj, "entityToken", None)
    return t if t else id(obj)


def items(collection):
    """A Fusion collection, a list or a single object as a list. None gives []."""
    if collection is None:
        return []
    try:
        return list(collection)
    except TypeError:
        if hasattr(collection, "item") and hasattr(collection, "count"):
            return [collection.item(i) for i in range(collection.count)]
        return [collection]  # a single object where a collection was allowed


def param_value(p, default=None):
    """The value of a ModelParameter, or of a plain number."""
    if p is None:
        return default
    return getattr(p, "value", p)


class Context:
    """State shared while walking the timeline."""

    def __init__(self):
        self.warnings = []
        self.step_directory = None
        # sketch entityToken -> timeline id, and entity token -> id within its sketch
        self.sketch_ids = {}
        self.sketch_entries = {}
        self.entity_ids = {}
        # Base-feature BRepEdge token -> (generated sketch id, curve id).
        self.base_edge_refs = {}

    def warn(self, text):
        self.warnings.append(text)
