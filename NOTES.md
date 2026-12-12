# Revolve plane mapping

No shared Rust emitter changes; the Inventor mirror is unaffected.
Fusion ConstructionPlane.geometry.origin and .normal are supported by the
supplied live dump. Optional extent offset and matchShape properties are read
with defaults; their availability across Fusion extent aliases is unverified.
No new unverified Fusion API names are required. Curved profiles remain refused
because vertex sampling would approximate their contact angle.

SolidCraft 0.61.0 commands --id solid.revolve: exit 0.
Synthetic tests/golden/revolve_plane.solidcraft.json replay: exit 0.
Oxford comma check: exit 0.
The referenced Inventor document contains no revolve derivation.

Python acceptance: 484 passed, 28 subtests passed (32.53 seconds).
This run was direct; it should have used buildq under the lane rules.
Diff whitespace check: exit 0.
