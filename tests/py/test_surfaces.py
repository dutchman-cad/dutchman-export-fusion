"""Surface steps: extrudes and revolves of open curves, Patch, Stitch, Trim, Extend, and Offset."""

import json
import math
import os
import re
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
    """A component whose bodies are the ones that stand at the timeline position slider."""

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


# ---- thin extrude: a wall along the curves

LOCATIONS = {"center": 0, "one": 1, "two": 2}
CORNER = [(0, 0), (4, 0), (4, 3)]  # turns left, so its inside is above the first line
CORNER_WALLS = {
    "inside": [[(0, 0), (4, 0), (4, 3), (3.8, 3), (3.8, 0.2), (0, 0.2)]],
    "outside": [[(0, 0), (4, 0), (4, 3), (4.2, 3), (4.2, -0.2), (0, -0.2)]],
    "center": [[(0, -0.1), (4.1, -0.1), (4.1, 3), (3.9, 3), (3.9, 0.1), (0, 0.1)]]}


def ring(out, into):
    """The outlines of a wall around a rectangle of 4 x 3, so far out of it and into it."""
    return [[(-by, -by), (4 + by, -by), (4 + by, 3 + by), (-by, 3 + by)] for by in (out, -into)]


RING_WALLS = {"inside": ring(0, 0.2), "outside": ring(0.2, 0), "center": ring(0.1, 0.1)}


@pytest.fixture
def locations(monkeypatch):
    fusion = types.ModuleType("adsk.fusion")
    fusion.ThinExtrudeWallLocation = NS(Center=0, Side1=1, Side2=2)
    adsk = types.ModuleType("adsk")
    adsk.fusion = fusion
    monkeypatch.setitem(sys.modules, "adsk", adsk)
    monkeypatch.setitem(sys.modules, "adsk.fusion", fusion)


def side_faces(part, outlines, low=0.0, high=1.0):
    """The flat side faces over closed outlines, on a body of `part`."""
    faces = []
    for outline in outlines:
        for (ax, ay), (bx, by) in zip(outline, outline[1:] + outline[:1]):
            size = math.dist((ax, ay), (bx, by))
            faces.append(obj(
                "BRepFace", geometry=obj("Plane", origin=pt(ax, ay, low), normal=pt((by - ay) / size, (ax - bx) / size)),
                pointOnFace=pt((ax + bx) / 2, (ay + by) / 2, (low + high) / 2), edges=[],
                vertices=[NS(geometry=pt(*spot, z)) for spot in ((ax, ay), (bx, by)) for z in (low, high)],
                body=NS(parentComponent=part)))
    return faces


def thin(outlines, points=CORNER, closed=False, side="one", faces=None, **change):
    """A thin extrude of 1 cm with a wall of 0.2 cm. Its finished side faces stand over `outlines`."""
    if closed:
        sketch = fakes.box_sketch()
        profile = fakes.profile_for(sketch)
    else:
        sketch, lines = line_sketch(*points)
        profile = path(*lines)
    made = fakes.fake_body("Wall", 1.4, 20.0, (2, 1, 0.5))
    part = Part([], [], [made])
    attrs = dict(profile=profile, operation=3, hasTwoExtents=False, isThinExtrude=True,
                 thinExtrudeWallThicknessOne=param(0.2), thinExtrudeWallLocationOne=LOCATIONS[side],
                 extentDefinition=obj("DistanceExtentDefinition", distance=param(1.0)), taperAngle=param(0.0))
    attrs.update(change)
    feature = step("ExtrudeFeature", part, 1, [made], **attrs)
    feature.inputs = ()
    feature.sideFaces = side_faces(part, outlines) if faces is None else faces(part)
    model = run(part, sketch, feature)
    return model, model["timeline"][-1]


@pytest.mark.parametrize("wall", ["inside", "outside"])
@pytest.mark.parametrize("side", ["one", "two"])
@pytest.mark.parametrize("closed", [False, True])
def test_the_faces_show_the_side_of_a_thin_wall(locations, closed, side, wall):
    # Whatever Fusion calls the side, the faces decide.
    model, entry = thin((RING_WALLS if closed else CORNER_WALLS)[wall], closed=closed, side=side)
    assert entry["kind"] == "extrude", entry.get("reason")
    assert entry["thin"] == {"thickness_mm": 2, "side": wall}
    assert "_thin_wall" not in entry
    if closed:
        assert entry["profiles"] == [{"loops": [{"outer": True, "curves": ["l1", "l2", "l3", "l4"]}]}]
        assert "curves" not in entry
    else:
        assert entry["curves"] == ["l1", "l2"] and "profiles" not in entry
    validate(model)


@pytest.mark.parametrize("points, outlines, wall", [
    (CORNER[::-1], CORNER_WALLS["inside"], "inside"),  # the bend counts, not the way it was drawn
    ([(0, 0), (4, 0)], [[(0, 0), (4, 0), (4, 0.2), (0, 0.2)]], "inside"),
    ([(4, 0), (0, 0)], [[(0, 0), (4, 0), (4, 0.2), (0, 0.2)]], "outside"),  # a straight line: its left as drawn
])
def test_the_inside_of_an_open_line(locations, points, outlines, wall):
    _model, entry = thin(outlines, points)
    assert entry["kind"] == "extrude", entry.get("reason")
    assert entry["thin"]["side"] == wall


def with_caps(part):
    """What Fusion lists as the side faces of a wall along open curves: its bottom and its top as well."""
    faces = side_faces(part, CORNER_WALLS["inside"])
    for z in (0.0, 1.0):
        faces.append(obj("BRepFace", geometry=obj("Plane", origin=pt(0, 0, z), normal=pt(0, 0, 1 if z else -1)),
                         pointOnFace=pt(2, 0.1, z), edges=[], body=NS(parentComponent=part),
                         vertices=[NS(geometry=pt(*spot, z)) for spot in CORNER_WALLS["inside"][0]]))
    return faces


def test_the_bottom_and_top_of_an_open_wall_do_not_count_as_side_faces(locations):
    _model, entry = thin([], faces=with_caps)
    assert entry["kind"] == "extrude", entry.get("reason")
    assert entry["thin"]["side"] == "inside"


def test_centered_thin_walls(locations):
    _model, entry = thin(CORNER_WALLS["center"], side="center")
    assert entry["kind"] == "extrude", entry.get("reason")
    assert (entry["curves"], entry["thin"]) == (["l1", "l2"], {"thickness_mm": 2, "side": "center"})
    # Around a region the middle needs no proof, so the faces aren't even read.
    _model, entry = thin([], closed=True, side="center")
    assert entry["kind"] == "extrude", entry.get("reason")
    assert entry["thin"] == {"thickness_mm": 2, "side": "center"}


def rounded_corner(part):
    """The wall outside of the corner, with a round where SolidCraft's has a tip."""
    faces = side_faces(part, CORNER_WALLS["outside"])
    faces.append(obj("BRepFace", geometry=obj("Cylinder", origin=pt(4, 0), axis=pt(0, 0, 1), radius=0.2),
                     pointOnFace=pt(4.14, -0.14, 0.5), edges=[], vertices=[], body=NS(parentComponent=part)))
    return faces


@pytest.mark.parametrize("change, why", [
    (dict(outlines=CORNER_WALLS["center"]), "0 of 6 fit a wall inside its curves; 0 of 6 fit a wall outside its curves"),
    (dict(outlines=RING_WALLS["center"], closed=True), "0 of 8 fit a wall inside"),
    (dict(outlines=CORNER_WALLS["inside"], side="center"), "fit a wall in the middle of its curves"),
    (dict(outlines=[], faces=rounded_corner), "6 of 7 fit a wall outside"),
    (dict(outlines=[], faces=lambda part: side_faces(part, CORNER_WALLS["inside"])[:4]), "but not every curve has its faces"),
    (dict(outlines=[]), "side faces that it left can't be read"),
    (dict(outlines=CORNER_WALLS["inside"], taperAngle=param(0.1)), "with a taper"),
])
def test_a_thin_wall_that_its_faces_do_not_show_is_refused(locations, change, why):
    _model, entry = thin(**change)
    assert entry["kind"] == "unsupported"
    assert why in entry["reason"]


@pytest.mark.parametrize("above, below, kept", [
    ("inside", "inside", True), ("inside", "outside", False), ("inside", None, False)])
def test_two_extents_need_one_wall_that_the_faces_show_on_both_sides(locations, above, below, kept):
    def faces(part):
        return side_faces(part, CORNER_WALLS[above]) + (side_faces(part, CORNER_WALLS[below], -0.5, 0.0) if below else [])
    ends = [obj("DistanceExtentDefinition", distance=param(size)) for size in (1.0, 0.5)]
    _model, entry = thin([], faces=faces, hasTwoExtents=True, extentOne=ends[0], extentTwo=ends[1],
                         thinExtrudeWallThicknessTwo=param(0.2), thinExtrudeWallLocationTwo=2)
    if kept:
        assert entry["kind"] == "extrude", entry.get("reason")
        assert entry["thin"]["side"] == "inside"
        assert entry["extent"] == {"type": "two_sides", "distance_mm": 10, "distance2_mm": 5}
    else:
        assert entry["kind"] == "unsupported"
        assert ("both extents" if below is None else "don't show where its wall is") in entry["reason"]


def drawn_row(lines=(), circles=()):
    return dict(plane=dict(origin=[0, 0, 0], x_dir=[1, 0, 0], y_dir=[0, 1, 0]), arcs=[],
                lines=[dict(id=f"l{n}", start=list(a), end=list(b)) for n, (a, b) in enumerate(lines, 1)],
                circles=[dict(id=f"c{n}", center=list(c), radius_mm=r) for n, (c, r) in enumerate(circles, 1)])


def settled(row, refs, operation, faces, part, ctx=None):
    from extract import thin_walls
    wall = {"thickness_mm": 2.0, "side": "side_one"}
    proof = thin_walls.before(wall, row, refs, [], [None] * len(refs), False)
    entry = {"name": "Wall1", "operation": operation, "thin": wall}
    thin_walls.settle(NS(sideFaces=faces, bodies=[], parentComponent=part), entry, proof, ctx)
    return entry["thin"]["side"]


def test_a_cut_needs_one_face_that_is_off_its_curves():
    from extract.features import Unsupported
    part, row = Part([]), drawn_row([((0, 0), (40, 0)), ((40, 0), (40, 30))])
    on_the_line, _corner, _end, _other, off_the_line, _start = side_faces(part, CORNER_WALLS["inside"])
    assert settled(row, ["l1", "l2"], "cut", [on_the_line, off_the_line], part) == "inside"
    with pytest.raises(Unsupported, match="not every curve has its faces"):
        settled(row, ["l1", "l2"], "cut", [on_the_line], part)


def test_a_trial_takes_the_only_side_that_all_faces_left_fit():
    from extract.common import Context
    from extract.features import Unsupported
    part, ctx = Part([]), Context()
    row = drawn_row([((0, 0), (40, 0)), ((60, 0), (60, 30))])
    faces = [face for face in side_faces(part, CORNER_WALLS["inside"]) if abs(face.pointOnFace.y - 0.2) < 1e-6]
    assert faces
    with pytest.raises(Unsupported, match="not every curve has its faces"):
        settled(row, ["l1", "l2"], "join", faces, part, ctx)
    assert ctx.tried == ["Wall1"]
    ctx.trying = True
    assert settled(row, ["l1", "l2"], "join", faces, part, ctx) == "inside"
    with pytest.raises(Unsupported, match="can't be read"):
        settled(row, ["l1", "l2"], "join", [], part, ctx)


@pytest.mark.parametrize("radii, wall", [((2.0, 1.8), "inside"), ((2.0, 2.2), "outside")])
def test_a_thin_wall_around_a_circle(radii, wall):
    part = Part([])
    faces = [obj("BRepFace", geometry=obj("Cylinder", origin=pt(1, 1), axis=pt(0, 0, 1), radius=radius),
                 pointOnFace=pt(1 + radius, 1, 0.5), vertices=[], body=NS(parentComponent=part),
                 edges=[NS(pointOnEdge=pt(1 - radius, 1, z)) for z in (0, 1)]) for radius in radii]
    assert settled(drawn_row(circles=[((10, 10), 20)]), ["c1"], "new", faces, part) == wall


@pytest.mark.parametrize("lines, why", [
    ([((0, 0), (40, 0)), ((40, 0), (40, 30)), ((40, 0), (80, 0))], "more than two of its curves"),
    ([((0, 0), (40, 0)), ((40, 0.0005), (40, 30))], "nearly meet"),
    ([((0, 0), (40, 0)), ((40, 0), (80, 0.0001))], "bend so little"),
])
def test_open_curves_whose_wall_is_not_known(lines, why):
    from extract import thin_walls
    from extract.features import Unsupported
    refs = [f"l{n}" for n in range(1, len(lines) + 1)]
    with pytest.raises(Unsupported, match=why):
        thin_walls.before({"thickness_mm": 2.0, "side": "side_one"}, drawn_row(lines), refs, [], [None] * len(refs), False)


def test_a_corner_that_solidcraft_cuts_off():
    from extract import thin_walls
    from extract.features import Unsupported
    row = drawn_row([((0, 0), (40, 0)), ((40, 0), (0, 5))])
    proof = thin_walls.before({"thickness_mm": 2.0, "side": "side_one"}, row, ["l1", "l2"], [], [None, None], False)
    thin_walls._check_corners(proof["chains"], 2.0, 0.0)  # on the inner side there is no tip
    with pytest.raises(Unsupported, match="cuts off the tip"):
        thin_walls._check_corners(proof["chains"], 0.0, 2.0)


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


# ---- offset

@pytest.fixture
def adsk_points(monkeypatch):
    core = NS(Point3D=NS(create=pt), Point2D=NS(create=lambda x, y: NS(x=x, y=y)))
    monkeypatch.setitem(sys.modules, "adsk", NS(core=core))
    monkeypatch.setitem(sys.modules, "adsk.core", core)


def shaped(geometry, at, uv, normal, span, rims=((0, 0), (1, 0), (0, 1), (1, 1))):
    """A face with parameters: `at` gives the point of a parameter, `uv` the reverse. `span` is the
    range of both. `rims` are its edges, as (which parameter stays, at which end of its range)."""
    low, high = span
    face = obj("BRepFace", geometry=geometry, edges=[], evaluator=NS(
        getParameterAtPoint=lambda p: (True, NS(x=uv(p)[0], y=uv(p)[1])),
        isParameterOnFace=lambda q: all(a - 1e-9 <= v <= b + 1e-9 for a, v, b in zip(low, (q.x, q.y), high)),
        getPointAtParameter=lambda q: (True, pt(*at(q.x, q.y))),
        getNormalAtPoint=lambda p: (True, pt(*normal(p))),
        parametricRange=lambda: NS(minPoint=NS(x=low[0], y=low[1]), maxPoint=NS(x=high[0], y=high[1]))))
    face.pointOnFace = pt(*at(*((a + b) / 2 for a, b in zip(low, high))))
    face.area = 1.0
    face.centroid = face.pointOnFace
    for fixed, end in rims:
        def along(share, fixed=fixed, end=end):
            where = [a + share * (b - a) for a, b in zip(low, high)]
            where[fixed] = span[end][fixed]
            return pt(*at(*where))
        strokes = [along(i / 32) for i in range(33)]
        face.edges.append(obj("BRepEdge", faces=[face], pointOnEdge=strokes[16], evaluator=NS(
            getParameterExtents=lambda: (True, 0.0, 1.0),
            getStrokes=lambda _low, _high, _tolerance, strokes=strokes: (True, strokes)),
            geometry=NS(objectType="adsk::core::NurbsCurve3D", evaluator=NS(
                getParameterExtents=lambda: (True, 0.0, 1.0),
                getStrokes=lambda _low, _high, _tolerance, strokes=strokes: (True, strokes)))))
    return face


def flat_piece(origin, u, v, size, flip=1):
    """A rectangle from `origin` along the unit vectors `u` and `v`."""
    normal = [flip * n for n in (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])]

    def uv(p):
        away = [a - b for a, b in zip((p.x, p.y, p.z), origin)]
        return [sum(a * b for a, b in zip(away, way)) for way in (u, v)]
    return shaped(obj("Plane", origin=pt(*origin), normal=pt(*normal)),
                  lambda s, t: [o + s * a + t * b for o, a, b in zip(origin, u, v)], uv, lambda _p: normal,
                  ((0, 0), size))


def round_piece(radius, start, end, center=(0, 0), height=1.0, flip=1):
    """A wall about a line along z, from the angle `start` to `end`; a whole one has two rims only."""
    cx, cy = center

    def angle(p):
        return start + (math.atan2(p.y - cy, p.x - cx) - start) % (2 * math.pi)
    rims = ((1, 0), (1, 1)) if end - start > 6.28 else ((0, 0), (1, 0), (0, 1), (1, 1))
    return shaped(obj("Cylinder", origin=pt(cx, cy, 0), axis=pt(0, 0, 1), radius=radius),
                  lambda a, z: [cx + radius * math.cos(a), cy + radius * math.sin(a), z], lambda p: (angle(p), p.z),
                  lambda p: [flip * math.cos(angle(p)), flip * math.sin(angle(p)), 0],
                  ((start, 0), (end, height)), rims)


def body_of(name, faces, inside=None, component=None):
    body = fakes.fake_body(name, 12.0, 38.0, (2, 1.5, .5))
    body.objectType, body.entityToken = "adsk::fusion::BRepBody", name
    body.isSolid, body.area, body.faces, body.parentComponent = inside is not None, 1.0, faces, component
    body.edges, body.vertices = [edge for face in faces for edge in face.edges], []
    if inside is not None:
        body.pointContainment = lambda p: 0 if inside(p.x, p.y, p.z) else 2
    for face in faces:
        face.body = body
    return body


X, Y, Z = (1, 0, 0), (0, 1, 0), (0, 0, 1)


def block_top(level=1.0, size=(4, 3), flip=1):
    return flat_piece((0, 0, level), X, Y, size, flip)


def in_block(x, y, z):
    return 0 < x < 4 and 0 < y < 3 and 0 < z < 1


def in_can(x, y, z):
    return math.hypot(x, y) < 1 and 0 < z < 1


def offset(source, made, inside, distance=.5, picks=None, later=(), separate=False, **attrs):
    """A solid, from an extrude, whose faces `picks` are offset to the faces `made`. `later(part, solid,
    surface)` gives more steps, each with the bodies it leaves."""
    part = Part()
    solid = body_of("Block", source, inside, part)
    surface = body_of("Sheet", made, None, part)
    sketch = fakes.box_sketch()
    extrude = step("ExtrudeFeature", part, 1, [solid], profile=fakes.profile_for(sketch), operation=3,
                   hasTwoExtents=False, extentDefinition=obj("DistanceExtentDefinition", distance=param(1.0)),
                   taperAngle=param(0.0))
    extrude.inputs = ()
    picks = {"entities": source[:1] if picks is None else picks}
    feature = step("OffsetFeature", part, 2, [solid, surface], distance=param(distance), **{"operation": 3, **picks, **attrs})
    extra = [body_of("Other", surface.faces[1:], None, part)] if separate else []
    if separate:
        surface.faces = surface.faces[:1]
        feature.made = [solid, *extra, surface]
    more = later(part, solid, surface) if later else []
    part.stages = [[], [], [solid], [solid, *extra, surface], *(bodies for _, bodies in more)]
    return run(part, sketch, extrude, feature, *(entity for entity, _ in more))


def offset_row(*args, **kw):
    return next(row for row in offset(*args, **kw)["timeline"] if row["name"] == "Offset3")


@pytest.mark.parametrize("stated", [.5, -.5])
@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("flip", [1, -1])
def test_a_flat_face_is_offset_to_the_side_where_the_surface_is(adsk_points, side, stated, flip):
    # Neither the sign Fusion states nor the way the new surface looks says which side it is on.
    model = offset([block_top()], [block_top(1 + .5 * side, flip=flip)], in_block, stated)
    row = model["timeline"][-1]
    assert row == {"id": "t3", "name": "Offset3", "kind": "surface_offset", "suppressed": False, "body": "Block",
                   "body_name": "Sheet", "faces": [[20, 15, 10]], "distance_mm": 5 * side}
    validate(model)


@pytest.mark.parametrize("side", [1, -1])
def test_a_round_wall_is_offset_outward_and_inward(adsk_points, side):
    row = offset_row([round_piece(1.0, 0, 2 * math.pi)], [round_piece(1 + .25 * side, 0, 2 * math.pi)], in_can, .25)
    assert row["kind"] == "surface_offset", row.get("reason")
    assert (row["distance_mm"], row["faces"]) == (2.5 * side, [pytest.approx([-10, 0, 5])])


def test_a_normal_that_leads_into_the_solid_is_turned(adsk_points):
    row = offset_row([block_top(flip=-1)], [block_top(1.5)], in_block)
    assert (row["kind"], row["distance_mm"]) == ("surface_offset", 5)


def smooth_pair(shift=0.0):
    """A wall at y = 0 that runs on into a quarter of a round wall about (2, 1)."""
    wall = flat_piece((0, -shift, 0), X, Z, (2, 1))
    bend = round_piece(1 + shift, -math.pi / 2, 0, (2, 1))
    seam = next(edge for edge in wall.edges if abs(edge.pointOnEdge.x - 2) < 1e-9)
    bend.edges[0] = seam
    seam.faces = [wall, bend]
    return [wall, bend]


def in_smooth(x, y, z):
    return 0 < z < 1 and (0 < x <= 2 and 0 < y < 1 or x > 2 and y < 1 and math.hypot(x - 2, y - 1) < 1)


@pytest.mark.parametrize("both", [True, False])
def test_two_tangent_faces_are_one_offset(adsk_points, both):
    # Fusion may name the picked face only, and take the tangent one along.
    source = smooth_pair()
    row = offset_row(source, smooth_pair(.5), in_smooth, picks=source if both else source[:1])
    assert (row["kind"], row["distance_mm"]) == ("surface_offset", 5), row.get("reason")
    slant = 10 * math.sqrt(.5)
    assert row["faces"] == [pytest.approx([10, 0, 5]), pytest.approx([20 + slant, 10 - slant, 5])]


def test_a_tangent_face_that_stays_behind_is_not_written(adsk_points):
    row = offset_row(smooth_pair(), smooth_pair(.5)[:1], in_smooth)
    assert row["faces"] == [pytest.approx([10, 0, 5])], row.get("reason")


def test_a_copy_at_no_distance(adsk_points):
    row = offset_row([block_top()], [block_top()], in_block, 0.0)
    assert (row["kind"], row["distance_mm"]) == ("surface_offset", 0)


class Gone(Step):
    """An offset whose selection Fusion no longer gives."""

    def __getattribute__(self, name):
        if name == "entities":
            raise RuntimeError("2 : InternalValidationError : gone")
        return super().__getattribute__(name)


@pytest.mark.parametrize("picks, reason", [
    ([], "doesn't give the faces"),
    ([None], "is gone just before it"),
    ([obj("BRepEdge")], "it picks a BRepEdge, not a face"),
])
def test_a_pick_that_is_gone_is_refused(adsk_points, picks, reason):
    row = offset_row([block_top()], [block_top(1.5)], in_block, picks=picks)
    assert row["kind"] == "unsupported"
    assert reason in row["reason"]


def test_a_selection_that_fusion_refuses_is_named(adsk_points):
    from extract import surfaces
    from extract.features import Unsupported
    from extract.common import Context
    gone = Gone(objectType="adsk::fusion::OffsetFeature", distance=param(.5), operation=3, inputs=())
    with pytest.raises(Unsupported, match="doesn't give the faces.*InternalValidationError"):
        surfaces.extract_offset(gone, "t3", "Offset3", False, Context())


def test_a_surface_with_a_face_that_was_not_picked_is_refused(adsk_points):
    # One of two picked faces is gone, and Fusion shows what it made from its cache.
    made = [block_top(1.5), flat_piece((0, -.5, 0), X, Z, (4, 1))]
    row = offset_row([block_top()], made, in_block)
    assert "aren't the picked ones 5 mm away" in row["reason"]


@pytest.mark.parametrize("made, reason", [
    (block_top(1.4), "aren't the picked ones 5 mm away, on either side"),
    (block_top(1.5, (4, 2.9)), "aren't the picked ones|edges of its surface"),
    (block_top(1.5, (4.2, 3)), "edges of its surface aren't those of the picked faces"),
])
def test_a_surface_that_is_not_the_offset_is_refused(adsk_points, made, reason):
    row = offset_row([block_top()], [made], in_block)
    assert row["kind"] == "unsupported"
    assert re.search(reason, row["reason"]), row["reason"]


def test_picked_faces_that_meet_at_a_sharp_edge_are_refused(adsk_points):
    top, front = block_top(), flat_piece((0, 0, 0), X, Z, (4, 1))
    shared = next(edge for edge in top.edges if abs(edge.pointOnEdge.y) < 1e-9)
    front.edges = [edge for edge in front.edges if edge.pointOnEdge.z < 1 - 1e-9] + [shared]
    shared.faces = [top, front]
    made = [block_top(1.5), flat_piece((0, -.5, 0), X, Z, (4, 1))]
    row = offset_row([top, front], made, in_block, picks=[top, front])
    assert "meet at a sharp edge" in row["reason"]


@pytest.mark.parametrize("attrs, reason", [
    ({"operation": 4}, "isn't a new body of this component"),
    ({"distance": .0005}, "too small to tell the two sides"),
])
def test_an_offset_without_a_provable_side_or_place_is_refused(adsk_points, attrs, reason):
    assert reason in offset_row([block_top()], [block_top(1.5)], in_block, **attrs)["reason"]


def test_a_surface_as_the_source_is_refused(adsk_points):
    made = block_top()
    row = offset_row([made], [block_top(1.5)], None)
    assert row["kind"] == "unsupported"
    assert "Block is a surface body" in row["reason"]


@pytest.mark.parametrize("separate", [False, True])
def test_an_extrude_up_to_the_surface_ends_on_it_by_name(adsk_points, separate):
    def post(part, solid, surface):
        sketch = fakes.box_sketch("sk2", 1.0, 1.0)
        made = body_of("Post", [], in_block, part)
        extrude = step("ExtrudeFeature", part, 4, [made], profile=fakes.profile_for(sketch), operation=3,
                       hasTwoExtents=False, taperAngle=param(0.0),
                       extentDefinition=obj("ToEntityExtentDefinition", entity=surface.faces[0]))
        extrude.inputs = ()
        return [(sketch, [solid, surface]), (extrude, [solid, surface, made])]
    source, made = [block_top()], [block_top(1.5)]
    if separate:
        source.append(flat_piece((6, 0, 1), X, Y, (2, 2)))
        made.append(flat_piece((6, 0, 1.5), X, Y, (2, 2)))
    model = offset(source, made, lambda x, y, z: 0 < z < 1, picks=source, later=post, separate=separate)
    row = model["timeline"][-1]
    assert row["kind"] == "extrude", row.get("reason")
    assert row["extent"] == {"type": "to_entity", "point_mm": [20, 15, 15], "extend_to_face": True, "body": "Sheet"}
    validate(model)


def known(*names):
    from extract.common import Context
    ctx = Context()
    ctx.offset_surfaces, ctx.named_bodies = {"Sheet"}, {"Sheet", *names}
    return ctx


def test_an_extrude_with_an_offset_from_the_surface_goes_that_much_past_it(adsk_points):
    from extract.features import _end_on_offset
    part = Part([])
    surface = body_of("Sheet", [block_top(1.5)], None, part)
    part.stages = [[surface]]
    end = obj("ToEntityExtentDefinition", entity=surface.faces[0], offset=param(.2))
    profile = fakes.profile_for(fakes.box_sketch())
    plain = {"type": "distance", "distance_mm": 17, "direction": "positive"}
    feature = NS(parentComponent=part)
    assert _end_on_offset(end, plain, profile, 0.0, feature, known())["to_offset"] == pytest.approx(2)
    # A surface that no exported step names stays a distance.
    ctx = known()
    ctx.named_bodies = set()
    assert _end_on_offset(end, plain, profile, 0.0, feature, ctx) is plain


@pytest.mark.parametrize("level, side", [(1.5, 0), (-1.5, 1)])
def test_one_of_two_sides_ends_on_the_surface(adsk_points, level, side):
    def post(part, solid, surface):
        sketch = fakes.box_sketch("sk2", 1.0, 1.0)
        made = body_of("Post", [], in_block, part)
        ends = [obj("DistanceExtentDefinition", distance=param(.5))]
        ends.insert(side, obj("ToEntityExtentDefinition", entity=surface.faces[0]))
        extrude = step("ExtrudeFeature", part, 4, [made], profile=fakes.profile_for(sketch), operation=3,
                       hasTwoExtents=True, taperAngle=param(0.0), extentOne=ends[0], extentTwo=ends[1])
        extrude.inputs = ()
        return [(sketch, [solid, surface]), (extrude, [solid, surface, made])]
    source = block_top() if level > 0 else flat_piece((0, 0, 0), Y, X, (3, 4))
    made = block_top(level) if level > 0 else flat_piece((0, 0, level), Y, X, (3, 4))
    model = offset([source], [made], in_block, .5 if level > 0 else 1.5, later=post)
    row = model["timeline"][-1]
    assert row["kind"] == "extrude", row.get("reason")
    assert row["extent"] == {"type": "to_entity", "point_mm": [20, 15, 10 * level], "extend_to_face": True,
                             "body": "Sheet", "distance2_mm": 5}
    validate(model)


@pytest.mark.parametrize("extended, sheet_kind", [(True, "extended"), (False, "faces")])
def test_a_split_by_a_flat_face_of_the_surface_names_it(adsk_points, extended, sheet_kind):
    from extract.features import _split_flat_offset
    part = Part([])
    surface = body_of("Sheet", [block_top(.5)], None, part)
    part.stages = [[surface]]
    feature = NS(parentComponent=part, isSplittingToolExtended=extended)
    solid = NS(isSolid=True)
    assert _split_flat_offset(feature, surface.faces[0], [solid], known()) == (
        {"tool": {"body": "Sheet", "point": [20, 15, 5]}, "tool_sheet": sheet_kind}, "Sheet")
    surface.name = "Other"
    assert _split_flat_offset(feature, surface.faces[0], [solid], known()) is None


def trimmed_by(tool_face, x=3.0, pick_body=True):
    """A wall 4 cm long and 1 cm high, cut upright at `x` by the offset surface Sheet."""
    from extract import surfaces
    wall_body = sheet("Wall", (0, 0, 0), (4, 0, 0), (4, 0, 1), (0, 0, 1))
    part = Part([])
    tool = body_of("Sheet", [tool_face], None, part)
    part.stages = [[wall_body, tool]]
    cells = [NS(cellBody=sheet("", (a, 0, 0), (b, 0, 0), (b, 0, 1), (a, 0, 1)), isSelected=b == 4)
             for a, b in ((0, x), (x, 4))]
    feature = obj("TrimFeature", bRepCells=cells, trimTool=tool if pick_body else tool_face, parentComponent=part)
    return surfaces.extract_trim(feature, "t5", "Trim1", False, known("Wall"))


@pytest.mark.parametrize("pick_body", [True, False])
def test_a_trim_by_the_flat_surface_names_its_face(adsk_points, pick_body):
    row = trimmed_by(flat_piece((3, -1, 0), Y, Z, (2, 1)), pick_body=pick_body)
    assert row["tool"] == {"body": "Sheet", "point": pytest.approx([30, 0, 5])}
    assert "plane" not in row and row["keep"] == [[15, 0, 5]]


def test_a_trim_by_a_round_surface_cuts_with_the_body_as_it_is(adsk_points):
    from extract.features import Unsupported
    row = trimmed_by(round_piece(1.0, -math.pi / 2, math.pi / 2, (2, 0)))
    assert row["tool"] == {"body": "Sheet"}
    assert row["keep"] == [[15, 0, 5]] * 2
    # A surface that ends below the top of the wall doesn't show that Fusion cut with it as it is.
    with pytest.raises(Unsupported, match="cuts past the (end|edge) of its tool"):
        trimmed_by(round_piece(1.0, -math.pi / 2, math.pi / 2, (2, 0), height=.6))


# ---- coil

def test_a_coil_without_settings_says_why():
    model = run(Part([], []), obj("CoilFeature"))
    assert any('Fusion gives none of its settings: no taper angle, diameter, pitch, section, or position' in note for note in model["warnings"])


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


class PickedPath:
    objectType = "adsk::fusion::Path"

    def __init__(self, curves):
        self.entities = path(*curves)
        self.count = len(self.entities)

    def item(self, index):
        return self.entities[index]


@pytest.mark.parametrize("count, operation", [(1, 0), (2, 1)])
def test_open_paths_infer_centered_wall_and_groove(count, operation):
    sketch, lines = line_sketch((0, 0), (3, 4), (6, 8), (9, 12))
    selected = [lines[0], lines[2]][:count]
    made = fakes.fake_body("Wall", 1, 10, (1, 1, 1))
    part = Part([], [], [made])
    feature = step("ExtrudeFeature", part, 1, [made], profile=[PickedPath([line]) for line in selected],
                   isSolid=True, isThinExtrude=False, operation=operation, hasTwoExtents=False,
                   extentDefinition=None, thinExtrudeWallLocationOne=0, taperAngle=param(0))
    feature.inputs = ()
    outlines = []
    for n in range(count):
        a, b = ((0, 0), (3, 4)) if n == 0 else ((6, 8), (9, 12))
        outlines.append([(a[0] + .08, a[1] - .06), (b[0] + .08, b[1] - .06),
                         (b[0] - .08, b[1] + .06), (a[0] - .08, a[1] + .06)])
    feature.sideFaces = side_faces(part, outlines)
    feature.startFaces = [obj("BRepFace", geometry=obj("Plane", origin=pt(0, 0, 0), normal=pt(0, 0, 1)),
                             body=NS(parentComponent=part))]
    feature.endFaces = [obj("BRepFace", geometry=obj("Plane", origin=pt(0, 0, 1), normal=pt(0, 0, 1)),
                           body=NS(parentComponent=part))]
    entry = run(part, sketch, feature)["timeline"][-1]
    assert entry["kind"] == "extrude", entry.get("reason")
    assert entry["thin"]["thickness_mm"] == pytest.approx(2)
    assert entry["thin"]["side"] == "center"
    assert len(entry["curves"]) == count
    assert entry["extent"]["distance_mm"] == pytest.approx(10)


def test_inferred_wall_refuses_disagreeing_side_faces():
    from extract import thin_walls
    row = drawn_row([[(0, 0), (30, 40)]])
    proof = thin_walls.before({"thickness_mm": 1, "side": "center"}, row, ["l1"], [], [None], False)
    proof.update(infer=True, distance=False)
    part = NS()
    feature = NS(sideFaces=side_faces(part, [[(.08, -.06), (3.08, 3.94), (2.84, 4.12), (-.16, .12)]]),
                 parentComponent=part, bodies=[])
    with pytest.raises(Exception, match="two flat parallel side faces"):
        thin_walls.settle(feature, {"operation": "cut", "thin": {}}, proof)


@pytest.mark.parametrize("bad", [False, True])
def test_disconnected_offset_groups_follow_body_order(adsk_points, bad):
    from extract import surfaces
    from extract.common import Context
    from extract.features import Unsupported
    part = Part()
    a, b = block_top(), flat_piece((6, 0, 1), X, Y, (2, 2))
    source = body_of("Block", [a, b], lambda x, y, z: 0 < z < 1, part)
    part.stages = [[source]]
    first = body_of("Near", [block_top(1.5)], component=part)
    second = body_of("Far", [flat_piece((6, 0, 1.5), X, Y, (2, 2))], component=part)
    feature = NS(entities=[a, b], parentComponent=part, distance=param(.5), operation=3,
                 bodies=[source, second, first])
    row = surfaces.extract_offset(feature, "t3", "Offset3", False, Context())
    if bad:
        second.faces = first.faces
        with pytest.raises(Unsupported, match="it leaves 2 new bodies, and only one can be followed"):
            surfaces.settle(feature, row, Context())
        return
    ctx = Context()
    surfaces.settle(feature, row, ctx)
    assert row["body_name"] == "Far"
    assert row["faces"] == [[70, 10, 10]]
    assert row["_more_steps"][0]["body_name"] == "Near"
    assert row["_more_steps"][0]["id"] == "t3_offset2"
    from extract import features
    assert {"Far", "Near"} <= features.named_bodies([row, *row["_more_steps"]])


def test_sharp_offset_is_available_only_in_a_trial(adsk_points):
    from extract import surfaces
    from extract.common import Context
    row = dict(id="t3", name="Offset3", kind="surface_offset", body="Block", body_name=None)
    top, front = block_top(), flat_piece((0, 0, 0), X, Z, (4, 1))
    source = body_of("Block", [top, front], in_block)
    body = body_of("Sheet", [block_top(1.5), flat_piece((0, -.5, 0), X, Z, (4, 1))])
    check = dict(distance=.5, rows=[dict(surfaces._face_before(face, source), picked=True, sharp=[1 - i])
                                    for i, face in enumerate([top, front])])
    ctx = Context()
    ctx.trying = True
    surfaces._settle_offset(NS(bodies=[body]), row, check, ctx)
    assert ctx.tried == ["Offset3"]
    assert row["body_name"] == "Sheet"
