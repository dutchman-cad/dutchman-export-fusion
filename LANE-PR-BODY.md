The export now keeps what belongs to a design besides its shape.

**What comes over now**

- The part number and description of each part and of the design.
- The physical material of each solid body, with its density, so SolidCraft can work out the mass.
- The comments, favorite marks, and order of parameters, and text parameters that are one plain text.
- Construction planes, axes, and points with their names. A plane offset from an origin plane or from another construction plane still follows it. The others stand where Fusion shows them.
- Timeline groups, for each part of an assembly.
- The design's length unit, your own named views, and your selection sets.
- The light bulbs of hidden surface bodies, construction items, and the Bodies and Construction folders.

**What is named in the export list instead**

- The other configurations of a design. Only the active one is exported.
- Canvases and decals, now also in a design without a timeline.
- A material without a certain density.
- Entries of a selection set that SolidCraft can't be told by name, such as sketches and components.
- The part number and description of a subassembly without a body of its own.

None of this changes a shape or decides how a part is written. When SolidCraft refuses one of these commands, the export takes it out, says so, and builds the design again.

**Not tested yet**

The code and its tests haven't been run. Several property names are assumed from Fusion's naming and haven't been checked in Fusion. A property that doesn't exist is skipped without a note.
