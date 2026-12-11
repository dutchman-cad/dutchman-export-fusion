# fusion-hem2 integration

Resolved file contents against origin/shared-unfold at
4a2f96f1c4fe13ebf94e3dd2ddf865c9d4b1d257 (PR #13).
Git metadata writes are prohibited in this lane, so no merge commit or merge
ancestry was recorded; the lane runner will commit the unstaged resolution.

## Conflicts and resolutions

- crates/solidcraft-emit/src/lib.rs: took shared-unfold in full, including its
  hem edge validation, base sheet body naming, unfold/refold identity checks,
  and hidden occurrence visibility propagation and warning behavior.
- tests/golden/sheet_{unfold,refold}.solidcraft.json and
  tests/models/sheet_{unfold,refold}.json: took shared-unfold's complete files,
  including the established Sheet body identity.
- crates/solidcraft-emit/tests/golden.rs: took shared-unfold in full, restoring
  its hidden occurrence coverage and unfold/refold identity refusal tests.
- Restored shared-unfold's assembly_hidden model and golden, absent from the
  stale copy. No expected values were independently edited or regenerated.
- CHANGELOG.md: retained both shared-unfold's Formats entries and fusion-hem's
  History entries, including their documentation lines.
- All tracked files under crates, tests/golden, tests/models, and model-schema
  are byte-for-byte identical to shared-unfold, including shared files that
  did not need changes.

The fusion-hem add-in extractor and HemFeature dispatch remain unchanged,
with the existing fake API tests and README contract retained. No fusion-only
emitter or schema modifications were reapplied. Live Fusion API verification
remains pending as already described by the original hem change.

## Verification

Validation results are recorded below after the static checks. No cargo build
or test is run in this lane; runtime and integration tests remain for CI.

- PASS: all 246 upstream shared files compared byte-for-byte using git show.
- PASS: cargo fmt --all -- --check (Rust parsing and delimiter validation).
- PASS: all shared JSON files parsed; touched Markdown braces balanced.
- PASS: hem extractor, dispatch, and Python tests parse and are unchanged.
- PASS: git diff --check.
- The literal git diff origin/shared-unfold -- crates tests/golden tests/models
  model-schema still lists the two restored assembly_hidden files as deleted
  because git diff ignores untracked files. Their working-tree bytes match
  upstream exactly; the diff becomes empty when the runner stages them.
- No runtime tests run; cargo tests are prohibited by this brief. CI remains
  responsible for emitter golden tests and Python extraction tests.
