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
from .step_counts import counts as step_counts, fixed_names, total

FORMAT = 1
# The most seconds that the pass may add to an export, and the most steps it describes.
SECONDS = 300.0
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
_ELSEWHERE = {"Application", "Component", "DataComponent", "DataFile", "DataFolder", "DataProject", "Design", "Document",
              "FusionDocument", "Occurrence", "Sketch", "TimelineGroup", "TimelineObject", "UserInterface", "UserParameter"}
# Texts that Fusion picks from a list of its own. Every other text can be the user's.
_FROM_A_LIST = {"fontName", "threadClass", "threadDesignation", "threadSize", "threadType"}

_steps = {}  # (document, timeline place) -> {"name", "type", "by", "said"}
_refused = {}  # (linked design's name or None, component name, step name) -> SolidCraft's words


def begin():
    """Forget the export before."""
    _steps.clear()
    _refused.clear()


def _document(component):
    try:
        return component_key(component)[0]
    except Exception:
        return None


def note(design, place, name, kind, said, component=None):
    """A reader gave up on the step at `place` in the timeline. The first reason stays."""
    if place is None:
        return
    try:
        document = _document(items(design.allComponents)[0])
    except Exception:
        return
    step = _steps.setdefault((document, place), {"name": name, "type": kind, "by": "the exporter", "said": said,
                                               "parts": set()})
    try:
        if component is not None:
            step["parts"].add(str(component.name))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass


def _parts(model):
    assembly = model.get("assembly")
    return (assembly.get("documents") or {}) if assembly else {"part": model}


def _whose(part):
    source = part.get("source") or {}
    return source.get("design"), source.get("document")


def _lost(model):
    """(part, what SolidCraft refused in it) from the last check of `model`."""
    parts = _parts(model)
    for lost in (model.get("check") or {}).get("fell_back", []):
        part = parts.get(lost.get("part")) or (model if not model.get("assembly") else {})
        yield part, [each for each in lost.get("refused", []) if each.get("name")]


def learn(model):
    """Take over which steps SolidCraft refused in a run of the converter."""
    for part, refused in _lost(model):
        for each in refused:
            _refused.setdefault((*_whose(part), each["name"]), str(each.get("why") or ""))


def _editable(model):
    """{(linked design's name or None, component name): names of the steps that the saved design has}."""
    found = collections.defaultdict(set)
    for part in _parts(model).values():
        found[_whose(part)] |= {
            str(row.get("name")) for row in part.get("timeline", []) if row.get("kind") not in ("unsupported", "base_step")}
    for part, refused in _lost(model):
        found[_whose(part)] -= {each["name"] for each in refused}
    return found


def _component_of(entity):
    try:
        return str(native(entity).parentComponent.name)
    except Exception:
        return None


def _still_lost(document, linked, model):
    """About one design: ({place: step that its reader gave up}, {(component, step name): SolidCraft's words, for those
    not editable in `model`}, {component: names of its editable steps}). `linked` is the name of a linked design."""
    kept = _editable(model)
    if not model.get("assembly"):
        kept = {(None, None): set().union(*kept.values())}
    rows = {component: names for (design, component), names in kept.items() if design == linked}
    noted = {place: step for (where, place), step in _steps.items() if where == document}
    refused = {(component, name): said for (design, component, name), said in _refused.items()
               if design == linked and name not in rows.get(component if model.get("assembly") else None, ())}
    return noted, refused, rows


def wanted(design, model, linked=None):
    """[(place, step)] of the steps that didn't stay editable, and the number of those that can't be found."""
    from .tidy_names import same
    alone = not model.get("assembly")
    noted, refused, rows = _still_lost(_document(items(design.allComponents)[0]), linked, model)
    found, left = {}, dict(refused)
    if not noted and not left:
        return [], 0
    timeline = timeline_of(design)
    seen = set()
    for place in range(timeline.count):
        item = timeline.item(place)
        try:
            if getattr(item, "isGroup", False) or getattr(item, "isSuppressed", False):
                continue
            name = str(item.name)
            asked = [key for key in left if same(name, key[1])]
            given_up = noted.get(place, {}).get("name") == name
            if not given_up and not asked:
                continue
            home = _component_of(item.entity)
            kind = type_name(native(item.entity))
        except Exception:
            continue  # counted as missing below
        seen.add(place)
        parts = {key[0] for key in asked}
        said = [left.pop(key) for key in asked]
        if given_up:
            parts |= {part for part in noted[place].get("parts", ())
                      if not any(same(name, kept) for kept in rows.get(None if alone else part, ()))}
        if said:
            found[place] = {"name": name, "type": kind, "by": "SolidCraft", "said": said[0], "parts": parts}
        elif given_up and (parts or not any(same(name, kept) for kept in rows.get(None if alone else home, ()))):
            found[place] = dict(noted[place], parts=parts)
    every = set().union(*rows.values()) if rows else set()
    missing = len(left) + sum(place not in seen and not any(same(step["name"], kept) for kept in every)
                              for place, step in noted.items())
    return sorted(found.items()), missing


def linked_designs(design, model):
    """[(name, component, number of steps)]: the linked designs with steps that didn't stay editable, and one of
    their components."""
    home = _document(items(design.allComponents)[0])
    seen, found = set(), []
    for component in items(design.allComponents):
        document = _document(component)
        if document in seen or document in (None, home):
            continue
        seen.add(document)
        try:
            name = str(component.parentDesign.parentDocument.name)
        except Exception:
            continue
        noted, refused, rows = _still_lost(document, name, model)
        every = set().union(*rows.values()) if rows else set()
        count = len(refused) + sum(step["name"] not in every for step in noted.values())
        if count:
            found.append((name, component, count))
    return found


# Folder names can have spaces, and nothing says where such a path ends. So everything from its start to the
# next quote or the end of the text is taken for it.
_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\|(?<![\w.)])(?:~[\\/]|/(?=[^\s/\"])))[^\"<>|“”]*")
# Names of files can have them too: everything from the last punctuation before one.
_NAMED = re.compile(r"[^\"'<>|:;,()“”]*\.(?:f3d|f3z|f2d|json|sc|step|stp|stl|3mf|iges|igs|sat|smt|dxf|svg|obj|ipt|iam|"
                    r"sldprt|sldasm|py|txt|log|tmp)\b", re.IGNORECASE)
# A relative path. Its first folder and its last name can have spaces too: it begins after the last small word
# that leads to a place, or after punctuation, and goes to the end of the clause.
_FILE = re.compile(r"(?:(?<=\bin\s)|(?<=\bat\s)|(?<=\bto\s)|(?<=\bof\s)|(?<=\bfrom\s)|(?<=\bfile\s)|(?<=\bfolder\s)|(?<=\bopen\s)|"
                   r"(?<=\bread\s)|(?<=\bwrite\s)|(?<=\bfind\s)|(?<=[\"'<>|:;“”]\s)|(?<=[\"'<>|:;“”])|^)"
                   r"(?:(?!\b(?:in|at|to|of|from|file|folder|open|read|write|find)\s)[^\"<>|:;“”\\/])*[\w)][\\/][\w(][^\"<>|:;“”]*")


class _Names:
    """Replaces every name of the design in a text."""

    def __init__(self, design, known=()):
        known = dict(known)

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
        # Fusion's own messages put a name right behind a word, without a space.
        glued = [rf"(?<!\w){re.escape(n)}(?!\w)" if len(n) < 4 else re.escape(n) for n in ordered]
        self._glued = re.compile("|".join(glued)) if ordered else None

    def hide(self, text, by_fusion=False):
        text = _PATH.sub("<path>", " ".join(str(text).split()))
        text = _FILE.sub(" <path>", " ".join(_NAMED.sub(" <path>", text).split()))
        text = " ".join(text.split())
        if self._found:
            text = (self._glued if by_fusion else self._found).sub(lambda hit: self._known[hit[0]], text)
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


_NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:e-?\d+)?")
_POINT = re.compile(r"\({0}, {0}, {0}\)".format(_NUMBER.pattern))
_POINTS = re.compile(r"{0}(?:[a-z, ]{{1,9}}{0})* mm\b".format(_POINT.pattern))  # without mm it's a direction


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

    def placed(self, text):
        """A sentence of the export with its points in mm counted from where the description starts, like all
        the others. It gives them in the space of the part."""
        if self.origin is None:
            return text

        def moved(hit):
            here = [float(each) for each in _NUMBER.findall(hit[0])]
            return "(" + ", ".join(f"{_round(round(a - b, 4)):g}" for a, b in zip(here, self.origin)) + ")"
        return _POINTS.sub(lambda hit: _POINT.sub(moved, hit[0]), text)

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
            if name in _FROM_A_LIST:
                return found[:80]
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
        if kind == "PathEntity":  # its other properties repeat the curve, or lead back to the path
            return {**(self.value(found.entity, name, depth + 1) or {}),
                    "reversed": bool(getattr(found, "isOpposedToEntity", False))}
        if kind.startswith("Sketch"):
            shape = getattr(found, "worldGeometry", None) or getattr(found, "geometry", None)
            if shape is None:
                return {"another object": kind}
            said = {"sketch curve": self.curve(shape)}
            try:  # an open curve has no profile that shows the plane
                said["sketch normal"] = self.direction(found.parentSketch.transform.getAsCoordinateSystem()[3])
            except Exception:
                pass
            return said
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
            said["not readable"] = refused
        return said


# --- what a step did to the bodies ---------------------------------------------------------------------
def _bodies(components):
    """{body: what is needed to see a change}, with the faces of each body by what they look like."""
    found = {}
    for home, component in enumerate(components):
        for body in items(getattr(component, "bRepBodies", None)):
            found[home, str(body.name)] = body
    return found


def _look(face):
    """What tells a face from another one, across a step."""
    from .failed_step import face_shape
    try:
        return face_shape(face)
    except (AttributeError, RuntimeError, TypeError, ValueError):  # one odd face doesn't cost the description
        return (type_name(getattr(face, "geometry", None)), round(getattr(face, "area", 0.0), 6))


def _untouched(body, revision):
    """Whether Fusion says that nothing changed the body, which saves measuring all its faces again."""
    try:
        return body.revisionId is not None and body.revisionId == revision
    except (AttributeError, RuntimeError):
        return False


class _Before:
    """The bodies just before a step."""

    def __init__(self, components, reader):
        from .runner import measure_body
        self.components, self.reader, self.measure = components, reader, measure_body
        self.bodies = {}
        for key, body in _bodies(components).items():
            reader.check()
            faces = [native(face) for face in items(getattr(body, "faces", None))]
            self.bodies[key] = (measure_body(body)[0], collections.Counter(map(_look, faces)),
                                {_look(face): self._brief(face) for face in faces}, getattr(body, "revisionId", None))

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
            if old is not None and _untouched(body, old[3]):
                continue
            measured = self.measure(body)[0]
            faces = [native(face) for face in items(getattr(body, "faces", None))]
            looks = collections.Counter(map(_look, faces))
            if old is not None and measured == old[0] and looks == old[1]:
                continue
            row = {"body": "changed" if old else "new"}
            if old:
                row["before"] = {**self._sizes(old[0]), "faces": sum(old[1].values())}
            row["after"] = {**self._sizes(measured), "faces": len(faces)}
            gone = list((old[1] - looks).elements()) if old else []
            added = looks - old[1] if old else looks
            if gone:
                row["faces that are gone"] = self.reader.few(gone, lambda look: old[2][look])
            fresh = []
            for face in faces:
                look = _look(face)
                if added[look] > 0:
                    added[look] -= 1
                    fresh.append(face)
            if fresh:
                row["faces that are new"] = self.reader.few(fresh, lambda face: self.reader.face(face, edges=False))
            rows.append(row)
        rows += [{"body": "gone", "before": {**self._sizes(old[0]), "faces": sum(old[1].values())},
                  "faces that are gone": self.reader.few(list(old[1].elements()), lambda look: old[2][look])}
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
            said["said"] = names.hide(text, by_fusion=True)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass
    return said


def _one(design, timeline, place, step, names, check):
    marker = timeline.markerPosition
    try:
        return _at_step(design, timeline, place, step, names, check)
    finally:
        timeline.markerPosition = marker


def _at_step(design, timeline, place, step, names, check):
    timeline.markerPosition = place  # every body is read just before the step
    item = timeline.item(place)
    reader = _Reader(names, check)
    entity = native(item.entity)
    row = {"type": step["type"] or type_name(entity), "refused by": step["by"], "reason": names.hide(step["said"])}
    home = getattr(entity, "parentComponent", None)
    components = [home] if home is not None else items(design.allComponents)
    settings, refused = reader.settings(entity)
    def snapshot(components):
        try:
            return _Before(components, reader)
        except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
            return {"not described": names.hide(exc)}

    before = snapshot(components)
    # Keep internal component names only to find them again after the roll. Output uses numbers.
    wanted_parts = step.get("parts", set())
    parts = [(str(component.name), snapshot([component])) for component in items(design.allComponents)
             if str(component.name) in wanted_parts]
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
    def changes(before, components):
        try:
            return before if isinstance(before, dict) else reader.few(before.changes(components), lambda row: row)
        except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
            return {"not described": names.hide(exc)}

    entity = native(item.entity)
    home = getattr(entity, "parentComponent", None)
    components = [home] if home is not None else items(design.allComponents)
    row["what it did"] = changes(before, components)
    current = {str(component.name): component for component in items(design.allComponents)}
    if parts:
        row["parts in which it was refused"] = reader.few(list(enumerate(parts, 1)), lambda part: {
            "part": part[0], "what it did": changes(part[1][1], [current[part[1][0]]])
            or "nothing to the bodies of this part"})
    row["reason"] = reader.placed(row["reason"])
    if not row["what it did"]:
        row["what it did"] = "nothing to the bodies of its own component"
    return row


class Report:
    """The descriptions of one export: `read` takes one open design, `said` gives what the file says."""

    def __init__(self, app, model, check=lambda: None, clock=time.monotonic):
        self.app, self.model, self.check, self.clock = app, model, check, clock
        self.began = clock()
        self.names, self.fixed = None, fixed_names(model)
        self.rows, self.late, self.missing, self.unopened = [], 0, 0, 0

    def full(self):
        return len(self.rows) >= MOST or self.clock() - self.began > SECONDS

    def read(self, design, linked=None):
        """Read beside each step and restore the marker. The caller also guards the design (see
        `reading_steps` in runner.py). `linked` is the name of a linked design."""
        steps, missing = wanted(design, self.model, linked)
        self.missing += missing
        # A linked design's own names count too, and those of the assembly stay known.
        names = _Names(design, self.names._known if self.names else ())
        self.names = self.names or names
        timeline = timeline_of(design)
        for place, step in steps:
            self.check()
            if self.full():
                self.late += 1
                continue
            try:
                row = _one(design, timeline, place, step, names, self.check)
                row["came over as"] = "a fixed change" if step["name"] in self.fixed else "part of a finished shape"
                self.rows.append(row)
            except (AttributeError, RuntimeError, TypeError, ValueError, KeyError) as exc:
                self.rows.append({"type": step["type"], "refused by": step["by"], "reason": names.hide(step["said"]),
                                  "not described": names.hide(exc)})

    def said(self):
        """The file as a dict, or None when every step stayed editable."""
        counts = {"steps left out, because describing them would take too long": self.late,
                  "steps that weren't found in the timeline again": self.missing,
                  "steps of linked designs that couldn't be opened for this": self.unopened}
        if not self.rows and not any(counts.values()):
            return None
        steps = total(step_counts(self.model))
        return {
            "about": ("Steps that didn't stay editable, each described so that a made-up part with the same step can be "
                      "built. It holds no names, texts, or paths of the design. Read it before you share it: nothing "
                      "is sent by itself."),
            "format": FORMAT, "fusion": str(getattr(self.app, "version", "")),
            "units": ("mm, mm2, mm3, and degrees. Positions are relative to the first point in each description. "
                      "Curves of a profile are in the coordinates of its sketch."),
            **({"steps of the design": dict(zip(("editable", "fixed", "lost"), steps))} if any(steps) else {}),
            "steps": [{"number": at + 1, **row} for at, row in enumerate(self.rows)],
            **{text: count for text, count in counts.items() if count}}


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
