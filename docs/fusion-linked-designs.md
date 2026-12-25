# Linked designs

A linked design is a Fusion design of its own that you inserted into another one. Fusion shows it with a
chain icon in the browser. Its parts come over like all others, and the export can ask you one question.

## The question

> Open linked designs to read their editable steps?

- **No:** nothing is opened. Each linked part has the right shape. Some come over without their steps, because
  Fusion doesn't let the export go back in the timeline of a design that is only linked.
- **Yes:** the export opens the linked designs that it needs, one at a time, reads their steps, and closes
  those it opened without saving. This takes longer.

Choose No for a first look. Choose Yes when you want to edit the linked parts in SolidCraft.

**Before you choose Yes, save your work.** Fusion may compute the designs again while they're open.

## When Fusion asks to save

The export doesn't change linked designs, but Fusion can mark them as changed. The box at the end names them.

- **You had no unsaved changes in it:** choose "Don't save".
- **You had unsaved changes in it:** check the design first, because your own changes are in there too.

## An example

A made-up cart has a frame and four copies of a linked wheel.

1. You choose No. The frame has its steps. The note for the wheel says that its shape is kept as stored geometry.
2. You export again and choose Yes. The export opens the wheel once, although there are four copies.
3. The wheel now has its steps. Change it in SolidCraft, and all four copies change.

The new design isn't linked to the Fusion designs any more. If the wheel changes in Fusion later, export again.

## When a linked part still has no steps

The note says why. The usual reasons are:

- **The version differs.** The cart uses an older version of the wheel, and Fusion only offers the newest. Use **Get
  Latest** in Fusion, and export again.
- **The design can't be opened.** You're offline, or it belongs to someone who didn't share it with you.
- **The bodies differ.** Someone changed the wheel after it was inserted, so its steps would give another shape.
- **A step isn't supported.** That is the same as in any design. See [which steps come over](fusion-steps.md).

[Assemblies and linked components](fusion-assemblies.md#opening-a-linked-design) has the details.
