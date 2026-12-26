"""A full record of a design: everything Fusion says about it at every marker place, read once.

The readers of this folder write down what they understand. This one understands nothing: it reads
every property of every object it meets, so a new reader can be written and tried later, without
Fusion. `tools/play_record.py` gives the record back as objects for the same readers.

The record is a dict:
  format, fusion          the version of this layout, and of Fusion
  pool                    {hash: {property: value}}, each text once, however often it is met. A record with a
                          `spool` has them in that file, one line each: the hash, a tab, and the JSON
  states                  one for each marker place read: {"marker": n, "objects": {key: hash}, "gone": [key]}, with
                          only what is new, changed, or gone since the state before
  steps                   {"<body key>|<revision>": {"shape": STEP text, "color": STEP text, "error": text}}
  cost                    seconds and counts by kind of work
  seconds                 what Fusion took for each property, slowest first

`packed` makes a small one of it to write to a file (format 3): each key is there once.
  keys                    [n, text]: the key number n, a dot, and the text; n is null for a key without a dot
  states                  "objects": [[number of the key, hash]], "gone": [number of the key]

A value is a plain JSON value, or a list with a word in front:
  ["ref", key]            another object of the same state
  ["list", [values], own] a collection; `own` holds the hash of the collection's own properties
  ["error", text]         Fusion refused the property
  ["back", kind]          an object without a token that leads back to one like its owner, or one that Fusion
                          can't name at this place, met inside another such one
A key is the object's token; a face, edge, or vertex has its body's key and its number in the body.
An object without a token, such as an extent, has its owner's key and the property's name."""

import hashlib
import json
import re
import time

FORMAT = 2

# Objects that lead out of the design, or that make something when they are read.
_CLOSED = {"Application", "UserInterface", "Document", "FusionDocument", "Documents", "Attributes", "DataFile",
           "DataProject", "DataFolder", "Products", "Materials", "Appearances", "MaterialLibrary", "MeshManager",
           "ExportManager", "UnitsManager", "FusionUnitsManager", "Preferences", "CustomGraphicsGroups",
           "Workspaces", "CAMManager", "RenderManager"}
# What adsk.core has beside the user interface: shapes and values. Its other objects are menus, commands,
# and the like, which lead to all of Fusion.
_CORE = re.compile(r"(Point|Vector|Matrix|Line|InfiniteLine|Circle|Arc|Ellipse|EllipticalArc|EllipticalCon|"
                   r"EllipticalCyl|Nurbs|Plane|Cylinder|Cone|Sphere|Torus|Curve|Surface|(Oriented)?BoundingBox|Color|"
                   r"Appearance|Material|ObjectCollection|ValueInput)[A-Za-z0-9]*")
# Named by key wherever they are met. Only `walk` decides which of them are read.
_TOPOLOGY = {"BRepFace": "f", "BRepEdge": "e", "BRepVertex": "v"}
# Objects without a token that are still one and the same wherever they are met.
_NAMED = {"Design": "design", "Appearance": "appearance", "Material": "material", "UserParameter": "parameter",
          "ModelParameter": "parameter"}
_SKIP = {"this", "thisown", "classType", "isValid", "attributes", "application", "parentDocument", "meshManager",
         "displayMesh", "thisptr", "isTemporary"}
# Methods without arguments that readers call. They are kept as if they were properties, with "()".
_ASK = {"getParameterExtents", "getAsCoordinateSystem", "getEndPoints", "asArray", "getData", "parametricRange",
        "getContinuity", "asCurves", "areaProperties"}
# Read at the step that made them and at the end of the timeline, not at every place in between.
_ELSEWHERE = ("Component", "Occurrence", "Design", "Sketch", "Parameter", "Feature", "Joint", "JointOrigin",
              "AsBuiltJoint", "RigidGroup", "TimelineObject", "TimelineGroup", "Snapshot", "ConstructionPlane",
              "ConstructionAxis", "ConstructionPoint", "Appearance", "Material")
# What a step can change about a component. The rest is read at the end.
_CHANGING = {"Component": ("objectType", "entityToken", "name", "bRepBodies", "parentDesign", "occurrences"),
             "Design": ("objectType", "rootComponent", "designType", "allComponents")}
# Worked out by Fusion over the whole assembly, and slow in a big one.
_EXACT = {"orientedMinimumBoundingBox", "preciseBoundingBox"}
_SLOW = {"Component": {"physicalProperties", *_EXACT}, "Occurrence": {"physicalProperties", *_EXACT},
         "Design": {"physicalProperties"}, "BRepBody": _EXACT}
# Lists without a token that very many objects lead to. Each is read once at a place.
_ONCE = {"Timeline", "TimelineGroups", "TimelineGroup"}
# Left out: a part of a body leads back to the whole shell that it is in, and Fusion measures that one anew each
# time. In a part with 182 faces this took 13 minutes. A profile's face is a copy that no other object leads to.
_LEFT_OUT = {"BRepFace": {"shell", "lump"}, "BRepEdge": {"shell", "lump"}, "BRepVertex": {"shell", "lump"},
             "BRepCoEdge": {"body"}, "BRepLoop": {"body"}, "Profile": {"face"}}
# Of these only their number and kind matter. Their faces are the body's.
_ONLY = {"BRepShell": ("objectType", "isClosed", "isVoid"), "BRepLump": ("objectType", "isClosed")}
# What is read of a sketch that isn't there yet at a place. All its curves lead to each other, and without
# tokens each would be read again wherever it's met: in a part with 31 sketches that never came to an end.
_UNNAMED = {"Sketch": ("objectType", "name", "revisionId")}
_PLAIN = (bool, int, float, str, type(None))
_names = {}


def _kind(obj):
    said = getattr(obj, "objectType", None)
    return said.rsplit("::", 1)[-1] if isinstance(said, str) else type(obj).__name__


def _properties(obj):
    """The names of an object's properties and of the methods in _ASK. Found once for each class."""
    kind = type(obj)
    if hasattr(obj, "__dict__") and kind.__name__ == "SimpleNamespace":  # a stand-in of the tests
        names = [n for n in vars(obj) if n not in _SKIP]
        return [n for n in names if not callable(getattr(obj, n))], [n for n in names if n in _ASK]
    if hasattr(kind, "recorded_properties"):  # an object that is played back from a record
        return obj.recorded_properties(), []
    if kind not in _names:
        plain, asked = [], []
        for name in dir(kind):
            if name.startswith("_") or name in _SKIP:
                continue
            if isinstance(getattr(kind, name, None), property):
                plain.append(name)
            elif name in _ASK:
                asked.append(name)
        _names[kind] = plain, asked
    return _names[kind]


def _is_closed(obj, kind):
    said = getattr(obj, "objectType", None)
    return kind in _CLOSED or (isinstance(said, str) and said.startswith("adsk::core::")
                               and _CORE.fullmatch(kind) is None)


class Recorder:
    """Reads one open design. `check` is called often and may raise to stop the reading."""

    def __init__(self, design, version="", check=lambda: None, spool=None):
        self.design = design
        self.spool = spool  # an open file for the pool, so that a large design doesn't fill the memory
        self.kept = set()   # the hashes that the pool has
        self.check = check
        self.seconds, self._paused = {}, float("-inf")
        self.pool, self.states, self.steps, self._last = {}, [], {}, {}
        self.kinds, self.refused, self.cost = {}, {}, {"objects": 0, "values": 0, "refused": 0}
        self.version = version
        self.end = False  # whether the place read now is the last one, where everything is read
        self._bodies = {}  # body key: (revision, {key: hash}) of its last full reading
        self._parts, self._settled = {}, {}  # what is read of each body at this place, and whether it's unchanged
        self._objects = None
        self._known = []  # (list, its value) of the lists in _ONCE that were read at this place
        self._open = []   # those that are being read now, one inside the other
        self._queue = None
        self._above = frozenset()
        self._refused_token = False  # whether Fusion had a token to give, but not at this place
        self._unnamed = False        # whether an object with such a token is being read
        self._at, self._home = "", None  # the key of the object that is read now, and of the body it is on

    # --- one value ---------------------------------------------------------------------------------
    def _put(self, facts):
        text = json.dumps(facts, sort_keys=True, separators=(",", ":"))
        name = hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]
        if name not in self.kept:
            self.kept.add(name)
            if self.spool is None:
                self.pool[name] = facts
            else:
                self.spool.write(f"{name}\t{text}\n")
        return name

    def _hold(self, key, facts):
        """Note the facts of an object, and which body it belongs to."""
        self._objects[key] = name = self._put(facts)
        if self._home:
            self._parts.setdefault(self._home, {})[key] = name

    def key_of(self, obj):
        """The object's own key, or None for one that only its owner names."""
        kind = _kind(obj)
        if kind in _TOPOLOGY:
            try:
                return f"{self.key_of(obj.body)}/{_TOPOLOGY[kind]}{obj.tempId}"
            except (AttributeError, RuntimeError):
                pass
        where = ""
        try:
            context = getattr(obj, "assemblyContext", None)
            if context is not None:
                where = "@" + str(context.entityToken)
        except RuntimeError:
            pass
        try:
            token = getattr(obj, "entityToken", None)
        except RuntimeError:
            token, self._refused_token = None, True
        if not token and kind in _NAMED:
            return self._name_of(obj, kind)
        return token + where if token else None

    def _key_at(self, found, kind, path):
        """The key of an object met at `path`. What a body's faces, edges, and vertices lead to is on that
        body too, so Fusion isn't asked for the body's token each time. Only a native object is on another."""
        if self._home and kind in _TOPOLOGY and "nativeObject" not in path[len(self._at):]:
            try:
                return f"{self._home}/{_TOPOLOGY[kind]}{found.tempId}"
            except (AttributeError, RuntimeError):
                pass
        return self.key_of(found)

    def _name_of(self, obj, kind):
        try:
            if kind == "Design":
                return "design:" + str(self.key_of(obj.rootComponent))
            return f"{_NAMED[kind]}:{getattr(obj, 'id', None) or obj.name}"
        except (AttributeError, RuntimeError):
            return None

    def value(self, found, path, depth):
        self.cost["values"] += 1
        if isinstance(found, _PLAIN):
            return found if found == found and found not in (float("inf"), float("-inf")) else str(found)
        if isinstance(found, (list, tuple)) or type(found).__name__.endswith("Vector"):
            return ["list", [self.value(each, f"{path}[{at}]", depth) for at, each in enumerate(found)], None]
        kind = _kind(found)
        if _is_closed(found, kind):
            return ["closed", kind]
        self._refused_token = False
        key = self._timed("keys", self._key_at, found, kind, path)
        if key is not None:
            if key not in self._objects and (self.end or not kind.endswith(_ELSEWHERE)):
                self._queue.append((key, found))
            return ["ref", key]
        if kind in _ONCE:
            # Fusion gives another object for the same list each time, but the two are equal.
            def same(known):
                return known is found or (type(found).__name__ != "SimpleNamespace" and known == found)
            for known, said in self._known:
                if same(known):
                    return said
            if any(same(each) for each in self._open):  # met again inside itself
                return ["back", kind]
            # Every later place gets this reading, so it's whole wherever it is met first: below a step, too.
            above, self._above = self._above, frozenset({kind})
            unnamed, self._unnamed = self._unnamed, False
            self._open.append(found)
            try:
                said = self._inside(found, path, depth)
            finally:
                self._above, self._unnamed = above, unnamed
                self._open.pop()
            self._known.append((found, said))
            return said
        if kind in self._above and kind != "SimpleNamespace":  # that one is a stand-in without a kind
            return ["back", kind]
        if not self._refused_token or kind.startswith("BRep"):  # a body's loops never have a token
            return self._inside(found, path, depth)
        if self._unnamed:
            return ["back", kind]
        self._unnamed = True
        try:
            return self._inside(found, path, depth)
        finally:
            self._unnamed = False

    def _inside(self, found, path, depth):
        """The value of an object without a key: what it holds is written where it's met."""
        if hasattr(found, "count") and hasattr(found, "item"):
            try:
                inside = [self.value(found.item(at), f"{path}[{at}]", depth + 1) for at in range(found.count)]
            except (RuntimeError, AttributeError, TypeError) as exc:
                return ["error", str(exc)[:300]]
            return ["list", inside, self._put(self.facts(found, path, depth + 1))]
        self._hold(path, self.facts(found, path, depth + 1))
        return ["ref", path]

    def facts(self, obj, path, depth):
        """The properties of one object. `self._above` holds the kinds of the owners it is met through, so
        an object that leads back to them, such as a face's loop by way of its edges, ends there."""
        kind = _kind(obj)
        above = self._above
        self._above = (above if depth else frozenset()) | {kind}
        try:
            return self._facts(obj, kind, path, depth)
        finally:
            self._above = above

    def _facts(self, obj, kind, path, depth):
        self.cost["objects"] += 1
        self._pause()
        self.kinds[kind] = self.kinds.get(kind, 0) + 1
        plain, asked = _properties(obj)
        slow = _SLOW.get(kind, ())
        left_out, only = _LEFT_OUT.get(kind, ()), _ONLY.get(kind, plain)
        if self._unnamed:
            only = _UNNAMED.get(kind, only)
        plain = [n for n in plain if n not in slow and n not in left_out and n in only
                 and (self.end or n in _CHANGING.get(kind, plain))]
        facts = {}
        for name in plain:
            try:
                facts[name] = self.value(self._timed(f"{kind}.{name}", getattr, obj, name), f"{path}.{name}", depth)
            except (RuntimeError, AttributeError, TypeError, ValueError, NotImplementedError) as exc:
                self._refuse(kind, name, facts, exc)
        for name in asked:
            try:
                facts[name + "()"] = self.value(self._timed(f"{kind}.{name}()", getattr(obj, name)), f"{path}.{name}()", depth)
            except (RuntimeError, AttributeError, TypeError, ValueError, NotImplementedError) as exc:
                self._refuse(kind, name + "()", facts, exc)
        return facts

    def _timed(self, what, read, *args):
        """What `read` gives. The seconds that Fusion takes for it are added up by property."""
        began = time.perf_counter()
        try:
            return read(*args)
        finally:
            self.seconds[what] = self.seconds.get(what, 0.0) + time.perf_counter() - began

    def _pause(self):
        """Let `check` run twice a second. It can redraw Fusion's window, which takes long in a large design."""
        now = time.perf_counter()
        if now - self._paused >= 0.5:
            self._timed("check", self.check)
            self._paused = time.perf_counter()

    def _refuse(self, kind, name, facts, exc):
        facts[name] = ["error", str(exc)[:300]]
        self.cost["refused"] += 1
        self.refused[f"{kind}.{name}"] = self.refused.get(f"{kind}.{name}", 0) + 1

    # --- one place of the marker -------------------------------------------------------------------
    def walk(self, starts):
        """Read `starts` and everything they lead to, at the place where the marker is now."""
        self._objects, self._queue, self._known = {}, [], []
        self._parts, self._settled = {}, {}
        for obj in starts:
            key = self.key_of(obj)
            if key and key not in self._objects:
                self._queue.append((key, obj))
            elif not key:
                self.value(obj, f"start{len(self._objects)}", 0)
        while self._queue:
            key, obj = self._queue.pop()
            if key in self._objects:
                continue
            kind = _kind(obj)
            # Fusion's tokens have slashes too, so only the last one is before the number in the body.
            home = key if kind == "BRepBody" else key.rsplit("/", 1)[0] if kind in _TOPOLOGY and "/" in key else None
            # A face can be met before its body. Either way the body says first whether it changed.
            if home and self._same_body(home, obj, kind) and key in self._objects:
                continue
            self._objects[key] = None
            self._at, self._home = key, home
            facts = self.facts(obj, key, 0)
            self._hold(key, facts)
            if kind == "BRepBody":
                self._bodies[key] = (facts.get("revisionId"), self._parts[key])
        self._at, self._home = "", None
        return self._objects

    def _same_body(self, key, obj, kind):
        """Take a body that Fusion says is unchanged from the reading before, with all that belongs to it."""
        if key not in self._settled:
            before, same = self._bodies.get(key), False
            try:
                body = obj if kind == "BRepBody" else obj.body
                same = before is not None and before[0] == body.revisionId
            except (AttributeError, RuntimeError):
                pass
            if same:
                self._parts[key] = before[1]
                for name, value in before[1].items():
                    self._objects.setdefault(name, value)
            self._settled[key] = same
        return self._settled[key]

    def state(self, marker, starts, end=False):
        began = time.time()
        self.end = end
        before, now = self._last, self.walk(starts)
        self._last = now
        self.states.append({"marker": marker, "objects": {key: facts for key, facts in now.items() if before.get(key) != facts},
                            "gone": [key for key in before if key not in now], "seconds": round(time.time() - began, 3)})

    def bodies(self, bodies, write):
        """The STEP file of each solid or surface that has none for its present revision."""
        for body in bodies:
            name = f"{self.key_of(body)}|{getattr(body, 'revisionId', None)}"
            if name in self.steps:
                continue
            self._pause()
            began = time.time()
            try:
                self.steps[name] = write(body)
            except (RuntimeError, OSError, ValueError) as exc:
                self.steps[name] = {"error": str(exc)[:300]}
            self.cost["step files"] = self.cost.get("step files", 0) + 1
            self.cost["step seconds"] = self.cost.get("step seconds", 0) + time.time() - began

    def record(self):
        return {"format": FORMAT, "fusion": self.version, "pool": self.pool, "states": self.states, "steps": self.steps,
                "cost": self.cost, "kinds": self.kinds, "refused": self.refused,
                "seconds": dict(sorted(self.seconds.items(), key=lambda each: -each[1]))}


def packed(record):
    """The record with each key written once. A key has its owner's in front, and Fusion's tokens are long."""
    numbers, keys = {}, []

    def number(key):
        open_ = []
        while key is not None and key not in numbers:
            owner, dot, last = key.rpartition(".")
            open_.append((key, owner if dot else None, last))
            key = owner if dot else None
        for each, owner, last in reversed(open_):
            numbers[each] = len(keys)
            keys.append([numbers.get(owner), last])
        return numbers[open_[0][0] if open_ else key]

    states = [{**state, "objects": [[number(key), facts] for key, facts in state["objects"].items()],
               "gone": [number(key) for key in state["gone"]]} for state in record["states"]]
    return {**record, "format": 3, "keys": keys, "states": states}


def record_design(design, version="", write=None, check=lambda: None, spool=None):
    """The full record of `design`. The marker visits each place once and goes back to where it was, and so
    does what a roll moved: a move that was never captured is lost then. With `spool`, an open text file, the
    pool goes there while it is read."""
    from . import progress
    from .common import timeline_of
    from .runner import UNRESTORED, joint_poses, placements, put_back
    timeline = timeline_of(design)
    recorder = Recorder(design, version, check, spool)
    marker, count = timeline.markerPosition, getattr(timeline, "count", 0)
    stands, left, stopped = (joint_poses(design), placements(design)), [], None

    def here(place, entities):
        recorder.state(place, [design] + list(design.allComponents) + entities, end=place == marker)
        if write is not None:
            recorder.bodies([body for component in design.allComponents for body in component.bRepBodies], write)

    try:
        for place in range(marker + 1):
            check()
            timeline.markerPosition = place
            # A step's picks can be read just before it, what it made just after it.
            near = []
            for at in (place - 1, place):
                if 0 <= at < count:
                    item = timeline.item(at)
                    near.append(item)
                    try:
                        near.append(item.entity)
                    except (RuntimeError, AttributeError):
                        pass
            here(place, near)
    except progress.Canceled as canceled:
        stopped = canceled
        raise
    finally:
        timeline.markerPosition = marker
        left = put_back(*stands)
        if left and stopped is not None:
            stopped.unchanged = False
            stopped.notes.append(UNRESTORED + ", ".join(left))
        stopped = None
    record = recorder.record()
    if left:
        record["left moved"] = left
    return record
