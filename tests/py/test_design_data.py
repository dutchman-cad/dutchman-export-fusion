"""What belongs to a design besides its shape: names, materials, construction geometry, and views."""

import pytest

import fakes
from extract import extract_design
from fakes import NS
from test_assembly import assembly_design
from test_extract import box_design, validate


class Refusing(NS):
    """A Fusion object that raises for the properties named in `refused`."""

    def __getattribute__(self, name):
        if name in object.__getattribute__(self, "__dict__").get("refused", ()):
            raise RuntimeError(f"3 : no {name}")
        return object.__getattribute__(self, name)


def exported(design):
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model


def with_material(design, name="Steel, Mild", volume=12.0, **stated):
    body = design.allComponents[-1].bRepBodies[0]
    body.material = NS(name=name)
    vars(body.physicalProperties).update(stated or dict(mass=volume * .00785, density=.00785))
    return design


def test_a_design_without_design_data_is_exported_as_before():
    model = exported(box_design()[0])
    assert model["warnings"] == []
    assert not {"properties", "design_data", "construction"} & set(model)
    assert "material" not in model["bodies"][0]


def test_part_number_and_description():
    design, _ = box_design()
    design.rootComponent = NS(name="Block v3", partNumber="P-100", description=" A block \x07\n for tests ",
                              occurrences=[], bRepBodies=design.allComponents[0].bRepBodies)
    model = exported(design)
    assert model["properties"] == {"part_number": "P-100", "description": "A block \n for tests"}
    assert model["warnings"] == []


@pytest.mark.parametrize("number", ["Block v3", "Block", "", None])
def test_a_part_number_that_repeats_the_name_is_left_out(number):
    design, _ = box_design()
    design.rootComponent = NS(name="Block v3", partNumber=number, description="", occurrences=[], bRepBodies=[])
    assert "properties" not in exported(design)


def test_a_part_number_that_fusion_refuses_leaves_the_description():
    design, _ = box_design()
    design.rootComponent = Refusing(name="Block", refused=("partNumber",), description="A block", occurrences=[],
                                    bRepBodies=[])
    model = exported(design)
    assert model["properties"] == {"description": "A block"}
    assert model["warnings"] == ["Info: Block: part number: Fusion couldn't give it: 3 : no partNumber; left out"]
    assert [row["kind"] for row in model["timeline"]] == ["sketch", "extrude"]


def test_a_part_of_an_assembly_has_its_own_properties():
    design, leaf = assembly_design()
    leaf.partNumber, leaf.description = "P-7", "Leaf"
    model = exported(design)
    (part,) = model["assembly"]["documents"].values()
    assert part["properties"] == {"part_number": "P-7", "description": "Leaf"}


@pytest.mark.parametrize("stated", [
    dict(mass=.0942, density=.00785), dict(mass=.0942), dict(density=.00785)])
def test_a_body_states_its_material(stated):
    model = exported(with_material(box_design()[0], **stated))
    assert model["bodies"][0]["material"] == {"name": "Steel, Mild", "density_g_cm3": 7.85}
    assert model["warnings"] == []


@pytest.mark.parametrize("stated", [
    dict(mass=.0942, density=7.85), dict(mass=0.0), dict(density=float("nan")), dict(other=1)])
def test_a_material_without_a_certain_density_is_left_out(stated):
    model = exported(with_material(box_design()[0], **stated))
    assert "material" not in model["bodies"][0]
    assert model["warnings"] == [
        "Info: Body1: the density of its material Steel, Mild can't be told, so the material is left out"]
