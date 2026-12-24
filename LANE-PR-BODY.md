## What changes for you

A Combine whose bodies belong to different components now comes over as an editable step. Before, it was
refused, and the part came over as finished shape up to that step.

- The part with the target keeps the Combine. Each tool of another component arrives there as a stored
  body, named after its component and body. It looks and stands as the tool did just before the step.
- With Keep Tools on, the tool's own part doesn't change. With it off, the body is removed there at that step.
- Join, cut, and intersect work, with several tools, tools of several components, and turned or mirrored
  placements.
- A body that was moved into a component of its own later (Create Components from Bodies) keeps the steps
  that other components made on it.

The stored tool doesn't follow later changes of its component. The export list says so.

## Still refused, with the reason

- The step is in a linked design that is only read in place, or a tool is in another design than the target.
- A component is placed several times, and Fusion doesn't say through which placement the step works.
- A component was moved without a captured position.
- The target is in more than one piece after the step.
- A pattern or mirror that repeats such a Combine.

## Not tested yet

The code and its tests were written without running them. CI has to show that they pass, and one design in
Fusion has to confirm what Fusion states for the target and tools of such a step.
