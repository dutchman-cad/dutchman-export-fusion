# Loft, rib and web slice

## Coverage

- Shared loft: done for ordered sketch-profile sections, rails, centerline,
  connectors, rail fit, end leave and continuity parameters. References to
  sketches resolve from timeline ids. The CLI enforces incompatible option
  combinations. Face/point sections are not yet represented by this schema.
- Fusion loft: reader added for solid open, unguided G0 sketch-profile lofts.
  Closed/surface lofts, explicit connectors, rails/centerline, non-G0 or unknown
  end conditions, and new-component ownership refuse by name. Guide extraction
  and correspondence mapping remain incomplete; the CLI can state these options,
  so these are reader limitations, not SolidCraft limitations. Live API validation
  remains required, including section continuity and centerLineOrRails shape.
- Shared rib/web: done for open sketch curves, thickness, optional depth,
  in-plane/normal direction, flip, extension and symmetry. Each has a model,
  golden and Rust golden test.
- Fusion rib/web: readers added with explicit profile, thickness, symmetry,
  direction, flip and extension state requirements. Missing state and unmapped
  curves refuse by name. Actual Fusion API property availability and trimming
  semantics are unverified; synthetic tests are not proof of source agreement.
  No finite-depth Fusion mapping is claimed. Full source coverage remains
  incomplete pending live API validation and additional source-option mapping.
- This repository contains the Fusion Python add-in; no C# add-in exists here.
  Inventor reader and C# test changes are not supplied by this slice.

## Fixture expectations

Both the published score.json and Inventor round 12 results.json contain zero
first-failure entries naming LoftFeature, RibFeature or WebFeature (computed
from the supplied snapshots). No individual fixture id is claimed to flip.
Live Fusion and Inventor exports and mass/face comparison remain outstanding.
Private fixture data has not been copied into the repository.

## Shared changes

Mirror these files byte-for-byte into the Inventor repository:

- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/models/loft.json
- tests/models/rib.json
- tests/models/web.json
- tests/golden/loft.solidcraft.json
- tests/golden/rib.solidcraft.json
- tests/golden/web.solidcraft.json

All shared changes are additive.

## Validation

- cargo fmt --all and git diff --check passed. No Rust compilation here.
- All three new models passed JSON schema validation.
- Initial Python extraction run: 125 passed, 3 failed on missing feature names
  in new refusal messages. Those messages have been corrected.
- Final Python regression and golden checks submitted through buildq job
  1796958796.235775-1bd5ce20, queued (8 waiting at submission). Still to run.
  Script: .lane/check.sh; outputs: .lane/pytest-final.log and *-eval.log.
- Released SolidCraft CLI 0.60.2 evaluated each new golden successfully:
  loft 24000 mm3 / 6 faces; rib and web 12300 mm3 / 11 faces each.
- CI must compile Rust and compare emitted programs to goldens. Live Fusion
  API checks, Inventor integration and scorer agreement remain untested.
