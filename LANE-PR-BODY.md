## What changes for you

More sweeps stay editable:

- **A part of the path:** a sweep that stops part way, or that goes both ways from its profile, gets a path that is only that part.
- **A taper:** it comes over as the size of the sweep's end. That works along a straight path. The profile is a circle around the path, or its sides are straight and all equally far from it. Other tapers are refused, because SolidCraft scales a profile where Fusion moves its sides.
- **One guide rail:** a straight rail beside a straight path, scaled or stretched.
- **A twist:** its direction is compared with Fusion's faces. A twist that can't be compared still comes over, with a warning. A twist whose profile stands part way along the path is now refused, because it would start in the wrong place.

Fusion doesn't state how it measured these, so its end faces have to show it. When they don't, the step is refused with the reason. A guide surface is still refused: SolidCraft has nothing like it.

`docs/fusion-steps.md` compares the two programs' sweeps.

## Not checked yet

Nothing in this change was built or run, and no test was run. How Fusion measures these options is still to be confirmed in Fusion.
