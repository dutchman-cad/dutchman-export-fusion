# Pattern selection classification

Rectangular, circular, and supported straight-path patterns retain their exact
feature-only and body-only mappings. Selection refusals now distinguish faces,
occurrences, mixed bodies and features, unknown types, and unavailable
inputEntities. Face and occurrence refusals precede name validation so unnamed
faces receive the appropriate reason. Synthetic coverage includes multiple seeds
in count/item collections and the distinct rectangular-pattern refusals.

The two affected private recipes describe assembly component patterns, rather
than feature patterns. They should receive the occurrence-selection refusal;
this conclusion is based on recipe inspection, not a new live Fusion export.

Unverified: live Fusion inputEntities contents and objectType values for these
patterns have not been inspected in Fusion. inputEntities is read defensively
and refused by name when unavailable. No new Fusion API members were introduced.
The shared Rust emitter is unchanged; no Inventor emitter port is required.

Validation: buildq refused the Python test job under its public-code CI policy.
The full tests/py pytest run remains pending in draft GitHub CI. The Oxford
comma check and git diff --check pass. Live Fusion re-export remains pending.
