# Fusion construction geometry

## Done
- Construction planes: snapshot Fusion's evaluated origin and normal in component/model coordinates, in mm, with a stable orthonormal frame. This covers offset, angle, tangent, midplane, through points/edges, and along-path definitions whenever Fusion supplies evaluated geometry. Sketches retain their own evaluated transform (the plane's arbitrary in-plane basis must not replace the sketch basis).
- Construction axes: new additive construction_axis snapshot with origin in mm and normalized direction. Roll the timeline after the reference so evaluated geometry is available. Existing revolve and pattern consumers read evaluated axis geometry directly.
- Construction points: new additive construction_point snapshot in mm; downstream feature consumers retain their evaluated positions.
- Construction snapshots emit no standalone commands: dependent sketches and features already contain resolved geometry.
- Missing geometry, zero normals/directions, and non-finite coordinates refuse as unsupported with the timeline feature name. No definition is guessed.
- Synthetic Python coverage for seven plane definition families, axis/point snapshots and invalid geometry refusals. Rust golden cases for all three kinds; plane fixture now actually extrudes on its offset plane.

## Fixture expectations
Published score.json construction-plane refusal rows: E01b, E01d, E01e, E01f, E03a, F20b, F45a, F51a, F51b, P20a, P20b, X11a, X11b. The plane-refusal stage should clear where evaluated geometry is available; these rows contain additional feature failures, so a final mass/face pass is not claimed. No published axis/point refusal rows were found. Live Fusion re-export and scorer runs remain necessary.

## Validation
- Python AST parse passed for changed Python files.
- JSON Schema validation passed for all three construction model fixtures.
- git diff --check passed.
- Targeted Python extraction tests submitted through buildq (job 1796965131.532281-9886a9d8); queued, not executed at lane completion.
- Rust golden comparison, CLI evaluation and live Fusion/scorer checks still pending; no cargo run locally.
- Requested origin/exp6-inv-workfeatures:NOTES.md could not be read: that ref is absent in this checkout.

## Shared changes
Mirror these files byte-for-byte into the Inventor repo:
- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/models/construction_plane.json
- tests/models/construction_axis.json
- tests/models/construction_point.json
- tests/golden/construction_plane.solidcraft.json
- tests/golden/construction_axis.solidcraft.json
- tests/golden/construction_point.solidcraft.json
