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

Fusion lists such a joint once, on the component, seen through one placement of it. The
occurrence chain of each side starts at the top and runs through that placement: it is the
longest start of the chain that is a placement of the component. The joint's origins are in
the top design's space, but each side's axes are in its part's space. We turn both axes by that part's placement,
including joints of the top design. JointOrigin offsets follow those turned axes.

### The position in each placement

A joint's position belongs to a placement, not to the component. When a component is placed
twice and its hinge is turned, only the parts of one placement move.

- **Parts:** each part stands where the top design's list of all occurrences has it.
- **Frames:** each side's frame stays on its own part, so it moves with that part from the
  placement the joint was read through to the other one.
- **Position:** the difference between the two placements gives the joint's position for
  revolute, slider, cylindrical, and planar joints. The top design's list of all joints also
  has an entry for each placement. If exactly one entry has the same joint type and the same
  full chains on both sides, its values are used. They must agree with the parts to
  0.0001 mm and 0.001 degrees, and so must its origins.
- **Whole turns:** without such an entry, the parts show an angle only up to whole turns. The
  one inside the joint's limits is used.
- **As-built joints:** only the parts are used. Fusion's list repeats the first placement in
  place of the second. An as-built joint is exported where it is at rest.

If the chains name no placement of the component, the joint is read as already being in
the component's space, but only when its origins lie on the named parts that way and not
when read in the top design's space, and only when the component stands in one place.
Otherwise it is skipped.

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
  component's space, or the component stands in more than one place.
- **joint position does not match where the parts stand**: the parts differ between two
  placements in a way this joint can't make, or the entry for this placement doesn't fit them.
- **deep geometry axes are not confirmed**, **as-built geometry owner is unavailable**, or
  **JointOrigin component axes are not confirmed**: the possible owners give different axes.
  We accept these cases when both readings agree, and keep rigid joints at their placed position.

- **can't be derived from its parts**: a ball or pin-slot joint stands differently in this
  placement than in the one it was read through.
- **its parts stand outside the joint's limits**, or **its limits allow more than one turn**:
  no whole turn, or more than one, fits the limits.
- **Fusion doesn't list where the part stands**: the list of all occurrences has no single
  matrix for a part.
- **as-built joint with nonzero motion**: it is away from rest in this placement. Placements
  where it is at rest are still exported.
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
