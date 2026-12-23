# Exports that do not rebuild yet

These real exports fail the check today, so they are not in this folder. Add each one when its
fault is fixed, and take its line out.

- `mirror-body-joined`: Fusion joins the mirrored body to the original, but the export doesn't say so, and SolidCraft keeps two bodies.
- `offset-fillet-face`: Fusion also moves the two flat faces that the fillet touches, but the export names only the fillet's face.
- `hole-tapped`: the export gives the hole the nominal 8.5 mm drill size, but Fusion cuts this M10 thread at about 8.526 mm.
- `sweep-guide`: it is kept as stored geometry, and the round end in Fusion's STEP text is a spline whose area is 0.014% too small, more than the 0.01% that the check allows.
- `thicken-surface`: it is kept as stored geometry together with its surface body, which isn't a solid, so the whole step is left out and nothing is built.
