More patterns and mirrors from Fusion now arrive in SolidCraft as steps you can edit, instead of as a finished shape.

## What changes for you

- **Pattern on Path** works along arcs, circles, ellipses, splines, model edges, and paths of several pieces. It can be symmetric, and its copies can turn with the path.
- **Mirror of faces** works when you picked all the faces of one or more earlier features.
- **Mirror of bodies and features together** also works when the plane cuts a body, or when the copies are joined, if the finished bodies show which was mirrored first.
- **Rectangular Pattern** can be symmetric in both directions.

Along a spline, an ellipse, or a model edge, each copy is a step of its own, because SolidCraft has no exact pattern there. The export list says so.

## When a step is still refused

The add-in compares every copy with where Fusion shows it. If one doesn't fit, the step is refused, and the export list says what didn't match. Copies that turn along a path that isn't flat are refused too, and so are copies that turn on a corner of the path.

## Not proven yet

This is a draft. Nothing was built and no test was run. `scripts/read-path-patterns.py` reads the facts from Fusion that the code assumes.
