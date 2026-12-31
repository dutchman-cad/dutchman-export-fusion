# dutchman-export-fusion

Exports a Fusion design's timeline to a SolidCraft command script, from inside Fusion.
It is a Dutchman `cad-exporter` module.

Fusion keeps the history of a design: sketches, extrudes, fillets, and holes, in order.
This add-in reads that history, writes it as a small neutral JSON model, and the module
program turns the model into a SolidCraft script (`{"commands":[...]}`). The result is a
parametric rebuild in SolidCraft, not a mesh.

## Improve it with an AI agent

Does one of your designs lose a step, or come over as a finished shape? Your own AI agent can find out why, and often fix it.
It installs the exporter, exports your designs, compares them with Fusion, and works through what is missing. It also
opens public issues and pull requests here in your name, from your GitHub account, but only if you allow it.

You need Fusion and [Claude Code](https://code.claude.com/docs/en/overview) on the same Windows computer or Mac. Make an empty
folder (`C:\fusion-round-1`, or `fusion-round-1` in your home folder on a Mac), start Claude Code in it, and paste this:

```text
Clone https://github.com/dutchman-cad/dutchman-export-fusion into the folder repo here. Without git, use the repository's ZIP instead. Then read repo/docs/agents/fusion.md and do what it says. A NOTES.md in this folder comes first: read it and go on from there.
```

It asks you everything once, and then works alone. Your designs stay on your computer.
[The guide](docs/agents/fusion.md) says what happens.

## Sweep paths

Sweep paths can chain curves from multiple exported sketches. Missing
path sketches are captured before the sweep. Model edges with exact line, circular
arc, or supported planar clamped spline geometry are captured as auxiliary sketch
curves; these snapshots do not modify the source body. Spatial spline edges,
periodic splines, helices, and other unsupported geometry retain named refusals.
Curves on independent planes can form an exact nonplanar chain. Editable 3D sketches
carry lines, circular arcs, points, and exact uniform control splines into sweep paths
and loft rails or center lines. Flat outlines of mixed sketches stay usable as profiles.
Spatial constraints and dimensions aren't carried over yet; unsupported curves are named.
SolidCraft's `solid.sweep` takes sketch-curve references or picks on existing body edges.
Base wire snapshots do not create a body whose edges could be picked.

SolidCraft 0.61 supports perpendicular and parallel orientation and twist through
±1440 degrees. The exporter preserves these options. A sweep over a part of its
path, or both ways from its profile, gets a path of exactly that length. A taper
angle becomes SolidCraft's end scale where the two are the same shape: along a
straight path, with one circle around it. Straight sides work too when all are equally far from it.
One straight guide rail works beside a straight path. Fusion's end faces have to
confirm each of these ([the limits](docs/fusion-steps.md#sweep)). Guide surfaces and
other orientations retain named refusals. Synthetic command scripts validate the supported path forms;
real Fusion fixture reruns are still needed to confirm the affected designs.

## Sheet metal

Fusion sheet metal exports through SolidCraft's `sheet.flange`:

- A **base flange** becomes a SolidCraft base flange, with the thickness, bend radius, and
  K-factor of the active sheet metal rule and the side (side one or side two) of the profile.
- An **edge flange** on one or more full edges becomes an edge flange with its height, the
  height datum (inner faces, outer faces, tangent to bend), angle, bend radius (the rule's, or
  the feature's override), flip, and any of Fusion's bend positions
  ([how](docs/fusion-bend-positions.md)).
- A **symmetric, two-sided, or two-offsets width** becomes the edge flange's start and end setbacks,
  measured from the bend Fusion built. Unequal setbacks need smooth faces that join the edge to a base
  flange. See [how a width is read](docs/fusion-two-offsets-flange.md).
- A **contour flange** that makes a sheet of its own keeps its sketch lines and tangent arcs. The
  faces of the finished sheet have to prove the side and the width. On the whole edge of a plain
  plate it becomes edge flanges. See
  [contour flanges](docs/fusion-contour-flange.md).

These stop with a named reason instead of an approximate shape: a centered base flange,
a height up to an object, a width narrower than the edge where flange edges meet, a corner relief other than the rule's trim-to-bend at placement No,
or its square or round relief at Intersection
where flange edges meet (other sizes and placements, tear, and weld reliefs are not supported
yet; [why](docs/fusion-corner-reliefs.md)),
corner overrides, a bend relief other than Tear where the sheet
runs on past the bend (other than a Straight relief beside a width narrower than the edge),
a contour flange built onto an existing body other than a plain plate, hems ([why](docs/fusion-hem.md)), bends, unfold,
refold, flat pattern, and rule edits.

## Parts

| Path | What it is |
|---|---|
| `addin/` | The Fusion add-in (Python). Adds **Export to SolidCraft...** under **Utilities > Add-Ins**. |
| `addin/extract/` | Reads the design into the model. Plain functions, tested without Fusion. |
| `model-schema/model.schema.json` | The neutral model (`dutchman-export.model/1`). CAD-neutral, shared with other exporters. |
| `crates/solidcraft-emit` | Library: model JSON to SolidCraft command script. |
| `crates/dutchman-export-fusion` | The module program (`info`, `install-addin`, `open-docs`, `emit`, `validate`, `complete`). |
| `tests/models`, `tests/golden` | Hand-written models and the scripts they must emit. |

## Install

The easiest way is from Dutchman, without a terminal: start Fusion once, then in Dutchman
(0.6.1 or newer) open **Settings** and choose **Install Fusion add-in**. Dutchman downloads the newest release, checks it
against the release's checksums, and writes it into Fusion's AddIns folder.

Without Dutchman, use the installer for your system from
[Releases](https://github.com/dutchman-cad/dutchman-export-fusion/releases). Start Fusion once
before the first install so that its API folder exists.

- **Windows:** double-click `dutchman-export-fusion-<version>-windows-setup.exe`.
  It installs for your account without administrator rights. If SmartScreen says **Windows protected
  your PC**, check that you downloaded it from this project's release, then choose **More info > Run anyway**.
  An earlier add-in is replaced. To remove it later, use **Settings > Apps > Installed apps > Dutchman Export > Uninstall**;
  only this add-in is removed.
- **Mac (Apple silicon and Intel):** open `dutchman-export-fusion-<version>-macos.dmg`, then
  double-click **Install Dutchman Export.app** inside it. This installs a Fusion add-in; there is
  nothing to drag into Applications.
  If macOS blocks the first open, click **Done**, open **System Settings > Privacy & Security**,
  scroll to **Security**, and choose **Open Anyway** for this installer. Authenticate and confirm
  **Open Anyway** when asked. Double-click the installer again if needed. Eject the image after installing.

After installing, start Fusion again, then choose **Utilities > Add-Ins > Export to SolidCraft...**.
If it isn't there, Fusion still has an earlier version's setting: open **Scripts and Add-Ins** in the same menu,
select **DutchmanExport**, and turn on **Run**. The add-in then asks whether to start with Fusion from now on.
If Fusion is running during a Windows install, the wizard offers to continue; it never closes Fusion.
Close Fusion yourself before replacing an add-in in use.

The zip is the fallback. Download the zip for your system and unzip it. Double-click
**Install.command** on Mac or **Install.bat** on Windows in the unzipped folder. The window shows
its result and stays open until you press Return or a key. If macOS blocks Install.command, use
**System Settings > Privacy & Security > Open Anyway**. Allow Terminal to read Downloads if asked;
if it can't read the folder, move the unzipped folder into your home folder. If Windows shows
**Open File - Security Warning**, check that the file came from this project's release. Then choose **Run**.

For the terminal fallback, run these commands from the unzipped folder:

- **Windows** (PowerShell): `.\bin\dutchman-export-fusion.exe install-addin`
- **Mac** (Terminal): `bash Install.command`

On Mac, the installer runs a copy of the program from a temporary folder, so it never changes
the unzipped download folder: macOS may not let Terminal write in Downloads,
and it stops a program that still has its download mark. Check the zip against
`SHA256SUMS` first.

This puts the add-in and its program in Fusion's AddIns folder, replacing an older version:

- Windows: `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns`
- macOS: `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns`

Use `--app-dir DIR` to choose another AddIns folder. With `--json` the command prints
`{"installed":true,"path":...}` or `{"installed":false,"reason":...}`. To uninstall, stop the
add-in in Fusion first. Then delete its `DutchmanExport` folder (or use Installed apps for the Windows setup, which removes everything).
The setting for the daily version check is a folder of its own that you can delete too:
`%APPDATA%\dutchman-export-fusion` on Windows, `~/Library/Application Support/dutchman-export-fusion` on Mac.

The Mac program in the zip and in the disk image runs on Apple silicon and on Intel.
The Linux and Windows archives target x86-64.
Fusion itself runs on Windows and macOS; the Linux program is for batch emission and
validation. For batch conversion outside Fusion, run
`dutchman-export-fusion emit design.model.json -o design.solidcraft.json`.
Use `dutchman-export-fusion emit --help` and `validate --help` for options.

`dutchman-export-fusion complete design.model.json -o design.solidcraft.json` emits, validates,
and switches the parts that come out wrong to their stored shapes, then lists what each part came to.
One build names every wrong part. It exits with 1 when bodies still differ, with 3 when nothing
could be compared, and with 4 when nothing is wrong but some finished shapes from Fusion differ slightly. `emit --solidcraft-cli` compares the same way; without it, `emit` says that the
steps weren't checked.

In Dutchman: **Settings > Modules**, add the Fusion exporter, then use its install action.

## Run it in Fusion

1. Start Fusion. The add-in starts with it. To switch that off or on, open **Utilities > Add-Ins** (Scripts and
   Add-Ins), select **DutchmanExport**, and change **Run on Startup**.
2. Open a design and choose **Utilities > Add-Ins > Export to SolidCraft...**.
3. Choose a name for the `.sc` design. Beside it the add-in writes `<design>.model.json`,
   then runs `dutchman-export-fusion emit` to write `<design>.solidcraft.json`.
4. If SolidCraft is installed, the add-in runs `complete` instead of `emit`. That builds the
   script in SolidCraft and compares each part's bodies with the numbers Fusion reported: their
   count, volume, area, center of mass (relative tolerance 1e-4), and box. A surface body has no
   volume or center, so surface bodies are compared by their count, area, and box. Fusion's volume of
   a solid with spline faces can be off by more than that; if a fine mesh in Fusion has SolidCraft's
   volume and all else is right, the body passes, and a note says so. The model lists surface bodies
   under `surface_bodies`, apart from the solid ones in `bodies`. A part that differs comes
   over as its finished shape, and the report names it and what differs. The add-in then saves
   `<design>.sc` beside the script: open that file in SolidCraft. No existing file is ever replaced;
   the new files get the next free name, such as `<design> (2).sc`. Without SolidCraft, the report
   says that the steps weren't checked.
   If steps couldn't stay editable, `<design>.steps-to-report.json` describes them without names.
   They can then be rebuilt from it. Read it before you share it: nothing is sent by itself.

The result window counts the steps in three groups:

- **Editable**: you can change the step in SolidCraft, as in Fusion.
- **Fixed**: the step itself couldn't be exported. A finished piece makes the same change in its place. The
  steps before and after it stay editable. The piece doesn't: when you edit an earlier step, it stays where it is.
  SolidCraft shows a warning when the piece no longer touches the part. When it still does, but in the wrong
  place, SolidCraft says nothing. Look at that place after every edit.
- **Lost**: the step is part of a finished shape.

The add-in runs the program that `install-addin` put beside it. `DUTCHMAN_EXPORT_FUSION` (a
full path) chooses another one; without either, it looks on `PATH`.
It uses the newest SolidCraft it finds on `PATH` or where the SolidCraft installer puts it, and says
which version it used. It's made for SolidCraft 0.78.0 or newer; an older one can
refuse steps, or fail to open the design. Set `SOLIDCRAFT_CLI` to the full path of a
`solidcraft-cli` to choose one yourself. Without SolidCraft, build the script later with
`solidcraft-cli run design.solidcraft.json --save design.sc`.

## What is covered today

[Which Fusion steps come over editable](docs/fusion-steps.md) lists every kind of step with what keeps it
editable or leaves it as finished shape. It also covers joints, components,
linked designs, colors, hidden things, and sketches.

## Guides

- [How to read the notes after an export](docs/fusion-reading-the-notes.md)
- [What each message means, and what you can do](docs/fusion-warnings.md)
- [What "kept as stored shape" means](docs/fusion-stored-shape.md)
- [Assemblies and joints: first steps](docs/fusion-assemblies-first-steps.md)
- [Linked designs](docs/fusion-linked-designs.md)
- [Colors](docs/fusion-colors.md)

## Linked components

Linked components from other designs export with their own features. Nested
linked components and repeated placements are supported. When a linked part's steps can't be
read from inside the assembly, the part keeps its finished shape. The add-in offers to open the
linked designs and read the steps there. This is off unless you choose it, because Fusion may
recompute designs in memory. Save your own changes first.
See [assemblies](docs/fusion-assemblies.md).

## Assembly construction geometry

Assembly timelines preserve construction planes, including planes with no component
owner (exported in the root component). Construction axes and points have no model
schema item, so they are skipped with an Info note. Joint frames still use Fusion's
evaluated geometry, including frames referencing construction planes.
Grounding is read only for top-level occurrences; nested occurrences export as
not grounded, unless a rigid group holds one to a grounded subassembly. Supported joint types are unchanged. Joints inside a component are
exported once for each placement of it, at the position it has there; one whose position
doesn't fit where its parts stand is skipped. A joint whose two axes aren't parallel
is exported when it is rigid, or when its travel or the direction Fusion states shows which
axis it follows. A one-sided limit or a rest value is left out with
a warning, and the joint is exported. As-built revolute, slider, and cylindrical joints
that stand away from zero get limits counted from there. A slider along a custom
direction is exported only when that direction is certain. A ball joint counts from where
it stands, without its limits. A locked joint gets limits that hold it. Joints that Fusion shows
as failed, or that stand past their limits, are skipped. See [assemblies](docs/fusion-assemblies.md).

## Sidecars and sketch profiles

Base STEP sidecars are written beside emitted scripts. Run these scripts with
`solidcraft-cli run script.json --script-relative`. Only an explicitly named
single MANIFOLD_SOLID_BREP matching the Fusion body name is accepted; other
payloads produce a named refusal.

Sketch profiles preserve resolved lines, circular arcs, and circles. Three-point
arcs plus offset or projected versions retain their resolved geometry. Evaluated fitted splines,
control-point splines, fixed splines, ellipses, elliptical arcs, and conics export through exact
clamped NURBS where SolidCraft 0.61 supports them. Periodic curves, knot vectors that aren't
clamped, unequal weights above degree 2, and a fixed spline that is only part of its NURBS curve
receive named profile refusals that say what is missing. Constraints and dimensions come over where
SolidCraft can hold them without moving a curve.

An extrude of sketch text exports the outlines Fusion made for its letters, with their holes, in a
sketch of their own. The shape doesn't depend on the fonts of the computer that opens it, but the
text can't be edited as text; the sketch's name keeps the words, and the export report says so.
Several texts, and texts beside a sketch profile, work in one extrude. These are refused by name:
outlines that touch, cross, or aren't closed, a text that lies on the material of another text or
profile of the same extrude, a thin extrude of a text, and text in any feature other than an extrude
or an emboss.

## Fusion threads

A cosmetic thread resizes its cylinder. We measure the radius just before and just after the
step and export the difference as `solid.offset_face`. That works for every standard and class. An
ISO metric or Unified thread also gets a cosmetic `solid.thread` with its size, class, hand, and
length. Modeled threads are refused for both full-length and partial extents, because their shape
differs from Fusion.
The live probe confirms the high/low end and offset mapping
([measurements and limits](docs/fusion-partial-thread.md)).

Fusion extent and blend limits (SolidCraft 0.61): one-sided to-object revolves
accept evaluated face or vertex points, without a surface offset. Symmetric
revolves use twice Fusion's per-side angle. Rectangular patterns keep Fusion's
distance type, spacing, or total extent ([details](docs/fusion-patterns.md)), and accept homogeneous
named features or bodies. Patterns along straight edges and around round edges run the way
Fusion's own instances do, and a symmetric direction becomes two patterns. When the direction or
axis can't be read, the instances must prove it. Circular patterns are proven by the faces of their copies. This
covers symmetric patterns. It covers suppressed copies too. The same holds for patterns that are rectangular
or on a path. A rectangular pattern can be symmetric in both directions. Patterns on a path follow lines, arcs,
circles, ellipses, and splines by their true length ([how](docs/fusion-patterns.md)). Instances whose positions
can't be matched are refused by name. A pattern of faces repeats the features that made exactly
those faces, and is refused when no features did; occurrences and mixed seed kinds retain named
refusals. Fusion G2 continuity does not specify SolidCraft's equivalent-setback
quintic blend shape, so G2 fillets retain a named refusal rather than a shape
approximation.

A mirror takes bodies, features, both, or all the faces of earlier features. A mirror of bodies
and features together is written as two mirrors: first the bodies, then the features, so the copies
don't also get the mirrored features. When the plane cuts through a selected body's bounds,
or the copies are joined to their originals (`isCombine`), the finished bodies have to show
the order ([how](docs/fusion-patterns.md#mirrors)). It is refused by name when they don't,
when that setting can't be read, when body names repeat, when a selected feature creates
bodies, or when it is in a linked design. A later step that selects the mirror itself is
refused by name too. So is one that names a body it made, when where that body stands
doesn't tell its name. Mirrors that mix occurrences with bodies or features are refused.

Every kind of hem is refused by name: it isn't proven yet how Fusion's size and bend position map
onto SolidCraft's hem. See [the hem notes](docs/fusion-hem.md).

A split by a sketch arc cuts along the arc as it is drawn. When Fusion extends the arc, the
cut goes on from both ends along straight tangent lines. SolidCraft gets a surface from the
arc, or from the arc with those lines, splits the body with it, and removes the surface. It is
exported when the body falls into two pieces, and every face that the cut made is on the arc
or on one of the lines. Anything else is refused by name.

A split face is exported when one plane, flat face, or straight sketch line cuts right across
flat or cylindrical faces, or when all the curves of one sketch cut flat, cylindrical, or spherical
faces along the sketch's normal. Faces of several bodies take one step for each body. Other splitting
tools are refused by name, with the tool's Fusion type.

Loft ends that are tangent or have a direction are exported only when the finished loft proves them
([docs/fusion-loft-ends.md](docs/fusion-loft-ends.md)). Smooth ends are not.
Missing condition state and other conditions produce a named refusal identifying
whether the start, end, or an interior section needs evaluation. SolidCraft's end
continuity uses the normal extrusion of the section as its reference; a Fusion
continuity value alone cannot establish that reference or its direction and weight.

## Revolve extents

Angle extents map to `solid.revolve` angles in degrees. Symmetric angle extents
use the combined angle and symmetric direction; two-sided angles retain both
angles. Full extents use a full turn. Fusion's `OneSideToExtentDefinition`
to-object face or plane termination without an evaluated target point retains a
named refusal: the exporter's
SolidCraft point-target mapping does not represent surface termination exactly.
An inactive angle is never substituted for that extent.

### Curvature-continuous fillets

Fusion curvature-continuous (G2) fillets retain a named refusal. SolidCraft 0.61
supports a curvature section on straight edges between planar faces, using an
equivalent circular setback as its radius. An exact mapping of Fusion's section
and radius to that construction has not been established. The exporter does not
substitute a circular fillet or a G2 corner patch for that section.

Planar assembly joints retain their supported endpoint frames and limit channels.
Root-component endpoints refuse with a named root-local frame limitation.
Suppressed joints are skipped with an Info note, including as-built joints.

Base flange profiles retain exact sketch loop selections when Fusion cannot evaluate
an optional centroid or curve evaluator before the feature. Rule values are read
with the timeline immediately after the flange. No feature bodies are required.

## Build and test

```
cargo fmt --all -- --check
cargo clippy --workspace --all-targets -- -D warnings
cargo test --workspace
python -m pytest tests/py
```

Set `SOLIDCRAFT_CLI` to a `solidcraft-cli` binary to also check that each emitted script builds
to the model's mass properties.

## License

Apache-2.0. See `LICENSE`.

Part exports respect the current [Fusion timeline marker](docs/fusion-timeline-marker.md).
A refused timeline roll is retried once. If it still fails, geometry-dependent
features are refused with a named reason; sketches and construction planes can
still be read with an Info note. Export stops if the marker cannot be restored. The message gives its original
and current positions. Joint poses and component
placements are restored even when export fails or is cancelled.
The report names later features and counts the excluded entries.
Fusion may still show a save prompt after export because evaluating features rolls
the timeline. The linked page says why the add-in can't clear that mark, and
when closing without saving is safe.

Hidden assembly placements are hidden as parts in the SolidCraft browser after
all geometry and joints have been built. The add-in checks whether SolidCraft's
`browser.visibility` accepts `paths`, then resolves the occurrence IDs from the
build results and applies visibility in a second pass. Nested assemblies are
flattened into root placements; a hidden parent hides each exported descendant
once. Bodies hidden inside shown parts retain their body visibility. Older
SolidCraft targets keep the body-level fallback. Running the emitted script
alone uses that fallback; the add-in performs the occurrence visibility pass.

Complete creation-time primitive faces export rotated and boolean boxes and cylinders as sketch extrusions, and spheres and ring tori as full revolves. Incomplete or inconsistent operand faces are refused. The existing axis-aligned new-body box fallback and coil reader remain available. Fusion's box step doesn't give its operation. When it is missing on a primitive step, we compare the volume, center of mass, and corners of the part's bodies just before and just after the step, and export the step only if exactly one of new, join, cut, and intersect fits.
