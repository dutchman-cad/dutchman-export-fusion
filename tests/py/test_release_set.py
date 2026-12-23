"""What may stand in tests/release, a folder of real exports in a public repository."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_release_set", ROOT / "scripts" / "check-release-set.py")
release_set = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_set)


def row(kind, name, **more):
    return {"id": name, "kind": kind, "name": name, "suppressed": False, **more}


def design(*timeline, **more):
    return {"schema": "dutchman-export.model/1", "units": "mm", "parameters": [], "bodies": [], "warnings": [],
            "source": {"app": "fusion", "app_version": "1", "document": "Untitled"},
            "timeline": list(timeline) or [row("sketch", "Sketch1"), row("extrude", "Extrude1")], **more}


@pytest.fixture
def check(tmp_path, capsys):
    """Check a folder with this one design; return the exit code and the output."""
    def run(model, table=None):
        (tmp_path / "part.model.json").write_text(json.dumps(model), encoding="utf-8")
        (tmp_path / "steps.json").write_text(json.dumps({"part": 1} if table is None else table), encoding="utf-8")
        return release_set.main([str(tmp_path)]), capsys.readouterr().out
    return run


def test_the_set_is_clean_and_its_table_is_right(capsys):
    code = release_set.main([])
    assert (code, capsys.readouterr().out) == (0, "Release set: 0 problems\n")


def test_every_file_of_the_set_fits_the_schema():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((ROOT / "model-schema" / "model.schema.json").read_text(encoding="utf-8"))
    files = sorted(release_set.FOLDER.glob("*.model.json"))
    assert files
    validator = jsonschema.validators.validator_for(schema)(schema)
    for path in files:
        validator.validate(json.loads(path.read_text(encoding="utf-8")))


def test_a_clean_design_passes(check):
    notes = ["(Unsaved)/Chamfer1: kept as stored geometry", "Info: (Unsaved)/ lid:1: skipped", "in and/or out"]
    step = "FILE_NAME(\n/* name */ '0.step',\n/* author */ (''),\n/* organization */ (''),\n"
    model = design(row("base_step", "Part", step_bodies=[{"name": "Body1", "step_text": step}]), warnings=notes)
    assert check(model, {"part": 0}) == (0, "Release set: 0 problems\n")


@pytest.mark.parametrize("text,what", [
    ("saved in /home/someone/part.f3d", "a path"),
    ("/tmp", "a path"),
    ("~/part.f3d", "a path"),
    ("C:\\Users\\someone\\part.f3d", "a path"),
    ("d:/parts/lid.step", "a path"),
    ("\\\\server\\share", "a path"),
    ("file:part.f3d", "a path"),
    ("ask someone@example.com", "an e-mail address"),
    ("https://example.com/part", "a web address"),
    ("urn:adsk.wipprod:dm.lineage:abc", "a web address"),
    ("0f8fad5b-d9cb-469f-a165-70867728950e", "an id"),
])
def test_private_text_fails_wherever_it_stands(check, text, what):
    for model in (design(warnings=[text]), design(row("extrude", text)),
                  design(assembly={"documents": {"c1": design(row("extrude", text))}, "occurrences": [], "refusals": []})):
        code, out = check(model)
        assert code == 1 and f"part.model.json: {what} at " in out


def test_a_name_in_a_step_header_fails(check):
    step = "/* author */ ('Someone'),\n/* organization */ (''),\n"
    code, out = check(design(row("base_step", "Part", step_bodies=[{"name": "Body1", "step_text": step}])), {"part": 0})
    assert code == 1 and "a person or a company in the STEP header" in out


@pytest.mark.parametrize("model,where", [
    (design(owner="x"), "'owner' in model"),
    (design(source={"app": "fusion", "app_version": "1", "document": "Untitled", "user": "x"}), "'user' in source"),
    (design(bodies=[{"name": "Body1", "token": "x"}]), "'token' in bodies"),
    (design(row("extrude", "Extrude1", extent={"type": "distance", "folder": "x"})), "'folder' in step Extrude1"),
    (design(assembly={"documents": {"c1": design()}, "refusals": [],
                      "occurrences": [{"name": "a", "children": [{"name": "b", "data_id": "x"}]}]}),
     "'data_id' in occurrence"),
])
def test_a_key_that_nobody_looked_at_fails(check, model, where):
    code, out = check(model)
    assert code == 1 and f"unexpected key {where}" in out


def test_a_saved_design_fails(check):
    code, out = check(design(source={"app": "fusion", "app_version": "1", "document": "Lid v3"}))
    assert code == 1 and "saved under a name" in out


def test_a_step_that_became_stored_geometry_fails(check):
    stored = design(row("base_step", "Part", step_bodies=[]))
    code, out = check(stored)
    assert code == 1 and "0 real steps, but steps.json says 1" in out


def test_only_steps_that_shape_a_body_and_are_built_count(check):
    part = design(row("sketch", "Sketch1"), row("extrude", "Extrude1"), row("construction_plane", "Plane1"),
                  {**row("fillet", "Fillet1"), "suppressed": True}, row("unsupported", "Loft1"), row("hole", "Hole1"))
    assert release_set.real_steps(part) == 2
    both = design(assembly={"documents": {"c1": part, "c2": design()}, "occurrences": [], "refusals": []})
    assert release_set.real_steps(both) == 3


@pytest.mark.parametrize("table,problem", [
    ({}, "1 real steps, but steps.json says nothing"),
    ({"part": 1, "gone": 2}, "steps.json: no file for gone"),
])
def test_the_table_names_exactly_the_files(check, table, problem):
    code, out = check(design(), table)
    assert code == 1 and problem in out


def test_a_set_that_is_too_large_fails(check, monkeypatch):
    monkeypatch.setattr(release_set, "MAX_BYTES", 100)
    code, out = check(design())
    assert code == 1 and "keep it under 100" in out
