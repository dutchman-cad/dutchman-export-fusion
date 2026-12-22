# Assemblies and linked components

Linked components from other designs export with their own features. Nested links
are included, and repeated placements share one component document. Each linked
design's timeline is read once, with features assigned to their owning components.

Only the host timeline is rolled back during extraction. External features are read
at the end of their own timeline; the exporter never changes an external marker.
When an external timeline is unavailable the export keeps its bodies. A message
names the component: open that design once and export again.

## Joints inside a component

The model lists joints for the top design only, with each side naming one placed part
and giving its frame in the top design's space. A part document can't hold a joint, so a
joint inside a component is exported once for each placement of the component.

Fusion lists such a joint once, on the component, but states it in the top design's space:
the occurrence chain of each side starts at the top and runs through one placement of the
component, and the frames are where that placement puts them. The longest start of the
chain that is a placement of the component is the one the joint was read through. The
inverse of that placement brings both frames back into the component's space, and each
placement then moves them to where it stands. Nested placements are multiplied from the
top down.

If the chains name no placement of the component, the joint is read as already being in
the component's space, but only when its origins lie on the named parts that way and not
when read in the top design's space. Otherwise it is skipped.

The exported name is the path of the placement and then the joint's name, for example
`Frame:2/Hinge`. A number is added if that name is already taken.

A joint in a component is skipped with a note that says which of these applies:

- **mirrored placement**: the component, one above it, or the part on one side is mirrored.
- **missing occurrence**: a side has no occurrence, or names one that isn't there. Fusion
  gives no occurrence for a side on the component's own geometry.
- **cannot be tied to one placed part**: a side is a subassembly without geometry of its
  own, or two occurrences share one name.
- **suppressed placement**: the component or the part on one side is suppressed.
- **placement was not exported**: the transform or component could not be read; the reason
  is included.
- **its sides name different placements of the component**: the two chains run through
  different placements, or only one of them names a placement.
- **it names no placement of its component**: the frames can't be shown to be in the
  component's space, as described above.
- **its frames come from joint origins only**: nothing confirms which space they are in.
  This applies only when the placement the joint was read through moves the component.

When the placement a joint was read through is mirrored, suppressed, or not exported, the
joint is skipped for every placement.

A side on a subassembly that has geometry of its own is tied to that geometry.

A joint of the top design names the full path of each side too, so a part inside a
subassembly is found. The reasons above for a side apply to it as well.

## Rigid joints whose axes aren't parallel

SolidCraft solves a joint again when it opens the design, so a joint must state where the
parts really stand. The axis Fusion reports for a side of a rigid joint isn't always the
axis the joint aligned. A rigid joint only holds its parts in place, so when both origins
are at the same point (to 0.001 mm) and there is no offset or angle, both sides are written
with the frame of the second occurrence. Solving the joint then moves nothing.

Any other joint with axes that aren't parallel, or a rigid one with its origins apart, is
skipped with "joint axes are not parallel where the parts stand".
