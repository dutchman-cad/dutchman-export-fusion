# Fusion thread and chamfer slice

## Constructs

- Done: ISO metric and ANSI Unified full-length threads map to the existing shared `thread` kind. Preserve designation, class, handedness, modeled/cosmetic state, and body-qualified cylindrical face picks. Unified catalogue support is new; the released 0.60.2 command contract explicitly documents Unified designations.
- Refused by name: partial thread length/offset. Fusion extraction has no reliable start-end pick; choosing an end would risk reversing the source extent. Other catalogue standards, noncylindrical faces, empty selections/designations, and unknown boolean states refuse rather than use automatic sizing or truthiness.
- Done: equal-distance, two-distance and distance-angle chamfers retain the existing shared kind and exact reference-face ordering. Tangent-chain selection now passes through schema and emitter (absent shared field defaults to false for compatibility). Invalid/nonfinite distances and angles refuse.
- Refused by name: corner setbacks (no equivalent in `solid.chamfer`), unsupported or multiple edge sets, missing explicit edges, and asymmetric sets without evaluated reference-face ordering. Existing asymmetric mapping still requires an evaluated `referenceFace`; no face-order guess was introduced.

## Fixture expectations

- P17a, P17b, P17c, P17d, P17e, P17f: expect the ANSI Unified catalogue refusal to clear for full-length cosmetic 1/4-20 UNC. Source replay/scoring is still required before claiming a match.
- F17a–F17g: existing full-length metric thread behavior retained, with stricter invalid-input refusals.
- P05a–P05f, F25a–F25d, W03a–W03g: tangent-chain propagation is now preserved when exposed by the edge set. No blanket flip claim: asymmetric reference-face availability and corner support remain explicit limits.

## Validation

- Focused Python tests: 22 passed, 171 deselected (thread/chamfer extraction tests, including 15 new cases).
- Released SolidCraft 0.60.2: both new goldens evaluated successfully. An initial Unified fixture used the copied 20 mm shaft and correctly failed size validation; corrected to a 6.35 mm shaft and reevaluated successfully.
- `git diff --check`: passed.
- Buildq refused the broader Python job under public-code CI policy; no queued/running job remains. Rust emitter/golden tests and the remaining Python suite are for draft CI. No cargo was run.
- Fusion live API replay and source mass/face scorer verification remain untested here. This worktree is Fusion/Python; no C# implementation was changed.

## Shared changes

Mirror these additive edits to the Inventor repository:

- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/models/thread_unified.json
- tests/models/chamfer_tangent_chain.json
- tests/golden/thread_unified.solidcraft.json
- tests/golden/chamfer_tangent_chain.solidcraft.json

No new shared kind or renamed field. Existing shared thread/chamfer fixtures remain unchanged.
