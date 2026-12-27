"""Helpers for reading Fusion objects by their attribute names."""

from . import formulas


def type_name(obj):
    """The short Fusion type name, e.g. "ExtrudeFeature" for "adsk::fusion::ExtrudeFeature"."""
    return str(getattr(obj, "objectType", "")).split("::")[-1]


DIRECT = "the design has no timeline in Fusion (direct modeling), so its shapes are exported without steps"


class NoTimeline:
    """Stands in for the timeline of a design made with direct modeling, which has none."""
    count = 0
    markerPosition = 0

    def item(self, index):
        raise IndexError(index)

    def moveToEnd(self):
        return True


def is_direct(design):
    """Whether Fusion keeps no history for this design; asking it for a timeline is an error then."""
    try:
        return int(design.designType) == 0  # DirectDesignType
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def timeline_of(design):
    return NoTimeline() if is_direct(design) else design.timeline


def collapsed(entry):
    """Whether a timeline item is a closed group. Fusion lists its steps nowhere else then."""
    return bool(getattr(entry, "isGroup", False)) and bool(getattr(entry, "isCollapsed", False))


def timeline_entries(timeline):
    """Every item of a timeline that is only read, with the steps of closed groups in their place."""
    found = []

    def add(entry):
        found.append(entry)
        if collapsed(entry):
            for index in range(entry.count):
                add(entry.item(index))
    for index in range(timeline.count):
        add(timeline.item(index))
    return found


def refuse_collapsed(entry):
    """Stop where a closed group would lose its steps: Fusion can't roll to a step inside one."""
    if collapsed(entry):
        raise ValueError(f"the timeline group {entry.name} is collapsed, so its steps can't be read. "
                         "Expand it in Fusion's timeline and export again")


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


# Timeline items that make and change no shape, and that nothing else in the export reads. The text
# says what is lost. Only types whose documented members hold no body, face, or edge of their own
# belong here: an item listed by mistake would drop its shape without a refusal.
NOT_CARRIED_OVER = {
    "RigidGroup": "the rigid group isn't carried over; its components keep their places, "
                  "but nothing holds them together",
    "MotionLink": "the motion link isn't carried over; the joints it links move independently",
    "TangentRelationship": "the tangent relationship isn't carried over; its parts keep their places, "
                           "but no longer slide along each other",
    "Canvas": "the canvas isn't carried over; its image is missing from the export",
    "UserCoordinateSystem": "the coordinate system isn't carried over; sketches and steps that use it "
                            "keep their places, but no longer follow it",
    "Decal": "the decal isn't carried over; the faces under it come out without its image",
}


def no_shape_notes(kind, label, suppressed, why=None):
    """The Info note for a skipped item of NOT_CARRIED_OVER, and the warning for what is lost.
    A suppressed item has no effect in Fusion either, so nothing is lost with it. `why` is the reason,
    where there is one to give."""
    if suppressed:
        return f"Info: {label}: suppressed {kind} skipped", None
    return (f"Info: {label}: {kind} carries no geometry; skipped",
            f"{label}: {NOT_CARRIED_OVER[kind]}" + (f" ({why})" if why else ""))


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
    """The value of a ModelParameter, which remembers its formula, or of a plain number."""
    if p is None:
        return default
    return formulas.read(p, getattr(p, "value", p))


class Context:
    """State shared while walking the timeline."""

    def __init__(self):
        self.design = None
        # The open design that shows a linked part, for the shapes the linked design can't export itself.
        self.host_design = None
        self.warnings = []
        self.step_directory = None
        # A list where one body without a shape is noted and left out, instead of all of its
        # component's: (name, why). None when that isn't wanted.
        self.left_out = None
        # sketch entityToken -> timeline id, and entity token -> id within its sketch
        self.sketch_ids = {}
        self.sketch_entries = {}
        # timeline id -> the component that holds the sketch, to read whether Fusion hides it
        self.sketch_owners = {}
        # timeline id of a sketch row added for a step that uses it -> the 3x4 placement in mm it
        # was moved by into that step's component, or None
        self.copied_sketches = {}
        # the same id -> where to read the sketch's place again, for a later step that uses the row
        self.copied_sources = {}
        # the ids whose place the step being read has checked itself
        self.checked_sketches = set()
        # the ids whose place can't follow a formula, because a step measured from there to the model
        self.still_sketches = set()
        self.entity_ids = {}
        # Curves that leave their sketch's plane, token -> (row id, curve id). Apart from entity_ids, so
        # that only a path can use one: such a curve never bounds a flat profile.
        self.spatial_curves = {}
        # Entity token of a sketch curve that isn't exported -> why not.
        self.curve_refusals = {}
        # (timeline id, curve id) of a line shorter than a corner is wide -> (its length in mm,
        # whether both ends are on one other point, whether a region of the sketch uses it)
        self.tiny_lines = {}
        # timeline id of a sketch -> its curves by id, to find the one under a piece of a region
        self.curve_rows = {}
        # Base-feature BRepEdge token -> (generated sketch id, curve id).
        self.base_edge_refs = {}
        # Exported base flange entries, in timeline order.
        self.sheet_bases = []
        # The key of the part being read, for a step that changes several parts' bodies, else None.
        self.own_part = None
        # The bodies of this part that such a step changes, else None.
        self.cut_bodies = None
        # Name of an offset of faces -> the rows of `done` whose faces it moved, only in a trial (see `tries`).
        self.offset_makers = {}
        self.offset_rows = {}  # {id of an offset: all rows it is exported as}
        # The entries of the offsets that the mirror being read has to repeat.
        self.repeated_offsets = []
        # Fusion feature name -> the names of the steps it was split into, or None when a
        # pattern can't name them, or a text that says why it can't be repeated.
        self.split_steps = {}
        # Set once a copied body stands in the place of its source: "same component" or "other component".
        self.body_copies = None
        # Bodies the exported steps so far have named.
        self.named_bodies = set()
        # The names of the surface bodies that exported Offset steps made. A later step that works
        # with one names it instead of its plane.
        self.offset_surfaces = set()
        # Names of symmetric patterns exported as two one-sided ones.
        self.split_patterns = set()
        # Mirrors of both bodies and features, which are written as two mirrors: the name of
        # each body they made -> the mirror's name, and the names of the mirrors.
        self.mirrored_bodies = {}
        self.split_mirrors = set()
        # The versions.Marks that a first reading keeps, and when another reading of the part has to be
        # done (see versions.py).
        self.marks = None
        self.until = None
        # The versions.Without of a reading that does without steps that SolidCraft refused, else None.
        self.without = None
        # Whether this reading may take a step that only SolidCraft can prove, and the names of the steps
        # where that would help or did (see `tries`).
        self.trying = False
        self.tried = []
        # A proven ridge cut may rescue a refused fillet without adding a timeline step.
        self.narrow_round_ways = False
        self.try_failures = {}
        # The place in the timeline of the step being read, and the place of each step by its id.
        self.place = None
        self.step_places = {}
        # What a Move did, by its token. Fusion gives its bodies only with the marker just before it, and
        # a pattern of it is read later.
        self.moves_read = {}
        # (where, place, body name) -> the stored shape of a body at that position of the timeline.
        # Every reading of one part shares them, so each is written once.
        self.shapes = {}
        # How many STEP files this reading wrote.
        self.step_files = 0

    def path_curve(self, curve):
        """(sketch row id, curve id) of a curve that a path or rail follows, flat or not."""
        spatial = self.resolve(self.spatial_curves, curve)
        if spatial is not None:
            return spatial
        parent = getattr(curve, "parentSketch", None)
        return (self.resolve(self.sketch_ids, parent) if parent is not None else None,
                self.resolve(self.entity_ids, curve))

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

    def tries(self, name, why):
        """Whether the most likely reading of the step `name` may be taken, although `why` says that Fusion
        doesn't prove it. Only a trial of the part may: the converter keeps that one only when SolidCraft
        builds exactly Fusion's bodies from it (see versions.py)."""
        if name not in self.tried:
            self.tried.append(name)
        if self.trying:
            self.warn(f"Info: {name}: {why}. The most likely reading is used, because the part SolidCraft builds "
                      "with it matches Fusion's")
        return self.trying


def curve_weights(curve):
    """A rational curve's weights. Fusion gives them only through `getData`: whether it worked,
    then the control points, degree, knots, whether it is rational, weights, and whether periodic."""
    data = curve.getData()
    return list(data[5]) if data and data[0] else []
