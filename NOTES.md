# Trim-to-bend follow-up

Shared file to mirror to Inventor:
`tests/golden/fusion_trim_to_bend.solidcraft.json`.
No model-schema, solidcraft-emit, or existing shared golden expectations changed.

Fusion enum names and separate placement tables follow the live 2707.1.23
probe. See docs/fusion-corner-reliefs.md for candidate measurements, the
corner clearance derivation, and the restricted trim-to-bend mapping.

Validation: 52 targeted Python tests passed in 0.41 seconds, including the
released SolidCraft 0.61 CLI geometry regression. Oxford comma check: 0.
Python syntax and git diff whitespace checks passed. Buildq refused the
public-code check under its CI policy; broader testing remains for GitHub CI.
