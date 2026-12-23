"""Faces that have an appearance of their own."""

import fakes
from extract import extract_design
from fakes import NS
from test_extract import box_design


def notes(*looks):
    design, _ = box_design()
    design.allComponents[0].bRepBodies[0].faces = [NS(appearance=NS(name=name)) for name in looks]
    return extract_design(fakes.fake_app(), design)["warnings"]


def test_a_body_with_differently_colored_faces_is_named():
    assert notes("Steel", "Steel", "Paint - Red") == [
        "Info: Body1: some of its faces have an appearance of their own; a body rebuilt from its steps gets one color"]


def test_faces_that_look_alike_get_no_note():
    assert notes("Steel", "Steel") == []
