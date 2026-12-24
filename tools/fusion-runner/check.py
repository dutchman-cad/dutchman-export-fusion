#!/usr/bin/env python3
"""Check exports of Fusion designs outside of Fusion, and check texts before they are published.

  check.py run EXPORTS WORK FOUND --exporter PROGRAM --solidcraft-cli PROGRAM [--before OLD.csv]
      Rebuild every .model.json below EXPORTS in SolidCraft and compare each body with Fusion's own
      numbers: volume, area, and place. Writes results.csv (one row for each design) and gaps.csv
      (one row for each thing that is missing, the most frequent first) into FOUND. The exports are
      never changed: WORK gets a copy of each, its script, its .sc design, and a log. A design is
      built again only when its export or a program changed. With --before, names what got worse.

  check.py one MODEL DESIGN [--solidcraft-cli PROGRAM] [--report REPORT]
      Compare one .sc design with one .model.json and say which body is wrong, and which step of
      each part didn't come over first. DESIGN can also come from `dutchman convert`; REPORT is
      what `dutchman convert --json` printed.

  check.py words EXPORTS FILE [FILE ...] [--repo CLONE]
      Refuse a text, a `git diff`, or a .model.json that holds a name from the designs in EXPORTS, a
      folder or the user name of this computer, an e-mail address, or a body of a private design.
      Send only what this allows. EXPORTS must hold the private designs and no made-up part, and the
      designs.jsonl of the runner: it also names the designs that weren't exported.
      A name that is an ordinary word, very short, or like one of Fusion's own can't be told from other
      text. Every place that has one is printed, and a person reads those before the text is sent.

Exits with 0 when all is well, 1 when something is wrong, worse, or private, 2 when it couldn't check,
and 3 when `words` found nothing private but a person has to read the printed places first. Needs
Python 3.8 or newer and nothing else.
"""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import csv
import fnmatch
import getpass
import glob
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata

SIZE = 1e-4      # relative difference in volume and area; the exporter's own check uses the same
PLACE = 1e-4     # difference in place, as a part of the body's size ...
PLACE_MM = 0.01  # ... or this many millimeters, whichever is larger
BOX_MM = 0.1     # how far a body may reach out of its box in Fusion
CELL_MM = 5.0
UNPLACED = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0)



class NotCompared(Exception):
    """Why there is nothing to say about the design."""


def read_json(path):
    try:
        # A report that PowerShell wrote to a file is UTF-16 or starts with a mark.
        data = Path(path).read_bytes()
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
        value = json.loads(text)
    except (OSError, ValueError) as problem:
        raise NotCompared(f"cannot read {path}: {problem}") from None
    if not isinstance(value, dict):
        raise NotCompared(f"{path} is not the file this needs")
    return value


# What the exporter writes in place of a step, or beside one

# Everything else shapes a body, so a kind added later is counted until someone lists it here.
NO_SHAPE = {"sketch", "construction_plane", "empty_base", "base_wire"}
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


def one_line(text):
    return " ".join(str(text).split())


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


def documents(model):
    """Every part of the model by its key; a single part has the key "part"."""
    return (model.get("assembly") or {}).get("documents") or {"part": model}


def part_name(key, document):
    return (document.get("source") or {}).get("document") or key


# Fusion's side

def compose(a, b):
    return tuple(sum(a[r * 4 + k] * b[k * 4 + c] for k in range(3)) + (a[r * 4 + 3] if c == 3 else 0.0)
                 for r in range(3) for c in range(4))


def put(at, point):
    return [sum(at[r * 4 + k] * point[k] for k in range(3)) + at[r * 4 + 3] for r in range(3)]


def placed(body, at, where, key):
    box = body.get("bounds_mm")
    if box:
        corners = [put(at, [box[(n >> k) & 1][k] for k in range(3)]) for n in range(8)]
        box = [[pick(corner[k] for corner in corners) for k in range(3)] for pick in (min, max)]
    center = body.get("center_of_mass_mm")
    return {"where": where, "name": body.get("name", "?"), "part": key, "volume": body.get("volume_mm3"),
            "area": body.get("area_mm2"), "center": center and put(at, center), "box": box}


def fusion_bodies(model, kind):
    """The bodies Fusion shows, each at its place in the design. `kind` is a key of the model."""
    found = []

    def walk(occurrences, parent, path):
        for occurrence in occurrences or []:
            if occurrence.get("suppressed"):
                continue
            at = compose(parent, occurrence.get("matrix_mm") or UNPLACED)
            where = path + [occurrence.get("name", "?")]
            key = occurrence.get("document")
            for body in documents(model).get(key, {}).get(kind) or []:
                found.append(placed(body, at, "/".join(where), key))
            walk(occurrence.get("children"), at, where)

    if "assembly" in model:
        walk(model["assembly"].get("occurrences"), UNPLACED, [])
        return found
    return [placed(body, UNPLACED, "", "part") for body in model.get(kind) or []]


# SolidCraft's side

def solidcraft_bodies(design, cli):
    with tempfile.TemporaryDirectory(prefix="compare-design-") as folder:
        out = Path(folder) / "eval.json"
        done = subprocess.run([cli, "eval", str(Path(design).resolve()), "--json-out", str(out), "--allow-errors",
                               "--quiet"], stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                              errors="replace")
        if not out.is_file():
            said = (done.stderr or done.stdout).strip().splitlines()
            raise NotCompared("SolidCraft could not open the design: " + (said[-1] if said else "it gave no reason"))
        result = read_json(out)

    def row(body):
        box = body.get("bbox")
        return {"name": body.get("name", "?"), "volume": body.get("volume_mm3"), "area": body.get("area_mm2"),
                "center": body.get("center_of_mass"), "box": [box["min"], box["max"]] if box else None}

    def is_surface(body):
        # SolidCraft lists every body in one place. An open one has an area and no volume. A mesh isn't a surface
        # body in Fusion either, and a body that couldn't be measured has no area.
        return body.get("volume_mm3") is None and body.get("area_mm2") is not None and body.get("measured_by") != "mesh"
    bodies = result.get("bodies") or []
    return [[row(body) for body in bodies if is_surface(body) == surfaces] for surfaces in (False, True)]


# Side by side

def off(built, wanted):
    if built is None or wanted is None:
        return 0.0 if wanted is None else math.inf
    return abs(built - wanted) / max(abs(wanted), 1e-9)


def middle(body):
    if body["center"]:
        return body["center"]
    return body["box"] and [(a + b) / 2 for a, b in zip(*body["box"])]


def apart(wanted, built):
    """(difference in size, how far out of place in mm, whether they are the same)."""
    size = max(off(built["volume"], wanted["volume"]), off(built["area"], wanted["area"]))
    a, b = middle(wanted), middle(built)
    place = math.dist(a, b) if a and b else 0.0
    diagonal = math.dist(*built["box"]) if built["box"] else 0.0
    # Two different shapes can share volume, area, and center. Fusion's box of a turned part is
    # larger than the body, so the body only has to stay inside.
    out = 0.0
    if wanted["box"] and built["box"]:
        out = max(max(wanted["box"][0][k] - built["box"][0][k], built["box"][1][k] - wanted["box"][1][k], 0.0)
                  for k in range(3))
    # A surface body has no center, only the middle of a box that may be larger than it.
    near = not wanted["center"] or place <= max(PLACE_MM, PLACE * diagonal)
    return size, out if near else max(place, out), size <= SIZE and near and out <= max(BOX_MM, 1e-3 * diagonal)


def pieces(wanted, built):
    """One Fusion body can be several separate lumps; SolidCraft makes a body of each."""
    if not wanted["box"] or not wanted["volume"]:
        return []
    low, high = wanted["box"]
    inside = [n for n, body in built.items() if body["box"]
              and all(low[k] - BOX_MM <= body["box"][0][k] and body["box"][1][k] <= high[k] + BOX_MM for k in range(3))]
    whole = {key: sum(built[n][key] or 0.0 for n in inside) for key in ("volume", "area")}
    return inside if len(inside) > 1 and all(off(whole[key], wanted[key]) <= SIZE for key in whole) else []


def match(wanted, built):
    """Give every Fusion body the body SolidCraft built for it. Returns the rows and what is left over."""
    left, cells = dict(enumerate(built)), defaultdict(list)

    def cell(body):
        center = middle(body)
        return tuple(math.floor(x / CELL_MM) for x in center) if center else None
    for number, body in left.items():
        cells[cell(body)].append(number)
    rows, open_rows = [], []
    for body in wanted:
        at = cell(body)
        near = [at] if at is None else [(at[0] + x, at[1] + y, at[2] + z)
                                        for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1)]
        hit = next((n for c in near for n in cells.get(c, ()) if n in left and apart(body, left[n])[2]), None)
        row = {**body, "state": "missing", "built": None}
        rows.append(row)
        if hit is None:
            open_rows.append(row)
        else:
            row.update(state="right", built=left.pop(hit))
    for row in open_rows:
        parts = pieces(row, left)
        if parts:
            row.update(state="right", built={"name": f"{len(parts)} separate bodies"})
            for number in parts:
                del left[number]
    for state in ("wrong place", "wrong shape"):
        for row in open_rows:
            if row["state"] != "missing" or not left:
                continue
            differ = {n: apart(row, body) for n, body in left.items()}
            if state == "wrong place":
                best = min(differ, key=lambda n: (differ[n][0] > SIZE, differ[n][1]))
                fits = differ[best][0] <= SIZE
            else:
                best = min(differ, key=lambda n: (differ[n][1], differ[n][0]))
                reach = math.dist(*left[best]["box"]) if left[best]["box"] else CELL_MM
                fits = differ[best][1] <= reach
            if fits:
                row.update(state=state, built=left.pop(best), size_off=differ[best][0], mm_off=differ[best][1])
    return rows, list(left.values())


# Steps

def blocked_steps(model):
    """Every step that didn't come over: its part, name, kind, number in the timeline, and reason."""
    shared = [str(note) for note in model.get("warnings") or []]
    parts = documents(model)
    for key, document in parts.items():
        part, timeline = part_name(key, document), document.get("timeline") or []
        own = [str(note) for note in document.get("warnings") or []]
        found = []

        def add(step, reason, kind="", number=None):
            found.append({"key": key, "part": part, "step": step, "kind": kind, "number": number,
                          "of": len(timeline), "reason": one_line(reason)})
        for number, item in enumerate(timeline, 1):
            if item.get("suppressed") or not shapes(item):
                continue
            if item["kind"] == "unsupported":
                add(item["name"], item.get("reason") or "refused without a reason",
                    item.get("fusion_type") or item.get("source_type") or "", number)
                continue
            # The program can leave a step out too. In an assembly only the part's own notes are
            # certain to mean this part.
            lead = f"{item['kind']} {item['name']}: "
            said = next((note for note in own + (shared if len(parts) == 1 else []) if lead in note
                         and note.endswith("; skipped") and not note.startswith("Info:")), None)
            if said:
                add(item["name"], said.split(lead, 1)[1], item["kind"], number)
        for kept in kept_steps({**document, "timeline": timeline}):
            add(kept["step"].rsplit("/", 1)[-1], kept["reason"], re.match(r"\w*", kept["reason"])[0])
        lead = f"{part}: kept as stored shape: "
        said = next((note[len(lead):] for note in own + shared if note.startswith(lead)), None)
        if not found and not said and timeline and all(item["kind"] in STORED for item in timeline):
            said = own[0] if own else "the export could only read its shape"
        if not found and said:
            add("the whole part", said)
        yield from found


def first_of_each(steps):
    """The first blocked step of each part."""
    firsts = {}
    for step in steps:
        firsts.setdefault(step["key"], step)
    return list(firsts.values())


def given_names(model):
    """The names in the design that a reason can quote. The words of Fusion's own steps stay."""
    names = {text.strip() for key, text in strings(model) if key in NAMES}
    return sorted((name for name in names if len(name) > 2
                   and (re.search(r"[\W\d_]", name) or name.casefold() not in FUSION_WORDS)), key=len, reverse=True)


def without_names(step, names=()):
    """The reason as it reads for any design: without the step's own name and type, and with NAME for
    every other name from the design."""
    reason = re.sub(rf"(?<!\w){re.escape(step['step'])}(?!\w)", "", step["reason"])
    if step["part"]:
        reason = re.sub(rf"(?<!\w){re.escape(step['part'])}(?!\w)", "", reason)
    if step["kind"]:
        reason = re.sub(rf"\b{re.escape(step['kind'])}\b", "", reason)
    for name in names:
        if name in reason:
            reason = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "NAME", reason)
    return re.sub(r"^[\s:;,/]+|(?<=:)[\s:]*:", "", reason).strip()


def gaps(folder, paths):
    """What stops steps in many exports: [kind, reason, steps, designs, an example], most steps first."""
    found, unread = {}, []
    for path in paths:
        try:
            model = read_json(path)
            steps = list(blocked_steps(model))
            names = given_names(model)
        except (NotCompared, AttributeError, KeyError, TypeError) as problem:
            unread.append(str(problem) if isinstance(problem, NotCompared) else f"{path}: {problem!r}")
            continue
        for step in steps:
            reason = without_names(step, names)
            row = found.setdefault((step["kind"], re.sub(r"\d+(\.\d+)?", "#", reason)), {
                "kind": step["kind"], "reason": reason, "steps": 0, "designs": set(),
                "example": f"{path.relative_to(folder)}: {step['step']}"})
            row["steps"] += 1
            row["designs"].add(str(path))
    rows = [{**row, "designs": len(row["designs"])} for row in found.values()]
    return sorted(rows, key=lambda row: (-row["steps"], -row["designs"], row["kind"], row["reason"])), unread


def dutchman_lines(report):
    """What Dutchman's own report says: `dutchman convert --json`, history.features."""
    history = report.get("history") or {}
    if not report.get("ok", True) and report.get("error"):
        error = report["error"]
        yield f"Dutchman did not convert the file: {error.get('message', error) if isinstance(error, dict) else error}"
    if "needing" in history:
        yield f"Dutchman rebuilt {history.get('rebuilt', 0)} of {history['needing']} steps that need one."
    row = next((f for f in history.get("features") or [] if f.get("status") in ("blocked", "frozen")), None)
    if row:
        yield f"First step it could not rebuild: {row.get('name')} ({row.get('kind')}): {row.get('reason')}"
    for part in history.get("parts") or []:
        if part.get("reason") and part.get("status") not in ("verified", "not_applicable"):
            yield f"  {part.get('name')}: {part['status']}: {part['reason']}"


# The report

def number(value):
    return "-" if value is None else f"{value:,.2f}"


def tell(rows, extra, limit):
    for row in [row for row in rows if row["state"] != "right"][:limit]:
        where = f"{row['where']}/{row['name']}" if row["where"] else row["name"]
        if row["state"] == "missing":
            yield f"  missing: {where}: {number(row['volume'])} mm3 in Fusion"
            continue
        built = row["built"]
        yield (f"  {row['state']}: {where}: volume {number(row['volume'])} mm3 in Fusion, {number(built['volume'])} "
               f"rebuilt; area {number(row['area'])} mm2 in Fusion, {number(built['area'])} rebuilt; "
               f"{row['mm_off']:.2f} mm away")
    for body in extra[:limit]:
        yield f"  extra: {body['name']}: {number(body['volume'])} mm3, not in Fusion"
    hidden = max(0, sum(row["state"] != "right" for row in rows) - limit) + max(0, len(extra) - limit)
    if hidden:
        yield f"  and {hidden} more; --all shows them"


# Private things

# Words of Fusion's own step names, for when there is no clone to take the public words from.
FUSION_WORDS = set("""angle appearance arc axis base bend bodies body boundary box chamfer circular coil combine component
construction contour copy corner curve cut cylinder delete derive direct draft edge emboss extrude face feature fill fillet
flange flat form hem hole joint joints line loft mirror move offset origin part patch pattern pipe plane point position press pull
rectangular refold relief replace revolve rib rigid rip root rule scale sheet shell silhouette sketch sphere split stitch surface sweep
text thicken thread torus trim unfold unstitch untitled user web workplane""".split())
WORD = re.compile(r"[^\W\d_]{3,}")
GAP = r"[\W_]*"  # Python before 3.12 takes no backslash inside the braces of an f-string
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.\w[\w.-]*")
# A folder on a drive, on another computer, or below a home folder. Where programs are is no secret.
# "%s:\n" in a program and docs/media/x.png in a repository aren't folders of this computer.
FOLDER = re.compile(r"(?<![A-Za-z%])[A-Za-z]:(?!\\[nrt](?!\w))(?:\\+|/(?!/))(?!(?i:Program Files|ProgramData|Windows)\b)[^\\/\s\"'`]+"
                    r"|(?<![\\\w:])\\\\[A-Za-z0-9][\w.-]*\\+[\w$-]{2,}|(?<![\w.~-])/(?:Users|home)/[^/\s]+"
                    r"|(?<![\w.~}-])/(?:Volumes|media|mnt)/[^/\s]+")
# Scripts that are written without spaces between words.
CJK = "\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3005-\u3007\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\U00020000-\U0003ffff"
CJK_RUN = re.compile(f"[{CJK}]+")
# Keys whose text is a name that a person can have typed. Reasons and notes can quote one, but the
# name itself is always under one of these too.
NAMES = {"name", "document", "body_name", "body", "bodies", "sketch", "component", "label", "text"}
TEXTS = {".py", ".rs", ".md", ".json", ".toml", ".yml", ".sh", ".txt"}
# A saved document's name in Fusion ends in its version: "Plate v3".
VERSION = re.compile(r"(?i)[\s_-]+v\d+$")
# What Fusion calls things by itself, in English.
OURS = re.compile(r"(?i)(?:untitled|root|body|sketch|extrude|component|plane|axis|point|d|part|rule|user)"
                  r"[ _]?\(?\d*\)?(?::\d+)?$")



def strings(value, key=None):
    """Every (key, text) of a JSON value."""
    if isinstance(value, dict):
        for inner, item in value.items():
            yield from strings(item, inner)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item, key)
    elif isinstance(value, str):
        yield key, value


def keys(value):
    """Every key of a JSON value."""
    if isinstance(value, dict):
        yield from value
        for item in value.values():
            yield from keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from keys(item)


def bodies(model):
    if isinstance(model, dict):
        for body in model.get("bodies") or []:
            if isinstance(body, dict) and body.get("volume_mm3"):
                yield float(body["volume_mm3"]), float(body.get("area_mm2") or 0.0)
        for document in ((model.get("assembly") or {}).get("documents") or {}).values():
            yield from bodies(document)


def files_in(folder, pattern):
    """The files with such a name in the folder and all below it. A folder that can't be read is an error, not left out."""
    def stop(problem):
        raise problem
    return sorted(Path(at) / name for at, _, names in os.walk(folder, onerror=stop) for name in fnmatch.filter(names, pattern))


def read_models(folder):
    """The names and bodies of the private designs, also of those that weren't exported."""
    names, shapes = set(), []
    for path in files_in(folder, "*.model.json"):
        try:
            model = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as problem:
            raise NotCompared(f"cannot read {path}: {problem}") from None
        names.update(text for key, text in strings(model) if key in NAMES)
        names.update((path.name[: -len(".model.json")], *path.relative_to(folder).parent.parts))
        shapes += bodies(model)
    for path in files_in(folder, "designs.jsonl"):
        lines = path.read_bytes().split(b"\n")
        for number, text in enumerate(lines, 1):
            try:
                line = json.loads(text.decode("utf-8")) if text.strip() else {}
                names.update(line[key] for key in ("design", "project") if isinstance(line.get(key), str))
                key = line.get("key") or ""
            except (ValueError, AttributeError) as problem:
                if number == len(lines):
                    continue  # the end of Fusion cut it off
                raise NotCompared(f"cannot read line {number} of {path}: {problem}") from None
            if key.startswith("file:"):
                names.update(re.sub(r"(?i)\.f3[dz]$", "", key[5:]).split("/"))
    names = {name for name in names if folded(name).strip()}
    if not names:
        raise NotCompared(f"there is no name of a design in {folder}, so nobody knows what is private")
    return names, shapes


def public_words(root):
    """The words that the repository uses at its last public state, or in all its files without git."""
    def words(tokens):
        return {word for token in tokens for word in (token.lower(), *WORD.findall(token.lower()))}
    git = ["git", "-C", str(root)]
    found = set()
    try:
        for state in ("origin/main", "HEAD"):
            done = subprocess.run([*git, "grep", "-I", "-h", "-o", "-E", "[A-Za-z0-9]{3,}", state], capture_output=True,
                                  encoding="utf-8", errors="replace", env={**os.environ, "LC_ALL": "C"})
            if done.returncode == 0 and done.stdout:
                return words(set(done.stdout.split()))
    except OSError:
        pass  # no git: this is the downloaded ZIP
    for path in root.rglob("*"):
        if path.suffix in TEXTS and ".git" not in path.parts and "target" not in path.parts:
            found.update(re.findall(r"[A-Za-z0-9]{3,}", path.read_text(encoding="utf-8", errors="replace")))
    return words(found)


def folded(text):
    """One way to write each letter, whatever its width, its case, how it is composed, and what invisible characters it has."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(char for char in text if unicodedata.category(char) != "Cf")
    text = unicodedata.normalize("NFKC", text.casefold())
    return CJK_RUN.sub(lambda run: f" {run[0]} ", text)


def plain(text):
    return " ".join(re.sub(r"[\W_]+", " ", folded(text)).split())


class Terms:
    """What must not appear in a public text."""

    def __init__(self, names, public):
        self.words = set()     # words that the public repository doesn't use
        self.whole = {}        # names of ordinary words and numbers without their spaces: the name
        self.inside = set()    # looked for without word limits: scripts without spaces, and long names
        self.ordinary = set()  # one public word, very short, or like a step of Fusion's: a person decides
        names = {re.sub(r":\d+$", "", name.strip()) for name in names}
        for name in names | {VERSION.sub("", name) for name in names}:
            flat = plain(name)
            tight = flat.replace(" ", "")
            if not tight:
                continue
            digits = any(char.isdigit() for char in tight)
            # Fusion puts its number right behind the word: Shell1, and Body1 (2) for a copy. A person can have written
            # "Shell 200" or "Shell (200)", and only a document has a version: "Shell v3".
            typed = digits and (VERSION.search(name) or not re.search(r"[^\W\d_]\d+(?: ?\(\d+\))?$", name))
            if OURS.match(name):
                if typed:
                    self.ordinary.add(flat)
                continue
            self.inside.update(CJK_RUN.findall(flat))
            parts = set(WORD.findall(CJK_RUN.sub(" ", flat)))
            # Fusion numbers its own steps: Extrude12, R-Pattern1, Base Flange 2.
            if digits and re.fullmatch(r"(?:[a-z] )?[^\W\d_]+(?: [^\W\d_]+)* ?\d+(?: \d+)?", flat) and parts and parts <= FUSION_WORDS:
                if typed:
                    self.ordinary.add(flat)
                continue
            self.words |= parts - public
            if len(tight) < 3 or (tight.isdigit() and len(tight) < 4):
                if not CJK_RUN.search(tight):
                    self.ordinary.add(flat)
                continue
            if " " not in flat and (flat in public or not digits):
                if flat in public:
                    self.ordinary.add(flat)
            else:
                self.whole[tight] = flat
            if len(tight) >= 8 and flat not in public:
                self.inside.add(tight)


def problems(text, terms, user):
    flat = folded(text)
    tight = re.sub(r"[\W_]+", "", flat)
    used = set(WORD.findall(flat))
    said = {word for word in terms.words
            if word in used or (len(word) >= 6 and any(word in longer for longer in used))}
    yield from (f"the word \"{word}\" is from a private design" for word in sorted(said))
    names = {name for name in terms.inside if name in tight} - said
    for name, readable in terms.whole.items():
        # With any spaces and signs between its letters, but not inside of a longer word.
        spread = GAP.join(map(re.escape, name))
        if name in tight and re.search(rf"(?<![^\W_]){spread}(?![^\W_])", flat):
            names = names - {name} | {readable}
    yield from (f"\"{name}\" is a name in a private design" for name in sorted(names))
    yield from (f"a folder of this computer: {hit}" for hit in sorted(set(FOLDER.findall(text))))
    yield from (f"an e-mail address: {hit}" for hit in sorted(set(EMAIL.findall(text))) if "noreply" not in hit)
    if user and len(user) > 2 and re.search(rf"(?<![^\W_]){re.escape(folded(user).strip())}(?![^\W_])", flat):
        yield f"the user name of this computer: {user}"


def places(lines, names):
    """(number, line, name) wherever one of these names stands as a whole word, in any case and with any spaces or signs
    between its words, also across the end of a line. A letter beside a digit ends a word too, but a name of digits only
    has to stand alone. `lines` are (number, line)."""
    text, starts = "", []
    for _, line in lines:
        starts.append(len(text))
        text += folded(line).replace("\n", " ") + "\n"
    found = set()
    for name in names:
        before, after = (r"[^\W_]" if name.replace(" ", "").isdigit() else r"\d" if end.isdigit() else r"[^\W\d_]"
                         for end in (name[0], name[-1]))
        spread = GAP.join(map(re.escape, name.split()))
        for hit in re.finditer(f"(?<!{before}){spread}(?!{after})", text):
            found.add((bisect_right(starts, hit.start()) - 1, bisect_right(starts, hit.end() - 1) - 1, name))
    for first, last, name in sorted(found):
        yield lines[first][0], one_line(" ".join(line for _, line in lines[first:last + 1])), name


def without_old_lines(text):
    """The (number, line) of a text without the lines that a diff in it removes or only shows: those are public already.
    Everything else stays: the prose around it, the commit message, and the names of the files."""
    kept, old, new, header = [], 0, 0, 0
    for number, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        if old > 0 or new > 0:
            if line.startswith("+"):
                new -= 1
                kept.append((number, line[1:]))
                continue
            if line.startswith("-"):
                old -= 1
                continue
            if line.startswith(" ") or not line:
                old, new = old - 1, new - 1
                continue
            if line.startswith("\\ No newline"):
                continue
            old = new = 0  # the diff ends before its own count: from here on, everything counts
        hunk = re.match(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@", line) if header == 2 else None
        if hunk:
            old, new = (int(count) if count else 1 for count in hunk.groups())
            continue
        # Hunks count only below the two lines that name the file.
        header = 1 if line.startswith("--- ") else 2 if line.startswith("+++ ") and header == 1 else 0
        kept.append((number, line))
    return kept


def private_things(path, terms, shapes, user):
    """What is private in a file, and the places in it that a person has to read."""
    said = []
    try:
        data = path.read_bytes()
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except (OSError, ValueError) as problem:
        raise NotCompared(f"cannot read {path} as text: {problem}. Send only text files") from None
    if path.suffix.lower() == ".json":
        try:
            model = json.loads(text)
        except ValueError as problem:
            raise NotCompared(f"cannot read {path}: {problem}") from None
        for volume, area in bodies(model):
            if any(abs(volume - v) <= 1e-6 * v and abs(area - a) <= 1e-6 * max(a, 1.0) for v, a in shapes):
                said.append(f"a body of {volume:.2f} mm3 is the same as one in a private design")
        # The numbers of the lines in the file are lost here.
        lines = [(None, value) for value in (*keys(model), *(value for _, value in strings(model)))]
    else:
        lines = without_old_lines(text)
    said += problems("\n".join(line for _, line in lines), terms, user)
    return list(dict.fromkeys(said)), list(dict.fromkeys(places(lines, terms.ordinary)))


# The commands

def find_cli(chosen):
    """solidcraft-cli: the given one, SOLIDCRAFT_CLI, on the path, or where SolidCraft installs it."""
    if chosen and not Path(chosen).is_file():
        raise NotCompared(f"there is no file {chosen}")
    env, home = os.environ, os.path.expanduser("~")
    places = [chosen, env.get("SOLIDCRAFT_CLI"), shutil.which("solidcraft-cli")]
    places += [os.path.join(env[name], "SolidCraft", "solidcraft-cli.exe") for name in ("ProgramFiles", "ProgramW6432")
               if env.get(name)]
    if env.get("LOCALAPPDATA"):
        places.append(os.path.join(env["LOCALAPPDATA"], "Programs", "SolidCraft", "solidcraft-cli.exe"))
    for folder in ("/Applications", os.path.join(home, "Applications")):
        places += sorted(glob.glob(os.path.join(glob.escape(folder), "SolidCraft*.app/Contents/MacOS/solidcraft-cli")))
    for place in places:
        if place and os.path.isfile(place):
            return os.path.abspath(place)
    raise NotCompared("SolidCraft was not found. Install it, or give the path of its solidcraft-cli with --solidcraft-cli")


def beside(path, ending):
    return path.with_name(path.name[: -len(".model.json")] + ending)


def compare(model, design, cli):
    """(rows for Fusion's bodies, bodies that are left over, how many SolidCraft built)."""
    wanted = [fusion_bodies(model, kind) for kind in ("bodies", "surface_bodies")]
    if not any(wanted):
        raise NotCompared("the model lists no bodies. Is the design empty?")
    built = solidcraft_bodies(design, cli)
    rows, extra = match(wanted[0], built[0])
    # An older export doesn't list its surface bodies; then nothing is known about them.
    listed = any("surface_bodies" in document for document in documents(model).values())
    if listed:
        more = match(wanted[1], built[1])
        rows, extra = rows + more[0], extra + more[1]
    return rows, extra, len(built[0]) + (len(built[1]) if listed else 0)


class Programs:
    """The exporter and SolidCraft."""

    def __init__(self, exporter, solidcraft, limit):
        self.exporter, self.solidcraft, self.limit = os.path.abspath(exporter), solidcraft, limit
        if not os.path.isfile(self.exporter):
            raise NotCompared(f"there is no file {exporter}")
        self.mark = " ".join(hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in (self.exporter, self.solidcraft))
        # Newer exporters compare each part themselves and bring the wrong ones over as finished shapes.
        self.completes = "complete" in self.run([self.exporter, "--help"], None)[1]

    def run(self, args, folder):
        try:
            done = subprocess.run(args, cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                                  errors="replace", timeout=self.limit)
        except subprocess.TimeoutExpired:
            return None, f"it was not done after {self.limit} seconds"
        except OSError as problem:
            raise NotCompared(f"cannot run {args[0]}: {problem}") from None
        return done.returncode, done.stdout + done.stderr

    def build(self, source, target):
        """Make the .sc design beside a copy of the export. Returns why there is none, or nothing."""
        script, design, state, log = (beside(target, end) for end in (".solidcraft.json", ".sc", ".state", ".log"))
        mark = self.mark + " " + hashlib.sha256(source.read_bytes()).hexdigest()
        if state.is_file():
            known = state.read_text(encoding="utf-8").split("\n", 1)
            if known[0] == mark and (design.is_file() or known[1]):
                return known[1]
        target.parent.mkdir(parents=True, exist_ok=True)
        for old in (script, design, state, log):
            if old.exists():
                old.unlink()
        shutil.copyfile(source, target)  # the exporter's program writes its notes into the model it reads
        args = [self.exporter, "complete" if self.completes else "emit", target.name, "-o", script.name]
        code, said = self.run(args + (["--solidcraft-cli", self.solidcraft] if self.completes else []), target.parent)
        why = ""
        if code not in (0, 1, 3) or not script.is_file():
            why = "the exporter's program stopped: " + last_line(said)
        else:
            code, more = self.run([self.solidcraft, "run", script.name, "--save", design.name, "--quiet"], target.parent)
            said += "\n" + more
            if code or not design.is_file():
                why = "SolidCraft stopped: " + last_line(more)
                if design.exists():
                    design.unlink()
        log.write_text(said, encoding="utf-8")
        state.write_text(mark + "\n" + why, encoding="utf-8")
        return why


def last_line(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    errors = [line for line in lines if line.lower().startswith("error")]
    return (errors or lines or ["it gave no reason"])[-1]


FIELDS = ("design", "steps", "blocked", "bodies", "matches", "first_problem")


def result(name, target, stopped, cli):
    """One row of results.csv, and whether the design is wrong without a reason in the export."""
    row = dict(zip(FIELDS, (name, 0, 0, "", "not compared", "")))
    try:
        model = read_json(target)
        blocked = list(blocked_steps(model))
        # A step that the exporter replaced by the finished shape is no longer in the timeline.
        row["steps"] = sum(shapes(item) for part in documents(model).values() for item in part.get("timeline") or [])
        row["steps"] += sum(step["number"] is None for step in blocked)
        row["blocked"] = len(blocked)
        if blocked:
            row["first_problem"] = f"{blocked[0]['step']}: {blocked[0]['reason']}"
        if stopped:
            row.update(matches="no", first_problem=stopped)
            return row, False
        bodies, extra, _ = compare(model, beside(target, ".sc"), cli)
        wrong = [f"{body['state']}: {body['name']}" for body in bodies if body["state"] != "right"]
        wrong += [f"extra: {body['name']}" for body in extra]
        row.update(bodies=len(bodies), matches="no" if wrong else "yes")
        if wrong and not blocked:
            row["first_problem"] = wrong[0]
        return row, bool(wrong) and not blocked
    except (NotCompared, AttributeError, KeyError, TypeError, ValueError) as problem:
        row["first_problem"] = row["first_problem"] or one_line(problem)
        return row, False


def write_csv(path, fields, rows):
    with open(path, "w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def read_table(path):
    try:
        with open(path, encoding="utf-8", newline="") as table:
            return {row["design"]: {key: row[key] for key in FIELDS} for row in csv.DictReader(table)}
    except (OSError, KeyError, ValueError) as problem:
        raise NotCompared(f"cannot read {path} as a results.csv: {problem!r}") from None


def worse(before, after):
    for name, old in before.items():
        new = after.get(name)
        if new and old["matches"] == "yes" and new["matches"] != "yes":
            yield f"{name}: it matched Fusion before; now {new['first_problem']}"
        elif new and int(new["blocked"] or 0) > int(old["blocked"] or 0):
            yield f"{name}: {old['blocked'] or 0} steps were blocked before, now {new['blocked']}; first {new['first_problem']}"


def short(text, most=200):
    return text if len(text) <= most else text[:most] + "..."


def run_all(args):
    if not args.exports.is_dir():
        raise NotCompared(f"there is no folder {args.exports}")
    exports, work = args.exports.resolve(), args.work.resolve()
    if work == exports or exports in work.parents or work in exports.parents:
        raise NotCompared("EXPORTS and WORK have to be two separate folders")
    sources = files_in(exports, "*.model.json")
    if not sources:
        raise NotCompared(f"there is no .model.json file in {args.exports}")
    before = read_table(args.before) if args.before else {}
    programs = Programs(args.exporter, find_cli(args.solidcraft_cli), args.timeout)
    rows, silent, stops, targets = [], [], Counter(), []
    first_stop = {}
    for source in sources:
        name = source.relative_to(exports).as_posix()
        target = work / source.relative_to(exports)
        stopped = programs.build(source, target)
        row, quiet = result(name, target, stopped, programs.solidcraft)
        rows.append(row)
        targets.append(target)
        if quiet:
            silent.append(row)
        if stopped:
            stops[stopped] += 1
            first_stop.setdefault(stopped, name)
    order = {"no": 1, "not compared": 2, "yes": 3}
    rows.sort(key=lambda row: (0 if row in silent else order[row["matches"]], row["design"]))
    missing, _ = gaps(work, targets)
    for row in missing:
        row["feature"] = row["kind"]
    top = []
    if silent:
        top.append({"feature": "", "reason": "the rebuilt design is wrong, and the export gives no reason",
                    "steps": len(silent), "designs": len(silent), "example": silent[0]["design"]})
    top += [{"feature": "", "reason": why, "steps": n, "designs": n, "example": first_stop[why]}
            for why, n in stops.most_common()]
    missing = top + missing
    args.found.mkdir(parents=True, exist_ok=True)
    write_csv(args.found / "results.csv", FIELDS, rows)
    write_csv(args.found / "gaps.csv", ("feature", "reason", "steps", "designs", "example"), missing)
    states = Counter(row["matches"] for row in rows)
    print(f"{len(rows)} designs: {states['yes']} match Fusion, {states['no']} don't, {states['not compared']} not compared. "
          f"{sum(int(row['blocked']) for row in rows)} of {sum(int(row['steps']) for row in rows)} steps didn't come over.")
    lost = list(worse(before, {row["design"]: row for row in rows}))
    for row in missing[: 4 if lost else 7]:
        print(short(f"{row['steps']} x {row['feature'] or 'design'}: {row['reason']} (in {row['example']})"))
    for line in lost[:3]:
        print(short("WORSE: " + line))
    if before:
        print(f"{len(lost)} got worse than in {args.before}." if lost else "Nothing got worse.")
    return 1 if lost else 0


def compare_one(args):
    model = read_json(args.model)
    if not str(model.get("schema", "")).startswith("dutchman-export.model/"):
        raise NotCompared(f"{args.model} is not a .model.json file from the exporter")
    report = read_json(args.report) if args.report else None
    if not args.design.is_file():
        raise NotCompared(f"there is no file {args.design}")
    rows, extra, built = compare(model, args.design, find_cli(args.solidcraft_cli))
    states = Counter(row["state"] for row in rows)
    print(f"Bodies: {len(rows)} in Fusion, {built} rebuilt; {states['right']} right, {states['wrong shape']} wrong shape, "
          f"{states['wrong place']} wrong place, {states['missing']} missing, {len(extra)} extra")
    for line in tell(rows, extra, 5):
        print(short(line, 300))
    if report:
        lines = list(dutchman_lines(report))
    else:
        firsts = first_of_each(blocked_steps(model))
        lines = [f"Parts: {len(documents(model))}, {len(firsts)} with a step that didn't come over"]
        for row in firsts:
            step = f" (step {row['number']} of {row['of']})" if row["number"] else ""
            lines.append(f"  {row['part']}: {row['step']}{step}: {row['reason']}")
    for line in lines[:8]:
        print(short(line, 400))
    if len(lines) > 8:
        print(f"  and {len(lines) - 8} more")
    return 0 if states["right"] == len(rows) and not extra else 1


def check_words(args):
    if hasattr(sys.stdout, "reconfigure"):  # a console without a letter of the text shows its code instead of failing
        sys.stdout.reconfigure(errors="backslashreplace")
    if not args.exports.is_dir():
        raise NotCompared(f"there is no folder {args.exports}")
    if args.repo and not args.repo.is_dir():
        raise NotCompared(f"there is no folder {args.repo}")
    names, bodies_there = read_models(args.exports)
    terms = Terms(names, public_words(args.repo) if args.repo else FUSION_WORDS)
    try:
        user = getpass.getuser()
    except (OSError, KeyError, ImportError):
        user = ""
    checked = [(path, *private_things(path, terms, bodies_there, user)) for path in args.files]
    found = [(path, line) for path, said, _ in checked for line in said]
    to_read = [(path, *place) for path, _, there in checked for place in there]
    for path, line in found[:10]:
        print(short(f"Don't send {path}: {line}"))
    if len(found) > 10:
        print(f"and {len(found) - 10} more")
    # All of them, and none cut: nobody can read a place that isn't shown.
    for path, number, line, name in to_read:
        print(f"Read {path}{f', line {number}' if number else ''}: \"{name}\" is also a name in a private design: {line}")
    if found:
        print("Don't send this. Change it and check it again.")
        return 1
    if to_read:
        print(f"Don't send this yet: a person has to read the {len(to_read)} place(s) above first. Nothing else private was found.")
        return 3
    print(f"Nothing private found in {len(args.files)} file(s). They can be sent.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="rebuild and compare every export in a folder")
    for name in ("exports", "work", "found"):
        run.add_argument(name, type=Path)
    run.add_argument("--exporter", required=True, help="the dutchman-export-fusion program")
    run.add_argument("--solidcraft-cli", help="the solidcraft-cli program, when it isn't found by itself")
    run.add_argument("--before", type=Path, help="an older results.csv: name what got worse")
    run.add_argument("--timeout", type=int, default=900, help="seconds for each program and design (default: 900)")
    one = commands.add_parser("one", help="compare one design")
    one.add_argument("model", type=Path)
    one.add_argument("design", type=Path)
    one.add_argument("--solidcraft-cli")
    one.add_argument("--report", type=Path, help="what `dutchman convert --json` printed")
    words = commands.add_parser("words", help="check a text before it is published")
    words.add_argument("exports", type=Path)
    words.add_argument("files", type=Path, nargs="+")
    words.add_argument("--repo", type=Path, help="the clone of the public repository: words in it are not private")
    args = parser.parse_args(argv)
    try:
        return {"run": run_all, "one": compare_one, "words": check_words}[args.command](args)
    except (NotCompared, OSError) as problem:
        said = "Not checked, so don't send anything" if args.command == "words" else "Not compared"
        print(f"{said}: {problem}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
