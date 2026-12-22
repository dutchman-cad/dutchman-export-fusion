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
and giving its frame in the top design's space. A part document can't hold a joint. So a
joint inside a component is read once, in that component's space, and exported once for
each placement of the component. Nested placements are multiplied from the top down.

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

A side on a subassembly that has geometry of its own is tied to that geometry.
