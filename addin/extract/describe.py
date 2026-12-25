"""Describes the steps that didn't stay editable, well enough to build a made-up part with the same step.

Other readers write down what they understand. When one can't, or SolidCraft refuses what it wrote, the
step is still in Fusion: this one reads its settings by their names in Fusion's API, without knowing what
they mean, with the picked faces, edges, and profiles as plain geometry, and what the step did to the
bodies. The result is one small file that a person can read before sharing it. Nothing sends it.

It holds no names, texts, or paths of the design, no other steps, and no whole bodies: a text of Fusion's is
only kept with every name in it replaced, and a setting that is a text isn't kept at all. Positions are
relative to the first point of each description, so that a made-up part can start at the origin.

`note` and `learn` collect which steps these are while the design is read and built. `describe` reads them
at the end, in one more pass over just those steps.
"""

import collections
import getpass
import json
import math
import os
import re
import time

from .common import component_key, items, native, timeline_of, type_name
from .full_record import _properties

FORMAT = 1
# The most seconds that the pass may add to an export, and the most steps it describes.
SECONDS = 180.0
MOST = 200
# How many entries a list shows, and how many levels of settings within settings.
_FEW = 40
_DEEP = 5
_POLES = 64

_OPERATION = {0: "join", 1: "cut", 2: "intersect", 3: "new body", 4: "new component"}
_LENGTHS = {"mm", "cm", "m", "in", "ft", "mil", "micron", "yd", "nmi", "mi"}
_ANGLES = {"deg", "rad", "grad"}
# What a step made, where it stands, and what leads to the rest of the design. None of it is a setting.
_NOT_SETTINGS = {
    "objectType", "entityToken", "name", "id", "tempId", "revisionId", "comment", "description", "expression", "unit",
    "timelineObject", "parentComponent", "component", "assemblyContext", "nativeObject", "linkedFeatures",
    "faces", "bodies", "startFaces", "endFaces", "sideFaces", "resultBodies", "patternElements", "resultFeatures",
    "healthState", "errorOrWarningMessage", "baseFeature", "body", "createdBy", "modelToSketchTransform",
    "appearance", "material", "attributes", "isSuppressed", "isParametric", "dependentParameters", "dependencyParameters",
    "parentSketch", "parentDesign", "parentFeature", "evaluator", "role", "isFavorite", "userParameters"}
# Objects that lead away from the step.
_ELSEWHERE = {"Component", "Occurrence", "Design", "TimelineObject", "TimelineGroup", "Sketch", "UserParameter"}

_steps = {}  # (timeline place) -> {"name", "component", "type", "by", "said"}
_refused = {}  # (component name, step name) -> SolidCraft's words
_home = None  # the document of the design being exported


def begin(design):
    """Forget the export before, and take the steps of `design` from now on."""
    global _home
    _steps.clear()
    _refused.clear()
    _home = _document(getattr(design, "rootComponent", None))


def _document(component):
    try:
        return component_key(component)[0]
    except Exception:
        return None


def note(design, place, name, kind, said):
    """A reader gave up on the step at `place` in the timeline. The first reason stays."""
    if place is None or place in _steps:
        return
    try:
        here = _document(design.rootComponent) == _home
    except Exception:
        here = True  # a part of the design itself, which has no root of its own
    if here:
        _steps[place] = {"name": name, "type": kind, "by": "the exporter", "said": said}


def _parts(model):
    assembly = model.get("assembly")
    return (assembly.get("documents") or {}) if assembly else {"part": model}


def learn(model):
    """Take over which steps SolidCraft refused in a run of the converter."""
    parts = _parts(model)
    for lost in (model.get("check") or {}).get("fell_back", []):
        part = parts.get(lost.get("part")) or (model if not model.get("assembly") else {})
        document = (part.get("source") or {}).get("document")
        for each in lost.get("refused", []):
            if each.get("name"):
                _refused.setdefault((document, each["name"]), str(each.get("why") or ""))


def _editable(model):
    """{component name: names of the steps that the saved design has}."""
    found = collections.defaultdict(set)
    for part in _parts(model).values():
        found[(part.get("source") or {}).get("document")] |= {
            str(row.get("name")) for row in part.get("timeline", []) if row.get("kind") not in ("unsupported", "base_step")}
    return found


def _component_of(entity):
    try:
        return str(native(entity).parentComponent.name)
    except Exception:
        return None


def wanted(design, model):
    """[(place, step)] of the steps that didn't stay editable, and the number of those that can't be found."""
    kept = _editable(model)
    alone = not model.get("assembly")
    timeline = timeline_of(design)
    found, left = {}, dict(_refused)
    if not _steps and not left:
        return [], 0
    for place in range(timeline.count):
        item = timeline.item(place)
        try:
            if getattr(item, "isGroup", False) or getattr(item, "isSuppressed", False):
                continue
            name = str(item.name)
            asked = [key for key in left if key[1] == name]
            noted = _steps.get(place, {}).get("name") == name
            if not noted and not asked:
                continue
            home = _component_of(item.entity)
            kind = type_name(native(item.entity))
        except Exception:
            continue  # counted as missing below
        rows = set().union(*kept.values()) if alone or home is None else kept.get(home, set())
        said = next((left.pop(key) for key in asked if alone or home in (None, key[0])), None)
        if name in rows:
            continue
        if said is not None:
            found[place] = {"name": name, "type": kind, "by": "SolidCraft", "said": said}
        elif noted:
            found[place] = _steps[place]
    every = set().union(*kept.values()) if kept else set()
    missing = sum(name not in every for _, name in left)
    missing += sum(place not in found and step["name"] not in every for place, step in _steps.items())
    return sorted(found.items()), missing


class _Names:
    """Replaces every name of the design in a text."""

    def __init__(self, design):
        known = {}

        def add(name, stands_for):
            name = str(name or "").strip()
            if len(name) > 1 and not re.fullmatch(r"[\d.,+-]+", name):
                known.setdefault(name, stands_for)

        def every(owner, listed, stands_for):
            try:
                for each in items(getattr(owner, listed, None)):
                    add(getattr(each, "name", None), stands_for)
            except Exception:
                pass
        timeline = timeline_of(design)
        for at in range(timeline.count):
            try:
                add(timeline.item(at).name, "<step>")
            except Exception:
                pass
        for component in items(getattr(design, "allComponents", None)):
            add(getattr(component, "name", None), "<component>")
            for listed, word in (("bRepBodies", "<body>"), ("meshBodies", "<body>"), ("sketches", "<sketch>"),
                                 ("occurrences", "<component>"), ("constructionPlanes", "<plane>")):
                every(component, listed, word)
        every(design, "allParameters", "<parameter>")
        every(design, "userParameters", "<parameter>")
        try:
            add(design.parentDocument.name, "<design>")
        except Exception:
            pass
        for person in (os.path.basename(os.path.expanduser("~")), _user()):
            add(person, "<user>")
        self._known = known
        ordered = sorted(known, key=len, reverse=True)
        self._found = re.compile("|".join(rf"(?<!\w){re.escape(n)}(?!\w)" for n in ordered)) if ordered else None

    def hide(self, text):
        text = re.sub(r"(?:[A-Za-z]:[\\/]|\\\\|/(?=\w+/))[^\s\"'<>|]*", "<path>", " ".join(str(text).split()))
        if self._found:
            text = self._found.sub(lambda hit: self._known[hit[0]], text)
        # A name can be given in quotes that isn't in the design any more.
        return re.sub(r"\"([^\"]*)\"|“([^”]*)”", _unquoted, text)[:600]


def _unquoted(hit):
    inside = hit[1] if hit[1] is not None else hit[2]
    return inside if re.fullmatch(r"<[a-z]+>", inside) else "<name>"


def _user():
    try:
        return getpass.getuser()
    except Exception:
        return None


def _round(value):
    value = float(value)
    return (round(value, 5) + 0.0) if math.isfinite(value) else str(value)


class _Reader:
    """Reads one step. Lengths come out in mm and angles in degrees."""

    def __init__(self, names, check):
        self.names, self.check = names, check
        self.origin = None

    # --- geometry ----------------------------------------------------------------------------------
    def point(self, at):
        here = [10 * float(at.x), 10 * float(at.y), 10 * float(getattr(at, "z", 0.0))]
        if self.origin is None:
            self.origin = here
        return [_round(a - b) for a, b in zip(here, self.origin)]

    @staticmethod
    def direction(way):
        size = math.hypot(way.x, way.y, way.z) or 1.0
        return [_round(way.x / size), _round(way.y / size), _round(way.z / size)]

    def curve(self, shape):
        kind = type_name(shape)
        said = {"curve": kind}
        for name, read in (("center", self.point), ("startPoint", self.point), ("endPoint", self.point),
                           ("normal", self.direction), ("majorAxis", self.direction), ("direction", self.direction)):
            self._add(said, shape, name, read)
        for name in ("radius", "majorRadius", "minorRadius"):
            self._add(said, shape, name, lambda size: _round(10 * size))
        for name in ("startAngle", "endAngle"):
            self._add(said, shape, name, lambda angle: _round(math.degrees(angle)))
        if kind.startswith("NurbsCurve"):
            for name in ("degree", "controlPointCount", "isRational", "isClosed"):
                self._add(said, shape, name, lambda plain: plain)
            try:
                poles = items(shape.controlPoints)
                if len(poles) <= _POLES:
                    said["controlPoints"] = [self.point(pole) for pole in poles]
            except Exception:
                pass
        return said

    @staticmethod
    def _add(said, shape, name, read):
        try:
            value = getattr(shape, name, None)
            if value is not None:
                said[name] = read(value)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            pass

    def surface(self, face):
        """The kind of a face and its sizes, without where it ends."""
        shape = face.geometry
        said = {"surface": type_name(shape)}
        for name in ("radius", "majorRadius", "minorRadius"):
            self._add(said, shape, name, lambda size: _round(10 * size))
        self._add(said, shape, "halfAngle", lambda angle: _round(math.degrees(angle)))
        for name in ("degreeU", "degreeV", "controlPointCountU", "controlPointCountV"):
            self._add(said, shape, name, lambda plain: plain)
        return said

    def face(self, face, edges=True):
        said = {"face": self.surface(face)}
        self._add(said, face, "pointOnFace", self.point)
        shape = face.geometry
        for name in ("normal", "axis"):
            self._add(said, shape, name, self.direction)
        if "axis" in said:
            self._add(said, shape, "origin", self.point)
        self._add(said, face, "isParamReversed", bool)
        self._add(said, face, "area", lambda area: _round(100 * area))
        self._add(said, face, "boundingBox", self.box)
        if edges:
            try:
                around = items(face.edges)
                said["edges"] = self.few(around, lambda edge: self.edge(edge, but=face))
            except Exception:
                pass
        return said

    def box(self, box):
        return [_round(10 * (getattr(box.maxPoint, way) - getattr(box.minPoint, way))) for way in "xyz"]

    def edge(self, edge, but=None):
        said = {"edge": self.curve(edge.geometry)}
        self._add(said, edge, "length", lambda length: _round(10 * length))
        if "startPoint" not in said["edge"] and "center" not in said["edge"]:
            self._add(said, edge, "pointOnEdge", self.point)
        beside = []
        try:
            for face in items(edge.faces):
                if but is None or getattr(face, "tempId", face) != getattr(but, "tempId", but):
                    near = self.surface(face)
                    for name in ("normal", "axis"):
                        self._add(near, face.geometry, name, self.direction)
                    beside.append(near)
        except Exception:
            pass
        if beside:
            said["between" if but is None else "next to"] = beside
        try:
            tangent = len(items(edge.tangentiallyConnectedEdges))
            if tangent > 1:
                said["edges in its tangent chain"] = tangent
        except Exception:
            pass
        return said

    def profile(self, profile):
        said = {"profile": None}
        self._add(said, profile, "face", lambda face: None)
        said.pop("face", None)
        try:
            said["area"] = _round(100 * profile.areaProperties().area)
        except Exception:
            pass
        try:
            frame = profile.parentSketch.transform.getAsCoordinateSystem()
            said["plane"] = {"origin": self.point(frame[0]), "x": self.direction(frame[1]), "normal": self.direction(frame[3])}
        except Exception:
            pass
        try:
            loops = items(profile.profileLoops)
            said["loops"] = self.few(loops, lambda loop: {
                "outer": bool(loop.isOuter),
                "curves": self.few(items(loop.profileCurves), lambda curve: self.flat_curve(curve))})
        except Exception:
            pass
        del said["profile"]
        return {"profile": said}

    def flat_curve(self, curve):
        """A curve of a profile, in the coordinates of its sketch: those start anywhere, so they stay."""
        kept, self.origin = self.origin, [0.0, 0.0, 0.0]
        try:
            return self.curve(curve.geometry)
        finally:
            self.origin = kept

    def few(self, found, read):
        rows = []
        for at, each in enumerate(found):
            if at == _FEW:
                rows.append(f"and {len(found) - at} more")
                break
            self.check()
            try:
                rows.append(read(each))
            except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
                rows.append({"unreadable": self.names.hide(exc)})
        return rows

    # --- settings ----------------------------------------------------------------------------------
    def parameter(self, found):
        unit = str(getattr(found, "unit", "") or "")
        if unit in _LENGTHS:
            return f"{_round(10 * found.value)} mm"
        if unit in _ANGLES:
            return f"{_round(math.degrees(found.value))} deg"
        return _round(found.value)

    def value(self, found, name, depth):
        """What a setting is, or None for one that says nothing."""
        if found is None or isinstance(found, bool):
            return found
        if isinstance(found, int):
            return _OPERATION.get(found, found) if name == "operation" else found
        if isinstance(found, float):
            return _round(found)
        if isinstance(found, str):
            return f"a text of {len(found)} characters" if found else None
        if isinstance(found, (list, tuple)):
            return self.few(list(found), lambda each: self.value(each, name, depth + 1)) or None
        kind = type_name(found) or type(found).__name__
        if kind in _ELSEWHERE or depth > _DEEP:
            return None
        if kind in ("ModelParameter", "UserParameter") or (hasattr(found, "value") and hasattr(found, "expression")):
            return self.parameter(found)
        if kind.startswith("BRep"):
            found = native(found)
        if kind == "BRepFace":
            return self.face(found)
        if kind == "BRepEdge":
            return self.edge(found)
        if kind in ("BRepVertex", "SketchPoint"):
            return {"point": self.point(getattr(found, "worldGeometry", None) or found.geometry)}
        if kind == "BRepBody":
            return {"body": {"faces": len(items(found.faces)), "solid": bool(getattr(found, "isSolid", True))}}
        if kind == "Profile":
            return self.profile(found)
        if kind.endswith("Feature"):
            return {"another step": kind}
        if kind.startswith("Sketch"):
            shape = getattr(found, "worldGeometry", None) or getattr(found, "geometry", None)
            return {"sketch curve": self.curve(shape)} if shape is not None else {"another object": kind}
        if kind.startswith("Construction"):
            shape = found.geometry
            said = {kind: {}}
            for way in ("normal", "direction"):
                self._add(said[kind], shape, way, self.direction)
            self._add(said[kind], shape, "origin", self.point)
            return said
        if kind.startswith("Point"):
            return self.point(found)
        if kind.startswith("Vector"):
            return self.direction(found)
        if kind.startswith("Matrix"):
            cells = list(found.asArray())
            return [_round(v * (10 if at % 4 == 3 and at < 12 else 1)) for at, v in enumerate(cells)]
        if hasattr(found, "count") and hasattr(found, "item"):
            inside = [found.item(at) for at in range(found.count)]
            return self.few(inside, lambda each: self.value(each, name, depth + 1)) or None
        return self.settings(found, depth + 1)

    def settings(self, found, depth=0, again=None):
        """Every setting of an object, by the name that Fusion's API gives it. `again` is what an earlier
        call gave: only what Fusion refused then is read."""
        said = {} if depth == 0 else {"kind": type_name(found)}
        refused = {}
        for name in _properties(found)[0]:
            if name in _NOT_SETTINGS or (again is not None and name not in again):
                continue
            self.check()
            try:
                value = self.value(getattr(found, name), name, depth)
            except (AttributeError, RuntimeError, TypeError, ValueError, NotImplementedError) as exc:
                refused[name] = self.names.hide(exc)
                continue
            if value is not None and value != {}:
                said[name] = value
        if depth == 0:
            return said, refused
        if refused:
            said["not readable"] = sorted(refused)
        return said


# --- what a step did to the bodies ---------------------------------------------------------------------
def _bodies(components):
    """{body: what is needed to see a change}, with the faces of each body by what they look like."""
    found = {}
    for home, component in enumerate(components):
        for body in items(getattr(component, "bRepBodies", None)):
            found[home, str(body.name)] = body
    return found


def _same(a, b):
    try:
        return a.revisionId is not None and a.revisionId == b
    except (AttributeError, RuntimeError):
        return False


def _look(face):
    """What tells a face from another one, across a step."""
    try:
        at = face.pointOnFace
        area, box = face.area, face.boundingBox
        return (type_name(face.geometry), round(area, 6), *(round(getattr(end, way), 5) for end in (box.minPoint, box.maxPoint)
                                                            for way in "xyz"))
    except (AttributeError, RuntimeError):
        return (type_name(getattr(face, "geometry", None)), round(getattr(face, "area", 0.0), 6))


class _Before:
    """The bodies just before a step."""

    def __init__(self, components, reader):
        from .runner import measure_body
        self.components, self.reader, self.measure = components, reader, measure_body
        self.bodies = {}
        for key, body in _bodies(components).items():
            reader.check()
            faces = [native(face) for face in items(getattr(body, "faces", None))]
            self.bodies[key] = (getattr(body, "revisionId", None), measure_body(body)[0],
                                collections.Counter(map(_look, faces)), {_look(face): self._brief(face) for face in faces})

    def _brief(self, face):
        """A face as it is now: it can't be read any more after the step."""
        try:
            return self.reader.face(face, edges=False)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return {"face": "unreadable"}

    def _sizes(self, measured):
        return {"volume": _round(1000 * measured[0]), "area": _round(100 * measured[1])}

    def changes(self, components):
        rows = []
        now = _bodies(components)
        for key, body in now.items():
            old = self.bodies.get(key)
            if old is not None and _same(body, old[0]):
                continue
            measured = self.measure(body)[0]
            faces = [native(face) for face in items(getattr(body, "faces", None))]
            looks = collections.Counter(map(_look, faces))
            if old is not None and measured == old[1] and looks == old[2]:
                continue
            row = {"body": "changed" if old else "new"}
            if old:
                row["before"] = {**self._sizes(old[1]), "faces": sum(old[2].values())}
            row["after"] = {**self._sizes(measured), "faces": len(faces)}
            gone = list((old[2] - looks).elements()) if old else []
            added = looks - old[2] if old else looks
            if gone:
                row["faces that are gone"] = self.reader.few(gone, lambda look: old[3][look])
            fresh = []
            for face in faces:
                look = _look(face)
                if added[look] > 0:
                    added[look] -= 1
                    fresh.append(face)
            if fresh:
                row["faces that are new"] = self.reader.few(fresh, lambda face: self.reader.face(face, edges=False))
            rows.append(row)
        rows += [{"body": "gone", "before": {**self._sizes(old[1]), "faces": sum(old[2].values())}}
                 for key, old in self.bodies.items() if key not in now]
        return rows


def _health(item, names):
    said = {}
    try:
        state = int(item.healthState)
        if state:
            said["state"] = {1: "warning", 2: "error", 3: "unknown", 4: "not computed", 5: "suppressed"}.get(state, state)
        text = re.sub(r"<[^<>]*>", " ", str(item.errorOrWarningMessage or ""))
        if text.strip():
            said["said"] = names.hide(text)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass
    return said


def _one(design, timeline, place, step, names, check):
    item = timeline.item(place)
    reader = _Reader(names, check)
    entity = native(item.entity)
    row = {"type": step["type"] or type_name(entity), "refused by": step["by"], "reason": names.hide(step["said"])}
    home = getattr(entity, "parentComponent", None)
    components = [home] if home is not None else items(design.allComponents)
    timeline.markerPosition = place  # just before the step, where Fusion shows what was picked
    entity = native(timeline.item(place).entity)
    settings, refused = reader.settings(entity)
    before = _Before(components, reader)
    timeline.markerPosition = place + 1
    item = timeline.item(place)
    if refused:
        late, refused = reader.settings(native(item.entity), again=refused)
        settings.update(late)
    row["settings"] = settings
    if refused:
        row["settings that Fusion doesn't give"] = refused
    health = _health(item, names)
    if health:
        row["Fusion"] = health
    row["what it did"] = before.changes(components)
    if not row["what it did"]:
        row["what it did"] = "nothing to the bodies of its own component"
    return row


def describe(app, design, model, check=lambda: None, clock=time.monotonic):
    """The descriptions as a dict, or None when every step stayed editable. The caller guards the design
    (see `reading_steps` in runner.py): this moves the timeline marker and leaves it where it ends."""
    steps, missing = wanted(design, model)
    if not steps and not missing:
        return None
    names, timeline, began, rows = _Names(design), timeline_of(design), clock(), []
    late = 0
    for place, step in steps:
        check()
        if len(rows) >= MOST or clock() - began > SECONDS:
            late += 1
            continue
        try:
            rows.append(_one(design, timeline, place, step, names, check))
        except (AttributeError, RuntimeError, TypeError, ValueError, KeyError) as exc:
            rows.append({"type": step["type"], "refused by": step["by"], "reason": names.hide(step["said"]),
                         "not described": names.hide(exc)})
    said = {
        "about": ("Steps that didn't stay editable, each described so that a made-up part with the same step can be "
                  "built. It holds no names, texts, or paths of the design. Read it before you share it: nothing "
                  "is sent by itself."),
        "format": FORMAT, "fusion": str(getattr(app, "version", "")),
        "units": ("mm, mm2, mm3, and degrees. Positions are relative to the first point in each description. "
                  "Curves of a profile are in the coordinates of its sketch."),
        "steps": [{"number": at + 1, **row} for at, row in enumerate(rows)]}
    if late:
        said["steps left out, because describing them would take too long"] = late
    if missing:
        said["steps that weren't found in the timeline again"] = missing
    return said


def _write(value, out, inside=""):
    """JSON with one setting in a line: short values stay on one, so that a person can read it."""
    flat = json.dumps(value, ensure_ascii=False)
    if not isinstance(value, (dict, list)) or not value or len(inside) + len(flat) <= 110:
        out.append(flat)
        return
    more, last = inside + "  ", len(value) - 1
    out.append("{\n" if isinstance(value, dict) else "[\n")
    for at, each in enumerate(value.items() if isinstance(value, dict) else value):
        out.append(more)
        if isinstance(value, dict):
            out.append(json.dumps(each[0], ensure_ascii=False) + ": ")
            each = each[1]
        _write(each, out, more)
        out.append("\n" if at == last else ",\n")
    out.append(inside + ("}" if isinstance(value, dict) else "]"))


def text_of(said):
    out = []
    _write(said, out)
    return "".join(out) + "\n"
