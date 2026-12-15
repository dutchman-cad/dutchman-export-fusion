# Corner relief geometry in SolidCraft 0.61

The synthetic flange in `tests/golden/sheet_flange_corner.solidcraft.json`
uses a 40 × 100 mm base, 2 mm thickness, 2 mm bend radius, 10 mm flange
height, 90° bends, and 0.6 mm gap. Two adjacent edges bend outside.
These dimensions are synthetic. No private recipe geometry is included.

Replay all four relief shapes at sizes 3 and 8 mm:

```sh
python3 scripts/measure-corner-reliefs.py /path/to/solidcraft-cli
```

The script uses the existing golden command stream with only relief shape
and size changed. It appends `inspect.measure`. Logs and command streams
are written under `.lane/corner-measurements/`. The bundled
`solidcraft-sheetmetal reference.md` section “Corners and relief” describes
miter closure and rule gaps; command contracts are available through
`solidcraft-cli commands --id sheet.flange` and `--id inspect.measure`.

## Measured results

Released Linux CLI 0.61.0, all eight replays exit 0 with one closed body.
Faces are the reported body face count, not the kernel's raw face count.
Surface area is the whole body's surface area, not the relief cut's area.
Removed volume is the difference from tear at the same size. Tear is a
comparison body, not a claim of a completely uncut corner.

| Size mm | Shape | Faces | Surface mm² | Volume mm³ | Removed vs tear mm³ |
| --- | --- | --- | --- | --- | --- |
| 3 | notch | 20 | 11663.913192 | 11013.527789 | 10.668829 |
| 3 | round | 20 | 11663.913192 | 11013.527789 | 10.668829 |
| 3 | rectangular | 20 | 11663.913192 | 11013.527789 | 10.668829 |
| 3 | tear | 18 | 11672.787260 | 11024.196618 | 0 |
| 8 | notch | 20 | 11663.913192 | 11013.527789 | 10.668829 |
| 8 | round | 21 | 11633.772959 | 10978.533082 | 45.663536 |
| 8 | rectangular | 20 | 11622.858598 | 10958.568769 | 65.627850 |
| 8 | tear | 18 | 11672.787260 | 11024.196618 | 0 |

Equal small-size measurements do not establish shape equivalence: increasing
size distinguishes the three non-tear options. Nor do equal aggregate
measurements prove identical boundary geometry. In particular, the name
“rectangular” does not prove equality to Fusion or Inventor square relief.

## Fusion evidence and mapping decision

The live Fusion 2707.1.23 probe names the two-bend shapes: round (0),
square (1), tear (2), trim-to-bend (3), linear weld (4), arc weld (5),
and laser weld (6). Three-bend shapes are no replacement (0), intersection
(1), full round (2), and round with radius (3); these remain unmapped.
Rule placements are No=0, Intersection=1, Tangent=2, Vertex=3.
Override placements are Tangent=0, Intersection=1, Vertex=2. The extractor
uses separate tables. Only the rule's trim-to-bend relief at placement No is
supported. The emitter consumes the normalized relief fields, not Fusion
placement enums.

## The miter gap belongs to the base flange's rule

SolidCraft closes a corner with the `gap` of the sheet rule the base flange was
made with. The gap on the edge flange's own rule does not change the corner.
A base rule without `gap` takes SolidCraft's default, which removes too much
material: on the trim-to-bend probe below, 17233.444 mm³ instead of Fusion's
17305.569 mm³. The exporter therefore sets the Fusion rule's gap on the base
flange's rule (`gap_mm` on a base flange, `gap` on a contour flange rule).

SolidCraft 0.65 refuses a `rule` on an edge flange. The emitter therefore writes none. It checks the
flange's own thickness, gap, and bend relief sizes against the sheet's rule, fills in the sizes that
rule leaves out, and refuses a flange that contradicts it. A different K-factor goes on the flange itself.

## Tear and round stay refused

With the gap on the base rule, SolidCraft's tear relief still differs from
Fusion's. The faces that differ are the bends at the corner, which SolidCraft
miters differently. No relief shape, size, or corner join tried reproduces them, so
Fusion's tear is not supported yet. Fusion's rule round relief is mapped only at
Intersection, as described in the last section.

## Trim-to-bend synthetic comparison

SolidCraft 0.61.0 replay: 100 × 60 mm base, T=2, R=1, gap=0.5,
K=0.44 (default), two adjacent inside 90° flanges, outer height 20 mm.
The F08c probe is retained here as an observation.
Fusion reports 17305.6 mm³ and 24 BRep faces (volume rounded by the probe).

| SolidCraft option | Size mm | Volume mm³ | Kernel faces | Reported faces |
| --- | --- | --- | --- | --- |
| tear (miter only) | 3 | 17311.346625 | 22 | 18 |
| notch | 3 | 17305.568907 | 24 | 20 |
| rectangular | 0.5 | 17305.568907 | 24 | 20 |
| rectangular | 3 | 17305.210267 | 28 | 20 |
| round | 3 | 17305.533697 | 29 | 25 |

`trim` and `none` are rejected by the CLI enum validator. Compare Fusion
BRep faces with SolidCraft **kernel** faces, not its simplified reported count.
Notch matches within 1.80e-6 relative volume and has the same 24 faces.
`model.faces` also verifies the 97 × 57 mm base (5529 mm² per face),
flat bend caps at x=97 and y=57, wall ends at x=97.646446609 and
y=57.646446609, and cap areas 6.283185307 mm², matching the probe.
The wall extension is R − gap/√2 = 0.646446609 mm, which rounds to
0.65 mm. The square corner gap is T + gap/√2 = 2.353553391 mm,
which rounds to 2.35 mm. The extra 0.146446609 over the rule gap is
R − gap(1 + 1/√2); it is a diagonal miter clearance, not a K allowance.
The six-variant comparison below establishes the relation across rule dimensions
and both measured bend angle kinds. Rule TrimToBend with placement No maps to
notch size T+R. SolidCraft applies the angle-dependent base setback
(T+R) tan(angle/2); the notch size itself stays T+R. There are no exact dimension
gates. Override TrimToBend remains refused because override placement Tangent
was not measured. Weld reliefs remain refused; rule Intersection square and round reliefs are validated below.

## Size and angle observations

Run a synthetic 100 × 60 mm inside flange with notch size T+R:

```sh
python3 scripts/measure-corner-reliefs.py /path/to/solidcraft-cli --T 2 --R 2 --gap 0.5 --height 20 --angle 120
```

Without `--T` the script retains the original four-shape comparison mode.
The following SolidCraft 0.61.0 replays all exit 0 with one closed body.
The corresponding Fusion comparison is recorded below.
Wall-end clearance is measured in the base XY plane from the original
x=100 or y=60 boundary to the corresponding named wall-end face centroid.
Both clearances agree in these symmetric fixtures. At 120° this projected
measurement includes the sloped wall's centroid position; it is not a minimum
three-dimensional distance between walls. Kernel faces are 24 and reported
faces are 20 in every row. Artifacts stay under `.lane/corner-measurements/`.

| T mm | R mm | Gap mm | Height mm | Angle ° | Notch volume mm³ | Wall-end clearance mm (x and y) |
| --- | --- | --- | --- | --- | --- | --- |
| 2.0 | 2.0 | 0.5 | 20.0 | 90.0 | 17153.938832961 | 2.353553391 |
| 2.0 | 2.0 | 0.5 | 20.0 | 120.0 | 15437.394114974 | 8.817655006 |
| 3.0 | 1.0 | 0.5 | 20.0 | 90.0 | 25276.766686935 | 3.353553391 |
| 3.0 | 1.0 | 0.5 | 20.0 | 120.0 | 22629.044484344 | 9.683680409 |
| 2.0 | 1.0 | 1.0 | 20.0 | 90.0 | 17281.527276082 | 2.707106781 |
| 2.0 | 1.0 | 1.0 | 20.0 | 120.0 | 15864.377276840 | 8.738195695 |
| 2.0 | 1.0 | 0.5 | 30.0 | 90.0 | 20411.426770962 | 2.353553391 |
| 2.0 | 1.0 | 0.5 | 30.0 | 120.0 | 18501.888910927 | 10.884642304 |

## Six-variant mapping validation

Fusion 2707.1.23 measurements come from `fusion-corner-variants.txt` (F08c).
Volumes below use the full probe precision rather than the rounded summary.
All six fresh SolidCraft 0.61.0 replays exit 0 with one closed body and 24
kernel faces, matching Fusion's 24 BRep faces. Notch size is T+R throughout.

| Variant | T | R | Gap | Height | Angle | Fusion mm³ | SolidCraft mm³ | Relative error | Inner-edge clearance mm |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 2 | 1 | 0.5 | 20 | 90 | 17305.569000 | 17305.568906602 | 5.40e-09 | 0.353553391 |
| 1 | 2 | 2 | 0.5 | 20 | 90 | 17153.939000 | 17153.938832961 | 9.74e-09 | 0.353553391 |
| 2 | 3 | 1 | 0.5 | 20 | 90 | 25276.767000 | 25276.766686935 | 1.24e-08 | 0.353553391 |
| 3 | 2 | 1 | 1.0 | 20 | 90 | 17281.527000 | 17281.527276082 | 1.60e-08 | 0.707106781 |
| 4 | 2 | 1 | 0.5 | 30 | 90 | 20411.427000 | 20411.426770962 | 1.12e-08 | 0.353553391 |
| 5 | 2 | 1 | 0.5 | 30 | 120 | 18501.889000 | 18501.888910927 | 4.81e-09 | 0.353553391 |

Every relative volume error is below 1e-4. Inner-edge clearances in both
plan directions match gap/√2 within 1e-7 mm. The probe intersects each named
wall-end cap plane with its own inner wall plane at a fixed height, then
compares that edge with the opposite inner wall at the same height. This
also checks the tilted 120° cap without confusing its centroid with its inner
edge. The earlier centroid-clearance column is a different measurement.

For each row, run the parameterized probe above with the corresponding
`--fusion-volume` value to assert the volume tolerance, 24 kernel faces, and
both inner-edge clearances. Logs and results stay in `.lane/`.
The extractor regression tests cover all six rule variants. The emitter and
shared golden files are unchanged.

## Vertex round relief override

Fusion 2707.1.23, the same synthetic 100 × 60 mm part with two inside edge
flanges. `TwoBendCornerOverride` has shape Round (0), placement Vertex (2),
and size 4 mm (the diameter). The rule gap is 0.5 mm. Each result has 24 faces.

| Variant | T mm | R mm | Height mm | Angle ° | Fusion mm³ |
| --- | --- | --- | --- | --- | --- |
| v0 | 2 | 1 | 20 | 90 | 17300.397 |
| v1 | 2 | 2 | 20 | 90 | 17157.641 |
| v2 | 3 | 1 | 20 | 90 | 25271.752 |
| v3 | 2 | 1 | 30 | 120 | 18499.219 |

No SolidCraft 0.62.0 construction tried matches all four, so these overrides
stay refused. A match needs a relative volume error of at most 1e-4 and 24
kernel faces. Each cell below is `relative volume error / kernel faces`, for
relief size 4 mm, bend position inside, and K 0.44.

| Relief shape | v0 | v1 | v2 | v3 |
| --- | --- | --- | --- | --- |
| round | 3.76e-05 / 31 | 2.16e-04 / 24 | 1.48e-04 / 29 | 1.41e-04 / 29 |
| notch | 2.99e-04 / 24 | 2.16e-04 / 24 | 1.98e-04 / 24 | 1.44e-04 / 24 |
| rectangular | 2.55e-04 / 28 | 2.16e-04 / 24 | 5.98e-06 / 28 | 1.12e-04 / 28 |
| tear | 6.33e-04 / 22 | 9.89e-04 / 22 | 6.27e-04 / 22 | 6.33e-04 / 22 |

The other choices in the command schema do not close the difference:

- **Size:** 0.5, 1, 2, 3, 4, 5, 6, and 8 mm in all four shapes. Only two cases
  are within the volume tolerance: round 4 mm on v0 (31 faces) and rectangular
  4 mm on v2 (28 faces).
- **Bend position:** for round, tangent equals inside on v0 to v2. Outside,
  middle, and material_outside (and tangent on v3) are off by more than 3%.
- **Corner join:** butt leaves the round results unchanged, and full_overlap is off
  by about 4e-3 or more. The partial_overlap choice is refused.
- **K factor:** the Fusion probe did not record it, so round was run at every K
  from 0 to 1 in steps of 0.01. v1 never comes within tolerance. The volume
  ranges for v0 (0.37 to 0.48), v2 (0.31 to 0.40), and v3 (0.24 to 0.37) have no
  common value, and none of those runs has 24 faces.

The v0 relief surfaces also differ. Fusion has two 2 mm cylinders whose axes
pass through (y 58.414, z 1.461) and, mirrored, (x 98.414, z 1.461).
SolidCraft round at K 0.44 puts its 2 mm relief axes through
(y 58.4765, z 1.5235) and (x 98.4765, z 1.5235).

The relief placement is not an option in the SolidCraft schema. Reproduce the
results with:

```sh
python3 scripts/measure-vertex-corner.py /path/to/solidcraft-cli --cylinders
python3 scripts/measure-vertex-corner.py /path/to/solidcraft-cli --sizes 0.5,1,2,3,4,5,6,8
python3 scripts/measure-vertex-corner.py /path/to/solidcraft-cli --shapes round --positions inside,outside,middle,tangent,material_outside
python3 scripts/measure-vertex-corner.py /path/to/solidcraft-cli --joins
python3 scripts/measure-vertex-corner.py /path/to/solidcraft-cli --sweep-k
```

## Intersection square relief (F08g)

Rule Square (shape 1) at Intersection (placement 1) now maps to rectangular
for Inside bends with Outer Faces height. Overrides and other placements
remain named refusals. Sizes below T+R remain refused: although a4 matches
notch, the transition to the fallback has not been measured independently.
No small square is silently substituted with another cut.

For bend angle θ in radians, the square centre's distance inward from the
original outer faces is

`d = (T + R) tan(θ/2) − θ (R + K T)/2`.

This is the outer setback minus half the neutral-axis bend allowance.
The flat square's inner edge is `100 − d − size/2` (and `60 − d − size/2`
on the other axis). At K=0.44 the offset d is 1.523451453 for both a0 and a3;
1.738053289 for a1, 2.177876261 for a2, and 3.227421026 for a5.
These reproduce every supplied flat-edge coordinate to 0.0001 mm. Gap is
0.5 mm throughout; these data do not establish a separate gap term.

The owner's synthetic F08g measurements use a 100 × 60 mm sheet and two
adjacent flanges. Both released Linux CLIs (0.61.0 and 0.62.0) give identical
results through the shared emitter golden stream with the fixture parameters
changed. All runs produce one closed body.

| Variant | T | R | Size | Height / angle | Fusion mm³ | SolidCraft mm³ | Kernel faces |
| --- | --- | --- | --- | --- | --- | --- | --- |
| a0 | 2 | 1 | 8 | 20 / 90 | 17229.1263 | 17229.126330467 | 28 |
| a1 | 2 | 2 | 8 | 20 / 90 | 17091.6059 | 17091.605877095 | 28 |
| a2 | 3 | 1 | 12 | 20 / 90 | 25005.0313 | 25005.031302550 | 28 |
| a3 | 2 | 1 | 6 | 20 / 90 | 17268.5599 | 17268.559904952 | 28 |
| a4 | 2 | 1 | 2 | 20 / 90 | 17305.5689 | 17305.568906602 | 24 |
| a5 | 2 | 1 | 8 | 30 / 120 | 18443.0605 | 18443.060544879 | 28 |

All absolute volume differences are below 0.001 mm³. The a5 XY bounding box
is 97.803847577 × 57.803847577 mm, within 0.001 mm of Fusion's
97.8038 × 57.8038 mm. Other runs have XY bounds 100 × 60 mm; no independent
Fusion bbox measurements were supplied for a0–a4. For a4 the rectangular size 2
and notch size 2 options both produce the same volume and 24 faces.

Reproduce with `python3 scripts/measure-square-corner.py /path/to/solidcraft-cli`.
Use `--emitter /path/to/dutchman-export-fusion` to regenerate each candidate
through the shared Rust emitter instead of the checked-in emitter golden.
The script writes models, streams, results, and logs under `.lane/square-corner/`,
checks absolute volume error, topology, closure, and the supplied a5 bbox,
and exits 1 on a mismatch. The attempted buildq emitter build exited 130;
a fresh emitter replay remains for CI or a build machine. No shared emitter,
schema, model, or golden files changed.

## Export regression verification

Released CLI 0.60.1 replay confirms that setting the base rule gap corrects
F08c and F09a to the supplied Fusion volume within 0.001 mm³. The base
command prefix evaluates successfully; the corner difference appears at
the edge flange. F08h still differs after the gap correction and is refused
by feature name and tear relief option. Private command streams stay outside
the repository; regression tests use synthetic objects.

## Intersection round relief (F08g)

Rule Round (shape 0) at Intersection (placement 1) maps to
`corner_relief_shape` `round` for Inside bends with Outer Faces height. The
Fusion rule size is the diameter and is passed unchanged as `corner_relief`.
The relief centre is the square relief centre above, `d` inward from both
outer faces, so no conversion is needed: at T=2, R=1 and 90° the cylinder axis
is at (98.4765, 58.4765) with wall cuts centred at z=1.5235.

The same synthetic part as the square measurements, with the rule shape set to
Round. SolidCraft 0.61.0 and 0.62.0 give identical results, each with one closed
body. Every volume is within 0.001 mm³ of Fusion, and SolidCraft's kernel faces
match Fusion's BRep faces.

| Variant | T | R | Size | Height / angle | Fusion mm³ | SolidCraft mm³ | Faces |
| --- | --- | --- | --- | --- | --- | --- | --- |
| r0 | 2 | 1 | 8 | 20 / 90 | 17249.7021 | 17249.702114144 | 25 |
| r1 | 2 | 2 | 8 | 20 / 90 | 17112.3381 | 17112.338146948 | 25 |
| r2 | 3 | 1 | 12 | 20 / 90 | 25074.4486 | 25074.448572641 | 25 |
| r3 | 2 | 1 | 6 | 20 / 90 | 17280.1148 | 17280.114760939 | 25 |
| r5 | 2 | 1 | 8 | 30 / 120 | 18461.6801 | 18461.680071794 | 25 |

The r5 bounding box is 97.8038 × 57.8038 × 25.9808 mm in both, within 0.001 mm.
No Fusion bounding boxes were supplied for the other variants.

Other cases stay refused by feature name:

- **Small size (r4):** Fusion itself refuses size 2 mm at T=2, R=1
  (`SM_FLANGE_RELIEF_INVALID`). The smallest measured size for any thickness and
  radius is 2(T+R), so smaller sizes are not supported yet. The range between
  Fusion's own limit and 2(T+R) is unmeasured.
- **Tangent (r6):** Fusion refuses Round at this placement.
- **Vertex (r7):** Fusion reports 17309.6307 mm³ and 22 faces with no relief
  cylinder, the same volume as its tear case, which SolidCraft does not
  reproduce. It is not supported yet.
- **No, overrides, and other bend positions or height datums:** unmeasured or
  (for Vertex overrides, above) not reproduced, so not supported yet.

Reproduce with `python3 scripts/measure-round-corner.py /path/to/solidcraft-cli`.
`--emitter /path/to/dutchman-export-fusion` regenerates each stream through the
shared Rust emitter instead of the checked-in emitter golden. Artifacts stay
under `.lane/round-corner/`. No shared emitter, schema, model, or golden files
changed.
