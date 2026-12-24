# Fusion single hems

Every hem that Fusion adds is refused today. Fusion states a kind for each hem, and how its size
and bend position map onto SolidCraft's hem isn't proven yet, so the step stays finished shape.
The conversion below is used only when a feature states no kind at all.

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

## Unreadable hem type

Bundle 7 reports ten hems for which the `feature.hemType` lookup returns
`None` (including the case where the property is absent). This is an unreadable
type, not evidence of a Fusion hem kind named "None". Missing properties,
null values, and API property read failures now produce the named refusal
`HemFeature <name>: hem type could not be read; not supported yet`.

The available local API evidence does not establish whether these features
are single, rolled, or another kind, or whether a definition copy provides a
reliable discriminator on this Fusion build. No fallback to definition fields
or inference from length and gap is made: those dimensions alone do not prove
an exact shape. A live API inspection is still needed to establish that mapping.
Readable unsupported kinds continue to name the option in their refusal.
Fake-object checks cover all three unreadable cases, a definition that claims
`single` despite an unreadable feature type, supported single hems, and readable
unsupported kinds.

## Synthetic checks

The former unknown-datum refusal test now asserts exact conversion for zero
and positive gaps in both directions. New boundary cases refuse L <= R;
closed and open types join the existing named kind refusal tests.
The shared sheet_hem model and golden are unchanged: they already hold a
SolidCraft length, which is what the converted value feeds.
No private recipe identifiers or dimensions are used as fixtures.

The shared Rust emitter is unchanged. Its input already accepts the converted
length, so no Inventor mirror change is required.
