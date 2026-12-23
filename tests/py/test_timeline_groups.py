"""Steps inside a closed timeline group, and steps behind the timeline marker."""

import pytest

import fakes
from extract import extract_design
from extract.runner import extract_preserving_design
from test_assembly import assembly_design, linked_fixture
from test_extract import box_design


def grouped(design, first, last, **flags):
    entries = [design.timeline.item(i) for i in range(design.timeline.count)]
    design.timeline = fakes.GroupedTimeline(entries, first, last, **flags)
    return design


def kinds(model):
    return [row["kind"] for row in model["timeline"]]


def test_the_steps_of_a_closed_group_are_exported():
    design = grouped(box_design()[0], 0, 1)
    assert (design.timeline.count, design.timeline.markerPosition) == (1, 1)
    model = extract_preserving_design(fakes.fake_app(), design)
    assert kinds(model) == ["sketch", "extrude"]
    assert model["warnings"] == []
    assert design.timeline.group.isCollapsed is True
    assert (design.timeline.count, design.timeline.markerPosition) == (1, 1)


def test_the_group_is_closed_again_after_an_error():
    design = grouped(box_design()[0], 0, 1)

    def fail(app, design):
        raise ValueError("stopped")
    with pytest.raises(ValueError, match="stopped"):
        extract_preserving_design(fakes.fake_app(), design, fail)
    assert design.timeline.group.isCollapsed is True


def test_a_group_that_was_open_stays_open():
    design = grouped(box_design()[0], 0, 1)
    design.timeline.group.isCollapsed = False
    assert kinds(extract_preserving_design(fakes.fake_app(), design)) == ["sketch", "extrude"]
    assert design.timeline.group.isCollapsed is False


@pytest.mark.parametrize("make", [lambda: box_design()[0], lambda: assembly_design()[0]])
def test_a_group_that_stays_closed_stops_the_export_by_name(make):
    design = grouped(make(), 0, 1, stuck=True)
    with pytest.raises(ValueError, match="group Group1 is collapsed, so its steps can't be read. Expand it"):
        extract_preserving_design(fakes.fake_app(), design)


def test_an_assembly_keeps_the_steps_of_a_closed_group():
    expected = extract_design(fakes.fake_app(), assembly_design()[0])["assembly"]["documents"]
    model = extract_preserving_design(fakes.fake_app(), grouped(assembly_design()[0], 0, 1))
    assert {key: kinds(part) for key, part in model["assembly"]["documents"].items()} == {
        key: kinds(part) for key, part in expected.items()}


def test_a_linked_design_keeps_the_steps_of_a_closed_group():
    host, _, linked = linked_fixture()
    linked.timeline = fakes.GroupedTimeline(linked.timeline.entries, 0, 1)
    model = extract_design(fakes.fake_app(), host)
    assert kinds(model["assembly"]["documents"]["c1"]) == ["sketch", "extrude"]
    assert linked.timeline.group.isCollapsed is True  # nothing of a linked design is changed
