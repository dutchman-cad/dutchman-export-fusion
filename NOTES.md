# Fusion remaining skips, part A

## Evidence and selection

The requested `ls -t /var/home/ray/builds/fixtures-lead/fusexp*/results.json`
and corresponding `summary.txt` glob have no matches on this machine.
The available `fusion-common-private/results.json` contains native fixture
creation status, not exporter non-match/first-failure rows. Used the explicitly
provided published scoreboard instead:
`/var/home/ray/builds/fixtures-lead/static-site/state/scoreboard-published/score.json`,
`exporter.fusion`. Counted each non-match row once by the first
`<kind> is not supported` occurrence; failures without that text stay separate.
The reproducible counting script and output are in `.lane/`.

Published: 2026-12-11T04:30:41.117539Z
| First unsupported kind | Non-match rows | Fixture IDs |
| --- | ---: | --- |
| FilletFeature | 35 | F03a, F03b, F27a, F27b, F27c, F32b, F36a, F36b, F46a, F46b, F46c, F50a, M01a, M01b, M01c, M01d, M01e, M01f, M02a, M02b, M03a, M03b, M04a, M04b, M05a, M05b, M06a, M06b, M10a, P04a, P04b, P04c, X14a, X14b, X15b |
| (no unsupported kind) | 19 | E01c, E03e, F04e, F20d, F29b, F29c, F29d, F32a, F35a, M07a, M07b, M08a, M08b, M09a, M09b, M11a, M11b, X10g, F29a |
| ConstructionPlane | 13 | E01b, E01d, E01e, E01f, E03a, F20b, F45a, F51a, F51b, P20a, P20b, X11a, X11b |
| RevolveFeature | 11 | F06a, F06b, F15a, F15b, F15c, F15e, F15f, P02a, P02b, X13a, X13b |
| HoleFeature | 9 | D04a, D06a, F04a, F04b, F04c, F04d, F35c, P03a, P03b |
| BaseFeature | 8 | F13a, F13b, F50b, X10a, X10b, X10c, X10d, X10e |
| ExtrudeFeature | 4 | E02e, F20c, P19a, X09a |
| Occurrence | 3 | F47a, F47b, F47c |
| SplitBodyFeature | 2 | E03b, E03c |
| MirrorFeature | 2 | P09a, P09b |
| MoveFeature | 1 | F22c |

Every named kind in this table already has an explicit reader in
`addin/extract/model.py` on this branch, including the leading FilletFeature
(35), ConstructionPlane (13), and RevolveFeature (11). These published rows
therefore cannot establish a most frequent *unimplemented* kind on this branch.
No new kind is claimed. A current full exporter pass is needed to select one
without inventing evidence. Scope is limited to the leading construct, fillet.

## FilletFeature: refused by name where geometry cannot be preserved

Done: reject VariableRadiusFilletEdgeSet with isChordLength enabled. The
existing reader previously built variable-radius endpoint data, then overwrote
fillet_type with chord. The shared emitter selects one type for solid.fillet;
that combination cannot preserve both meanings. It now produces an unsupported
FilletFeature entry naming the source feature and the incompatible edge-set
kind, with a warning, rather than exporting a constant chord fillet.
Ordinary endpoint-variable and constant chord fillets retain their mappings.

Expected fixture flips: none claimed. The published first-failure strings do
not identify fillet edge-set options. Fresh Fusion export and source mass/face
scoring are required to establish any flips among the 35 fillet fixture IDs.
This refusal prevents an approximation; it does not claim scorer equivalence.

## Shared changes

None. No new construct/schema/emitter/model/golden is added. Existing
`fillet_variable` and `fillet_chord` model/golden pairs cover the separately
representable cases. The unsupported combination deliberately emits no solid.

## Validation

- Targeted Python extraction regressions: 3 passed (176 deselected), covering
  named variable-chord refusal, endpoint-variable mapping, and chord mapping.
- `git diff --check`: passed.
- Remaining: current Fusion full pass, source mass/face scoring, and CI.
  No Rust or golden evaluation was run; shared emission is unchanged.
