# Fusion single hems

Fusion 2707's live API and built-body datum check establish that a hem's
free end sits L below the outer apex of the fold regardless of its gap.
`definition.length` and `definition.gap` are ModelParameters in cm.

Let T be sheet thickness and G the clear gap. The inner bend radius is G/2;
the outer radius is R = T + G/2. Subtracting that radius from the apex-to-end
length leaves the flat return face: L - R. SolidCraft 0.61 `sheet.hem` measures
length to the outer face, so the exact conversion in mm is:

- `length = 10 * (L - T - G/2)`
- `gap = 10 * G`
- `flip = definition.isFlipped`

Lengths at or below R are refused by feature name because they leave no
positive flat return face. Only single hems on full straight edges map.
Closed, open, rolled, teardrop, and double kinds retain named refusals.
Missing width, direction, dimensions, thickness, or resolved edges also refuse.
The active sheet metal rule supplies thickness. The rule's bend radius is not
used: the hem's inner radius follows from its gap.

The add-in retains `feature.edges` as its edge source. It does not access
`definition.hemEdge`, which fails outside feature editing in the live dump.
See NOTES.md for the remaining unverified API boundary.

## Synthetic checks

The former unknown-datum refusal test now asserts exact conversion for zero
and positive gaps in both directions. New boundary cases refuse L <= R;
closed and open types join the existing named kind refusal tests.
The shared sheet_hem model and golden are unchanged: they already hold a
SolidCraft length, which is what the converted value feeds.
No private recipe identifiers or dimensions are used as fixtures.

The shared Rust emitter is unchanged. Its input already accepts the converted
length, so no Inventor mirror change is required.
