#!/usr/bin/env python3
"""Check the exports in tests/release before they become public, and the step table beside them.

Fails on a path, an e-mail address, a web address, an id, a key that nobody has looked at yet, a
design that was saved under a name, a step count that differs from the file, or a set that is too
large. It can't recognize a person's or a project's name inside a part name, so read those yourself.
"""
import argparse
import importlib.util
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "tests" / "release"
TABLE = "steps.json"
MAX_BYTES = 3_000_000

spec = importlib.util.spec_from_file_location("check_rebuild", ROOT / "scripts" / "check-rebuild.py")
check_rebuild = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_rebuild)

PRIVATE = {
    "a path": re.compile(r"\b[A-Za-z]:[\\/]|\\\\\w|(?<![\w)*./])~?/\w|\bfile:", re.I),
    "an e-mail address": re.compile(r"[\w.+-]+@[\w-]+\.\w"),
    "a web address": re.compile(r"https?:|\burn:", re.I),
    "an id": re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|\b[0-9a-f]{32,}\b", re.I),
}
# A STEP file names its author and organization in its header. Fusion leaves both empty.
STEP_PEOPLE = re.compile(r"/\* (author|organization) \*/ \((?!''\))")

# Every key of the exports, by the object that holds it. Look at a new key's values before adding it.
MODEL = {"schema", "source", "units", "parameters", "timeline", "bodies", "warnings", "assembly"}
SOURCE = {"app", "app_version", "document"}
PARAMETER = {"name", "kind", "expression", "unit", "quantity", "value"}
BODY = {"name", "visible", "volume_mm3", "mesh_volume_mm3", "mesh_center_mm", "mesh_area_mm2", "edge_without_curve",
        "area_mm2", "center_of_mass_mm", "bounds_mm", "color"}
ASSEMBLY = {"documents", "occurrences", "refusals", "joints"}
OCCURRENCE = {"name", "suppressed", "visible", "grounded", "matrix_mm", "document", "children"}
STEP = {
    # any step
    "id", "name", "kind", "suppressed", "visible", "operation", "body_name", "targets", "bodies", "features", "faces", "edges",
    # sketches and planes
    "plane", "origin", "x_dir", "y_dir", "normal", "standard", "offset_mm", "lines", "arcs", "circles", "points",
    "constraints", "dimensions", "start", "end", "construction", "center", "radius_mm", "sweep_deg", "position", "through",
    "splines", "degree", "knots", "weights", "fit_points", "ellipse", "major", "minor_radius", "conic", "apex", "rho",
    "centerline", "relations", "refs", "part", "why", "value", "expression", "parameter", "driven",
    # extrude, revolve, and sweep
    "sketch", "profiles", "loops", "outer", "curves", "point", "extent", "type", "distance_mm", "distance2_mm",
    "direction", "taper_deg", "taper2_deg", "start_offset_mm", "thin", "thickness_mm", "side", "axis", "entity",
    "angle_deg", "angle2_deg", "symmetric", "path", "curve", "orientation", "twist_deg",
    # holes, fillets, and chamfers
    "hole_type", "positions", "diameter_mm", "tip_angle_deg", "counterbore_diameter_mm", "counterbore_depth_mm",
    "countersink_diameter_mm", "countersink_angle_deg", "thread", "modeled", "designation", "class", "right_handed",
    "body", "hand", "length", "offset", "from",
    "edge_sets", "fillet_type", "radius2_mm", "tangent_chain",
    "reference_flip",
    # combine, delete face, move, and patterns
    "target", "tools", "keep_tools", "heal", "matrix", "parameters", "join", "dir1", "dir2", "count1", "count2",
    "distance1", "distance2", "spacing1", "spacing2",
    # finished shape
    "step_bodies", "step_text",
}


def strings(value, at=""):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield at, key
            yield from strings(inner, f"{at}.{key}")
    elif isinstance(value, list):
        for index, inner in enumerate(value):
            yield from strings(inner, f"{at}[{index}]")
    elif isinstance(value, str):
        yield at, value


def keys(value):
    """The keys of a timeline row, at any depth."""
    if isinstance(value, dict):
        yield from value
        value = list(value.values())
    if isinstance(value, list):
        for inner in value:
            yield from keys(inner)


def unexpected(model):
    """(where, key) for each key that isn't in the lists above."""
    def extra(where, value, allowed):
        yield from ((where, key) for key in value if key not in allowed)

    def occurrences(items):
        for item in items:
            yield from extra("occurrence", item, OCCURRENCE)
            yield from occurrences(item.get("children", []))

    yield from extra("model", model, MODEL)
    yield from extra("source", model["source"], SOURCE)
    for name, allowed in (("parameters", PARAMETER), ("bodies", BODY)):
        for item in model[name]:
            yield from extra(name, item, allowed)
    for row in model["timeline"]:
        yield from ((f"step {row['name']}", key) for key in keys(row) if key not in STEP)
    assembly = model.get("assembly", {})
    yield from extra("assembly", assembly, ASSEMBLY)
    yield from occurrences(assembly.get("occurrences", []))
    for part in assembly.get("documents", {}).values():
        yield from unexpected(part)


def real_steps(model):
    """How many steps SolidCraft must build itself: those that shape a body, and aren't refused,
    suppressed, or stored as finished shape. An assembly is built from its parts."""
    if "assembly" in model:
        return sum(real_steps(part) for part in model["assembly"]["documents"].values())
    return sum(check_rebuild.shapes(row) and row["kind"] != "unsupported" and not row["suppressed"]
               for row in model["timeline"])


def problems_of(model):
    for at, text in strings(model):
        for what, pattern in PRIVATE.items():
            hit = pattern.search(text)
            if hit:
                yield f"{what} at {at or 'the top'}: {text[max(0, hit.start() - 20):hit.end() + 40]!r}"
        if STEP_PEOPLE.search(text):
            yield f"a person or a company in the STEP header at {at}"
    for where, key in dict.fromkeys(unexpected(model)):
        yield f"unexpected key {key!r} in {where}"
    if model["source"]["document"] != "Untitled":
        yield "the design was saved under a name; export it from a new, unsaved design"


def check(folder):
    table = json.loads((folder / TABLE).read_text(encoding="utf-8"))
    files = sorted(folder.glob("*.model.json"))
    names = {path.name.removesuffix(".model.json") for path in files}
    yield from (f"{TABLE}: no file for {name}" for name in sorted(table.keys() - names))
    for path in files:
        name = path.name.removesuffix(".model.json")
        try:
            model = json.loads(path.read_text(encoding="utf-8"))
            yield from (f"{path.name}: {problem}" for problem in problems_of(model))
            steps = real_steps(model)
        except (ValueError, KeyError, TypeError, AttributeError) as problem:
            yield f"{path.name}: cannot read the model: {type(problem).__name__}: {problem}"
            continue
        if table.get(name) != steps:
            yield f"{path.name}: {steps} real steps, but {TABLE} says {table.get(name, 'nothing')}"
    size = sum(path.stat().st_size for path in folder.iterdir())
    if size >= MAX_BYTES:
        yield f"the set takes {size} bytes; keep it under {MAX_BYTES}"


def asset_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def release_names(version):
    """The zip names stay stable: the desktop app selects them by suffix."""
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?", version):
        raise ValueError("expected a release version")
    prefix = f"dutchman-export-fusion-{version}-"
    return {prefix + suffix for suffix in (
        "linux.zip", "windows.zip", "macos.zip", "windows-setup.exe", "macos.dmg")}


def write_checksums(folder, version):
    names = release_names(version)
    present = {p.name for p in folder.iterdir() if p.name != "SHA256SUMS"}
    if present != names:
        raise ValueError(f"release assets differ: missing={sorted(names - present)}, extra={sorted(present - names)}")
    if any(not (folder / name).is_file() or (folder / name).stat().st_size == 0 for name in names):
        raise ValueError("release assets must be nonempty files")
    rows = []
    for name in sorted(names):
        rows.append(f"{asset_digest(folder / name)}  {name}\n")
    (folder / "SHA256SUMS").write_text("".join(rows), encoding="utf-8")


def check_assets(folder, version):
    names = release_names(version)
    present = {p.name for p in folder.iterdir()}
    if present != names | {"SHA256SUMS"}:
        yield "release files must be exactly the three zips, setup executable, disk image, and SHA256SUMS"
    checksums = {}
    try:
        for line in (folder / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
            match = re.fullmatch(r"([0-9a-f]{64})  ([^/\\]+)", line)
            if match is None or match[2] in checksums:
                yield "SHA256SUMS has an invalid or duplicate row"
                return
            checksums[match[2]] = match[1]
    except OSError:
        yield "SHA256SUMS is missing or unreadable"
        return
    if checksums.keys() != names:
        yield "SHA256SUMS must cover every release asset exactly once"
    for name in sorted(names):
        path = folder / name
        if not path.is_file() or path.stat().st_size == 0:
            yield f"missing or empty release asset: {name}"
        else:
            digest = asset_digest(path)
            if checksums.get(name) != digest:
                yield f"checksum mismatch: {name}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", nargs="?", type=Path, default=FOLDER)
    parser.add_argument("--assets", type=Path, help="check built release files instead of model fixtures")
    parser.add_argument("--version", help="release version without v, required with --assets")
    parser.add_argument("--write-checksums", action="store_true")
    args = parser.parse_args(argv)
    if args.assets:
        if not args.version:
            parser.error("--assets needs --version")
        if args.write_checksums:
            write_checksums(args.assets, args.version)
        found = list(check_assets(args.assets, args.version))
    else:
        if args.version or args.write_checksums:
            parser.error("--version and --write-checksums need --assets")
        found = list(check(args.folder))
    print("\n".join([*found, f"Release set: {len(found)} problems"]))
    return int(bool(found))


if __name__ == "__main__":
    sys.exit(main())
