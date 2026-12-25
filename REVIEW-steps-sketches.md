# Sketch refusal review

This review covers projected and linked sketch geometry, constraints, dimensions, text, splines,
and missing profile regions. It follows the refusal branches in `addin/extract/sketch.py`,
`relations.py`, `curve_forms.py`, `text.py`, `region.py`, the shared profile readers in
`features.py`, and the lost-profile paths in `model.py` and `unread.py`. The target contract is
`model-schema/model.schema.json`; the implementations are `crates/solidcraft-emit/src/lib.rs`
(`spline_command` and profile consumers) and `sketch_relations.rs`.

No design was available, so this is a branch inventory, not a frequency survey. The implementation
order favors keeping ordinary straight profiles and dimensions, then isolating failed reads,
then a narrower exact spline conversion. No new API names, design edits, timeline operations,
schema fields, or target commands were added. The three protected recording files are unchanged.

## We could do it: implemented

| Former refusal or failure | Exact implementation and remaining boundary | Test |
| --- | --- | --- |
| A region piece has no readable sketch entity reference, although its straight geometry remains. | Match only a `Line3D` to exactly one exported nonconstruction line that covers both ends. Both ends must be finite and flat. Require a measurable closed outline, a positive finite region area, and a proved interior point to pick it; retain the existing area check. Reject curved pieces, overlapping candidates, and unavailable evidence. Log recovery and the original reference error when one was raised. | `test_missing_straight_profile_reference_is_proved_by_geometry_and_area`, `test_missing_profile_reference_is_not_guessed` |
| An offset curves dimension is refused as having no target mapping when its constraint is absent from the sketch's constraint list. | Read its existing `offsetConstraint` reference and reuse the unchanged offset pairing, type, center, gap, and dimension checks. Preserve the parameter and driven state. Do not duplicate dimensions of constraints that were listed. | `test_offset_dimension_reads_its_constraint_when_the_constraint_list_omits_it`, existing offset tests |
| One constraint or dimension property raises while reading descriptive metadata, costing the whole sketch and its consumers. | Guard each metadata item and each relation separately. Keep the other relations and later steps; include the original error. Refuse a dimension whose driving state raises rather than guessing that it drives. | `test_unreadable_constraint_and_dimension_do_not_cost_the_sketch_or_later_steps`, `test_unreadable_driven_flag_never_becomes_a_driving_dimension` |
| One spline's geometry raises, costing all other sketch geometry. Optional fit points or point references can also cost an otherwise exact spline. | Leave out an unreadable spline, record its refusal for consumers, and continue reading other curves. Keep exact control points when only optional editable forms or point names fail. Report the error. | `test_unreadable_spline_leaves_other_geometry_and_refuses_its_consumers`, `test_unreadable_optional_spline_points_leave_the_exact_curve` |
| Unequal positive weights at degree one were refused because the target takes unequal weights only at degree two. | Elevate each linear rational span algebraically in homogeneous coordinates. Repeat internal knots twice and endpoint knots three times. Preserve both the curve and its parameterization. Refuse overflow or more than 500 resulting control points. Degree-three and higher unequal weights remain refused. This also serves text outlines through their existing spline reader. | `test_weighted_degree_one_spline_is_elevated_exactly_span_by_span`, `test_weighted_degree_one_elevation_respects_target_limits` |

Each implementation has a coverage entry in `docs/fusion-steps.md` and a changelog entry. The
constraint solver still checks that a relation holds and moves no geometry before emitting it.
No existing tolerance or proof check was relaxed.

## Fusion gives no data sufficient to prove the step

This category includes absent, unreadable, inconsistent, or ambiguous evidence. It does not mean
that every instance of the feature lacks data in the API. These paths continue to refuse the
affected step or relation; nothing here reconstructs an absent boundary from cached appearance.

| Area and refusal cases | Why the data does not prove a result |
| --- | --- |
| Projected or linked curve has no NURBS geometry; unknown curve kind has no established exact translation. | No exact representation is available through the readers already used. An unknown kind is not evidence that the target could never represent it; its API needs investigation first. |
| Spline weights are missing, nonfinite, nonpositive, or not one per control point; knots have the wrong count, are unsorted or nonfinite, or have no parameter interval. | The stated curve is invalid or incomplete. No weights or knots are invented. |
| Spline control points leave the plane or are nonfinite; a fixed spline's stated ends differ from its clamped NURBS ends. | The given curve is not the flat curve being exported, or its used interval is not stated. A trimmed spline is not replaced by its untrimmed parent. |
| Constraint or dimension has missing members, members outside the exported sketch, or no finite parameter value. | There is no complete relation between exported entities. Reading exceptions now retain their text and leave unrelated items available. |
| Symmetry line has no length; offset curves do not pair one by one, have different kinds, are not parallel or concentric, do not share one positive gap, or disagree with the stated distance. | The intended correspondence or distance is not proved. Offset order is still significant; no nearest-neighbor pairing was added. |
| Pattern does not list seeds or copies, refers to omitted curves, or has multiple equally sized candidate seeds. | The source relation cannot be identified uniquely. Only uniquely matched supported sizes and straight-pattern parallelism are retained. |
| No profile, a sketch is not earlier in the timeline, or one profile selection spans several sketches. | A usable source sketch or region is absent. Copied or cross-component sketches still pass the existing placement checks; this review adds no placement assumptions. |
| Region has no loops or an empty loop; a piece has no resolvable curve reference; its named curve has no exact translation. | A missing straight reference is recovered only by the new proof above. Missing curved references or entire loops remain refused. A recorded spline refusal is carried into its consumer's reason. |
| Region piece lies on no exported nonconstruction curve; loop is shorter than a corner, is open, or its enclosed area differs from the stated area. | The written outline would be incomplete or different. Existing closure, area, and missing-curve checks remain. The new recovery additionally requires readable area, a measurable closed chain, and an interior point to identify the region. |
| Multiple regions share an outline, a curve overlaps a boundary, or a spline appears in several pieces. | Existing interior-point picks are retained where available; a recovered reference requires one. Missing evaluation data does not become a new recovery proof. The existing warning/fallback behavior for ordinary, referenced profiles is unchanged. |
| Text has no outline curves or `asCurves` raises; outline contains nonfinite points, leaves the sketch plane, or arc angles disagree with its ends. | The exact letter outline is absent or inconsistent. No font rendering is substituted. |
| Both possible text coordinate spaces are flat but disagree, and its bounds do not select exactly one. | The text's location is ambiguous. Existing bounds and plane checks remain unchanged. |
| Text outline has open ends, more than two curves meeting at a point, touching or crossing outlines, or overlaps material of another selected profile or text. | There is no unambiguous set of separated material regions for the existing reader. Fill rules are not guessed. |
| Text is mixed with a sketch profile whose loop is not one closed chain; text's sketch is not earlier; selections span sketches; outline region has no area. | The outline selection or placement cannot be established. |
| Emboss text faces do not match the count, area, location, or edges of the outline regions, or edges cannot be read. | The finished faces do not prove the outline operation. The existing emboss checks remain. |
| Fusion explicitly reports that a profile is lost and shows a cached result. | The surviving profiles do not state the lost region. The health-message check remains. It recognizes English text only; the existing straight-sided extrude check catches additional cases independently of language. |
| Lost-profile extrude is read in place in a linked design, reaches multiple components, intersects, is thin or a surface, goes two ways or symmetrically, lacks a nonzero distance extent, or has a taper. | The existing end-face proof cannot determine the original profile in these cases. The target has many of these operations, but the missing input is not proved. |
| Lost-profile extrude has ambiguous changed bodies, no end faces, noncoplanar ends, unreadable body measures, too small a change, wrong volume, or wrong center. | Its end faces and stated distance do not prove which profile changed which body. Existing one-sided solid new/join/cut recovery and all its checks remain unchanged. |
| Lost-profile revolve, sweep, or loft has no original region. | A finished result alone does not uniquely determine the input. No inverse reconstruction was added. |

## SolidCraft has no such step or exact supported form

| Area and refusal cases | Target boundary |
| --- | --- |
| Associative projected, included, intersected, or linked sketch curves and points. | The schema has fixed relations with a projected reason, not a link to a source edge. Existing geometry is fixed with a note; associativity is not claimed. |
| 3D sketch, including geometry leaving a nominally flat sketch. | The shared sketch representation is two dimensional. Reject the sketch and consumers that need it. |
| Periodic spline; valid nonclamped knot vector; excessive internal knot multiplicity; degree outside 1–9; control point count outside 2–500. | The exact target spline command does not take this form. No sampled spline, tolerance change, or truncation was added. A nonperiodic closed clamped spline is not the same as a periodic one. |
| Unequal weights at degree three or higher. | The target accepts unequal weights only at degree two. Equal weights are already omitted without changing the curve. The new degree-one elevation is the only additional translation proved here. |
| Symmetry of unlike entity kinds, splines, or ellipses. | The current schema/emitter relation implementation has no matching symmetry rule for these entity combinations. |
| Constraint or dimension type outside the explicit mappings in `relations.py`, including a line-on-surface constraint. | No established relation mapping exists in the current contract and emitter. Unknown future types still require a reference review; the generic refusal does not assert that every future type is impossible. |
| Offset between already drawn splines; pattern spacing between already drawn curves. | No exact relation expresses these today. Existing partial line/circle offset relations and matched pattern sizes remain, with a note saying what is lost. |
| Native editable sketch text. | The shared sketch has curves, not text or font settings. Extrude and emboss keep exact letter outlines; native text and other text consumers remain outside coverage. No new consumer was enabled by guessing an input API. |
| Text outline curve has no exact target translation, including spline limits above. | The existing outline reader refuses the curve. Weighted degree-one outlines now use the same exact elevation as ordinary splines. |
| Thin extrude of text, or text carried from another component. | The existing reader has no verified exact translation of these combinations. This is a current exporter/contract mapping limit, not a claim that no future implementation could prove one. |
| Relation already implied, outside the emitter's size limits, incompatible, redundant, unsupported for its entities, or moving geometry when solved. | The emitter omits and reports it. The Python reader cannot bypass that proof or force a relation into the target. |

## To check in Fusion

- Reproduce null and raising `ProfileCurve.sketchEntity` reads with a still-readable `Line3D`,
  and verify its sketch-space endpoints, strokes, and `Profile.areaProperties` while rolled to
  the consuming step. Verify that duplicate or construction-only candidates remain refused.
- Check whether `SketchOffsetCurvesDimension.offsetConstraint` can be readable when that
  constraint is omitted from `geometricConstraints`, including driven dimensions and a linked
  sketch. These are existing API names, not newly assumed ones.
- Exercise projected and included `SketchFixedSpline` objects with a failing geometry read or
  optional point read. Verify that consumers of omitted curves are refused and unrelated steps
  remain editable. Check wrappers whose `objectType`, token, or collection itself raises too;
  a failure of the entire sketch collection still refuses that sketch through the outer guard.
- Obtain a weighted degree-one NURBS from a small sketch or text outline and compare the elevated
  curve with its source. The algebra is covered by stand-ins; availability of this input in
  actual designs and relative frequency are unknown.
- Confirm omitted relation diagnostics, read-only behavior, and the unchanged timeline marker
  on an actual export. No in-application run or target rebuild was possible here.
- Before expanding text consumers, establish their accepted input types from the public API
  reference. Before adding any unknown constraint or curve kind, establish its public property
  names and exact target meaning. No network or reference fetch was performed in this lane.

## Validation

Stand-in regression tests are in `tests/py/test_sketch_recovery.py`; the existing profile, region,
and offset cases remain unchanged. Python 3.10 syntax parsing passed for all seven changed Python
files. Static warning-message coverage has no missing, stale, or duplicate entries, and
`git diff --check` passed. The Python test request through `buildq run` was refused with
`buildq: only cargo commands are queued` (exit 2). No cargo command, conversion, network request,
commit, or push was made. Python execution results and remaining checks are recorded in the final
handoff. Tests still need the permitted test runner or draft CI.

Fetched URLs: none.
