# Fusion beyond cov5

## Status

The published grid is from a2aa8af, not this head. Handler coverage below is not a claim of geometric agreement. Live Fusion exports and mass/face scoring remain required.

SplitBodyFeature and RemoveFeature: already implemented at lane start, including split result identities. Existing split/remove models, goldens and Python tests retained.

Occurrence and assemblies: refused by name. Joint and AsBuiltJoint now report the evaluated motion type; Rigid, Revolute, Slider and Pin relationships cannot be represented exactly by the current emitter. No placement-only approximation was added.

Shell: added one-sided sharp offsets with explicit removable faces. Two-sided, rounded and closed-body shells refuse by name. Reuses the shared shell model and golden.

Chamfer: added a single equal-distance edge set. Multiple sets and asymmetric chamfers refuse because exact reference-face ordering is not mapped. Reuses shared chamfer model and golden.

Mirror and Move: already implemented; selection/rigid-transform limits remain. Rectangular/Circular Pattern, Thread, Coil, Loft, Combine, Offset Face, Draft, Thicken remain refused by feature name: Fusion readers are still missing. Sweep options retain existing named refusals. These parts of the requested expansion remain incomplete; no Fusion runtime is available here for geometry validation.

Timeline: count/item traversal confirmed; no production timelineObjects references found in addin or scripts; tools directory does not exist. Added regression using the restricted fake timeline.

## Per-grid failure audit

| Fixture | Result | Current coverage | Published failure |
|---|---|---|---|
| D04a | mismatch | HoleFeature: handler present (options may refuse) | warning: Hole1: HoleFeature is not supported, skipped |
| D06a | mismatch | HoleFeature: handler present (options may refuse) | warning: Hole1: HoleFeature is not supported, skipped |
| E01b | mismatch | ConstructionPlane: handler present (options may refuse) | rning: Plane1: ConstructionPlane is not supported, skipped warning: Plane2: ConstructionPlane is not supported, skipped |
| E01c | error | Fixed traversal; rerun required | AttributeError: 'Timeline' object has no attribute 'timelineObjects' |
| E01d | mismatch | ConstructionPlane: handler present (options may refuse); ExtrudeFeature: handler present (options may refuse) | arning: Plane2: ConstructionPlane is not supported, skipped warning: Extrude1: ExtrudeFeature is not supported, skipped |
| E01e | mismatch | ConstructionPlane: handler present (options may refuse); ExtrudeFeature: handler present (options may refuse) | arning: Plane2: ConstructionPlane is not supported, skipped warning: Extrude1: ExtrudeFeature is not supported, skipped |
| E01f | mismatch | ConstructionPlane: handler present (options may refuse); ExtrudeFeature: handler present (options may refuse) | arning: Plane2: ConstructionPlane is not supported, skipped warning: Extrude1: ExtrudeFeature is not supported, skipped |
| E02e | mismatch | ExtrudeFeature: handler present (options may refuse) | warning: Extrude2: ExtrudeFeature is not supported, skipped |
| E03a | mismatch | ConstructionPlane: handler present (options may refuse); SplitBodyFeature: handler present (options may refuse) | arning: Plane1: ConstructionPlane is not supported, skipped warning: Split1: SplitBodyFeature is not supported, skipped |
| E03b | mismatch | RemoveFeature: handler present (options may refuse); SplitBodyFeature: handler present (options may refuse) | : Split1: SplitBodyFeature is not supported, skipped warning: RemoveBody-Body2: RemoveFeature is not supported, skipped |
| E03c | mismatch | RemoveFeature: handler present (options may refuse); SplitBodyFeature: handler present (options may refuse) | : Split1: SplitBodyFeature is not supported, skipped warning: RemoveBody-Body1: RemoveFeature is not supported, skipped |
| E03e | error | Fixed traversal; rerun required | AttributeError: 'Timeline' object has no attribute 'timelineObjects' |
| F03a | mismatch | FilletFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped |
| F03b | mismatch | FilletFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped |
| F04a | mismatch | HoleFeature: handler present (options may refuse) | warning: Hole1: HoleFeature is not supported, skipped |
| F04b | mismatch | HoleFeature: handler present (options may refuse) | warning: Hole1: HoleFeature is not supported, skipped |
| F04c | mismatch | HoleFeature: handler present (options may refuse) | warning: Hole1: HoleFeature is not supported, skipped |
| F04d | mismatch | HoleFeature: handler present (options may refuse) | warning: Hole1: HoleFeature is not supported, skipped |
| F04e | error | Fixed traversal; rerun required | AttributeError: 'Timeline' object has no attribute 'timelineObjects' |
| F06a | mismatch | RevolveFeature: handler present (options may refuse) | warning: Revolve1: RevolveFeature is not supported, skipped |
| F06b | mismatch | RevolveFeature: handler present (options may refuse) | warning: Revolve1: RevolveFeature is not supported, skipped |
| F13a | mismatch | BaseFeature: handler present (options may refuse); SweepFeature: handler present (options may refuse) | warning: Base Feature1: BaseFeature is not supported, skipped warning: Sweep1: SweepFeature is not supported, skipped |
| F13b | mismatch | BaseFeature: handler present (options may refuse); SweepFeature: handler present (options may refuse) | warning: Base Feature1: BaseFeature is not supported, skipped warning: Sweep1: SweepFeature is not supported, skipped |
| F15a | mismatch | RevolveFeature: handler present (options may refuse) | warning: Revolve1: RevolveFeature is not supported, skipped |
| F15b | mismatch | RevolveFeature: handler present (options may refuse) | warning: Revolve1: RevolveFeature is not supported, skipped |
| F15c | mismatch | RevolveFeature: handler present (options may refuse) | warning: Revolve1: RevolveFeature is not supported, skipped |
| F15e | mismatch | RevolveFeature: handler present (options may refuse) | warning: Revolve1: RevolveFeature is not supported, skipped |
| F15f | mismatch | RevolveFeature: handler present (options may refuse) | warning: Revolve1: RevolveFeature is not supported, skipped |
| F20b | mismatch | ConstructionPlane: handler present (options may refuse); ExtrudeFeature: handler present (options may refuse) | arning: Plane1: ConstructionPlane is not supported, skipped warning: Extrude1: ExtrudeFeature is not supported, skipped |
| F20c | mismatch | ExtrudeFeature: handler present (options may refuse) | warning: Extrude1: ExtrudeFeature is not supported, skipped |
| F20d | mismatch | Needs live diagnosis |  |
| F22c | mismatch | MoveFeature: handler present (options may refuse) | warning: Move1: MoveFeature is not supported, skipped |
| F27a | mismatch | FilletFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped |
| F27b | mismatch | FilletFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped |
| F27c | mismatch | FilletFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped |
| F29a | mismatch | Needs live diagnosis |  |
| F29b | mismatch | Needs live diagnosis |  |
| F29c | mismatch | Needs live diagnosis |  |
| F29d | mismatch | Needs live diagnosis |  |
| F32a | error | Fixed traversal; rerun required | AttributeError: 'Timeline' object has no attribute 'timelineObjects' |
| F32b | mismatch | FilletFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped |
| F35a | mismatch | Needs live diagnosis |  |
| F35c | mismatch | HoleFeature: handler present (options may refuse) | warning: Hole1: HoleFeature is not supported, skipped |
| F36a | mismatch | FilletFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped |
| F36b | mismatch | FilletFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Fillet2: FilletFeature is not supported, skipped |
| F45a | mismatch | ConstructionPlane: handler present (options may refuse); ExtrudeFeature: handler present (options may refuse) | arning: Plane1: ConstructionPlane is not supported, skipped warning: Extrude2: ExtrudeFeature is not supported, skipped |
| F46a | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| F46b | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| F46c | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| F47a | mismatch | Needs live diagnosis | ning: Pin1: Occurrence is not supported, skipped warning: Constraint 1: AssemblyConstraintSet is not supported, skipped |
| F47b | mismatch | Needs live diagnosis | ning: Pin1: Occurrence is not supported, skipped warning: Constraint 1: AssemblyConstraintSet is not supported, skipped |
| F47c | mismatch | Needs live diagnosis | ning: Pin1: Occurrence is not supported, skipped warning: Constraint 1: AssemblyConstraintSet is not supported, skipped |
| F50a | mismatch | FilletFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped |
| F50b | mismatch | BaseFeature: handler present (options may refuse); ExtrudeFeature: handler present (options may refuse) | rning: Base Feature1: BaseFeature is not supported, skipped warning: Extrude1: ExtrudeFeature is not supported, skipped |
| F51a | mismatch | ConstructionPlane: handler present (options may refuse); ExtrudeFeature: handler present (options may refuse) | arning: Plane1: ConstructionPlane is not supported, skipped warning: Extrude2: ExtrudeFeature is not supported, skipped |
| F51b | mismatch | ConstructionPlane: handler present (options may refuse); ExtrudeFeature: handler present (options may refuse) | arning: Plane1: ConstructionPlane is not supported, skipped warning: Extrude2: ExtrudeFeature is not supported, skipped |
| M01a | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M01b | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M01c | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M01d | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M01e | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M01f | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M02a | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M02b | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M03a | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M03b | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M04a | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M04b | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M05a | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M05b | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M06a | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M06b | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M07a | error | Fixed traversal; rerun required | AttributeError: 'Timeline' object has no attribute 'timelineObjects' |
| M07b | error | Fixed traversal; rerun required | AttributeError: 'Timeline' object has no attribute 'timelineObjects' |
| M08a | error | Fixed traversal; rerun required | AttributeError: 'Timeline' object has no attribute 'timelineObjects' |
| M08b | error | Fixed traversal; rerun required | AttributeError: 'Timeline' object has no attribute 'timelineObjects' |
| M09a | error | Fixed traversal; rerun required | AttributeError: 'Timeline' object has no attribute 'timelineObjects' |
| M09b | error | Fixed traversal; rerun required | AttributeError: 'Timeline' object has no attribute 'timelineObjects' |
| M10a | mismatch | FilletFeature: handler present (options may refuse); HoleFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Hole1: HoleFeature is not supported, skipped |
| M11a | error | Fixed traversal; rerun required | AttributeError: 'Timeline' object has no attribute 'timelineObjects' |
| M11b | error | Fixed traversal; rerun required | AttributeError: 'Timeline' object has no attribute 'timelineObjects' |
| P02a | mismatch | RevolveFeature: handler present (options may refuse) | warning: Revolve1: RevolveFeature is not supported, skipped |
| P02b | mismatch | RevolveFeature: handler present (options may refuse) | warning: Revolve1: RevolveFeature is not supported, skipped |
| P03a | mismatch | HoleFeature: handler present (options may refuse) | warning: Hole1: HoleFeature is not supported, skipped |
| P03b | mismatch | HoleFeature: handler present (options may refuse) | warning: Hole1: HoleFeature is not supported, skipped |
| P04a | mismatch | FilletFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped |
| P04b | mismatch | FilletFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped |
| P04c | mismatch | FilletFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped |
| P09a | mismatch | MirrorFeature: handler present (options may refuse) | warning: Mirror1: MirrorFeature is not supported, skipped |
| P09b | mismatch | MirrorFeature: handler present (options may refuse) | warning: Mirror1: MirrorFeature is not supported, skipped |
| P19a | mismatch | ExtrudeFeature: handler present (options may refuse) | warning: Extrude2: ExtrudeFeature is not supported, skipped |
| P20a | mismatch | ConstructionPlane: handler present (options may refuse); ExtrudeFeature: handler present (options may refuse) | arning: Plane1: ConstructionPlane is not supported, skipped warning: Extrude3: ExtrudeFeature is not supported, skipped |
| P20b | mismatch | ConstructionPlane: handler present (options may refuse); ExtrudeFeature: handler present (options may refuse) | arning: Plane1: ConstructionPlane is not supported, skipped warning: Extrude3: ExtrudeFeature is not supported, skipped |
| X09a | mismatch | ExtrudeFeature: handler present (options may refuse) | warning: Extrude1: ExtrudeFeature is not supported, skipped |
| X10a | mismatch | BaseFeature: handler present (options may refuse); SweepFeature: handler present (options may refuse) | warning: Base Feature1: BaseFeature is not supported, skipped warning: Sweep1: SweepFeature is not supported, skipped |
| X10b | mismatch | BaseFeature: handler present (options may refuse); SweepFeature: handler present (options may refuse) | warning: Base Feature1: BaseFeature is not supported, skipped warning: Sweep1: SweepFeature is not supported, skipped |
| X10c | mismatch | BaseFeature: handler present (options may refuse); SweepFeature: handler present (options may refuse) | warning: Base Feature1: BaseFeature is not supported, skipped warning: Sweep1: SweepFeature is not supported, skipped |
| X10d | mismatch | BaseFeature: handler present (options may refuse); SweepFeature: handler present (options may refuse) | warning: Base Feature1: BaseFeature is not supported, skipped warning: Sweep1: SweepFeature is not supported, skipped |
| X10e | mismatch | BaseFeature: handler present (options may refuse); SweepFeature: handler present (options may refuse) | warning: Base Feature1: BaseFeature is not supported, skipped warning: Sweep1: SweepFeature is not supported, skipped |
| X10g | error | Fixed traversal; rerun required | AttributeError: 'Timeline' object has no attribute 'timelineObjects' |
| X11a | mismatch | ConstructionPlane: handler present (options may refuse); ExtrudeFeature: handler present (options may refuse) | arning: Plane1: ConstructionPlane is not supported, skipped warning: Extrude2: ExtrudeFeature is not supported, skipped |
| X11b | mismatch | ConstructionPlane: handler present (options may refuse); ExtrudeFeature: handler present (options may refuse) | arning: Plane1: ConstructionPlane is not supported, skipped warning: Extrude2: ExtrudeFeature is not supported, skipped |
| X13a | mismatch | RevolveFeature: handler present (options may refuse) | warning: Revolve1: RevolveFeature is not supported, skipped |
| X13b | mismatch | RevolveFeature: handler present (options may refuse) | warning: Revolve1: RevolveFeature is not supported, skipped |
| X14a | mismatch | FilletFeature: handler present (options may refuse); MirrorFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Mirror1: MirrorFeature is not supported, skipped |
| X14b | mismatch | FilletFeature: handler present (options may refuse); MirrorFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped warning: Mirror1: MirrorFeature is not supported, skipped |
| X15b | mismatch | FilletFeature: handler present (options may refuse) | warning: Fillet1: FilletFeature is not supported, skipped |

## Expected fixture flips

Shell/Chamfer rows below are candidates, conditional on supported selections/options and downstream scorer validation:

Old-build Split/Remove, Fillet, Revolve, Hole, Plane and Base failures also require rerunning existing coverage; the table lists each fixture individually.

## Shared changes

None. Existing tests/models/shell.json, tests/models/chamfer.json and corresponding goldens cover the added neutral kinds without schema/emitter changes.

## Validation

Targeted Python extraction tests submitted through buildq (job 1796957955.461635-2a3602b2); queued, not executed before lane completion. git diff --check passed. No cargo or C# execution. Live Fusion/Inventor export and scorer checks remain outstanding.
