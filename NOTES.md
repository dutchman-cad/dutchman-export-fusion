# Hem lane notes

The requested fetch and merge were attempted but failed because git metadata is
read-only. origin/shared-unfold was already present locally. Its shared files
were copied byte-for-byte; the coordinator still needs to merge that ref.

Shared files copied unchanged from origin/shared-unfold:
- crates/solidcraft-emit/src/lib.rs
- crates/solidcraft-emit/tests/golden.rs
- model-schema/model.schema.json
- tests/golden/assembly_nested_mate.solidcraft.json
- tests/golden/sheet_hem.solidcraft.json
- tests/golden/sheet_refold.solidcraft.json
- tests/golden/sheet_unfold.solidcraft.json
- tests/models/assembly_nested_mate.json
- tests/models/sheet_hem.json
- tests/models/sheet_refold.json
- tests/models/sheet_unfold.json

The Inventor inv-hem-map and origin/inv-hem-map refs were unavailable locally,
so docs/inventor-hem.md could not be read. The released 0.61 sheet.hem command
schema supplied the length, gap, and flip semantics.

No HemFeature stubs are present in this checkout. The explicit option contract
is documented in docs/fusion-hem.md; real Fusion compatibility remains unproved.
Existing feature handlers retain their behavior.

Validation: SolidCraft 0.61 strict synthetic sheet_hem golden recipe exited 0,
with one body. Oxford comma check reports 0. git diff --check passes.
Targeted Python tests were queued as buildq job 1797023175.706709-686d689d;
no test result was available before finishing. No cargo commands were run.
