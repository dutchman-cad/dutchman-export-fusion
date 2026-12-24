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
Joints on a mirrored placement are skipped. A rigid group holds it all the same, because it needs no
frame from Fusion.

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
- **Position:** the difference between the two placements gives the joint's position for
  revolute, slider, cylindrical, and planar joints. The top design's list of all joints also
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
  own that no [rigid group](#rigid-groups) holds to its parts, or two occurrences share one name.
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

- **can't be derived from its parts**: a ball or pin-slot joint stands differently in this
  placement than in the one it was read through.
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

Any other joint with axes that aren't parallel, or a rigid one with its origins apart, is
skipped with "joint axes are not parallel where the parts stand".

## Rigid groups

A rigid group becomes rigid as-built joints from one of its parts to each other one, so a
group of N parts gets N - 1 joints. All of them use the frame of that one part, taken from
its placement, so no part moves. The one part is the first that is grounded, or that sits in
a grounded subassembly. Without one it's the first member that isn't mirrored. The joints are named after the
group: `Group1`, `Group1 (2)`, and so on. Two parts that already have a rigid joint get no
second one.

A group inside a component or a linked design holds its parts in every placement of that
component. A group of the top design holds the one copy that Fusion names.

A group can hold the component it's in. Its other parts are then held to that component's own
bodies. The name of that member is the component's own occurrence, not a part inside it.

SolidCraft gets the parts of a subassembly without the subassembly. So a member that is a
subassembly is held like this:

- **With bodies of its own:** they are one part, and that part gets the joint.
- **Without bodies of its own:** it's only a place. When another group holds parts to that place,
  one of them gets the joint. A joint on such a subassembly goes to that part too, and a note
  names it.
- **Grounded in Fusion:** one part that the group holds to it is grounded, with a note.
- **With parts that the group doesn't name:** those parts get no joint from the group, because they
  could still move inside the subassembly. A warning names the ones that nothing else joins to it.

A member can't be told when it's missing or not exported, or when two occurrences share its name.
The others are still held together, and a warning gives the number of missing members with the reasons.
The group isn't exported at all when fewer than two members are left, when a member is suppressed, or
when Fusion marks a group with such a member with a warning or an error.

Fusion can list a member without an occurrence. In a linked design this can be the design's top
component, which has none there. The exporter then reads the group through a placement of that
component. It takes that list only when it names the same members and the component in place of the
one without a name. Otherwise the warning says that a member is missing. For a group of the open
design's top component there is no such placement.

`scripts/probe-rigid-groups.py` lists what Fusion gives for each group of the open design. It only
reads.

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
after a turn isn't confirmed. Every ball joint away from rest is skipped.

## Sliders along a custom direction

The custom direction becomes the axis of the joint. It has to be in the top design's space,
like the rest of the joint, so it is used only when one of these holds for each side:

- the part isn't turned relative to that direction, so its own space gives the same one, or
- the slider stands away from zero, and the parts stand where that direction puts them and
  not where the part's own space would.

Otherwise the joint is skipped. An as-built joint has no such position to compare, so only
the first one can apply. A flip, an offset, or an angle is refused. The same is true of a
slider along X or Y. A slider along a custom direction inside a component is always skipped.
