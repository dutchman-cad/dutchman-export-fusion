# Edge flange corners

SolidCraft 0.61's shipped `solidcraft-sheetmetal reference.md`, sections
`sheet.manage_rules`, `sheet.flange`, and `Corners and relief`, specifies:

- Meeting bends automatically miter using the active rule's `gap`.
- The rule supplies `corner_relief_shape` and `corner_relief`; edge flange
  features can override those two values. Supported shapes are notch, round,
  rectangular, and tear.
- A later feature can change the relief of an earlier meeting bend.

The Fusion extractor has no verified mapping for the automatic miter gap or
corner relief shape and size. Meeting selected edges therefore retain a named
refusal identifying those options. Two-bend and three-bend overrides retain
named refusals identifying the unverified relief mapping. No SolidCraft defaults
are substituted for Fusion corner settings. No new golden is emitted for these
refusal paths, so no new golden replay is required.

API evidence limits: `twoBendCornerOverride` and `threeBendCornerOverride`, their
`isOverridden` flags, and their possible exposure on the flange definition have
only synthetic coverage here. Read both the feature and definition defensively;
an override object lacking its state is refused. The Fusion API property names
and enum semantics for miter enablement, miter gap, corner relief shape, and
corner relief size remain unverified; do not guess those names or equate their
enum values to SolidCraft shapes. Real Fusion fixture validation remains needed.

The shared Rust emitter is unchanged; no Inventor mirror change is needed.
