# Fusion G2 fillets

SolidCraft 0.62.0 does not reproduce the measured Fusion curvature section.
Keep the named G2 refusal for all Fusion fillets, including straight edges
between planar faces. No extractor mapping or shared emitter change is justified.

## Command contract

`solidcraft-cli commands --schemas` exposes `solid.fillet` with
`type: "curvature"` (alias `g2`), `radius` and `edges`.
The radius sets the equivalent circular setback. The schema describes a
curvature-continuous section with the same area as the circular section,
restricted to straight edges between planar faces with planar end faces and
`fit: "exact"`. `corner: "g2"` is a separate corner treatment.

## Comparison

Fusion source: Fusion 2707.1.23 measurements in
`/var/tmp/fleet/fixtures-lead/fusion-g2-fillet.txt`, read in full.
Lengths are mm and volumes are mm³. Fusion removed volumes below use the
brief's rounded values. Relative error is `abs(SolidCraft / Fusion - 1)`
on removed volume, with acceptance at `1e-4`.

The synthetic cross-section is `(0,0), (30 - 20*cot(angle),0),
(30,20), (0,20)`, extruded along Z by L. Its upper right vertical edge
is filleted using radius R without rescaling. This reproduces the measured
block volumes: 12000 at 90° and 14309.401077 at 120° for L=20.

| Variant | R | Angle | L | Fusion removed | SolidCraft removed | Relative error | Faces | Setback face 1 | Setback face 2 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 2 | 90 | 20 | 13.459 | 17.168146928 | 0.275588597 | 7 | 2.000000000 | 2.000000000 |
| 2 | 5 | 90 | 20 | 84.121 | 107.300918301 | 0.275554479 | 7 | 5.000000000 | 5.000000000 |
| 3 | 2 | 120 | 20 | 2.937 | 4.300119487 | 0.464119676 | 7 | 1.154700538 | 1.154700538 |
| 4 | 5 | 120 | 20 | 18.360 | 26.875746796 | 0.463820632 | 7 | 2.886751346 | 2.886751346 |
| 5 | 2 | 90 | 40 | 26.919 | 34.336293856 | 0.275541211 | 7 | 2.000000000 | 2.000000000 |
| 6 | 5 | 120 | 40 | 36.720 | 53.751493591 | 0.463820632 | 7 | 2.886751346 | 2.886751346 |

All six builds succeed and remain closed with seven kernel faces, up from six.
Both setbacks match `R*tan((180-angle)/2)` within 1e-7 mm. All six removed
volumes fail the required relative tolerance. The mismatch is much larger
than rounding in the Fusion measurements. Matching setbacks and topology
does not establish section equivalence. Rescaling the radius to fit volume
would change the setbacks.

Fusion reports a non-rational NURBS section of degree 4 with six poles and
knots `[0x5, 0.5, 1x5]`. The observed mismatch rules out the proposed
setback-equivalent mapping even for the measured planar cases. Curved edges,
non-planar faces and variable radius G2 fillets retain the same refusal.

## Reproduction

```sh
python3 scripts/measure-g2-fillets.py /path/to/0.62.0/bin/solidcraft-cli
```

The script writes inputs, results and logs under `.lane/g2/`. It asserts
closed bodies, six initial faces, seven final faces and both setbacks for
every variant. It prints the volume comparison without asserting equivalence,
since these measurements demonstrate a mismatch. All six checks passed with
the released 0.62.0 Linux CLI. No cargo tests are needed for this documentation
and measurement script change. No shared golden or emitter files changed.
