# Fusion thread shapes

The live Fusion probe confirms `HighEndThreadLocation=0` is the circular end
further along the cylinder axis; `LowEndThreadLocation=1` is the other end.
Offset counts inward from the chosen end, then length runs inward. Full-length
features do not expose usable length or offset values; the exporter never reads
them for those features.

## Cosmetic threads

Fusion resizes the whole cylindrical face to the size of the thread's class, even
when the thread length is partial: a shaft to its major diameter, a hole to its
minor diameter. SolidCraft's cosmetic `solid.thread` only labels the cylinder and leaves the
shape unchanged. A cosmetic thread is therefore exported as two steps: `offset_faces` for the
size, then `solid.thread` for the label.

The amount is measured, not looked up. The reader takes the radius of each selected
cylinder just before the step and again just after it, and exports the difference.
So every standard, designation, and class works, and so do several holes in one
thread feature: holes that change by the same amount share a step, and others get
one of their own. A cylinder that already has the size of its thread needs only the label.

The step fills these fields of SolidCraft's thread and hole commands:

| Field | Thread step | Tapped hole |
| --- | --- | --- |
| Size (`designation`, `thread`) | yes | yes |
| Class (`class`, `thread_class`) | yes | yes |
| Hand (`hand`) | yes | yes |
| Length, offset, and start end (`length`, `offset`, `from`) | yes, for a partial thread | no: `thread_depth` needs a depth that Fusion hasn't been seen to give |
| Series (`series`) | not needed: the size names it | not needed |
| Modeled (`modeled`) | always false | always false |

SolidCraft 0.62 has all of them. The label never decides how a part is written. It's left out with
a note for a standard other than ISO metric and Unified, for a body that no exported step names, and
when SolidCraft doesn't take it. Copies that a pattern or mirror makes of the step have the size, but
no label.

A partial thread on several faces is one step when they have the same radius. The label needs one
start for all of them, so the faces also have to share their axis and the end where the thread starts,
as the two halves of one cylinder do. Otherwise only the size is exported, with a note. Faces of
different radius are refused.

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

Both extents are refused by name, and the part starts from its shape just after the thread.
SolidCraft has a modeled thread of its own, but its groove isn't Fusion's.

SolidCraft first sets the cylinder to the middle of the class's limits. That is the size Fusion gives
it too, as the table above shows. It then cuts a groove with flat crest and root, half a pitch wide at
the middle pitch diameter. The root lies as far below its basic size as the pitch diameter does. The
volume it takes per mm of length follows from that:

| Rod, 40 mm long | Root radius in SolidCraft (mm) | SolidCraft volume (mm³) | Fusion volume (mm³) | Difference |
| --- | --- | --- | --- | --- |
| M6x1 6g | 2.4177 | 889.02 | 884.66, predicted | +0.49% |
| M10x1.5 6g | 4.1391 | 2545.66 | 2531.75, predicted | +0.55% |
| M20x2.5 6g | 8.5833 | 10598.07 | 10541.89, measured | +0.53% |

- The SolidCraft volumes are calculated. The same calculation gives 639.90 mm³ for the 15 mm
  thread in the table below, where SolidCraft measured 639.98 mm³.
- The measured Fusion volume fits the same groove with its root at 8.466 mm. That is half of
  d − 1.226869 P, the basic root of an external thread. The size of that rod wasn't written down with
  the number. It is taken to be this one, because Fusion's 15 mm M20x2.5 6g thread takes 660.97 mm³,
  which is the same amount per mm.
- The predicted volumes assume that root for the other two sizes. They weren't measured in Fusion.
- No tapped hole with a modeled thread was measured, so nothing is known about its root.

The export allows a part to differ by 0.01% in volume. The modeled thread is about 50 times over that,
and none of its settings moves the root alone. A cosmetic thread in its place would be further off: a
plain M20x2.5 rod has 16.7% more volume than the threaded one. So the step stays stored, and the
refusal names the thread's size, class, and hand.

Older measurements of the shape itself:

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
refusal prevents exporting that different shape silently.

## Still open

`scripts/probe-threads.py` is a read-only Fusion script that prints what settles these:

- the root of a modeled M6x1 and M10x1.5 rod, and the root and crest of a modeled tapped hole
- the end where a partial thread starts on each of several faces
- whether a tapped hole says how deep its thread goes, and whether it is modeled
- the names Fusion gives to the other standards and their sizes, such as pipe threads

`scripts/measure-partial-thread.py` reproduces the old direct `solid.thread`
comparison with released CLI binaries. It is a diagnostic, not the corrected
cosmetic export path. No Fusion session is needed for the fake-object tests.
