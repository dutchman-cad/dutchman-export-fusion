# Notes

## Shared files changed (mirror to the other exporter)

- `crates/solidcraft-emit/src/lib.rs`: `sheet_flange` accepts `start_setback` and `end_setback`
  (both together, neither negative) and passes them to `sheet.flange`.
- `crates/solidcraft-emit/tests/golden.rs`: tests for the two parameters. No golden or model file changed.
