# Fusion thread shapes

The live Fusion probe confirms `HighEndThreadLocation=0` is the circular end
further along the cylinder axis; `LowEndThreadLocation=1` is the other end.
Offset counts inward from the chosen end, then length runs inward. Full-length
features do not expose usable length or offset values; the exporter never reads
them for those features.

## Cosmetic threads

Fusion resizes the whole cylindrical face to the class major diameter, even
when the thread length is partial. SolidCraft's cosmetic `solid.thread` only
records metadata and leaves the shape unchanged. The Fusion reader therefore
exports a cosmetic thread as `offset_faces`, using the class diameter minus the
source diameter, divided by two. This preserves shape but does not create
SolidCraft thread annotation metadata.

We use measured cylinder offsets by pitch for external 6g and 4g6g, and
internal 6H. We refuse all other classes and unmeasured pitches by name,
with the existing stored-shape fallback. The measurements cover pitches
from 0.075 through 8 mm, including M1.2x0.2 6H.

A cylinder midpoint determines only the combined quantity es − Td/2. Both
external classes have major-diameter grade 6, so their identical cylinders
do not provide a second independent equation. We cannot attribute the
external discrepancies to either term from these measurements alone.
M170x4 likewise does not establish size dependence: we need another size
at pitch 4, plus independently confirmed limits. We use its measured offset
without inventing separate limits. Nominal diameter is additive in the
pitch-based tolerance model.

For M20x2.5 6g, es = −42 µm and Td = 335 µm give limits 19.958 and
19.623 mm. Their midpoint is 19.7905 mm (radius 9.89525 mm, displayed by
Fusion as 9.8953 mm), matching the supplied live probe. We retain independent tolerance expectations where measured midpoints
confirm them. We use measured offsets elsewhere. The full-length live Fusion probes below use nominal-diameter cylinders
40 mm long. Regression tests check the resized radius and cylinder volume.

| Designation | Class | Face radius (mm) | Body volume (mm³) |
| --- | --- | --- | --- |
| M6x1 | 6g | 2.942000 | 1087.6651 |
| M10x1.5 | 6g | 4.925000 | 3048.0517 |
| M12x1.75 | 4g6g | 5.916750 | 4399.2263 |
| M20x2.5 | 6g | 9.895250 | 12304.4840 |

In a two-part class such as `4g6g`, the first part controls pitch diameter.
The second part controls major diameter: `6g` gives 11.8335 mm for M12x1.75.

Only explicit metric designations containing nominal diameter and pitch are
parsed, for example `M20x2.5`. Unsupported standards, unparseable
designations, and unsupported classes receive named refusals. External classes use
6g and 4g6g; internal classes use 6H. External selections of several faces and unknown face orientation are
also refused. There is no nominal-diameter fallback.

For the supplied cylinder of diameter 20 mm, Z 0 to 40, length 15 mm, and offset
5 mm, the resized cylinder has volume 12304.4840 mm³ and three faces. Its centre
of mass remains Z 20 mm. The previous nominal cylinder had volume 12566.3706 mm³.
The separate short cosmetic probe reported 1524.026 versus 1570.796 mm³ and
area 771.30 versus 785.40 mm². Its designation and class dimensions are not
specified here, so it does not establish another supported table row.

## Internal threads

`threadInfo.isInternal` decides the side, and every selected face must agree: a
hole face is reversed. If they disagree, the thread is refused. Fusion sets every
selected hole to the middle of the class's minor-diameter zone, whatever its
radius was before. The length and all other cylinders stay the same.

| Designation | Class | Radius before (mm) | Radius after (mm) |
| --- | --- | --- | --- |
| M6x1 | 6H | 3.0 | 2.5175 |
| M6x1 | 6H | 3.25 | 2.5175 |
| M5x0.8 | 6H | 2.5 | 2.117 |

We use the 6H minor-diameter tolerance table with the basic diameter rounded
to whole micrometres. For M6x1 6H we use limits of 4.917 to
5.153 mm, giving a midpoint of 5.035 mm.

A hole's face normal points to its axis, so a positive `offset_faces` distance
adds material and makes the hole smaller. One step has one distance: holes of
different start radii become one step per radius.

We refuse modeled internal threads, partial-length internal threads,
Unified inch internal threads, classes other than 6H, and unmeasured pitches
by name. We retain the existing stored-shape fallback.

## Modeled threads

Both extents receive named refusals: `modeled partial thread shape is unverified`
and `modeled full-length thread shape is unverified`. The full-length M10x1.5 6g
live comparison found SolidCraft volume +0.63% and area −2.3% versus Fusion.
Changing face counting or verification tolerances cannot establish equivalence:
there is also a volume and mass distribution difference.

| Case | Fusion volume (mm³) | SolidCraft volume (mm³) | Fusion faces | SolidCraft faces |
| --- | --- | --- | --- | --- |
| Partial M20x2.5 6g | 11643.5161 | 11664.5060 | 8 | 24 |
| Full modeled | 10541.8874 | unverified | 6 | unverified |
| Short modeled | 5432.550 | 5429.073 | unverified | unverified |

Partial centre of mass Z is 19.5742 / 20.4258 mm in Fusion versus
19.5885 / 20.4115 mm in SolidCraft for the high / low ends. Both bounding boxes
are ±9.8953 mm radially. SolidCraft builds its own helical groove rather than
replaying Fusion's surfaces. The available measurements do not prove which
surface construction causes the extra faces or an exact replacement. The
refusal prevents exporting that different shape silently. Full modeled threads are also refused until real modeled geometry is proven.

`scripts/measure-partial-thread.py` reproduces the old direct `solid.thread`
comparison with released CLI binaries. It is a diagnostic, not the corrected
cosmetic export path. No Fusion session is needed for the fake-object tests.
