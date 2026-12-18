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

## Unsaved-change indicator after export

Fusion can mark a previously saved design as modified after export, even when
the guard finds the same geometry, timeline marker, joint poses, and component
placements. The existing report explains this case. A design with unsaved edits
keeps those edits and does not get the safe-to-close note.

Why the add-in leaves the mark in place:

- `runner.recompute` moves the marker back one step and restores it. This is
  needed for the guard's baseline: measured Fusion geometry changed slightly
  on its first timeline roll after opening (a modeled thread's area changed by
  1.6e-6). Removing that baseline roll would reintroduce false change reports.
- `model.extract_timeline` rolls before features to read their inputs and after
  features to read resulting bodies, through-all ends, sheet rules, flange
  widths, and split results. Removing the guard's initial roll alone therefore
  would not eliminate the timeline changes that mark the document modified.
- Both extraction and the guard restore the marker in `finally`. The guard also
  restores joint poses and occurrence transforms only when they differ. These
  writes are needed to put the design back after timeline evaluation.
- Extraction creates no temporary design objects to delete. The isolated base
  feature fallback writes a temporary STEP file through the export manager;
  its options and file are not inserted into the design.

Fusion offers add-ins no supported way to clear its modified mark, and saving
for you would store your design without asking, so the add-in leaves the mark
as it is. If the design had no unsaved edits before the export, the export
message says so, and closing without saving loses nothing. If you had unsaved
edits, they are kept, and Fusion's save prompt is about them.
