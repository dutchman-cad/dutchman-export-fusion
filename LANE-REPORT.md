# Rigid groups

**Cause:** the reader listed `RigidGroup` among the items that carry no shape and only wrote a warning.
**Changed:** `addin/extract/assembly.py` writes each group as rigid as-built joints (the kind Dutchman writes), hub to each other member, in every placement of the owning component. No Rust or schema change.
**Joints per group:** N parts get N - 1, fewer where a pair already has a rigid joint. The hub is the first grounded part, else the first member.
**Placements:** the exported placements are identical with and without a group (test). In SolidCraft 0.70.0, 800 made-up boxes stood exactly the same with 787 rigid joints as with none; no conflicts, also with loops or two grounded parts.
**Speed, rcm-v29:** its export names the 12 groups (and 3 more inside components) but not their members, so the real joint count is unknown. Worst case tried: about as many boxes as its 812 parts, all in groups of 66. The 787 joints added about 12 s to one build on a very busy machine (400 boxes, 387 joints: 5 s). Real parts, dragging, and the app itself weren't tried.
**Refused, with today's warning, the number of members, and the first reason:** mirrored, suppressed, missing, unexported, or same-named members, and a subassembly whose parts the group doesn't all name.
**Unproven, decided by `LANE-FUSION-JOB.py`:** whether `RigidGroup.occurrences` lists a subassembly's parts too (with and without "include children"). If not, groups of subassemblies stay refused, perhaps including many of the 12. It also shows how members of a group inside a component placed twice are named.
**Unproven, not decided by the job:** linked designs (they need a saved file), and a group that holds the top component itself: Fusion's list has occurrences only, so that tie would be lost without a warning.
**Not run:** Rust tests (no Rust change), and an export through the built program; the SolidCraft trial used hand-written commands of the same form.
**Python tests:** the whole suite passes, run in parts. The new tests fail on the old code, except the one for a suppressed group, which was already right. `docs/fusion-steps.md` has the text under Joints: a test allows table rows only for steps of a part.
