"""scripts/step-facts.py without Fusion: its list of cases, its numbers, and that one bad case stops nothing."""
import ast
import importlib.util
import json
import math
from pathlib import Path
import struct
import sys
from unittest.mock import MagicMock
import zlib

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "step-facts.py"


@pytest.fixture
def facts(monkeypatch):
    adsk = MagicMock()
    for name, module in (("adsk", adsk), ("adsk.core", adsk.core), ("adsk.fusion", adsk.fusion)):
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location("step_facts", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_case_is_in_the_list_and_in_the_table(facts):
    assert len(set(facts.RUN)) == len(facts.RUN)
    assert set(facts.RUN) == set(facts.CASES)
    rows = [line.split("|") for line in facts.__doc__.splitlines() if line.startswith("| ")]
    named = [name.strip() for row in rows for name in row[1].split(",") if name.strip() != "case"]
    assert sorted(named) == sorted(facts.RUN)
    assert {len(row) for row in rows} == {8}


def test_it_opens_no_dialog_and_saves_nothing_in_fusion():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    used = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not used & {"messageBox", "userInterface", "save", "saveAs", "executeTextCommand", "exportManager",
                       "activeDocument", "activeProduct", "importManager", "system"}
    imported = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
    assert imported == {"gc", "json", "math", "os", "time", "traceback", "adsk.core", "adsk.fusion"}


def test_an_unknown_property_is_refused_by_name(facts):
    class Input:
        size = None

    made = Input()
    facts.put(made, "size", 3)
    assert made.size == 3
    with pytest.raises(facts.NotMade, match="Input has no other"):
        facts.put(made, "other", 3)


def test_copies_along_a_line_and_an_arc(facts):
    # The arc is listed from its far end, so it has to be turned around.
    arc = facts.bent((6, 4), 4, 0, -math.pi / 2)
    route = facts.chained([facts.straight((0, 0), (6, 0)), arc])
    start, stations = next((start, stations) for text, start, stations in facts.ways(route, 0.0, 6 + math.pi, True, 2, False)
                           if text.startswith("start from the first end, along"))
    # Half way around the arc the path runs at 45 degrees, and a block below its start turns with it.
    places = facts.laid(route, start, stations, (0, -1), True)
    half = math.sqrt(0.5)
    assert places[0] == pytest.approx([0, -1])
    assert places[1] == pytest.approx([6 + 4 * half + half, 4 - 4 * half - half])
    assert facts.empty_places([[0, -1, 5]], places) == [1]
    assert facts.empty_places([[3, 3, 5]], places) is None


def test_pieces_that_do_not_meet_make_no_route(facts):
    assert facts.chained([facts.straight((0, 0), (1, 0)), facts.straight((2, 0), (3, 0))]) is None


class Document:
    def __init__(self):
        self.products, self.closed = MagicMock(), []

    def close(self, save):
        self.closed.append(save)
        return True


def test_a_case_that_fails_stops_no_other_one(facts, tmp_path, monkeypatch):
    documents = []

    def add(_kind):
        documents.append(Document())
        return documents[-1]

    app = MagicMock(version="1.2.3")
    app.documents.add = add
    root = MagicMock()
    root.bRepBodies.count = root.occurrences.count = 0
    design = MagicMock(rootComponent=root)
    design.timeline.count = 0
    facts.adsk.fusion.Design.cast.return_value = design
    facts.adsk.core.Application.get.return_value = app
    parts = []

    def bad(part):
        parts.append(part)
        raise ValueError("made up")

    def refused(_part):
        raise facts.NotMade("no call")

    monkeypatch.setattr(facts, "CASES", {
        "bad": bad, "refused": refused, "right": lambda part: part.check("size", 2.0, {"two": 2}),
        "wrong": lambda part: part.check("size", 3, {"two": 2}, {"three": 3}), "read": lambda part: part.tell("size", 2)})
    monkeypatch.setattr(facts, "RUN", ("bad", "refused", "right", "wrong", "read", "unknown"))
    monkeypatch.setattr(facts, "OUTPUT", str(tmp_path))
    monkeypatch.setattr(facts, "ASSUMED", ())
    facts.run(None)
    result = json.loads((tmp_path / "step-facts.json").read_text(encoding="utf-8"))
    assert result["fusion"] == "1.2.3"
    cases = result["cases"]
    assert {name: case["verdict"] for name, case in cases.items()} == {
        "bad": "failed", "refused": "not made", "right": "right", "wrong": "wrong", "read": "facts only",
        "unknown": "not made"}
    assert "ValueError: made up" in cases["bad"]["why"]
    assert cases["wrong"]["checks"][0]["means"] == ["three"]
    assert all(case["started"] and case["ended"] for case in cases.values())
    assert [document.closed for document in documents] == [[False]] * 5
    assert parts[0].design is None and parts[0].component is None
    assert [path.name for path in tmp_path.iterdir()] == ["step-facts.json"]


def test_results_of_another_fusion_are_kept_apart(facts, tmp_path):
    path = tmp_path / "step-facts.json"
    facts.write(str(path), {"fusion": "1", "cases": {"old": {}}})
    assert facts.start(str(path), "1")["cases"] == {"old": {}}
    assert facts.start(str(path), "2")["cases"] == {}
    kept = list(tmp_path.iterdir())
    assert len(kept) == 1 and kept[0].name.startswith("step-facts-until-")


@pytest.fixture
def design_facts(monkeypatch):
    adsk = MagicMock()
    for name, module in (("adsk", adsk), ("adsk.core", adsk.core), ("adsk.fusion", adsk.fusion)):
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location("design_facts", SCRIPT.with_name("design-facts.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_design_members_fail_independently(design_facts):
    class Example:
        good = 2

        @property
        def bad(self):
            raise ValueError("unavailable")

    result = design_facts.members(Example())
    assert result["good"] == 2
    assert result["bad"] == {"error": "ValueError: unavailable"}


def test_design_cases_close_and_continue(design_facts, monkeypatch, tmp_path):
    documents = []
    app = MagicMock(version="synthetic")

    def add(_kind):
        documents.append(Document())
        return documents[-1]

    app.documents.add = add
    design_facts.adsk.core.Application.get.return_value = app
    monkeypatch.setattr(design_facts, "OUTPUT", str(tmp_path))
    monkeypatch.setattr(design_facts, "RUN", ("parameters", "views"))
    seen = []

    def data(case, name):
        seen.append(name)
        if name == "parameters":
            raise ValueError("synthetic failure")
        case.result["size"] = 2

    monkeypatch.setattr(design_facts, "data_case", data)
    design_facts.run(None)
    result = json.loads((tmp_path / "design-facts.json").read_text())
    assert seen == ["parameters", "views"]
    assert "synthetic failure" in result["cases"]["parameters"]["why"]
    assert result["cases"]["views"]["size"] == 2
    assert all(document.closed == [False] for document in documents)
    assert "not shown" in (tmp_path / "design-facts.txt").read_text()


def test_design_failed_close_stops_new_documents(design_facts, monkeypatch, tmp_path):
    app = MagicMock(version="synthetic")
    app.documents.add.return_value.close.return_value = False
    design_facts.adsk.core.Application.get.return_value = app
    monkeypatch.setattr(design_facts, "OUTPUT", str(tmp_path))
    monkeypatch.setattr(design_facts, "RUN", ("parameters", "views"))
    monkeypatch.setattr(design_facts, "data_case", lambda *_: None)
    design_facts.run(None)
    assert app.documents.add.call_count == 1


def test_design_script_never_reads_existing_document():
    tree = ast.parse(SCRIPT.with_name("design-facts.py").read_text())
    used = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not used & {"activeDocument", "activeProduct", "save", "saveAs", "messageBox", "userInterface"}


def test_design_positions_and_the_picture_are_written_whole(design_facts):
    class Matrix:
        def asArray(self):
            return (1.0, 0.0, 4.0)

    assert design_facts.plain(Matrix()) == design_facts.plain((1.0, 0.0, 4.0)) == [1.0, 0.0, 4.0]
    data = design_facts.png()
    size = struct.unpack(">I", data[33:37])[0]
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and data[37:41] == b"IDAT"
    assert zlib.decompress(data[41:41 + size]) == bytes(
        (0, 255, 0, 0, 0, 255, 0, 0, 0, 0, 255, 255, 255, 255))


def test_design_parts_of_a_joint_are_freed_and_a_lost_joint_is_recorded(design_facts):
    class Part:
        def __init__(self, name):
            self.name, self.isGroundToParent = name, True

    class Lost:
        @property
        def jointMotion(self):
            raise RuntimeError("deleted")

    case = design_facts.Case(MagicMock(), {})
    moving, standing = Part("a"), Part("b")
    case.free("parts", moving, standing)
    assert (moving.isGroundToParent, standing.isGroundToParent) == (False, True)
    assert case.result["parts-held-before-a"] is True
    case.motion(Lost(), ())
    assert case.result["positive-motion"] == {"error": "RuntimeError: deleted"}


def test_retry_list_excludes_removed_cases(facts):
    assert set(facts.RUN_AGAIN) <= set(facts.RUN)
    assert len([name for name in facts.RUN_AGAIN if name.startswith(('flange-', 'contour-'))]) == 13
    assert not {'move-copy', 'thicken-two-sides'} & set(facts.CASES)


@pytest.mark.parametrize('fails', [False, True])
def test_editing_always_restores_timeline(facts, fails):
    part, feature = MagicMock(), MagicMock()
    def read():
        if fails:
            raise ValueError('unavailable')
        return 3
    if fails:
        with pytest.raises(ValueError):
            facts.editing(part, feature, read)
    else:
        assert facts.editing(part, feature, read) == 3
    feature.timelineObject.rollTo.assert_called_once_with(True)
    part.design.timeline.moveToEnd.assert_called_once_with()


@pytest.mark.parametrize('name', ['ribFeatures', 'webFeatures'])
def test_wall_input_has_target_body(facts, name, monkeypatch):
    part = MagicMock()
    feature = MagicMock(faces=[])
    part.add.return_value = feature
    monkeypatch.setattr(facts, 'group', lambda *x: x)
    monkeypatch.setattr(facts, 'value', lambda x: x)
    class Input:
        isSymmetric = False
    getattr(part.features, name).createInput.return_value = Input()
    body, line = object(), object()
    facts.make_wall(part, name, line, True, body)
    getattr(part.features, name).createInput.assert_called_once_with([line], 0.5, body)


@pytest.mark.parametrize('case', ['mirror_body_feature', 'mirror_body_combined'])
def test_mirror_seeds_are_separate(facts, case, monkeypatch):
    part = MagicMock()
    part.snap.return_value = [{'volume': 16}, {'volume': 16}]
    seeds = []
    monkeypatch.setattr(facts, 'mirror', lambda part, entities, *a, **kw: seeds.append(entities))
    getattr(facts, case)(part)
    assert [len(row) for row in seeds] == [1, 1]
    assert seeds[0] != seeds[1]


@pytest.mark.parametrize('case', ['thicken_symmetric', 'thicken_chain'])
def test_thicken_uses_surface(facts, case, monkeypatch):
    part = MagicMock()
    part.lines.return_value = [MagicMock()]
    row = {'box': [[0, 0, 0.85], [4, 4, 1.15]], 'volume': 3}
    monkeypatch.setattr(facts, 'thicken', lambda *a, **kw: row)
    getattr(facts, case)(part)
    part.block.assert_not_called()
    if case == 'thicken_symmetric':
        part.sheet.assert_called_once()
    else:
        assert part.extrude.call_args.kwargs['solid'] is False


def test_rule_search_records_failures_and_library_candidates(facts):
    from types import SimpleNamespace as NS
    rule, plastic = NS(thickness=0.1, name='sample'), NS(thickness=0.2, name='plastic')
    class Design:
        designSheetMetalRules = []
        libraryPlasticRules = [plastic]
        librarySheetMetalRules = [rule]
        @property
        def badRules(self):
            raise ValueError('unavailable')
    class Part:
        design = Design()
        class Component:
            activeSheetMetalRule = None
        component = Component()
        def __init__(self):
            self.read = {}
        def tell(self, key, value):
            self.read[key] = value
    part = Part()
    assert facts.activate_rule(part) is rule
    assert 'unavailable' in part.read['rule_places']['design.badRules']
    assert part.read['rule_activation']


def test_hand_attempt_records_readonly_property(facts):
    class Info:
        @property
        def isRightHanded(self):
            return True
    attempts = []
    facts.try_hand(Info(), 'before feature', attempts)
    assert attempts[0]['read']['isRightHanded'] is True
    assert 'error' in attempts[0]


def test_owner_retry_uses_root_paths(facts, monkeypatch):
    part, above, child = MagicMock(), MagicMock(), MagicMock()
    above.component.rigidGroups.add.side_effect = ValueError('invalid paths')
    monkeypatch.setattr(facts, 'subassembly', lambda p: (above, [child]))
    monkeypatch.setattr(facts, 'member_rows', lambda *a: [])
    facts.rigid_group_owner(part)
    child.createForAssemblyContext.assert_called_once_with(above)
    part.component.rigidGroups.add.assert_called_once()


@pytest.mark.parametrize('case', ['path_suppressed', 'grid_suppressed'])
def test_suppression_by_id_rolls_timeline(facts, case, monkeypatch):
    class Element:
        id = 'element'
    class Feature:
        patternElements = [Element()] * 6
        suppressedElementsIds = []
        timelineObject = MagicMock()
    part, feature = MagicMock(), Feature()
    part.said = {"read": {}}
    part.first_of = lambda what, ways: facts.Part.first_of(part, what, ways)
    # Both pattern cases use this shared mutation helper.
    facts.suppress(part, feature, 2)
    assert feature.suppressedElementsIds == ['element']
    feature.timelineObject.rollTo.assert_called_once_with(True)
    part.design.timeline.moveToEnd.assert_called_once_with()


def test_mirror_read_failure_restores_timeline(facts, monkeypatch):
    class Feature:
        timelineObject = MagicMock()
        @property
        def inputEntities(self):
            raise ValueError('unavailable')
    part = MagicMock()
    part.add.return_value = Feature()
    with pytest.raises(ValueError, match='unavailable'):
        facts.mirror(part, [], 0)
    part.design.timeline.moveToEnd.assert_called_once_with()


def test_left_thread_cannot_prove_right_hand(facts, monkeypatch):
    class Info:
        @property
        def isRightHanded(self):
            return True
    class Input:
        isModeled = False
        isFullLength = True
    part = MagicMock()
    part.first_of.return_value = Info()
    part.features.threadFeatures.createInput.return_value = Input()
    part.add.return_value.threadInfo = Info()
    with pytest.raises(facts.NotMade, match='left thread not shown'):
        facts.thread(part, [], right=False)
    assert any(call.args == ('hand', 'not shown') for call in part.tell.call_args_list)
