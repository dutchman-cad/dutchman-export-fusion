# Notes

## Assembly joints (Fusion)

- **Joint Origin**: the frame is the origin's JointGeometry (point and axes) moved by its offsetX/Y/Z
  along those axes. Joints that reference an origin use that frame. A Joint Origin timeline entry in a
  part makes no geometry and is skipped. A Joint Origin with a flip or angle cannot be derived exactly,
  so it is still refused by name.
- **Slider direction**: X or Y slide directions rotate the frame on both sides so the slide axis is the
  frame's Z (X: x'=y, z'=x; Y: x'=z, z'=y); limits and value are kept. Custom directions, and X/Y
  sliders with a nonzero joint offset or angle (those act about the original Z), are still refused.
- **Grounded**: a nested occurrence is exported as not grounded without reading `isGrounded`, which
  Fusion rejects for sub-component occurrences; only a top-level occurrence carries the flag.

No shared emitter, schema or golden changed.
