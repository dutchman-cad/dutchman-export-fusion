"""User parameters that hold no length, angle, or plain number."""

import pytest

import fakes
from extract import extract_design
from fakes import NS
from test_extract import box_design, validate


class Text(NS):
    """A text parameter. Fusion raises for its value."""

    @property
    def value(self):
        raise RuntimeError("3 : the parameter is a text parameter")


def rows(*user):
    design, _ = box_design()
    design.userParameters = list(design.userParameters) + list(user)
    design.allParameters = list(design.allParameters) + list(user)
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model["parameters"], model["warnings"]


def exported(*user):
    found, notes = rows(*user)
    return [row["name"] for row in found], notes


@pytest.mark.parametrize("stated", ["'left'", '"left side"'])
def test_a_text_parameter_is_exported_with_its_text(stated):
    found, notes = rows(Text(name="Label", expression=stated, unit="", comment="which side"))
    assert found[1:] == [{"name": "Label", "kind": "user", "expression": stated, "unit": "", "quantity": "text",
                          "comment": "which side"}]
    assert notes == []


def test_a_favorite_is_marked():
    found, _ = rows(NS(name="Count", expression="3", unit="", value=3.0, comment="how many", isFavorite=True),
                    NS(name="Other", expression="3", unit="", value=3.0, comment="", isFavorite=False))
    assert [(row.get("comment"), row.get("favorite")) for row in found] == [
        (None, None), ("how many", True), (None, None)]


@pytest.mark.parametrize("stated", ["'left' + Side", "'it''s'", "Side", ""])
def test_a_text_parameter_leaves_the_others(stated):
    names, notes = exported(Text(name="Label", expression=stated, unit="", comment=""),
                            NS(name="Count", expression="3", unit="", value=3.0, comment=""))
    assert names == ["L", "Count"]
    assert notes == ["Info: parameter Label: it holds no number, such as a text parameter; left out"]


@pytest.mark.parametrize("unit", ["mm^2", "kg", "mm/s"])
def test_a_parameter_in_another_unit_is_left_out_by_name(unit):
    names, notes = exported(NS(name="Other", expression="L * 2", unit=unit, value=.5, comment=""))
    assert names == ["L"]
    assert notes == [f"Info: parameter Other: a parameter in {unit} can't be exported; left out"]
