Base STEP support

The emitter returns sidecars and generated relative paths; the CLI saves them
beside its script. Imports use solid names, original Z-up placement, independent
copies, then component.move_bodies into root. The naming guard refuses anything
except one explicitly named manifold solid matching Fusion.

Private fixture inspection (no payloads copied into the repository):
F13a: MANIFOLD_SOLID_BREP count=0; TRIMMED_CURVE count=1.
X10a: MANIFOLD_SOLID_BREP count=0; TRIMMED_CURVE count=1.

These payloads cannot certify a solid matching Fusion. They are refused by body
name rather than claiming volume/area equivalence. The supplied dx.validate.json
files describe prior failed conversions, not expected measurements.

Runtime run/eval and metric comparison remain unverified. Only cargo fmt was run; no compilation or Rust tests were run.
The synthetic golden tests sidecar plumbing only; its minimal STEP is not a
closed geometric solid. More STEP representations and assemblies deliberately
refuse until body identity and root placement can be demonstrated.

Checks: cargo fmt --all and git diff --check passed. The Python extraction
test attempt through buildq was refused by its public-code CI policy (exit 2);
it remains for GitHub CI. Private-input SolidCraft import probes for both
recipes queued as job 1796922840.318761-67064b7b, with five jobs waiting.
Per lane instructions this lane does not wait for a slot. Runtime results,
root transfer, later sweep behavior and body count/volume/area comparisons
remain unverified. No fixture contents are committed.
