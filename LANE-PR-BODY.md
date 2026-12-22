# Keep a component's features when an item makes no shape

One timeline item that the exporter didn't know made it replace a component's whole history with finished shape. A rigid group is such an item, though it only holds components together. In a large public CNC assembly this cost five components their features.

## What changes

- Rigid groups, motion links, canvases, and decals are skipped. They leave no `unsupported` entry and no gap in the numbering.
- The export doesn't read any of the four, so each gets an Info note and a warning that says what isn't carried over. A suppressed one gets only the note.
- In an assembly these notes are at the assembly level. The API gives a canvas or decal no owner, so they were refused before. Also, the converter leaves a linked part empty when that part has a warning of its own.
- An unknown type still falls back to stored shape.

## Why these types

From the Fusion API reference:

| Type | In the timeline | What it holds |
|---|---|---|
| `RigidGroup` | `timelineObject` | `occurrences` |
| `MotionLink` | `timelineObject` | `jointOne`, `jointTwo`, `valueOne`, and `valueTwo` |
| `Canvas` | `timelineObject` | `imageFilename`, `plane`, and `opacity` |
| `Decal` | `timelineObject` | `imageFilename`, `faces` it is shown on, and `opacity` |

`Snapshot`, `JointOrigin`, `ConstructionAxis`, and `ConstructionPoint` were already skipped, and `ConstructionPlane` is exported. `JointLimits` and `ContactSet` have no `timelineObject`, so they aren't timeline items and need no entry.

## Tests

New tests cover each type at each position in a part, suppressed items, assemblies, a linked part, and the fallback for unknown types. They use stand-in objects; this hasn't been run in Fusion.
