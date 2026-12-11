# Merge resolution

Only the five conflicted source/test/schema files were edited. The incoming
reader registrations, models, and golden files were preserved without edits.
Git's index remains untouched; the lead must stage the resolved files.

- `addin/extract/features.py`: ours contributed Combine, Offset Faces, thread,
  coil, emboss, and draft readers; theirs contributed loft, rib, and web
  readers. Kept both sets of functions. Removed stale generic refusal reasons
  for these explicitly registered readers. Their option-specific refusals
  remain in the readers.
- `crates/solidcraft-emit/src/lib.rs`: ours contributed native coil/thread/
  emboss/draft command emission; theirs contributed loft/rib/web dispatch.
  Kept both match arms alongside existing Combine, Offset Faces, and fillet
  emission.
- `crates/solidcraft-emit/tests/golden.rs`: ours contributed Combine, Offset
  Faces, chord fillet, native coil, thread, draft, and emboss golden tests;
  theirs contributed loft/rib/web goldens and loft guide mapping assertions.
  Kept all tests with separate, balanced function bodies and test attributes.
- `model-schema/model.schema.json`: ours contributed Combine, Offset Faces,
  native coil, thread, emboss, and draft kinds and definitions; theirs
  contributed loft, rib, and web. Joined the kind enums, oneOf references,
  and definitions with the necessary commas and object closures.
- `tests/py/test_extract.py`: ours contributed Combine/Offset Faces readers
  and refusals plus thread/draft reader tests; theirs contributed loft
  sections/guide refusal and rib/web curve/option tests. Kept all tests.
  The bare LoftFeature refusal now expects missing sections, matching its
  explicit reader rather than the obsolete generic rails refusal. Checked
  `_FEATURES`: loft/rib/web and thread/coil/emboss/draft override fallback
  registration; Combine and Offset Faces are explicitly registered too.

## Validation

- Schema JSON loads, and all nine merged feature definitions exist.
- Python syntax parsing passes for both resolved Python files.
- `cargo fmt --all -- --check`: passed (also parses the merged Rust).
- `git diff --check`: passed.
- Repository conflict-marker search: no markers found.
- SolidCraft CLI 0.60.2 evaluated every golden from `tests/golden`: 58/58 pass.
- `python3 -m pytest -q` submitted through buildq (job
  `1796958964.307678-6b255f03`), with cache/log output under `.lane`.
  Still queued: no eligible worker available. No pytest result is claimed;
  the full Python check remains to run when a worker is free.
- Rust compilation and Rust golden tests remain for CI; no cargo build/test
  was run on this machine.
