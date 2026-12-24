# Edge flange bend positions

A Fusion edge flange exports with each of Fusion's five bend positions.

## What is mapped

| Fusion | SolidCraft `position` | Where the bend starts |
| --- | --- | --- |
| Inside | `inside` | the outer virtual sharp is on the picked edge |
| Start Edge | `outside` | at the picked edge |
| Outside | `material_outside` | the inner virtual sharp is on the picked edge |
| Tangent to Side | `tangent`, with an `offset` below 90 degrees | `R + T` inside the picked edge |
| Legacy | `material_outside` with an `offset` | `R tan(a/2) + T / sin(a)` inside the picked edge |

The first three were checked against bodies Fusion built. The last two follow from bodies Fusion
built, as shown below, and each flange is checked again when it's exported. A flange with one of
the last three and a corner relief is not supported yet: corner reliefs were measured with Inside
and Start Edge bends only.

## What SolidCraft can build

`sheet.flange` in SolidCraft 0.62 has five positions. `scripts/measure-flange-positions.py`
checks each one on a 40 x 30 x 2 mm sheet (inner radius 2, height 12 from the outer sharp,
angles 60, 90, and 120 degrees, both picked faces, both flip values). Volume and bounding box
match the closed form in all 60 cases. This holds for SolidCraft 0.61.0 and for 0.62.0.

With bend angle `a`, inner radius `R`, and thickness `T`, the bend starts this far inside the
picked edge:

| `position` | Distance inside the edge |
| --- | --- |
| `inside` | `(R + T) tan(a/2)` |
| `outside` | 0 |
| `middle` | `(R + T) tan(a/2) / 2` |
| `material_outside` | `R tan(a/2)` |
| `tangent` | `(R + T) sin(a)`, or `R + T` from 90 degrees up |

`offset` moves the bend out from there, and a negative one moves it in.

## Tangent to Side and Legacy

On the test sheet below, Fusion bodies matched SolidCraft as follows (volume in mm³, the
bounding box's largest y in mm):

| Fusion | 60 degrees | 90 degrees | 120 degrees | Matches |
| --- | --- | --- | --- | --- |
| Outside | 15956.9988, 71.1547 | 15828.3185, 62 | 15452.1174, 61.2679 | `material_outside` at every angle |
| Tangent to Side | 15472.4689, 68.7321 | not built | 15198.5276, 60 | `tangent` at 120 degrees only |
| Legacy | 15495.1186, 68.8453 | not built | 14990.2372, 58.9585 | no SolidCraft position |

The flange there has T = 2, R = 1, and a width of 100. Moving the bend in by 1 mm takes 200 mm³, so
the volumes say how far inside the edge each bend starts. The volumes of `outside`, which starts at
the edge, are 16072.4689 and 15798.5276:

| Fusion | 60 degrees | 120 degrees | Formula |
| --- | --- | --- | --- |
| Tangent to Side | 600.0000 / 200 = 3 | 600.0000 / 200 = 3 | `R + T` = 3 |
| Legacy | 577.3503 / 200 = 2.88675 | 808.2904 / 200 = 4.04145 | `R tan(a/2) + T / sin(a)` = 5/√3 and 7/√3 |

The y values in the first table agree with these distances. So Tangent to Side keeps the bend's outer
cylinder touching the plane of the side of the sheet at every angle. SolidCraft's `tangent` does
that from 90 degrees up. Below, it puts the end of the bend's outer face on that plane, which is
`(R + T)(1 - sin(a))` further out.

Two angles on one sheet don't prove a formula for every thickness and radius. The add-in therefore
measures each such flange just after the step: the axis of its bend stands straight above the line
where the bend starts. When that isn't within 0.001 mm of the formula, the flange is refused, and
the reason gives both distances.

With T = 1, R = 2, K = 0.44, a sheet 30 mm deep, and a height of 12 from the outer faces:

| Position | Angle | Bend starts inside | Flat length | Folded box, depth x height |
| --- | --- | --- | --- | --- |
| Tangent to Side | 90 | 3 | 39.8327 | 30 x 12 |
| Tangent to Side | 60 | 3 | 39.8231 | 34.7321 x 10.8923 |
| Legacy | 90 | 3 | 39.8327 | 30 x 12 |
| Legacy | 60 | 2.3094 | 40.5137 | 35.4226 x 10.8923 |

The flat length is `30 - start + a (R + K T) + 12 - (R + T) tan(a/2)`. SolidCraft hasn't built these
yet; `scripts/measure-flange-positions.py` checks them.

## How to confirm one

Build this in Fusion: a 100 x 60 x 2 mm base flange with bend radius 1, then one edge flange,
height 20 from the outer faces, on a 100 mm edge. Change only the bend position and angle, and
compare the body's volume (mm³) with these:

| `position` | 60 degrees | 90 degrees | 120 degrees |
| --- | --- | --- | --- |
| `inside` | 15726.06 | 15428.32 | 14759.30 |
| `outside` | 16072.47 | 16028.32 | 15798.53 |
| `middle` | 15899.26 | 15728.32 | 15278.91 |
| `material_outside` | 15957.00 | 15828.32 | 15452.12 |
| `tangent` | 15552.85 | 15428.32 | 15198.53 |

`tangent` and `inside` build the same body at 90 degrees, so a new position needs a body at
60 or 120 degrees. A position is mapped only when its volume and bounding box agree at more
than one angle.
