# Two-offsets width edge flanges

A Fusion edge flange whose width is set by two offsets from the ends of its edge exports as
SolidCraft's `sheet.flange` with `start_setback` and `end_setback`. The flange and its bend
are then as wide as the edge length minus both offsets.

## Where the offsets come from

The add-in does not read the offsets from the Fusion definition. With the timeline just after
the flange, it takes the bend's cylinder faces (the inner and outer radius, parallel to the
edge) and measures the stretch of the edge they cover. The two setbacks are what is left at
each end, so no assumption about how Fusion names, orders, or signs its offsets is needed.

## Which end is the start

SolidCraft measures `start_setback` from the end of the edge met first walking along it with
the sheet on the left, seen from the side the base flange's thickness grew to. The picked face
(top or bottom) and the flange's `flip` do not change it. With equal offsets the direction does
not matter. With unequal offsets the add-in needs the growth direction, which it knows for an
edge on a plate face of an exported base flange, along a line of its sketch.

`scripts/measure-flange-setbacks.py` checks the convention on a 40 x 30 x 2 mm sheet with
setbacks of 5 and 12 mm: 288 cases over six sketch planes, both base flange sides, four edges,
both faces, two angle/position pairs (plus a repeat on a sheet with an earlier flange). Each flange
covers exactly the stretch between the setbacks, and the added volume matches width times
cross section (90 degrees, inside: 13.4248 mm² per mm of width) within 1e-6. It passes on
SolidCraft 0.61.0 and 0.62.0.

The mapping has been checked with synthetic SolidCraft runs and stand-in Fusion objects, not
against a body exported from Fusion.

## Refusals

Each of these is not supported yet and is reported with the feature's name:

- symmetric and two-sided widths;
- unequal offsets on an edge that is not on the outline of a base flange (for example the far
  edge of another flange, or a contour flange's sheet);
- different offsets on different edges of one flange feature (`sheet.flange` has one pair of
  setbacks for all its edges);
- a two-offsets width on edges that meet at a corner;
- a bend relief other than Tear;
- bend faces that do not give a single stretch within the edge.

## Straight relief: F54c comparison (0.61.0 and 0.62.0)

Straight (`reliefShape=0`) remains **not supported yet** for a two-offsets
flange. The refusal names the feature and Straight option. It covers rules and
feature overrides. No approximation is exported.

Our F54c recipe uses a 100 x 60 x 2 base, R=1, an Inside 90-degree bend,
Outer Faces height 20, and a flange spanning x=20..70 on y=60. Fusion makes
two rectangular through-slots outside that span: x=20-W..20 and
x=70..70+W, y=60-(T+R)-D..60. Each removes W*(T+R+D)*T.

Both released CLI schemas list rectangular, obround, and tear bend reliefs
with `relief_width` and `relief_depth` on `sheet.manage_rules`. `sheet.flange`
explicitly refuses these dimensions as direct parameters. The schema calls
depth only “Bend relief depth”; it does not specify its datum. The diagnostic
base-rule control establishes the datum for this recipe:

`SolidCraft depth = Fusion D = total slot reach - (T + R)`.

Thus adding T+R to D double-counts the bend zone. In the control the planar wall
areas and centroids for W2/D1 locate the slots at x=18..20 and x=70..72,
y=56..60, through z=0..2; the two cylinders have radii 1 and 3 and span
x=20..70. This control changes the base rule as well as the flange rule;
it is not the shared emitter's export path.

The fresh shared Rust emitter assigns the requested relief dimensions to a
new edge-flange rule, leaving the previously emitted base rule alone. Both
CLI releases then produce the same W2/D1-sized relief for every variant:

| W | D | Fusion volume | Shared emitter volume, both releases | Difference |
|---|---|---|---|---|
| 2 | 1 | 13682.1593 | 13682.1592653 | -0.0000347 |
| 3 | 1 | 13666.1593 | 13682.1592653 | +15.9999653 |
| 2 | 3 | 13666.1593 | 13682.1592653 | +15.9999653 |
| 3 | 4 | 13630.1593 | 13682.1592653 | +51.9999653 |
| 1 | 0.5 | 13700.1593 | 13682.1592653 | -18.0000347 |

All have 22 kernel faces and bbox (0,0,0)..(100,60,20) within 0.001.
These counts and bounds alone do not establish equality. With the base-rule
control, all five volumes match within 0.001 on both releases. Changing a
base rule for a later feature could change earlier bends, so that workaround
is not enabled. The gap is honoring the edge-flange rule dimensions without
changing earlier geometry.

Reproduce with `python3 scripts/measure-straight-relief.py /path/to/solidcraft-cli
--emitter /path/to/dutchman-export-fusion`. Repeat for each release. Exit 1
records the expected mismatch; add `--base-rule-control` for the diagnostic
control (exit 0). The script emits each model through the shared emitter,
checks volume, face count, closure, and bbox, and saves artifacts in `.lane/`.
