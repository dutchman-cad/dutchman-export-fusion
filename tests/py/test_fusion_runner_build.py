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
                 "VerticalAlignments", "Curve3DTypes"):
        setattr(core, name, MagicMock())
    for name in ("FeatureOperations", "ExtentDirections", "PatternDistanceType", "DesignTypes", "DistanceExtentDefinition",
                 "PointContainment", "CalculationAccuracy", "SweepOrientationTypes",
                 "ThreadLocations", "SurfaceContinuityTypes", "JointGeometry", "JointKeyPointTypes", "JointDirections",
                 "ThroughAllExtentDefinition", "ToEntityExtentDefinition", "ThinExtrudeWallLocation", "SurfaceExtendTypes"):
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
    return Thing(app=app, root=root, design=design, document=app.documents.add.return_value, made=made, more=[])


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
    ({**SKETCH, "id": "s2", "draw": [{"line": [[0, 0, 0], [9, 0, 0]], "construction": 1}]},
     "construction has to be true or false"),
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


def picked(inside):
    """A face, an edge, or a sketch curve that has the points for which `inside(x, y, z)` in mm is true."""
    last = []

    def look(spot):
        last[:] = [spot]
        return inside(*(round(v * 10, 6) for v in (spot.x, spot.y, spot.z))), 0.5
    measure = Thing(getParameterAtPoint=look, isParameterOnFace=lambda where: True, getParameterExtents=lambda: (True, 0, 1),
                    getPointAtParameter=lambda where: (True, last[0]))
    return Thing(evaluator=measure)


def block(name="Body1", x0=0, x1=40):
    """A stand-in for a block from x0 to x1, 20 mm deep and 10 mm high, with its top, its front, and one edge."""
    def within(x, y, z):
        return x0 <= x <= x1 and 0 <= y <= 20 and 0 <= z <= 10
    kinds = sys.modules["adsk.fusion"].PointContainment
    top, front = picked(lambda x, y, z: within(x, y, z) and z == 10), picked(lambda x, y, z: within(x, y, z) and y == 0)
    for face in (top, front):
        face.geometry = Thing(surfaceType=sys.modules["adsk.core"].SurfaceTypes.PlaneSurfaceType)
    body = Thing(name=name, isSolid=True, volume=8.0, area=28.0, faces=[top, front], vertices=[],
                 edges=[picked(lambda x, y, z: within(x, y, z) and y == 0 and z == 10)], at=Point((x0 + x1) / 20, 1.0, 0.5))
    body.pointContainment = lambda spot: (kinds.PointInsidePointContainment if within(spot.x * 10, spot.y * 10, spot.z * 10)
                                          else kinds.PointOutsidePointContainment)
    body.getPhysicalProperties = lambda accuracy: Thing(centerOfMass=body.at)
    return body


def drawn(fusion, tmp_path, *steps):
    """Draw these steps after a sketch in a design that has two blocks. Gives the features of the design."""
    fusion.root.bRepBodies = [block(), block("Body2", 60, 80), *fusion.more]
    # The stand-in has one sketch for all planes, so every point is taken to lie on it.
    fusion.root.sketches.addWithoutEdges.return_value.modelToSketchSpace = lambda spot: Point(spot.x, spot.y, 0)
    build.build(fusion.app, job(SKETCH, *steps), str(tmp_path))
    return fusion.root.features


def collected():
    """What was put into Fusion's collections; the stand-in has one for all of them."""
    return [call.args[0] for call in sys.modules["adsk.core"].ObjectCollection.create.return_value.add.call_args_list]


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


def test_a_shell_opens_faces_and_can_grow_to_both_sides(fusion, tmp_path):
    features = drawn(fusion, tmp_path, {"do": "shell", "faces": [[20, 10, 10]], "inside": 2, "outside": 1})
    make = features.shellFeatures.createInput.return_value
    assert (make.insideThickness, make.outsideThickness) == (("cm", 0.2), ("cm", 0.1))
    assert collected() == [fusion.root.bRepBodies[0].faces[0]]


def test_draft_split_combine_and_scale(fusion, tmp_path):
    features = drawn(
        fusion, tmp_path,
        {"do": "draft", "faces": [[20, 0, 5]], "plane": "xy", "angle": 3, "flip": True},
        {"do": "split-body", "bodies": [[20, 10, 5]], "tool": {"face": [70, 10, 10]}, "extend": False},
        {"do": "split-face", "faces": [[20, 10, 10]], "tool": {"body": [70, 10, 5]}},
        {"do": "combine", "target": [20, 10, 5], "tools": [[70, 10, 5]], "operation": "cut", "keep_tools": True},
        {"do": "scale", "bodies": [[20, 10, 5]], "factor": [1, 1, 2]})
    one, two = fusion.root.bRepBodies
    assert features.draftFeatures.createInput.call_args.args == ([one.faces[1]], fusion.root.xYConstructionPlane, False)
    assert features.draftFeatures.createInput.return_value.isDirectionFlipped is True
    assert features.splitBodyFeatures.createInput.call_args.args[1:] == (two.faces[0], False)
    assert features.splitFaceFeatures.createInput.call_args.args[1:] == (two, True)
    make = features.combineFeatures.createInput.return_value
    assert features.combineFeatures.createInput.call_args.args[0] is one and make.isKeepToolBodies is True
    assert make.operation is sys.modules["adsk.fusion"].FeatureOperations.CutFeatureOperation
    assert features.scaleFeatures.createInput.call_args.args[1] is fusion.root.originConstructionPoint
    features.scaleFeatures.createInput.return_value.setToNonUniform.assert_called_once_with(("cm", 1.0), ("cm", 1.0), ("cm", 2.0))


def test_a_move_turns_about_its_point_and_then_shifts(fusion):
    drawer = build.Builder(sys.modules["adsk.core"], None, Thing(rootComponent=None))
    _, rows = drawer.matrix({"axis": "z", "angle": 90, "at": [10, 0, 0]}, [0.0, 0.0, 5.0])
    spot = (2.0, 0.0, 0.0)  # 10 mm to the right of the axis goes 10 mm behind it
    assert [round(sum(row[k] * spot[k] for k in range(3)) + row[3], 9) for row in rows] == [1.0, 1.0, 5.0]
    _, rows = drawer.matrix({"axis": "y", "angle": 90}, [0.0, 0.0, 0.0])
    assert [round(row[2], 9) for row in rows] == [1.0, 0.0, 0.0], "z turns to x about y"


def test_a_move_that_ends_elsewhere_is_refused(fusion, tmp_path):
    step = {"do": "move", "bodies": [[20, 10, 5]], "by": [50, 0, 0]}
    with pytest.raises(build.Refused, match="another place than the step says"):
        drawn(fusion, tmp_path, step)

    def moves(make):
        fusion.root.bRepBodies[0].at = Point(7.0, 1.0, 0.5)
        return MagicMock()
    fusion.root.features.moveFeatures.add.side_effect = moves
    drawn(fusion, tmp_path, step)


def test_a_copy_stays_in_place_or_is_moved_itself(fusion, tmp_path):
    features = drawn(fusion, tmp_path, {"do": "move", "bodies": [[20, 10, 5]], "copy": True})
    features.copyPasteBodies.add.assert_called_once()
    features.moveFeatures.add.assert_not_called()


@pytest.mark.parametrize("step, why", [
    ({"do": "shell", "faces": [[20, 10, 10]]}, "needs the thickness"),
    ({"do": "shell", "inside": 2}, "either faces to open, or bodies"),
    ({"do": "shell", "faces": [[50, 10, 10]], "inside": 2}, "0 faces are at .50, 10, 10."),
    ({"do": "shell", "faces": [[20, 0, 10]], "inside": 2}, "2 faces are at"),
    ({"do": "draft", "faces": [[20, 0, 5]], "plane": "xy", "angle": 0}, "other than 0"),
    ({"do": "split-body", "bodies": [[20, 10, 5], [21, 10, 5]], "tool": "xy"}, "in the same body"),
    ({"do": "split-body", "bodies": [[20, 10, 5]], "tool": {"file": "x"}}, "tool has to be one of"),
    ({"do": "split-body", "bodies": [[20, 10, 5]], "tool": {"sketch": "s1", "at": [1, 1, 0]}}, "0 curves of the sketch 's1'"),
    ({"do": "combine", "target": [20, 10, 5], "tools": [[30, 10, 5]]}, "the target is one of the tools"),
    ({"do": "combine", "target": [20, 10, 5], "tools": [[70, 10, 5]], "operation": "new"}, "operation has to be one of: join"),
    ({"do": "scale", "bodies": [[20, 10, 5]], "factor": [1, 2]}, "one number, or three"),
    ({"do": "scale", "bodies": [[20, 10, 5]], "factor": 0}, "factor has to be a number"),
    ({"do": "move", "bodies": [[20, 10, 5]]}, "needs by, turn, or both"),
    ({"do": "move", "bodies": [[20, 10, 5]], "turn": {"axis": "w", "angle": 3}}, "axis has to be one of"),
])
def test_what_the_steps_on_bodies_refuse(fusion, tmp_path, step, why):
    with pytest.raises(build.Refused, match=why):
        drawn(fusion, tmp_path, step)
    assert not list(tmp_path.rglob("*.f3d"))


def with_curves(fusion, *spots):
    """Give the stand-in's sketch one curve at each of these points, and paths that take what they get."""
    sketch = fusion.root.sketches.addWithoutEdges.return_value
    found = [Thing(geometry=picked(lambda x, y, z, spot=spot: (x, y, z) == spot)) for spot in spots]
    sketch.sketchCurves.__iter__.side_effect = lambda: iter(found)
    fusion.root.features.createPath.side_effect = lambda curves, chain: Thing(curves=curves, chain=chain, count=len(spots))
    return found


def on_sketch(*spot):
    return {"sketch": "s1", "at": list(spot)}


def test_a_sweep_along_two_curves_with_a_twist(fusion, tmp_path):
    curves = with_curves(fusion, (0, 5, 0), (0, 9, 0))
    features = drawn(fusion, tmp_path, {"do": "sweep", "sketch": "s1", "path": [on_sketch(0, 5, 0), on_sketch(0, 9, 0)],
                                        "twist": 90, "orientation": "parallel", "operation": "join"})
    assert collected() == curves
    make = features.sweepFeatures.createInput.return_value
    assert make.twistAngle == "90.0 deg"
    assert make.orientation is sys.modules["adsk.fusion"].SweepOrientationTypes.ParallelOrientationType


def test_a_loft_from_a_face_to_a_sketch_with_rails(fusion, tmp_path):
    curve, = with_curves(fusion, (0, 5, 0))
    features = drawn(fusion, tmp_path, {"do": "loft", "sections": [
        {"face": [20, 10, 10], "end": "tangent", "weight": 2}, {"sketch": "s1"}, {"point": [0, 0, 40], "end": "sharp"}],
        "rails": [[on_sketch(0, 5, 0)]]})
    make = features.loftFeatures.createInput.return_value
    added = [call.args[0] for call in make.loftSections.add.call_args_list]
    assert added[0] is fusion.root.bRepBodies[0].faces[0] and len(added) == 3
    section = make.loftSections.add.return_value
    section.setTangentEndCondition.assert_called_once_with(("cm", 2.0))
    section.setPointSharpEndCondition.assert_called_once_with()
    section.setFreeEndCondition.assert_not_called()
    assert make.centerLineOrRails.addRail.call_args.args[0].curves is curve
    make.centerLineOrRails.addCenterLine.assert_not_called()


@pytest.mark.parametrize("step, why", [
    ({"do": "sweep", "sketch": "s1"}, "path has to be a list"),
    ({"do": "sweep", "sketch": "s1", "path": [on_sketch(0, 5, 0), on_sketch(0, 5, 0)]}, "are the same curve"),
    ({"do": "sweep", "sketch": "s1", "path": [on_sketch(0, 5, 0), on_sketch(0, 9, 0)], "rail": [on_sketch(0, 6, 0)]},
     "0 curves of the sketch"),
    ({"do": "sweep", "sketch": "s1", "path": [on_sketch(0, 5, 0)]}, "aren't one path"),
    ({"do": "loft", "sections": [{"sketch": "s1"}]}, "at least two sections"),
    ({"do": "loft", "sections": [{"sketch": "s1"}, {"point": [0, 0, 5]}, {"sketch": "s1"}]},
     "section 2: only the first and the last"),
    ({"do": "loft", "sections": [{"sketch": "s1", "end": "tangent"}, {"sketch": "s1"}]}, "end has to be one of: free, direction"),
    ({"do": "loft", "sections": [{"sketch": "s1", "weight": 2}, {"sketch": "s1"}]}, "'free' has no weight"),
    ({"do": "loft", "sections": [{"sketch": "s1", "profile": "all"}, {"sketch": "s1"}]}, "one area"),
    ({"do": "loft", "sections": [{"sketch": "s1"}, {"sketch": "s1"}], "rails": [], "center_line": []},
     "either rails or a center line"),
])
def test_what_sweep_and_loft_refuse(fusion, tmp_path, step, why):
    with_curves(fusion, (0, 5, 0), (0, 9, 0))
    with pytest.raises(build.Refused, match=why):
        drawn(fusion, tmp_path, step)


def test_holes_with_a_head_and_up_to_a_face(fusion, tmp_path):
    def cut(make):
        for body in fusion.root.bRepBodies:
            body.volume -= 0.1
        return MagicMock()
    holes = fusion.root.features.holeFeatures
    holes.add.side_effect = cut
    base = {"do": "hole", "at": [20, 10, 10], "diameter": 5}
    drawn(fusion, tmp_path, {**base, "to": {"face": [70, 10, 10]}, "counterbore": {"diameter": 9, "depth": 4}, "tip": 118},
          {**base, "through": True, "countersink": {"diameter": 10, "angle": 90}})
    holes.createCounterboreInput.assert_called_once_with(("cm", 0.5), ("cm", 0.9), ("cm", 0.4))
    make = holes.createCounterboreInput.return_value
    make.setOneSideToExtent.assert_called_once_with(fusion.root.bRepBodies[1].faces[0], False)
    assert make.tipAngle == "118.0 deg"
    holes.createCountersinkInput.assert_called_once_with(("cm", 0.5), ("cm", 1.0), "90.0 deg")
    holes.createSimpleInput.assert_not_called()


METRIC = {"do": "thread", "faces": [[90, 5, 5]], "type": "ISO Metric profile", "size": "M6x1", "class": "6H"}


def threaded(fusion, got="M6x1"):
    """A design that also has a round hole at [90, 5, 5]."""
    pin = picked(lambda x, y, z: (x, y, z) == (90, 5, 5))
    pin.geometry, pin.isParamReversed = Thing(surfaceType=sys.modules["adsk.core"].SurfaceTypes.CylinderSurfaceType), True
    fusion.more = [Thing(name="Body3", isSolid=True, volume=1.0, area=1.0, faces=[pin], edges=[], vertices=[])]
    threads = fusion.root.features.threadFeatures
    threads.threadDataQuery.allThreadTypes = ("ISO Metric profile", "ISO Pipe Threads")
    threads.add.return_value.threadInfo = Thing(threadType="ISO Metric profile", threadDesignation=got, threadClass="6H")
    return threads, pin


def test_a_thread_on_a_hole_over_a_part_of_its_length(fusion, tmp_path):
    threads, pin = threaded(fusion)
    drawn(fusion, tmp_path, {**METRIC, "length": 6, "from": "low", "left": True})
    threads.createThreadInfo.assert_called_once_with(True, "ISO Metric profile", "M6x1", "6H")
    make = threads.createInput.return_value
    assert (make.isModeled, make.isRightHanded, make.isFullLength) == (False, False, False)
    assert (make.threadLength, make.threadOffset) == (("cm", 0.6), ("cm", 0.0))
    assert make.threadLocation is sys.modules["adsk.fusion"].ThreadLocations.LowEndThreadLocation
    assert collected() == [pin]


@pytest.mark.parametrize("change, got, why", [
    ({"type": "Mine"}, "M6x1", "type has to be one of: ISO Metric profile, ISO Pipe Threads"),
    ({"offset": 2}, "M6x1", "need a length"),
    ({"faces": [[20, 10, 10]]}, "M6x1", "needs round faces"),
    ({}, "M6x0.75", "made the thread M6x0.75 6H instead"),
    ({"size": 6}, "M6x1", "size has to be a text"),
])
def test_what_a_thread_refuses(fusion, tmp_path, change, got, why):
    threaded(fusion, got)
    with pytest.raises(build.Refused, match=why):
        drawn(fusion, tmp_path, {**METRIC, **change})


@pytest.mark.parametrize("change, why", [
    ({}, "exactly one of depth, to, and"),
    ({"depth": 5, "to": "xy"}, "exactly one of depth, to, and"),
    ({"depth": 5, "counterbore": {"diameter": 4, "depth": 2}}, "wider than the hole"),
    ({"depth": 5, "counterbore": {"diameter": 9}}, "counterbore has to be an object with the fields: diameter, depth"),
    ({"depth": 5, "counterbore": {}, "countersink": {}}, "either a counterbore or a countersink"),
    ({"depth": 5}, "takes nothing away"),
])
def test_what_a_hole_refuses(fusion, tmp_path, change, why):
    with pytest.raises(build.Refused, match=why):
        drawn(fusion, tmp_path, {"do": "hole", "at": [20, 10, 10], "diameter": 5, **change})


def test_planes_of_every_kind_and_a_sketch_on_one(fusion, tmp_path):
    curve, = with_curves(fusion, (0, 5, 0))
    drawn(fusion, tmp_path,
          {"do": "plane", "id": "p1", "from": "xy", "offset": 5},
          {"do": "plane", "from": "p1", "axis": {"edge": [20, 0, 10]}, "angle": 30},
          {"do": "plane", "from": "xy", "round": [20, 10, 10], "angle": 0},
          {"do": "plane", "between": ["xy", {"face": [20, 10, 10]}]},
          {"do": "plane", "points": [[0, 0, 0], [40, 0, 0], [0, 20, 5]]},
          {"do": "plane", "edges": [[20, 0, 10], [70, 0, 10]]},
          {"do": "plane", "curve": on_sketch(0, 5, 0), "part": 0.5},
          {**SKETCH, "id": "s2", "on": "p1"})
    planes, (one, two) = fusion.root.constructionPlanes, fusion.root.bRepBodies
    make, first = planes.createInput.return_value, planes.add.return_value
    make.setByAngle.assert_called_once_with(one.edges[0], "30.0 deg", first)
    make.setByTangent.assert_called_once_with(one.faces[0], "0.0 deg", fusion.root.xYConstructionPlane)
    make.setByTwoPlanes.assert_called_once_with(fusion.root.xYConstructionPlane, one.faces[0])
    assert make.setByThreePoints.call_args.args[0] is fusion.root.originConstructionPoint
    make.setByTwoEdges.assert_called_once_with(one.edges[0], two.edges[0])
    make.setByDistanceOnPath.assert_called_once_with(curve, ("cm", 0.5))
    assert fusion.root.sketches.addWithoutEdges.call_args.args == (first,)


def test_axes_of_every_kind_and_steps_that_use_them(fusion, tmp_path):
    features = drawn(
        fusion, tmp_path,
        {"do": "axis", "id": "a1", "edge": [20, 0, 10]}, {"do": "axis", "points": [[0, 0, 0], [40, 20, 0]]},
        {"do": "axis", "between": ["xy", "xz"]}, {"do": "axis", "round": [20, 10, 10]},
        {"do": "axis", "square_to": [20, 10, 10]}, {"do": "revolve", "id": "r1", "sketch": "s1", "axis": "a1"},
        {"do": "circular-pattern", "of": ["r1"], "axis": {"edge": [70, 0, 10]}, "count": 3})
    make, (one, two) = fusion.root.constructionAxes.createInput.return_value, fusion.root.bRepBodies
    make.setByEdge.assert_called_once_with(one.edges[0])
    make.setByTwoPlanes.assert_called_once_with(fusion.root.xYConstructionPlane, fusion.root.xZConstructionPlane)
    make.setByCircularFace.assert_called_once_with(one.faces[0])
    assert make.setByPerpendicularAtPoint.call_args.args[0] is one.faces[0]
    assert features.revolveFeatures.createInput.call_args.args[1] is fusion.root.constructionAxes.add.return_value
    assert features.circularPatternFeatures.createInput.call_args.args[1] is two.edges[0]


def test_a_pattern_along_a_path(fusion, tmp_path):
    with_curves(fusion, (0, 5, 0))
    features = drawn(fusion, tmp_path, EXTRUDE, {"do": "path-pattern", "of": ["e1"], "path": [on_sketch(0, 5, 0)], "count": 4,
                                                 "spacing": 8, "turn": True})
    given = features.pathPatternFeatures.createInput.call_args.args
    assert given[2:4] == (("cm", 4), ("cm", 0.8))
    make = features.pathPatternFeatures.createInput.return_value
    assert (make.isOrientationAlongPath, make.isSymmetric, make.startPoint) == (True, False, ("cm", 0.0))


@pytest.mark.parametrize("step, why", [
    ({"do": "plane", "from": "xy"}, "exactly one way: from, offset; from, axis, angle"),
    ({"do": "plane", "from": "xy", "offset": 5, "angle": 5}, "exactly one way"),
    ({"do": "plane", "id": "xy", "from": "xy", "offset": 5}, "every design has 'xy' already"),
    ({"do": "plane", "between": ["xy", "xy"]}, "two entries of between are the same"),
    ({"do": "plane", "points": [[0, 0, 0], [1, 0, 0]]}, "points has to be a list with 3 entries"),
    ({"do": "axis", "edge": [20, 10, 10]}, "0 edges are at"),
    ({"do": "revolve", "sketch": "s1", "axis": "s1"}, "axis has to be one of: x, y, z"),
    ({"do": "path-pattern", "of": ["s1"], "path": [], "count": 3, "spacing": 5}, "no step with the id 's1'"),
])
def test_what_planes_and_axes_refuse(fusion, tmp_path, step, why):
    with pytest.raises(build.Refused, match=why):
        drawn(fusion, tmp_path, step)


def sheet(name="Sheet1", y=50):
    """A stand-in for a flat surface body around [0, y, 0]."""
    face = picked(lambda *spot: spot[1:] == (y, 0))
    face.geometry = Thing(surfaceType=sys.modules["adsk.core"].SurfaceTypes.PlaneSurfaceType)
    return Thing(name=name, isSolid=False, volume=0.0, area=4.0, faces=[face], edges=[], vertices=[])


def test_open_curves_make_a_surface(fusion, tmp_path):
    curve, = with_curves(fusion, (0, 5, 0))
    open_one = {"curves": [on_sketch(0, 5, 0)], "surface": True}
    features = drawn(fusion, tmp_path, {"do": "extrude", "distance": 5, **open_one}, {"do": "revolve", "axis": "x", **open_one},
                     {"do": "loft", "sections": [{"sketch": "s1"}, {"sketch": "s1"}], "surface": True})
    assert fusion.root.createOpenProfile.call_args.args == (curve, False)
    for kind in (features.extrudeFeatures, features.revolveFeatures, features.loftFeatures):
        assert kind.createInput.return_value.isSolid is False


def test_open_curves_make_a_thin_wall(fusion, tmp_path):
    curve, = with_curves(fusion, (0, 5, 0))
    features = drawn(fusion, tmp_path, {"do": "extrude", "distance": 5, "curves": [on_sketch(0, 5, 0)],
                                        "wall": {"thickness": 2, "side": "two"}})
    assert fusion.root.createOpenProfile.call_args.args == (curve, False)
    make, sides = features.extrudeFeatures.createInput.return_value, sys.modules["adsk.fusion"].ThinExtrudeWallLocation
    make.setThinExtrude.assert_called_once_with(sides.Side2, ("cm", 0.2))
    assert make.isSolid is not False


def test_patch_stitch_and_thicken(fusion, tmp_path):
    curves = with_curves(fusion, (0, 5, 0), (0, 9, 0))
    fusion.more = [sheet(), sheet("Sheet2", 60)]
    features = drawn(fusion, tmp_path,
                     {"do": "patch", "curves": [on_sketch(0, 5, 0), on_sketch(0, 9, 0)], "meets": "tangent"},
                     {"do": "stitch", "bodies": [[3, 50, 0], [3, 60, 0]], "operation": "join"},
                     {"do": "thicken", "bodies": [[3, 50, 0]], "thickness": -2, "symmetric": False})
    assert collected() == [*curves, *fusion.more, fusion.more[0]]
    assert (features.patchFeatures.createInput.return_value.continuity
            is sys.modules["adsk.fusion"].SurfaceContinuityTypes.TangentSurfaceContinuityType)
    assert features.stitchFeatures.createInput.call_args.args[1] == ("cm", 0.01)
    assert features.thickenFeatures.createInput.call_args.args[1:3] == (("cm", -0.2), False)


def pieces(fusion):
    cells = [Thing(cellBody=sheet(y=y), isSelected=True) for y in (50, 60)]
    make = fusion.root.features.trimFeatures.createInput.return_value
    make.bRepCells.count, make.bRepCells.item.side_effect = 2, cells.__getitem__
    return make, cells


def test_a_trim_takes_away_only_the_piece_it_names(fusion, tmp_path):
    make, cells = pieces(fusion)
    features = drawn(fusion, tmp_path, {"do": "trim", "tool": "yz", "remove": [[3, 60, 0]]})
    assert [cell.isSelected for cell in cells] == [False, True]
    features.trimFeatures.add.assert_called_once_with(make)
    make.cancel.assert_not_called()


@pytest.mark.parametrize("remove, why", [([[3, 55, 0]], "0 pieces are at"), ([[3, 50, 0], [3, 60, 0]], "every piece away")])
def test_a_refused_trim_lets_the_design_go(fusion, tmp_path, remove, why):
    make, _ = pieces(fusion)
    with pytest.raises(build.Refused, match=why):
        drawn(fusion, tmp_path, {"do": "trim", "tool": "yz", "remove": remove})
    make.cancel.assert_called_once_with()


def test_offset_and_deleted_faces(fusion, tmp_path):
    step = {"do": "offset-face", "faces": [[20, 10, 10]], "distance": 3}
    with pytest.raises(build.Refused, match="moves no face"):
        drawn(fusion, tmp_path, step)

    def grow(make):
        fusion.root.bRepBodies[0].volume += 1
        return MagicMock()
    fusion.root.features.offsetFacesFeatures.add.side_effect = grow
    features = drawn(fusion, tmp_path, step, {"do": "delete-face", "faces": [[20, 10, 10]]})
    features.deleteFaceFeatures.add.assert_called_once()


@pytest.mark.parametrize("step, why", [
    ({"do": "extrude", "distance": 5, "curves": [on_sketch(0, 5, 0)]}, "either a surface, with .surface.: true, or a thin wall"),
    ({"do": "extrude", "distance": 5, "surface": True, "sketch": "s1", "curves": []}, "either curves, or a sketch"),
    ({"do": "stitch", "bodies": [[20, 10, 5]]}, "only surface bodies"),
    ({"do": "thicken", "bodies": [[20, 10, 5]], "thickness": 2}, "only a surface body"),
    ({"do": "thicken", "faces": [[20, 10, 10]], "thickness": 0}, "other than 0"),
    ({"do": "patch"}, "curves has to be a list"),
])
def test_what_the_surface_steps_refuse(fusion, tmp_path, step, why):
    with pytest.raises(build.Refused, match=why):
        drawn(fusion, tmp_path, step)


@pytest.mark.parametrize("step, why", [
    ({"do": "base-flange", "sketch": "s1"}, "makes a base flange isn't confirmed yet"),
    ({"do": "base-flange", "sketch": "s1", "side": "both"}, "side has to be one of: one, two"),
    ({"do": "edge-flange", "edges": [[20, 0, 10]], "height": 15}, "makes an edge flange isn't confirmed yet"),
    ({"do": "edge-flange", "edges": [[20, 0, 10]]}, "height has to be a number"),
    ({"do": "bend", "face": [20, 10, 10], "line": on_sketch(0, 5, 0)}, "makes a bend isn't confirmed yet"),
    ({"do": "unfold", "face": [20, 10, 10], "bends": [[20, 0, 5]]}, "round faces of bends"),
    ({"do": "refold", "of": "u1"}, "no unfold 'u1'"),
])
def test_sheet_metal_is_checked_and_then_refused(fusion, tmp_path, step, why):
    with_curves(fusion, (0, 5, 0))
    with pytest.raises(build.Refused, match=why):
        drawn(fusion, tmp_path, step)
    assert not list(tmp_path.rglob("*.f3d"))


LID = {"do": "component", "id": "lid"}
AGAIN = {"do": "place", "id": "lid2", "component": "lid", "at": [100, 0, 0]}
ONE, TWO = {"of": "lid2", "edge": [20, 0, 10]}, {"of": "lid", "face": [20, 10, 10]}


def assembled(fusion, tmp_path, *steps):
    """Draw these steps on a component with one block that stands twice. Gives the top design and the two placements."""
    top, one = fusion.root, block()
    for part in (*one.faces, *one.edges):
        part.createForAssemblyContext = lambda where, part=part: (part, where)
    one.edges[0].geometry = Thing(curveType="circle")
    first, second = MagicMock(), MagicMock()
    first.component.bRepBodies = [one]
    top.occurrences.addNewComponent.return_value, top.occurrences.addExistingComponent.return_value = first, second
    build.build(fusion.app, job(LID, AGAIN, *steps), str(tmp_path))
    assert top.occurrences.addExistingComponent.call_args.args[0] is first.component
    return top, first, second


def test_a_component_stands_twice_and_turns_on_a_joint(fusion, tmp_path):
    top, first, second = assembled(fusion, tmp_path, {"do": "joint", "one": ONE, "two": TWO, "kind": "revolute", "flip": True,
                                                      "offset": 5, "limits": {"rotation": [0, 90]}})
    api, one = sys.modules["adsk.fusion"], first.component.bRepBodies[0]
    api.JointGeometry.createByCurve.assert_called_once_with((one.edges[0], second), api.JointKeyPointTypes.CenterKeyPoint)
    api.JointGeometry.createByPlanarFace.assert_called_once_with(
        (one.faces[0], first), None, api.JointKeyPointTypes.CenterKeyPoint)
    make, limits = top.joints.createInput.return_value, top.joints.add.return_value.jointMotion.rotationLimits
    make.setAsRevoluteJointMotion.assert_called_once_with(api.JointDirections.ZAxisJointDirection)
    assert (make.isFlipped, make.offset) == (True, ("cm", 0.5))
    assert (limits.isMinimumValueEnabled, limits.minimumValue) == (True, 0.0)
    assert limits.maximumValue == pytest.approx(math.pi / 2)


@pytest.mark.parametrize("kind, more, call, ways", [
    ("rigid", {}, "setAsRigidJointMotion", ""), ("slider", {"axis": "x"}, "setAsSliderJointMotion", "X"),
    ("cylindrical", {}, "setAsCylindricalJointMotion", "Z"), ("pin-slot", {"slide": "y"}, "setAsPinSlotJointMotion", "ZY"),
    ("planar", {}, "setAsPlanarJointMotion", "Z"), ("ball", {}, "setAsBallJointMotion", "ZX"),
])
def test_each_kind_of_joint(fusion, tmp_path, kind, more, call, ways):
    top, _, _ = assembled(fusion, tmp_path, {"do": "joint", "one": ONE, "two": TWO, "kind": kind, **more})
    directions = sys.modules["adsk.fusion"].JointDirections
    getattr(top.joints.createInput.return_value, call).assert_called_once_with(
        *[getattr(directions, f"{way}AxisJointDirection") for way in ways])


def test_as_built_joints_and_a_rigid_group(fusion, tmp_path):
    top, first, second = assembled(
        fusion, tmp_path, {"do": "as-built-joint", "one": "lid", "two": "lid2"},
        {"do": "as-built-joint", "one": "lid", "two": "lid2", "kind": "slider", "at": TWO, "limits": {"slide": [None, 30]}},
        {"do": "rigid-group", "of": ["lid", "lid2"]})
    rigid, slides = top.asBuiltJoints.createInput.call_args_list
    assert rigid.args == (first, second, None) and slides.args[2] is not None
    assert top.asBuiltJoints.add.return_value.jointMotion.slideLimits.maximumValue == 3.0
    assert collected() == [first, second]


def test_a_limit_that_fusion_changes_is_refused(fusion, tmp_path):
    class Stuck:
        minimumValue = property(lambda self: 0.0, lambda self, value: None)
    fusion.root.joints.add.return_value.jointMotion.slideLimits = Stuck()
    with pytest.raises(build.Refused, match="doesn't let an add-in set isMinimumValueEnabled"):
        assembled(fusion, tmp_path, {"do": "joint", "one": ONE, "two": TWO, "kind": "slider", "limits": {"slide": [1, 2]}})
    Stuck.isMinimumValueEnabled = False
    with pytest.raises(build.Refused, match="didn't take the minimum of slideLimits"):
        assembled(fusion, tmp_path, {"do": "joint", "one": ONE, "two": TWO, "kind": "slider", "limits": {"slide": [1, 2]}})


@pytest.mark.parametrize("step, why", [
    ({"do": "place", "component": "box"}, "no component 'box'"),
    ({"do": "joint", "one": ONE, "two": {**TWO, "of": "lid2"}}, "the same placed component"),
    ({"do": "joint", "one": ONE, "two": {"of": "lid"}}, "exactly one of face, edge, and point"),
    ({"do": "joint", "one": ONE, "two": TWO, "kind": "screw"}, "kind has to be one of: rigid"),
    ({"do": "joint", "one": ONE, "two": TWO, "axis": "x"}, "a rigid joint has no axis"),
    ({"do": "joint", "one": ONE, "two": TWO, "kind": "pin-slot", "slide": "z"}, "different directions"),
    ({"do": "joint", "one": ONE, "two": TWO, "kind": "slider", "limits": {"rotation": [0, 1]}}, "limits has to be an object"),
    ({"do": "joint", "one": ONE, "two": TWO, "kind": "slider", "limits": {"slide": [5, 5]}}, "below the highest"),
    ({"do": "joint", "one": ONE, "two": TWO, "kind": "slider", "limits": {"slide": [None, None]}}, "one of them can be null"),
    ({"do": "joint", "one": ONE, "two": TWO, "in": "lid"}, "only be in the top design"),
    ({"do": "as-built-joint", "one": "lid", "two": "lid2", "kind": "slider"}, "needs at"),
    ({"do": "rigid-group", "of": ["lid"]}, "at least two"),
])
def test_what_an_assembly_refuses(fusion, tmp_path, step, why):
    with pytest.raises(build.Refused, match=why):
        assembled(fusion, tmp_path, step)


def test_the_ends_of_an_extrude(fusion, tmp_path):
    base = {"do": "extrude", "sketch": "s1"}
    features = drawn(fusion, tmp_path, {**base, "to": {"face": [70, 10, 10]}, "flip": True, "operation": "cut",
                                        "bodies": [[20, 10, 5]]},
                     {**base, "through": True},
                     {**base, "distance": 4, "distance2": 6, "wall": {"thickness": 1, "side": "center"}})
    api, (one, two) = sys.modules["adsk.fusion"], fusion.root.bRepBodies
    make, ways = features.extrudeFeatures.createInput.return_value, api.ExtentDirections
    api.ToEntityExtentDefinition.create.assert_called_once_with(two.faces[0], False)
    assert make.participantBodies == [one]
    assert [call.args[:2] for call in make.setOneSideExtent.call_args_list] == [
        (api.ToEntityExtentDefinition.create.return_value, ways.NegativeExtentDirection),
        (api.ThroughAllExtentDefinition.create.return_value, ways.PositiveExtentDirection)]
    assert [call.args for call in api.DistanceExtentDefinition.create.call_args_list] == [(("cm", 0.4),), (("cm", 0.6),)]
    make.setTwoSidesExtent.assert_called_once()
    make.setThinExtrude.assert_called_once_with(api.ThinExtrudeWallLocation.Center, ("cm", 0.1))


def test_extend_fill_and_remove(fusion, tmp_path):
    space = Thing(cellBody=block("Space", 0, 40), isSelected=False)
    fill = fusion.root.features.boundaryFillFeatures.createInput.return_value
    fill.bRepCells.count, fill.bRepCells.item.return_value = 1, space
    features = drawn(fusion, tmp_path, {"do": "extend", "edges": [[20, 0, 10]], "distance": 5, "way": "tangent"},
                     {"do": "boundary-fill", "tools": ["xy", {"body": [20, 10, 5]}], "fill": [[20, 10, 5]]},
                     {"do": "remove", "body": [70, 10, 5]})
    one, two = fusion.root.bRepBodies
    way = sys.modules["adsk.fusion"].SurfaceExtendTypes.TangentSurfaceExtendType
    assert features.extendFeatures.createInput.call_args.args[1:] == (("cm", 0.5), way, False)
    assert collected() == [one.edges[0], fusion.root.xYConstructionPlane, one]
    assert space.isSelected is True
    features.removeFeatures.add.assert_called_once_with(two)


@pytest.mark.parametrize("change, why", [
    ({}, "exactly one of distance, to, and"),
    ({"distance": 5, "through": True}, "exactly one of distance, to, and"),
    ({"through": False}, "through has to be true"),
    ({"through": True, "symmetric": True}, "need a distance"),
    ({"distance": -5, "distance2": 5}, "distance has to be more than 0"),
    ({"distance": 5, "flip": True}, "a negative distance"),
    ({"distance": 5, "bodies": [[20, 10, 5]]}, "leave bodies out"),
    ({"distance": 5, "wall": {"thickness": 1, "side": "left"}}, "side has to be one of: one, two, center"),
])
def test_what_the_ends_of_an_extrude_refuse(fusion, tmp_path, change, why):
    with pytest.raises(build.Refused, match=why):
        drawn(fusion, tmp_path, {"do": "extrude", "sketch": "s1", **change})
