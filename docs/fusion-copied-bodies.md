# Copied bodies

Pasting a body in Fusion makes a `CopyPasteBody` step. Its new body has the faces and volume of its source
and stands in the same place, and the source stays as it was.

## Same component

The copy becomes a rectangular pattern with two instances at distance zero. The first instance is the
source, and the second is the copy under Fusion's name for it. The copy keeps following its source, as any
patterned body does.

## Another component

The source isn't part of the exported component, so the new body arrives as a stored body at that step.
The steps after it stay editable.

## Later steps

The copy and its source have the same faces in the same places, so a point no longer says which body a step
works on. After a copied body, a step is exported only when the model states its body by name:

- Extrudes, sweeps, lofts, and thickens that make a new body or name the bodies they work on.
- Fillets and drafts whose picks are all on one body, which is then written with them.
- Offset faces whose picks are all on one body, when that body shows the move just after the step.
- Combine, move, remove, and split, and mirrors and patterns of bodies.

Chamfers, holes, shells, cosmetic threads, and deleted faces are refused by name, because the model doesn't
state their body. So are revolved joins, cuts, and intersects, and extrudes that end on a
face. When the copy and its source are in the same component and only one body is left in it, a point is
enough again.

## Refused

A copy is refused by name when its source or new body isn't one solid body with a readable, unique name,
when the two differ in faces, volume, or place, when no exported step names the source, and in a linked
design, which can only be read at its end. `CutPasteBody` steps are refused too. As with any refused step,
the part then keeps its finished shape.
