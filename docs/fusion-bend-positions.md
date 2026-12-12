# Edge flange bend positions

A Fusion edge flange exports with the bend position **Inside**, **Start Edge**, or **Outside**.
**Tangent to Side** and **Legacy** are not supported yet and are reported with the feature's name.

## What is mapped

| Fusion | SolidCraft `position` | Where the bend starts |
| --- | --- | --- |
| Inside | `inside` | the outer virtual sharp is on the picked edge |
| Start Edge | `outside` | at the picked edge |
| Outside | `material_outside` | the inner virtual sharp is on the picked edge |

All three were checked against bodies Fusion built. An Outside flange with a corner relief is
not supported yet: corner reliefs were measured with Inside and Start Edge bends only.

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

On the test sheet below, Fusion bodies matched SolidCraft as follows (volume in mm³, the
bounding box's largest y in mm):

| Fusion | 60 degrees | 90 degrees | 120 degrees | Matches |
| --- | --- | --- | --- | --- |
| Outside | 15956.9988, 71.1547 | 15828.3185, 62 | 15452.1174, 61.2679 | `material_outside` at every angle |
| Tangent to Side | 15472.4689, 68.7321 | not built | 15198.5276, 60 | `tangent` at 120 degrees only |
| Legacy | 15495.1186, 68.8453 | not built | 14990.2372, 58.9585 | no SolidCraft position |

Tangent to Side places the bend differently from `tangent` below 90 degrees, and Legacy matches
no position, so both stay refused.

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
