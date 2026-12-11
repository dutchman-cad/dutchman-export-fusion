# Sweep and revolve

## Done

- Sweep: earlier exported sketch paths (including mapped base-edge references), perpendicular and parallel orientations; twistAngle converted from radians to shared twist_deg and emitted as SolidCraft twist. Range is +/-1440 degrees. Both Fusion and Inventor neutral path forms accept twist.
- Revolve: angle, unequal two-sided angles, symmetric total angle, full turn, and existing to-object point mapping retained. FullExtentDefinition now overrides inactive angle values. Unknown extent definitions refuse by type even when an angle is present. Combined sweeps exceeding a full turn and non-finite angles refuse.
- Added a 90-degree twist model/golden, signed twist extraction tests, and full/unknown revolve extent regression tests. Existing revolve, partial revolve and two-sided goldens cover the retained extent mappings.

## Refused by name

- Sweep taperAngle: Fusion angular taper is not SolidCraft's linear end scale.
- Sweep guideRail / guideSurface: no verified exact Fusion rail-fit/surface translation; retained explicit refusal rather than guessing scale or stretch.
- Partial/two-sided sweep distances, unknown orientation values and non-exported path curves retain explicit refusals.
- To-object targets without an evaluated point and nonzero target offsets retain explicit refusals. The existing to-object mapping requires source-fixture scoring; arbitrary curved target surfaces are not newly supported here.

## Fixture expectations

Published Fusion rows F15a, F15b, F15c, F15e and F15f currently report RevolveFeature unsupported; existing angle support plus this extent dispatch should make these candidates for a flip on re-export. F15d already matches. No guaranteed new fixture flips: the published grid is older than this branch and no source applications are available here. F65a/b/c (unequal sides/symmetric/to-plane), P02a/b, P26a/b/c, X13a/b and P31a/b/c need re-export and scoring. No source mass/face match is claimed from synthetic tests.

## Validation

- Python extraction tests: 161 passed (42.10 seconds); bytecode and pytest cache disabled.
- SolidCraft CLI 0.60.2 eval of sweep_twist golden: exit 0, one closed body, six faces, volume 11999.999997647179 mm3. Measured mass properties recorded in the neutral fixture.
- cargo fmt --all -- --check: passed. Removed two pre-existing unmatched closing braces in golden.rs that prevented parsing; formatted that file.
- git diff --check: passed.
- Rust compilation/golden equality tests: pending GitHub CI; no cargo build or test run on fleet.
- Real Fusion/Inventor fixture scoring, to-object target behavior and twist sign comparison against source: pending source applications/scorer.

## Shared changes

Mirror these files byte-for-byte into the Inventor repository:

- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/models/sweep_twist.json
- tests/golden/sweep_twist.solidcraft.json
