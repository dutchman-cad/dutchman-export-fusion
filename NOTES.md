# First-refusal groups

Computed with `python scripts/group-refusals.py <summary.tsv>` against the supplied
2026-12-10 local scored run. There are 24 differs-or-error rows; M09b is separately
not-run and is not a refusal. Counts reflect the first reported issue, not every
possible downstream issue.

| First issue | Count | Disposition |
| --- | ---: | --- |
| Non-planar sweep paths | 8 | Excluded: SolidCraft limitation |
| G2 fillets | 3 | Excluded: SolidCraft #30296 |
| AssemblyConstraintSet | 3 | Named reader refusal added |
| Body names | 3 | Already handled on branch |
| Native extents | 3 | Already handled on branch |
| Missing earlier profile sketch | 1 | Already handled by profile snapshot |
| Two-sided revolve extent | 1 | Already handled by TwoSidesAngleExtentDefinition reader |
| Thin extrude | 1 | Already handled on branch |
| Unexported profile curve | 1 | Named reader refusal added |

# Changes

The two largest remaining groups are assembly constraints and unexported profile
curves (the latter is the only remaining singleton after existing branch fixes).
AssemblyConstraintSet now has an explicit reader handler refusing the named
relationship: exporting occurrence placement alone cannot preserve assembly
relationships. Missing profile curves now identify their Fusion type and name,
including splines and ellipses, instead of incorrectly suggesting the curve belongs
to a different design. Neither case invents approximate geometry.

Python regressions cover three assembly names and three unsupported curve types.
Two synthetic neutral-model/golden pairs assert that refusal retains only the
preceding solid and that the warning preserves the reader's named reason. These
are partial-model goldens, not claims of successful assembly or spline conversion.
No private recipe geometry was copied into fixtures.

Shared emitter production changes: **none**. No byte-for-byte Inventor mirror is
needed. The shared emitter's golden test file alone gains refusal regressions.
No new SolidCraft command form is introduced.

# Validation

All 28 golden scripts evaluated successfully using the specified SolidCraft
0.60.1 executable, with `tests/golden` as the working directory. Per-file output
is kept in ignored `.lane/` logs.

Python tests were submitted through buildq (job 1796945982.281463-4d24dc14), but
queued behind six Dutchman jobs. They remain to be run; no passing result is
claimed. Rust golden regression tests remain for GitHub CI. No cargo commands
were run locally.
