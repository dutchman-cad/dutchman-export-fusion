#!/usr/bin/env python3
"""Rebuild exported designs in SolidCraft, and count the timeline steps that came through.

Each design, and each part of an assembly, is emitted and then compared with Fusion's own volume,
area, and center of mass. A step that shapes a body is one of these:

  rebuilt       SolidCraft built it (in a design that matches Fusion, or before the build stopped)
  named         the exporter left it out and said why
  lost          neither
  not compared  SolidCraft built it, but the model has no numbers to compare with

Exits with 1 when a step is lost, a design fails, or nothing was compared.
"""
import argparse
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

# Everything else shapes a body, so a kind added later is counted until someone lists it here.
NO_SHAPE = {"sketch", "sketch_3d", "construction_plane", "empty_base", "base_wire"}
# Finished shape kept in place of steps. It is compared, but it is not a rebuilt step.
STORED = {"base_step", "base_mesh"}
# The source types of refused rows that shape nothing.
NO_SHAPE_TYPES = {"Sketch", "ConstructionPlane", "ConstructionAxis", "ConstructionPoint", "Joint", "AsBuiltJoint",
                  "JointOrigin", "Snapshot", "Occurrence", "AssemblyConstraintSet"}
# The exporter replaces the history of a part with a refused step by the finished shape. Only this
# warning, "component/step: type ...: reason; kept as stored geometry", still names the step.
KEPT = re.compile(r"(?P<step>[^:]*/.*?): (?P<reason>(?P<type>\w+).*); kept as stored geometry", re.S)
# A part that goes on from the shape its last refused step leaves says so instead, with the same start.
CUT = re.compile(r"(?P<step>[^:]*/.*?): (?P<reason>(?P<type>\w+).*); \d+ steps? up to and including this one .*", re.S)
STEP = re.compile(r"\bstep\s+#?(\d+)\b", re.I)
EVAL_FAILED = "solidcraft-cli eval failed: "
FAILED = ("differs", "stopped", "not exported", "not checked", "timeout")


class TimedOut(Exception):
    """The time limit of a design passed."""


def kill_tree(process):
    """Stop a program and what it started: the exporter runs SolidCraft, which would go on alone."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def run(command, deadline, cwd=None):
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimedOut
    process = subprocess.Popen([str(part) for part in command], cwd=cwd, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
                               errors="replace", start_new_session=os.name != "nt")
    try:
        out, err = process.communicate(timeout=left)
    except BaseException as stop:
        kill_tree(process)
        process.communicate()
        if isinstance(stop, subprocess.TimeoutExpired):
            raise TimedOut from None
        raise
    return subprocess.CompletedProcess(command, process.returncode, out, err)


def one_line(text):
    return " ".join(str(text).split())


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


class Checker:
    def __init__(self, exporter, solidcraft, limit):
        self.exporter, self.solidcraft, self.limit = exporter, solidcraft, limit
        self._first_step = None
        self._lock = threading.Lock()

    def first_step(self, folder):
        """The number SolidCraft gives a script's first command, or -1 when it can't be told.

        Measured with a script whose third command must fail, not assumed."""
        with self._lock:
            if self._first_step is None:
                self._first_step = -1
                script = folder / "numbering.solidcraft.json"
                write_json(script, {"commands": [
                    {"command": "parameters.add", "params": {"name": name, "expression": expression}}
                    for name, expression in (("A", "1 mm"), ("B", "2 mm"), ("C", "NoSuchParameter * 2"))]})
                try:
                    done = run([self.solidcraft, "eval", script.name], time.monotonic() + self.limit, folder)
                except TimedOut:
                    return self._first_step
                numbers = {int(number) for number in STEP.findall(done.stderr)}
                if done.returncode and len(numbers) == 1 and numbers <= {2, 3}:
                    self._first_step = numbers.pop() - 2
            return self._first_step

    def emit(self, model, folder, name, deadline):
        """Emit a copy of the model, because `emit` writes its notes into the file it reads."""
        source, script = folder / f"{name}.model.json", folder / f"{name}.solidcraft.json"
        write_json(source, model)
        done = run([self.exporter, "emit", source, "-o", script], deadline)
        if done.returncode:
            return source, script, None, done
        return source, script, json.loads(script.read_text(encoding="utf-8"))["commands"], done

    def steps_before(self, model, commands, stop, folder, deadline):
        """How many timeline rows were complete before command `stop` failed, or None if unproven.

        Rows are emitted in order, so a model cut after row n emits exactly the commands of its
        first n rows. Hiding comes last and belongs to no row."""
        ids = [command["command"] for command in commands]

        def length(rows):
            cut = self.emit({**model, "timeline": model["timeline"][:rows]}, folder, "cut", deadline)[2]
            if cut is None:
                return None
            part = [command["command"] for command in cut if command["command"] != "browser.visibility"]
            return len(part) if part == ids[:len(part)] else None

        low, high = 0, len(model["timeline"])
        while low < high:
            middle = (low + high + 1) // 2
            count = length(middle)
            if count is None:
                return None
            low, high = (middle, high) if count <= stop else (low, middle - 1)
        return low

    def check(self, job):
        design, part, model = job
        row = {"design": design, "part": part, "status": "not exported", "steps": 0, "rebuilt": 0, "named": 0,
               "lost": 0, "not_compared": 0, "stored": 0, "reason": "", "named_steps": []}
        started = time.monotonic()
        if isinstance(model, str):  # why the file could not be read
            return {**row, "reason": model, "seconds": 0.0}
        with tempfile.TemporaryDirectory(prefix="check-rebuild-") as folder:
            try:
                self._check(row, model, Path(folder), started + self.limit)
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as problem:
                row.update(status="not checked", reason=f"{type(problem).__name__}: {one_line(problem)}")
                row["lost"] = max(0, row["steps"] - row["named"])
                row["rebuilt"] = row["not_compared"] = 0
        row["seconds"] = round(time.monotonic() - started, 1)
        return row

    def _check(self, row, model, folder, deadline):
        timeline = model["timeline"]
        shape = {index for index, item in enumerate(timeline) if shapes(item)}
        named = {index: item.get("reason") or "refused without a reason in the model"
                 for index, item in enumerate(timeline) if index in shape and item["kind"] == "unsupported"}
        kept = kept_steps(model)
        row["stored"] = sum(item["kind"] in STORED for item in timeline)

        def settle(status, reason, built=(), not_compared=False):
            left = shape - named.keys()
            good = left & set(built)
            row.update(status=status, reason=one_line(reason), steps=len(shape) + len(kept),
                       named=len(named) + len(kept), rebuilt=0 if not_compared else len(good),
                       not_compared=len(good) if not_compared else 0, lost=len(left - good),
                       named_steps=[{"step": timeline[index]["name"], "reason": one_line(why)}
                                    for index, why in sorted(named.items())] + kept)

        settle("not checked", "")
        try:
            source, script, commands, done = self.emit(model, folder, "design", deadline)
            if commands is None:
                return settle("not exported", (done.stderr or done.stdout).strip().removeprefix("error: "))
            named.update(skipped(model, done.stderr, shape - named.keys()))
            settle("not checked", "")
            done = run([self.exporter, "validate", "--solidcraft-cli", self.solidcraft, source, script], deadline)
        except TimedOut:
            return settle("timeout", f"not done after {self.limit:g} seconds")
        try:
            report = json.loads(done.stdout)
        except ValueError:
            return settle("not checked", done.stderr or done.stdout or f"validate ended with {done.returncode}")
        # An assembly is built from its parts, which have rows of their own. Steps beside them are not emitted.
        built = () if "assembly" in model else shape
        if report["ok"] and report["compared"]:
            return settle("rebuilt", "", built)
        problems = [str(problem) for problem in report.get("problems") or []]
        failed = next((p[len(EVAL_FAILED):] for p in problems if p.startswith(EVAL_FAILED)), None)
        if failed is not None:
            settle("stopped", failed)
            return self._stopped(row, model, commands, failed, folder, deadline, settle)
        if not report["compared"]:
            return settle("not compared", "; ".join(problems), built, not_compared=True)
        if only_numbers_missing(model, report):
            return settle("not compared", "the model has bodies without a volume, an area, or a center of mass",
                          built, not_compared=True)
        settle("differs", "; ".join(differences(report)) or "SolidCraft's bodies differ from Fusion's")

    def _stopped(self, row, model, commands, failed, folder, deadline, settle):
        numbers = {int(number) for number in STEP.findall(failed)}
        first = self.first_step(folder) if len(numbers) == 1 else -1
        stop = numbers.pop() - first if first >= 0 else -1
        if not 0 <= stop < len(commands):
            settle("stopped", f"{one_line(failed)} (which command that was is not proven, so no step counts as built)")
            return
        command = commands[stop]
        name = (command.get("params") or {}).get("name")
        at = command["command"] + (f" {name}" if name else "")
        if "assembly" in model:
            rows = 0
        else:
            try:
                rows = self.steps_before(model, commands, stop, folder, deadline)
            except TimedOut:
                rows = None
        note = " (the steps before it could not be told, so none counts as built)" if rows is None else ""
        settle("stopped", f"at {at}: {failed}{note}", range(rows or 0))
        row["stopped_at"] = stop
        row["command"] = command


def shapes(item):
    if item["kind"] == "unsupported":
        return (item.get("source_type") or item.get("fusion_type")) not in NO_SHAPE_TYPES
    return item["kind"] not in NO_SHAPE | STORED


def kept_steps(model):
    """The refused steps of a part that is exported as its finished shape, or the one behind which
    its steps begin. That one can leave no body, and then there is no stored shape."""
    stored = any(item["kind"] == "base_step" for item in model["timeline"])
    found = (CUT.fullmatch(note) or (KEPT.fullmatch(note) if stored else None)
             for note in dict.fromkeys(model.get("warnings") or []))
    return [{"step": hit["step"], "reason": one_line(hit["reason"])} for hit in found
            if hit and hit["type"] not in NO_SHAPE_TYPES]


def skipped(model, stderr, rows):
    """The rows this run of `emit` left out, with its reason. Notes that the model already held are
    from an earlier run, and may name a step that is emitted now."""
    notes = Counter(note.strip() for note in re.split(r"^warning: ", stderr, flags=re.M)[1:])
    notes -= Counter(str(note).strip() for note in model.get("warnings") or [])
    found = {}
    for index in sorted(rows):
        item = model["timeline"][index]
        lead = f"{item['kind']} {item['name']}: "
        for note in notes:
            if notes[note] and note.startswith(lead) and note.endswith("skipped"):
                notes[note] -= 1
                found[index] = note[len(lead):]
                break
    return found


def model_bodies(model):
    """The bodies `validate` can compare with: the design's own, and those of its parts."""
    documents = (model.get("assembly") or {}).get("documents") or {}
    return [body for source in (model, *documents.values()) for body in source.get("bodies") or []]


def only_numbers_missing(model, report):
    """Whether every body that has numbers matches, and the model itself lacks the others."""
    keys = ("volume_mm3", "area_mm2", "center_of_mass_mm")
    if all(body.get(key) is not None for body in model_bodies(model) for key in keys):
        return False
    if any("SolidCraft built" in str(problem) for problem in report["problems"]):
        return False
    return bool(report["bodies"]) and all(
        not differs(report, body[key]) for body in report["bodies"] for key in keys if key in body)


def differs(report, value):
    """Whether one compared number of a body is off. `validate` marks a volume where only the one that
    Fusion states is imprecise, and that body is right."""
    return value["rel_error"] > report["tolerance"] and not value.get("imprecise")


def differences(report):
    for problem in report.get("problems") or []:
        if "mass properties differ" not in str(problem):
            yield str(problem)
    for body in report.get("bodies") or []:
        for key, label in (("volume_mm3", "volume"), ("area_mm2", "area"), ("center_of_mass_mm", "center of mass")):
            value = body.get(key)
            if value and differs(report, value):
                yield f"{body['name']}: {label} {value['actual']} in SolidCraft, {value['expected']} in Fusion"


def find_models(paths):
    for path in paths:
        if path.is_dir():
            yield from sorted(path.rglob("*.model.json"))
        else:
            yield path


def jobs_of(path):
    """The design, then each part of its assembly, as (design, part, model or why it can't be read)."""
    try:
        model = json.loads(path.read_text(encoding="utf-8"))
        jobs = [(str(path), None, model)]

        def add(source, lead):
            if not isinstance(source["timeline"], list):
                raise TypeError("the timeline is not a list")
            for key, part in ((source.get("assembly") or {}).get("documents") or {}).items():
                name = (part.get("source") or {}).get("document")
                label = lead + (f"{name} ({key})" if name else key)
                jobs.append((str(path), label, part))
                add(part, label + " > ")
        add(model, "")
        return jobs
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as problem:
        return [(str(path), None, f"cannot read the model: {type(problem).__name__}: {one_line(problem)}")]


def in_order(pool, work, jobs, ahead):
    """The results in the order of the jobs, with only a few models in memory at a time."""
    waiting = deque()
    for job in jobs:
        waiting.append(pool.submit(work, job))
        if len(waiting) >= ahead:
            yield waiting.popleft().result()
    while waiting:
        yield waiting.popleft().result()


def describe(row):
    label = row["design"] + (f" > {row['part']}" if row["part"] else "")
    reason = row["reason"]
    if not reason and row["named_steps"]:
        first, more = row["named_steps"][0], len(row["named_steps"]) - 1
        reason = f"{first['step']}: {first['reason']}" + (f" (and {more} more)" if more else "")
    if len(reason) > 400:
        reason = reason[:400] + "..."
    counts = f"{row['rebuilt']} of {row['steps']} steps rebuilt, {row['named']} named, {row['lost']} lost"
    status = row["status"]
    if status == "rebuilt":  # the bodies match, but not every step came through
        status = "lost steps" if row["lost"] else "named steps"
    return f"{status}: {label}: {counts}: {reason}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("exporter", help="the dutchman-export-fusion program")
    parser.add_argument("solidcraft", help="the solidcraft-cli program")
    parser.add_argument("paths", nargs="+", type=Path, metavar="path",
                        help="a model file, or a folder to search for *.model.json")
    parser.add_argument("--jobs", type=int, default=2, help="how many to check at a time (default: 2)")
    parser.add_argument("--timeout", type=float, default=600, metavar="SECONDS",
                        help="the time limit of each design, and of each part (default: 600)")
    parser.add_argument("--json", type=Path, metavar="FILE", help="write every row to this file")
    args = parser.parse_args(argv)
    if args.jobs < 1 or not args.timeout > 0:
        parser.error("--jobs and --timeout must be positive")
    programs = []
    for program in (args.exporter, args.solidcraft):
        found = shutil.which(program)
        if not found:
            parser.error(f"cannot run {program}")
        programs.append(os.path.abspath(found))  # validate runs SolidCraft from another folder
    for path in args.paths:
        if not path.exists():
            parser.error(f"no such file or folder: {path}")

    models = list(dict.fromkeys(find_models(args.paths)))
    checker = Checker(*programs, args.timeout)
    rows = []
    with ThreadPoolExecutor(args.jobs) as pool:
        for row in in_order(pool, checker.check, (job for path in models for job in jobs_of(path)), args.jobs * 2):
            rows.append(row)
            if row["status"] != "rebuilt" or row["rebuilt"] < row["steps"]:
                print(describe(row), flush=True)

    totals = {key: sum(row[key] for row in rows) for key in ("steps", "rebuilt", "named", "lost", "not_compared", "stored")}
    totals["designs"] = len(models)
    totals["parts"] = sum(row["part"] is not None for row in rows)
    statuses = Counter(row["status"] for row in rows)
    print(f"Total: {totals['designs']} designs, {totals['parts']} parts; {totals['rebuilt']} steps rebuilt, "
          f"{totals['named']} named, {totals['lost']} lost, {totals['not_compared']} not compared; "
          f"{totals['stored']} stored shapes")
    print("Designs and parts: " + (", ".join(f"{count} {status}" for status, count in statuses.items()) or "none"))
    compared = statuses["rebuilt"] + statuses["differs"]
    if not compared:
        print("Nothing was compared.")
    failed = bool(not compared or totals["lost"] or any(statuses[status] for status in FAILED))
    if args.json:
        args.json.write_text(json.dumps({"ok": not failed, "totals": totals, "rows": rows}, indent=2) + "\n",
                             encoding="utf-8")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
