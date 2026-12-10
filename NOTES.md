G2 fillet export evaluation (2026-12-10, round 2)

The add-in reads feature.isG2 and edge-set continuity=2 and checks each selected
edge for Line3D geometry, two adjacent Plane faces, and one additional Plane
face at each endpoint through its incident edges. Invalid topology retains its
specific refusal. Eligible topology is also refused: the measured SolidCraft
0.60.1 curvature blend differs from Fusion beyond the validator tolerance.
No G2 feature is silently exported as an equivalent Fusion shape.

The neutral schema and emitter retain type=curvature support and the synthetic
box_curvature_fillet golden. Curvature emission disables tangent chaining.
These represent the command, not evidence of Fusion shape equivalence.

Python test correction: fake entity tokens used id(attrs), the identity of a
short-lived keyword dictionary. Python reused it for distinct faces, causing
adjacent/end face collisions. Monotonic unique tokens fix the test doubles.
The BRep rule is unchanged: each endpoint must have its own single planar end
face after excluding the two adjacent faces. Both continuity APIs and all
failed topology conditions are covered; eligible topology now asserts the
measured shape-mismatch refusal.

Private fixture evaluation: hand-amended each F27*.dx.json by appending its
source solid.fillet command with type=curvature and tangent_chain=false.
Scripts and outputs stay in .lane; no private geometry is tracked. Ran the
supplied release binary directly (no buildq), for each of F27a/F27b/F27c:
  solidcraft-cli run .lane/F27X.curvature.json --results
  solidcraft-cli eval .lane/F27X.curvature.json
All six commands exited 0. Run results report a successful fillet and no warning.
Eval provides the mass properties below. Units: volume mm3, area mm2.
Relative error = abs(actual - expected) / max(abs(expected), 1e-12), matching
crates/dutchman-export-fusion/src/validate.rs. Expected values come from each
private .dx.validate.json. Tolerance is 0.0001 for both properties.

| Fixture | Property | Fusion expected | SolidCraft actual | Relative error | Result |
| --- | --- | ---: | ---: | ---: | --- |
| F27a | volume_mm3 | 5989.698090783807 | 5991.415926535898 | 0.000286798387173 | FAIL |
| F27a | area_mm2 | 2188.589041848194 | 2189.732564263198 | 0.000522492982071 | FAIL |
| F27b | volume_mm3 | 5996.160354436995 | 5991.415926535898 | 0.000791244333148 | FAIL |
| F27b | area_mm2 | 2193.564231930878 | 2189.732564263198 | 0.0017467770544 | FAIL |
| F27c | volume_mm3 | 5993.246148941494 | 5991.415926535898 | 0.000305380817025 | FAIL |
| F27c | area_mm2 | 2191.019746161468 | 2189.732564263198 | 0.000587480738375 | FAIL |

All three volumes and areas exceed tolerance, so curvature export remains
refused even for eligible planar topology. Evidence does not establish exact
shape equivalence; the reported numbers are the supplied binary's measurements.

Checks: python3 -m pytest -q tests/py: 108 passed after the token fix and after
restoring the G2 refusal. git diff --check passed. No cargo commands were run.
The existing emitter golden still needs GitHub CI; no local Rust test was run.
