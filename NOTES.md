Round 7
=======

Implemented
-----------
* Read TwoSidesAngleExtentDefinition.angleOne/angleTwo for revolves instead of
  refusing the extent when the legacy feature-level angles are unavailable.
  Existing emitter angle2 support is covered by a new Rust golden.
* Named BRepBody moves emit solid.move with an evaluated row-major rigid matrix.
  Only translation cells convert cm to mm. Scale, reflection, nonfinite and
  nonaffine matrices refuse explicitly. Missing body inputs remain refused.
* Named BRepBody removals emit solid.remove. The 0.60.1 commands catalog does
  contain this command; the earlier claim that it lacked body deletion was wrong.
* Added Python regressions and move/remove/revolve-two-sides Rust golden fixtures.
  Partial export and per-feature rollback remain unchanged.

Verification
------------
* Read installed SolidCraft 0.60.1 commands into .lane/commands-r7.json.
* Python syntax, test JSON parsing, and git diff --check passed.
* Submitted Python suite and hand-authored move/remove eval probes through buildq
  (job 1796908297.152975-07e0b490). Queued behind eight Dutchman jobs at handoff;
  no Python or kernel result is claimed. Logs/output are under .lane when run.
* No Cargo commands run. Rust goldens require GitHub CI.
* Existing saved run contains emitted scripts and reports, not a fresh extraction
  from the modified Fusion add-in. No fixture re-score or full Fusion comparison
  was performed. >143/170, silent 0 and no losses are NOT established.

Outstanding requested cases
--------------------------
* F15b: extent decoding implemented, but needs fresh Fusion extraction and eval
  against report volume 23561.944901923445 mm3 (and center/area).
* F15f revolve to plane: refused; catalog solid.revolve.to exists, but plane-to-
  target-point and angular-side equivalence has not been verified.
* F51a/b through-all join/new: refused. Catalog to_next exists, but saved F51a
  script uses both through_all and through_all2 from a profile inside material;
  one-sided to_next cannot simply replace that two-sided extent.
* F20d thin extrude: refused; catalog supports thin/thickness/side, but Fusion
  wall-location and thickness equivalence have not been verified.
* F22c move: translation implementation and golden added; fresh extraction,
  selected-body identity, and eval comparison still required.
* E03e PathEntity profile and X09a foreign profile curve: refused; exact trimmed
  profile reconstruction remains unverified.
* X11a non-plane to-entity: refused; catalog supports to/extend_to_face, but face
  pick identity and extent equivalence have not been verified.
* Two remove-body recipes: command mapping implemented; fresh extraction must
  verify removed-body collections and names and compare remaining bodies.

This round is incomplete against the requested acceptance threshold. Catalog
support alone is not proof of Fusion equivalence; the remaining refusals have
not been replaced by guessed dimensions or altered designs.
