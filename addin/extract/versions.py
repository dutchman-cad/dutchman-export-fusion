"""Other versions of a part, for a SolidCraft that refuses one of its steps.

When the exporter refuses a step, the steps after it stay editable: they go on from the shape that the
step leaves (see start_shape.py). SolidCraft can refuse a step too, but only once Fusion is done, and
the converter then has the finished shape alone. So a part with a step of a kind that SolidCraft often
refuses is read again without it, and the converter picks the version that works.
"""

import re
import time
from itertools import combinations

from .features import Unsupported
from .start_shape import _changes_body

# The kinds of rows that SolidCraft often refuses.
OFTEN_REFUSED = ("offset_faces", "move_face")
# How many versions a part gets at most. Each costs a reading of its timeline.
MOST = 3
# Stands for the reason in the note about the cut. The converter puts SolidCraft's words there, so
# crates/dutchman-export-fusion/src/versions.rs has the same text.
WITHOUT = "this version of the part does without the step"


class Reading:
    """One reading of a part. `without` are the places in the timeline of the steps it refuses, and
    `part` is the part that was read with all of them, or None for that reading itself."""

    def __init__(self, without=(), part=None, shapes=None):
        self.without, self.part = frozenset(without), part
        self.shapes = {} if shapes is None else shapes
        self.ctx = None  # what the reading used, once it began
        self.said = []   # the part's warnings that come from its steps


def _step_places(rows, places):
    """The rows that are steps on a body, as (place in the timeline, row). A row that the export adds
    on its own, such as the removal of a body that was moved away, has no place."""
    found = []
    for row in rows:
        step = re.fullmatch(r"(t\d+)(_.*)?", str(row.get("id", "")))
        if step and step[1] in places and _changes_body(row):
            found.append((places[step[1]], row))
    return found


def _cuts(rows, places):
    """The steps behind which the part can begin, as (place, name, how many steps are left)."""
    steps = _step_places(rows, places)
    every = sorted({place for place, _ in steps})
    found = {}
    for place, row in steps:
        left = sum(other > place for other in every)
        if row["kind"] in OFTEN_REFUSED and left:
            found.setdefault(place, (place, row["name"], left))
    return [found[place] for place in sorted(found)]


def _chosen(cuts):
    """At most MOST of the cuts: the last one, which is enough whichever step SolidCraft refuses, and
    those that keep the most steps when it refuses an earlier one."""
    if len(cuts) <= MOST:
        return cuts
    last = len(cuts) - 1

    def lost(kept):
        return sum(cut[2] - cuts[next(at for at in kept if at >= number)][2] for number, cut in enumerate(cuts))
    return [cuts[at] for at in min(((*some, last) for some in combinations(range(last), MOST - 1)), key=lost)]


def of(part):
    """The other versions of a part."""
    other = part.get("other")
    return other if isinstance(other, list) else [other] if other else []


def add(part, component, first, read):
    """Read the part again without the steps that SolidCraft often refuses, and put what comes of it
    under "other". `first` is the Reading that gave the part, and `read` gives the timeline and the
    warnings for another one. Whatever goes wrong here costs only the version."""
    from .model import _roll
    ctx = first.ctx
    # Without a design that writes STEP files, the shape behind a step can't be stored.
    if (ctx is None or ctx.read_only or ctx.starts.component is None
            or getattr(component, "parentDesign", None) is None):
        return
    cuts = _cuts(part["timeline"], ctx.step_places)
    if not cuts:
        return
    lead = f"Info: {getattr(component, 'name', 'Component')}: "
    started, moves, files = time.monotonic(), _roll.moves, 0
    found, tried = [], _chosen(cuts)
    for place, _, _ in tried:
        without = [cut for cut in cuts if cut[0] <= place]
        names = [name for _, name, _ in without]
        reading = Reading([cut[0] for cut in without], part, first.shapes)
        try:
            version = read(reading)
            rows = version["timeline"]
            if any(row.get("kind") == "unsupported" and not row.get("suppressed") for row in rows):
                raise Unsupported("one of the later steps can't be exported")
            left = len({place for place, _ in _step_places(rows, reading.ctx.step_places)})
            if not left:
                raise Unsupported("no step after it can be kept")
            if all(rows != other["timeline"] for _, other in found):
                found.append((left, {"timeline": rows, "warnings": version["warnings"], "without": names}))
        except Exception as exc:
            part["warnings"].append(f"{lead}it has no version without {', '.join(names)}: "
                                    f"{str(exc) or type(exc).__name__}")
        if reading.ctx is not None:
            files += reading.ctx.step_files
    part["warnings"].append(
        f"{lead}its steps were read {len(tried)} more time(s), for a SolidCraft that refuses one of them: "
        f"{_roll.moves - moves} timeline moves and {files} STEP file(s) in {time.monotonic() - started:.1f} s")
    if not found:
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
    if not of(part):
        return
    known = {}
    for row in [*part["timeline"], part.get("stored")]:
        for body in (row or {}).get("step_bodies", ()):
            known.setdefault((body["name"], _shape(body["step_text"])), {"row": row["id"], "body": body["name"]})
    for version in of(part):
        for row in version["timeline"]:
            for body in row.get("step_bodies", ()):
                same = known.get((body["name"], _shape(body["step_text"]))) if "step_text" in body else None
                if same:
                    del body["step_text"]
                    body["same_as"] = same
