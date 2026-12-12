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
These observations establish the measured configuration, not a general
formula across arbitrary bend angles or rule dimensions.

Trim-to-bend corner relief is refused until the relation is shown across sizes.
Square and weld reliefs remain refused. Existing round and tear mappings remain
unchanged. The F08c measurements above do not establish a general mapping.

## Size and angle observations

Run a synthetic 100 × 60 mm inside flange with notch size T+R:

```sh
python3 scripts/measure-corner-reliefs.py /path/to/solidcraft-cli --T 2 --R 2 --gap 0.5 --height 20 --angle 120
```

Without `--T` the script retains the original four-shape comparison mode.
The following SolidCraft 0.61.0 replays all exit 0 with one closed body.
They await comparison with the corresponding Fusion variants.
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
