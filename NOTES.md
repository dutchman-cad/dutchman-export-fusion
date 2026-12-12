# Fusion edge flange corners

Meeting full edges use definition.isMiteredCorners, the active sheet metal rule gap,
and effective two-bend corner relief. The feature twoBendCornerOverride wins only
when isOverridden is true; otherwise the rule supplies twoBendReliefShape,
twoBendReliefSize, and twoBendReliefPlacement. API values are converted from cm.

Round (0) maps to round with its positive size. Tear (2) has no Fusion size:
the shared model requires a positive carrier, so thickness is supplied for the
size unused by tear relief. Placement 0 is the supported default. Square (1),
unknown shape 3, other placement values, unreadable values, and unmitered corners
receive named refusals. Three-bend overrides retain their refusal. Free corners
do not need two-bend relief. Base flanges never read corner overrides.

The live API dump verifies the member names used for this mapping. No additional
Fusion API names were introduced. Definition-level override objects remain
defensive compatibility reads; the dump verifies feature-level overrides only.
The shared Rust emitter is unchanged, so no Inventor mirror update is needed.

Synthetic round and tear goldens replayed with SolidCraft 0.61.0: exit 0 each.
The tear fixture reuses the synthetic plate and edges of the existing round
fixture. No private recipe names or dimensions were copied.
Oxford comma check: 0 missing commas.
Python tests were submitted to buildq, which refused public-code testing under
its draft CI policy. Run python3 -m pytest -q tests/py in GitHub CI.
