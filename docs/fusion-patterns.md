# Pattern distance types

Fusion's `PatternDistanceType` applies to rectangular and path patterns.

| Fusion | Value | SolidCraft `distance1` / `distance2` |
| --- | --- | --- |
| Extent: the distance from the first copy to the last | 0 | `count_extent` with `extent1` / `extent2` |
| Spacing: the step between neighbours | 1 | `count_spacing` with `spacing1` / `spacing2` |

A path pattern is exported only along one straight path, and is refused when
its copies would run past the path's end.

The F05b discrepancy first appears at the rectangular pattern. Correcting
the distance mode brings its released CLI 0.60.1 volume within 0.001 mm³
of the supplied Fusion result. Synthetic fake-object tests cover both modes
for rectangular and path patterns.

## Direction and sense

A rectangular pattern follows a straight edge, a sketch line, or a construction
axis. A circular pattern turns about one of those, or about the center and
normal of a circular or arc edge.

An edge fixes the line but not which way the pattern runs along it. So we read
the pattern's instances with the timeline just after the pattern, and compare
both senses with them:

1. The `transform` of each `patternElements` item gives its position relative
   to the seed. All instances must match, in any order.
2. When Fusion gives no transforms, the elements' faces must be exactly the
   seed's faces moved to each instance: same surface type, area, and centroid.

When both senses fit, as for a full turn, either is right. When neither fits, or
the positions can't be read, the pattern is refused with that reason. A pattern
on a construction axis is compared too when the transforms can be read, and
keeps the axis's stated direction otherwise.

## Symmetric directions

An odd count becomes two one-sided patterns that share the seed: five instances
are two patterns of three, one each way. The second is named after the first,
with "(opposite)" added. The step comes from the instances, because Fusion's
API doesn't say whether a symmetric extent covers both sides or each one.

These are refused by name:

- an even count
- a symmetric direction together with a second direction
- symmetry in a circular pattern
- symmetry in a path pattern
- suppressed elements
- a feature that repeats a symmetric pattern
