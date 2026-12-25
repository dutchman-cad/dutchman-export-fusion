# DutchmanRunner

A small Fusion add-in that takes jobs as JSON files and answers with JSON files. It runs no code from a job: a job names one action from a fixed list. It works on Windows and on a Mac with Apple silicon.

An agent can do all of this on its own. To tell it something while it works, write it into the main chat. `/btw` is only for a side question: what you write there doesn't reach the work.

## Folders

One base folder, for example `C:\fusion-round-1`:

```
jobs\NAME.json          you write a job here (as NAME.tmp first, then rename it to NAME.json)
running\NAME.json       the runner has taken it (don't touch)
set-aside\...           what was in jobs\ under a job's name but is no plain file, such as a folder
results\NAME.json       the answer; "state" is running, done, or failed
heartbeat.json          written every 2 seconds
runner.log              one line per start, job, and error, and what an export is doing
exports\...             what an export writes; any folder name below the base folder works
```

Everything the runner writes is below the base folder. A path that leaves it is refused. That includes `..` and links. NAME: letters, digits, `-`, `_`, `.`, at most 80 characters, new for each job.

## Settings: `settings.json` beside `DutchmanRunner.py`

```json
{"base": "C:\\fusion-round-1", "source": "D:\\My Fusion files"}
```

`source` is the folder with the person's `.f3d` files. It is only read. Leave it out when the designs are in Fusion's data panel.
`exporter` (optional) is the folder of another copy of `DutchmanExport`; without it, the installed one is used.
The settings are read again for each job.

## Actions

| Action | Job | Answer (beside `job`, `action`, `state`, `why`, `seconds`) |
|---|---|---|
| `state` | `{"action": "state"}` | `{"unsaved": 1, "documents": [{"name": "Bracket", "unsaved": true, "ours": false}], "fusion": "2.0.x"}` |
| `list-projects` | `{"action": "list-projects"}` | `{"projects": ["Default Project", "Printer"]}` |
| `open` | `{"action": "open", "file": "small\\clip.f3d"}` or `{"action": "open", "project": "Printer", "design": "Clip"}` | `{"document": "clip", "steps": 12}`. It stays open until `close`. |
| `export` | see below | see below |
| `close` | `{"action": "close"}` | `{"closed": 1}`. Closes only what the runner opened or built, without saving. What someone has changed by hand since then stays open, and the answer is `failed` with its name. That goes for steps, parameters, sketches, bodies, names, materials, appearances, and the places of parts. Not everything is noticed: a renamed step in the timeline, a face with its own color, the view, and what is shown or hidden. If only that changed, the design is closed without saving. |
| `build` | see below | see below |
| `quit` | `{"action": "quit"}` | `{"quit": true}` and Fusion ends (on a Mac, end it then as described under "End Fusion"), or `failed` with the names of the documents that have unsaved changes. Changes made by hand in a document that the runner opened count, too. |

There is no reload action, because none is needed: each `export` loads the exporter from its folder again. After you change or replace `DutchmanExport`, just send the next job. (The button in Fusion keeps the old one until Fusion starts again.)

### `export`

```json
{"action": "export", "folder": ".", "output": "exports", "max_steps": 30, "count": 5}
{"action": "export", "project": "Printer", "output": "exports", "max_steps": 30, "count": 5}
{"action": "export", "open": true, "output": "exports"}
```

- Exactly one of: `folder` (below `source`, with its subfolders), `project` (all designs, with subfolders), `open` (what is open now).
- `output`: below the base folder. `max_steps`: larger designs are skipped. `count`: at most so many exports in this job.
- `again: true` also takes designs that are already in this `output`. After a change to the exporter, use a new `output` instead, so that both results stay.
- `solidcraft_minutes` (default 20): time limit for each SolidCraft run.

No dialog is shown. `runner.log` gets a line when each stage of an export starts, such as `Reading steps: part 3 of 41`, and one with its seconds when it ends: `Reading steps: part 3 of 41: took 12.3 s`. The last line without its seconds is what Fusion is doing now, or was doing when it ended. While someone exports with the button in Fusion, a job waits until that is done.

The answer, also while it runs:

```json
{"job": "e1", "action": "export", "state": "done", "why": null, "design": null, "exported": 4, "skipped": 9, "failed": 1, "seconds": 210.4}
```

Each design writes `NAME.model.json`, `NAME.solidcraft.json`, and `NAME.sc`, as the button in Fusion does. Nothing is replaced: a second one is `NAME (2)`. `<output>\designs.jsonl` gets one line per event:

```json
{"time": "2026-12-23T13:02:11", "key": "file:small/clip.f3d", "version": "1734971120-48211", "design": "clip", "run": "1766512900000000000", "state": "exported", "why": null, "steps": 12, "bodies": 1, "unsupported": 2, "matches": true, "model": "clip.model.json", "sc": "clip.sc", "seconds": 9.1}
```

`state` is `started`, `exported`, `skipped`, `failed`, or `ended Fusion`. The last line of a `key` counts. `matches`: the bodies in SolidCraft have Fusion's volume, area, and center (true or false), null when that wasn't compared. A design that was too large (`max_steps`) is looked at again by a later job; all others are left out when the `key` with the same `version` is there.

After a crash: start Fusion again, and an `export` job goes on by itself. Every other job is `failed` with "Fusion ended during this job": send it again. The design that was open is noted as `ended Fusion` and left out; its files can be incomplete, so don't use them. A design is noted as `exported` only after its model.json, and its .sc design when `sc` names one, were there and not empty, and after the system reported every file of the export as written to the disk. On a Mac, that includes the drive's own cache (`F_FULLFSYNC`), except on a file system that doesn't offer it, such as some network folders. This doesn't say that the content is right: `matches` and `check.py` do. The answer in `results` isn't secured like this, so after the computer itself stopped, go by `designs.jsonl`. What the job did before the crash isn't done again, even with `again`. `run` in each line of `designs.jsonl` tells which run of a job wrote it.

A file that can't be looked at, such as a link that leads out of the source folder, or a design that the data panel doesn't give, is named in `unread` of the answer. The others are exported. A linked subfolder isn't read, and it is named there too.

`.f3z` files are skipped with a reason: the linked designs in them need Fusion's data panel. Upload them there and use `project`.

### `build`

Draws a small made-up part from a fixed list of steps, for example to show a problem without a private design:

```json
{"action": "build", "name": "plate", "output": "made", "steps": [
  {"do": "sketch", "id": "s1", "on": "xy", "draw": [{"rectangle": [[0, 0, 0], [40, 20, 0]]}]},
  {"do": "extrude", "id": "e1", "sketch": "s1", "distance": 10},
  {"do": "hole", "id": "h1", "at": [10, 10, 10], "diameter": 5, "through": true},
  {"do": "rectangular-pattern", "of": ["h1"], "axis": "x", "count": 3, "spacing": 10},
  {"do": "fillet", "edges": [[0, 0, 5]], "radius": 3}]}
```

The answer has `file` (`made/plate.f3d`, below the base folder), `steps` (in the timeline), and `bodies` with `volume_mm3` and `area_mm2`. The part stays open, so `{"action": "export", "open": true, ...}` can follow. An existing file is never replaced. When a step is refused, `why` names it, and nothing is kept.

All lengths are in millimeters, all angles in degrees. Every point is `[x, y, z]` in the space of the component, also in a sketch, and has to lie on the sketch's plane.

| `do` | Fields |
|---|---|
| `component` | `id`, `at` (default `[0, 0, 0]`), `turn`: `{"axis": "z", "angle": 90}`. Later steps with `"in": "<id>"` go into it, and use its own space. |
| `place` | Another placement of a component: `id`, `component`: the id of a `component` step; `at`, `turn` |
| `sketch` | `id`, `on`: a plane (see "Planes, axes, and tools") or `{"plane": "xy", "offset": 5}`; `draw`: a list of the entries in the last table of this section |
| `extrude` | `sketch`; one of `distance` (negative: the other way), `"through": true`, and `to` (a plane or flat face); `flip` for the last two; with `distance` also `symmetric` or `distance2` (the other side); `operation`: `new` (default), `join`, `cut`, `intersect`; `bodies`: a point of each body it works on; `taper`; `wall`: `{"thickness": 2, "side": "one"}` for a thin wall along the outline, on side `one` (default), `two`, or `center`, which can also stand along `curves` instead of a `sketch`; `profile`: a number, `"all"`, a point inside it, or `"text"` for the texts of the sketch (default 0) |
| `revolve` | `sketch`, `axis`; `angle` (default 360), `operation`, `profile` |
| `fillet` | `edges`: a point on each, not at a corner; `radius` |
| `chamfer` | `edges`, `distance`, `distance2` (optional) |
| `hole` | `at`: a point on a flat face; `diameter`; one of `depth`, `"through": true`, and `to` (a plane or flat face); optional: `counterbore`: `{"diameter": 9, "depth": 4}` or `countersink`: `{"diameter": 10, "angle": 90}`, and `tip` (the angle of the drill's point) |
| `thread` | `faces`: points on holes, or on shafts; `type`, `size`, and `class` as Fusion names them; `modeled` (default false), `left` (default false); `length` (without it, the whole face), and with it `offset` (default 0) and `from`: `high` (default) or `low`, the end of the cylinder that it starts at |
| `rectangular-pattern` | `of`: ids of steps; `axis`, `count`, `spacing`; optional `axis2`, `count2`, `spacing2` |
| `circular-pattern` | `of`, `axis`, `count`, `angle` (default 360) |
| `path-pattern` | `of`, `path`, `count`, `spacing`; `start` (0 to 1, where on the path, default 0); `turn` (default false: the copies turn with the path), `flip`, `symmetric` (default false) |
| `mirror` | `of`, `plane` (see "Planes, axes, and tools") |
| `plane` | `id`, and the fields of one way. `from` (a plane) and `offset`; `from`, `axis`, and `angle`; `from`, `round` (a point on a round face that it touches), and `angle`; `between`: two planes; `points`: three points; `edges`: two edges; `curve` (one entry of a path) and `part` (0 to 1, where on the curve; the plane is square to it) |
| `axis` | `id`, and one of `edge`: a point on a straight edge; `points`: two points; `between`: two planes that meet; `round`: a point on a round face; `square_to`: a point on a face that it is square to |
| `shell` | `faces` to open, or `bodies` to hollow without an opening; `inside`, `outside`: thickness of the wall, one or both |
| `draft` | `faces`, `plane` (the one that keeps its outline), `angle`, `flip` (default false: which way it leans) |
| `split-body` | `bodies`, `tool`, `extend` (default true: the tool cuts on past its own end) |
| `split-face` | `faces`, `tool`, `extend` (default true) |
| `combine` | `target`: a point of the body that stays; `tools`: a point of each other body; `operation`: `join` (default), `cut`, `intersect`; `keep_tools` (default false) |
| `scale` | `bodies`, `at` (default `[0, 0, 0]`: the point that stays), `factor`: one number, or `[x, y, z]` |
| `move` | `bodies`; `by`: `[x, y, z]`; `turn`: `{"axis": "z", "angle": 30, "at": [x, y, z]}` (`at` is a point on the axis, default `[0, 0, 0]`); `copy` (default false). It turns first and then moves. With `copy`, the copies move, and the bodies stay. |
| `sweep` | `sketch`, `profile`, `operation`; `path`: a list of curves; optional: `rail` (a list of curves that guides the profile), `twist`, `taper`, `orientation`: `perpendicular` or `parallel` |
| `loft` | `sections`: 2 or more, each `{"sketch": "s1", "profile": 0}`, `{"face": [x, y, z]}`, or `{"point": [x, y, z]}` (first or last only); `rails`: a list of paths, or `center_line`: one path; `operation` |
| `patch` | `curves`: the closed boundary, as a path; `meets`: `connected`, `tangent`, or `curvature` (how it meets the faces beside its edges); `operation` |
| `trim` | `tool`, `remove`: a point on each piece of the surface to take away |
| `extend` | `edges` of a surface, `distance`, `way`: `natural` (default), `tangent`, or `perpendicular` |
| `boundary-fill` | `tools`: planes and bodies; `fill`: a point in each space between them to fill; `operation` |
| `remove` | `body`: a point of it |
| `stitch` | `bodies`: surface bodies; `tolerance` (default 0.1), `operation` |
| `thicken` | `faces`, or `bodies` for whole surface bodies; `thickness` (negative: the other way), `symmetric`, `operation` |
| `offset-face` | `faces`, `distance` (positive: outward) |
| `delete-face` | `faces`; Fusion closes the gap |
| `joint` | `one` (this part moves) and `two`: `{"of": "lid", "face": [x, y, z]}` (the center of a flat face), `{"of": ..., "edge": ...}` (the center of a round edge, the middle of a straight one), or `{"of": ..., "point": ...}`; `flip`, `offset`, `angle`, and what the next table shows |
| `as-built-joint` | The parts stay where they are. `one`, `two`: ids of placed components; `at`: where the joint is, written like `one` of a `joint` (not for `rigid`); and what the next table shows |
| `rigid-group` | `of`: the ids of two or more placed components |

A placed component is named by the id of its `component` or `place` step, and a point on it is in the component's own space. Joints and groups are always in the top design. `kind` of a joint, `rigid` by default, says which directions and `limits` it can have. A direction is `"x"`, `"y"`, or `"z"` of the joint itself. A limit is `[lowest, highest]`, and one of the two can be null:

| `kind` | Directions (default) | `limits` |
|---|---|---|
| `rigid` | none | none |
| `revolute` | `axis` (`z`) | `rotation` |
| `slider` | `axis` (`z`) | `slide` |
| `cylindrical` | `axis` (`z`) | `rotation`, `slide` |
| `pin-slot` | `axis` (`z`), `slide` (`x`) | `rotation`, `slide` |
| `planar` | `axis` (`z`) | `rotation`, `primary`, `secondary` |
| `ball` | `pitch` (`z`), `yaw` (`x`) | `roll`, `pitch`, `yaw` |

Faces, bodies, and edges are picked by a list with one point for each, such as `"faces": [[10, 10, 5]]`. The point has to be inside exactly one face, in or on exactly one solid, or on exactly one surface body. When a step needs a point where the design has none, `build` adds a sketch with that point to the timeline.

**Planes, axes, and tools.** Where a step needs a plane, it can be `"xy"`, `"xz"`, `"yz"`, the id of a `plane` step, or `{"face": [x, y, z]}`, a flat face by a point on it. An axis can be `"x"`, `"y"`, `"z"`, the id of an `axis` step, `{"edge": [x, y, z]}`, or a straight sketch line, `{"sketch": "s2", "at": [x, y, z]}`. A `tool` can be a plane, `{"body": [x, y, z]}`, or a sketch curve, `{"sketch": "s2", "at": [x, y, z]}`, by a point on it.

**Paths.** A path is a list with a point on each of its curves: `{"sketch": "s2", "at": [x, y, z]}` for a sketch curve, or `{"edge": [x, y, z]}`. The curves have to meet end to end.

**Surfaces.** `extrude`, `revolve`, `sweep`, and `loft` make a surface with `"surface": true`. The first three can then have `curves` (written like a path) in place of `sketch` and `profile`, also open ones. An `extrude` with a `wall` can have `curves` too, without `surface`.

**Ends of a loft.** The first and the last section can have `end`: `"free"` (default), `"direction"` with an `angle` (a sketch), `"tangent"` or `"smooth"` (a face), `"sharp"` (default) or `"tangent"` (a point). All but `free` and `sharp` have a `weight` (default 1).

One example of each. Ids such as `s2`, `h1`, and `p1` stand for earlier steps:

```json
{"do": "shell", "faces": [[20, 10, 10]], "inside": 2}
{"do": "draft", "faces": [[0, 10, 5]], "plane": "xy", "angle": 3}
{"do": "split-body", "bodies": [[20, 10, 5]], "tool": "p1"}
{"do": "split-face", "faces": [[20, 10, 10]], "tool": {"sketch": "s2", "at": [20, 5, 10]}}
{"do": "combine", "target": [5, 5, 5], "tools": [[30, 5, 5]], "operation": "cut", "keep_tools": true}
{"do": "scale", "bodies": [[20, 10, 5]], "factor": [1, 1, 2]}
{"do": "move", "bodies": [[20, 10, 5]], "by": [50, 0, 0], "turn": {"axis": "z", "angle": 90}, "copy": true}
{"do": "extrude", "curves": [{"sketch": "s2", "at": [10, 0, 0]}], "surface": true, "distance": 20}
{"do": "patch", "curves": [{"sketch": "s1", "at": [20, 0, 0]}, {"sketch": "s1", "at": [40, 10, 0]}, {"sketch": "s1", "at": [20, 20, 0]}, {"sketch": "s1", "at": [0, 10, 0]}]}
{"do": "trim", "tool": "yz", "remove": [[-5, 10, 0]]}
{"do": "extrude", "sketch": "s1", "to": {"face": [20, 10, 30]}, "operation": "cut", "bodies": [[20, 10, 5]]}
{"do": "extend", "edges": [[20, 0, 0]], "distance": 5}
{"do": "boundary-fill", "tools": ["p1", {"body": [20, 10, 5]}], "fill": [[20, 10, 8]]}
{"do": "remove", "body": [20, 10, 5]}
{"do": "stitch", "bodies": [[20, 10, 0], [20, 0, 5]]}
{"do": "thicken", "bodies": [[20, 10, 0]], "thickness": 2, "symmetric": true}
{"do": "offset-face", "faces": [[20, 10, 10]], "distance": 3}
{"do": "delete-face", "faces": [[10, 7.5, 5]]}
{"do": "component", "id": "lid", "at": [0, 0, 20], "turn": {"axis": "z", "angle": 90}}
{"do": "place", "id": "lid2", "component": "lid", "at": [100, 0, 0]}
{"do": "joint", "one": {"of": "lid2", "face": [20, 10, 0]}, "two": {"of": "lid", "face": [20, 10, 10]}, "kind": "revolute", "limits": {"rotation": [0, 90]}}
{"do": "as-built-joint", "one": "lid", "two": "lid2", "kind": "slider", "at": {"of": "lid", "edge": [20, 0, 10]}, "limits": {"slide": [null, 30]}}
{"do": "rigid-group", "of": ["lid", "lid2"]}
{"do": "plane", "id": "p1", "from": "xy", "axis": {"edge": [20, 0, 0]}, "angle": 30}
{"do": "axis", "id": "a1", "points": [[0, 0, 0], [40, 20, 0]]}
{"do": "path-pattern", "of": ["h1"], "path": [{"edge": [20, 0, 10]}], "count": 4, "spacing": 8}
{"do": "hole", "at": [10, 10, 10], "diameter": 5, "to": {"face": [30, 10, 0]}, "counterbore": {"diameter": 9, "depth": 4}}
{"do": "thread", "faces": [[10, 7.5, 5]], "type": "ISO Metric profile", "size": "M6x1", "class": "6H", "length": 6}
{"do": "sweep", "sketch": "s1", "path": [{"sketch": "s2", "at": [0, 0, 10]}, {"sketch": "s2", "at": [10, 0, 30]}], "twist": 90}
{"do": "loft", "sections": [{"face": [20, 10, 10], "end": "tangent", "weight": 1}, {"sketch": "s3"}], "rails": [[{"sketch": "s4", "at": [0, 10, 20]}], [{"sketch": "s5", "at": [40, 10, 20]}]]}
```

Sheet metal can't be drawn yet: which calls of Fusion make these steps isn't confirmed. Their fields are read and checked, and then the step is refused with that reason.

| `do` | Fields | Example |
|---|---|---|
| `base-flange` | `sketch`, `profile`, `side`: `one` (default) or `two` | `{"do": "base-flange", "sketch": "s1"}` |
| `edge-flange` | `edges`, `height`, `angle` (default 90), `position` of the bend: `inside` (default), `outside`, `start-edge`, or `tangent`; `flip` | `{"do": "edge-flange", "edges": [[20, 0, 2]], "height": 15}` |
| `bend` | `face`, `line`: a sketch line; `angle` (default 90), `flip` | `{"do": "bend", "face": [20, 10, 2], "line": {"sketch": "s2", "at": [20, 5, 2]}}` |
| `unfold` | `face`: a point on the flat face that stays; `bends`: a point on each bend | `{"do": "unfold", "id": "u1", "face": [20, 10, 2], "bends": [[20, -1, 1]]}` |
| `refold` | `of`: the id of an `unfold` | `{"do": "refold", "of": "u1"}` |

What a sketch's `draw` can hold. Each curve can also have `"construction": true`:

| Entry | Example |
|---|---|
| `line`: two points | `{"line": [[0, 0, 0], [40, 0, 0]], "construction": true}` |
| `rectangle`: two opposite corners | `{"rectangle": [[0, 0, 0], [40, 20, 0]]}` |
| `circle`: center, radius | `{"circle": [[10, 10, 0], 4]}` |
| `arc`: start, any point between, end | `{"arc": [[0, 0, 0], [5, 5, 0], [10, 0, 0]]}` |
| `ellipse`: center, end of one axis, any other point on it | `{"ellipse": [[0, 0, 0], [20, 0, 0], [0, 10, 0]]}` |
| `spline`: 2 to 100 points that it goes through. For a closed area, close it with a line, an arc, or a second spline. | `{"spline": [[0, 0, 0], [10, 6, 0], [20, 0, 0]]}` |
| `slot`: the centers of its two round ends, width | `{"slot": [[0, 0, 0], [20, 0, 0], 8]}` |
| `polygon`: center, one corner, number of sides | `{"polygon": [[0, 0, 0], [10, 0, 0], 6]}` |
| `point` | `{"point": [5, 5, 0]}` |
| `text`: `text`, `font` (a font that this computer has), `height`, and two opposite corners `at` and `to` of its box | `{"text": {"text": "AB 12", "font": "Arial", "height": 8, "at": [0, 0, 0], "to": [60, 12, 0]}}` |

## Heartbeat

```json
{"time": 1766512931.2, "answered": 1766512930.9, "pid": 4312, "job": "e1", "design": "clip", "since": 1766512900.0, "unsaved_before": 0}
```

- `time`: the runner lives. `answered`: Fusion itself answered last. `since`: when the current design (or job) began. `unsaved_before`: how many documents with unsaved changes were open when the job began, not counting those that only the runner itself has changed. Without a job, it is null.
- No job and `answered` older than 3 minutes: Fusion hangs or shows a dialog.
- During a job `answered` stands still, that's normal. In a large design without a timeline `time` can stand still for several minutes too, and then go on. Call it stuck only when `time` is older than 15 minutes, or when `since` says more than 45 minutes for one design. Never end Fusion while a design with unsaved changes is open.
- Then end Fusion the normal way (see "End Fusion" for your system below) and wait 2 minutes. End it hard only if it is still there, `job` isn't null, AND `unsaved_before` is 0. In every other case ask the person to look at Fusion: it may be asking about unsaved work.
- No `heartbeat.json` 5 minutes after the start: Fusion waits for the sign-in or shows a message. Ask the person.

## Windows (PowerShell)

Copy the folder `tools\fusion-runner` of the repository, or unzip `runner.zip`, to `$base\fusion-runner` first (with the base folder below: `C:\fusion-round-1\fusion-runner`), so that this README is `$base\fusion-runner\README.md`. Step 2 copies from there.

Fusion must have been started once before, so that its `API` folder is there. Close Fusion before the first install.

These lines are for the Windows PowerShell 5.1 that comes with Windows, and also work in PowerShell 7.

- An agent often gets a new PowerShell for each command, and then `$base` and the others are empty. Save each block below as a script, or send it as one command.
- Windows doesn't run script files by default. This does: `powershell -NoProfile -ExecutionPolicy Bypass -File C:\fusion-round-1\setup.ps1`
- Letters such as `ü` or `é` in a path: save the script as UTF-8 with a byte-order mark. Without the mark, PowerShell 5.1 reads them wrong, and the runner doesn't find the folder.
- A program that was just installed, such as `git`, `gh`, or `py`, isn't found in a PowerShell that was open before. Read the new path first: `$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')`

### Install and start

```powershell
$base   = 'C:\fusion-round-1'
$source = 'D:\My Fusion files'      # or '' for designs in the data panel
$addins = "$env:APPDATA\Autodesk\Autodesk Fusion 360\API\AddIns"
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
New-Item -ItemType Directory -Force "$base\download", "$base\jobs" | Out-Null

# 1. The newest published exporter with a Windows download, checked against SHA256SUMS
$all = Invoke-RestMethod 'https://api.github.com/repos/dutchman-cad/dutchman-export-fusion/releases?per_page=10'
$rel = $all | Where-Object { -not $_.draft -and ($_.assets.name -like '*-windows.zip') } | Select-Object -First 1
if (-not $rel) { throw 'no release with a Windows download was found' }
$zip = $rel.assets | Where-Object name -like '*-windows.zip'
$sum = $rel.assets | Where-Object name -eq 'SHA256SUMS'
# Without -UseBasicParsing, PowerShell 5.1 can stop here and ask whether scripts in the page may run.
Invoke-WebRequest $zip.browser_download_url -OutFile "$base\download\$($zip.name)" -UseBasicParsing
Invoke-WebRequest $sum.browser_download_url -OutFile "$base\download\SHA256SUMS" -UseBasicParsing
$want = ((Get-Content "$base\download\SHA256SUMS" | Where-Object { $_ -like "*$($zip.name)" }) -split '\s+')[0]
$have = (Get-FileHash "$base\download\$($zip.name)" -Algorithm SHA256).Hash
if (-not $want -or $have -ne $want) { throw 'the download does not match SHA256SUMS' }
Expand-Archive "$base\download\$($zip.name)" "$base\download" -Force
$said = & "$base\download\$($zip.name -replace '\.zip$','')\bin\dutchman-export-fusion.exe" install-addin --json
if (-not ($said | ConvertFrom-Json).installed) { throw "the exporter was not installed: $said" }
$rel.tag_name | Set-Content "$base\exporter-version.txt"      # the program itself only says 0.1.0

# 2. The runner, from the folder where this README is
Copy-Item "$base\fusion-runner\DutchmanRunner" $addins -Recurse -Force
$set = @{ base = $base }; if ($source) { $set.source = $source }
[IO.File]::WriteAllText("$addins\DutchmanRunner\settings.json", ($set | ConvertTo-Json))

# 3. Start Fusion. Several folders have a FusionLauncher.exe; only the one with an .ini beside it starts Fusion.
#    The two places: installed for one person, or for everyone on the computer.
$ini = Get-ChildItem "$env:LOCALAPPDATA\Autodesk\webdeploy\production\*\FusionLauncher.exe.ini", "$env:ProgramFiles\Autodesk\webdeploy\production\*\FusionLauncher.exe.ini" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
if (-not $ini) { throw 'Fusion was not found: ask the person to start it from the Start menu' }
Start-Process ($ini.FullName -replace '\.ini$', '')
```

If Fusion shows an error or doesn't start, ask the person to start it from the Start menu. That always works, and the runner starts with it.

When the exporter was not installed because Fusion's API folder is missing, start Fusion once, sign in, close it, and run the block again. When Fusion runs but `heartbeat.json` doesn't appear, Fusion was open before the install, or it didn't load the runner: close it and start it again, or select **DutchmanRunner** once under **Utilities > Add-Ins** and press **Run**.

### Send a job and wait for its answer

```powershell
$base = 'C:\fusion-round-1'
$name = 's1'                        # a new name for each job
$job  = '{"action": "state"}'
$minutes = 5                        # how long this command waits; the job itself goes on
[IO.File]::WriteAllText("$base\jobs\$name.tmp", $job)
Rename-Item "$base\jobs\$name.tmp" "$name.json"
$end = (Get-Date).AddMinutes($minutes)
do {
    Start-Sleep 2
    $answer = Get-Content "$base\results\$name.json" -Raw -ErrorAction SilentlyContinue
} while ((Get-Date) -lt $end -and (-not $answer -or ($answer | ConvertFrom-Json).state -eq 'running'))
if ($answer) { $answer } else { 'no answer yet: see heartbeat.json' }
```

Write job files like this, not with `>` or `Set-Content -Encoding ascii`: `>` writes a kind of text that the runner can't read, and `ascii` turns `ü` into `?`. To wait longer for a job that was sent already, run the block again without the `WriteAllText` and `Rename-Item` lines.

### End Fusion

The normal way is the job `quit`. When the runner doesn't answer anymore, close the window. Fusion asks about unsaved work itself:

```powershell
Get-Process Fusion360 -ErrorAction SilentlyContinue | ForEach-Object { [void]$_.CloseMainWindow() }
```

Never send the next block together with this one: it would end Fusion while it asks. Wait 2 minutes first. The block ends Fusion hard, and it refuses unless a job has been at one design for 20 minutes and no unsaved work was open when that job began:

```powershell
$base = 'C:\fusion-round-1'
$beat = Get-Content "$base\heartbeat.json" -Raw | ConvertFrom-Json
$spent = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - $beat.since
if (-not $beat.job -or $beat.unsaved_before -ne 0 -or $spent -lt 1200) { throw 'not now: ask the person to look at Fusion' }
Get-Process -Id $beat.pid | Where-Object ProcessName -eq 'Fusion360' | Stop-Process -Force
```

### Change or remove

A changed exporter: for Python-only changes, copy `addin\*` of the clone over `$addins\DutchmanExport`. After a Rust change, `cargo build --release -p dutchman-export-fusion` in the clone, then `target\release\dutchman-export-fusion.exe install-addin --json`, and then copy `addin\*` as well (the build doesn't always notice a change that is only in `addin\`).

Remove the runner: delete `$addins\DutchmanRunner`.

## Mac (zsh or bash)

Copy the folder `tools/fusion-runner` of the repository, or unzip `runner.zip`, to `$base/fusion-runner` first (with the base folder below: `~/fusion-round-1/fusion-runner`), so that this README is `$base/fusion-runner/README.md`. Step 2 copies from there.

Fusion must have been started once before. Close it before the first install. Save the lines up to step 3 as a script and run it with `bash`, because they stop at the first problem. For the later lines, set `base` and `addins` in your terminal as well. Files fetched with `curl` carry no download mark, so macOS doesn't stop the program.

```bash
base="$HOME/fusion-round-1"
source_dir="$HOME/Documents/My Fusion files"     # or "" for designs in the data panel
addins="$HOME/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns"
mkdir -p "$base/download" "$base/jobs"; cd "$base/download"

# 1. The newest published exporter with a Mac download, checked against SHA256SUMS
curl -fsSL 'https://api.github.com/repos/dutchman-cad/dutchman-export-fusion/releases?per_page=10' -o releases.json
tag=$(python3 -c 'import json
print(next(r["tag_name"] for r in json.load(open("releases.json"))
           if not r["draft"] and any(a["name"].endswith("-macos.zip") for a in r["assets"])))') || exit 1
name="dutchman-export-fusion-${tag#v}-macos"
at="https://github.com/dutchman-cad/dutchman-export-fusion/releases/download/$tag"
curl -fsSLO "$at/$name.zip" && curl -fsSLO "$at/SHA256SUMS"
grep " \*\{0,1\}$name.zip\$" SHA256SUMS | shasum -a 256 -c - || { echo 'the download does not match SHA256SUMS'; exit 1; }
unzip -oq "$name.zip" && "./$name/bin/dutchman-export-fusion" install-addin --json
echo "$tag" > "$base/exporter-version.txt"       # the program itself only says 0.1.0

# 2. The runner, from the folder where this README is
mkdir -p "$addins/DutchmanRunner"
cp -R "$base/fusion-runner/DutchmanRunner/." "$addins/DutchmanRunner/"
python3 - "$base" "$source_dir" "$addins/DutchmanRunner/settings.json" <<'PY'
import json, sys
settings = {"base": sys.argv[1]}
if sys.argv[2]: settings["source"] = sys.argv[2]
json.dump(settings, open(sys.argv[3], "w", encoding="utf-8"))
PY

# 3. Start Fusion
open -b com.autodesk.fusion360

# A job, and its answer
printf '{"action": "state"}' > "$base/jobs/s1.tmp" && mv "$base/jobs/s1.tmp" "$base/jobs/s1.json"
cat "$base/results/s1.json"

# Is Fusion running? Prints its process id. (Helpers with "Fusion" in their path may go on; they don't count.)
pgrep -f 'Autodesk Fusion.app/Contents/MacOS/Autodesk Fusion'

```

End Fusion: send the job `quit` first. When it says done, or when the runner doesn't answer anymore, ask Fusion to end. It asks about unsaved work itself:

```bash
osascript -e 'tell application id "com.autodesk.fusion360" to quit'
```

Never send the next block together with this one: it would end Fusion while it asks. Wait 2 minutes first. The block ends Fusion hard, and it refuses unless a job has been at one design for 20 minutes and no unsaved work was open when that job began:

```bash
base="$HOME/fusion-round-1"
pid=$(python3 -c 'import json, sys, time
beat = json.load(open(sys.argv[1]))
if not beat["job"] or beat["unsaved_before"] != 0 or time.time() - beat["since"] < 1200: sys.exit("not now: ask the person to look at Fusion")
print(beat["pid"])' "$base/heartbeat.json") && ps -p "$pid" -o comm= | grep -q 'Autodesk Fusion' && kill -9 "$pid"
```

- The first `osascript` line can make macOS ask once whether the terminal may control Fusion. If the person says no, ask them to quit Fusion themselves. Don't use `pkill` or `kill` instead: Fusion then ends without asking about unsaved work.
- `python3` comes with Apple's command line tools. When they're missing, macOS offers to install them at the first use of `python3` or `git`; that is one click for the person.
- `solidcraft-cli`: normally `/Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli`.
- Changed exporter, Python only: `cp -R addin/. "$addins/DutchmanExport/"` in the clone. After a Rust change: `cargo build --release -p dutchman-export-fusion`, then `target/release/dutchman-export-fusion install-addin --json`, then the `cp` line as well.
- Remove the runner: delete `$addins/DutchmanRunner`.

## Check the exports outside of Fusion: `check.py`

Plain Python 3.8 or newer, one file, no packages. On Windows `py -3 check.py ...`, on a Mac `python3 check.py ...`.

Windows comes without Python: `python` alone may only open the Microsoft Store. Install it once with `winget install -e --id Python.Python.3.12`, and then read the new path as described under Windows.

```
check.py run EXPORTS WORK FOUND --exporter PROGRAM --solidcraft-cli PROGRAM [--before OLD_RESULTS.csv]
check.py one MODEL DESIGN [--all]
check.py words EXPORTS FILE [FILE ...] [--repo CLONE]
```

- `run` takes every `*.model.json` below EXPORTS (a linked folder inside EXPORTS isn't followed), copies it to WORK (the program writes notes into the file it reads, so the export stays as it is), builds it in SolidCraft, compares every body with Fusion, and also the places, names, colors, joints, and what is shown, and writes `results.csv` and `gaps.csv` into FOUND. It makes the folders itself. Prints at most 10 lines. A design whose export and programs didn't change isn't built again. Exits with 0; with 1 when something got worse than in `--before`; with 2 when it couldn't run.
- `one` compares one design in the same way, says in plain words what is wrong and what couldn't be compared, and names the first step of each part that didn't come over. It prints the first five of each; `--all` prints everything. Exits with 1 when anything is wrong; what couldn't be compared is only said.
- `results.csv`: `design, steps, blocked, bodies, matches (yes, no, not compared), first_problem, places, names, colors, joints, shown`. `gaps.csv`: `feature, reason, steps, designs, example`, most frequent first. In a reason, `NAME` stands for a name from the design. A design that is wrong without any reason for it is the most serious kind and stands at the top of both.
- `matches` is about the bodies alone. The last five columns say `yes`, `no: ` and what is wrong, or `not compared: ` and why, and `yes` too when there is nothing of that kind. One thing that a program doesn't say makes the whole column `not compared`, never `yes`. `--before` also takes an older table without these columns.
  - `places`: position and turn of every component, also without a body, and which are missing or extra.
  - `names`: of components and bodies. The number for a name that is taken, as in `Lid (2)`, is no difference.
  - `colors`: of bodies and single faces, and how see-through they are. Rounding is no difference.
  - `joints`: kind, the two parts, axis, and limits. A joint that isn't there has to be named in the export's notes.
  - `shown`: bodies, sketches, and construction planes that one program shows and the other hides. The export doesn't say whether Fusion shows its construction geometry, so a design that has some is never `yes` here.
- PROGRAM for `--exporter`: `<AddIns>/DutchmanExport/bin/dutchman-export-fusion` (`.exe` on Windows), or your own build.
- `words` refuses a text, a `git diff`, or a model.json that has a name from a design in EXPORTS (design, component, body, step, sketch, parameter), a folder or the user name of this computer, an e-mail address, or a private body. It also takes the names in `designs.jsonl`, so a design that failed or was skipped is known too. Upper and lower case, spaces, and signs make no difference. In a diff, it checks everything except the lines that are removed or only shown. Names that are one ordinary word, very short, or read like a step of Fusion's with a number ("Shell 200") can't be told from other text. It looks for them as whole words and prints every place that has one, with its line. A saved design is called "Plate v3" in Fusion, so it looks for "Plate" too. Names written exactly as Fusion gives them by itself ("Shell1", "Body1 (2)", "Part") count as Fusion's: they are neither looked for nor printed, so watch for a design of yours that has such a name. Exit 0: may be sent, and none of those names is in it. Exit 1: must not, and it says why. Exit 2: not checked, so don't send either. Exit 3: nothing else private was found, but a person has to read the printed places before it is sent. `--repo` is the clone: words it already has are public. EXPORTS must hold ONLY the person's designs, never the made-up parts.

`check.py --help` has the details.

## To add an action

`ACTIONS` in `DutchmanRunner.py` is the table: name → function `(runner, job, answer)`. The function fills `answer`, and raises `Refused("why")` for a job it doesn't do. Paths only through `runner.inside(base_or_source, path)`; documents only through `runner.opened(document)`, so that `close` knows them.

## Pack `runner.zip`

For someone without a clone: `python3 tools/fusion-runner/make_zip.py runner.zip`
