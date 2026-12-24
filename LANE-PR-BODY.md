More joints of a Fusion assembly arrive in SolidCraft, and no joint should move a part from where Fusion shows it.

**These joints were skipped and now come over:**

- Ball joints that stand turned. The position they stand at counts as zero.
- Sliders and planar joints with an offset across their axis, and sliders along X or Y with a flip, an offset, or an angle.
- Hinges and cylindrical joints about the X or Y axis of their frame, or about a custom axis when its direction is certain.
- Pin-slot joints. They were skipped unless Fusion named the wrong axis for the slide.
- Joints on a flipped or turned joint origin, when the positive direction is certain.
- Hinges whose two sides are tilted, when Fusion states which axis they follow.
- Rigid joints whose frames don't fit, when Fusion shows the joint as healthy. They hold the parts where they stand.
- Locked joints, with limits that hold them in place.

**These are now left out with a sentence that says why:**

- Joints that Fusion shows as failed, and joints that stand past their own limits.
- The limits of ball joints. SolidCraft counts those angles another way, so the limits would stop other motions.
- Ball joints with an offset, and planar joints whose second slide has an uncertain direction.
- Contact sets and tangent relationships.

Motion links still don't come over. The model and the converter can state them now. What Fusion gives for the ratio and the direction has to be confirmed first. `scripts/probe-joints.py` reads it and changes nothing.

Written without building or running any test.
