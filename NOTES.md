# Split tools, split face, patch, stitch, boundary fill

## Done
- Split body: tool may now be a plane (as before), a face of a named body, or a single-face
  surface body. Face tools emit `solid.split_body` with `tool: {body, point}`. The pieces are
  left unnamed (no certified order), so a later move/remove of a piece is refused by name.
- Split face (`split_face`): selected faces split by a plane or a tool face -> `solid.split_face`.
- Patch (`patch`): closed loop of model edges, G0/G1/G2 -> `surface.patch`.
- Stitch (`stitch`): named surface bodies + tolerance -> `surface.stitch`; inputs leave the name set.
- Boundary fill (`boundary_fill`): tool bodies, one interior point per cell, operation,
  remove-tools -> `solid.boundary_fill`.

## Refused by name
- Split / split face: unextended tool, sketch / path / profile tool, multi-face tool body,
  along-vector or closest-point split type.
- Patch: operation other than new body, interior rails/points, sketch-curve boundary, G3/G4.
- Stitch: face selections, join into a target, non-positive tolerance.
- Boundary fill: new-component placement, unnamed tools, cells with no readable interior point.

## Not verified here
Fusion API names/enums (`splitType`, `bRepCells`, `pointOnCell`, `isRemoveTools`, `interiorRailsAndPoints`)
are unchecked on a host with Fusion; a cell exposing no `pointOnCell`/`physicalProperties` is refused.
The Rust emitter was not compiled here (CI does). Goldens evaluate with solidcraft-cli 0.60.2.

## Fixtures expected to flip
None with confidence: E03a-c already fail on other features (construction plane, remove body).
E03d/E03e (not read) may use these paths.

## Shared changes (mirror to the Inventor repo)
- model-schema/model.schema.json: kinds split_face, patch, stitch, boundary_fill (additive).
- crates/solidcraft-emit/src/lib.rs: `point3`, `face_tool`, split `tool_face`, four new arms.
- crates/solidcraft-emit/tests/golden.rs: five tests; removed a stray closing brace (line 745) already in HEAD.
- tests/models + tests/golden: split_tool_face, split_face, patch_stitch, boundary_fill.
