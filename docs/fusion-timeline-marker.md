# Fusion timeline marker

Part exports represent the design at the user's timeline marker. Features before
that position follow the existing translation rules, including named refusals for
options that are not supported yet. Features at or after that position are not
read or replayed. Each gets a named report note: "rolled back past the timeline
marker; not part of the current body". The report also counts these entries
(excluding timeline group folders).

A sketch after the marker and features using it are all excluded; the exporter
does not create profile snapshots for those features. With the marker at the end,
export behavior is unchanged. With the marker at the very start, export refuses
with "timeline marker is at the very start: nothing to export".

The extraction walk temporarily rolls the timeline to evaluate active features.
It restores the original marker even if extraction raises or is cancelled. Body
measurements are read after restoration, at the user's marker position.

Fake-object coverage lives in tests/py/test_extract.py. Real Fusion validation of
rolled-back recipes F10a-h remains necessary.
