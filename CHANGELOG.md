# Changelog

All notable changes to this project are listed here.

## Unreleased

- First version: the Fusion add-in, the neutral model schema, the `solidcraft-emit`
  library and the `dutchman-export-fusion` module program.
- Exports sketches, construction planes, extrudes (distance, symmetric, two-sided, through
  all, up to a face or plane, start offsets, tapers), revolves, constant-radius fillets,
  holes (simple, counterbore, countersink, drill tips), mirrors and splits. Profiles are
  picked by region. Features it can't rebuild stop with a named reason.
- The export never changes your design: it reads each feature with the timeline rolled to
  it, always puts the timeline back, never saves, and stops with an error if a body's
  volume, area or center of mass changed.
