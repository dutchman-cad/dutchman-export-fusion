# Colors

Bodies come over with the color that Fusion shows. You don't have to set anything.

## Where a color comes from

In Fusion, a color can be set in several places. The exporter takes the first one that it finds:

1. the faces, when all or nearly all of them have the same appearance
2. the body, as it shows in its place in the assembly
3. the placement of the component, and the assembly around it
4. the component
5. the body itself
6. the material, such as steel

A single face with an appearance of its own keeps its color, up to 2,000 such faces for each body.

## An example

A made-up lamp has a steel base. You drag a red appearance onto the base, and a white one onto its top face.

- The base comes over in red. The color of the steel isn't used.
- The top face comes over in white.

You then place the lamp twice, and make the second one blue. Both lamps are one part in SolidCraft, and a part
has one color. The most frequent color is used, and a note names the body. To keep both colors, make the second
lamp a component of its own in Fusion: copy it, then use **Paste New**.

## What doesn't come over

- **Pictures:** decals, canvases, and textures such as wood grain. A texture becomes one plain color.
  Where Fusion gives no color for a picture, the body gets the color of its material. If there is none either, a note says so.
- **Shine:** a body is only colored and more or less see-through. Clear glass and plastic get the same
  see-through setting, because Fusion states how they tint light, not how much passes.
- **A different color on the ninth copy or a later one:** only the first eight are read, and no note says so.
- **Some single faces:** when the exporter can't find a face again in the new part, the face has the color of its
  body, and a note says so.

## When a color is wrong

1. Look for a note that names the body.
2. If it says that several appearances share one ID, Fusion couldn't say which color it shows. This happens with
   imported STEP files. Give the body a new appearance of its own in Fusion, and export again.
3. If there is no note, please [report it](agents/fusion.md).

The export can take longer for such imported files, because it reads the colors from a temporary 3MF file.
