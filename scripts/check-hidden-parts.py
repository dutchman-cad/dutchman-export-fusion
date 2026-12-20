#!/usr/bin/env python3
"""Hide parts in synthetic models, save the designs in SolidCraft, and read what is hidden back from the saved .sc.

usage: check-hidden-parts.py EXPORTER SOLIDCRAFT_CLI
"""

import json
import pathlib
import subprocess
import sys
import tempfile
import zipfile

MODELS = pathlib.Path(__file__).resolve().parent.parent / "tests" / "models"


def load(name):
    return json.loads((MODELS / (name + ".json")).read_text(encoding="utf-8"))


def placed(model, *names, visible=False):
    """Set the visibility of these placements, at any level."""
    def walk(items):
        for item in items:
            if item["name"] in names:
                item["visible"] = visible
            walk(item.get("children", []))
    walk(model["assembly"]["occurrences"])
    return model


def with_fillet(model):
    model["assembly"]["documents"]["box"] = load("box_fillet")
    return model


def with_part(name):
    """The assembly with this part in place of the ring, hidden."""
    model = load("assembly_sketch_names")
    part = load(name)
    part["bodies"] = part["bodies"] or [{"name": body, "volume_mm3": 1000.0} for body in ("Seed", "Copy")]
    model["assembly"]["documents"]["ring"] = part
    return placed(model, "ring")


def all_bodies_hidden(model):
    for document in model["assembly"]["documents"].values():
        for body in document["bodies"]:
            body["visible"] = False
    return model


# name, model, how many bodies the design has, how many are hidden, the parts the exporter must name as shown
CASES = [
    ("a hidden part made by a revolve", placed(load("assembly_sketch_names"), "ring"), 2, 1, []),
    ("a hidden part changed by a fillet", placed(with_fillet(load("assembly_sketch_names")), "box"), 2, 1, []),
    ("a hidden part with a mirrored body", with_part("mirror_bodies"), 3, 2, []),
    ("a hidden part with a split body", with_part("split"), 3, 2, []),
    ("a hidden part with two coil bodies", with_part("coil_native"), 3, 2, []),
    ("a hidden subassembly", placed(load("assembly_nested"), "sub"), 2, 2, []),
    ("every copy hidden", placed(load("assembly_instances"), "block", "block2"), 2, 2, []),
    ("every body of the part hidden", all_bodies_hidden(load("assembly_instances")), 2, 2, []),
    ("one of two copies, named body", load("assembly_hidden"), 2, 1, []),
    ("the first of two copies, named body",
     placed(placed(load("assembly_hidden"), "block"), "block2", visible=True), 2, 1, []),
    # Unnamed bodies of one hidden copy: hidden by occurrence path, which the add-in's
    # save step applies (occurrence_visibility), not by a note asking to hide it by hand.
    ("one of two copies, unnamed body", placed(load("assembly_instances"), "block2"), 2, 0, [], 1),
]


def main(exporter, cli):
    failed = 0
    for name, model, bodies, hidden, shown, *rest in CASES:
        paths = rest[0] if rest else None
        with tempfile.TemporaryDirectory() as folder:
            folder = pathlib.Path(folder)
            source, script, design = folder / "m.model.json", folder / "m.solidcraft.json", folder / "m.sc"
            source.write_text(json.dumps(model), encoding="utf-8")
            emitted = subprocess.run([exporter, "emit", source, "-o", script], capture_output=True, text=True, check=True)
            built = subprocess.run([cli, "run", script, "--save", design], capture_output=True, text=True, check=True)
            with zipfile.ZipFile(design) as saved:
                document = json.loads(saved.read("document.json"))
            all_names = {body["name"] for body in json.loads(built.stdout)["bodies"]}
            hidden_names = set((document.get("visibility") or {}).get("hidden_bodies", []))
            named = [line for line in emitted.stderr.splitlines() if "hidden in the design" in line]
            placements = (json.loads(script.read_text(encoding="utf-8")).get("occurrence_visibility") or {}).get("placements", [])
            ok = ((paths is None or len(placements) >= paths) and len(all_names) == bodies and len(hidden_names) == hidden and hidden_names <= all_names
                  and len(named) == len(shown)
                  and all(line.startswith("warning: " + part + ":") for line, part in zip(named, shown)))
            print("ok  " if ok else "FAIL", name, "" if ok else (sorted(all_names), sorted(hidden_names), named, placements))
            failed += not ok
    return failed


if __name__ == "__main__":
    sys.exit(1 if main(*sys.argv[1:3]) else 0)
