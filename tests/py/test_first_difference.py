"""Prefix diagnosis with small recorded states and two executable stand-ins."""
import json
import os
from pathlib import Path
import sys
import tempfile

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import first_difference as tool  # noqa: E402

pytestmark = pytest.mark.skipif(os.name == "nt", reason="executable script stand-ins")


PROGRAM = '''
import json, sys
from pathlib import Path
assert sys.argv[1] == "emit"
model = json.load(open(sys.argv[2]))
assert model["parameters"] == [{"name": "L", "expression": "10 mm"}]
assert "stored" not in model and "other" not in model
rows = model["timeline"]
ids = {row["id"] for row in rows}
for row in rows:
    if "sketch" in row: assert row["sketch"] in ids
n = max((int(row["id"].split("_")[0][1:]) for row in rows if row["kind"] != "sketch"), default=0)
if n >= 2 and model.get("split"):
    assert "t2_s1" in ids
json.dump({"commands": [{"command": "test.prefix", "params": {"n": n,
    "case": model.get("case", "same")}}]}, open(sys.argv[sys.argv.index("-o") + 1], "w"))
'''

CLI = '''
import json, os, sys, time
from pathlib import Path
cache = Path(os.environ["SOLIDCRAFT_IMPORT_CACHE_DIR"])
assert cache.is_dir() and not list(cache.iterdir())
(cache / "used").touch()
with open(os.environ["STARTS"], "a") as log: log.write(str(cache) + "\\n")
source = Path(sys.argv[2])
script = json.load(open(source))
command = script["commands"][0]
p = command["params"]
reference = command["command"] == "file.insert_step"
n, case = (0, "same") if reference else (p["n"], p["case"])
if sys.argv[1] == "run":
    if case == "timeout": time.sleep(30)
    if case == "killed": os.kill(os.getpid(), 9)
    if (case.startswith("refused") and n >= 5) or (case == "refused_first" and n >= 1): sys.exit("step 73: cannot make this cut")
    if case == "no_save": sys.exit(0)
    json.dump(script, open(sys.argv[sys.argv.index("--save") + 1], "w"))
elif sys.argv[1] == "eval":
    if case == "timeout_eval": time.sleep(30)
    if reference:
        body = json.load(open(p["path"]))
    else:
        body = {"name": "Body", "volume_mm3": 100+n, "area_mm2": 60+n, "faces": 6,
                "closed": True, "bbox": {"min": [0,0,0], "max": [10,5,n]}}
        if (case in ("different", "refused_different") and n >= 3) or (case == "recovery" and n == 3):
            body["volume_mm3"] += 10
        if case == "faces": body["faces"] = 8
        if case == "area": body["area_mm2"] += 1
        if case == "box": body["bbox"]["max"][0] += .01
        if case == "missing": body.pop("faces")
    data = {"bodies": [body] if reference or n else []}
    if case == "count": data["bodies"].append(dict(body))
    json.dump(data, open(sys.argv[sys.argv.index("--json-out") + 1], "w"))
else: assert False
'''


def numbers(n):
    return {"name": "Body", "volume_mm3": 100 + n, "area_mm2": 60 + n, "faces": 6,
            "bbox": {"min": [0, 0, 0], "max": [10, 5, n]}}


def small_record():
    """The same delta/pool/ref layout produced by the full recorder."""
    pool, states, steps = {}, [], {}
    for n in range(6):
        facts = {
            "design": {"objectType": "adsk::fusion::Design", "rootComponent": ["ref", "part"]},
            "part": {"objectType": "adsk::fusion::Component", "name": "Part",
                     "bRepBodies": ["list", [["ref", "body"]] if n else [], None]},
        }
        for i in range(1, 6):
            facts[f"item{i}"] = {"objectType": "adsk::fusion::TimelineObject", "name": f"Step{i}",
                                  "index": i - 1, "entity": ["ref", f"feature{i}"]}
            facts[f"feature{i}"] = {"objectType": "adsk::fusion::ExtrudeFeature", "parentComponent": ["ref", "part"]}
        if n:
            facts.update({
                "body": {"objectType": "adsk::fusion::BRepBody", "name": "Body", "revisionId": f"r{n}",
                         "physicalProperties": ["ref", "props"], "boundingBox": ["ref", "box"],
                         "faces": ["list", [["ref", f"f{i}"] for i in range(6)], None]},
                "props": {"volume": (100+n)/1000, "area": (60+n)/100},
                "box": {"minPoint": ["ref", "low"], "maxPoint": ["ref", "high"]},
                "low": {"x": 0, "y": 0, "z": 0}, "high": {"x": 1, "y": .5, "z": n/10},
            })
            steps[f"body|r{n}"] = {"shape": json.dumps(numbers(n))}
        objects = {}
        for key, value in facts.items():
            digest = json.dumps(value, sort_keys=True)
            pool[digest] = value
            objects[key] = digest
        previous = states[-1]["_all"] if states else {}
        states.append({"marker": n, "objects": {k: v for k, v in objects.items() if previous.get(k) != v},
                       "gone": list(previous.keys() - objects.keys()), "_all": objects})
    for state in states:
        del state["_all"]
    return {"format": 2, "pool": pool, "states": states, "steps": steps}


def model(case="same"):
    return {"schema": "dutchman-export.model/1", "source": {"document": "Part"}, "units": "mm",
            "parameters": [{"name": "L", "expression": "10 mm"}], "warnings": [], "bodies": [],
            "stored": {"kind": "base_step"}, "other": {"timeline": []}, "case": case,
            "timeline": [{"id": f"t{n}", "name": f"Step{n}", "kind": "extrude", "suppressed": False}
                         for n in range(1, 6)]}


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    scratch = tmp_path / "temporary"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    monkeypatch.setenv("TMPDIR", str(scratch))
    starts = tmp_path / "starts"
    monkeypatch.setenv("STARTS", str(starts))

    def program(name, code):
        path = tmp_path / name
        path.write_text(f"#!{sys.executable}\n" + code, encoding="utf-8")
        path.chmod(0o755)
        return str(path)

    exporter, cli = program("program", PROGRAM), program("cli", CLI)

    def check(case="same", *options, record=None, source=None):
        recorded, original, out = (tmp_path / name for name in ("record.json", "model.json", "out.json"))
        tool.write(recorded, small_record() if record is None else record)
        tool.write(original, model(case) if source is None else source)
        before = recorded.read_bytes(), original.read_bytes()
        code = tool.main([str(recorded), str(original), "--program", exporter, "--solidcraft-cli", cli,
                          "--out", str(out), *options])
        assert before == (recorded.read_bytes(), original.read_bytes())
        assert not list(scratch.iterdir())
        paths = starts.read_text().splitlines() if starts.exists() else []
        assert len(paths) == len(set(paths))  # no shared import caches
        return code, tool.load(out)["parts"], capsys.readouterr()

    return check


def test_all_states_same_end_first_and_no_need_to_build_every_step(run):
    code, rows, output = run()
    assert code == 0 and "root: same" in output.out
    row, = rows
    assert [s["step"] for s in row["samples"]] == [5]
    assert row["samples"][0]["expected"][0]["source"] == "record"
    assert not row["search"]["trusted"]
    assert "unchecked steps" in output.out


@pytest.mark.parametrize("case,refused,difference", [
    ("different", None, "t3"), ("refused", "t5", None), ("refused_different", "t5", "t3")])
def test_first_difference_and_refused_body_before(run, case, refused, difference):
    code, rows, output = run(case)
    row, = rows
    assert code == 1
    assert row["refused_at"] == refused and row["first_difference"] == difference
    checked = {s["step"]: s["status"] for s in row["samples"]}
    if difference:
        assert checked[2] == "same" and checked[3] == checked[4] == "different"
    if refused:
        assert f"refused at t5; the body before it: {'different since t3' if difference else 'same'}" in output.out


def test_sampled_recovery_warns_and_exhaustive_search_proves_first(run):
    code, rows, _ = run("recovery", "--steps", "1")
    row, = rows
    assert code == 1 and row["first_difference"] == "t3"
    assert row["search"]["observed_reversal"] and row["search"]["trusted"]
    assert "goes away again" in row["warnings"][0]
    assert len(row["samples"]) == 5


def test_sparse_sampling_admits_transient_difference_can_be_missed(run):
    code, rows, _ = run("recovery")
    assert code == 0 and not rows[0]["search"]["trusted"]
    code, rows, _ = run("recovery", "--steps", "3")
    assert code == 1 and rows[0]["first_difference"] == "t3"
    assert rows[0]["search"]["observed_reversal"]


@pytest.mark.parametrize("case", ["timeout", "killed"])
def test_killed_start_is_not_a_refused_or_differing_step(run, case):
    code, rows, output = run(case, "--timeout", "0.1")
    assert code == 3 and rows[0]["status"] == "not compared"
    assert "killed" in output.out


def test_missing_recorded_measurements_come_from_exact_revision_step(run):
    record = small_record()
    for facts in record["pool"].values():
        if facts.get("objectType") == "adsk::fusion::BRepBody":
            facts.pop("physicalProperties")
            facts.pop("boundingBox")
            facts.pop("faces")
    code, rows, _ = run(record=record)
    assert code == 0
    expected = rows[0]["samples"][0]["expected"][0]
    assert expected["source"] == "step" and expected["volume_mm3"] == 105


def test_partial_record_uses_record_and_step_and_missing_step_is_unknown(run):
    record = small_record()
    for facts in record["pool"].values():
        if facts.get("objectType") == "adsk::fusion::BRepBody":
            facts["faces"] = ["error", "unreadable"]
    code, rows, _ = run(record=record)
    expected = rows[0]["samples"][0]["expected"][0]
    assert code == 0 and expected["source"] == "mixed"
    assert expected["sources"]["faces"] == "step"
    assert expected["sources"]["volume_mm3"] == "record"
    record["steps"].clear()
    code, rows, _ = run(record=record)
    assert code == 3 and rows[0]["status"] == "not compared"


@pytest.mark.parametrize("case", ["faces", "area", "box", "count", "missing"])
def test_comparison_rules(run, case):
    code, rows, output = run(case)
    assert code == (0 if case == "faces" else 3 if case == "missing" else 1)
    if case == "faces":
        assert "same shape, faces split differently" in output.out


def test_split_rows_dependencies_and_alternatives_stay_with_original_step(run):
    source = model("different")
    source["split"] = True
    source["timeline"][1]["_more_steps"] = [
        {"id": "t2_s1", "name": "Step2_more", "kind": "extrude", "suppressed": False}]
    source["timeline"][0]["other_ways"] = [{"steps": [{"sketch": "t9"}]}]
    source["timeline"].append({"id": "t9", "kind": "sketch", "name": "Sketch", "suppressed": True})
    rows, steps = tool.groups(source)
    cut = tool.prefix(source, rows, steps[1])
    assert [row["id"] for row in cut["timeline"]] == ["t1", "t2", "t2_s1", "t9"]
    assert cut["timeline"][0]["other_ways"] == source["timeline"][0]["other_ways"]
    code, rows, _ = run(source=source)
    assert code == 1 and rows[0]["first_difference"] == "t3"


def test_assembly_filtered_timeline_uses_global_item_index(run):
    record = small_record()
    # Local t1 is global index 0; local t2 is global index 2, not marker 2.
    source = model()
    source["timeline"] = [source["timeline"][0], source["timeline"][2]]
    source["timeline"][1]["id"] = "t2"
    whole = {"assembly": {"documents": {"c1": source}}}
    code, rows, _ = run(source=whole, record=record)
    # The stand-in returns local step 2's numbers, and the reference uses marker 3.
    assert code == 1
    assert rows[0]["samples"][-1]["marker"] == 3


def test_part_selection_and_duplicate_component_names_are_not_guessed(run):
    whole = {"assembly": {"documents": {"c1": model(), "c2": model("different")}}}
    code, rows, _ = run("same", "--part", "c1", source=whole)
    assert code == 0 and len(rows) == 1 and rows[0]["part"] == "c1"
    with pytest.raises(SystemExit) as exc:
        run("same", "--part", "Part", source=whole)
    assert exc.value.code == 2


def test_missing_or_ambiguous_marker_is_not_compared(run):
    record = small_record()
    for facts in record["pool"].values():
        if facts.get("name") == "Step5":
            facts["name"] = "Other"
    code, rows, _ = run(record=record)
    assert code == 3 and "marker" in rows[0]["reason"]


def test_record_absent_body_cannot_fall_back_to_a_later_state():
    record = tool.Record(small_record())
    with pytest.raises(tool.CannotCompare):
        record.facts("body", 0)
    assert record.refs("part", "bRepBodies", 0) == []


def test_body_matching_handles_swapped_names_and_face_splits():
    a, b = numbers(2), numbers(2)
    b["faces"] = 8
    assert tool.compare([a, b], [b, a]) == "same"
    assert tool.compare([a, a], [b, b]) == "faces split differently"
    b["area_mm2"] += .0009
    b["bbox"]["max"][0] += .0009
    assert tool.compare([a], [b]) == "faces split differently"
    b["volume_mm3"] += .002
    assert tool.compare([a], [b]) == "different"


@pytest.mark.parametrize("flag,value", [("--steps", "0"), ("--jobs", "-1"), ("--timeout", "nan")])
def test_bad_calls_exit_two(run, flag, value):
    with pytest.raises(SystemExit) as exc:
        run("same", flag, value)
    assert exc.value.code == 2


def test_full_recorder_standin_plays_with_strict_measurements():
    # Reuse the existing small recorder design rather than a private fixture.
    from test_full_record import box
    from extract import full_record
    design = box()
    body = design.allComponents[0].bRepBodies[0]
    from fakes import NS, pt
    body.boundingBox = NS(minPoint=pt(0, 0, 0), maxPoint=pt(4, 3, 2))
    for item in design.timeline._items:
        item.objectType = "adsk::fusion::TimelineObject"
    data = full_record.record_design(design, "0")
    recorded = tool.Record(data)
    component = recorded.component({}, False)
    marker = recorded.marker({"name": "Extrude1"}, component)
    key, = recorded.refs(component, "bRepBodies", marker)
    values = recorded.measurements(key, marker)
    assert values["volume_mm3"] == 24000 and values["area_mm2"] == 5200
    assert values["bbox"]["max"] == [40, 30, 20]
    packed = full_record.packed(data)
    assert tool.Record(packed).measurements(key, marker) == values



def test_first_step_refusal_measures_the_recorded_baseline(run):
    code, rows, output = run("refused_first")
    row, = rows
    assert code == 1 and row["refused_at"] == "t1" and row["body_before"] == "same"
    assert "refused at t1; the body before it: same" in output.out
    assert row["samples"][0]["step"] == 0
    assert row["samples"][0]["expected"] == row["samples"][0]["actual"] == []


def test_eval_timeout_is_not_compared(run):
    code, rows, _ = run("timeout_eval", "--timeout", "0.2")
    assert code == 3 and rows[0]["samples"][0]["status"] == "not compared"
    assert "timed out" in rows[0]["reason"]


def test_noncontiguous_split_rows_cannot_pull_later_body_steps_into_prefix(run):
    source = model()
    source["timeline"].append({"id": "t2_s1", "name": "More", "kind": "extrude"})
    code, rows, _ = run(source=source)
    assert code == 3 and "not contiguous" in rows[0]["reason"]


def test_missing_marker_and_wrong_revision_never_use_a_nearby_state(run):
    record = small_record()
    record["states"] = [state for state in record["states"] if state["marker"] != 5]
    code, rows, _ = run(record=record)
    assert code == 3 and "not recorded" in rows[0]["reason"]
    record = small_record()
    for facts in record["pool"].values():
        if facts.get("objectType") == "adsk::fusion::BRepBody":
            facts.pop("faces")
    record["steps"].pop("body|r5")
    code, rows, _ = run(record=record)
    assert code == 3 and "no measurements" in rows[0]["reason"]


def test_formats_one_three_and_compressed_input(run, tmp_path):
    from extract import full_record
    data = small_record()
    code, _, _ = run(record=full_record.packed(data))
    assert code == 0
    whole = {**data, "format": 1, "states": []}
    current = {}
    for state in data["states"]:
        for key in state["gone"]:
            current.pop(key)
        current.update(state["objects"])
        whole["states"].append({"marker": state["marker"], "objects": dict(current)})
    code, _, _ = run(record=whole)
    assert code == 0
    import gzip
    path = tmp_path / "record.json.gz"
    with gzip.open(path, "wt") as file:
        json.dump(data, file)
    assert tool.load(path) == data


def test_later_shape_dependency_is_not_silently_built():
    source = model()
    source["timeline"][0]["features"] = ["t5"]
    rows, steps = tool.groups(source)
    with pytest.raises(tool.CannotCompare, match="later body step"):
        tool.prefix(source, rows, steps[0])


def test_direct_recorded_measurements_are_used_when_properties_are_missing(run):
    record = small_record()
    for facts in record["pool"].values():
        if facts.get("objectType") == "adsk::fusion::BRepBody":
            revision = int(facts["revisionId"][1:])
            facts.pop("physicalProperties")
            facts["volume"] = (100 + revision)/1000
            facts["area"] = (60 + revision)/100
    code, rows, _ = run(record=record)
    assert code == 0 and rows[0]["samples"][0]["expected"][0]["source"] == "record"



def test_success_without_a_saved_design_is_not_compared(run):
    code, rows, _ = run("no_save")
    assert code == 3 and rows[0]["reason"] == "builder saved no design"


def test_unusable_record_returns_three_and_a_json_report(run):
    code, rows, output = run(record={"format": 2, "pool": {}, "states": [{"marker": 0, "objects": {}, "gone": []}]})
    assert code == 3 and rows == [] and "not compared" in output.err


def test_a_pool_in_a_file_of_its_own_gives_the_same(run, tmp_path):
    path = tmp_path / "pool.tsv"
    record = small_record()
    other = {"objectType": "adsk::fusion::Sketch", "parentComponent": ["ref", "c"], "profiles": ["list", [], None]}
    path.write_text("".join(f"{name}\t{json.dumps(facts)}\n"
                            for name, facts in {**record.pop("pool"), "h_other": other}.items()), encoding="utf-8")
    # What the tool doesn't measure takes no memory.
    assert set(tool.with_pool(record, path)["pool"]["h_other"]) == {"objectType", "parentComponent"}
    code, parts, _ = run("same", "--pool", str(path), record=record)
    assert code == 0 and parts[0]["status"] == "same"
