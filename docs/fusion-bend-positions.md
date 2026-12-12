# Edge flange bend positions

A Fusion edge flange exports with the bend position **Inside** or **Start Edge**. **Outside**,
**Tangent to Side**, and **Legacy** are not supported yet and are reported with the feature's name.

## What is mapped

| Fusion | SolidCraft `position` | Where the bend starts |
| --- | --- | --- |
| Inside | `inside` | the outer virtual sharp is on the picked edge |
| Start Edge | `outside` | at the picked edge |

Both were checked against the volumes of bodies Fusion built.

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

## Why the other Fusion positions are refused

An option's name does not show where Fusion puts the bend, and no body built by Fusion with
Outside, Tangent to Side, or Legacy has been measured. Exporting one on a guess could move the
flange by up to the bend's outer radius.

The likely candidates are `material_outside` for Outside and `tangent` for Tangent to Side.
Neither is confirmed. Legacy has no candidate.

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

`tangent` and `inside` build the same body at 90 degrees, so Tangent to Side needs a body at
60 or 120 degrees. A position is mapped only when its volume and bounding box agree at more
than one angle.
