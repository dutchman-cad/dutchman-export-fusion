# Slider joints

Slider X/Y directions now use cyclic, right-handed permutations of both joint
frames so SolidCraft's Z travel follows the requested local axis. Signed travel
values and two-sided limits retain their cm-to-mm conversion. Z sliders retain
the existing mapping. The shared emitter is unchanged; no Inventor port is needed.

Custom directions retain a precise refusal: their coordinate mapping has not
been verified. Non-Z sliders with a flip, origin offset, or angle also refuse,
because applying these adjustments after permuting the frame changes their
meaning. JointOrigin references, one-sided limits, rest limits, and nonzero
as-built travel retain their existing refusals.

Unverified: Fusion's live slideDirection enum and joint geometry coordinate
conventions were not exercised in Fusion. Missing slideDirection is handled
with a named refusal. No custom-vector API member is assumed. SolidCraft 0.61
is not installed on this lane, so runtime assembly-command validation remains
pending; the emitter's joint.create/joint.as_built path already accepts frames
and slider limits. Synthetic tests cover both endpoints and rotated frames.

Checks: Python syntax parsing, the Oxford comma checker (zero missing commas),
and git diff --check passed. The requested pytest run was submitted to buildq,
which refused public-code testing in favor of draft GitHub CI. The full Python
suite therefore remains pending in CI.
