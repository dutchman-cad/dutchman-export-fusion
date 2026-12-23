**Cause:** `model.py:287` is the read of the extrude's `profile`, not the entity being read again (the notes' line numbers fit exporter commits 7b22ec0 to f6597b5). The Combine lost `targetBody`, and the Move lost `definition`. Where a health message follows, Fusion says the face, profile, or body is missing.
**Changed:** a refused property of a step is named in every reader (`features.Reads`). New `unread.py`: a lost profile is taken from the end faces, checked by volume and center; a lost move definition is replaced by the feature's `transform`, checked by every face. `participantBodies` is optional for a new body. A suppressed step that can't be read gives an Info note.
**The 12 "could not be read" notes:**
- rc300zl Extrude3, 4, 5, and 6 of the rear panel: covered. They are suppressed, so no shape was missing.
- Extrude1 of the duct adapter (both exports), and Extrude2 and 3 of the right panel and Extrude8 and 9 of the Y carriage (rcm): the end faces are tried. Whether these steps qualify isn't in the exports. If not, the note names what is missing.
- rcm Align1: kept only if Fusion still gives `transform` and the faces agree.
- rcm Combine1: not recovered, only named. Nothing proves which body was the target.
**Not covered:** intersect, taper, thin, surface, two-sided, symmetric, to-object, and through-all extrudes, steps on several components' bodies, and linked designs that aren't opened. A refusal deeper than the step's own properties, such as an edge's geometry, still gives file and line only.
**Unproven:** no real lost step was read. `LANE-FUSION-JOB.py` (not run) decides whether Fusion still gives `endFaces`, `extentOne`, and `transform` for one.
**Tests:** all 2152 pass. The 22 new ones all fail without the change. The untouched code had one failure, `test_a_timeout_stops_solidcraft_too`, on a loaded machine; it passes now. No Rust changed.
