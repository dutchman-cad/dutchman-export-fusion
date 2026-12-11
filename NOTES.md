# Remaining Fusion reader slice

This is partial implementation. Live source agreement is not established.

## Per construct

- Coil: added coil_native extraction for explicitly exposed section/position strings,
  evaluated axis origin/direction, diameter, section size, pitch, revolutions,
  hand, direction and start phase. Missing native properties refuse by name;
  nonzero taper refuses because solid.coil cannot state it. Actual Fusion native
  API availability and enum conversion remain BLOCKED on live validation.
- Emboss: added planar single-face mapping with explicit sketch-local offsets,
  angle, depth and deboss flag. Missing properties, curved wrapping and tangent
  chains still refuse. Curved wrapping is a reader limitation, not a CLI limit.
- Loft: added sketch-chain guide mapping, normalized connector mapping and
  G1/G2 continuity. Unmapped curves and CLI-incompatible continuity/guide
  combinations refuse. End angle/strength and live API field verification remain
  BLOCKED; these are not missing SolidCraft commands.
- Setback: added explicit uniform per-vertex distance extraction. Unequal
  per-edge distances refuse because solid.fillet only states one distance for
  each vertex. Multiple radius sets remain refused. Native setbackVertices
  property availability needs live verification.
- Rule fillet: BLOCKED, unchanged named refusal. Resolving rule predicates and
  exclusions to exact edges remains unimplemented; solid.fillet can consume the
  resulting selections. No command absence is claimed.
- Thicken: BLOCKED, unchanged named refusal. Read surface.thicken metadata:
  bodies, signed thickness, symmetric, operation, targets. Existing reader does
  not reconstruct/export the required surface bodies; unequal two-sided
  thickness also cannot be directly stated by this command's single thickness.
  No command absence is claimed.

## Tests and evidence

Read all three requested earlier lane NOTES using git show. Read released CLI
0.60.2 metadata for solid.coil, solid.emboss, solid.loft, solid.fillet,
solid.offset_face and surface.thicken; saved under .lane/commands.json.
Added synthetic coil unit/placement, setback equality/refusal and guide chain
order/refusal tests. Python AST parsing and git diff --check passed. Existing
coil_native golden evaluates successfully with CLI 0.60.2 (exit 0).
Python suite submitted through buildq job 1796960227.507520-28a55c49, queued
behind ten jobs. Still to run. No cargo invoked. Rust golden comparison and
live Fusion exports/mass/face scoring remain untested. No C# project exists in
this repository; no C# tests added. Existing shared models/goldens cover the
neutral kinds used here; no new shared kinds were added.

## Fixture expectations

No fixture id is claimed to flip without live native input validation and
scorer comparisons. Published grid and Inventor round 12 were not re-scored.

## Shared changes

None. All edits are Fusion readers and Python tests; shared files remain intact.
