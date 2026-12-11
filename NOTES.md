Fusion miscellaneous feature audit (SolidCraft 0.61.0)

Read only dx_notes from fusion-22593fe.tsv: three curvature (G2) fillet
refusals, two OneSideToExtentDefinition revolve refusals, and two mixed/face/occurrence
rectangular pattern refusals.

solid.revolve accepts to-point and symmetric extents. Synthetic scripts in
.lane/to.json and .lane/symmetric.json use the existing revolve recipe geometry:
radii 5 and 15 mm, height 20 mm, axis l5. Target [0,10,10] gives 90 degrees
and volume 3141.592653589793 mm³ = pi*(15²-5²)*20/4. Symmetric angle 180
gives volume 6283.185307179586 mm³ = pi*(15²-5²)*20/2. Both runs exited 0.
Target [0,10,-10] correctly gives the other 270-degree sector.

solid.pattern.rectangular has homogeneous features, bodies, or components, with
no face or mixed seed list. Keep those refusals and include seed types and names.
solid.fillet curvature is an equivalent-circular-setback quintic between planar
faces along straight edges. Fusion G2 alone does not establish that shape; keep
the named refusal rather than assume equal geometry.

No shared emitter, schema, golden, or model files changed. Fake API tests cover
both revolve target property spellings and unsupported pattern seed identities.
Buildq refused Python tests under the public-repository CI policy; GitHub CI
remains required. Oxford comma check: 0. git diff --check: passed.
