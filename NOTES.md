Round 5b
========

E01e: remove the offset-start family refusal. To-entity endpoints are measured
from the sketch plane in Fusion; subtract the evaluated start offset when
converting that endpoint to a SolidCraft distance. Keep the signed normal offset.
Distance extents remain lengths from their start.

E03a: restore planar split extraction and reverse the tool normal to exchange
the retained and split halves. The 0.60.1 catalog exposes body_names for new
bodies only, not the changed original body; its reply distinguishes created_bodies
from changed_bodies. This normal correction still needs real E03a validation;
the catalog does not document the geometric ordering of the halves.

F15c: remove partial/two-sided revolve refusal. Fusion symmetric extentType is
1 (2 means two sides). Serialize twice the symmetric half angle; SolidCraft's
symmetric angle is total sweep. Preserve angle2 for independent second sides.

F36a: the 0.60.1 solid.fillet catalog supports edge_radii, in edges order,
with tangent_chain false. Emit multiple radius sets together in one command.
Retain the single-set command form. G2, chord and setback refusals remain.

P20a/P20b: project every bounding-box corner of every participant onto the
profile normal, accounting for the start offset. Use the full maximum reach
plus 1 mm clearance, with the requested direction or both sides. Refuse missing
participant bounds specifically. Mixed distance/through-all two-side extents
still lack extraction support; two through-all extents are supported.

Emission: unsupported and malformed items produce named warnings. Roll back
commands from an incomplete item and continue emitting subsequent items. Schema
and top-level extraction errors remain fatal. Added Rust regression coverage for
partial emission and simultaneous radii; Rust tests must run in GitHub CI.

Keep round 5's OneSideToExtent hole handling, isolated-component STEP export,
RemoveFeature reason, and exception-text-free extraction reasons.

Validation: Python fake API regression suite; see .lane/pytest-r5b.log.
No cargo invoked. Actual mismatch-file volume/body-identity checks remain for
SolidCraft/Fusion validation, particularly E03a's retained half mapping.
