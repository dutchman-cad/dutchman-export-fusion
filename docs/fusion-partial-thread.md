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

`addin/extract/thread_table.py` is the exporter's verified cosmetic table.
Currently only ISO Metric profile M20x2.5 class 6g is supported: major diameter
19.7905 mm (radius 9.89525 mm, displayed by Fusion as 9.8953 mm). This row is
validated by the supplied live probe, not a complete copy of either application's
thread catalogue. Unknown designation/class pairs are refused by feature name;
there is no nominal-diameter fallback. Internal cylinders, unknown face
orientation, and selections of several faces are also refused.

For the supplied cylinder of diameter 20 mm, Z 0 to 40, length 15 mm, and offset
5 mm, the resized cylinder has volume 12304.4840 mm³ and three faces. Its centre
of mass remains Z 20 mm. The previous nominal cylinder had volume 12566.3706 mm³.
The separate short cosmetic probe reported 1524.026 versus 1570.796 mm³ and
area 771.30 versus 785.40 mm². Its designation and class dimensions are not
specified here, so it does not establish another supported table row.

## Modeled partial threads

These remain a named refusal: `modeled partial thread shape is unverified`.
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
refusal prevents exporting that different shape silently. Full modeled threads
retain their existing path; the full and short probes do not prove general
shape equivalence.

`scripts/measure-partial-thread.py` reproduces the old direct `solid.thread`
comparison with released CLI binaries. It is a diagnostic, not the corrected
cosmetic export path. No Fusion session is needed for the fake-object tests.
