"""Surface steps: extrudes and revolves of open curves, Patch, Stitch, Trim, and Extend."""

import json
import math
import os
import sys
import types

import pytest

from extract import extract_design

import fakes
from fakes import NS, obj, param, pt

SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "model-schema", "model.schema.json")


def validate(model):
    jsonschema = pytest.importorskip("jsonschema")
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        jsonschema.validate(model, json.load(f))


class Part:
    """A component whose bodies are the ones that stand at the timeline marker."""

    def __init__(self, *stages):
        self.stages, self.timeline, self.name = stages, None, "Part"

    @property
    def bRepBodies(self):
        marker = len(self.stages) if self.timeline is None else self.timeline.markerPosition
        return self.stages[min(marker, len(self.stages) - 1)]


class Step(NS):
    """A feature whose bodies are only there after it, and whose inputs only before it."""

    def __getattribute__(self, name):
        get = super().__getattribute__
        inputs = get("__dict__").get("inputs", ())
        if name in ("bodies", *inputs):
            after = get("part").timeline.markerPosition > get("at")
            if name == "bodies":
                return get("made") if after else []
            if after:
                raise RuntimeError("3 : Didn't roll editing feature back.")
        return get(name)


# What the reference lets one read at any place of the marker.
ALWAYS = {"operation", "tolerance", "isSolid", "extentDefinition"}


def step(kind, part, at, made, **attrs):
    return Step(objectType="adsk::fusion::" + kind, entityToken=f"{kind}{at}", part=part, at=at, made=made,
                parentComponent=part, inputs=tuple(set(attrs) - ALWAYS), **attrs)


def run(part, *features):
    names = [f.objectType.split("::")[-1].replace("Feature", "") + str(i) for i, f in enumerate(features, 1)]
    design = fakes.fake_design([fakes.timeline_object(f, name) for f, name in zip(features, names)])
    design.allComponents = [part]
    part.timeline = design.timeline
    model = extract_design(fakes.fake_app(), design)
    assert design.timeline.markerPosition == len(features)
    return model


def segment(a, b, token=None, **attrs):
    ends = [NS(geometry=pt(*p)) for p in (a, b)]
    middle = pt(*((p + q) / 2 for p, q in zip(a, b)))
    return obj("BRepEdge", token=token, geometry=fakes.curve3d("Line3D", startPoint=pt(*a), endPoint=pt(*b)),
               startVertex=ends[0], endVertex=ends[1], pointOnEdge=middle, length=math.dist(a, b), **attrs)


def sheet(name, *corners, area=None, **attrs):
    """A flat surface body with straight edges."""
    edges = [segment(a, b) for a, b in zip(corners, corners[1:] + corners[:1])]
    u, v = ([q - p for p, q in zip(corners[0], corners[i])] for i in (1, -1))
    normal = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
    size = math.hypot(*normal)
    middle = [sum(c[i] for c in corners) / len(corners) for i in range(3)]
    face = obj("BRepFace", geometry=obj("Plane", origin=pt(*corners[0]), normal=pt(*(n / size for n in normal))),
               pointOnFace=pt(*middle), centroid=pt(*middle), area=size, edges=edges)
    body = obj("BRepBody", name=name, isSolid=False, area=size if area is None else area, faces=[face],
               edges=edges, vertices=[NS(geometry=pt(*c)) for c in corners], shells=[NS()],
               boundingBox=NS(minPoint=pt(*map(min, zip(*corners))), maxPoint=pt(*map(max, zip(*corners)))))
    for edge in edges:
        edge.body, edge.faces = body, [face]
    for key, value in attrs.items():
        setattr(body, key, value)
    return body


def path(*curves):
    return [NS(objectType="adsk::fusion::PathEntity", entity=curve) for curve in curves]


def line_sketch(*points, token="sk1", axis=None):
    lines = [fakes.sketch_line(a, b, f"{token}l{i}") for i, (a, b) in enumerate(zip(points, points[1:]), 1)]
    if axis:
        lines.append(fakes.sketch_line(*axis, token + "axis", construction=True))
    sketch = fakes.fake_sketch(token, lines=lines)
    for line in lines:
        line.parentSketch = sketch
        line.geometry = fakes.curve3d("Line3D", startPoint=line.startSketchPoint.geometry,
                                      endPoint=line.endSketchPoint.geometry)
    return sketch, lines


# ---- extrude

def wall(**change):
    """A line 4 cm long, extruded 1 cm."""
    sketch, lines = line_sketch((0, 0), (4, 0))
    made = change.pop("made", None) or sheet("Wall", (0, 0, 0), (4, 0, 0), (4, 0, 1), (0, 0, 1))
    part = Part([], [], [made])
    attrs = dict(profile=path(*lines), operation=3, isSolid=False, hasTwoExtents=False,
                 extentDefinition=obj("DistanceExtentDefinition", distance=param(1.0)), taperAngle=param(0.0))
    attrs.update(change)
    feature = step("ExtrudeFeature", part, 1, [made], **attrs)
    feature.inputs = ()
    model = run(part, sketch, feature)
    return model, model["timeline"][-1]


def test_an_open_line_is_extruded_as_a_surface():
    model, entry = wall()
    assert entry["kind"] == "surface_extrude", entry.get("reason")
    assert (entry["curves"], entry["body_name"]) == (["l1"], "Wall")
    assert entry["extent"] == {"type": "distance", "distance_mm": 10, "direction": "positive"}
    assert "_surface" not in entry
    assert model["warnings"] == []
    validate(model)


def test_a_two_sided_surface_extrude():
    made = sheet("Wall", (0, 0, -.5), (4, 0, -.5), (4, 0, 1), (0, 0, 1))
    sides = [obj("DistanceExtentDefinition", distance=param(d)) for d in (1.0, .5)]
    _, entry = wall(made=made, hasTwoExtents=True, extentOne=sides[0], extentTwo=sides[1])
    assert entry["kind"] == "surface_extrude", entry.get("reason")
    assert entry["extent"] == {"type": "two_sides", "distance_mm": 10, "distance2_mm": 5}


@pytest.mark.parametrize("change, reason", [
    ({"made": sheet("Wall", (0, 0, 0), (4, 0, 0), (4, 0, 2), (0, 0, 2))}, "has an area of"),
    ({"made": sheet("Wall", (0, 0, 0), (4, 0, 0), (4, 0, -1), (0, 0, -1))}, "reach as far"),
    ({"operation": 0}, "isn't a new body"),
    ({"taperAngle": param(.1)}, "taper"),
    ({"extentDefinition": obj("ThroughAllExtentDefinition")}, "distances only"),
    ({"isSolid": True}, "doesn't say that it makes a surface"),
    ({"profile": path(obj("BRepEdge"))}, "model edge"),
    ({"profile": [obj("BRepFace")]}, "only sketch curves"),
])
def test_a_surface_extrude_that_is_not_proven_is_refused(change, reason):
    _, entry = wall(**change)
    assert entry["kind"] == "unsupported"
    assert reason in entry["reason"]


def test_a_closed_region_extruded_as_a_surface_is_not_a_solid():
    sketch = fakes.box_sketch()
    made = obj("BRepBody", name="Walls", isSolid=False, area=14.0, vertices=[NS(geometry=pt(0, 0, z)) for z in (0, 1)],
               edges=[])
    for line in sketch.sketchCurves.sketchLines:
        line.parentSketch = sketch
    part = Part([], [], [made])
    feature = step("ExtrudeFeature", part, 1, [made], profile=fakes.profile_for(sketch), operation=3, isSolid=False,
                   hasTwoExtents=False, extentDefinition=obj("DistanceExtentDefinition", distance=param(1.0)),
                   taperAngle=param(0.0))
    feature.inputs = ()
    entry = run(part, sketch, feature)["timeline"][-1]
    assert entry["kind"] == "surface_extrude", entry.get("reason")
    assert entry["curves"] == ["l1", "l2", "l3", "l4"]


# ---- revolve

def turned(points, area, degrees=360, solid=False, **change):
    """Lines in the XY plane turned about its y axis."""
    sketch, lines = line_sketch(*points, axis=((0, 0), (0, 1)))
    made = obj("BRepBody", name="Turned", isSolid=solid, area=area, edges=[], vertices=[])
    part = Part([], [], [made])
    extent = (obj("FullExtentDefinition") if degrees == 360 else
              obj("AngleExtentDefinition", angle=param(math.radians(degrees)), isSymmetric=False))
    attrs = dict(profile=path(*lines[:-1]), axis=lines[-1], operation=3, isSolid=False, extentDefinition=extent)
    attrs.update(change)
    model = run(part, sketch, step("RevolveFeature", part, 1, [made], **attrs))
    return model, model["timeline"][-1]


@pytest.mark.parametrize("degrees", [360, 90])
def test_an_open_line_is_revolved_as_a_surface(degrees):
    # A line 4 cm long, 3 cm beside the axis: angle x radius x length.
    model, entry = turned([(3, 0), (3, 4)], math.radians(degrees) * 3 * 4, degrees)
    assert entry["kind"] == "surface_revolve", entry.get("reason")
    assert entry["curves"] == ["l1"]
    assert entry["axis"] == {"type": "sketch_line", "entity": "l2"}
    assert entry["angle_deg"] == pytest.approx(degrees)
    assert entry["body_name"] == "Turned"
    validate(model)


def test_a_cone_that_touches_the_axis():
    # pi x radius x slant.
    _, entry = turned([(0, 0), (3, 4)], math.pi * 3 * 5)
    assert entry["kind"] == "surface_revolve", entry.get("reason")


@pytest.mark.parametrize("points, area, solid, reason", [
    ([(3, 0), (3, 4)], 70.0, False, "has an area of"),
    ([(-3, 0), (3, 4)], 70.0, False, "crosses the axis"),
    # Both ends on the axis: SolidCraft closes it into a solid.
    ([(0, 0), (3, 4), (0, 8)], 2 * math.pi * 3 * 5, False, "SolidCraft would make a solid"),
])
def test_a_surface_revolve_that_is_not_proven_is_refused(points, area, solid, reason):
    _, entry = turned(points, area, solid=solid)
    assert entry["kind"] == "unsupported"
    assert reason in entry["reason"]


def test_a_surface_revolve_up_to_an_object_is_refused():
    _, entry = turned([(3, 0), (3, 4)], 1.0, extentDefinition=obj("ToEntityExtentDefinition"))
    assert "angles only" in entry["reason"]


# ---- patch

SQUARE = ((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0))


def bulged(name):
    """A patch on the same loop whose one face isn't flat."""
    body = sheet(name, *SQUARE)
    body.faces[0].geometry = obj("NurbsSurface")
    return body


def sketch_patch(points=((0, 0), (4, 0), (4, 3), (0, 3), (0, 0)), made=None, extra=None, **change):
    sketch, lines = line_sketch(*points)
    if extra:
        sketch.sketchCurves.sketchLines.append(fakes.sketch_line(*extra, "extra"))
    made = made or sheet("Patch", *SQUARE)
    part = Part([], [], [made])
    attrs = dict(boundaryCurve=lines, interiorRailsAndPoints=None)
    attrs.update(change)
    feature = step("PatchFeature", part, 1, [made], **attrs)
    feature.operation = 3
    model = run(part, sketch, feature)
    return model, model["timeline"][-1]


def test_a_patch_of_a_sketch_loop():
    model, entry = sketch_patch()
    assert entry["kind"] == "surface_patch", entry.get("reason")
    assert (entry["sketch"], entry["curves"], entry["body_name"]) == ("t1", ["l1", "l2", "l3", "l4"], "Patch")
    validate(model)


def test_a_patch_whose_boundary_fusion_lists_as_a_profile():
    sketch, lines = line_sketch((0, 0), (4, 0), (4, 3), (0, 3), (0, 0))
    made = sheet("Patch", *SQUARE)
    part = Part([], [], [made])
    feature = step("PatchFeature", part, 1, [made], boundaryCurve=[fakes.profile_for(sketch)],
                   interiorRailsAndPoints=None)
    feature.operation = 3
    entry = run(part, sketch, feature)["timeline"][-1]
    assert entry["kind"] == "surface_patch", entry.get("reason")
    assert entry["curves"] == ["l1", "l2", "l3", "l4"]


@pytest.mark.parametrize("change, reason", [
    ({"made": sheet("Patch", *SQUARE, area=11.0)}, "area of its boundary"),
    ({"made": sheet("Patch", *((x, y, 1) for x, y, _ in SQUARE))}, "plane of its boundary"),
    ({"points": ((0, 0), (4, 0), (4, 3))}, "not one closed loop"),
    ({"extra": ((1, 1), (2, 1))}, "other curves inside"),
    ({"interiorRailsAndPoints": [obj("SketchPoint")], "made": bulged("Patch")}, "interior curves or points"),
])
def test_a_patch_that_is_not_proven_is_refused(change, reason):
    _, entry = sketch_patch(**change)
    assert entry["kind"] == "unsupported"
    assert reason in entry["reason"]


def test_a_patch_through_inner_points_that_stays_flat():
    _, entry = sketch_patch(interiorRailsAndPoints=[obj("SketchPoint")])
    assert entry["kind"] == "surface_patch", entry.get("reason")


def edge_patch(grouped=True, continuity=0, lift=0.0, flat=True):
    """A lid on the loop around the wall that an earlier step extruded."""
    sketch, lines = line_sketch((0, 0), (4, 0))
    under = sheet("Wall", (0, 0, 0), (4, 0, 0), (4, 0, 1), (0, 0, lift + 1))
    base = sheet("Wall", (0, 0, 0), (4, 0, 0), (4, 0, 1), (0, 0, 1))
    if lift:
        under.edges[0].geometry.startPoint = under.edges[3].geometry.endPoint = pt(0, lift, 0)
    lid = sheet("Lid", (0, 0, 0), (4, 0, 0), (4, 0, 1), (0, 0, 1))
    if not flat:
        lid.faces[0].geometry = obj("NurbsSurface")
    part = Part([], [], [under], [under, lid])
    extrude = step("ExtrudeFeature", part, 1, [base], profile=path(*lines), operation=3, isSolid=False,
                   hasTwoExtents=False, extentDefinition=obj("DistanceExtentDefinition", distance=param(1.0)),
                   taperAngle=param(0.0))
    extrude.inputs = ()
    patch = step("PatchFeature", part, 2, [lid], boundaryCurve=under.edges, interiorRailsAndPoints=None,
                 isGroupEdges=grouped, groupContinuity=continuity,
                 getContinuity=lambda: (True, under.edges, [continuity] * 4, [.5] * 4, [False] * 4))
    patch.operation = 3
    model = run(part, sketch, extrude, patch)
    return model, model["timeline"][-1]


@pytest.mark.parametrize("grouped", [True, False])
def test_a_patch_of_body_edges(grouped):
    model, entry = edge_patch(grouped)
    assert entry["kind"] == "surface_patch", entry.get("reason")
    assert (entry["body"], entry["body_name"], len(entry["edges"])) == ("Wall", "Lid", 4)
    assert entry["edges"][0] == [20, 0, 0]
    validate(model)
    # Tangent to a wall in its own plane, the lid is as flat as without it.
    assert edge_patch(grouped, continuity=1)[1]["kind"] == "surface_patch"
    assert "tangent" in edge_patch(grouped, continuity=1, flat=False)[1]["reason"]


def test_a_patch_that_is_not_flat_is_refused():
    assert "not flat" in edge_patch(lift=.5)[1]["reason"]


# ---- steps on earlier surfaces

def after_walls(kind, walls, after, made, before=(), **attrs):
    """A step on walls that earlier surface extrudes along their first edge made, and on the sketches
    in `before`."""
    features, stages = [], [[]]
    rows = [part_wall for part_wall in walls]
    standing = []
    part = Part()
    for index, body in enumerate(rows):
        (x0, y0, _), (x1, y1, _) = (v.geometry.__dict__.values() for v in body.vertices[:2])
        height = body.vertices[2].geometry.z
        sketch, lines = line_sketch((x0, y0), (x1, y1), token=f"sk{index}")
        extrude = step("ExtrudeFeature", part, 2 * index + 1, [body], profile=path(*lines), operation=3,
                       isSolid=False, hasTwoExtents=False, taperAngle=param(0.0),
                       extentDefinition=obj("DistanceExtentDefinition", distance=param(height)))
        extrude.inputs = ()
        features += [sketch, extrude]
        stages += [list(standing), standing + [body]]
        standing.append(body)
    for sketch in before:
        features.append(sketch)
        stages.append(list(standing))
    part.stages = stages + [after]
    settings = {key: attrs.pop(key) for key in ("operation", "tolerance") if key in attrs}
    feature = step(kind, part, len(features), made, **attrs)
    for key, value in settings.items():
        setattr(feature, key, value)
    model = run(part, *features, feature)
    return model, model["timeline"][-1]


def corner(area=8.0, name="Body1", **change):
    """Two walls that meet at a right angle, stitched."""
    a = sheet("Body1", (0, 0, 0), (4, 0, 0), (4, 0, 1), (0, 0, 1))
    b = sheet("Body2", (4, 0, 0), (4, 4, 0), (4, 4, 1), (4, 0, 1))
    made = sheet(name, (0, 0, 0), (4, 0, 0), (4, 0, 1), (0, 0, 1), area=area)
    for key in ("isSolid", "shells"):
        if key in change:
            setattr(made, key, change.pop(key))
    attrs = dict(stitchSurfaces=[a, b], tolerance=param(.01), operation=3)
    attrs.update(change)
    return after_walls("StitchFeature", [a, b], [made], [made], **attrs)


@pytest.mark.parametrize("name, bodies", [("Body1", ["Body1", "Body2"]), ("Body2", ["Body2", "Body1"]),
                                          ("Body3", ["Body1", "Body2"])])
def test_a_stitch_keeps_the_name_fusion_gives(name, bodies):
    model, entry = corner(name=name)
    assert entry["kind"] == "surface_stitch", entry.get("reason")
    assert (entry["bodies"], entry["body_name"], entry["tolerance_mm"]) == (bodies, name, pytest.approx(.1))
    validate(model)


@pytest.mark.parametrize("change, reason", [
    ({"area": 7.0}, "area of its surfaces"),
    ({"shells": [NS(), NS()]}, "don't all meet"),
    ({"isSolid": True}, "open edges on a solid"),
    ({"stitchSurfaces": [obj("BRepFace"), obj("BRepFace")]}, "whole surface bodies"),
])
def test_a_stitch_that_is_not_proven_is_refused(change, reason):
    _, entry = corner(**change)
    assert entry["kind"] == "unsupported"
    assert reason in entry["reason"]


def cut_wall(tool=None, left=3.0, keep_left=True, middle=False, made_area=None):
    """A wall 4 cm long and 1 cm high, cut upright at x = `left`."""
    wall_body = sheet("Wall", (0, 0, 0), (4, 0, 0), (4, 0, 1), (0, 0, 1))
    spans = [(0, 1), (1, left), (left, 4)] if middle else [(0, left), (left, 4)]
    cells = [NS(cellBody=sheet("", (a, 0, 0), (b, 0, 0), (b, 0, 1), (a, 0, 1)), isSelected=(b == 4) == keep_left)
             for a, b in spans]
    if middle:
        cells[0].isSelected = True
    kept = sum(c.cellBody.area for c in cells if not c.isSelected)
    made = sheet("Wall", (0, 0, 0), (left, 0, 0), (left, 0, 1), (0, 0, 1), area=made_area or kept)
    plane = obj("ConstructionPlane", geometry=obj("Plane", origin=pt(3, 0, 0), normal=pt(1, 0, 0)))
    return after_walls("TrimFeature", [wall_body], [made], [made], bRepCells=cells, trimTool=tool or plane)


def test_a_trim_by_a_plane_keeps_the_side_that_is_not_selected():
    model, entry = cut_wall()
    assert entry["kind"] == "surface_trim", entry.get("reason")
    assert entry["body"] == "Wall"
    assert entry["plane"] == {"origin": [30, 0, 0], "normal": [1, 0, 0]}
    assert entry["keep"] == [[15, 0, 5]]
    validate(model)
    assert cut_wall(keep_left=False)[1]["keep"] == [[35, 0, 5]]


@pytest.mark.parametrize("options, reason", [
    ({"left": 2.0}, "cuts more than the trim"),
    ({"made_area": 2.0}, "area it leaves"),
    ({"tool": obj("SketchFittedSpline")}, "SketchFittedSpline"),
])
def test_a_trim_that_is_not_proven_is_refused(options, reason):
    _, entry = cut_wall(**options)
    assert entry["kind"] == "unsupported"
    assert reason in entry["reason"]


def test_a_piece_beside_a_removed_one_on_the_same_side_is_picked_alone():
    _, entry = cut_wall(middle=True)
    assert entry["kind"] == "surface_trim", entry.get("reason")
    # Two points keep pieces, where a single one would keep the whole side.
    assert entry["keep"] == [[20, 0, 5], [20, 0, 5]]


@pytest.fixture
def points(monkeypatch):
    """The part of Fusion's API that makes a point."""
    adsk = types.ModuleType("adsk")
    adsk.core = NS(Point3D=NS(create=pt), Point2D=NS(create=lambda x, y: NS(x=x, y=y)))
    monkeypatch.setitem(sys.modules, "adsk", adsk)
    monkeypatch.setitem(sys.modules, "adsk.core", adsk.core)


def measured(body):
    """A sheet whose one rectangular face tells which points are on it."""
    first, second, _third, last = ([v.geometry.x, v.geometry.y, v.geometry.z] for v in body.vertices)
    sides = [[q - p for p, q in zip(first, end)] for end in (second, last)]

    def at(point):
        out = [v - f for v, f in zip((point.x, point.y, point.z), first)]
        return True, [sum(o * w for o, w in zip(out, way)) / sum(w * w for w in way) for way in sides]

    body.faces[0].evaluator = NS(
        getParameterAtPoint=at,
        isParameterOnFace=lambda place: all(-1e-9 <= share <= 1 + 1e-9 for share in place),
        getPointAtParameter=lambda place: (True, pt(*(f + place[0] * u + place[1] * v
                                                      for f, u, v in zip(first, *sides)))))
    return body


def upright(x0, x1, name="", y=0):
    return measured(sheet(name, (x0, y, 0), (x1, y, 0), (x1, y, 1), (x0, y, 1)))


def trimmed_wall(tool, *walls, before=(), kept=(0, 3)):
    """A wall 4 cm long along x that is cut at x = 3 cm; its short end is removed."""
    cells = [NS(cellBody=upright(0, 3), isSelected=kept != (0, 3)),
             NS(cellBody=upright(3, 4), isSelected=kept == (0, 3))]
    made = upright(*kept, name="Wall")
    return after_walls("TrimFeature", [upright(0, 4, "Wall"), *walls], [made, *walls], [made], before=before,
                       bRepCells=cells, trimTool=tool)


def bent(y0, y1):
    """A surface body of two faces, one of them upright at x = 3 cm."""
    body = measured(sheet("Tool", (3, y0, 0), (3, y1, 0), (3, y1, 1), (3, y0, 1)))
    body.faces.append(measured(sheet("", (3, y1, 0), (5, y1, 0), (5, y1, 1), (3, y1, 1))).faces[0])
    return body


def test_a_trim_by_a_surface_body(points):
    tool = bent(-1, 1)
    model, entry = trimmed_wall(tool, tool)
    assert entry["kind"] == "surface_trim", entry.get("reason")
    assert entry["tool"] == {"body": "Tool"}
    # Two points keep pieces, where a single one would keep a side.
    assert entry["keep"] == [[15, 0, 5], [15, 0, 5]]
    assert "plane" not in entry and "_surface" not in entry
    validate(model)


def test_a_trim_past_the_end_of_a_surface_body_is_refused(points):
    tool = bent(.5, 1)
    _, entry = trimmed_wall(tool, tool)
    assert entry["kind"] == "unsupported" and "past the end of its tool" in entry["reason"]


def test_a_trim_by_a_solid_body_is_refused(points):
    tool = bent(-1, 1)
    tool.isSolid = True
    _, entry = trimmed_wall(tool)
    assert entry["kind"] == "unsupported" and "takes a surface body only" in entry["reason"]


def test_a_trim_that_kept_the_other_piece_is_refused(points):
    tool = bent(-1, 1)
    cells = [NS(cellBody=upright(0, 2), isSelected=False), NS(cellBody=upright(2, 4), isSelected=True)]
    tool.faces[0] = measured(sheet("", (2, -1, 0), (2, 1, 0), (2, 1, 1), (2, -1, 1))).faces[0]
    # Both halves have the same area, so only a point in the kept one tells them apart.
    made = upright(2, 4, "Wall")
    _, entry = after_walls("TrimFeature", [upright(0, 4, "Wall"), tool], [made, tool], [made], bRepCells=cells,
                           trimTool=tool)
    assert entry["kind"] == "unsupported" and "which of them it keeps" in entry["reason"]


def drawn_circle(x, radius):
    """A sketch with one circle around (x, 0), which cuts the wall from above."""
    ring = [pt(x + radius * math.cos(math.radians(n)), radius * math.sin(math.radians(n))) for n in range(361)]
    ring[-1] = ring[0]
    circle = obj("SketchCircle", token="ring", isConstruction=False, radius=radius,
                 centerSketchPoint=fakes.sketch_point(x, 0, "ringc"),
                 geometry=fakes.curve3d("Circle3D", center=pt(x, 0), radius=radius, evaluator=NS(
                     getParameterExtents=lambda: (True, 0, 1), getStrokes=lambda low, high, near: (True, ring))),
                 worldGeometry=fakes.curve3d("Circle3D", center=pt(x, 0, 0), radius=radius))
    circle.parentSketch = fakes.fake_sketch("skring", circles=[circle])
    return circle


def test_a_trim_by_a_curve_along_the_normal_of_its_sketch(points):
    # It crosses the plane of the wall at x = 3 and 5 cm, and the wall ends at 4 cm.
    circle = drawn_circle(4, 1)
    model, entry = trimmed_wall(circle, before=[circle.parentSketch])
    assert entry["kind"] == "surface_trim", entry.get("reason")
    assert entry["curves"]["curves"] == ["c1"]
    assert entry["keep"] == [[15, 0, 5], [15, 0, 5]]
    validate(model)


@pytest.mark.parametrize("circle, reason", [
    (drawn_circle(3, 1), "isn't where its curves cut"),
    (drawn_circle(2, 1), "would also cut where Fusion didn't"),
])
def test_a_trim_by_a_curve_that_cuts_elsewhere_too_is_refused(points, circle, reason):
    _, entry = trimmed_wall(circle, before=[circle.parentSketch])
    assert entry["kind"] == "unsupported" and reason in entry["reason"]


def punched(radius=1.0, removed=0, made_area=None):
    """A flat 4 x 3 cm patch with a circle around (2, 1.5) that trims it."""
    sketch, lines = line_sketch((0, 0), (4, 0), (4, 3), (0, 3), (0, 0))
    base = sheet("Patch", *SQUARE)
    patch_part = Part()
    patch = step("PatchFeature", patch_part, 1, [base], boundaryCurve=lines, interiorRailsAndPoints=None)
    patch.operation = 3
    circle = obj("SketchCircle", token="hole", isConstruction=False, radius=1.0,
                 centerSketchPoint=fakes.sketch_point(2, 1.5, "holec"),
                 worldGeometry=fakes.curve3d("Circle3D", center=pt(2, 1.5, 0), radius=1.0))
    tool_sketch = fakes.fake_sketch("sk2", circles=[circle])
    circle.parentSketch = tool_sketch
    disk = sheet("", (1, .5, 0), (3, .5, 0), (3, 2.5, 0), (1, 2.5, 0), area=math.pi * radius ** 2)
    rest = sheet("", *SQUARE, area=12 - disk.area)
    cells = [NS(cellBody=body, isSelected=index == removed) for index, body in enumerate((disk, rest))]
    made = sheet("Patch", *SQUARE, area=made_area or cells[1 - removed].cellBody.area)
    patch_part.stages = [[], [], [base], [base], [made]]
    trim = step("TrimFeature", patch_part, 3, [made], bRepCells=cells, trimTool=circle)
    model = run(patch_part, sketch, patch, tool_sketch, trim)
    return model, model["timeline"][-1]


@pytest.mark.parametrize("removed", [0, 1])
def test_a_flat_patch_trimmed_by_a_circle(removed):
    model, entry = punched(removed=removed)
    assert entry["kind"] == "surface_trim", entry.get("reason")
    assert entry["curves"] == {"sketch": "t3", "curves": ["c1"]}
    assert "plane" not in entry and len(entry["keep"]) == 1
    validate(model)


def test_a_circle_trim_that_is_not_proven_is_refused():
    assert "inside and the outside" in punched(radius=1.2)[1]["reason"]
    assert "area it leaves" in punched(made_area=9.0)[1]["reason"]


def test_the_round_end_of_a_cylinder_is_extended():
    # A quarter of a cylinder, radius 2 cm: angle x radius x distance.
    from extract.common import Context
    from extract.surfaces import extract_extend
    turn = math.pi / 2
    side = segment((2, 0, 0), (2, 0, 1)), segment((0, 2, 0), (0, 2, 1))
    top = obj("BRepEdge", geometry=fakes.curve3d("Arc3D", center=pt(0, 0, 1), normal=pt(0, 0, 1), radius=2.0),
              startVertex=NS(geometry=pt(2, 0, 1)), endVertex=NS(geometry=pt(0, 2, 1)),
              pointOnEdge=pt(math.sqrt(2), math.sqrt(2), 1), length=2 * turn)
    face = obj("BRepFace", geometry=obj("Cylinder", axis=pt(0, 0, 1), radius=2.0), edges=[top, *side])
    top.faces, top.body = [face], obj("BRepBody", name="Pipe", isSolid=False, area=2 * turn)
    feature = obj("ExtendFeature", edges=[top], distance=param(.5), extendType=0, extendAlignment=1)
    entry = extract_extend(feature, "t1", "Extend1", False, Context())
    assert entry["_surface"]["area"] == pytest.approx(2 * turn + turn * 2 * .5)
    face.geometry = obj("Cone", axis=pt(0, 0, 1))
    with pytest.raises(Exception, match="round ends of cylinders"):
        extract_extend(feature, "t1", "Extend1", False, Context())


@pytest.mark.parametrize("seam", [0, 90, 225])
def test_a_round_edge_is_picked_away_from_its_seam(seam):
    # SolidCraft takes a pick near the seam of a tube for the seam, which is not on its boundary.
    from extract.surfaces import _pick
    def on(degrees):
        return pt(2 * math.cos(math.radians(degrees)), 2 * math.sin(math.radians(degrees)), 1)
    points = [on(seam + degrees) for degrees in range(361)]
    evaluator = NS(getParameterExtents=lambda: (True, 0.0, 1.0), getStrokes=lambda *_: (True, points))
    round_edge = obj("BRepEdge", geometry=fakes.curve3d("Circle3D", evaluator=evaluator),
                     startVertex=NS(geometry=on(seam)), endVertex=NS(geometry=on(seam)), pointOnEdge=on(seam))
    x, y, z = _pick(round_edge)
    assert (math.hypot(x, y), z) == pytest.approx((20, 10))
    apart = (math.degrees(math.atan2(y, x)) - seam) % 360
    assert min(apart, 360 - apart) == pytest.approx(150)
    # An open edge is picked where Fusion says.
    assert _pick(segment((0, 0, 0), (4, 0, 0))) == [20, 0, 0]


def test_the_length_and_the_turned_area_of_an_arc_are_exact():
    from extract.surfaces import _along
    # A half circle of radius 5 around (20, 0), above the axis y = -10.
    arc = {"id": "a1", "center": [20, 0], "start": [25, 0], "end": [15, 0], "radius_mm": 5, "sweep_deg": 180}
    entry = {"lines": [], "arcs": [arc], "circles": []}
    assert _along(entry, "a1", None)[1] == pytest.approx(5 * math.pi)
    # The centroid of a half circle lies 2r/pi above its center.
    assert _along(entry, "a1", None, lambda x, y: y + 10)[1] == pytest.approx(5 * math.pi * (10 + 10 / math.pi))


def longer(edge=1, area=None, align=1, how=0, slant=0.0, distance=.5, strips=0):
    """A wall extended at one of its edges: 1 is the upright one at x = 4 cm."""
    base = sheet("Wall", (0, 0, 0), (4, 0, 0), (4, 0, 1), (0, 0, 1))
    if slant:
        now = sheet("Wall", (0, 0, 0), (4, 0, 0), (4, 0, 1), (0, 0, 1 - slant), area=4.0)
        base.edges, base.faces = now.edges, now.faces
        for each in base.edges:
            each.body = base
    made = sheet("Wall", (0, 0, 0), (4, 0, 0), (4, 0, 1), (0, 0, 1), area=area or 4.0 + distance)
    made.faces = made.faces * (1 + strips)
    return after_walls("ExtendFeature", [base], [made], [made], edges=[base.edges[edge]], distance=param(distance),
                       extendType=how, extendAlignment=align)


@pytest.mark.parametrize("align", [0, 1])
def test_an_extended_edge_of_a_flat_surface(align):
    model, entry = longer(align=align)
    assert entry["kind"] == "surface_extend", entry.get("reason")
    assert (entry["body"], entry["edges"], entry["distance_mm"]) == ("Wall", [[40, 0, 5]], 5)
    assert entry["neighbours"] is bool(align)
    validate(model)


def test_an_aligned_extension_follows_slanted_edges_and_a_free_one_is_refused():
    # The top edge rises by 0.4 over 4 cm, so 0.5 cm further the edge is 0.05 cm longer.
    aligned = 4.0 + .5 * (1 + 1.05) / 2
    assert longer(slant=.4, area=aligned)[1]["kind"] == "surface_extend"
    assert "area it leaves" in longer(slant=.4, area=4.5)[1]["reason"]
    assert "free of slanted ones" in longer(slant=.4, area=4.5, align=0)[1]["reason"]


@pytest.mark.parametrize("options, reason", [
    ({"area": 4.4}, "area it leaves"),
    ({"how": 1, "strips": 2}, "changes the number of faces by 2"),
    ({"how": 1, "slant": .4, "area": 4.5}, "tangent extension beside slanted edges"),
    ({"how": 2}, "perpendicular"),
    ({"distance": -.5, "area": 4.5}, "must be positive"),
])
def test_an_extension_that_is_not_proven_is_refused(options, reason):
    _, entry = longer(**options)
    assert entry["kind"] == "unsupported"
    assert reason in entry["reason"]


@pytest.mark.parametrize("strips", [0, 1])
def test_a_tangent_extension_is_a_strip_or_a_longer_face(strips):
    model, entry = longer(how=1, strips=strips)
    assert entry["kind"] == "surface_extend", entry.get("reason")
    assert entry.get("mode") == ("tangent" if strips else None)
    validate(model)


def longer_corner(top=1.5, align=1):
    """The right and the top edge of a wall, which meet, each moved out by 0.5 cm."""
    base = sheet("Wall", (0, 0, 0), (4, 0, 0), (4, 0, 1), (0, 0, 1))
    made = sheet("Wall", (0, 0, 0), (4.5, 0, 0), (4.5, 0, top), (0, 0, 1.5), area=6.75)
    return after_walls("ExtendFeature", [base], [made], [made], edges=base.edges[1:3], distance=param(.5),
                       extendType=0, extendAlignment=align)


def test_extended_edges_that_meet_keep_their_corner():
    model, entry = longer_corner()
    assert entry["kind"] == "surface_extend", entry.get("reason")
    assert entry["edges"] == [[40, 0, 5], [20, 0, 10]] and entry["neighbours"] is True
    validate(model)
    assert "where its moved edges cross" in longer_corner(top=1.4)[1]["reason"]
    assert "how the corner is filled" in longer_corner(align=0)[1]["reason"]


def test_a_step_on_a_body_nobody_named_is_refused():
    lone = sheet("Lone", (0, 0, 0), (4, 0, 0), (4, 0, 1), (0, 0, 1))
    other = sheet("Other", (4, 0, 0), (4, 4, 0), (4, 4, 1), (4, 0, 1))
    part = Part([lone, other], [lone])
    feature = step("StitchFeature", part, 0, [lone], stitchSurfaces=[lone, other])
    feature.tolerance, feature.operation = param(.01), 3
    lone.area = 8.0
    entry = run(part, feature)["timeline"][0]
    assert entry["kind"] == "unsupported"
    assert "no earlier step of this part makes" in entry["reason"]


# ---- coil

def test_a_coil_without_settings_says_why():
    model = run(Part([], []), obj("CoilFeature"))
    assert any("gives none of a coil's settings" in note for note in model["warnings"])


def test_surface_bodies_are_listed_apart_from_the_solids():
    model, _ = wall()
    assert model["bodies"] == []
    assert model["surface_bodies"] == [
        {"name": "Wall", "visible": True, "area_mm2": 400.0, "bounds_mm": [[0, 0, 0], [40, 0, 10]]}]
    validate(model)


def test_a_hidden_surface_is_listed_as_hidden_and_loose_curves_are_not_surfaces():
    from extract.bodies import extract_surface_bodies
    from extract.common import Context
    hidden = sheet("Old", (0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), isLightBulbOn=False)
    wire = obj("BRepBody", name="Wire", isSolid=False, faces=[])
    solid = obj("BRepBody", name="Block", isSolid=True, faces=[NS()])
    design = NS(allComponents=[NS(name="Part", bRepBodies=[hidden, wire, solid])])
    rows = extract_surface_bodies(design, Context())
    assert [(row["name"], row["visible"], row["area_mm2"]) for row in rows] == [("Old", False, 100.0)]


def test_a_part_of_surfaces_alone_has_a_finished_shape_to_fall_back_on(monkeypatch):
    from extract import features
    from extract.model import attach_stored
    stored = {"id": "stored", "name": "Part", "kind": "base_step", "suppressed": False,
              "step_bodies": [{"name": "Wall", "step_text": ""}]}
    monkeypatch.setattr(features, "extract_base", lambda *_: stored)
    component = NS(name="Part", parentDesign=NS(), bRepBodies=[sheet("Wall", (0, 0, 0), (1, 0, 0), (1, 1, 0))])
    part = {"timeline": [{"kind": "surface_extrude"}], "warnings": []}
    attach_stored(part, component)
    assert part["stored"] == stored
