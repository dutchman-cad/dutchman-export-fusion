# Fusion extent reader round 9

F51a/F51b: non-cut through-all now emits native through_all with Fusion's side flag rather than inventing a bounded distance. Existing cut bounds logic remains.
X11a: reads pointOnFace for curved targets and isExtended; emits to and extend_to_face. Nonzero surface offsets remain refused by name because no equivalent offset parameter exists.
F15f: reads ToEntityExtentDefinition before inactive angle parameters, supports FullExtentDefinition, and retains two-angle extraction. Unknown extent kinds remain named refusals.
F50b: while rolled before the feature, reads a missing profile sketch as a dependency snapshot, inserting it before the feature instead of assuming its current timeline location is its historical location.
X09a: resolves changing Fusion token strings through Design.findEntityByToken, including native objects. Truly unexported curves remain refused.

Shared emitter/schema changes are limited to to-entity extrusion and revolve target points. No private fixture content was copied. Real Fusion re-export and Windows fixture comparisons remain required; these recipes are not claimed validated exact on real parts.

Validation: cargo fmt and git diff --check passed; Python AST parsing passed. All 15 pre-existing goldens evaluated successfully with SolidCraft 0.60.1. Added hand-written synthetic native through-all join and to-face extent goldens; both evaluated successfully. New Python tests cover curved target extraction and changed token resolution; updated non-cut through-all expectations.
Python extraction tests submitted as buildq job 1796932744.104913-ceab64cb; still queued at handoff, no test pass claimed. Rust emitter tests remain for CI. Curved-surface and revolve-to-object geometry comparisons, historical-profile and token-resolution verification in live Fusion remain outstanding.
