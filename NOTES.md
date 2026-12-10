Round 2
=======

Timeline safety: record the original marker, roll input-reading features to
before their entry, and restore in finally, including BaseException/cancel.
Sketches and evaluated construction planes are read immediately after their
entry. No document save is called. No undo transaction is used: the extraction
runs outside a Fusion command and no public general-purpose transaction API is
available here; do not simulate one with undo commands that could undo user work.
Real Fusion still needs an undo-stack audit.

The UI now calls runner.extract_preserving_design(app, design). ROG can call
that same function. It snapshots marker, timeline count, and every body's volume,
area and center of mass, restores the marker on every exit, and fails on any
remaining difference. It does not accept tolerance-based changes to the design.

Implemented: exception reasons survive unsupported entries; evaluated linear
construction/origin axes and linear body edges become construction lines in the
profile sketch (neutral axis also records world point/direction). Axes outside
the profile plane are refused. Edge holes use evaluated position/direction when
available and otherwise explicitly refuse. Parallel planar to-entity extents
become distance extrudes, including extent offset; nonparallel targets refuse.

Still blocked: offset starts have no verified emitter field and explicitly
refuse. Taper still refuses for the same reason. SplitBody now has a named
refusal: this emitter has no split command contract. BaseFeature, Occurrence,
Mirror and Move remain refusals.

F29a inspection: step 5 extrudes Sketch1 with an outer loop [c2,c1], two
intersecting circles (r20 at [0,0], r6 at [0,-20]). SolidCraft finds three
regions sharing those curve IDs. An index cannot safely be transferred between
Fusion and SolidCraft; a centroid need not lie inside a concave or holed region.
A reliable interior-point selector and verified SolidCraft point-pick contract
remain required; profile ambiguity is not fixed in this patch.

Empty validator reports are numerical mismatches, not empty evaluations:
F20d volume 6000 vs 2000, area 2200 vs 2400;
F35a volume 15266.961714 vs 15227.635479, area 5117.508257 vs 5130.595614;
P20a both bodies volume 2000 vs 1750, area 1000 vs 950, with shifted centers.
The validator now includes a problem sentence for each failing body. Geometry
root causes for these files are not established and require a real rerun after
rollback repairs; no claim of corrected geometry is made.

Validation: git diff --check passed. Python fake tests added for rollback,
cancellation, exception reasons, preservation, to-plane distance, evaluated hole
placement and evaluated axes. Python suite submitted to buildq (queued); Rust
checks and real Fusion/ROG validation remain for CI and the owner. No cargo run.
