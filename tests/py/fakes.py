"""Stand-ins for Fusion objects, with the attribute names of the adsk API.

Lengths are in cm, like Fusion's API.
"""

import copy
import itertools
from types import SimpleNamespace as NS


_TOKENS = itertools.count(1)


def obj(type_name, **attrs):
    # A fresh token per object: id() of a temporary dict can repeat once it is freed.
    return NS(objectType="adsk::fusion::" + type_name, entityToken=attrs.pop("token", None) or f"fake-{next(_TOKENS)}", **attrs)


def pt(x, y, z=0.0):
    return NS(x=x, y=y, z=z)


def sketch_point(x, y, token):
    return obj("SketchPoint", token=token, geometry=pt(x, y))


def sketch_line(a, b, token, construction=False):
    return obj(
        "SketchLine", token=token,
        startSketchPoint=sketch_point(*a, token + "s"),
        endSketchPoint=sketch_point(*b, token + "e"),
        isConstruction=construction,
    )


def transform(origin, x, y, z):
    return NS(getAsCoordinateSystem=lambda: (pt(*origin), pt(*x), pt(*y), pt(*z)))


def fake_sketch(token, lines=(), circles=(), arcs=(), points=(), plane="XY"):
    axes = {
        "XY": ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)),
        "XZ": ((0, 0, 0), (1, 0, 0), (0, 0, -1), (0, 1, 0)),
    }[plane]
    origin = sketch_point(0, 0, token + "o")
    return obj(
        "Sketch", token=token,
        sketchCurves=NS(sketchLines=list(lines), sketchArcs=list(arcs), sketchCircles=list(circles)),
        sketchPoints=[origin] + list(points),
        originPoint=origin,
        geometricConstraints=[],
        sketchDimensions=[],
        transform=transform(*axes),
    )


def box_sketch(token="sk1", w=4.0, d=3.0):
    lines = [
        sketch_line((0, 0), (w, 0), token + "l1"),
        sketch_line((w, 0), (w, d), token + "l2"),
        sketch_line((w, d), (0, d), token + "l3"),
        sketch_line((0, d), (0, 0), token + "l4"),
    ]
    return fake_sketch(token, lines=lines)


def profile_for(sketch):
    curves = [NS(sketchEntity=ln) for ln in sketch.sketchCurves.sketchLines]
    loop = NS(isOuter=True, profileCurves=curves)
    return obj("Profile", parentSketch=sketch, profileLoops=[loop])


def param(value):
    return NS(value=value, expression=str(value))


def timeline_object(entity, name, suspended=False):
    return NS(entity=entity, name=name, isSuppressed=suspended)


class InTimeline:
    """An extrude or a chamfer that refuses the reads Fusion refuses, by where the marker stands.

    - An extrude's participants can only be read just before it.
    - A profile that is a model face is used up by the extrude, so it can't be read after it.
    - A chamfer's edges, on the feature and on its edge sets, can't be read after it.
    - A draft's input faces can only be read just before it.
    - Bodies and faces that a feature makes are only there after it.
    """

    RESULTS = ("bodies", "faces", "startFaces", "endFaces", "sideFaces")

    def __init__(self, feature, timeline, index, owner=None):
        self.__dict__.update(_feature=feature, _timeline=timeline, _index=index, _owner=owner or feature)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        value = getattr(self._feature, name)
        marker = self._timeline.markerPosition
        kind = self._owner.objectType.split("::")[-1]
        if name in self.RESULTS and self._owner is self._feature:
            return value if marker > self._index else []
        if kind == "ExtrudeFeature":
            if name == "participantBodies" and marker != self._index:
                raise RuntimeError("3 : Didn't roll editing feature back.")
            if name == "profile" and marker > self._index:
                profiles = value if isinstance(value, list) else [value]
                if any(getattr(p, "objectType", "").endswith("::BRepFace") for p in profiles):
                    raise RuntimeError("2 : InternalValidationError : res")
        if kind == "DraftFeature" and name == "inputFaces" and marker != self._index:
            raise RuntimeError("3 : Didn't roll editing feature back.")
        if kind == "ChamferFeature":
            if name == "edges" and marker > self._index:
                raise RuntimeError("3 : Didn't roll editing feature back.")
            if name == "edgeSets":
                return [InTimeline(es, self._timeline, self._index, self._feature) for es in value]
        return value

    def __setattr__(self, name, value):
        setattr(self._feature, name, value)

    def __delattr__(self, name):
        delattr(self._feature, name)

    def __deepcopy__(self, memo):
        return copy.deepcopy(self._feature, memo)


class Timeline:
    """Like adsk.fusion.Timeline: the timeline is itself the collection (count, item(i));
    it has no list attribute, so reading one fails here as it does in Fusion."""

    __slots__ = ("_items", "markerPosition")

    def __init__(self, items):
        self._items = list(items)
        self.markerPosition = len(self._items)
        for index, entry in enumerate(self._items):
            def roll(before, index=index):
                self.markerPosition = index if before else index + 1
                return True
            entry.rollTo = roll
            entity = vars(entry).get("entity")
            if isinstance(entity, InTimeline):
                entity = entity._feature
            if getattr(entity, "objectType", "").endswith(("::ExtrudeFeature", "::ChamferFeature", "::DraftFeature")):
                entry.entity = InTimeline(entity, self, index)

    @property
    def count(self):
        return len(self._items)

    def item(self, index):
        return self._items[index]


class GroupedTimeline(Timeline):
    """A timeline with one group around its items `first` to `last`. As in Fusion, a closed group is
    all that the timeline shows of its items: they have no position, and can't be rolled to."""

    __slots__ = ("group",)

    def __init__(self, items, first, last, stuck=False):
        members = list(items)[first:last + 1]
        timeline = self

        class Group:
            isGroup, isSuppressed, name, count = True, False, "Group1", len(members)
            closed = False

            def item(self, index):
                return members[index]

            @property
            def isCollapsed(self):
                return self.closed

            @isCollapsed.setter
            def isCollapsed(self, value):
                if stuck:
                    raise RuntimeError("3 : the group can't be changed")
                timeline.close(value)

        self.group = Group()
        super().__init__([*items[:first], self.group, *items[first:]])
        for entry in members:
            def roll(before, roll=entry.rollTo):
                if self.group.closed:
                    raise RuntimeError("3 : the item is in a collapsed group")
                return roll(before)
            entry.rollTo = roll
        self.close(True)

    @property
    def timelineGroups(self):
        return [self.group]

    def close(self, value):
        first = self._items.index(self.group) + 1
        if value and not self.group.closed and self.markerPosition > first:
            self.markerPosition = max(first, self.markerPosition - self.group.count)
        if not value and self.group.closed and self.markerPosition >= first:
            self.markerPosition += self.group.count
        type(self.group).closed = value

    def _shown(self):
        first = self._items.index(self.group) + 1
        return self._items[:first] + self._items[first + self.group.count:] if self.group.closed else self._items

    @property
    def count(self):
        return len(self._shown())

    def item(self, index):
        return self._shown()[index]


def fake_design(timeline_objects, bodies=(), user_params=(), all_params=()):
    comp = NS(bRepBodies=list(bodies))
    return NS(
        timeline=Timeline(timeline_objects),
        userParameters=list(user_params),
        allParameters=list(all_params),
        allComponents=[comp],
    )


def fake_app():
    return NS(version="2.0.0", activeDocument=NS(name="box"))


def fake_body(name, volume_cm3, area_cm2, com_cm):
    props = NS(volume=volume_cm3, area=area_cm2, centerOfMass=pt(*com_cm))
    return NS(name=name, isSolid=True, physicalProperties=props)


def component_document(components, file_id=None, name="Untitled"):
    """Give components an owning Fusion design and saved or unsaved document."""
    document = NS(name=name, dataFile=NS(id=file_id) if file_id else None)
    design = NS(parentDocument=document)
    for component in components:
        component.parentDesign = design
    return design


def matrix(rows):
    """A Matrix3D from its first three rows; lengths are in cm."""
    cells = [list(row) for row in rows] + [[0, 0, 0, 1]]
    return NS(getCell=lambda row, column: cells[row][column])


def shift(x, y=0.0, z=0.0):
    return matrix([[1, 0, 0, x], [0, 1, 0, y], [0, 0, 1, z]])


def pattern_elements(transforms):
    return [NS(isSuppressed=False, transform=t) for t in transforms]


def face(kind, area, center):
    """A BRepFace with the values that place it: its surface type, area (cm2), and centroid (cm)."""
    return obj("BRepFace", geometry=obj(kind), area=area, centroid=pt(*center))


class ChangingFeature(NS):
    """A feature whose faces depend on where the timeline marker is, as in Fusion."""

    @property
    def faces(self):
        return self.faces_at(self.timeline.markerPosition)


class DataFile:
    """A saved design in the cloud. `id` is the same for every version of it."""

    def __init__(self, file_id, version, older=()):
        self.id, self.versionNumber, self.versions = file_id, version, [self, *older]


class Document:
    """Like adsk.core.Document: it refuses to be used once closed, and only the active one rolls."""

    def __init__(self, app, name, data_file, design, visible=True, activates=True):
        self.app, self.name, self.dataFile, self.design = app, name, data_file, design
        self.isVisible, self.activates, self.closed = visible, activates, False
        self.isModified = False
        self.products = NS(itemByProductType=self._product)

    def _open(self):
        if self.closed:
            raise RuntimeError("3 : the document is closed")

    def _product(self, kind):
        self._open()
        assert kind == "DesignProductType"
        return self.design

    def activate(self):
        self._open()
        if not self.activates and not self.isVisible:
            return False
        self.app.activeDocument, self.isVisible = self, True
        return True

    def close(self, save_changes):
        self._open()
        assert save_changes is False, "an export never saves a linked design"
        self.closed = True
        self.app.documents.opened_now.remove(self)
        self.app.log.append(("close", self.name))
        return True


class Documents:
    """Like adsk.core.Documents. `cloud` maps (file id, version) to what opening that file gives."""

    def __init__(self, app):
        self.app, self.opened_now, self.cloud, self.activates = app, [], {}, True

    @property
    def count(self):
        return len(self.opened_now)

    def item(self, index):
        return self.opened_now[index]

    def open(self, data_file, visible):
        self.app.log.append(("open", data_file.id, data_file.versionNumber, visible))
        found = self.cloud.get((data_file.id, data_file.versionNumber))
        if found is None:
            raise RuntimeError("3 : the file can't be downloaded")
        name, design = found
        document = Document(self.app, name, data_file, design, visible, self.activates)
        design.parentDocument = document
        self.opened_now.append(document)
        return document


def fusion_app(host_design):
    """The application with the assembly open and active."""
    app = NS(version="2.0.0", log=[])
    app.documents = Documents(app)
    app.activeDocument = Document(app, "Assembly", DataFile("host", 1), host_design)
    app.documents.opened_now.append(app.activeDocument)
    return app


def rolls_only_when_active(design, app):
    """Fusion can only roll the timeline of the design in the active document, and marks it modified."""
    for entry in design.timeline._items:
        def roll(before, roll=entry.rollTo):
            if app.activeDocument is not design.parentDocument:
                raise RuntimeError("3 : the document is not active")
            app.activeDocument.isModified = True
            return roll(before)
        entry.rollTo = roll


def nurbs(**values):
    """A curve that gives its weights the way Fusion does: only through `getData`."""
    weights = values.pop("weights", [])
    curve = obj("NurbsCurve3D", **values)
    curve.getData = lambda: (True, curve.controlPoints, curve.degree, curve.knots, curve.isRational,
                             weights, curve.isPeriodic)
    return curve


def curve3d(kind, **attrs):
    """Transient geometry, which has no entity token."""
    return NS(objectType="adsk::core::" + kind, **attrs)


def straight(start, end):
    """A straight edge's geometry as Fusion gives it: two ends, and no origin or direction."""
    return curve3d("Line3D", startPoint=pt(*start), endPoint=pt(*end))


def outline(*corners):
    """A closed outline of straight lines."""
    return [curve3d("Line3D", startPoint=pt(*a), endPoint=pt(*b)) for a, b in zip(corners, corners[1:] + corners[:1])]


def rectangle(x0, y0, x1, y1):
    return outline((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def sketch_text(sketch, words, curves, **attrs):
    def explode():
        raise AssertionError("an export must not change the design")
    return obj("SketchText", text=words, parentSketch=sketch, asCurves=lambda: list(curves), explode=explode, **attrs)
