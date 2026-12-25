# Assemblies and joints: first steps

This page is for your first export of a design with several components.
[Assemblies and linked components](fusion-assemblies.md) has every detail.

## What you get

| In Fusion | In SolidCraft |
|---|---|
| A component | A part with its own steps |
| Four copies of one component | One part, placed four times |
| A component inside another one | A part in the top design, in the same place |
| A mirrored component | A second part, named with `(mirrored)` |
| A joint | A joint between the same two parts |
| A rigid group | Rigid joints from one part of the group to each other one |
| A motion link, a contact set, or a constraint between components | Nothing. Constraints and motion links have a note. |

Every part stands where Fusion shows it, also when a joint can't come over.

## Before you export

1. **Save the design.**
2. **Fix what has a warning** in Fusion's timeline.
3. **Capture or revert positions.** If you dragged a part, Fusion offers **Capture Position** or **Revert**.
   Without that, the export can't tell where the part stood at each step.
4. **Drag the timeline marker to the end.** What comes after it isn't exported.

## An example

A made-up box has a body, a lid, and two hinges:

- The two hinges are copies of one component.
- The lid turns on the body with a revolute joint, from 0 to 110 degrees.
- A rigid group holds the hinges to the body.

You get three parts: the body, the lid, and one hinge that is placed twice. The lid turns from 0 to 110 degrees. The
rigid group became two rigid joints, one for each hinge.

Suppose that the joint had only the upper limit. SolidCraft needs both, so the lid would turn without limits, and
a note would say so. Set a lower limit of 0 in Fusion, and export again.

## Which joints come over

Rigid, revolute, slider, cylindrical, pin-slot, planar, and ball joints do. These cases don't:

- a ball joint that isn't at rest
- a joint on the geometry of the top design itself, and not on a component
- a joint on a mirrored part
- a joint whose stated position doesn't fit where its parts stand

A joint inside a component comes over once for each copy of that component. Its name then starts with the copy,
for example `Frame:2/Hinge`.

## When a joint is missing

1. Find its name in the list after the export. The reason follows the name.
2. Look the reason up under [Joints](fusion-warnings.md#joints).
3. Add the joint in SolidCraft. The parts already stand in place, so nothing has to move.
