# Fusion partial-length threads

A `ThreadFeature` with `isFullLength` false exports to `solid.thread` with
`extent: "length"`:

| Fusion | `solid.thread` |
| --- | --- |
| `threadLength` (cm) | `length` (mm) |
| `threadOffset` (cm) | `offset` (mm) |
| `threadLocation` | `from`, a point on the circular edge at that end (mm) |

`solid.thread` measures `offset` in from the end nearest `from`, and `length`
from there. SolidCraft 0.61 and 0.62 both accept these parameters.

## Which end is which

`threadLocation` is compared by name with
`adsk.fusion.ThreadLocations.HighEndThreadLocation` and
`LowEndThreadLocation`. The exporter takes the high end to be the circular end
further along the cylinder's `axis`, and the low end to be the other one.

This has not been checked against a live Fusion session. Neither have the member
names above, nor that `threadOffset` is measured from the chosen end. Each
partial thread therefore adds a warning to the export. If Fusion's members have
other names, the feature is refused rather than guessed.

## Refusals

- The start end or its enum cannot be read.
- The length is not positive, or the offset is negative.
- The feature selects several faces: `solid.thread` takes one `from` point.
- The cylinder does not have exactly two circular ends. A slanted end or a
  notched end is one cause.

## Checking against Fusion

Make a cylinder of 20 mm diameter from Z 0 to 40, then add an M20x2.5 thread
(class 6g) that is 15 mm long, offset 5 mm. Compare it with:

```sh
python3 scripts/measure-partial-thread.py /path/to/solidcraft-cli
```

SolidCraft 0.61.0 and 0.62.0 give the same values:

| Mode | End | Volume (mm³) | Faces | Centre of mass Z (mm) |
| --- | --- | --- | --- | --- |
| Modeled | top | 11664.5060 | 24 | 19.5885 |
| Modeled | bottom | 11664.5060 | 24 | 20.4115 |
| Cosmetic | either | 12566.3706 | 3 | 20.0000 |

The modeled bounding box is ±9.8953 mm in X and Y, and 0 to 40 mm in Z.
Volume and faces are the same for both ends, so the centre of mass is what tells
them apart.
