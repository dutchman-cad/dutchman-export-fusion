# Fusion bundle 7 synchronization

## Upstream integration

Compared HEAD (`11d29c1`) with `origin/main` (`ceca3de`) using their
merge base (`d00e99e`). Applied a three-way file merge and reviewed conflicts
in CHANGELOG.md, README.md, the assembly, feature, and model extractors,
and their Python tests. The lane already contains the upstream feature
mappings and documentation, extended by subsequent bundle work. Retained
those extensions, including corners, contour flanges, hems, thin-wall enum
compatibility, assembly visibility, and exact revolve handling. Upstream
changelog entries were already present; retained them without adding duplicates.
No extractor, schema, fixture, or README content change was needed.

A Git merge commit could not be created: the lane prohibits writing Git
metadata, and Git's merge-tree operation failed with a read-only filesystem
error. The integration above is at the working-file level; origin/main ancestry
still needs recording by the owner outside this restricted lane.

## Rust corrections

- Removed the consecutive duplicate `#[test]` before
  `sheet_flange_corner_matches_golden`.
- Restored the unnamed-body warning wording in the emitter. Commit `a83d372`
  (Combine six Fusion mapping and diagnostic branches) replaced “was not named”
  with “has no exact exported body identity”. The body identity guard still
  refused removal correctly; its diagnostic broke the existing test contract.
  Kept the guard and its explanation of missing exact correspondence, restoring
  “was not named”. The test expectation is unchanged.

## Shared files to mirror byte for byte

These are all changed files under the shared paths:

- `crates/solidcraft-emit/src/lib.rs`
- `crates/solidcraft-emit/tests/golden.rs`

No files changed under `model-schema`, `tests/golden`, or `tests/models`.

## Validation

- `python3 scripts/check-oxford-comma.py`: passed, 0 missing commas.
- `cargo fmt --all -- --check`: passed.
- `git diff --check`: passed.
- Conflict marker scan: passed.
- `python3 -m pytest -q tests/py`: not run. The requested buildq work job
  was refused by its public-code CI policy, which requires a draft push and
  GitHub CI. No local test bypass was used.
- Rust compilation, the golden tests, and the body-name tests await GitHub CI;
  this brief prohibits local Cargo execution except formatting.
