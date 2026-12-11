# Fusion feature reader expansion

## Coverage and remaining work

This slice is incomplete. Reader coverage is not evidence of source mass/face agreement.

| Construct | Status |
| --- | --- |
| Rectangular Pattern | Added named body/feature seeds, one/two directions, spacing/extent, signed distances. Symmetry, suppressed instances, mixed/face/occurrence selections and nonlinear axes refuse by option name. Existing extent golden reused; spacing model/golden added. |
| Circular Pattern | Added body/feature seeds, evaluated straight axis, signed total angle and count. Symmetry, suppressed instances and unsupported selections refuse by option name. Existing circular model/golden reused. |
| Mirror | Existing body/feature plane reader retained; existing Python tests retained. |
| Move/Copy body | Existing rigid body move retained; copy mode now explicitly refuses rather than emitting a move. |
| Two-distance/distance-angle Chamfer | Refused: unverified mapping of Fusion reference-face ordering to neutral reference_flip. Existing shared kinds do not settle that mapping. Equal-distance reader retained. |
| Thread | Cosmetic and modeled now refuse distinctly by name. Cosmetic metadata preservation and modeled thread geometry have no implemented neutral translation. |
| Path Pattern | Refused by name: path placement, orientation and spacing reader/emitter missing. |
| Coil | Refused by name: Fusion section shape, taper and end-condition mapping missing; existing sketch-profile coil kind is not a direct match. |
| Loft | Refused by name: rails, centerline and end-condition mapping missing. |
| Combine | Refused by name: target/tool identity and keep-tool mapping missing. |
| Offset Face/Press Pull | Refused by name: face topology and resolved operation mapping missing. |
| Draft | Refused by name: neutral plane/pull direction/face orientation mapping missing. |
| Thicken | Refused by name: surface selections and sided thickness mapping missing. |
| Rib/Web | Refused by name: profile extension and thickness direction mapping missing. |
| Emboss | Refused by name: wrapping/depth mapping missing. |
| Fillet variants | Constant radius retained. Variable radius reports its edge-set type; chord length, setback, G2 and rule fillets refuse by option name. No variant geometry added. |

These gaps require additional implementation and live Fusion fixtures; they are not considered completed exports. No C# code changed in this Fusion-only worktree.

## Grid evidence and expected flips

Read the published score.json exporter.fusion entries. No published first_failure names RectangularPatternFeature or CircularPatternFeature, so no fixture flip is claimed for the new readers. Mirror candidates already covered by the prior lane are P09a, P09b, X14a and X14b; these still require a fresh live export and scorer run. The published grid uses a2aa8af and cannot validate this head. No mass/face agreement claimed.

## Shared changes

- tests/models/rectangular_pattern_spacing.json
- tests/golden/rectangular_pattern_spacing.solidcraft.json

Additive files only. Lead must mirror these files into the Inventor repository. Existing rectangular and circular goldens are reused by reader regression tests.

## Validation

- Python AST syntax check passed for modified extraction and test modules.
- git diff --check passed.
- Released SolidCraft 0.60.2 CLI eval passed (exit 0) for rectangular_pattern, circular_pattern and rectangular_pattern_spacing goldens. Outputs are under .lane/. These are neutral geometry checks, not source agreement checks.
- Python extraction regressions submitted through buildq job 1796958170.829186-241fc886; queued behind ten jobs at submission. Not executed before finishing. Run .lane/check-features.sh through buildq; GitHub CI must run Rust golden tests.
- Remaining validation: Python tests, Rust golden tests, live Fusion exports, Inventor shared-fixture regression and source mass/face scoring. No cargo or C# execution here.
