# Corner relief follow-up

See docs/fusion-corner-reliefs.md for the reproducible SolidCraft 0.61
measurements and the evidence gap preventing additional mappings.

No shared emitter files changed; the Inventor mirror needs no code sync.
Inventor can reuse the measurement script and table when checking square
relief. The private recipe texts were absent from the supplied local tree,
so shape 3's name and Fusion geometry equivalence remain blocked.

No new Fusion API names were introduced. Existing defensive reads use
`twoBendReliefShape`, `twoBendReliefPlacement`, `twoBendReliefSize`, and
an override's `shape`, `placement`, `size`, and `isOverridden`. Numeric shape
3 has no verified enum member name here. Missing states remain refusals.
