# Sweep, loft, pipe, coil, rib, web, and emboss review

This is a source audit without a running modeling application. No API pages were fetched and no
new API members were assumed. The references used are the existing readers, their stand-in tests,
`model-schema/model.schema.json`, and `crates/solidcraft-emit/src/lib.rs` (`emit_sweep`,
`emit_loft_wall`, and the native coil and emboss mappings).

The three classes below mean:

- **Fusion gives no data:** the input is missing, invalid, unreadable, or insufficient to prove the
  result in this export. This includes a failed geometric comparison; it does not claim that the
  API never exposes that kind of input. These cases remain refused.
- **SolidCraft has no such step:** its current command or the shared contract has no proven exact
  equivalent for this variant. Having a similarly named command or field is insufficient. These
  cases remain refused.
- **We could do it:** the existing API usage supplies exact geometry and the contract can express
  it. The cases below are implemented, with tests; no existing tolerance was increased.

The audit groups branches that reject the same missing evidence. It covers the explicit
`Unsupported` paths in the named readers and their geometry helpers, plus the shared profile and
placement failures and `LostInput`/`Unread` propagation. A bad step still goes through the existing
per-step refusal handling. Nothing edits or saves a design, or adds timeline movement.

## We could do it — implemented

| Previous refusal | Exact extension | Tests |
| --- | --- | --- |
| Sweep: the guide must be a mapped sketch line (`sweep_kinds._rails`). | A straight model edge becomes an exact sketch line using the existing wire reader. All existing path, profile-plane, coplanarity, reach, scale/stretch, and end-face checks still run. Curved model-edge rails remain refused. | `test_sweep_straight_model_edge_rail_still_needs_the_matching_end_face`; `test_model_rails_keep_the_straight_coplanar_full_length_checks`. |
| Sweep: a guide chain has more than one line. | Connected, collinear lines of one exported sketch form one straight rail. The chain must pass the existing path connectivity and straightness checks before the same sizing and end-face checks. | `test_only_a_connected_straight_sketch_chain_can_be_one_sweep_rail`. |
| Loft: an unmapped model edge is a guide or center line (`features._loft_chain`). | Lines, arcs, and the wire reader's supported planar splines become exact sketch copies. A multi-edge guide must be coplanar and connected. All spline control points and both arc axes are checked, and arc handedness, spline knots, weights, and edge order are preserved. Existing loft limits still apply. | `test_loft_model_edges_get_exact_guides_in_the_timeline`; `test_loft_centerline_can_be_an_exact_planar_curve`; `test_loft_combines_coplanar_edges_in_the_original_order`; spline, placement, unread-input, and refusal tests in `test_guide_edges.py`. |

These changes reuse `Line3D`, `Arc3D`, and `NurbsCurve3D` geometry already read by `wire.py` and
placement logic already used for other references. Temporary captures are registered only when the
step is kept. The exported guide is an editable sketch copy; an informational message explains
that changing the original model edge does not change the copy.

## Sweeps — remaining refusals

Sources: `features.extract_sweep`, `sweep_kinds.py`, `sweep_path.py`, and `wire.py`.

| Class | Refusal cases and reason |
| --- | --- |
| SolidCraft has no such step | Twist exceeds four turns; orientation is neither parallel nor perpendicular; guide surface; guide rail together with twist, taper, or a partial path. The target lacks these combinations or has explicit limits. |
| SolidCraft has no such step | Profile partway along the path with twist, taper, or a guide: target variation starts at the path's start. Taper on a curved or oblique path, or a profile other than one centered circle or equally distant straight sides: constant offset is not target scaling. End scale outside 0.01–100. |
| SolidCraft has no such step | Spatial sketch paths; unsupported wire geometry; periodic or unclamped splines, unsupported degree, excessive knot multiplicity, nonplanar control points, and unequal weights above degree two. The current sketch representation or exact reader cannot state them. |
| SolidCraft has no such step | Curved guide rails, rails from multiple sketches, and mixed model/sketch guide chains: no exact guide representation with a proven sizing rule is implemented. Newly supported sketch chains must remain straight; only a single model line is a sweep rail. |
| Fusion gives no data | Nonfinite twist or taper; taper of at least 90 degrees; negative/nonfinite path shares; empty or unmapped paths; zero-length curves or partial paths; degenerate wire frames; invalid spline weights. |
| Fusion gives no data | Taper plus twist: it is not established whether offset precedes rotation. Keep the explicit refusal; end faces alone would not distinguish all intermediate shapes. |
| Fusion gives no data | A suppressed step with taper, rail, or partial path has no result for the proof. Unreadable profiles, outlines, paths, or end faces; no unique reading shown by the end faces; twisted end demonstrably elsewhere. |
| Fusion gives no data | Closed path or whole circle has no end from which to measure a partial path; zero or several profile-plane crossings; ambiguous near end; no candidate with the stated shares. |
| Fusion gives no data | Guide does not begin in the profile plane, ends before the path, starts on the path, leaves the path's plane, or crosses to the other side; no valid scale/stretch candidate or no matching end face. |
| Fusion gives no data | Path curves do not meet in order, path doubles back, spline length cannot be measured to the existing bound, or a spline has no direction. These checks protect cutting and orientation. |

Existing plain-sweep and twist-only warning fallbacks are unchanged. A closed-path twist or an
unreadable/ambiguous twist direction was already exported with a warning, so it is not a newly
accepted refusal. This change does not broaden those fallbacks.

## Lofts — remaining refusals

Sources: `features.extract_loft`, `_loft_chain`, `_check_shaped_loft`, and `loft_ends.py`.

| Class | Refusal cases and reason |
| --- | --- |
| SolidCraft has no such step | Closed loft; surface loft; new-component ownership; a single guide rail (target scales the far side too). |
| SolidCraft has no such step | End conditions together with a center line, three or more rails, or connectors. Two rails with shaped ends have no proven equivalent either. Smooth/other end conditions lack a proven mapping of evaluated curvature, direction, and weight. |
| SolidCraft has no such step | A shaped end with intermediate sections: the existing two-section proof cannot establish the target's intermediate derivatives. More than one outline, holes, unsupported section curves, differently divided sides, and curved tilted/resized sections have no implemented exact correspondence proof. |
| SolidCraft has no such step | Nonplanar model-edge guide chains or geometry outside the existing exact wire reader; mixed sketch/model chains or chains across multiple sketches. The current guide contract names one planar sketch. |
| Fusion gives no data | Sections, closure state, guide state, guide collection, end condition, section entity, or section sketch unavailable; empty/unmapped sketch guide chain; missing guide geometry; center line count other than one; fewer than two sections. |
| Fusion gives no data | Connector has an unmapped curve or invalid normalized parameter, omits a section, or names a curve outside that section's sketch. |
| Fusion gives no data | A shaped end is suppressed, in an unopened linked design, or changes a body in another component: the required walls cannot be read in the proof's frame. |
| Fusion gives no data | Tangent section is not one flat model face; a boundary edge has no unique neighboring face, or its direction cannot be read. |
| Fusion gives no data | Section encloses no area; centroid or corner center lies on the ambiguous side/in the other plane; outline fails to close or overruns its region; edge points or finished faces unavailable. |
| Fusion gives no data | Corner pairing cannot be established or expressed within the connector limit; too few joining edges; curved edges or wall points differ from the candidate; inferred angle/strength outside target limits; a tangent neighbor leans in a different direction. These refusals retain the existing wall and derivative checks. |

## Pipes and coils

| Class | Refusal cases and reason |
| --- | --- |
| Fusion gives no data | Pipe: there is no `PipeFeature` reader or pipe-specific public input contract in this repository. Do not invent feature properties or infer editable pipe parameters from its finished body. A pipe already presented as a readable sweep uses the sweep reader; a generic unknown step remains refused. API availability needs checking. |
| Fusion gives no data | Coil: no native coil settings are exposed in the API versions covered by the reader's comment and documentation. Missing taper, diameter, pitch, section, placement, section size, turns, hand, start angle, or operation still refuses. Axis must have an evaluated origin and direction. |
| SolidCraft has no such step | The existing compatibility reader refuses a nonzero taper, sections other than circular/square, section positions outside inside/center/outside, and flipped direction because it has no established exact native mapping for them. The emitter forwards native parameters; that alone does not prove any additional variant. No hypothetical compatibility object is evidence for a native API property. |

There is no safe new native pipe or coil reader to add from the available offline evidence. The
schema's `coil` and `coil_native` variants do not establish that the source exposes their settings.

## Ribs and webs

Sources: `features._extract_wall` and `walls.py`. The two readers share the same refusal paths.

| Class | Refusal cases and reason |
| --- | --- |
| Fusion gives no data | Missing profile, thickness, symmetry, flip, normal/in-plane direction, or extension state; profile empty or not curves of exported sketches; nonpositive thickness. |
| Fusion gives no data | Multi-sketch step suppressed or in an unopened linked design; bodies before the step or finished wall faces unreadable. |
| SolidCraft has no such step | Multi-sketch exact proof covers straight walls only: curved profile/side faces, several in-plane lines with unproven growth, walls with slanted free ends, different free depths, or extension to a slanted face lack the required exact target/proof combination. |
| SolidCraft has no such step | Wall corners built differently by the target, walls crossing without extension where the target slants their feet, or one-sided thickness on lines with differing directions that cannot share one corrected sketch. |
| Fusion gives no data | Wall normal unavailable; no unique two sides; a face belongs to two walls; walls coplanar or too close to distinguish; intersections curved, unequal in length, or of an unrecognized arrangement; two sides have different areas. |
| Fusion gives no data | No single free face establishes growth; material on both sides leaves growth ambiguous; distance-limited wall has no material ahead; depth cannot be assigned to a wall; dependency order is cyclic; wall-side volume disagrees with body growth. |

For one sketch, failed optional wall measurements already fall back to the stated step and the
finished-part comparison. These are not newly accepted refusals. The mandatory proof for multiple
sketches is unchanged.

## Embossing

Sources: `features.extract_emboss`/`settle_emboss` and `emboss.py`.

| Class | Refusal cases and reason |
| --- | --- |
| SolidCraft has no such step | Cone (projection changes outline size instead of rolling); other unsupported surfaces; sketch not parallel to a flat face or cylinder axis; depth reaches cylinder axis; profiles wrap a whole circumference or farther than a unique placement can describe. |
| SolidCraft has no such step | Faces on different planes/cylinders; moved or rotated profiles on multiple faces; a sketch through a bore axis with multiple target faces. There is no implemented proof assigning each profile to its target after placement. |
| Fusion gives no data | Suppressed step or unopened linked design lacks result/before-state proof; no input faces; unreadable depth or placement; zero/nonfinite depth or placement; unavailable face normal. |
| Fusion gives no data | Profile loop not one closed chain, outline unreadable or outside the sketch plane, no profile area or proven interior point, or no unique face under a profile. |
| Fusion gives no data | End faces cover the wrong angular range, have no edges to check, have the wrong area, cannot be aligned to the profiles, or an edge leaves the outline; no unique placement; body volume change differs from the expected raised/sunk volume. |

## Shared refusals and lost inputs

| Class | Refusal cases and reason |
| --- | --- |
| Fusion gives no data | `features._profile_refs`: missing profile, non-profile input, sketch not earlier in timeline, profiles on multiple sketches, missing loops/curves/curve identities, unavailable exact outline, open outline, or area mismatch. `LostInput` from reading a required selection retains the refusal rather than reconstructing an unknown section. |
| SolidCraft has no such step | Face profiles that are not coplanar or have an unsupported exact boundary; unsupported spline form/weights; 3D sketches. Text is supported for emboss via exact outlines, not inferred as profiles for the other steps. |
| Fusion gives no data | Cross-component references with unreadable/ambiguous occurrence placement, different designs, mirrored occurrence, uncaptured movement, suppressed foreign selections, unopened linked designs, or unknown owner. Existing reference guards remain in force for captured guides. |
| Fusion gives no data | Required property read raises, including a lost input. The new guide capture guards edge geometry and its settings, preserves the original error text in its refusal, and leaves later steps readable. Unsupported operations and invalid/empty selections still refuse through the existing common handlers. |

## To check in Fusion

- Export small straight-edge sweep rails in both directions, including scale and stretch, join and
  cut, and a failing end-face comparison. Confirm the added sketch and the existing result proof.
- Export center-line lofts and lofts with two model-edge rails: line, arc, weighted quadratic
  spline, and coplanar chains with reversed edges. Confirm geometry is the trimmed edge geometry
  already assumed by the wire reader. Try nonplanar, disconnected, periodic, and unreadable guides.
- Export guides picked through a moved occurrence, including suppressed and unopened linked
  cases. Confirm the native edge and occurrence proxy are delivered as the existing path/reference
  readers expect, and that all refused reads keep the application's own error text.
- Check whether any current public API actually exposes editable pipe or native coil inputs.
  None are assumed here. Also check any new end-condition or guide variants against the public
  reference before adding a reader; the compatibility attributes in existing code are not proof.
- Compare rebuilt bodies before claiming end-to-end support. Stand-in tests prove the reader and
  its refusals, not geometry-kernel agreement. No live export or rebuild was possible here.

## Validation

- `git diff --check` passed.
- All four changed/new Python source and test files parsed successfully with `ast.parse`.
- A capped run of `tests/py/test_guide_edges.py` printed four passing cases, then reached its
  eight-second limit. Other capped attempts produced no completed result. This is not a passing
  test run.
- The queued Python job was rejected with `buildq: only cargo commands are queued`. No job remains
  running. The focused Python tests, existing sweep/reference regression tests, and documentation
  checks still need draft CI or an available Python test runner. No full local suite was run.

No conversions, Rust builds, network calls, commits, or pushes were made. URLs fetched: none.
`full_record.py`, `describe.py`, and `play_record.py` are untouched.
