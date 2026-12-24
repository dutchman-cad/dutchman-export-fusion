"""The action "build" with a stand-in for Fusion: what it refuses, and what it hands to Fusion."""
import importlib.util
import math
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as Thing
from unittest.mock import MagicMock

import pytest

HERE = Path(__file__).resolve()
TOOL = HERE.parents[2] / "tools" / "fusion-runner" / "DutchmanRunner" / "build.py"
spec = importlib.util.spec_from_file_location("runner_build", TOOL)
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


class Point:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def distanceTo(self, other):
        return math.dist((self.x, self.y, self.z), (other.x, other.y, other.z))


@pytest.fixture
def fusion(monkeypatch):
    """A Fusion that draws nothing, but takes every call and writes the file."""
    core, api, adsk = ModuleType("adsk.core"), ModuleType("adsk.fusion"), ModuleType("adsk")
    adsk.core, adsk.fusion = core, api
    core.Point3D = Thing(create=Point)
    core.ValueInput = Thing(createByReal=lambda v: ("cm", v), createByString=lambda v: v)
    for name in ("ObjectCollection", "Matrix3D", "Vector3D", "DocumentTypes", "SurfaceTypes", "HorizontalAlignments",
                 "VerticalAlignments"):
        setattr(core, name, MagicMock())
    for name in ("FeatureOperations", "ExtentDirections", "PatternDistanceType", "DesignTypes", "DistanceExtentDefinition"):
        setattr(api, name, MagicMock())
    api.FeatureHealthStates = Thing(ErrorFeatureHealthState=2)
    root = MagicMock()
    root.name, root.bRepBodies = "part", [Thing(name="Body1", volume=8.0, area=28.0)]
    root.sketches.addWithoutEdges.return_value.modelToSketchSpace = lambda p: p
    root.sketches.addWithoutEdges.return_value.sketchCurves.sketchLines.__iter__.side_effect = lambda: iter(())
    root.sketches.addWithoutEdges.return_value.sketchCurves.sketchArcs.__iter__.side_effect = lambda: iter(())
    root.sketches.addWithoutEdges.return_value.profiles.count = 1
    root.sketches.addWithoutEdges.return_value.sketchTexts.count = 0
    made = root.features.extrudeFeatures.add.return_value
    made.healthState = 0
    design = MagicMock(rootComponent=root, allComponents=[root])
    design.timeline.count = 2
    design.exportManager.createFusionArchiveExportOptions.side_effect = lambda path: path
    design.exportManager.execute.side_effect = lambda path: bool(Path(path).write_text("f3d"))
    api.Design = Thing(cast=lambda product: design)
    for name, module in (("adsk", adsk), ("adsk.core", core), ("adsk.fusion", api)):
        monkeypatch.setitem(sys.modules, name, module)
    app = MagicMock()
    return Thing(app=app, root=root, design=design, document=app.documents.add.return_value, made=made)


SKETCH = {"do": "sketch", "id": "s1", "on": "xy", "draw": [{"rectangle": [[0, 0, 0], [40, 20, 0]]}]}
EXTRUDE = {"do": "extrude", "id": "e1", "sketch": "s1", "distance": 10}


def job(*steps, **more):
    return {"action": "build", "name": "plate", "output": "made", "steps": list(steps), **more}


def test_a_block_is_drawn_saved_here_and_left_open(fusion, tmp_path):
    answer = build.build(fusion.app, job(SKETCH, EXTRUDE), str(tmp_path))
    assert answer == {"file": "made/plate.f3d", "steps": 2, "bodies": [
        {"component": "part", "name": "Body1", "volume_mm3": 8000.0, "area_mm2": 2800.0}]}
    assert (tmp_path / "made" / "plate.f3d").is_file()
    fusion.document.close.assert_not_called()
    fusion.document.saveAs.assert_not_called()
    lines = fusion.root.sketches.addWithoutEdges.return_value.sketchCurves.sketchLines
    corner = lines.addTwoPointRectangle.call_args[0][1]
    assert (corner.x, corner.y) == (4.0, 2.0), "Fusion counts in cm"
    assert sys.modules["adsk.fusion"].DistanceExtentDefinition.create.call_args[0][0] == ("cm", 1.0)


@pytest.mark.parametrize("steps, why", [
    ([{"do": "python", "code": "import os"}], "not a step this can draw"),
    ([{"do": ["extrude"]}], "not a step this can draw"),
    (["extrude"], "not a step this can draw"),
    ([{**EXTRUDE, "script": "x"}], "unknown field script"),
    ([], "steps has to be a list"),
    ({"do": "extrude"}, "steps has to be a list"),
])
def test_a_job_that_no_design_is_opened_for(fusion, tmp_path, steps, why):
    with pytest.raises(build.Refused, match=why):
        build.build(fusion.app, {**job(), "steps": steps}, str(tmp_path))
    fusion.app.documents.add.assert_not_called()


@pytest.mark.parametrize("change", [
    {"output": "../out"}, {"output": "/etc"}, {"output": "made/../../x"}, {"output": 5}, {"name": "../plate"}, {"name": "a/b"},
    {"name": ""}, {"name": None}, {"name": "x."},
])
def test_nothing_is_written_outside_of_the_base_folder(fusion, tmp_path, change):
    base = tmp_path / "base"
    base.mkdir()
    with pytest.raises(build.Refused):
        build.build(fusion.app, job(SKETCH, EXTRUDE, **change), str(base))
    assert [path.name for path in tmp_path.rglob("*")] == ["base"]


def test_an_output_on_another_computer_is_refused_before_it_is_looked_at(tmp_path, monkeypatch):
    monkeypatch.setattr(build.os.path, "realpath", lambda path, **more: pytest.fail("looked at"))
    for output in (r"\\host\share", "//host/share", r"/\host\share"):
        with pytest.raises(build.Refused, match="another computer"):
            build.target_path({"name": "part", "output": output}, str(tmp_path))


def test_a_link_out_of_the_base_folder_and_a_file_that_is_there(fusion, tmp_path):
    base, other = tmp_path / "base", tmp_path / "other"
    base.mkdir(), other.mkdir()
    try:
        (base / "made").symlink_to(other)
    except OSError:
        pytest.skip("no links here")
    with pytest.raises(build.Refused, match="below the base folder"):
        build.build(fusion.app, job(SKETCH, EXTRUDE), str(base))
    (base / "mine").mkdir()
    (base / "mine" / "plate.f3d").write_text("old")
    with pytest.raises(build.Refused, match="there already"):
        build.build(fusion.app, job(SKETCH, EXTRUDE, output="mine"), str(base))
    assert (base / "mine" / "plate.f3d").read_text() == "old"


@pytest.mark.parametrize("step, why", [
    ({**EXTRUDE, "distance": True}, "step 2 .extrude.: distance has to be a number"),
    ({**EXTRUDE, "distance": float("nan")}, "distance has to be a number"),
    ({**EXTRUDE, "distance": 0}, "other than 0"),
    ({**EXTRUDE, "operation": "__class__"}, "operation has to be one of"),
    ({**EXTRUDE, "sketch": "s2"}, "no sketch 's2'"),
    ({**EXTRUDE, "profile": 4}, "profile has to be"),
    ({**EXTRUDE, "in": "lid"}, "no component 'lid'"),
    ({**EXTRUDE, "id": "s1"}, "another step has it"),
    ({**SKETCH, "id": "s2", "on": "rootComponent"}, "on has to be one of"),
    ({**SKETCH, "id": "s2", "draw": [{"circle": [[0, 0, 5], 3]}]}, "5 mm away from the sketch's plane"),
    ({**SKETCH, "id": "s2", "draw": [{"helix": [[0, 0, 0]]}]}, "doesn't know 'helix'"),
    ({**SKETCH, "id": "s2", "draw": [{"line": [[0, 0, 0], [9, 0, 0]], "circle": [[0, 0, 0], 3]}]}, "one curve, point, or text"),
    ({**SKETCH, "id": "s2", "draw": [{"line": [[0, 0, 0], [9, 0, 0]], "construction": 1}]}, "construction has to be true or false"),
    ({**SKETCH, "id": "s2", "draw": [{"spline": [[0, 0, 0]]}]}, "2 to 100 points"),
    ({**SKETCH, "id": "s2", "draw": [{"spline": [[0, 0, 0], [9, 0, 0], [0, 0, 0]]}]}, "two points of a spline are the same"),
    ({**SKETCH, "id": "s2", "draw": [{"ellipse": [[0, 0, 0], [20, 0, 0], [25, 5, 0]]}]}, "no ellipse with that axis"),
    ({**SKETCH, "id": "s2", "draw": [{"polygon": [[0, 0, 0], [9, 0, 0], 2]}]}, "sides has to be a whole number from 3 to 100"),
    ({**SKETCH, "id": "s2", "draw": [{"slot": [[0, 0, 0], [9, 0, 0], 0]}]}, "width has to be more than 0"),
    ({**SKETCH, "id": "s2", "draw": [{"text": {"text": "A"}}]}, "text has to be an object with the fields"),
    ({**SKETCH, "in": ["lid"], "id": "s2"}, "no component .'lid'."),
    ({**EXTRUDE, "profile": "text"}, "has no text"),
    ({"do": "mirror", "of": ["s1"], "plane": "yz"}, "no step with the id 's1' that makes a shape"),
    ({"do": "circular-pattern", "of": ["s1"], "axis": "x", "count": 1000}, "has to be|no step with the id"),
])
def test_a_refused_step_closes_the_design_and_leaves_no_file(fusion, tmp_path, step, why):
    with pytest.raises(build.Refused, match=why):
        build.build(fusion.app, job(SKETCH, step), str(tmp_path))
    fusion.document.close.assert_called_once_with(False)
    assert not list(tmp_path.rglob("*.f3d"))


def test_what_fusion_says_no_to_is_passed_on(fusion, tmp_path):
    fusion.made.healthState, fusion.made.errorOrWarningMessage = 2, "No target body"
    with pytest.raises(build.Refused, match="step 2 .extrude.: Fusion marks the step as failed: No target body"):
        build.build(fusion.app, job(SKETCH, EXTRUDE), str(tmp_path))
    fusion.root.features.extrudeFeatures.add.side_effect = RuntimeError("3 : bad\nvalue")
    with pytest.raises(build.Refused, match="Fusion says: 3 : bad value"):
        build.build(fusion.app, job(SKETCH, EXTRUDE), str(tmp_path))
    assert fusion.document.close.call_count == 2


def test_a_point_inside_picks_the_area():
    def ring(*corners):
        curves = []
        for a, b in zip(corners, corners[1:] + corners[:1]):
            measure = Thing(getParameterExtents=lambda: (True, 0, 1),
                            getStrokes=lambda low, high, tol, a=a, b=b: (True, [Point(*a, 0), Point(*b, 0)]))
            curves.append(Thing(geometry=Thing(evaluator=measure)))
        return Thing(profileCurves=curves)
    drawer = build.Builder(None, None, Thing(rootComponent=None))
    frame = Thing(profileLoops=[ring((0, 0), (9, 0), (9, 9), (0, 9)), ring((3, 3), (6, 3), (6, 6), (3, 6))])
    assert drawer.in_profile(frame, Point(1, 1, 0))
    assert not drawer.in_profile(frame, Point(4, 4, 0)) and not drawer.in_profile(frame, Point(10, 4, 0))


def sketched(fusion, tmp_path, *draw):
    """The stand-in's sketch after a job drew these entries into it."""
    build.build(fusion.app, job({**SKETCH, "draw": list(draw)}), str(tmp_path))
    return fusion.root.sketches.addWithoutEdges.return_value


def places(call):
    return [(round(spot.x, 9), round(spot.y, 9)) for spot in call.args if isinstance(spot, Point)]


def test_a_slot_is_two_lines_and_two_half_circles_that_share_their_ends(fusion, tmp_path):
    curves = sketched(fusion, tmp_path, {"slot": [[0, 0, 0], [20, 0, 0], 8]}).sketchCurves
    assert [places(call) for call in curves.sketchLines.addByTwoPoints.call_args_list] == [
        [(0.0, -0.4), (2.0, -0.4)], [(2.0, 0.4), (0.0, 0.4)]]
    round_ends = curves.sketchArcs.addByThreePoints.call_args_list
    assert [places(call) for call in round_ends] == [[(2.4, 0.0)], [(-0.4, 0.0)]]
    line = curves.sketchLines.addByTwoPoints.return_value
    assert round_ends[0].args[0] is line.endSketchPoint and round_ends[0].args[2] is line.startSketchPoint


def test_a_polygon_is_closed_and_can_be_construction_geometry(fusion, tmp_path):
    lines = sketched(fusion, tmp_path, {"polygon": [[0, 0, 0], [10, 0, 0], 4], "construction": True}).sketchCurves.sketchLines
    assert [places(call) for call in lines.addByTwoPoints.call_args_list] == [
        [(1.0, 0.0), (0.0, 1.0)], [(-1.0, 0.0)], [(0.0, -1.0)], []]
    assert lines.addByTwoPoints.call_args.args == (
        lines.addByTwoPoints.return_value.endSketchPoint, lines.addByTwoPoints.return_value.startSketchPoint)
    assert lines.addByTwoPoints.return_value.isConstruction is True


def test_an_ellipse_a_spline_and_a_point(fusion, tmp_path):
    sketch = sketched(fusion, tmp_path, {"ellipse": [[0, 0, 0], [20, 0, 0], [0, 10, 0]]},
                      {"spline": [[0, 0, 0], [10, 6, 0], [20, 0, 0]]}, {"point": [5, 5, 0]})
    assert places(sketch.sketchCurves.sketchEllipses.add.call_args) == [(0.0, 0.0), (2.0, 0.0), (0.0, 1.0)]
    fitted = sys.modules["adsk.core"].ObjectCollection.create.return_value
    assert sketch.sketchCurves.sketchFittedSplines.add.call_args.args == (fitted,)
    assert [places(call)[0] for call in fitted.add.call_args_list] == [(0.0, 0.0), (1.0, 0.6), (2.0, 0.0)]
    assert places(sketch.sketchPoints.add.call_args) == [(0.5, 0.5)]


LETTERS = {"text": {"text": "AB", "font": "Arial", "height": 8, "at": [0, 0, 0], "to": [60, 12, 0]}}


def test_text_has_the_font_that_the_job_names_and_can_be_extruded(fusion, tmp_path):
    texts = fusion.root.sketches.addWithoutEdges.return_value.sketchTexts
    texts.count, texts.add.return_value.fontName, texts.add.return_value.text = 1, "Arial", "AB"
    build.build(fusion.app, job({**SKETCH, "draw": [LETTERS]}, {**EXTRUDE, "profile": "text"}), str(tmp_path))
    texts.createInput2.assert_called_once_with("AB", 0.8)
    assert texts.createInput2.return_value.fontName == "Arial"
    texts.item.assert_called_once_with(0)


@pytest.mark.parametrize("change, drawn, why", [
    ({}, {"fontName": "Other"}, "took the font 'Other' instead of 'Arial'"),
    ({}, {"text": "A"}, "another text"),
    ({"font": "C:\\x.ttf"}, {}, "not a file"),
    ({"to": [60, 0, 0]}, {}, "opposite corners"),
    ({"text": "A\nB"}, {}, "printable"),
])
def test_text_that_would_look_different_is_refused(fusion, tmp_path, change, drawn, why):
    made = fusion.root.sketches.addWithoutEdges.return_value.sketchTexts.add.return_value
    made.fontName, made.text = "Arial", "AB"
    for name, value in drawn.items():
        setattr(made, name, value)
    with pytest.raises(build.Refused, match=why):
        sketched(fusion, tmp_path, {"text": {**LETTERS["text"], **change}})


def test_a_call_that_this_fusion_does_not_have_is_a_refused_step(fusion, tmp_path):
    fusion.root.features.extrudeFeatures.createInput.side_effect = AttributeError("no attribute 'createInput'")
    with pytest.raises(build.Refused, match="step 2 .extrude.: this version of Fusion"):
        build.build(fusion.app, job(SKETCH, EXTRUDE), str(tmp_path))
    assert not list(tmp_path.rglob("*.f3d"))
    with pytest.raises(build.Refused, match="doesn't let an add-in set wings"):
        build.Builder.put(Thing(), "wings", 1)
