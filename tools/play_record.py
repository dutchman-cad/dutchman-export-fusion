"""Plays a full record (addin/extract/full_record.py) back as the objects it was read from.

`design = Player(record).design` stands in for the open design: the readers of addin/extract run on it as in
Fusion, and moving the marker shows the objects as they were at that place. What the record doesn't hold raises
RuntimeError, as a property does that Fusion refuses, and is counted in `Player.missing`: these are the
questions that still need Fusion.

    python3 tools/play_record.py design.record.json design.model.json

writes the model that the add-in would write for the design, and lists those questions."""

import collections
import contextlib
import gzip
import json
import math
import os
import sys
from types import ModuleType, SimpleNamespace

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

    def normalize(self):
        size = self.length
        if size:
            self.x, self.y, self.z = self.x / size, self.y / size, self.z / size
        return size > 0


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

    def recorded_properties(self):
        return [name for name in self._player.facts(self._key) if not name.endswith("()") and name != "objectType"]

    def __setattr__(self, name, value):
        raise RuntimeError("a record can't be changed: " + name)


def unpacked(record):
    """A record of format 3 as one of format 2."""
    keys = []
    for owner, last in record["keys"]:
        keys.append(last if owner is None else f"{keys[owner]}.{last}")
    states = [{**state, "objects": {keys[number]: facts for number, facts in state["objects"]},
               "gone": [keys[number] for number in state["gone"]]} for state in record["states"]]
    return {**{part: value for part, value in record.items() if part != "keys"}, "format": 2, "states": states}


class Player:
    def __init__(self, record):
        if record["format"] == 3:
            record = unpacked(record)
        if record["format"] not in (1, 2):
            raise ValueError(f"record format {record['format']} isn't known here")
        self.record, self.pool = record, record["pool"]
        states = sorted(record["states"], key=lambda state: state["marker"])
        self.last = self.marker = states[-1]["marker"]
        self.missing = collections.Counter()
        self.places = collections.defaultdict(list)  # object -> [first marker place, last one, its facts there]
        last = {}  # object -> its open row
        for state in states:
            # Format 1 lists every object at every place, format 2 only what differs from the place before.
            gone = state["gone"] if record["format"] == 2 else [key for key in last if key not in state["objects"]]
            for key in gone:
                last.pop(key)[1] = before
            for key, facts in state["objects"].items():
                if key in last:
                    if last[key][2] == facts:
                        continue
                    last[key][1] = before
                last[key] = [state["marker"], self.last, facts]
                self.places[key].append(last[key])
            before = state["marker"]
        self.design = next(Thing(self, key) for key in last if self._type(key) == "Design")

    def _type(self, key):
        facts = self.pool.get(self.places[key][-1][2]) or {}
        return str(facts.get("objectType", "")).rsplit("::", 1)[-1]

    def facts(self, key):
        """The object's properties here; else those of the next place after this one, else of the last before.
        A body is read again whenever it changed, so between two readings it's as it was at the first."""
        at = self.places.get(key)
        if not at:
            return {}
        before, after = [row for row in at if row[0] <= self.marker], [row for row in at if row[0] > self.marker]
        kind = str((self.pool.get(at[0][2]) or {}).get("objectType", "")).rsplit("::", 1)[-1]
        solid = kind.startswith("BRep") or kind == "PhysicalProperties"
        row = before[-1] if before and (solid or before[-1][1] >= self.marker or not after) else after[0]
        return self.pool.get(row[2]) or {}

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
        if word == "closed" and value[1] == "ExportManager":
            return SimpleNamespace(objectType="adsk::fusion::ExportManager")  # see finished_shapes
        self.missing[f"{word} {value[1]}"] += 1
        raise RuntimeError(f"not in the record: {path} ({word})")

    def read(self, thing, name):
        facts = self.facts(thing._key)
        if name not in facts and name + "()" not in facts:
            facts = next((f for row in reversed(self.places.get(thing._key, [])) for f in [self.pool.get(row[2]) or {}]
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

    # An evaluator's answers depend on what it is asked, so they are worked out from the recorded shape. What
    # needs more than a plain formula counts as missing.
    def _owner(self, evaluator):
        """The face, edge, curve, or surface that an evaluator belongs to, and its geometry."""
        owner = Thing(self, evaluator._key.rsplit(".evaluator", 1)[0])
        kind = str(owner.objectType).rsplit("::", 1)[-1]
        shape = owner.geometry if kind in ("BRepFace", "BRepEdge") else owner
        return owner, shape, str(shape.objectType).rsplit("::", 1)[-1]

    def _lacks(self, what):
        self.missing[what] += 1
        raise RuntimeError(f"not in the record: {what}")

    def _do_getNormalAtPoint(self, evaluator, point):
        owner, shape, kind = self._owner(evaluator)
        if kind == "Plane":
            normal = tuple(shape.normal)
        elif kind == "Sphere":
            normal = tuple(shape.origin.vectorTo(point))
        elif kind in ("Cylinder", "Cone", "Torus"):
            axis = tuple(shape.axis)
            away = tuple(shape.origin.vectorTo(point))
            along = sum(a * b for a, b in zip(axis, away))
            out = [a - along * b for a, b in zip(away, axis)]
            size = math.hypot(*out)
            if size < 1e-12:
                self._lacks(f"the normal on the axis of a {kind}")
            out = [v / size for v in out]
            normal = out
            if kind == "Cone":
                normal = [o * math.cos(shape.halfAngle) - a * math.sin(shape.halfAngle) for o, a in zip(out, axis)]
            elif kind == "Torus":
                normal = [w - shape.majorRadius * o for w, o in zip(away, out)]
        else:
            self._lacks(f"the normal of a {kind}")
        size = math.hypot(*normal) * (-1 if getattr(owner, "isParamReversed", False) else 1)
        return True, Vector(*(v / size for v in normal), kind="Vector3D")

    def _do_getPointAtParameter(self, evaluator, at):
        _, shape, kind = self._owner(evaluator)
        if kind in ("Line3D", "Circle3D", "Arc3D"):
            _, low, high = evaluator.getParameterExtents()
            _, start, end = evaluator.getEndPoints()
        if kind == "Line3D":
            share = (at - low) / (high - low)
            return True, Vector(*(a + share * (b - a) for a, b in zip(start, end)))
        if kind in ("Circle3D", "Arc3D"):
            center, normal = tuple(shape.center), shape.normal
            first = [(a - c) / shape.radius for a, c in zip(start, center)]
            second = tuple(normal.crossProduct(Vector(*first)))
            turn = at - low
            return True, Vector(*(c + shape.radius * (math.cos(turn) * f + math.sin(turn) * s)
                                  for c, f, s in zip(center, first, second)))
        if kind == "NurbsCurve3D":
            return True, Vector(*_on_spline(shape.getData(), at))
        self._lacks(f"a point on a {kind}")

    def _do_getStrokes(self, evaluator, low, high, tolerance):
        _, _, kind = self._owner(evaluator)
        count = 1 if kind == "Line3D" else 64
        return True, [self._do_getPointAtParameter(evaluator, low + (high - low) * at / count)[1]
                      for at in range(count + 1)]


def _on_spline(data, at):
    """The point of a spline at a parameter, by de Boor's scheme. `data` is what getData of the curve gives."""
    _, points, degree, knots, rational, weights, _ = data
    count = len(points)
    span = max(degree, min(count - 1, sum(1 for knot in knots if knot <= at) - 1))
    weights = list(weights) if rational else [1.0] * count
    row = [[*(v * weights[i] for v in points[i]), weights[i]] for i in range(span - degree, span + 1)]
    for level in range(1, degree + 1):
        for j in range(degree, level - 1, -1):
            i = span - degree + j
            width = knots[i + degree - level + 1] - knots[i]
            share = (at - knots[i]) / width if width else 0.0
            row[j] = [(1 - share) * a + share * b for a, b in zip(row[j - 1], row[j])]
    *point, weight = row[degree]
    return [v / weight for v in point]


@contextlib.contextmanager
def finished_shapes(player):
    """Inside it, the readers take the STEP file of a body from the record instead of asking Fusion for one."""
    from extract import features
    before = features._shape_text, features._color_text, features._step_text

    def recorded(body, which):
        found = player.record["steps"].get(f"{body._key}|{body.revisionId}")
        if found is None:
            player.missing["the STEP file of a body"] += 1
            raise RuntimeError("not in the record: the STEP file of a body")
        if "error" in found:
            raise RuntimeError(found["error"])
        return found[which]

    features._shape_text = lambda session, manager, design, body, path: recorded(body, "shape")
    features._color_text = lambda session, manager, design, body, path: recorded(body, "color")
    features._step_text = lambda manager, component, path: None  # each body has a file of its own
    try:
        yield
    finally:
        features._shape_text, features._color_text, features._step_text = before


def _without_fusion():
    """The few names of Fusion's modules that readers use to make points and vectors."""
    core, fusion = ModuleType("adsk.core"), ModuleType("adsk.fusion")
    for kind in _CORE:
        setattr(core, kind, SimpleNamespace(create=lambda *at, kind=kind: Vector(*at, kind=kind)))
    core.ObjectCollection = SimpleNamespace(create=lambda: Several(None, [], None, "ObjectCollection"))
    whole = ModuleType("adsk")
    whole.core, whole.fusion, whole.doEvents = core, fusion, lambda: None
    sys.modules.update({"adsk": whole, "adsk.core": core, "adsk.fusion": fusion})


def model_of(record):
    """(the model of the recorded design, the Player)."""
    from extract import extract_design
    player = Player(record)
    app = SimpleNamespace(version=record["fusion"], activeDocument=SimpleNamespace(name="record"))
    with finished_shapes(player):
        return extract_design(app, player.design), player


def with_pool(record, lines):
    """The record with the pool from its `spool` file."""
    pool = {}
    for line in lines:
        name, text = line.split("\t", 1)
        pool[name] = json.loads(text)
    return {**record, "pool": pool}


def _text(path):
    return gzip.open(path, "rt", encoding="utf-8") if str(path).endswith(".gz") else open(path, encoding="utf-8")


def main(source, target, spool=None):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "addin"))
    _without_fusion()
    with _text(source) as file:
        record = json.load(file)
    if spool:
        with _text(spool) as file:
            record = with_pool(record, file)
    model, player = model_of(record)
    with open(target, "w", encoding="utf-8") as file:
        json.dump(model, file)
    for what, times in player.missing.most_common(20):
        print(f"{times} times not in the record: {what}")


if __name__ == "__main__":
    main(*sys.argv[1:])
