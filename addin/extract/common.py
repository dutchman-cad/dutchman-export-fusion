"""Helpers for reading Fusion objects by their attribute names."""


def type_name(obj):
    """The short Fusion type name, e.g. "ExtrudeFeature" for "adsk::fusion::ExtrudeFeature"."""
    return str(getattr(obj, "objectType", "")).split("::")[-1]


def token(obj):
    """A stable key for an entity: its entityToken, else its identity."""
    t = getattr(obj, "entityToken", None)
    return t if t else id(obj)


def component_key(component):
    """Scope a component token to its owning document, including unsaved designs."""
    document = None
    try:
        document = component.parentDesign.parentDocument
    except Exception:  # Older Fusion objects may omit or refuse these properties.
        pass
    # Fusion returns a new wrapper object on every property read, so never key by id(): the
    # same document must give the same key each time. A saved design has a cloud file id;
    # an unsaved one (only ever the open host design) is keyed by its name.
    document_key = None
    try:
        file_id = document.dataFile.id
        if file_id:
            document_key = ("file", str(file_id))
    except Exception:
        pass
    if document_key is None:
        try:
            document_key = ("name", str(document.name))
        except Exception:
            document_key = ("open design", "")
    try:
        entity_key = token(component)
    except Exception:
        entity_key = id(component)
    return document_key, entity_key


_PLACED_TYPES = ("Occurrence", "Joint", "AsBuiltJoint", "JointOrigin")


def native(obj):
    """The entity in its own component's space.

    In an assembly Fusion can hand back a face, edge or axis where its occurrence puts it. A part
    is written in its own space, so its entities must be read there.
    """
    try:
        if (obj is None or getattr(obj, "assemblyContext", None) is None
                or type_name(obj) in _PLACED_TYPES):
            return obj
        return getattr(obj, "nativeObject", None) or obj
    except RuntimeError:  # Fusion raises for a property the object does not offer
        return obj


def items(collection):
    """A Fusion collection, a list or a single object as a list. None gives []."""
    if collection is None:
        return []
    try:
        found = list(collection)
    except TypeError:
        if hasattr(collection, "item") and hasattr(collection, "count"):
            found = [collection.item(i) for i in range(collection.count)]
        else:
            found = [collection]  # a single object where a collection was allowed
    return [native(entry) for entry in found]


def param_value(p, default=None):
    """The value of a ModelParameter, or of a plain number."""
    if p is None:
        return default
    return getattr(p, "value", p)


class Context:
    """State shared while walking the timeline."""

    def __init__(self):
        self.design = None
        self.warnings = []
        self.step_directory = None
        # sketch entityToken -> timeline id, and entity token -> id within its sketch
        self.sketch_ids = {}
        self.sketch_entries = {}
        self.entity_ids = {}
        # Base-feature BRepEdge token -> (generated sketch id, curve id).
        self.base_edge_refs = {}
        # Exported base flange entries, in timeline order.
        self.sheet_bases = []
        # Mirrors of both bodies and features, which are written as two mirrors: the name of
        # each body they made -> the mirror's name, and the names of the mirrors.
        self.mirrored_bodies = {}
        self.split_mirrors = set()

    def resolve(self, mapping, entity):
        for candidate in (entity, getattr(entity, "nativeObject", None)):
            if candidate is None:
                continue
            key = token(candidate)
            if key in mapping:
                return mapping[key]
            if self.design is not None and hasattr(self.design, "findEntityByToken") and isinstance(key, str):
                for saved, value in mapping.items():
                    if isinstance(saved, str) and candidate in items(self.design.findEntityByToken(saved)):
                        return value
        return None

    def warn(self, text):
        self.warnings.append(text)
