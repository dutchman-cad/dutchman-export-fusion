"""Other versions of a part, for a SolidCraft that refuses one of its steps.

When the exporter refuses a step, the steps after it stay editable: they go on from the shape that the
step leaves (see start_shape.py). SolidCraft can refuse a step too, but only once Fusion is done, and
the converter then has the finished shape alone. So a part with a step of a kind that SolidCraft
refuses is read again from behind that step on, and the converter picks the version that works.

A step that the exporter refuses for want of proof can be tried too. The part is then read once more with
the most likely reading of all such steps, under `trial`. The converter takes it only when SolidCraft
builds exactly Fusion's bodies from it.

The first reading keeps what it knows behind each such step. A version goes on from there, so it costs
only the steps that it has. The versions of a part may take TIMES as long as the first reading of its
steps, and LONGEST at most. Each part has a time of its own, so it loses no version to another part.
A trial reads all steps, so a part that takes long to read gets more: TRY_TIMES as long, and TRY_LONGEST
at most.
"""

import copy
import math
import re
import time
from itertools import accumulate
from types import SimpleNamespace

from .common import type_name
from .features import Unsupported
from .start_shape import _changes_body
from . import new_version, try_log

# The kinds of rows that SolidCraft refuses, and how likely it is for one of them against the others.
# These are judgments, not measurements: moved and offset faces were refused most often, and in printer
# parts that lost all their steps it was mostly a fillet or a chamfer.
OFTEN_REFUSED = {"offset_faces": 8, "move_face": 8, "fillet": 4, "chamfer": 3, "delete_faces": 1, "shell": 1,
                 "combine": 1}
# How many versions a part gets at most. The converter tries no more than that either.
MOST = 4
# How long the versions of one part may take in all: so many times what the first reading of its steps
# took, and no more than so many seconds.
TIMES = 4
LONGEST = 300.0
# The same for trying the steps that Fusion doesn't prove. It reads at least the steps of the first reading
# again, so its limit has to be above the time that took, however long that was.
TRY_TIMES = 3
TRY_LONGEST = 1800.0
# Stands for the reason in the note about the cut. The converter puts SolidCraft's words there, so
# crates/dutchman-export-fusion/src/versions.rs has the same text.
WITHOUT = "this version of the part does without the step"
# The key of a design that is one part. The converter calls it the same (SINGLE_PART).
ALONE = "part"


def now():
    """The clock for the time limit, in seconds. The tests have their own."""
    return time.monotonic()


class OutOfTime(Exception):
    """The versions may not take any longer."""


class Reading:
    """One reading of a part. `mark` is the place it goes on from and `part` the part that was read with
    all steps, both None for that reading itself. `until` is when it has to be done."""

    def __init__(self, mark=None, part=None, shapes=None, until=None, trying=False):
        self.mark, self.part, self.until, self.trying = mark, part, until, trying
        self.shapes = {} if shapes is None else shapes
        self.marks = Marks()
        self.took = 0.0  # seconds for the steps
        self.ctx = None  # what the reading used, once it began
        self.said = []   # the part's warnings that come from its steps


# What a version doesn't take over from the first reading: it has its own, or it's set for each step.
_OWN = {"design", "host_design", "read_only", "warnings", "shapes", "starts", "step_files", "marks", "until", "place",
        "trying", "tried", "try_failures", "home", "own_part", "cut_bodies", "offset_part", "later_steps", "checked_sketches"}


def _copied(value):
    return copy.copy(value) if isinstance(value, (dict, list, set)) else value


class Without:
    """The steps that a reading leaves out, because SolidCraft refused them. Each is {"step", "name"}, the
    id and the name of a row that an earlier reading made of it. `names` are those of all items in the
    timeline of this reading."""

    def __init__(self, steps, names):
        self._steps, self._names, self._found = steps, names, set()
        self._why = {}  # id of a step in this reading -> what SolidCraft said about it

    def takes(self, tid, name):
        """Whether the item called `name`, which gets the id `tid`, is one of the steps."""
        from .tidy_names import same
        hit = False
        for at, step in enumerate(self._steps):
            lead, _, rest = step["step"].partition("_")
            # A name that only one item has is certain. An id can shift when an earlier step was left out.
            if (same(name, step["name"]) if sum(same(each, step["name"]) for each in self._names) == 1
                    else lead == tid and (bool(rest) or step["name"].startswith(name.strip()))):
                self._found.add(at)
                self._why.setdefault(tid, step.get("why"))
                hit = True
        return hit

    def explain(self, tid, reason):
        """`reason` of a step that is left out, with what SolidCraft said in place of WITHOUT."""
        why = self._why.get(tid)
        return reason.replace(WITHOUT, f"SolidCraft refused it: {why}" if why else
                              "the part has another shape in SolidCraft with this step or one before it")

    def missing(self):
        return [step["name"] for at, step in enumerate(self._steps) if at not in self._found]


def collect(found, documents, again):
    """Put what a reading without some steps gave into `found`: each part's version under "versions", or
    why it has none under "failed". `again` says what was asked for, by the part's key."""
    for key, asked in again.items():
        part, why = documents.get(key), None
        rows = part["timeline"] if part else []
        if key in found["failed"]:
            continue
        if part is None:
            why = "it wasn't found in the design again"
        elif not rows:
            why = next(iter(part["warnings"][-1:]), "it wasn't found in the design again").removeprefix("Info: ")
        elif part["source"].get("document") != asked["document"]:
            why = "another part stands in its place now"
        elif any(row.get("kind") == "unsupported" and not row.get("suppressed") for row in rows):
            why = "one of the later steps can't be exported"
            stop = next(row for row in rows if row.get("kind") == "unsupported" and not row.get("suppressed"))
            found.setdefault("try_reasons", {})[key] = (
                f"{stop.get('name', stop.get('id', 'Step'))}: {stop.get('reason', 'cannot be exported')}")
        elif not any(re.match(r"t\d+", str(row.get("id", ""))) and _changes_body(row) for row in rows):
            why = "no step after it can be kept"
        if part and rows and part.get("fixed") and part["source"].get("document") == asked["document"]:
            found.setdefault("fixed", {})[key] = part["fixed"]
        if why:
            found["failed"][key] = why
        else:
            found["versions"][key] = {"timeline": rows, "warnings": part["warnings"],
                                      "without": [step["name"] for step in asked["without"]]}


class Marks:
    """What the first reading of a part knows behind each step that SolidCraft may refuse."""

    def __init__(self):
        self.at = {}         # place of the step in the timeline -> its mark
        self._sketches = {}  # sketch id -> the row as it was at the last mark
        self._said = {}      # place of a step -> how many warnings there were before it
        self._first = 0      # how many there were before the first step
        self._began = 0.0
        self._troubles = {}

    def begin(self, ctx, troubles):
        self._began, self._first, self._troubles = now(), len(ctx.warnings), troubles

    def step(self, ctx, place):
        """The step at `place` is read next."""
        self._said[place] = len(ctx.warnings)

    def _row(self, row):
        """A sketch as it is now: later steps and the end of the reading can still change it."""
        if row.get("kind") not in ("sketch", "sketch_3d"):
            return row
        known = self._sketches.get(row["id"])
        if known is None or known != row:
            known = self._sketches[row["id"]] = copy.deepcopy(row)
        return known

    def keep(self, ctx, index, number, timeline, done):
        """Called before the step at `index` of the timeline is read. `number` is that of the last row's
        step. Whatever goes wrong here costs only the versions, never the reading."""
        try:
            tid = f"t{number}"
            place = ctx.step_places.get(tid)
            if place is None or place in self.at or not done:
                return
            risky = False
            for row in reversed(timeline):
                if str(row.get("id", "")).split("_")[0] != tid:
                    break
                risky = risky or (row["kind"] in OFTEN_REFUSED and _changes_body(row))
            if not risky:
                return
            tobj, entity, _ = done[-1]
            self.at[place] = SimpleNamespace(
                index=index, number=number, place=place, tobj=tobj, name=str(tobj.name),
                ftype=type_name(entity), at=now() - self._began, troubles=self._troubles,
                timeline=[self._row(row) for row in timeline], done=list(done),
                warnings=ctx.warnings[self._first:self._said[place]], lent=set(ctx.starts.lent),
                state={key: _copied(value) for key, value in vars(ctx).items() if key not in _OWN})
        except Exception:
            return


def resume(ctx, mark):
    """Give `ctx` what the first reading knew at `mark`. Returns the rows up to there."""
    for key, value in mark.state.items():
        setattr(ctx, key, _copied(value))
    timeline = [copy.deepcopy(row) if row.get("kind") in ("sketch", "sketch_3d") else row for row in mark.timeline]
    own = {row["id"]: row for row in timeline if row.get("kind") in ("sketch", "sketch_3d")}
    ctx.sketch_entries = {sid: own.get(sid, row) for sid, row in ctx.sketch_entries.items()}
    ctx.warnings.extend(mark.warnings)
    return timeline


def _step_places(rows, places):
    """The rows that are steps on a body, as (place in the timeline, row). A row that the export adds
    on its own, such as the removal of a body that was moved away, has no place."""
    found = []
    for row in rows:
        step = re.fullmatch(r"(t\d+)(_.*)?", str(row.get("id", "")))
        if step and step[1] in places and _changes_body(row):
            found.append((places[step[1]], row))
    return found


def _cuts(rows, places, marks, took):
    """The steps behind which the part can begin, in the order of the timeline. `left` is how many steps
    stay behind it, `weight` how likely it is refused, and `cost` the seconds to read what is left."""
    steps = _step_places(rows, places)
    every = sorted({place for place, _ in steps})
    found = {}
    for place, row in steps:
        left, weight = sum(other > place for other in every), OFTEN_REFUSED.get(row["kind"], 0)
        if not weight or not left or place not in marks:
            continue
        if place not in found:
            found[place] = SimpleNamespace(place=place, name=row["name"], left=left, weight=weight,
                                           cost=max(0.0, took - marks[place].at))
        found[place].weight = max(found[place].weight, weight)
    return [found[place] for place in sorted(found)]


def choose(cuts, seconds):
    """At most MOST of the cuts, which together cost no more than `seconds`.

    The last cut is always one of them: it is enough whichever step SolidCraft refuses. The others are
    those that lose the fewest steps on average, where each step counts by how likely it is refused. A
    refused step costs the steps between it and the next cut. Of two choices that lose as much, the one
    that takes less time counts. For each first cut and number of cuts, only the best choice is held
    against the time."""
    if not cuts:
        return []
    weights = [0, *accumulate(cut.weight for cut in cuts)]
    steps = [0, *accumulate(cut.weight * cut.left for cut in cuts)]

    def lost(start, at):
        """What refusals at the cuts from `start` to `at` lose when the part begins at `at`."""
        return steps[at + 1] - steps[start] - cuts[at].left * (weights[at + 1] - weights[start])
    # For each cut the best choice that begins there and ends at the last one, as (what refusals behind
    # that cut lose, seconds, the cuts), with one more cut in each round.
    last = len(cuts) - 1
    chains, found = {last: (0, cuts[last].cost, (last,))}, []
    for _ in range(MOST):
        found += [(lost(0, at) + behind, cost, chosen) for at, (behind, cost, chosen) in chains.items()]
        chains = {at: min((lost(at + 1, then) + behind, cuts[at].cost + cost, (at, *chosen))
                          for then, (behind, cost, chosen) in chains.items() if then > at)
                  for at in range(max(chains, default=0))}
    fitting = [choice for choice in found if choice[1] <= seconds]
    return [cuts[at] for at in min(fitting)[2]] if fitting else []


def of(part):
    """The other versions of a part."""
    other = part.get("other")
    return other if isinstance(other, list) else [other] if other else []


def with_fixed(part):
    """The versions of a part that keep the steps before a refused one, the one with the most steps first."""
    fixed = part.get("fixed")
    return fixed if isinstance(fixed, list) else [fixed] if fixed else []


def set_fixed(part, kept):
    """Give the part these versions with fixed changes."""
    part.pop("fixed", None)
    if kept:
        part["fixed"] = kept if len(kept) > 1 else kept[0]


def every(part):
    """The part, its other versions, its trial, and those with fixed changes: whatever has a timeline
    and warnings."""
    return [part, *of(part), *([part["trial"]] if part.get("trial") else []), *with_fixed(part)]


class Budget:
    """Reads the other versions of a design's parts, each part in the time that its versions may take."""

    def __init__(self):
        self.used = 0.0      # seconds that the versions of all parts took
        self._waiting = []
        self._without = 0    # how many parts got no version for want of time

    def add(self, part, component, first, read):
        """Plan the versions of a part. `first` is the Reading that gave the part, and `read` gives the
        timeline and the warnings for another one. Gives whether `run` has anything to read for it."""
        ctx = first.ctx
        # Without a design that writes STEP files, the shape behind a step can't be stored.
        if (ctx is None or ctx.read_only or ctx.starts.component is None
                or getattr(component, "parentDesign", None) is None):
            return False
        cuts = _cuts(part["timeline"], ctx.step_places, first.marks.at, first.took)
        if not cuts and not getattr(ctx, "tried", None):
            return False
        self._waiting.append(SimpleNamespace(part=part, first=first, read=read, cuts=cuts,
                                             name=getattr(component, "name", "Component")))
        return True

    def run(self):
        """Read the versions of the parts that were added, the part with the most steps to save first."""
        waiting, self._waiting = self._waiting, []
        for each in sorted(waiting, key=lambda each: -each.cuts[0].left if each.cuts else 0):
            if getattr(each.first.ctx, "tried", None):
                _read_trial(each, self)
            if each.cuts:
                _read_versions(each, self)

    def out_of_time(self):
        self._without += 1

    def notes(self):
        """What to say about the parts read since the last call."""
        count, self._without = self._without, 0
        return [f"Info: {count} part(s) got no version for a SolidCraft that refuses one of their steps. Reading the "
                f"versions of a part may take {TIMES} times as long as reading its steps did, and {LONGEST / 60:g} "
                "minutes at most"
                ] if count else []


def _trial_time(took):
    """How many seconds the trial of a part may take whose first reading took so many."""
    if new_version.checker().no_time_limit:
        return math.inf
    return max(min(TIMES * max(took, 1.0), LONGEST), min(TRY_TIMES * took, TRY_LONGEST))


def _what_stopped(ctx):
    """The step that a trial's stored shape stands behind, and why. The first reading can stop at the same
    step for another reason, or not say anything about it."""
    name, reason = getattr(getattr(ctx, "starts", None), "stopped", None) or (None, None)
    return f": in that reading, {name} is refused: {reason}" if name and reason else ""


def _read_trial(each, budget):
    """Read a part once more with the most likely reading of the steps that Fusion doesn't prove, and put
    that under "trial" when it has more steps. Whatever goes wrong here costs only the trial."""
    part, first = each.part, each.first
    records = [record for record in part.get("tries", []) if record.get("pending")]
    if not records:
        records = [try_log.start(part, name, "most likely reading") for name in first.ctx.tried]
    reading = None
    began = now()
    until = began + _trial_time(first.took)
    try:
        reading = Reading(shapes=first.shapes, until=until, trying=True)
        trial = each.read(reading)
        for name in reading.ctx.tried:
            if not any(record["step"] == name for record in records):
                records.append(try_log.start(part, name, "most likely reading"))
        failures = getattr(reading.ctx, "try_failures", {})
        for record in records:
            if failures:
                step = record["step"] if record["step"] in failures else next(iter(failures))
                try_log.finish([record], "refused", f"{step}: {failures[step]}")
        count = lambda rows, ctx: len({place for place, _ in _step_places(rows, ctx.step_places)})
        if (any(record.get("pending") for record in records) and reading.ctx.tried
                and not any(row.get("kind") == "unsupported" and not row.get("suppressed")
                                          for row in trial["timeline"])
                and (count(trial["timeline"], reading.ctx) > count(part["timeline"], first.ctx)
                     or (getattr(reading.ctx, "narrow_round_ways", False)
                         and count(trial["timeline"], reading.ctx) == count(part["timeline"], first.ctx)))):
            own = [note for note in part["warnings"] if note not in first.said and note not in trial["warnings"]]
            part["trial"] = {"timeline": trial["timeline"], "warnings": trial["warnings"] + own,
                             "tries": list(reading.ctx.tried), "try_ids": [record["id"] for record in records
                                                                         if record["step"] in reading.ctx.tried
                                                                         and record.get("pending")]}
            try_log.finish([record for record in records if record["step"] not in reading.ctx.tried],
                           "not reached", "an earlier step can't be exported")
        elif reading.ctx.tried and not failures and trial.get("fixed") and (
                count(trial["fixed"]["timeline"], reading.ctx)
                > max(count(rows["timeline"], first.ctx) for rows in (part, *with_fixed(part)))):
            # A step after them can't be exported. As a fixed change, it doesn't cost them.
            kept = {**trial["fixed"], "tries": list(reading.ctx.tried),
                    "try_ids": [record["id"] for record in records if record["step"] in reading.ctx.tried]}
            set_fixed(part, [kept, *with_fixed(part)])
            try_log.finish([record for record in records if record["step"] not in reading.ctx.tried],
                           "not reached", "an earlier step can't be exported")
        elif reading.ctx.tried:
            stop = next((row for row in trial["timeline"]
                         if row.get("kind") == "unsupported" and not row.get("suppressed")), None)
            reason = (f"{stop.get('name', stop.get('id', 'Step'))}: {stop.get('reason', 'cannot be exported')}"
                      if stop else "the reading keeps no more steps editable")
            try_log.finish([record for record in records if record.get("pending")], "refused", reason)
            part["warnings"].append(f"Info: {each.name}: trying the most likely reading of "
                                    f"{', '.join(reading.ctx.tried)} keeps no more steps editable, because a step "
                                    f"after it can't be exported{_what_stopped(reading.ctx)}")
        else:
            try_log.finish(records, "not reached", "an earlier step can't be exported")
            part["warnings"].append(f"Info: {each.name}: its steps that Fusion doesn't prove couldn't be tried: "
                                    "an earlier step can't be exported")
    except Exception as exc:
        if reading is not None and reading.ctx is not None:
            for name in reading.ctx.tried:
                if not any(record["step"] == name for record in records):
                    records.append(try_log.start(part, name, "most likely reading"))
        try_log.finish(records, "not reached" if isinstance(exc, OutOfTime) else "refused",
                       "it would take too long" if isinstance(exc, OutOfTime) else f"{type(exc).__name__}: {exc}")
        why = "it would take too long" if isinstance(exc, OutOfTime) else str(exc) or type(exc).__name__
        part["warnings"].append(f"Info: {each.name}: its steps that Fusion doesn't prove couldn't be tried: {why}")
    budget.used += now() - began


def _read_versions(each, budget):
    """Read a part again from behind some of the steps that SolidCraft may refuse, and put what comes of
    it under "other". Whatever goes wrong here costs only the version."""
    from .model import _roll
    part, first, lead = each.part, each.first, f"Info: {each.name}: "
    left = min(TIMES * first.took, LONGEST)
    chosen = choose(each.cuts, left)
    records = {cut.place: try_log.start(part, cut.name, "read from behind this step") for cut in each.cuts}
    try_log.finish(records.values(), "not reached", "the reading time limit")
    began, moves, files, tried, late = now(), _roll.moves, 0, 0, not chosen
    found = []
    # The last cut comes first. It takes the least time, and is enough for any refusal.
    for cut in reversed(chosen):
        started = now()
        reading = None
        record = records[cut.place]
        stop = None
        tried += 1
        try:
            reading = Reading(first.marks.at[cut.place], part, first.shapes, started + left)
            version = each.read(reading)
            rows = version["timeline"]
            stop = next((row for row in rows if row.get("kind") == "unsupported" and not row.get("suppressed")), None)
            if stop:
                raise Unsupported("one of the later steps can't be exported")
            saved = len({place for place, _ in _step_places(rows, reading.ctx.step_places)})
            if not saved:
                raise Unsupported("no step after it can be kept")
            if all(rows != other["timeline"] for _, other in found):
                names = [other.name for other in each.cuts if other.place <= cut.place]
                record.update(pending=True, reason="no SolidCraft to check with")
                found.append((saved, {"timeline": rows, "warnings": version["warnings"], "without": names,
                                      "try_ids": [record["id"]]}))
            else:
                try_log.finish([record], "not reached", "another reading has the same steps")
        except OutOfTime:
            late = True
        except Exception as exc:
            reason = (f"{stop.get('name', stop.get('id', 'Step'))}: {stop.get('reason', 'cannot be exported')}"
                      if stop else f"{type(exc).__name__}: {exc}")
            try_log.finish([record], "refused", reason)
            part["warnings"].append(f"{lead}it has no version without {cut.name}: {str(exc) or type(exc).__name__}")
        budget.used += now() - started
        left = max(0.0, left - (now() - started))
        if reading is not None and reading.ctx is not None:
            files += reading.ctx.step_files
        if late:
            break
    if tried:
        part["warnings"].append(
            f"{lead}its steps were read {tried} more time(s), for a SolidCraft that refuses one of them: "
            f"{_roll.moves - moves} timeline moves and {files} STEP file(s) in {now() - began:.1f} s")
    if not found:
        if late:
            budget.out_of_time()
        return
    # What the part says apart from its steps is as true for every version.
    own = [note for note in part["warnings"] if note not in first.said]
    for _, version in found:
        version["warnings"] = version["warnings"] + [note for note in own if note not in version["warnings"]]
    found.sort(key=lambda version: -version[0])
    versions = [version for _, version in found]
    part["other"] = versions if len(versions) > 1 else versions[0]


def _shape(text):
    """A STEP file without its header, which holds the time it was written."""
    return text.partition("DATA;")[2] or text


def share_texts(part):
    """Name the row that has the same STEP text, in place of the text, in every version. Call it once
    nothing changes the part's rows any more."""
    if len(every(part)) == 1:
        return
    known = {}
    for row in [*part["timeline"], part.get("stored")]:
        for body in (row or {}).get("step_bodies", ()):
            known.setdefault((body["name"], _shape(body["step_text"])), {"row": row["id"], "body": body["name"]})
    for version in every(part)[1:]:
        for row in version["timeline"]:
            for body in row.get("step_bodies", ()):
                same = known.get((body["name"], _shape(body["step_text"]))) if "step_text" in body else None
                if same:
                    del body["step_text"]
                    body["same_as"] = same
        # Most steps leave some bodies of the part as they are.
        own = dict(known)
        for row in version.get("step_shapes", ()):
            for body in row["step_bodies"]:
                if "step_text" not in body:
                    continue
                key = (body["name"], _shape(body["step_text"]))
                if key in own:
                    del body["step_text"]
                    body["same_as"] = own[key]
                else:
                    own[key] = {"row": row["id"], "body": body["name"]}
