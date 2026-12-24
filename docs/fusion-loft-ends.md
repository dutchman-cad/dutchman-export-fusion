# Lofts with a tangent or direction end

Such an end is exported only when the finished loft in Fusion proves it. Nothing about Fusion's tangency
weight is assumed.

## The two definitions

In SolidCraft, `P` is a corner of one section, `Q` is the corner of the other section that it pairs with, and
`n` is the normal of the section. The wall runs from `P` to `Q` for `t` from 0 to 1.

| Parameter of `solid.loft` | How the wall leaves `P` | Weight | Shape across |
| --- | --- | --- | --- |
| `continuity`: `g1` | `abs(Q - P) * n` | Always 1 | Cubic with two such ends, quadratic with one |
| `leave`: `angle`, `strength` | `Q - P` after a turn by `angle` and a scale by `strength` | `strength`, more than 0 but less than 3 | Cubic |

This is from SolidCraft's published source: `skin_ends.rs` for the lengths, `loft_sections.rs` for the pairs, and
`loft_shape.rs` for what the command passes on. `leave` can take the place of a weight only where one angle turns
every side onto the normal. That is so when all sides are straight and move out by the same distance.

What length Fusion measures its weight in is not known. No recorded case states it, so there is no factor
between the two weights.

## What is compared

1. The add-in reads both outlines just before the step. A tangent section's neighboring faces have to be square to it.
2. It works out the walls that SolidCraft would make with `g1`.
3. After the step, points all over those walls have to lie on the faces that Fusion made.
4. If they don't, it reads the lengths off an edge of Fusion's loft, states them as `leave`, and repeats the
   comparison with those walls.
5. If neither fits, the step is refused. The reason has the distance and, where an edge shows it, the length that
   Fusion used against SolidCraft's.

A point may be off by 0.001 mm at most, and by less on a small part: `0.0001 * area / outline length` of the
sections. A wall that is off by that much everywhere changes the volume of the loft by about 1e-4 of it, which is
what the check of the rebuilt body accepts. That check is unchanged.

## What is exported

- A tangent start, a tangent end, or both. The other end may be free.
- A direction end that leaves square to its section. The faces beside it don't matter.
- Two sections in parallel planes, each with one outline.
- The same outline moved without turning it, with lines, arcs, or a circle.
- Outlines with straight sides and as many corners, when it's certain which corners SolidCraft joins.
- A new body, or one that joins, cuts, or intersects.

## What is refused

| Case | Why |
| --- | --- |
| The faces beside a tangent section lean | SolidCraft's command leaves a section square to its plane only |
| A tangent section is a sketch profile, edges, or several faces | The faces it is tangent to can't be read |
| Arcs or circles that change size | SolidCraft gives each part of the outline a length of its own |
| Different numbers of sides, or very different outlines | It isn't proven which corners SolidCraft joins |
| More than two sections, or planes that aren't parallel | The walls can't be worked out with certainty |
| A center line, connectors, or at least three rails | SolidCraft takes no `g1` end with them |
| Two rails | SolidCraft takes them, but it isn't proven that it follows them as Fusion does |
| A direction end at another angle | The comparison refuses it, because only square ends are worked out |
| Smooth and point ends | They keep their own reason |

## What SolidCraft lacks

These parameters of `solid.loft` would allow more of these lofts:

1. **A weight for each `g1` end.** A number above 0 that multiplies the length `abs(Q - P)`. The kernel's
   `SkinEnd::Square` has it as `weight`, and the command always passes 1.
2. **One length for the whole section**, such as the distance between the planes, in place of `abs(Q - P)` at each
   corner. A loft between two circles on one axis then stays round. Now it doesn't, because the corners of the
   circle's control polygon are farther apart than its points.
3. **A lean for each `g1` end**, in degrees from square to the section, for walls that aren't square. The kernel's
   `SkinEnd::Drafted` has it as `angle`, and the command always passes 0.
4. **Connectors, and a center line, together with `g1`.**
