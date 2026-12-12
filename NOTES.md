# Hem datum implementation

The live Fusion 2707 dump verifies definition.length and definition.gap as
ModelParameters and definition.isFlipped as the direction flag. The built-body
check establishes the outer-apex length datum. See docs/fusion-hem.md.

Unverified Fusion API names retained from the add-in's hem interface:
feature.hemType (including the single spelling), feature.isFullLength, and
feature.edges. These are read defensively; missing values produce named
refusals. Resolved edges must expose Line3D geometry. No fallback accesses
definition.hemEdge, which fails outside an edit.

The shared emitter in crates/solidcraft-emit is unchanged; the Inventor mirror
needs no shared-source update.

Validation: SolidCraft 0.61.0 replay of the updated synthetic sheet_hem golden
exited 0. Python tests remain for GitHub CI: buildq refused the public-code
work job under its draft-first policy. No cargo command was run.
