# Loft end conditions

Changed extraction to preserve free sections and refuse unavailable or non-free
conditions with the section location and the missing evaluation requirements.
Removed the numeric g1/g2 mapping: SolidCraft continuity is relative to a normal
extrusion, so mapping a Fusion continuity number alone is not exact. Interior
conditions are checked too. Synthetic tests cover missing state and non-free
values at both ends and an interior section.

Checked the installed SolidCraft 0.61.0 `commands --id solid.loft` definition
(saved locally in .lane/loft-schema.json). It supports g0 through g3 and end
angle/strength via leave, with restrictions on guides, connectors, and apices.
No evaluated Fusion reference geometry, direction, or weight is available in the
current extraction contract, so non-free ends remain a precise named refusal.

Unverified: LoftSection.continuity availability and enum semantics in the live
Fusion API, including whether free is always represented by zero. The existing
free-zero behavior is retained; missing state is read defensively with getattr.
Live Fusion validation of the affected private inputs remains pending.
The shared Rust emitter was not changed; no Inventor port is required.

Validation: buildq refused the Python test job under its public-code CI policy;
run python3 -m pytest -q tests/py in the draft's GitHub CI. No cargo was run.
Oxford comma check passed (0 missing commas), git diff --check passed, and both
changed Python files passed AST syntax parsing. The Python suite and live recipe
validation still need to run.
