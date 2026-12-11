# Profile curve evidence and exact geometry

The 22593fe TSV has 401 recipe rows, 80 containing the historical
“a profile uses a curve that is not exported” warning. All 80 match the local
`cfr-main-check/builders/dist/fusion/fixture_job.py` RECIPES declarations.
The following counts cover declared sketch entities across those recipes,
including nested assembly components. They count constructions, not Fusion
runtime curve objects or individual warning occurrences (the notes are truncated).

| Recipe construction | Entities | Affected recipes containing it |
| --- | ---: | ---: |
| Center rectangle | 86 | 73 |
| Circle | 48 | 47 |
| Two-point rectangle | 35 | 32 |

Reproduce with `python3 scripts/count-profile-curve-recipes.py TSV FUSION_FIXTURE_JOB`.
The supplied TSV is `/var/tmp/fleet/fixtures-lead/fusion-22593fe.tsv`.
There are no ellipse, spline, conic, text, offset, or projection declarations in
these 80 generated recipes. Assigning their warnings to those curve kinds would
be unsupported by this evidence. Rectangles resolve to lines, already exported;
assembly identity and profile selection need live Fusion inspection to identify
the historical cause (A01a included). This change does not claim to repair all
80 recipes.

## Translation

Existing lines, signed circular arcs (including three-point constructions), and
circles retain their IDs and construction flags. Offsets and projections that
resolve into these collections use their evaluated geometry.

Sketch fitted splines, control-point splines, ellipses, elliptical arcs, and
conic curves now use their evaluated geometry, converting analytic geometry via
Fusion's `asNurbsCurve` when available. No fit-point interpolation or sampling is
used. SolidCraft 0.61 accepts clamped, nonperiodic B-splines of degree 1–9 and
positive-weight rational quadratics; the extractor enforces that contract,
including planarity, knot multiplicity, and finite coordinates. Profile references
retain the original Fusion curve token.

Periodic/unclamped geometry, nonquadratic rational splines, unavailable NURBS
conversions, and construction splines remain unregistered. Construction splines
are refused because the existing shared emitter removes their construction flag.
Text remains unregistered. A consuming profile receives the existing named
curve refusal; it is never silently approximated. Native periodic ellipses and
splines still require an exact clamping implementation before they can export.

## Verification and shared files

The released 0.61.0 CLI successfully ran `.lane/probe.json`: a rational quadratic
with points [[10,0],[10,5],[0,5]], weights [1,sqrt(0.5),1], and knots
[0,0,0,1,1,1]. It returned curve ID `s1` and a solved sketch. The probe tests
an open elliptical quadrant, so zero closed profiles is expected.

No changes to crates/solidcraft-emit, model-schema, tests/golden, or tests/models.
No emitter change means no new emitter golden is required.
Python tests cover profile identity, unit conversion, rational conversion, and
refusal of periodic, invalid, spatial, and higher-degree rational geometry.
Buildq refused the Python checks because this public code must use draft GitHub
CI. The Python suite is pending CI; no cargo command was run.
