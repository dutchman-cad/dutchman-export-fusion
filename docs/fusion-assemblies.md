# Assemblies and linked components

Linked components from other designs export with their own features. Nested links
are included, and repeated placements share one component document. Each linked
design's timeline is read once, with features assigned to their owning components.

From inside the assembly, only the host timeline is rolled back. External features are read
at the end of their own timeline, and the external marker isn't changed.

## Opening a linked design

Some features can't be read that way: a linked design's timeline can't be rolled there. The
add-in asks whether to open linked designs for them, and nothing is opened unless you choose
Yes. Then, when a linked part would keep only its finished shape, or be left empty, the export
opens the linked design in Fusion and reads the part's steps in it, as in any other design.

Fusion may recompute a linked design in memory while its timeline is rolled, and the assembly
with it. Save your own changes first.

Fusion may ask to save linked designs after such an export. The export changes nothing in them:
it only moves their timelines back and forward. The message at the end names the designs:

- **No unsaved changes before the export:** choose "Don't save" for the designs it names.
- **Unsaved changes before the export:** check those designs yourself. Saving or discarding
  also decides about your own changes.
- **Not left as it was:** the message says so, and for a design with your own changes it says to
  use Undo in Fusion.

- **Assembly first:** everything of the assembly is read and checked before any linked design
  is opened. If the assembly differs afterwards, the export is kept, and a warning names the
  first body that differs.
- **Recomputed designs:** when a linked design's own bodies change while it is read, its parts
  keep their finished shape, and a warning names the design.

- **Once:** each linked design is opened once, however many of its parts need it. A design
  you already have open is used as it is and stays open, and so does one Fusion had already
  loaded for the assembly. A design the export opened is closed without saving, and the
  assembly becomes the active document again.
- **Same version:** the export opens the version the assembly uses, also when a newer one
  exists. The part is matched by its component id, and its bodies must have the same count,
  volume, area, and center of mass as in the assembly.
- **Not opened:** nothing is opened for a design without a timeline (direct modeling).

When that isn't possible (no access, offline, another version, or other bodies) the part keeps
its finished shape, and the message says why. A step of the opened design that isn't supported
keeps the part as stored geometry too, and the part's warnings name the step.

Other pages name features that are refused "in a linked design". That applies to a part that is
read from inside the assembly, not to one whose design is opened.

## Mirrored placements

An occurrence can show the mirror image of its component. SolidCraft moves parts without
reflecting them, so the converter writes a second component, named with `(mirrored)`, and
places that one with the rigid part of the transform. All mirrored placements of one
component share it. Two reflections down a subassembly cancel, and the part is then
placed as it is.

The mirrored component has the steps of the part, followed by a mirror of all its bodies
in its own YZ plane, the removal of the originals, and renames back to their names.
The steps are kept only when they name every body of the part and nothing was skipped.
Otherwise the stored shape is mirrored, with a warning. A part with a mesh body, or with
neither usable steps nor a stored shape, is left out of its mirrored placements by name.

Sketches in the mirrored component aren't mirrored. An edit to one of its steps changes
the shape that is then mirrored, and doesn't change the component that isn't mirrored.
Joints on a mirrored placement are skipped.

## Which joint becomes which

SolidCraft keeps the first part (side `a`) and moves the second one (side `b`). Fusion moves
`occurrenceOne` along and about the axes of `occurrenceTwo`, so side `a` is `occurrenceTwo`. In
SolidCraft, a joint turns about the Z axis of side `a` and slides along it.

| Fusion | SolidCraft | Freedom | Axis and positive direction |
|---|---|---|---|
| Rigid | `rigid` | The same: none | None. |
| Revolute | `revolute` | The same | `rotationAxis` becomes Z. The same direction. |
| Slider | `slider` | The same | `slideDirection` becomes Z. The same direction. |
| Cylindrical | `cylindrical` | The same | `rotationAxis` becomes Z. The angle comes first, then the slide. |
| Pin-slot | `pin_slot` | The same | `rotationAxis` becomes Z, `slideDirection` X. |
| Planar | `planar` | The same | `normalDirection` becomes Z, `primarySlideDirection` X. The second slide is along Y. |
| Ball | `ball` | The same | Not the same angles. SolidCraft turns about Z, Y, and Z again, and Fusion has roll, pitch, and yaw. |

- **Another axis of the frame:** a hinge about X has the X axis of Fusion's frame as its Z. The
  axes keep their order, so a positive turn stays positive.
- **Ball joints:** only the point has to be right. The position the parts stand at counts as
  zero, and the limits are left out, with a note. The same limits on other angles would stop
  other motions.
- **A pin that slides along its own axis:** refused. SolidCraft's pin slides across it.
- **Limits on the second slide of a planar joint:** when `primarySlideDirection` isn't X,
  they need a joint that stands away from zero. Fusion doesn't state which way is positive.

## Offsets, flips, and tilts

- **Offset along the axis, and the angle about it:** exported as they are.
- **Offset across the axis:** exported for a slider and a planar joint, whose motion stays the
  same. A joint that turns is skipped: Fusion doesn't say which of the two points it turns about.
  The same is true of a ball joint with any offset.
- **Flip:** the axis of side `a` gives the positive direction. The axis of side `b` only shows
  whether the two point the same way.
- **Joint origin with a flip or an angle:** on side `b` it changes nothing. On side `a`, a flip
  reverses the positive direction. That is checked against the direction Fusion states for the
  motion, or against how far the joint stands from zero. When neither shows it, the joint
  is skipped. It is also skipped when the origin has an offset, or when its X or Y axis is a
  direction of the motion.
- **Sides with different axes, slider:** a slider never turns its parts, so either axis could be
  meant. The travel shows which one. At zero, the direction Fusion states has to match one of them.
- **Sides with different axes, revolute or cylindrical joint:** the direction Fusion states has to
  match one of them. It is compared in the space of the top design, of the joint's component, and
  of both parts. When two of these give different answers, the joint is skipped.

## Joints that are locked, suppressed, or failed

- **Locked:** the joint gets limits that hold it where it stands. A note names its own limits.
- **Suppressed:** skipped with a note.
- **Failed, or rolled back past the timeline marker:** skipped, with Fusion's message. Such a
  joint holds nothing in Fusion, and it could move a part in SolidCraft.
- **Standing past its own limits:** skipped. SolidCraft would move the part to the limit. An
  angle that is inside the limits a whole turn away is exported as that angle.

## Motion links, contact sets, and tangent relationships

None of them comes over, and a warning names each. The parts keep their places.

SolidCraft has the same thing as a motion link: one value of a joint follows one value of
another, as `ratio * value + offset`. The model can state it as `motion_links`, and the converter
writes it. It refuses a link that would move a joint from where it stands. The add-in doesn't
fill it in yet, because what Fusion states for the ratio and the direction isn't confirmed.

## Joints inside a component

The model lists joints for the top design only, with each side naming one placed part
and giving its frame in the top design's space. A part document can't hold a joint, so a
joint inside a component is exported once for each placement of the component.

Fusion lists such a joint once, on the component, seen through one placement of it. The
occurrence chain of each side starts at the top and runs through that placement: it is the
longest start of the chain that is a placement of the component. The joint's origins are in
the top design's space, but each side's axes are in its part's space. We turn both axes by that part's placement,
including joints of the top design. JointOrigin offsets follow those turned axes.

### The position in each placement

A joint's position belongs to a placement, not to the component. When a component is placed
twice and its hinge is turned, only the parts of one placement move.

- **Parts:** each part stands where the top design's list of all occurrences has it.
- **Frames:** each side's frame stays on its own part, so it moves with that part from the
  placement the joint was read through to the other one.
- **Position:** the difference between the two placements gives the joint's position. The top design's list of all joints also
  has an entry for each placement. If exactly one entry has the same joint type and the same
  full chains on both sides, its values are used. They must agree with the parts to
  0.0001 mm and 0.001 degrees, and so must its origins.
- **Whole turns:** without such an entry, the parts show an angle only up to whole turns. The
  one inside the joint's limits is used.
- **As-built joints:** only the parts are used. Fusion's list repeats the first placement in
  place of the second. An as-built joint's limits are counted from where its parts stand.

If the chains name no placement of the component, the joint is read as already being in
the component's space, but only when its origins lie on the named parts that way and not
when read in the top design's space, and only when the component stands in one place.
Otherwise it is skipped.

The exported name is the path of the placement and then the joint's name, for example
`Frame:2/Hinge`. A number is added if that name is already taken.

A joint in a component is skipped with a note that says which of these applies:

- **mirrored placement**: the component, one above it, or the part on one side is mirrored.
- **missing occurrence**: a side has no occurrence, or names one that isn't there. Fusion
  gives no occurrence for a side on the component's own geometry.
- **cannot be tied to one placed part**: a side is a subassembly without geometry of its
  own, or two occurrences share one name.
- **suppressed placement**: the component or the part on one side is suppressed.
- **placement was not exported**: the transform or component could not be read; the reason
  is included.
- **its sides name different placements of the component**: the two chains run through
  different placements, or only one of them names a placement.
- **it names no placement of its component**: the frames can't be shown to be in the
  component's space, or the component stands in more than one place.
- **joint position does not match where the parts stand**: the parts differ between two
  placements in a way this joint can't make, or the entry for this placement doesn't fit them.
- **deep geometry axes are not confirmed**, **as-built geometry owner is unavailable**, or
  **JointOrigin component axes are not confirmed**: the possible owners give different axes.
  We accept these cases when both readings agree, and keep rigid joints at their placed position.

- **its parts stand outside the joint's limits**, or **its limits allow more than one turn**:
  no whole turn, or more than one, fits the limits.
- **Fusion doesn't list where the part stands**: the list of all occurrences has no single
  matrix for a part.
- **as-built joint with nonzero motion**: its axis direction is unstated, or its motion type
  cannot be rebased exactly. Placements where it is at rest are still exported.
- **its frames come from joint origins only**: nothing confirms which space they are in.
  This applies only when the placement the joint was read through moves the component.

When the placement a joint was read through is mirrored, suppressed, or not exported, the
joint is skipped for every placement.

A side on a subassembly that has geometry of its own is tied to that geometry.

A joint of the top design names the full path of each side too, so a part inside a
subassembly is found. The reasons above for a side apply to it as well.

## Rigid joints whose axes aren't parallel

SolidCraft solves a joint again when it opens the design, so a joint must state where the
parts really stand. The axis Fusion reports for a side of a rigid joint isn't always the
axis the joint aligned. A rigid joint only holds its parts in place, so when both origins
are at the same point (to 0.001 mm) and there is no offset or angle, both sides are written
with the frame of the second occurrence. Solving the joint then moves nothing.

When the frames of a rigid joint don't fit where the parts stand, and Fusion shows the joint as
healthy, it is written as an as-built joint. That one states no frames of its own, only that the
two parts are held as they stand. A note says so. When Fusion doesn't show it as healthy, it is
skipped.

## Rigid groups

A rigid group becomes rigid as-built joints from one of its parts to each other one, so a
group of N parts gets N - 1 joints. All of them use the frame of that one part, taken from
its placement, so no part moves. The one part is the first that is grounded, or that sits in
a grounded subassembly. Without one it's the first member. The joints are named after the
group: `Group1`, `Group1 (2)`, and so on. Two parts that already have a rigid joint get no
second one.

A group inside a component or a linked design holds its parts in every placement of that
component. A group of the top design holds the one copy that Fusion names.

A group is written whole or not at all. It keeps its warning, with the number of members
that can't be told, when a member is mirrored, suppressed, missing, or not exported, when
two occurrences share its name, or when it's a subassembly with parts that the group doesn't
name. SolidCraft gets the parts of a subassembly without the subassembly. A guess about which
of them the group holds could free a part that Fusion holds. It could also lock one that moves.
Fusion's list holds occurrences only, so a member that is the top component itself wouldn't
show there.

## Limits and rest values

A joint limit in the model has both a minimum and a maximum, or it isn't there. When Fusion
sets only one of them, the joint is exported without that limit, and a warning names the
side that was left out, with its value. The joint's other limits stay. A rest value has no
counterpart either: the limits are exported, and a warning names the rest value.

## As-built joints away from zero

The zero of an as-built joint in SolidCraft is where the parts stand. Fusion's stored
placement is the position at the joint's current value, so both limits move by that value:

```
minimum = Fusion's minimum - current value
maximum = Fusion's maximum - current value
```

A hinge with limits of -30 and 90 degrees that stands at 20 degrees gets -50 and 70. A
slider with limits of -7 and 19 mm that stands at -4 mm gets -3 and 23. The axis and its
direction stay the same, so no sign changes.

This covers revolute, slider, and cylindrical joints. Such a joint is skipped when Fusion
doesn't state its axis direction, or when the parts stand outside its limits. As-built
pin-slot and planar joints away from zero are skipped, because the direction of their slide
after a turn isn't confirmed. A planar joint without limits is free all over its plane, so it is
exported wherever it stands. So is a ball joint.

## Sliders along a custom direction

The custom direction becomes the axis of the joint. It has to be in the top design's space,
like the rest of the joint, so it is used only when one of these holds for each side:

- the part isn't turned relative to that direction, so its own space gives the same one, or
- the slider stands away from zero, and the parts stand where that direction puts them and
  not where the part's own space would.

Otherwise the joint is skipped. An as-built joint has no such position to compare, so only
the first one can apply. Inside a component, a slider along a custom direction is exported only
when its space, that of the top design, and those of both parts all give the same direction.
