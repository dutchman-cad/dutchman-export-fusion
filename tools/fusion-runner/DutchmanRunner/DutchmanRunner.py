"""Fusion add-in: takes jobs from a folder and answers beside them, so nobody has to click.

A job is a small JSON file with one action from the table ACTIONS. No code from a job is run. Files are
written only below one base folder, designs are read only from one source folder or from Fusion's data
panel, and nothing is ever saved into a design. The README says how to write a job.
"""

import contextlib
import errno
import importlib
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import traceback

import adsk.core

try:
    import fcntl
except ImportError:  # Windows has none
    fcntl = None

HERE = os.path.dirname(os.path.realpath(__file__))
EVENT = "dutchmanRunnerTick"
SECONDS = 2
MAX_JOB_BYTES = 100_000
_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,79}")


class Refused(Exception):
    """Why a job, or one design of it, isn't done."""


def read_json(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def write_json(path, value):
    """Replace a file in one step, so a reader never sees half of it."""
    fresh = path + ".new"
    with open(fresh, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=1)
        f.write("\n")
    for wait in (0, 0.05, 0.2, 0.5):  # Windows refuses while someone reads the old file
        time.sleep(wait)
        try:
            return os.replace(fresh, path)
        except PermissionError:
            continue
    os.replace(fresh, path)


def to_disk(f):
    """Have a file written out, and come back when the system says that it is. On a Mac, os.fsync leaves the data in the
    drive's own cache. F_FULLFSYNC empties that too; a file system without it, such as a network folder, gets os.fsync."""
    f.flush()
    if hasattr(fcntl, "F_FULLFSYNC"):
        try:
            fcntl.fcntl(f.fileno(), fcntl.F_FULLFSYNC)
            return
        except OSError as why:  # any other error means that the file may not be on the disk
            if why.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOTTY, errno.EINVAL, errno.ENOSYS):
                raise
    os.fsync(f.fileno())


def listed(collection):
    return [collection.item(i) for i in range(collection.count)]


def from_panel(collection, unread, where):
    """The files or folders of a folder in the data panel. Fusion fills these lists while they are read, and can fail
    at one of them: it is asked again, and then named in `unread` instead of ending the job."""
    found = []
    for i in range(collection.count):
        for wait in (0, 1, 3):
            time.sleep(wait)
            adsk.doEvents()
            try:
                found.append(collection.item(i))
                break
            except RuntimeError as e:
                why = _said(e)
        else:
            unread.append("number %d in the folder %s: %s" % (i + 1, where, why))
    return found


@contextlib.contextmanager
def exporter(folder):
    """The installed exporter, loaded from its folder for this job only.

    The add-in with the button keeps its own copy: both are called `extract`, so they are never mixed.
    """
    def ours():
        return [name for name in sys.modules if name == "extract" or name.startswith("extract.")]
    if not os.path.isfile(os.path.join(folder, "extract", "runner.py")):
        raise Refused("DutchmanExport isn't installed")
    kept = {name: sys.modules.pop(name) for name in ours()}
    no_cache, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    sys.path.insert(0, folder)
    importlib.invalidate_caches()
    try:
        yield importlib.import_module("extract.runner")
    finally:
        for name in ours():
            del sys.modules[name]
        sys.modules.update(kept)
        sys.path.remove(folder)
        sys.dont_write_bytecode = no_cache


class Runner:
    """One job at a time, on Fusion's main thread."""

    def __init__(self, app, here=HERE):
        self.app, self.here = app, here
        self.busy = False
        self.mine = []    # [document that this add-in opened, how it looked after its last action]
        self.stuck = set()  # finished jobs that couldn't be taken out of the running folder
        self.unread = set()  # entries of the jobs folder that couldn't be taken, so the log names them once
        self.beat = {"time": 0, "answered": 0, "pid": os.getpid(), "job": None, "design": None,
                     "since": None, "unsaved_before": None}
        self.settings()

    # ---- the folders

    def settings(self):
        """The base and source folders as real paths. Read for each job, so a change needs no restart."""
        given = read_json(os.path.join(self.here, "settings.json"))
        base = given.get("base")
        if not base or not os.path.isabs(base):
            raise Refused("settings.json has no full path as base")
        os.makedirs(base, exist_ok=True)
        self.base = os.path.realpath(base)
        self.source = os.path.realpath(given["source"]) if given.get("source") else None
        self.exporter = given.get("exporter") or os.path.join(os.path.dirname(self.here), "DutchmanExport")
        for name in ("jobs", "running", "results"):
            os.makedirs(self.inside(self.base, name), exist_ok=True)

    @staticmethod
    def inside(folder, path):
        """The real path of `path` in `folder`. Refused when it leads out of it, also through a link."""
        if folder is None:
            raise Refused("settings.json has no source folder")
        if not isinstance(path, str) or not path or "\0" in path:
            raise Refused("a path is missing")
        # Windows asks the other computer as soon as such a path is resolved. A folder in settings.json
        # may be on one.
        if (path.replace("\\", "/").startswith("//")
                and not os.path.normcase(path).startswith(os.path.normcase(folder).rstrip("\\/") + os.sep)):
            raise Refused("a job can't name another computer")
        real = os.path.realpath(os.path.join(folder, path))
        try:
            within = os.path.commonpath([os.path.normcase(real), os.path.normcase(folder)]) == os.path.normcase(folder)
        except ValueError:  # another drive
            within = False
        if not within:
            raise Refused("this path is outside of the folder in settings.json")
        return real

    def log(self, text):
        with contextlib.suppress(OSError, Refused):
            with open(self.inside(self.base, "runner.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")

    def write_beat(self):
        """From the timer's thread: it only writes what the main thread noted."""
        self.beat["time"] = time.time()
        write_json(os.path.join(self.base, "heartbeat.json"), dict(self.beat))

    # ---- jobs

    def tick(self):
        self.beat["answered"] = time.time()
        # The button's export lets events in while it shows its dialog. A job waits until it is done.
        button = sys.modules.get("extract.progress")
        if self.busy or (button and button.busy()):
            return
        self.busy = True
        try:
            self.one()
        except Exception:
            self.log("runner error\n" + traceback.format_exc()[-1500:])
        finally:
            self.busy = False
            self.beat.update(job=None, design=None, since=None, unsaved_before=None)

    def one(self):
        """The job that Fusion's end interrupted, else the oldest new one."""
        running = self.inside(self.base, "running")
        jobs = self.inside(self.base, "jobs")
        left = sorted(f for f in os.listdir(running) if f.endswith(".json") and f not in self.stuck)
        if left:
            return self.do(left[0][:-5], os.path.join(running, left[0]), again=True)
        for _, name in sorted((os.lstat(os.path.join(jobs, f)).st_mtime, f)
                              for f in os.listdir(jobs) if f.endswith(".json")):
            taken = os.path.join(running, name)
            try:
                os.replace(os.path.join(jobs, name), taken)  # first of all, so no job is started twice
            except OSError as why:  # it may still be written: the next ones get their turn
                if name not in self.unread:
                    self.unread.add(name)
                    self.log("can't take " + name + ": " + _said(why))
                continue
            self.unread.discard(name)
            return self.do(name[:-5], taken, again=False)
        return None

    def put_away(self, path):
        """Take a job out of the running folder. What isn't a plain file is moved aside, never deleted."""
        with contextlib.suppress(FileNotFoundError):
            if not os.path.islink(path) and os.path.isfile(path):
                return os.remove(path)
            aside = self.inside(self.base, "set-aside")
            os.makedirs(aside, exist_ok=True)
            os.replace(path, os.path.join(aside, "%s-%d" % (os.path.basename(path), time.time_ns())))

    def do(self, name, path, again):
        started = time.monotonic()
        usable = _NAME.fullmatch(name) is not None
        result = self.inside(self.base, os.path.join("results", (name if usable else "unusable-name") + ".json"))
        # `run` tells this job from an earlier one of the same name.
        answer = {"job": name, "action": None, "state": "running", "why": None, "run": str(time.time_ns())}
        spent = 0

        def note():
            answer["seconds"] = round(spent + time.monotonic() - started, 1)
            write_json(result, answer)
        try:
            self.settings()
            if not usable:
                raise Refused("a job's name has only letters, digits, and - _ .")
            if os.path.islink(path) or not os.path.isfile(path) or os.path.getsize(path) > MAX_JOB_BYTES:
                raise Refused("this isn't a small job file")
            job = read_json(path)
            action = job.get("action") if isinstance(job, dict) else None
            if action not in ACTIONS:
                raise Refused("the action is one of: " + ", ".join(sorted(ACTIONS)))
            if again:
                with contextlib.suppress(OSError, ValueError):
                    before = read_json(result)
                    if before.get("state") == "running":
                        answer.update(before)
                        spent = before.get("seconds") or 0
            answer["action"] = action
            if again and action != "export":
                raise Refused("Fusion ended during this job")
            self.beat.update(job=name, since=time.time(), unsaved_before=len(self.unsaved()))
            self.log(("goes on: " if again else "start: ") + name + " " + action)
            note()
            self.note = note
            ACTIONS[action](self, job, answer)
            answer["state"] = "done"
        except Refused as why:
            answer.update(state="failed", why=str(why))
        except Exception as why:
            answer.update(state="failed", why=_said(why))
            self.log("error in " + name + "\n" + traceback.format_exc()[-1500:])
        finally:
            note()
            try:
                self.put_away(path)
            except OSError as why:  # without this it would start over every 2 seconds
                self.stuck.add(os.path.basename(path))
                self.log("can't clear " + name + ": " + _said(why))
            self.log("%s: %s%s" % (answer["state"], name, " (%s)" % answer["why"] if answer["why"] else ""))
        after = answer["state"] == "done" and AFTERWARDS.get(answer["action"])
        if after:
            after(self)

    # ---- documents

    def opened(self, document):
        """Note how a document that was opened here looks now, so that it is closed again, and a change
        by hand shows. Called again after each action of the runner's own on it."""
        self.mine = [each for each in self.mine if not each[0] == document] + [[document, _looks(document)]]
        return document

    def is_mine(self, document):
        return any(document == each for each, _ in self.mine)

    def changed(self, document):
        """Whether closing the document would lose something that the runner didn't do itself."""
        for each, before in self.mine:
            if document == each:
                return bool(document.isModified) and _looks(document) != before
        return bool(document.isModified)

    def unsaved(self):
        return [d for d in listed(self.app.documents) if self.changed(d)]

    def close(self, document):
        self.mine = [each for each in self.mine if not each[0] == document]
        document.close(False)


def _said(why):
    return (str(why) or type(why).__name__).strip()[:600]


def _design(document):
    import adsk.fusion
    found = adsk.fusion.Design.cast(document.products.itemByProductType("DesignProductType"))
    if not found:
        raise Refused("it has no design")
    return found


def _looks(document):
    """What a change by hand alters: the timeline, the parameters, the sketches, the bodies, and the
    names, places, and looks of the parts. What shows and the view aren't in it."""
    try:
        design = _design(document)
    except Exception:
        return bool(document.isModified)
    looks = [bool(document.isModified)]

    def add(read):
        try:
            looks.append(read())
        except Exception:  # such as the timeline of a design without one
            looks.append(None)

    def of(each, *names):
        """An attribute of an attribute, or None where this object has none."""
        for name in names:
            try:
                each = getattr(each, name)
            except Exception:
                return None
        return each

    def place(each):
        try:
            return [round(v, 5) for v in each.transform2.asArray()]
        except Exception:
            return None

    def box(each):
        low, high = each.boundingBox.minPoint, each.boundingBox.maxPoint
        return [round(v, 5) for v in (low.x, low.y, low.z, high.x, high.y, high.z)]
    add(lambda: (design.timeline.count, design.timeline.markerPosition))
    add(lambda: [(p.name, p.expression) for p in listed(design.allParameters)])
    add(lambda: [[(s.name, s.sketchCurves.count, s.sketchPoints.count, box(s)) for s in listed(c.sketches)]
                 for c in listed(design.allComponents)])
    add(lambda: [[(b.name, b.faces.count, "%.4g" % b.volume, box(b)) for b in listed(c.bRepBodies)]
                 for c in listed(design.allComponents)])
    add(lambda: [[(of(b, "appearance", "name"), of(b, "material", "name")) for b in listed(c.bRepBodies)]
                 for c in listed(design.allComponents)])
    add(lambda: [(of(c, "name"), of(c, "partNumber"), of(c, "description"), of(c, "material", "name"))
                 for c in listed(design.allComponents)])
    add(lambda: [(of(o, "fullPathName"), of(o, "appearance", "name"), of(o, "isSuppressed"), place(o))
                 for o in listed(design.rootComponent.allOccurrences)])
    return looks


def _steps(design):
    try:
        return design.timeline.count
    except Exception:  # a design without a timeline
        return None


# ---- the designs to choose from: (key, version, name, how to open it)

def _from_folder(runner, given, unread=None):
    unread = [] if unread is None else unread
    top = runner.inside(runner.source, given)
    if not os.path.isdir(top):
        raise Refused("the source folder has no such folder")
    def is_link(path):
        return os.path.islink(path) or getattr(os.path, "isjunction", lambda path: False)(path)

    for folder, folders, files in os.walk(top):
        for name in sorted(folders):
            path = os.path.join(folder, name)
            if is_link(path):
                unread.append("%s: this folder is a link, so nothing in it was read" % os.path.relpath(path, runner.source))
        folders[:] = sorted(name for name in folders if not is_link(os.path.join(folder, name)))
        for name in sorted(files):
            if name.lower().endswith((".f3d", ".f3z")):
                path = os.path.join(folder, name)
                try:
                    found = _file(runner, path)
                except (Refused, OSError) as why:  # such as a link that is broken or leads out of the folder
                    unread.append("%s: %s" % (os.path.relpath(path, runner.source), _said(why)))
                    continue
                yield found


def _file(runner, given):
    path = runner.inside(runner.source, given)
    state = os.stat(path)

    def open_it():
        if path.lower().endswith(".f3z"):
            raise Refused("the linked designs of an .f3z need Fusion's data panel: upload it there, and name its project")
        manager = runner.app.importManager
        return manager.importToNewDocument(manager.createFusionArchiveImportOptions(path))
    key = "file:" + os.path.relpath(path, runner.source).replace(os.sep, "/")
    return key, "%d-%d" % (state.st_mtime, state.st_size), os.path.splitext(os.path.basename(path))[0], open_it


def _from_project(runner, name, unread=None):
    unread = [] if unread is None else unread
    projects = [p for p in listed(runner.app.data.dataProjects) if p.name == name]
    if len(projects) != 1:
        raise Refused("%d projects have this name" % len(projects))

    def of(folder):
        where = folder.name
        for each in from_panel(folder.dataFiles, unread, where):
            if (each.fileExtension or "").lower() == "f3d":
                yield each
        for below in from_panel(folder.dataFolders, unread, where):
            yield from of(below)

    for each in of(projects[0].rootFolder):
        yield ("cloud:" + each.id, str(each.versionNumber), each.name,
               lambda each=each: runner.app.documents.open(each))


def _open_now(runner):
    for each in listed(runner.app.documents):
        yield "open:" + each.name, None, each.name, lambda each=each: each


def _open_document(runner, open_it, stays=False):
    """(the document, whether it was opened here). What doesn't stay open is closed by the same job,
    so no one can change it, and it isn't looked over: that takes long in a large assembly."""
    before = listed(runner.app.documents)
    document = open_it()
    if not document:
        raise Refused("Fusion didn't open it")
    fresh = not any(document == each for each in before)
    if fresh and stays:
        runner.opened(document)
    elif fresh:
        runner.mine.append([document, None])
    document.activate()
    adsk.doEvents()
    return document, fresh


# ---- actions

def _state(runner, job, answer):
    answer["fusion"] = str(runner.app.version)
    answer["documents"] = [{"name": d.name, "unsaved": runner.changed(d), "ours": runner.is_mine(d)}
                           for d in listed(runner.app.documents)]
    answer["unsaved"] = len(runner.unsaved())


def _list_projects(runner, job, answer):
    answer["projects"] = sorted(p.name for p in listed(runner.app.data.dataProjects))


def _open(runner, job, answer):
    if "file" in job:
        open_it = _file(runner, job["file"])[3]
    else:
        unread = []
        found = [each for each in _from_project(runner, job.get("project"), unread) if each[2] == job.get("design")]
        if unread:  # the design may be one of these, or a second one of the same name
            answer["unread"] = unread
        if len(found) != 1:
            raise Refused("%d designs of the project have this name" % len(found))
        open_it = found[0][3]
    document, _ = _open_document(runner, open_it, stays=True)
    answer.update(document=document.name, steps=_steps(_design(document)))


def _build(runner, job, answer):
    """A small made-up part, from the fixed list of steps in build.py. It stays open until `close`."""
    path = os.path.join(runner.here, "build.py")
    if not os.path.isfile(path):
        raise Refused("build.py isn't beside this add-in")
    spec = importlib.util.spec_from_file_location("dutchman_runner_build", path)
    tools = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tools)
    try:
        answer.update(tools.build(runner.app, job, runner.base))
    except tools.Refused as why:
        raise Refused(str(why)) from None
    runner.opened(runner.app.activeDocument)


def _close(runner, job, answer):
    answer["closed"] = 0
    there = listed(runner.app.documents)
    runner.mine = [each for each in runner.mine if any(each[0] == document for document in there)]
    kept = [each for each, _ in runner.mine if runner.changed(each)]
    for each, _ in list(runner.mine):
        if not any(each == document for document in kept):
            runner.close(each)
            answer["closed"] += 1
    if kept:
        raise Refused("these were changed by hand after the runner opened them, so they stay open: "
                      + ", ".join(document.name for document in kept))


def _quit(runner, job, answer):
    unsaved = [d.name for d in runner.unsaved()]
    if unsaved:
        raise Refused("these have unsaved changes: " + ", ".join(unsaved))
    _close(runner, job, answer)
    answer["quit"] = True


def _end_fusion(runner):
    if os.name == "nt":  # without /F, Windows only asks the window to close
        subprocess.Popen(["taskkill", "/PID", str(os.getpid())], creationflags=0x08000000)


def _limit(job, name):
    value = job.get(name)
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0):  # NaN too
        raise Refused(name + " has to be a number above 0")
    return math.inf if value is None else value


def _export(runner, job, answer):
    ways = [name for name in ("folder", "project", "open") if job.get(name)]
    if len(ways) != 1:
        raise Refused("an export names one of: folder, project, open")
    most, count = _limit(job, "max_steps"), _limit(job, "count")
    minutes = min(_limit(job, "solidcraft_minutes"), 24 * 60) if job.get("solidcraft_minutes") else 20
    output = runner.inside(runner.base, job.get("output") or "exports")
    os.makedirs(output, exist_ok=True)
    record = runner.inside(runner.base, os.path.join(output, "designs.jsonl"))
    last = _last_lines(record)
    _end_last_line(record)

    def write(line):
        line = dict({"time": time.strftime("%Y-%m-%dT%H:%M:%S")}, **line)
        if ways[0] == "project":  # check.py keeps this name out of public texts
            line["project"] = job["project"]
        with open(record, "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
            to_disk(f)
        last[line["key"]] = line

    for line in list(last.values()):
        if line["state"] == "started":
            write({"key": line["key"], "version": line.get("version"), "design": line.get("design"), "run": line.get("run"),
                   "state": "ended Fusion", "why": "Fusion ended while this design was open"})
    # What this job did before Fusion ended isn't done again, whatever the job says.
    done = {key for key, line in last.items() if line.get("run") == answer["run"]}
    for name in ("exported", "skipped", "failed"):
        answer.setdefault(name, 0)
    active = runner.app.activeDocument
    unread = []
    found = {"folder": lambda: _from_folder(runner, job["folder"], unread),
             "project": lambda: _from_project(runner, job["project"], unread),
             "open": lambda: _open_now(runner)}[ways[0]]()
    found = list(found)
    if unread:  # designs that the folder or Fusion's data panel didn't give
        answer["unread"] = unread
    with exporter(runner.exporter) as tools:
        for key, version, name, open_it in found:
            if answer["exported"] + answer["failed"] >= count:
                break
            if key in done:
                continue
            known = last.get(key)
            if known and known.get("version") == version and version is not None and not job.get("again"):
                if not (known.get("too_large") and (known.get("steps") or 0) <= most):
                    continue
            answer["design"] = name
            runner.beat.update(design=name, since=time.time())
            runner.note()
            write({"key": key, "version": version, "design": name, "run": answer["run"], "state": "started"})
            line = {"key": key, "version": version, "design": name, "run": answer["run"], "state": "failed", "why": None}
            began = time.monotonic()
            try:
                _export_one(runner, tools, name, open_it, output, most, minutes, line)
            except Refused as why:
                line.update(state="skipped", why=str(why))
            except Exception as why:
                line.update(state="failed", why=_said(why))
                runner.log("error in a design\n" + traceback.format_exc()[-1500:])
            line["seconds"] = round(time.monotonic() - began, 1)
            write(line)
            answer[line["state"]] += 1
    answer["design"] = None
    with contextlib.suppress(Exception):
        if active and active.isValid:
            active.activate()


def _last_lines(record):
    """The last line of each design. A line that a crash cut off is left out."""
    last = {}
    with contextlib.suppress(FileNotFoundError):
        with open(record, encoding="utf-8") as f:
            for text in f:
                with contextlib.suppress(ValueError, KeyError, TypeError):
                    line = json.loads(text)
                    if line["state"]:
                        last[line["key"]] = line
    return last


def _end_last_line(record):
    """End a last line that has no line break yet, so that the next one doesn't become a part of it. When a
    crash cut it off, it is taken out: no one can read it, and its design is done again or has an earlier line."""
    with contextlib.suppress(FileNotFoundError):
        with open(record, "rb+") as f:
            whole = f.read()
            start = whole.rfind(b"\n") + 1
            if start == len(whole):
                return
            try:
                json.loads(whole[start:])
                f.write(b"\n")
            except ValueError:
                f.truncate(start)


def _on_disk(folder, stem, named=()):
    """Wait until every file of an export is on the disk. Only then may its line say `exported`: when the computer
    itself stops, the system can lose what it hadn't written yet, and the line would stand beside half a file.
    `named` are the files that the line will name. Without them, or without any file at all, nothing was exported."""
    for name in named:
        path = os.path.join(folder, name)
        if not os.path.isfile(path) or not os.path.getsize(path):
            raise RuntimeError("the export left no file %s, or an empty one" % name)
    with os.scandir(folder) as entries:
        found = [entry.path for entry in entries if entry.name == stem or entry.name.startswith(stem + ".")]

    def unreadable(why):  # os.walk would leave the folder out without a word
        raise why
    files = []
    for path in found:
        files += ([os.path.join(at, name) for at, _, names in os.walk(path, onerror=unreadable) for name in names]
                  if os.path.isdir(path) else [path])
    if not files:
        raise RuntimeError("the export left no file")
    for name in files:
        for wait in (0, 0.2, 1, 3):  # a virus scanner can hold a new file for a moment
            time.sleep(wait)
            with contextlib.suppress(PermissionError):
                with open(name, "rb+") as f:  # Windows writes out only a file that is open for writing
                    to_disk(f)
                break
        else:
            raise RuntimeError("another program keeps %s open" % os.path.basename(name))


def _told(runner, tools):
    """Writes what the export is doing to the log, with the seconds of each stage. No dialog is shown. An
    older exporter can't tell."""
    progress = getattr(tools, "progress", None)
    return progress.reporting(progress.Log(runner.log)) if progress else contextlib.nullcontext()


def _export_one(runner, tools, name, open_it, output, most, minutes, line):
    document, fresh = _open_document(runner, open_it)
    own = not fresh and runner.is_mine(document) and not runner.changed(document)
    again = {}
    try:
        design = _design(document)
        line["steps"] = _steps(design)
        if (line["steps"] or 0) > most:
            line["too_large"] = True
            raise Refused("it has more than %g steps" % most)
        with _told(runner, tools):
            model = tools.extract_preserving_design(runner.app, design)
        if hasattr(tools, "reading_again"):  # an older exporter reads a design only once
            again = {"again": tools.reading_again(runner.app, design)}
        design = None
        base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(". ")[:100] or "design"
        script = tools.free_script_path(os.path.join(output, base + ".sc"))

        def run(args, **options):
            return subprocess.run(args, timeout=60 * minutes, **options)
        parts = list((model.get("assembly") or {}).get("documents", {}).values()) or [model]
        line["bodies"] = sum(len(part.get("bodies") or []) for part in parts)
        line["unsupported"] = sum(item.get("kind") == "unsupported" for part in parts
                                  for item in part.get("timeline") or [])
        line["model"] = os.path.basename(tools.model_path_for(script))
        try:
            with _told(runner, tools):
                made = tools.export_files(model, script, runner=run, **again)
                line["matches"] = made["validated"]
                saved, said = tools.save_design(script, runner=run) if made["emitted"] else (None, None)
        except subprocess.TimeoutExpired:
            raise RuntimeError("SolidCraft took longer than %g minutes" % minutes) from None
        line["sc"] = os.path.basename(saved) if saved else None
        if model.get("error"):
            raise RuntimeError(model["error"])
        if not made["emitted"]:
            raise RuntimeError("; ".join(made["messages"]) or "no script was made")
        _on_disk(output, line["model"][:-len(".model.json")], [name for name in (line["model"], line["sc"]) if name])
        line.update(state="exported", why=None if saved else said)
    finally:
        design = None
        again.clear()  # it holds the design, which must be let go before its document is closed
        if fresh:
            runner.close(document)
        elif own:
            runner.opened(document)  # the export itself marks a design as changed


# The table: name -> function(runner, job, answer). It fills `answer`, and raises Refused for a job it
# doesn't do. `runner.note()` writes the answer so far.
ACTIONS = {
    "state": _state,
    "list-projects": _list_projects,
    "open": _open,
    "export": _export,
    "build": _build,
    "close": _close,
    "quit": _quit,
}
# What follows once the answer is written.
AFTERWARDS = {"quit": _end_fusion}


# ---- the add-in

_halt = threading.Event()
_kept = []    # Fusion drops a handler that nothing refers to


class _Tick(adsk.core.CustomEventHandler):
    def __init__(self, runner):
        super().__init__()
        self.runner = runner

    def notify(self, args):
        self.runner.tick()


class _Started(adsk.core.ApplicationEventHandler):
    def notify(self, args):
        _begin(adsk.core.Application.get())


def _begin(app):
    if any(isinstance(each, _Tick) for each in _kept):
        return
    try:
        runner = Runner(app)
    except Exception as why:
        app.log("DutchmanRunner didn't start: " + _said(why))
        return
    handler = _Tick(runner)
    app.registerCustomEvent(EVENT).add(handler)
    _kept.append(handler)

    def loop():
        while not _halt.wait(SECONDS):
            with contextlib.suppress(Exception):
                runner.write_beat()
            with contextlib.suppress(Exception):
                app.fireCustomEvent(EVENT, "")
    threading.Thread(target=loop, daemon=True).start()
    runner.log("add-in started")


def run(context):
    """Nothing is done before Fusion has finished starting."""
    app = adsk.core.Application.get()
    _halt.clear()
    if getattr(app, "isStartupComplete", True):
        _begin(app)
    else:
        handler = _Started()
        app.startupCompleted.add(handler)
        _kept.append(handler)


def stop(context):
    _halt.set()
    app = adsk.core.Application.get()
    for each in _kept:
        with contextlib.suppress(Exception):
            if isinstance(each, _Tick):
                app.unregisterCustomEvent(EVENT)
            else:
                app.startupCompleted.remove(each)
    _kept.clear()
