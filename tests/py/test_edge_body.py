"""The body of a round or chamfer, where another body has an edge at the same place."""

import pytest

from extract import features
from fakes import NS, obj


def body(name):
    return obj("BRepBody", name=name)


def feature(*owners):
    edges = [obj("BRepEdge", body=owner) for owner in owners]
    return obj("FilletFeature", edgeSets=[NS(edges=edges)])


def fillet(*points):
    return {"kind": "fillet", "edge_sets": [{"radius_mm": 1, "edges": [{"point": list(point)} for point in points]}]}


@pytest.fixture
def pocket(monkeypatch):
    """A plate with the tool that cut its pocket still in place. The tool touches it at x = 10 mm."""
    plate, tool = body("Plate"), body("Tool")
    monkeypatch.setattr(features, "part_bodies", lambda *_: [plate, tool])
    monkeypatch.setattr(features, "on_body", lambda at, point: at is plate or point[0] == 1)
    return plate, tool


def test_a_shared_edge_names_its_body(pocket):
    plate, _ = pocket
    row = {**fillet((20, 0, 0), (10, 0, 0)), "other_ways": [{"steps": [fillet((10, 0, 0)), {"kind": "sketch"}]}],
           "_more_steps": [{"kind": "chamfer", "edges": [[10, 5, 0]]}, {"kind": "chamfer", "edges": [[20, 5, 0]]}]}
    features.name_edge_body(row, feature(plate, plate), {"Plate", "Tool"}, NS())
    assert row["body"] == "Plate" == row["other_ways"][0]["steps"][0]["body"]
    assert [step.get("body") for step in row["_more_steps"]] == ["Plate", None]
    assert "body" not in row["other_ways"][0]["steps"][1]


def test_an_edge_of_one_body_stays_as_it_was(pocket):
    row = fillet((20, 0, 0))
    features.name_edge_body(row, feature(pocket[0]), {"Plate", "Tool"}, NS())
    assert "body" not in row


@pytest.mark.parametrize("known, both", [({"Tool"}, False), ({"Plate", "Tool"}, True)])
def test_an_unknown_body_or_two_bodies_are_not_guessed(pocket, known, both):
    row = fillet((10, 0, 0))
    features.name_edge_body(row, feature(*(pocket if both else pocket[:1])), known, NS())
    assert "body" not in row
