# Pattern distance types

Fusion's `PatternDistanceType` applies to rectangular and path patterns.

| Fusion | Value | SolidCraft `distance1` / `distance2` |
| --- | --- | --- |
| Extent: the distance from the first copy to the last | 0 | `count_extent` with `extent1` / `extent2` |
| Spacing: the step between neighbours | 1 | `count_spacing` with `spacing1` / `spacing2` |

A path pattern is refused when its copies would run past the path's end. See
[Patterns on a path](#patterns-on-a-path).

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

A circular pattern is different. The `transform` of its elements gives a turn
that isn't where the copy is, so it never places one. Its faces do; see
[Circular patterns](#circular-patterns).

When both senses fit, as for a full turn, either is right. When neither fits, or
the positions can't be read, the pattern is refused with that reason. A pattern
on a construction axis is compared too when the transforms can be read, and
keeps the axis's stated direction otherwise.

### A direction or axis that can't be read

What Fusion gives may not be a line: a flat face, a round face, or nothing. The
`transform` of each instance then gives the direction or the axis:

- A direction is the line from the seed to an instance that is one step of the
  stated distance away.
- An axis is the line that one turned instance turned about. The stated angle
  and count give the step, and the faces then have to show the copies there.

The line, the count, and the stated distance (or angle) then say where every
instance should be. Each one must be there, to 1e-5 cm. Its rotation must match
to 1e-7. Faces alone don't show a direction or an axis. Otherwise the
pattern is refused, with what Fusion gave for the direction and what the
instances didn't show. An unreadable first direction with one instance does
nothing, so only the second one is exported.

A line whose two ends are the same point is still refused.

## Circular patterns

The stated axis, angle, and count say where SolidCraft puts each copy. We take
the seed's faces just before the pattern, and look for them at those places just
after it:

1. In the faces of the `patternElements`, or
2. in the new faces of the component's bodies.

Every copy needs every face, with the same surface type, area, and centroid, and
there can be no other copy. When the faces fit two ways that give different
shapes, such as for a seed centered on the axis, the pattern is refused.

A symmetric pattern is one SolidCraft pattern with `alignment` set to `center`.
We haven't confirmed whether Fusion's angle covers both sides or each one, nor
which side gets the odd copy of an even count, so the faces decide. A symmetric
full turn is a plain full turn.

Suppressed elements become SolidCraft's `skip`. The copies to skip are the ones
whose faces are missing, and there must be as many of them as Fusion says are
suppressed.

A plain pattern on a construction axis keeps the axis's stated direction when
Fusion gives no faces at all. A symmetric pattern, one with suppressed elements,
and one along an edge that has to show its direction are refused then.

These are refused by name:

- faces that aren't where the angle and count put the copies
- copies that Fusion gives no faces for, when they have to be shown
- faces that fit more than one direction
- a symmetric pattern of components, or one with suppressed elements
- a suppressed pattern step that would have to be shown

## Symmetric directions

A symmetric direction becomes two one-sided patterns that share the seed: five
instances are two patterns of three, one each way. The second is named after the
first, with "(opposite)" added. The step comes from the instances, because we
haven't confirmed whether a symmetric extent covers both sides or each one.

With an even count, one side has one instance more, and the instances show which
one. Two instances are a single one-sided pattern. An even count without an
instance at the seed is refused.

With a second direction, the two halves would repeat instances. The pattern is then one SolidCraft pattern.
Its `alignment` or `alignment2` is `center` for each symmetric direction.

These are refused by name:

- an even count whose instances don't show this
- a feature that repeats a symmetric pattern

## Suppressed elements

Suppressed elements of a rectangular pattern become SolidCraft's `skip`, a list of numbers. The
original is 1. The numbers then run through all instances of direction two before direction one takes a step.
In a grid of 3 by 4, the instance after one step of direction one and two steps of direction two is number
1 + 1 × 4 + 2 = 7. A pattern without a second direction is numbered along the first.
A direction with `alignment` set to `center` is numbered one step ahead, one behind, two ahead, and so on.

We haven't confirmed the order in which Fusion lists its elements, so neither its order nor its ids become
numbers. The copies to skip are the places without the seed's faces just after the pattern. The add-in looks
in the faces of the elements or in the new faces of the part. There must be as many as Fusion says are suppressed. Where the elements
state their positions, those have to be the same places.

Each half of a direction that is symmetric on its own skips its own copies, and a half without any copy left isn't written.
When the pattern repeats bodies, a skipped copy has an empty name in `body_names`.

These are refused by name:

- copies that Fusion gives no faces for, also in a linked design, whose timeline isn't rolled
- faces that aren't where the distance and direction put all but the suppressed copies
- a second direction of no length, because more than one element then stands in each place
- a pattern whose copies are all suppressed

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
  with several, or a pocket's floor without its walls; the reason says how many
  of its faces are selected
- a feature whose faces a later step changed
- a face that two features list as theirs, or that none does; the reason says how
  many faces have no maker, their surface types, and the features whose faces
  Fusion doesn't give
- a feature that makes a new body, or that isn't exported itself
- a path pattern of faces, and a pattern of faces in a linked design, whose
  timeline isn't rolled

SolidCraft 0.61 through 0.69.2 can't repeat faces that aren't a feature of their
own. Its development version accepts a point on each face as `faces` in
`solid.pattern.rectangular` and `solid.pattern.circular`. A script that used it
would fail in every released version, so we don't write it.

## Patterns on a path

One straight line gives a rectangular pattern, or two when it's symmetric. For
every other path, we work out where each copy belongs:

1. The pieces of the path are put end to end. Lines and arcs have an exact length.
   The length of a spline or an ellipse is integrated along its NURBS curve.
2. The copies stand at equal lengths along the path, counted from the start point.
   They keep their direction, or turn with the path, as Fusion states. Fusion measures
   the pattern's distance from the beginning of the path, not from the start point. With
   a start 2 cm along and a distance of 3 cm, the copies share the 1 cm between the two.
3. Every instance must be where one of these copies is, to 1e-5 cm. For copies that
   turn, the faces must be there.

Fusion turns a copy about the point of the path that is nearest to the original.
SolidCraft turns it about the start point. When these differ, or no copy fits for
another reason, we take the `transform` of each instance. The faces after the step must
stand exactly there too. Each copy is then a step of its own.

Fusion doesn't state which way the path runs, whether an extent covers both sides
of a symmetric pattern, or whether an extent all around a closed path leaves room
for the original. We try each, and the instances decide.

SolidCraft's Pattern on Path (`solid.pattern.path`) means the same by its start
point, its spacing, and its orientation, when the path is made of lines, arcs, and
circles of one sketch. We write that pattern then, and a symmetric one as two, one
each way. SolidCraft follows a spline or an ellipse along straight lines within
0.01 mm. So along these, and along model edges, each copy is a step of its own: a
rectangular pattern of two for a move, and a circular one for a turn. A note says so.

Suppressed copies are the ones whose faces are missing just after the step, and there
must be as many of them as Fusion says. Pattern on Path can't skip copies, so each of
the others is a step of its own then, on every kind of path.

These are refused by name:

- a path whose pieces don't meet in the order that Fusion lists them
- a start point or an orientation that Fusion doesn't give
- instances whose faces aren't where their `transform` puts them, or that Fusion doesn't
  show, when they aren't where the length along the path puts them either
- suppressed copies, when the faces don't show which ones they are

## Mirrors

A mirror of faces becomes a mirror of the features that made them, by the rules for
[patterns of faces](#patterns-of-faces). After the step, the part must have gained
the image of each picked face, and no other face like it.

A mirror of bodies and features together becomes two mirrors. The bodies go first
when the plane doesn't cut them and their copies stay separate. Otherwise the
finished bodies decide:

- When the plane cuts a body, each copy is compared with the image of its body just
  before the step and just after it. If it matches the finished body, the features go
  first. If it matches the body from before, the bodies go first, for cuts only.
- When the copies are joined, each body must have exactly twice its volume, with its
  center on the plane, and no other body may change. The features then add nothing, so
  only the mirror of the bodies is written. They must all join or all cut.

Anything else is refused with what didn't match.

## Probe

`scripts/probe-pattern-directions.py` builds one pattern of each kind in a new,
empty design. It writes what Fusion gives just before and just after each one.

`scripts/read-path-patterns.py` only reads the active design. It lists what Fusion
says about path patterns and mirrors.

`scripts/step-facts.py` does the same for path patterns, mirrors, and the other steps whose
facts are still open. Its first comment lists each case, and which answer proves the exporter right.

`scripts/design-facts.py` makes disposable synthetic designs for the joint cases listed in
`scripts/probe-joints.py` and for material, parameter, construction, group, view, selection,
configuration, and image questions. Set its output folder before running it in Fusion.
It writes `design-facts.json` and a short `design-facts.txt`. Both record member errors.
The text ends with a source assumption table. Creation calls are hypotheses until run in Fusion; a refused creation is
recorded rather than replaced with a different case. The table conservatively says "not shown":
raw member readings alone do not certify exporter coordinate spaces or motion signs.
A generated two-pixel PPM image tests image creation without an external asset; Fusion may
refuse that format. Configured-design creation may also be unavailable through the API.
Neither is evidence that the corresponding design data does not exist.
