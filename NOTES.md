# Two-sided extrusion tapers

The pass table's matching blockers are two-through-all extent cases. Distance-based
extrudes already preserve independent taper and taper2 values, including zero.
SolidCraft CLI 0.61.0 `commands --id solid.extrude` documents that through_all2 and
to2 take no taper yet. The exporter now names that engine limitation rather than
reporting a generic tapered two-sided blocker. No guessed finite distances are used.
Synthetic tests cover positive, negative, and zero side tapers and untapered
through-all extraction. README.md describes the supported extent distinction.

No shared emitter change was needed, so there is no Inventor port to carry over.
No new Fusion API members were introduced. Existing taperAngleOne and taperAngleTwo
fallback behavior remains unverified against a live Fusion installation; the tests
use API fakes. Private recipe replay and live geometry validation remain pending.

Validation: git diff --check passed; the Oxford comma check passed with zero
findings. The requested Python suite was submitted to buildq, which refused public
code tests under its CI policy. Run python3 -m pytest -q tests/py in draft CI.
