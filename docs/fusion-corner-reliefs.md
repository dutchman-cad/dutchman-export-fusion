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
The shared golden is `tests/golden/fusion_trim_to_bend.solidcraft.json`.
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

Trim-to-bend maps to notch with size T+R only for the measured T, R,
gap, inside position, outer height, 90° angle, and rule placement No.
Other configurations and overrides retain a named refusal. Square and weld
reliefs remain refused. Existing round and tear mappings remain unchanged.
`tests/py/test_trim_to_bend.py` checks volume, kernel topology, and wall ends
when `SOLIDCRAFT_CLI` points to the released CLI. Measurement artifacts stay
under `.lane/corner-measurements/`.
