"""A placement can lose its component in Fusion. Its name is all that is left, and allOccurrences raises for the whole design."""

from types import SimpleNamespace as NS

import fakes
import pytest
from test_assembly import assembly_design, occurrence
from test_extract import validate

from extract import extract_design, features
from extract.common import placed_occurrences
from extract.linked import made_above
from extract.runner import has_linked, placements
from extract.screen_colors import ScreenColors


class Broken:
    """As Fusion 2707 answers: the name and the light bulb can be read, the rest raises."""
    name, isLightBulbOn, isReferencedComponent, objectType = "Gone:1", True, False, "adsk::fusion::Occurrence"

    def _raise(self):
        raise RuntimeError("2 : InternalValidationError : path")

    component = transform2 = fullPathName = isGrounded = childOccurrences = timelineObject = property(_raise)


class Root(NS):
    @property
    def allOccurrences(self):
        raise RuntimeError("2 : InternalValidationError : occ")


def below(parent, *children):
    """Fusion lists the readable placements below one, and leaves a broken one out."""
    parent.childOccurrences = list(children)
    return parent


def design_with_a_broken_placement():
    design, leaf = assembly_design()
    first, second = design.rootComponent.occurrences
    root = Root(**vars(design.rootComponent))
    root.occurrences = [below(first), Broken(), below(second)]
    root.parentDesign = design
    design.rootComponent = design.allComponents[0] = root
    return design, leaf


def names(rows):
    return [row["name"] for row in rows]


def test_the_rest_of_the_design_is_exported_and_the_broken_placement_named():
    design, _ = design_with_a_broken_placement()
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    assembly = model["assembly"]
    assert names(assembly["occurrences"]) == ["Block:1", "Block:2"]
    refusal, = assembly["refusals"]
    assert "Root/Occurrence Gone:1" in refusal and "lost its component" in refusal


def test_a_broken_placement_inside_a_subassembly_is_named_too():
    design, leaf = design_with_a_broken_placement()
    root = design.rootComponent
    inner = occurrence("Block:1", leaf)
    group = NS(name="Group", entityToken="group", bRepBodies=[], occurrences=[inner, Broken()])
    root.occurrences = [below(occurrence("Group:1", group), below(inner))]
    design.allComponents = [root, group, leaf]
    assembly = extract_design(fakes.fake_app(), design)["assembly"]
    row, = assembly["occurrences"]
    assert names(row["children"]) == ["Block:1"]
    refusal, = assembly["refusals"]
    assert "Group/Occurrence Gone:1" in refusal


def test_the_positions_of_the_others_are_still_watched():
    design, _ = design_with_a_broken_placement()
    assert [found.name for found, *_ in placements(design)] == ["Block:1", "Block:2"]


def test_placements_at_every_level_are_found():
    design, leaf = design_with_a_broken_placement()
    deep = below(occurrence("Block:3", leaf))
    design.rootComponent.occurrences.append(below(occurrence("Group:1", leaf), deep))
    assert names([vars(o) for o in placed_occurrences(design.rootComponent)]) == ["Block:1", "Block:2", "Group:1", "Block:3"]


def test_fusions_own_list_is_used_when_it_can_be_read():
    listed = [NS(name="Block:1")]
    assert placed_occurrences(NS(allOccurrences=listed, occurrences=[])) == listed
    assert placed_occurrences(None) == [] and placed_occurrences(NS()) == []


def test_linked_parts_are_still_noticed():
    design, _ = design_with_a_broken_placement()
    assert has_linked(design)


def test_a_move_reference_that_cannot_be_read_is_not_taken_for_the_only_component():
    design, _ = design_with_a_broken_placement()
    assert features._has_occurrences(NS(parentComponent=NS(parentDesign=design)))


def test_the_component_above_is_found_beside_a_broken_placement():
    design, leaf = design_with_a_broken_placement()
    assert made_above(design, design.timeline, {}, leaf) is None  # two placements, but no error


def test_the_colors_on_screen_are_read_from_the_other_placements():
    design, _ = design_with_a_broken_placement()
    first = design.rootComponent.occurrences[0]
    first.fullPathName, first.assemblyContext = "Block:1", None
    design.rootComponent.occurrences[2].fullPathName = "Block:2"
    colors = ScreenColors.__new__(ScreenColors)
    colors._design, colors._files, colors._single = design, {}, 0
    colors._file = lambda key, geometry, inside: (key, geometry, inside)
    assert colors._file_of(first) == (("Block:1",), first, [first])
