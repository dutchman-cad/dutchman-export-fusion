"""Rule fillets, which hold faces or features and no edge sets, and full round fillets."""

import pytest

import fakes
from extract import extract_design
from extract.start_shape import used_bodies
from fakes import NS, obj
from test_extract import box_design, validate
from test_fillet_faces import (BACK, BOTTOM, FRONT, LEFT, R, TOP, TOP_EDGES, Block, fusion, points,  # noqa: F401
                               rounded_top)


def settings(every=(), one=(), two=(), **change):
    return NS(**{**dict(ruleType=0 if every else 1, topologyType=0, isConstantRadius=True, radius=fakes.param(R),
                        facesOrFeatures=list(every), facesOrFeaturesOne=list(one), facesOrFeaturesTwo=list(two)),
                 **change})


def step(rule, made, suppressed=False, **attrs):
    """What a rule fillet comes over as. Its faces are only there just after the step."""
    holder = []

    class Fillet(NS):
        @property
        def faces(self):
            return made if holder[0].timeline.markerPosition == 3 else []
    fillet = Fillet(**{**dict(objectType="adsk::fusion::FilletFeature", entityToken="rule", name="Rule1",
                              filletFeatureType=1, ruleFilletSettings=rule, edgeSets=None), **attrs})
    holder.append(box_design([fakes.timeline_object(fillet, "Rule1", suppressed)])[0])
    model = extract_design(fakes.fake_app(), holder[0])
    validate(model)
    return model["timeline"][-1]


def test_all_edges_of_a_face():
    block = Block()
    entry = step(settings([block.faces[TOP]]), rounded_top(block))
    assert (entry["kind"], entry["tangent_chain"], entry["edge_sets"][0]["radius_mm"]) == ("fillet", False, 2)
    assert points(entry) == TOP_EDGES


def test_only_the_edges_between_two_sides():
    block = Block()
    entry = step(settings(one=[block.faces[TOP]], two=[block.faces[LEFT], block.faces[BOTTOM]]),
                 [block.round(TOP, LEFT)])
    assert points(entry) == [[0, 15, 10]]


@pytest.mark.parametrize("change, attrs, why", [
    (dict(topologyType=1), {}, "only the edges that stick out"),
    (dict(isConstantRadius=False, radius=None), {}, "two different offsets"),
    ({}, dict(ruleFilletSettings=None), "Fusion doesn't give its settings"),
    ({}, dict(suppressed=True), "the step is suppressed"),
    ({}, dict(filletFeatureType=2), "full round fillet"),
])
def test_rules_that_are_refused_by_name(change, attrs, why):
    block = Block()
    entry = step(settings([block.faces[TOP]], **change), rounded_top(block), **attrs)
    assert entry["kind"] == "unsupported"
    assert entry["reason"].startswith("FilletFeature Rule1: ")
    assert why in entry["reason"]


def test_a_rule_whose_result_rounds_less_is_refused():
    block = Block()
    entry = step(settings([block.faces[TOP]]), [block.round(TOP, side) for side in (LEFT, FRONT, BACK)])
    assert "was rounded" in entry["reason"]


def test_two_sides_without_an_edge_between_them():
    block = Block()
    entry = step(settings(one=[block.faces[TOP]], two=[block.faces[BOTTOM]]), [])
    assert "no edge lies between them" in entry["reason"]


def test_the_body_of_a_rule_fillet_is_the_one_of_its_faces():
    block = Block()
    for rule in (settings([block.faces[TOP]]), settings(one=[block.faces[TOP]], two=[])):
        fillet = obj("FilletFeature", filletFeatureType=1, ruleFilletSettings=rule, edgeSets=None)
        assert used_bodies(fillet, {"kind": "fillet"}) == [block.body]
