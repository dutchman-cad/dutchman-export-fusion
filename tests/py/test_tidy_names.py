"""Names that begin or end in a space, which SolidCraft drops."""

import json
import subprocess

import pytest

from extract import runner, tidy_names, versions


def step_body(name, **more):
    return {"name": name, "step_text": f"STEP of '{name}'", **more}


def part(**more):
    return {
        "source": {"document": "Part "}, "timeline": [
            {"id": "t1", "name": "foo", "kind": "sketch", "texts": [{"text": "pan "}]},
            {"id": "t2", "name": "foo ", "kind": "sketch"},
            {"id": "t3", "name": "Extrude1 ", "kind": "extrude", "sketch": "t2", "body_name": "pan ", "targets": []},
            {"id": "t4", "name": "R-Pattern1", "kind": "rectangular_pattern",
             "parameters": {"bodies": ["pan "], "join": False, "body_names": ["pan", " pan"]}}],
        "bodies": [{"name": "pan "}, {"name": "pan"}, {"name": " pan"}],
        "stored": {"id": "stored", "kind": "base_step", "step_bodies": [step_body("pan "), step_body("pan")]},
        "warnings": ["ExtrudeFeature Extrude1 : a note", "Info: foo: another"], **more}


def test_names_lose_their_spaces_and_stay_apart():
    model = part()
    tidy_names.tidy(model)
    rows = model["timeline"]
    assert [row["name"] for row in rows] == ["foo", "foo (2)", "Extrude1", "R-Pattern1"]
    assert rows[2]["body_name"] == "pan (2)"
    assert rows[3]["parameters"]["bodies"] == ["pan (2)"]
    assert rows[3]["parameters"]["body_names"] == ["pan", "pan (3)"]
    assert [body["name"] for body in model["bodies"]] == ["pan (2)", "pan", "pan (3)"]
    assert rows[0]["texts"] == [{"text": "pan "}]  # what a sketch says isn't a name
    assert model["warnings"] == ["ExtrudeFeature Extrude1: a note", "Info: foo: another"]


def test_a_stored_body_is_still_found_by_the_name_in_its_file():
    model = part()
    tidy_names.tidy(model)
    assert model["stored"]["step_bodies"] == [
        {"name": "pan (2)", "label": "pan ", "step_text": "STEP of 'pan '"}, step_body("pan")]


def test_a_copy_keeps_the_label_it_has():
    model = part(stored={"kind": "base_step", "step_bodies": [step_body("pan ", label="Body1")]})
    tidy_names.tidy(model)
    assert model["stored"]["step_bodies"][0]["label"] == "Body1"


def test_a_model_without_such_names_stays_as_it_is():
    model = json.loads(json.dumps(part()).replace('pan "', 'pan"').replace('" pan', '"pan').replace('foo "', 'foo"')
                       .replace('Extrude1 ', 'Extrude1'))
    before = json.dumps(model)
    assert tidy_names.tidy(model) == {} and json.dumps(model) == before


def test_each_part_of_an_assembly_has_names_of_its_own():
    model = {"assembly": {"documents": {"c1": part(), "c2": part(bodies=[{"name": "pan "}], timeline=[], stored=None)}}}
    given = tidy_names.tidy(model)
    assert given["c1"]["pan "] == "pan (2)" and given["c2"] == {"pan ": "pan"}


def test_other_versions_use_the_same_names():
    other = {"without": ["Extrude1 "], "warnings": [], "timeline": [
        {"id": "t3_start", "name": "Extrude1  start", "kind": "base_step", "step_bodies": [
            {"name": "pan ", "same_as": {"row": "stored", "body": "pan "}}]}]}
    model = part(other=other)
    given = tidy_names.tidy(model)
    assert model["other"]["without"] == ["Extrude1"]
    assert model["other"]["timeline"][0]["step_bodies"] == [
        {"name": "pan (2)", "same_as": {"row": "stored", "body": "pan (2)"}, "label": "pan "}]
    again = {"versions": {versions.ALONE: {"warnings": [], "timeline": [
        {"id": "t4", "name": "Hole1 ", "kind": "hole", "targets": ["pan "]}]}}, "failed": {}}
    row, = tidy_names.tidy_versions(again, given)["versions"][versions.ALONE]["timeline"]
    assert (row["name"], row["targets"]) == ("Hole1", ["pan (2)"])


@pytest.mark.parametrize("name, step, answer", [
    ("Fillet1", "Fillet1", True), ("Fillet1 ", "Fillet1", True), ("Fillet1 ", "Fillet1 (2)", True),
    ("Fillet1", "Fillet1 (2)", False), ("Fillet1 ", "Fillet12", False), ("a.b ", "axb", False)])
def test_a_step_is_found_by_the_name_it_got(name, step, answer):
    assert tidy_names.same(name, step) is answer


def test_a_refused_step_is_found_again_in_fusion():
    refused = versions.Without([{"step": "t2", "name": "Fillet1"}], ["Extrude1", "Fillet1 ", "Fillet2"])
    assert [refused.takes(f"t{at}", name) for at, name in enumerate(["Extrude1", "Fillet1 ", "Fillet2"], 1)] == [
        False, True, False]
    # Two of one name after the spaces are gone: the id tells them apart.
    refused = versions.Without([{"step": "t2", "name": "Fillet1 (2)"}], ["Fillet1", "Fillet1 "])
    assert [refused.takes("t1", "Fillet1"), refused.takes("t2", "Fillet1 ")] == [False, True]


def test_the_model_is_written_with_these_names(tmp_path):
    model = part()
    runner.export_files(model, str(tmp_path / "part.solidcraft.json"), which=lambda name: None, environ={},
                        runner=lambda *a, **k: subprocess.CompletedProcess(a, 1, "", ""))
    saved, = tmp_path.glob("*model.json")
    assert '"name": "pan "' not in saved.read_text(encoding="utf-8")
