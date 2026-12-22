# Fusion thread shapes

The live Fusion probe confirms `HighEndThreadLocation=0` is the circular end
further along the cylinder axis; `LowEndThreadLocation=1` is the other end.
Offset counts inward from the chosen end, then length runs inward. Full-length
features do not expose usable length or offset values; the exporter never reads
them for those features.

## Cosmetic threads

Fusion resizes the whole cylindrical face to the size of the thread's class, even
when the thread length is partial: a shaft to its major diameter, a hole to its
minor diameter. SolidCraft's cosmetic `solid.thread` only records metadata and
leaves the shape unchanged. The Fusion reader therefore exports a cosmetic thread
as `offset_faces`. This preserves shape but does not create SolidCraft thread
annotation metadata.

The amount is measured, not looked up. The reader takes the radius of each selected
cylinder just before the step and again just after it, and exports the difference.
So every standard, designation, and class works, and so do several holes in one
thread feature: holes that change by the same amount share a step, and others get
one of their own. A cylinder that already has the size of its thread needs no step.

These are refused by name:

- a resized cylinder that isn't on the axis of the selected one
- a cylinder that doesn't say whether it is a hole or a shaft
- a thread in a linked design, whose timeline isn't rolled
- a suppressed thread, which has nothing to measure

Full-length live Fusion probes, on cylinders of the nominal diameter, 40 mm long:

| Designation | Class | Face radius (mm) | Body volume (mm³) |
| --- | --- | --- | --- |
| M6x1 | 6g | 2.942000 | 1087.6651 |
| M10x1.5 | 6g | 4.925000 | 3048.0517 |
| M12x1.75 | 4g6g | 5.916750 | 4399.2263 |
| M20x2.5 | 6g | 9.895250 | 12304.4840 |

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
