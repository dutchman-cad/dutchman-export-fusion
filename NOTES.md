# Shared drawing lane

The shared schema remains `dutchman-export.model/1`. Optional drawing data is
additive; drawing-only models retain the existing required fields.

Mirror these changed shared files into the Inventor exporter byte for byte:

- `model-schema/model.schema.json`
- `model-schema/solidcraft-drawing-commands.json`
- `crates/solidcraft-emit/src/lib.rs`
- `crates/solidcraft-emit/src/drawing.rs`
- `crates/solidcraft-emit/tests/golden.rs`
- `tests/models/drawing_base.json`
- `tests/models/drawing_external.json`
- `tests/golden/drawing_base.solidcraft.json`
- `tests/golden/drawing_external.solidcraft.json`
- `docs/drawings.md`

Other changed files are `README.md`, `CHANGELOG.md`, and this `NOTES.md`.
The copied `docs/inventor-drawings-note.md` was read and removed as requested;
it was untracked at lane start.

The CLI has drawing commands. Inline base views and sheets build. Projected
views, section views, and all dimensions remain blocked on generated view IDs:
the documented command script has no result binding. Linked source base views
fail in SolidCraft with #3890. The emitter refuses these cases explicitly.
See docs/drawings.md for the exact inventory and probe evidence. No Fusion
extraction was changed. The drawing recipes remain unsupported.

Validation: both new golden scripts built with the released 0.61 CLI. The
external-source fixture uses a generated box design beside its script in
`.lane/`. Both models pass Draft 2020-12 schema validation. Formatting and diff
whitespace checks pass. The Oxford comma check reports zero missing commas.
The targeted Rust command `cargo test -p solidcraft-emit drawing` was submitted
through buildq; buildq refused it under the public-code CI policy. Rust tests
remain for the draft's GitHub CI. No job is queued or running.

## Projected-view follow-up (0.62)

Changed shared file to mirror: `docs/drawings.md`.
Other changed files for this follow-up: `CHANGELOG.md` and `NOTES.md`.
The 0.62 control script passes. Thirteen negative probes reject explicit base
IDs and names, downstream names, a nonexistent ID and tested binding forms.
Sections and linear dimensions also reject names. No verified static-script
binding was found, completing the brief's blocker branch. Dependent-view
emission and goldens remain blocked by the CLI limitation. No Rust code
changed and no buildq job was started.
