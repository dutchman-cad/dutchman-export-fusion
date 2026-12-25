# Edge flanges narrower than their edge

A Fusion edge flange with a symmetric, two-sided, or two-offsets width exports as
SolidCraft's `sheet.flange` with `start_setback` and `end_setback`. The flange and its bend
are then as wide as the edge length minus both setbacks. A setback can be 0.

## Where the setbacks come from

The add-in does not read the distances from the Fusion definition. With the timeline just after
the flange, it takes the bend's cylinder faces (the inner and outer radius, parallel to the
edge) and measures the stretch of the edge they cover. The two setbacks are what is left at
each end, so no assumption about how Fusion names, orders, or signs its distances is needed. The three kinds of
width are read in the same way.

When the edges of one flange have different setbacks, each pair becomes a step of its own, named
after the flange: `Flange1_e1`, `Flange1_e2`. The edges don't meet, so no corner changes.

## Which end is the start

SolidCraft measures `start_setback` from the end of the edge met first walking along it with
the sheet on the left, seen from the side the base flange's thickness grew to. The picked face
(top or bottom) and the flange's `flip` do not change it. With equal offsets the direction does
not matter. With unequal offsets the add-in needs the growth direction, which it knows for an
edge on a plate face of an exported base flange, along a line of its sketch.

The side goes on across every bend: SolidCraft keeps each panel's material on the same side of the
sheet. So for another edge, such as the far edge of an earlier flange, the add-in follows the smooth
faces from its plate face to a face of the base flange. That face has to be on the same body and lie on the
sketch plane or a thickness from it. It has to have an edge on the sketch's outline. When both sides are
reached, or none, the flange is refused. This part was read in SolidCraft's source and hasn't been
measured.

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

- unequal setbacks on an edge that smooth faces don't join to the outline of a base flange, such as
  one on a contour flange's sheet;
- such a width on edges that meet at a corner;
- a Round bend relief, or a Straight one outside the limits below;
- bend faces that do not give a single stretch within the edge.

## Straight relief: body rule

Flanges with such a width and Straight relief map to rectangular relief when the edge's
body has an exported base flange with the same named sheet metal rule and values.
The base rule carries `relief_width_mm` and `relief_depth_mm`; SolidCraft applies
that rule's relief to the body. Fusion depth D maps directly to SolidCraft depth,
without adding the bend zone. The depth counts from the line where the bend starts.

A flange can override the size of its relief. SolidCraft keeps one relief size for each sheet. So the
override is exported when the sheet's rule has the same size, or when the rule isn't Straight and no
earlier flange gave the sheet another size. The size then goes on the rule, and flanges with a Tear
relief keep theirs.

These are refused by name:

- another size than the sheet already has, or a size that can't be read;
- another rule than the base flange's, a rule without a name, or a body that no base flange made;
- a strip of sheet beside the bend that is narrower than the relief: SolidCraft then cuts the sheet
  back to the line where the bend starts, and Fusion's cut there hasn't been measured;
- a setback of 0 at an end where the sheet runs on past the edge;
- bend position Tangent to Side or Legacy.

The earlier lane's F54c base-rule measurements matched all five variants on
0.61.0 and 0.62.0 within 0.001 mm³: W/D of 2/1, 3/1, 2/3, 3/4, and 1/0.5.
This lane has not yet rerun those measurements through the updated emitter.
Run `python3 scripts/measure-straight-relief.py /path/to/solidcraft-cli
--emitter /path/to/dutchman-export-fusion` for each release. Artifacts stay in `.lane/`.
The script now supplies the dimensions in the shared model's base rule directly.
