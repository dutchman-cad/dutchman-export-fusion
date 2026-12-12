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
uses separate tables; only the previously accepted zero values are supported.
The emitter consumes the normalized relief fields, not Fusion placement enums.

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
was not measured. Square and weld reliefs remain refused.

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
