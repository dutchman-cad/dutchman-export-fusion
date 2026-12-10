Round 5 coverage

Geometry comparison reviewed from the supplied run's emitted scripts and body
validation reports. E01e loses 3 mm of end position with start_offset; E03a swaps
split body names; F15c loses half the angular sweep; F36a changes geometry by
applying radius sets sequentially; P20a/P20b miss through-all cuts. These classes
now refuse explicitly: offset starts, splits, partial/two-sided revolves,
multiple fillet sets, and through-all extrudes. These are conservative refusals,
including some recipes that may previously have rebuilt successfully.

Hole OneSideToExtentDefinition reads toEntity directly, never a nonexistent
extent member. BaseFeature STEP export uses an isolated single-body Component
(the STEP geometry argument), catches API rejection with a named reason, and
retains temporary file cleanup and the existing never-save/preservation guard.
Multi-body components refuse rather than export unrelated geometry.

SolidCraft 0.60.1 command catalogue inspected. No body-delete command exists;
RemoveFeature refuses explicitly. component.insert_design accepts STEP paths,
but this exporter has no persistent sidecar path or linked-component identity
mapping. Keep the STEP payload and name that limitation rather than claim an
inline STEP import works. No source document is saved or modified.

Unexpected extraction failures no longer expose Python exception text as the
reason. Unknown feature types name the missing geometry translation. Active
unsupported items stop Rust emission rather than produce partial geometry.

Validation: Python fake suite: 70 passed. Rust regression tests updated/added;
not run (cargo prohibited in this lane). GitHub CI and real Fusion rerun remain
required, especially the one-side hole target and isolated-component STEP API.
