#!/usr/bin/env python3
"""Check exports of Fusion designs outside of Fusion, and check texts before they are published.

  check.py run EXPORTS WORK FOUND --exporter PROGRAM --solidcraft-cli PROGRAM [--before OLD.csv]
      Rebuild every .model.json below EXPORTS in SolidCraft and compare each body with Fusion's own
      numbers: volume, area, and place. Also compares the places of all components, the names, the
      colors, the joints, and what is shown or hidden. Writes results.csv (one row for each design)
      and gaps.csv (one row for each thing that is missing, the most frequent first) into FOUND. The
      exports are never changed: WORK gets a copy of each, its script, its .sc design, and a log. A
      design is built again only when its export or a program changed. With --before, names what got
      worse; the table can be one without the newer columns. A linked folder inside EXPORTS isn't
      followed.

  check.py one MODEL DESIGN [--solidcraft-cli PROGRAM] [--report REPORT] [--all]
      Compare one .sc design with one .model.json and say which body is wrong, what else differs, and
      which step of each part didn't come over first. DESIGN can also come from `dutchman convert`;
      REPORT is what `dutchman convert --json` printed. --all prints every line, not only the first.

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
# Fusion's own volume of a solid with spline faces can be off. A fine mesh of the body shows that, under
# the same conditions as in the exporter's own check (validate.rs).
MESH_SIZE = 5e-5     # how far the built volume may be off the mesh
MESH_STATED = 1e-3   # and the mesh off Fusion's volume
PLACE = 1e-4     # difference in place, as a part of the body's size ...
PLACE_MM = 0.01  # ... or this many millimeters, whichever is larger
BOX_MM = 0.1     # how far a body may reach out of its box in Fusion
TURN = 1e-4      # difference in the direction of an axis, about 0.006 degrees
COLOR = 2        # difference in red, green, or blue, of 255
OPACITY = 0.01   # and in how see-through a body is, of 1
CELL_MM = 5.0
UNPLACED = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0)



class NotCompared(Exception):
    """Why there is nothing to say about the design."""


def read_value(path):
    """Any JSON value in a file."""
    try:
        # A report that PowerShell wrote to a file is UTF-16 or starts with a mark.
        data = Path(path).read_bytes()
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
        return json.loads(text)
    except (OSError, ValueError) as problem:
        raise NotCompared(f"cannot read {path}: {problem}") from None


def read_json(path):
    value = read_value(path)
    if not isinstance(value, dict):
        raise NotCompared(f"{path} is not the file this needs")
    return value


# What the exporter writes in place of a step, or beside one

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


def mirrored(at):
    """Whether a placement shows the mirror image."""
    return (at[0] * (at[5] * at[10] - at[6] * at[9]) - at[1] * (at[4] * at[10] - at[6] * at[8])
            + at[2] * (at[4] * at[9] - at[5] * at[8])) < 0


def occurrences(model):
    """Every placement in Fusion's design that isn't suppressed, with its place in the whole design. "shown" says
    whether it and all around it are shown, "key" is its part, and "holds" whether others stand in it."""
    def walk(rows, parent, path, shown):
        for row in rows or []:
            if row.get("suppressed"):
                continue
            at = compose(parent, row.get("matrix_mm") or UNPLACED)
            where, seen = path + [row.get("name", "?")], shown and row.get("visible") is not False
            yield {"where": "/".join(where), "name": where[-1], "key": row.get("document"), "at": at, "shown": seen,
                   "holds": bool(row.get("children"))}
            yield from walk(row.get("children"), at, where, seen)
    return walk((model.get("assembly") or {}).get("occurrences"), UNPLACED, [], True)


def placed(body, place):
    at = place["at"]
    box = body.get("bounds_mm")
    if box:
        corners = [put(at, [box[(n >> k) & 1][k] for k in range(3)]) for n in range(8)]
        box = [[pick(corner[k] for corner in corners) for k in range(3)] for pick in (min, max)]
    center = body.get("center_of_mass_mm")
    return {"where": place["where"], "name": body.get("name", "?"), "part": place["key"], "at": at,
            "shown": place["shown"], "raw": body, "volume": body.get("volume_mm3"),
            "mesh": body.get("mesh_volume_mm3"), "mesh_area": body.get("mesh_area_mm2"),
            "mesh_center": body.get("mesh_center_mm") and put(at, body["mesh_center_mm"]),
            "area": body.get("area_mm2"), "center": center and put(at, center), "box": box}


def fusion_bodies(model, kind):
    """The bodies Fusion shows, each at its place in the design. `kind` is a key of the model."""
    if "assembly" in model:
        return [placed(body, place) for place in occurrences(model)
                for body in documents(model).get(place["key"], {}).get(kind) or []]
    alone = {"where": "", "key": "part", "at": UNPLACED, "shown": True}
    return [placed(body, alone) for body in model.get(kind) or []]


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
        # SolidCraft lists some open surfaces among the solids: they have an area and no volume. A mesh isn't a
        # surface body in Fusion either, and a body that couldn't be measured has no area.
        return body.get("volume_mm3") is None and body.get("area_mm2") is not None and body.get("measured_by") != "mesh"
    listed, own = result.get("bodies") or [], result.get("surface_bodies") or []
    return [[row(body) for body in listed if not is_surface(body)],
            [row(body) for body in own + [body for body in listed if is_surface(body)]]]


# Side by side

def off(built, wanted):
    if built is None or wanted is None:
        return 0.0 if wanted is None else math.inf
    return abs(built - wanted) / max(abs(wanted), 1e-9)


def middle(body):
    if body["center"]:
        return body["center"]
    return body["box"] and [(a + b) / 2 for a, b in zip(*body["box"])]


def imprecise(wanted, built):
    """Whether a fine mesh of the body shows that only the volume that Fusion states is off."""
    mesh = wanted.get("mesh")
    return bool(mesh and wanted["volume"] and off(built["volume"], wanted["volume"]) > SIZE
                and off(built["volume"], mesh) <= MESH_SIZE and off(mesh, wanted["volume"]) <= MESH_STATED)


def by_mesh(wanted, built, scale):
    """Which of area and center only the fine mesh confirms. The mesh speaks for them when it has the built volume,
    and is as close to Fusion's own numbers as for the volume."""
    if not wanted.get("mesh") or off(built["volume"], wanted["mesh"]) > MESH_SIZE:
        return set()
    found, area, center = set(), wanted.get("mesh_area"), wanted.get("mesh_center")
    if (area and off(built["area"], wanted["area"]) > SIZE and off(built["area"], area) <= MESH_SIZE
            and off(area, wanted["area"]) <= MESH_STATED):
        found.add("area")
    if center and wanted["center"] and built["center"]:
        def far(a, b):
            return max(abs(p - q) for p, q in zip(a, b)) / max(scale, 1e-9)
        if (far(built["center"], wanted["center"]) > SIZE and far(built["center"], center) <= MESH_SIZE
                and far(center, wanted["center"]) <= MESH_STATED):
            found.add("center")
    return found


def volume_off(wanted, built):
    """The difference in volume of a body whose area, center, and box are right."""
    return off(built["volume"], wanted["mesh"] if imprecise(wanted, built) else wanted["volume"])


def apart(wanted, built):
    """(difference in size, how far out of place in mm, whether they are the same)."""
    area, volume = off(built["area"], wanted["area"]), off(built["volume"], wanted["volume"])
    a, b = middle(wanted), middle(built)
    place = math.dist(a, b) if a and b else 0.0
    diagonal = math.dist(*built["box"]) if built["box"] else 0.0
    meshed = by_mesh(wanted, built, diagonal) if wanted["box"] and built["box"] else set()
    if "area" in meshed:
        area = off(built["area"], wanted["mesh_area"])
    if "center" in meshed:
        place = math.dist(wanted["mesh_center"], b)
    # Two different shapes can share volume, area, and center. Fusion's box of a turned part is
    # larger than the body, so the body only has to stay inside.
    out = 0.0
    if wanted["box"] and built["box"]:
        out = max(max(wanted["box"][0][k] - built["box"][0][k], built["box"][1][k] - wanted["box"][1][k], 0.0)
                  for k in range(3))
    # A surface body has no center, only the middle of a box that may be larger than it.
    near = not wanted["center"] or place <= max(PLACE_MM, PLACE * diagonal)
    inside = out <= max(BOX_MM, 1e-3 * diagonal)
    # Only a body that is right in all else can have the better volume.
    if area <= SIZE and near and inside and wanted["center"] and built["center"] and wanted["box"] and built["box"]:
        volume = volume_off(wanted, built)
    size = max(volume, area)
    return size, out if near else max(place, out), size <= SIZE and near and inside


def pieces(wanted, built):
    """One Fusion body can be several separate lumps; SolidCraft makes a body of each."""
    if not wanted["box"] or not wanted["volume"]:
        return []
    low, high = wanted["box"]
    inside = [n for n, body in built.items() if body["box"]
              and all(low[k] - BOX_MM <= body["box"][0][k] and body["box"][1][k] <= high[k] + BOX_MM for k in range(3))]
    whole = {key: sum(built[n][key] or 0.0 for n in inside) for key in ("volume", "area")}
    if len(inside) < 2:
        return []
    if all(off(whole[key], wanted[key]) <= SIZE for key in whole):
        return inside
    return inside if imprecise(wanted, whole) and apart(wanted, as_one([built[n] for n in inside]))[2] else []


def as_one(lumps):
    """Separate lumps as the one body that they are in Fusion."""
    volume = sum(lump["volume"] or 0.0 for lump in lumps)
    known = volume > 0 and all(lump["center"] and lump["volume"] for lump in lumps)
    return {"volume": volume, "area": sum(lump["area"] or 0.0 for lump in lumps),
            "center": [sum(lump["center"][k] * lump["volume"] for lump in lumps) / volume for k in range(3)] if known else None,
            "box": [[pick(lump["box"][side][k] for lump in lumps) for k in range(3)] for side, pick in enumerate((min, max))]}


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
        hits = [n for c in near for n in cells.get(c, ()) if n in left and apart(body, left[n])[2]]
        # Of several equal bodies in one place, the one with its name.
        own = (body["name"], f"{body['name']} (")
        hit = next((n for n in hits if left[n]["name"] == own[0] or left[n]["name"].lstrip('"').startswith(own[1])),
                   hits[0] if hits else None)
        row = {**body, "state": "missing", "built": None}
        rows.append(row)
        if hit is None:
            open_rows.append(row)
        else:
            row.update(state="right", built=left.pop(hit))
    for row in open_rows:
        parts = pieces(row, left)
        if parts:
            row.update(state="right", built={"name": f"{len(parts)} separate bodies",
                                             "volume": sum(left[number]["volume"] or 0.0 for number in parts),
                                             "names": [left[number]["name"] for number in parts]})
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


# What else a person sees: places, names, colors, joints, and what is shown or hidden. Each kind is compared by itself,
# and what one of the programs doesn't say is "not compared", never right.

# What SolidCraft is asked, with the command for it and its settings. None of them changes the design.
QUESTIONS = (("names", "inspect.measure", {"names_only": True}), ("parts", "component.list", {}),
             ("looks", "appearance.list", {}),
             ("joints", "joint.list", {}), ("design", "document.inspect", {"timeline": False}))


def solidcraft_says(design, cli):
    """SolidCraft's answers to QUESTIONS, and why one is missing."""
    with tempfile.TemporaryDirectory(prefix="compare-design-") as folder:
        script, out = Path(folder) / "questions.json", Path(folder) / "answers.json"
        script.write_text(json.dumps({"commands": [{"command": command, "params": settings}
                                                   for _, command, settings in QUESTIONS]}), encoding="utf-8")
        # Without --save, nothing is written but the answers.
        done = subprocess.run([cli, "run", str(script), "--in", str(Path(design).resolve()), "--results", "--quiet",
                               "--allow-errors", "--json-out", str(out)], stdin=subprocess.DEVNULL, capture_output=True,
                              encoding="utf-8", errors="replace")
        if not out.is_file():
            return {}, "SolidCraft did not answer: " + last_line(done.stderr or done.stdout)
        value = read_value(out)
    # A question that an older SolidCraft doesn't know ends the list. The answers before it still count.
    stopped = (value.get("error") or {}) if isinstance(value, dict) else {}
    results = (value.get("results") or []) if isinstance(value, dict) else value
    why = f"SolidCraft did not answer {stopped.get('command', 'this')}: {stopped.get('error', 'it gave no reason')}"
    return dict(zip((name for name, _, _ in QUESTIONS), results)), one_line(why)


class Kind:
    """What came of comparing one kind of thing."""

    def __init__(self):
        self.right, self.wrong, self.unknown, self.notes = 0, [], [], []

    @property
    def state(self):
        return "no" if self.wrong else "not compared" if self.unknown else "yes"

    def cell(self):
        """For the table: yes, no, or not compared, and the first reason."""
        said = self.wrong or self.unknown
        more = f" (and {len(said) - 1} more)" if len(said) > 1 else ""
        return f"{self.state}: {short(one_line(said[0]))}{more}" if said else self.state


class Near:
    """Finds the things near a point without a look at all of them."""

    def __init__(self):
        self.cells = defaultdict(list)

    @staticmethod
    def cell(point):
        return tuple(math.floor(x) for x in point)

    def add(self, point, thing):
        self.cells[self.cell(point)].append((point, thing))

    def at(self, point):
        x, y, z = self.cell(point)
        return [thing for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1)
                for there, thing in self.cells.get((x + i, y + j, z + k), ()) if math.dist(there, point) <= PLACE_MM]


def shared_notes(model):
    """What the export says about the design as a whole."""
    return [str(note) for note in [*(model.get("warnings") or []), *((model.get("assembly") or {}).get("refusals") or [])]]


def called(name, wanted):
    """Whether `name` is `wanted`, or `wanted` with the number it gets when another one has that name."""
    return name == wanted or bool(re.fullmatch(re.escape(wanted) + r" \(\d+\)", name))


def component_name(place, documents_there):
    """What the exporter calls the component of a placement, before a number is added."""
    # A placement that the export left out has no part.
    document = (part_name(place["key"], documents_there.get(place["key"]) or {}) if place["key"] else "").strip()
    document = re.sub(r"(?i)\.ipt$", "", document).strip()
    return (document or place["where"].strip() or "Part") + (" (mirrored)" if mirrored(place["at"]) else "")


# The exporter reads a finished shape through a component of its own, whose bodies then move into the part.
HELPER = re.compile(r"__base_\d+_\d+(?!\w)")


class Sides:
    """The two designs, with what belongs together."""

    def __init__(self, model, rows, answers, why):
        self.model, self.rows, self.answers, self.why = model, rows, answers, why
        self.documents, self.notes = documents(model), shared_notes(model)
        self.places = [{**place, "built": None} for place in occurrences(model) if place["key"] or not place["holds"]]
        self.groups = sum(not place["key"] and place["holds"] for place in occurrences(model))
        self.extra, self.helpers, self.built_groups = [], 0, 0
        # A body of a component has one name there and another one in each placement.
        self.definition = {body["name"]: body["definition"] for body in answers.get("names", {}).get("bodies") or []}
        self.components = {part["id"]: part for part in answers.get("parts", {}).get("components") or []}
        self.owner = {body: number for number, part in self.components.items() for body in part.get("bodies") or []}
        self.built_places_by_id = {}
        self.pair_places()

    def answer(self, name):
        if name not in self.answers:
            raise NotCompared(self.why)
        return self.answers[name]

    def notes_of(self, key):
        """What the export says about the design and about this part, each once."""
        own = (self.documents.get(key) or {}).get("warnings") or []
        return list(dict.fromkeys([*self.notes, *map(str, own)]))

    def built_names(self, row):
        """The names that SolidCraft gives the bodies it built for this one, in their component."""
        built = row["built"]
        return [self.definition.get(name, name) for name in built.get("names") or [built["name"]]]

    def built_places(self):
        inside = defaultdict(list)
        for part in self.components.values():
            for placement in part.get("occurrences") or []:
                inside[placement["parent"]].append((part, placement))

        def helper(part):
            return HELPER.match(part["name"]) and not part.get("bodies") and part["id"] not in inside

        def walk(parent, at, ids, names):
            for part, placement in inside.get(parent, ()):
                if placement["id"] in ids:
                    continue
                if helper(part):
                    self.helpers += 1
                    continue
                columns = placement["transform"]
                own = tuple(columns[column][row] for row in range(3) for column in range(4))
                here = (compose(at, own), ids + [placement["id"]], names + [placement["name"]])
                # A component that only holds others is a group, as in Fusion.
                if part.get("bodies") or all(helper(child) for child, _ in inside.get(part["id"], ())):
                    yield {"at": here[0], "id": placement["id"], "ids": here[1], "where": "/".join(here[2]), "part": part}
                else:
                    self.built_groups += 1
                yield from walk(part["id"], *here)
        return list(walk(0, UNPLACED, [], []))

    def pair_places(self):
        """Give every placement in Fusion the one that SolidCraft has for it."""
        votes = defaultdict(Counter)
        for row in self.rows:
            if row["state"] == "right":
                votes[row["part"], mirrored(row["at"])].update(self.owner[name] for name in self.built_names(row)
                                                               if name in self.owner)
        built = self.built_places()
        self.built_places_by_id = defaultdict(list)
        for place in built:
            self.built_places_by_id[place["id"]].append(place)
        by_component = defaultdict(list)
        for place in built:
            by_component[place["part"]["id"]].append(place)
        # SolidCraft can't mirror a placement: the exporter mirrors the part in its YZ plane, and places that.
        for place in self.places:
            at = place["at"]
            place["wanted"] = tuple(-x if n % 4 == 0 else x for n, x in enumerate(at)) if mirrored(at) else at
        there = {number: Near() for number in by_component}
        for place in built:
            there[place["part"]["id"]].add(put(place["at"], (0, 0, 0)), place)

        def components(place):
            known = votes.get((place["key"], mirrored(place["at"])))
            if known:
                return [known.most_common(1)[0][0]]
            wanted = component_name(place, self.documents)
            return [number for number in by_component if called(self.components[number]["name"], wanted)]
        taken, open_places = set(), []
        for place in self.places:
            place["components"] = components(place)
            hits = [hit for number in place["components"] if number in there
                    for hit in there[number].at(put(place["wanted"], (0, 0, 0)))]
            hit = next((hit for hit in hits if id(hit) not in taken and turned(place["wanted"], hit["at"]) <= TURN), None)
            if hit is None:
                open_places.append(place)
            else:
                taken.add(id(hit))
                place["built"] = hit
        for place in open_places:
            free = [hit for number in place["components"] for hit in by_component.get(number, ()) if id(hit) not in taken]
            if free:
                place["built"] = min(free, key=lambda hit: (moved(place["wanted"], hit["at"]), turned(place["wanted"], hit["at"])))
                taken.add(id(place["built"]))
        self.extra = [place for place in built if id(place) not in taken]


def moved(a, b):
    return math.dist(put(a, (0, 0, 0)), put(b, (0, 0, 0)))


def turned(a, b):
    """The largest difference between the directions of the axes of two placements."""
    return max(math.dist(*([at[row * 4 + column] for row in range(3)] for at in (a, b))) for column in range(3))


def degrees(a, b):
    """The angle between two placements."""
    trace = sum(a[row * 4 + column] * b[row * 4 + column] for row in range(3) for column in range(3))
    return math.degrees(math.acos(max(-1.0, min(1.0, (trace - 1) / 2))))


def left_out(place, notes):
    """The note that says why a placement isn't there."""
    starts = (json.dumps(place["where"], ensure_ascii=False) + ": ", place["where"] + ": missing document")
    said = (f"Occurrence {place['name']}: ", f"placed part {place['name']}: ")
    return next((note for note in notes if note.startswith(starts) or any(prefix in note for prefix in said)), None)


def compare_places(sides, kind):
    sides.answer("parts")
    used = set()
    for place in sides.places:
        built = place["built"]
        if built is None:
            note = left_out(place, sides.notes)
            used.add(note)
            if note:
                kind.unknown.append(f"left out, as the export says: {place['where']}: {note}")
            else:
                kind.wrong.append(f"missing: {place['where']}")
            continue
        far, turn = moved(place["wanted"], built["at"]), turned(place["wanted"], built["at"])
        if far <= PLACE_MM and turn <= TURN:
            kind.right += 1
            continue
        angle = f"turned by {degrees(place['wanted'], built['at']):.3f} degrees" if turn > TURN else ""
        way = f"moved by {number(far)} mm" if far > PLACE_MM else ""
        kind.wrong.append(f"{' and '.join(filter(None, (way, angle)))}: {place['where']}")
    kind.wrong += [f"extra, not in Fusion: {place['where']}" for place in sides.extra]
    # A placement that Fusion didn't give isn't in the model at all, only in a note.
    kind.unknown += [f"not in the export: {note}" for note in dict.fromkeys(sides.notes)
                     if note not in used and any(prefix in note for prefix in ("Occurrence ", "placed part ")) and "timeline item skipped" not in note
                     and re.match(r"(?:[^:]*/)?(?:Occurrence |placed part )", note)]
    if sides.groups and not sides.built_groups:
        kind.notes.append(f"{sides.groups} subassemblies of Fusion are no components in SolidCraft; their parts stand directly in the design")
    if sides.helpers:
        kind.notes.append(f"{sides.helpers} empty components named __base_... are left over from reading finished shapes")


def label(row):
    """A body's name, with its place when it has one."""
    return f"{row['where']}/{row['name']}" if row["where"] else row["name"]


def own_name(name, wanted, taken):
    """Whether `name` is `wanted`, also with the number that SolidCraft and the exporter add when `taken` has that
    name already: "Lid (2)". Without another one of that name, the number is wrong."""
    if name == wanted:
        return True
    return called(name, wanted) and (wanted.casefold() in taken or wanted.casefold() == "root")


def compare_names(sides, kind):
    parts = sides.answer("parts")["components"]
    taken = {part["name"].casefold() for part in parts if part["id"]}  # 0 is the design itself
    done = set()
    for place in sides.places:
        # A part has one component for all its placements, and another one for the mirrored ones.
        part = place["key"], mirrored(place["at"])
        if part in done or place["built"] is None or not place["key"]:
            continue
        done.add(part)
        name, wanted = place["built"]["part"]["name"], component_name(place, sides.documents)
        if own_name(name, wanted, taken):
            kind.right += 1
        else:
            kind.wrong.append(f"component {wanted} is called {name}")
    sides.answer("names")
    everybody = {name.casefold() for name in sides.definition.values()}
    done, unmatched = set(), 0
    for row in sides.rows:
        if row["state"] != "right":
            unmatched += 1  # which body it is was only guessed
            continue
        wanted = row["name"].strip()
        for number, name in enumerate(sides.built_names(row)):
            if name in done:
                continue
            done.add(name)
            component = sides.components.get(sides.owner.get(name), {}).get("name", "")
            # In an assembly the exporter adds the component, "Body1 (Lid)", or a number of its own when a parameter
            # has the name of the body. The further lumps of one body always get a number.
            full = f"{wanted} ({component})"
            if (any(own_name(name, each, everybody) for each in (wanted, full))
                    or re.fullmatch(re.escape(wanted) + r" \(\d+\) " + re.escape(f"({component})"), name)
                    and (number or f"{wanted} ({component})".casefold() in everybody)
                    or number and called(name, wanted)
                    or re.fullmatch(re.escape(wanted) + r"__component_\d+", name)):
                kind.right += 1
            else:
                kind.wrong.append(f"body {label(row)} is called {name}")
    if unmatched:
        kind.unknown.append(f"{unmatched} bodies of Fusion have no body of the same shape in the same place, so their names aren't compared")


def look_in(look):
    """(color, opacity) of a look that SolidCraft lists."""
    text = look["color"].lstrip("#")
    return [int(text[n:n + 2], 16) for n in (0, 2, 4)], look["opacity"]


def same_look(a, b):
    """Whether two looks are the same but for rounding. A color of None isn't known, and isn't compared."""
    colors = a[0] is None or b[0] is None or all(abs(x - y) <= COLOR for x, y in zip(a[0], b[0]))
    return colors and abs(a[1] - b[1]) <= OPACITY


def look_text(look):
    color, opacity = look
    text = "a color that isn't known" if color is None else "#" + "".join(f"{round(x):02x}" for x in color)
    return text if opacity > 1 - OPACITY else f"{text} at {opacity:.0%} opacity"


class Looks:
    """What SolidCraft shows each body with."""

    def __init__(self, sides):
        said = sides.answer("looks")
        self.owner = sides.owner
        self.assigned = {body: look_in(look) for body, look in said["bodies"].items()}
        self.components = {row["component"]: look_in(row["appearance"]) for row in said["components"]}
        self.other, self.faces, self.imported_faces = {}, defaultdict(list), set()
        for look in said["in_design"]:
            for body in [*(look.get("material_bodies") or []), *(look.get("imported_bodies") or [])]:
                self.other[body] = look_in(look)
            self.imported_faces.update(face["body"] for face in look.get("imported_faces") or [])
        for face in said["faces"]:
            self.faces[face["body"]].append((face["point"], look_in(face["appearance"])))

    def of(self, body):
        """The body's own look, then its component's, then the one of its material or its file. None when it has none."""
        return self.assigned.get(body) or self.components.get(self.owner.get(body)) or self.other.get(body)


def compare_colors(sides, kind):
    looks, done = Looks(sides), set()
    about_color = {key: [note for note in sides.notes_of(key) if "color" in note] for key in sides.documents}
    unmatched = 0
    for row in sides.rows:
        if row["state"] != "right":
            unmatched += 1
            continue
        names = [name for name in sides.built_names(row) if name not in done]
        done.update(names)
        if not names:
            continue  # another placement of the same body
        raw, where = row["raw"], label(row)
        if raw.get("kind") == "mesh" or not {"color", "opacity", "face_colors"} & set(raw):
            kind.unknown.append(f"{where}: the export doesn't say its color")
            continue
        wanted = raw.get("color"), raw.get("opacity", 1.0)
        for name in names:
            compare_body_look(kind, where, wanted, name, looks)
        entries = [(point, (entry["color"], entry.get("opacity", 1.0)))
                   for entry in raw.get("face_colors") or [] for point in entry["points_mm"]]
        if len(names) == 1:
            compare_faces(kind, where, entries, names[0], looks, mirrored(row["at"]))
        elif entries:
            kind.unknown.append(f"{where}: the colors of {len(entries)} faces, because it comes over as several bodies")
        part = part_name(row["part"], sides.documents.get(row["part"]) or {})
        for note in about_color.get(row["part"], ()):
            # "Info: Body1: the colors of ...", "Info: Lid: the placed copies of Body1, Body2 show different colors ..."
            if (re.match(rf"(?:Info: |.*: ){re.escape(row['name'])}: ", note)
                    or f"{part}: the placed copies of " in note) and row["name"] in note:
                kind.unknown.append(f"{where}: {note}")
    if unmatched:
        kind.unknown.append(f"{unmatched} bodies of Fusion have no body of the same shape in the same place, so their colors aren't compared")


def compare_body_look(kind, where, wanted, name, looks):
    look = looks.of(name)
    if look is None and (looks.faces.get(name) or name in looks.imported_faces):
        kind.unknown.append(f"{where}: SolidCraft only says the colors of its faces")
    elif look is None and wanted[0] is None and wanted[1] > 1 - OPACITY:
        kind.unknown.append(f"{where}: neither program says its color")
    elif look is None:
        kind.wrong.append(f"{where}: {look_text(wanted)} in Fusion, and no color in SolidCraft")
    elif not same_look(wanted, look):
        kind.wrong.append(f"{where}: {look_text(wanted)} in Fusion, {look_text(look)} in SolidCraft")
    elif wanted[0] is None:
        kind.unknown.append(f"{where}: the export doesn't say its color, only how see-through it is")
    else:
        kind.right += 1


def compare_faces(kind, where, entries, name, looks, flipped):
    """The faces that look other than their body, each known by a point on it in the space of its component."""
    there, used = Near(), set()
    for index, (point, look) in enumerate(looks.faces.get(name, ())):
        there.add(point, (index, look))
    whole, wrong, unsaid = looks.of(name), [], 0
    for point, wanted in entries:
        # The exporter mirrors a mirrored part in its YZ plane.
        hits = there.at([-point[0], *point[1:]] if flipped else point)
        used.update(index for index, _ in hits)
        if not hits and name in looks.imported_faces:
            unsaid += 1  # SolidCraft gives the number of such a face, and no point on it
            continue
        look = max(hits, key=lambda hit: hit[0])[1] if hits else whole
        if look is not None and same_look(wanted, look):
            kind.right += 1
        else:
            wrong.append(f"{look_text(wanted)} in Fusion, {look_text(look) if look else 'no color'} in SolidCraft")
    for text, count in Counter(wrong).items():
        kind.wrong.append(f"{where}: {count} face(s) with {text}")
    if unsaid:
        kind.unknown.append(f"{where}: {unsaid} face(s), because SolidCraft doesn't say where a face with a color from a file is")
    extra = [look for index, (_, look) in enumerate(looks.faces.get(name, ()))
             if index not in used and (whole is None or not same_look(look, whole))]
    if extra:
        kind.wrong.append(f"{where}: {len(extra)} face(s) with a color of their own in SolidCraft, such as {look_text(extra[0])}, and not in Fusion")


# How a side of a joint can lie elsewhere without moving anything else than in Fusion.
ALONG_AXIS = {"revolute", "cylindrical", "pin_slot"}
# "Info: Box/Hinge: AsBuiltJoint timeline item skipped; placements and joints read separately" names every joint in
# Fusion's timeline, whether it comes over or not.
JOINT_ITEM = re.compile(r"Info: (?:.*/)?(?P<name>.*): (?:Joint|AsBuiltJoint) timeline item skipped; .*", re.S)
# Other notes about the whole design that end like the one about a joint that was left out.
NO_JOINT = ("JointOrigin frame: ", "joint origin position and axes: ", "carries no geometry",
            "/Occurrence ", "/placed part ", "suppressed joint skipped", "timeline item skipped")
JOINTS_UNREAD = re.compile(r"Info: .*: its (?:joints|asBuiltJoints) could not be read: ", re.S)
NOTHING_HOLDS = ("the rigid group isn't carried over", "the motion link isn't carried over")


def joint_left_out(note):
    """Whether the note says that a joint of Fusion isn't in SolidCraft, or doesn't do all it does there."""
    if JOINTS_UNREAD.match(note) or any(text in note for text in NOTHING_HOLDS):
        return True
    return (note.startswith("Info: ") and note.endswith("; skipped") and not any(text in note for text in NO_JOINT)
            and (note.startswith("Info: joint ") or "/" in note.split(": ")[1]))


def compare_joints(sides, kind):
    built = defaultdict(list)
    for joint in sides.answer("joints")["joints"]:
        built[joint["name"]].append(joint)
    wanted = (sides.model.get("assembly") or {}).get("joints") or []
    notes = [str(note) for note in sides.model.get("warnings") or []]
    gone = [note for note in dict.fromkeys(notes) if joint_left_out(note)]
    kind.unknown += [f"left out, as the export says: {re.sub('^Info: ', '', note)}" for note in gone]
    for joint in wanted:
        name = joint["name"]
        if not built.get(name):
            if not any(note.startswith(f"Info: joint {json.dumps(name, ensure_ascii=False)}: ") for note in gone):
                kind.wrong.append(f"{name}: it isn't in SolidCraft, and no note says why")
            continue
        differ, unsaid = joint_differences(sides, joint, built[name].pop(0))
        # What the exporter left out of a joint that it did export, such as a limit on one side only.
        unsaid += [note.split(": ", 2)[2] for note in dict.fromkeys(notes)
                   if note.startswith(f"Info: {name}: ") or note.startswith("Info: ") and f"/{name}: " in note
                   and note not in gone and not any(text in note for text in NO_JOINT)]
        kind.wrong += [f"{name}: {text}" for text in differ]
        kind.unknown += [f"{name}: {text}" for text in dict.fromkeys(unsaid)]
        kind.right += not differ and not unsaid
    kind.wrong += [f"{name}: this joint is only in SolidCraft" for name, rest in built.items() for _ in rest]
    # A joint inside a component is called by its path, "Frame:2/Hinge", and "Frame:2/Hinge (2)" when that is taken.
    known = {re.sub(r" \(\d+\)$", "", joint["name"].rsplit("/", 1)[-1]) for joint in wanted} | {
        joint["name"].rsplit("/", 1)[-1] for joint in wanted}
    for note in dict.fromkeys(notes):
        item = JOINT_ITEM.fullmatch(note)
        if item and item["name"] not in known and not any(
                f"/{item['name']}: " in other for other in notes if other != note and "timeline item skipped" not in other):
            kind.wrong.append(f"{item['name']}: this joint of Fusion isn't in the export, and no note says why")


def joint_differences(sides, joint, built):
    """What differs between a joint in the export and SolidCraft's, and what can't be compared."""
    differ, unsaid = [], []
    if built["type"] != joint["type"]:
        return [f"{joint['type']} in Fusion, {built['type']} in SolidCraft"], []
    if built.get("suppressed"):
        differ.append("it is suppressed in SolidCraft")
    for side in ("a", "b"):
        where = joint[side]["occurrence"]
        ids = {place["built"]["id"] for place in sides.places if place["where"] == where and place["built"]}
        there = (built.get(side + "_inside") or [built[side]])[-1]
        if not ids:
            unsaid.append(f"the part {where}, because SolidCraft has no component for it")
        elif there not in ids:
            name = next((each["where"] for each in sides.built_places_by_id.get(there, ())), "another part")
            differ.append(f"it holds {where} in Fusion, {name} in SolidCraft")
        far = axis_differences(joint, side, built)
        (unsaid if far is None else differ).extend([f"SolidCraft doesn't say where side {side} is"] if far is None else far)
    if joint["type"] in ("pin_slot", "planar"):
        unsaid.append("the direction it slides in, because SolidCraft only says its axis")
    limits, values = joint.get("limits") or [], built.get("values") or []
    for index, value in enumerate(values):
        limit, there = limits[index] if index < len(limits) else None, value.get("limits")
        if limit is None and there is None:
            continue
        if limit is None or there is None or any(abs(x - y) > PLACE_MM for x, y in zip(limit, there)):
            unit = value.get("unit", "")
            differ.append(f"{value.get('name', 'value')} limits: {span(limit, unit)} in Fusion, {span(there, unit)} in SolidCraft")
    if len(limits) > len(values):
        unsaid.append("its limits, because SolidCraft doesn't list all of them")
    return differ, unsaid


def span(limit, unit):
    return f"{number(limit[0])} to {number(limit[1])} {unit}" if limit else "none"


def axis_differences(joint, side, built):
    """How the axis of one side lies elsewhere. None when SolidCraft doesn't say where it is."""
    frame = built.get(f"frame_{side}")
    if frame is None:
        return None
    # An as-built joint has one frame for both sides. A rigid joint moves nothing, so it has no axis.
    wanted, name = joint["a" if joint.get("as_built") else side], joint["type"]
    if name == "rigid":
        return []
    found = []
    axis = wanted["z"]
    if name != "ball" and math.dist(axis, frame["z"]) > 2 * TURN:
        cosine = max(-1.0, min(1.0, sum(x * y for x, y in zip(axis, frame["z"]))))
        found.append(f"the axis of side {side} is turned by {math.degrees(math.acos(cosine)):.3f} degrees")
    off = [x - y for x, y in zip(frame["origin"], wanted["point"])]
    along = sum(x * y for x, y in zip(off, axis))
    if name == "ball":
        far = math.hypot(*off)
    elif name in ALONG_AXIS:
        far = math.hypot(*(x - along * y for x, y in zip(off, axis)))
    else:
        far = abs(along) if name == "planar" else 0.0
    # SolidCraft gives side a with the offset across the axis already in it.
    shifted = side == "a" and any(abs(joint.get(key) or 0.0) > 0 for key in ("offset_x", "offset_y"))
    if far > PLACE_MM and not shifted:
        found.append(f"the axis of side {side} is {number(far)} mm away")
    return found


def sketch_items(document):
    """(name, whether Fusion shows it, or None when the item says nothing) of the sketches in a part's steps."""
    for item in document.get("timeline") or []:
        if item.get("suppressed"):
            continue
        if item.get("kind") in ("sketch", "sketch_3d"):
            yield item["name"], item.get("visible")
        elif item.get("kind") == "base_wire":
            for sketch in item.get("sketches") or []:
                if sketch.get("name"):
                    yield sketch["name"], sketch.get("visible", item.get("visible"))


def find_sketch(name, component, free, wanted):
    """SolidCraft's name for a sketch: its own, or with the component behind it, or with the number it gets when the
    name is taken, "Sketch1 2" from the exporter and "Sketch1 (2)" from SolidCraft."""
    tail = f" ({component})" if component else ""
    exact = next((each for each in (name, name + tail) if each in free), None)
    if exact:
        return exact
    numbered = re.compile(re.escape(name) + r"(?: \d+| \(\d+\))" + (f"(?:{re.escape(tail)})?" if tail else ""))
    return next((each for each in free if numbered.fullmatch(each)
                 and (each[: -len(tail)] if tail and each.endswith(tail) else each) not in wanted), None)


def compare_shown(sides, kind):
    design = sides.answer("design")
    sides.answer("parts")
    compare_shown_bodies(sides, kind, {body["name"]: body["visible"] for body in design["bodies"]})
    there = defaultdict(list)
    for sketch in design["sketches"]:
        there[sketch["name"]].append(sketch["visible"])
    # The export only marks the sketches that Fusion hides. Without any mark, it can be too old to know.
    marks = any(shown is False for part in sides.documents.values() for _, shown in sketch_items(part))
    refused = {step["key"] for step in blocked_steps(sides.model)}
    assembled = "assembly" in sides.model
    groups = defaultdict(lambda: ([], set()))  # part, and whether mirrored -> its placements' visibility and components
    for place in sides.places:
        seen, components = groups[place["key"], mirrored(place["at"])]
        seen.append(place["shown"])
        if place["built"]:
            components.add(place["built"]["part"]["id"])
    if not assembled:
        groups["part", False] = [True], {0}
    compared_parts = set()
    for (key, _), (seen, components) in groups.items():
        document = sides.documents.get(key) or {}
        wanted = list(sketch_items(document))
        if wanted and not components:
            kind.unknown.append(f"{len(wanted)} sketches of {part_name(key, document)}, because SolidCraft has no component for it")
        for number in components:
            part = sides.components.get(number) or {}
            compared_parts.add(number)
            compare_sketches(sides, kind, key, wanted, seen, part, there, marks, key in refused)
            compare_planes(kind, part, document, design.get("hidden_origin") or [], any(seen))
    for number, part in sides.components.items():
        if number not in compared_parts:
            kind.wrong += [f"sketch {name}: SolidCraft shows it, and it isn't in Fusion" for name in part.get("sketches") or []
                           if True in there.get(name, ())]
    planes = sum(item.get("kind") == "construction_plane" and not item.get("suppressed")
                 for part in sides.documents.values() for item in part.get("timeline") or [])
    planes += sum(bool(re.fullmatch(r"Info: .*: Construction(?:Axis|Point) skipped; .*", note, re.S)) for note in dict.fromkeys(sides.notes))
    if planes:
        kind.unknown.append(f"{planes} construction planes, axes, and points of Fusion: they don't come over, and the export doesn't "
                            "say whether Fusion shows them")


def compare_shown_bodies(sides, kind, visible):
    unmatched = 0
    for row in sides.rows:
        if row["state"] != "right":
            unmatched += 1
            continue
        lit, where = row["raw"].get("visible"), label(row)
        shown = {visible.get(name) for name in row["built"].get("names") or [row["built"]["name"]]}
        if lit is None and row["shown"]:
            kind.unknown.append(f"body {where}: the export doesn't say whether Fusion shows it")
        elif None in shown:
            kind.unknown.append(f"body {where}: SolidCraft doesn't say whether it shows it")
        elif shown == {bool(lit and row["shown"])}:
            kind.right += 1
        elif any("SolidCraft cannot address it" in note and f"{row['name']}: this body is hidden" in note
                 for note in sides.notes_of(row["part"])):
            kind.unknown.append(f"body {where}: Fusion hides it and SolidCraft shows it, as the export says")
        else:
            kind.wrong.append(f"body {where}: " + ("Fusion shows it, SolidCraft hides it" if lit and row["shown"]
                                                   else "Fusion hides it, SolidCraft shows it"))
    if unmatched:
        kind.unknown.append(f"{unmatched} bodies of Fusion have no body of the same shape in the same place, so nothing says "
                            "whether SolidCraft shows them")


def compare_sketches(sides, kind, key, wanted, seen, part, there, marks, refused):
    """The sketches of one part. `seen` says for each of its placements whether Fusion shows it."""
    free = [name for name in part.get("sketches") or [] if name in there]
    names, gone, lead = {name for name, _ in wanted}, [], ""
    component = part.get("name", "") if part.get("id") else ""
    if component:
        lead = component + "/"
    for name, mark in wanted:
        found = find_sketch(name, component, free, names)
        shows = any(seen) and mark is not False
        if found is None:
            # Nobody misses a sketch that Fusion hides.
            if shows:
                gone.append(name)
            continue
        free.remove(found)
        built = set(there[found])
        if mark is None and not marks and any(seen):
            kind.unknown.append(f"sketch {lead}{name}: the export doesn't say whether Fusion shows it")
        elif len(built) > 1:
            kind.unknown.append(f"sketch {lead}{name}: SolidCraft has several sketches called {found}, and shows some of them")
        elif built == {shows}:
            kind.right += 1
        elif shows and not all(seen):
            # SolidCraft answers for one placement of the part, which can be the hidden one.
            kind.unknown.append(f"sketch {lead}{name}: Fusion hides some placements of its part, and SolidCraft only answers for one")
        else:
            kind.wrong.append(f"sketch {lead}{name}: " + ("Fusion shows it, SolidCraft hides it" if shows
                                                          else "Fusion hides it, SolidCraft shows it"))
    notes = [note for note in sides.notes_of(key) if "skipped" in note or "left out" in note] if gone else []
    named = [name for name in gone if any(name in note and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", note) for note in notes)]
    if refused and gone:
        kind.unknown.append(f"{len(gone)} sketches of {component or 'the part'} aren't in SolidCraft, because steps didn't come over")
    else:
        kind.unknown += [f"sketch {lead}{name}: left out, as the export says" for name in named]
        for name in gone:
            if name not in named:
                kind.wrong.append(f"sketch {lead}{name}: it isn't in SolidCraft, and no note says why")
    kind.wrong += [f"sketch {name}: SolidCraft shows it, and it isn't in Fusion" for name in free if True in there[name]]


def compare_planes(kind, part, document, hidden, seen):
    """Construction geometry that SolidCraft has. The exporter writes none for that of Fusion, but some steps need a plane."""
    names = {item["name"] for item in document.get("timeline") or [] if item.get("kind") == "construction_plane"}
    component = f" ({part['name']})" if part.get("id") else ""
    for name in part.get("construction") or []:
        if name in hidden or not seen:
            continue
        if name in names or component and name.endswith(component) and name[: -len(component)] in names:
            continue  # counted with those of Fusion
        kind.wrong.append(f"construction plane {name}: SolidCraft doesn't hide it, and it isn't in Fusion")


# The columns of results.csv after the bodies, in this order, with how each is compared.
KINDS = {"places": compare_places, "names": compare_names, "colors": compare_colors, "joints": compare_joints,
         "shown": compare_shown}


def compare_kinds(model, design, cli, rows):
    """One Kind for each of KINDS. Nothing here changes what is said about the bodies."""
    found = {name: Kind() for name in KINDS}
    try:
        sides = Sides(model, rows, *solidcraft_says(design, cli))
    except (NotCompared, AttributeError, KeyError, IndexError, TypeError, ValueError) as problem:
        for kind in found.values():
            kind.unknown.append(unreadable(problem))
        return found
    for name, kind in found.items():
        try:
            KINDS[name](sides, kind)
        except (NotCompared, AttributeError, KeyError, IndexError, TypeError, ValueError) as problem:
            kind.unknown.append(unreadable(problem))
    return found


def unreadable(problem):
    return str(problem) if isinstance(problem, NotCompared) else f"a value can't be read: {problem!r}"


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
    noted = [row for row in rows if row["state"] == "right" and imprecise(row, row["built"])]
    for row in noted[:limit]:
        where = f"{row['where']}/{row['name']}" if row["where"] else row["name"]
        yield (f"  note: {where}: right, but the volume that Fusion states is imprecise: a fine mesh of the body is "
               f"{100 * off(row['mesh'], row['volume']):.4f}% off it, and the rebuilt volume "
               f"{100 * off(row['built']['volume'], row['mesh']):.4f}% off the mesh")
    if len(noted) > limit:
        yield f"  and {len(noted) - limit} more notes; --all shows them"
    for body in extra[:limit]:
        yield f"  extra: {body['name']}: {number(body['volume'])} mm3, not in Fusion"
    hidden = max(0, sum(row["state"] != "right" for row in rows) - limit) + max(0, len(extra) - limit)
    if hidden:
        yield f"  and {hidden} more; --all shows them"


def tell_kind(name, kind, limit):
    """What came of one kind, in plain words."""
    counts = f"{kind.right} right, {len(kind.wrong)} wrong, {len(kind.unknown)} not compared"
    yield f"{name.capitalize()}: {counts}" if kind.right or kind.wrong or kind.unknown else f"{name.capitalize()}: none in either design"
    for title, said in (("wrong", kind.wrong), ("not compared", kind.unknown)):
        yield from (f"  {title}: {one_line(line)}" for line in said[:limit])
        if len(said) > limit:
            yield f"  and {len(said) - limit} more {title}; --all shows them"
    yield from (f"  note: {note}" for note in kind.notes)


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


FIRST_FIELDS = ("design", "steps", "blocked", "bodies", "matches", "first_problem")  # what a table of any age has
FIELDS = FIRST_FIELDS + tuple(KINDS)


def state_of(cell):
    """yes, no, or not compared, without the reason. Empty when the table is older than the column."""
    return (cell or "").split(":", 1)[0]


def result(name, target, stopped, cli):
    """One row of results.csv, and whether the design is wrong without a reason in the export."""
    row = {**dict.fromkeys(FIELDS, "not compared"), **dict(zip(FIRST_FIELDS, (name, 0, 0, "", "not compared", "")))}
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
        design = beside(target, ".sc")
        try:
            bodies, extra, _ = compare(model, design, cli)
        except NotCompared:
            row.update(cells(compare_kinds(model, design, cli, [])))
            raise
        row.update(cells(compare_kinds(model, design, cli, bodies)))
        wrong = [f"{body['state']}: {body['name']}" for body in bodies if body["state"] != "right"]
        wrong += [f"extra: {body['name']}" for body in extra]
        row.update(bodies=len(bodies), matches="no" if wrong else "yes")
        if wrong and not blocked:
            row["first_problem"] = wrong[0]
        return row, bool(wrong) and not blocked
    except (NotCompared, AttributeError, KeyError, TypeError, ValueError) as problem:
        row["first_problem"] = row["first_problem"] or one_line(problem)
        return row, False


def cells(kinds):
    return {name: kind.cell() for name, kind in kinds.items()}


def write_csv(path, fields, rows):
    with open(path, "w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def read_table(path):
    try:
        with open(path, encoding="utf-8", newline="") as table:
            return {row["design"]: {**{key: row[key] for key in FIRST_FIELDS}, **{key: row.get(key) or "" for key in KINDS}}
                    for row in csv.DictReader(table)}
    except (OSError, KeyError, ValueError) as problem:
        raise NotCompared(f"cannot read {path} as a results.csv: {problem!r}") from None


def worse(before, after):
    for name, old in before.items():
        new = after.get(name)
        if not new:
            continue
        lost = old["matches"] == "yes" and new["matches"] != "yes"
        if lost:
            yield f"{name}: it matched Fusion before; now {new['first_problem']}"
        elif int(new["blocked"] or 0) > int(old["blocked"] or 0):
            yield f"{name}: {old['blocked'] or 0} steps were blocked before, now {new['blocked']}; first {new['first_problem']}"
        for kind in KINDS:
            now = state_of(new[kind])
            # Without its bodies, a design can't be compared in much else. That isn't a second loss.
            if state_of(old[kind]) == "yes" and (now == "no" or now != "yes" and not lost):
                yield f"{name}: {kind} matched Fusion before; now {new[kind]}"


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
    order = {"no": 1, "not compared": 2, "yes": 4}

    def rank(row):
        if row["matches"] == "yes" and any(state_of(row[kind]) == "no" for kind in KINDS):
            return 3
        return 0 if row in silent else order[row["matches"]]
    rows.sort(key=lambda row: (rank(row), row["design"]))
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
    seen = {kind: Counter(state_of(row[kind]) for row in rows) for kind in KINDS}
    print("Besides the bodies: " + "; ".join(f"{kind} {count['yes']} right, {count['no']} wrong, {count['not compared']} not compared"
                                             for kind, count in seen.items()) + ".")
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
    cli = find_cli(args.solidcraft_cli)
    rows, extra, built = compare(model, args.design, cli)
    states = Counter(row["state"] for row in rows)
    print(f"Bodies: {len(rows)} in Fusion, {built} rebuilt; {states['right']} right, {states['wrong shape']} wrong shape, "
          f"{states['wrong place']} wrong place, {states['missing']} missing, {len(extra)} extra")
    limit = sys.maxsize if args.all else 5
    for line in tell(rows, extra, limit):
        print(short(line, 300))
    kinds = compare_kinds(model, args.design, cli, rows)
    for name, kind in kinds.items():
        for line in tell_kind(name, kind, limit):
            print(short(line, 300))
    if report:
        lines = list(dutchman_lines(report))
    else:
        firsts = first_of_each(blocked_steps(model))
        lines = [f"Parts: {len(documents(model))}, {len(firsts)} with a step that didn't come over"]
        for row in firsts:
            step = f" (step {row['number']} of {row['of']})" if row["number"] else ""
            lines.append(f"  {row['part']}: {row['step']}{step}: {row['reason']}")
    most = len(lines) if args.all else 8
    for line in lines[:most]:
        print(short(line, 400))
    if len(lines) > most:
        print(f"  and {len(lines) - most} more; --all shows them")
    return 0 if states["right"] == len(rows) and not extra and not any(kind.wrong for kind in kinds.values()) else 1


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
    one.add_argument("--all", action="store_true", help="every line, not only the first five of each kind")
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
