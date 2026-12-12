# Thin extrude wall location

The reader uses evaluated ExtrudeFeature properties: isThinExtrude,
thinExtrudeWallLocationOne and thinExtrudeWallThicknessOne. For two axial
extents it also checks thinExtrudeWallLocationTwo and thinExtrudeWallThicknessTwo.
It does not read creation inputs or axial extent definitions for wall location.

The previous enum lookup accepted only CenterThinExtrudeWallLocation, even
under the singular ThinExtrudeWallLocation class. The reader now also accepts
Center, Side1, and Side2 under that class. Plural ThinExtrudeWallLocations and
long member names remain compatible with existing shims. No numeric ordinal
is assumed. These API names are covered by synthetic fakes only; live Fusion
availability remains unverified. No private recipes or row data were copied.

SolidCraft 0.61 solid.extrude's command schema provides thin, thickness, and
side (center, inside, outside, or two_sides). Center maps exactly to center
with evaluated thickness converted from cm to mm. Side1 and Side2 retain a
named refusal: their relationship to the exported profile loop orientation
has not been verified, so inside/outside would be an approximation. Unknown
locations and absent locations have separate named refusals. Different walls
on the two axial extents remain refused.

The shared Rust emitter is unchanged; no Inventor mirror update is needed.
No new golden is needed because centered output is unchanged. The existing
thin_center golden replayed with SolidCraft 0.61: exit 0. Python syntax and
git diff --check passed. The Oxford comma check reported 0 missing commas.
The Python suite remains pending in GitHub CI: buildq rejected the public-code
job under its CI policy.
