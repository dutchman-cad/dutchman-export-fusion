## What changes for a user

- **Chamfer corners:** where three edges of one equal-distance chamfer meet square to each other at
  Fusion's default corner, the small flat now comes over too, as a corner cut before the chamfer. On a
  block of 40 x 30 x 20 mm with 3 mm chamfers, the calculated volume is Fusion's 23,613.0 mm3. Without the
  flat it's 23,615.25 mm3. At any other corner of three or more edges, the note about the missing flat stays.
- **Blended corners:** a chamfer with this corner is exported when no more than two of its edges meet at
  a point. It was refused.
- **Shells:** a shell that opens a face running smoothly into a face that stays is refused with that
  reason, and the body is stored as it is. SolidCraft makes another shape there.
- **Refused fillets:** when SolidCraft refuses a fillet with constant radii, the export tries it as two
  steps, the edges that go in before those that stick out, and then as one step for each edge set. A way is
  kept only when the finished bodies match Fusion's volume, area, and box. The report names the new steps.

The corner cut and the second ways for fillets also work when Fusion doesn't give the picked edges and they're
worked out from the shape. The flat then has to stand in the finished shape where the cut puts it.

## How it works

A row in `model.json` can have `other_ways`. The converter tries them before the versions of the whole part
that Offset Face and Move Face use, in the same loop and with the same comparison. If a SolidCraft version
refuses `solid.vertex_chamfer` or makes another shape with it, the plain chamfer is used, with today's note.

## Not tested yet

- Nothing was compiled, and no test was run, neither the old ones nor the new ones.
- The corner cut followed by the three edge chamfers was not built in SolidCraft.
- The second ways for fillets were not tried on a fillet that SolidCraft really refuses.
- The smooth shell opening was not checked again in Fusion.
