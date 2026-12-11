# Shared sheet body identity

Base sheet flanges now pass through `body_name`, which registers their identity for
later unfold/refold commands. Both operations refuse an input body whose name was
not established by an emitted command.

## Verification

All 121 `tests/golden/*.solidcraft.json` scripts were proved with the released
SolidCraft CLI 0.61.0 (`run <script> --quiet`, exit 0). This includes
`sheet_unfold`, `sheet_refold`, `sheet_hem`, `assembly_hidden`, and
`assembly_nested_mate`. Detailed per-script exit results are in the lane-local
`.lane/golden-results.json`; per-script logs are also under `.lane/`.
The two STEP fixtures (`base_step` and `inventor_derived_snapshot`) were rerun
from `tests/golden` to resolve their relative STEP sidecar, as CI does.

All 115 model fixtures have corresponding goldens. Added an exhaustive Rust test
that compares every model's emitted script to its golden using the same numeric
normalization as `check`; intentional refusal fixtures retain their existing
warning assertions. Added refusal coverage for both fold operations with missing
or mismatched base body names, in strict and warning modes.

`cargo fmt --all -- --check` and `git diff --check` pass.
Rust emission comparisons and refusal tests have not been executed: this brief
forbids cargo except formatting. They remain for GitHub CI. GitHub run logs were
not accessed (the brief specifies no gh), so the prior Rust job failure is not
independently attributed here.
