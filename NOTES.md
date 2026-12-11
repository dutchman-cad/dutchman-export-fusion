Assembly joints

Done: additive assembly.joints records for rigid, revolute, slider, cylindrical,
pin_slot, planar and ball; point origins with explicit world x/z axes, offsets
(mm), angles (degrees), motion values and ordered limits. Fusion regular and
as-built joints emit joint.create and joint.as_built after component placement.
Only root-owned joints with top-level occurrence endpoints are supported.
Existing occurrence-only models remain valid. No Inventor extraction code changed.

Evidence: SolidCraft CLI 0.60.2 command registry exposes joint.origin,
joint.create, joint.as_built, joint.limits and assembly.constraint.create/edit.
The registry was captured under .lane/solidcraft-commands.json. All seven
requested joint types are explicitly accepted by joint.create.

Refused by source name: nested-component joints (world placement context missing),
root-component endpoints, suppressed joints, non-Z/custom motion axes,
JointOrigin references with independent offsets, standalone JointOrigins,
one-sided limits, rest limits, unsupported joint types, missing frame/limit data,
and as-built joints with nonzero motion (limits need rebasing). Missing or
suppressed endpoint occurrences and invalid frames also fail emission by name.
These cases must not be interpreted as successfully translated joints.
Explicit point frames preserve the exported pose; persistent face attachments
and source parameter expressions are not retained. Live Fusion validation of
axis conventions and motion-channel ordering remains required before claiming
source fidelity. No source fixture match is claimed from synthetic evaluations.

Inventor later-lane mapping

Mate: planar mating can use planar with normal offset; coaxial cylindrical mating
can use cylindrical; point mating can use ball. Select from actual geometry and
remaining degrees of freedom, not the constraint name alone.
Flush: planar with aligned normals (flip true), preserving offset.
Insert: revolute for coaxial seating; rigid only when rotation is explicitly locked.
Angle: needs the CLI angle relation, outside this seven-type shared enum; refuse
until an additive relation kind preserves its orientation/solution choice.
Tangent: no exact mapping to these seven joint types; refuse by name. Do not
replace tangency with a rigid joint. Multiple Inventor constraints must be
combined without discarding their independent restrictions.

Fixture expectations

No published fixture ID is expected to flip solely from this lane with confidence.
Fusion F47a/F47b/F47c report Occurrence plus AssemblyConstraintSet failures; that
constraint-set extractor is outside this Fusion Joint/AsBuiltJoint mapping.
Inventor A01a-e, A02a-b, A03a-b, A04a-b, A05a-b, A06a-b, A07a-b,
A09a-b and A10a-b still need Inventor assembly/constraint extraction. Synthetic
joint_* models cover all seven types and both modes, not published fixture IDs.

Validation

Passed: 14 joint_* goldens evaluated directly with released CLI 0.60.2, including
finite limits and regular-joint offset 2 mm / angle 15 degrees; cargo fmt;
git diff --check; Python syntax parsing.
Pending: targeted Python tests queued as buildq dutchman job
1796962491.154966-810a0b29 (8 waiting when submitted). Rust golden equality and
refusal tests await CI; no cargo build/test ran on fleet. Live Fusion source
fixture mass/face scoring and channel convention checks remain pending.

Shared changes
- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/golden/joint_ball.solidcraft.json
- tests/golden/joint_ball_as_built.solidcraft.json
- tests/golden/joint_cylindrical.solidcraft.json
- tests/golden/joint_cylindrical_as_built.solidcraft.json
- tests/golden/joint_pin_slot.solidcraft.json
- tests/golden/joint_pin_slot_as_built.solidcraft.json
- tests/golden/joint_planar.solidcraft.json
- tests/golden/joint_planar_as_built.solidcraft.json
- tests/golden/joint_revolute.solidcraft.json
- tests/golden/joint_revolute_as_built.solidcraft.json
- tests/golden/joint_rigid.solidcraft.json
- tests/golden/joint_rigid_as_built.solidcraft.json
- tests/golden/joint_slider.solidcraft.json
- tests/golden/joint_slider_as_built.solidcraft.json
- tests/models/joint_ball.json
- tests/models/joint_ball_as_built.json
- tests/models/joint_cylindrical.json
- tests/models/joint_cylindrical_as_built.json
- tests/models/joint_pin_slot.json
- tests/models/joint_pin_slot_as_built.json
- tests/models/joint_planar.json
- tests/models/joint_planar_as_built.json
- tests/models/joint_revolute.json
- tests/models/joint_revolute_as_built.json
- tests/models/joint_rigid.json
- tests/models/joint_rigid_as_built.json
- tests/models/joint_slider.json
- tests/models/joint_slider_as_built.json
