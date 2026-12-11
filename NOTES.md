# Shared hole CI reconciliation

The Fusion hole lane (`origin/exp6-fus-hole`, fd88e46) intentionally preserves
countersinks with conical drill tips, drilled holes, and cosmetic tap metadata,
and refuses modeled/unknown threads during emission. The Inventor shared import
(140a154) adds blind drilled, flat countersink and spotface fixtures, angle
validation, and a conical-bottom refusal. `origin/exp6-inv-hole` is not present
in this clone; its shared changes were reviewed through that import instead.

The import's blanket non-simple conical-bottom guard rejects Fusion's existing
118-degree countersink fixture. SolidCraft 0.60.2 supports this geometry, so the
guard now applies to counterbores only. The countersink regression covers 90,
118 and 180 degrees. Counterbore conical bottoms and invalid angles still refuse
by feature name. Modeled/unknown thread guards and extraction refusals remain.

The refusal test incorrectly expected emit() to return an error. Feature errors
are deliberately caught, their commands rolled back and named warnings returned.
The test now checks the warning's feature name and reason and verifies that no
hole commands escaped. No production error policy was changed.

No goldens were regenerated: after fixing the emitter, all existing hole models
and goldens agree. Model/schema files need no edits. This avoids replacing a
supported Fusion countersink with a refusal or flattening its drill tip. Shared
changes for the lead to mirror are crates/solidcraft-emit/src/lib.rs and
crates/solidcraft-emit/tests/golden.rs; existing shared fixtures remain intact.

Validation:
- Read golden.rs check(): normalized script equality plus empty warnings, and
  reviewed emit()'s checkpoint rollback/warning path for refused holes.
- .lane/check-holes.py independently reconstructs emit_hole's command mapping
  for eight existing hole models and compares it to their golden hole commands:
  all eight pass. This is a source-level audit, not Rust execution or a claim
  that the complete Rust golden integration tests ran.
- Evaluated all eight corresponding goldens directly from tests/golden with
  released solidcraft-cli 0.60.2: all exit 0. Logs: .lane/check-*.log.
- cargo fmt --all -- --check and git diff --check pass after formatting.
- Requested python3 -m pytest -q through a buildq --work job (bytecode disabled,
  pytest cache under .lane). Buildq exited 2 before execution: public-code jobs
  must use draft GitHub CI. No bypass attempted; Python tests remain for CI.
- Rust compilation and integration tests remain for GitHub CI; no cargo build or
  cargo test ran on fleet.
