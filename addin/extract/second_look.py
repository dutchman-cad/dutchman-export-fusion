"""Asks Fusion for a part again when SolidCraft refused one of its steps.

Which step SolidCraft refuses is known only once Fusion was read and the converter has run. The converter
then says in the saved model, under `check`, which parts lost steps, and at which one. Those parts are read
again as if the exporter itself couldn't export the step: the shape just after it is stored, and the steps
behind it stay editable (see versions.py). The converter runs once more on the same model with that
version, in a folder of its own. Its result takes the place of the one before only when it is better, so
nothing that goes wrong here costs what was there already.

A part can also have a trial (see versions.py), which begins before a step that Fusion doesn't prove. When
SolidCraft refuses a step of the trial, that is read again in the same way, and is a trial once more.
"""

import json
import math
import os
import re
import shutil
import tempfile
import time
from types import SimpleNamespace

from . import describe, new_version, progress, versions, try_log
from .start_shape import _changes_body, _makes_only

# How often the converter runs on a model in all, the first time included.
RUNS = 8
# How many steps of a part are tried when its steps give another shape and SolidCraft names none.
GUESSES = 2
# The most seconds that all of this may add to an export. The converter's next run is taken to last as
# long as the longest one so far, and doesn't begin when it wouldn't end in time. The window shows what is
# being done, and Cancel keeps the best result.
SECONDS = 1800.0
# A design whose first run alone takes that long would never get a second look, so it may always add this
# many times its first run.
FIRST_RUNS = 3
# The reason of a step that this left no time for.
TIME_RAN_OUT = "time ran out"


def _number(step):
    """The number of the timeline step that a row belongs to, or None for a row that the export added."""
    found = re.match(r"t(\d+)(?:_|$)", str(step or ""))
    return int(found[1]) if found else None


def _part_of(model, key):
    if model.get("assembly"):
        return model["assembly"]["documents"].get(key)
    return model if key == versions.ALONE else None


def _steps(rows):
    """(number, row) of the rows that are steps on a body."""
    return [(_number(row.get("id")), row) for row in rows
            if _number(row.get("id")) is not None and _changes_body(row)]


def _begins(part, version):
    """The number of the step behind which a version of the part begins, or 0 when it isn't known."""
    last = version["without"][-1]
    found = [_number(row.get("id")) for row in part["timeline"] if row.get("name") == last]
    found += [_number(row["id"]) for row in version["timeline"]
              if row.get("kind") == "base_step" and str(row["id"]).endswith("_start")]
    return next((number for number in found if number is not None), 0)


def _at(others, said):
    """The version that a note is about, or None. After a trial, the converter counts the part's own steps
    as one version more, which begins nowhere."""
    return others[said["version"]] if said.get("version", len(others)) < len(others) else None


class _Known:
    """What SolidCraft refused in one part so far."""

    def __init__(self):
        self.refused = []  # {"step", "name"} of each step it stopped at
        self.guessed = []  # the same for the steps that were only tried

    def learn(self, lost):
        """Take over what a run says. Gives whether there was a step that wasn't known yet."""
        new = False
        for each in lost["refused"]:
            number = _number(each.get("step"))
            if number is None or any(_number(ref["step"]) == number or ref["name"] == each["name"]
                                     for ref in self.refused):
                continue
            self.refused.append({"step": each["step"], "name": each["name"],
                                 **({"why": each["why"]} if each.get("why") else {})})
            new = True
        return new

    def next(self, part, lost):
        """The steps to read the part without, or None when there is nothing left to try."""
        others = versions.of(part)
        if self.learn(lost):
            last = max(self.refused, key=lambda ref: _number(ref["step"]))
            # The first reading may have a version that begins right there, and it was tried by now.
            if all(other["without"][-1] != last["name"] for other in others):
                return list(self.refused)
        shapes = [each for each in lost["refused"] if "name" not in each]
        if not shapes or len(self.guessed) >= GUESSES:
            return None
        # A version that gives another shape too has the wrong step behind the place where it begins. One
        # that is right shows that the wrong step stands before that place.
        first = max([0, *(_number(ref["step"]) for ref in self.refused),
                     *(_begins(part, _at(others, each)) for each in shapes if _at(others, each))])
        end = _begins(part, _at(others, lost)) if _at(others, lost) else math.inf
        steps = _steps(part["timeline"])
        tried = {_number(ref["step"]) for ref in self.guessed} | {_begins(part, other) for other in others}
        fitting = [row for number, row in steps
                   if first < number < end and number not in tried and not _makes_only(row)
                   and any(later > number for later, _ in steps)]
        if not fitting:
            return None
        self.guessed.append({"step": fitting[-1]["id"], "name": fitting[-1]["name"]})
        return [*self.refused, self.guessed[-1]]


def _plan(model, check, known, trials):
    """What to read again, by the part's key: the steps to do without, and the name that the part has to
    have, so that no other one is taken for it. `trials` gets the keys of those that are read for a trial."""
    asks = {}
    trials.clear()
    # What SolidCraft refused before a fixed change. The part itself never had these steps.
    before = {lost["part"]: lost for lost in check.get("fixed_refused", ())}
    for lost in check["fell_back"]:
        part = _part_of(model, lost["part"])
        if part is None:
            continue
        own = known.setdefault(lost["part"], _Known())
        more = lost["part"] in before and own.learn(before[lost["part"]])
        without = own.next(part, lost) or (list(own.refused) if more else None)
        if without:
            asks[lost["part"]] = {"document": part["source"].get("document"), "without": without}
        before.pop(lost["part"], None)
    for key, lost in before.items():
        part = _part_of(model, key)
        own = known.setdefault(key, _Known())
        if part is not None and own.learn(lost):
            asks[key] = {"document": part["source"].get("document"), "without": list(own.refused)}
    for lost in check.get("trials", ()):
        part = _part_of(model, lost["part"])
        if part is None or lost["part"] in asks or not part.get("trial"):
            continue
        tried = known.setdefault((lost["part"], "trial"), _Known())
        if tried.learn(lost):
            asks[lost["part"]] = {"document": part["source"].get("document"), "without": list(tried.refused)}
            trials.add(lost["part"])
        else:
            del part["trial"]  # it would only be built and refused once more
    return asks


def _try(part, version):
    """Make `version` the part's trial, when it has more steps than the part. Gives whether it has."""
    tries = part.pop("trial")["tries"]
    if len(_steps(version["timeline"])) <= len(_steps(part["timeline"])):
        return False
    part["trial"] = {"timeline": version["timeline"], "warnings": version["warnings"], "tries": tries}
    versions.share_texts(part)
    return True


def _add(part, version, known):
    """Put a version under the part's `other`, the one with the most steps first. A version that still
    has a refused step is of no use any more. Gives True, as there is something new to build."""
    refused = {ref["name"] for ref in known.refused}
    every = [other for other in versions.of(part)
             if not any(row.get("name") in refused for _, row in _steps(other["timeline"]))]
    every.append(version)
    every.sort(key=lambda other: -len(_steps(other["timeline"])))
    while len(every) > versions.MOST:
        # The one that begins last does without the most steps, so it stays.
        del every[next(at for at in range(len(every) - 2, -1, -1) if every[at] is not version)]
    part["other"] = every if len(every) > 1 else every[0]
    versions.share_texts(part)
    return True


def _spoils(best, tried):
    """Whether a body that was right before isn't any more, or whether that can't be told."""
    if tried is None or tried.validated is None or not tried.check or not tried.check["compared"]:
        return True
    # A body that differs slightly doesn't match, so a right one must not become one.
    known = best.check or {}
    if set(tried.check.get("slight_bodies", [])) - set(known.get("slight_bodies", [])) - set(known.get("wrong_bodies", [])):
        return True
    if best.validated is not False:
        # Everything was right, or nothing was compared.
        return tried.validated is not True
    left = list(best.check["extra_bodies"])
    for name in tried.check["extra_bodies"]:
        if name not in left:
            return True
        left.remove(name)
    return not set(tried.check["wrong_bodies"]) <= set(best.check["wrong_bodies"])


def _files_of(script_path):
    """The names of the files beside the script that belong to it, as far as they are there."""
    from .runner import model_path_for
    folder, name = os.path.split(script_path)
    names = {os.path.basename(model_path_for(script_path)), name, name + ".checked"}
    with open(script_path, encoding="utf-8") as source:
        commands = json.load(source).get("commands") or []
    for command in commands:
        path = (command.get("params") or {}).get("path")
        if command.get("command") in ("file.insert_step", "file.insert_mesh") and isinstance(path, str):
            top = path.replace("\\", "/").split("/")[0]
            if top.startswith(name + "."):
                names.add(top)
    return [each for each in sorted(names) if os.path.lexists(os.path.join(folder, each))]


def _own_folder(script_path):
    """A new folder beside the script. Its name is one that nothing has, so only our own is ever deleted."""
    home, name = os.path.split(script_path)
    return tempfile.mkdtemp(prefix=name + ".again-", dir=home or None)


def _swap_in(folder, script_path):
    """Put the files in `folder` in the place of the script's own. When one can't be moved, all are where
    they were before."""
    home, old, new = os.path.dirname(script_path), _files_of(script_path), sorted(os.listdir(folder))
    kept = _own_folder(script_path)
    moved = []
    try:
        for start, end, names in ((home, kept, old), (folder, home, new)):
            for name in names:
                os.replace(os.path.join(start, name), os.path.join(end, name))
                moved.append((os.path.join(start, name), os.path.join(end, name)))
    except OSError:
        for start, end in reversed(moved):
            os.replace(end, start)
        os.rmdir(kept)
        raise
    shutil.rmtree(kept, ignore_errors=True)


def _why(exc):
    """The words of an error, without the path that one about a file holds: the notes can be shared."""
    return (exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)) or type(exc).__name__


def _reading(count):
    return (f"Reading {count} parts again without the steps that SolidCraft refused" if count != 1
            else "Reading 1 part again without the steps that SolidCraft refused")


def _limit(took):
    """The seconds that reading parts again may add to an export whose first run lasted `took`."""
    if new_version.checker().no_time_limit:
        return math.inf
    return max(SECONDS, FIRST_RUNS * took)


def _not_tried(source, asks, check):
    """[(part's name, part, names of its steps)] of the steps that stay lost because `asks` weren't read: all of
    a part's steps but those that SolidCraft refused and those of the version that is in use."""
    found = []
    for lost in [*check["fell_back"], *check.get("trials", ()), *check.get("fixed_refused", ())]:
        part = _part_of(source, lost["part"])
        if lost["part"] not in asks or any(part is each for _, each, _ in found):
            continue
        used = _at(versions.of(part), lost) if "version" in lost else None
        gone = {_number(ref["step"]) for ref in asks[lost["part"]]["without"]}
        gone |= {number for number, _ in _steps(used["timeline"])} if used else set()
        rows = {}
        for each in versions.every(part):
            for number, row in _steps(each["timeline"]):
                if row["kind"] not in ("unsupported", "fixed_change"):
                    rows.setdefault(number, row["name"])
        names = [name for number, name in sorted(rows.items()) if number not in gone]
        if names:
            found.append((asks[lost["part"]]["document"] or "part", part, names))
    return found


def look_again(result, model, source, again, complete, took=0.0, clock=time.monotonic):
    """Read parts again while that can bring back steps, and keep the best result.

    `result` and `model` are what the first run gave, and are changed to the best one. `source` is the
    model as it was read from Fusion, before that run. `again` reads parts (see runner.reading_again), and
    `complete` runs the converter on a model beside another script path. It gives `validated`, `messages`,
    and `model`, or None when the converter failed. Its first run lasted `took` seconds."""
    began, limit = clock(), _limit(took)
    told = progress.current()
    told.check()  # a click during the first run still cancels the export
    script = result["script_path"]
    aside = None
    best = latest = first = SimpleNamespace(validated=result["validated"], messages=result["messages"],
                                            model=model, check=model.get("check"))
    known, notes, said, parts, trials = {}, [], [], set(), set()
    try_log.merge(source, model)
    active = []
    told.holds(True)
    try:
        for _ in range(RUNS - 1):
            asks = _plan(source, latest.check, known, trials) if latest.check else {}
            if not asks:
                break
            active = [try_log.start(_part_of(source, key), ask["without"][-1]["name"],
                                    "read without refused steps") for key, ask in asks.items()]
            for (key, ask), record in zip(asks.items(), active):
                record["part"] = key
                ask["try_ids"] = [record["id"]]
            if clock() - began + took > limit:
                try_log.finish(active, "not reached", TIME_RAN_OUT)
                left = _not_tried(source, asks, latest.check)
                for name, part, steps in left:
                    try_log.finish([try_log.start(part, step, "kept beside a refused step") for step in steps],
                                   "not reached", TIME_RAN_OUT)
                    notes.append(f"Info: {name}: not tried, because the time ran out: {', '.join(steps)}")
                count = sum(len(steps) for _, _, steps in left)
                said.append(f"The time ran out: looking for more editable steps may take {limit / 60:.0f} minutes for this "
                            f"design. {count} step{'s' if count != 1 else ''} {'were' if count != 1 else 'was'}n't tried, so "
                            f"{'they are' if count != 1 else 'it is'}n't editable. To give a large design all the time it "
                            "needs, turn the limit off with Time Limit... in the Add-Ins panel, and export again.")
                break
            told.again(_reading(len(asks)))
            try:
                found = again(asks)
            finally:
                told.again(None)
            notes += found["warnings"]
            if found.get("error"):
                try_log.finish(active, "refused", found["error"])
                said.append(found["error"])
                break
            fixed = found.get("fixed", {})
            for key, why in found["failed"].items():
                if key in fixed:
                    continue
                reason = found.get("try_reasons", {}).get(key, why)
                try_log.finish([record for record in active if record["part"] == key], "refused", reason)
                names = ", ".join(ref["name"] for ref in asks[key]["without"])
                notes.append(f"Info: {asks[key]['document']}: it couldn't be read again without {names}: {why}")
            if not found["versions"] and not fixed:
                continue  # another step may be left to try
            for key, version in found["versions"].items():
                version["try_ids"] = asks[key]["try_ids"]
            more = [_try(_part_of(source, key), version) if key in trials
                    else _add(_part_of(source, key), version, known[key])
                    for key, version in found["versions"].items()]
            for (key, version), added in zip(found["versions"].items(), more):
                if added and key in trials:
                    _part_of(source, key)["trial"]["try_ids"] = version["try_ids"]
                elif not added:
                    try_log.finish([record for record in active if record["part"] == key], "refused",
                                   "the reading keeps no more steps editable")
            for key, version in fixed.items():
                part = _part_of(source, key)
                part["fixed"] = version
                versions.share_texts(part)
            if not any(more) and not fixed:
                continue
            if aside is not None:
                shutil.rmtree(aside, ignore_errors=True)
            aside = _own_folder(script)
            start = clock()
            tried = complete(source, os.path.join(aside, os.path.basename(script)))
            took = max(took, clock() - start)
            if tried is not None:
                try_log.merge(source, tried.model)
            if _spoils(best, tried):
                try_log.finish([record for record in active if record.get("pending") or record["outcome"] == "kept"], "refused",
                               "the rebuilt bodies could not be confirmed")
                notes.append("Info: parts were read again without the steps that SolidCraft refused, but not every "
                             "body that was right before is right then. The result from before that is kept")
                break
            latest = tried
            describe.learn(tried.model)
            if tried.check["editable_steps"] > best.check["editable_steps"]:
                _swap_in(aside, script)
                best = tried
                parts.update(found["versions"])
            else:
                try_log.finish([record for record in active if record["outcome"] == "kept"], "refused",
                               "the reading keeps no more steps editable")
        told.check()
    except progress.Canceled as canceled:
        try_log.finish([record for record in active if record.get("pending")], "not reached", "it was canceled")
        told.resume()
        notes += canceled.notes
        said.append("Reading the parts again was canceled. The result from before that is kept.")
    except Exception as exc:
        try_log.finish([record for record in active if record.get("pending")], "refused",
                       f"{type(exc).__name__}: {_why(exc)}")
        said.append("Reading the parts again without the steps that SolidCraft refused stopped, so the result from "
                    f"before that is kept: {_why(exc)}")
    finally:
        told.holds(False)
        if aside is not None:
            shutil.rmtree(aside, ignore_errors=True)
    if best is not first:
        more = best.check["editable_steps"] - first.check["editable_steps"]
        said.insert(0, f"SolidCraft refused steps of {len(parts)} part(s). They were read again without those steps, "
                       f"which keeps {more} more step(s) editable.")
        model.clear()
        model.update(best.model)
        result["validated"] = best.validated
    result["messages"] = [*best.messages, *said]
    try_log.merge(model, source)
    try_log.sync(model)
    warnings = model.setdefault("warnings", [])
    new = [note for note in dict.fromkeys([*notes, *said]) if note not in warnings]
    if new:
        warnings.extend(new)
    from .runner import save_model
    save_model(model, result["model_path"])
