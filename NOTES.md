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
