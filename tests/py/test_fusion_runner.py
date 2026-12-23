"""The DutchmanRunner add-in with stand-ins for Fusion and the exporter."""

import importlib.util
import json
import os
import sys
import types
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[2] / "tools" / "fusion-runner" / "DutchmanRunner" / "DutchmanRunner.py"

EXPORTER = '''
import json, os
def extract_preserving_design(app, design):
    if design.breaks:
        raise ValueError("a step can't be read")
    return {"bodies": [1], "timeline": [{"kind": "extrude"}, {"kind": "unsupported"}], "warnings": []}
def free_script_path(chosen):
    base, free, n = chosen[:-3], chosen[:-3], 2
    while os.path.lexists(free + ".model.json"):
        free, n = "%s (%d)" % (base, n), n + 1
    return free + ".solidcraft.json"
def model_path_for(script):
    return script[:-len(".solidcraft.json")] + ".model.json"
def export_files(model, script, runner):
    with open(model_path_for(script), "w") as f:
        json.dump(model, f)
    return {"emitted": True, "validated": True, "messages": []}
def save_design(script, runner):
    return script[:-len(".solidcraft.json")] + ".sc", "built"
'''


class Items(list):
    count = property(len)
    item = list.__getitem__
    markerPosition = 0


class Document:
    isValid = True

    def __init__(self, app, name, steps=3, modified=False, breaks=False):
        self.app, self.name, self.isModified, self.closed = app, name, modified, None
        design = types.SimpleNamespace(timeline=Items(range(steps)), breaks=breaks)
        self.products = types.SimpleNamespace(itemByProductType=lambda kind: design)

    def activate(self):
        self.app.activeDocument = self

    def close(self, save):
        self.closed = save
        self.app.documents.remove(self)


class Data:
    def __init__(self, name, files=(), folders=()):
        self.name = name
        self.dataFiles, self.dataFolders = Items(files), Items(folders)


@pytest.fixture
def fusion(tmp_path, monkeypatch):
    core = types.ModuleType("adsk.core")
    core.CustomEventHandler = core.ApplicationEventHandler = type("Handler", (), {})
    design = types.ModuleType("adsk.fusion")
    design.Design = types.SimpleNamespace(cast=lambda value: value)
    adsk = types.ModuleType("adsk")
    adsk.core, adsk.fusion, adsk.doEvents = core, design, lambda: None
    for name, module in (("adsk", adsk), ("adsk.core", core), ("adsk.fusion", design)):
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location("dutchman_runner", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    app = types.SimpleNamespace(documents=Items(), version="2", activeDocument=None, opened=[])

    def load(path):
        app.opened.append(os.path.basename(path))
        name = Path(path).stem
        if name == "crash":
            raise KeyboardInterrupt  # stands for the end of Fusion: nothing after it runs
        document = Document(app, name, steps=50 if name == "large" else 3, breaks=name == "broken")
        app.documents.append(document)
        return document
    app.importManager = types.SimpleNamespace(createFusionArchiveImportOptions=lambda path: path, importToNewDocument=load)

    here = tmp_path / "AddIns" / "DutchmanRunner"
    extract = tmp_path / "AddIns" / "DutchmanExport" / "extract"
    here.mkdir(parents=True)
    extract.mkdir(parents=True)
    (extract / "__init__.py").write_text("")
    (extract / "runner.py").write_text(EXPORTER)
    base, source = tmp_path / "base", tmp_path / "designs"
    (source / "sub").mkdir(parents=True)
    (here / "settings.json").write_text(json.dumps({"base": str(base), "source": str(source)}))
    runner = module.Runner(app, str(here))

    def ask(name, /, **job):
        (base / "jobs" / (name + ".json")).write_text(json.dumps(job))
        runner.tick()
        return json.loads((base / "results" / (name + ".json")).read_text())
    return types.SimpleNamespace(module=module, app=app, runner=runner, ask=ask, base=base, source=source, extract=extract)


def lines(fusion, output="exports"):
    return [json.loads(text) for text in (fusion.base / output / "designs.jsonl").read_text().splitlines()]


def test_an_export_answers_for_each_design_and_leaves_out_what_is_there(fusion):
    for name in ("a.f3d", "sub/a.f3d", "large.f3d", "broken.f3d", "set.f3z", "notes.txt"):
        (fusion.source / name).write_text("x")
    got = fusion.ask("e1", action="export", folder=".", max_steps=30)
    assert (got["state"], got["exported"], got["skipped"], got["failed"]) == ("done", 2, 2, 1)
    last = {line["key"]: line for line in lines(fusion)}
    assert last["file:sub/a.f3d"]["model"] == "a (2).model.json"
    assert last["file:a.f3d"]["unsupported"] == 1 and last["file:a.f3d"]["matches"] is True
    assert last["file:large.f3d"]["state"] == "skipped" and last["file:broken.f3d"]["why"] == "a step can't be read"
    assert "data panel" in last["file:set.f3z"]["why"]
    assert not fusion.app.documents
    fusion.app.opened.clear()
    assert fusion.ask("e2", action="export", folder=".", max_steps=30)["exported"] == 0
    assert fusion.app.opened == []
    assert fusion.ask("e3", action="export", folder=".", max_steps=60)["exported"] == 1  # only the large one
    assert fusion.ask("e4", action="export", folder="sub", again=True)["exported"] == 1


def test_a_file_that_the_data_panel_does_not_give_is_named(fusion, monkeypatch):
    monkeypatch.setattr(fusion.module.time, "sleep", lambda seconds: None)

    class Panel(Items):
        late = 1

        def item(self, i):
            if self[i] is None or (self[i].name == "late" and self.late):
                self.late = self.late and self[i] is None
                raise RuntimeError("2 : InternalValidationError : item")
            return self[i]
    files = [types.SimpleNamespace(id=name, name=name, versionNumber=1, fileExtension="f3d") for name in ("a", "late", "b")]
    top = Data("top", folders=[Data("sub")])
    top.dataFolders[0].dataFiles = Panel([files[0], None, files[1], files[2]])
    fusion.app.data = types.SimpleNamespace(dataProjects=Items([types.SimpleNamespace(name="P", rootFolder=top)]))
    fusion.app.documents.open = lambda each: fusion.app.importManager.importToNewDocument(each.name)
    got = fusion.ask("e", action="export", project="P")
    assert (got["state"], got["exported"]) == ("done", 3)
    assert got["unread"] == ["number 2 in the folder sub: 2 : InternalValidationError : item"]


def test_a_count_limit_ends_the_job(fusion):
    for name in "abc":
        (fusion.source / (name + ".f3d")).write_text("x")
    assert fusion.ask("e", action="export", folder=".", count=2)["exported"] == 2


def test_after_a_crash_the_job_goes_on_without_that_design(fusion):
    for name in ("a", "crash", "z"):
        (fusion.source / (name + ".f3d")).write_text("x")
    with pytest.raises(KeyboardInterrupt):
        fusion.ask("e", action="export", folder=".")
    # What Fusion's end leaves behind: the job taken, its answer still running, and the design started.
    (fusion.base / "running" / "e.json").write_text(json.dumps({"action": "export", "folder": "."}))
    record = fusion.base / "exports" / "designs.jsonl"
    assert lines(fusion)[-1]["state"] == "started"
    record.write_text(record.read_text() + '{"key": "file:z')
    answer = json.loads((fusion.base / "results" / "e.json").read_text())
    answer["state"] = "running"
    (fusion.base / "results" / "e.json").write_text(json.dumps(answer))
    fusion.runner.tick()
    answer = json.loads((fusion.base / "results" / "e.json").read_text())
    assert (answer["state"], answer["exported"]) == ("done", 2)
    assert '"ended Fusion"' in record.read_text()
    assert fusion.app.opened == ["a.f3d", "crash.f3d", "z.f3d"]


def test_another_job_that_ended_fusion_is_not_done_again(fusion):
    (fusion.base / "running" / "o.json").write_text('{"action": "open", "file": "a.f3d"}')
    fusion.runner.tick()
    assert "ended" in json.loads((fusion.base / "results" / "o.json").read_text())["why"]
    assert not fusion.app.opened and not os.listdir(fusion.base / "running")


def test_paths_outside_and_unknown_actions_are_refused(fusion, tmp_path):
    (tmp_path / "secret.f3d").write_text("x")
    os.symlink(tmp_path, fusion.source / "link")
    os.symlink(tmp_path, fusion.base / "link")
    for number, job in enumerate((
            {"action": "open", "file": "../secret.f3d"}, {"action": "open", "file": "link/secret.f3d"},
            {"action": "open", "file": str(tmp_path / "secret.f3d")}, {"action": "export", "folder": ".."},
            {"action": "export", "folder": ".", "output": "../x"}, {"action": "export", "folder": ".", "output": "link/x"},
            {"action": "script", "file": "a.py"}, {"action": ["state"]}, {"action": "export"},
            {"action": "export", "folder": ".", "count": "many"})):
        assert fusion.ask("r%d" % number, **job)["state"] == "failed", job
    assert not fusion.app.opened and not (tmp_path / "x").exists()


def test_only_its_own_documents_are_closed_and_never_saved(fusion):
    (fusion.source / "a.f3d").write_text("x")
    theirs = Document(fusion.app, "Theirs", modified=True)
    fusion.app.documents.append(theirs)
    assert fusion.ask("o", action="open", file="a.f3d")["steps"] == 3
    own = fusion.app.documents[1]
    state = fusion.ask("s", action="state")
    assert state["unsaved"] == 1 and [d["ours"] for d in state["documents"]] == [False, True]
    assert "Theirs" in fusion.ask("q", action="quit")["why"]
    assert fusion.ask("c", action="close")["closed"] == 1
    assert own.closed is False and fusion.app.documents == [theirs]


def test_a_design_changed_by_hand_after_the_runner_opened_it_stays_open(fusion):
    for name in "ab":
        (fusion.source / (name + ".f3d")).write_text("x")
        fusion.ask("o" + name, action="open", file=name + ".f3d")
    first, second = fusion.app.documents
    first.isModified = second.isModified = True  # an export of the runner's own marks it like that
    fusion.runner.opened(first)
    fusion.runner.opened(second)
    assert fusion.ask("s", action="state")["unsaved"] == 0
    second.products.itemByProductType("").timeline.append("a step")
    assert fusion.ask("s2", action="state")["unsaved"] == 1
    assert "b" in fusion.ask("q", action="quit")["why"] and len(fusion.app.documents) == 2
    got = fusion.ask("c", action="close")
    assert (got["state"], got["closed"]) == ("failed", 1) and "by hand" in got["why"]
    assert fusion.app.documents == [second] and second.closed is None


def test_quit_ends_fusion_only_after_its_answer(fusion, monkeypatch):
    seen = []
    monkeypatch.setitem(fusion.module.AFTERWARDS, "quit", lambda runner: seen.append(
        json.loads((fusion.base / "results" / "q.json").read_text())["state"]))
    fusion.ask("q", action="quit")
    assert seen == ["done"]


def test_a_project_gives_its_designs_with_subfolders(fusion):
    def cloud(name, kind="f3d"):
        return types.SimpleNamespace(id="id-" + name, name=name, versionNumber=2, fileExtension=kind)

    def load(file):
        document = Document(fusion.app, file.name)
        fusion.app.documents.append(document)
        return document
    fusion.app.documents.open = None
    documents = type("Documents", (Items,), {"open": staticmethod(load)})()
    fusion.app.documents = documents
    root = Data("", [cloud("one"), cloud("sheet", "f2d")], [Data("below", [cloud("two")])])
    fusion.app.data = types.SimpleNamespace(dataProjects=Items([types.SimpleNamespace(name="P", rootFolder=root)]))
    assert fusion.ask("l", action="list-projects")["projects"] == ["P"]
    assert fusion.ask("e", action="export", project="P")["exported"] == 2
    assert not fusion.app.documents
    assert fusion.ask("n", action="export", project="Q")["state"] == "failed"


def test_each_job_loads_the_exporter_again_and_leaves_the_buttons_copy(fusion, monkeypatch):
    (fusion.source / "a.f3d").write_text("x")
    button = types.ModuleType("extract")
    monkeypatch.setitem(sys.modules, "extract", button)
    fusion.ask("one", action="export", folder=".", output="one")
    (fusion.extract / "runner.py").write_text(EXPORTER.replace('"bodies": [1]', '"bodies": [1, 2]'))
    fusion.ask("two", action="export", folder=".", output="two")
    assert [lines(fusion, name)[-1]["bodies"] for name in ("one", "two")] == [1, 2]
    assert sys.modules["extract"] is button and "extract.runner" not in sys.modules


def test_the_settings_can_name_another_exporter(fusion, tmp_path):
    (fusion.source / "a.f3d").write_text("x")
    fusion.extract.parent.rename(tmp_path / "other")
    assert "installed" in fusion.ask("one", action="export", folder=".")["why"]
    path = Path(fusion.runner.here) / "settings.json"
    path.write_text(json.dumps(dict(json.loads(path.read_text()), exporter=str(tmp_path / "other"))))
    assert fusion.ask("two", action="export", folder=".")["exported"] == 1


def test_after_a_crash_not_even_again_takes_the_same_designs(fusion):
    for name in ("a", "crash", "z"):
        (fusion.source / (name + ".f3d")).write_text("x")
    job = {"action": "export", "folder": ".", "again": True}
    result = fusion.base / "results" / "e.json"
    with pytest.raises(KeyboardInterrupt):
        fusion.ask("e", **job)
    (fusion.base / "running" / "e.json").write_text(json.dumps(job))
    result.write_text(json.dumps(dict(json.loads(result.read_text()), state="running")))
    fusion.runner.tick()
    assert json.loads(result.read_text())["state"] == "done"
    assert fusion.app.opened == ["a.f3d", "crash.f3d", "z.f3d"]
    (fusion.source / "crash.f3d").unlink()
    assert fusion.ask("e", **job)["exported"] == 2  # a new job, though it has the same name


def test_what_is_no_job_file_is_moved_aside_once(fusion):
    (fusion.base / "jobs" / "folder.json").mkdir()
    (fusion.base / "jobs" / "folder.json" / "kept.txt").write_text("x")
    os.symlink("nowhere", fusion.base / "jobs" / "link.json")
    for _ in range(3):
        fusion.runner.tick()
    assert not os.listdir(fusion.base / "running") and not os.listdir(fusion.base / "jobs")
    assert json.loads((fusion.base / "results" / "folder.json").read_text())["state"] == "failed"
    assert len(os.listdir(fusion.base / "set-aside")) == 2
    assert list((fusion.base / "set-aside").glob("folder*/kept.txt"))
    assert fusion.ask("s", action="state")["state"] == "done"


def test_a_job_that_cant_be_taken_doesnt_stop_the_next(fusion, monkeypatch):
    (fusion.base / "jobs" / "busy.json").write_text("{}")
    real = os.replace

    def replace(old, new):
        if str(old).endswith("busy.json"):
            raise PermissionError("in use")
        real(old, new)
    monkeypatch.setattr(fusion.module.os, "replace", replace)
    assert fusion.ask("s", action="state")["state"] == "done"
    fusion.runner.tick()
    assert (fusion.base / "runner.log").read_text().count("can't take busy.json") == 1


def test_a_job_file_that_cant_be_removed_doesnt_start_over(fusion, monkeypatch):
    def remove(path):
        raise PermissionError("in use")
    monkeypatch.setattr(fusion.module.os, "remove", remove)
    assert fusion.ask("s", action="state")["state"] == "done"
    for _ in range(3):
        fusion.runner.tick()
    assert (fusion.base / "runner.log").read_text().count("start: s") == 1
    assert fusion.ask("s2", action="state")["state"] == "done"


def test_build_draws_only_with_the_file_beside_it_and_notes_the_part(fusion):
    assert "build.py" in fusion.ask("b0", action="build", name="part")["why"]
    (Path(fusion.runner.here) / "build.py").write_text("""
class Refused(Exception):
    pass
def build(app, job, base):
    if job["name"] == "no":
        raise Refused("no such step")
    app.documents.append(app.make())
    app.activeDocument = app.documents[-1]
    return {"file": "made/part.f3d"}
""")
    fusion.app.make = lambda: Document(fusion.app, "part")
    assert fusion.ask("b1", action="build", name="no")["why"] == "no such step"
    assert fusion.ask("b2", action="build", name="part")["file"] == "made/part.f3d"
    assert fusion.ask("c", action="close")["closed"] == 1
