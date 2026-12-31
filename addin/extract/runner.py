"""Writes the model next to the export and runs the module program on it."""

import contextlib
import gc
import glob
import math
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import zipfile
from types import SimpleNamespace

from . import progress

PROGRAM = "dutchman-export-fusion"
SCRIPT_SUFFIX = ".solidcraft.json"
STEPS_SUFFIX = ".steps-to-report.json"  # what write_steps writes


def model_path_for(script_path):
    """`<design>.solidcraft.json` goes with `<design>.model.json`."""
    base = script_path[: -len(SCRIPT_SUFFIX)] if script_path.endswith(SCRIPT_SUFFIX) else os.path.splitext(script_path)[0]
    return base + ".model.json"


ADDIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def find_program(environ=None, which=shutil.which, addin_dir=ADDIN_DIR):
    """DUTCHMAN_EXPORT_FUSION, then the copy install-addin put beside the add-in, then PATH."""
    env = os.environ if environ is None else environ
    explicit = env.get("DUTCHMAN_EXPORT_FUSION")
    if explicit and os.path.isfile(explicit):
        return explicit
    for name in (PROGRAM, PROGRAM + ".exe"):
        beside = os.path.join(addin_dir, "bin", name)
        if os.path.isfile(beside):
            return beside
    return which(PROGRAM)


def installed_solidcraft_clis(environ=None, home=None, root="/"):
    """The places SolidCraft's installers put solidcraft-cli, newest Mac app first."""
    env = os.environ if environ is None else environ
    found = []
    for name, below in (("ProgramFiles", ()), ("ProgramW6432", ()), ("LOCALAPPDATA", ("Programs",))):
        if env.get(name):
            found.append(os.path.join(env[name], *below, "SolidCraft", "solidcraft-cli.exe"))
    apps = []
    for folder in (os.path.join(root, "Applications"), os.path.join(home or os.path.expanduser("~"), "Applications")):
        apps += glob.glob(os.path.join(glob.escape(folder), "SolidCraft*.app", "Contents", "MacOS", "solidcraft-cli"))

    def version(path):
        try:
            with open(os.path.join(os.path.dirname(os.path.dirname(path)), "Info.plist"), encoding="utf-8") as f:
                text = re.search(r"<key>CFBundleShortVersionString</key>\s*<string>([\d.]+)", f.read())
        except (OSError, UnicodeDecodeError):
            return []
        return [int(part) for part in text.group(1).split(".") if part] if text else []

    return found + sorted(apps, key=version, reverse=True)


OLDEST_SOLIDCRAFT = (0, 62, 0)  # the oldest one that builds everything this exporter writes


def solidcraft_places(environ=None, which=shutil.which, installed=None):
    """SOLIDCRAFT_CLI alone when it is set, otherwise the one on PATH and the installed ones."""
    env = os.environ if environ is None else environ
    explicit = env.get("SOLIDCRAFT_CLI")
    if explicit and os.path.isfile(explicit):
        return [explicit]
    places = installed_solidcraft_clis(env) if installed is None else installed
    found = [which("solidcraft-cli")] + [path for path in places if os.path.isfile(path)]
    return list(dict.fromkeys(path for path in found if path))


def find_solidcraft(environ=None, which=shutil.which, installed=None, runner=subprocess.run):
    """The newest SolidCraft found, as (path, name, why it can't be used or None); None when there is none.

    The name carries the version, such as "SolidCraft 0.66.0".
    """
    best = None
    for path in solidcraft_places(environ, which, installed):
        printed, problem = ask_version(path, runner)
        match = re.search(r"(\d+)\.(\d+)\.(\d+)", printed)
        version = tuple(int(part) for part in match.groups()) if match else ()
        rank = (problem is None, version)
        if best is None or rank > best[0]:
            best = (rank, path, problem)
    if best is None:
        return None
    (_, version), path, problem = best
    name = "SolidCraft " + ".".join(map(str, version)) if version else "SolidCraft"
    if problem is None and version and version < OLDEST_SOLIDCRAFT:
        problem = "%s is too old for this exporter. Install SolidCraft %d.%d or newer and export again." % (
            (name,) + OLDEST_SOLIDCRAFT[:2])
    return path, name, problem


def free_script_path(chosen):
    """The script path for the .sc name the person chose: the same name, or the next free `name (2)`.

    Neither the design nor the two files beside it replace anything. The export also makes files and
    folders that begin with the script's name, and deletes some of them, so none may be there either.
    """
    base = chosen
    for suffix in (".sc", SCRIPT_SUFFIX):
        if base.lower().endswith(suffix):
            base = base[: -len(suffix)]
            break
    try:
        there = [name.lower() for name in os.listdir(os.path.dirname(base) or ".")]
    except OSError:
        there = []

    def taken(path):
        ours = (os.path.basename(path) + SCRIPT_SUFFIX + ".").lower()
        return (any(os.path.lexists(path + suffix) for suffix in (".sc", SCRIPT_SUFFIX, ".model.json", STEPS_SUFFIX))
                or any(name.startswith(ours) for name in there))
    free, number = base, 2
    while taken(free):
        free, number = "%s (%d)" % (base, number), number + 1
    return free + SCRIPT_SUFFIX


def written_files(script_path):
    """The names of the files that an export to `script_path` writes and that are there now, apart
    from the finished .sc design."""
    folder, name = os.path.split(os.path.abspath(script_path))
    base = os.path.basename(model_path_for(name))[: -len(".model.json")]
    try:
        return {each for each in os.listdir(folder) if each.startswith((base + ".model.json", base + ".solidcraft.", base + STEPS_SUFFIX))}
    except OSError:
        return set()


def remove_unfinished(script_path, before):
    """Delete what a canceled export wrote. `before` is `written_files` from just before it: none of
    those is touched. Returns the names of those that couldn't be deleted."""
    folder = os.path.dirname(os.path.abspath(script_path))
    for name in written_files(script_path) - before:
        path = os.path.join(folder, name)
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
        except OSError:
            continue  # named below
    return sorted(written_files(script_path) - before)


def design_path_for(script_path):
    """`<design>.sc` beside the script, or the next free `<design> (2).sc`: never a file that exists."""
    base = model_path_for(script_path)[: -len(".model.json")]
    path, number = base + ".sc", 2
    while os.path.lexists(path):
        path, number = "%s (%d).sc" % (base, number), number + 1
    return path


def ask_version(cli, runner=subprocess.run):
    """(what `--version` printed, why this SolidCraft does not start or None)."""
    try:
        done = _run([cli, "--version"], runner)
    except OSError as error:
        return "", "SolidCraft did not start: %s" % (error.strerror or error)
    code = done.returncode
    if code == 0:
        return done.stdout or "", None
    if code & 0xFFFFFFFF in (0xC0000139, 0xC0000135):  # Windows lacks something SolidCraft needs
        return "", "SolidCraft did not start. It needs Windows 10 or newer."
    return "", "SolidCraft did not start (exit code %d). Open SolidCraft once to see why, then export again." % code


def checked_design(script_path, design):
    """Where `complete` saves the design it compares, under the design's own file name."""
    return os.path.join(script_path + ".checked", os.path.basename(design))


def _take_checked(cli, script_path, path, commands):
    """Move the design that `complete` built and compared to `path`, when it was built by this
    SolidCraft from these very commands. Returns what was noted about that build, or None."""
    checked = checked_design(script_path, path)
    if not os.path.isdir(os.path.dirname(checked)):
        return None
    try:
        with open(checked + ".json", encoding="utf-8") as source:
            said = json.load(source)
        if said["cli"] == cli and said["commands"] == commands and os.path.isfile(checked):
            os.replace(checked, path)
            return said
    except (OSError, ValueError, KeyError, TypeError):
        pass
    finally:
        shutil.rmtree(os.path.dirname(checked), ignore_errors=True)
    return None


def _save_hiding(cli, name, script, script_path, path, runner):
    """Build a design with hidden placements. The build tells the placements' ids; the saved design is
    then opened to hide them. Its shapes are in it, so that takes seconds where a second build took as
    long as the first."""
    folder = os.path.dirname(script_path)
    visibility = script["occurrence_visibility"]
    start, end = visibility["fallback_start"], visibility["fallback_end"]
    commands = script["commands"][:start] + script["commands"][end:]

    def run(part, commands, *options):
        part = script_path + part
        with open(part, "w", encoding="utf-8") as target:
            json.dump({"commands": commands}, target)
        return _run([cli, "run", part, *options, "--quiet"], runner, folder)

    checked = _take_checked(cli, script_path, path, commands)
    done = None if checked else run(".build.json", commands, "--save", path, "--results")
    if done and (done.returncode != 0 or not os.path.isfile(path)):
        why = (done.stderr or "").strip().splitlines()
        return None, name + " could not build the design: " + (why[-1] if why else "it gave no reason")
    try:
        results = checked["results"] if checked else json.loads(done.stdout)
        # A command before the hidden steps keeps its place in the list.
        occurrence = lambda index: results[index if index < start else index - (end - start)]["occurrence"]  # noqa: E731
        hides = []
        for hide in visibility["body_hides"]:
            params = dict(hide["params"])
            if "placement" in hide:
                # SolidCraft names the body of a copied placement after the placement's id.
                params["items"] = ['"%s"@occ[%d]' % (body, occurrence(hide["placement"])) for body in params["items"]]
            hides.append({"command": hide["command"], "params": params})
        if visibility["placements"]:
            hides.append({"command": "browser.visibility", "params": {
                "paths": [[occurrence(index)] for index in visibility["placements"]], "visible": False}})
        if not hides:
            return path, _built(name, path)
        with open(path, "rb") as source:
            shown = source.read()
        # Saved under the same name, because SolidCraft names the design after its file.
        done = run(".visibility.json", hides, "--in", path, "--save", path)
        why = (done.stderr or "").strip().splitlines()[-1:] if done.returncode else []
        failed = done.returncode != 0
        if failed:
            with open(path, "wb") as target:
                target.write(shown)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
        failed, why = True, [str(error)]
    if failed:
        return path, name + " built it, but parts that are hidden in Fusion are shown: " + (why[0] if why else "it gave no reason")
    return path, _built(name, path)


MANY_STEPS = 400  # from here on, older SolidCraft versions can't read the names of picked faces and edges


def _built(name, path):
    """The sentence for a saved design. One with many steps loses steps in a SolidCraft older than the one that saved it."""
    said = name + " built it."
    try:
        with zipfile.ZipFile(path) as design:
            steps = len(json.loads(design.read("document.json"))["features"])
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
        return said
    if steps < MANY_STEPS:
        return said
    return said + (f" The design has {steps:,} steps in SolidCraft. With {MANY_STEPS} or more, open it only in the version "
                   "that saved it or a newer one: an older one can lose steps.")


def save_design(script_path, runner=subprocess.run, environ=None, which=shutil.which, installed=None):
    """Build the script in SolidCraft and save the design. Returns (path or None, a sentence for the person)."""
    found = find_solidcraft(environ, which, installed, runner)
    if not found:
        return None, ("SolidCraft was not found, so there is no .sc design yet. Install SolidCraft and export again, "
                      "or set SOLIDCRAFT_CLI to the full path of solidcraft-cli.")
    cli, name, problem = found
    if problem:
        return None, problem + " The script is saved; there is no .sc design yet."
    script_path = os.path.abspath(script_path)
    folder = os.path.dirname(script_path)
    path = design_path_for(script_path)
    try:
        script = {}
        if os.path.isfile(script_path):
            with open(script_path, encoding="utf-8") as source:
                script = json.load(source)
        # `complete` found it to be more than this computer's memory can hold.
        if script.get("not_built"):
            return None, f"There is no .sc design, because {script['not_built']}. The script is saved."
        visibility = script.get("occurrence_visibility")
        if visibility:
            schema = _run([cli, "commands", "--id", "browser.visibility"], runner)
            supports_paths = (schema.returncode == 0 and "paths" in
                              json.loads(schema.stdout).get("input", {}).get("properties", {}))
        else:
            supports_paths = False
        if supports_paths:
            return _save_hiding(cli, name, script, script_path, path, runner)
        if _take_checked(cli, script_path, path, script.get("commands")):
            return path, _built(name, path)
        done = _run([cli, "run", script_path, "--save", path, "--quiet"], runner, folder)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
        return None, name + " could not apply visibility: %s. Export again after checking SolidCraft." % error
    if done.returncode == 0 and os.path.isfile(path):
        return path, _built(name, path)
    why = (done.stderr or "").strip().splitlines()
    return None, name + " could not build the design: " + (why[-1] if why else "it gave no reason")


def _run(args, runner, cwd=None):
    """Run a helper. `cwd` is the script's folder for SolidCraft, which reads a
    script's stored-geometry STEP files relative to its working folder."""
    # Both programs write UTF-8. Windows would read it in its own code page, which has no letter for
    # some of the bytes in "Á", "Í", or a closing curly quote.
    kwargs = {"capture_output": True, "encoding": "utf-8", "errors": "replace"}
    if cwd:
        kwargs["cwd"] = cwd
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # no console window
    return runner(args, **kwargs)


# The program's sentence that nothing was compared starts with this.
NOT_CHECKED = "The steps weren't checked against Fusion"
# What `complete` exits with: every body matches, some differ, or nothing could be compared.
_COMPLETE_RESULTS = {0: True, 1: False, 3: None, 4: True}
# Its 4 means that nothing is wrong, but some finished shapes from Fusion differ slightly. Each has a warning with this.
DIFFERS_SLIGHTLY = " micrometers over"


def slightly_different(model):
    """How many bodies of the design differ slightly: they count neither as matching nor as wrong."""
    documents = (model.get("assembly") or {}).get("documents", {}).values()
    return len({note for part in (model, *documents) for note in part.get("warnings", []) if DIFFERS_SLIGHTLY in note})


def check_sentence(result, model):
    """What the export says about the comparison with Fusion, or None when there was none."""
    if result["validated"] is None:
        return None
    if result["validated"] is False:
        return "SolidCraft rebuilt the script and the bodies do NOT match."
    count = slightly_different(model)
    if not count:
        return "SolidCraft rebuilt the script and the bodies match."
    return f"SolidCraft rebuilt the script and no body is wrong, but {count} finished {'shape' if count == 1 else 'shapes'} from Fusion {'differs' if count == 1 else 'differ'} slightly. The list names {'it' if count == 1 else 'them'}."


def _say(result, stderr):
    for line in (stderr or "").splitlines():
        if line.strip() and line.strip() not in result["messages"]:
            result["messages"].append(line.strip())


def save_model(model, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(model, f, indent=2)
        f.write("\n")


def _complete(program, cli, model, script_path, keep, runner):
    """Write the model beside `script_path` and run `complete` on it. Gives `validated` (as in
    `export_files`), `messages`, and the `model` as the program saved it, or in words why it failed."""
    progress.current().stage(progress.WRITING)
    model_path = model_path_for(script_path)
    save_model(model, model_path)
    done = _run([program, "complete", model_path, "-o", script_path, "--solidcraft-cli", cli,
                 "--keep-design", keep], runner, os.path.dirname(script_path))
    if done.returncode not in _COMPLETE_RESULTS:
        why = (done.stderr or "").strip().splitlines()
        return why[-1] if why else "it gave no reason"
    told = {"messages": []}
    _say(told, done.stderr)
    with open(model_path, encoding="utf-8") as source:
        saved = json.load(source)
    return SimpleNamespace(validated=_COMPLETE_RESULTS[done.returncode], messages=told["messages"], model=saved,
                           check=saved.get("check"))


def _export_files(model, script_path, runner=subprocess.run, environ=None, which=shutil.which, again=None,
                 describing=None):
    """Write model.json, then make the script. With solidcraft-cli, `complete` also compares each
    part with Fusion and brings the parts that differ, or that SolidCraft stops at, over as their
    finished shape.

    `again` (see `reading_again`) reads parts once more in Fusion, without a step that SolidCraft
    refused, so that the steps behind it can stay editable. Without it the first result is the last.

    `describing` (see `reading_steps`) gives the descriptions of the steps that didn't stay editable. They
    are written to a file of their own beside the script.

    Returns a dict: model_path, script_path, emitted, validated (True, False or
    None when nothing was compared), messages (sentences for the person).
    """
    progress.current().stage(progress.WRITING)
    script_path = os.path.abspath(script_path)
    model_path = model_path_for(script_path)
    from . import tidy_names
    given = tidy_names.tidy(model)
    save_model(model, model_path)
    result = {
        "model_path": model_path, "script_path": script_path,
        "emitted": False, "validated": None, "messages": [],
    }
    if model.get("error"):
        result["messages"].append(model["error"])
        return result
    program = find_program(environ, which)
    if not program:
        result["messages"].append(
            "The model was written, but dutchman-export-fusion was not found, so no SolidCraft script was made. "
            "Reinstall the add-in through Dutchman, or run dutchman-export-fusion install-addin from the downloaded folder, then restart Fusion."
        )
        return result

    found = find_solidcraft(environ, which, runner=runner)
    cli, _, problem = found if found else (None, None, None)
    unchecked = None
    if not found:
        unchecked = NOT_CHECKED + ", because solidcraft-cli was not found."
    elif problem:
        unchecked = NOT_CHECKED + ". " + problem
    else:
        design = design_path_for(script_path)
        # The program saves its own result in the model's file, and another run needs what was read.
        source = json.loads(json.dumps(model)) if again is not None else None
        began = time.monotonic()
        done = _complete(program, cli, model, script_path, checked_design(script_path, design), runner)
        took = time.monotonic() - began
        if not isinstance(done, str):
            result.update(emitted=True, validated=done.validated, messages=done.messages)
            model.clear()
            model.update(done.model)
            from . import describe
            describe.learn(model)
            if again is not None and done.check:
                from .second_look import look_again

                def complete(changed, path):
                    # SolidCraft names a design after its file, so it has the same name there.
                    tried = _complete(program, cli, changed, path, checked_design(path, design), runner)
                    return None if isinstance(tried, str) else tried
                look_again(result, model, source, lambda asks: tidy_names.tidy_versions(again(asks), given),
                           complete, took)
            write_steps(result, model, describing)
            if result["validated"] is False:
                result["messages"].append("The script built in SolidCraft does not match the Fusion bodies.")
            return result
        unchecked = NOT_CHECKED + ", because the check failed: " + done
    # The script of a failed check may be half done: this writes the plain one.
    done = _run([program, "emit", model_path, "-o", script_path], runner)
    if done.returncode != 0:
        result["messages"].append("emit failed: " + (done.stderr or "").strip())
        return result
    result["emitted"] = True
    with open(model_path, encoding="utf-8") as saved:
        model.update(json.load(saved))
    _say(result, "\n".join(line for line in (done.stderr or "").splitlines() if NOT_CHECKED not in line))
    result["messages"].append(unchecked)
    # Without a check these are the steps that the exporter itself refused.
    write_steps(result, model, describing)
    return result


def export_files(model, script_path, runner=subprocess.run, environ=None, which=shutil.which, again=None,
                 describing=None):
    from . import try_log
    for key, part in try_log.parts(model).items():
        for record in part.get("tries", []):
            record["part"] = key
    result = _export_files(model, script_path, runner, environ, which, again, describing)
    for part in try_log.parts(model).values():
        try_log.finish([record for record in part.get("tries", []) if record.get("pending")],
                       "not reached", "no SolidCraft to check with" if result["validated"] is None
                       else "a newer reading took its place")
    try_log.sync(model)
    result["messages"].extend(try_log.summaries(model))
    save_model(model, result["model_path"])
    return result


def measure_body(body):
    """((volume, area, center) in cm, the mass properties they come from or None) of one body."""
    from .bodies import _properties
    try:
        if getattr(body, "isSolid", True) is False:
            # Its mass properties didn't show a trim that was undone in a real Fusion. Its area does.
            return (0.0, float(body.area), (0.0, 0.0, 0.0)), None
        props = _properties(body)
        center = props.centerOfMass
        return (float(props.volume), float(props.area),
                (float(center.x), float(center.y), float(center.z))), props
    except Exception:
        # A consistently unreadable body cannot supply a mass comparison;
        # extraction records its named diagnostic in the model.
        return (0.0, 0.0, (0.0, 0.0, 0.0)), None


def body_label(component, body):
    """(part name, body name), as the notes name a body."""
    return str(getattr(component, "name", "a part")), str(getattr(body, "name", "a body"))


def design_bodies(design, keep=lambda component: True):
    """(part name, body name, mass properties) of every body, including non-solid ones."""
    from .common import items
    return [(*body_label(component, body), measure_body(body)[0])
            for component in filter(keep, items(design.allComponents)) for body in items(component.bRepBodies)]


def design_state(design):
    """Snapshot the timeline and every body's properties without saving."""
    from .common import timeline_of
    bodies = [measured for _, _, measured in design_bodies(design)]
    timeline = timeline_of(design)
    return (timeline.markerPosition, timeline.count, bodies)


def _number(value):
    return f"{value:,.2f}" if abs(value) >= 100 else f"{value:.4g}"


def how_much(before, after):
    """In what two measurements of one body differ, and by how much, or None."""
    found = []
    for label, unit, factor, allowed, old, new in (
            ("volume", "mm3", 1000, _MASS_REL_TOL, before[0], after[0]),
            ("area", "mm2", 100, _AREA_REL_TOL, before[1], after[1])):
        if not math.isclose(old, new, rel_tol=allowed, abs_tol=0.0):
            found.append(f"{label} {_number(old * factor)} to {_number(new * factor)} {unit}"
                         + (f", {100 * (new - old) / abs(old):+.3g}%" if old else ""))
    if not all(math.isclose(u, v, rel_tol=0.0, abs_tol=_center_tolerance(before))
               for u, v in zip(before[2], after[2])):
        found.append(f"center of mass moved by {math.dist(before[2], after[2]) * 10:.3g} mm")
    return "; ".join(found) or None


def body_changes(before, after):
    """(part name, body name, what changed) of each body that differs between two results of
    design_bodies. Bodies are paired by their names, so one that came or went shifts no other."""
    left = {}
    for part, body, measured in after:
        left.setdefault((part, body), []).append(measured)
    changed = []
    for part, body, measured in before:
        same = left.get((part, body))
        if not same:
            changed.append((part, body, "removed"))
            continue
        at = next((i for i, other in enumerate(same) if _same_bodies([measured], [other])), 0)
        how = how_much(measured, same.pop(at))
        if how:
            changed.append((part, body, how))
    return changed + [(part, body, "added") for (part, body), rows in left.items() for _ in rows]


_BODIES_NAMED = 5


def name_changes(changed):
    """The bodies of body_changes in words, or None without any."""
    if not changed:
        return None
    more = len(changed) - _BODIES_NAMED
    return ", ".join(f"body {body} of part {part} ({how})" for part, body, how in changed[:_BODIES_NAMED]) + (
        f", and {more} more" if more > 0 else "")


def changed_bodies(before, after):
    """What to call the bodies that differ between two results of design_bodies, or None."""
    return name_changes(body_changes(before, after))


def recompute(design):
    """Roll the timeline one step back and forward, as the export does, so every body is measured
    on recomputed geometry. The marker ends where it was; a design with nothing in its timeline
    before the marker is left alone."""
    from .common import timeline_of
    timeline = timeline_of(design)
    marker = timeline.markerPosition
    if marker:
        timeline.markerPosition = marker - 1
        timeline.markerPosition = marker


_MASS_REL_TOL = 1e-5
# Fusion integrates the area of curved faces less exactly than the volume, and less exactly again
# after a roll: up to 1.4e-5 for 36 bodies of a large assembly whose volumes and centers stayed.
_AREA_REL_TOL = 1e-4


def _center_tolerance(body):
    # Volume is in cm3; use the baseline body's characteristic length in cm.
    return max(1e-7, _MASS_REL_TOL * abs(body[0]) ** (1 / 3))


def _same_bodies(a, b):
    # Fusion roll/restore recomputation has shown relative volume noise 4.4e-7,
    # area noise 1.4e-5, and COM coordinate noise 6e-8 / 2.8e-7 / 8.1e-8.
    # Allow mass-property noise and scale COM tolerance to the body's size,
    # retaining the absolute floor for tiny and zero-volume bodies.
    return len(a) == len(b) and all(
        math.isclose(x[0], y[0], rel_tol=_MASS_REL_TOL, abs_tol=0.0)
        and math.isclose(x[1], y[1], rel_tol=_AREA_REL_TOL, abs_tol=0.0)
        and all(math.isclose(u, v, rel_tol=0.0, abs_tol=_center_tolerance(x))
                for u, v in zip(x[2], y[2])) for x, y in zip(a, b))


_POSES = ("rotationValue", "slideValue", "primarySlideValue", "secondarySlideValue",
          "pitchValue", "rollValue", "yawValue")


def joint_poses(design):
    """Every joint's current position. Rolling the timeline back puts posed joints to rest."""
    from .common import items
    poses = []
    for component in items(getattr(design, "allComponents", None)):
        for joint in items(getattr(component, "joints", None)):
            try:
                motion = getattr(joint, "jointMotion", None)
            except RuntimeError:
                continue  # Fusion doesn't give this joint's motion, so there is no position to put back
            for name in _POSES:
                try:
                    poses.append((joint, name, float(getattr(motion, name))))
                except (AttributeError, RuntimeError, TypeError):
                    continue  # this kind of joint has no such motion
    return poses


def restore_joint_poses(poses):
    """Put back each position that changed. Returns the names of the joints it could not move."""
    stuck = []
    for joint, name, value in poses:
        try:
            motion = joint.jointMotion
            if abs(float(getattr(motion, name)) - value) > 1e-9:
                setattr(motion, name, value)
        except (AttributeError, RuntimeError, TypeError):
            stuck.append(str(getattr(joint, "name", "a joint")))
    return sorted(set(stuck))


def placements(design):
    """Where every occurrence stands, including a move that was never captured in the timeline."""
    from .common import items
    found = []
    root = getattr(design, "rootComponent", None)
    for occurrence in items(getattr(root, "allOccurrences", None)):
        try:
            matrix = occurrence.transform2
            found.append((occurrence, matrix, list(matrix.asArray())))
        except (AttributeError, RuntimeError, TypeError):
            continue
    return found


def _moved(occurrence, cells):
    return any(abs(a - b) > 1e-9 for a, b in zip(occurrence.transform2.asArray(), cells))


def _level(occurrence):
    """How deep an occurrence sits: 0 at the top. Fusion joins the names on the way down with "+"."""
    return str(getattr(occurrence, "fullPathName", "")).count("+")


def restore_placements(before):
    """Put back each occurrence that moved. Returns the names of those that still stand elsewhere.

    A subassembly takes its parts along, so the outer ones go first. Parts in a rigid group or a
    joint can move each other too: everything is checked again after each round.
    """
    order = sorted(before, key=lambda row: _level(row[0]))
    for _ in range(4):
        changed = False
        for occurrence, matrix, cells in order:
            try:
                if _moved(occurrence, cells):
                    occurrence.transform2 = matrix
                    changed = True
            except (AttributeError, RuntimeError, TypeError):
                continue  # named below if it still stands elsewhere
        if not changed:
            break
    return displaced(order)


def displaced(before):
    """The names of the occurrences that don't stand where they did."""
    names = []
    for occurrence, _, cells in before:
        try:
            if _moved(occurrence, cells):
                names.append(str(occurrence.name))
        except (AttributeError, RuntimeError, TypeError):
            names.append(str(getattr(occurrence, "name", "a component")))
    return sorted(set(names))


def posed_off(poses):
    """The names of the joints whose position differs from the one saved in `poses`."""
    names = []
    for joint, name, value in poses:
        try:
            if abs(float(getattr(joint.jointMotion, name)) - value) > 1e-9:
                names.append(str(getattr(joint, "name", "a joint")))
        except (AttributeError, RuntimeError, TypeError):
            names.append(str(getattr(joint, "name", "a joint")))
    return sorted(set(names))


def _modified(app):
    """Whether Fusion marks the open document as having unsaved changes; None when it can't say."""
    try:
        return bool(app.activeDocument.isModified)
    except (AttributeError, RuntimeError, TypeError):
        return None


def restore_marker(design, marker, count):
    """Put the timeline position slider back at `marker`. Returns None, or what to tell the user."""
    from .common import timeline_of
    timeline = timeline_of(design)

    def at():
        try:
            return timeline.markerPosition
        except RuntimeError:
            return None

    def put():
        timeline.markerPosition = marker

    # Setting the position can fail where moving to the end still works.
    for move in (put, put) + ((lambda: timeline.moveToEnd(),) if marker == count else ()):
        try:
            move()
        except (AttributeError, RuntimeError):
            continue
        if at() == marker:
            return None
    now = at()
    where = "Its position can't be read now" if now is None else f"It's now at position {now}"
    return (f"{UNRESTORED_MARKER} {where}; it was at position {marker} of {count}. "
            "Drag the timeline position slider back to where it was.")


RECOMPUTED = "Fusion recomputed"

LINKED_ASKS = "Fusion may ask to save linked designs."
LINKED_MODIFIED = (LINKED_ASKS + " The export changed nothing in them, it only moved their timelines back and "
                   "forward. Choose \"Don't save\" for these: {}.")
LINKED_UNRESTORED = LINKED_ASKS + " The export couldn't leave these as they were: {}. Choose \"Don't save\" for them."
LINKED_CHECK = LINKED_ASKS + " These already had unsaved changes before the export, so check them yourself: {}."
LINKED_UNDO = " The export couldn't leave these as they were: {}. Use Undo in Fusion."

LINKED_QUESTION = ("Open linked designs to read their editable steps?\n\n"
                   "Fusion may recompute the linked designs in memory, and this design with them. Save your own "
                   "changes first. The message at the end of the export says what to do if Fusion asks to "
                   "save.\n\n"
                   "Choose No to export without opening them.")


def has_linked(design):
    """Whether any part of the design comes from another design."""
    from .common import items
    root = getattr(design, "rootComponent", None)
    return any(getattr(occurrence, "isReferencedComponent", False)
               for occurrence in items(getattr(root, "allOccurrences", None)))


def _advice(was_modified):
    return ("Close this design without saving." if was_modified is False else
            "It had unsaved changes before the export. Check it yourself and use Undo in Fusion.")


def _first_roll(changed, was_modified, more=""):
    return (f"{RECOMPUTED} this design when the export first rolled its timeline: {changed}.{more} "
            f"{_advice(was_modified)}")


def _changed_by_linked(design, named, marker, count, places, poses, was_modified):
    """The warning when reading the linked designs left the assembly different, else None."""
    from .common import timeline_of
    try:
        what = [changed_bodies(named, design_bodies(design))]
        timeline = timeline_of(design)
        if (timeline.markerPosition, timeline.count) != (marker, count):
            what.append("the timeline")
        moved = sorted(set(displaced(places) + posed_off(poses)))
        if moved:
            what.append("the position of " + ", ".join(moved))
        what = "; ".join(filter(None, what))
    except Exception as exc:
        what = f"it can't be checked: {exc}"
    if not what:
        return None
    return (f"{RECOMPUTED} this design while the linked designs were read: {what}. The export was read before that. "
            f"{_advice(was_modified)}")


def _note_recomputed(design, model):
    """Give each body row the numbers that Fusion has for the body now, where they changed while the linked
    designs were read. A finished shape can be the new one: Fusion computes an outdated part when it writes it."""
    from . import units
    from .bodies import _bounds
    from .common import items
    try:
        named = {}
        for component in items(design.allComponents):
            named.setdefault(str(component.name), []).append(component)
        for part in ((model.get("assembly") or {}).get("documents") or {}).values():
            found = named.get(str(part.get("source", {}).get("document")), [])
            if len(found) != 1:
                continue
            for row in part.get("bodies", []):
                same = [body for body in items(found[0].bRepBodies) if str(body.name) == row.get("name")]
                if len(same) != 1 or "volume_mm3" not in row:
                    continue
                now, props = measure_body(same[0])
                before = (row["volume_mm3"] / units.CM3_TO_MM3, row["area_mm2"] / units.CM2_TO_MM2,
                          tuple(value / 10 for value in row["center_of_mass_mm"]))
                if props is None or not how_much(before, now):
                    continue
                row["recomputed"] = {"volume_mm3": now[0] * units.CM3_TO_MM3, "area_mm2": now[1] * units.CM2_TO_MM2,
                                     "center_of_mass_mm": [units.cm_to_mm(value) for value in now[2]]}
                box = _bounds(same[0])
                if box:
                    row["recomputed"]["bounds_mm"] = box
    except Exception:
        return  # the body is compared with what Fusion said first


MODIFIED = ("Nothing in this design changed. Fusion only marks it as modified because the export "
            "rolled its timeline back and forward, so you can close it without saving.")


class ExportStopped(Exception):
    """The export left the timeline position slider, parts, or joints somewhere it couldn't put back."""

    def __init__(self, cause, moved, marker_note=None):
        self.cause = cause
        self.moved = moved
        self.marker_note = marker_note
        lines = [f"The export stopped: {cause}"]
        if marker_note:
            lines.append(marker_note)
        if moved:
            lines.append(UNRESTORED + ", ".join(moved))
        super().__init__("\n".join(lines))


UNRESTORED = "The export moved these joints or components and could not put them back; undo in Fusion to restore them: "
UNRESTORED_MARKER = "The export moved the timeline position slider and could not put it back."


def expand_groups(timeline):
    """Open the closed groups of the timeline, whose steps Fusion doesn't list. Returns those it
    opened. One that stays closed is refused by name where the timeline is read."""
    from .common import items
    opened = []
    for group in items(getattr(timeline, "timelineGroups", None)):
        try:
            if group.isCollapsed:
                group.isCollapsed = False
                opened.append(group)
        except (AttributeError, RuntimeError):
            continue
    return opened


def collapse_groups(opened):
    """Close the groups again. Returns the names of those that stay open."""
    stuck = []
    for group in reversed(opened):
        try:
            group.isCollapsed = True
        except (AttributeError, RuntimeError):
            stuck.append(str(getattr(group, "name", "a group")))
    return sorted(stuck)


def let_go(error=None):
    """Free every Fusion object that reading a design left behind, while its document is still open.

    Python keeps objects that refer to each other until it next looks for them, and an error keeps
    all that its functions held. Fusion ends when such an object is freed after its document was
    closed, so this has to run before anybody can close it.
    """
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        traceback.clear_frames(error.__traceback__)  # the lines stay readable, only the values go
        error = error.__cause__ or error.__context__
    gc.collect()


def _may_have_linked(design):
    """As `has_linked`. True when that can't be read."""
    try:
        return has_linked(design)
    except Exception:
        return True


def _has_bodies(design):
    """Whether the export can have a body to store. True when that can't be read."""
    from .common import items
    try:
        return any(items(component.bRepBodies) for component in items(design.allComponents))
    except Exception:
        return True


def extract_preserving_design(app, design, extractor=None, open_linked=False, first=True):
    """ROG and the UI share this guard; errors and cancellation also run it.

    `open_linked` then opens linked designs for their steps, after the assembly has been read and
    found unchanged. An `extractor` of the caller's own gets the list for that as `later`.
    `first` is False for another look at a design that was read before.
    """
    from . import describe, on_screen, scratch, stray
    from .common import timeline_of
    # A linked design is read by a run of its own inside the export's. That one uses the export's
    # scratch document and leaves opening, closing, and the notes to it.
    outer = scratch.current()
    timeline = timeline_of(design)
    was_modified = _modified(app)
    stray.forget()
    if outer is None and first:
        describe.begin()
    # Where everything stands is noted before anything is touched: opening a group can already undo a
    # move that was never captured, and then nothing would show that a part had stood elsewhere.
    stands = joint_poses(design), placements(design)
    if outer is None:
        on_screen.take(design)  # the first roll, or opening a group, can already change a body
    # Positions in the timeline count the steps of open groups only, so the groups are open for the
    # whole export: every position below means the same.
    opened = expand_groups(timeline)
    stuck, elsewhere, failed = [], [], None
    session = outer or scratch.Session(app)
    try:
        with contextlib.nullcontext() if outer else session:
            if outer is None:
                # Opened before the first roll of a timeline, and never later. Linked designs can
                # have bodies to store when the assembly has none.
                if _may_have_linked(design) or _has_bodies(design):
                    session.open()
                session.seal()
            session.strayed = False
            model = _extract_guarded(app, design, extractor, open_linked, was_modified, stands, outer is None)
            if outer is not None and session.strayed:
                raise RuntimeError("Fusion couldn't make it the active document again")
    except Exception as exc:
        failed = exc
    except scratch.Lost as lost:
        if outer is not None:
            raise  # nothing inside the export may take this for one design's failure
        failed = ExportStopped(str(lost), [])
    except progress.Canceled as canceled:
        failed = canceled
    finally:
        stuck = collapse_groups(opened)
        if opened:
            # Closing a group can undo such a move once more.
            elsewhere = put_back(*stands)
        stray.forget()
        if outer is None:
            on_screen.forget()
        opened = timeline = stands = None
        let_go(failed or sys.exc_info()[1])
    notes = [] if outer is not None else session.notes
    if failed is None and isinstance(model, dict) and notes:
        model.setdefault("warnings", []).extend(notes)
    if failed is not None:
        try:
            if isinstance(failed, progress.Canceled) and not elsewhere:
                failed.notes += [note for note in notes if note == scratch.LEFT_OPEN]
                raise failed
            if not elsewhere and not notes:
                raise failed
            # No model comes back to hold these names and notes, so the error has to say them.
            known = isinstance(failed, ExportStopped)
            said = [*([failed.marker_note] if known and failed.marker_note else []), *notes]
            raise ExportStopped(failed.cause if known else failed,
                                sorted({*elsewhere, *(failed.moved if known else ())}),
                                "\n".join(said) or None) from failed
        finally:
            failed = None  # an error that its own function still holds is freed too late (see let_go)
    if stuck and isinstance(model, dict):
        model.setdefault("warnings", []).append(
            f"Info: the export opened these timeline groups and couldn't close them again: {', '.join(stuck)}")
    if elsewhere and isinstance(model, dict):
        model.setdefault("warnings", []).append(
            f"Closing the timeline groups moved these in the open design, and they couldn't be put back: "
            f"{', '.join(elsewhere)}. Undo in Fusion to bring them back.")
    return model


def reading_again(app, design, open_linked=False):
    """What `export_files` takes as `again`: it reads parts of `design` once more, behind the same guard as
    the first reading. Its caller names the parts and the steps to do without (see second_look.py)."""
    document = getattr(app, "activeDocument", None)

    def again(asks):
        if getattr(app, "activeDocument", None) != document:
            raise RuntimeError("another document is active now")

        def read(app, design, later=None):
            from .model import extract_design
            return extract_design(app, design, later=later, again=asks)
        return extract_preserving_design(app, design, read, open_linked, first=False)
    return again


def references(design, document):
    """The references to linked designs that the occurrences of `design` show."""
    from . import linked
    from .common import items
    found = linked.References(document)
    # A design inside another linked one gives no reference here; `find` looks for it in the document's list.
    for occurrence in items(getattr(design.rootComponent, "occurrences", None)):
        try:
            found.note(occurrence, occurrence.component)
        except RuntimeError:
            continue
    return found


def reading_steps(app, design, open_linked=False):
    """What `export_files` takes as `describing`: it describes steps of `design`, behind the same guard as
    the first reading (see describe.py). `open_linked` then opens the linked designs that have such steps.
    What the user should know about those goes to `notes`."""
    document = getattr(app, "activeDocument", None)

    def describing(model, notes):
        from . import describe, linked
        if getattr(app, "activeDocument", None) != document:
            raise RuntimeError("another document is active now")
        report = describe.Report(app, model, progress.current().check)
        if any(describe.wanted(design, model)):
            def read(app, design, later=None):
                report.read(design)
                return {"warnings": []}
            told = extract_preserving_design(app, design, read, first=False)
            if told.get("error"):
                raise RuntimeError(told["error"])
            # What this look at the design couldn't put back, the user has to know.
            notes += [text for text in told.get("warnings", []) if text not in notes]
        for name, component, count in describe.linked_designs(design, model):
            if report.full():
                report.late += count
                continue
            row = dict(did=name, design=name, name=name, warning=None, id=None)
            done = []

            def reader(source, name=name, done=done):
                done.append(name)
                report.read(source, name)
                return (lambda _: (None, None)), None
            if open_linked:
                try:
                    row["reference"] = references(design, document).find(component)
                except linked.Unusable as why:
                    row["why"] = str(why)
                said = []
                linked.read_linked(app, [row], reader, said)
                if done:  # else the first reading has told why
                    notes += [text for text in said if text not in notes]
            report.unopened += 0 if done else count
        return report.said()
    return describing


def put_back(poses, places):
    """Put joints and occurrences back where they stood. Returns the names of those that stand elsewhere."""
    # Joints first: they carry their parts along.
    stuck = restore_joint_poses(poses) + restore_placements(places)
    # Putting a part back can turn a joint again. This sets only what still differs.
    return sorted(set(stuck + restore_joint_poses(poses) + displaced(places) + posed_off(poses)))


def _extract_guarded(app, design, extractor, open_linked, was_modified, stands, outermost):
    """`outermost` is False for a linked design that is read inside the export of an assembly. What was
    on screen belongs to the assembly then, and linked.py compares the linked design itself."""
    from . import on_screen, scratch, stray
    if extractor is None:
        from .model import extract_design
        extractor = extract_design
    later = []
    from .common import timeline_of
    timeline = timeline_of(design)
    marker, count = timeline.markerPosition, timeline.count
    poses, places = stands
    before = None
    at_first = None  # the bodies that differ from what was on screen after the first roll
    error = None
    try:
        # Measure "before" on recomputed geometry: Fusion re-evaluates some bodies (a modeled
        # thread's area moved 1.6e-6) the first time the timeline rolls after opening, and the
        # export rolls it. Without this the guard called an unchanged design changed. A larger
        # change is named below: everything that is read from here on shows the changed body.
        recompute(design)
        stray.note(design, places)  # what the roll left elsewhere than on screen
        # That roll also undoes a move that was never captured, and puts joints to rest. The
        # positions are read next, so put back what was on screen first.
        unmoved = sorted(set(restore_joint_poses(poses) + restore_placements(places)))
        now = design_bodies(design)
        before = (marker, timeline_of(design).count, [measured for _, _, measured in now])
        if outermost:
            at_first = on_screen.after_first_roll(now)
        model = extractor(app, design, later=later) if open_linked else extractor(app, design)
        progress.current().check()  # a click during the last step counts too
        if unmoved:
            model["warnings"].append(f"Fusion moved these back when it recomputed, and they couldn't be "
                                     f"put back: {', '.join(unmoved)}. Check where they stand.")
    except BaseException as exc:
        error = exc
    finally:
        # A second restoration protects callers even if an extractor fails early.
        # The joints and placements are put back even when the marker can't be.
        marker_note = restore_marker(design, marker, count)
        stuck = put_back(poses, places)
    # What is measured from here on starts behind the first roll, so what that changed is said on every way out.
    first = _first_roll(at_first, was_modified) if at_first else None
    if first and isinstance(error, progress.Canceled):
        error.unchanged = False
        error.notes.append(first)
    if isinstance(error, scratch.Lost):
        # No model may come back from this one, as an error model would let the export go on.
        said = [note for note in (marker_note, first) if note]
        said += [UNRESTORED + ", ".join(stuck)] if stuck else []
        if said:
            error.args = ("\n".join([str(error), *said]),)
        raise error.with_traceback(error.__traceback__)
    if marker_note:
        # Measured at another position, the bodies would say nothing about the design.
        note = "\n".join([marker_note] + ([first] if first and not isinstance(error, progress.Canceled) else []))
        raise ExportStopped(error or "the timeline position slider couldn't be put back", stuck, note) from error
    after = design_state(design)
    if before is None:
        # The recompute itself failed: only the marker can be compared, and the error is raised below.
        before = (marker,) + after[1:]
    if error is not None and stuck and isinstance(error, (Exception, progress.Canceled)):
        raise ExportStopped(error, stuck, None if isinstance(error, progress.Canceled) else first) from error
    if stuck or after[:2] != before[:2] or not _same_bodies(before[2], after[2]):
        labels = ("timeline position", "timeline count", "body mass properties")
        changed = [label for label, a, b in zip(labels, before, after) if a != b]
        details = [UNRESTORED + ", ".join(stuck)] if stuck else []
        for i in range(max(len(before[2]), len(after[2]))):
            if i >= min(len(before[2]), len(after[2])):
                details.append(f"body[{i}]: added or removed")
                continue
            a, b = before[2][i], after[2][i]
            if a == b:
                continue
            for index, (label, old, new) in enumerate(zip(
                ("volume_mm3", "area_mm2", "center_x_mm", "center_y_mm", "center_z_mm"),
                (a[0]*1000, a[1]*100, *(v*10 for v in a[2])),
                (b[0]*1000, b[1]*100, *(v*10 for v in b[2])))):
                delta = abs(new - old)
                relative = delta / abs(old) if old else (0.0 if not delta else "undefined (zero baseline)")
                allowed = (_MASS_REL_TOL, _AREA_REL_TOL)[index] if index < 2 else 0.0
                tolerance = (allowed * max(abs(old), abs(new)) if index < 2
                             else _center_tolerance(a) * 10)
                if math.isclose(old, new, rel_tol=allowed,
                                abs_tol=0.0 if index < 2 else tolerance):
                    continue
                kind = f"rel_tol={allowed}" if index < 2 else f"abs_tol_mm={tolerance!r}"
                details.append(f"body[{i}] {label}: before={old!r} after={new!r} abs={delta!r} "
                               f"rel={relative}; exceeded {kind} (allowed_abs={tolerance!r})")
        message = "Export changed the design. Undo in Fusion before exporting again: " + ", ".join(changed) + "; " + "; ".join(details)
        if isinstance(error, progress.Canceled):
            raise ExportStopped(error, [], message) from error
        if error is not None:
            message += f"; the export had also stopped: {error}"
        # Return a serializable failure, so callers that open model.json before
        # extracting cannot leave an empty artifact when the guard trips.
        from .model import MODEL_SCHEMA
        return {"schema": MODEL_SCHEMA, "source": {"app": "fusion", "app_version": str(app.version),
                "document": str(app.activeDocument.name)}, "units": "mm", "parameters": [],
                "timeline": [], "bodies": [], "warnings": [message], "error": message}

    if error is not None:
        if (stuck or first) and isinstance(error, Exception):
            # The user must learn what stayed moved or changed, not only why the export failed.
            raise ExportStopped(error, stuck, first) from error
        if isinstance(error, progress.Canceled) and not first and was_modified is False and _modified(app):
            error.notes.append(MODIFIED)
        raise error.with_traceback(error.__traceback__)
    recomputed = None
    if later:
        # Everything of the assembly is in the model by now, and it was found unchanged.
        named, said, canceled = design_bodies(design), set(model["warnings"]), None
        try:
            for finish in later:
                finish(model)
            progress.current().check()
        except progress.Canceled as exc:
            canceled = exc
        recomputed = _changed_by_linked(design, named, marker, count, places, poses, was_modified)
        if canceled is not None:
            canceled.unchanged = not recomputed and not first
            canceled.notes += [first] if first else []
            canceled.notes += [note for note in model["warnings"] if note not in said]
            if recomputed:
                canceled.notes.append(recomputed.replace(" The export was read before that.", ""))
            elif not first and was_modified is False and _modified(app):
                canceled.notes.append(MODIFIED)
            raise canceled
        if recomputed:
            model["warnings"].append(recomputed)
            _note_recomputed(design, model)
    if outermost and isinstance(model, dict):
        said = on_screen.notes()
        if at_first:
            said.insert(0, _first_roll(at_first, was_modified,
                                       " Linked parts are compared with what was on screen before that. The design's "
                                       "own parts are exported as Fusion computed them now."))
        if said:
            model.setdefault("warnings", []).extend(said)
    if stuck and isinstance(model, dict):
        model.setdefault("warnings", []).append(UNRESTORED + ", ".join(stuck))
    elif not recomputed and not at_first and was_modified is False and _modified(app) and isinstance(model, dict):
        model.setdefault("warnings", []).append(MODIFIED)
    return model


# How a note says that a part or a step came over as finished shape: the add-in's words, the comparison's, and
# those for a step that SolidCraft refused, where the part goes on from its shape just after that step.
_AS_STORED = ("kept as stored geometry", "kept as stored shape", "is part of the stored geometry")
# Notes about a step that is exported, with a small difference. Nothing is skipped there.
_EXPORTED_ANYWAY = ("SolidCraft a pointed corner",)


def write_steps(result, model, describing):
    """Write the descriptions of the steps that didn't stay editable beside the script, if there are any."""
    if describing is None:
        return
    from . import describe
    told = progress.current()
    try:
        told.stage(progress.DESCRIBING)
        said = describing(model, result["messages"])
        if not said:
            return
        path = os.path.join(os.path.dirname(result["script_path"]),
                            os.path.basename(model_path_for(result["script_path"]))[: -len(".model.json")] + STEPS_SUFFIX)
        with open(path, "w", encoding="utf-8") as out:
            out.write(describe.text_of(said))
    except progress.Canceled as canceled:
        told.resume()
        result["messages"] += [*canceled.notes, "Describing the steps that aren't editable was canceled. The export itself is complete."]
        return
    except Exception as exc:
        # The export is done by now, and this file is only extra.
        result["messages"].append("The steps that aren't editable couldn't be described: " + (str(exc) or type(exc).__name__))
        return
    result["steps_path"] = path
    count = len(said["steps"])
    result["messages"].append(
        f"{count} step{'s' if count != 1 else ''} couldn't stay editable. {os.path.basename(path)} describes "
        f"{'them' if count != 1 else 'it'} without names, so that {'they' if count != 1 else 'it'} can be rebuilt and fixed. "
        "Read it, then share it if you like: nothing is sent by itself.")


def export_summary(model):
    """Render the diagnostics stored in the bundle, once, grouped by component."""
    assembly = model.get("assembly")
    groups = []
    documents = assembly.get("documents", {}) if assembly else {"root": model}
    for key, part in documents.items():
        name = part.get("source", {}).get("document") or key
        notes = list(dict.fromkeys(part.get("warnings", [])))
        for item in part.get("timeline", []):
            if item.get("kind") == "unsupported" and not item.get("suppressed"):
                note = f"{item.get('name', 'item')}: {item.get('reason', 'unreadable feature')}; skipped"
                if not any(item.get("name", "item") in old for old in notes):
                    notes.append(note)
        if notes:
            groups.append((name, notes))
    if assembly:
        notes = list(dict.fromkeys(model.get("warnings", []) + assembly.get("refusals", [])))
        if notes:
            groups.append(("Assembly", notes))
    skipped, stored, infos = set(), set(), set()
    for group, notes in groups:
        for note in notes:
            identity = (group, note.removeprefix("Info: ").split(":", 1)[0])
            as_stored = any(words in note for words in _AS_STORED)
            if any(words in note for words in _EXPORTED_ANYWAY) or (
                    note.startswith("Info:") and not as_stored and "; skipped" not in note and "left native" not in note and not any(words in note for words in (
                        "; its placement is left out", "; the mesh body is left out",
                        "; the body is left out", "; its measurements are left out"))):
                infos.add((group, note))
            elif as_stored:
                stored.add(identity)
            elif DIFFERS_SLIGHTLY in note:
                pass  # nothing is skipped, and it has a count of its own
            else:
                skipped.add(identity)
    skipped -= stored
    slight = slightly_different(model)
    lines = [f"{len(documents)} components exported, {len(skipped)} items skipped, "
             f"{len(stored)} kept as stored geometry, {len(infos)} Info notices"]
    if slight:
        lines[0] += f", {slight} finished {'shape' if slight == 1 else 'shapes'} that {'differs' if slight == 1 else 'differ'} slightly"
    for name, notes in groups:
        lines.append(f"\n{name}:")
        lines.extend("  " + note for note in notes)
    from .step_counts import table
    lines.extend(table(model))
    lines.append("\nOpen the bundle in Dutchman, select its result, and choose Review and send report "
                 "to review and send a private report. Include the model.json containing this list.")
    return "\n".join(lines)


SUMMARY_LINES_SHOWN = 25
COPY_QUESTION = "Copy the full list? Choose Yes to copy it, No to close."


def summary_box_text(lines, summary, shown=SUMMARY_LINES_SHOWN, notice=None):
    """Keep an optional release notice and the copy question above the result lines
    and at most `shown` summary lines, so a long list cannot hide either."""
    rows = summary.splitlines()
    kept = rows[:shown]
    if len(rows) > shown:
        cut = len(rows) - shown
        kept.append(f"... {cut} more line{'s' if cut != 1 else ''} not shown here; Yes copies the full list.")
    return "\n".join(([notice, ""] if notice else []) + [COPY_QUESTION, ""] + list(lines) + kept)


def _copy_windows(text):
    """Transfer a movable UTF-16 buffer to the clipboard, which then owns it."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # Explicit pointer-sized types are essential in 64-bit Fusion Python.
    for fn, args, result in (
        (user32.GetDesktopWindow, [], wintypes.HWND),
        (user32.OpenClipboard, [wintypes.HWND], wintypes.BOOL),
        (user32.EmptyClipboard, [], wintypes.BOOL),
        (user32.SetClipboardData, [wintypes.UINT, wintypes.HANDLE], wintypes.HANDLE),
        (user32.CloseClipboard, [], wintypes.BOOL),
        (kernel32.GlobalAlloc, [wintypes.UINT, ctypes.c_size_t], wintypes.HANDLE),
        (kernel32.GlobalLock, [wintypes.HANDLE], ctypes.c_void_p),
        (kernel32.GlobalUnlock, [wintypes.HANDLE], wintypes.BOOL),
        (kernel32.GlobalFree, [wintypes.HANDLE], wintypes.HANDLE),
    ):
        fn.argtypes, fn.restype = args, result

    data = text.encode("utf-16-le") + b"\0\0"
    handle = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    opened = False
    try:
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            ctypes.memmove(pointer, data, len(data))
        finally:
            kernel32.GlobalUnlock(handle)
        if not user32.OpenClipboard(user32.GetDesktopWindow()):
            raise ctypes.WinError(ctypes.get_last_error())
        opened = True
        if not user32.EmptyClipboard() or not user32.SetClipboardData(13, handle):
            raise ctypes.WinError(ctypes.get_last_error())
        handle = None  # SetClipboardData transferred ownership to Windows.
    finally:
        if opened:
            user32.CloseClipboard()
        if handle:
            kernel32.GlobalFree(handle)


def copy_list(text):
    """Use the operating system clipboard without sending anything over the network."""
    import sys
    # Bytes, not text=True: that encodes with the Windows ANSI code page, so a name
    # with a character outside it (a symbol, an emoji, CJK) failed with "'charmap' codec".
    # clip.exe reads UTF-16LE with a byte-order mark as Unicode; pbcopy and xclip read UTF-8.
    if os.name == "nt":
        try:
            _copy_windows(text)
        except (OSError, AttributeError):
            subprocess.run(["clip"], input=b"\xff\xfe" + text.encode("utf-16-le"), check=True)
    elif sys.platform == "darwin":
        env = dict(os.environ, LANG="en_US.UTF-8", LC_CTYPE="en_US.UTF-8")
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), env=env, check=True)
    else:
        subprocess.run(["xclip", "-selection", "clipboard"], input=text.encode("utf-8"), check=True)
