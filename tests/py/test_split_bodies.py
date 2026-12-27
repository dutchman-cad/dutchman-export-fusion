"""The bodies a split works on, which Fusion gives only just before the step."""

import math
import sys

import pytest

import fakes
from extract import extract_design, features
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
# Fusion goes on from the ends of an extended arc along their tangents, and cuts with one that isn't
# extended as it is drawn. The volumes are those that Fusion measured.

def vertex(x, y, z):
    return NS(geometry=pt(x, y, z))


def line(a, b):
    return NS(geometry=obj("Line3D"), startVertex=vertex(*a), endVertex=vertex(*b))


def quarter(z, center=(2, 1.5), r=.8):
    (x, y), on = center, r * math.cos(math.pi / 4)
    return NS(geometry=obj("Arc3D", center=pt(x, y, z), normal=pt(0, 0, 1), radius=r),
              startVertex=vertex(x + r, y, z), endVertex=vertex(x, y + r, z), pointOnEdge=pt(x + on, y + on, z))


def flat(normal, edges, on):
    origin = edges[0].geometry.center if hasattr(edges[0].geometry, "center") else edges[0].startVertex.geometry
    return NS(geometry=obj("Plane", origin=origin, normal=pt(*normal)), edges=list(edges), pointOnFace=pt(*on))


def around(center=(2, 1.5), r=.8):
    (x, y), on = center, r * math.cos(math.pi / 4)
    sides = [line((x + r, y, 0), (x + r, y, 1)), line((x, y + r, 0), (x, y + r, 1))]
    return NS(geometry=obj("Cylinder", axis=pt(0, 0, 1), origin=pt(x, y, 0), radius=r),
              edges=[quarter(0, center, r), quarter(1, center, r), *sides], pointOnFace=pt(x + on, y + on, .5))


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
ENDS = [flat((0, 0, 1), loop(1, *BLOCK), (.5, .5, 1)), flat((0, 0, -1), loop(0, *BLOCK), (.5, .5, 0))]


def inside_pieces(first="Body1", second="Body2"):
    """The pieces for an arc from (28, 15) to (20, 23) mm, both ends of it inside the block."""
    cut = [around(), *walls((2.8, 0), (2.8, 1.5)), *walls((2, 2.3), (0, 2.3))]
    low = [*ENDS, *walls((0, 2.3), (0, 0), (2.8, 0)), *cut]
    high = [*ENDS, *walls((2.8, 0), (4, 0), (4, 3), (0, 3), (0, 2.3)), *cut]
    return [piece(first, 6.302654824574366, low), piece(second, 5.697345175425634, high)]


def corner_pieces():
    """The pieces for an arc about the corner of the block at the origin, which cuts all through."""
    corner = [*ENDS, *walls((0, .8), (0, 0), (.8, 0)), around((0, 0))]
    rest = [*ENDS, *walls((.8, 0), (4, 0), (4, 3), (0, 3), (0, .8)), around((0, 0))]
    size = math.pi * .8 ** 2 / 4
    return [piece("Body1", 12 - size, rest), piece("Body2", size, corner)]


class ArcSplit(Split):
    @property
    def splitBodies(self):
        if self.design.timeline.markerPosition != 3:
            raise RuntimeError("3 : Didn't roll editing feature back.")
        return self.before

    @property
    def bodies(self):
        return self.after if self.design.timeline.markerPosition > 3 else []


def arc_model(pieces, center=(2, 1.5), construction=False, suppressed=False, extended=True, turned=False):
    """Sketch2 holds a quarter arc of radius 8 mm from angle 0 to 90 degrees; Split1 uses it."""
    cx, cy = center
    arc = obj("SketchArc", centerSketchPoint=fakes.sketch_point(cx, cy, "ac"),
              startSketchPoint=fakes.sketch_point(cx + .8, cy, "as"),
              endSketchPoint=fakes.sketch_point(cx, cy + .8, "ae"), radius=.8,
              isConstruction=construction, geometry=NS(normal=pt(0, 0, 1)))
    if turned:  # the arc runs the other way
        arc.startSketchPoint, arc.endSketchPoint = arc.endSketchPoint, arc.startSketchPoint
        arc.geometry.normal = pt(0, 0, -1)
    sketch = fakes.fake_sketch("sk2", arcs=[arc])
    arc.parentSketch = sketch
    before = piece("Body1", 12.0, [*ENDS, *walls(*BLOCK)])
    step = ArcSplit(splittingTool=arc, before=[before], after=pieces, isSplittingToolExtended=extended)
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


@pytest.mark.parametrize("turned", [False, True])
def test_an_extended_arc_goes_on_along_its_tangents(turned):
    model = arc_model(inside_pieces(), turned=turned)
    row = split_row(model)
    assert (row["kind"], row["body"]) == ("split", "Body1"), row
    tool = model["timeline"][-2]
    assert (tool["kind"], tool["name"], tool["visible"]) == ("sketch", "Split1 tool", False)
    assert row["curve_tool"]["sketch"] == tool["id"] and row["curve_tool"]["curves"] == ["e1", "e2", "e3"]
    assert row["curve_tool"]["point"] == pytest.approx([20 + ON_ARC, 15 + ON_ARC, 0])
    assert row["curve_tool"]["distance_mm"] == pytest.approx(22)
    # Down from (28, 15) and to the left from (20, 23), both far past the block.
    ends = [(entry["start"], entry["end"]) for entry in tool["lines"]]
    (one, down), (other, left) = ends[::-1] if turned else ends
    assert (one, other) == (pytest.approx([28, 15]), pytest.approx([20, 23]))
    assert down[0] == pytest.approx(28) and down[1] < -10
    assert left[1] == pytest.approx(23) and left[0] < -10
    arc, = tool["arcs"]
    assert [arc["start"], arc["end"]] == [entry["start"] for entry in tool["lines"]]
    assert row["keep_name_at"] == pytest.approx([5, 5, 10])
    assert [body["name"] for body in row["result_bodies"]] == ["Body1", "Body2"]
    assert not any(key.startswith("_") for key in row)
    validate(model)


@pytest.mark.parametrize("extended", [False, True])
def test_an_arc_that_cuts_all_through_is_the_tool_as_it_is_drawn(extended):
    model = arc_model(corner_pieces(), center=(0, 0), extended=extended)
    row = split_row(model)
    assert row["kind"] == "split", row
    sketch = next(entry for entry in model["timeline"] if entry["name"] == "Sketch2")
    assert row["curve_tool"]["sketch"] == sketch["id"]
    assert row["curve_tool"]["curves"] == [sketch["arcs"][0]["id"]]
    assert len([entry for entry in model["timeline"] if entry["kind"] == "sketch"]) == 2


def around_the_other_way(pieces):
    """The round face of a piece runs from the end of the arc to its start."""
    for made in pieces:
        for each in made.faces:
            if each.geometry.objectType.endswith("Cylinder"):
                for edge in each.edges[:2]:
                    edge.pointOnEdge = pt(2 - .5657, 1.5 - .5657, edge.pointOnEdge.z)


@pytest.mark.parametrize("change, reason", [
    (lambda p: p.append(piece("Body3", 1, [])), "it leaves 3 bodies"),
    (lambda p: setattr(p[0], "name", "Body7"), "don't have the names"),
    (lambda p: setattr(p[1], "name", "Body1"), "don't have the names"),
    (lambda p: setattr(p[0], "lumps", NS(count=2)), "in several lumps"),
    (lambda p: setattr(p[1].physicalProperties, "volume", 1.0), "and the body held 12000.0000 mm3"),
    (lambda p: p[0].faces.extend(walls((2.7, 0), (2.7, 1.5))), "doesn't go on from an end of the arc"),
    (lambda p: p[0].faces.extend(walls((2.8, 1.5), (2.8, 3))), "doesn't go on from an end of the arc"),
    (lambda p: p[0].faces.append(around(r=.7)), "a round face that isn't the arc's"),
    (around_the_other_way, "beyond the ends of the arc"),
    (lambda p: p[0].faces.pop(4), "no round face on the arc"),
])
def test_pieces_that_do_not_prove_the_cut_are_refused(change, reason):
    pieces = inside_pieces()
    change(pieces)
    assert reason in refusal(arc_model(pieces))


def test_an_arc_that_is_not_extended_cannot_go_on():
    assert "says that the arc isn't extended" in refusal(arc_model(inside_pieces(), extended=False))


@pytest.mark.parametrize("kw, reason", [
    (dict(construction=True), "the arc is construction geometry"),
    (dict(suppressed=True), "the timeline isn't there"),
    (dict(extended=None), "doesn't say whether it is extended"),
])
def test_an_arc_split_that_cannot_be_checked(kw, reason):
    assert reason in refusal(arc_model(inside_pieces(), **kw))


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
    body.faces = [NS(pointOnFace=shared), NS(pointOnFace=own if seen == OUTSIDE else shared)]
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
        shown = [body for n, body in enumerate(self.earlier, 1) if marker > n]
        return shown + getattr(self, "with_last", []) if marker > len(self.earlier) else shown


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
        if unnamed_cutter == "with another":  # the step makes a second body, so its name can't be read either
            second = tool_body(name="Second")
            second.parentComponent = part
            part.with_last = [second]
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


def ball_cut(reach=.8, whole=False):
    """Body1, 4 x 3 x 1 cm, cut by a flat stand-in for a spline face at x = 2 cm. The face goes `reach`
    beyond the block in y and z, so a negative one ends inside it."""
    def edge(a, b):
        return NS(geometry=fakes.straight(a, b), faces=[NS()])

    def wall(low, high):
        corners = [(2, low[0], low[1]), (2, high[0], low[1]), (2, high[0], high[1]), (2, low[0], high[1])]
        middle = pt(2, (low[0] + high[0]) / 2, (low[1] + high[1]) / 2)
        return obj("BRepFace", geometry=obj("NurbsSurface"), pointOnFace=middle,
                   edges=[edge(a, b) for a, b in zip(corners, corners[1:] + corners[:1])],
                   evaluator=NS(getParameterAtPoint=lambda at: (True, at[1:]),
                                isParameterOnFace=lambda at: all(a <= v <= b for a, v, b in zip(low, at, high)),
                                getPointAtParameter=lambda at: (True, pt(2, *at))))
    cutter = tool_body(faces=[])
    face = wall((-reach, -reach), (3 + reach, 1 + reach))
    cutter.faces, cutter.edges, face.body = [face], face.edges, cutter
    after = [cut_piece("Body1", 9.0), cut_piece("Body2", 3.0)]
    for made in after:
        made.faces = [wall((0, 0), (3, 1)), *made.faces[1:]]
        for other in made.faces[1:]:
            other.edges = []
        made.pointContainment = lambda point: ON if point[0] == 2 else OUTSIDE
    return tool_model(cutter if whole else face, True, cutter=cutter, after=after)


@pytest.mark.parametrize("whole, sheet", [(False, "faces"), (True, "body")])
def test_an_extended_tool_that_cuts_no_farther_than_its_edge_is_written_as_it_is(whole, sheet):
    row = split_row(ball_cut(whole=whole))
    assert row["kind"] == "split", row.get("reason")
    assert (row["tool"]["body"], row["tool_sheet"]) == ("Cutter", sheet)
    assert not any(key.startswith("_") for key in row)


@pytest.mark.parametrize("whole", [False, True])
def test_an_extended_tool_that_cuts_past_its_edge_is_refused(whole):
    refused(ball_cut(reach=-.2, whole=whole), "that is extended", "cuts past the edge of its tool")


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


def test_a_tool_body_that_its_step_does_not_name_gets_the_name_of_the_one_new_body():
    # Extrude2 gives its body no name in the export, as when Fusion doesn't say which one is new.
    model = tool_model(tool_body(), unnamed_cutter=True)
    row = split_row(model)
    assert (row["kind"], row["tool"]["body"]) == ("split", "Cutter"), row
    maker = next(row for row in model["timeline"] if row["name"] == "Extrude2")
    assert (maker["kind"], maker["body_name"]) == ("extrude", "Cutter"), maker


def test_a_tool_body_of_a_step_that_makes_two_bodies_is_refused():
    refused(tool_model(tool_body(), unnamed_cutter="with another"), "Cutter")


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


def three_pieces():
    return [placed("Body1", 7.5, (0, 0, 0), (5, 3, 1)), placed("Body2", 1.5, (0, 3, 0), (1.5, 4, 1)),
            placed("Body3", 1.5, (3.5, 3, 0), (5, 4, 1))]


class Ctx:
    def __init__(self, trial):
        self.trial, self.noted = trial, []

    def tries(self, name, why):
        self.noted.append(name)
        return self.trial


@pytest.mark.parametrize("trial", [False, True])
def test_a_plane_that_leaves_three_pieces_is_tried_with_both_orders_of_the_others(trial):
    row = {"id": "t1", "name": "Split1", "kind": "split", "suppressed": False, "body": "Body1",
           "plane": {"origin": [0, 30, 0], "normal": [0, 1, 0]}, "_plane": {"flat": None}}
    ctx = Ctx(trial)
    features.settle_plane_split(obj("SplitBodyFeature", bodies=three_pieces()), row, ctx)
    assert ctx.noted == ["Split1"]
    assert ("keep_name_at" in row, "other_ways" in row) == (trial, trial)
    if trial:
        [way] = row["other_ways"]
        names = [[body["name"] for body in step["result_bodies"]] for step in (row, *way["steps"])]
        assert names == [["Body1", "Body2", "Body3"], ["Body1", "Body3", "Body2"]]
        assert way["if_shape_differs"] and way["steps"][0]["keep_name_at"] == row["keep_name_at"]


@pytest.mark.parametrize("raises", [False, True])
def test_a_point_beside_the_other_boxes_names_a_piece_when_fusion_cannot_tell(raises):
    def cannot(point):
        if raises:
            raise RuntimeError("3 : InternalValidationError")
        return 3

    after = three_pieces()
    for piece, at in zip(after, ((2, 1, .5), (1, 3.5, .5), (4, 3.5, .5))):
        piece.pointContainment, piece.faces = cannot, [NS(pointOnFace=pt(1, 3, .5)), NS(pointOnFace=pt(*at))]
    row = {"id": "t1", "name": "Split1", "kind": "split", "suppressed": False, "body": "Body1",
           "plane": {"origin": [0, 30, 0], "normal": [0, 1, 0]}, "_plane": {"flat": None}}
    features.settle_plane_split(obj("SplitBodyFeature", bodies=after), row, Ctx(True))
    assert row["keep_name_at"] == [20, 10, 5] and row["other_ways"]


def test_three_pieces_of_which_two_share_a_name_are_not_tried():
    after = three_pieces()
    after[2].name = "Body2"
    row = {"id": "t1", "name": "Split1", "kind": "split", "suppressed": False, "body": "Body1",
           "plane": {"origin": [0, 30, 0], "normal": [0, 1, 0]}, "_plane": {"flat": None}}
    ctx = Ctx(True)
    features.settle_plane_split(obj("SplitBodyFeature", bodies=after), row, ctx)
    assert "keep_name_at" not in row and not ctx.noted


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
            piece.pointContainment, piece.faces = lambda point: ON, [NS(pointOnFace=pt(1, 3.5, .5))]
    if case == "three pieces":
        after.append(placed("Body3", 1.0, (3.5, 3, 0), (5, 4, 1)))
    refused(tool_model(face, False, cutter=cutter, before=[u_body()], after=after), words)


# A 40 x 20 x 10 mm plate with a 10 mm slot across its middle, then split at x = 5.
def loose_pieces():
    return [placed("Plate", 2, (.5, 0, 0), (1.5, 2, 1)),
            placed("B", 1, (0, 0, 0), (.5, 2, 1)),
            placed("C", 3, (2.5, 0, 0), (4, 2, 1))]


def loose_split(volumes=(3000, 3000)):
    return {"id": "t4", "name": "Split1", "kind": "split", "suppressed": False, "body": "Plate",
            "plane": {"origin": [5, 0, 0], "normal": [1, 0, 0]},
            "_plane": {"flat": None, **({"lump_volumes_mm3": list(volumes)} if volumes else {})}}


def preceding_cut(**kw):
    return {"id": "t3", "name": "Cut1", "kind": "combine", "suppressed": False,
            "target": "Plate", "tools": ["Tool"], "keep_tools": False, "operation": "cut", "lump_count": 2, **kw}


@pytest.mark.parametrize("volumes, ambiguous, ways", [((3000, 3000), False, 2), (None, False, 2), (None, True, 4)])
def test_a_split_after_a_cut_tries_the_untouched_piece_and_both_naming_orders(volumes, ambiguous, ways):
    row, ctx = loose_split(volumes), Ctx(True)
    pieces = loose_pieces()
    if ambiguous:
        # Both newly named bodies are below the plane; boxes alone cannot choose between them.
        pieces[2] = placed("C", 3, (-2, 0, 0), (-.5, 2, 1))
    features.settle_plane_split(obj("SplitBodyFeature", bodies=pieces), row, ctx, preceding_cut())
    rows = [row, *(way["steps"][0] for way in row["other_ways"])]
    assert len(rows) == ways
    expected = "B" if ambiguous else "C"
    assert [(r["uncut_body"], r["uncut_first"]) for r in rows[:2]] == [(expected, True), (expected, False)]
    assert all(r["keep_name_at"] == rows[0]["keep_name_at"] for r in rows)
    assert all(way["if_shape_differs"] and way["note"] for way in row["other_ways"])
    assert features.named_bodies([preceding_cut(), row]) == {"Plate", "B", "C"}


@pytest.mark.parametrize("edit", [{"target": "Elsewhere"}, {"lump_count": 3}, {"operation": "join"},
                                  {"suppressed": True}, {"lump_count": None}])
def test_an_unrelated_combine_keeps_the_existing_three_piece_translation(edit):
    row, legacy = loose_split(), loose_split()
    after = obj("SplitBodyFeature", bodies=loose_pieces())
    features.settle_plane_split(after, row, Ctx(True), preceding_cut(**edit))
    features.settle_plane_split(after, legacy, Ctx(True))
    assert row == legacy


def test_a_separate_piece_is_not_guessed_outside_a_trial():
    row = loose_split()
    features.settle_plane_split(obj("SplitBodyFeature", bodies=loose_pieces()), row, Ctx(False), preceding_cut())
    assert "uncut_body" not in row and "other_ways" not in row


def test_missing_face_points_keep_the_existing_translation():
    from test_unread import Refusing
    after = loose_pieces()
    after[0].faces = [Refusing(NS(), "pointOnFace")]
    row, legacy = loose_split(), loose_split()
    feature = obj("SplitBodyFeature", bodies=after)
    features.settle_plane_split(feature, row, Ctx(True), preceding_cut())
    features.settle_plane_split(feature, legacy, Ctx(True))
    assert row == legacy


def test_two_lump_volumes_are_read_before_the_plane_split():
    class Lumps:
        count = 2

        def item(self, i):
            return NS(volume=3)
    before = NS(name="Plate", lumps=Lumps())
    feature = obj("SplitBodyFeature", splitBody=before,
                  splittingTool=obj("ConstructionPlane", geometry=obj("Plane", origin=pt(.5, 0, 0), normal=pt(1, 0, 0))))
    row = features.extract_split(feature, "t4", "Split1", False, NS())
    assert row["_plane"]["lump_volumes_mm3"] == [3000, 3000]


@pytest.mark.parametrize("refuses", ["lumps", "count", "volume"])
def test_unreadable_lumps_leave_the_split_row_unchanged(refuses):
    from test_unread import Refusing
    lump = Refusing(NS(), "volume") if refuses == "volume" else NS(volume=3)
    lumps = NS(count=2, item=lambda i: lump)
    if refuses == "count":
        lumps = Refusing(lumps, "count")
    before = NS(name="Plate", lumps=lumps)
    if refuses == "lumps":
        before = Refusing(before, "lumps")
    feature = obj("SplitBodyFeature", splitBody=before,
                  splittingTool=obj("ConstructionPlane", geometry=obj("Plane", origin=pt(.5, 0, 0), normal=pt(1, 0, 0))))
    row = features.extract_split(feature, "t4", "Split1", False, NS())
    assert row["_plane"] == {"flat": None}


@pytest.mark.parametrize("operation", [1, 2])
def test_the_timeline_carries_a_two_piece_combine_into_the_following_split(operation):
    from extract import versions
    from extract.model import _extract_part
    after = loose_pieces()
    after[0].name = "Body1"
    before = placed("Body1", 8, (0, 0, 0), (4, 2, 1))
    whole = placed("Body1", 6, (0, 0, 0), (4, 2, 1))
    whole.lumps = NS(count=2, item=lambda i: NS(volume=3))
    tool = placed("Tool", 6, (1.5, -.5, -.5), (2.5, 2.5, 1.5))
    for body in (before, whole, tool):
        body.objectType = "adsk::fusion::BRepBody"
    plane = obj("ConstructionPlane", geometry=obj("Plane", origin=pt(.5, 0, 0), normal=pt(1, 0, 0)))
    split = ToolSplit(splittingTool=plane, before=[whole], after=after, at=4)
    cut = obj("CombineFeature", targetBody=whole, bodies=[whole], toolBodies=[tool],
              operation=operation, isKeepToolBodies=False)
    extrude = obj("ExtrudeFeature", profile=fakes.profile_for(fakes.box_sketch()), operation=3,
                  hasTwoExtents=False, extentDefinition=obj("DistanceExtentDefinition", distance=fakes.param(1)),
                  taperAngle=fakes.param(0), bodies=[tool])
    design, _ = box_design([fakes.timeline_object(extrude, "Extrude2"), fakes.timeline_object(cut, "Cut1"),
                            fakes.timeline_object(split, "Split1")])
    design.timeline.item(1).entity.bodies = [before]

    class Component:
        name = "Part"

        @property
        def bRepBodies(self):
            marker = design.timeline.markerPosition
            if marker > 4:
                return after
            if marker > 3:
                return [whole]
            if marker > 2:
                return [before, tool]
            return [before] if marker > 1 else []
    part = Component()
    for body in (before, whole, tool, *after):
        body.parentComponent = part
    split.design, split.parentComponent, cut.parentComponent = design, part, part
    extrude.parentComponent = part
    design.allComponents = [part]
    model = _extract_part(fakes.fake_app(), design, reading=versions.Reading(trying=True))
    combine_row, split_row = model["timeline"][-2:]
    assert combine_row["kind"] == "combine" and combine_row["lump_count"] == 2, combine_row.get("reason")
    assert split_row["kind"] == "split" and split_row["uncut_body"] == "C", split_row.get("reason")
    assert split_row["other_ways"][0]["steps"][0]["uncut_first"] is False
    validate(model)


def test_oblique_boxes_can_straddle_the_plane_while_the_lump_volumes_identify_the_untouched_piece():
    # Two triangular prisms in a 10 mm cube, either side of x + y = 10, and a separate cube.
    after = [placed("Plate", .5, (0, 0, 0), (1, 1, 1), center=(2 / 3, 2 / 3, .5)),
             placed("B", .5, (0, 0, 0), (1, 1, 1), center=(1 / 3, 1 / 3, .5)),
             placed("C", 1, (-2, 0, 0), (-1, 1, 1))]
    row = loose_split((1000, 1000))
    row["plane"] = {"origin": [10, 0, 0], "normal": [1, 1, 0]}
    features.settle_plane_split(obj("SplitBodyFeature", bodies=after), row, Ctx(True), preceding_cut())
    assert row["uncut_body"] == "C" and len(row["other_ways"]) == 1
