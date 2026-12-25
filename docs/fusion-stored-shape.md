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

## Parts with many loose surfaces

An imported part can have thousands of surface bodies that don't belong to a solid. When a part has more than
20 of them, the exporter puts up to 500 into one file. A file for each took Fusion many minutes, and SolidCraft
used more memory than most computers have.

You get the same bodies as before, each with its own name, color, visibility, and place. The exporter doesn't
trust the order in such a file. Each surface has a name of its own there, one of its corners has to be where
the body has it in Fusion, and SolidCraft has to give it the same area and the same box. If one surface fails, the
surfaces of that file get a file each, and a note names the reason. A see-through surface and a second one of
the same name always get a file of their own in the design.

Two limits protect your computer:

- **More than 1,500 stored bodies with a file of their own:** SolidCraft isn't started. The script is
  written, but there is no `.sc` design, and nothing was compared with Fusion.
- **More than three quarters of the computer's memory:** the exporter stops the SolidCraft that it started, and the
  note says so. This works on Linux and macOS. On Windows the exporter can't tell how much memory SolidCraft
  takes, so only the first limit helps there.

To change the first limit, set the environment variable `DUTCHMAN_MOST_SINGLE_FILES` to another number
before you start Fusion or the program:

```text
DUTCHMAN_MOST_SINGLE_FILES=3000 dutchman-export-fusion complete hull.model.json -o hull.solidcraft.json
```

## Ask for the stored shape yourself

If you don't want the steps of a part, name the part in a terminal:

```text
dutchman-export-fusion emit bracket.model.json -o bracket.solidcraft.json --stored Plate
```
