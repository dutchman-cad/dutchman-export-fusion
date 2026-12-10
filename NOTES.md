# Exact base-feature wire paths

Wire-only bases (every body has no faces) now produce one planar sketch per
BRepEdge, with stable timeline-derived sketch ids and curve id e1. Sweep path
extraction resolves those edge tokens, including native objects, to the generated
sketch and curve. Solid and sheet bases retain their STEP route.

NURBS control points determine the plane, with a 1e-7 mm coplanarity tolerance.
Coordinates are projected into an orthonormal plane frame; no curve is sampled.
Clamped nonperiodic B-splines use sketch.spline.control_knots. Rational weights
are retained only for degree 2, matching SolidCraft's command contract. Lines and
arcs use analytic sketch commands. Unsupported geometry is refused explicitly.
Registration happens only after all edges have been extracted successfully.

## Private fixture evaluation (2026-12-10)

Read the eight base-1-0 STEP files in the specified rog-20261210T1709Z-dxc526eaf
fixture run. Parsed B_SPLINE_CURVE_WITH_KNOTS and its referenced CARTESIAN_POINT
control polygon (STEP cm converted to mm), then applied the same planarity check.
All eight, F13a, F13b, X10a, X10b, X10c, X10d, X10e, X10g, contain degree-3 splines
with 97 control points and fail coplanarity: `non-planar base-feature path`.
Local probe and output are in .lane/eval.py and .lane/eval.txt; private curve
coordinates have not been added to tracked files.

F13a and X10a's existing emitted scripts contain only sketch.create,
sketch.circle.center and sketch.finish. Both existing validation reports say
one expected body, zero built bodies, ok=false, tolerance=0.0001.

The requested hand-built exact spline plus sweep CLI evaluations are BLOCKED:
these two paths are non-planar, while SolidCraft 0.60.1 exposes only fit-point
3D splines. A planar control_knots command cannot represent either exact path.
Using spline3d would violate the explicit exactness requirement. Consequently
no new CLI volume/area comparison is claimed; the required behavior for these
fixtures is named refusal, rather than a silently approximated solid.

## Checks

cargo fmt completed; git diff --check passed. Added Python synthetic coverage
for planar spline data, rational weights, periodic and non-planar refusal,
analytic line/arc geometry, and sweep edge resolution, plus a Rust emitter test
for the exact weighted spline command. Execution remains pending GitHub CI:
buildq refused the public-code Python test job with its policy requiring draft
GitHub CI. No cargo build or test was run directly on this machine.

Fusion live API extraction and SolidCraft evaluation of a planar wire fixture
remain to be exercised in addition to CI.
