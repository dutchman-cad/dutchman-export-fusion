# Fusion surface slice

## Constructs
- Done: OffsetFeature selecting explicit planar faces of one named body. New shared surface_offset kind emits surface.offset with chain=false, signed cm-to-mm distance, and the evaluated result body name. Zero distance copies faces. Face picks are read before the feature and result names after it.
- Refused by name: curved surface offsets (fitting error has not been verified), body/implicit selections, multiple source bodies, missing/nonfinite distances and missing result bodies.
- Refused by name: ExtendFeature (extension mode and boundary reconstruction), TrimFeature (tool and retained-region mapping), UntrimFeature (inner loops and outer bounds), RuledSurfaceFeature (ruling direction, angle and corners). CLI commands exist, but their Fusion options have no verified exact mapping here.

## Fixture expectations
No published fixture ID is claimed to flip: neither the published exporter first failures nor the Inventor round 12 reasons identify these five feature types. Inventor P09a/P09b mention SurfaceBodies only in mirror refusals and are outside this slice. The synthetic surface_offset fixture now produces an open planar face at Z=12 mm, area 1200 mm2, above an unchanged 12000 mm3 box. Live Fusion extraction and scorer comparisons remain to be run; Inventor extraction is outside this Fusion worktree.

## Validation
- Python surface tests: 11 passed, including schema validation, signed/zero offsets, named output and explicit refusals.
- Released CLI 0.60.2 eval of surface_offset golden: success; two bodies, seven faces; offset face area 1200 mm2.
- git diff --check: passed.
- Rust emitter compilation and golden comparison await GitHub CI; no cargo was run on fleet.

## Shared changes
Mirror these additive files/edits byte-for-byte to the Inventor repository:
- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/models/surface_offset.json
- tests/golden/surface_offset.solidcraft.json
