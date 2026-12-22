# Moved faces

Fusion's API returns a Move with a face selection as a plain `Feature`. It names the moved faces,
but only just after the step, and gives no distance or direction. The timeline name can be
translated or changed, so the exporter doesn't use it.

## How the move is read

1. Read every face of the component just after the step and just before it, and pair them by body
   and `tempId`. A moved face keeps its `tempId`.
2. Solve one vector that explains every named face. A plane shows the part along its normal, a
   cylinder the part across its axis, and a cone the full shift of its tip. A surface without such
   numbers must keep its size and shift as a whole.
3. Check every other face. It may only be extended or trimmed on its own surface.

Planes that all contain one direction leave the vector open in that direction. The exporter takes
the shortest vector that fits. A plane that moves along itself is the same plane, so every vector
that fits gives the same surfaces, and so the same solid.

## How it is exported

SolidCraft's `solid.offset_face` moves faces along their outward normals by one distance. For a
plane with the outward normal n and the move v, that distance is n · v. The same holds for a cone
that moves along its axis. A face that slides on its own surface needs no offset.

Faces with different distances take one offset each. The solid between two offsets has to exist, so
the parts of the solid they change must not touch. For example, a post with a 0.3 mm chamfer whose
top and chamfer move down by 4 mm needs 4 mm for the top and 2.83 mm for the chamfer. Offsetting
the top first would remove the chamfer.

## What is refused

- Faces that were turned, or that changed their radius or angle.
- Cylinders moved across their axis, cones moved in any way but along it, and moved spheres, tori, and freeform faces.
- Faces that need different offsets and touch, pass each other, or lie beside curved faces that don't
  run along the move.
- A step where a face that wasn't selected left its surface, appeared, or disappeared.
- Any other plain `Feature`, and any in a linked design, whose timeline is never rolled.

`solid.transform_face` can move or turn any face, but only one face per step, so it has the same
problem between steps. The neutral model has no kind for it.
