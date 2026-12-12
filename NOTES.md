# Base flange evaluation

The generic refusal comes from the exception handler in
`addin/extract/model.py::_extract_timeline`. The base flange path uses
`FlangeFeature.definition`, its `orientation` and `profiles`, profile loops,
and `parentComponent.activeSheetMetalRule`. It does not read feature bodies,
component bodies, or faces to reconstruct the flange.

Profile selection also attempted `Profile.areaProperties()` and
`ProfileCurve.geometry.evaluator.getParameterExtents()` / `getStrokes()` to
supply an optional interior point. Failures now retain the exact loop selection.
Required definition reads and rule reads fail with named refusals. The rule is
still read after `TimelineObject.rollTo(False)`; definition reads happen before.
The original exception warnings from the reported rows were not available here,
so this is a covered failure mechanism rather than a verified diagnosis of all rows.

Unverified in live Fusion:

- `FlangeFeature.definitionType` and `definition`, including base definition
  `orientation` (0 / 1) and `profiles` availability before the feature.
- `Profile.parentSketch`, `profileLoops`, and each loop's `profileCurves` with
  `sketchEntity` availability before the feature.
- Optional `Profile.areaProperties()` and `ProfileCurve.geometry.evaluator`
  availability at that marker position.
- `Component.activeSheetMetalRule` after the flange and its `thickness`,
  `bendRadius`, and `kFactor` values. Numeric values and parameter wrappers are
  accepted; no rule or geometry values are guessed.
- Feature or definition `bendRadiusOverride.isOverridden` availability.

Fake API tests cover optional evaluation failures, required read failures, and
rule reads after rollback. The private full Fusion pass must be rerun to measure
how many of the reported base flange refusals are resolved.
