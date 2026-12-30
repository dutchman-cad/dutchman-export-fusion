import pytest
import json
import os
import subprocess
import sys
import zipfile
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
    assert "install-addin" in result["messages"][0] and "restart Fusion" in result["messages"][0]


def test_one_complete_run_makes_and_checks_the_script(tmp_path):
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        return NS(returncode=0, stdout="", stderr="")

    paths = {"dutchman-export-fusion": "/bin/dxf", "solidcraft-cli": "/bin/scc"}
    script = str(tmp_path / "part.solidcraft.json")
    result = runner.export_files({}, script, runner=fake_run, environ={}, which=paths.get)
    assert result["emitted"] is True and result["validated"] is True
    assert calls[0] == ["/bin/scc", "--version"]
    assert calls[1][:2] == ["/bin/dxf", "complete"]
    assert calls[1][-4:-2] == ["--solidcraft-cli", "/bin/scc"]
    assert calls[1][-2:] == ["--keep-design", runner.checked_design(script, str(tmp_path / "part.sc"))]
    assert len(calls) == 2


def test_names_outside_of_the_windows_code_page_come_through(tmp_path):
    said = "warning: \u00c1rbol/\u00cdndice 2\u201d skipped"

    def windows_run(args, **kwargs):
        # A program that writes UTF-8, read as Windows reads it when nobody names the encoding.
        kwargs.setdefault("encoding", "cp1252")
        program = "import sys; sys.stderr.buffer.write(bytes.fromhex(sys.argv[1]))"
        return subprocess.run([sys.executable, "-c", program, said.encode("utf-8").hex()], **kwargs)

    result = runner.export_files({}, str(tmp_path / "part.solidcraft.json"), runner=windows_run, environ={},
                                 which={"dutchman-export-fusion": "/bin/dxf"}.get)
    assert result["emitted"] is True
    assert result["messages"][0] == said


def test_without_solidcraft_the_report_says_once_that_the_steps_were_not_checked(tmp_path):
    def fake_run(args, **kwargs):
        return NS(returncode=0, stdout="", stderr="warning: x skipped\n"
                  "warning: The steps weren't checked against Fusion, because no SolidCraft was given.\n")

    def describing(model, notes):
        return {"about": "a test", "steps": [{"number": 1}]}

    script = str(tmp_path / "part.solidcraft.json")
    result = runner.export_files({}, script, runner=fake_run, environ={}, describing=describing,
                                 which={"dutchman-export-fusion": "/bin/dxf"}.get)
    assert result["emitted"] is True and result["validated"] is None
    assert result["messages"][:2] == ["warning: x skipped",
                                      "The steps weren't checked against Fusion, because solidcraft-cli was not found."]
    # The steps that the exporter itself refused are described all the same.
    assert os.path.exists(result["steps_path"]) and "1 step couldn't stay editable" in result["messages"][2]


def test_a_failed_emit_is_reported(tmp_path):
    def fake_run(args, **kwargs):
        return NS(returncode=2, stdout="", stderr="boom")

    script = str(tmp_path / "part.solidcraft.json")
    result = runner.export_files({}, script, runner=fake_run, environ={}, which={"dutchman-export-fusion": "/bin/dxf"}.get)
    assert result["emitted"] is False
    assert "boom" in result["messages"][0]


def test_guard_noise_and_real_change():
    import fakes
    body = fakes.fake_body('box', 1, 1, (1, 1, 1))
    design = fakes.fake_design([], [body])
    def noise(app, design):
        body.physicalProperties.volume *= 1 + 4.4e-7
        body.physicalProperties.area *= 1 + 3.2e-6
        body.physicalProperties.centerOfMass = NS(x=1 + 6e-8, y=1 + 2.8e-7, z=1 + 8.1e-8)
        return {'ok': True}
    assert runner.extract_preserving_design(fakes.fake_app(), design, noise) == {'ok': True}
    def change(app, design):
        body.physicalProperties.volume *= 1 + 1e-3
    error = runner.extract_preserving_design(fakes.fake_app(), design, change)
    assert 'volume_mm3' in error['error']
    assert 'exceeded rel_tol=1e-05' in error['error']
    json.dumps(error, allow_nan=False)


def test_area_noise_of_curved_faces_is_not_a_change_but_volume_still_is():
    import fakes
    body = fakes.fake_body('curved', 1, 1, (1, 1, 1))
    design = fakes.fake_design([], [body])

    def noise(app, design):
        body.physicalProperties.area *= 1 + 1.5e-5   # measured: up to 1.42e-5, volume and center unchanged
        return {'ok': True}
    assert runner.extract_preserving_design(fakes.fake_app(), design, noise) == {'ok': True}

    def bigger(app, design):
        body.physicalProperties.area *= 1 + 2e-4
    assert 'area_mm2' in runner.extract_preserving_design(fakes.fake_app(), design, bigger)['error']

    def volume(app, design):
        body.physicalProperties.volume *= 1 + 1.5e-5
    assert 'volume_mm3' in runner.extract_preserving_design(fakes.fake_app(), design, volume)['error']


def test_a_changed_design_does_not_hide_why_the_export_stopped():
    import fakes
    body = fakes.fake_body('box', 1, 1, (1, 1, 1))
    design = fakes.fake_design([], [body])

    def fail(app, design):
        body.physicalProperties.volume *= 1 + 1e-3
        raise ValueError('the sketch went away')
    error = runner.extract_preserving_design(fakes.fake_app(), design, fail)['error']
    assert 'volume_mm3' in error and 'the sketch went away' in error


class _RecomputingTimeline:
    """A timeline whose first roll re-evaluates a body, as Fusion does for a modeled thread's area."""
    count = 3

    def __init__(self, body, factor=1 - 1.6e-6):
        self.position, self.body, self.rolls, self.factor = 3, body, [], factor

    @property
    def markerPosition(self):
        return self.position

    @markerPosition.setter
    def markerPosition(self, value):
        self.rolls.append(value)
        if self.position != value and not self.body.recomputed:
            self.body.recomputed = True
            self.body.physicalProperties.area *= self.factor
        self.position = value


def _recomputing_design():
    import fakes
    body = fakes.fake_body('thread', 1, 1, (0, 0, 0))
    body.recomputed = False
    design = fakes.fake_design([], [body])
    design.timeline = _RecomputingTimeline(body)
    return design, body


def test_a_body_fusion_recomputes_on_the_first_roll_is_not_called_changed():
    import fakes
    design, body = _recomputing_design()

    def export(app, design):
        design.timeline.markerPosition = 1   # the export rolls the timeline
        design.timeline.markerPosition = 3
        return {'ok': True}

    assert runner.extract_preserving_design(fakes.fake_app(), design, export) == {'ok': True}
    assert design.timeline.rolls[:2] == [2, 3]   # one step back and forward before measuring
    assert design.timeline.markerPosition == 3


def test_a_body_that_the_first_roll_really_changes_is_named_with_the_amount():
    import fakes
    design, body = _recomputing_design()
    design.timeline = _RecomputingTimeline(body, 1.5)
    app = NS(version='2', activeDocument=NS(name='box', isModified=False))
    said = runner.extract_preserving_design(app, design, lambda a, d: {'warnings': []})['warnings']
    assert len(said) == 1 and said[0].startswith(runner.RECOMPUTED)
    assert 'body thread of part a part (area 100.00 to 150.00 mm2, +50%)' in said[0]


@pytest.mark.parametrize('later', [False, True])
def test_cancel_after_the_first_roll_changed_a_body_says_so(later):
    from extract import progress
    design, body = _recomputing_design()
    design.timeline = _RecomputingTimeline(body, 1.5)
    app = NS(version='2', activeDocument=NS(name='box', isModified=False))

    def cancel(*_):
        app.activeDocument.isModified = True
        raise progress.Canceled()

    def read(app, design, later=None):
        if later is None:
            cancel()
        later.append(cancel)
        return {'warnings': []}
    with pytest.raises(progress.Canceled) as canceled:
        runner.extract_preserving_design(app, design, read, open_linked=later)
    said = canceled.value.message()
    assert 'as it was before' not in said and runner.MODIFIED not in said
    assert said.count(runner.RECOMPUTED) == 1 and '100.00 to 150.00 mm2' in said
    assert 'Close this design without saving.' in said


def test_an_error_after_the_first_roll_changed_a_body_says_so():
    design, body = _recomputing_design()
    design.timeline = _RecomputingTimeline(body, 1.5)

    def fail(app, design):
        raise RuntimeError('3 : no luck')
    with pytest.raises(runner.ExportStopped) as stopped:
        runner.extract_preserving_design(NS(version='2', activeDocument=NS(name='box', isModified=False)), design, fail)
    assert 'no luck' in str(stopped.value) and '100.00 to 150.00 mm2' in str(stopped.value)


def test_a_body_that_goes_does_not_make_the_ones_after_it_look_changed():
    at = (0, 0, 0)
    before = [('Part', 'A', (1, 6, at)), ('Part', 'B', (2, 9, at)), ('Part', 'C', (3, 12, at))]
    assert runner.changed_bodies(before, before[1:]) == 'body A of part Part (removed)'
    assert runner.changed_bodies(before[1:], before) == 'body A of part Part (added)'
    assert runner.changed_bodies(before, list(reversed(before))) is None
    many = [('Part', str(i), (1, 6, at)) for i in range(7)]
    assert runner.changed_bodies(many, []).endswith('body 4 of part Part (removed), and 2 more')


def test_a_real_change_after_the_recompute_is_still_caught():
    import fakes
    design, body = _recomputing_design()

    def change(app, design):
        body.physicalProperties.area *= 1 + 1e-3

    error = runner.extract_preserving_design(fakes.fake_app(), design, change)
    assert 'area_mm2' in error['error']


def test_the_recompute_leaves_an_empty_timeline_alone():
    import fakes
    design = fakes.fake_design([])
    design.timeline = NS(markerPosition=0, count=0)
    runner.recompute(design)
    assert design.timeline.markerPosition == 0


def test_a_move_the_recompute_undoes_is_put_back_before_the_export_reads_it():
    import fakes
    at = lambda x: NS(asArray=lambda: [1, 0, 0, x, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])  # noqa: E731
    part = NS(name="Pin:1", transform2=at(6))

    class Rolling:
        count = position = 3

        @property
        def markerPosition(self):
            return self.position

        @markerPosition.setter
        def markerPosition(self, value):
            self.position, part.transform2 = value, at(0)  # the uncaptured move is lost

    design = fakes.fake_design([])
    design.timeline = Rolling()
    design.rootComponent = NS(allOccurrences=[part])

    def export(app, design):
        return {'x': part.transform2.asArray()[3], 'warnings': []}

    assert runner.extract_preserving_design(fakes.fake_app(), design, export) == {'x': 6, 'warnings': []}


def test_the_guard_sees_a_surface_body_that_changed():
    # Reading the pieces of a trim left the whole surface: 1200 mm2 where 900 mm2 were.
    import fakes

    class Sheet:
        name, isSolid, area = "Body1", False, 9.0

        @property
        def physicalProperties(self):
            raise RuntimeError("3 : a surface body has no mass")

    sheet = Sheet()
    design = fakes.fake_design([])
    design.allComponents = [NS(name="Part", bRepBodies=[sheet])]

    def export(app, design):
        sheet.area = 12.0
        return {"warnings": []}

    assert "Export changed the design" in runner.extract_preserving_design(fakes.fake_app(), design, export)["error"]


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
    with pytest.raises(runner.ExportStopped) as stopped:
        runner.extract_preserving_design(fakes.fake_app(), design, lambda a, d: {})
    assert "now at position 1" in str(stopped.value)
    assert "was at position 2 of 2" in str(stopped.value)


def test_error_model_is_written_without_emitting(tmp_path):
    result = runner.export_files({'error': 'guard failure'}, str(tmp_path / 'x.json'),
                                which=lambda n: (_ for _ in ()).throw(AssertionError(n)))
    assert json.load(open(result['model_path']))['error'] == 'guard failure'
    assert not result['emitted']


def test_guard_center_tolerance_and_exact_count():
    assert runner._same_bodies([(1, 1, (0, 0, 0))], [(1, 1, (4e-12, 0, 0))])
    assert not runner._same_bodies([(1, 1, (0, 0, 0))], [(1, 1, (2e-5, 0, 0))])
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


def test_a_model_without_bodies_is_not_called_a_mismatch(tmp_path):
    said = "warning: The steps weren't checked against Fusion: the model lists no bodies"

    def fake_run(args, **kwargs):
        if args[1] == "complete":
            return NS(returncode=3, stdout="", stderr=said + "\n")
        return NS(returncode=0, stdout="", stderr="")

    paths = {"dutchman-export-fusion": "/bin/dxf", "solidcraft-cli": "/bin/scc"}
    result = runner.export_files({}, str(tmp_path / "a.solidcraft.json"), runner=fake_run, environ={}, which=paths.get)
    assert result["emitted"] is True and result["validated"] is None
    assert result["messages"] == [said]


def test_posed_joints_are_put_back():
    motion = NS(rotationValue=0.5, slideValue=3.0)
    poses = runner.joint_poses(NS(allComponents=[NS(joints=[NS(name="Hinge", jointMotion=motion)])]))
    motion.rotationValue = motion.slideValue = 0.0
    assert runner.restore_joint_poses(poses) == []
    assert (motion.rotationValue, motion.slideValue) == (0.5, 3.0)


def test_a_joint_that_cannot_be_put_back_is_named():
    class Locked:
        rotationValue = property(lambda self: 0.0)
    assert runner.restore_joint_poses([(NS(name="Hinge", jointMotion=Locked()), "rotationValue", 0.5)]) == ["Hinge"]


def test_a_component_moved_by_hand_is_put_back():
    at = lambda x: NS(asArray=lambda: [1, 0, 0, x, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])  # noqa: E731
    part, still = NS(name="Pin:1", transform2=at(6)), NS(name="Block:1", transform2=at(0))
    before = runner.placements(NS(rootComponent=NS(allOccurrences=[part, still])))
    part.transform2 = at(0)
    assert runner.restore_placements(before) == []
    assert part.transform2.asArray()[3] == 6


def test_a_component_that_cannot_be_put_back_is_named():
    class Fixed:
        name = "Pin:1"
        cells = [6.0]
        transform2 = property(lambda self: NS(asArray=lambda: list(self.cells)))
    part = Fixed()
    before = runner.placements(NS(rootComponent=NS(allOccurrences=[part])))
    part.cells = [0.0]
    assert runner.restore_placements(before) == ["Pin:1"]


class Placed:
    """An occurrence that stands relative to its subassembly, as in Fusion: moving that moves it too."""

    def __init__(self, name, x, parent=None):
        self.name, self.x, self.parent = name, x, parent
        self.fullPathName = f"{parent.fullPathName}+{name}" if parent else name

    @property
    def transform2(self):
        here = self.x + (self.parent.transform2.x if self.parent else 0)
        return NS(x=here, asArray=lambda: [1, 0, 0, here, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])

    @transform2.setter
    def transform2(self, matrix):
        self.x = matrix.x - (self.parent.transform2.x if self.parent else 0)


def test_parts_inside_a_moved_subassembly_are_put_back():
    sub = Placed("Sub:1", 6)
    block, pin = Placed("Block:1", 0, sub), Placed("Pin:1", 1, sub)
    # The parts come first here: the order Fusion lists them in must not matter.
    design = NS(rootComponent=NS(allOccurrences=[pin, block, sub]))
    before = runner.placements(design)
    sub.x = 0
    assert runner.restore_placements(before) == []
    assert (sub.x, block.x, pin.x) == (6, 0, 1)


def test_parts_that_keep_moving_each_other_are_named():
    class Linked(Placed):
        other = None

        @property
        def transform2(self):
            return Placed.transform2.fget(self)

        @transform2.setter
        def transform2(self, matrix):
            self.x = matrix.x
            self.other.x += 1

    a, b = Linked("A:1", 2), Linked("B:1", 3)
    a.other, b.other = b, a
    before = runner.placements(NS(rootComponent=NS(allOccurrences=[a, b])))
    a.x = 0
    # Each was right the moment it was set, so only the check at the end can find it.
    assert runner.restore_placements(before) == ["A:1"]


def _guarded(document, moves=None, motion=None):
    """Run the guard on a one-joint design; `moves` changes the design during the export."""
    motion = motion or NS(rotationValue=0.5)
    timeline = NS(markerPosition=3, count=3)
    joint = NS(name="Hinge", jointMotion=motion)
    design = NS(timeline=timeline, allComponents=[NS(joints=[joint], bRepBodies=[])],
                rootComponent=NS(allOccurrences=[]))
    app = NS(activeDocument=document, version="test")

    def extractor(app, design):
        document.isModified = True
        if moves:
            moves(motion)
        return {"warnings": []}

    return runner.extract_preserving_design(app, design, extractor)


def test_a_saved_design_marked_as_changed_is_said_to_be_safe_to_close():
    model = _guarded(NS(isModified=False, name="Saved"))
    assert model["warnings"] == [runner.MODIFIED]


def test_a_design_with_unsaved_changes_gets_no_note():
    assert _guarded(NS(isModified=True, name="Draft"))["warnings"] == []


def test_a_joint_that_stays_turned_is_named_and_the_design_not_called_unchanged():
    def jam(motion):
        # From now on the joint stays at rest, whatever the guard sets.
        motion.rotationValue = 0.0
        motion.jammed = True

    class Motion(NS):
        def __setattr__(self, name, value):
            if not getattr(self, "jammed", False):
                super().__setattr__(name, value)

    model = _guarded(NS(isModified=False, name="Saved"), jam, Motion(rotationValue=0.5))
    assert runner.UNRESTORED + "Hinge" in model["error"]
    assert "Undo in Fusion" in model["error"]


def test_an_export_that_fails_still_names_what_stayed_moved():
    class Motion(NS):
        def __setattr__(self, name, value):
            if not getattr(self, "jammed", False):
                super().__setattr__(name, value)

    motion = Motion(rotationValue=0.5)
    joint = NS(name="Hinge", jointMotion=motion)
    design = NS(timeline=NS(markerPosition=3, count=3), allComponents=[NS(joints=[joint], bRepBodies=[])],
                rootComponent=NS(allOccurrences=[]))

    def extractor(app, design):
        motion.rotationValue = 0.0
        motion.jammed = True
        raise RuntimeError("synthetic failure")

    app = NS(activeDocument=NS(isModified=False, name="Saved"), version="test")
    with pytest.raises(runner.ExportStopped) as stopped:
        runner.extract_preserving_design(app, design, extractor)
    assert "synthetic failure" in str(stopped.value)
    assert str(stopped.value).endswith(runner.UNRESTORED + "Hinge")
    assert isinstance(stopped.value.__cause__, RuntimeError)


@pytest.mark.parametrize('after_reading, after_closing, named', [
    ([], ['Arm:1'], 'Arm:1'), (['Hinge'], ['Arm:1'], 'Arm:1, Hinge'), (['Hinge'], [], 'Hinge'), ([], [], None)])
def test_a_failed_export_names_what_closing_a_timeline_group_moved(after_reading, after_closing, named, monkeypatch):
    group = NS(name='Group1', isCollapsed=True)
    design = NS(timeline=NS(markerPosition=3, count=3, timelineGroups=[group]), allComponents=[],
                rootComponent=NS(allOccurrences=[]))
    monkeypatch.setattr(runner, 'put_back', lambda poses, places: after_closing if group.isCollapsed else after_reading)

    def extractor(app, design):
        raise ValueError('synthetic failure')

    with pytest.raises(runner.ExportStopped if named else ValueError) as stopped:
        runner.extract_preserving_design(NS(activeDocument=NS(isModified=False)), design, extractor)
    assert group.isCollapsed
    said = 'synthetic failure'
    assert str(stopped.value) == (f'The export stopped: {said}\n{runner.UNRESTORED}{named}' if named else said)


def test_an_export_that_fails_cleanly_raises_its_own_error():
    design = NS(timeline=NS(markerPosition=3, count=3), allComponents=[], rootComponent=NS(allOccurrences=[]))

    def extractor(app, design):
        raise RuntimeError("synthetic failure")

    with pytest.raises(RuntimeError, match="synthetic failure"):
        runner.extract_preserving_design(NS(activeDocument=NS(isModified=False)), design, extractor)


def test_the_design_is_saved_beside_the_script_and_never_over_another(tmp_path):
    cli = tmp_path / "solidcraft-cli"
    cli.write_text("")

    def fake_run(args, **kwargs):
        if args[1:] == ["--version"]:
            return NS(returncode=0, stdout="solidcraft-cli 0.66.0\n", stderr="")
        assert args[:2] == [str(cli), "run"]
        with open(args[args.index("--save") + 1], "w") as f:
            f.write("design")
        return NS(returncode=0, stdout="", stderr="")

    script = str(tmp_path / "part.solidcraft.json")
    save = lambda: runner.save_design(script, fake_run, {}, lambda name: None, [str(cli)])  # noqa: E731
    assert save() == (str(tmp_path / "part.sc"), "SolidCraft 0.66.0 built it.")
    assert save() == (str(tmp_path / "part (2).sc"), "SolidCraft 0.66.0 built it.")


def test_a_design_with_many_steps_says_which_solidcraft_it_needs(tmp_path):
    def saved(steps):
        path = str(tmp_path / f"{steps}.sc")
        with zipfile.ZipFile(path, "w") as design:
            design.writestr("document.json", json.dumps({"features": [{"type": "box"}] * steps}))
        return runner._built("SolidCraft 0.75.0", path)

    assert saved(399) == "SolidCraft 0.75.0 built it."
    assert saved(1065) == (
        "SolidCraft 0.75.0 built it. The design has 1,065 steps in SolidCraft. With 400 or more, open it only in the "
        "version that saved it or a newer one: an older one can lose steps.")


def test_a_design_solidcraft_cannot_build_says_why(tmp_path):
    script = str(tmp_path / "part.solidcraft.json")
    failing = lambda args, **kwargs: NS(returncode=int(args[1] == "run"), stdout="", stderr="step 3\nthe fillet is too large\n")  # noqa: E731
    path, problem = runner.save_design(script, failing, {}, lambda name: "/bin/scc", [])
    assert path is None and problem.endswith("the fillet is too large")
    path, problem = runner.save_design(script, failing, {}, lambda name: None, [])
    assert path is None and "Install SolidCraft" in problem


def test_a_script_that_is_too_much_for_solidcraft_is_not_built(tmp_path):
    script = tmp_path / "part.solidcraft.json"
    script.write_text(json.dumps({"commands": [], "not_built": "1501 stored bodies have a file of their own"}))
    asked = []

    def fake_run(args, **kwargs):
        asked.append(args[1])
        return NS(returncode=0, stdout="solidcraft-cli 0.66.0\n", stderr="")

    path, sentence = runner.save_design(str(script), fake_run, {}, lambda name: "/bin/scc", [])
    assert path is None and "run" not in asked
    assert sentence == ("There is no .sc design, because 1501 stored bodies have a file of their own. "
                        "The script is saved.")


def test_an_installed_solidcraft_is_found_newest_first(tmp_path):
    for name, version in (("SolidCraft 0.9.app", "0.9.0"), ("SolidCraft.app", "0.66.0")):
        folder = tmp_path / "Applications" / name / "Contents"
        (folder / "MacOS").mkdir(parents=True)
        (folder / "MacOS" / "solidcraft-cli").write_text("")
        (folder / "Info.plist").write_text("<key>CFBundleShortVersionString</key>\n<string>%s</string>" % version)
    home = str(tmp_path / "home")
    found = runner.installed_solidcraft_clis({}, home, str(tmp_path))
    assert ["SolidCraft.app" in path for path in found] == [True, False]
    windows = runner.installed_solidcraft_clis({"ProgramFiles": "pf", "LOCALAPPDATA": "local"}, home, home)
    assert [path.replace("\\", "/") for path in windows] == [
        "pf/SolidCraft/solidcraft-cli.exe", "local/Programs/SolidCraft/solidcraft-cli.exe"]


def test_an_export_never_replaces_a_file_and_keeps_dots_in_the_name(tmp_path):
    base = str(tmp_path / "part v1.2")
    assert runner.free_script_path(base + ".sc") == base + ".solidcraft.json"
    assert runner.free_script_path(base) == base + ".solidcraft.json"
    (tmp_path / "part v1.2.sc").write_text("")
    assert runner.free_script_path(base + ".SC") == base + " (2).solidcraft.json"
    (tmp_path / "part v1.2 (2).model.json").write_text("")
    assert runner.free_script_path(base + ".sc") == base + " (3).solidcraft.json"


def test_a_solidcraft_that_does_not_start_is_not_reported_as_a_mismatch(tmp_path):
    def fake_run(args, **kwargs):
        assert args[1] in ("emit", "--version")
        return NS(returncode=0 if args[1] == "emit" else 0xC0000139, stdout="", stderr="")

    paths = {"dutchman-export-fusion": "/bin/dxf", "solidcraft-cli": "/bin/scc"}
    script = str(tmp_path / "part.solidcraft.json")
    result = runner.export_files({}, script, runner=fake_run, environ={}, which=paths.get)
    assert result["emitted"] is True and result["validated"] is None
    assert "weren't checked against Fusion" in result["messages"][-1]
    path, problem = runner.save_design(script, fake_run, {}, paths.get, [])
    assert path is None and "Windows 10 or newer" in problem
    assert "exit code 3" in runner.ask_version("/bin/scc", lambda args, **kw: NS(returncode=3))[1]


def _printing(versions):
    return lambda args, **kwargs: NS(returncode=0, stdout="solidcraft-cli %s\n" % versions[args[0]], stderr="")


def test_the_newest_solidcraft_is_used_not_the_first_on_path(tmp_path):
    old, new = tmp_path / "old-cli", tmp_path / "new-cli"
    for cli in (old, new):
        cli.write_text("")
    versions = {str(old): "0.49.0", str(new): "0.66.0"}
    find = lambda env, which: runner.find_solidcraft(env, which, [str(new)], _printing(versions))  # noqa: E731
    assert find({}, lambda name: str(old)) == (str(new), "SolidCraft 0.66.0", None)
    # A SolidCraft the person names is the one that is used, old or not.
    path, name, problem = find({"SOLIDCRAFT_CLI": str(old)}, lambda name: None)
    assert (path, name) == (str(old), "SolidCraft 0.49.0") and "0.62 or newer" in problem
    assert runner.find_solidcraft({}, lambda name: None, []) is None


@pytest.mark.parametrize("version", ["0.43.0", "0.49.0", "0.51.0", "0.61.0"])
def test_a_solidcraft_that_is_too_old_is_named_and_nothing_is_built(tmp_path, version):
    script = str(tmp_path / "part.solidcraft.json")
    path, sentence = runner.save_design(script, _printing({"/bin/scc": version}), {}, lambda name: "/bin/scc", [])
    assert path is None
    assert sentence == (f"SolidCraft {version} is too old for this exporter. Install SolidCraft 0.62 or newer and export "
                        "again. The script is saved; there is no .sc design yet.")


def test_a_broken_newer_solidcraft_does_not_hide_one_that_starts(tmp_path):
    good = tmp_path / "good-cli"
    good.write_text("")

    def fake_run(args, **kwargs):
        if args[0] == str(good):
            return NS(returncode=0, stdout="solidcraft-cli 0.65.0", stderr="")
        return NS(returncode=3, stdout="", stderr="")

    assert runner.find_solidcraft({}, lambda name: "/bin/broken", [str(good)], fake_run)[:2] == (str(good), "SolidCraft 0.65.0")

@pytest.mark.parametrize('supports_paths', [False, True])
def test_occurrence_visibility_runs_after_build_with_actual_ids(tmp_path, supports_paths):
    script = tmp_path / 'part.solidcraft.json'
    script.write_text(json.dumps({'commands': [
        {'command': 'component.create', 'params': {'name': 'part'}},
        {'command': 'browser.visibility', 'params': {'items': ['body'], 'visible': False}},
    ], 'occurrence_visibility': {'placements': [0], 'fallback_start': 1,
                                 'fallback_end': 2, 'body_hides': []}}))
    runs, opened = [], []

    def fake(args, **kwargs):
        if args[1] == '--version':
            return NS(returncode=0, stdout='solidcraft-cli 0.66.0', stderr='')
        if args[1] == 'commands':
            return NS(returncode=0, stdout=json.dumps({'input': {'properties':
                      {'paths': {}} if supports_paths else {'items': {}}}}), stderr='')
        data = json.load(open(args[2]))
        runs.append(data['commands'])
        opened.append(args[args.index('--in') + 1] if '--in' in args else None)
        with open(args[args.index('--save') + 1], 'w') as target:
            target.write('design %d' % len(runs))
        return NS(returncode=0, stdout='[{"occurrence":42}]', stderr='')

    path, message = runner.save_design(str(script), fake, {}, lambda name: '/cli', [])
    assert path and 'built it' in message
    if supports_paths:
        assert len(runs) == 2
        assert len(runs[0]) == 1
        # The second run opens the design of the first one instead of building it again.
        assert opened == [None, path]
        assert runs[1] == [{'command': 'browser.visibility', 'params': {'paths': [[42]], 'visible': False}}]
        assert open(path).read() == 'design 2'
    else:
        assert len(runs) == 1 and len(runs[0]) == 2


@pytest.mark.parametrize('refuses', [False, True])
def test_a_hidden_body_of_a_copy_is_named_by_its_placement_and_never_costs_the_design(tmp_path, refuses):
    hide = {'command': 'browser.visibility', 'params': {'items': ['Clip (Part)'], 'visible': False}}
    script = tmp_path / 'part.solidcraft.json'
    script.write_text(json.dumps({'commands': [
        {'command': 'component.create', 'params': {'name': 'Part'}},
        {'command': 'occurrence.copy', 'params': {'component': 'Part'}}, hide,
    ], 'occurrence_visibility': {'placements': [], 'fallback_start': 2, 'fallback_end': 3,
                                 'body_hides': [hide, dict(hide, placement=1)]}}))
    runs = []

    def fake(args, **kwargs):
        if args[1] == '--version':
            return NS(returncode=0, stdout='solidcraft-cli 0.69.0', stderr='')
        if args[1] == 'commands':
            return NS(returncode=0, stdout='{"input": {"properties": {"paths": {}}}}', stderr='')
        runs.append(json.load(open(args[2]))['commands'])
        with open(args[args.index('--save') + 1], 'w') as target:
            target.write('build %d' % len(runs))
        if refuses and len(runs) == 2:
            return NS(returncode=1, stdout='', stderr='error: no such body')
        return NS(returncode=0, stdout='[{"occurrence":1},{"occurrence":147}]', stderr='')

    path, message = runner.save_design(str(script), fake, {}, lambda name: '/cli', [])
    assert [c['params']['items'] for c in runs[1]] == [['Clip (Part)'], ['"Clip (Part)"@occ[147]']]
    if refuses:
        assert open(path).read() == 'build 1'
        assert 'hidden in Fusion are shown: error: no such body' in message
    else:
        assert open(path).read() == 'build 2' and message.endswith('built it.')


@pytest.mark.parametrize("volume,tolerance", [(8, 2e-5), (1e-12, 1e-7), (0, 1e-7)])
def test_guard_center_scales_with_body_size(volume, tolerance):
    before = [(volume, 1, (0, 0, 0))]
    assert runner._same_bodies(before, [(volume, 1, (tolerance * 0.9, 0, 0))])
    assert not runner._same_bodies(before, [(volume, 1, (tolerance * 1.1, 0, 0))])


@pytest.mark.parametrize("added", [True, False])
def test_guard_body_count_is_exact(added):
    body = (1, 1, (0, 0, 0))
    assert not runner._same_bodies([body], [body, body] if added else [])


def test_guard_center_failure_reports_tolerance():
    import fakes
    body = fakes.fake_body('box', 8, 1, (0, 0, 0))
    design = fakes.fake_design([], [body])

    def change(app, design):
        body.physicalProperties.centerOfMass.x = 3e-5

    error = runner.extract_preserving_design(fakes.fake_app(), design, change)['error']
    assert 'center_x_mm' in error
    assert 'exceeded abs_tol_mm=' in error
    assert 'allowed_abs=' in error


def test_summary_box_puts_the_question_first_and_caps_a_long_list():
    summary = "\n".join(f"item {n}" for n in range(40))
    text = runner.summary_box_text(["Model: m.json"], summary, shown=25)
    rows = text.splitlines()
    assert rows[0] == runner.COPY_QUESTION
    assert "item 24" in rows and "item 25" not in rows
    assert rows[-1].startswith("... 15 more lines not shown")


def test_summary_box_shows_a_short_list_whole():
    text = runner.summary_box_text([], "a\nb", shown=25)
    assert text.splitlines()[-2:] == ["a", "b"]


def test_solidcraft_runs_from_the_script_folder(tmp_path):
    script = tmp_path / "part.solidcraft.json"
    script.write_text('{"commands": []}')
    seen = []

    def fake_run(args, **kwargs):
        seen.append((args, kwargs.get("cwd")))
        class Done:
            returncode = 0
            stdout = "{}"
            stderr = ""
        return Done()

    runner.export_files({}, str(script), runner=fake_run, environ={},
                        which={"dutchman-export-fusion": "/x/def", "solidcraft-cli": "/x/sc"}.get)
    checks = [cwd for args, cwd in seen if "complete" in args]
    assert checks == [str(tmp_path)]


def _copied(monkeypatch, name, platform):
    seen = {}
    monkeypatch.setattr(runner.os, "name", name)
    monkeypatch.setattr("sys.platform", platform)
    monkeypatch.setattr(runner.subprocess, "run",
                        lambda cmd, input=None, check=False, env=None: seen.update(cmd=cmd, input=input, env=env))
    runner.copy_list("Hole \u2300 5 mm \U0001F600 \u540d")
    return seen


def test_the_list_is_copied_with_any_characters(monkeypatch):
    monkeypatch.setattr(runner, "_copy_windows", lambda text: (_ for _ in ()).throw(OSError("busy")))
    text = "Hole \u2300 5 mm \U0001F600 \u540d"
    win = _copied(monkeypatch, "nt", "win32")
    assert win["cmd"] == ["clip"] and win["input"] == b"\xff\xfe" + text.encode("utf-16-le")
    mac = _copied(monkeypatch, "posix", "darwin")
    assert mac["cmd"] == ["pbcopy"] and mac["input"] == text.encode("utf-8")
    assert mac["env"]["LC_CTYPE"] == "en_US.UTF-8"
    lin = _copied(monkeypatch, "posix", "linux")
    assert lin["cmd"][0] == "xclip" and lin["input"] == text.encode("utf-8")


@pytest.mark.parametrize("failure", [None, "OpenClipboard", "EmptyClipboard", "SetClipboardData"])
@pytest.mark.parametrize("text", ["Part 1\nPart 2", "孔 ⌀ 5 mm 😀 名称", ""])
def test_windows_clipboard_contains_exact_text_without_bom(monkeypatch, text, failure):
    import ctypes
    from unittest.mock import Mock

    buffers, copied = [], []
    handle = 0x123456789

    def allocate(flags, size):
        assert flags == 2
        buffers.append(ctypes.create_string_buffer(size))
        return handle

    def publish(fmt, value):
        assert (fmt, value) == (13, handle)
        copied.append(buffers[0].raw)
        return handle

    kernel = NS(GlobalAlloc=Mock(side_effect=allocate),
                GlobalLock=Mock(side_effect=lambda value: ctypes.addressof(buffers[0])),
                GlobalUnlock=Mock(return_value=1), GlobalFree=Mock())
    user = NS(GetDesktopWindow=Mock(return_value=42),
              OpenClipboard=Mock(return_value=1), EmptyClipboard=Mock(return_value=1),
              SetClipboardData=Mock(side_effect=publish), CloseClipboard=Mock(return_value=1))
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, **kw: user if name == "user32" else kernel,
                        raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    monkeypatch.setattr(ctypes, "WinError", lambda code: OSError(code, "clipboard failed"), raising=False)
    if failure:
        getattr(user, failure).side_effect = None
        getattr(user, failure).return_value = 0
    monkeypatch.setattr(runner.os, "name", "nt")
    clip = Mock()
    monkeypatch.setattr(runner.subprocess, "run", clip)
    runner.copy_list(text)
    if failure:
        kernel.GlobalFree.assert_called_once_with(handle)
        assert user.CloseClipboard.call_count == (failure != "OpenClipboard")
        clip.assert_called_once_with(["clip"], input=b"\xff\xfe" + text.encode("utf-16-le"), check=True)
        return
    assert copied == [text.encode("utf-16-le") + b"\0\0"]
    assert copied[0][:-2].decode("utf-16-le") == text
    user.CloseClipboard.assert_called_once()
    kernel.GlobalFree.assert_not_called()
    clip.assert_not_called()


@pytest.mark.parametrize('mode,cancel', [
    ('once', False), ('end', False), ('never', False), ('never', True),
])
def test_marker_recovery_always_restores_joint_and_placement(mode, cancel):
    class Timeline:
        count = 3
        position = 3
        broken = False
        attempts = 0
        end_calls = 0

        @property
        def markerPosition(self):
            return self.position

        @markerPosition.setter
        def markerPosition(self, value):
            if self.broken:
                self.attempts += 1
                if mode != 'once' or self.attempts == 1:
                    raise RuntimeError('synthetic marker failure')
            self.position = value

        def moveToEnd(self):
            self.end_calls += 1
            if mode == 'end':
                self.position = self.count

    timeline = Timeline()
    motion = NS(rotationValue=.5)
    part = Placed('Part:1', 6)
    design = NS(timeline=timeline,
                allComponents=[NS(joints=[NS(name='Hinge', jointMotion=motion)], bRepBodies=[])],
                rootComponent=NS(allOccurrences=[part]))
    def extract(app, design):
        motion.rotationValue = 0
        part.x = 0
        timeline.position = 1
        timeline.broken = True
        if cancel:
            raise KeyboardInterrupt()
        return {'ok': True}

    if mode == 'never':
        with pytest.raises(runner.ExportStopped) as stopped:
            runner.extract_preserving_design(NS(), design, extract)
        assert "now at position 1" in str(stopped.value)
        assert "was at position 3 of 3" in str(stopped.value)
        assert "Drag the timeline position slider back" in str(stopped.value)
        if cancel:
            assert isinstance(stopped.value.__cause__, KeyboardInterrupt)
    else:
        assert runner.extract_preserving_design(NS(), design, extract) == {'ok': True}
        assert timeline.position == 3
    assert motion.rotationValue == .5
    assert part.x == 6
    assert timeline.attempts == 2
    assert timeline.end_calls == (0 if mode == 'once' else 1)


def test_a_design_without_a_timeline_is_exported():
    class Direct:
        designType = 0
        allComponents = ()
        rootComponent = None

        @property
        def timeline(self):
            raise RuntimeError('3 : this is not a parametric design')

    app = NS(activeDocument=NS(isModified=False, name='d'), version='2')
    assert runner.extract_preserving_design(app, Direct(), lambda a, d: {'warnings': []}) == {'warnings': []}


def test_the_guard_keeps_an_assembly_as_it_was_after_opening_a_linked_design(monkeypatch):
    """The whole export, as the add-in runs it: the guard of the assembly around the one of the design
    that is opened inside it."""
    from test_assembly import openable
    app, host, leaf, own, _ = openable(monkeypatch)
    host.allComponents = [host.rootComponent]
    before = (own.timeline.markerPosition, host.timeline.markerPosition)
    model = runner.extract_preserving_design(app, host, open_linked=True)
    assert 'error' not in model and model['warnings'] == []
    part = model['assembly']['documents']['c1']
    assert [s['kind'] for s in part['timeline']] == ['sketch', 'extrude']
    assert (own.timeline.markerPosition, host.timeline.markerPosition) == before
    assert app.activeDocument.name == 'Assembly' and app.documents.count == 1


def test_a_refused_step_brings_only_its_part_over_as_a_finished_shape(tmp_path):
    paths = {'dutchman-export-fusion': '/bin/dxf', 'solidcraft-cli': '/bin/scc'}
    for code, validated, said in ((0, True, 'kept as stored geometry'),
                                  (1, False, 'does not match the Fusion bodies'),
                                  (2, None, "weren't checked against Fusion, because the check failed")):
        ran = []

        def fake_run(args, code=code, ran=ran, **kwargs):
            ran.append(args[1])
            if args[1] == 'complete':
                return NS(returncode=code, stdout='', stderr='warning: Bed: kept as stored geometry\n')
            return NS(returncode=0, stdout='', stderr='')

        result = runner.export_files({}, str(tmp_path / 'a.solidcraft.json'), runner=fake_run, environ={}, which=paths.get)
        assert result['emitted'] is True and result['validated'] is validated
        assert any(said in line for line in result['messages'])
        # A failed try leaves the plain script behind, not a half-made one.
        assert ran == ['--version', 'complete'] + (['emit'] if code == 2 else [])


def _checked_export(tmp_path, commands, kept, visibility=None):
    """A script, and the design `complete` kept for it when it compared `kept`."""
    cli = tmp_path / "scc"
    cli.write_text("")
    script = tmp_path / "part.solidcraft.json"
    content = {"commands": commands}
    if visibility:
        content["occurrence_visibility"] = visibility
    script.write_text(json.dumps(content))
    checked = runner.checked_design(str(script), str(tmp_path / "part.sc"))
    os.makedirs(os.path.dirname(checked))
    with open(checked, "w") as f:
        f.write("checked")
    with open(checked + ".json", "w") as f:
        json.dump({"cli": str(cli), "commands": kept, "results": [{"occurrence": 7}]}, f)
    asked = []

    def fake_run(args, **kwargs):
        asked.append(args[1:])
        if args[1] == "--version":
            return NS(returncode=0, stdout="solidcraft-cli 0.69.0", stderr="")
        if args[1] == "commands":
            return NS(returncode=0, stdout=json.dumps({"input": {"properties": {"paths": {}}}}), stderr="")
        if "--save" in args:
            with open(args[args.index("--save") + 1], "w") as f:
                f.write("built")
        return NS(returncode=0, stdout="[{}]", stderr="")

    path, _ = runner.save_design(str(script), fake_run, {}, lambda name: None, [str(cli)])
    assert not os.path.exists(os.path.dirname(checked))
    with open(path) as f:
        return f.read(), [a for a in asked if a[0] == "run"]


def test_the_design_that_was_compared_is_not_built_again(tmp_path):
    commands = [{"command": "component.create", "params": {}}]
    assert _checked_export(tmp_path, commands, commands) == ("checked", [])


def test_a_design_of_other_commands_is_built(tmp_path):
    design, runs = _checked_export(tmp_path, [{"command": "component.create", "params": {}}], [])
    assert design == "built" and len(runs) == 1


def test_parts_are_hidden_in_the_design_that_was_compared(tmp_path):
    part = {"command": "component.create", "params": {}}
    hide = {"command": "browser.visibility", "params": {}}
    visibility = {"fallback_start": 1, "fallback_end": 2, "placements": [0], "body_hides": []}
    _, runs = _checked_export(tmp_path, [part, hide], [part], visibility)
    # Only the saved design is opened, to hide the placement the compared build reported.
    assert len(runs) == 1 and runs[0][1].endswith(".visibility.json")


class Window:
    """Like adsk.core.ProgressDialog. `cancel_at` is a text that makes the person click Cancel."""

    def __init__(self, told, cancel_at=None, fails=None):
        self.__dict__.update(told=told, cancel_at=cancel_at, fails=fails, wasCancelled=False)

    def __setattr__(self, name, value):
        if name == self.fails:
            raise RuntimeError("3 : the dialog failed")
        self.__dict__[name] = value
        if name == "message":
            if self.told[-1:] != [value]:
                self.told.append(value)
            if self.cancel_at and self.cancel_at in value:
                self.__dict__["wasCancelled"] = True

    def show(self, title, message, least, most, delay):
        if self.fails == "show":
            raise RuntimeError("3 : no dialog")
        self.told.append("show")
        return True

    def hide(self):
        self.told.append("hide")


def _dialog(monkeypatch, **how):
    """A Dialog that redraws for each step, and what it shows."""
    from extract import progress
    monkeypatch.setattr(progress, "_REDRAW", 0)
    monkeypatch.setattr(progress, "MANY_STEPS", 1)
    told = []
    return progress.Dialog(NS(createProgressDialog=lambda: Window(told, **how))), told


def _two_parts():
    """An assembly whose two parts have a sketch and an extrude each."""
    import fakes
    from test_assembly import assembly_design, occurrence
    from test_extract import box_design
    design, leaf = assembly_design()
    other, _ = box_design()
    second = other.allComponents[0]
    second.name, second.entityToken, second.occurrences = "Lid", "lid", []
    entries = [design.timeline.item(i) for i in range(2)] + [other.timeline.item(i) for i in range(2)]
    for entry in entries[2:]:
        # The stand-in of an extrude is tied to its own timeline, so the plain feature goes into the new one.
        entry.entity = getattr(entry.entity, "_feature", entry.entity)
        entry.entity.parentComponent = second
    for entry in entries[:2]:
        entry.entity = getattr(entry.entity, "_feature", entry.entity)
    design.timeline = fakes.Timeline(entries)
    design.rootComponent.occurrences.append(occurrence("Lid:1", second, 9))
    design.allComponents.append(second)
    return design


def test_the_dialog_counts_parts_and_steps_in_order(monkeypatch):
    import fakes
    from extract import progress
    dialog, told = _dialog(monkeypatch)
    with progress.reporting(dialog):
        assert progress.busy()
        model = runner.extract_preserving_design(fakes.fake_app(), _two_parts())
    assert not progress.busy() and len(model["assembly"]["documents"]) == 2
    assert told[0] == "show" and told[-1] == "hide" and told.count("show") == 1
    first = told.index("Reading steps: part 1 of 2")
    assert told[first:-1] == [
        "Reading steps: part 1 of 2", "Reading steps: part 1 of 2, step 1 of 2",
        "Reading steps: part 1 of 2, step 2 of 2", "Reading shapes: part 1 of 2",
        "Reading steps: part 2 of 2", "Reading steps: part 2 of 2, step 1 of 2",
        "Reading steps: part 2 of 2, step 2 of 2", "Reading shapes: part 2 of 2"]


@pytest.mark.parametrize("at", ["Reading steps: step 1 of 2", "part 1 of 2, step 2 of 2", "part 2 of 2", "part 2 of 2, step 2 of 2",
                                "Reading shapes: part 2 of 2"])
def test_cancel_puts_the_marker_back_and_exports_nothing(monkeypatch, at):
    import fakes
    from extract import progress
    design = _two_parts()
    dialog, told = _dialog(monkeypatch, cancel_at=at)
    app = NS(version="2", activeDocument=NS(name="box", isModified=False))
    with pytest.raises(progress.Canceled) as canceled:
        with progress.reporting(dialog):
            runner.extract_preserving_design(app, design)
    assert design.timeline.markerPosition == 4
    assert at in told[-2] and told[-1] == "hide"  # nothing more was read
    assert canceled.value.message() == ("The export was canceled. Nothing was exported. "
                                        "Your design is as it was before.")
    assert isinstance(progress.current(), progress.Progress) and not progress.busy()


def test_a_canceled_export_names_what_it_could_not_put_back():
    from extract import progress

    def cancel(motion):
        motion.rotationValue = 0.0
        motion.jammed = True
        raise progress.Canceled()

    class Motion(NS):
        def __setattr__(self, name, value):
            if not getattr(self, "jammed", False):
                super().__setattr__(name, value)

    with pytest.raises(runner.ExportStopped) as stopped:
        _guarded(NS(isModified=False, name="Saved"), cancel, Motion(rotationValue=0.5))
    assert "it was canceled, and nothing was exported" in str(stopped.value)
    assert str(stopped.value).endswith(runner.UNRESTORED + "Hinge")


def test_a_canceled_export_says_that_fusion_marks_the_design_as_modified():
    from extract import progress

    def cancel(motion):
        raise progress.Canceled()
    with pytest.raises(progress.Canceled) as canceled:
        _guarded(NS(isModified=False, name="Saved"), cancel)
    assert canceled.value.notes == [runner.MODIFIED]


def test_cancel_in_a_linked_design_closes_it_and_activates_the_assembly(monkeypatch):
    from extract import progress
    from test_assembly import openable
    app, host, leaf, own, _ = openable(monkeypatch)
    host.allComponents = [host.rootComponent]
    assembly, marker = app.activeDocument, own.timeline.markerPosition
    dialog = _dialog(monkeypatch)[0]
    read = dialog.parts

    def parts(total, word="part"):
        read(total, word)
        if word == "linked part":
            dialog._window.cancel_at = "step 2 of"
    monkeypatch.setattr(dialog, "parts", parts)
    with pytest.raises(progress.Canceled):
        with progress.reporting(dialog):
            runner.extract_preserving_design(app, host, open_linked=True)
    assert own.timeline.markerPosition == marker
    assert app.log[-1][0] == "close" and app.activeDocument is assembly
    assert app.documents.opened_now == [assembly]


@pytest.mark.parametrize("fails", ["show", "message", "progressValue", "cancelButtonText"])
def test_a_dialog_that_fails_does_not_stop_the_export(monkeypatch, fails):
    import fakes
    from extract import progress
    plain = runner.extract_preserving_design(fakes.fake_app(), _two_parts())
    dialog, told = _dialog(monkeypatch, fails=fails)
    with progress.reporting(dialog):
        assert runner.extract_preserving_design(fakes.fake_app(), _two_parts()) == plain
    assert told[-1] == "hide" and told.count("hide") == 1


def test_a_program_gets_the_lines_with_their_seconds_and_no_dialog(monkeypatch):
    import fakes
    from extract import progress
    now = iter(range(1000))
    monkeypatch.setattr(progress, "time", NS(monotonic=lambda: float(next(now))))
    lines = []
    with progress.reporting(progress.Log(lines.append)):
        assert not progress.busy()
        runner.extract_preserving_design(fakes.fake_app(), _two_parts())
    assert lines[-8:] == [text for line in ("Reading steps: part 1 of 2", "Reading shapes: part 1 of 2",
                                            "Reading steps: part 2 of 2", "Reading shapes: part 2 of 2")
                          for text in (line, line + ": took 1.0 s")]

    def full(text):
        raise OSError("the disk is full")
    with progress.reporting(progress.Log(full)):
        runner.extract_preserving_design(fakes.fake_app(), _two_parts())


def test_the_colors_are_announced_just_before_fusion_writes_them():
    from extract import progress
    from test_face_colors import BLACK_3MF, ORANGE, SIZE, Writer, alone, corners, mesh, shaped
    lines, writer = [], Writer(mesh(corners(SIZE), [BLACK_3MF]))
    write, last = writer.execute, []

    def execute(options):
        last.append(lines[-1])
        return write(options)
    writer.execute = execute
    with progress.reporting(progress.Log(lines.append)):
        alone(shaped(SIZE, ORANGE), writer)
    assert last == ["Fusion is writing the colors (this can take several minutes)"]
    assert "Reading shapes" in lines[lines.index(last[0]):]


@pytest.mark.parametrize("theirs", ["part.solidcraft.json.checked", "part.solidcraft.json.bodies", "Part.SolidCraft.json.old"])
def test_a_name_whose_working_folders_are_there_already_is_not_used(tmp_path, theirs):
    (tmp_path / theirs).mkdir()
    chosen = runner.free_script_path(str(tmp_path / "part.sc"))
    assert os.path.basename(chosen) == "part (2).solidcraft.json"


def test_a_canceled_export_deletes_only_its_own_files(tmp_path):
    script = str(tmp_path / "part.solidcraft.json")
    for name in ("part.step", "part.solidcraft.old.txt", "partner.model.json"):
        (tmp_path / name).write_text("theirs")
    before = runner.written_files(script)
    (tmp_path / "part.model.json").write_text("{}")
    (tmp_path / "part.solidcraft.json").write_text("{}")
    (tmp_path / "part.solidcraft.json.checked").mkdir()
    (tmp_path / "part.solidcraft.json.checked" / "part.sc").write_text("built")
    assert runner.remove_unfinished(script, before) == []
    assert sorted(os.listdir(tmp_path)) == ["part.solidcraft.old.txt", "part.step", "partner.model.json"]


@pytest.fixture
def button(monkeypatch):
    """The add-in with the button, with stand-ins for Fusion's modules."""
    import importlib.util
    from types import ModuleType
    core, fusion, adsk = ModuleType("adsk.core"), ModuleType("adsk.fusion"), ModuleType("adsk")
    core.CommandEventHandler = core.CommandCreatedEventHandler = type("Handler", (), {})
    core.DialogResults = NS(DialogOK=0, DialogCancel=1, DialogYes=2, DialogNo=3)
    core.MessageBoxButtonTypes = NS(YesNoButtonType=3, YesNoCancelButtonType=4)
    fusion.Design = NS(cast=lambda design: design)
    adsk.core, adsk.fusion, adsk.doEvents = core, fusion, lambda: None
    for name, module in (("adsk", adsk), ("adsk.core", core), ("adsk.fusion", fusion)):
        monkeypatch.setitem(sys.modules, name, module)
    path = os.path.join(os.path.dirname(__file__), "..", "..", "addin", "DutchmanExport.py")
    spec = importlib.util.spec_from_file_location("dutchman_export_button", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.new_version, "checker", lambda: NS(start=lambda: None, notice=lambda _: None))
    return module


@pytest.mark.parametrize("cancel_at", ["Reading steps", "Writing"])
def test_the_button_says_that_a_canceled_export_left_nothing(button, monkeypatch, tmp_path, cancel_at):
    from extract import progress
    said, told = [], []

    def extract(app, design, open_linked):
        progress.current().stage(progress.STEPS)
        return {"warnings": [], "source": {"document": "part"}}

    def export_files(model, path, runner, again, describing):
        with open(str(tmp_path / "part.model.json"), "w") as f:
            f.write("{}")
        progress.current().stage(progress.WRITING)
        raise AssertionError("the export went on after Cancel")
    monkeypatch.setattr(button, "extract_preserving_design", extract)
    monkeypatch.setattr(button, "export_files", export_files)
    monkeypatch.setattr(button, "has_linked", lambda design: False)
    monkeypatch.setattr(button, "_ask_for_path", lambda ui, name: str(tmp_path / "part.solidcraft.json"))
    ui = NS(messageBox=lambda text, *more: said.append((text, told[-1])),
            createProgressDialog=lambda: Window(told, cancel_at=cancel_at))
    button.adsk.core.Application = NS(get=lambda: NS(userInterface=ui, activeProduct=NS()))
    button._ExecuteHandler().notify(None)
    # The dialog is gone before the message comes.
    assert said == [("The export was canceled. Nothing was exported. Your design is as it was before.", "hide")]
    assert os.listdir(tmp_path) == []


def test_a_program_runs_beside_the_dialog_and_gives_its_result_or_its_error():
    from extract import progress
    dialog = progress.Dialog(None)
    done = dialog.run([sys.executable, "-c", "print('built')"], capture_output=True, encoding="utf-8")
    assert (done.returncode, done.stdout.strip()) == (0, "built")
    with pytest.raises(OSError):
        dialog.run([os.path.join("no", "such", "program")])


def test_the_button_starts_no_second_export(button):
    from extract import progress
    said = []
    with progress.reporting(progress.Dialog(None)):
        button._export(NS(), NS(messageBox=said.append))
    assert said == ["An export is running already."]


def test_without_a_converter_every_try_is_in_the_saved_check_and_report(tmp_path):
    from extract import try_log
    model = {'source': {'document': 'Block'}, 'warnings': []}
    try_log.start(model, 'Round1', 'most likely reading')
    result = runner.export_files(model, str(tmp_path / 'part.solidcraft.json'), environ={}, which=lambda _: None)
    record, = json.load(open(result['model_path']))['check']['tries']
    assert record['step'] == 'Round1'
    assert (record['outcome'], record['reason']) == ('not reached', 'no SolidCraft to check with')
    assert result['messages'].count('Block: 1 try: 1 not reached (Round1: no SolidCraft to check with)') == 1


def test_a_new_version_line_stays_visible_above_a_long_summary():
    text = runner.summary_box_text(["Model: part.json"], "\n".join(["note"] * 100),
                                   notice="A new version is available.")
    assert text.splitlines()[0] == "A new version is available."
    assert text.count("A new version is available.") == 1
    assert runner.COPY_QUESTION in text and "75 more lines" in text


SLIGHT = ("Nut/Body1: this body came from Fusion as a finished shape. Its volume in SolidCraft differs from Fusion's by "
          "0.017 mm3 (0.044%), about 0.14 micrometers over its surface. Look at it before you use it.")


def test_a_slightly_different_finished_shape_is_neither_matching_nor_wrong():
    from extract.runner import _COMPLETE_RESULTS, check_sentence, export_summary, slightly_different
    model = {"assembly": {"documents": {"a": {"source": {"document": "Nut"}, "warnings": [SLIGHT]},
                                        "b": {"source": {"document": "Plate"}, "warnings": []}}}, "warnings": [SLIGHT]}
    assert _COMPLETE_RESULTS[4] is True and slightly_different(model) == 1
    said = check_sentence({"validated": True}, model)
    assert said == ("SolidCraft rebuilt the script and no body is wrong, but 1 finished shape from Fusion differs "
                    "slightly. The list names it.")
    # A design with something wrong says that first.
    assert check_sentence({"validated": False}, model).endswith("do NOT match.")
    assert check_sentence({"validated": None}, model) is None
    counts = export_summary(model).splitlines()[0]
    assert counts == ("2 components exported, 0 items skipped, 0 kept as stored geometry, 0 Info notices, "
                      "1 finished shape that differs slightly")
    plain = {"warnings": []}
    assert check_sentence({"validated": True}, plain) == "SolidCraft rebuilt the script and the bodies match."
    assert export_summary(plain).splitlines()[0].endswith("0 Info notices")


def test_a_second_reading_may_not_make_a_right_body_slightly_different():
    from extract.second_look import _spoils
    seen = lambda validated, wrong=(), slight=(): NS(validated=validated, check={
        "compared": True, "wrong_bodies": list(wrong), "slight_bodies": list(slight), "extra_bodies": []})
    assert _spoils(seen(True), seen(True, slight=[2]))
    assert not _spoils(seen(True, slight=[2]), seen(True, slight=[2]))
    assert not _spoils(seen(False, wrong=[2]), seen(True, slight=[2]))
    assert _spoils(seen(True, slight=[2]), seen(False, wrong=[2]))
