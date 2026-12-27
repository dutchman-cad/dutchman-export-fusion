"""The release check that rebuilds exported designs, with a stand-in exporter and SolidCraft."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_rebuild", ROOT / "scripts" / "check-rebuild.py")
check_rebuild = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_rebuild)

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the stand-ins are scripts with a #! line")

# Follows the exporter: parameters first, then each row's commands, hiding last; notes go to stderr
# and into the model. `validate` runs SolidCraft from the script's folder and prints its JSON report.
EXPORTER = '''
import json, os, subprocess, sys
args = sys.argv[1:]
if args[0] == "emit":
    model = json.load(open(args[1]))
    if model.get("error"):
        sys.exit("error: " + model["error"])
    commands, notes = [], list(model["warnings"])
    def add(kind, **params): commands.append({"command": kind, "params": params})
    def part(source):
        for p in source["parameters"]: add("parameters.add", **p)
        for item in source["timeline"]:
            kind, name = item["kind"], item["name"]
            if item["suppressed"]: notes.append(f"{kind} {name}: suppressed, skipped")
            elif kind == "unsupported": notes.append(f"{kind} {name}: {name}: {item['reason']}; skipped")
            elif item.get("refuse"): notes.append(f"{kind} {name}: {item['refuse']}; skipped")
            elif kind == "sketch":
                add("sketch.create", name=name); add("sketch.finish")
            elif kind == "base_step": add("file.insert_step")
            elif kind != "construction_plane": add("solid." + kind, **{"name": name, **item.get("params", {})})
        add("test.bodies", bodies=source.get("built", source["bodies"]))
    if "assembly" in model:
        for source in model["assembly"]["documents"].values(): part(source)
    else: part(model)
    bodies = [b for c in commands if c["command"] == "test.bodies" for b in c["params"]["bodies"]]
    commands = [c for c in commands if c["command"] != "test.bodies"]
    add("browser.visibility", bodies=bodies)
    for note in notes: print("warning: " + note, file=sys.stderr)
    model["warnings"] = list(dict.fromkeys(notes)); json.dump(model, open(args[1], "w"))
    json.dump({"commands": commands}, open(args[args.index("-o") + 1], "w"))
else:
    assert args[:2] == ["validate", "--solidcraft-cli"]
    cli, source, script = args[2:]
    model = json.load(open(source))
    done = subprocess.run([cli, "eval", os.path.basename(script)], cwd=os.path.dirname(script), capture_output=True, text=True)
    report = {"ok": False, "compared": True, "tolerance": 1e-4, "bodies": [], "problems": []}
    if done.returncode:
        report["problems"] = ["solidcraft-cli eval failed: " + done.stderr.strip()]
    else:
        built = json.loads(done.stdout)["bodies"]
        expected = model["bodies"] or [b for d in model.get("assembly", {"documents": {}})["documents"].values() for b in d["bodies"]]
        if not expected:
            report.update(compared=False, problems=["the model lists no bodies, so there was nothing to compare"])
        for e, a in zip(expected, built):
            row = {"name": e["name"]}
            if e.get("volume_mm3") is None: report["problems"].append(f"body {e['name']}: volume missing")
            else: row["volume_mm3"] = {"expected": e["volume_mm3"], "actual": a["volume_mm3"], "rel_error": abs(a["volume_mm3"] / e["volume_mm3"] - 1)}
            far = max(abs(x - y) for x, y in zip(e["center_of_mass_mm"], a["center_of_mass_mm"]))
            row["center_of_mass_mm"] = {"expected": e["center_of_mass_mm"], "actual": a["center_of_mass_mm"], "rel_error": far}
            if any(v["rel_error"] > 1e-4 for v in row.values() if isinstance(v, dict)):
                report["problems"].append(f"body {e['name']}: mass properties differ from Fusion")
            report["bodies"].append(row)
        report["ok"] = report["compared"] and not report["problems"]
    print(json.dumps(report))
    sys.exit(0 if report["ok"] else 1)
'''

# Fails like SolidCraft: at the first command it can't run, by number. FIRST is the first number.
SOLIDCRAFT = '''
import json, os, sys, time
assert sys.argv[1] == "eval"
known, bodies = set(), []
for number, command in enumerate(json.load(open(sys.argv[2]))["commands"], FIRST):
    params = command["params"]
    if command["command"] == "parameters.add":
        for word in params["expression"].split():
            if word[0].isalpha() and word != "mm" and word not in known:
                sys.exit(f"step {number}: unknown parameter {word}")
        known.add(params["name"])
    if params.get("fail"): sys.exit(f"step {number}: {params['fail']}")
    if params.get("pid"):
        open(params["pid"], "w").write(str(os.getpid())); time.sleep(60)
    bodies += params.get("bodies", [])
print(json.dumps({"bodies": bodies}))
'''


def item(kind, name, **more):
    return {"id": name, "kind": kind, "name": name, "suppressed": False, **more}


def body(volume=1000.0, x=5.0):
    return {"name": "Body1", "volume_mm3": volume, "area_mm2": 600.0, "center_of_mass_mm": [x, 5.0, 5.0]}


def design(*timeline, bodies=None, **more):
    return {"schema": "dutchman-export.model/1", "source": {}, "warnings": [],
            "parameters": [{"name": "L", "expression": "40 mm"}],
            "timeline": list(timeline) or [item("sketch", "Sketch1"), item("extrude", "Extrude1"),
                                           item("construction_plane", "Plane1"), item("fillet", "Fillet1")],
            "bodies": [body()] if bodies is None else bodies, **more}


@pytest.fixture
def check(tmp_path, capsys):
    """Run the check on these models; return its exit code, rows by design or part, totals, and output."""
    models = tmp_path / "models"
    models.mkdir()

    def program(name, text):
        path = tmp_path / name
        path.write_text(f"#!{sys.executable}\n{text}", encoding="utf-8")
        path.chmod(0o755)
        return str(path)

    def run(*options, first=1, **designs):
        for name, model in designs.items():
            (models / f"{name}.model.json").write_text(json.dumps(model), encoding="utf-8")
        before = {path: path.read_bytes() for path in models.iterdir()}
        result = tmp_path / "rows.json"
        code = check_rebuild.main([program("exporter", EXPORTER),
                                   program("solidcraft", SOLIDCRAFT.replace("FIRST", str(first))),
                                   str(models), "--json", str(result), *options])
        assert {path: path.read_bytes() for path in models.iterdir()} == before
        data = json.loads(result.read_text(encoding="utf-8"))
        assert data["ok"] is (code == 0)
        for row in data["rows"]:
            assert row["steps"] == row["rebuilt"] + row["named"] + row["lost"] + row["not_compared"]
        rows = {row["part"] or Path(row["design"]).name.split(".")[0]: row for row in data["rows"]}
        return code, rows, data["totals"], capsys.readouterr().out

    return run


def counts(row):
    return row["status"], row["rebuilt"], row["named"], row["lost"], row["not_compared"]


def test_all_rebuilt(check):
    code, rows, totals, out = check(one=design(), two=design())
    assert code == 0
    assert counts(rows["one"]) == counts(rows["two"]) == ("rebuilt", 2, 0, 0, 0)
    assert totals["designs"] == 2 and totals["steps"] == totals["rebuilt"] == 4
    assert out.startswith("Total: 2 designs, 0 parts; 4 steps rebuilt, 0 named, 0 lost")


def test_a_stop_at_a_parameter_loses_every_step(check):
    parameters = [{"name": "A", "expression": "B * 2"}, {"name": "B", "expression": "1 mm"}]
    code, rows, totals, out = check(bad=design(parameters=parameters), good=design())
    assert code == 1
    assert counts(rows["bad"]) == ("stopped", 0, 0, 2, 0)
    assert "at parameters.add A: step 1: unknown parameter B" in out
    assert totals["lost"] == 2 and totals["rebuilt"] == 2


@pytest.mark.parametrize("first", [0, 1])
def test_a_stop_counts_the_steps_before_it_however_solidcraft_numbers_them(check, first):
    model = design(item("sketch", "Sketch1"), item("extrude", "Extrude1"), item("fillet", "Fillet1"),
                   item("shell", "Shell1", params={"fail": "too thick"}), item("hole", "Hole1"))
    code, rows, _, out = check(part=model, first=first)
    assert code == 1
    assert counts(rows["part"]) == ("stopped", 2, 0, 2, 0)
    assert rows["part"]["command"]["params"]["name"] == "Shell1" and "too thick" in out


@pytest.mark.parametrize("first,reason", [(7, "too thick"), (1, "too thick, see step 2")])
def test_a_stop_at_an_unproven_step_counts_nothing_as_built(check, first, reason):
    model = design(item("extrude", "Extrude1"), item("shell", "Shell1", params={"fail": reason}))
    code, rows, _, out = check(part=model, first=first)
    assert code == 1 and counts(rows["part"]) == ("stopped", 0, 0, 2, 0)
    assert "not proven" in out


@pytest.mark.parametrize("built,label", [(body(volume=900.0), "volume 900.0"), (body(x=6.0), "center of mass [6.0")])
def test_wrong_mass_counts_no_step_as_rebuilt(check, built, label):
    code, rows, _, out = check(part=design(built=[built]))
    assert code == 1
    assert counts(rows["part"]) == ("differs", 0, 0, 2, 0)
    assert f"Body1: {label}" in out


def test_named_steps_are_not_lost(check):
    model = design(item("extrude", "Extrude1"), item("fillet", "Fillet1", refuse="no edges"),
                   item("fillet", "Fillet2", suppressed=True),
                   item("unsupported", "Loft1", fusion_type="LoftFeature", reason="no exact mapping"),
                   item("unsupported", "Set1", fusion_type="AssemblyConstraintSet", reason="no translation"))
    code, rows, _, out = check(part=model)
    assert code == 0
    assert counts(rows["part"]) == ("rebuilt", 1, 3, 0, 0)
    assert [row["step"] for row in rows["part"]["named_steps"]] == ["Fillet1", "Fillet2", "Loft1"]
    assert "named steps: " in out and "no edges" in out


def test_a_note_from_an_earlier_export_does_not_excuse_a_lost_step(check):
    model = design(built=[body(volume=900.0)], warnings=["fillet Fillet1: no edges; skipped"])
    code, rows, _, _ = check(part=model)
    assert code == 1 and counts(rows["part"]) == ("differs", 0, 0, 2, 0)


def test_steps_replaced_by_stored_geometry_are_named(check):
    note = "Part/{0}: {1} {0}: not exact; kept as stored geometry"
    model = design(item("base_step", "Part"), warnings=[
        note.format("Loft1", "LoftFeature"), note.format("Sketch1", "Sketch"),
        "Part: no feature of its own makes its bodies; kept as stored geometry"])
    code, rows, totals, _ = check(part=model)
    assert code == 0
    assert counts(rows["part"]) == ("rebuilt", 0, 1, 0, 0)
    assert totals["stored"] == 1


@pytest.mark.parametrize("first,outcome", [
    ([item("base_step", "Loft1 start")], "3 steps up to and including this one are kept as stored geometry"),
    ([], "1 step up to and including this one leaves no body and is left out"),
])
def test_steps_after_a_refused_one_are_counted_and_the_refused_one_is_named(check, first, outcome):
    model = design(*first, item("extrude", "Extrude2"), item("fillet", "Fillet1"), warnings=[
        f"Part/Loft1: LoftFeature Loft1: not exact; {outcome}, and the 2 steps after it stay editable"])
    code, rows, totals, _ = check(part=model)
    assert code == 0
    assert counts(rows["part"]) == ("rebuilt", 2, 1, 0, 0)
    assert rows["part"]["named_steps"] == [{"step": "Part/Loft1", "reason": "LoftFeature Loft1: not exact"}]
    assert totals["stored"] == len(first)


def test_an_assembly_with_one_bad_part(check):
    parts = {"c1": design(source={"document": "Lid"}), "c2": design(source={"document": "Base"}, built=[body(volume=900.0)])}
    model = design(bodies=[], assembly={"documents": parts, "occurrences": [], "refusals": []})
    model["timeline"] = []
    code, rows, totals, out = check(box=model)
    assert code == 1
    assert counts(rows["Lid (c1)"]) == ("rebuilt", 2, 0, 0, 0)
    assert counts(rows["Base (c2)"]) == ("differs", 0, 0, 2, 0)
    assert rows["box"]["status"] == "differs" and rows["box"]["steps"] == 0
    assert totals["designs"] == 1 and totals["parts"] == 2
    assert "Lid" not in out and "> Base (c2): 0 of 2 steps rebuilt" in out


@pytest.mark.parametrize("bodies", [[], [{**body(), "volume_mm3": None}]])
def test_no_numbers_is_never_a_pass(check, bodies):
    code, rows, _, out = check(part=design(bodies=bodies, built=[body()]))
    assert code == 1 and "Nothing was compared." in out
    assert counts(rows["part"]) == ("not compared", 0, 0, 0, 2)
    code, rows, totals, out = check(good=design())
    assert code == 0 and totals["not_compared"] == 2 and "not compared: " in out


def test_a_timeout_stops_solidcraft_too(check, tmp_path):
    pid = tmp_path / "pid"
    slow = design(item("extrude", "Extrude1", params={"pid": str(pid)}))
    started = time.monotonic()
    code, rows, _, out = check("--timeout", "3", slow=slow)
    assert time.monotonic() - started < 30
    assert code == 1 and counts(rows["slow"]) == ("timeout", 0, 0, 1, 0)
    assert "not done after 3 seconds" in out
    for _ in range(100):  # until the stopped program is gone
        try:
            os.kill(int(pid.read_text()), 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail("SolidCraft is still running")


def test_a_design_that_cannot_be_emitted_or_read_fails(check, tmp_path):
    (tmp_path / "models" / "broken.model.json").write_text("{", encoding="utf-8")
    code, rows, _, out = check(stopped=design(error="Export changed the design"), good=design())
    assert code == 1
    assert counts(rows["stopped"]) == ("not exported", 0, 0, 2, 0) and "Export changed the design" in out
    assert rows["broken"]["status"] == "not exported" and "cannot read the model" in out


def test_no_model_files_is_a_failure(check):
    code, rows, _, out = check()
    assert code == 1 and not rows and "Nothing was compared." in out


def test_the_kinds_that_shape_nothing_are_kinds_of_the_schema():
    schema = json.loads((ROOT / "model-schema" / "model.schema.json").read_text(encoding="utf-8"))
    kinds = set(schema["$defs"]["timelineItem"]["properties"]["kind"]["enum"])
    assert check_rebuild.NO_SHAPE | check_rebuild.STORED < kinds


def test_a_volume_that_only_fusion_states_wrongly_is_no_difference():
    volume = {"expected": 10000.0, "actual": 10005.0, "rel_error": 5e-4}
    report = {"tolerance": 1e-4, "problems": [], "bodies": [{"name": "Body1", "volume_mm3": volume}]}
    assert len(list(check_rebuild.differences(report))) == 1
    volume["imprecise"] = True
    assert list(check_rebuild.differences(report)) == []


def test_spatial_sketch_does_not_count_as_a_body_step():
    assert not check_rebuild.shapes(dict(kind="sketch_3d"))
    assert check_rebuild.shapes(dict(kind="sweep"))
