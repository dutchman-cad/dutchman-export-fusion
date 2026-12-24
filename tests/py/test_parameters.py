"""User parameters that hold no length, angle, or plain number, and the step sizes that follow one."""

import copy
import json
import math

import pytest

import fakes
from extract import extract_design, features, flange_options, formulas
from extract.common import Context
from fakes import NS
from test_extract import box_design, validate


class Text(NS):
    """A text parameter. Fusion raises for its value."""

    @property
    def value(self):
        raise RuntimeError("3 : the parameter is a text parameter")


def exported(*user):
    design, _ = box_design()
    design.userParameters = list(design.userParameters) + list(user)
    design.allParameters = list(design.allParameters) + list(user)
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return [row["name"] for row in model["parameters"]], model["warnings"]


def test_a_text_parameter_leaves_the_others():
    names, notes = exported(Text(name="Label", expression="'left'", unit="", comment=""),
                            NS(name="Count", expression="3", unit="", value=3.0, comment=""))
    assert names == ["L", "Count"]
    assert notes == ["Info: parameter Label: it holds no number, such as a text parameter; left out"]


@pytest.mark.parametrize("unit", ["mm^2", "kg", "mm/s"])
def test_a_parameter_in_another_unit_is_left_out_by_name(unit):
    names, notes = exported(NS(name="Other", expression="L * 2", unit=unit, value=.5, comment=""))
    assert names == ["L"]
    assert notes == [f"Info: parameter Other: a parameter in {unit} can't be exported; left out"]


# The formulas of step sizes


def sized(value, text):
    """A dimension of a step, as Fusion gives it: its value in cm or radians, and its text."""
    return NS(value=value, expression=text)


def steps_of(*extra, **extrude):
    """The rows of a box whose extrude has other attributes, and of more steps after it."""
    design, _ = box_design([fakes.timeline_object(step, f"Step{i}") for i, step in enumerate(extra, 1)])
    for name, value in extrude.items():
        setattr(design.timeline.item(1).entity, name, value)
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model["timeline"][1:], model["warnings"]


def distance(value, text):
    return {"extentDefinition": fakes.obj("DistanceExtentDefinition", distance=sized(value, text))}


@pytest.mark.parametrize("text", ["10 mm", "1.0", "1e1 mm", ".5 in + 2 mm", "-(1 cm)", ""])
def test_a_size_without_a_parameter_has_no_formula(text):
    (row,), _ = steps_of(**distance(1.0, text))
    assert "formulas" not in row


def test_the_distance_of_an_extrude_keeps_its_formula():
    (row,), _ = steps_of(**distance(1.0, "L / 4"))
    assert row["extent"]["distance_mm"] == 10.0
    assert row["formulas"] == {"extent.distance_mm": "L / 4"}


def test_a_distance_to_the_other_side_turns_its_sign():
    (row,), _ = steps_of(**distance(-1.0, "-L / 4"))
    assert row["extent"] == {"type": "distance", "distance_mm": 10.0, "direction": "negative"}
    assert row["formulas"] == {"extent.distance_mm": "-(-L / 4)"}


def test_half_of_a_symmetric_length_is_doubled():
    (row,), _ = steps_of(extentDefinition=fakes.obj(
        "SymmetricExtentDefinition", distance=sized(0.5, "L / 8"), isFullLength=False))
    assert row["extent"]["distance_mm"] == 10.0
    assert row["formulas"] == {"extent.distance_mm": "(L / 8) * 2"}


def test_two_sides_that_run_the_same_way_start_at_the_nearer_one():
    # From 5 to 15 mm: the start is the second distance with its sign turned.
    (row,), _ = steps_of(
        hasTwoExtents=True, taperAngleOne=fakes.param(0.0), taperAngleTwo=fakes.param(0.0),
        extentOne=fakes.obj("DistanceExtentDefinition", distance=sized(1.5, "L * 0.375")),
        extentTwo=fakes.obj("DistanceExtentDefinition", distance=sized(-0.5, "-5 mm")))
    assert (row["start_offset_mm"], row["extent"]["distance_mm"]) == (5.0, 10.0)
    assert row["formulas"] == {"extent.distance_mm": "(L * 0.375) + (-5 mm)"}


def test_an_angle_and_a_start_keep_their_formulas():
    (row,), _ = steps_of(**distance(1.0, "10 mm"), taperAngle=sized(math.radians(5), "lean / 2"),
                         startExtent=fakes.obj("OffsetStartDefinition", offset=sized(0.3, "gap")))
    assert row["taper_deg"] == pytest.approx(5)
    assert row["formulas"] == {"taper_deg": "lean / 2", "start_offset_mm": "gap"}


def test_a_fillet_keeps_its_formula():
    edge = NS(pointOnEdge=fakes.pt(2, 0, 1))
    fillet = fakes.obj("FilletFeature", edgeSets=[
        fakes.obj("ConstantRadiusFilletEdgeSet", radius=sized(0.5, "wall"), edges=[edge])])
    (_, row), _ = steps_of(fillet)
    assert row["formulas"] == {"edge_sets.0.radius_mm": "wall"}


def test_a_formula_follows_the_calculation():
    size = formulas.read(sized(4.0, "L"), 4.0)
    assert size == 4.0
    assert json.dumps([size, formulas.Count(3, "n", True)]) == "[4.0, 3]"
    assert copy.deepcopy(size).formula == "L"
    cases = {
        "L": abs(size), "-(L)": -size, "(L) / 2": size / 2, "(L) * 3": 3 * size, "-(L) / 4": size * -0.25,
        "(L) * 1.5": size / 2 * 3, "(L) + (-(L))": size - size,
    }
    for text, value in cases.items():
        assert value.formula == text
    assert (size / 3 * 3).formula == "L"
    assert abs(-size).formula == "L"
    # Nothing added changes nothing, and nothing is left of nothing times it.
    assert (0.0 + size).formula == (size - 0).formula == "L"
    assert not isinstance(size * 0, formulas.Size)


def test_a_size_mixed_with_a_measured_number_only_knows_that_it_had_a_formula():
    size = formulas.read(sized(4.0, "L"), 4.0)
    for value in (size + 1.5, 1.5 - size, size * size, -(size + 1.5)):
        assert value.formula == ""
        assert formulas.is_unstated(value)
    # A size without a parameter leaves nothing behind.
    plain = formulas.read(sized(4.0, "40 mm"), 4.0)
    assert type(plain + 1.5) is float
    assert (plain + size).formula == "(40 mm) + (L)"


def test_sizes_that_are_equal_by_chance_have_no_common_formula():
    wall, other = formulas.read(sized(.2, "wall"), .2), formulas.read(sized(.2, "rim"), .2)
    assert formulas.only([wall, formulas.read(sized(.2, "wall"), .2)]).formula == "wall"
    assert formulas.is_unstated(formulas.only([wall, other]))
    assert formulas.is_unstated(formulas.only([wall, .2]))
    assert formulas.only([.2, .2]) == .2


def test_a_number_of_copies_keeps_its_formula_unless_the_pattern_is_symmetric():
    count = features._pattern_count(sized(4.0, "n + 1"))
    assert (count, count.formula, list(range(count))) == (4, "n + 1", [0, 1, 2, 3])
    assert type(features._pattern_count(sized(4.0, "4"))) is int
    ctx = Context()
    assert type(formulas.fixed_count(count, "Pattern1", ctx)) is int
    assert ctx.warnings == ["Info: Pattern1: its number of copies follows a formula in Fusion, which a symmetric "
                            "pattern can't keep; it's exported as a number"]


def test_only_sizes_are_stated_and_not_coordinates():
    size = formulas.read(sized(4.0, "L"), 4.0)
    rows = [{"kind": "rectangular_pattern", "parameters": {"spacing1": size, "dir1": [size, 0, 0]}, "_check": size},
            {"kind": "scale", "parameters": {"factors": [1.0, size, 1.0]}},
            {"kind": "shell", "suppressed": True, "thickness_mm": size}]
    formulas.state(rows)
    assert [row.get("formulas") for row in rows] == [
        {"parameters.spacing1": "L"}, {"parameters.factors.1": "L"}, None]


def raised_box(offset, text, base="xYConstructionPlane", **extrude):
    """The sketch row and the notes of a box drawn on a plane that is offset from another one."""
    design, sketch = box_design()
    origins = {name: fakes.obj("ConstructionPlane", token=name)
               for name in ("xYConstructionPlane", "xZConstructionPlane", "yZConstructionPlane")}
    sketch.transform = fakes.transform((0, 0, offset), (1, 0, 0), (0, 1, 0), (0, 0, 1))
    sketch.parentComponent = NS(**origins)
    sketch.referencePlane = fakes.obj("ConstructionPlane", token="raised", definition=fakes.obj(
        "ConstructionPlaneOffsetDefinition", offset=sized(abs(offset), text),
        planarEntity=origins.get(base) or fakes.obj("BRepFace", token=base)))
    for name, value in extrude.items():
        setattr(design.timeline.item(1).entity, name, value)
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model["timeline"][0]


def test_a_sketch_follows_the_offset_of_its_plane():
    row = raised_box(2.0, "L / 2")
    assert row["plane"]["offset_mm"] == 20.0
    assert row["formulas"] == {"plane.offset_mm": "L / 2"}
    # A plane that faces the other way than SolidCraft's.
    assert raised_box(-2.0, "L / 2")["formulas"] == {"plane.offset_mm": "-(L / 2)"}
    assert "formulas" not in raised_box(2.0, "20 mm")


def test_a_sketch_offset_from_a_face_does_not_follow():
    assert raised_box(2.0, "L / 2", base="face")["formulas"] == {"plane.offset_mm": ""}


def test_a_sketch_stays_where_a_step_measures_from_it():
    sketch = {"id": "s1", "kind": "sketch", "plane": {"offset_mm": formulas.read(sized(4.0, "L"), 4.0)},
              "dimensions": [{"value": formulas.read(sized(4.0, "L"), 4.0)}]}
    assert formulas.state([dict(sketch)])[0]["formulas"] == {"plane.offset_mm": "L"}
    assert formulas.state([dict(sketch)], {"s1"})[0]["formulas"] == {"plane.offset_mm": ""}
    base = fakes.obj("ConstructionPlane", token="low", geometry=fakes.obj(
        "Plane", origin=fakes.pt(0, 0, 1.0), normal=fakes.pt(0, 0, 1)))
    row = raised_box(2.0, "L / 2", startExtent=fakes.obj("FromEntityStartDefinition", entity=base))
    assert row["formulas"] == {"plane.offset_mm": ""}


def test_a_sketch_put_elsewhere_no_longer_follows():
    row = {"id": "s1", "kind": "sketch", "plane": {"offset_mm": formulas.read(sized(4.0, "L"), 4.0)}}
    formulas.fix_plane(row, {"origin": [0, 0, 7]})
    assert formulas.state([row]) == [
        {"id": "s1", "kind": "sketch", "plane": {"origin": [0, 0, 7]}, "formulas": {"plane.offset_mm": ""}}]


def test_a_shifted_flange_keeps_its_angle_and_radius_as_numbers():
    angle, radius = formulas.read(sized(1.0, "lean"), 1.0), formulas.read(sized(2.0, "bend"), 2.0)
    entry = {"kind": "sheet_flange", "_width": {"radius": 2.0, "thickness": 1.0},
             "parameters": {"angle": angle, "radius": radius, "height": formulas.read(sized(9.0, "L"), 9.0)}}
    flange_options.place("Flange1", flange_options.TANGENT_TO_SIDE, 1.0, entry)
    del entry["_width"]
    assert entry["parameters"]["offset"] != 0  # it only fits this angle and this radius
    assert formulas.state([entry])[0]["formulas"] == {
        "parameters.angle": "", "parameters.radius": "", "parameters.height": "L"}
