# Fusion body identity

New-body extrude, revolve and sweep names are read immediately after the
feature evaluates, even when the pre-feature collection was nonempty. Existing
emitter body_name parameters and named single-solid base STEP imports are retained.

Split results now carry Fusion names, volumes, centroids and bounding boxes read
immediately after the split. The emitter handles exactly two pieces certified to
lie on opposite sides of the plane. It maps the positive half to the input name
and the negative half to its `(1)` successor, then uses `body.rename` through
unique temporary names. Collection order is irrelevant. Missing legacy evidence
still invalidates the original name; ambiguous geometry and name collisions
refuse translation. Bounds that cross the plane are conservatively refused,
including some valid non-axis-aligned splits. More than two pieces are unsupported.

## Recipe evidence and remaining evaluation

CLI 0.60.1 `commands --schemas` confirms `body.rename` accepts `body` and `name`;
renames follow references. The supplied E03b validation measures the first split
piece at 18000 mm3, centroid [15,30,5], with normal [-1,0,0] and plane x=30.
This establishes the positive-side correspondence for the supplied box split.
The complementary box piece is 42000 mm3, centroid [65,30,5]. The hand-fixed CLI runs confirm this correspondence and exact final names.
Other plane orientations still need broader backend coverage.

- E03b: hand-fixed script in `.lane/E03b.fixed.json` names the input Body1,
  maps the positive piece to E03b and the negative piece to Body2, then removes
  Body2. Expected one body, 18000 mm3, from its validation JSON. CLI execution passed (exit 0): one body named E03b, 18000 mm3,
  centroid [15,30,5], matching validation.
- E03c: `.lane/E03c.fixed.json` maps the positive piece to Body1 and the
  negative piece to E03c, then removes Body1. Expected one body, 42000 mm3.
  CLI execution passed (exit 0): one body named E03c, 42000 mm3,
  centroid [65,30,5], matching validation.
- E03e: blocked on missing source recipe/report in the supplied directory.
  Its emitted script contains only one 60000 mm3 extrusion; validation expects
  two bodies and compares its first against 18000 mm3. This does not identify
  the missing operations or the other body's geometry. No guessed repair made.

Private fixture contents and hand-fixed scripts remain in ignored `.lane`.
The first remote probe failed because its ignored input was not transferred;
its corrected successor carries inputs directly. Evaluation job 1796928454.828654-dd790b1b completed successfully for both scripts.
Python test job 1796928460.883787-c27b7baf was queued at the last check;
queued jobs may be dropped when the lane ends.

## Checks

`cargo fmt --all` and `git diff --check` pass. No cargo build/test was run.
Python tests were submitted through buildq and have no result yet. Synthetic
Python coverage checks split names and unit conversion; Rust golden coverage
checks reverse collection ordering and removal, with an ambiguity refusal test.
Rust tests remain for GitHub CI, including `solidcraft-emit` golden tests.
