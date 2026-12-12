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

The supplied live Fusion dump verifies rule values 0, 1, 2, and 3. It provides
numeric values. Enum member names and measured corner boundaries are absent.
The supplied `thechef` tree contains run artifacts and exporter sources but
no F08/F09/F41/S03 recipe texts. Thus shape 3's name cannot be established
from the available evidence. It remains explicitly unknown rather than
being guessed as notch. Square (1) remains refused too. Both refusals now
state that exact relief cut geometry has not been verified, including when
selected through an override. Existing round (0) and tear (2) mappings remain.

A new mapping requires the missing recipe/enum evidence plus a
Fusion synthetic counterpart with matching thickness, radius, gap,
placement, size, and bends. Compare corner boundaries as well as topology
and removed volume at multiple sizes. The table above supplies the
SolidCraft side of that comparison for the Inventor exporter too; its square
refusal should remain until that comparison succeeds.
