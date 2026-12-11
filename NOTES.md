# Thread export

ANSI Unified Screw Threads now follows the existing ISO metric path to
solid.thread. Designation text stays unchanged, so inch sizes and their series
are not inferred from a face diameter. Class, handedness, and the modeled flag
are retained. The installed solidcraft-cli commands --id solid.thread contract
explicitly accepts Unified designations, A/B classes, and both modeled settings.
The shared Rust emitter already forwards these parameters; it was not changed,
so there is no shared emitter change to port to the Inventor repository.

Face selection reads inputCylindricalFaces defensively, then threadedFaces for
compatibility. Missing or empty selections receive named refusals. Neither
member's behavior has been verified against a live Fusion session here;
inputCylindricalFaces in particular is an unverified API assumption. Existing
threadInfo, isModeled, isFullLength, threadLength, threadOffset, and ThreadInfo
members retain the existing defensive reads. Partial-length start-end mapping
remains unsupported and is refused. Live modeled geometry equivalence remains
unverified; no shape approximation was introduced.

The private blocker table was inspected. The advertised recipe directory contains
export runs and a converter checkout, but the corresponding construction recipes
were not found there. No private identifiers or dimensions were added to fixtures.
Synthetic tests cover both face member names, A/B classes, modeled and cosmetic
flags, unchanged inch designation text, and missing or empty selections.

Validation: git diff --check passed. Python pytest and Oxford comma checks were
submitted through buildq, which refused the public-code job under its draft CI
policy. Both required checks remain for draft GitHub CI. No cargo was run.
