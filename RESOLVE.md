# Merge resolutions

- `addin/extract/features.py`: retained the existing Combine/Offset Face and thread/coil/emboss/draft/loft/rib/web readers alongside the incoming Press Pull reader and shared fillet/chamfer work. Combined the additive reader blocks. Kept only Thicken and Rule Fillet in the generic refusal reasons, using the incoming detailed explanations, because all other listed kinds have dedicated readers.
- `addin/extract/model.py`: retained all existing reader registrations and added Press Pull. Removed the duplicate Offset Face registration and restricted the fallback refusal registrations to Thicken and Rule Fillet.
- `crates/solidcraft-emit/tests/golden.rs`: retained coil, thread, draft, emboss, loft, rib, web and loft guide tests, then added the variable/setback fillet golden test as a separate test with its own attribute and balanced function braces.
- `tests/py/test_extract.py`: retained thread, draft, loft and wall tests alongside incoming variable fillet, asymmetric chamfer and resolved Press Pull tests. Updated the Rule Fillet refusal assertion to match the retained detailed rule-predicate explanation. Incomplete-input refusal tests for dedicated readers remain because they verify unsupported options, rather than blanket refusal of those kinds.

The already-applied emitter and schema changes were left untouched; the schema loads as JSON.

## Validation

- All 60 `tests/golden/*.solidcraft.json` files evaluated successfully with the specified SolidCraft 0.60.2 executable, from `tests/golden`.
- Schema JSON load: passed.
- Python AST parsing for the three resolved Python files: passed.
- Conflict-marker scan across repository source files: no remaining markers.
- `git diff --check`: passed.
- `python3 -m pytest -q`: submitted through buildq (job `1796959132.505777-7b7cea20`), queued behind nine Dutchman jobs; result pending. Lane rules require finishing rather than waiting for a slot.
- Rust test function boundaries reviewed; `rustfmt --check` could not run because `rustfmt` is unavailable. Rust compilation remains for CI.

All changes are left uncommitted and unstaged by this lane. Git's unmerged index entries remain for the lead to stage.
