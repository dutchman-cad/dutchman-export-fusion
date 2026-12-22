import itertools
"""Stand-ins for Fusion objects, with the attribute names of the adsk API.

Lengths are in cm, like Fusion's API.
"""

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

    @property
    def count(self):
        return len(self._items)

    def item(self, index):
        return self._items[index]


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


def curve3d(kind, **attrs):
    """Transient geometry, which has no entity token."""
    return NS(objectType="adsk::core::" + kind, **attrs)


def outline(*corners):
    """A closed outline of straight lines."""
    return [curve3d("Line3D", startPoint=pt(*a), endPoint=pt(*b)) for a, b in zip(corners, corners[1:] + corners[:1])]


def rectangle(x0, y0, x1, y1):
    return outline((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def sketch_text(sketch, words, curves, **attrs):
    def explode():
        raise AssertionError("an export must not change the design")
    return obj("SketchText", text=words, parentSketch=sketch, asCurves=lambda: list(curves), explode=explode, **attrs)
