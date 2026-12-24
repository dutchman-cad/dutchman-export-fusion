"""Fusion states a wrong center of mass for some solids: the component's origin, wherever they are."""

from types import SimpleNamespace as NS

import pytest
from fakes import pt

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
