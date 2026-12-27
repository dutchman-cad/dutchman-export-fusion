"""Steps that don't stay editable are described without anything that tells whose design it is."""

import json
import os

import fakes
import pytest
from fakes import NS, curve3d, obj, param, pt, straight

from extract import describe, runner
from extract.common import timeline_of

SECRETS = ("Secret bracket", "Clip arm", "Rounding of the lid", "Lid", "depth_of_lid", "Acme order 17", "client.f3d", "Acme", "exports", "v2")


def plane_face(at, area, normal=(0, 0, 1), edges=()):
    half = area ** .5 / 2
    return NS(objectType="adsk::fusion::BRepFace", tempId=round(1000 * area + at[2]), pointOnFace=pt(*at), area=area,
              centroid=pt(*at), isParamReversed=False, edges=list(edges),
              geometry=curve3d("Plane", normal=pt(*normal), origin=pt(*at)),
              boundingBox=NS(minPoint=pt(at[0] - half, at[1] - half, at[2]), maxPoint=pt(at[0] + half, at[1] + half, at[2])))


class Body:
    """A block that a step makes thicker: before it the marker shows the old faces."""

    objectType, name, isSolid = "adsk::fusion::BRepBody", "Lid", True

    def __init__(self, design):
        self.design = design

    @property
    def late(self):
        return self.design().timeline.markerPosition > 1

    @property
    def revisionId(self):
        return "b" if self.late else "a"

    @property
    def faces(self):
        return [plane_face((0, 0, 0), 16.0, (0, 0, -1)), plane_face((0, 0, 1.2 if self.late else 1), 16.0)]

    @property
    def physicalProperties(self):
        height = 1.2 if self.late else 1
        return NS(volume=16 * height, area=32 + 16 * height, centerOfMass=pt(0, 0, height / 2))


class Picks:
    """The step's settings: its picks can only be read just before it, its spacing only after it."""

    def __init__(self, design, component):
        self.design = design
        edge = NS(objectType="adsk::fusion::BRepEdge", tempId=5, length=4.0, tangentiallyConnectedEdges=[],
                  geometry=straight((2, -2, 1), (2, 2, 1)))
        self.face = plane_face((0, 0, 1), 16.0, edges=[edge])
        edge.faces = [self.face, plane_face((2, 0, .5), 4.0, (1, 0, 0))]
        self.objectType, self.parentComponent, self.name = "adsk::fusion::PuffFeature", component, "Rounding of the lid"
        self.entityToken, self.operation, self.label = "token", 0, "Acme order 17"
        self.height = NS(value=.2, unit="mm", expression="depth_of_lid / 2", name="d7")
        self.info = obj("ThreadInfo", threadDesignation="M3x0.5", threadType="ISO Metric profile", note="for Acme")
        self.tilt = NS(value=0.5235987755982988, unit="deg", expression="30 deg", name="d8")
        self.source = obj("ExtrudeFeature", name="Base", token="other")

    def recorded_properties(self):
        return [*(name for name in vars(self) if name not in ("design", "face")), "inputFaces", "spacing", "never"]

    @property
    def inputFaces(self):
        if self.design().timeline.markerPosition != 1:
            raise RuntimeError("3 : Lid can't be read from client.f3d here")
        return [self.face]

    @property
    def spacing(self):
        if self.design().timeline.markerPosition == 1:
            raise RuntimeError("3 : not computed yet")
        return param(3.0)

    @property
    def never(self):
        raise RuntimeError('3 : "Clip arm" has no guide in C:\\Users\\mike\\client.f3d')


@pytest.fixture
def design():
    made = {}
    component = NS(objectType="adsk::fusion::Component", name="Clip arm", bRepBodies=[Body(lambda: made["design"])])
    first = fakes.timeline_object(obj("ExtrudeFeature", parentComponent=component), "Base")
    puff = fakes.timeline_object(Picks(lambda: made["design"], component), "Rounding of the lid")
    puff.healthState, puff.errorOrWarningMessage = 1, "Rounding of the lid: 1 Reference is lost in Lid<br>Failed to get transformRounding of the lidand more"
    made["design"] = NS(timeline=fakes.Timeline([first, puff]), allComponents=[component], rootComponent=component,
                        allParameters=[NS(name="depth_of_lid")], userParameters=[],
                        parentDocument=NS(name="Secret bracket", dataFile=None))
    return made["design"]


def described(design, model, clock=None):
    report = describe.Report(fakes.fake_app(), model, **({"clock": clock} if clock else {}))
    report.read(design)
    return report.said()


def model(*names, refused=()):
    return {"source": {"document": "Secret bracket"}, "warnings": [],
            "timeline": [{"id": f"t{n}", "name": name, "kind": "extrude"} for n, name in enumerate(names, 1)],
            "check": {"fell_back": [{"part": "part", "refused": [
                {"step": "t2", "name": name, "why": f'step 4 ({name}): "Lid" in /home/mike/x/client.f3d fails, see exports/lid v2.step'} for name in refused]}]}}


def test_a_step_is_described_with_its_settings_picks_and_what_it_did(design):
    describe.begin()
    describe.learn(model("Base", refused=["Rounding of the lid"]))
    said = described(design, model("Base"))
    step, = said["steps"]
    assert (step["number"], step["type"], step["refused by"]) == (1, "PuffFeature", "SolidCraft")
    settings = step["settings"]
    assert settings["operation"] == "join"
    assert (settings["height"], settings["tilt"], settings["spacing"]) == ("2.0 mm", "30.0 deg", 3.0)
    assert settings["source"] == {"another step": "ExtrudeFeature"}
    assert settings["info"] == {"kind": "ThreadInfo", "threadDesignation": "M3x0.5", "threadType": "ISO Metric profile",
                                "note": "a text of 8 characters"}
    face, = settings["inputFaces"]
    assert (face["face"], face["area"], face["pointOnFace"]) == ({"surface": "Plane"}, 1600.0, [0.0, 0.0, 0.0])
    edge, = face["edges"]
    assert edge["edge"] == {"curve": "Line3D", "startPoint": [20.0, -20.0, 0.0], "endPoint": [20.0, 20.0, 0.0]}
    assert edge["next to"] == [{"surface": "Plane", "normal": [1.0, 0.0, 0.0]}]
    body, = step["what it did"]
    assert (body["before"], body["after"]["volume"]) == ({"volume": 16000.0, "area": 4800.0, "faces": 2}, 19200.0)
    assert body["faces that are gone"][0]["pointOnFace"] == [0.0, 0.0, 0.0]
    assert body["faces that are new"][0]["pointOnFace"] == [0.0, 0.0, 2.0]
    assert step["Fusion"] == {"state": "warning", "said": "<step>: 1 Reference is lost in <body> Failed to get transform<step>and more"}
    assert list(step["settings that Fusion doesn't give"]) == ["never"]


def test_no_name_text_or_path_of_the_design_is_in_the_file(design):
    describe.begin()
    describe.learn(model("Base", refused=["Rounding of the lid"]))
    text = describe.text_of(described(design, model("Base")))
    assert json.loads(text)["steps"]
    for secret in (*SECRETS, "mike", "Base", "/home", "Users", "token"):
        assert secret not in text, secret
    assert max(map(len, text.splitlines()[2:])) < 400


@pytest.mark.parametrize("said", [
    r"3 : no guide in C:\Users\Jane Mary Smith\client.f3d", r"3 : no guide in C:\work\Jane Mary Smith's order\part",
    "3 : no guide in /home/Jane Mary Smith/part", "3 : no guide: Jane Mary Smith.f3d", r"3 : no guide in \\Jane\Mary Smith",
    r"3 : no guide in D:\O'Brien Smith, Jane (Mary)\part.step is there", "3 : no guide in ~/Jane Mary/Smith's part",
    "3 : no guide in Jane Mary/part", r"3 : no guide from Smith, Jane\Mary Smith's part", "3 : Jane Mary/work/Smith part"])
def test_a_path_with_spaces_is_hidden_as_a_whole(design, said):
    hidden = describe._Names(design).hide(said)
    assert hidden.startswith("3 : ") and "<path>" in hidden
    for secret in ("Jane", "Mary", "Smith", "Brien", "work", "part"):
        assert secret not in hidden, hidden


def test_words_before_a_relative_path_stay(design):
    hide = describe._Names(design).hide
    assert hide("3 : no guide in Jane Mary/part") == "3 : no guide in <path>"
    assert hide("3 : the guide is too short; 2 edges of 5 failed") == "3 : the guide is too short; 2 edges of 5 failed"


def test_a_step_that_the_exporter_refused_is_described_until_it_is_editable(design):
    describe.begin()
    describe.note(design, 1, "Rounding of the lid", "PuffFeature", "PuffFeature Rounding of the lid: its guide is unknown")
    said = described(design, model("Base"))
    assert (said["steps"][0]["refused by"], said["steps"][0]["reason"]) == (
        "the exporter", "PuffFeature <step>: its guide is unknown")
    # Another reading of the part could keep it after all.
    assert described(design, model("Base", "Rounding of the lid")) is None
    describe.begin()
    assert described(design, model("Base")) is None


def test_what_the_look_at_the_design_could_not_put_back_is_told(design, monkeypatch):
    describe.begin()
    describe.learn(model("Base", refused=["Rounding of the lid"]))
    app, guard, notes = fakes.fake_app(), runner.extract_preserving_design, ["said before"]

    def moved(*args, **changes):
        told = guard(*args, **changes)
        told["warnings"] += ["said before", "Undo in Fusion to bring Pin:1 back."]
        return told
    monkeypatch.setattr(runner, "extract_preserving_design", moved)
    assert runner.reading_steps(app, design)(model("Base"), notes)["steps"]
    assert notes == ["said before", "Undo in Fusion to bring Pin:1 back."]


def test_steps_that_are_not_found_or_take_too_long_are_counted(design):
    describe.begin()
    describe.learn(model(refused=["Rounding of the lid", "Gone"]))
    ticks = iter([0, 0, 1000, 1000])
    said = described(design, model(), clock=lambda: next(ticks))
    assert len(said["steps"]) == 1
    assert said["steps that weren't found in the timeline again"] == 1
    describe.learn(model(refused=["Base"]))
    said = described(design, model(), clock=iter([0, 0, 1000]).__next__)
    assert said["steps left out, because describing them would take too long"] == 1


def test_the_file_is_written_beside_the_script(design, tmp_path):
    describe.begin()
    describe.learn(model("Base", refused=["Rounding of the lid"]))
    script = str(tmp_path / "part.solidcraft.json")
    result = {"script_path": script, "messages": []}
    before = runner.written_files(script)
    runner.write_steps(result, model("Base"), lambda found, notes: described(design, found))
    path = tmp_path / "part.steps-to-report.json"
    assert result["steps_path"] == str(path) and json.loads(path.read_text(encoding="utf-8"))["format"] == 1
    assert result["messages"][0].startswith("1 step couldn't stay editable. part.steps-to-report.json describes it")
    assert runner.free_script_path(str(tmp_path / "part.sc")) == str(tmp_path / "part (2).solidcraft.json")
    assert runner.remove_unfinished(script, before) == [] and not path.exists()


def test_an_export_without_such_steps_writes_no_file(tmp_path):
    result = {"script_path": str(tmp_path / "part.solidcraft.json"), "messages": []}
    runner.write_steps(result, {}, lambda found, notes: None)
    assert result["messages"] == [] and os.listdir(tmp_path) == []


def test_a_failure_leaves_the_export_as_it_is(tmp_path):
    def describing(found, notes):
        raise RuntimeError("another document is active now")
    result = {"script_path": str(tmp_path / "part.solidcraft.json"), "messages": []}
    runner.write_steps(result, {}, describing)
    assert result["messages"] == ["The steps that aren't editable couldn't be described: another document is active now"]


def test_the_marker_is_where_it_was_after_the_guarded_pass(design, monkeypatch):
    describe.begin()
    describe.learn(model("Base", refused=["Rounding of the lid"]))
    seen = []

    def guarded(app, design, extractor, first=True):
        seen.append(first)
        return extractor(app, design)
    monkeypatch.setattr(runner, "extract_preserving_design", guarded)
    app = fakes.fake_app()
    said = runner.reading_steps(app, design)(model("Base"), [])
    assert seen == [False] and len(said["steps"]) == 1  # what was noted before must not be forgotten
    assert timeline_of(design).count == 2


def test_a_step_that_solidcraft_refused_in_the_last_check_is_not_editable(design):
    # Reading the part again without it gave nothing better, so the model still has the step.
    last = model("Base", "Rounding of the lid", refused=["Rounding of the lid"])
    describe.begin()
    describe.learn(last)
    assert [step["type"] for step in described(design, last)["steps"]] == ["PuffFeature"]


def test_a_sentence_counts_its_points_from_where_the_description_starts():
    reader = describe._Reader(None, lambda: None)
    said = ("the edges that meet at (5.99999, -18.419, 28.9927) mm need the first size, between (6, -18, 29) and "
            "(7.5, -18, 29) mm, along (0, 0, 1)")
    assert reader.placed(said) == said
    reader.point(NS(x=.6, y=-1.8, z=2.9))
    assert reader.placed(said) == ("the edges that meet at (0, -0.419, -0.0073) mm need the first size, between (0, 0, 0) "
                                   "and (1.5, 0, 0) mm, along (0, 0, 1)")


def test_an_open_path_shows_its_curves_and_the_plane_of_its_sketch():
    reader = describe._Reader(None, lambda: None)
    sketch = NS(transform=NS(getAsCoordinateSystem=lambda: (NS(x=0, y=0, z=0), NS(x=1, y=0, z=0), NS(x=0, y=0, z=1), NS(x=0, y=-1, z=0))))
    line = obj("SketchLine", parentSketch=sketch, worldGeometry=NS(objectType="adsk::core::Line3D", startPoint=NS(x=1, y=0, z=0),
                                                                   endPoint=NS(x=1, y=0, z=2)))
    path = obj("PathEntity", entity=line, isOpposedToEntity=True, parentPath=[line])
    assert reader.value(path, "profile", 0) == {
        "sketch curve": {"curve": "Line3D", "startPoint": [0, 0, 0], "endPoint": [0, 0, 20]},
        "sketch normal": [0, -1, 0], "reversed": True}
