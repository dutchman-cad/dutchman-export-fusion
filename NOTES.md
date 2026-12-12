# Hem translation

The shared Rust emitter is unchanged; no Inventor mirror update is needed.

Unverified Fusion API names in the previous synthetic hem adapter:
`HemFeature`, `hemType`, `edges`, `length`, `bendRadius`,
`isDirectionFlipped`, and `isFullLength`. The string type labels `single`,
`closed`, and `open` are not verified Fusion enum values. Reads of hemType
remain defensive; missing and unknown values produce named refusals.

The available source evidence cannot establish Fusion's length datum.
See docs/fusion-hem.md for the conditional derivation and the exact blocker.
The unsafe identity conversion is disabled. Synthetic extraction tests
check named refusals; the neutral model still exercises sheet.hem.

Validation:
- SolidCraft 0.61 run of tests/golden/sheet_hem.solidcraft.json: exit 0.
  Replay output and log are in .lane/hem-replay.json and .lane/hem-replay.log.
  No new golden was introduced: this is the existing neutral command contract.
- Oxford comma check: exit 0, zero missing commas.
- git diff --check: exit 0. Modified Python files parse successfully.
- Python acceptance suite submitted through buildq: refused, exit 2.
  The queue's public-code policy requires draft GitHub CI for this test.
  python3 -m pytest -q tests/py remains to run there.
