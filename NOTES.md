# Coil, thread, emboss and draft slice

## Coverage

- Shared neutral emission: done for built-in coil (`coil_native`, retaining the
  old sketch coil), modeled and cosmetic thread, emboss and neutral-plane draft.
  Each has a model, golden and Rust golden entry. Parameters use mm/degrees and
  the released 0.60.2 command contract; emboss resolves the neutral sketch id.
- Fusion thread: ISO Metric profile, cylindrical faces, explicit designation,
  class, hand and modeled flag implemented. Non-ISO standards refuse by name
  until catalogue equivalence is verified. Partial lengths refuse because a
  reliable start-end selection has not been established. No cosmetic is dropped.
- Fusion draft: evaluated neutral plane, vector pull direction, angle and face
  picks implemented. Parting-line draft refuses by name.
- Fusion coil: BLOCKED on verified native inputs/placement. Reader diagnoses
  missing taperAngle and refuses nonzero taper (solid.coil cannot state it).
  Even zero taper currently refuses because the native section/axis inputs
  have not been established. This is incomplete extraction, not a CLI limitation.
- Fusion emboss: BLOCKED on verified placement transform. Reader resolves
  profiles and checks faces; curved/multiple faces and tangent chains currently
  refuse. Planar placement also refuses pending its exact source transform.
  Shared emitter is implemented; the Fusion reader remains incomplete.

## Fixture flips

No live Fusion/Inventor exports or scorer comparisons were run. No fixture id
is claimed to flip. The sibling feature lane found zero first failures naming
these constructs in the published snapshot; downstream failures can still exist.

## Shared changes

Mirror these files byte-for-byte to Inventor:
- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/models/coil_native.json
- tests/models/thread_cosmetic.json
- tests/models/thread_modeled.json
- tests/models/emboss.json
- tests/models/draft.json
- tests/golden/coil_native.solidcraft.json
- tests/golden/thread_cosmetic.solidcraft.json
- tests/golden/thread_modeled.solidcraft.json
- tests/golden/emboss.solidcraft.json
- tests/golden/draft.solidcraft.json

## Checks

All five new goldens evaluated successfully with released SolidCraft 0.60.2.
Modeled thread initially required an explicit start end; its fixture now has
`from` and reevaluation passed. These checks validate commands, not source parity.
Python syntax and model JSON parsing passed. cargo fmt applied; no Rust build
or tests run (CI required). Python extraction checks submitted through buildq,
job 1796958785.816218-5c62695c, queued behind seven jobs; still to run.
Live source mass/face scoring, Inventor mirroring and Rust golden comparisons
remain required. This Fusion repository contains no C# add-in/test project.
