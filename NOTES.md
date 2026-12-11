# Ownership and body identity

Timeline entity or parent-component API exceptions now refuse only the named item,
with a warning preserved in assembly emission. Relationship refusals remain fatal.
Other component definitions and placements continue to export.

A single new body's identity comes from BRepBody.name, independently of a feature
name. A missing body name has a named refusal. A body name without an exported
creating feature or verified split correspondence cannot establish an exact solid
target; move/remove emission now explains that limitation explicitly. No fallback
geometry or guessed correspondence is introduced.

No new Fusion API members were introduced. Live Fusion behavior remains unverified;
entity, parentComponent, bodies, and name are exercised through fake API objects,
including InternalValidationError referenceKey exceptions.

The shared emitter warning propagation and identity refusal wording must also be
ported to the Inventor repository. Rust regressions await CI; no cargo tests run
on this machine.

Validation: cargo fmt and git diff --check passed. Python source AST parsing passed.
Buildq refused the Python acceptance checks because public-code checks must use
draft GitHub CI; pytest remains pending there. The Oxford comma check ran
directly as a short static check and passed with zero missing commas.
