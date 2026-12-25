"""Plays a full record (addin/extract/full_record.py) back as the objects it was read from.

`design = Player(record).design` stands in for the open design: the readers of addin/extract run on it as in
Fusion, and moving the marker shows the objects as they were at that place. What the record doesn't hold raises
RuntimeError, as a property does that Fusion refuses, and is counted in `Player.missing`: these are the
questions that still need Fusion."""

import collections
import math

_CORE = {"Point3D", "Vector3D", "Point2D", "Vector2D"}


class Vector:
    """Point3D and Vector3D, also for the points that readers make themselves."""

    def __init__(self, x=0.0, y=0.0, z=0.0, kind="Point3D"):
        self.x, self.y, self.z, self.objectType = float(x), float(y), float(z), "adsk::core::" + kind

    def __iter__(self):
        return iter((self.x, self.y, self.z))

    def asArray(self):
        return (self.x, self.y, self.z)

    def copy(self):
        return Vector(self.x, self.y, self.z, self.objectType[12:])

    @property
    def length(self):
        return math.sqrt(sum(v * v for v in self))

    def distanceTo(self, other):
        return math.dist(tuple(self), tuple(other))

    def dotProduct(self, other):
        return sum(a * b for a, b in zip(self, other))

    def crossProduct(self, o):
        return Vector(self.y * o.z - self.z * o.y, self.z * o.x - self.x * o.z, self.x * o.y - self.y * o.x, "Vector3D")

    def vectorTo(self, other):
        return Vector(*(b - a for a, b in zip(self, other)), kind="Vector3D")


class Several(list):
    """A collection: a list with Fusion's count and item, and with its own properties."""

    def __init__(self, player, values, own, path):
        super().__init__(values)
        self._player, self._own, self._path = player, own or {}, path

    @property
    def count(self):
        return len(self)

    def item(self, at):
        return self[at] if 0 <= at < len(self) else None

    def itemByName(self, name):
        return next((each for each in self if getattr(each, "name", None) == name), None)

    def itemById(self, name):
        return next((each for each in self if getattr(each, "id", None) == name), None)

    @property
    def markerPosition(self):
        if "markerPosition" not in self._own:
            raise AttributeError("markerPosition")
        return self._player.marker

    @markerPosition.setter
    def markerPosition(self, place):
        self._player.marker = place

    def moveToEnd(self):
        self._player.marker = self._player.last
        return True

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if name in self._own:
            return self._player.give(self._own[name], f"{self._path}.{name}")
        raise AttributeError(name)


class Thing:
    """One recorded object, as it is where the marker stands."""

    def __init__(self, player, key):
        self.__dict__.update(_player=player, _key=key)

    def __eq__(self, other):
        return isinstance(other, Thing) and other._key == self._key

    def __hash__(self):
        return hash(self._key)

    def __repr__(self):
        return f"<{self._player.facts(self._key).get('objectType', '?')} {self._key[-40:]}>"

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return self._player.read(self, name)

    def __setattr__(self, name, value):
        raise RuntimeError("a record can't be changed: " + name)


class Player:
    def __init__(self, record):
        if record["format"] != 1:
            raise ValueError(f"record format {record['format']} isn't known here")
        self.record, self.pool = record, record["pool"]
        self.states = {state["marker"]: state["objects"] for state in record["states"]}
        self.last = self.marker = max(self.states)
        self.missing = collections.Counter()
        self.places = collections.defaultdict(list)  # object -> marker places where it was read
        for marker in sorted(self.states):
            for key in self.states[marker]:
                self.places[key].append(marker)
        self.design = next(Thing(self, key) for key in self.states[self.last]
                           if self._type(key) == "Design")

    def _type(self, key):
        facts = self.pool.get(self.states[self.last].get(key) or "") or {}
        return str(facts.get("objectType", "")).rsplit("::", 1)[-1]

    def facts(self, key):
        """The object's properties here; else those of the next place after this one, else of the last before."""
        at = self.places.get(key)
        if not at:
            return {}
        place = self.marker if key in self.states.get(self.marker, ()) else next((p for p in at if p > self.marker), at[-1])
        return self.pool.get(self.states[place][key]) or {}

    def give(self, value, path):
        if not isinstance(value, list):
            return value
        word = value[0]
        if word == "error":
            raise RuntimeError(value[1])
        if word == "ref":
            facts = self.facts(value[1])
            kind = str(facts.get("objectType", "")).rsplit("::", 1)[-1]
            if kind in _CORE:
                return Vector(facts["x"], facts["y"], facts.get("z", 0.0), kind)
            return Thing(self, value[1])
        if word == "list":
            return Several(self, [self.give(each, path) for each in value[1]], self.pool.get(value[2]) if value[2] else {}, path)
        self.missing[f"{word} {value[1]}"] += 1
        raise RuntimeError(f"not in the record: {path} ({word})")

    def read(self, thing, name):
        facts = self.facts(thing._key)
        if name not in facts and name + "()" not in facts:
            facts = next((f for p in reversed(self.places.get(thing._key, [])) for f in [self.pool.get(self.states[p][thing._key]) or {}]
                          if name in f or name + "()" in f), facts)
        kind = str(facts.get("objectType", "?")).rsplit("::", 1)[-1]
        if name in facts:
            return self.give(facts[name], f"{kind}.{name}")
        if name + "()" in facts:
            return lambda: self.give(facts[name + "()"], f"{kind}.{name}()")
        method = getattr(self, "_do_" + name, None)
        if method is not None:
            return lambda *args: method(thing, *args)
        self.missing[f"{kind}.{name}"] += 1
        raise AttributeError(f"not in the record: {kind}.{name}")

    # --- the methods that readers call ----------------------------------------------------------------
    def _do_rollTo(self, item, before):
        self.marker = item.index + (0 if before else 1)
        return True
