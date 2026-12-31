"""Fusion states a wrong center of mass for some solids: the component's origin, wherever they are."""

import sys
from types import SimpleNamespace as NS

import pytest
from fakes import pt

from extract import bodies
from extract.bodies import extract_bodies

SIDES = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
AWAY = ((1.0, 2.0, 3.0), (3.0, 5.0, 7.0))  # a block of 2 x 3 x 4 cm that isn't at the origin
AROUND = ((-1.0, -1.5, -2.0), (1.0, 1.5, 2.0))  # the same block with its center at the origin
BESIDE = ((-0.5, -1.0, -1.0), (1.5, 2.0, 3.0))  # the origin is in it, but isn't its center


def block_mesh(low, high):
    corners = [c for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2]) for c in (x, y, z)]
    return NS(nodeCoordinatesAsDouble=corners, nodeIndices=[i for a, b, c, d in SIDES for i in (a, b, c, a, c, d)])


def solid(center, box, volume=24.0, mesh=True):
    asked = []

    class Calculator:
        surfaceTolerance = None

        def calculate(self):
            asked.append(self.surfaceTolerance)
            if not mesh:
                raise RuntimeError("no mesh")
            return block_mesh(*box)

    return NS(name="Body1", isSolid=True, asked=asked,
              physicalProperties=NS(volume=volume, area=52.0, centerOfMass=pt(*center)),
              boundingBox=NS(minPoint=pt(*box[0]), maxPoint=pt(*box[1])),
              meshManager=NS(createMeshCalculator=Calculator))


def export(body):
    notes = []
    design = NS(allComponents=[NS(name="Part", bRepBodies=[body])])
    row, = extract_bodies(design, NS(warn=notes.append))
    return row["center_of_mass_mm"], notes


@pytest.mark.parametrize("stated, box, center", [
    ((2e-10, 0.0, -1e-10), AWAY, [20.0, 35.0, 50.0]),
    ((0.0, 0.0, 0.0), BESIDE, [5.0, 5.0, 10.0]),
    ((9.0, 3.0, 4.0), AWAY, [20.0, 35.0, 50.0]),
], ids=["at the origin, outside the box", "at the origin, inside the box", "elsewhere, outside the box"])
def test_a_wrong_center_is_measured_on_a_mesh(stated, box, center):
    found, notes = export(solid(stated, box))
    assert found == pytest.approx(center)
    note, = notes
    assert "Body1" in note and "center of mass" in note and "measured" in note


def test_a_solid_around_the_origin_keeps_its_center():
    assert export(solid((0.0, 0.0, 0.0), AROUND)) == ([0.0, 0.0, 0.0], [])


def test_a_center_inside_the_box_is_not_measured_again():
    body = solid((2.0, 3.5, 5.0), AWAY)
    assert export(body) == ([20.0, 35.0, 50.0], [])
    assert not body.asked


@pytest.mark.parametrize("stated", [(0.0, 0.0, 0.0), (9.0, 3.0, 4.0)])
@pytest.mark.parametrize("wrong", [{"volume": 24.1}, {"mesh": False}], ids=["another volume", "no mesh"])
def test_a_mesh_that_does_not_fit_changes_nothing_and_says_so(stated, wrong):
    found, notes = export(solid(stated, AWAY, **wrong))
    assert found == [10 * v for v in stated]
    note, = notes
    assert "Body1" in note and "couldn't be confirmed" in note


def test_a_center_on_the_side_of_the_box_is_inside():
    body = solid((3.0 + 1e-6, 3.5, 5.0), AWAY)
    assert export(body)[1] == [] and not body.asked


# The measurements of a body, and what is said when one can't be read.

class Levels:
    VeryHighCalculationAccuracy, HighCalculationAccuracy = 3, 2
    MediumCalculationAccuracy, LowCalculationAccuracy = 1, 0


def measured(monkeypatch, volumes, is_solid=True):
    """bodies._properties of a body with these volumes, from the highest accuracy to the lowest; None
    fails. Returns the volume, the area, and the accuracies that were asked for."""
    api = NS(CalculationAccuracy=Levels)
    monkeypatch.setitem(sys.modules, "adsk", NS(fusion=api))
    monkeypatch.setitem(sys.modules, "adsk.fusion", api)
    asked = []

    def properties(level):
        asked.append(level)
        if volumes[3 - level] is None:
            raise RuntimeError("no result")
        return NS(volume=volumes[3 - level], area=50.0 + level, centerOfMass=pt(level, 0, 0))
    body = NS(isSolid=is_solid, getPhysicalProperties=properties, physicalProperties=NS(volume=7.0, area=1.0))
    found = bodies._properties(body)
    return found.volume, found.area, asked


@pytest.mark.parametrize("volumes, found", [
    ([24.0], (24.0, 53.0, [3])),
    ([0.0, None, 23.9], (23.9, 53.0, [3, 2, 1])),  # the area stays the most accurate one
    ([0.0, 0.0, 0.0, 0.0], (0.0, 53.0, [3, 2, 1, 0])),
    ([None], (7.0, 1.0, [3])),
])
def test_a_volume_of_zero_is_measured_at_the_next_accuracy(monkeypatch, volumes, found):
    assert measured(monkeypatch, volumes) == found


def test_a_surface_has_no_volume_to_look_for(monkeypatch):
    assert measured(monkeypatch, [0.0], is_solid=False) == (0.0, 53.0, [3])


def rows_of(*found, read=bodies.extract_bodies, parts=("Part",)):
    notes = []
    design = NS(allComponents=[NS(name=name, entityToken=name, bRepBodies=list(found)) for name in parts])
    return read(design, NS(warn=notes.append)), notes


def test_a_body_that_cannot_be_measured_is_named_and_the_others_stay():
    lost = NS(name="Body2", isSolid=True)
    rows, notes = rows_of(solid((2.0, 3.5, 5.0), AWAY), lost)
    assert [row["name"] for row in rows] == ["Body1"]
    note, = notes
    assert note.startswith("Part/Body2: ") and note.endswith("; its measurements are left out")


def test_a_hidden_body_without_a_box_is_still_listed():
    body = solid((2.0, 3.5, 5.0), AWAY)
    body.isLightBulbOn = False
    del body.boundingBox
    (row,), notes = rows_of(body)
    assert (row["visible"], "bounds_mm" in row, notes) == (False, False, [])


def test_bodies_of_two_components_say_whose_space_they_are_in():
    rows, notes = rows_of(solid((2.0, 3.5, 5.0), AWAY), parts=("One", "Two"))
    assert len(rows) == 2
    assert notes == ["the design has more than one component; body properties are in each component's own space"]


def test_a_surface_that_cannot_be_measured_is_named():
    rows, notes = rows_of(NS(name="Sheet1", isSolid=False, faces=[NS()]), read=bodies.extract_surface_bodies)
    assert rows == []
    note, = notes
    assert note.startswith("Info: Part/Sheet1: surface body not measured: ")


# Fusion's volume of a solid with spline faces can be off. Two fine meshes tell. The block has 24 cm3.

SPLINE, PLANE = (NS(geometry=NS(objectType=f"adsk::core::{kind}")) for kind in ("NurbsSurface", "Plane"))
CENTER = (2.0, 3.5, 5.0)
TALLER = (AWAY[0], (3.0, 5.0, 7.004))  # 1e-3 more volume


def meshed(volume=23.99, faces=(PLANE, SPLINE), boxes=None, clock=None, seconds=0.0, **more):
    """A block with these faces. `boxes` has the block that each tolerance gives, and each mesh takes `seconds`."""
    body = solid(CENTER, AWAY, volume=volume, **more)
    body.faces = list(faces)
    make = body.meshManager.createMeshCalculator

    def calculator():
        made = make()
        plain = made.calculate

        def calculate():
            if clock is not None:
                clock.now += seconds
            mesh = plain()
            return block_mesh(*boxes[made.surfaceTolerance]) if boxes else mesh
        made.calculate = calculate
        return made
    body.meshManager.createMeshCalculator = calculator
    return body


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def mesh_volume(body):
    (row,), notes = rows_of(body)
    assert notes == []
    assert row["volume_mm3"] == pytest.approx(1000 * body.physicalProperties.volume)
    if "mesh_volume_mm3" in row:  # the block of 2 x 3 x 4 cm
        assert row["mesh_center_mm"] == pytest.approx([20.0, 35.0, 50.0])
        assert row["mesh_area_mm2"] == pytest.approx(5200.0)
    return row.get("mesh_volume_mm3")


def test_an_imprecise_volume_gets_the_one_of_a_fine_mesh_beside_it():
    body = meshed()
    assert mesh_volume(body) == pytest.approx(24000.0)
    assert body.asked == [1e-5, 1e-6]


def test_a_solid_with_an_edge_without_a_curve_is_meshed_too():
    line, none = NS(geometry=NS(objectType="adsk::core::Line3D"), evaluator=NS()), NS(geometry=None)
    for edges, asked in (([line, none], [1e-5, 1e-6]), ([NS(evaluator=None)], [1e-5, 1e-6]), ([line], []), ([], [])):
        body = meshed(volume=24.09, faces=[PLANE])
        body.edges = edges
        (row,), notes = rows_of(body)
        assert (body.asked, notes) == (asked, [])
        assert row.get("mesh_volume_mm3") == (pytest.approx(24000.0) if asked else None)
        assert row.get("edge_without_curve") is (True if asked else None)
    spline = meshed()
    spline.edges = [line]
    assert "edge_without_curve" not in rows_of(spline)[0][0]


@pytest.mark.parametrize("body, asked", [
    (meshed(faces=[PLANE]), []),
    (meshed(volume=0.0), []),
    (meshed(volume=24.0002), [1e-5, 1e-6]),
    (meshed(boxes={1e-5: TALLER, 1e-6: AWAY}), [1e-5, 1e-6]),
    (meshed(mesh=False), [1e-5]),
], ids=["no spline face", "no volume", "Fusion is right", "the meshes disagree", "no mesh"])
def test_no_mesh_volume_without_a_reason(body, asked):
    assert mesh_volume(body) is None
    assert body.asked == asked


def test_a_mesh_with_too_many_triangles_is_left_alone(monkeypatch):
    monkeypatch.setattr(bodies, "MESH_TRIANGLES", 11)  # the block has 12
    body = meshed()
    assert mesh_volume(body) is None
    assert body.asked == [1e-5]


def test_a_part_that_is_read_again_is_not_meshed_again():
    # Only its steps are taken from that reading.
    design = NS(allComponents=[NS(name="Part", bRepBodies=[meshed()])])
    row, = bodies.extract_bodies(design, NS(warn=lambda note: None, without=[{"step": "t2", "name": "Round1"}]))
    assert "mesh_volume_mm3" not in row
    row, = bodies.extract_bodies(design, NS(warn=lambda note: None, without=None))
    assert "mesh_volume_mm3" in row


def test_one_shape_is_measured_once():
    first, copy, part = meshed(), meshed(), NS(name="Part", entityToken="Part")
    volumes = bodies.MeshVolumes()
    found = [volumes.of(body, part, body.physicalProperties) for body in (first, copy)]
    assert [volume for volume, _, _ in found] == pytest.approx([24.0, 24.0])
    assert (first.asked, copy.asked) == ([1e-5, 1e-6], [])
    failed = [meshed(volume=23.98, mesh=False) for _ in range(2)]
    assert [volumes.of(body, part, body.physicalProperties) for body in failed] == [None, None]
    assert [body.asked for body in failed] == [[1e-5], []]


def test_a_copy_beside_the_first_one_gets_the_center_at_its_own_place():
    # The first body is the block between 1 and 3, 2 and 5, and 3 and 7 cm.
    box = (1.0, 2.0, 3.0), (3.0, 5.0, 7.0)
    beside = (11.0, 2.0, 3.0), (13.0, 5.0, 7.0)
    assert bodies._center_of_copy(box, beside, [1.5, 3.0, 4.0], [11.6, 3.0, 4.1]) == pytest.approx([11.5, 3.0, 4.0])
    # Turned by half a turn about the last axis, its center is on the other side.
    assert bodies._center_of_copy(box, beside, [1.5, 3.0, 4.0], [12.4, 4.1, 4.0]) == pytest.approx([12.5, 4.0, 4.0])
    # Turned by a quarter, it has to be measured itself.
    assert bodies._center_of_copy(box, ((0.0, 0.0, 0.0), (3.0, 2.0, 4.0)), [1.5, 3.0, 4.0], [1.0, 1.0, 1.0]) is None


def test_a_center_that_fusion_states_in_a_wrong_place_is_measured_too():
    body = meshed(volume=24.0)
    assert mesh_volume(body) is None
    body = meshed(volume=24.0)
    where = body.physicalProperties.centerOfMass
    where.x += 0.05
    assert mesh_volume(body) == pytest.approx(24000.0)


def test_measuring_stops_after_its_time():
    clock, part = Clock(), NS(name="Part", entityToken="Part")
    volumes = bodies.MeshVolumes(clock)

    def measure(volume, seconds):
        body = meshed(volume=volume, clock=clock, seconds=seconds)
        found = volumes.of(body, part, body.physicalProperties)
        return found and found[0], body.asked
    assert measure(23.99, 1.0) == (pytest.approx(24.0), [1e-5, 1e-6])
    assert measure(23.98, 30.0) == (None, [1e-5])  # a mesh ten times as fine would take too long
    assert measure(23.97, 30.0) == (None, [1e-5])  # the time ran out within it
    assert measure(23.96, 0.0) == (None, [])
    assert measure(23.99, 0.0) == (pytest.approx(24.0), [])  # known already
