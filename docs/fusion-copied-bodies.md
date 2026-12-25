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

## Copies made by a move

A Move/Copy with Create Copy on leaves its bodies where they are and makes one more of each. It becomes one
move with `copy`, the matrix of the step, and the names of the new bodies in the order of their sources. Every
face of a copy has to be where the matrix puts the source's face, and the source has to be the same after the
step. No other body may come or go. This also proves the matrix, however the move was defined.

A copy that isn't moved at all stands in its source, so the limits under [Later steps](#later-steps) hold for it too.

## Cut and paste

A `CutPasteBody` step is read from the part's bodies just before and after it:

- Within one component the body stays in its place and gets the new name, so the step only renames it.
- When the body goes to another component, its old part removes it. The new part gets it as a stored
  body, and a note in each names the other component where Fusion states it. The steps after it stay editable.
- When every body of the part is the same after the step, nothing is written, with a note.

## Later steps

The copy and its source have the same faces in the same places, so a point no longer says which body a step
works on. After a copied body, a step is exported only when the model states its body by name:

- Extrudes, sweeps, lofts, and thickens that make a new body or name the bodies they work on.
- Fillets and drafts whose picks are all on one body, which is then written with them.
- Combine, move, remove, and split, and mirrors and patterns of bodies.

Chamfers, holes, shells, offset faces, cosmetic threads, and deleted faces are refused by name, because the
model has no field for their body. So are revolved joins, cuts, and intersects, and extrudes that end on a
face. When the copy and its source are in the same component and only one body is left in it, a point is
enough again.

## Refused

A copy is refused by name when its source or new body isn't one solid body with a readable, unique name,
when the two differ in faces, volume, or place, when no exported step names the source, and in a linked
design, which can only be read at its end.

A move that copies, or a cut and paste, is refused when two bodies fit one place, when a body changes that should
stay, and in a linked design. A surface body that is pasted into another component is refused, because only solids
can be stored. A copy made by a move can be a surface body. As with any refused step,
the part then keeps its finished shape.
