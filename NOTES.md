# Coverage round 8

This checkout contains Fusion at the root; neither `inventor/` nor `fusion/`
exists. No Inventor files were changed. Shared emitter/schema edits are minimal.
Private artifacts were inspected without adding their content to public tests.
They contain command scripts and reports, not neutral models or live API objects.

SolidCraft 0.60.1 `commands --schemas` was read successfully. It supports centered
thin extrudes (`thin`, `thickness`, `side`), through-all, to-face extrude/revolve,
and ordered split body names. Ordered names cannot establish Fusion-to-kernel
piece correspondence without geometry evidence. Base STEP insertion still needs
persistent sidecars and linked body identities; sweep/revolve explicit body names
continue to be tracked. Unmapped remove/move bodies now report missing exported
identity or split-piece correspondence explicitly.

## Per-recipe findings

No recipe is claimed exact without a successful eval and comparison. The table
records the previous validation's expected count and aggregate volume/area where
present; those reports sometimes omit unmatched expected bodies.

| Recipe | Cause and disposition | Eval evidence / expected metrics |
| --- | --- | --- |
| E03b | Split pieces need geometric correspondence from Fusion body identities to SolidCraft piece order; default names alone cannot establish this. | No corrected recipe eval: missing source API values. Previous report compares 1 bodies, V=18000 mm³, A=5400 mm². |
| E03c | Split pieces need geometric correspondence from Fusion body identities to SolidCraft piece order; default names alone cannot establish this. | No corrected recipe eval: missing source API values. Previous report compares 1 bodies, V=42000 mm³, A=11000 mm². |
| E03e | The input also refuses a PathEntity profile and nonplanar split tool. Naming alone cannot recover these missing bodies. | No corrected recipe eval: missing source API values. Previous report compares 1 bodies, V=18000 mm³, A=5400 mm². |
| F20d | Added centered thin-wall extraction and emission. One-sided wall orientation remains refused until Fusion side and profile winding correspondence is verified. Saved refusal contains neither thickness nor wall location, so this recipe cannot be reconstructed exactly. | No corrected recipe eval: missing source API values. Previous report compares 0 bodies, V=0 mm³, A=0 mm². |
| F51a | Through-all non-cut requires verified stopping surface and participant scope; retained named refusal. SolidCraft exposes through_all, but its presence alone does not prove equivalent stopping geometry. | No corrected recipe eval: missing source API values. Previous report compares 1 bodies, V=16000 mm³, A=4800 mm². |
| F51b | Through-all non-cut requires verified stopping surface and participant scope; retained named refusal. SolidCraft exposes through_all, but its presence alone does not prove equivalent stopping geometry. | No corrected recipe eval: missing source API values. Previous report compares 1 bodies, V=16000 mm³, A=4800 mm². |
| X11a | SolidCraft supports to-face points and extend_to_face; saved refusal has no target face point/body correspondence. Retained precise missing-data refusal. | No corrected recipe eval: missing source API values. Previous report compares 1 bodies, V=5437.86433 mm³, A=2343.42636 mm². |
| F15f | SolidCraft supports angle, angle2, and to-face point. Saved refusal omits Fusion extent type, angle, and target; now report the actual extent type when exporting again. | No corrected recipe eval: missing source API values. Previous report compares 0 bodies, V=0 mm³, A=0 mm². |
| F50b | Profile sketch identity is unavailable in the saved refusal. Added nativeObject sketch lookup for proxies; component placement and timeline dependencies remain refused when unresolved. | No corrected recipe eval: missing source API values. Previous report compares 0 bodies, V=0 mm³, A=0 mm². |
| X09a | Profile curve cannot resolve to an exported sketch entity (including nativeObject fallback). Missing curve geometry/identity cannot be invented; refusal retained. | No corrected recipe eval: missing source API values. Previous report compares 0 bodies, V=0 mm³, A=0 mm². |
| F27a | G2 continuity retained as refused: SolidCraft curvature fillets are restricted to straight edges between planar faces and equivalent circular setback radius; exact Fusion surface equivalence is unverified. | No corrected recipe eval: missing source API values. Previous report compares 1 bodies, V=5989.69809 mm³, A=2188.58904 mm². |
| F27b | G2 continuity retained as refused: SolidCraft curvature fillets are restricted to straight edges between planar faces and equivalent circular setback radius; exact Fusion surface equivalence is unverified. | No corrected recipe eval: missing source API values. Previous report compares 1 bodies, V=5996.16035 mm³, A=2193.56423 mm². |
| F27c | G2 continuity retained as refused: SolidCraft curvature fillets are restricted to straight edges between planar faces and equivalent circular setback radius; exact Fusion surface equivalence is unverified. | No corrected recipe eval: missing source API values. Previous report compares 1 bodies, V=5993.24615 mm³, A=2191.01975 mm². |
| F47a | AssemblyConstraintSet retained as refused: no verified equivalent assembly constraint semantics or occurrence placement/identity mapping. The saved script also has duplicate component-local sketch names. | No corrected recipe eval: missing source API values. Previous report compares 0 bodies, V=0 mm³, A=0 mm². |
| F47b | AssemblyConstraintSet retained as refused: no verified equivalent assembly constraint semantics or occurrence placement/identity mapping. The saved script also has duplicate component-local sketch names. | No corrected recipe eval: missing source API values. Previous report compares 0 bodies, V=0 mm³, A=0 mm². |
| F47c | AssemblyConstraintSet retained as refused: no verified equivalent assembly constraint semantics or occurrence placement/identity mapping. The saved script also has duplicate component-local sketch names. | No corrected recipe eval: missing source API values. Previous report compares 0 bodies, V=0 mm³, A=0 mm². |

## Synthetic checks

Added Python coverage for centered thin-wall units, enum lookup, and one-sided
refusal; added thin_center neutral model and Rust golden test. For its 40 x 30 mm
closed outline, centered 2 mm wall and 10 mm extrusion, analytic expectation is
one body, V=2800 mm³ and A=3360 mm². This is synthetic geometry, not fixture data.

Python tests and SolidCraft eval were submitted through buildq job
1796920262.437859-3e8d244d, queued behind six jobs at submission. Neither result
is claimed. Logs/results are directed into .lane/. Rust golden tests remain for
CI (no cargo run). Re-export the recipes in Fusion to obtain the missing API
values, then eval and compare every changed recipe before calling it exact.
