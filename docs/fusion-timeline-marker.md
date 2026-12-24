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
A refused roll is retried once from the user's marker. If both attempts fail,
features that depend on geometry are refused with a named reason; their stated
definitions cannot safely be read from the finished design. Sketches and
construction planes hold their own evaluated result and can still be read, with
an Info note. Reads of resulting body names, through-all ends, sheet rules,
flange widths, and split bodies also require a successful roll just after the
feature.

Inputs are read just before a feature: Fusion gives an extrude's participants only there, and
afterwards it refuses a chamfer's edges and a profile that is a model face, because the feature
has used them up. Results are read just after it. Fusion's objects go stale when the timeline
moves, so the feature is fetched again after each roll, and values that are needed on the other
side, such as the profile's plane, are kept as plain numbers.

A feature costs one roll, or two when it also needs a result: the name of a new body, a
through-all end, a sheet rule, a flange width, the bodies that a Combine across components leaves, or split
bodies. The end or taper of an extrude needs it too, when its settings leave it open. All results share the second roll.
An extrude or a revolve that joins, cuts, or intersects makes no body to name, so it costs one.

The marker is reset after a refused roll and once at the end of extraction,
rather than after each successful feature read. The guard retries restoration,
then tries moving to the end when that was the original position. It always
restores joint poses and component placements even on errors or cancellation. If the marker stays moved, export stops with a message naming its
original and current positions and explaining how to restore it. Body
measurements are read only after restoration, at the user's marker position.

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
  A larger change by that roll is reported: `on_screen.take` measures every body before it.
- `model.extract_timeline` rolls before features to read their inputs and after
  features to read resulting bodies, through-all ends, sheet rules, flange
  widths, and split results. Removing the guard's initial roll alone therefore
  would not eliminate the timeline changes that mark the document modified.
- Both extraction and the guard restore the marker in `finally`. The guard also
  restores joint poses and occurrence transforms only when they differ. These
  writes are needed to put the design back after timeline evaluation.
- A stored shape goes through a temporary STEP file. When the body shares its
  component with other bodies or with components inside it, extraction copies it
  into a temporary component and deletes that again right after. A failed or
  canceled export deletes it too.

Fusion offers add-ins no supported way to clear its modified mark, and saving
for you would store your design without asking, so the add-in leaves the mark
as it is. If the design had no unsaved edits before the export, the export
message says so, and closing without saving loses nothing. If you had unsaved
edits, they are kept, and Fusion's save prompt is about them.

## A step on a body that no step of the part makes

A part is written with the steps of its own component. A body can come from
somewhere else: a feature of another component, a timeline step that belongs to
no component, or a component made from, mirrored from, or copied with its
bodies. When a step uses such a body, its shape just before that step is stored
first (a `base_step` row), and the export list names the body. Later steps on the
same body use that one stored shape.

The part is kept as its finished shape, with the reason, when:

- Fusion can't roll to that position or can't write the shape there.
- The body is a surface, or its STEP file doesn't hold exactly one solid.
- Two bodies have the same name, and only one of them comes from a step of the part.
- The step works on a body of another component. A Combine is
  [divided between the parts](fusion-combine.md) instead. A move or removal of only such
  bodies is skipped instead, and a cut keeps the bodies of this part. A step of
  another component that changes this part's bodies is exported here. That
  includes an extrude from a component that stands elsewhere, when it changes no
  other component's bodies: its sketch and target are moved into the part's own
  frame by the placements at that step. When one of the two components was moved,
  or a joint turned, without a captured position, the placements at that step
  aren't known, and the step is refused. A part placed several times is exported
  once, and Fusion has to say through which placement the extrude reaches it.

A linked design's timeline is never rolled, so there the part is refused.

## A step that can't be exported

The last step of a part that can't be exported, and isn't suppressed, cuts the
part's timeline. All bodies of the part are stored as they are just after that
step (one `base_step` row). The rows before the cut are dropped, except the
sketches that a later step uses, and the rows after it are kept. One warning
names the step, its reason, and the number of steps on both sides.

A step after the cut is refused too, and the cut then moves behind it, when it:

- Repeats a feature from before the cut.
- Uses a sketch that couldn't be exported.
- Works on a body whose name neither the stored shape nor a later step gives.
- Is a flange or hem on sheet metal that isn't certain to be made after the cut.

The part stays one finished shape, as before, when no step after the cut makes
or changes a body. It also does, with a note that says why, when:

- Fusion can't roll to just after the step, or can't write a body there.
- One of the bodies there is a surface, or doesn't hold exactly one solid.
- Two of the bodies there have the same name.

The finished shape is kept in the model beside the steps. The `validate` and
`complete` commands still use it. Linked designs that are only read in place are never rolled, so
nothing changes for them.

## A step that SolidCraft refuses

SolidCraft builds the script after Fusion is done, so a step that it refuses
can't be cut out in Fusion any more. Faces that are offset or moved are the
steps it refuses most often. A part with such a step, and a later step that
makes or changes a body, is therefore read again without it, by the rules of the
section above. What comes of that is in the model under `other`: the timeline,
the warnings, and the names of the steps left out (`without`).

With several such steps, a version begins behind each of them, so that a refusal
of the first one doesn't cost the steps up to the last. There are at most three
versions. Of more steps, the last one is always among them, and the other two
are those that lose the fewest steps.

When SolidCraft stops at a step of the part, or its steps give another shape
than Fusion's, `complete` goes on in this order:

1. The versions that do without the step SolidCraft stopped at, the one with the
   most editable steps first. The first one that builds and matches is used.
2. The steps before the refused one, followed by the finished shape.
3. The finished shape alone.

The version that is used takes the place of the part's steps and warnings in the
saved model. Its note names the step SolidCraft refused, with SolidCraft's words,
and says how many steps are stored and how many stay editable. A part that is
placed many times is handled once.

Each version costs one more reading of the part's timeline, and a STEP file for
each body behind its cut. An Info note of the part gives the timeline moves, the
STEP files, and the time. A shape that an earlier reading stored at the same
place in the timeline isn't written again, and a version names a body with the
same STEP text (`same_as`) instead of holding the text twice. When anything goes
wrong in such a reading, only the version is dropped, with an Info note.

A linked design that is only read in place gets no version. One that is opened
for the export does.
