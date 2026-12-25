# Lofts: which corners they join, and how their ends leave

A loft with a tangent or direction end is exported only when the finished loft in Fusion proves it. So is a loft
with plain ends between straight-sided sections that aren't parallel. Nothing about Fusion's tangency weight is
assumed.

## What SolidCraft does

These rules are from SolidCraft's published source at commit `fbe15b6`. Line numbers are of that version.

| Rule | Where |
| --- | --- |
| Neither the first corner of a sketch nor its direction counts. The cheapest pairing round both outlines is taken, from any start. | `loft_sections.rs` 1891 (`best_walk`), 1881 (`better`) |
| Both outlines are moved to their centers and scaled to the area 1. | `loft_sections.rs` 1013 (`Frame::new`) |
| They are compared in one frame: the first plane's x axis, carried to the next plane by the least turn between the normals. | `loft_sections.rs` 354 (`carried`), 4061 to 4099 (`match_runs`) |
| A section runs the other way round when its normal and the one before point to opposite sides of the step between the centers. | `plane_height.rs` 73 (`faces_back`) |
| A pair costs its distance and half of what the directions of the sides differ (1 - cos). A corner left alone costs 0.1 on top. | `loft_sections.rs` 1392, 1412, and 95 to 99 |
| Two sections are always built in one order, whichever comes first. | `build.rs` 1674 (`loft_reversed`) |
| `connectors` pin pairs. Each names a curve and a place on it from 0 to 1. At most 64, one point on each section. | `features.rs` 162 and 9844 |
| `connectors` are refused beside a `continuity` above g0. They aren't refused beside `leave`. | `loft_shape.rs` 35 (`ends`) |
| `leave` is refused beside a `continuity` above g0. | `loft_shape.rs` 35 (`ends`) |
| A g1 end leaves along its own section's normal, on the side of the other section's center. | `skin_ends.rs` 284 (`end_tangents_of`) |
| Its length at each corner is the distance to the corner that it pairs with. The command always passes the weight 1. | `skin_ends.rs` 1053 (`skin_with_end_tangents`), `loft_shape.rs` 35 |
| `leave` turns the straight way at each corner outward by `angle` and scales it by `strength`. | `skin_ends.rs` 1468 (`skin_leaving`), 1689 (`turned_field`) |
| `angle` is within 85 degrees either way, and `strength` is above 0 and below 3. | `features.rs` 9890 (`loft_leave_form`) |

The files are under `solidcore/crates` (`loft_sections.rs` in `solidcore-sweep`, `skin_ends.rs`, and
`plane_height.rs` in `solidcore-kernel`), `crates/kernel-solidcore/src` (`loft_shape.rs` and `build.rs`), and
`crates/engine/src/cmd` (`features.rs`).

`P` is a corner of one section, `Q` is the corner of the other section that it pairs with, and `n` is the normal of
the section. The wall runs from `P` to `Q` for `t` from 0 to 1.

| Parameter of `solid.loft` | How the wall leaves `P` | Weight | Shape across |
| --- | --- | --- | --- |
| None | `Q - P` | None | Straight |
| `continuity`: `g1` | `abs(Q - P) * n` | Always 1 | Cubic with two such ends, quadratic with one |
| `leave`: `angle`, `strength` | `Q - P` after a turn by `angle` and a scale by `strength` | `strength`, more than 0 but less than 3 | Cubic |

None of this needs parallel planes. Each end has its own normal.

What length Fusion measures its weight in is not known. No recorded case states it, so there is no factor
between the two weights.

## What is compared

1. The add-in reads both outlines just before the step, and works out which corners SolidCraft joins. That counts as
   certain only when each corner costs less with its partner than with any other corner and than alone.
2. After the step, points all over SolidCraft's walls have to lie on the faces that Fusion made. With a tangent or
   direction end, those are the walls with `g1`.
3. If they don't, it reads from Fusion's edges which corners they join, and how the most bent one leaves both
   sections. It states that as `leave`, with connectors when the corners aren't SolidCraft's own choice, and repeats
   the comparison with those walls.
4. If neither fits, the step is refused. The reason has the first pair of corners that differs, or the distance, and
   the angle by which an end leans.

A loft with two plain ends has straight edges, so only its pairs can differ. Where Fusion joins other corners than
SolidCraft would, the step gets a connector at each corner. Between sections that aren't parallel, a loft whose pairs
aren't shown is refused. Between parallel ones it goes on as before, and only the connectors are new.

A point may be off by 0.001 mm at most, and by less on a small part: `0.0001 * area / outline length` of the
sections. When the planes aren't parallel, that is multiplied by how far the center rises off its section, divided by
the longest way between two corners. A wall that is off by that much everywhere changes the volume of the loft by
about 1e-4 of it, which is what the check of the rebuilt body accepts. That check is unchanged.

## What is exported

- A tangent start, a tangent end, or both. The other end may be free.
- A direction end. The faces beside it don't matter.
- A leaning end whose walls all come from one angle and strength. That is so when all sides are straight and
  ask for the same turn, such as a frustum whose sides all leave at one angle.
- Two sections with one outline each. Their planes may be parallel or stand at an angle to each other.
- The same outline moved without turning it, with lines, arcs, or a circle, in parallel planes.
- Outlines with straight sides and as many corners, when it's certain which corners SolidCraft joins, or when
  connectors can state it.
- A new body, or one that joins, cuts, or intersects.

## What is refused

A shaped end is a tangent or direction end.

| Case | Why |
| --- | --- |
| An end that leans by another angle at each wall | SolidCraft's command has one angle for the whole section |
| Corners that differ from SolidCraft's, with an end that is square to its section | The command takes no connectors with such an end |
| The center of one section lies in the plane of the other one | It isn't certain which way SolidCraft leaves that section |
| A tangent section is a sketch profile, edges, or several faces | The faces it is tangent to can't be read |
| A shaped end on arcs or circles that change size or stand at an angle to the other section | SolidCraft gives each part of the outline a length of its own |
| A shaped end between different numbers of sides | It isn't proven which corners SolidCraft joins |
| A shaped end on more than two sections | The walls can't be worked out with certainty |
| A shaped end with a center line, connectors, or at least three rails | SolidCraft takes no `g1` end with them |
| A shaped end with two rails | SolidCraft takes them, but it isn't proven that it follows them as Fusion does |
| Smooth and point ends | They keep their own reason |

A loft with plain ends and arcs, circles, splines, or different numbers of sides isn't compared here. It's exported as
before, and the check of the rebuilt body decides.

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
