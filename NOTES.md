# fusion-bundle-4 merge notes

Merged in order onto fusion-bundle-3: shared-unfold (#13), fusion-hem2 (#25),
fusion-asm-planes (#26), fusion-joint-origin (#27).

## Conflicts and resolutions

- CHANGELOG.md (every merge): kept every entry. Moved the root construction plane entry
  and the joint origin entries under Assemblies, and added the Oxford comma.
- README.md (hem2): kept the sketch curve, thread and hem paragraphs.
- tests/py/test_extract.py (hem2, joint-origin): kept both sets of tests.
- tests/py/test_assembly.py (asm-planes, joint-origin): kept both sets of tests.
- addin/extract/assembly.py, owner of construction items: axes and points are skipped
  with Info notes (bundle-3). Planes read their owner from `component` (asm-planes). A plane
  with no `component` attribute at all falls back to the root part (bundle-3); a plane whose
  `component` is present but empty is still refused (asm-planes). Both test sets pass unchanged.
- addin/extract/assembly.py, grounding: both branches fix nested occurrences; kept the
  `nested_in` form from joint-origin, which behaves the same for the bundle-3 test.

## Shared files

Compared with origin/shared-unfold, crates/solidcraft-emit, model-schema and
tests/golden/tests/models differ only because of bundle-3's sheet_flange fixtures
(three models, three goldens) and their entries in crates/solidcraft-emit/tests/golden.rs.
No merged branch changed them on purpose.

## Checks

- `python3 -m pytest -q tests/py`: 353 passed.
- `python3 scripts/check-oxford-comma.py`: 0 missing commas.
- Bracket counts balanced in every touched Python file; all JSON files parse.
- No cargo run on this host.
