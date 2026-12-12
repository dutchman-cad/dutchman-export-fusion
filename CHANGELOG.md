# Changelog

All notable changes to this project are listed here.

## Unreleased

### Formats

- Name unsupported spatial spline and helix path geometry; refuse 3D sketches
  before dropping spatial coordinates. Verify nonplanar chains of planar edges.
- Docs: explain SolidCraft 0.61 spatial path limits in README.md.

- Export sweep chains from missing path sketches and exactly representable model
  edges using auxiliary sketches. Preserve orientation and twist.
- Docs: describe supported sweep geometry and named option refusals in README.md.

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
