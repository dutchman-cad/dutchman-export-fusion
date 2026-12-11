# Revolve extent handling

- Replaced the generic OneSideToExtentDefinition blocker with a precise refusal
  for to-object face or plane termination. Private recipe inspection confirms
  the affected designs use a plane target, not an angle extent.
- The shared emitter's `to` parameter takes a point. Selecting an arbitrary point
  from a plane does not establish the same termination, so no approximation is
  emitted. Existing angle, symmetric, two-sided, full-turn, and legacy point-target
  mappings remain unchanged.
- Added synthetic regression cases with an absent target and a plane target,
  both carrying an inactive angle that must not be exported.
- Unverified: live Fusion target/direction semantics for OneSideToExtentDefinition
  (including toEntity and any direction hint). No new API member reads were added.
  Live Fusion replay remains to be tested. Shared emitter unchanged; no Inventor
  port is required.

## Validation

- `git diff --check`: passed.
- `python3 scripts/check-oxford-comma.py`: passed, zero missing commas.
- Python suite and repeated comma check submitted through buildq job
  `1797031840.622347-b9caacf3`; queued at handoff, result not available.
- No cargo commands run. Live Fusion replay remains pending.
