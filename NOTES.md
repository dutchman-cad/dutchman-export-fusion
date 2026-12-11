# Fusion direct edits

## Constructs

- Scale: done for uniform and nonuniform positive body factors about an evaluated point; maps to shared `scale` and `solid.scale`. Face/component inputs, missing mode/origin, reflection and nonpositive/nonfinite factors refuse by name.
- Replace Face: done for explicit planar source faces and one evaluated planar target; maps to shared `replace_face` and `solid.replace_face`. Curved surfaces, tangent chains and multiple targets refuse by name.
- Move Face: done for one explicitly selected face with an evaluated translation; maps to shared `move_face` and `solid.transform_face`. Face rotation, nonrigid transforms and simultaneous multi-face moves refuse by name. Sequential face moves would change the simultaneous operation, so are not used.
- Move/rotate bodies: existing `move` / `solid.move` mapping retained; regression test distinguishes body rotation from face rotation. Copy mode remains a named refusal.
- Delete Face: refused by name. Released SolidCraft 0.60.2 has no delete-and-heal/delete-to-surface command. Removing the entire body would not preserve the feature.
- Other feature classes retain the timeline's feature-type/name refusal.

## Fixture expectations

Published grid inspected: F68a, F68b, F68c and F68d cover body transforms, already mapped on this branch; this change preserves that path. F22c also reports MoveFeature in the published older exporter. No new source-grid flip is claimed for scale, replacement or face translation: the inspected published recipes have no corresponding fixtures. New synthetic fixtures `scale`, `replace_face`, `move_face` demonstrate the added cases. Actual Fusion extraction and scorer comparison remain required before claiming source equivalence. No Inventor add-in or C# test tree exists in this Fusion worktree; shared kinds are ready to mirror, but this lane does not claim an Inventor extractor implementation.

## Validation

- Released solidcraft-cli 0.60.2 evaluated all three new goldens successfully. Scale: volume 96000 mm3, area 15200 mm2, centroid [40,30,10], six planar faces. Replacement and face translation: volume 14400 mm3, area 4080 mm2, centroid [20,15,6], six planar faces. Computed comparison against model measurements passed at 1e-6 tolerance.
- Python AST parsing and git diff --check passed.
- Focused Python tests submitted through buildq: job 1796965619.311773-e5b1ffcf, queued (15 waiting at submission), no EXIT observed. Command: python3 -m pytest -q -p no:cacheprovider tests/py/test_direct_edits.py. Still to run; no local pytest executed.
- Rust golden tests added; compilation and execution deferred to CI (no cargo run here).
- Tests cover scale units and factors, planar/curved replacement, body/face distinction, face rotation refusal, named Delete Face refusal and new model schema validation.

## Shared changes

Mirror every file below byte-for-byte into the Inventor repo:

- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/golden/scale.solidcraft.json
- tests/golden/replace_face.solidcraft.json
- tests/golden/move_face.solidcraft.json
- tests/models/scale.json
- tests/models/replace_face.json
- tests/models/move_face.json

All shared changes add kinds and fixtures; existing schema entries are preserved, including pre-existing duplicate keys.
