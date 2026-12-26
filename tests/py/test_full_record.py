"""A full record, played back, gives the readers the same model as the design it was read from."""

import json
import math
import os
import sys

import fakes
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tools"))

from extract import full_record, progress  # noqa: E402
from extract.model import extract_design  # noqa: E402
from play_record import Player, _on_spline, finished_shapes, model_of, unpacked  # noqa: E402


@pytest.fixture(autouse=True)
def stand_ins(monkeypatch):
    """The stand-ins keep their values as plain attributes, not as properties of their class."""
    def names(obj):
        inner = getattr(obj, "_feature", obj) if type(obj).__name__ == "InTimeline" else obj
        found = [n for n in (vars(inner) if hasattr(inner, "__dict__") else ("count", "markerPosition"))
                 if not n.startswith("_") and n not in full_record._SKIP]
        return ([n for n in found if n in ("count", "markerPosition") or not callable(vars(inner)[n])],
                [n for n in found if n in full_record._ASK])
    monkeypatch.setattr(full_record, "_properties", names)


def box():
    sketch = fakes.box_sketch()
    extrude = fakes.obj("ExtrudeFeature", profile=fakes.profile_for(sketch), operation=3,
                        extentOne=fakes.obj("DistanceExtentDefinition", token=None, distance=fakes.param(2.0)),
                        extentType=0, name="Extrude1", taperAngleOne=fakes.param(0.0), startExtent=None,
                        participantBodies=[], bodies=[], startFaces=[], endFaces=[], sideFaces=[], isSolid=True)
    body = fakes.obj("BRepBody", name="Body1", isSolid=True, revisionId="r1", faces=[], edges=[], vertices=[],
                     physicalProperties=fakes.NS(volume=24.0, area=52.0, centerOfMass=fakes.pt(2, 1.5, 1)))
    design = fakes.fake_design([fakes.timeline_object(sketch, "Sketch1"), fakes.timeline_object(extrude, "Extrude1")], [body])
    for index, item in enumerate(design.timeline._items):
        item.index = index
    design.objectType, design.entityToken = "adsk::fusion::Design", "design"
    component = design.allComponents[0]
    component.objectType, component.entityToken, component.name = "adsk::fusion::Component", "root", "Root"
    design.rootComponent = component
    return design


def played(design):
    """The record after a trip through a file."""
    return Player(json.loads(json.dumps(full_record.record_design(design, "2.0.0"))))


def test_the_readers_find_the_same_model_in_a_record():
    live = extract_design(fakes.fake_app(), box())
    player = played(box())
    assert extract_design(fakes.fake_app(), player.design) == live
    assert live["timeline"][1]["kind"] == "extrude"


def test_reading_a_record_leaves_the_marker_where_it_was():
    design = box()
    design.timeline.markerPosition = 1
    record = full_record.record_design(design, "2.0.0")
    assert design.timeline.markerPosition == 1
    assert [state["marker"] for state in record["states"]] == [0, 1]


def test_what_fusion_refuses_stays_refused_with_its_words():
    player = played(box())
    extrude = player.design.timeline.item(1).entity
    with pytest.raises(RuntimeError, match="Didn't roll editing feature back"):
        extrude.participantBodies
    player.design.timeline.markerPosition = 1
    assert list(extrude.participantBodies) == []


def test_what_a_record_lacks_is_counted():
    player = played(box())
    with pytest.raises(AttributeError):
        player.design.timeline.item(0).entity.somethingNew
    assert player.missing == {"Sketch.somethingNew": 1}


def test_objects_that_lead_back_to_their_owner_end_there():
    design = box()
    face = fakes.NS(objectType="adsk::fusion::BRepFace", entityToken="face", area=1.0)
    loop = fakes.NS(objectType="adsk::fusion::BRepLoop", isOuter=True, face=face)
    edges = [fakes.NS(objectType="adsk::fusion::BRepCoEdge", loop=loop) for _ in range(12)]
    for at, edge in enumerate(edges):
        edge.next, edge.previous, edge.partner = edges[at - 1], edges[at - 11], edges[at - 6]
    loop.coEdges, face.loops = edges, [loop]
    design.allComponents[0].bRepBodies[0].faces = [face]
    record = full_record.record_design(design, "2.0.0")
    assert record["kinds"]["BRepCoEdge"] <= 12 * len(record["states"])
    again = Player(json.loads(json.dumps(record))).design.allComponents[0].bRepBodies[0].faces[0]
    assert (len(again.loops[0].coEdges), again.loops[0].isOuter, again.loops[0].face.area) == (12, True, 1.0)


def test_the_timeline_is_read_once_at_a_place_however_many_objects_lead_to_it():
    design = box()

    class Again:
        """Another object for the same timeline, as Fusion gives each time."""
        objectType, count, asked = "adsk::fusion::Timeline", 1, 0

        def __eq__(self, other):
            return isinstance(other, Again)

        def item(self, at):
            Again.asked += 1
            return at
    for number in range(20):
        body = fakes.obj("BRepBody", name=f"Body{number}", isSolid=True, revisionId="r1", faces=[], edges=[], vertices=[],
                         timeline=Again())
        design.allComponents[0].bRepBodies.append(body)
    record = full_record.record_design(design, "2.0.0")
    assert 0 < Again.asked <= len(record["states"])
    bodies = Player(json.loads(json.dumps(record))).design.allComponents[0].bRepBodies
    assert [body.timeline.count for body in list(bodies)[1:]] == [1] * 20


def test_a_stopped_reading_puts_the_marker_back():
    design = box()

    def stop():
        if design.timeline.markerPosition == 1:
            raise TimeoutError
    with pytest.raises(TimeoutError):
        full_record.record_design(design, "2.0.0", check=stop)
    assert design.timeline.markerPosition == 2


@pytest.mark.parametrize("canceled", [False, True])
def test_a_move_that_was_never_captured_is_put_back_or_named(canceled):
    def at(x):
        return fakes.NS(asArray=lambda: [1, 0, 0, x, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])

    class Part:
        name, locked, place = "Pin:1", False, at(6)

        @property
        def transform2(self):
            return self.place

        @transform2.setter
        def transform2(self, value):
            if self.locked:
                raise RuntimeError("3 : not now")
            self.place = value
    design, part = box(), Part()

    class Rolling(type(design.timeline)):
        __slots__ = ()

        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            if name == "markerPosition":
                part.place = at(0)
    design.timeline.__class__ = Rolling
    design.rootComponent.allOccurrences = [part]

    def check():
        if canceled and design.timeline.markerPosition == 1:
            raise progress.Canceled
    for part.locked in (False, True):
        part.place, stopped, record = at(6), None, {}
        try:
            record = full_record.record_design(design, "2.0.0", check=check)
        except progress.Canceled as error:
            stopped = error
        assert (stopped is not None) == canceled
        assert part.place.asArray()[3] == (0 if part.locked else 6)
        if canceled:
            assert stopped.unchanged != part.locked and ("Pin:1" in str(stopped)) == part.locked
        else:
            assert record.get("left moved") == (["Pin:1"] if part.locked else None)


def test_evaluators_are_worked_out_from_the_recorded_shapes():
    # A quarter of a circle as a rational spline.
    half = math.sqrt(.5)
    data = True, [(1, 0, 0), (1, 1, 0), (0, 1, 0)], 2, [0, 0, 0, 1, 1, 1], True, [1, half, 1], False
    for at in (0, .25, .5, 1):
        assert math.hypot(*_on_spline(data, at)) == pytest.approx(1)
    assert _on_spline(data, .5) == pytest.approx([half, half, 0])


def test_the_finished_shape_of_a_body_comes_from_the_record():
    from extract import features
    record = full_record.record_design(box(), "2.0.0", lambda body: {"shape": "the shape", "color": "the color"})
    player = Player(json.loads(json.dumps(record)))
    body = player.design.rootComponent.bRepBodies.item(0)
    asked = features._shape_text
    with finished_shapes(player):
        assert features._shape_text(None, None, None, body, "") == "the shape"
        assert features._color_text(None, None, None, body, "") == "the color"
        key, = player.record["steps"]
        player.record["steps"][key] = {"error": "3 : no STEP today"}
        with pytest.raises(RuntimeError, match="no STEP today"):
            features._shape_text(None, None, None, body, "")
        player.record["steps"].clear()
        with pytest.raises(RuntimeError, match="not in the record"):
            features._shape_text(None, None, None, body, "")
    assert features._shape_text is asked and player.missing["the STEP file of a body"] == 1


def test_a_state_holds_only_what_changed_and_plays_back_like_a_whole_one():
    record = json.loads(json.dumps(full_record.record_design(box(), "2.0.0")))
    whole, objects = {**record, "format": 1, "states": []}, {}
    for state in record["states"]:
        objects = {key: facts for key, facts in {**objects, **state["objects"]}.items() if key not in state["gone"]}
        whole["states"].append({"marker": state["marker"], "objects": objects})
    assert len(record["states"][1]["objects"]) < len(whole["states"][1]["objects"])
    assert Player(record).places == Player(whole).places


def test_the_time_of_each_property_is_kept_and_the_window_isnt_redrawn_all_the_time():
    asked = []
    record = full_record.record_design(box(), "2.0.0", check=lambda: asked.append(1))
    assert record["seconds"]["ExtrudeFeature.operation"] >= 0 and "keys" in record["seconds"]
    assert list(record["seconds"].values()) == sorted(record["seconds"].values(), reverse=True)
    assert len(asked) <= 4  # once for each place, and once in half a second


def test_a_face_doesnt_lead_to_the_shell_it_is_in():
    design = box()
    shell = fakes.NS(objectType="adsk::fusion::BRepShell", isClosed=True, isVoid=False, volume=24.0)
    face = fakes.NS(objectType="adsk::fusion::BRepFace", entityToken="face", area=1.0, shell=shell)
    body = design.allComponents[0].bRepBodies[0]
    body.faces, body.shells = [face], [shell]
    record = full_record.record_design(design, "2.0.0")
    assert not {"BRepFace.shell", "BRepShell.volume"} & set(record["seconds"])
    again = Player(json.loads(json.dumps(record))).design.allComponents[0].bRepBodies[0]
    assert (len(again.shells), again.shells[0].isVoid, again.faces[0].area) == (1, False, 1.0)


def test_a_body_is_asked_for_its_token_once_not_for_each_of_its_edges():
    asked = []

    class Body:
        objectType = "adsk::fusion::BRepBody"
        name, revisionId = "Body1", "r1"

        @property
        def entityToken(self):
            asked.append(1)
            return "body"

    body, native = Body(), fakes.NS(objectType="adsk::fusion::BRepBody", entityToken="native")
    edges = [fakes.NS(objectType="adsk::fusion::BRepEdge", body=body, tempId=at) for at in range(50)]
    face = fakes.NS(objectType="adsk::fusion::BRepFace", body=body, tempId=7, edges=edges,
                    nativeObject=fakes.NS(objectType="adsk::fusion::BRepFace", body=native, tempId=7))
    for edge in edges:
        edge.faces = [face]
    recorder = full_record.Recorder(fakes.NS())
    found = recorder.walk([face])
    facts = recorder.pool[found["body/f7"]]
    assert facts["edges"][1] == [["ref", f"body/e{at}"] for at in range(50)]
    assert facts["nativeObject"] == ["ref", "native/f7"]
    assert {f"body/e{at}" for at in range(50)} <= set(found)
    assert len(asked) < 60  # once for each object's own body, not for each neighbor


def test_an_unchanged_body_is_read_once_also_when_a_face_is_met_before_it():
    # Fusion's tokens begin with a slash and can have more of them.
    body = fakes.NS(objectType="adsk::fusion::BRepBody", entityToken="/v4B/AAE", name="Body1", revisionId="r1",
                    boundingBox=fakes.NS(objectType="adsk::core::BoundingBox3D", low=1))
    body.faces = [fakes.NS(objectType="adsk::fusion::BRepFace", tempId=7, body=body, area=1.0)]
    recorder = full_record.Recorder(fakes.NS())
    reads = lambda: recorder.kinds["BRepFace"]
    first = dict(recorder.walk([body, body.faces[0]]))
    assert dict(recorder.walk([body, body.faces[0]])) == first and reads() == 1
    assert dict(recorder.walk([body.faces[0]])) == first and reads() == 1
    assert {"/v4B/AAE", "/v4B/AAE/f7", "/v4B/AAE.boundingBox"} <= set(first)
    body.revisionId = "r2"
    recorder.walk([body])
    assert reads() == 2


def test_a_pool_in_a_file_plays_back_like_one_in_the_record():
    import io
    from play_record import with_pool
    spool = io.StringIO()
    design = box()
    record, whole = (full_record.record_design(design, "2.0.0", spool=each) for each in (spool, None))
    assert record["pool"] == {} and with_pool(record, spool.getvalue().splitlines())["pool"] == whole["pool"]


def test_a_packed_record_plays_back_like_the_whole_one_and_has_each_key_once():
    record = full_record.record_design(box(), "2.0.0")
    small = json.loads(json.dumps(full_record.packed(record)))
    assert unpacked(small) == {**json.loads(json.dumps(record)), "format": 2}
    assert len({json.dumps(each) for each in small["keys"]}) == len(small["keys"])
    assert model_of(small)[0] == model_of(record)[0]


def test_a_timeline_met_first_below_a_step_is_whole_and_ends_at_itself():
    class Kept:
        """An object of the timeline. Each leads back to the timeline and to the group it is in."""
        objectType = "adsk::fusion::TimelineObject"

        def __init__(self, name, timeline, group=None):
            self.name, self.timeline, self.parentGroup = name, timeline, group

    class Items(Kept):
        def __init__(self, kind, name, timeline=None, group=None):
            super().__init__(name, timeline or self, group)
            self.objectType, self.inside = "adsk::fusion::" + kind, []

        @property
        def count(self):
            return len(self.inside)

        def item(self, at):
            return self.inside[at]
    line = Items("Timeline", "all")
    outer = Items("TimelineGroup", "outer", line)
    inner = Items("TimelineGroup", "inner", line, outer)
    outer.inside, inner.inside = [Kept("a", line, outer), inner], [Kept("b", line, inner)]
    line.inside = [outer, Kept("c", line)]
    recorder = full_record.Recorder(fakes.NS())
    first = Kept("c", line)
    objects = recorder.walk([first])
    said = recorder.pool[objects["start0"]]["timeline"]
    assert said[0] == "list"
    assert [each[0] for each in said[1]] == ["list", "ref"]
    group = said[1][0]
    assert [each[0] for each in group[1]] == ["ref", "list"]
    assert group[1][1][1][0][0] == "ref"


def test_sketches_that_are_not_there_yet_are_read_flat():
    """All their points lead to each other. Read again wherever they're met, they never came to an end."""
    design = box()
    timeline = design.timeline

    class Later:
        """A sketch, or a point of one, whose token Fusion refuses until the marker is past it."""

        def __init__(self, kind, name):
            self.objectType, self.name, self.sketchPoints, self.others = "adsk::fusion::" + kind, name, [], []
            self.timeline = timeline

        def __getattr__(self, name):
            if name != "entityToken":
                raise AttributeError(name)
            if timeline.markerPosition < 2:
                raise RuntimeError("2 : InternalValidationError : token")
            return self.name
    sketches = [Later("Sketch", f"S{number}") for number in range(12)]
    kinds = ("SketchPoint", "SketchLine", "SketchArc", "SketchCircle", "OffsetConstraint")
    points = [Later(kinds[number % 5], f"P{number}") for number in range(12)]
    for sketch in sketches:
        sketch.sketchPoints = points
    for point in points:
        point.others = sketches + points
    for item in timeline._items:
        item.made = points[0]  # what leads to them at every place
        item.first = sketches[0]
    record = full_record.record_design(design, "2.0.0")
    assert len(record["states"]) == 3
    assert record["kinds"]["Sketch"] < 40 and record["kinds"]["SketchLine"] < 40, record["kinds"]
    player = Player(json.loads(json.dumps(record)))
    items = player.design.timeline
    assert items.count == 2  # also where such an object leads to it first
    assert {each.name for each in items.item(0).made.others} == {f"{kind}{number}" for kind in "SP" for number in range(12)}
