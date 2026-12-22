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

## Patterns of faces

A Fusion pattern can repeat selected faces instead of features or bodies. We
export a rectangular or circular one as a pattern of the features that made
those faces, when all of this holds just before the pattern:

1. Every selected face was made by one earlier extrude, revolve, sweep, loft, or
   hole in the same component that joins or cuts.
2. Every face those features have is selected.
3. Each feature's faces are the same as just after the feature: the same count,
   surface types, areas, and centroids. A later fillet, cut, or move changes them.
4. The instances just after the pattern are where the exported pattern puts them.
   This is checked for a construction axis too.

These are refused by name:

- a selection that is only part of a feature, such as one hole of a hole feature
  with several, or a pocket's floor without its walls
- a feature whose faces a later step changed
- a face that two features list as theirs, or that none does
- a feature that makes a new body, or that isn't exported itself
- a path pattern of faces, and a pattern of faces in a linked design, whose
  timeline isn't rolled

SolidCraft 0.61 through 0.69.2 can't repeat faces that aren't a feature of their
own. Its development version accepts a point on each face as `faces` in
`solid.pattern.rectangular` and `solid.pattern.circular`. A script that used it
would fail in every released version, so we don't write it.
