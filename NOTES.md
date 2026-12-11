# Fusion feature readers, batch 4

## Grid priority and expected flips

Read scoreboard-published/score.json, generated 2026-12-10T22:00:37.170761Z.
Before implementing Path Pattern, counted exporter.fusion recipe first_failure
entries naming each requested feature type: PathPatternFeature 0, LoftFeature 0,
CoilFeature 0, ThreadFeature 0, RibFeature 0, WebFeature 0, EmbossFeature 0.
All tied; Path Pattern was selected first. Recounting the unchanged snapshot
before reviewing each remaining construct gives the same zero counts.
Substring `rib` in `AttributeError` is not a RibFeature failure.
No individual fixture flip is claimed: no published first failure identifies
these constructs, and no live Fusion export/source scorer ran on this branch.

## Coverage

- Path Pattern: added a reader for one finite straight world-space line, zero
  startPoint, identical orientation, spacing or extent, integral quantity,
  signed distances and opposed path direction. Emits the existing rectangular
  pattern kind; a straight path with fixed orientation has the same transforms.
  Curves, chains, symmetric distribution, nonzero or unavailable startPoint,
  unknown orientation/distance modes, invalid quantities, suppressed elements,
  unsupported seed selections and travel beyond the finite line refuse by name.
  Sketch-local geometry is refused rather than interpreted as world space.
  Synthetic Python extraction regressions and an additive neutral model/golden
  exercise this subset. Live Fusion API behavior remains to be verified.
- Loft: refused by name, including sections/correspondence, rails, centerline
  and end conditions. No exact loft emitter exists in this neutral pipeline.
  Export implementation remains incomplete.
- Coil: refused by name, now explicitly naming coil type, diameter,
  pitch/revolutions/height, section shape, taper and end conditions. Existing
  sketch-profile coil kind is not a verified Fusion native coil mapping.
  Export implementation remains incomplete.
- Thread: modeled geometry refuses; cosmetic thread also refuses rather than
  silently dropping the feature. Missing isModeled is now diagnosed as unknown,
  not misclassified as cosmetic. No exact modeled thread emitter exists.
- Rib/Web: refused by name for profile extension and thickness direction;
  exact trimming/extension geometry remains unimplemented.
- Emboss: refused by name for surface wrapping and depth; exact wrapped geometry
  remains unimplemented.

Existing parameterized Python tests cover named refusals for all these feature
classes and distinguish modeled from cosmetic Thread. No C# code was changed:
this is the Fusion add-in repository. Refusals are not completed exports and
no source mass/face agreement is claimed. The full requested export coverage
remains blocked on the missing exact geometry translations listed above.

## Shared changes

Lead must mirror these additive shared files to the Inventor repository:

- tests/models/path_pattern_line.json
- tests/golden/path_pattern_line.solidcraft.json

No schema or emitter implementation changes. Added a Rust golden test in
crates/solidcraft-emit/tests/golden.rs (outside the shared src subtree).

## Validation

- Python AST syntax checks and new fixture JSON parsing passed.
- git diff --check passed.
- Released SolidCraft 0.60.2 CLI evaluated path_pattern_line.solidcraft.json
  successfully: 18000 mm3, 6 faces, no feature errors; log .lane/path-eval.log.
  This validates the neutral program, not agreement with a Fusion source.
- Python extraction regressions submitted through buildq job
  1796958548.769288-0b31874a, queued behind seven dutchman jobs. Still to run;
  script .lane/check-path.sh writes .lane/python-tests.log.
- Still required: Python regressions, CI Rust golden comparison, live Fusion
  export and mass/face scoring, and Inventor shared fixture validation.
- No cargo or C# compilation run here.
