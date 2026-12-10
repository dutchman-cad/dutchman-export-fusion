# Coverage round 5

This checkout is the Fusion repository at the worktree root. There is no Inventor
checkout here. No private fixture content has been added to public test data.
The available recipe artifacts are command scripts and reports, rather than
neutral models or live Fusion feature objects. Extractor changes require a fresh
Fusion export before recipe equivalence can be established.

## Sweep recipes

| Recipe | Cause | Change | Eval evidence |
| --- | --- | --- | --- |
| F13a | No sweep extractor | Added sketch-path sweep translation | Pending re-extraction |
| F13b | No sweep extractor | Added sketch-path sweep translation | Pending re-extraction |
| X10a | No sweep extractor | Added sketch-path sweep translation | Pending re-extraction |
| X10b | No sweep extractor | Added sketch-path sweep translation | Pending re-extraction |
| X10c | No sweep extractor | Added sketch-path sweep translation | Pending re-extraction |
| X10d | No sweep extractor | Added sketch-path sweep translation | Pending re-extraction |
| X10e | No sweep extractor | Added sketch-path sweep translation | Pending re-extraction |
| X10g | No sweep extractor | Added sketch-path sweep translation | Pending re-extraction |

The SolidCraft 0.60.1 command contract supports perpendicular and parallel sweeps,
explicit sketch/curve path entries, profile region picks, operations and body names.
The extractor preserves those fields. Nonzero twist/taper, guides, partial paths,
and non-exported path curves are refused explicitly. SolidCraft supports twist
and rails, but their exact Fusion correspondence has not been verified.

Synthetic golden: a 40 by 30 rectangle swept 10 mm along its normal should make
one body, volume 12000 mm³, area 3800 mm². The eval was submitted through buildq
and queued; no successful eval is claimed. Rust golden and refusal tests are added
but have not run (no cargo permitted). The Python extractor file passed 71 tests;
the synthetic sweep model passed JSON Schema validation. Rust formatting passed
using the installed rustfmt binary. buildq refused the initial public-code
formatting request under its CI policy.

## Remaining refusals

| Recipe | Cause / disposition | Eval evidence |
| --- | --- | --- |
| E03b | Split output identity mapping still required; refusal retained | No changed script evaluated |
| E03c | Split output identity mapping still required; refusal retained | No changed script evaluated |
| E03e | Base/imported body identity mapping still required; refusal retained | No changed script evaluated |
| F27a | G2 fillet correspondence unverified; refusal retained | No changed script evaluated |
| F27b | G2 fillet correspondence unverified; refusal retained | No changed script evaluated |
| F27c | G2 fillet correspondence unverified; refusal retained | No changed script evaluated |
| F51a | Through-all non-cut stopping geometry unverified; refusal retained | No changed script evaluated |
| F51b | Through-all non-cut stopping geometry unverified; refusal retained | No changed script evaluated |
| X11a | Nonplanar target cannot be reduced to a planar distance; refusal retained | No changed script evaluated |
| F20d | Thin wall parameters still need Fusion extraction; refusal retained | No changed script evaluated |
| F15f | Evaluated revolve extent still required; refusal retained | No changed script evaluated |
| F50b | Profile sketch dependency still unresolved; refusal retained | No changed script evaluated |
| X09a | Profile curve identity still unresolved; refusal retained | No changed script evaluated |
| F47a | Assembly constraints have no translation; refusal retained | No changed script evaluated |
| F47b | Assembly constraints have no translation; refusal retained | No changed script evaluated |
| F47c | Assembly constraints have no translation; refusal retained | No changed script evaluated |

SolidCraft 0.60.1 does expose curvature fillets, restricted to straight edges
between planar faces, with radius interpreted as equivalent circular setback.
That is insufficient evidence of an exact match to the Fusion G2 recipes, so the
existing named refusal is preserved. No recipe is promoted to exact in this change.
