# Fusion rule fillet and thicken slice

## Per construct

- Rule fillet: DONE for explicitly evaluated constant/variable edgeSets using
  the existing fillet reader. Emits solid.fillet with tangent_chain=false so
  the resolved selection is not expanded. Unresolved rule predicates/exclusions
  REFUSE BY NAME when no evaluated edgeSets are exposed. Native Fusion rule
  predicate evaluation is still blocked on a live API example; this is a reader
  limitation, not a missing SolidCraft command. Synthetic resolved sets do not
  establish native API availability.
- Thicken: DONE for a single selected face or named whole surface bodies,
  signed thickness, explicit symmetric mode and new/join/cut/intersect.
  A single face is copied by surface.offset(distance=0, chain=false), then
  passed to surface.thicken. Whole surface inputs require an earlier exported
  surface body (for example an isolated base STEP surface). Partial multi-face
  chains, unresolved tangent-chain selection, missing side mode, whole solids
  and new-component placement REFUSE BY NAME. Unequal two-sided thickness is
  not represented; live Fusion thickness/side-mode API validation remains
  required. No claim of missing commands.

## Evidence and checks

Read origin/exp-fus-rest:NOTES.md and released 0.60.2 command metadata for
solid.fillet, surface.thicken and surface.offset. Metadata is in .lane.
Added synthetic Python reader tests and Rust golden comparisons for both paths.
Both standalone goldens evaluate with CLI 0.60.2, exit 0. Thicken total solid
volume is 14400 mm3 (12000 mm3 box plus 2400 mm3 thickened planar face).
Python AST checks, neutral-model schema validation and final cargo fmt --check
and git diff --check passed. Initial fmt check required formatting, now applied.
No cargo build or test was run. Python test submission through buildq was
refused by its public-code CI policy (exit 2); draft GitHub CI must run Python
and Rust tests. No C# add-in/project exists here, so C# reader tests cannot be
added against a real implementation in this Fusion repository.

## Fixture expectations

Read the published score grid and Inventor round 12 results; no entries name
these constructs explicitly. No fixture id is claimed to flip: native source
exports and mass/face scorer agreement remain to be tested. In particular,
resolved synthetic edgeSets are not proof of native rule-filleting coverage.

## Shared changes

Mirror these additive shared edits into dutchman-export-inventor:
- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/models/rule_fillet.json
- tests/models/thicken.json
- tests/golden/rule_fillet.solidcraft.json
- tests/golden/thicken.solidcraft.json

New shared kind: thicken, with surface_bodies, thickness_mm, symmetric,
operation, targets, body_name and optional source_faces for exact face copies.
Existing fillet kind is reused without changes.
