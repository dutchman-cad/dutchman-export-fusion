# Combine across components

In Fusion, one Combine can change a body of one component with bodies of others. SolidCraft gets the
components as parts with timelines of their own, so the step is divided.

## The part with the target

It gets the Combine. Each tool of another component arrives just before it as a stored body, named
after its component and body, such as `Arm Body1 tool`. The Combine uses that copy up. Tools of the
part itself stay as they are when Keep Tools is on.

The copy has the shape and the place that the tool had just before the step, read with Fusion's
timeline marker there. It doesn't follow later changes of the tool's component. To change the tool,
replace the stored body.

A tool that stands elsewhere or is turned gets a move after it's stored. A mirrored one is mirrored
first. Two Combines with one tool get a copy each, because the tool can change between them.

## The parts that lend a tool

With Keep Tools on, nothing changes there. With it off, the body is removed at that step.

## A component that is placed several times

The change belongs to the component, so every placement shows it, as in Fusion. The tool has another
place relative to each placement, so Fusion has to say through which one the step works. When it
doesn't, the step is refused, unless all placements give the same result, as they do inside a
subassembly.

## Refused

- The step is in a linked design that is only read in place, or a tool is in another design than the
  target. That timeline can't be rolled back to show the tool as it was.
- A component was moved, or a joint turned, without a captured position.
- The tool is a surface, or its STEP file doesn't hold exactly one solid.
- Fusion shows other bodies after the step than the exported step leaves, such as two pieces of a
  target that was cut through.
- A pattern or mirror repeats the step. That pattern or mirror is refused then, not the Combine.
