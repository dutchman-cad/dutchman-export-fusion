# How to read the notes after an export

After each export, a box shows what happened. Read it in this order.

1. **The first lines** name the new `.sc` file, or say why there is none.
2. **The result of the check** follows. "The bodies match" means that SolidCraft built the design and
   that its numbers agree with Fusion's. "Do NOT match" or "weren't checked" means that you have to
   compare the parts yourself.
3. **The counts** say how much came over, for example:

   ```text
   4 components exported, 1 items skipped, 1 kept as stored geometry, 2 Info notices
   ```

4. **The list** has the notes, grouped by part. Notes about the whole design are under "Assembly".

The box shows the first 25 lines of the counts and the list. Choose **Yes** to copy all of it, then paste it
into a text file. The list isn't lost if you choose No: the notes are in the `.model.json` file beside
your design, under `warnings`.

## Which notes matter

| The note | What it tells you | Do you have to act? |
|---|---|---|
| says "still differs from Fusion" or "do NOT match" | A shape is wrong. | Yes. Don't use that part yet. |
| says "came from Fusion as a finished shape" and "Look at it before you use it" | Only the volume differs, by at most 1 micrometer over the surface, and the center of mass by no more than that can cause. The export can't tell which program is right, so the body counts neither as matching nor as wrong. | Look at the part before you use it. |
| ends with "skipped" or "left out" | Something is missing: a joint, a body, or a curve. | Look whether you need it. |
| has "skipped:" in the middle | A step can't be written, and the reason follows. | Only if you want to edit that step. |
| says "kept as stored geometry" | The shape is right, but some or all of its steps are gone. | Only if you want to edit the part. |
| says "couldn't be put back" | Something in your Fusion design moved. | Yes. Use Undo in Fusion. |
| starts with "Info:" and doesn't end with "skipped" | Good to know. The step or the part came over. | Mostly no. |

**Don't pass over every "Info:" note.** A joint that is missing has one too, and it ends with "skipped". Others
name something small, such as a face that has the color of its body.

## An example

A made-up bracket gives this list:

```text
3 components exported, 2 items skipped, 1 kept as stored geometry, 1 Info notices

Bracket:
  Fillet3: FilletFeature skipped: chord length fillet: it has a width instead of a radius, which isn't supported
  Bracket/Fillet3: FilletFeature Fillet3: chord length fillet: it has a width instead of a radius, which isn't supported; 3 steps up to and including this one are kept as stored geometry, and the 2 steps after it stay editable
  Info: Hole1: the 118 degree drill tip is left out; a through hole has no bottom

Assembly:
  Info: Stand/Ball1: ball joint away from its rest position is not supported yet; skipped
```

- **The fillet** has two notes for one problem. It can't be written, so the bracket starts from its exact shape
  after the fillet, and the 2 steps after that can be edited. To edit the others too, use a fillet with a
  constant radius in Fusion, and export again.
- **The hole** is right. The note only says why a setting is gone.
- **The joint** is missing. The parts are in place, and you can add the joint in SolidCraft.

## Look up a message

[What each message means](fusion-warnings.md) has all of them, with what you can do.
[Kept as stored shape](fusion-stored-shape.md) explains the most frequent one.
