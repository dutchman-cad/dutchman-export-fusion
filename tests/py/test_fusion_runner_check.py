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
asked = "--in" in a
open(sys.argv[0] + ".calls", "a").write(("ask" if asked else a[0]) + "\\n")
m = json.load(open(a[a.index("--in") + 1] if asked else a[1]))
if asked:
    assert "--save" not in a and "--results" in a
    said, stop = [], None
    for step in json.load(open(a[1]))["commands"]:
        name = step["command"]
        if name not in m.get("says", {}):
            stop = dict(step=len(said) + 1, command=name, error="unknown command")
            break
        said.append(m["says"][name])
    json.dump(dict(results=said, error=stop) if stop else said, open(a[a.index("--json-out") + 1], "w"))
    sys.exit(1 if stop else 0)
elif a[0] == "run":
    if m.get("stops"): sys.exit("error: step 3 (solid.fillet): too large")
    json.dump(m, open(a[3], "w"))
else:
    f = m.get("factor", 1)
    rows = [dict(name=b["name"], volume_mm3=b["volume_mm3"] * f, area_mm2=b["area_mm2"], center_of_mass=b["center_of_mass_mm"],
                 bbox=dict(min=[0, 0, 0], max=[9, 9, 9])) for b in m["bodies"]]
    json.dump(dict(bodies=rows + m.get("more_bodies", [])), open(a[3], "w"))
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


# What else a person sees

FLAT = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]


def at(x=0, y=0, z=0, axes=(1, 0, 0, 0, 1, 0, 0, 0, 1)):
    a = axes
    return [a[0], a[1], a[2], x, a[3], a[4], a[5], y, a[6], a[7], a[8], z]


def columns(matrix):
    """The same placement as SolidCraft prints it: a list of columns."""
    return [[matrix[row * 4 + column] for row in range(3)] + [1 if column == 3 else 0] for column in range(4)]


def solidcraft(parts=(), bodies=(), **more):
    """SolidCraft's answers. `parts` are (id, name, body names, [(placement id, name, matrix)]), all in the design."""
    nodes = [{"id": 0, "name": "Box", "parent": None, "bodies": [], "sketches": [], "construction": [], "occurrences": [], "children": []}]
    for number, name, own, placements in parts:
        nodes.append({"id": number, "name": name, "parent": 0, "bodies": own, "sketches": [], "construction": [], "children": [],
                      "occurrences": [{"id": i, "component": number, "parent": 0, "name": n, "grounded": False,
                                       "transform": columns(m)} for i, n, m in placements]})
    said = {"inspect.measure": {"body_count": len(bodies), "bodies": [{"name": a, "definition": b} for a, b in bodies]},
            "component.list": {"active": 0, "components": nodes},
            "document.inspect": {"name": "Box", "bodies": [{"name": a, "visible": True} for a, _ in bodies], "sketches": [],
                                 "hidden_origin": []},
            "joint.list": {"joints": []},
            "appearance.list": {"in_design": [], "bodies": {}, "faces": [], "components": []}}
    for name, change in more.items():
        said[{"document": "document.inspect", "joints": "joint.list", "looks": "appearance.list"}[name]].update(change)
    return said


def assembly(documents, placements, **more):
    """`placements` are (name, part or None, matrix)."""
    rows = [{"name": n, "suppressed": False, "visible": True, "grounded": False, "matrix_mm": m, **({"document": k} if k else {})}
            for n, k, m in placements]
    return {"documents": documents, "occurrences": rows, "refusals": [], **more}


def empty(name):
    return {**model(name), "bodies": [], "timeline": []}


@pytest.fixture
def compared(monkeypatch):
    """The Kind of each comparison, for a model and what SolidCraft says about the design."""
    def go(value, says, why="SolidCraft did not say"):
        monkeypatch.setattr(check, "solidcraft_says", lambda design, cli: (
            {name: says[command] for name, command, _ in check.QUESTIONS if command in says}, why))
        wanted = check.fusion_bodies(value, "bodies")
        built = [{key: body[key] for key in ("volume", "area", "center", "box")} for body in wanted]
        names = [body["name"] for body in says.get("inspect.measure", {}).get("bodies", [])]
        rows, _ = check.match(wanted, [{**body, "name": name} for body, name in zip(built, names)])
        return check.compare_kinds(value, "a.sc", "cli", rows)
    return go


def test_every_component_has_its_place_also_without_a_body(compared):
    turn = (0, -1, 0, 1, 0, 0, 0, 0, 1)
    value = model("Box", bodies=[], assembly=assembly(
        {"a": empty("Lid"), "b": empty("Pin"), "c": empty("Cap"), "d": empty("Ring")},
        [("Lid:1", "a", at(10)), ("Lid:2", "a", at(20)), ("Pin:1", "b", at()), ("Cap:1", "c", at(5)), ("Ring:1", "d", at())]))
    says = solidcraft([(1, "Lid", [], [(11, "Lid:1", at(20)), (12, "Lid:2", at(13))]), (2, "Pin", [], [(13, "Pin:1", at(axes=turn))]),
                       (4, "Ring", [], [(14, "Ring:1", at(0.001))]), (5, "Knob", [], [(15, "Knob:1", at())])])
    kind = compared(value, says)["places"]
    assert kind.right == 2
    assert kind.wrong == ["moved by 3.00 mm: Lid:1", "turned by 90.000 degrees: Pin:1", "missing: Cap:1", "extra, not in Fusion: Knob:1"]
    assert kind.cell() == "no: moved by 3.00 mm: Lid:1 (and 3 more)"


def test_a_component_inside_others_is_compared_where_it_stands_in_the_design(compared):
    inner = {"name": "Pin:1", "suppressed": False, "visible": True, "grounded": False, "matrix_mm": at(1), "document": "b"}
    outer = {"name": "Group:1", "suppressed": False, "visible": True, "grounded": False, "matrix_mm": at(10), "children": [inner]}
    value = model("Box", bodies=[], assembly={"documents": {"b": empty("Pin")}, "refusals": [], "occurrences": [outer]})
    kind = compared(value, solidcraft([(2, "Pin", [], [(13, "Pin:1", at(11))])]))["places"]
    assert (kind.state, kind.right) == ("yes", 1) and "1 subassemblies" in kind.notes[0]
    says = solidcraft([(1, "Group", [], [(12, "Group:1", at(10))]), (2, "Pin", [], [(13, "Pin:1", at(1))])])
    says["component.list"]["components"][2]["occurrences"][0]["parent"] = 1
    kind = compared(value, says)["places"]
    assert (kind.state, kind.right, kind.notes) == ("yes", 1, [])


def test_a_mirrored_placement_is_the_mirrored_part(compared):
    value = model("Box", bodies=[], assembly=assembly({"a": empty("Lid")}, [("Lid:1", "a", at(4, axes=(-1, 0, 0, 0, 1, 0, 0, 0, 1)))]))
    assert compared(value, solidcraft([(1, "Lid (mirrored)", [], [(11, "Lid (mirrored):1", at(4))])]))["places"].state == "yes"
    assert compared(value, solidcraft([(1, "Lid", [], [(11, "Lid:1", at(4))])]))["places"].state == "no"


@pytest.mark.parametrize("refusals", [
    ["Occurrence Pin:1: it can't be read", "Box/Occurrence Cap:1: not rigid; left native"],
    ["placed part Pin:1: its position cannot be read; its placement is left out",
     "Box/placed part Cap:1: not rigid; its placement is left out"],
])
def test_a_place_that_the_export_names_as_left_out_is_not_compared(compared, refusals):
    value = model("Box", bodies=[], assembly=assembly({"a": empty("Lid")}, [("Lid:1", "a", at()), ("Pin:1", None, at())]))
    value["assembly"]["refusals"] = refusals
    kind = compared(value, solidcraft([(1, "Lid", [], [(11, "Lid:1", at())])]))["places"]
    assert (kind.right, kind.wrong, len(kind.unknown)) == (1, [], 2)
    value["assembly"]["refusals"] = []
    assert compared(value, solidcraft([(1, "Lid", [], [(11, "Lid:1", at())])]))["places"].wrong == ["missing: Pin:1"]


def test_what_solidcraft_does_not_say_is_never_right(compared):
    kinds = compared(model(), {}, why="SolidCraft did not answer component.list: unknown command")
    assert {kind.state for kind in kinds.values()} == {"not compared"}
    assert "unknown command" in kinds["places"].cell()


def test_the_left_over_component_of_a_finished_shape_is_no_extra_part(compared):
    kind = compared(model(), solidcraft([(1, "__base_0_0", [], [(11, "__base_0_0:1", at())])]))["places"]
    assert (kind.state, len(kind.notes)) == ("yes", 1)


@needs_scripts
def test_the_table_has_the_places_and_an_older_one_still_works(loop):
    lid = {"documents": {"a": empty("Lid")}, "refusals": [],
           "occurrences": [{"name": "Lid:1", "document": "a", "suppressed": False, "visible": True, "matrix_mm": FLAT}]}
    good = model("Box", assembly=lid, says=solidcraft([(1, "Lid", [], [(11, "Lid:1", at())])]))
    good["assembly"]["documents"]["b"] = model("Body")
    good["assembly"]["occurrences"].append({"name": "Body:1", "document": "b", "suppressed": False, "visible": True, "matrix_mm": FLAT})
    good["says"] = solidcraft([(1, "Lid", [], [(11, "Lid:1", at())]), (2, "Body", ["Body1 (Body)"], [(12, "Body:1", at())])],
                              [("Body1", "Body1 (Body)")])
    loop.export("box", good)
    assert loop.run()[0] == 0
    assert loop.table("results.csv")[0]["places"] == "yes"
    old = loop.folder / "old.csv"
    old.write_text("design,steps,blocked,bodies,matches,first_problem\nbox.model.json,1,0,1,yes,\n", encoding="utf-8")
    good["says"]["component.list"]["components"][1]["occurrences"][0]["transform"] = columns(at(7))
    loop.export("box", good)
    code, said = loop.run("new", "--before", str(old))
    assert code == 0 and "Nothing got worse." in said
    code, said = loop.run("new", "--before", str(loop.folder / "found" / "results.csv"))
    assert code == 1 and "WORSE: box.model.json: places matched Fusion before; now no: moved by 7.00 mm: Lid:1" in said
    row = loop.table("results.csv", "new")[0]
    assert (row["matches"], row["places"]) == ("yes", "no: moved by 7.00 mm: Lid:1")


@needs_scripts
def test_surface_bodies_are_compared_with_surface_bodies(loop):
    sheet = {"name": "Skin", "volume_mm3": None, "area_mm2": 100.0, "center_of_mass": None, "measured_by": "smlib",
             "bbox": {"min": [0, 0, 0], "max": [10, 10, 0]}}
    listed = [{"name": "Skin", "visible": True, "area_mm2": 100.0, "bounds_mm": [[0, 0, 0], [10, 10, 0]]}]
    loop.export("same", model(surface_bodies=listed, more_bodies=[sheet]))
    loop.export("smaller", model(surface_bodies=listed, more_bodies=[{**sheet, "area_mm2": 90.0}]))
    loop.export("unlisted", model(more_bodies=[sheet]))
    assert loop.run()[0] == 0
    assert {row["design"]: row["matches"] for row in loop.table("results.csv")} == {
        "same.model.json": "yes", "smaller.model.json": "no", "unlisted.model.json": "yes"}


def body(name, x=0, **more):
    return {"name": name, "volume_mm3": 1000.0, "area_mm2": 600.0, "center_of_mass_mm": [x + 5, 5, 5],
            "bounds_mm": [[x, 0, 0], [x + 10, 10, 10]], **more}


def one_part(bodies, names, **more):
    """A design with one part, and SolidCraft's answers, whose bodies have these names."""
    says = solidcraft(bodies=[(name, name) for name in names], **more)
    says["component.list"]["components"][0]["bodies"] = list(names)
    return model("Bracket", bodies=bodies, timeline=[]), says


@pytest.mark.parametrize("wanted, built, wrong", [
    (["Plate", "Pin"], ["Plate", "Pin"], []),
    (["Plate", "Pin"], ["Plate", "Body2"], ["body Pin is called Body2"]),
    (["Plate", "Plate"], ["Plate", "Plate (2)"], []),
    (["Plate", "Pin"], ["Plate (2)", "Pin"], ["body Plate is called Plate (2)"]),
    (["Plate", "Pin"], ["plate", "Pin"], ["body Plate is called plate"]),
])
def test_the_names_of_bodies(compared, wanted, built, wrong):
    kind = compared(*one_part([body(name, 20 * n) for n, name in enumerate(wanted)], built))["names"]
    assert (kind.wrong, kind.right) == (wrong, len(wanted) - len(wrong))


def test_the_names_of_components_and_the_bodies_in_them(compared):
    parts = {"a": {**empty("Lid"), "bodies": [body("Body1")]}, "b": {**empty("lid"), "bodies": [body("Body1")]},
             "c": {**empty("Cap"), "bodies": [body("Body1")]}}
    value = model("Box", bodies=[], assembly=assembly(parts, [
        ("Lid:1", "a", at()), ("Lid:2", "a", at(20)), ("lid:1", "b", at(40)), ("Cap:1", "c", at(60))]))
    says = solidcraft([(1, "Lid", ["Body1 (Lid)"], [(11, "Lid:1", at()), (12, "Lid:2", at(20))]),
                       (2, "lid (2)", ["Body1 (lid (2))"], [(13, "lid (2):1", at(40))]),
                       (3, "Cover", ["Body1 (Cover)"], [(14, "Cover:1", at(60))])],
                      [("Body1 (Lid)", "Body1 (Lid)"), ("Body1 (Lid) (Lid:2)", "Body1 (Lid)"),
                       ("Body1 (lid (2))", "Body1 (lid (2))"), ("Body1 (Cover)", "Body1 (Cover)")])
    kinds = compared(value, says)
    assert kinds["places"].state == "yes", "the body in it says which component it is, whatever its name"
    assert kinds["names"].wrong == ["component Cap is called Cover"]
    assert kinds["names"].right == 5


def test_the_name_of_a_body_that_was_not_found_is_not_compared(compared):
    kind = compared(*one_part([body("Plate"), body("Pin", 20)], ["Plate"]))["names"]
    assert (kind.state, kind.right) == ("not compared", 1)


def look(color, opacity=1.0):
    return {"name": "Custom", "color": color, "opacity": opacity}


@pytest.mark.parametrize("wanted, built, state", [
    ({"color": [200, 0, 16]}, look("#c80010"), "yes"),
    ({"color": [200, 0, 16]}, look("#c7010f"), "yes"),
    ({"color": [200, 0, 16]}, look("#c80030"), "no"),
    ({"color": [200, 0, 16], "opacity": 0.3}, look("#c80010", 0.301), "yes"),
    ({"color": [200, 0, 16], "opacity": 0.3}, look("#c80010"), "no"),
    ({"color": [200, 0, 16]}, look("#c80010", 0.3), "no"),
    ({"color": [200, 0, 16]}, None, "no"),
    ({"opacity": 0.3}, look("#a0a0a0", 0.3), "not compared"),
    ({"opacity": 0.3}, look("#a0a0a0"), "no"),
    ({}, look("#a0a0a0"), "not compared"),
])
def test_the_color_of_a_body(compared, wanted, built, state):
    value, says = one_part([body("Plate", **wanted)], ["Plate"], looks={"bodies": {"Plate": built} if built else {}})
    assert compared(value, says)["colors"].state == state


def test_a_color_from_a_file_or_of_a_component_counts_too(compared):
    value, says = one_part([body("Plate", color=[200, 0, 16])], ["Plate"],
                           looks={"in_design": [{**look("#c80010"), "imported_bodies": ["Plate"]}]})
    assert compared(value, says)["colors"].state == "yes"
    says["appearance.list"]["components"] = [{"component": 0, "appearance": look("#00ff00")}]
    assert compared(value, says)["colors"].wrong == ["Plate: #c80010 in Fusion, #00ff00 in SolidCraft"]


def faces(*rows):
    return [{"body": "Plate", "point": point, "appearance": look(color)} for point, color in rows]


@pytest.mark.parametrize("built, state", [
    (faces(([5, 5, 10], "#ffffff"), ([5, 5, 0], "#ffffff")), "yes"),
    (faces(([5, 5, 10], "#000000"), ([5, 5, 10], "#ffffff"), ([5, 5, 0], "#ffffff")), "yes"),  # the last one shows
    (faces(([5, 5, 10], "#ffffff")), "no"),
    (faces(([5, 5, 10], "#ffffff"), ([5, 5, 0], "#0000ff")), "no"),
    (faces(([5, 5, 10], "#ffffff"), ([5, 5, 0], "#ffffff"), ([0, 5, 5], "#0000ff")), "no"),
    (faces(([5, 5, 10], "#ffffff"), ([5, 5, 0], "#ffffff"), ([0, 5, 5], "#c80010")), "yes"),  # the body's own color
])
def test_the_colors_of_faces(compared, built, state):
    white = [{"color": [255, 255, 255], "points_mm": [[5, 5, 10], [5, 5, 0]]}]
    value, says = one_part([body("Plate", color=[200, 0, 16], face_colors=white)], ["Plate"],
                           looks={"bodies": {"Plate": look("#c80010")}, "faces": built})
    assert compared(value, says)["colors"].state == state


def test_a_face_color_that_solidcraft_or_the_export_does_not_place_is_not_compared(compared):
    white = [{"color": [255, 255, 255], "points_mm": [[5, 5, 10]]}]
    value, says = one_part([body("Plate", color=[200, 0, 16], face_colors=white)], ["Plate"], looks={"in_design": [
        {**look("#c80010"), "imported_bodies": ["Plate"]}, {**look("#ffffff"), "imported_faces": [{"body": "Plate", "face": 1}]}]})
    kind = compared(value, says)["colors"]
    assert (kind.state, kind.right) == ("not compared", 1)
    value, says = one_part([body("Plate", color=[200, 0, 16])], ["Plate"], looks={"bodies": {"Plate": look("#c80010")}})
    value["warnings"] = ["Info: Plate: the colors of 2 faces with an appearance of their own are not exported: their color can't be told"]
    assert compared(value, says)["colors"].state == "not compared"


def test_the_colors_of_the_faces_of_a_mirrored_part(compared):
    white = [{"color": [255, 255, 255], "points_mm": [[5, 5, 10]]}]
    part = {**empty("Lid"), "bodies": [body("Plate", color=[200, 0, 16], face_colors=white)]}
    value = model("Box", bodies=[], assembly=assembly({"a": part}, [("Lid:1", "a", at(axes=(-1, 0, 0, 0, 1, 0, 0, 0, 1)))]))
    name = "Plate (Lid (mirrored))"
    says = solidcraft([(1, "Lid (mirrored)", [name], [(11, "Lid (mirrored):1", at())])], [(name, name)], looks={
        "bodies": {name: look("#c80010")}, "faces": [{"body": name, "point": [-5, 5, 10], "appearance": look("#ffffff")}]})
    kinds = compared(value, says)
    assert [kinds[name].cell() for name in ("places", "names", "colors")] == ["yes"] * 3


def hinge(**more):
    """A joint in the export, and the same one in SolidCraft."""
    side = {"point": [10, 0, 0], "x": [1, 0, 0], "z": [0, 0, 1]}
    joint = {"name": "Hinge", "type": "revolute", "as_built": False, "a": {"occurrence": "Lid:1", **side},
             "b": {"occurrence": "Base:1", **side}, "limits": [[-30, 90]]}
    frame = {"origin": [10, 0, 0], "z": [0, 0, 1]}
    built = {"id": 9, "name": "Hinge", "type": "revolute", "a": 11, "b": 12, "suppressed": False, "frame_a": frame, "frame_b": frame,
             "values": [{"name": "angle", "value": 0, "unit": "deg", "limits": [-30, 90]}]}
    return joint, {**built, **more}


def jointed(compared, joint, built, notes=()):
    value = model("Box", bodies=[], warnings=list(notes), assembly=assembly(
        {"a": empty("Lid"), "b": empty("Base")}, [("Lid:1", "a", at()), ("Base:1", "b", at())], joints=joint))
    says = solidcraft([(1, "Lid", [], [(11, "Lid:1", at())]), (2, "Base", [], [(12, "Base:1", at())])], joints={"joints": built})
    return compared(value, says)["joints"]


@pytest.mark.parametrize("change, wrong", [
    ({}, []),
    ({"frame_a": {"origin": [10, 0, 8], "z": [0, 0, 1]}}, []),  # along its own axis
    ({"frame_a": {"origin": [12, 0, 0], "z": [0, 0, 1]}}, ["Hinge: the axis of side a is 2.00 mm away"]),
    ({"frame_b": {"origin": [10, 0, 0], "z": [0, 1, 0]}}, ["Hinge: the axis of side b is turned by 90.000 degrees"]),
    ({"type": "slider"}, ["Hinge: revolute in Fusion, slider in SolidCraft"]),
    ({"b": 11}, ["Hinge: it holds Base:1 in Fusion, Lid:1 in SolidCraft"]),
    ({"b": 4, "b_inside": [12]}, []),
    ({"suppressed": True}, ["Hinge: it is suppressed in SolidCraft"]),
    ({"values": [{"name": "angle", "unit": "deg", "limits": None}]}, ["Hinge: angle limits: -30.00 to 90.00 deg in Fusion, none in SolidCraft"]),
    ({"values": [{"name": "angle", "unit": "deg", "limits": [-30, 80]}]},
     ["Hinge: angle limits: -30.00 to 90.00 deg in Fusion, -30.00 to 80.00 deg in SolidCraft"]),
])
def test_a_joint(compared, change, wrong):
    joint, built = hinge(**change)
    kind = jointed(compared, [joint], [built])
    assert (kind.wrong, kind.unknown) == (wrong, [])


def test_a_joint_that_is_only_in_one_design(compared):
    joint, built = hinge()
    assert jointed(compared, [joint], []).wrong == ["Hinge: it isn't in SolidCraft, and no note says why"]
    assert jointed(compared, [], [built]).wrong == ["Hinge: this joint is only in SolidCraft"]
    kind = jointed(compared, [joint], [], ['Info: joint "Hinge": Hinge: origin axes must be orthonormal; skipped'])
    assert (kind.wrong, len(kind.unknown), kind.state) == ([], 1, "not compared")


def test_a_joint_that_the_export_left_out_has_to_be_named_in_its_notes(compared):
    item = "Info: Box/Hinge: Joint timeline item skipped; part positions and joints are read separately"
    joint, built = hinge()
    assert jointed(compared, [joint], [built], [item]).state == "yes"
    assert jointed(compared, [], [], [item]).wrong == ["Hinge: this joint of Fusion isn't in the export, and no note says why"]
    kind = jointed(compared, [], [], [item, "Info: Box/Hinge: joint axes are not parallel where the parts stand; skipped"])
    assert (kind.wrong, len(kind.unknown)) == ([], 1)
    assert jointed(compared, [], [], [item, "Info: Box/Hinge: suppressed joint skipped"]).state == "yes"
    assert jointed(compared, [], [], ["Box/Group1: the rigid group isn't carried over; nothing holds them together"]).state == "not compared"


def test_what_is_not_known_of_a_joint_is_not_right(compared):
    joint, built = hinge(frame_a=None)
    kind = jointed(compared, [joint], [built])
    assert (kind.right, kind.wrong, kind.unknown) == (0, [], ["Hinge: SolidCraft doesn't say where side a is"])
    joint, built = hinge()
    one_side = "Info: Box/Hinge: exported without angle limits: only the minimum (-30) is set"
    del joint["limits"]
    built["values"][0]["limits"] = None
    kind = jointed(compared, [joint], [built], [one_side])
    assert (kind.right, kind.wrong, len(kind.unknown)) == (0, [], 1)


def test_an_as_built_joint_has_one_axis_for_both_sides(compared):
    joint, built = hinge()
    joint.update(as_built=True, b={**joint["b"], "point": [0, 0, 0]})
    assert jointed(compared, [joint], [built]).state == "yes"


def sketched(sketches, built, construction=(), hidden=(), **more):
    """A part with these sketches, (name, visible or None), and SolidCraft's, (name, visible)."""
    value = model("Bracket", bodies=[body("Plate", visible=True)], timeline=[
        {"kind": "sketch", "name": name, "suppressed": False, **({} if shown is None else {"visible": shown})}
        for name, shown in sketches], **more)
    says = solidcraft(bodies=[("Plate", "Plate")], document={
        "sketches": [{"id": n, "name": name, "visible": shown} for n, (name, shown) in enumerate(built)], "hidden_origin": list(hidden)})
    says["component.list"]["components"][0].update(sketches=[name for name, _ in built], construction=list(construction))
    return value, says


@pytest.mark.parametrize("sketches, built, wrong", [
    ([("A", None), ("B", False)], [("A", True), ("B", False)], []),
    ([("A", None), ("B", False)], [("A", False), ("B", True)],
     ["sketch A: Fusion shows it, SolidCraft hides it", "sketch B: Fusion hides it, SolidCraft shows it"]),
    ([("A", None), ("B", False)], [("B", False)], ["sketch A: it isn't in SolidCraft, and no note says why"]),
    ([("A", None), ("B", False)], [("A", True)], []),  # nobody misses a hidden one
    ([("B", False)], [("B", False), ("C", True), ("D", False)], ["sketch C: SolidCraft shows it, and it isn't in Fusion"]),
    ([("A", None), ("A", False)], [("A", True), ("A 2", False)], []),
    ([("A", None), ("A", False)], [("A", True), ("A 2", True)], ["sketch A: Fusion hides it, SolidCraft shows it"]),
])
def test_the_sketches_that_are_shown(compared, sketches, built, wrong):
    kind = compared(*sketched(sketches, built))["shown"]
    assert (kind.wrong, kind.unknown) == (wrong, [])


def test_what_is_not_known_about_sketches_is_not_compared(compared):
    assert compared(*sketched([("A", None)], [("A", True)]))["shown"].state == "not compared", "an old export marks no sketch"
    value, says = sketched([("A", None), ("B", False)], [("B", False)])
    value["warnings"] = ["sketch A: it has no plane; skipped"]
    assert compared(value, says)["shown"].unknown == ["sketch A: left out, as the export says"]
    value["warnings"] = []
    value["timeline"].append({"kind": "unsupported", "name": "Hem1", "fusion_type": "HemFeature", "reason": "not supported yet"})
    assert compared(value, says)["shown"].state == "not compared"


def test_construction_geometry(compared):
    plane = {"kind": "construction_plane", "name": "Plane1"}
    value, says = sketched([("B", False)], [("B", False)])
    value["timeline"].append(plane)
    assert compared(value, says)["shown"].unknown[0].startswith("1 construction planes, axes, and points of Fusion")
    kind = compared(*sketched([("B", False)], [("B", False)], construction=["Fill1 plane 1"]))["shown"]
    assert kind.wrong == ["construction plane Fill1 plane 1: SolidCraft doesn't hide it, and it isn't in Fusion"]
    assert compared(*sketched([("B", False)], [("B", False)], construction=["Fill1 plane 1"], hidden=["Fill1 plane 1"]))["shown"].state == "yes"


@pytest.mark.parametrize("fusion, solid, state", [(True, True, "yes"), (False, False, "yes"), (True, False, "no"), (False, True, "no"),
                                                  (None, True, "not compared")])
def test_a_hidden_body(compared, fusion, solid, state):
    value, says = one_part([body("Plate", **({} if fusion is None else {"visible": fusion}))], ["Plate"])
    says["document.inspect"]["bodies"] = [{"name": "Plate", "visible": solid}]
    assert compared(value, says)["shown"].state == state


def test_the_sketches_and_bodies_of_a_hidden_component(compared):
    part = {**empty("Lid"), "bodies": [body("Plate", visible=True)], "timeline": [{"kind": "sketch", "name": "A"}]}
    value = model("Box", bodies=[], assembly=assembly({"a": part}, [("Lid:1", "a", at())]))
    value["assembly"]["occurrences"][0]["visible"] = False
    name = "Plate (Lid)"
    says = solidcraft([(1, "Lid", [name], [(11, "Lid:1", at())])], [(name, name)], document={
        "bodies": [{"name": name, "visible": False}], "sketches": [{"id": 5, "name": "A (Lid)", "visible": False}]})
    says["component.list"]["components"][1]["sketches"] = ["A (Lid)"]
    assert compared(value, says)["shown"].cell() == "yes"
    says["document.inspect"]["bodies"][0]["visible"] = says["document.inspect"]["sketches"][0]["visible"] = True
    assert len(compared(value, says)["shown"].wrong) == 2


@needs_scripts
def test_one_design_in_plain_words(loop):
    pin = {**model()["bodies"][0], "name": "Pin", "color": [200, 0, 16]}
    value, says = one_part([pin], ["Pin"], looks={"bodies": {"Pin": look("#0000ff")}})
    source = loop.export("a", value)
    design = loop.folder / "a.sc"
    design.write_text(json.dumps({**value, "says": says}), encoding="utf-8")
    call = ["one", str(source), str(design), "--solidcraft-cli", str(loop.folder / "solidcraft")]
    assert check.main(call) == 1
    said = loop.capsys.readouterr().out.splitlines()
    assert "Names: 1 right, 0 wrong, 0 not compared" in said and "Joints: none in either design" in said
    assert "  wrong: Pin: #c80010 in Fusion, #0000ff in SolidCraft" in said
    says["appearance.list"]["bodies"]["Pin"] = look("#c80010")
    design.write_text(json.dumps({**value, "says": says}), encoding="utf-8")
    assert check.main(call) == 0
    design.write_text(json.dumps(value), encoding="utf-8")
    assert check.main(call) == 0, "what can't be compared isn't wrong, but it is said"
    assert "Colors: 0 right, 0 wrong, 1 not compared" in loop.capsys.readouterr().out


# Fusion's volume of a solid with spline faces can be off, and a fine mesh in the model shows it.

def block(volume=10005.1, area=3800.0, center=(20.0, 15.0, 5.0), top=10.0, low=0.0):
    return {"name": "Body1", "volume": volume, "area": area, "center": list(center),
            "box": [[low, 0.0, 0.0], [40.0, 30.0, top]]}


def states(*built, **change):
    body = {"name": "Body1", "volume_mm3": 10000.0, "mesh_volume_mm3": 10005.0, "area_mm2": 3800.0,
            "center_of_mass_mm": [20.0, 15.0, 5.0], "bounds_mm": [[0.0, 0.0, 0.0], [40.0, 30.0, 10.0]], **change}
    rows, extra = check.match(check.fusion_bodies({"bodies": [body]}, "bodies"), list(built))
    return [row["state"] for row in rows], list(check.tell(rows, extra, 5))


def test_a_volume_that_only_a_fine_mesh_confirms_is_right_with_a_note():
    state, said = states(block())
    assert state == ["right"]
    note, = said
    assert note.startswith("  note: Body1: right, but") and "0.0500% off it" in note and "0.0010% off the mesh" in note
    assert states(block(volume=10000.5)) == (["right"], [])


@pytest.mark.parametrize("built, change", [
    (block(area=3801.0), {}),
    (block(center=(20.0, 15.1, 5.0)), {}),
    (block(top=11.0), {}),
    (block(volume=10003.0), {}),
    (block(volume=10011.0), {"mesh_volume_mm3": 10011.0}),
    (block(), {"mesh_volume_mm3": None}),
    (block(), {"bounds_mm": None}),
], ids=["area", "center", "box", "neither volume", "a mesh far from Fusion", "no mesh", "no box"])
def test_a_mesh_excuses_nothing_but_the_stated_volume(built, change):
    assert states(built, **change)[0] != ["right"]


MESH = {"mesh_area_mm2": 3801.0, "mesh_center_mm": [20.0, 15.02, 5.0]}


def test_an_area_and_a_center_that_only_a_fine_mesh_confirms_are_right():
    assert states(block(area=3801.05, center=(20.0, 15.0205, 5.0)), **MESH)[0] == ["right"]


@pytest.mark.parametrize("built, change", [
    (block(area=3801.5, center=(20.0, 15.02, 5.0)), {}),
    (block(area=3801.0, center=(20.0, 15.05, 5.0)), {}),
    (block(area=3801.0, center=(20.0, 15.02, 5.0)), {"area_mm2": 3790.0}),
    (block(area=3801.0, center=(20.0, 15.02, 5.0)), {"center_of_mass_mm": [20.0, 14.9, 5.0]}),
    (block(area=3801.0, center=(20.0, 15.02, 5.0)), {"bounds_mm": None}),
], ids=["another area", "another center", "a mesh far from the area", "a mesh far from the center", "no box"])
def test_a_mesh_that_disagrees_excuses_no_area_and_no_center(built, change):
    assert states(built, **{**MESH, **change})[0] != ["right"]


def test_separate_lumps_with_the_volume_of_the_mesh():
    lumps = [{**block(5002.55, 1900.0, (x, 15.0, 5.0)), "box": [[x - 10, 0.0, 0.0], [x + 10, 30.0, 10.0]]} for x in (10.0, 30.0)]
    state, said = states(*lumps)
    assert state == ["right"] and len(said) == 1
    lumps[1]["center"] = [30.0, 16.0, 5.0]
    assert states(*lumps)[0] != ["right"]


def test_the_limits_are_those_of_the_exporter():
    source = (HERE.parents[2] / "crates" / "dutchman-export-fusion" / "src" / "validate.rs").read_text(encoding="utf-8")
    for name, value in (("TOLERANCE", check.SIZE), ("MESH_TOLERANCE", check.MESH_SIZE), ("MESH_FROM_STATED", check.MESH_STATED)):
        assert float(source.split(f"const {name}: f64 = ")[1].split(";")[0]) == value


def test_spatial_sketches_are_compared_as_sketches_and_do_not_count_as_steps():
    row = dict(kind="sketch_3d", name="Path", suppressed=False, visible=False)
    assert not check.shapes(row)
    assert list(check.sketch_items(dict(timeline=[row]))) == [("Path", False)]
    row["suppressed"] = True
    assert list(check.sketch_items(dict(timeline=[row]))) == []


@pytest.mark.parametrize("description", ["JointOrigin frame", "joint origin position and axes"])
def test_a_joint_origin_notice_is_not_a_missing_joint(description):
    assert not check.joint_left_out(f"Info: Block/Origin: {description}: unreadable axis; skipped")
