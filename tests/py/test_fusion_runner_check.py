"""check.py, which runs outside of Fusion, with stand-in programs."""
import csv
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve()
TOOL = HERE.parents[2] / "tools" / "fusion-runner" / "check.py"
spec = importlib.util.spec_from_file_location("runner_check", TOOL)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

# The stand-ins pass the model on: `emit` makes it the script, `run` the design, and `eval` its bodies.
EXPORTER = '''#!{python}
import json, sys
a = sys.argv[1:]
if a == ["--help"]: print("emit validate" + (" complete" if {completes} else "")); sys.exit()
if a[0] not in ("emit", "complete") or (a[0] == "complete") != {completes}: sys.exit("error: unrecognized subcommand")
m = json.load(open(a[1])); json.dump(m, open(a[3], "w")); m["warnings"].append("noted"); json.dump(m, open(a[1], "w"))
'''
SOLIDCRAFT = '''#!{python}
import json, sys
a = sys.argv[1:]
open(sys.argv[0] + ".calls", "a").write(a[0] + "\\n")
m = json.load(open(a[1]))
if a[0] == "run":
    if m.get("stops"): sys.exit("error: step 3 (solid.fillet): too large")
    json.dump(m, open(a[3], "w"))
else:
    f = m.get("factor", 1)
    rows = [dict(name=b["name"], volume_mm3=b["volume_mm3"] * f, area_mm2=b["area_mm2"], center_of_mass=b["center_of_mass_mm"],
                 bbox=dict(min=[0, 0, 0], max=[9, 9, 9])) for b in m["bodies"]]
    json.dump(dict(bodies=rows), open(a[3], "w"))
'''
needs_scripts = pytest.mark.skipif(os.name == "nt", reason="the stand-ins are scripts with a #! line")


def model(name="Bracket", blocked=(), **more):
    timeline = [{"kind": "sketch", "name": "Sketch1"}, {"kind": "extrude", "name": "Extrude1"}]
    timeline += [{"kind": "unsupported", "name": step, "fusion_type": kind, "reason": f"{kind} {step}: {why}"}
                 for step, kind, why in blocked]
    return {"schema": "dutchman-export.model/1", "source": {"document": name}, "parameters": [], "timeline": timeline,
            "bodies": [{"name": "Body1", "volume_mm3": 729.0, "area_mm2": 486.0, "center_of_mass_mm": [4.5, 4.5, 4.5]}],
            "warnings": [], **more}


class Loop:
    def __init__(self, folder, capsys):
        self.folder, self.capsys = folder, capsys
        self.programs(False)

    def programs(self, completes):
        for name, text in (("exporter", EXPORTER), ("solidcraft", SOLIDCRAFT)):
            path = self.folder / name
            path.write_text(text.format(python=sys.executable, completes=completes) if name == "exporter"
                            else text.replace("{python}", sys.executable), encoding="utf-8")
            path.chmod(0o755)

    def export(self, name, value):
        path = self.folder / "exports" / f"{name}.model.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def run(self, found="found", *more):
        code = check.main(["run", *(str(self.folder / name) for name in ("exports", "work", found)),
                           "--exporter", str(self.folder / "exporter"), "--solidcraft-cli", str(self.folder / "solidcraft"), *more])
        said = self.capsys.readouterr()
        return code, said.out + said.err

    def table(self, name, found="found"):
        with open(self.folder / found / name, encoding="utf-8", newline="") as table:
            return list(csv.DictReader(table))

    def calls(self):
        path = self.folder / "solidcraft.calls"
        return path.read_text().split() if path.exists() else []


@pytest.fixture
def loop(tmp_path, capsys):
    return Loop(tmp_path, capsys)


@needs_scripts
@pytest.mark.parametrize("completes", [False, True])
def test_every_design_gets_a_row_and_the_worst_comes_first(loop, completes):
    loop.programs(completes)
    kept = loop.export("a/right", model())
    text = kept.read_text(encoding="utf-8")
    loop.export("hem", model(blocked=[("Hem1", "HemFeature", "not supported yet"), ("Hem2", "HemFeature", "not supported yet")]))
    loop.export("silent", model(factor=1.1))
    loop.export("stops", model(stops=True))
    code, said = loop.run()
    assert code == 0, said
    assert len(said.splitlines()) <= 10
    assert kept.read_text(encoding="utf-8") == text, "the export stays as it is"
    assert [(row["design"], row["matches"]) for row in loop.table("results.csv")] == [
        ("silent.model.json", "no"), ("stops.model.json", "no"), ("a/right.model.json", "yes"), ("hem.model.json", "yes")]
    gaps = loop.table("gaps.csv")
    assert [row["steps"] for row in gaps] == ["1", "1", "2"]
    assert gaps[1]["reason"] == "SolidCraft stopped: error: step 3 (solid.fillet): too large"
    assert (gaps[2]["feature"], gaps[2]["reason"]) == ("HemFeature", "not supported yet")


@needs_scripts
def test_only_what_changed_is_built_again_and_worse_is_named(loop):
    loop.export("one", model())
    loop.export("two", model())
    loop.export("bad", model(stops=True))
    assert loop.run()[0] == 0
    built = loop.calls().count("run")
    loop.run()
    assert loop.calls().count("run") == built == 3
    old = str(loop.folder / "found" / "results.csv")
    code, said = loop.run("new", "--before", old)
    assert code == 0 and "Nothing got worse." in said
    loop.export("one", model(factor=2))
    code, said = loop.run("new", "--before", old)
    assert code == 1 and "WORSE: one.model.json: it matched Fusion before" in said
    assert loop.calls().count("run") == 4


@needs_scripts
def test_steps_of_components_are_read_from_their_documents(loop):
    part = model("Lid", blocked=[("Loft1", "LoftFeature", "no rails")])
    loop.export("box", model("Box", assembly={"documents": {"c1": part}, "refusals": [], "occurrences": [
        {"name": "Lid:1", "document": "c1", "suppressed": False}]}))
    assert loop.run()[0] == 0
    row = loop.table("results.csv")[0]
    assert (row["steps"], row["blocked"], row["matches"], row["first_problem"]) == ("2", "1", "yes", "Loft1: LoftFeature Loft1: no rails")


@needs_scripts
def test_the_same_reason_with_other_names_is_one_gap(loop):
    for name in ("ring", "left plate"):
        value = model(blocked=[("R-Pattern1", "RectangularPatternFeature", f"can't pattern this; Occurrence {name}:1")])
        value["components"] = [{"name": f"{name}:1"}]
        loop.export(name, value)
    assert loop.run()[0] == 0
    assert [(row["reason"], row["designs"]) for row in loop.table("gaps.csv")] == [("can't pattern this; Occurrence NAME", "2")]


@needs_scripts
def test_a_step_that_became_stored_shape_counts_as_a_step(loop):
    value = model()
    value["timeline"] = [{"kind": "base_step", "name": "Bracket"}]
    value["warnings"] = ["Bracket/Rib1: RibFeature: not supported yet; kept as stored geometry"]
    loop.export("rib", value)
    assert loop.run()[0] == 0
    row = loop.table("results.csv")[0]
    assert (row["steps"], row["blocked"]) == ("1", "1")


@needs_scripts
def test_a_folder_that_can_not_be_checked(loop):
    assert loop.run()[0] == 2
    loop.export("a", model())
    assert loop.run("found", "--before", str(loop.folder / "none.csv"))[0] == 2
    assert check.main(["run", str(loop.folder / "exports"), str(loop.folder / "exports" / "work"), str(loop.folder / "found"),
                       "--exporter", str(loop.folder / "exporter"), "--solidcraft-cli", str(loop.folder / "solidcraft")]) == 2


@needs_scripts
def test_one_design_and_dutchmans_report(loop):
    source = loop.export("a", model(blocked=[("Hem1", "HemFeature", "not supported yet")]))
    design = loop.folder / "a.sc"
    design.write_text(json.dumps(model(factor=1.5)), encoding="utf-8")
    report = loop.folder / "report.json"  # PowerShell writes UTF-16
    report.write_bytes(json.dumps({"ok": True, "history": {"rebuilt": 1, "needing": 2, "features": [
        {"name": "Hem1", "kind": "hem", "status": "blocked", "reason": "not read"}]}}).encode("utf-16"))
    call = ["one", str(source), str(design), "--solidcraft-cli", str(loop.folder / "solidcraft")]
    assert check.main(call) == 1
    said = loop.capsys.readouterr().out
    assert "1 wrong shape" in said and "Bracket: Hem1 (step 3 of 3): HemFeature Hem1: not supported yet" in said
    check.main(call + ["--report", str(report)])
    assert "First step it could not rebuild: Hem1 (hem): not read" in loop.capsys.readouterr().out


@pytest.fixture
def send(loop, monkeypatch):
    private = model("Quibbler housing v3", parameters=[{"name": "frobWidth", "expression": "40 mm"}])
    private["timeline"].append({"kind": "hole", "name": "left plate holes"})
    private["bodies"][0].update(volume_mm3=1234.5, area_mm2=777.0)
    loop.export("Zorblax/Quibbler housing", private)
    clone = loop.folder / "clone"
    clone.mkdir()
    (clone / "README.md").write_text("A housing, the left plate, its holes; a body, a sketch, an extrude, a hole.", encoding="utf-8")
    monkeypatch.setattr(check.getpass, "getuser", lambda: "someone")

    def go(text, name="issue.md"):
        path = loop.folder / name
        path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
        return check.main(["words", str(loop.folder / "exports"), str(path), "--repo", str(clone)])
    return go


@pytest.mark.parametrize("text", [
    "It fails in the quibbler.", "Set FROBWIDTH to 40.", "The Left-Plate holes are missing.", "It is in the Zorblax project.",
    r"In C:\Users\Pat\exports", "In /Users/pat/exports", "Write to pat@example.org.", "Found by someone.",
])
def test_a_private_name_is_not_sent(send, text):
    assert send(text) == 1


def test_what_may_be_sent(send):
    assert send("Extrude1 is refused: a taper on two sides is not supported yet. A plain housing shows it.") == 0
    assert send(model("two-holes"), "made.model.json") == 0
    diff = "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@ frobWidth\n the left plate\n-frobWidth = 1\n+{} = 1\n"
    assert send(diff.format("size"), "fix.diff") == 0
    assert send(diff.format("frobWidth"), "fix.diff") == 1


def test_a_private_body_is_not_sent_whatever_its_name(send):
    made = model("two-holes")
    made["bodies"][0].update(volume_mm3=1234.5, area_mm2=777.0)
    assert send(made, "made.model.json") == 1


def test_not_checked_is_never_a_yes(loop):
    text = loop.folder / "issue.md"
    text.write_text("fine", encoding="utf-8")
    assert check.main(["words", str(loop.folder / "none"), str(text)]) == 2
    (loop.folder / "exports").mkdir()
    assert check.main(["words", str(loop.folder / "exports"), str(text)]) == 2
    loop.export("a", model()).write_text("{", encoding="utf-8")
    assert check.main(["words", str(loop.folder / "exports"), str(text)]) == 2
    assert loop.capsys.readouterr().err.count("don't send anything") == 3


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="every folder can be read here")
def test_a_folder_of_exports_that_can_not_be_read_is_not_left_out(loop):
    text = loop.folder / "issue.md"
    text.write_text("fine", encoding="utf-8")
    loop.export("a", model())
    closed = loop.folder / "exports" / "closed"
    closed.mkdir()
    closed.chmod(0)
    try:
        assert check.main(["words", str(loop.folder / "exports"), str(text)]) == 2
    finally:
        closed.chmod(0o700)
    assert "don't send anything" in loop.capsys.readouterr().err
    assert check.main(["words", str(loop.folder / "exports"), str(text)]) == 0


HUNK = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-frobWidth = 1\n+size = 1\n"


@pytest.mark.parametrize("text", [
    "Fix the quibbler\n\n" + HUNK, HUNK + "Quibbler again.\n", "- the quibbler\n" + HUNK,
    "diff --git a/x b/quibbler.py\nrename from x\nrename to quibbler.py\n",
    HUNK.replace("@@ -1 +1 @@", "@@ -9,9 +9,9 @@") + "Now the quibbler",
    "@@ -1,3 +1,3 @@\n the quibbler\n",  # not below the names of a file: this is prose
])
def test_only_old_lines_of_a_diff_are_left_out(send, text):
    assert send(HUNK) == 0
    assert send(text) == 1


@pytest.fixture
def named(loop, monkeypatch):
    """Whether a text is refused when the private design has this name."""
    monkeypatch.setattr(check.getpass, "getuser", lambda: "someone")

    def go(name, text):
        loop.export("a", model(name)).rename(loop.folder / "exports" / "part.model.json")
        path = loop.folder / "issue.md"
        path.write_text(text, encoding="utf-8")
        clone = loop.folder / "clone"
        clone.mkdir(exist_ok=True)
        (clone / "README.md").write_text("A plate, a housing, an M10 thread, two parts, a design.", encoding="utf-8")
        return check.main(["words", str(loop.folder / "exports"), str(path), "--repo", str(clone)]) == 1
    return go


@pytest.mark.parametrize("name, text", [
    ("AB-1234", "It is AB-1234."), ("AB-1234", "It is ab1234."), ("AB-1234", "AB 1234"), ("4711-08", "Number 471108"),
    ("Plate 40", "The plate 40 fails."), ("Plate 40", "The PLATE_40 fails."), ("housing plate", "The HousingPlate fails."),
    ("支架", "支架"), ("支架", "这个支架不行"), ("板", "这个板不行"), ("Quibbler支架", "a quibbler"), ("Quibbler", "这个Quibbler不行"),
    ("Zorblax", "Ｚｏｒｂｌａｘ"), ("Zorblax", "Zor\u00adblax"), ("Zorblax", "Zor\u200bblax"), ("Größe", "GRÖSSE"), ("Größe", "Gro\u0308ße"),
    ("Zorblax", "myZorblaxCase"), ("Quibbler housing", "Q u i b b l e r housing"),
])
def test_a_name_is_found_however_it_is_written(named, name, text):
    assert named(name, text)


@pytest.mark.parametrize("name, text", [
    ("AB-1234", "AB-12345 and CAB-1234"), ("Plate 40", "The plate is 40 wide."), ("Extrude12", "Extrude12 fails."),
    ("R-Pattern1", "R-Pattern1 fails."), ("Sketch 3", "Sketch 3 fails."), ("M10", "An M10 thread."), ("12", "It is 12 wide."),
])
def test_an_ordinary_text_is_not_refused(named, name, text):
    assert not named(name, text)


def words(loop, names, text, file="issue.md"):
    """The exit code and the printed lines when the private designs have these names."""
    for number, name in enumerate(names):
        loop.export("part", model(name)).rename(loop.folder / "exports" / f"part{number}.model.json")
    path, clone = loop.folder / file, loop.folder / "clone"
    path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
    clone.mkdir(exist_ok=True)
    (clone / "README.md").write_text("A plate, a lever, a shell, an M10 thread, two parts, a design.", encoding="utf-8")
    code = check.main(["words", str(loop.folder / "exports"), str(path), "--repo", str(clone)])
    return code, loop.capsys.readouterr().out.replace(str(path), file).splitlines()


def test_a_person_reads_each_place_with_a_name_that_nothing_can_tell_apart(loop):
    code, said = words(loop, ["Plate", "Lever", "Shell 200"], "It fails.\nThe PLATE does, and a lever.\n\nThe plate again: shell\n200.")
    assert code == 3
    assert said[:-1] == [
        'Read issue.md, line 2: "lever" is also a name in a private design: The PLATE does, and a lever.',
        'Read issue.md, line 2: "plate" is also a name in a private design: The PLATE does, and a lever.',
        'Read issue.md, line 4: "plate" is also a name in a private design: The plate again: shell',
        'Read issue.md, line 4: "shell 200" is also a name in a private design: The plate again: shell 200.']
    assert "a person has to read the 4 place(s) above first" in said[-1] and "can be sent" not in "".join(said)


def test_a_text_without_these_names_may_be_sent_and_names_none(loop):
    code, said = words(loop, ["Plate", "Lever", "Shell 200"], "Two plates and a platelet, 200 shells, Shell1.")
    assert (code, said) == (0, ["Nothing private found in 1 file(s). They can be sent."])


def test_no_place_is_left_out_or_cut(loop):
    names = [f"Shell {number}" for number in range(100, 130)]
    long = "x " * 300 + "end"
    code, said = words(loop, names, "".join(f"{name} {long}\n" for name in names))
    assert code == 3 and len(said) == 31
    assert all(f'"{name.lower()}"' in line and line.endswith("end") for name, line in zip(names, said))


def test_a_private_name_is_refused_also_beside_an_ordinary_one(loop):
    code, said = words(loop, ["Plate", "Zorblax"], "The plate of zorblax.")
    assert code == 1 and "zorblax" in said[0] and '"plate"' in said[1]


@pytest.mark.parametrize("name, text, found", [
    ("Plate", "plate_width = 4", True), ("Plate", "plate2", True), ("Plate", "这个plate不行", True), ("Plate", "Ｐｌａｔｅ", True),
    ("Shell 200", "SHELL-200", True), ("Shell 200", "shell200", True), ("Shell 200", "shell 2000", False), ("M10", "M10x1", True),
    ("M10", "M100", False), ("12", "It is 12 wide.", True), ("12", "Extrude12 is 112 wide.", False), ("AB", "ab, c", True),
    ("AB", "a b, cab", False),
    ("Plate v3", "The plate fails.", True), ("Shell v3", "The shell fails.", True), ("Shell v3", "See shell V3.", True),
    ("Part v12", "See part v12.", True), ("Plate_v3", "The plate fails.", True), ("Shell (200)", "The shell 200 fails.", True),
    ("Part (12)", "See part 12.", True), ("Shell 200.", "The shell 200 fails.", True), ("Shell (200)", "The shell fails.", False),
])
def test_what_is_a_whole_word(loop, name, text, found):
    assert words(loop, [name], text)[0] == (3 if found else 0)


def test_the_places_in_a_diff_and_in_a_json_file(loop):
    diff = "Fix\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n the plate\n-plate = 1\n+{} = 1\n"
    assert words(loop, ["Plate"], diff.format("size"), "fix.diff")[0] == 0
    code, said = words(loop, ["Plate"], diff.format("plate"), "fix.diff")
    assert code == 3 and said[0] == 'Read fix.diff, line 7: "plate" is also a name in a private design: plate = 1'
    code, said = words(loop, ["Plate"], {"parameters": [{"name": "Plate"}]}, "part.json")
    assert code == 3 and said[0] == 'Read part.json: "plate" is also a name in a private design: Plate'


def test_a_console_without_a_letter_still_gets_every_place(loop):
    words(loop, ["Plate"], "The plate \u652f.")
    done = subprocess.run([sys.executable, str(TOOL), "words", str(loop.folder / "exports"), str(loop.folder / "issue.md"),
                           "--repo", str(loop.folder / "clone")], capture_output=True, text=True,
                          env={**os.environ, "PYTHONIOENCODING": "ascii"})
    assert done.returncode == 3 and "The plate \\u652f." in done.stdout, done.stderr


@pytest.mark.parametrize("name, listed", [
    ("Shell 200", True), ("Hole Pattern 40", True), ("Part 40", True), ("Shell_200", True),
    ("Shell1", False), ("R-Pattern1", False), ("Base Flange2", False), ("Body1", False), ("Body1 (2)", False),
    ("Shell (200)", True), ("Part (12)", True), ("Part", False), ("Component1:2", False),
])
def test_a_name_like_a_step_of_fusions_with_a_number_apart_is_listed(named, loop, name, listed):
    assert not named(name, f"It is {name} here.")
    said = loop.capsys.readouterr().out
    assert (check.plain(name) in said) == listed


def test_a_design_that_was_not_exported_is_private_too(loop):
    exports, text = loop.folder / "exports", loop.folder / "issue.md"
    exports.mkdir()
    lines = [{"key": "file:Zorblax/quux one.f3d", "design": "quux one", "state": "failed"},
             {"key": "cloud:1", "design": "Frobnitz", "project": "Wibblecorp", "state": "skipped", "too_large": True}]
    (exports / "designs.jsonl").write_text("\n".join(map(json.dumps, lines)) + '\n{"key": "file:c', encoding="utf-8")
    for said in ("zorblax", "Quux One", "frobnitz", "Wibblecorp"):
        text.write_text(said, encoding="utf-8")
        assert check.main(["words", str(exports), str(text)]) == 1, said
    text.write_text("A plain plate.", encoding="utf-8")
    assert check.main(["words", str(exports), str(text)]) == 0
    (exports / "designs.jsonl").write_text('{"key": \n' + json.dumps(lines[0]) + "\n", encoding="utf-8")
    assert check.main(["words", str(exports), str(text)]) == 2
    (exports / "designs.jsonl").write_bytes(b'{"design": "Gr\xf6\xdfe"}\n' + json.dumps(lines[0]).encode() + b"\n")
    assert check.main(["words", str(exports), str(text)]) == 2
    (exports / "designs.jsonl").write_text("", encoding="utf-8")
    assert check.main(["words", str(exports), str(text)]) == 2


@pytest.mark.parametrize("text, private", [
    (r"In D:\Customer\part", True), ("In D:/Customer/part", True), (r"In \\nas\designs\part", True), ("In /Volumes/Work/x", True),
    (r"In C:\Program Files\SolidCraft\solidcraft-cli.exe", False), (r'print("%s:\n" % name)', False), (r'"a:\n"', False),
    ("See docs/media/x.png and ../media/x.png", False), ('f"{docs}/media/x.png"', False), ("See /media/stick/x", True),
    ("Open file:///Users/pat/x", True), (r"In N:\new parts", True), ("See https://example.org/a", False), ("A ratio of 1:2 / 3", False),
])
def test_a_folder_of_this_computer_is_not_sent(send, text, private):
    assert send(text) == int(private)


def test_the_keys_of_a_json_file_are_checked(send):
    assert send({"parameters": {"frobWidth": 1}}, "part.json") == 1


@needs_scripts
def test_one_word_names_are_left_out_of_the_reasons_too(loop):
    value = model(blocked=[("Hem1", "HemFeature", "the edge of Quibbler is on another body")])
    value["components"] = [{"name": "Quibbler"}, {"name": "Body"}]
    loop.export("a", value)
    loop.run()
    assert loop.table("gaps.csv")[0]["reason"] == "the edge of NAME is on another body"


def test_an_open_surface_that_solidcraft_lists_among_the_solids(tmp_path, monkeypatch):
    box = {"min": [0, 0, 0], "max": [4, 3, 0]}
    told = {"bodies": [{"name": "Lid", "volume_mm3": None, "area_mm2": 12.0, "center_of_mass": None, "bbox": box}]}

    def run(args, **_options):
        Path(args[args.index("--json-out") + 1]).write_text(json.dumps(told), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(check.subprocess, "run", run)
    solids, surfaces = check.solidcraft_bodies(tmp_path / "lid.sc", "solidcraft-cli")
    assert solids == [] and [body["name"] for body in surfaces] == ["Lid"]
