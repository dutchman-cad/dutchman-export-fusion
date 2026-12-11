# Fusion feature readers, batch 3

This slice is incomplete. Neutral evaluation does not establish agreement with Fusion or Inventor source geometry.

## Per construct

- Combine: implemented named target/tool selections, join/cut/intersect, explicit keep-tools true/false. New-component mode, missing or ambiguous identities and unsupported operations refuse by name. Three overlapping-box model/golden pairs cover operations; Python regressions cover all operations and both keep-tool settings.
- Offset Face: implemented explicit evaluated face points and signed evaluated distance, including negative and zero distances. Missing selections/distance refuse by name. Model/golden covers an outward offset; Python regressions cover inward/zero/outward.
- Chord length Fillet: implemented one constant-radius edge set using Fusion's evaluated radius parameter as chord width. Additive fillet_type=chord maps to solid.fillet type=chord. Multiple chord edge sets refuse by name. Model/golden and Python regression added.
- Two-distance and distance-angle Chamfer: refused by edge-set type name. Mapping Fusion's reference face to SolidCraft's upward-facing reference and reference_flip remains unverified. Existing shared kinds/goldens are retained; guessing a flip can silently change mass and faces.
- Variable-radius Fillet: refused by VariableRadiusFilletEdgeSet name. Evaluated endpoint direction, intermediate positions and interpolation mapping remain unverified.
- Setback Fillet: refused by setback option name. Per-vertex and per-edge setback distances and corner-policy correspondence remain unmapped.
- Rule Fillet: refused by RuleFilletFeature name with rule selection/corner-policy reason. Resolved rules and excluded edges are not available in the implemented translation.
- Draft: refused by DraftFeature name; neutral-plane/pull-direction/face-orientation mapping remains unverified.
- Thicken: refused by ThickenFeature name; source surface-body reconstruction and orientation/sided-thickness mapping are missing. surface.thicken consumes surface bodies; it cannot safely be substituted for arbitrary selected faces.
- Press Pull: refused by PressPullFeature name; the resolved offset/extrude/radius operation must be identified before translating. It is not assumed to be an Offset Face.

No C# implementation or tests added: this repository contains a Python Fusion add-in, not the Inventor C# add-in. The unresolved readers above remain required work, not successful exports.

## Evidence and fixture expectations

Read published score.json exporter rows and Inventor round 12's 156 result rows. The published Fusion version is a2aa8af and has generic FilletFeature failures, so it cannot distinguish chord from other fillet variants or validate this head. No specific fixture flip is claimed without a fresh live export and mass/face scorer run. Inventor round 12 has no first-failing Combine/Offset/Draft/Thicken row. Source agreement for every added construct remains untested.

## Shared changes

Lead must mirror every file below byte-for-byte into the Inventor repository. Shared model changes are additive; existing kinds and fields are retained.

- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/models/combine_join.json
- tests/models/combine_cut.json
- tests/models/combine_intersect.json
- tests/models/offset_faces.json
- tests/models/fillet_chord.json
- tests/golden/combine_join.solidcraft.json
- tests/golden/combine_cut.solidcraft.json
- tests/golden/combine_intersect.solidcraft.json
- tests/golden/offset_faces.solidcraft.json
- tests/golden/fillet_chord.solidcraft.json

## Validation

- Released SolidCraft CLI 0.60.2 eval: all five new goldens passed (exit 0); logs in .lane/.
- All five new neutral models passed JSON Schema validation.
- Modified Python modules passed AST parsing; git diff --check passed.
- Python tests submitted through buildq job 1796958583.412350-ec8685a4; queued, no eligible worker at last output. Still to run: bash .lane/check.sh through buildq.
- Rust compilation and golden equality regressions remain for CI; no cargo run here. C# cannot be compiled here.
- Live Fusion exports, mirrored Inventor regressions, and source mass/face scoring remain required. CLI eval success alone is not acceptance evidence.
