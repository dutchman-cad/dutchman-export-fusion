# Component occurrence patterns and mirrors

## Done

- RectangularPatternFeature and CircularPatternFeature with exclusively Occurrence inputs: expand through Fusion's evaluated parent-local Component.occurrences, preserving native component references, transforms, hierarchy, visibility, grounding and suppression. Do not replay a component replication feature inside a part definition or duplicate its evaluated instances.
- MirrorFeature with exclusively Occurrence inputs: same evaluated occurrence path. A distinct native mirrored component definition uses its own part extraction. Existing part-feature support determines whether that definition is representable.
- Synthetic extraction tests, shared assembly models and executable goldens for all three constructs; Rust golden comparison test added. No new schema or emitter kind is needed.

## Refused by name

- Mixed occurrence/body or occurrence/feature selections: cannot represent a mixed replication operation exactly.
- Other features with occurrence inputs (including PathPatternFeature): not supported in this slice.
- Reflected, scaled, nonfinite or nonaffine occurrence matrices: existing rigid assembly placements cannot express them. Refusal identifies the occurrence. Mirrors requiring an improper transform remain refused, rather than silently substituted with rotations.
- Unsupported geometry in a mirrored native component retains the part exporter's named refusal.

## Fixture expectations

Expected candidates: A07a, A07b (rectangular component pattern); A21a, A21b, A21c (linear subassembly pattern); A22a, A22b (circular subassembly pattern). A20a, A20b, A20c are mirror candidates only when native component geometry and proper rigid placements are exportable. These are predictions, not measured scorer flips. Real Fusion/Inventor source exports and scorer mass/face comparisons remain required. This Fusion worktree does not modify the Inventor add-in.

## Validation

- Python assembly tests: 28 passed (2.94 seconds).
- All three new golden scripts: SolidCraft CLI 0.60.2 eval exited 0. Each evaluates to two closed 12000 mm3 blocks with six planar faces per block.
- git diff --check: passed.
- Rust golden comparison: pending CI; no cargo compilation run here.
- Live Fusion/Inventor fixture evaluation: pending access to CAD execution environment. Synthetic inputs exercise routing and placements, not Fusion's generation of mirrored geometry.

## Shared changes

Mirror these files to the Inventor repository:

- crates/solidcraft-emit/tests/golden.rs
- tests/models/assembly_component_rectangular.json
- tests/models/assembly_component_circular.json
- tests/models/assembly_component_mirror.json
- tests/golden/assembly_component_rectangular.solidcraft.json
- tests/golden/assembly_component_circular.solidcraft.json
- tests/golden/assembly_component_mirror.solidcraft.json
