#!/usr/bin/env python3
"""Find the first recorded timeline state that an editable part fails to rebuild.

    python3 tools/first_difference.py RECORD MODEL [--pool POOL] --program P --solidcraft-cli C

The record layout is documented in addin/extract/full_record.py. Formats 1--3
(including .json.gz) are read through play_record.Player. Only facts active at
an exact recorded marker are used here: Player.read's fallback to facts from
another marker would silently measure the wrong body revision.

_extract_timeline in addin/extract/model.py numbers non-group items t1, t2, ...
while ComponentTimeline in assembly.py can filter the design's timeline. Thus
neither the row offset nor the digits in t12 are a global marker position. A
recorded TimelineObject has the item's global index; immediately after it is
marker index + 1 (also Player._do_rollTo). We match the original row name to
that object, using its entity's owning component to disambiguate. An ambiguous
or missing match is not compared. Linked designs without their own marker
states cannot be compared. Generated rows such as t12_s1 and t12_offset2,
_more_steps, and other_ways belong to the original t12, not to new markers.
A prefix retains model data and transitive row dependencies, including sketches
and each row's alternatives; final stored-shape/whole-timeline alternatives
are removed so they cannot replace the prefix being diagnosed.

Recorded physicalProperties use cm3/cm2 and boundingBox uses cm; all results
are in mm. Missing measurements are filled from that body's recorded STEP at
its exact revision, imported by file.insert_step and measured by eval. JSON
includes the source of each measurement and all sampled body states.

Halving assumes a difference persists. End-first sampling cannot rule out a
wrong shape that becomes right again. We check both neighbors of a boundary
and flag observed reversals; --steps N also samples every Nth editable step.
Only --steps 1 proves the earliest difference among all recorded states.
No Fusion installation or third-party Python packages are needed.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import copy
import gzip
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from play_record import Player  # noqa: E402


class CannotCompare(Exception):
    """A reading or a build did not produce usable measurements."""


class Refused(Exception):
    """A prefix was emitted but could not be built."""


FIELDS = ("volume_mm3", "area_mm2", "faces", "bbox")
STORED = {"base_step", "base_mesh", "base_wire", "empty_base"}
MEASURED = {"Design", "Component", "TimelineObject", "BRepBody", "PhysicalProperties", "BoundingBox3D", "Point3D"}
GROUP = re.compile(r"^(t\d+)(?:_|$)")


def load(path):
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as source:
        return json.load(source)


def with_pool(record, path):
    """The record with what this tool reads of its pool file. A whole pool can take 10 GB of memory."""
    pool = {}
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as source:
        for line in source:
            name, _, text = line.rstrip("\n").partition("\t")
            facts = json.loads(text)
            kind = str(facts.get("objectType", "")).rsplit("::", 1)[-1]
            # Every feature says which component it stands in, so all others keep only that.
            pool[name] = facts if kind in MEASURED else {
                key: facts[key] for key in ("objectType", "parentComponent", "component") if key in facts}
    return {**record, "pool": pool}


def write(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def one_line(value):
    return " ".join(str(value).split())


class Record:
    def __init__(self, data):
        self.player = Player(data)
        self.markers = {state["marker"] for state in self.player.record["states"]}
        self.end = max(self.markers)

    def facts(self, key, marker):
        rows = self.player.places.get(key, ())
        found = next((row for row in reversed(rows) if row[0] <= marker <= row[1]), None)
        if found is None:
            raise CannotCompare("object absent at marker")
        return self.player.pool[found[2]]

    def value(self, key, name, marker):
        value = self.facts(key, marker).get(name, ["error"])
        if isinstance(value, list) and value and value[0] == "error":
            raise CannotCompare(f"record lacks {name}")
        return value

    def ref(self, key, name, marker):
        value = self.value(key, name, marker)
        if not isinstance(value, list) or len(value) != 2 or value[0] != "ref":
            raise CannotCompare(f"record lacks {name}")
        return value[1]

    def refs(self, key, name, marker):
        value = self.value(key, name, marker)
        if not isinstance(value, list) or value[0] != "list" or any(v[0] != "ref" for v in value[1]):
            raise CannotCompare(f"record lacks {name}")
        return [v[1] for v in value[1]]

    def kind(self, key):
        return str(self.player.pool[self.player.places[key][-1][2]].get("objectType", "")).rsplit("::", 1)[-1]

    def component(self, part, assembly):
        if not assembly:
            return self.ref(self.player.design._key, "rootComponent", self.end)
        name = part.get("source", {}).get("document")
        keys = []
        for key in self.player.places:
            if self.kind(key) != "Component":
                continue
            try:
                if self.facts(key, self.end).get("name") == name:
                    keys.append(key)
            except CannotCompare:
                pass  # A component removed before the end is not a candidate.
        if len(keys) != 1:
            raise CannotCompare("recorded part is missing or ambiguous")
        if part.get("source", {}).get("design"):
            raise CannotCompare("linked marker states are not proven")
        return keys[0]

    def marker(self, step, component):
        candidates, owned = set(), set()
        for key in self.player.places:
            if self.kind(key) != "TimelineObject":
                continue
            # Timeline objects may only have been visited near their own step.
            facts = self.player.pool[self.player.places[key][-1][2]]
            if facts.get("name") != step["name"] or facts.get("isGroup", False):
                continue
            index = facts.get("index")
            if not isinstance(index, int) or isinstance(index, bool):
                continue
            candidates.add(index + 1)
            try:
                entity = self.ref(key, "entity", self.player.places[key][-1][0])
                at = self.player.places[entity][-1][0]
                for prop in ("parentComponent", "component"):
                    try:
                        if self.ref(entity, prop, at) == component:
                            owned.add(index + 1)
                    except CannotCompare:
                        pass
            except (CannotCompare, KeyError):
                pass
        choices = owned or candidates
        if len(choices) != 1:
            raise CannotCompare("timeline marker is missing or ambiguous")
        marker = choices.pop()
        if marker not in self.markers:
            raise CannotCompare("marker state was not recorded")
        return marker

    def measurements(self, body, marker):
        facts = self.facts(body, marker)
        result = {"name": facts.get("name", body)}
        for field, prop, scale in (("volume_mm3", "volume", 1000), ("area_mm2", "area", 100)):
            try:
                props = self.ref(body, "physicalProperties", marker)
                result[field] = float(self.value(props, prop, marker)) * scale
            except (CannotCompare, ValueError, TypeError):
                # Some records have the body's direct measurement but lack its
                # PhysicalProperties object. Both are already recorded facts.
                try:
                    result[field] = float(self.value(body, prop, marker)) * scale
                except (CannotCompare, ValueError, TypeError):
                    pass
        try:
            result["faces"] = len(self.refs(body, "faces", marker))
        except CannotCompare:
            pass
        try:
            box = self.ref(body, "boundingBox", marker)
            result["bbox"] = {}
            for dest, source in (("min", "minPoint"), ("max", "maxPoint")):
                point = self.ref(box, source, marker)
                result["bbox"][dest] = [float(self.value(point, axis, marker)) * 10 for axis in "xyz"]
        except (CannotCompare, ValueError, TypeError):
            result.pop("bbox", None)
        return result


def groups(model):
    rows = []
    for row in model["timeline"]:
        row = copy.deepcopy(row)
        more = row.pop("_more_steps", [])
        rows.extend([row, *more])
    steps, seen, last = [], set(), None
    for index, row in enumerate(rows):
        if row.get("suppressed") or row.get("kind") in STORED:
            continue
        match = GROUP.match(row["id"])
        if not match:
            raise CannotCompare("editable row has no recorded timeline id")
        root = match[1]
        if root in seen and root != last:
            raise CannotCompare("split timeline rows are not contiguous")
        last = root
        if root not in seen:
            seen.add(root)
            steps.append({"id": root, "name": row["name"], "row": index})
    for step in steps:
        step["last_row"] = max(i for i, row in enumerate(rows) if GROUP.match(row["id"])
                               and GROUP.match(row["id"])[1] == step["id"])
    return rows, steps


def prefix(model, rows, step):
    """Retain dependencies by ID, including IDs inside alternate ways to emit a row."""
    selected = set(range(step["last_row"] + 1))
    by_id = {row["id"]: i for i, row in enumerate(rows)}

    def references(value):
        if isinstance(value, str):
            if value in by_id:
                yield by_id[value]
        elif isinstance(value, list):
            for each in value:
                yield from references(each)
        elif isinstance(value, dict):
            for key, each in value.items():
                if key not in ("id", "name", "reason", "step_text"):
                    yield from references(each)

    pending = list(selected)
    while pending:
        for index in references(rows[pending.pop()]):
            if index not in selected:
                if rows[index]["kind"] not in ("sketch", "construction_plane", *STORED):
                    raise CannotCompare("prefix needs a later body step")
                selected.add(index)
                pending.append(index)
    cut = copy.deepcopy(model)
    for field in ("stored", "other", "trial", "assembly"):
        cut.pop(field, None)
    cut["timeline"] = [copy.deepcopy(row) for i, row in enumerate(rows) if i in selected]
    return cut


def valid(body):
    try:
        for field in ("volume_mm3", "area_mm2"):
            value = body[field]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                return False
        if not isinstance(body["faces"], int) or isinstance(body["faces"], bool) or body["faces"] < 0:
            return False
        for axis in ("min", "max"):
            if len(body["bbox"][axis]) != 3 or any(isinstance(v, bool) or not isinstance(v, (int, float))
                                                  or not math.isfinite(v) for v in body["bbox"][axis]):
                return False
        return all(a <= b for a, b in zip(body["bbox"]["min"], body["bbox"]["max"]))
    except (KeyError, TypeError):
        return False


def same_shape(a, b):
    for key in ("volume_mm3", "area_mm2"):
        if abs(a[key] - b[key]) > max(0.001, abs(a[key]) * 1e-5):
            return False
    return all(abs(x - y) <= 0.001 for side in ("min", "max") for x, y in zip(a["bbox"][side], b["bbox"][side]))


def compare(expected, actual):
    if any(not valid(body) for body in [*expected, *actual]):
        raise CannotCompare("body measurements are missing or invalid")
    if len(expected) != len(actual):
        return "different"
    # Names/order can change during a build. Find a bijection, preferring equal
    # face counts. A greedy match can fail for nearly identical loose bodies.
    edges = [sorted((j for j, b in enumerate(actual) if same_shape(a, b)),
                    key=lambda j: a["faces"] != actual[j]["faces"]) for a in expected]

    def matching(exact_faces):
        owner = {}

        def visit(i, seen):
            for j in edges[i]:
                if j in seen or (exact_faces and expected[i]["faces"] != actual[j]["faces"]):
                    continue
                seen.add(j)
                if j not in owner or visit(owner[j], seen):
                    owner[j] = i
                    return True
            return False

        return all(visit(i, set()) for i in range(len(expected)))

    if matching(True):
        return "same"
    return "faces split differently" if matching(False) else "different"


class Runner:
    def __init__(self, program, cli, timeout, folder):
        self.program, self.cli, self.timeout, self.folder = program, cli, timeout, folder

    def start(self, args, solidcraft=False):
        # Every CLI start, including eval, has a new empty cache. Temporary cwd
        # also contains importer sidecars, crash dumps, and emitted STEP files.
        with tempfile.TemporaryDirectory(dir=self.folder, prefix="start-") as work:
            env = dict(os.environ)
            cache = Path(work) / "cache"
            cache.mkdir()
            env["SOLIDCRAFT_IMPORT_CACHE_DIR"] = str(cache)
            process = subprocess.Popen([str(arg) for arg in args], cwd=self.folder, env=env,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, encoding="utf-8", errors="replace", start_new_session=os.name != "nt")
            try:
                out, err = process.communicate(timeout=self.timeout)
            except BaseException as exc:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
                else:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.communicate()
                if isinstance(exc, subprocess.TimeoutExpired):
                    raise CannotCompare("start timed out and was killed") from None
                raise
            if process.returncode < 0 or process.returncode >= 128:
                raise CannotCompare(f"start was killed (exit {process.returncode})")
            if process.returncode:
                reason = one_line(err or out) or f"exit {process.returncode}"
                raise (Refused if solidcraft else CannotCompare)(reason)

    def build(self, script):
        design, result = script.with_suffix(".sc"), script.with_suffix(".eval.json")
        design.unlink(missing_ok=True)
        result.unlink(missing_ok=True)
        if not script.is_file():
            raise CannotCompare("emitter wrote no script")
        self.start([self.cli, "run", script, "--quiet", "--save", design], solidcraft=True)
        if not design.is_file():
            raise CannotCompare("builder saved no design")
        self.start([self.cli, "eval", design, "--json-out", result, "--quiet", "--allow-errors"])
        data = load(result)
        if data.get("errors"):
            raise CannotCompare("evaluation has errors")
        bodies = data["bodies"] + data.get("surface_bodies", [])
        if any(not valid(body) for body in bodies):
            raise CannotCompare("body measurements are missing or invalid")
        return bodies

    def expected(self, record, component, marker):
        bodies = []
        for key in record.refs(component, "bRepBodies", marker):
            body = record.measurements(key, marker)
            sources = {field: "record" for field in FIELDS if field in body}
            if not valid(body):
                revision = record.value(key, "revisionId", marker)
                step = record.player.record.get("steps", {}).get(f"{key}|{revision}", {})
                if not step.get("shape"):
                    raise CannotCompare("body has no measurements or recorded STEP")
                path = self.folder / "reference.step"
                path.write_text(step["shape"], encoding="utf-8")
                script = self.folder / "reference.json"
                write(script, {"commands": [{"command": "file.insert_step", "params": {
                    "path": str(path), "name": "reference", "link": False, "names": "solid", "up": "z"}}]})
                try:
                    built = self.build(script)
                except Refused as exc:
                    raise CannotCompare(f"recorded STEP was refused: {exc}") from None
                if len(built) != 1:
                    raise CannotCompare("recorded STEP did not give one body")
                for field in FIELDS:
                    if field not in body:
                        body[field] = built[0][field]
                        sources[field] = "step"
            if not valid(body):
                raise CannotCompare("recorded measurements are invalid")
            body["sources"] = sources
            body["source"] = next(iter(set(sources.values()))) if len(set(sources.values())) == 1 else "mixed"
            bodies.append(body)
        return bodies


def diagnose(record, model, part, assembly, args, folder):
    result = {"part": part, "status": "not compared", "samples": [], "first_difference": None,
              "refused_at": None, "warnings": []}
    samples = {}
    try:
        rows, steps = groups(model)
        if not steps:
            result.update(status="no editable steps")
            return result
        component = record.component(model, assembly)
        runner = Runner(args.program, args.solidcraft_cli, args.timeout, folder)

        def sample(n):
            if n in samples:
                return samples[n]
            step = steps[n - 1] if n else {**steps[0], "last_row": steps[0]["row"] - 1}
            row = {"step": n, "id": step["id"] if n else None, "name": step["name"]}
            samples[n] = row
            script = folder / f"prefix-{n}.json"
            source = folder / f"prefix-{n}.model.json"
            write(source, prefix(model, rows, step))
            try:
                runner.start([args.program, "emit", source, "-o", script])
                row["actual"] = runner.build(script)
            except Refused as exc:
                row.update(status="refused", reason=str(exc))
                return row
            marker = record.marker(step, component) - (0 if n else 1)
            if marker not in record.markers:
                raise CannotCompare("marker state was not recorded")
            row["marker"] = marker
            row["expected"] = runner.expected(record, component, marker)
            row["status"] = compare(row["expected"], row["actual"])
            return row

        def refused(n):
            return sample(n)["status"] == "refused"

        end = len(steps)
        sample(end)  # End first, even with --steps.
        limit = end
        if refused(end):
            low, high = 1, end
            while low < high:
                middle = (low + high) // 2
                if refused(middle):
                    high = middle
                else:
                    low = middle + 1
            result["refused_at"] = steps[low - 1]["id"]
            boundary = low
            limit = low - 1
            for n in (boundary - 1, boundary + 1):
                if 1 <= n <= end:
                    sample(n)
        # Sampling past a refusal is intentional: it can expose a later recovery.
        if args.steps:
            for n in range(args.steps, end + 1, args.steps):
                sample(n)
        if limit:
            sample(limit)
            # Each observed differing interval is searched; this also catches a
            # sampled transient difference when the very end agrees.
            different = [n for n, row in samples.items() if n <= limit and row["status"] == "different"]
            if different:
                low, high = 1, min(different)
                while low < high:
                    middle = (low + high) // 2
                    if sample(middle)["status"] == "different":
                        high = middle
                    else:
                        low = middle + 1
                for n in (low - 1, low + 1):
                    if 1 <= n <= limit:
                        sample(n)
                result["first_difference"] = steps[low - 1]["id"]
        # Check neighbors of the earliest observed problem as well as those of
        # the halved boundary. Sparse sampling can reveal an earlier interval.
        problems = [n for n, row in samples.items() if row["status"] in ("different", "refused")]
        while problems:
            first = min(problems)
            for n in (first - 1, first + 1):
                if 1 <= n <= end:
                    sample(n)
            problems = [n for n, row in samples.items() if row["status"] in ("different", "refused")]
            if min(problems) == first:
                break
        ordered = sorted(samples)
        bad = False
        reversal = False
        for n in ordered:
            status = samples[n]["status"]
            if bad and status in ("same", "faces split differently"):
                reversal = True
            bad = bad or status in ("different", "refused")
        if reversal:
            result["warnings"].append("a difference goes away again; halving cannot prove the first difference")
        exhaustive = len(samples) == end
        result["search"] = {"all_steps_checked": exhaustive, "observed_reversal": reversal,
                            "trusted": exhaustive and not any(refused(n) for n in ordered)}
        if not exhaustive:
            result["warnings"].append("unchecked steps may differ and recover; use --steps 1 to check every step")
        # A denser sample may reveal an earlier boundary than halving.
        differences = [n for n in ordered if samples[n]["status"] == "different"]
        refusals = [n for n in ordered if samples[n]["status"] == "refused"]
        if differences:
            result["first_difference"] = steps[min(differences) - 1]["id"]
        if refusals:
            first = min(refusals)
            result["refused_at"] = steps[first - 1]["id"]
            previous = sample(first - 1)
            if previous["status"] == "refused":
                raise CannotCompare("body before refused step could not be built")
            result["body_before"] = previous["status"]
            if first == 1 and previous["status"] == "different":
                result["body_before"] = "different before first editable step"
        result["status"] = "refused" if refusals else "different" if differences else "same"
        if any(row["status"] == "faces split differently" for row in samples.values()):
            result["face_splits"] = True
    except (CannotCompare, OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError) as exc:
        result.update(status="not compared", reason=one_line(exc))
        for row in samples.values():
            if "status" not in row:
                row.update(status="not compared", reason=one_line(exc))
    finally:
        result["samples"] = [samples[n] for n in sorted(samples)]
    return result


def summary(row):
    text = row["status"]
    if text == "refused":
        before = row["body_before"]
        if before == "different":
            before = f"different since {row['first_difference']}"
        elif before == "faces split differently":
            before = "same shape, faces split differently"
        text = f"refused at {row['refused_at']}; the body before it: {before}"
    elif text == "different":
        text = f"different since {row['first_difference']}"
    elif text == "same" and row.get("face_splits"):
        text = "same shape, faces split differently"
    if row.get("reason"):
        text += ": " + row["reason"]
    if row["warnings"]:
        text += "; " + "; ".join(row["warnings"])
    return f"{row['part']}: {one_line(text)}"


def positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def count(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("record", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("--program", required=True)
    parser.add_argument("--solidcraft-cli", required=True)
    parser.add_argument("--part")
    parser.add_argument("--pool", type=Path)
    parser.add_argument("--steps", type=count)
    parser.add_argument("--jobs", type=count, default=2)
    parser.add_argument("--timeout", type=positive, default=120)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    for field in ("program", "solidcraft_cli"):
        name = getattr(args, field)
        found = shutil.which(name)
        if found is None:
            parser.error(f"program not found: {name}")
        setattr(args, field, str(Path(found).resolve()))
    if args.out and args.out.resolve() in [path.resolve() for path in (args.model, args.record, args.pool) if path]:
        parser.error("output would overwrite input")
    try:
        data = load(args.record)
        record, model = Record(with_pool(data, args.pool) if args.pool else data), load(args.model)
        del data
        assembly = "assembly" in model
        documents = model["assembly"]["documents"] if assembly else {"root": model}
        parts = [(key, part) for key, part in documents.items() if args.part is None
                 or args.part in (key, part.get("source", {}).get("document"))]
        if not parts or (args.part and len(parts) != 1):
            parser.error("part is missing or ambiguous")
        with tempfile.TemporaryDirectory(prefix="first-difference-") as work:
            def check(pair):
                key, part = pair
                with tempfile.TemporaryDirectory(dir=work) as directory:
                    return diagnose(record, part, key, assembly, args, Path(directory))

            with ThreadPoolExecutor(max_workers=args.jobs) as pool:
                results = list(pool.map(check, parts))
        for row in results:
            print(summary(row))
        if args.out:
            write(args.out, {"parts": results})
        if any(row["status"] == "not compared" for row in results):
            return 3
        return 1 if any(row["status"] in ("different", "refused") for row in results) else 0
    except (CannotCompare, OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, StopIteration) as exc:
        reason = one_line(exc) or type(exc).__name__
        print(f"not compared: {reason}", file=sys.stderr)
        if args.out:
            try:
                write(args.out, {"parts": [], "status": "not compared", "reason": reason})
            except OSError as error:
                print(f"could not write report: {one_line(error)}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
