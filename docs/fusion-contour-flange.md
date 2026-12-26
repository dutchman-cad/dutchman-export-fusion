# Contour flanges

A Fusion contour flange that makes a sheet of its own comes over as SolidCraft's `sheet.flange` with
type `contour`. Its sketch curves stay editable. The side, the width, and the place of the profile
in the thickness are read from the finished sheet, just after the step. What Fusion's definition
calls direction and orientation isn't used, because it isn't proven what they mean.

## Which side the sheet is on

The profile lies on one face of the sheet, or in the middle of it. That leaves three possible
sheets. For each one, the add-in works out every face with all its corners: the flat and round faces
along the profile, the two ends, and the two long edges. The step is exported only when the faces of
the finished body are exactly those of one of the three, within 0.0001 mm, and no face is left over.
That also proves the thickness, the bend radius, the width, and the curves.

SolidCraft puts the sheet on the right of the curves' travel, seen against the sketch's normal, and
`flip` puts it on the left. The travel starts at the free end of the first curve in the list. A
single arc runs counterclockwise.

## Corners and arcs

`R` is the inside bend radius, `T` the thickness, and `a` the angle a corner turns.

| Profile | Inside radius | Outside radius | Each flat side ends before the corner by |
| --- | --- | --- | --- |
| Corner, sheet inside the turn | `R` | `R + T` | `(R + T) tan(a/2)` |
| Corner, sheet outside the turn | `R` | `R + T` | `R tan(a/2)` |
| Corner, profile in the middle | `R` | `R + T` | `(R + T/2) tan(a/2)` |
| Drawn arc of radius `r`, sheet toward its center | `r - T` | `r` | 0 |
| Drawn arc of radius `r`, sheet away from its center | `r` | `r + T` | 0 |
| Drawn arc of radius `r`, profile in the middle | `r - T/2` | `r + T/2` | 0 |

So a drawn arc is the outside of the bend when the sheet is on the side of its center, and the
inside when it is on the other side. The rule's bend radius doesn't change a drawn arc.

## Folded size and flat length

By hand, for a thickness of 1.5 mm, a bend radius of 3 mm, and a K-factor of 0.44. A quarter turn at
a corner takes `pi/2 * (3 + 0.44 * 1.5)` = 5.749115 mm of flat length.

| Profile | Side | Box in mm | Flat length in mm |
| --- | --- | --- | --- |
| L of 30 and 20 | inside | 30 x 20 | 46.749115 |
| L of 30 and 20 | outside | 31.5 x 21.5 | 49.749115 |
| U of 20, 30, and 20 | inside | 30 x 20 | 63.498229 |
| U of 20, 30, and 20 | outside | 33 x 21.5 | 69.498229 |
| Z of 20, 15, and 20 | either | 40 x 16.5 | 51.498229 |
| 30, arc of radius 8, 20 | inside | 38 x 28 | 61.246902 |
| 30, arc of radius 8, 20 | outside | 39.5 x 29.5 | 63.603096 |

SolidCraft unfolds a drawn arc at the middle of the thickness, whatever the K-factor of the rule is.
For the last two rows its flat pattern is 0.1414 mm longer. The folded part is the same. A note
names the difference for each such step.

## Width

- From the sketch to one side: a distance, with `reverse` for the side against the normal.
- The same to both sides: symmetric. The model states the whole width, SolidCraft takes half.
- Anything else, such as two different sides: the profile is copied to a sketch where the sheet
  begins, and the width is one distance from there. A note says so.

## On an existing plate

A profile that starts at a corner of a plain plate can go on from that plate. SolidCraft's contour
flange always makes a sheet of its own, so the step is exported as one edge flange for each line of
the profile. The add-in reads the plate just before the step. The finished body then has to be
exactly the sheet along the plate and the profile together, on the side of the plate's thickness.

| Corner | Position | Height from | Direction |
| --- | --- | --- | --- |
| Turns toward the thickness: the profile is outside the bend | `inside` | `outer` | `flip` |
| Turns away from it: the profile is inside the bend | `material_outside` | `inner` | |

The height is the length of the line. The sizes are right, but the edge flanges don't follow the
sketch. A note says so. By hand, for a plate of 50 x 40 and the same rule as above:

| Profile from the plate's edge | Box in mm | Flat length in mm |
| --- | --- | --- |
| 25 toward the thickness | 50 x 25 x 40 | 71.749115 |
| 25 away from the thickness | 51.5 x 26.5 x 40 | 74.749115 |
| 25 toward the thickness, then 30 outward | 80 x 26.5 x 40 | 101.498229 |

The plate has to come from a base flange with the same rule and be exactly as wide as the flange. It
can't have a cut or another flange yet. The profile has to have only lines, with a bend at the plate's edge.

## Rule

Thickness, bend radius, K-factor, and gap come from the active sheet metal rule, as for a base
flange. A bend radius override becomes the step's own radius. Tear and Straight bend reliefs are
stated in the rule for flanges that are added later. This sheet itself has none. SolidCraft takes no
rule with a bend radius of zero or a gap under 0.01 mm, so a step with such a rule is refused.

## Refusals

- A flange built onto a body that an earlier step made, except on a plain plate as above.
- A finished sheet whose faces fit none of the three sheets. The reason names how many faces fit.
- An arc that isn't tangent to the curve beside it: SolidCraft only bends between two lines.
- A profile with another kind of curve, with construction geometry, in several parts, or closed.
- A rule with a bend radius of zero or a gap under 0.01 mm.
- A suppressed step, which has no finished faces.

## What still needs a check in Fusion

SolidCraft 0.73 builds every sheet in the tables above with the same box, volume, and flat length as
worked out by hand. No sheet has been compared with a body that Fusion built. These facts are assumed. When one is wrong, the step is refused, except for
the K-factor, which no folded face shows:

- The definition lists its curves as `profiles`, whose `profileLoops` hold `profileCurves`.
- `feature.bodies` holds one body just after the step, with the four-cornered faces described above.
- A corner has round faces of radius `R` and `R + T` around one axis.
- A flange on a plate leaves one body with the plate's name, without an edge where the two meet.
- The component's `activeSheetMetalRule` is the rule of this sheet, and its K-factor also holds for a
  drawn arc.

Run this in Fusion's text command window for Python with a contour flange in the open design. It
only reads and prints. To see the facts about a flange on an existing edge, run it once with the
timeline just before the flange and once just after it, and compare the bodies.

```python
import adsk.core, adsk.fusion

def show(owner, *names):
    for name in names:
        try:
            value = getattr(owner, name)
            print("   ", name, "=", getattr(value, "value", value))
        except Exception as error:
            print("   ", name, "refused:", str(error)[:120])

def spot(p):
    return tuple(round(v * 10, 5) for v in (p.x, p.y, p.z))

design = adsk.fusion.Design.cast(adsk.core.Application.get().activeProduct)
for component in design.allComponents:
    print("component", component.name)
    rule = getattr(component, "activeSheetMetalRule", None)
    if rule:
        show(rule, "name", "thickness", "bendRadius", "kFactor", "gap", "reliefShape")
    for feature in component.features.flangeFeatures:
        print(feature.name)
        show(feature, "definitionType", "bendRadiusOverride")
        definition = feature.definition
        print("  ", definition.objectType, [n for n in dir(definition) if not n.startswith("_")])
        show(definition, "direction", "orientation", "distance")
        try:
            for profile in definition.profiles:
                for loop in profile.profileLoops:
                    print("   curves", [c.sketchEntity.objectType for c in loop.profileCurves])
        except Exception as error:
            print("   profiles refused:", str(error)[:120])
        print("   bodies", [body.name for body in feature.bodies])
    for body in component.bRepBodies:
        print("body", body.name)
        show(body, "sheetMetalRule")
        for face in body.faces:
            shape = face.geometry
            print("   ", shape.objectType, round(getattr(shape, "radius", 0) * 10, 5),
                  [spot(vertex.geometry) for vertex in face.vertices])
```

To check the K-factor, make the flat pattern of the last profile in the table by hand, and compare
its length with 61.246902 and 61.388273.
