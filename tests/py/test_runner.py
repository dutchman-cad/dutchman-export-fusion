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


def test_guard_noise_and_real_change():
    import fakes
    body = fakes.fake_body('box', 1, 1, (0, 0, 0))
    design = fakes.fake_design([], [body])
    def noise(app, design):
        body.physicalProperties.volume *= 1 + 3e-14
        return {'ok': True}
    assert runner.extract_preserving_design(fakes.fake_app(), design, noise) == {'ok': True}
    def change(app, design):
        body.physicalProperties.volume *= 1 + 1e-6
    error = runner.extract_preserving_design(fakes.fake_app(), design, change)
    assert 'volume_mm3' in error['error']
    json.dumps(error, allow_nan=False)


def test_guard_marker_off_by_one():
    # A marker setter that fails to restore must still fail the exact guard.
    import fakes
    class Timeline:
        count = 2
        def __init__(self):
            self.position = 2
        @property
        def markerPosition(self):
            return self.position
        @markerPosition.setter
        def markerPosition(self, value):
            self.position = value - 1
    design = fakes.fake_design([])
    design.timeline = Timeline()
    error = runner.extract_preserving_design(fakes.fake_app(), design, lambda a, d: {})
    assert 'timeline marker' in error['error']


def test_error_model_is_written_without_emitting(tmp_path):
    result = runner.export_files({'error': 'guard failure'}, str(tmp_path / 'x.json'),
                                which=lambda n: (_ for _ in ()).throw(AssertionError(n)))
    assert json.load(open(result['model_path']))['error'] == 'guard failure'
    assert not result['emitted']


def test_guard_center_tolerance_and_exact_count():
    assert runner._same_bodies([(1, 1, (0, 0, 0))], [(1, 1, (4e-12, 0, 0))])
    assert not runner._same_bodies([(1, 1, (0, 0, 0))], [(1, 1, (2e-7, 0, 0))])
    import fakes
    design = fakes.fake_design([])
    def change_count(app, design):
        design.timeline._items.append(NS())
    assert 'timeline count' in runner.extract_preserving_design(fakes.fake_app(), design, change_count)['error']


def test_the_program_beside_the_addin_comes_before_path(tmp_path):
    from extract.runner import find_program

    on_path = lambda name: "/usr/bin/" + name  # noqa: E731
    assert find_program({}, on_path, str(tmp_path)) == "/usr/bin/dutchman-export-fusion"
    beside = tmp_path / "bin" / "dutchman-export-fusion"
    beside.parent.mkdir()
    beside.write_text("")
    assert find_program({}, on_path, str(tmp_path)) == str(beside)
    chosen = tmp_path / "chosen"
    chosen.write_text("")
    assert find_program({"DUTCHMAN_EXPORT_FUSION": str(chosen)}, on_path, str(tmp_path)) == str(chosen)
