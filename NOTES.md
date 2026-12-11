# Fusion EXTRUDE options

Done: preserve modern taperAngleOne and taperAngleTwo independently as taper_deg
and additive taper2_deg; emit taper/taper2, including an explicit zero on side two.
Legacy taperAngle remains the fallback. Unequal two-side distances retain their
existing distance/distance2 mapping. Modern negative extentDirection is preserved.
Unavailable evaluated taper values now refuse rather than silently becoming zero.

Existing supported mappings retained: profile-plane start, offset start, parallel
planar from-object start (evaluated start_offset); distance, symmetric (total
length), planar to-object (distance from start), evaluated face/vertex to-object,
through-all and two-sided through-all; centered thin walls with matching walls
on both axial sides. Existing tests/goldens cover these unchanged constructs.

Refused by name: nonparallel or unevaluated from-object planes; unknown start
kinds; mixed two-side extent kinds (diagnostic now includes BOTH extent names);
tapered through-all cuts; tapered two-sided through-all; noncenter thin walls
(unverified winding convention), unequal axial thin walls, invalid thickness.
No new C# construct: this is the Fusion Python reader and shared Rust emitter;
there is no C# add-in in this repository.

Fixture expectations: F20a–F20d are regression targets for two-side distance
exports; F37a–F37g for retained from-object start behavior; F51a–F51d for retained
both-through-all behavior; F63a–F63e/F64a–F64e retain centered-only thin-wall
support and named side refusals. No fixture score flip is claimed without a new
Fusion export and scorer run. Independent draft angles are covered synthetically.

Validation: solidcraft-cli 0.60.2 evaluated both new goldens successfully, each
one closed body (volumes 13564.256500783315 and 13597.174525019771 mm3).
Python AST parsing, schema JSON parsing and git diff --check passed.
Python pytest was submitted through buildq; rejected by its public-code CI policy.
Remaining: draft CI Python tests and Rust golden tests; Fusion source mass/face
comparison. No cargo or full local test suite was run.

## Shared changes

- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/models/extrude_two_tapers.json
- tests/models/extrude_two_tapers_zero.json
- tests/golden/extrude_two_tapers.solidcraft.json
- tests/golden/extrude_two_tapers_zero.solidcraft.json

Mirror these files byte-for-byte into Inventor. All schema changes are additive.
