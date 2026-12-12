# dutchman-export-fusion

Exports a Fusion design's timeline to a SolidCraft command script, from inside Fusion.
It is a Dutchman `cad-exporter` module.

Fusion keeps the history of a design: sketches, extrudes, fillets, and holes, in order.
This add-in reads that history, writes it as a small neutral JSON model, and the module
program turns the model into a SolidCraft script (`{"commands":[...]}`). The result is a
parametric rebuild in SolidCraft, not a mesh.

## Drawings

The add-in accepts an active Fusion Drawing and reads its sheets in order.
Paper dimensions and view positions convert from centimetres to millimetres;
paper width and height preserve orientation. Base views retain orientation and
scale and reference the extracted design as `current`. The referenced document
must expose a readable Fusion design. Missing references and multiple source
designs receive named refusals; Fusion file names are never used as SolidCraft paths.
Projected views, section views, and dimensions receive the emitter's named
refusals because their replay requires generated view IDs. Custom orientations
and invalid geometry also stop drawing emission. Live Fusion drawing validation
is still required; fake-object tests cover the extraction contract.
See [the drawing contract and CLI inventory](docs/drawings.md).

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

Fusion sheet metal exports through SolidCraft 0.61's `sheet.flange`:

- A **base flange** becomes a SolidCraft base flange, with the thickness, bend radius, and
  K-factor of the active sheet metal rule and the side (side one or side two) of the profile.
- An **edge flange** on one or more full edges becomes an edge flange with its height, the
  height datum (inner faces, outer faces, tangent to bend), angle, bend radius (the rule's, or
  the feature's override), flip, and the bend position Inside or Start Edge.

These stop with a named reason instead of an approximate shape: a centered base flange, the
bend positions Outside, Tangent to Side, and Legacy, a height up to an object, partial widths
(symmetric, two-sided, two offsets), flanges on edges that meet at a corner (Fusion's corner
automatic miter gap and rule corner relief shape and size have no verified exact mapping),
corner overrides, a bend relief other than Tear where the sheet
runs on past the bend, and the contour flange, hems, bends, unfold, refold, flat pattern, and
rule edits.

## Parts

| Path | What it is |
|---|---|
| `addin/` | The Fusion add-in (Python). Adds **Export to SolidCraft...** to the Utilities tab. |
| `addin/extract/` | Reads the design into the model. Plain functions, tested without Fusion. |
| `model-schema/model.schema.json` | The neutral model (`dutchman-export.model/1`). CAD-neutral, shared with other exporters. |
| `crates/solidcraft-emit` | Library: model JSON to SolidCraft command script. |
| `crates/dutchman-export-fusion` | The module program (`info`, `install-addin`, `open-docs`, `emit`, `validate`). |
| `tests/models`, `tests/golden` | Hand-written models and the scripts they must emit. |

## Install

Download the zip for your OS from GitHub Releases and unzip it. The archive includes
`bin/dutchman-export-fusion` (`.exe` on Windows), `DutchmanExport/`, and this install
readme. Put the program on `PATH`, or set `DUTCHMAN_EXPORT_FUSION` to its full path
before starting Fusion. The macOS archive targets Apple silicon; the Linux and Windows
archives target x86-64. Fusion itself runs on Windows and macOS; the Linux program is
for batch emission and validation.

Copy the whole `DutchmanExport` folder into the AddIns folder listed below, or use
the program's `install-addin` command. Enable it using the steps under **Run it in Fusion**.
For batch conversion outside Fusion, run
`dutchman-export-fusion emit design.model.json -o design.solidcraft.json`.
Use `dutchman-export-fusion emit --help` and `validate --help` for options.

In Dutchman: **Settings > Modules**, add the Fusion exporter, then use its install action.

Or from a shell:

```
dutchman-export-fusion install-addin
```

This copies the add-in into Fusion's AddIns folder:

- Windows: `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns`
- macOS: `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns`

Use `--app-dir DIR` to choose another AddIns folder. The command prints
`{"installed":true,"path":...}` or `{"installed":false,"reason":...}` with `--json`.

## Run it in Fusion

1. In Fusion open **Utilities > Add-Ins** (Scripts and Add-Ins), select **DutchmanExport** and press **Run**.
   Tick **Run on Startup** to keep it loaded.
2. Open a design and choose **Utilities > Export to SolidCraft...**.
3. Pick where to save. Next to the chosen file the add-in writes `<design>.model.json`,
   then runs `dutchman-export-fusion emit` to write `<design>.solidcraft.json`.
4. If `solidcraft-cli` is found (`SOLIDCRAFT_CLI` or `PATH`), the add-in also runs `validate`,
   which builds the script in SolidCraft and compares each body's volume, area, and center of
   mass with the numbers Fusion reported (relative tolerance 1e-4).

The add-in finds the program through `DUTCHMAN_EXPORT_FUSION` (a full path) or `PATH`.
Open the script in SolidCraft, or build it with `solidcraft-cli run script.json --save part.sc`.

## What is covered today

Read from the timeline, in order:

- **Sketch**: plane, lines, arcs, circles, and free points. Constraints and dimensions are
  recorded in the model but not yet used when emitting.
- **Extrude**: profiles chosen by sketch loop; join, cut, new body, intersect; one side, symmetric,
  two sides, or through all. Centered thin walls preserve their total thickness and
  wall placement; unequal walls on two extents and unverified one-sided wall orientations
  retain named refusals. Both Fusion wall-location enum spellings are accepted.
  Distance-based two-sided extrudes preserve each side's taper,
  including an explicitly zero second taper. Independent tapers on two through-all sides
  are refused: SolidCraft 0.61 does not support taper on its `through_all2` side.
- **Revolve**: profile, a sketch line as the axis, angle.
- **Fillet**: constant radius, edges referenced by a point on each edge.
- **Chamfer**: equal distance, two distances, and distance and angle, edges referenced by a point
  on each. Fusion puts the first distance on the first face of the edge (`edge.faces`) and its
  Flip moves it to the second; the export resolves that to the face SolidCraft treats as first
  (the one facing up most) and sets its flip to match. Edges that disagree, two faces that face up
  equally (a vertical edge), or a second distance or angle that is not positive (or not under 180
  degrees) are refused by name.
- **Hole**: simple, counterbore, and countersink. Placement uses single or multiple sketch points. Extents support a depth, through all, or a perpendicular planar target. Sketch point positions use world coordinates; drill tips and stated counterbore or countersink dimensions are retained. Unsupported placements and hole types retain named refusals.
- **Chamfer**: equal distance, two distances, and distance and angle, edges referenced by a point
  on each. Fusion puts the first distance on the first face of the edge (`edge.faces`) and its
  Flip moves it to the second; the export resolves that to the face SolidCraft treats as first
  (the one facing up most) and sets its flip to match. Edges that disagree, two faces that face up
  equally (a vertical edge), or a second distance or angle that is not positive (or not under 180
  degrees) are refused by name.
- **Hole**: simple, counterbore, and countersink, from sketch points, to a depth or through all.
- **Parameters**: user and model parameters with expression, value, and unit.
- **Bodies**: volume, area, and center of mass from Fusion's physical properties, used to check the rebuild.

Anything else becomes `{"kind":"unsupported","fusion_type":...}` in the model plus a warning, and
is left out of the script. Suppressed features are left out too.

This is a first version. It has been exercised against hand-written models and recorded
inputs, and it still needs more runs on real Fusion designs. Expect gaps and please report them.

Full-length ISO metric and ANSI Unified thread features preserve their designation,
tolerance class, handedness, and modeled or cosmetic setting in `solid.thread`. Inch
designations stay in inches. A missing cylindrical face selection or an unavailable
partial-length start end produces a named refusal. Fusion API face selection still
needs verification in a live Fusion session.

Coordinates are written as Fusion reports them, in millimeters. Sketch planes are passed to
SolidCraft as explicit planes unless they are origin planes.

## Assembly construction geometry

Assembly timelines preserve construction planes, including planes with no component
owner (exported in the root component). Construction axes and points have no model
schema item, so they are skipped with an Info note. Joint frames still use Fusion's
evaluated geometry, including frames referencing construction planes.
Grounding is read only for top-level occurrences; nested occurrences export as
not grounded. Supported joint types are unchanged.

## Sidecars and sketch profiles

Base STEP sidecars are written beside emitted scripts. Run these scripts with
`solidcraft-cli run script.json --script-relative`. Only an explicitly named
single MANIFOLD_SOLID_BREP matching the Fusion body name is accepted; other
payloads produce a named refusal.

Sketch profiles preserve resolved lines, circular arcs, and circles. Three-point
arcs plus offset or projected versions retain their resolved geometry. Evaluated fitted splines,
control-point splines, ellipses, elliptical arcs, and conics export through exact
clamped NURBS where SolidCraft 0.61 supports them. Periodic curves, unsupported
rational degrees, construction splines, and text receive named profile refusals.
See [mapping validation](docs/fusion-bundle-6.md) for contracts, recipe counts, and validation limits.

## Fusion threads

Full-length ThreadFeature exports use Fusion's input cylindrical faces (body names
and face points in mm). ISO Metric profile and ANSI Unified Screw Threads retain
the designation, tolerance class, handedness, and cosmetic or modeled mode.
SolidCraft 0.61 reads size and pitch from the designation; no automatic size is
substituted. Older snapshots using `threadedFaces` remain supported.

Partial-length threads retain a named refusal: length and offset alone do not
establish which end Fusion started from. Other catalogue standards and
non-cylindrical selections also retain named refusals. Real Fusion replay and
body comparisons remain necessary to validate each exported design.
Fusion extent and blend limits (SolidCraft 0.61): one-sided to-object revolves
accept evaluated face or vertex points, without a surface offset. Symmetric
revolves use twice Fusion's per-side angle. Rectangular patterns accept homogeneous
named features or bodies; faces, occurrences, and mixed seed kinds retain named
refusals. Fusion G2 continuity does not specify SolidCraft's equivalent-setback
quintic blend shape, so G2 fillets retain a named refusal rather than a shape
approximation.

Single, closed, and open hems retain a named refusal until Fusion's length
measurement datum is verified. Rolled, teardrop, and double hems retain named
type refusals. See [the hem derivation](docs/fusion-hem.md).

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
