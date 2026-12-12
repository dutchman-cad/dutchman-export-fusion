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
- a bend relief other than Tear or the matching body rule’s Straight relief;
- bend faces that do not give a single stretch within the edge.

## Straight relief: body rule

Two-offsets flanges with Straight relief map to rectangular relief when the edge's
body has an exported base flange with the same named sheet metal rule and values.
The base rule carries `relief_width_mm` and `relief_depth_mm`; SolidCraft applies
that rule's relief to the body. Fusion depth D maps directly to SolidCraft depth,
without adding the bend zone. Overrides, different rules, missing rule
identity, and unverified body identity remain named “not supported yet” refusals.

The earlier lane's F54c base-rule measurements matched all five variants on
0.61.0 and 0.62.0 within 0.001 mm³: W/D of 2/1, 3/1, 2/3, 3/4, and 1/0.5.
This lane has not yet rerun those measurements through the updated emitter.
Run `python3 scripts/measure-straight-relief.py /path/to/solidcraft-cli
--emitter /path/to/dutchman-export-fusion` for each release. Artifacts stay in `.lane/`.
The script now supplies the dimensions in the shared model's base rule directly.
