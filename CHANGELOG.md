# Changelog

All notable changes to this project are listed here.

## Unreleased

### Formats

- Preserve base sheet body names and refuse unfold/refold when the input body identity is not established.
- Docs: record SolidCraft 0.61.0 golden verification in NOTES.md.

- The shared emitter writes whole-sheet unfold and refold steps, so an exporter can map a sheet-metal unfold that covers every bend.

### History

- Map explicit full-edge single hems to sheet.hem with outer-face length, inner-radius gap, and flip. Refuse rolled, teardrop, double, and partial hems by name.
- Docs: describe the hem contract and pending Fusion API verification in docs/fusion-hem.md and README.md.

### Command line and install

- Add per-OS release zips, SHA256 checksums, prerelease publishing, and offline packaging checks.
- Docs: describe zip installation and batch conversion in README.md.

- Add neutral-model extraction and emission for full-length sketch-path sweeps with
  perpendicular or parallel orientation. Twist, taper, guides, partial paths, and
  paths outside exported sketches retain named refusals. Recipe validation is pending.

- First version: the Fusion add-in, the neutral model schema, the `solidcraft-emit`
  library, and the `dutchman-export-fusion` module program.
- Exports sketches, construction planes, extrudes (distance, symmetric, two-sided, through
  all, up to a face or plane, start offsets, tapers), revolves, constant-radius fillets,
  holes (simple, counterbore, countersink, drill tips), mirrors, and splits. Profiles are
  picked by region. Features it can't rebuild stop with a named reason.
- A feature it can't rebuild is skipped with its reason and the rest of the design still
  exports; it never writes a shape that differs from Fusion's without a warning.
- The export never changes your design: it reads each feature with the timeline rolled to
  it, always puts the timeline back, never saves, and stops with an error if a body's
  volume, area, or center of mass changed.
