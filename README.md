# dutchman-export-fusion

Exports a Fusion design's timeline to a SolidCraft command script, from inside Fusion.
It is a Dutchman `cad-exporter` module.

Fusion keeps the history of a design: sketches, extrudes, fillets, and holes, in order.
This add-in reads that history, writes it as a small neutral JSON model, and the module
program turns the model into a SolidCraft script (`{"commands":[...]}`). The result is a
parametric rebuild in SolidCraft, not a mesh.

## Sweep paths

Full-length sweep paths can chain curves from multiple exported sketches. Missing
path sketches are captured before the sweep. Model edges with exact line, circular
arc, or supported planar clamped spline geometry are captured as auxiliary sketch
curves; these snapshots do not modify the source body. Spatial spline edges,
periodic splines, helices, and other unsupported geometry retain named refusals.
Curves on independent planes can form an exact nonplanar chain. 3D sketches are
refused before their coordinates can be flattened. SolidCraft 0.61's `solid.sweep`
schema accepts sketch-curve references or picks on existing body edges; it has no
direct spatial spline or helix input. Base wire snapshots do not create a body
whose edges could be picked.

SolidCraft 0.61 supports perpendicular and parallel orientation and twist through
±1440 degrees. The exporter preserves these options. Fusion taper angles are
refused because SolidCraft's linear end scale is a different operation. Guide
rails, guide surfaces, partial paths, two-sided paths, and other orientations
retain named refusals. Synthetic command scripts validate the supported path forms;
real Fusion fixture reruns are still needed to confirm the affected designs.

## Sheet metal

Fusion sheet metal exports through SolidCraft 0.61's `sheet.flange` and `sheet.hem`:

- A **base flange** becomes a SolidCraft base flange, with the thickness, bend radius, and
  K-factor of the active sheet metal rule and the side (side one or side two) of the profile.
- An **edge flange** on one or more full edges becomes an edge flange with its height, the
  height datum (inner faces, outer faces, tangent to bend), angle, bend radius (the rule's, or
  the feature's override), flip, and the bend position Inside, Start Edge, or Outside.
- A **two-offsets width** becomes the edge flange's start and end setbacks, measured from the
  bend Fusion built. Unequal offsets need the edge to be on the outline of a base flange. See
  [the two-offsets mapping](docs/fusion-two-offsets-flange.md).
- A **contour flange** that stands alone, on an open path of sketch lines with a distance width,
  becomes a SolidCraft contour flange. An edge-attached one is refused.
- A **single hem** on full straight edges becomes a SolidCraft hem with its length, gap, and
  flip ([the hem derivation](docs/fusion-hem.md)).

These stop with a named reason instead of an approximate shape: a centered base flange, the
bend positions other than Inside, Start Edge, and Outside
([why](docs/fusion-bend-positions.md)), a height up to an object, symmetric/two-sided
widths (not supported yet), a corner relief other than the rule's trim-to-bend at placement No,
or its square or round relief at Intersection
where flange edges meet (other sizes and placements, tear, and weld reliefs are not supported
yet; [why](docs/fusion-corner-reliefs.md)),
corner overrides, a bend relief other than Tear where the sheet
runs on past the bend (other than a two-offsets width's Straight relief from the base rule),
closed, open, rolled, teardrop, double, and partial hems, and bends, unfold, refold, flat
pattern, and rule edits.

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

Without Dutchman, download the zip for your system from GitHub Releases and unzip it. Start Fusion once
before the first install, so that its AddIns folder exists. Close Fusion before replacing
an earlier add-in. Double-click **Install.command** on Mac or **Install.bat** on Windows
in the unzipped folder. The window shows the result and stays open until you press Return
or a key. An earlier add-in is replaced automatically. If macOS says "Install.command" Not Opened, open **System Settings > Privacy & Security**, choose **Open Anyway** for Install.command, then double-click it again. The first time, macOS may ask whether Terminal may access files in your Downloads folder: choose **Allow**. If the window says macOS did not let Terminal read the folder, move the unzipped folder into your home folder and double-click Install.command there, or turn on **Downloads Folder** for Terminal in **System Settings > Privacy & Security > Files & Folders**. If Windows shows **Open File - Security Warning** for Install.bat ("The publisher could not be verified"), choose **Run**.

For the terminal fallback, run these commands from the unzipped folder:

- **Windows** (PowerShell): `.\bin\dutchman-export-fusion.exe install-addin`
- **Mac** (Terminal): `bash Install.command`

On Mac, the installer runs a copy of the program from a temporary folder, so it never changes
the unzipped download folder: macOS may not let Terminal write in Downloads. The program isn't
signed by Apple, and macOS stops the downloaded copy otherwise. Check the zip against
`SHA256SUMS` first.

This puts the add-in and its program in Fusion's AddIns folder, replacing an older version:

- Windows: `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns`
- macOS: `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns`

Use `--app-dir DIR` to choose another AddIns folder. With `--json` the command prints
`{"installed":true,"path":...}` or `{"installed":false,"reason":...}`. To uninstall, stop the
add-in in Fusion first. Then delete its `DutchmanExport` folder.

The macOS archive targets Apple silicon; the Linux and Windows archives target x86-64.
Fusion itself runs on Windows and macOS; the Linux program is for batch emission and
validation. For batch conversion outside Fusion, run
`dutchman-export-fusion emit design.model.json -o design.solidcraft.json`.
Use `dutchman-export-fusion emit --help` and `validate --help` for options.

`dutchman-export-fusion complete design.model.json -o design.solidcraft.json` emits, validates,
and switches the parts that come out wrong to their stored shapes, then lists what each part came to.
One build names every wrong part. It exits with 1 when bodies still differ, and with 3 when nothing
could be compared. `emit --solidcraft-cli` compares the same way; without it, `emit` says that the
steps weren't checked.

In Dutchman: **Settings > Modules**, add the Fusion exporter, then use its install action.

## Run it in Fusion

1. In Fusion open **Utilities > Add-Ins** (Scripts and Add-Ins), select **DutchmanExport** and press **Run**.
   Tick **Run on Startup** to keep it loaded.
2. Open a design and choose **Utilities > Add-Ins > Export to SolidCraft...**.
3. Choose a name for the `.sc` design. Beside it the add-in writes `<design>.model.json`,
   then runs `dutchman-export-fusion emit` to write `<design>.solidcraft.json`.
4. If SolidCraft is installed, the add-in runs `complete` instead of `emit`. That builds the
   script in SolidCraft and compares each part's bodies with the numbers Fusion reported: their
   count, volume, area, center of mass (relative tolerance 1e-4), and box. A part that differs comes
   over as its finished shape, and the report names it and what differs. The add-in then saves
   `<design>.sc` beside the script: open that file in SolidCraft. No existing file is ever replaced;
   the new files get the next free name, such as `<design> (2).sc`. Without SolidCraft, the report
   says that the steps weren't checked.

The add-in runs the program that `install-addin` put beside it. `DUTCHMAN_EXPORT_FUSION` (a
full path) chooses another one; without either, it looks on `PATH`.
It uses the newest SolidCraft it finds on `PATH` or where the SolidCraft installer puts it, and says
which version it used. It needs SolidCraft 0.61 or newer. Set `SOLIDCRAFT_CLI` to the full path of a
`solidcraft-cli` to choose one yourself. Without SolidCraft, build the script later with
`solidcraft-cli run design.solidcraft.json --save design.sc`.

## What is covered today

Mixed distance/to-entity extrudes export as two distance sides when the target is a parallel
plane. Slanted and analytic curved face limits export with signed offsets when an interior target pick is inside the profile sweep. Body limits use the nearest positive evaluated ray hit from the profile centroid, falling back to loop vertices. Bodies with no hit and mixed point-target sides retain explicit refusals.

Read from the timeline, in order:

- **Sketch**: plane, lines, arcs, circles, and free points. Constraints and dimensions are
  recorded in the model but not yet used when emitting.
- **Extrude**: profiles chosen by sketch loop, or flat model faces in one plane, read just before
  the feature uses them up; join, cut, new body, intersect; one side, symmetric,
  two sides, or through all. Centered thin walls preserve their total thickness and
  wall placement; unequal walls on two extents and unverified one-sided wall orientations
  retain named refusals. Both Fusion wall-location enum spellings are accepted.
  Distance-based two-sided extrudes preserve each side's taper,
  including an explicitly zero second taper. Independent tapers on two through-all sides
  are refused: SolidCraft 0.61 does not support taper on its `through_all2` side.
  Sketch text exports as its outline curves.
- **Revolve**: profile, a sketch line as the axis, angle.
- **Fillet**: constant radius, or a variable radius along one open edge, edges referenced by a point on
  each edge. Several constant sets stay one step. When a set has a variable radius, each set becomes a
  step of its own, in Fusion's order. That is refused by name when two sets share a vertex, because
  their corner depends on both being made together, and when a vertex or tangent chain can't be read.
  Setback corners with a variable radius or several sets, middle radii, and several chord-length sets
  are refused too.
- **Chamfer**: equal distance, two distances, and distance and angle, edges referenced by a point
  on each. Fusion puts the first distance on the first face of the edge (`edge.faces`) and its
  Flip moves it to the second; the export resolves that to the face SolidCraft treats as first
  (the one facing up most) and sets its flip to match. Edges that disagree, two faces that face up
  equally (a vertical edge), or a second distance or angle that is not positive (or not under 180
  degrees) are refused by name. So is a selection without edges, or one that holds something else;
  the reason names what it holds.
- **Hole**: simple, counterbore, and countersink. Placement uses single or multiple sketch points, a point, an edge, or the center of a circular edge. Extents support a depth, through all, or a perpendicular planar target. Sketch point positions use world coordinates; drill tips and stated counterbore or countersink dimensions are retained. Unsupported placements and hole types retain named refusals.
  Holes that reach a planar target at different depths become one step per depth (shallowest first). A pattern
  or mirror repeats every step; one is refused when a step it repeats has several holes. These are refused by name:
  an offset from the target, a target that isn't a plane square to the hole, and a hole that doesn't start before
  its target. A blind counterbore keeps its drill tip at the end of the narrow hole. A through counterbore leaves
  the drill tip out, because it has no bottom.
- **Copied body**: a body pasted in place, from the same component or, as a stored body, from another one.
  Later chamfers, holes, shells, offset faces, cosmetic threads, and deleted faces are refused by name while
  a point can't tell the copy from its source, and so are cut and pasted bodies
  ([details](docs/fusion-copied-bodies.md)).
- **Parameters**: user and model parameters with expression, value, and unit.
- **Bodies**: volume, area, and center of mass from Fusion's physical properties, used to check the rebuild.

Anything else becomes `{"kind":"unsupported","fusion_type":...}` in the model plus a warning, and
is left out of the script. Suppressed features are left out too. In a Fusion part, the steps after the
last such feature stay editable: the part starts from its bodies as they are just after it
([details](docs/fusion-timeline-marker.md#a-step-that-cant-be-exported)).

Rigid groups, motion links, canvases, and decals make no shape, so they don't cost a component its
features. They aren't carried over, and a warning names each one.

This is a first version. It has been exercised against hand-written models and recorded
inputs, and it still needs more runs on real Fusion designs. Expect gaps and please report them.

Cosmetic threads of every standard export as a resize of the cylinder (a shaft
or a hole) by the amount Fusion resized it. Modeled threads receive a named refusal for both
full-length and partial extents until their geometry matches Fusion.

Coordinates are written as Fusion reports them, in millimeters. Sketch planes are passed to
SolidCraft as explicit planes unless they are origin planes.

## Linked components

Linked components from other designs export with their own features. Nested
linked components and repeated placements are supported. When a linked part's steps can't be
read from inside the assembly, the part keeps its finished shape. The add-in offers to open the
linked designs and read the steps there. This is off unless you choose it, because Fusion may
recompute designs in memory. Close them without saving afterwards.
See [assemblies](docs/fusion-assemblies.md).

## Assembly construction geometry

Assembly timelines preserve construction planes, including planes with no component
owner (exported in the root component). Construction axes and points have no model
schema item, so they are skipped with an Info note. Joint frames still use Fusion's
evaluated geometry, including frames referencing construction planes.
Grounding is read only for top-level occurrences; nested occurrences export as
not grounded. Supported joint types are unchanged. Joints inside a component are
exported once for each placement of it, at the position it has there; one whose position
doesn't fit where its parts stand is skipped. A rigid joint whose two axes aren't parallel
is exported when both origins are at one point and it has no offset or angle; any other
joint with such axes is skipped. A one-sided limit or a rest value is left out with
a warning, and the joint is exported. As-built revolute, slider, and cylindrical joints
that stand away from zero get limits counted from there. A slider along a custom
direction is exported only for the top design, and only when that direction is certain.
Ball joints away from rest are skipped. See [assemblies](docs/fusion-assemblies.md).

## Sidecars and sketch profiles

Base STEP sidecars are written beside emitted scripts. Run these scripts with
`solidcraft-cli run script.json --script-relative`. Only an explicitly named
single MANIFOLD_SOLID_BREP matching the Fusion body name is accepted; other
payloads produce a named refusal.

Sketch profiles preserve resolved lines, circular arcs, and circles. Three-point
arcs plus offset or projected versions retain their resolved geometry. Evaluated fitted splines,
control-point splines, fixed splines, ellipses, elliptical arcs, and conics export through exact
clamped NURBS where SolidCraft 0.61 supports them. Periodic curves, knot vectors that aren't
clamped, unequal weights above degree 2, a fixed spline that is only part of its NURBS curve,
and construction splines receive named profile refusals that say what is missing.
See [mapping validation](docs/fusion-bundle-6.md) for contracts, recipe counts, and validation limits.

An extrude of sketch text exports the outlines Fusion made for its letters, with their holes, in a
sketch of their own. The shape doesn't depend on the fonts of the computer that opens it, but the
text can't be edited as text; the sketch's name keeps the words, and the export report says so.
Several texts, and texts beside a sketch profile, work in one extrude. These are refused by name:
outlines that touch, cross, or aren't closed, a text that lies on the material of another text or
profile of the same extrude, a thin extrude of a text, and text in any feature other than an extrude.

## Fusion threads

A cosmetic thread resizes its cylinder. We measure the radius just before and just after the
step and export the difference as `solid.offset_face`. That works for every standard and class. The thread's annotation data isn't carried over. Modeled threads are refused for
both full-length and partial extents, because their shape differs from Fusion.
The live probe confirms the high/low end and offset mapping
([measurements and limits](docs/fusion-partial-thread.md)).

Fusion extent and blend limits (SolidCraft 0.61): one-sided to-object revolves
accept evaluated face or vertex points, without a surface offset. Symmetric
revolves use twice Fusion's per-side angle. Rectangular patterns keep Fusion's
distance type, spacing, or total extent ([details](docs/fusion-patterns.md)), and accept homogeneous
named features or bodies. Patterns along straight edges and around round edges run the way
Fusion's own instances do, and a symmetric direction becomes two patterns. When the direction or
axis can't be read, the instances must prove it. Circular patterns are proven by the faces of their copies. This
covers symmetric patterns. It covers suppressed copies too. Symmetric grids, suppressed elements of rectangular
patterns, and instances whose positions can't be matched are refused by name. A pattern of faces repeats the features that made exactly
those faces, and is refused when no features did; occurrences and mixed seed kinds retain named
refusals. Fusion G2 continuity does not specify SolidCraft's equivalent-setback
quintic blend shape, so G2 fillets retain a named refusal rather than a shape
approximation.

A mirror takes bodies, features, or both. One of both is written as two mirrors: first
the bodies, then the features, so the copies don't also get the mirrored features. It is
refused by name when it also joins the mirrored bodies to their originals (`isCombine`),
when that setting can't be read, when it doesn't make exactly one new body for each
selected body, when body names repeat, when a selected feature creates bodies, when the
plane cuts through a selected body's bounds, or when it is in a linked design. A later
step that selects the mirror itself is refused by name too. So is one that names a body it
made, when where that body stands doesn't tell its name.
Mirrors of faces are refused, and so are mirrors that mix occurrences with bodies or
features.

Single hems on full straight edges export to `sheet.hem`. Closed, open, rolled, teardrop,
double, and partial hems retain named refusals. See [the hem derivation](docs/fusion-hem.md).

A split by a sketch arc cuts along the arc's whole cylinder, as Fusion does. SolidCraft
gets a surface from the arc, splits the body with that face, and removes the surface. It
is exported when the two pieces prove that cut: one stands wholly inside the cylinder, and
one wholly outside. Pieces with faces other than flat faces and round faces along the
cylinder are refused by name. The script needs SolidCraft 0.62 or newer: 0.61 ignores
which piece keeps the body's name.

Split-face features currently stop with a named refusal identifying the splitting
tool's Fusion type. Exact tool projection, extension, and target-face selection
are not supported yet; the exporter does not approximate the split.

Loft end conditions export exactly only when every section reports free continuity.
Missing condition state and non-free conditions produce a named refusal identifying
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
See docs/fusion-bundle-6.md for the API assumptions that still need a live Fusion check.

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
