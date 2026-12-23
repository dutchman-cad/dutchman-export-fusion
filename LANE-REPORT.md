Offset Face with tangent rounds that slide along a slanted neighbor

- Cause: your reading holds. In the stored shape the rounds lie between flat faces at 61.000 degrees; 1/sin = 1.14335 gives 0.1429 mm for 0.125 mm and 1.1434 mm for 1 mm.
- Changed: addin/extract/face_moves.py (`_slid`). A round of unchanged radius with exactly one pushed flat neighbor and an unmoved flat one is accepted when its axis is within 0.0001 mm of where both planes, read before and after, put it. Only the pushed face is exported. The volume, box, and far-face checks still run. It also applies to plain Feature steps, which share this code. CHANGELOG and docs/fusion-steps.md are updated; no Rust changed.
- NOT solved: only 2 of the 6 steps (OffsetFaces12 and 13) fit this rule. OffsetFaces7, 8, 10, and 11 also push a cylinder, and a second round between that cylinder and an unmoved flat face slides 0.1381 or 0.1376 mm. They stay refused, so the part still loses its steps up to OffsetFaces11.
- That second kind is exact too: the round's axis keeps its distance from the flat face and stands at the sum of both radii (7.25 mm at the end) from the cylinder's axis. 7.0 to 7.125 gives 0.1381, 7.125 to 7.25 gives 0.1376. It's outside the brief's rule, so it isn't built.
- Decision needed: extend the rule to a pushed cylinder beside an unmoved flat face? That is what makes this part's steps editable.
- Unproven: the real steps weren't replayed. The export holds only the shape after OffsetFaces13, not the faces around each step. That SolidCraft slides the round the same way when it offsets the flat face wasn't run either.
- Tests: the new acceptance tests (30, 60, and 120 degrees) fail without the change. Refused: axis off by 0.001 mm, both neighbors pushed, a changed radius, and a wrong volume.
