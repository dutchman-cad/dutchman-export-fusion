# exp6-fus-sheetmetal notes

## Done
- Fusion `FlangeFeature` (edge flange): `extract_sheet_flange` reads resolved edges, height, angle,
  bend radius, position, height datum, direction flip and relief, and emits the shared `sheet_flange`
  kind (existing emitter -> `sheet.flange`, type edge). Missing attributes refuse by name.

## Refused by name (reason in the unsupported entry)
- ContourFlangeFeature (no mapping onto sheet.flange contour), BendFeature, UnfoldFeature,
  RefoldFeature (need flattened state), FlatPatternFeature (derived geometry),
  SheetMetalRuleFeature (rule edits change earlier features).
- FlangeFeature with a relief other than tear, an unmapped position/datum, no resolved edges, or
  non-positive height/angle.
- Base sheet face (sheet_face) is not produced from Fusion: the add-in has no verified way to read the
  base flange profile and rule (thickness, radius, K-factor). Not claimed.

## Unverified
The Fusion API attribute names for FlangeFeature (bendRadius, heightDatum, ...) are not verified
against a live Fusion; absent ones refuse. No live Fusion here.

## Shared changes
None. Shared files untouched.

## Fixture flips expected
None confirmed; fixtures with a sheet base flange still refuse at the base.

## Checks
python3 -m pytest tests/py: 210 passed. Goldens sheet_*.solidcraft.json evaluate with solidcraft-cli 0.60.2.
