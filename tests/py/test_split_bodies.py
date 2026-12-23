"""The bodies a split works on, which Fusion gives only just before the step."""

import math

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


def test_a_split_of_two_bodies_is_refused_by_name():
    model = split_model("Body1", "Lid")
    assert "Split1" in " ".join(model["warnings"])
    assert any("split of 2 bodies at once (Body1, Lid): only a split of one body can be exported" in note
               for note in model["warnings"])
    assert not any(row["kind"] == "split" for row in model["timeline"])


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
