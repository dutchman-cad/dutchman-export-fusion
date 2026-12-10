import json
from types import SimpleNamespace as NS

from extract import runner


def test_model_path_sits_next_to_the_script():
    assert runner.model_path_for("/x/part.solidcraft.json") == "/x/part.model.json"
    assert runner.model_path_for("/x/part.json") == "/x/part.model.json"


def test_without_the_program_only_the_model_is_written(tmp_path):
    script = str(tmp_path / "part.solidcraft.json")
    result = runner.export_files({"a": 1}, script, environ={}, which=lambda name: None)
    assert result["emitted"] is False
    assert json.load(open(result["model_path"])) == {"a": 1}
    assert "not found" in result["messages"][0]


def test_emit_then_validate_are_run_in_order(tmp_path):
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        return NS(returncode=0, stdout="", stderr="")

    paths = {"dutchman-export-fusion": "/bin/dxf", "solidcraft-cli": "/bin/scc"}
    script = str(tmp_path / "part.solidcraft.json")
    result = runner.export_files({}, script, runner=fake_run, environ={}, which=paths.get)
    assert result["emitted"] is True and result["validated"] is True
    assert calls[0][:2] == ["/bin/dxf", "emit"]
    assert calls[1][:2] == ["/bin/dxf", "validate"]
    assert calls[1][-2:] == ["--solidcraft-cli", "/bin/scc"]


def test_validate_is_skipped_without_solidcraft_cli(tmp_path):
    def fake_run(args, **kwargs):
        return NS(returncode=0, stdout="", stderr="warning: x skipped\n")

    script = str(tmp_path / "part.solidcraft.json")
    result = runner.export_files({}, script, runner=fake_run, environ={},
                                 which={"dutchman-export-fusion": "/bin/dxf"}.get)
    assert result["emitted"] is True and result["validated"] is None
    assert "warning: x skipped" in result["messages"]


def test_a_failed_emit_is_reported(tmp_path):
    def fake_run(args, **kwargs):
        return NS(returncode=2, stdout="", stderr="boom")

    script = str(tmp_path / "part.solidcraft.json")
    result = runner.export_files({}, script, runner=fake_run, environ={}, which={"dutchman-export-fusion": "/bin/dxf"}.get)
    assert result["emitted"] is False
    assert "boom" in result["messages"][0]
