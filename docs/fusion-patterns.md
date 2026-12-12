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
