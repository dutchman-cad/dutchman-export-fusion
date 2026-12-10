G2 fillet export

The add-in now accepts curvature continuity reported by either feature.isG2 or
edge-set continuity=2. Each selected BRep edge must have Line3D geometry, exactly
two Plane adjacent faces, and exactly one additional Plane face at each endpoint
(found through the endpoint's incident edges). Missing topology and curved
surfaces are refused with the failed condition. Mixed tangent/curvature sets
remain refused because one SolidCraft command has one continuity type.

The neutral schema carries type=curvature. The emitter preserves that type and
disables tangent chaining so unchecked edges cannot be added implicitly.
Constant fillets retain their existing representation and output.

Coverage: synthetic Python cases exercise both continuity APIs, successful planar
geometry, curved edges, curved adjacent faces, curved end faces and missing end
topology. A synthetic box_curvature_fillet model and golden cover emission.
No private fixture geometry or scripts are included in tracked files.

Evaluation evidence (2026-12-10): inspected the private F27a/F27b/F27c scripts;
all three select a single straight box edge with radius 2. The supplied F27a
validation report measures the unfilleted result and fails at tolerance 1e-4.
A hand-amended F27a script adding type=curvature was written under .lane and
submitted to SolidCraft 0.60.1 through buildq. Job
1796930237.625654-a135845f queued behind four Dutchman jobs; no evaluation result
was available when this lane finished. Thus volume/area agreement is UNVERIFIED.
When run, compare abs(actual-expected)/max(abs(expected),1e-12) <= 1e-4 for both
volume_mm3 and area_mm2 against the private F27a.dx.validate.json expected values.
The private evaluation script is .lane/F27a.curvature.json.

Checks: Python AST parsing, model/schema/golden JSON parsing and git diff --check
and cargo fmt --all -- --check passed. The targeted Python test submission was refused by buildq's public-code
CI policy. Draft CI must run tests/py/test_extract.py and the emitter golden test
box_curvature_fillet_matches_golden. No cargo build or test command was run.
