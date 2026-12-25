"""Selections that reduce exactly to one constant radius or one equal distance."""

import math

import pytest

import fakes
from extract import extract_design, formulas
from extract.common import param_value
from extract.features import Unsupported, _equal_face_chamfer, _variable_radii
from fakes import NS, obj, pt
from test_extract import _constant_set, _fillet_model, _straight_edge, _variable_set, box_design, validate
from test_fillet_faces import LEFT, TOP, TOP_EDGES, Block

EDGE = ((0, 0, 0), (0, 0, 1))
FAR = ((4, 3, 0), (4, 3, 1))


def setbacks():
    return dict(isRollingBallCorner=False, setbackVertices=[NS(
        vertex=NS(geometry=pt(0, 0, 1)), distances=[fakes.param(.1)] * 3)])


def test_equal_variable_radii_with_setbacks_become_one_constant_radius():
    edge_set = _variable_set(_straight_edge(*EDGE), .3, .3,
                             midRadii=[fakes.param(.3)], midPositions=[fakes.param(.5)])
    model = _fillet_model([edge_set], **setbacks())
    validate(model)
    entry = model["timeline"][-1]
    assert entry["kind"] == "fillet" and entry["corner"] == "g2"
    assert entry["edge_sets"] == [{"radius_mm": 3, "edges": [{"point": [0, 0, 5]}]}]
    assert entry["setbacks"] == [{"vertex": [0, 0, 10], "distance": 1}]
    assert "fillet_type" not in entry and "radius2_mm" not in entry


@pytest.mark.parametrize("variable", [False, True])
def test_equal_setback_sets_keep_each_sets_chain_and_remove_duplicate_edges(variable):
    first, far = _straight_edge(*EDGE), _straight_edge(*FAR)
    first.tangentiallyConnectedEdges.append(far)
    second = (_variable_set(far, .3, .3, isTangentChain=False) if variable else
              _constant_set([far], .3, isTangentChain=False))
    model = _fillet_model([_constant_set([first], .3, isTangentChain=True), second], **setbacks())
    validate(model)
    entry = model["timeline"][-1]
    assert entry["kind"] == "fillet" and entry["tangent_chain"] is False
    assert entry["edge_sets"] == [{"radius_mm": 3, "edges": [
        {"point": [0, 0, 5]}, {"point": [40, 30, 5]}]}]
    assert entry["setbacks"] == [{"vertex": [0, 0, 10], "distance": 1}]


def test_setback_sets_do_not_take_an_unselected_tangent_edge():
    first, far = _straight_edge(*EDGE), _straight_edge(*FAR)
    first.tangentiallyConnectedEdges.append(far)
    other = _straight_edge((4, 0, 0), (4, 0, 1))
    entry = _fillet_model([_constant_set([first], .3, isTangentChain=False),
                           _constant_set([other], .3, isTangentChain=False)], **setbacks())["timeline"][-1]
    assert entry["kind"] == "fillet"
    assert entry["edge_sets"][0]["edges"] == [{"point": [0, 0, 5]}, {"point": [40, 0, 5]}]


@pytest.mark.parametrize("other", [.3000000001, .4])
def test_setback_sets_with_different_radii_stay_refused(other):
    entry = _fillet_model([_constant_set([_straight_edge(*EDGE)], .3),
                           _constant_set([_straight_edge(*FAR)], other)], **setbacks())["timeline"][-1]
    assert entry["kind"] == "unsupported" and "several radius sets" in entry["reason"]


def test_a_different_middle_radius_still_refuses_a_setback():
    edge_set = _variable_set(_straight_edge(*EDGE), .3, .3,
                             midRadii=[fakes.param(.4)], midPositions=[fakes.param(.5)])
    entry = _fillet_model([edge_set], **setbacks())["timeline"][-1]
    assert entry["kind"] == "unsupported" and "variable radius fillet with setback" in entry["reason"]


@pytest.mark.parametrize("field", ["startRadius", "endRadius", "midRadii", "midPositions"])
@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_nonfinite_variable_values_are_refused_before_reducing_to_a_constant(field, value):
    edge_set = _variable_set(_straight_edge(*EDGE), .3, .3,
                             midRadii=[fakes.param(.3)], midPositions=[fakes.param(.5)])
    setattr(edge_set, field, [fakes.param(value)] if field.startswith("mid") else fakes.param(value))
    with pytest.raises(Unsupported, match="must be finite"):
        _variable_radii(edge_set)


def test_equal_variable_radii_with_independent_formulas_keep_no_single_formula():
    edge_set = _variable_set(_straight_edge(*EDGE), .3, .3)
    edge_set.startRadius = NS(value=.3, expression="size_a")
    edge_set.endRadius = NS(value=.3, expression="size_b")
    (_, radius), = _variable_radii(edge_set)
    assert radius == 3 and formulas.is_unstated(radius)


def face_set(block, first=.2, second=.2, **attrs):
    return obj("TwoDistancesChamferEdgeSet", edges=[block.faces[TOP]],
               distanceOne=fakes.param(first), distanceTwo=fakes.param(second), isTangentChain=False, **attrs)


def chamfer_model(edge_set, *after):
    feature = obj("ChamferFeature", edgeSets=[edge_set], cornerType=1)
    design, _ = box_design([fakes.timeline_object(feature, "Bevel"), *after])
    model = extract_design(fakes.fake_app(), design)
    validate(model)
    return model


@pytest.mark.parametrize("flipped", [False, True])
def test_equal_two_distance_chamfer_of_a_face_becomes_equal_distance(flipped):
    entry = chamfer_model(face_set(Block(), isFlipped=flipped))["timeline"][-1]
    assert entry["kind"] == "chamfer" and entry["distance_mm"] == 2
    assert sorted(entry["edges"]) == TOP_EDGES
    assert "distance2_mm" not in entry and "reference_flip" not in entry


def test_equal_face_chamfer_deduplicates_explicit_edges():
    block = Block()
    edge_set = face_set(block)
    edge_set.edges.append(block.edge(TOP, LEFT))
    assert sorted(chamfer_model(edge_set)["timeline"][-1]["edges"]) == TOP_EDGES


@pytest.mark.parametrize("second", [.20000000001, .3, math.nan, math.inf])
def test_unequal_or_nonfinite_distances_do_not_normalize_face_picks(second):
    entry = chamfer_model(face_set(Block(), second=second))["timeline"][-1]
    assert entry["kind"] == "unsupported" and "unequal sizes" in entry["reason"]


def test_equal_face_chamfer_still_refuses_a_tangent_chain_past_the_face():
    block = Block()
    edge_set = face_set(block)
    edge_set.isTangentChain = True
    block.edge(TOP, LEFT).tangentiallyConnectedEdges.append(_straight_edge(*EDGE))
    entry = chamfer_model(edge_set)["timeline"][-1]
    assert entry["kind"] == "unsupported" and "runs past that face" in entry["reason"]


def test_equal_face_chamfer_still_refuses_a_smooth_edge():
    block = Block()
    block.edge(TOP, LEFT).faces = [block.faces[TOP], block.faces[TOP]]
    # A seam is skipped, but two different tangent faces are refused.
    smooth = obj("BRepFace", evaluator=block.faces[TOP].evaluator)
    block.edge(TOP, LEFT).faces[1] = smooth
    entry = chamfer_model(face_set(block))["timeline"][-1]
    assert entry["kind"] == "unsupported" and "smooth edge" in entry["reason"]


def test_equal_face_distances_with_independent_formulas_keep_no_single_formula():
    edge_set = face_set(Block())
    edge_set.distanceOne = NS(value=.2, expression="size_a")
    edge_set.distanceTwo = NS(value=.2, expression="size_b")
    assert formulas.is_unstated(param_value(_equal_face_chamfer(edge_set).distance))


def test_a_failed_distance_read_keeps_its_error_and_does_not_stop_the_next_step():
    class Broken(NS):
        @property
        def distanceTwo(self):
            raise RuntimeError("distance read failed")

    bad = Broken(objectType="adsk::fusion::TwoDistancesChamferEdgeSet", edges=[Block().faces[TOP]],
                 distanceOne=fakes.param(.2))
    good = obj("ChamferFeature", edgeSets=[obj("EqualDistanceChamferEdgeSet", edges=[_straight_edge(*FAR)],
                                             distance=fakes.param(.1), isTangentChain=False)], cornerType=1)
    refused, kept = chamfer_model(bad, fakes.timeline_object(good, "Later"))["timeline"][-2:]
    assert refused["kind"] == "unsupported" and "distance read failed" in refused["reason"]
    assert kept["kind"] == "chamfer" and kept["name"] == "Later"
