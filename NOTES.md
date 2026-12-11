# Fillet and chamfer slice

This change is partial against the source-match goal. Neutral CLI evaluation is successful; source agreement is not established.

## Per construct

- Two-distance and distance-angle Chamfer: shared kinds and goldens already exist. Added Fusion extraction with evaluated adjacent-face normals and an explicit evaluated referenceFace. Opposite per-edge ordering, tied upward normals, and unavailable referenceFace refuse by edge-set name. The live Fusion API availability of referenceFace remains unverified; exports lacking it still refuse. No guessed first-face ordering is used.
- Variable-radius Fillet: added shared variable type, endpoint radii, start, mid and smooth fields and emitter mapping. Fusion reader supports one open explicitly oriented edge with evaluated startRadius/endRadius and no intermediate positions; disables tangent-chain expansion. Missing endpoints, multiple sets, intermediate positions and setback combinations refuse by name. Zero starting radius remains outside this reader/emitter's positive-start subset. Endpoint direction still requires live source verification.
- Setback Fillet: shared schema/emitter and model/golden support G2 corner patches and explicit uniform per-vertex setbacks. Fusion reader still refuses setback corners because source per-edge corner distances are not resolved. SolidCraft's setbacks specify one distance for every edge at a vertex, not arbitrary per-edge distances. This source-reader portion is incomplete.
- Rule Fillet: named refusal retained and clarified: solid.fillet accepts resolved edge points, not source rule predicates/exclusions. Resolving source rule selections is incomplete.
- Thicken: CLI DOES have surface.thicken: bodies, signed thickness, symmetric, operation, targets. Named refusal explains that existing surface-body reconstruction and unequal two-sided thickness cannot be represented by the current reader and single-thickness command. No claim that the command is missing. Reader remains incomplete.
- Press Pull: added dispatch for an evaluated resolved OffsetFaces/Extrude/Fillet feature; unresolved operations refuse by name. Registered OffsetFacesFeature with the existing signed face-offset reader. Live Fusion normally exposes the resolved feature directly; wrapper resolvedFeature availability is unverified.
- Draft: owned by exp-shared-coil-thread; its branch already registers DraftFeature, so untouched here.

## Evidence and fixture expectations

Read CLI 0.60.2 command metadata for solid.fillet, solid.chamfer, solid.press_pull, solid.offset_face, surface.thicken and solid.draft. Read earlier exp-fus-feat3 NOTES and published score / Inventor round 12 result rows. Published Fusion is a2aa8af with generic skipped-Fillet warnings. Inventor P04d/P04e report variable-radius input fallback unsupported; P05 variants report input/type fallback failures. Candidates to re-score after source readers are verified: P04d/P04e (variable fillet), P05c/P05d (asymmetric chamfer). No fixture is asserted to flip: this work does not fix Inventor COM input extraction and cannot prove Fusion reference-face availability. Live exports and mass/face scoring remain required.

## Shared changes

Mirror these byte-for-byte into the Inventor repository:

- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/models/fillet_variable.json
- tests/models/fillet_setback.json
- tests/golden/fillet_variable.solidcraft.json
- tests/golden/fillet_setback.solidcraft.json

No C# source exists in this Fusion worktree; no synthetic Inventor C# test could be integrated here.

## Checks

- CLI 0.60.2 eval: variable golden exit 0, volume 11979.97462370818 mm3; explicit-setback golden exit 0, volume 11982.90436169979 mm3. No feature errors. Logs under .lane/.
- New models: JSON Schema validation passed (setback field added after the initial check; checked again in final validation).
- Python modules and added tests: AST parse passed; git diff --check passed.
- Python suite submitted through buildq job 1796958866.274641-20eac7a5; queued at submission. Not waited for, per lane instruction. Test command writes .lane/pytest.log.
- Rust compilation/golden equality tests remain for CI; no cargo invoked. Source exports, Inventor mirroring/compilation and fixture scorer remain untested.
