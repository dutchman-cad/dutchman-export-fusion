# Changelog

All notable changes to this project are listed here.

## Unreleased

### Assemblies

- Export a Joint Origin as the frame it defines (origin point with its X/Y/Z offsets, axes from its geometry), and no longer refuse Joint Origin timeline entries in a part. A flipped or angled Joint Origin keeps its refusal.
- Export sliders that slide along X or Y by rotating the joint frame so the slide axis is its Z; custom directions, or X/Y sliders with a joint offset or angle, keep their refusal.
- Treat a nested occurrence as not grounded (Fusion has no grounded flag there) instead of refusing.
- Docs: NOTES.md lists what each case does.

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
