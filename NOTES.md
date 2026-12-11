# Fusion hole variants

Done: simple, counterbore and countersink retain the shared hole kind, evaluated millimetre diameter, distance/through-all extents and drill tip angle. Added blind drilled, countersink with 118-degree tip, and cosmetic tapped model/golden pairs. Existing counterbore golden remains applicable.

Done: point, sketch points, concentric and edge placements. Evaluated feature direction takes precedence over the sketch normal, preserving reversed drilling. Unknown placement classes refuse by class name instead of falling through to an evaluated point.

Done: cosmetic tapped holes retain catalogue standard, designation, class and handedness in additive shared thread metadata. Geometry uses Fusion's evaluated hole diameter (also appropriate for clearance holes); no nominal catalogue diameter is substituted. Cosmetic metadata does not create helical faces.

Refused by name: modeled tapped threads and missing modeled status (helical geometry cannot be represented by this hole mapping); unknown hole types and placement types; missing evaluated placement; nonplanar, parallel, oblique, nonpositive or unequal-depth to-object terminations. Perpendicular planar to-object extents resolve to distance. Oblique planes cannot be represented by a flat drill termination without changing the source shape.

## Fixture expectations

F35a, F35b, F35c: countersink plus 118-degree tip mapping exercised by the new golden; no claimed scoreboard flip without a live Fusion re-export. Four sketch-point placement is already supported.
O06a: cosmetic M6 tap metadata is now preserved; modeled taps explicitly refuse. Simple/counterbore/countersink geometry remains mapped. No guaranteed whole-fixture flip, since the source tap's modeled status must be inspected during re-export.
P03a, P03b, F04a–F04e, F46a–F46c: preserve through-hole behavior; evaluated direction fixes reversed-direction cases if present. No unsupported claims of a measured flip.

## Validation

Focused Python hole extraction tests: 20 passed. Released SolidCraft CLI 0.60.2 evaluated all three new goldens successfully. The countersink tip changes volume from 11816.740428540596 (flat) to 11806.90886965222 (118 degrees), confirming the tip is honored. Drill and cosmetic tap volumes: 11872.358716602006 and 11882.190275490382 mm3. Logs stay in .lane/.

Pending CI: Rust compilation, exact emitter/golden comparisons and modeled-thread refusal test. No cargo executed. Pending fixture validation: live Fusion exports and source mass/face scoring. This Fusion-only slice adds no C# code.

## Shared changes

- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/models/box_hole_drilled.json
- tests/models/box_hole_countersink.json
- tests/models/box_hole_tapped.json
- tests/golden/box_hole_drilled.solidcraft.json
- tests/golden/box_hole_countersink.solidcraft.json
- tests/golden/box_hole_tapped.solidcraft.json
