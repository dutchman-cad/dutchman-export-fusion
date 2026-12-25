# What "kept as stored shape" means

The part has the exact shape that it has in Fusion, but not the steps that made it. You can measure it,
print it, place it, and add new steps. You can't go back and change an old one, such as the depth of a hole.

The messages also say "stored geometry", and the other pages say "finished shape". All three mean the same.

## Why it happens

SolidCraft can't repeat every Fusion step exactly. When one step can't be written, the exporter doesn't guess. It
stores the shape instead, because a wrong shape would be worse than one without steps.

There are three cases:

- **From a step on:** the part is stored up to the step that couldn't be written, and the steps after it
  stay editable. The note says how many.
- **The whole part:** no step after it can be kept, so the part is one shape.
- **After the check:** the steps were written, but SolidCraft built another shape from them. The part is
  switched to its stored shape, and the note says what differed. Its sketches, and sometimes its first
  steps, are still in the timeline. Changing those doesn't change the part.

Other parts of the design aren't affected.

## An example

A plate has five steps: a sketch, an extrude, a rounded edge with a chord length, a hole, and a pattern of
the hole. A chord length can't be written.

- The plate is stored as it is after the rounded edge.
- The hole and the pattern stay editable, if they can be tied to the stored shape.
- To change the size of the plate, you have to go back to Fusion.

## What you can do

1. **Decide if it matters.** If you only need the shape, you're done.
2. **Find the step.** The note names it before the reason, such as `Plate/Fillet1`.
3. **Look up the reason** in [What each message means](fusion-warnings.md). It says what to use instead.
4. **Change that step in Fusion.** For the plate, use a fillet with a constant radius. Work on a copy if you
   need the original.
5. **Export again.** An existing file is never replaced: the new one gets the next free name.

If the next note names a later step, do the same with that one. Often one step is all it takes.

If the part comes from a linked design, answer Yes when the export asks to open linked designs. That alone can
bring its steps back. See [Linked designs](fusion-linked-designs.md).

## Ask for the stored shape yourself

If you don't want the steps of a part, name the part in a terminal:

```text
dutchman-export-fusion emit bracket.model.json -o bracket.solidcraft.json --stored Plate
```
