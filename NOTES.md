# Notes

## Shared files changed (mirror to the other exporter)

- `crates/solidcraft-emit/src/lib.rs`: `sheet_flange` accepts `start_setback` and `end_setback`
  (both together, neither negative) and passes them to `sheet.flange`.
- `crates/solidcraft-emit/tests/golden.rs`: tests for the two parameters. No golden or model file changed.

## Fusion square corner relief lane

No additional shared emitter, model-schema, tests/golden, or tests/models
changes were required. The prior setback changes listed above still need
mirroring to Inventor. Square relief changes are confined to the Fusion
extractor, fake-object tests, the measurement script, and documentation.
Both CLI releases match the parameterized shared emitter golden; a fresh
Rust emitter replay remains pending because the buildq build exited 130.
## Round corner relief

No shared emitter, model-schema, tests/golden, or tests/models files changed
(the emitter already accepts `round`). Changes are confined to the Fusion
extractor, fake-object tests, the measurement script, and documentation.

## Pattern spacing and base body identity

- Correct the Fusion PatternDistanceType mapping in the extractor (Extent = 0, Spacing = 1), including straight path patterns.
- Read base flange body identity after the feature; refuse missing or ambiguous results by feature name.
- No shared emitter, schema, golden, or model files changed for this correction. The existing sheet face emitter already forwards `body_name`.
- Diagnostic script corrections evaluate successfully with SolidCraft 0.60.1; both mass-shift cases match recorded Fusion volume, area, and centre of mass.
- Python regression execution remains for GitHub CI: buildq refused the public-code job under its CI policy.

## Base rule miter gap

- `crates/solidcraft-emit/src/lib.rs`: `sheet_face` accepts an optional `gap_mm` (not negative) and sets
  it as `gap` on the base flange's sheet rule. SolidCraft closes corners with that rule's gap, so an
  exporter that maps flange corners needs it.
- `model-schema/model.schema.json`: `sheet_face.gap_mm`.
- `crates/solidcraft-emit/tests/golden.rs`: a test for `gap_mm`. No golden or model file changed.

## Straight relief body rule

Shared files requiring byte-identical mirroring into the Inventor exporter:

- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json

Added validated optional rectangular relief fields to sheet_face. Also mirror tests/models/sheet_face_straight.json and
tests/golden/sheet_face_straight.solidcraft.json. A golden-harness assertion checks the emitted base rule.
Measurement rerun awaits the freshly built shared emitter; no new CLI result is claimed.

## Partial-length threads

No shared emitter, model-schema, tests/golden, or tests/models files changed.
The existing shared offset_faces path supplies the cosmetic resize. All changes
are in the Fusion reader, Fusion tests, and documentation; the shared-file list
above remains untouched. No Inventor checkout was accessed.

The supplied live probe verifies the end mapping and the M20x2.5 6g midpoint.
Cosmetic external ISO metric diameters now use ISO 965-1 tolerance calculations
for grades 4/6/8 and positions e/f/g/h. No shared paths changed in this update.
Modeled partial geometry remains a named refusal.

## Build time of large assemblies

Shared files to mirror into the Inventor exporter:

- `crates/solidcraft-emit/src/step_file.rs` (new): puts the stored bodies of one part into one STEP file when
  the files differ only in their shapes and colors.
- `crates/solidcraft-emit/src/lib.rs`: `share_files` uses it after the bodies are painted, so that each body has a
  file of its own until then. It keeps one `component.move_bodies` for each source
  body, and the assembly loop no longer copies all commands and files for each placement.
- `crates/solidcraft-emit/tests/golden.rs`: a test for the shared file. No golden or model file changed.

SolidCraft 0.70.0 keeps the last 500 files it read. A design made of more files than that reads all of them
again in every build, so the number of files matters as much as their size.

## Many loose surface bodies

Shared files to mirror into the Inventor exporter:

- `crates/solidcraft-emit/src/step_file.rs`: puts surface bodies together too, when a step has more than 20 of
  them, with up to 500 in a file. `addin/extract/step_groups.py` has both numbers for Fusion's own files.
- `crates/solidcraft-emit/src/lib.rs`: a file of several surfaces is moved with one `component.move_features`.
  `component.move_bodies` adds a timeline step for each body, and SolidCraft keeps the list of all bodies for
  each step, so memory grows with the square of their number. `surface_files` gives the files to try first,
  and `own_file` on a stored body keeps it out of a shared file.
- `model-schema/model.schema.json`: `area_mm2`, `bounds_mm`, and `own_file` of a stored body.
- `crates/solidcraft-emit/tests/golden.rs`: tests for the shared files. No golden or model file changed.

Read in SolidCraft 0.72.0: the import makes one body of each `SHELL_BASED_SURFACE_MODEL` that a representation
lists, and names it as the file does. `component.move_features` needs the component to be placed once, and
adds no step. Not proven yet: how Fusion writes several surface bodies of one component. A file that isn't
as expected is refused with a note, and the surfaces are written one by one.

## Labels of cosmetic threads

Shared files changed:

- `crates/solidcraft-emit/src/lib.rs`: a cosmetic `thread` step whose parameters have `standard` is a
  label. Its size is written as SolidCraft names it, and a label that can't be written is left out with a
  note instead of costing the part its steps. A `thread` step without `standard` is written as before.
  The words of a thread are no longer taken for parameter names in an assembly.
- `model-schema/model.schema.json`: `thread.parameters.standard`.
- `crates/solidcraft-emit/tests/golden.rs`: a test for the label. No golden or model file changed.

## Ends of an extrude

Shared files to mirror into the Inventor exporter:

- `model-schema/model.schema.json`: a `to_entity` extent may have `distance2_mm`, the length of the second side.
- `crates/solidcraft-emit/src/lib.rs`: writes it as `distance2`, and allows `taper2_deg` with it.
- `crates/solidcraft-emit/tests/golden.rs`, `tests/models/extrude_to_slanted_face_and_distance.json`, and
  `tests/golden/extrude_to_slanted_face_and_distance.solidcraft.json`: a test with hand-derived numbers. The
  golden script was written by hand and hasn't been built yet.

SolidCraft 0.62.0 and 0.70.0 have the same rules here: the second side can't end on a slanted or curved face, a
second side through all or to an object takes no taper, and two sides that end on one side of the start take none.

## Variable radius along a chain

Shared files to mirror into the Inventor exporter:

- `model-schema/model.schema.json`: what `tangent_chain: true` means with a variable radius. No field changed.
- `crates/solidcraft-emit/tests/golden.rs`: a test for the chain. The emitter itself didn't change.

How SolidCraft 0.71.0 places the radii of `solid.fillet` with `type: variable`, read in its source and not measured:

- The positions 0 and 1 are the ends of the edge, or of the whole open chain with `tangent_chain`. A closed chain
  takes the picked edge alone (`crates/doc/src/eval.rs:1785`, `law_by_law`).
- Between two radii, the change is straight, or with `smooth` a cubic whose slopes come from the two neighbors
  (`crates/kernel-api/src/op_values.rs:437`, `RadiusSpline::through`).
- Along one edge, a position is a share of the length
  (`solidcore/crates/solidcore-kernel/src/blend/fillet_law/arc_length.rs:476`, `along_arc_length`), but not when the
  radius changes sharply inside the edge. It's then a share of the curve's parameter, which isn't the length on an arc.
  Versions before 0.69.0 don't have this file and always use the parameter, so the exporter notes that an arc needs 0.69.
- In a chain, an edge gets a share by its curve's parameter interval, scaled so that the speeds agree where two edges
  meet (`solidcore/crates/solidcore-kernel/src/blend/fillet_law/radii.rs:102`, `chain_of_radii`). The comment at
  `crates/kernel-solidcore/src/blend_variable.rs:77` says that it's a share of the length. That's true for lines only.
  An arc of 90 degrees with a radius of 10 mm is 15.708 mm long, but counts as 14.142 mm when it's one piece.
- An arc that the seam of a round face cuts in two is such a chain as well.

So an arc in a chain can only be exported once SolidCraft shares a chain by length. Then `_why_loose` in
`addin/extract/features.py` can let it pass for that version.

## Parts built alone

Shared files to mirror into the Inventor exporter:

- `crates/solidcraft-emit/src/lib.rs`: `emit_alone` writes one part of an assembly with the names and numbers
  it has in the whole design. `emit` and `emit_with` write what they wrote before.
- `crates/solidcraft-emit/tests/golden.rs`: a test for it. No golden or model file changed.

A build of a part alone sets `SOLIDCRAFT_IMPORT_CACHE_DIR` to a new folder. The runs that read stored shapes
ahead and the build of the whole design don't: they work together only through the folder they share.

## What Fusion answers about Offset and circle paths

Read with `scripts/step-facts.py`:

- An `OffsetFeature` gives its picked faces as `entities`, only while the timeline is just before it. With Chain
  Selection on, they are all the tangent faces. A positive distance leads out of the solid.
- Its `bodies` list the body of the picked faces too, beside the new surface. Its `faces` are only the new ones.
- A Pattern on Path along a whole circle, with a start that isn't 0: the path began at the lowest point of the
  circle, 0.75 of the way around from its x axis, and copies before the beginning went on along the tangent there.
  `startPoint` still counts from the x axis, so a start of 0.3 reads as 0.05. The seed was nearest to that lowest
  point in every case, so it isn't known which of the two decides. The exporter takes such copies from where they
  are in Fusion.

## Thin walls on one side

Shared files to mirror into the Inventor exporter:

- `model-schema/model.schema.json`: `thin.side` of an extrude may be `inside` or `outside`, and an extrude with `thin`
  may have `curves` in place of `profiles`.
- `crates/solidcraft-emit/src/lib.rs`: writes both, with tests beside `emit_extrude`. No golden or model file changed.

Read in the source of SolidCraft 0.62.0 and 0.72.0, `crates/sketch/src/thin.rs`, and not measured:

- `inside` is to the left of a chain of curves. A closed chain runs counterclockwise, also around a hole, so the
  inside of a hole is the hole. An open chain runs so that it bends to the left, and a straight one as its first
  listed curve was drawn.
- One extrude has one side for all its chains. The ends of an open wall are square. A corner is a sharp tip up to
  4 wall thicknesses from the sketch's corner, and is cut off beyond that.

Assumed about Fusion until the `thin-` cases of `scripts/step-facts.py` have run:

- `sideFaces` lists the faces on both sides of the wall, and maybe those at the ends of an open one.
- An open profile reads as `PathEntity` pieces, whatever `isSolid` says.
- A corner is a sharp tip. A round one is refused, because its face fits no wall of SolidCraft's.
