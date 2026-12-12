# Circular component patterns

The extraction path reads `CircularPatternFeature.inputEntities` directly. The
synthetic API previously tested only bodies and features; all Occurrence inputs
were refused before homogeneity was checked. This does not establish what the
private full-pass Fusion selection actually contains.

SolidCraft 0.61 `commands --id solid.pattern.circular` accepts `components` by
name, using the same axis, count, angle, and reversed parameters. Homogeneous
named Occurrence selections now reduce to that selection. Mixed selections keep
every API kind and entity name in the refusal, including JointOrigin.

Assembly export already writes evaluated occurrence placements. Replaying a
component pattern inside a component definition would duplicate instances and
refer to names outside that definition. Such patterns therefore receive a named
refusal until generated occurrence identities can be established exactly. The
assembly replay mapping remains blocked on that identity contract; no output
occurrences are guessed or discarded. `patternElements` and its occurrence
membership are unverified Fusion API contracts and are not used here.

The shared Rust emitter is unchanged; no Inventor mirror update is needed.
No new golden was added, so there is no new golden replay exit code.
