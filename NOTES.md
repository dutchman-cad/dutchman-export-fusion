# Round 3 coverage

## Guard

The owner's real-Fusion experiment found rollTo + restore byte-identical;
full extraction's physical-properties recomputation changed volume by about
2e-11 mm3 (relative 3e-15 to 3e-14), area by zero, and center of mass by at
most 4e-11 mm. Volume and area now use relative tolerance 1e-9; center
coordinates use absolute tolerance 1e-6 mm. Marker and timeline count remain
exact. Failures enumerate each changed body's volume, area, and all center
coordinates, before/after, absolute and relative differences, in mm units.
Relative difference at a zero baseline is explicitly undefined.

A guard trip returns a schema-shaped error model with an `error` string and
warning rather than throwing before serialization. Both Python's file exporter
and the Rust emitter refuse to emit that record as a successful empty model.
The marker is always restored, including exceptions; no design is saved.

## API coverage

Hole extraction accepts DistanceHoleExtentDefinition, AllHoleExtentDefinition,
AllExtentDefinition, and ToEntityHoleExtentDefinition alongside generic extent
names. Planar to-entity holes use the ray/plane evaluated distance; unequal
depths at multiple positions and nonplanar targets remain named refusals.
Tip angles are retained and emitted as tip_angle; simple holes with a pointed
tip use SolidCraft's drilled type.

The bundled 0.60.1 CLI's `commands` and `commands --id` contracts establish:

- solid.extrude has start_offset and taper. OffsetStartDefinition and taper
  angles now survive extraction and emission. Through-all is converted to a
  finite distance exceeding every evaluated participant bounding-box corner's
  projected distance from the profile origin. Missing bounds remain a refusal.
- solid.revolve has angle2, direction:symmetric, and signed angle expressions.
  Native two-sided and symmetric sweeps therefore avoid a rotated sketch copy.
  Fusion's symmetric first-side angle is doubled for SolidCraft's total angle.
- solid.mirror accepts features or bodies and an explicit plane frame.
- solid.split_body accepts a named body and an explicit plane. Nonplanar split
  tools remain refusals. New single-body extrusions/revolves carry body_name
  so later body selections can resolve by name. Multiple-result naming remains
  a limitation requiring real-Fusion validation.

Participant body names are retained as extrusion targets. BaseFeature,
Occurrence, and Move remain refusals. Thin extrudes are now named refusals
rather than silently exporting a full solid profile.

## Mass mismatch investigation, by file

The run directory's .dx.json artifacts contain **emitted commands**, not neutral
extracted models. Emit logs do not include the rejected hole extent class:
D04a, D06a, and F04a all say only `this hole extent`. Their exact extent classes
cannot be recovered from those artifacts. No other exporter's JSON or source
was read. These changes need a fresh Fusion extraction to confirm coverage.

| File | Evidence and status |
| --- | --- |
| F27a | 20 x 30 x 10 box, one 2 mm fillet at [10,15,5]. Actual 5991.415926535898 mm3 is exactly 6000 - (4-pi)*10, the circular corner result. Reference 5989.698090783807 differs. No sign/depth/unit error is established; noncircular fillet settings are not in emitted artifacts. Unresolved. |
| F27b | Identical emitted fillet to F27a, but reference 5996.160354436995. Lost fillet shape/settings suspected; exact cause unresolved without neutral model or Fusion. |
| F27c | Identical emitted fillet to F27a, reference 5993.246148941494. Same evidence limit; unresolved. |
| F15c | Emitted +90 degree sweep has volume 15707.9633, reference 31415.9265 with COM symmetric about its start plane. Matches missing symmetric half. Symmetric extraction now retains both halves; rerun required. |
| F20d | Emitted full box 6000, reference 2000. Consistent with a thin extrusion omitted by extraction. Thin extrudes now refuse explicitly; exact settings unavailable. Geometry reconstruction remains unresolved. |
| F35a | Four countersinks, actual 15266.961714, reference 15227.635479 (9.83156 mm3 per hole). Missing drill tips are consistent with this difference. Tip angle is now carried; rerun required to confirm. |
| F35c | One countersink, actual 15816.740429, reference 15806.908870 (9.83156 mm3). Same missing-tip evidence and fix path; rerun required. |
| F36a | Two separate fillet commands (radii 2 and 3), actual 5909.022098, reference 5964.892623. Multi-set topology/fillet-shape settings cannot be recovered from commands. Unresolved. |
| P20a | Through-all cut leaves both 2000 mm3 bodies unchanged, reference 1750 each. Extraction now bounds the cut explicitly and retains participant targets. Rerun required. |
| P20b | Same unchanged bodies; reference only second body reduced to 1750. Participant selection was absent from emitted commands. Targets now retained; rerun required. |

The unresolved rows are not claimed fixed. A fresh neutral model retaining
fillet settings (and a Fusion/SolidCraft comparison) is needed to identify their
causes without guessing or changing validation tolerances.

## Verification

- Requested `python3 -m pytest tests/py -q` (with scratch/cache under .lane):
  blocked because the environment has no pytest module.
- Direct Python smoke checks: passed for syntax, schema JSON parsing, guard
  noise/change/marker behavior, hole-specific extents/tip, bounded extrusion,
  offset/taper, and planar mirror/split.
- Python fake tests added/updated for all new extraction paths and guard
  tolerances. Rust unit tests added for emitter parameters, guard-error refusal,
  mirror/split/tips, symmetric angular coverage, and negative-axis equivalence.
- Rust tests were not run, per lane instruction; GitHub CI must run them.
- Real-Fusion rerun and kernel geometry comparison are still required for the
  named fixtures, particularly fillet shape, thin walls, participant targeting,
  mirror result naming, and symmetric/two-sided revolve semantics.
