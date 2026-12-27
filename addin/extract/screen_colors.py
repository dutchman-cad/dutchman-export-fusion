"""The colors on screen, for bodies whose appearance Fusion's API can't tell.

Several appearances of a design can share one ID: every color of an imported STEP file is an
appearance with the ID "PrismOpaque", and copies of a library appearance keep its ID. For a part of a
linked design, `appearance` then gives any one of them, another one each time the design is opened.
The design's own list shows them all alike too, so only the repeated ID tells that this can happen.

A 3MF file from Fusion has the colors on screen. It is written once for each linked design, into a
temporary folder. Its objects are the placed bodies, nearly all with the same name, so a body is found
by its shape: its corners are corners of the mesh, and the mesh lies in its box. When that isn't
certain, the body gets its material's color, and `notes` says so.

The file has only the base color of an appearance that gives off light. When the ID of such an
appearance is its own, the API tells which faces have it, and they get the color of the light."""

import math
import os
import re
import tempfile
import time
import zipfile
from array import array
from collections import Counter

from . import progress, units
from .appearance import (MAX_FACE_COLORS, _ODD_FACES, _PLACEMENTS_READ, _appearance_color, _as_placed,
                         _base_and_shown, _face_point, _get, _list, _overrides, gives_light)
from .common import component_key, items

# No further file is written after this long. One that Fusion has written is always read: for a large
# assembly it can take longer than this, and stopping there would lose all of its colors.
MAX_SECONDS = 600
# Reading one file stops after this long.
MAX_READ_SECONDS = 180
# The largest model text that is read from one file.
MAX_BYTES = 500_000_000
_CHUNK = 1 << 20
# Components of the open design itself that get a file each. After these, one file covers them all.
_SINGLE_FILES = 10
# How far a corner of the mesh may be from the body's, in mm. The file has six decimals.
_NEAR = 0.02
_CORNERS_READ = 12
# The mesh is coarse, so a point on a round face lies this far from it, as a part of the body's size.
_COARSE = 0.01
_NAMES_LISTED = 10
_COLOR = re.compile(r"#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?")


class Unknown(Exception):
    """Why the color on screen isn't known."""


class Shape:
    """One object of the file: its corners in mm, its color, and its triangles if they differ."""

    def __init__(self, color):
        self.color = color
        self.corners = array("d")
        self.triangles = array("l")  # three corners and a number of `colors` for each
        self.colors = []
        self.matrix = None  # from the space of the body's component to that of the file
        self._grid = None

    def finish(self):
        if set(self.colors) <= {self.color}:
            self.triangles, self.colors = array("l"), []
        xyz = [self.corners[i::3] for i in range(3)]
        self.low, self.high = [min(v) for v in xyz], [max(v) for v in xyz]

    def points(self):
        values = iter(self.corners)
        return zip(values, values, values)

    def count_corners(self, wanted):
        """How many of the points are corners of the mesh, 0 when one is clearly outside of it."""
        slack = max(_NEAR, _COARSE * math.dist(self.low, self.high))
        if any(not low - slack <= value <= high + slack
               for point in wanted for value, low, high in zip(point, self.low, self.high)):
            return 0
        left = list(wanted)
        for x, y, z in self.points():
            left = [p for p in left if abs(p[0] - x) > _NEAR or abs(p[1] - y) > _NEAR or abs(p[2] - z) > _NEAR]
            if not left:
                break
        return len(wanted) - len(left)

    def color_at(self, point):
        """The color of the triangle at a point on the surface, None when that isn't certain."""
        if not self.triangles:
            return self.color
        reach = max(0.05, _COARSE * math.dist(self.low, self.high))
        if self._grid is None:
            self._sort(reach)
        found = {}
        for index in self._grid.get(tuple(math.floor(v / self._step) for v in point), ()):
            a, b, c, color = self.triangles[index:index + 4]
            away = _distance(point, *(self.corners[3 * i:3 * i + 3] for i in (a, b, c)))
            if away < found.get(color, math.inf):
                found[color] = away
        near = sorted((away, color) for color, away in found.items())
        # At the border of two colors, either one could be the face's.
        if not near or near[0][0] > reach or (len(near) > 1 and near[1][0] - near[0][0] < _NEAR):
            return None
        return self.colors[near[0][1]]

    def _sort(self, reach):
        """Lists the triangles within `reach` of each cell of space, so a point asks only a few."""
        self._step = max(4 * reach, 0.2)
        self._grid = {}
        for index in range(0, len(self.triangles), 4):
            ends = [self.corners[3 * i:3 * i + 3] for i in self.triangles[index:index + 3]]
            spans = [range(math.floor((min(v) - reach) / self._step), math.floor((max(v) + reach) / self._step) + 1)
                     for v in zip(*ends)]
            for x in spans[0]:
                for y in spans[1]:
                    for z in spans[2]:
                        self._grid.setdefault((x, y, z), []).append(index)


def _minus(a, b):
    return a[0] - b[0], a[1] - b[1], a[2] - b[2]


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _distance(p, a, b, c):
    """The distance from the point `p` to the triangle `a`, `b`, `c`."""
    ab, ac, ap = _minus(b, a), _minus(c, a), _minus(p, a)
    d00, d01, d11, d20, d21 = _dot(ab, ab), _dot(ab, ac), _dot(ac, ac), _dot(ap, ab), _dot(ap, ac)
    size = d00 * d11 - d01 * d01
    if size > 1e-12 * d00 * d11:
        v, w = (d11 * d20 - d01 * d21) / size, (d00 * d21 - d01 * d20) / size
        if v >= 0 and w >= 0 and v + w <= 1:
            return math.dist(p, [a[i] + v * ab[i] + w * ac[i] for i in range(3)])

    def to_edge(start, end):
        along = _minus(end, start)
        length = _dot(along, along)
        t = min(1.0, max(0.0, _dot(_minus(p, start), along) / length)) if length else 0.0
        return math.dist(p, [start[i] + t * along[i] for i in range(3)])

    return min(to_edge(a, b), to_edge(b, c), to_edge(c, a))


_UNITS_MM = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}


class _Reader:
    """Reads the text of a 3MF model piece by piece."""

    def __init__(self):
        self.shapes, self.groups = [], {}
        self.scale, self.group, self.shape, self.default = 1.0, None, None, None
        self.numbers = {}  # color -> its number in the colors of `shape`

    def start(self, tag, given):
        tag = tag.rpartition(" ")[2]
        shape = self.shape
        if tag == "vertex":
            shape.corners.extend(float(given[axis]) * self.scale for axis in "xyz")
        elif tag == "triangle":
            corners = [int(given[name]) for name in ("v1", "v2", "v3")]
            if min(corners) < 0 or 3 * max(corners) >= len(shape.corners):
                raise Unknown("its file is damaged")
            color = shape.color
            if "p1" in given:
                picks = {given["p1"], given.get("p2", given["p1"]), given.get("p3", given["p1"])}
                color = self.pick(given.get("pid", self.default), given["p1"]) if len(picks) == 1 else None
            if color not in self.numbers:
                self.numbers[color] = len(shape.colors)
                shape.colors.append(color)
            shape.triangles.extend((*corners, self.numbers[color]))
        elif tag == "object":
            self.default = given.get("pid")
            color = None if self.default is None else self.pick(self.default, given.get("pindex", "0"))
            self.shape, self.numbers = Shape(color), {}
        elif tag in ("colorgroup", "basematerials"):
            self.group = self.groups.setdefault(given["id"], [])
        elif tag in ("color", "base"):
            text = given.get("color") or given.get("displaycolor") or ""
            self.group.append(tuple(int(text[i:i + 2], 16) for i in (1, 3, 5)) if _COLOR.fullmatch(text) else None)
        elif tag == "model":
            self.scale = _UNITS_MM[given.get("unit", "millimeter")]
        elif tag == "component" or (tag == "item" and "transform" in given):
            raise Unknown("its file is laid out in an unexpected way")

    def pick(self, group, index):
        colors = self.groups.get(group)
        return None if colors is None else colors[int(index)]

    def end(self, tag):
        if tag.rpartition(" ")[2] == "object":
            if self.shape.corners:
                self.shape.finish()
                self.shapes.append(self.shape)
            self.shape = None


def read_shapes(path, deadline=math.inf):
    """The objects of a 3MF file. Raises Unknown when the file can't be used."""
    from xml.parsers import expat
    reader = _Reader()
    parser = expat.ParserCreate(namespace_separator=" ")
    parser.StartElementHandler, parser.EndElementHandler = reader.start, reader.end

    def refuse(*_):
        raise Unknown("its file is damaged")
    parser.StartDoctypeDeclHandler = refuse
    try:
        with zipfile.ZipFile(path) as archive:
            models = [entry for entry in archive.infolist() if entry.filename.lower().endswith(".model")]
            if len(models) != 1:
                raise Unknown("its file is laid out in an unexpected way")
            size = 0
            with archive.open(models[0]) as stream:
                while True:
                    chunk = stream.read(_CHUNK)
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise Unknown("its file is too large")
                    if time.monotonic() > deadline:
                        raise Unknown("getting the colors took too long")
                    parser.Parse(chunk, not chunk)
                    if not chunk:
                        return reader.shapes
    except Unknown:
        raise
    except Exception as why:  # a damaged archive or text, a missing value, or an unknown unit
        raise Unknown("its file is damaged") from why


def _moved(matrix, point):
    return [sum(matrix[r * 4 + k] * point[k] for k in range(3)) + matrix[r * 4 + 3] for r in range(3)]


def _corners(body):
    """Some corners of the body in its component's space, spread over all of them."""
    points = [units.point3_mm(corner.geometry) for corner in items(_get(body, "vertices"))]
    return points[::max(1, math.ceil(len(points) / _CORNERS_READ))]


def _within(shape, back, low, high, whole):
    """Whether the mesh, moved with `back` into the body's space, lies in the body's box. With
    `whole` it also has to fill it."""
    slack = max(_NEAR, _COARSE * math.dist(low, high))
    moved = [_moved(back, point) for point in shape.points()]
    for axis, (least, most) in enumerate(zip(low, high)):
        values = [point[axis] for point in moved]
        if min(values) < least - slack or max(values) > most + slack:
            return False
        if whole and (min(values) > least + slack or max(values) < most - slack):
            return False
    return True


class _File:
    """What one file has, and where each placement stood when it was written."""

    def __init__(self, shapes, places):
        self.shapes, self.places = shapes, places


class ScreenColors:
    """Finds the colors on screen for the bodies whose appearance can't be told. `design` is the open
    design that shows them. Without one, no file is written and such a body has its material's color."""

    def __init__(self, design=None, picture_colors=None):
        self._design = design
        # Linked parts can share the assembly's picture reads without sharing its files.
        self.picture_colors = picture_colors if picture_colors is not None else {}
        self._picture_notes = {}
        self._repeated = {}   # document -> the IDs that several of its appearances share
        self._lit = {}        # document -> {ID: (base color, color with its light)}
        self._files = {}      # path of a placement -> _File, or the Unknown that it failed with
        self._single = 0
        self._spent = 0.0
        self._failed = {}     # reason -> names of the bodies

    def _shared_ids(self, component):
        key = component_key(component)[0]
        if key not in self._repeated:
            looks = _list(_get(_get(component, "parentDesign"), "appearances"))
            counts = Counter(str(_get(look, "id") or "") for look in looks)
            self._repeated[key] = {name for name, count in counts.items() if name and count > 1}
        return self._repeated[key]

    def _lights(self, component):
        """The appearances of the component's design that give off light and have an ID of their own."""
        key = component_key(component)[0]
        if key not in self._lit:
            shared, lights = self._shared_ids(component), {}
            for look in _list(_get(_get(component, "parentDesign"), "appearances")):
                name = str(_get(look, "id") or "")
                if name and name not in shared and gives_light(look):  # the others' pictures aren't needed
                    base, shown = _base_and_shown(look, self.picture_colors)
                    if base != shown:
                        lights[name] = base, shown
            self._lit[key] = lights
        return self._lit[key]

    def unsure(self, body, component, placements):
        """Whether the API can give another appearance than the one on screen for this body."""
        inside = self._shared_ids(component)
        root = _get(self._design, "rootComponent")
        around = set() if root is None else self._shared_ids(root)
        if around and any(self._shares(look, around) for each in (placements or [])[:_PLACEMENTS_READ]
                          for look in _overrides(each)):
            return True
        if not inside:
            return False
        return (self._shares(_get(body, "appearance"), inside)
                or any(self._shares(_get(face, "appearance"), inside) for face in _as_placed(_get(body, "faces"))))

    @staticmethod
    def _shares(look, names):
        return look is not None and str(_get(look, "id")) in names

    def look(self, body, component, placements, colors):
        """(color or None, the faces of another color as [(color, points in mm)], notes, whether
        placements differ) for a body that `unsure` is true for."""
        name = str(_get(body, "name") or "body")
        try:
            if self._design is None:
                raise Unknown("")
            found = self._find(body, component, placements)
            votes = Counter(shape.color for shape in found)
            if None in votes:
                raise Unknown("its file has no color for it")
            shape = next(each for each in found if each.color == votes.most_common(1)[0][0])
            return (*self._faces(body, shape, name, self._lights(component)), len(votes) > 1)
        except Unknown as why:
            reason = str(why)
        except Exception as why:
            reason = str(why) or type(why).__name__
        if reason:
            self._failed.setdefault(reason, []).append(f"{_get(component, 'name') or 'Component'}/{name}")
        look = _get(_get(body, "material"), "appearance")
        sure = look is not None and not self._shares(look, self._shared_ids(component))
        return (_appearance_color(look, colors) if sure else None), [], [], False

    def picture_note(self, note):
        """Remember a picture note from a placement read before its part is opened."""
        self._picture_notes[note] = None

    def notes(self):
        """What to say about the bodies whose color on screen isn't known, once for each reason."""
        said = list(self._picture_notes)
        self._picture_notes.clear()
        for reason, names in self._failed.items():
            more = len(names) - _NAMES_LISTED
            listed = ", ".join(names[:_NAMES_LISTED]) + (f", and {more:,} more" if more > 0 else "")
            said.append("Info: several appearances share one ID, so Fusion doesn't tell the color on screen of "
                        f"these bodies, which get their material's color: {listed} ({reason})")
        self._failed = {}
        return said

    def _find(self, body, component, placements):
        """The body's object in a file, for each of the placements that has to be asked."""
        if not placements:
            root = self._design.rootComponent
            if component_key(component) != component_key(root):
                raise Unknown("its placement isn't known")
            alone = not items(_get(root, "occurrences"))
            file = self._file(("",) if alone else ("", str(_get(body, "entityToken"))), root if alone else body, [])
            return [self._match(body, file, None)]
        asked = placements[:_PLACEMENTS_READ]
        if not any(look is not None for each in asked for look in _overrides(each)):
            asked = asked[:1]  # nothing in the assembly gives one of them another color
        return [self._match(body, self._file_of(each), each) for each in asked]

    def _file_of(self, occurrence):
        """The file that has a placement: that of the linked design it comes from."""
        chain = [occurrence]
        while _get(chain[-1], "assemblyContext") is not None:
            chain.append(chain[-1].assemblyContext)
        for each in chain:
            if (each.fullPathName,) in self._files:
                return self._file((each.fullPathName,), each, None)
        if ("",) in self._files:
            return self._file(("",), None, None)
        root = self._design.rootComponent
        document = component_key(occurrence.component)[0]
        top = occurrence
        if document == component_key(root)[0]:
            self._single += 1
            if self._single > _SINGLE_FILES:
                return self._file(("",), root, _as_placed(root.allOccurrences))
        else:
            for each in chain[1:]:
                if component_key(each.component)[0] != document:
                    break
                top = each
        path = top.fullPathName
        inside = [each for each in _as_placed(root.allOccurrences)
                  if each.fullPathName == path or each.fullPathName.startswith(path + "+")]
        return self._file((path,), top, inside)

    def _file(self, key, geometry, inside):
        """The file under `key`, which is written now if it isn't there. A failure is kept too."""
        if key not in self._files:
            started = time.monotonic()
            try:
                if self._spent > MAX_SECONDS:
                    raise Unknown("getting the colors took too long")
                self._files[key] = self._write(key, geometry, inside)
            except Unknown as why:
                self._files[key] = why
            except Exception as why:
                self._files[key] = Unknown(f"Fusion couldn't write its file: {why}")
            self._spent += time.monotonic() - started
        found = self._files[key]
        if isinstance(found, Unknown):
            raise Unknown(str(found))
        return found

    def _write(self, key, geometry, inside):
        from .assembly import matrix_mm
        from .joints import inverse
        manager = self._design.exportManager
        make = _get(manager, "createC3MFExportOptions")
        if make is None:
            raise Unknown("this version of Fusion can't write 3MF files")
        places = {}
        for each in inside:
            try:
                places[each.fullPathName] = matrix_mm(each.transform2)
            except Exception:
                continue  # a body there isn't found, which is said
        # The file has the exported placement in its own component's space.
        start = places.get(key[0]) if key[0] else [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
        if start is None:
            raise Unknown("its placement isn't known")
        back = inverse(start)
        places = {path: _joined(back, matrix) for path, matrix in places.items()}
        with tempfile.TemporaryDirectory(prefix="dutchman-colors-") as directory:
            path = os.path.join(directory, "colors.3mf")
            options = make(geometry, path)
            options.sendToPrintUtility = False  # else Fusion would open a slicer
            options.isOneFilePerBody = False
            try:
                import adsk.fusion  # type: ignore
                options.meshRefinement = adsk.fusion.MeshRefinementSettings.MeshRefinementLow
            except Exception:
                pass  # a finer mesh has the same colors
            progress.current().stage(progress.COLORS)
            try:
                written = manager.execute(options)
            finally:
                progress.current().stage(progress.SHAPES)
            if not written or not os.path.exists(path):
                raise Unknown("Fusion couldn't write its file")
            return _File(read_shapes(path, time.monotonic() + MAX_READ_SECONDS), places)

    @staticmethod
    def _match(body, file, occurrence):
        """The object of the file that is this body. Several can be, when all have the same colors."""
        from .joints import inverse
        matrix = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
        if occurrence is not None:
            matrix = file.places.get(occurrence.fullPathName)
            if matrix is None:
                raise Unknown("its placement isn't known")
        back = inverse(matrix)
        box = body.boundingBox
        low, high = units.point3_mm(box.minPoint), units.point3_mm(box.maxPoint)
        corners = _corners(body)
        wanted = [_moved(matrix, point) for point in corners]
        # The mesh leaves out some corners on round edges. It must fill the body's box then.
        fits = []
        for shape in file.shapes:
            count = shape.count_corners(wanted)
            if 2 * count >= len(wanted) and _within(shape, back, low, high, whole=not count or count < len(wanted)):
                fits.append((count, shape))
        found = [shape for count, shape in fits if count == max(fits, key=lambda fit: fit[0])[0]]
        if not found:
            raise Unknown("it isn't in the file from Fusion")
        if len(found) > 1 and (len({shape.color for shape in found}) > 1 or any(shape.colors for shape in found)):
            raise Unknown("several bodies in the file from Fusion could be it")
        shape = found[0]
        shape.matrix = matrix
        return shape

    @staticmethod
    def _faces(body, shape, name, lights):
        """(the body's color, the faces with another one, notes)"""
        on_file = {shape.color, *shape.colors}
        lights = {each: colors for each, colors in lights.items() if colors[0] in on_file}
        if not shape.colors and not lights:
            return shape.color, [], []
        faces, looks, lost = _as_placed(_get(body, "faces")), {}, 0
        for face in faces:
            point = _face_point(face)
            color = None if point is None else shape.color_at(_moved(shape.matrix, point))
            if lights and color is not None:
                base, shown = lights.get(str(_get(_get(face, "appearance"), "id")), (None, None))
                if base == color:  # the file agrees that the face has this appearance
                    color = shown
            if color is None:
                lost += bool(shape.colors)  # else the face has the color of the whole body
            else:
                looks.setdefault(color, []).append(point)
        color = shape.color
        for each, points in looks.items():
            if len(points) >= len(faces) - len(faces) // _ODD_FACES:
                color = each
        entries, left, notes = [], MAX_FACE_COLORS, []
        others = sorted((item for item in looks.items() if item[0] != color), key=lambda item: len(item[1]))
        for each, points in others:
            if left > 0:
                entries.append((each, points[:left]))
            left -= len(points)
        if lost:
            notes.append(f"Info: {name}: the colors of {lost} {'face' if lost == 1 else 'faces'} can't be told")
        if left < 0:
            notes.append(f"Info: {name}: only {MAX_FACE_COLORS:,} faces get a color of their own; "
                         f"{-left:,} more get the body's color")
        return color, entries, notes


def _joined(first, second):
    """The placement `second` followed by `first`, both row-major 3x4."""
    return [sum(first[r * 4 + k] * second[k * 4 + c] for k in range(3)) + (first[r * 4 + 3] if c == 3 else 0)
            for r in range(3) for c in range(4)]
