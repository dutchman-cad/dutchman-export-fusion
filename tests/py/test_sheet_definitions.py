"""Hems and contour flanges as Fusion's own objects describe them."""

import pytest

import fakes
from extract import extract_design
from fakes import NS, obj
from test_extract import box_design, validate


def last(step, name):
    design, _ = box_design([fakes.timeline_object(step, name)])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model["timeline"][-1]


@pytest.mark.parametrize("number, kind", list(enumerate(
    ["flat hem", "open hem", "rolled hem", "teardrop hem", "rope hem", "double hem"], 1)))
def test_a_hem_is_refused_with_its_kind(number, kind):
    entry = last(obj("HemFeature", definitionType=number, definition=NS()), "Hem1")
    assert entry["kind"] == "unsupported"
    assert entry["reason"].startswith(f"HemFeature Hem1: {kind}: ")


@pytest.mark.parametrize("direction, words", [(0, "to one side"), (1, "to two sides"), (2, "symmetric")])
def test_a_contour_flange_is_refused_with_its_direction(direction, words):
    definition = obj("ContourFlangeFeatureDefinition", direction=direction, orientation=0, profiles=[],
                     distance=fakes.param(2))
    entry = last(obj("FlangeFeature", definitionType=3, definition=definition), "Flange1")
    assert entry["kind"] == "unsupported"
    assert f"contour flange {words}: which side of its profile" in entry["reason"]
