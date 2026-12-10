Round 4

Implemented STEP snapshots of BaseFeature bodies, rolled after the feature,
with one temporary file per body and cleanup on failures. The payload is retained
as step_bodies on an explicit unsupported item. SolidCraft 0.60.1's command
catalog has file.import (path, opens a new design), but no verified inline STEP
body insertion command. BaseFeature emission remains blocked on that contract.
The design guard and marker restoration are unchanged; no save call was added.

Profile picks can carry an interior centroid checked against strokes of the
trimmed boundary. The emitter uses point picks with exact_regions. Existing loop
picks remain the fallback. Native sketch entities are tried for proxy curves.
Split accepts a direct evaluated plane and a single evaluated result body.
Parallel FromEntity starts are projected onto the sketch normal. Through-all
reads the feature's extentDirection and retains a native through-all fallback
when bounds are absent. Revolve symmetric extentType is recognized. Hole
OneSideToExtentDefinition is unwrapped through its extent.

Evidence: F29a validation reports three regions for its two intersecting circles.
F15c has half the expected volume and a one-sided COM; symmetric extent detection
addresses that cause. P20a/b cut commands point positively from the top face;
the direction source was corrected but needs real Fusion verification.
F36a emits two sequential fillets from one multi-radius Fusion feature; preserving
the simultaneous corner solution needs a verified multi-radius command contract.

Still blocked/unverified: inline STEP emission; F36a simultaneous fillets;
X11a curved ToEntity termination; X09a beyond native proxy resolution;
two-sided revolve and hole wrapper behavior in real Fusion. No new blanket
fallback or invented geometry was added for these cases. Occurrence, Move, G2,
and thin extrude remain refusals.

Validation: Python suite 67 passed. Added STEP cleanup and direct-plane split
regressions and a Rust point-pick emitter test. Cargo was not run, per lane rule;
Rust tests and real Fusion re-score remain for CI/runner. The 133 target has not
been measured or claimed.
