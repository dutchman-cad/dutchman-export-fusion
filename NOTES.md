# Spatial sweep paths

SolidCraft 0.61.0 `commands --id solid.sweep` exited 0. The schema was
inspected locally: `path` accepts sketch curve references across sketches;
`path_body` and `path_edges` select edges of an existing body. There is no
input for a raw spatial spline or helix. Wire snapshots produce sketches,
not a body on which edge picks could preserve a spatial spline exactly.

Retain exact independent-plane snapshots for line/arc/planar spline chains.
Synthetic tests now reconstruct world endpoints of a nonplanar line chain.
Spatial NurbsCurve3D edges refuse with both geometry kind and nonplanarity;
helix geometry retains a named refusal. No sampling or projection fallback.
3D sketches refuse before the two-dimensional sketch reader discards Z,
including already registered sweep path sketches.

Fusion API verification remains pending: Sketch.is3D is read defensively with
getattr, defaulting to false for older fakes/objects. Helix3D is a synthetic
geometry kind used to check named refusals, not a claim that Fusion exposes
that exact API class. No new Fusion geometry evaluator API names were added.

Shared Rust emitter: unchanged; no Inventor mirror update required.
No new golden was added, so no new golden replay exit codes apply.

Validation: Python suite passed (245 tests); subsequent endpoint assertions
passed in the targeted wire tests (18 tests). Oxford comma check exited 0
with zero findings. Full suite took 24.93 seconds; it was mistakenly started
directly expecting a short run. Future full runs must use buildq or CI.
Fusion host API verification and draft CI remain pending.
