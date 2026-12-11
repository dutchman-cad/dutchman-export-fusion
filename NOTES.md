# Notes

## Root-timeline construction geometry in assemblies

- Change: `addin/extract/assembly.py` assigns a construction plane, axis or point with no
  `parentComponent` to the root component (identity transform, no occurrence of its own).
  It is emitted through the existing part path, so it is a `construction_plane` timeline
  entry of the root geometry document. Any other feature with no owner is still refused.
- No change to `crates/solidcraft-emit`, schema or goldens; shared files are untouched.
- Should unblock: 26 of 401 test assemblies that failed with
  `PlaneN: timeline feature has no component owner`. Not yet re-run on the corpus.
- Tests: `tests/py/test_assembly.py` (root plane without parent, with root parent,
  used by a joint, sub-component plane unchanged, unowned feature still refused).
