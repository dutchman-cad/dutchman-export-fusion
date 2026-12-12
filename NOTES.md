# Notes

## Shared files changed (mirror to the other exporter)

- `crates/solidcraft-emit/src/lib.rs`: `sheet_flange` accepts `start_setback` and `end_setback`
  (both together, neither negative) and passes them to `sheet.flange`.
- `crates/solidcraft-emit/tests/golden.rs`: tests for the two parameters. No golden or model file changed.

## Fusion square corner relief lane

No additional shared emitter, model-schema, tests/golden, or tests/models
changes were required. The prior setback changes listed above still need
mirroring to Inventor. Square relief changes are confined to the Fusion
extractor, fake-object tests, the measurement script, and documentation.
Both CLI releases match the parameterized shared emitter golden; a fresh
Rust emitter replay remains pending because the buildq build exited 130.
## Pattern spacing and base body identity

- Correct the Fusion PatternDistanceType mapping in the extractor (Extent = 0, Spacing = 1), including straight path patterns.
- Read base flange body identity after the feature; refuse missing or ambiguous results by feature name.
- No shared emitter, schema, golden, or model files changed for this correction. The existing sheet face emitter already forwards `body_name`.
- Diagnostic script corrections evaluate successfully with SolidCraft 0.60.1; both mass-shift cases match recorded Fusion volume, area, and centre of mass.
- Python regression execution remains for GitHub CI: buildq refused the public-code job under its CI policy.

## Fusion Straight two-offsets relief lane

No shared emitter, model-schema, tests/golden, or tests/models files changed.
Both 0.61.0 and 0.62.0 fail four F54c volumes through a freshly built shared
emitter: edge-flange rule dimensions do not affect these cuts. A diagnostic
base-rule change matches all five but is not an export mapping. Keep the
named Straight refusal; see docs/fusion-two-offsets-flange.md and
scripts/measure-straight-relief.py. The existing shared changes above still
need mirroring to Inventor; this lane adds none.
