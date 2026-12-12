# Notes

## Shared files changed (mirror to the other exporter)

- `crates/solidcraft-emit/src/lib.rs`: `sheet_flange` accepts `start_setback` and `end_setback`
  (both together, neither negative) and passes them to `sheet.flange`.
- `crates/solidcraft-emit/tests/golden.rs`: tests for the two parameters. No golden or model file changed.
- `crates/solidcraft-emit/src/lib.rs`: `sheet_face` accepts an optional `gap_mm` (not negative) and sets
  it as `gap` on the base flange's sheet rule. SolidCraft closes corners with that rule's gap, so an
  exporter that maps flange corners needs it.
- `model-schema/model.schema.json`: `sheet_face.gap_mm`.
- `crates/solidcraft-emit/tests/golden.rs`: a test for `gap_mm`. No golden or model file changed.
