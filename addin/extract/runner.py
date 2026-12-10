"""Writes the model next to the export and runs the module program on it."""

import json
import os
import shutil
import subprocess

PROGRAM = "dutchman-export-fusion"
SCRIPT_SUFFIX = ".solidcraft.json"


def model_path_for(script_path):
    """`<design>.solidcraft.json` goes with `<design>.model.json`."""
    base = script_path[: -len(SCRIPT_SUFFIX)] if script_path.endswith(SCRIPT_SUFFIX) else os.path.splitext(script_path)[0]
    return base + ".model.json"


def find_program(environ=None, which=shutil.which):
    env = os.environ if environ is None else environ
    explicit = env.get("DUTCHMAN_EXPORT_FUSION")
    if explicit and os.path.isfile(explicit):
        return explicit
    return which(PROGRAM)


def find_solidcraft_cli(environ=None, which=shutil.which):
    env = os.environ if environ is None else environ
    explicit = env.get("SOLIDCRAFT_CLI")
    if explicit and os.path.isfile(explicit):
        return explicit
    return which("solidcraft-cli")


def _run(args, runner):
    kwargs = {"capture_output": True, "text": True}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # no console window
    return runner(args, **kwargs)


def export_files(model, script_path, runner=subprocess.run, environ=None, which=shutil.which):
    """Write model.json, then emit and (when solidcraft-cli is found) validate.

    Returns a dict: model_path, script_path, emitted, validated (True, False or
    None when it did not run), messages (sentences for the person).
    """
    model_path = model_path_for(script_path)
    with open(model_path, "w", encoding="utf-8") as f:
        json.dump(model, f, indent=2)
        f.write("\n")
    result = {
        "model_path": model_path, "script_path": script_path,
        "emitted": False, "validated": None, "messages": [],
    }
    program = find_program(environ, which)
    if not program:
        result["messages"].append(
            "The model was written, but dutchman-export-fusion was not found, so no SolidCraft script was made. "
            "Install the module in Dutchman (Settings > Modules) or put dutchman-export-fusion on PATH."
        )
        return result
    done = _run([program, "emit", model_path, "-o", script_path], runner)
    if done.returncode != 0:
        result["messages"].append("emit failed: " + (done.stderr or "").strip())
        return result
    result["emitted"] = True
    for line in (done.stderr or "").splitlines():
        if line.strip():
            result["messages"].append(line.strip())
    cli = find_solidcraft_cli(environ, which)
    if not cli:
        result["messages"].append("solidcraft-cli was not found, so the script was not checked.")
        return result
    checked = _run([program, "validate", model_path, script_path, "--solidcraft-cli", cli], runner)
    result["validated"] = checked.returncode == 0
    if checked.returncode != 0:
        result["messages"].append("The script built in SolidCraft does not match the Fusion bodies; see validate output.")
    return result


def design_state(design):
    """Snapshot every body's properties, including non-solid bodies, without saving."""
    from .bodies import _properties
    from .common import items
    bodies = []
    for component in items(design.allComponents):
        for body in items(component.bRepBodies):
            props = _properties(body)
            center = props.centerOfMass
            bodies.append((float(props.volume), float(props.area),
                           (float(center.x), float(center.y), float(center.z))))
    return (design.timeline.markerPosition, design.timeline.count, bodies)


def extract_preserving_design(app, design, extractor=None):
    """ROG and the UI share this guard; errors and cancellation also run it."""
    if extractor is None:
        from .model import extract_design
        extractor = extract_design
    before = design_state(design)
    try:
        return extractor(app, design)
    finally:
        # A second restoration protects callers even if an extractor fails early.
        design.timeline.markerPosition = before[0]
        after = design_state(design)
        if after != before:
            labels = ("timeline marker", "timeline count", "body mass properties")
            changed = [label for label, a, b in zip(labels, before, after) if a != b]
            raise RuntimeError("Export changed the design: " + ", ".join(changed))
