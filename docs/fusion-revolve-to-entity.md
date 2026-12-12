# Revolve to entity

The extractor reads `extentDefinition.entity` or `toEntity`. It then reads
`pointOnFace` or point-valued `geometry`. A construction plane supplies a
plane rather than a point. Its origin cannot stand in for its termination.
Unsupported targets now name their Fusion type for either extent alias.
Unavailable geometry is reported separately from a missing evaluated point.

The SolidCraft 0.61.0 `solid.revolve` command schema accepts a point as `to`.
It also accepts a plane through the axis and a named construction point.
The existing neutral model emits point targets. Plane targets remain refused
by name until their axis containment and coordinate mapping are verified.
No fallback angle is inferred from a surface origin or a body bounding box.

Timeline extraction rolls a revolve back before the feature. A target that
cannot evaluate at that marker remains refused; advancing the timeline could
select geometry created by the revolve itself. The private failing model was
not available for live Fusion inspection, so its target kind is not claimed.

The Inventor reference describes extrude face termination. It provides no
revolve angle derivation to reuse. No new golden is introduced by this change.
