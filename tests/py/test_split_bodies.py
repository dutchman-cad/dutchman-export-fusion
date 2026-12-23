"""The bodies a split works on, which Fusion gives only just before the step."""

import math
import sys

import pytest

import fakes
from extract import extract_design
from extract.features import _edge_reach
from fakes import NS, obj, pt
from test_extract import box_design, validate


class Split(NS):
    """A split whose bodies are read as in Fusion: the split ones before it, the pieces after it."""
    objectType, entityToken = "adsk::fusion::SplitBodyFeature", "split"

    @property
    def splitBodies(self):
        if self.design.timeline.markerPosition != 2:
            raise RuntimeError("3 : Didn't roll editing feature back.")
        return self.before

    @property
    def bodies(self):
        return self.after if self.design.timeline.markerPosition > 2 else []


def split_model(*names):
    plane = obj("ConstructionPlane", geometry=obj("Plane", origin=pt(2, 0, 0), normal=pt(1, 0, 0)))
    pieces = []
    for name in ("Body1", "Body2"):
        piece = fakes.fake_body(name, 6.0, 25.0, (1, 1.5, .5))
        piece.boundingBox = NS(minPoint=pt(0, 0, 0), maxPoint=pt(2, 3, 1))
        pieces.append(piece)
    step = Split(splittingTool=plane, before=[NS(name=name) for name in names], after=pieces)
    design, _ = box_design([fakes.timeline_object(step, "Split1")])
    step.design = design
    return extract_design(fakes.fake_app(), design)


def test_the_split_body_is_read_just_before_the_step():
    model = split_model("Body1")
    row = model["timeline"][-1]
    assert (row["kind"], row["body"]) == ("split", "Body1")
    assert [body["name"] for body in row["result_bodies"]] == ["Body1", "Body2"]
    validate(model)


# A 40 x 30 x 10 mm block split by a quarter arc of radius 8 mm, in cm as Fusion gives it.
# Fusion cuts along the arc's whole cylinder, so an arc in the middle leaves a disc and the rest.

def vertex(x, y, z):
    return NS(geometry=pt(x, y, z))


def line(a, b):
    return NS(geometry=obj("Line3D"), startVertex=vertex(*a), endVertex=vertex(*b))


def circle(x, y, z, r=.8):
    return NS(geometry=obj("Circle3D", center=pt(x, y, z), normal=pt(0, 0, 1), radius=r))


def quarter(z, r=.8):
    on = r * math.cos(math.pi / 4)
    return NS(geometry=obj("Arc3D", center=pt(0, 0, z), normal=pt(0, 0, 1), radius=r),
              startVertex=vertex(r, 0, z), endVertex=vertex(0, r, z), pointOnEdge=pt(on, on, z))


def flat(normal, edges, on):
    origin = edges[0].geometry.center if hasattr(edges[0].geometry, "center") else edges[0].startVertex.geometry
    return NS(geometry=obj("Plane", origin=origin, normal=pt(*normal)), edges=list(edges), pointOnFace=pt(*on))


def around(edges, on):
    return NS(geometry=obj("Cylinder", axis=pt(0, 0, 1)), edges=list(edges), pointOnFace=pt(*on))


def walls(*corners):
    """The upright faces along a path on the block's outline."""
    found = []
    for (ax, ay), (bx, by) in zip(corners, corners[1:]):
        edges = [line((ax, ay, 0), (bx, by, 0)), line((bx, by, 0), (bx, by, 1)),
                 line((bx, by, 1), (ax, ay, 1)), line((ax, ay, 1), (ax, ay, 0))]
        found.append(flat((by - ay, ax - bx, 0), edges, ((ax + bx) / 2, (ay + by) / 2, .5)))
    return found


def loop(z, *corners):
    return [line((*a, z), (*b, z)) for a, b in zip(corners, corners[1:])]


def piece(name, volume, faces):
    body = fakes.fake_body(name, volume, 25.0, (1, 1.5, .5))
    body.boundingBox = NS(minPoint=pt(0, 0, 0), maxPoint=pt(4, 3, 1))
    body.faces = faces
    return body


BLOCK = ((0, 0), (4, 0), (4, 3), (0, 3), (0, 0))
CYLINDER = math.pi * .8 ** 2


def disc_and_plate(disc_name="Body2", plate_name="Body1", plate_holes=True):
    """The pieces for an arc in the middle of the block, at (20, 15) mm."""
    disc = [flat((0, 0, 1), [circle(2, 1.5, 1)], (2, 1.5, 1)), flat((0, 0, -1), [circle(2, 1.5, 0)], (2, 1.5, 0)),
            around([circle(2, 1.5, 0), circle(2, 1.5, 1)], (2.8, 1.5, .5))]
    hole = (lambda z: [circle(2, 1.5, z)]) if plate_holes else (lambda z: [])
    plate = [around([circle(2, 1.5, 0), circle(2, 1.5, 1)], (2.8, 1.5, .5)),
             flat((0, 0, 1), loop(1, *BLOCK) + hole(1), (.5, .5, 1)),
             flat((0, 0, -1), loop(0, *BLOCK) + hole(0), (.5, .5, 0)), *walls(*BLOCK)]
    return [piece(plate_name, 12 - CYLINDER, plate), piece(disc_name, CYLINDER, disc)]


def corner_pieces():
    """The pieces for an arc about the corner of the block at the origin."""
    round_face = around([quarter(0), quarter(1)], (.8 * math.cos(math.pi / 4), .8 * math.sin(math.pi / 4), .5))
    corner = [flat((0, 0, z or -1), loop(z, (0, .8), (0, 0), (.8, 0)) + [quarter(z)], (.2, .2, z))
              for z in (0, 1)]
    corner += walls((0, .8), (0, 0), (.8, 0)) + [round_face]
    path = ((.8, 0), (4, 0), (4, 3), (0, 3), (0, .8))
    rest = [round_face] + [flat((0, 0, z or -1), loop(z, *path) + [quarter(z)], (3, 2, z)) for z in (0, 1)]
    rest += walls(*path)
    return [piece("Body1", 12 - CYLINDER / 4, rest), piece("Body2", CYLINDER / 4, corner)]


class ArcSplit(Split):
    @property
    def splitBodies(self):
        if self.design.timeline.markerPosition != 3:
            raise RuntimeError("3 : Didn't roll editing feature back.")
        return self.before

    @property
    def bodies(self):
        return self.after if self.design.timeline.markerPosition > 3 else []


def arc_model(pieces, center=(2, 1.5), construction=False, suppressed=False):
    """Sketch2 holds a quarter arc of radius 8 mm from angle 0 to 90 degrees; Split1 uses it."""
    cx, cy = center
    arc = obj("SketchArc", centerSketchPoint=fakes.sketch_point(cx, cy, "ac"),
              startSketchPoint=fakes.sketch_point(cx + .8, cy, "as"),
              endSketchPoint=fakes.sketch_point(cx, cy + .8, "ae"), radius=.8,
              isConstruction=construction, geometry=NS(normal=pt(0, 0, 1)))
    sketch = fakes.fake_sketch("sk2", arcs=[arc])
    arc.parentSketch = sketch
    before = piece("Body1", 12.0, [])
    step = ArcSplit(splittingTool=arc, before=[before], after=pieces)
    design, _ = box_design([fakes.timeline_object(sketch, "Sketch2"),
                            fakes.timeline_object(step, "Split1", suppressed)])
    step.design = design
    return extract_design(fakes.fake_app(), design)


def split_row(model):
    return next(row for row in model["timeline"] if row["name"] == "Split1")


def refusal(model):
    row = split_row(model)
    assert row["kind"] == "unsupported", row
    return row["reason"]


ON_ARC = 8 * math.cos(math.pi / 4)


def test_an_arc_in_the_middle_cuts_its_whole_cylinder():
    model = arc_model(disc_and_plate())
    row = split_row(model)
    assert (row["kind"], row["body"]) == ("split", "Body1"), row
    sketch = next(entry for entry in model["timeline"] if entry["name"] == "Sketch2")
    assert row["cylinder"]["sketch"] == sketch["id"]
    assert row["cylinder"]["curve"] == sketch["arcs"][0]["id"]
    assert row["cylinder"]["point"] == pytest.approx([20 + ON_ARC, 15 + ON_ARC, 0])
    assert row["cylinder"]["distance_mm"] == pytest.approx(22)
    # A point of the plate off the cylinder.
    assert row["keep_name_at"] == pytest.approx([5, 5, 10])
    assert [body["name"] for body in row["result_bodies"]] == ["Body1", "Body2"]
    assert "plane" not in row and "_cylinder" not in row
    validate(model)


def test_the_disc_can_be_the_piece_that_keeps_the_name():
    row = split_row(arc_model(disc_and_plate("Body1", "Body2")))
    assert row["keep_name_at"] == pytest.approx([20, 15, 10])


def test_an_arc_about_a_corner_of_the_block():
    row = split_row(arc_model(corner_pieces(), center=(0, 0)))
    assert row["kind"] == "split", row
    assert row["cylinder"]["point"] == pytest.approx([ON_ARC, ON_ARC, 0])
    assert row["keep_name_at"] == pytest.approx([30, 20, 0])


def test_a_piece_that_covers_the_axis_reaches_both_sides():
    # The plate without its holes, as if Fusion had not cut all the way round.
    reason = refusal(arc_model(disc_and_plate(plate_holes=False)))
    assert "Split1" in reason and "reaches both sides of the arc's cylinder" in reason


def test_a_cut_along_part_of_the_cylinder_only_is_refused():
    pieces = disc_and_plate()
    pieces[0].faces += walls((2, 1.5), (3, 1.5))
    assert "reaches both sides" in refusal(arc_model(pieces))


@pytest.mark.parametrize("change, reason", [
    (lambda p: p.append(piece("Body3", 1, [])), "it leaves 3 bodies"),
    (lambda p: setattr(p[0], "name", "Body7"), "don't have the names"),
    (lambda p: setattr(p[1], "name", "Body1"), "don't have the names"),
    (lambda p: setattr(p[0], "lumps", NS(count=2)), "in several lumps"),
    (lambda p: setattr(p[1].physicalProperties, "volume", 1.0), "and the body held 12000.0000 mm3"),
    (lambda p: setattr(p[1].faces[2], "geometry", obj("Cone")), "a face of type Cone"),
    (lambda p: setattr(p[1].faces[2].geometry, "axis", pt(1, 0, 0)), "crosses the cylinder's direction"),
    (lambda p: setattr(p[1].faces[0].edges[0], "geometry", obj("NurbsCurve3D")), "an edge of type NurbsCurve3D"),
    (lambda p: setattr(p[1].faces[0].edges[0].geometry, "normal", pt(1, 0, 0)), "tilted against the cylinder"),
])
def test_pieces_that_do_not_prove_the_cut_are_refused(change, reason):
    pieces = disc_and_plate()
    change(pieces)
    assert reason in refusal(arc_model(pieces))


@pytest.mark.parametrize("kw, reason", [
    (dict(construction=True), "the arc is construction geometry"),
    (dict(suppressed=True), "the timeline isn't there"),
])
def test_an_arc_split_that_cannot_be_checked(kw, reason):
    assert reason in refusal(arc_model(disc_and_plate(), **kw))


def test_a_partial_arc_edge_is_measured_over_its_own_angles():
    check = dict(center=[10.0, 0.0, 0.0], axis=[0.0, 0.0, 1.0], radius=8.0)
    # From (8, 0) to (0, 8) about the origin; the axis stands at (10, 0).
    near, far = _edge_reach(quarter(0), check, pytest.fail)
    assert near == pytest.approx(2)
    assert far == pytest.approx(math.hypot(10, 8))


def test_a_line_edge_is_measured_at_its_nearest_point():
    check = dict(center=[0.0, 0.0, 0.0], axis=[0.0, 0.0, 1.0], radius=8.0)
    assert _edge_reach(line((-1, .5, 0), (2, .5, 1)), check, pytest.fail) == pytest.approx((5, math.hypot(20, 5)))


# A 40 x 30 x 10 mm block, Body1, split by another body's face, by a whole body, or by a sketch line.
# Cutter is a body that a step before the split makes. Fusion gives lengths in cm.

OUTSIDE, ON = 2, 1


def round_face(body=None, kind="Cylinder"):
    return obj("BRepFace", geometry=obj(kind), pointOnFace=pt(1.2, .7, .4), body=body)


def cut_piece(name, volume, low=(0, 0, 0), high=(4, 3, 1), seen=OUTSIDE):
    """A piece whose first face point is the other piece's too, and whose second is its own."""
    body = fakes.fake_body(name, volume, 25.0, (1, 1.5, .5))
    body.boundingBox = NS(minPoint=pt(*low), maxPoint=pt(*high))
    shared, own = pt(2, 1, .5), pt(float(len(name)), volume, .25)
    body.faces = [NS(pointOnFace=shared), NS(pointOnFace=own)]
    body.pointContainment = lambda point: ON if point == (2, 1, .5) else seen
    return body


class ToolSplit(Split):
    @property
    def splitBodies(self):
        if self.design.timeline.markerPosition != self.at:
            raise RuntimeError("3 : Didn't roll editing feature back.")
        return self.before

    @property
    def bodies(self):
        return self.after if self.design.timeline.markerPosition > self.at else []


class Part(NS):
    """The component, whose bodies change at the split."""

    @property
    def bRepBodies(self):
        marker = self.design.timeline.markerPosition
        if marker > self.split.at:
            return self.later
        # Each body appears after its own step: Extrude1 is at 1.
        return [body for n, body in enumerate(self.earlier, 1) if marker > n]


@pytest.fixture(autouse=True)
def points(monkeypatch):
    core = NS(Point3D=NS(create=lambda x, y, z: (x, y, z)))
    monkeypatch.setitem(sys.modules, "adsk", NS(core=core))
    monkeypatch.setitem(sys.modules, "adsk.core", core)


def tool_body(solid=False, faces=None, name="Cutter"):
    body = fakes.fake_body(name, 0.0, 9.0, (1, 1, .5))
    body.objectType, body.isSolid = "adsk::fusion::BRepBody", solid
    body.faces = [round_face(body)] if faces is None else faces
    body.boundingBox = NS(minPoint=pt(0, 0, 0), maxPoint=pt(1, 1, 1))
    return body


def tool_model(tool, extended=False, before=None, after=None, consumed=False, suppressed=False, cutter=None,
               unnamed_cutter=False):
    """Extrude2 makes Cutter; Split1 splits Body1, or the bodies `before`, with `tool`."""
    cutter = cutter or (tool if getattr(tool, "name", None) else getattr(tool, "body", None)) or tool_body()
    before = before or [cut_piece("Body1", 12.0)]
    after = after or [cut_piece("Body1", 9.0), cut_piece("Body2", 3.0)]
    part = Part(earlier=[*before, cutter], later=[*after] + ([] if consumed else [cutter]))
    for body in (*before, cutter):
        body.parentComponent = part
    if hasattr(tool, "parentSketch"):
        tool.parentSketch.parentComponent = part
    def extrude(body):
        return obj("ExtrudeFeature", profile=fakes.profile_for(fakes.box_sketch()), operation=3, hasTwoExtents=False,
                   extentDefinition=obj("DistanceExtentDefinition", distance=fakes.param(.6)),
                   taperAngle=fakes.param(0.0), bodies=[body])

    # One step makes each body: Extrude1 the first, and one more each of the others.
    others = [fakes.timeline_object(extrude(body), f"Extrude{n}") for n, body in enumerate([*before[1:], cutter], 2)]
    if unnamed_cutter:
        others[-1].entity.operation = 0
    step = ToolSplit(splittingTool=tool, before=before, after=after, parentComponent=part,
                     isSplittingToolExtended=extended, at=2 + len(others))
    design, _ = box_design([*others, fakes.timeline_object(step, "Split1", suppressed)])
    design.timeline.item(1).entity.bodies = [before[0]]
    step.design = part.design = design
    part.split = step
    design.allComponents = [part]
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model


def rows_of(model, kind):
    return [row for row in model["timeline"] if row["kind"] == kind]


@pytest.mark.parametrize("extended, sheet", [(True, "extended"), (False, "faces")])
def test_a_split_by_a_cylinder_face(extended, sheet):
    cutter = tool_body(solid=True)
    model = tool_model(round_face(cutter), extended, cutter=cutter)
    row = split_row(model)
    assert (row["kind"], row["body"], row["tool_sheet"]) == ("split", "Body1", sheet), row
    assert row["tool"] == {"body": "Cutter", "point": [12, 7, 4]}
    # The first face point of Body1 lies on Body2 too.
    assert row["keep_name_at"] == pytest.approx([50, 90, 2.5])
    assert [body["name"] for body in row["result_bodies"]] == ["Body1", "Body2"]
    assert "plane" not in row and "_split" not in row


@pytest.mark.parametrize("extended, kind, sheet", [(False, "NurbsSurface", "body"), (False, "Cylinder", "body"),
                                                   (True, "Cylinder", "extended"), (True, "Plane", "extended")])
def test_a_split_by_a_surface_body(extended, kind, sheet):
    cutter = tool_body()
    cutter.faces = [round_face(cutter, kind)]
    row = split_row(tool_model(cutter, extended))
    assert (row["kind"], row["tool_sheet"]) == ("split", sheet), row
    assert row["tool"] == {"body": "Cutter", "point": [12, 7, 4]}


def test_a_tool_that_the_split_uses_up_is_removed():
    model = tool_model(tool_body(), consumed=True)
    assert split_row(model)["kind"] == "split"
    assert model["timeline"][-1]["name"] == "Split1_remove"
    assert rows_of(model, "remove")[0]["bodies"] == ["Cutter"]


def two_bodies():
    def lid(volume, high):
        return placed("Lid", volume, (0, 0, 2), high)

    before = [cut_piece("Body1", 12.0), cut_piece("Lid", 6.0, (0, 0, 2), (4, 3, 2.5))]
    after = [placed("Body1", 9.0, (0, 0, 0), (3, 3, 1)), lid(4.5, (3, 3, 2.5)),
             placed("Body3", 3.0, (3, 0, 0), (4, 3, 1)), placed("Body4", 1.5, (3, 0, 2), (4, 3, 2.5))]
    return dict(before=before, after=after)


@pytest.mark.parametrize("plane", [False, True])
def test_two_bodies_are_one_split_each(plane):
    cutter = tool_body()
    tool = obj("ConstructionPlane", geometry=obj("Plane", origin=pt(3, 0, 0), normal=pt(1, 0, 0))) if plane else cutter
    model = tool_model(tool, cutter=cutter, **two_bodies())
    rows = rows_of(model, "split")
    assert [(row["name"], row["body"]) for row in rows] == [("Split1_s1", "Body1"), ("Split1_s2", "Lid")], model
    assert [[body["name"] for body in row["result_bodies"]] for row in rows] == [["Body1", "Body3"], ["Lid", "Body4"]]
    assert all(("plane" in row) == plane and ("keep_name_at" in row) != plane for row in rows)


def test_boxes_tell_equal_pieces_apart():
    bodies = two_bodies()
    bodies["before"][1] = cut_piece("Lid", 12.0, (0, 0, 2), (4, 3, 3))
    bodies["after"][1] = cut_piece("Lid", 9.0, (0, 0, 2), (3, 3, 3))
    bodies["after"][3] = cut_piece("Body4", 3.0, (3, 0, 2), (4, 3, 3))
    rows = rows_of(tool_model(tool_body(), **bodies), "split")
    assert [body["name"] for body in rows[1]["result_bodies"]] == ["Lid", "Body4"]


def sketch_line(extended=True, **kw):
    sketch = NS(xDirection=pt(1, 0, 0), yDirection=pt(0, 1, 0))
    line = obj("SketchLine", worldGeometry=NS(startPoint=pt(3, 0, 0), endPoint=pt(3, 3, 0)), parentSketch=sketch)
    return tool_model(line, extended, **kw)


def test_an_extended_sketch_line_splits_along_its_plane():
    row = split_row(sketch_line())
    assert row["plane"] == {"origin": [30, 0, 0], "normal": [1, 0, 0]}, row
    assert row["keep_name_at"] == pytest.approx([50, 90, 2.5])
    assert "tool" not in row


def refused(model, *words):
    reason = refusal(model)
    for word in words:
        assert word in reason, reason
    assert not rows_of(model, "split")


def test_a_solid_body_as_the_tool_is_refused():
    refused(tool_model(tool_body(solid=True)), "BRepBody Cutter", "a solid body")


def test_a_tool_body_of_unknown_kind_is_refused():
    refused(tool_model(tool_body(solid=None)), "doesn't say whether it is solid")


@pytest.mark.parametrize("faces", [["Cylinder", "Plane"], ["NurbsSurface"]])
def test_an_extended_surface_body_that_is_not_one_simple_face_is_refused(faces):
    cutter = tool_body()
    cutter.faces = [round_face(cutter, kind) for kind in faces]
    refused(tool_model(cutter, True), "a surface body that is extended")


def test_a_surface_body_without_faces_is_refused():
    refused(tool_model(tool_body(faces=[])), "without faces")


@pytest.mark.parametrize("shape", ["NurbsSurface", "Sphere", "Torus"])
def test_an_extended_face_that_solidcraft_continues_differently_is_refused(shape):
    cutter = tool_body()
    refused(tool_model(round_face(cutter, shape), True, cutter=cutter), f"BRepFace ({shape}) that is extended")


@pytest.mark.parametrize("tool", ["face", "body", "line"])
def test_a_tool_whose_extension_is_not_said_is_refused(tool):
    cutter = tool_body()
    if tool == "line":
        refused(sketch_line(None), "doesn't say whether it is extended")
    else:
        picked = round_face(cutter) if tool == "face" else cutter
        refused(tool_model(picked, None, cutter=cutter), "doesn't say whether it is extended")


def test_a_sketch_line_that_is_not_extended_is_refused():
    refused(sketch_line(False), "SketchLine (Line3D) that isn't extended")


def test_a_face_of_an_unknown_body_is_refused():
    refused(tool_model(round_face()), "BRepFace (Cylinder)", "which body it is on")


def test_a_tool_of_another_component_is_refused():
    cutter = tool_body()
    face = round_face(tool_body(name="Cutter"))
    face.body.parentComponent = NS(bRepBodies=[])
    refused(tool_model(face, cutter=cutter), "in the component of the split")


def test_a_tool_body_name_that_two_bodies_have_is_refused():
    cutter = tool_body(name="Body1")
    refused(tool_model(cutter), "doesn't name exactly one body")


def test_a_tool_body_that_no_step_names_is_refused():
    # Extrude2 gives its body no name in the export, as when Fusion doesn't say which one is new.
    model = tool_model(tool_body(), unnamed_cutter=True)
    refused(model, "Cutter")


def test_a_surface_body_to_be_split_is_refused():
    sheet = cut_piece("Body1", 12.0)
    sheet.isSolid = False
    refused(tool_model(tool_body(), before=[sheet]), "split of a solid body")


def test_a_tool_split_of_a_suppressed_step_is_refused():
    refused(tool_model(tool_body(), suppressed=True), "the timeline isn't there")


@pytest.mark.parametrize("after, words", [
    ([cut_piece("Body1", 6.0), cut_piece("Body2", 3.0), cut_piece("Body3", 3.0)], "3 bodies from 1"),
    ([cut_piece("Body1", 9.0), cut_piece("Body1", 3.0)], "the same name"),
    ([cut_piece("Body7", 9.0), cut_piece("Body2", 3.0)], "no piece keeps the name of Body1"),
    ([cut_piece("Body1", 9.0), cut_piece("Body2", 2.0)], "which piece is the rest of Body1"),
    ([cut_piece("Body1", 9.0, seen=ON), cut_piece("Body2", 3.0, seen=ON)], "no point tells"),
])
def test_pieces_that_cannot_be_told_apart_are_refused(after, words):
    refused(tool_model(tool_body(), after=after), words)


def test_a_piece_in_several_lumps_is_refused():
    pieces = [cut_piece("Body1", 9.0), cut_piece("Body2", 3.0)]
    pieces[1].lumps = NS(count=2)
    refused(tool_model(tool_body(), after=pieces), "several lumps")


def test_several_bodies_and_a_tool_that_is_used_up_are_refused():
    refused(tool_model(tool_body(), consumed=True, **two_bodies()), "uses up its tool Cutter")


def test_several_bodies_and_a_tool_on_one_of_them_are_refused():
    bodies = two_bodies()
    face = round_face(bodies["before"][0])
    refused(tool_model(face, cutter=tool_body(), **bodies), "one of the several bodies it splits")


def test_two_bodies_split_by_a_sketch_arc_are_refused():
    arc = obj("SketchArc", parentSketch=NS())
    refused(tool_model(arc, **two_bodies()), "split of 2 bodies at once (Body1, Lid)", "sketch arc")


# A U of 50 x 40 x 10 mm, open toward +Y: two arms 15 mm wide on a base 10 mm deep. Its cutter is a
# small flat face at y = 30 mm that spans the left arm only.

def placed(name, volume, low, high, center=None, **kw):
    """A piece with its center of mass where it belongs, by default the middle of its box."""
    body = cut_piece(name, volume, low, high, **kw)
    body.physicalProperties.centerOfMass = pt(*(center or [(a + b) / 2 for a, b in zip(low, high)]))
    return body


def flat_face(body, origin=(.7, 3, .5), normal=(0, 1, 0)):
    return obj("BRepFace", geometry=obj("Plane", origin=pt(*origin), normal=pt(*normal)),
               pointOnFace=pt(*origin), body=body)


def u_body():
    return placed("Body1", 10.5, (0, 0, 0), (5, 4, 1), (2.5, 1.7, .5))


def arm_tip_and_rest():
    """What the small face leaves: the end of the left arm, and all else, which reaches past the plane."""
    return [placed("Body1", 9.0, (0, 0, 0), (5, 4, 1), (2.7, 1.5, .5)),
            placed("Body2", 1.5, (0, 3, 0), (1.5, 4, 1))]


def test_a_small_flat_face_that_is_not_extended_is_written_as_the_face():
    cutter = tool_body(solid=True)
    model = tool_model(flat_face(cutter), False, cutter=cutter, before=[u_body()], after=arm_tip_and_rest())
    row = split_row(model)
    assert (row["kind"], row["tool_sheet"]) == ("split", "faces"), row
    assert row["tool"] == {"body": "Cutter", "point": [7, 30, 5]}
    assert row["keep_name_at"] == pytest.approx([50, 90, 2.5])
    assert [body["name"] for body in row["result_bodies"]] == ["Body1", "Body2"]
    assert "plane" not in row and "_plane" not in row


def test_the_same_face_extended_stays_a_plane():
    # The whole plane cuts both arms: two ends and the rest.
    after = [placed("Body1", 7.5, (0, 0, 0), (5, 3, 1)), placed("Body2", 1.5, (0, 3, 0), (1.5, 4, 1)),
             placed("Body3", 1.5, (3.5, 3, 0), (5, 4, 1))]
    cutter = tool_body(solid=True)
    row = split_row(tool_model(flat_face(cutter), True, cutter=cutter, before=[u_body()], after=after))
    assert row["plane"] == {"origin": [7, 30, 5], "normal": [0, -1, 0]}, row
    assert "tool" not in row and "keep_name_at" not in row


@pytest.mark.parametrize("extended", [False, True])
def test_a_flat_face_that_cuts_right_through_stays_a_plane(extended):
    after = [placed("Body1", 9.0, (0, 0, 0), (3, 3, 1)), placed("Body2", 3.0, (3, 0, 0), (4, 3, 1))]
    cutter = tool_body(solid=True)
    face = flat_face(cutter, (3, 1, .5), (1, 0, 0))
    row = split_row(tool_model(face, extended, cutter=cutter, after=after))
    assert row["plane"] == {"origin": [30, 10, 5], "normal": [-1, 0, 0]}, row
    assert "tool" not in row and "keep_name_at" not in row


def tilted_pieces():
    """Two pieces of the block on either side of a tilted cut, so each box reaches over the plane."""
    return [placed("Body1", 9.0, (0, 0, 0), (3.6, 3, 1)), placed("Body2", 3.0, (2.4, 0, 0), (4, 3, 1))]


TILTED = dict(origin=pt(3, 1.5, 0), normal=pt(.8, .6, 0))


def test_a_tilted_construction_plane_names_its_pieces_by_a_point():
    plane = obj("ConstructionPlane", geometry=obj("Plane", **TILTED))
    row = split_row(tool_model(plane, after=tilted_pieces()))
    assert row["plane"]["origin"] == [30, 15, 0], row
    assert row["keep_name_at"] == pytest.approx([50, 90, 2.5])
    assert "tool" not in row


def test_a_tilted_face_that_is_not_extended_is_written_as_the_face():
    cutter = tool_body(solid=True)
    face = flat_face(cutter, (3, 1.5, .5), (.8, .6, 0))
    row = split_row(tool_model(face, False, cutter=cutter, after=tilted_pieces()))
    assert (row["tool_sheet"], row["tool"]["body"]) == ("faces", "Cutter"), row
    assert "plane" not in row


def test_two_bodies_by_a_tilted_plane_name_their_pieces_by_points():
    bodies = two_bodies()
    bodies["after"] = [placed("Body1", 9.0, (0, 0, 0), (3.6, 3, 1)), placed("Lid", 4.5, (0, 0, 2), (3.6, 3, 2.5)),
                       placed("Body3", 3.0, (2.4, 0, 0), (4, 3, 1)), placed("Body4", 1.5, (2.4, 0, 2), (4, 3, 2.5))]
    plane = obj("ConstructionPlane", geometry=obj("Plane", **TILTED))
    rows = rows_of(tool_model(plane, **bodies), "split")
    assert [row["body"] for row in rows] == ["Body1", "Lid"]
    assert all("plane" in row and "keep_name_at" in row for row in rows), rows


@pytest.mark.parametrize("case, words", [
    ("no body", "which body it is on"),
    ("no point", "no point tells its two pieces apart"),
    ("three pieces", "doesn't leave two pieces"),
])
def test_a_face_that_is_not_extended_and_cannot_be_written_is_refused(case, words):
    cutter = tool_body(solid=True)
    face, after = flat_face(None if case == "no body" else cutter), arm_tip_and_rest()
    if case == "no point":
        for piece in after:
            piece.pointContainment = lambda point: ON
    if case == "three pieces":
        after.append(placed("Body3", 1.0, (3.5, 3, 0), (5, 4, 1)))
    refused(tool_model(face, False, cutter=cutter, before=[u_body()], after=after), words)
