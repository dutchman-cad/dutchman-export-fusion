# Planar joints

Suppressed regular and as-built joints are skipped before reading motion or
frames, including nested-component joints, with an Info note in warnings.
Existing planar mapping retains endpoint frames, two slide-limit channels in
millimeters, rotation limits in degrees, joint position, flip, offset, and angle.
Root-component endpoints now refuse explicitly: root-local origin frames are
not mapped yet. JointOrigin offsets, non-Z directions, one-sided limits, rest
limits, and nonzero as-built positions retain named refusals.

Unverified against the live Fusion API: origin, primaryAxisVector,
secondaryAxisVector, primarySlideLimits, secondarySlideLimits,
primarySlideValue, secondarySlideValue, rotationLimits, rotationValue, offset,
and angle. Required members are read defensively and missing values refuse by
member name. Live frame-space and offset semantics still need validation.
No shared emitter changes; no Inventor port is required.

Validation: Oxford comma check passed (zero missing commas); git diff --check
passed. The pytest job was refused by buildq's public-code CI policy.
The full Python acceptance run remains pending in draft GitHub CI.
