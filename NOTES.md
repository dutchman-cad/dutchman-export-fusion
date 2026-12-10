Round 6
=======

Implemented
-----------
* Base-feature STEP persistence: emit writes extracted STEP payloads beside the
  script and records relative paths and source body names in
  <script>.sidecars.json. Numeric suffixes keep Fusion names out of paths.
  Linked insertion remains refused: imported body identity and placement have
  not been verified. This does not yet recover the eight base-feature recipes.
* F50b empty base: an explicitly empty body collection becomes an empty_base
  no-op, with schema and emitter support. A missing collection still refuses.
  The baseline report also refuses Extrude1 for a missing earlier profile sketch;
  this change alone is not expected to rebuild F50b.
* Python extractor regression and Rust emitter/CLI regressions added. The rollback
  guard is unchanged. Partial export and warnings remain enabled.

Remaining recipes and verification
----------------------------------
* Three G2 fillets: 0.60.1 catalog DOES support type: curvature (alias g2),
  limited to straight edges between planar faces with planar end faces.
  Existing refusal retained pending Fusion-versus-kernel volume verification.
* Three assembly occurrences: component.insert_design supports matrix placement
  and reuse. Existing refusal retained pending shared-body identity and instance
  mapping verification; catalog support alone does not establish equivalence.
* Two remove-body recipes: existing named no-body-delete refusal retained.
* F15b/F15f two-sided revolve: existing extent handling/refusals unchanged;
  second-angle and to-face equivalence still need investigation.
* F51a/F51b through-all join/new: existing refusal retained; arbitrary distance
  substitution would not establish matching material extents.
* E03e PathEntity profile: unchanged; evaluated profile reconstruction unverified.
* F20d thin extrude: unchanged; wall-thickness translation unverified.
* F22c move: unchanged; transform translation unverified.
* X09a foreign profile curve: unchanged; profile reconstruction unverified.
* X11a non-plane to-entity: existing evaluated-plane refusal retained.

Checks
------
Read the installed 0.60.1 commands catalog; scratch copy is in .lane.
Python suite submitted through buildq, queued at handoff (no result).
No cargo commands run, per brief; Rust tests need GitHub CI.
No STEP/eval comparison or fixture re-score completed. The supplied run contains
emitted scripts and validation reports, but the JSON files inspected did not
contain neutral timeline STEP payloads usable for an insertion probe.
Acceptance (>143/170, zero silent mismatches, zero losses) is NOT established.
