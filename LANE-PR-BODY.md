# Compare places, names, colors, joints, and what is shown with Fusion

`check.py` compared the volume, area, and box of each body. A design could pass with a component in the wrong place, a wrong color, or a missing joint. It now finds these too.

- **Places:** position and turn of every component, also one without a body. Missing, extra, and moved ones are named.
- **Names:** of components and bodies. A number for a name that is taken, as in "Lid (2)", is no difference.
- **Colors:** of bodies and single faces, and how see-through they are.
- **Joints:** kind, the two parts, axis, and limits. A joint that was left out has to be named in the export's notes.
- **Shown or hidden:** bodies, sketches, and construction planes.

`results.csv` has a new column for each: `yes`, `no` with what is wrong, or `not compared` with the reason. Older tables still work with `--before`. `check.py one` prints the same in plain words, and its new `--all` prints every line. It now also exits with 1 when only one of these is wrong.

The comparison of the bodies is as strict as before. One mistake in it is fixed: surface bodies were always reported as extra or missing.

## Not compared

- Whether Fusion shows its construction planes, axes, and points. The export doesn't say it.
- The direction in which a pin-slot or planar joint slides. SolidCraft doesn't print it.
- The place of a colored face that came with an imported file. SolidCraft gives only its number.

## Not tested yet

The code and its tests were written without running them.
