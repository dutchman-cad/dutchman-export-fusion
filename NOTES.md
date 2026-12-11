# Shared exporter sync

Copied `crates/solidcraft-emit`, `model-schema`, `tests/golden`, and
`tests/models` verbatim from the Inventor `inv-r7` worktree. Its HEAD was
`9d2d3f5` at copy time (the brief referenced the earlier `f70f396`).

The sync carries extractor warnings into emitter diagnostics, body mirror
combine options, selected-feature mirror goldens, standalone contour flange
emission and schema support with direction goldens, and the loft edge-count
mapping refusal golden. Shared expectations have not been edited here.

No Fusion-side fix was identified by static review: the schema changes are
additive, existing mirror inputs remain accepted, and the only fixture with
nonempty extractor warnings is the imported Inventor loft refusal. Its shared
test explicitly checks those warnings rather than requiring an empty list.
The Fusion CLI already reports emitted warnings on stderr.

## Validation

- Recursive diffs of all four shared paths against `inv-r7`: identical.
- JSON inspection: 126 model fixtures; only the Inventor loft refusal has
  nonempty extractor warnings.
- `git diff --check`: passed.
- Python suite submission through buildq was refused by its public-code CI
  policy; no job is running. The draft's existing Python CI job installs pytest
  and jsonschema and runs `python -m pytest -q tests/py`, including schema
  validation of every shared model. Results are pending.
- No cargo commands were run. Rust emitter/golden and Fusion CLI tests remain
  for the draft's existing GitHub CI, along with SolidCraft golden replay.
