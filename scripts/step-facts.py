"""Fusion script: draw one small part for each open question of the exporter, and write down what Fusion says.

How to run it
1. Copy this file into a folder named `step-facts`, and make an empty folder for the results.
2. To repeat the changed cases only, set RUN = RUN_AGAIN after both lists below.
   Set OUTPUT below to that second folder. Shorten RUN to run only some cases.
3. Run the script from Fusion's Scripts and Add-Ins dialog. Progress goes to the Text Commands window.

Every case draws made-up shapes with round sizes in a new design of its own, reads them, and closes that design
without saving. The script opens no dialog, starts no program, and uses no network. It never works on a design that
it didn't create, and it writes only below OUTPUT.

The result is `step-facts.json`, written before and after every case, so a case that ends Fusion is still marked
"running". A later run with other names in RUN adds to the same file. A file from another version of Fusion is
renamed first. Lengths are in cm, areas in cm2, and volumes in cm3, like in Fusion's API. Angles are in radians
unless the name says degrees.

What a result says
- `state`: "read", "not made" (this Fusion has no call for the step, or it refused the values; `why` says which calls
  were tried), or "failed" (`why` has the traceback).
- `checks`: each with what was `got`, what it `means`, and whether that `holds` for the exporter's code.
- `verdict`: "right" when every check holds, "wrong" when one doesn't, "facts only" without a check.
- `read`: everything that was read, to look at when a check doesn't hold.
At the top, `assumed_names` says which of the names in ASSUMED this Fusion has, with their descriptions, and
`calls` lists what the classes for ribs, webs, embosses, flanges, threads, and fillets can do. They answer the cases that weren't made.

The table: branch `wip/exporter-<name>`, then case, question, part, what is read, and which answer shows that the code
is right or wrong. A branch that tries several readings and refuses the rest is right when one of its readings fits.
"Wrong" then means that it refuses a step it was written for, unless the row says more.

path-patterns
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| path-start-open | What is startPoint, and from which end does it count? | A block along a line of 6 and a quarter arc of radius 4, start 0.25, 3 copies, spacing 2 | centers of the bodies, order of the path's pieces | 0.25 of the true length, from either end | another place |
| path-start-circle, path-start-circle-30, path-start-circle-60 | Where does a whole circle start as a path? | The same block, circle of radius 5, start 0.1, 0.3, and 0.6, spacing 3 | centers of the bodies, the curve's own first point | on the x axis of the sketch, or at the curve's own first point | another place |
| path-start-closed | Are the pieces of a closed chain listed end to end? | The same block, rectangle of 8 x 6, start 0.25, 4 copies, spacing 5 | pieces of the path, centers | the pieces meet in their order, and the copies fit | they don't meet, or the copies are elsewhere |
| path-symmetric-spacing | Which side gets more copies when there are 4? | Open path, start 0.5, 4 copies, spacing 1.5 | centers of the bodies | 2 on one side and 1 on the other | another split |
| path-symmetric-extent | Does the extent cover both sides, or each one? | Open path, start 0.5, 4 copies, extent 6 | centers of the bodies | either | another spacing |
| path-closed-extent | Does an extent all around leave a place for the original? | The rectangle, 4 copies, extent 28 | centers of the bodies | steps of 28 / 4 or 28 / 3 | another spacing |
| path-turned | How do copies turn with the path, and what does `transform` say then? | Open path, 3 copies, spacing 4, orientation along the path | centers of the bodies, `transform` of each instance | each body turns with the tangent about the path's point | the centers are elsewhere |
| path-suppressed | Does the quantity count a suppressed copy, and do the others stay? | Open path, 5 copies, spacing 2, the third one suppressed | quantity, suppressedElementsIds, faces, centers | quantity 5, one id, one place empty | the others move, or the quantity drops |
| mirror-faces | What does a mirror of a hole's wall leave? | A plate of 10 x 6 x 1 with a hole at (2, 3), mirrored across x = 5 | volume, round faces | the volume of one more hole, and its wall at (8, 3) | anything else |
| mirror-body-feature | What do a mirror of a body that the plane cuts and then one of its hole leave? | A block from x = -4 to 6 with a hole at x = 3, two separate mirrors: body, then hole across x = 0 (mixed seeds are refused) | volumes of both bodies | the copy has 1 hole (body first) or 2 (feature first) | another volume, or more bodies |
| mirror-body-combined | Are copies joined to their own originals with isCombine? | A block that touches x = 0, with a hole, two separate mirrors: body, then hole (mixed seeds are refused) | volume, number of bodies | one body of twice the volume | anything else |

copy-thicken
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| grid-suppressed | In which order are the elements of a grid listed? | A block, 3 x 4 copies, element 5 suppressed | ids, `transform`, centers | 12 elements, and exactly one place is empty; the order isn't used | more places are empty |
| thicken-symmetric | Is a symmetric thickness the whole or the half? | A flat 4 x 4 surface at z = 1, 0.3, symmetric | box of the new body | 0.3 or 0.6 high, even on both sides | another height |
| thicken-chain | Which faces does Chain Selection take along? | An extruded open line of 3 tangent to a quarter arc of radius 1, height 4 | volume of the new body | line and arc thickened together | only the line, or more faces |
| cut-paste | What does a cut and pasted body leave behind? | A block in one component, cut and pasted into another | bodies of both components, `sourceBody` | gone from the first, in the same place in the second | it stays in the first |

surface-steps
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| extend-tangent | Is the tangent strip on a flat surface a face of its own? | A flat 4 x 3 surface, one edge out by 1, tangent | area, number of faces | area 16, with 1 or 2 faces | another area |
| extend-tangent-round | The same on a cylinder. | A surface of radius 2 and height 3, its round end out by 1 | area, number of faces | 4 / 3 of the area, with 1 or 2 faces | another area |
| extend-corner | How is the corner filled when two edges meet? | The flat surface, two edges beside each other out by 1, natural, aligned | area, corners | area 20 | area 19, a corner left open |
| fill-join | What does a Boundary Fill that joins change? | A block with a pocket of 16 that a plane closes; the pocket is joined | bodies before and after | the block grows from 56 to 72, no other body | a new body, or another volume |
| fill-cut | What does a Boundary Fill that cuts change? | A 6 x 4 x 2 block and the plane x = 4; the cell of 16 is cut | bodies before and after | the block shrinks from 48 to 32 | anything else |
| trim-surface-body | Does `isSelected` mark the removed piece, and does the cut follow the tool body? | A flat 4 x 3 surface, trimmed by a round surface body at x = 2 | area and box left | area 6, x from 0 to 2 | the other half stays; the export would keep the wrong piece |
| split-face-curves | Do several curves split along their sketch's normal? | The top of a 6 x 6 x 1 block, two lines that make a corner and leave the face | areas on top | 12 and 24 | other areas |
| split-face-short | Do curves that end inside a face go on along their tangents? | The same with shorter lines, extended | areas on top | 12 and 24 | no split, or other areas |

draft-kinds
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| draft-chain | Are faces that come along through a tangent chain in inputFaces, and what do they become? | A 6 x 4 x 2 block, one upright edge rounded by 1, one side drafted by 5 degrees | inputFaces, lean of each finished face | 3 faces lean by 5 degrees | another lean or number |
| draft-leaning | Is the angle the lean in the end, or is it added? | A block with a taper of 3 degrees, one side drafted by 5 degrees | lean before and after | 5 degrees | 8 or 2; the step is refused |
| draft-two-sides | Does a draft with two angles make one face on each side? | A 6 x 4 x 2 block, 4 and 6 degrees from the plane at half height | lean and height of each face | one face of 4 and one of 6 degrees | anything else |
| draft-pin | What does a cylinder become? | A pin of radius 1 and height 2, 5 degrees from its foot | kinds of faces, area of the top | a cone, wider or narrower by 2 tan 5 at the top | anything else |

sweep-kinds
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| sweep-partial | Is distanceOne a share of the path's true length? | A circle of radius 0.5 along a line of 4 and a quarter arc of radius 4, share 0.5 | volume, end face | half of the true length | another place |
| sweep-partial-both | What are both shares measured from when the profile stands inside the path? | The circle at z = 0 on a line from -4 to 6, shares 0.5 and 0.25 | both ends | shares of each side, or of the whole path, in either order | another place |
| sweep-taper | Does a positive taper widen or narrow? | A 2 x 2 square along a line of 5, 5 degrees | area of the end | scale 1 + or - 5 tan 5 | another size |
| sweep-twist | Which way does a positive twist turn? | A 2 x 1 rectangle along a line of 5, 30 degrees | corners of the end | 30 degrees either way | another angle |
| sweep-twist-partial | Is the twist for the swept part, or for the whole path? | The same with a share of 0.5 | corners of the end | 30 or 15 degrees, either way | another angle |
| sweep-rail-scale | How does a guide rail size the profile with "scale"? | A 2 x 2 square, a rail from its side at 1 out to 2 | area of the end | 16 | another size |
| sweep-rail-stretch | The same with "stretch". | the same | area of the end | 8 | another size |
| sweep-rail-none | The same with "no scaling". | the same | area of the end | 4, which is refused | another size, which could fit a wrong reading |
| sweep-rail-partial | Can a rail go with a share of the path? | the same with a share of 0.5 | whether it is made, area of the end | facts only: the code refuses it | - |
| sweep-rail-taper | Can a rail go with a taper? | the same with 5 degrees | whether it is made, area of the end | facts only: the code refuses it | - |
| sweep-rail-twist | Can a rail go with a twist? | the same with 30 degrees | whether it is made, corners of the end | facts only: the code refuses it | - |

emboss-rib
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| rib-symmetric | Is the thickness the whole wall? | A block with an inside corner, a slanted line, thickness 0.5 | volume gained, height of the wall | volume 3, 1.75 to 2.25 | volume 6 |
| rib-one-side | On which side of the line does it lie? | the same, not symmetric | volume gained, height of the wall | volume 3, 2 to 2.5 or 1.5 to 2 | another height |
| web | Does a web stand on its line, evenly, down to the material? | A pocket of 4 x 2, a line across it at z = 2.5, thickness 0.5 | volume gained, sides of the wall | volume 3, 0.25 on each side | another volume or side |
| emboss-cylinder | Is the sketch rolled onto the cylinder, or projected straight? | A 2 x 1 rectangle beside a cylinder of radius 2, depth 0.2 | area of the raised face, volume gained | area 2.2, volume 0.42 | area 2.3038, volume 0.43982; the step is refused |

threads
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| thread-right | What size does a cosmetic thread give its cylinder? | A rod of radius 0.5 and length 4, M10x1.5 6g | radius, volume, thread info | radius 0.4925 | another radius |
| thread-left | Is the hand stated, and does a partial thread resize the whole rod? | the same, left-hand, length 1.5, offset 0.5 | isRightHanded, radius, length, offset, location | False, and radius 0.4925 all along | the hand isn't stated: a wrong label |
| thread-several | At which end does a partial thread on two faces start on each? | Two shafts on one axis with a neck between them, modeled, length 1 | height of the threaded faces | facts only: the code gives a label only when both start at one place | - |

offset-surface
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| offset-flat-out, offset-flat-in | Which name holds the picked faces, just after the step and just before it, and which side is a positive distance? | The top of a 4 x 3 x 1 block, 0.5 and -0.5 | members, picks, distance, area, place | one surface body of area 12 | another area |
| offset-round | the same | The wall of a rod of radius 1 and height 2, 0.5 | the same | radius 1.5, area 18.85 | another radius |
| offset-chain | Do tangent faces come along? | The top of a block with one round of radius 1, 0.5 | the same | top, round, and wall, area 19.07 | another area |
| offset-copy | Does it take the distance 0? | The top of a block, 0 | the same | area 12 | the step isn't made |

rigid-groups
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| rigid-group-inner | How does a group inside a component name its members? | A component with two parts and a group of both | members seen from the component and through its placement | 2 named members both ways | a member without an occurrence, or another number |
| rigid-group-children | Does the group list the children of a subassembly? | The group of that component and a third part, with and without children | members | facts only: the code warns about parts that aren't named | - |
| rigid-group-owner | Can a group hold the component that it is in? | The component's own group with its occurrence and one part | members, or the error | the occurrence of the owner is listed | a member without an occurrence |

face-outlines
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| outline-spline | Does an edge on a cut spline keep the whole spline as its geometry? | A shape with a spline on one side, cut off at x = 5 | knots, extents, ends, a point on the edge | the edge's extents lie within the knots, and its point is not an end | they don't; the outline could be wrong |
| outline-ellipse | What is the edge of half an ellipse? | Half of an ellipse of radii 2 and 1 | kind of curve, axes, ends, area | an ellipse, a part of one, or a spline, with area pi | another curve or area |

sheet-metal
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| flange-legacy-1mm, flange-legacy-2mm | How far inside the edge does the bend start? 1mm has radius 2 mm, 2mm has radius 1 mm. | Three 10 x 6 sheets, a flange of 60, 90, and 120 degrees on each | axis of the bend | R tan(a/2) + T / sin(a) | another distance; the flange is refused |
| flange-outside-1mm, flange-outside-2mm | the same | the same | the same | R tan(a/2) | another distance; only the comparison of the finished part would notice |
| flange-inside-1mm, flange-inside-2mm | the same | the same | the same | (R + T) tan(a/2) | another distance; only the comparison of the finished part would notice |
| flange-start-edge-1mm, flange-start-edge-2mm | the same | the same | the same | 0 | another distance; only the comparison of the finished part would notice |
| flange-tangent-1mm, flange-tangent-2mm | the same | the same | the same | R + T | another distance; the flange is refused |

full-rounds
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| full-round-rib | What does Fusion call the faces of its own full round, and what does it make of them? | A block of 6 x 4 x 1 with a rib of 1 x 4 x 2 on it, the top of the rib as a full round | every member of the step, its settings, and its sets, just after it and just before it; volume, round faces | the wall and the sides are under names that the exporter looks for, and a cylinder of radius 0.5 is in the middle | other names: the step is refused by name; another cylinder: the step is refused |
| full-round-two-rounds | Do two rounds of half the thickness make the same shape? | The same rib, both long edges of its top rounded by 0.5 | every member of the set, volume, round faces | the same volume, and cylinders of radius 0.5 around one axis in the middle | another axis or volume: the step is refused |
| full-round-wall-used-up | What is left when the first round uses up the wall to an edge that goes in? | A block with a step of height 1 in it, the upper edge and then the lower one rounded by 1, in one set | whether it is made, volume, round faces | facts only: the code refuses it | - |

contour-flange
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| contour-l | Where does the sheet lie, and what are its bends? | Lines of 3 and 2, width 4, thickness 0.15, bend radius 0.3 | volume, radii, direction, orientation, curves of the definition | one body, radii 0.3 and 0.45, the volume of one of the three sides | another volume or radius; the step is refused |
| contour-u | the same | Lines of 2, 3, and 2 | the same | the same | the same |
| contour-z | the same | Lines of 2, 1.5, and 2 | the same | the same | the same |

step-formulas
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| formulas | Does each size give the text that was typed? | A block of height `depth / 2` on a plane at `depth`, and a row of `copies` | `expression` and `value` of each size, also after `depth` changes | the typed text, and values that follow | a text that is turned into a number |

through-all-side
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| through-all-ahead, through-all-back | Does the definition of a through-all cut say its side, and do its side faces and the material left show it? | A 4 x 4 x 4 block, a 2 x 2 cut from a sketch at half height, one way | every member of the definition just before and just after the step, side faces, points inside the profile | both show the side it was made with, volume 56 | another side; the export would cut the wrong half |
| through-all-both | The same with both sides. | the same, both ways | the same | both show two sides, volume 48 | one side |
| through-all-pocket | What do they show when nothing lies on the other side? | The block with a 3 x 3 pocket up to the sketch, cut ahead | the same | ahead, volume 38 | another side |
| through-all-same-way | Where does a cut start whose second side is negative? | The block, through all ahead with a second side of -0.5 | the same | the side faces start 0.5 above the sketch, volume 58 | they start at the sketch; the step is refused |

thin-walls
| case | question | part | read | right | wrong |
|---|---|---|---|---|---|
| thin-open-one, thin-open-two, thin-open-center | On which side of an open line is Fusion's wall, and which faces does the step list for it? | Lines of 4 and 3 with a corner that turns left, thickness 0.2, height 1 | every member of the feature, its lists of faces, place of each side face, volume | the side faces are those of SolidCraft's wall inside or outside (in the middle for center), with square ends and a sharp corner | another place or a rounded corner; the step is refused |
| thin-closed-one, thin-closed-two, thin-closed-center | The same around a closed outline. | A rectangle of 4 x 3, thickness 0.2, height 1 | the same | the side faces are those of a wall inside or outside the rectangle (in the middle for center) | the same |

The API has no thicknessTwo on thicken inputs and no isCopy on move inputs; those cases were removed.

Not covered, because no call for them is even guessed here: drafts from a parting line, the depth of the thread in a
tapped hole, a Straight relief beside a flange, the K-factor of a drawn arc, and groups in linked designs. The
read-only scripts in those branches still need a part drawn by hand.

How sure the names are: every name of Fusion's API that this repository didn't use before is in ASSUMED. None of them was
checked in Fusion. A name that is missing makes its case "not made" or "failed",
never "right" or "wrong".
"""
import gc
import json
import math
import os
import time
import traceback

import adsk.core
import adsk.fusion

OUTPUT = ""  # an existing folder; the only place where this script writes

# The cases to run, in this order. Delete lines to run a part of them.
RUN = (
    "path-start-open", "path-start-circle", "path-start-circle-30", "path-start-circle-60", "path-start-closed",
    "offset-flat-out", "offset-flat-in", "offset-round", "offset-chain", "offset-copy",
    "path-symmetric-spacing", "path-symmetric-extent", "path-closed-extent",
    "path-turned", "path-suppressed",
    "mirror-faces", "mirror-body-feature", "mirror-body-combined",
    "grid-suppressed",
    "thicken-symmetric", "thicken-chain",
    "cut-paste",
    "extend-tangent", "extend-tangent-round", "extend-corner",
    "fill-join", "fill-cut", "trim-surface-body",
    "split-face-curves", "split-face-short",
    "draft-chain", "draft-leaning", "draft-two-sides", "draft-pin",
    "sweep-partial", "sweep-partial-both", "sweep-taper", "sweep-twist", "sweep-twist-partial",
    "sweep-rail-scale", "sweep-rail-stretch", "sweep-rail-none",
    "sweep-rail-partial", "sweep-rail-taper", "sweep-rail-twist",
    "rib-symmetric", "rib-one-side", "web", "emboss-cylinder",
    "thread-right", "thread-left", "thread-several",
    "rigid-group-inner", "rigid-group-children", "rigid-group-owner",
    "outline-spline", "outline-ellipse",
    "flange-legacy-1mm", "flange-outside-1mm", "flange-inside-1mm", "flange-start-edge-1mm", "flange-tangent-1mm",
    "flange-legacy-2mm", "flange-outside-2mm", "flange-inside-2mm", "flange-start-edge-2mm", "flange-tangent-2mm",
    "contour-l", "contour-u", "contour-z",
    "full-round-rib", "full-round-two-rounds", "full-round-wall-used-up",
    "thin-open-one", "thin-open-two", "thin-open-center", "thin-closed-one", "thin-closed-two", "thin-closed-center",
    "formulas",
    "through-all-ahead", "through-all-back", "through-all-both", "through-all-pocket", "through-all-same-way",
)

# Only the remaining cases affected by the first run.
RUN_AGAIN = tuple(name for name in RUN if name in {
    "rib-symmetric", "rib-one-side", "web", "mirror-faces", "mirror-body-feature", "mirror-body-combined",
    "path-suppressed", "grid-suppressed", "thicken-symmetric", "thicken-chain", "rigid-group-owner",
    "thread-right", "thread-left", "thread-several",
} or name.startswith(("flange-", "contour-")))

# ASSUMED: names of Fusion's API that nothing in this repository used before. The class in front is assumed too.
ASSUMED = (
    "Path.create", "ChainedCurveOptions.noChainedCurves", "Features.createPath", "Path.item",
    "Component.createOpenProfile", "ExtrudeFeatureInput.isSolid", "ExtrudeFeatureInput.setThinExtrude",
    "ExtrudeFeature.thinExtrudeWallLocationOne", "ExtrudeFeature.thinExtrudeWallThicknessOne", "ExtrudeFeature.sideFaces", "ConstructionPlane.deleteMe",
    "PathPatternFeatures.createInput", "PathPatternFeatures.add", "PathPatternFeatureInput.startPoint",
    "PathPatternFeatureInput.isSymmetric", "PathPatternFeatureInput.isOrientationAlongPath",
    "PathPatternFeature.startPoint", "PathPatternFeature.isOrientationAlongPath", "PathPatternFeature.isFlipDirection",
    "PathEntity.isOpposedToEntity", "PatternElement.id",
    "MirrorFeatureInput.isCombine",
    "DesignSheetMetalRules.addByCopy", "ThickenFeatures.createInput", "ThickenFeatures.add",
    "MoveFeatures.createInput2", "MoveFeatures.add", "MoveFeatureInput.defineAsFreeMove",
    "CutPasteBodies.add", "CutPasteBody.sourceBody",
    "ExtendFeatures.createInput", "ExtendFeatures.add", "ExtendFeatureInput.extendAlignment",
    "SurfaceExtendTypes.NaturalSurfaceExtendType", "SurfaceExtendTypes.TangentSurfaceExtendType",
    "BoundaryFillFeatures.createInput", "BoundaryFillFeatures.add", "BoundaryFillFeatureInput.bRepCells",
    "BoundaryFillFeatureInput.isRemoveTools", "BoundaryFillFeatureInput.cancel",
    "TrimFeatures.createInput", "TrimFeatures.add", "TrimFeatureInput.bRepCells", "TrimFeatureInput.cancel",
    "SplitFaceFeatures.createInput", "SplitFaceFeatures.add",
    "DraftFeatures.createInput", "DraftFeatures.add", "DraftFeatureInput.setSingleAngle", "DraftFeatureInput.setTwoAngles",
    "SweepFeatures.createInput", "SweepFeatures.add", "SweepFeatureInput.distanceOne", "SweepFeatureInput.distanceTwo",
    "SweepFeatureInput.taperAngle", "SweepFeatureInput.twistAngle", "SweepFeatureInput.guideRail",
    "SweepFeatureInput.profileScaling", "SweepProfileScalingOptions.SweepProfileScaleOption",
    "SweepProfileScalingOptions.SweepProfileStretchOption", "SweepProfileScalingOptions.SweepProfileNoScalingOption",
    "RibFeatures.createInput", "RibFeatures.add", "WebFeatures.createInput", "WebFeatures.add", "RibFeatureInput.isSymmetric", "RibFeatureInput.thickness",
    "EmbossFeatures.createInput", "EmbossFeatures.add",
    "ThreadFeatures.createInput", "ThreadFeatures.add", "ThreadFeatures.createThreadInfo", "ThreadInfo.create",
    "ThreadFeatureInput.isRightHanded", "ThreadFeatureInput.isFullLength", "ThreadFeatureInput.threadLength",
    "ThreadFeatureInput.threadOffset", "ThreadFeatureInput.isModeled",
    "RigidGroups.add",
    "SketchEllipses.add", "SketchFittedSplines.add", "Design.designSheetMetalRules",
    "FlangeFeatures.createBaseFlangeInput", "FlangeFeatures.createEdgeFlangeInput",
    "FlangeFeatures.createContourFlangeInput", "FlangeFeatures.createInput", "FlangeFeatures.add",
    "FlangeFeatureInput.bendPositionType", "ConstructionPlane.definition", "UserParameters.add",
    "Features.pathPatternFeatures", "Features.thickenFeatures", "Features.moveFeatures", "Features.cutPasteBodies",
    "Features.extendFeatures", "Features.boundaryFillFeatures", "Features.trimFeatures", "Features.splitFaceFeatures",
    "Features.draftFeatures", "Features.sweepFeatures", "Features.ribFeatures", "Features.webFeatures",
    "Features.embossFeatures",
    "Features.threadFeatures", "Features.flangeFeatures", "RigidGroup.deleteMe",
    "FilletFeatures.createFullRoundFilletInput", "FilletFeatures.addFullRoundFillet", "FullRoundFilletFaceSets.add",
    # Only read. One that is missing is written down as "no such property".
    "ExtendFeature.isChainingEnabled", "SweepFeature.profileScaling", "ThreadInfo.threadSize", "ThreadInfo.isInternal",
    "ThreadInfo.isTapered", "ThreadInfo.majorDiameter", "ThreadInfo.minorDiameter", "ThreadInfo.pitchDiameter",
    "ThreadInfo.threadPitch", "RibFeature.isFlipped", "EmbossFeature.isFlipped",
    "FilletFeature.fullRoundFilletFaceSets", "FullRoundFilletFaceSet.centerFace",
    "FullRoundFilletFaceSet.sideOneFaces", "FullRoundFilletFaceSet.sideTwoFaces",
    # These are in adsk.core.
    "Matrix3D.setToRotation", "Ellipse3D.majorAxis", "Cone.halfAngle", "Application.log",
)

RESULT = "step-facts.json"
NEAR = 1e-4  # cm, cm2, or cm3 between two values that are one, or as a share of a value above 1
QUARTER = math.pi / 2
PLANES = {"xy": "xYConstructionPlane", "xz": "xZConstructionPlane", "yz": "yZConstructionPlane"}
NORMAL = {"xy": 2, "xz": 1, "yz": 0}  # the axis that each plane is square to


class NotMade(Exception):
    """This Fusion didn't make the step. The text says what was tried."""


# ---- reading. Nothing in here returns an object of Fusion's, apart from `each`.

def kind(thing):
    return str(getattr(thing, "objectType", type(thing).__name__)).split("::")[-1]


def each(collection):
    if collection is None:
        return []
    if "item" in dir(collection) and "count" in dir(collection):
        return [collection.item(i) for i in range(collection.count)]
    return list(collection)


def spot(point):
    return [point.x, point.y, point.z]


def plain(value):
    """A value as JSON can hold it."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return round(value, 9) if math.isfinite(value) else repr(value)
    if isinstance(value, dict):
        return {str(key): plain(inner) for key, inner in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [plain(inner) for inner in value]
    try:
        there = dir(value)
        if "x" in there and "y" in there:
            return plain([value.x, value.y, value.z] if "z" in there else [value.x, value.y])
        if "expression" in there and "value" in there:
            return {"expression": plain(value.expression), "value": plain(value.value),
                    "type": type(value.value).__name__}
        if "getCell" in there:
            return [[plain(value.getCell(r, c)) for c in range(4)] for r in range(3)]
        if "item" in there or "__iter__" in there:
            return [plain(inner) for inner in each(value)][:50]
        if "distance" in there:
            return {"kind": kind(value), "distance": plain(value.distance)}
    except Exception as exc:
        return f"{kind(value)}, can't be read: {type(exc).__name__}: {exc}"
    return kind(value)


def told(read):
    """What `read` gives, or the error in its place."""
    try:
        return plain(read())
    except Exception as exc:
        return f"can't be read: {type(exc).__name__}: {' '.join(str(exc).split())}"


def stated(owner, *names):
    """What an object says under each name."""
    there = dir(owner)
    return {name: told(lambda: getattr(owner, name)) if name in there else "no such property" for name in names}


def members(owner):
    return [name for name in dir(owner) if not name.startswith("_") and name not in ("this", "thisown")]


def calls(owner):
    """The calls and properties of a class, or of an object's class, with their descriptions, for a step that couldn't be made."""
    owner = owner if isinstance(owner, type) else type(owner)
    return {name: " ".join(str(getattr(getattr(owner, name), "__doc__", "")).split())[:2500]
            for name in members(owner)}


def out_of(face):
    """The unit normal that points out of a face, at a point on it."""
    ok, normal = face.evaluator.getNormalAtPoint(face.pointOnFace)
    if not ok:
        raise ValueError("Fusion gives no normal")
    long = math.sqrt(sum(v * v for v in spot(normal)))
    return [v / long for v in spot(normal)]


def face_row(face):
    row = {"kind": told(lambda: kind(face.geometry)), "area": told(lambda: face.area),
           "center": told(lambda: spot(face.centroid)), "normal": told(lambda: out_of(face)),
           "corners": told(lambda: [spot(vertex.geometry) for vertex in face.vertices])}
    for name in ("radius", "halfAngle", "origin", "axis"):
        if name in dir(face.geometry):
            row[name] = told(lambda: getattr(face.geometry, name))
    return row


def box_of(thing):
    return [spot(thing.boundingBox.minPoint), spot(thing.boundingBox.maxPoint)]


def mass_of(body):
    """What Fusion measures of a solid at its best accuracy. The plain properties are coarser on round shapes."""
    return body.getPhysicalProperties(adsk.fusion.CalculationAccuracy.VeryHighCalculationAccuracy)


def body_row(body, faces=True):
    row = {"name": told(lambda: body.name), "solid": told(lambda: body.isSolid),
           "volume": told(lambda: mass_of(body).volume), "area": told(lambda: body.area),
           "box": told(lambda: box_of(body)), "lumps": told(lambda: body.lumps.count),
           "center": told(lambda: spot(mass_of(body).centerOfMass))}
    if faces:
        row["faces"] = [face_row(face) for face in body.faces]
    return row


def curve_of(entity):
    """The geometry of an edge or a sketch curve in the space of its component."""
    return entity.geometry if kind(entity) == "BRepEdge" else entity.worldGeometry


def curve_row(entity):
    shape = curve_of(entity)
    row = {"entity": kind(entity), "kind": kind(shape), "ends": told(lambda: shape.evaluator.getEndPoints()),
           "extents": told(lambda: shape.evaluator.getParameterExtents())}
    row.update(stated(shape, *(name for name in ("center", "radius", "normal", "majorAxis", "majorRadius", "minorRadius",
                                                "startAngle", "endAngle", "degree", "knots", "isRational", "controlPoints")
                               if name in dir(shape))))
    return row


def element_rows(feature):
    """The instances of a pattern in Fusion's order."""
    rows = []
    for element in each(feature.patternElements):
        rows.append({**stated(element, "id", "isSuppressed", "transform"),
                     "faces": told(lambda: [[kind(face.geometry), face.area, spot(face.centroid)]
                                            for face in each(element.faces)])})
    return rows


def agree(got, want, near):
    if isinstance(got, (list, tuple)) and isinstance(want, (list, tuple)):
        return len(got) == len(want) and all(agree(a, b, near) for a, b in zip(got, want))
    numbers = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (got, want))
    return abs(got - want) <= near * max(1.0, abs(want)) if numbers else type(got) is type(want) and got == want


# ---- making

def value(number):
    return adsk.core.ValueInput.createByReal(float(number))


def typed(text):
    return adsk.core.ValueInput.createByString(text)


def group(*things):
    found = adsk.core.ObjectCollection.create()
    for thing in things:
        found.add(thing)
    return found


def operation(name):
    return getattr(adsk.fusion.FeatureOperations, {
        "new": "NewBodyFeatureOperation", "join": "JoinFeatureOperation", "cut": "CutFeatureOperation"}[name])


def put(owner, name, *choices):
    """Set a property to the first of the values that Fusion takes. A property that isn't there is refused by name,
    because Python would put a new one on the object without a word."""
    if name not in dir(type(owner)):
        raise NotMade(f"{type(owner).__name__} has no {name}; it has {', '.join(members(owner))}")
    said = []
    for choice in choices:
        try:
            setattr(owner, name, choice)
            if not isinstance(choice, (bool, int, float)) or getattr(owner, name) == choice:
                return
            said.append(f"{type(choice).__name__}: taken, but it stays {plain(getattr(owner, name))}")
        except Exception as exc:
            said.append(f"{type(choice).__name__}: {type(exc).__name__}: {' '.join(str(exc).split())}")
    raise NotMade(f"{type(owner).__name__}.{name} takes none of the values tried: {'; '.join(said)}")


class Pen:
    """Draws in one component. Every place is given in the space of that component."""

    def __init__(self, component):
        self.component, self.features = component, component.features

    def plane(self, name, at=0.0):
        """An origin plane, or one beside it where its axis has the value `at`."""
        base = getattr(self.component, PLANES[name])
        if not at:
            return base
        for sign in (1, -1):
            made = self.component.constructionPlanes.createInput()
            if not made.setByOffset(base, value(sign * at)):
                raise NotMade("a plane at a distance was refused")
            plane = self.component.constructionPlanes.add(made)
            if abs(spot(plane.geometry.origin)[NORMAL[name]] - at) <= 1e-6:
                return plane
            plane.deleteMe()
        raise NotMade("a plane at a distance isn't where it was asked for")

    def sketch(self, name="xy", at=0.0):
        return self.component.sketches.addWithoutEdges(self.plane(name, at))

    @staticmethod
    def flat(sketch, point):
        """A place of the component on the plane of a sketch. A sketch point stays what it is."""
        if not isinstance(point, (list, tuple)):
            return point
        there = sketch.modelToSketchSpace(adsk.core.Point3D.create(*point))
        if abs(there.z) > 1e-6:
            raise NotMade(f"{point} isn't on the plane of its sketch")
        return adsk.core.Point3D.create(there.x, there.y, 0)

    def lines(self, sketch, points, closed=False):
        """Lines that share their end points, so that Fusion sees one chain."""
        draw = sketch.sketchCurves.sketchLines
        made = [draw.addByTwoPoints(self.flat(sketch, points[0]), self.flat(sketch, points[1]))]
        for point in points[2:]:
            made.append(draw.addByTwoPoints(made[-1].endSketchPoint, self.flat(sketch, point)))
        if closed:
            made.append(draw.addByTwoPoints(made[-1].endSketchPoint, made[0].startSketchPoint))
        return made

    def arc(self, sketch, start, middle, end):
        return sketch.sketchCurves.sketchArcs.addByThreePoints(*(self.flat(sketch, p) for p in (start, middle, end)))

    def circle(self, sketch, center, radius):
        return sketch.sketchCurves.sketchCircles.addByCenterRadius(self.flat(sketch, center), radius)

    def add(self, collection, made):
        """The step of an input. One that Fusion makes with an error counts as not made."""
        try:
            feature = collection.add(made)
        except RuntimeError as why:  # how Fusion says no
            raise NotMade("Fusion refused the step: " + " ".join(str(why).split())) from None
        if feature is None:
            raise NotMade("Fusion made nothing of the input")
        if feature.healthState == adsk.fusion.FeatureHealthStates.ErrorFeatureHealthState:
            raise NotMade("Fusion marks the step as failed: " + str(feature.errorOrWarningMessage))
        return feature

    def extrude(self, profile, height, how="new", body=None, taper=None, solid=True):
        """An extrude of `height` (a number, or a text with units) along the normal of its sketch."""
        extrudes, ways = self.features.extrudeFeatures, adsk.fusion.ExtentDirections
        made = extrudes.createInput(profile, operation(how))
        if not solid:
            put(made, "isSolid", False)
        size = typed(height) if isinstance(height, str) else value(height)
        extent = adsk.fusion.DistanceExtentDefinition.create(size)
        given = (extent, ways.PositiveExtentDirection) + (() if taper is None else (value(math.radians(taper)),))
        if not made.setOneSideExtent(*given):
            raise NotMade("an extrude was refused")
        if body is not None:
            made.participantBodies = [body]
        return self.add(extrudes, made)

    def prism(self, points, height, z=0.0, **more):
        """An upright body, or a step on one, over a polygon at the height `z`."""
        sketch = self.sketch("xy", z)
        self.lines(sketch, [(x, y, z) for x, y in points], closed=True)
        return self.extrude(sketch.profiles.item(0), height, **more)

    def block(self, x0, y0, x1, y1, height, z=0.0, **more):
        return self.prism([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], height, z, **more)

    def rod(self, x, y, radius, height, z=0.0, **more):
        sketch = self.sketch("xy", z)
        self.circle(sketch, (x, y, z), radius)
        return self.extrude(sketch.profiles.item(0), height, **more)

    def sheet(self, curve, height):
        """An upright surface over one sketch curve."""
        return self.extrude(self.component.createOpenProfile(curve, False), height, solid=False).bodies.item(0)

    @staticmethod
    def facing(body, way):
        """The flat face whose outside looks most along `way`."""
        found = [(sum(a * b for a, b in zip(out_of(face), way)), i) for i, face in enumerate(body.faces)
                 if kind(face.geometry) == "Plane"]
        most, index = max(found, default=(0, 0))
        if most < 0.9:
            raise NotMade(f"no flat face looks along {way}")
        return body.faces.item(index)

    @staticmethod
    def facing_at(body, way, point):
        """The flat face that looks along `way` and has the point on it."""
        place = adsk.core.Point3D.create(*point)
        for face in body.faces:
            if kind(face.geometry) != "Plane" or sum(a * b for a, b in zip(out_of(face), way)) < 0.9:
                continue
            ok, at = face.evaluator.getParameterAtPoint(place)
            if not ok or not face.evaluator.isParameterOnFace(at):
                continue
            ok, back = face.evaluator.getPointAtParameter(at)
            if ok and back.distanceTo(place) <= 1e-5:
                return face
        raise NotMade(f"no flat face at {point} looks along {way}")

    @staticmethod
    def rounded(body):
        """The round faces of a body."""
        return [face for face in body.faces if kind(face.geometry) == "Cylinder"]

    @staticmethod
    def edge(body, point):
        """The edge that a point is on."""
        place = adsk.core.Point3D.create(*point)
        for edge in body.edges:
            ok, at = edge.evaluator.getParameterAtPoint(place)
            if not ok:
                continue
            ok, low, high = edge.evaluator.getParameterExtents()
            if not ok or not min(low, high) - 1e-9 <= at <= max(low, high) + 1e-9:
                continue
            ok, back = edge.evaluator.getPointAtParameter(at)
            if ok and back.distanceTo(place) <= 1e-5:
                return edge
        raise NotMade(f"no edge is at {point}")

    def path(self, curves):
        """The curves as a path of exactly these pieces."""
        said = []
        for label, make in (
                ("Path.create", lambda: adsk.fusion.Path.create(
                    group(*curves), adsk.fusion.ChainedCurveOptions.noChainedCurves)),
                ("Features.createPath", lambda: self.features.createPath(curves[0], len(curves) > 1))):
            try:
                made = make()
                if made is not None:
                    return made
                said.append(f"{label}: gave nothing")
            except Exception as exc:
                said.append(f"{label}: {type(exc).__name__}: {' '.join(str(exc).split())}")
        raise NotMade("no path: " + "; ".join(said))


class Part(Pen):
    """The new design of one case, and what is written down about it."""

    def __init__(self, document, said):
        self.said = said
        said.update(read={}, checks=[])
        self.design = adsk.fusion.Design.cast(document.products.itemByProductType("DesignProductType"))
        root = self.design.rootComponent
        if root.bRepBodies.count or root.occurrences.count or self.design.timeline.count:
            raise RuntimeError("the new design isn't empty")
        self.design.designType = adsk.fusion.DesignTypes.ParametricDesignType
        super().__init__(root)

    def let_go(self):
        """Forget every object of the design, before it is closed."""
        for name in list(vars(self)):
            setattr(self, name, None)

    def tell(self, name, what):
        self.said["read"][name] = plain(what)

    def snap(self, name, faces=True):
        """Write down every body of the design as it is now, and return the rows."""
        rows = [{"component": component.name, **body_row(body, faces)}
                for component in self.design.allComponents for body in component.bRepBodies]
        self.said["read"][name] = rows
        return rows

    def check(self, asked, got, right, wrong=None, near=NEAR):
        """Compare a value with the answers that the code is right with, and with others that are known."""
        got = plain(got)
        fits = [name for name, want in right.items() if agree(got, plain(want), near)]
        others = [name for name, want in (wrong or {}).items() if agree(got, plain(want), near)]
        self.said["checks"].append({"asked": asked, "got": got, "means": fits or others or ["none of the known answers"],
                                    "right_answers": plain(right), "holds": bool(fits)})
        return bool(fits)

    def first_of(self, what, ways):
        """The step that the first working way makes. The names in these ways are guesses, so every refusal is
        kept."""
        said = []
        for label, make in ways:
            try:
                made = make()
            except Exception as exc:
                said.append(f"{label}: {type(exc).__name__}: {' '.join(str(exc).split())}")
                continue
            if made is not None and made is not False:
                self.said["read"].setdefault("made_with", []).append(f"{what}: {label}")
                return made
            said.append(f"{label}: gave nothing")
        raise NotMade(f"{what}: no way worked. " + " | ".join(said))


# ---- the cases of offset-surface

def offset_case(part, body, picks, distance, chain, area):
    """Faces of a solid copied as a surface body. Where the step keeps its picks is read just after it and
    just before it, because the exporter's code only guesses the name."""
    steps = part.features.offsetFeatures
    new = adsk.fusion.FeatureOperations.NewBodyFeatureOperation
    feature = part.add(steps, steps.createInput(group(*picks), value(distance), new, chain))
    part.tell("kind", kind(feature))
    part.tell("members", members(feature))
    part.tell("step", stated(feature, "distance", "operation", "isChainSelection"))
    names = ("entities", "inputEntities", "inputFaces", "faces")
    part.tell("picks just after", {name: told(lambda: [kind(one) for one in getattr(feature, name)]) for name in names})
    part.snap("after")
    part.tell("bodies", [(one.name, one.isSolid) for one in feature.bodies])
    made = [one for one in feature.bodies if one.name != body.name]  # the body of the picks is listed too
    part.check("the area of its surface, cm2", sum(one.area for one in made), {"the faces moved straight off": area})
    part.check("it leaves one surface body", [one.isSolid for one in made], {"yes": [False]})
    feature.timelineObject.rollTo(True)
    part.tell("picks just before", {name: told(lambda: [kind(one) for one in getattr(feature, name)])
                                    for name in names})
    part.design.timeline.moveToEnd()


def offset_flat(part, distance):
    body = part.block(0, 0, 4, 3, 1).bodies.item(0)
    offset_case(part, body, [part.facing(body, (0, 0, 1))], distance, False, 12)


def offset_round(part):
    body = part.rod(0, 0, 1, 2).bodies.item(0)
    offset_case(part, body, part.rounded(body), 0.5, False, 2 * math.pi * 1.5 * 2)


def offset_chain(part):
    """A block with one round of radius 1 along its top edge: the top is picked, the round and the wall below it
    are tangent."""
    body = part.block(0, 0, 4, 3, 2).bodies.item(0)
    rounds = part.features.filletFeatures
    made = rounds.createInput()
    made.addConstantRadiusEdgeSet(group(part.edge(body, (4, 1.5, 2))), value(1), False)
    part.add(rounds, made)
    # Along y: the top is 3 cm wide, the round is a quarter turn, and the wall below it is 1 cm high.
    offset_case(part, body, [part.facing(body, (0, 0, 1))], 0.5, True, 3 * (3 + math.pi / 2 * 1.5 + 1))


def offset_copy(part):
    body = part.block(0, 0, 4, 3, 1).bodies.item(0)
    offset_case(part, body, [part.facing(body, (0, 0, 1))], 0, False, 12)


# ---- paths in the xy plane as numbers, the way the branch path-patterns works them out

def straight(a, b):
    return {"a": a, "b": b, "length": math.dist(a, b)}


def bent(center, radius, first, sweep):
    """An arc from the angle `first`, by `sweep`, counterclockwise when it is positive."""
    def on(angle):
        return (center[0] + radius * math.cos(angle), center[1] + radius * math.sin(angle))
    return {"a": on(first), "b": on(first + sweep), "length": radius * abs(sweep), "center": center, "radius": radius,
            "first": first, "sweep": sweep}


def back_to_front(piece):
    if "center" in piece:
        return bent(piece["center"], piece["radius"], piece["first"] + piece["sweep"], -piece["sweep"])
    return straight(piece["b"], piece["a"])


def chained(pieces):
    """The pieces in their order, each turned to start where the one before it ends, or None."""
    pieces = list(pieces)
    if len(pieces) > 1:
        touches = [min(math.dist(pieces[0][end], pieces[1][other]) for other in "ab") <= 1e-5 for end in "ab"]
        if touches == [True, False]:
            pieces[0] = back_to_front(pieces[0])
    for i in range(1, len(pieces)):
        last = pieces[i - 1]["b"]
        if math.dist(pieces[i]["b"], last) < math.dist(pieces[i]["a"], last):
            pieces[i] = back_to_front(pieces[i])
        if math.dist(pieces[i]["a"], last) > 1e-5:
            return None
    return pieces


def travel(route, s):
    """The place at the length `s` along a route, and the angle of its tangent."""
    for piece in route:
        if s <= piece["length"] + 1e-9 or piece is route[-1]:
            break
        s -= piece["length"]
    if "center" in piece:
        side = 1 if piece["sweep"] > 0 else -1
        angle = piece["first"] + side * s / piece["radius"]
        center, radius = piece["center"], piece["radius"]
        return (center[0] + radius * math.cos(angle), center[1] + radius * math.sin(angle)), angle + side * QUARTER
    (ax, ay), (bx, by) = piece["a"], piece["b"]
    share = s / piece["length"]
    return (ax + share * (bx - ax), ay + share * (by - ay)), math.atan2(by - ay, bx - ax)


def route_of(path):
    """The route of a Fusion path in the xy plane, piece by piece in Fusion's order, or None when it doesn't join."""
    pieces = []
    for piece in each(path):
        shape = curve_of(piece.entity)
        ok, start, end = shape.evaluator.getEndPoints()
        start, end = (start.x, start.y), (end.x, end.y)
        if kind(shape) == "Line3D":
            pieces.append(straight(start, end))
            continue
        center, side = (shape.center.x, shape.center.y), 1 if shape.normal.z > 0 else -1
        first, last = (math.atan2(p[1] - center[1], p[0] - center[0]) for p in (start, end))
        sweep = 2 * math.pi if kind(shape) == "Circle3D" else (side * (last - first)) % (2 * math.pi)
        pieces.append(bent(center, shape.radius, first, side * sweep))
    return chained(pieces)


def ways(route, share, distance, spacing, count, symmetric):
    """(what it means, the start, the stations of all instances) for every way the exporter tries."""
    length = sum(piece["length"] for piece in route)
    closed = math.dist(route[0]["a"], route[-1]["b"]) <= 1e-5
    more, fewer = count // 2, (count - 1) // 2
    if spacing:
        steps = {"the distance is one step": distance}
    else:
        steps = {"the extent covers all instances": distance / (count - 1)}
        if symmetric:
            steps["the extent covers each side"] = distance / more
        if closed and abs(distance - length) <= 1e-5:
            steps["the extent leaves a place for the original"] = distance / count
    sides = [(more, fewer), (fewer, more)] if symmetric else [(count - 1, 0)]
    for end, start in (("the first end", share * length), ("the last end", (1 - share) * length)):
        for way, sign in (("along the listed pieces", 1), ("against the listed pieces", -1)):
            for what, step in steps.items():
                for ahead, behind in sides:
                    stations = [start + sign * step * i for i in [0, *range(1, ahead + 1), *range(-1, -behind - 1, -1)]]
                    if closed:
                        stations = [s % length for s in stations]
                    elif any(not -1e-5 <= s <= length + 1e-5 for s in stations):
                        continue
                    yield (f"start from {end}, {way}, {what}, {ahead} ahead and {behind} behind", start, stations)


def laid(route, start, stations, seed, turn):
    """Where the center of the seed comes to be at each station."""
    (x0, y0), way0 = travel(route, start)
    places = []
    for s in stations:
        (x, y), way = travel(route, s)
        angle = way - way0 if turn else 0.0
        a, b = seed[0] - x0, seed[1] - y0
        places.append([x + math.cos(angle) * a - math.sin(angle) * b, y + math.sin(angle) * a + math.cos(angle) * b])
    return places


def empty_places(found, expected):
    """The numbers of the expected places that nothing is at, or None when something is elsewhere."""
    left = dict(enumerate(expected))
    for center in found:
        hit = next((i for i, place in left.items() if math.dist(center[:2], place) <= NEAR), None)
        if hit is None:
            return None
        del left[hit]
    return list(left)


# ---- the cases of path-patterns

SEED = (-0.5, -4.0, 0.5, -2.0)  # the block that is repeated; its center is at (0, -3, 0.5)
CENTER = (0.0, -3.0)
BEND = math.sqrt(8)  # half way around a quarter arc of radius 4


def open_path(part):
    """A line of 6 and a quarter arc of radius 4 after it, on the xy plane."""
    sketch = part.sketch()
    line = part.lines(sketch, [(0, 0, 0), (6, 0, 0)])[0]
    return [line, part.arc(sketch, line.endSketchPoint, (6 + BEND, 4 - BEND, 0), (10, 4, 0))]


def rectangle_path(part):
    return part.lines(part.sketch(), [(0, 0, 0), (8, 0, 0), (8, 6, 0), (0, 6, 0)], closed=True)


def repeat(part, curves, count, distance, spacing=True, symmetric=False, start=0.0, turn=False):
    """The seed repeated along the curves, with what Fusion says about the step."""
    seed = part.block(*SEED, 1).bodies.item(0)
    patterns, types = part.features.pathPatternFeatures, adsk.fusion.PatternDistanceType
    made = patterns.createInput(
        group(seed), part.path(curves), value(count), value(distance),
        types.SpacingPatternDistanceType if spacing else types.ExtentPatternDistanceType)
    put(made, "isOrientationAlongPath", turn)
    if symmetric:
        put(made, "isSymmetric", True)
    if start:
        put(made, "startPoint", value(start), start)
    return part.add(patterns, made)


def tell_pattern(part, feature):
    part.tell("step", stated(feature, "startPoint", "distance", "quantity", "patternDistanceType", "isSymmetric",
                             "isFlipDirection", "isOrientationAlongPath", "suppressedElementsIds"))
    part.tell("path", [{**curve_row(piece.entity), **stated(piece, "isOpposedToEntity")} for piece in each(feature.path)])
    part.tell("elements", element_rows(feature))


def path_case(part, curves, count, distance, spacing=True, symmetric=False, start=0.0, turn=False):
    feature = repeat(part, curves(part), count, distance, spacing, symmetric, start, turn)
    tell_pattern(part, feature)
    centers = [row["center"] for row in part.snap("after")]
    route = route_of(feature.path)
    if not part.check("the pieces of the path meet in the order that Fusion lists them", route is not None, {"yes": True}):
        return
    fits = [text for text, at, stations in ways(route, start, distance, spacing, count, symmetric)
            if empty_places(centers, laid(route, at, stations, CENTER, turn)) == []]
    part.tell("fits", fits)
    part.check("the copies stand where the exporter looks for them", bool(fits), {"yes": True})


def circle_case(part, start=0.1):
    """The circle is tried from four angles, and from the first point that Fusion's own curve gives."""
    # With these starts, no two of these angles give the same places.
    routes = {f", the circle starts at {90 * n} degrees": [bent((0, 0), 5, n * QUARTER, 2 * math.pi)] for n in range(4)}
    feature = repeat(part, [part.circle(part.sketch(), (0, 0, 0), 5)], 3, 3, start=start)
    tell_pattern(part, feature)
    own = route_of(feature.path)
    if own:
        routes[", the circle starts at its curve's own first point"] = own
    centers, found = [row["center"] for row in part.snap("after")], []
    for where, route in routes.items():
        found += [(where, text) for text, at, stations in ways(route, start, 3, True, 3, False)
                  if empty_places(centers, laid(route, at, stations, CENTER, False)) == []]
    part.tell("fits", [text + where for where, text in found])
    known = [", the circle starts at 0 degrees", ", the circle starts at its curve's own first point"]
    part.check("the copies fit a circle that starts on the x axis, or at its curve's own first point",
               any(where in known for where, _text in found), {"yes": True})


def editing(part, feature, action):
    """Restore the finished timeline even when editing or reading raises."""
    try:
        if feature.timelineObject.rollTo(True) is False:
            raise NotMade("the timeline could not roll before the feature")
        return action()
    finally:
        part.design.timeline.moveToEnd()


def suppress(part, feature, number):
    """Suppress one element of a pattern, by its number in Fusion's list."""
    def by_element():
        put(each(feature.patternElements)[number], "isSuppressed", True)
        return bool(each(feature.patternElements)[number].isSuppressed)

    def by_id():
        identity = each(feature.patternElements)[number].id
        def change():
            put(feature, "suppressedElementsIds", [identity])
            return len(each(feature.suppressedElementsIds)) == 1
        return editing(part, feature, change)

    part.first_of("suppress an element", [("PatternElement.isSuppressed", by_element),
                                          ("suppressedElementsIds", by_id)])


def path_suppressed(part):
    feature = repeat(part, open_path(part), 5, 2)
    part.tell("elements_before", element_rows(feature))
    suppress(part, feature, 2)
    tell_pattern(part, feature)
    centers = [row["center"] for row in part.snap("after")]
    part.check("the quantity counts the suppressed copy", feature.quantity.value, {"yes": 5}, {"no": 4})
    part.check("one id is listed", len(each(feature.suppressedElementsIds)), {"yes": 1})
    route, fits = route_of(feature.path), {}
    for text, at, stations in ways(route, 0.0, 2, True, 5, False) if route else ():
        left = empty_places(centers, laid(route, at, stations, CENTER, False))
        if left is not None and len(left) == 1:
            fits[text] = left[0]
    part.tell("fits_with_empty_place", fits)
    part.check("the other copies stay, and one place is empty", bool(fits), {"yes": True})
    part.check("the empty place has the number of the element", next(iter(fits.values()), None),
               {"the list starts with the original": 2, "the list starts with the first copy": 3})


def mirror(part, seeds, x, combine=False):
    mirrors = part.features.mirrorFeatures
    made = mirrors.createInput(group(*seeds), part.plane("yz", x))
    if combine:
        put(made, "isCombine", True)
    feature = part.add(mirrors, made)
    inputs = editing(part, feature, lambda: [kind(entity) for entity in each(feature.inputEntities)])
    part.tell("step", {**stated(feature, "isCombine"), "inputs": inputs})


HOLE = math.pi / 4  # the volume of a hole of radius 0.5 through a height of 1


def mirror_faces(part):
    body = part.block(0, 0, 10, 6, 1).bodies.item(0)
    part.rod(2, 3, 0.5, 1, how="cut", body=body)
    part.snap("before")
    mirror(part, part.rounded(body), 5)
    after = part.snap("after")
    part.check("bodies", len(after), {"one": 1})
    part.check("volume", after[0]["volume"], {"one more hole": 60 - 2 * HOLE}, {"nothing is cut": 60 - HOLE})
    part.check("centers of the round faces", sorted(face["center"] for face in after[0]["faces"] if face["kind"] == "Cylinder"),
               {"each hole has one": [[2, 3, 0.5], [8, 3, 0.5]]})


def mirror_body_feature(part):
    body = part.block(-4, 0, 6, 4, 1).bodies.item(0)
    hole = part.rod(3, 2, 0.5, 1, how="cut", body=body)
    part.snap("before")
    mirror(part, [body], 0)
    mirror(part, [hole], 0)
    after = part.snap("after")
    part.check("bodies", len(after), {"the original and a copy": 2})
    part.check("volumes, smaller one first", sorted(row["volume"] for row in after), {
        "body first: the original has 2 holes, the copy has 1": [40 - 2 * HOLE, 40 - HOLE],
        "feature first: both have 2 holes": [40 - 2 * HOLE] * 2},
               {"the feature isn't mirrored": [40 - HOLE] * 2})


def mirror_body_combined(part):
    body = part.block(0, 0, 4, 4, 1).bodies.item(0)
    hole = part.rod(2, 2, 0.5, 1, how="cut", body=body)
    part.snap("before")
    mirror(part, [body], 0, combine=True)
    mirror(part, [hole], 0)
    after = part.snap("after")
    part.check("bodies", len(after), {"joined": 1}, {"not joined": 2})
    part.check("volume of all bodies", sum(row["volume"] for row in after), {"twice the original": 2 * (16 - HOLE)})


# ---- the cases of copy-thicken

def grid_suppressed(part):
    seed = part.block(0, 0, 1, 1, 1).bodies.item(0)
    patterns = part.features.rectangularPatternFeatures
    made = patterns.createInput(group(seed), part.component.xConstructionAxis, value(3), value(3),
                                adsk.fusion.PatternDistanceType.SpacingPatternDistanceType)
    if not made.setDirectionTwo(part.component.yConstructionAxis, value(4), value(4)):
        raise NotMade("the second direction was refused")
    feature = part.add(patterns, made)
    part.tell("elements_before", element_rows(feature))
    suppress(part, feature, 5)
    part.tell("step", stated(feature, "quantityOne", "quantityTwo", "suppressedElementsIds"))
    rows = element_rows(feature)
    part.tell("elements", rows)
    part.check("elements with the suppressed one", len(rows), {"with the original": 12, "without the original": 11})
    grid = [(i, j) for i in range(3) for j in range(4)]
    empty = empty_places([row["center"] for row in part.snap("after")], [[0.5 + 3 * i, 0.5 + 4 * j] for i, j in grid])
    part.check("empty places", None if empty is None else len(empty), {"one": 1})
    if empty and len(empty) == 1:
        # The code works the place out from the faces, so either order is right.
        part.check("place of element 5, as steps along direction one and two", grid[empty[0]],
                   {f"{'direction two' if two else 'direction one'} runs first, {'with' if seed else 'without'} the original":
                    divmod(n, 4) if two else divmod(n, 3)[::-1]
                    for two in (True, False) for seed, n in ((True, 5), (False, 6))})


def thicken(part, face, first, symmetric=False, chain=False):
    """Thicken a face into a new body, and return the row of that body."""
    before = [row["name"] for row in part.snap("before")]
    steps = part.features.thickenFeatures
    made = steps.createInput(group(face), value(first), symmetric, operation("new"), chain)
    feature = part.add(steps, made)
    part.tell("step", {**stated(feature, "thickness", "thicknessTwo", "isSymmetric", "isChainSelection", "thickenType"),
                       "input_faces": told(lambda: [face_row(one) for one in each(feature.inputFaces)])})
    new = [row for row in part.snap("after") if row["name"] not in before]
    part.check("new bodies", len(new), {"one": 1})
    if not new:
        raise ValueError("the step made no body")
    return new[0]


def heights(row):
    return [row["box"][0][2], row["box"][1][2]]


def thicken_symmetric(part):
    line = part.lines(part.sketch("xz"), [(0, 0, 1), (4, 0, 1)])[0]
    body = part.sheet(line, 4)
    row = thicken(part, part.facing(body, (0, 0, 1)), 0.3, symmetric=True)
    # createInput(0.3) made a step that states 0.6, and the body went 0.6 to each side.
    part.check("height of the new body", heights(row),
               {"0.3 is the whole": [0.85, 1.15], "0.3 is each side": [0.7, 1.3], "twice 0.3 is each side": [0.4, 1.6]})


def fillet(part, body, point, radius):
    """Round one edge, without the edges that run on from it."""
    fillets = part.features.filletFeatures
    made = fillets.createInput()
    made.addConstantRadiusEdgeSet(group(part.edge(body, point)), value(radius), False)
    return part.add(fillets, made)


def thicken_chain(part):
    sketch = part.sketch()
    line = part.lines(sketch, [(0, 0, 0), (3, 0, 0)])[0]
    arc = part.arc(sketch, line.endSketchPoint, (3 + math.sqrt(0.5), 1 - math.sqrt(0.5), 0), (4, 1, 0))
    profile = part.component.createOpenProfile(group(line, arc), False)
    body = part.extrude(profile, 4, solid=False).bodies.item(0)
    part.tell("surface", told(lambda: [face_row(face) for face in each(body.faces)]))
    row = thicken(part, body.faces.item(0), 0.2, chain=True)
    part.tell("chain_result", row)
    part.check("volume with tangent arc", row["volume"],
               {"outward": 2.4 + 0.44 * math.pi, "inward": 2.4 + 0.36 * math.pi},
               {"only the line": 2.4})
    part.check("more than one source face", told(lambda: body.faces.count > 1), {"yes": True})


def new_component(owner, x):
    """A new part inside a component, moved along x."""
    matrix = adsk.core.Matrix3D.create()
    matrix.translation = adsk.core.Vector3D.create(x, 0, 0)
    return owner.occurrences.addNewComponent(matrix)


def cut_paste(part):
    one, other = (new_component(part.component, 0) for _ in range(2))
    body = Pen(one.component).block(1, 2, 2, 4, 3).bodies.item(0)
    names = [one.component.name, other.component.name]
    part.snap("before")
    feature = other.component.features.cutPasteBodies.add(body)
    if feature is None:
        raise NotMade("CutPasteBodies.add gave nothing")
    part.tell("step", {"kind": kind(feature), **stated(feature, "name", "sourceBody"),
                       "parent": told(lambda: feature.parentComponent.name)})
    after = part.snap("after")
    part.check("bodies in the first and in the second component", [[r["component"] for r in after].count(n) for n in names],
               {"it is gone from the first": [0, 1]}, {"it is in both": [1, 1]})
    part.check("centers", [row["center"] for row in after], {"the body stays in its place": [[1.5, 3, 1.5]]})


# ---- the cases of surface-steps

def extend(part, sheet, points, how, distance=1.0, aligned=True):
    steps = part.features.extendFeatures
    made = steps.createInput(group(*(part.edge(sheet, point) for point in points)), value(distance), how, False)
    # adsk.fusion.SurfaceExtendAlignment: 0 leaves the edges free, 1 aligns them with the edges beside them.
    put(made, "extendAlignment", int(aligned))
    part.snap("before")
    feature = part.add(steps, made)
    part.tell("step", stated(feature, "extendType", "extendAlignment", "distance", "isChainingEnabled"))
    return part.snap("after")[0]


def flat_sheet(part, length=4):
    """An upright flat surface over y = 0, 3 high."""
    return part.sheet(part.lines(part.sketch(), [(0, 0, 0), (length, 0, 0)])[0], 3)


def extend_tangent(part, round_one):
    kinds, grown = adsk.fusion.SurfaceExtendTypes, 4 / 3  # one more on a height of 3
    if round_one:
        sheet, area, point = part.rod(0, 0, 2, 3, solid=False).bodies.item(0), 12 * math.pi, (math.sqrt(2), math.sqrt(2), 3)
    else:
        sheet, area, point = flat_sheet(part), 12.0, (2, 0, 3)
    row = extend(part, sheet, [point], kinds.TangentSurfaceExtendType)
    part.check("area", row["area"], {"one strip more": area * grown}, {"nothing changed": area}, near=1e-3)
    part.check("faces", len(row["faces"]), {"the strip is part of the face": 1, "the strip is a face of its own": 2})


def extend_corner(part):
    row = extend(part, flat_sheet(part), [(2, 0, 3), (4, 0, 1.5)], adsk.fusion.SurfaceExtendTypes.NaturalSurfaceExtendType)
    part.check("area", row["area"], {"the corner is filled": 20}, {"the corner is open": 19})
    part.check("faces", len(row["faces"]), {"one": 1})


def pick_cell(part, collection, made, middle, **settings):
    """Select the one cell whose box has its middle at a place, and make the step. An input that lists cells has to be
    canceled when it isn't used, so everything that can fail after it is made is in here."""
    try:
        rows = []
        for name, setting in settings.items():
            put(made, name, setting)
        for cell in each(made.bRepCells):
            box = box_of(cell.cellBody)
            here = math.dist([(low + high) / 2 for low, high in zip(*box)], middle) <= 1e-3
            before = cell.isSelected
            cell.isSelected = here
            rows.append({"box": box, "volume": told(lambda: cell.cellBody.volume), "area": told(lambda: cell.cellBody.area),
                         "selected_at_first": before, "selected": here})
        part.tell("cells", rows)
        if [row["selected"] for row in rows].count(True) != 1:
            raise NotMade("not exactly one cell is where the case needs one")
        return part.add(collection, made)
    except Exception:
        try:
            made.cancel()
        except Exception as exc:
            part.tell("cancel", f"{type(exc).__name__}: {exc}")
        raise


def fill(part, tools, how, middle):
    steps = part.features.boundaryFillFeatures
    part.snap("before")
    feature = pick_cell(part, steps, steps.createInput(group(*tools), operation(how)), middle, isRemoveTools=False)
    part.tell("step", {**stated(feature, "operation", "isRemoveTools"),
                       "tools": told(lambda: [kind(tool) for tool in each(feature.tools)]),
                       "bodies": told(lambda: [body.name for body in each(feature.bodies)])})
    return [row["volume"] for row in part.snap("after")]


def fill_join(part):
    body = part.prism([(0, 0), (3, 0), (3, 2), (1, 2), (1, 4), (3, 4), (3, 6), (0, 6)], 4).bodies.item(0)
    volumes = fill(part, [body, part.plane("yz", 3), part.plane("xy"), part.plane("xy", 4)], "join", (2, 3, 2))
    part.check("volumes", sorted(volumes), {"the block has the pocket's cell now": [72]},
               {"the cell is a body of its own": [16, 56], "nothing changed": [56]})


def fill_cut(part):
    body = part.block(0, 0, 6, 4, 2).bodies.item(0)
    volumes = fill(part, [body, part.plane("yz", 4)], "cut", (5, 2, 1))
    part.check("volumes", sorted(volumes), {"the block has lost the cell": [32]}, {"nothing changed": [48], "only the cell is left": [16]})


def trim_surface_body(part):
    sheet = flat_sheet(part)
    tool = part.sheet(part.arc(part.sketch(), (1, -1, 0), (2, 0, 0), (1, 1, 0)), 3)
    name, steps = sheet.name, part.features.trimFeatures
    part.snap("before")
    feature = pick_cell(part, steps, steps.createInput(tool), (3, 0, 1.5))
    part.tell("step", {"tool": told(lambda: kind(feature.trimTool)),
                       "cells": told(lambda: [cell.isSelected for cell in each(feature.bRepCells)])})
    left = [row for row in part.snap("after") if row["name"] == name]
    part.check("area that is left of the trimmed body", [row["area"] for row in left], {"half": [6]}, {"all": [12]})
    if left:
        part.check("x of what is left", [left[0]["box"][0][0], left[0]["box"][1][0]],
                   {"the selected piece is gone": [0, 2]}, {"the selected piece stays": [2, 4]})


def split_face(part, points, extended):
    body = part.block(0, 0, 6, 6, 1).bodies.item(0)
    curves = part.lines(part.sketch(), points)
    steps = part.features.splitFaceFeatures
    part.snap("before")
    feature = part.add(steps, steps.createInput(group(part.facing(body, (0, 0, 1))), group(*curves), extended))
    part.tell("step", {**stated(feature, "isSplittingToolExtended"),
                       "tool": told(lambda: [kind(tool) for tool in each(feature.splittingTool)]),
                       "faces_to_split": told(lambda: len(each(feature.facesToSplit)))})
    top = [face["area"] for face in part.snap("after")[0]["faces"] if agree(face["normal"], [0, 0, 1], 1e-6)]
    part.check("areas on top", sorted(top), {"split along both lines": [12, 24]}, {"not split": [36]})


# ---- the cases of draft-kinds

def lean(face):
    """The angle in degrees from the z axis to a face at a point on it, positive when its outside looks up."""
    return math.degrees(math.asin(max(-1.0, min(1.0, out_of(face)[2]))))


def draft(part, faces, plane, angles, chain=False):
    """Draft the faces, and return the finished ones as (kind, lean in degrees, height of the center)."""
    steps = part.features.draftFeatures
    made = steps.createInput(faces, plane, chain)
    turns = [value(math.radians(angle)) for angle in angles]
    done = made.setSingleAngle(False, turns[0]) if len(turns) == 1 else made.setTwoAngles(*turns)
    if done is False:
        raise NotMade("the angles were refused")
    part.snap("before")
    feature = part.add(steps, made)
    part.tell("step", {**stated(feature, "draftType", "isTangentChain", "isDirectionFlipped", "draftDefinition"),
                       "definition": told(lambda: stated(feature.draftDefinition, "angle", "angleOne", "angleTwo", "isSymmetric")),
                       "input_faces": told(lambda: len(each(feature.inputFaces)))})
    found = [(kind(face.geometry), lean(face), face.centroid.z) for face in feature.faces]
    part.tell("finished_faces", found)
    part.snap("after")
    return found


def sizes(found):
    return sorted(abs(angle) for _kind, angle, _height in found)


def draft_chain(part):
    body = part.block(0, 0, 6, 4, 2).bodies.item(0)
    fillet(part, body, (6, 4, 1), 1)
    found = draft(part, [part.facing(body, (1, 0, 0))], part.plane("xy"), [5], chain=True)
    part.check("lean of the finished faces in degrees", sizes(found), {"the round and the side came along": [5, 5, 5]},
               {"only the picked face": [5]})
    part.check("kinds", sorted(row[0] for row in found), {"the round is a cone": ["Cone", "Plane", "Plane"]})


def draft_leaning(part):
    body = part.block(0, 0, 6, 4, 2, taper=3).bodies.item(0)
    face = part.facing(body, (1, 0, 0))
    part.tell("lean_before", lean(face))
    found = draft(part, [face], part.plane("xy"), [5])
    part.check("lean of the finished face in degrees", sizes(found), {"the angle is the lean in the end": [5]},
               {"the angle is added": [8], "the angle is taken off": [2]})


def draft_two_sides(part):
    body = part.block(0, 0, 6, 4, 2).bodies.item(0)
    found = draft(part, [part.facing(body, (1, 0, 0))], part.plane("xy", 1), [4, 6])
    part.check("lean of the finished faces in degrees", sizes(found), {"one face for each angle": [4, 6]})


def draft_pin(part):
    pin = part.rod(0, 0, 1, 2)
    body = pin.bodies.item(0)
    found = draft(part, [part.rounded(body)[0]], part.plane("xy"), [5])
    part.check("kinds", [row[0] for row in found], {"a cone": ["Cone"]})
    part.check("lean in degrees", sizes(found), {"the angle": [5]})
    change = 2 * math.tan(math.radians(5))
    part.check("area of the top", part.facing(body, (0, 0, 1)).area,
               {"narrower at the top": math.pi * (1 - change) ** 2, "wider at the top": math.pi * (1 + change) ** 2})


# ---- the cases of sweep-kinds

def upright(part, points):
    """Lines on the xz plane, for a path or a rail."""
    return part.lines(part.sketch("xz"), [(x, 0, z) for x, z in points])


def sweep(part, profile, path, **settings):
    """Sweep a profile to a new body, with settings by the name of the input's property."""
    steps = part.features.sweepFeatures
    made = steps.createInput(profile, path, operation("new"))
    for name, setting in settings.items():
        put(made, name, setting)
    feature = part.add(steps, made)
    part.tell("step", {**stated(feature, "distanceOne", "distanceTwo", "taperAngle", "twistAngle", "orientation", "extent",
                                "profileScaling", "isDirectionFlipped"),
                       "guide_rail": told(lambda: [curve_row(piece.entity) for piece in each(feature.guideRail)]),
                       "start_faces": told(lambda: [face_row(face) for face in each(feature.startFaces)]),
                       "end_faces": told(lambda: [face_row(face) for face in each(feature.endFaces)])})
    return part.snap("after")[0]


def level(row, z):
    """The one flat face of a body at a height."""
    found = [face for face in row["faces"] if face["kind"] == "Plane" and abs(face["center"][2] - z) <= NEAR]
    if len(found) != 1:
        raise ValueError(f"{len(found)} flat faces are at the height {z:g}")
    return found[0]


def round_profile(part):
    sketch = part.sketch()
    part.circle(sketch, (0, 0, 0), 0.5)
    return sketch.profiles.item(0)


def flat_profile(part, x, y):
    sketch = part.sketch()
    part.lines(sketch, [(-x, -y, 0), (x, -y, 0), (x, y, 0), (-x, y, 0)], closed=True)
    return sketch.profiles.item(0)


def sweep_partial(part):
    sketch = part.sketch("xz")
    line = part.lines(sketch, [(0, 0, 0), (0, 0, 4)])[0]
    arc = part.arc(sketch, line.endSketchPoint, (4 - BEND, 0, 4 + BEND), (4, 0, 8))
    row = sweep(part, round_profile(part), part.path([line, arc]), distanceOne=value(0.5))
    length = 4 + 2 * math.pi
    # A sweep square to its path has the area of the profile times the way of the profile's center.
    part.check("volume", row["volume"], {"half of the true length": math.pi / 4 * length / 2},
               {"the whole path": math.pi / 4 * length, "the first of two pieces": math.pi})
    angle = (length / 2 - 4) / 4
    end = [4 - 4 * math.cos(angle), 0, 4 + 4 * math.sin(angle)]
    part.check("an end face at half of the true length",
               any(agree(face["center"], end, 1e-3) for face in row["faces"] if face["kind"] == "Plane"), {"yes": True})


def sweep_partial_both(part):
    path = part.path(upright(part, [(0, -4), (0, 6)]))
    row = sweep(part, round_profile(part), path, distanceOne=value(0.5), distanceTwo=value(0.25))
    part.check("both ends along z", heights(row), {
        "shares of each side, one is ahead": [-1, 3], "shares of each side, one is behind": [-2, 1.5],
        "shares of the whole path, one is ahead": [-2.5, 5]},
               {"only one side": [0, 3], "only one side, of the whole path": [0, 5]})


def sweep_taper(part):
    row = sweep(part, flat_profile(part, 1, 1), part.path(upright(part, [(0, 0), (0, 5)])), taperAngle=value(math.radians(5)))
    change = 5 * math.tan(math.radians(5))
    part.check("area of the end", level(row, 5)["area"], {"it widens": 4 * (1 + change) ** 2, "it narrows": 4 * (1 - change) ** 2},
               {"no taper": 4})


def corners(row, z):
    return sorted([round(x, 6), round(y, 6)] for x, y, _z in level(row, z)["corners"])


def turned(angle):
    """The corners of the 2 x 1 rectangle after a right-handed turn about z, in degrees."""
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return sorted([round(c * x - s * y, 6), round(s * x + c * y, 6)] for x in (-1, 1) for y in (-0.5, 0.5))


def sweep_twist(part, share):
    settings = {"twistAngle": value(math.radians(30))}
    if share < 1:
        settings["distanceOne"] = value(share)
    row = sweep(part, flat_profile(part, 1, 0.5), part.path(upright(part, [(0, 0), (0, 5)])), **settings)
    right = {"right-handed, 30 degrees": turned(30), "left-handed, 30 degrees": turned(-30)}
    if share < 1:
        right.update({"right-handed, 30 degrees over the whole path": turned(15),
                      "left-handed, 30 degrees over the whole path": turned(-15)})
    part.check("corners of the end", corners(row, 5 * share), right, {"no twist": turned(0)})


def sweep_rail(part, scaling, area=None, **settings):
    path, rail = (part.path(upright(part, points)) for points in ([(0, 0), (0, 5)], [(1, 0), (2, 5)]))
    options = adsk.fusion.SweepProfileScalingOptions
    settings = {name: value(size) for name, size in settings.items()}
    row = sweep(part, flat_profile(part, 1, 1), path, guideRail=rail, profileScaling=getattr(options, scaling), **settings)
    if area is not None:
        known = {"scaled both ways": 16, "stretched toward the rail": 8, "not sized": 4}
        part.check("area of the end", level(row, 5)["area"], {name: size for name, size in known.items() if size == area},
                   {name: size for name, size in known.items() if size != area})


# ---- the cases of emboss-rib

def rib(part, symmetric):
    body = part.prism([(0, 0), (6, 0), (6, 1), (1, 1), (1, 5), (0, 5)], 4).bodies.item(0)
    line = part.lines(part.sketch("xy", 2), [(1, 4, 2), (5, 1, 2)])[0]
    feature = make_wall(part, "ribFeatures", line, symmetric, body)
    boxes = [box_of(face) for face in feature.faces]
    part.check("volume gained", mass_of(body).volume - 40, {"0.5 is the whole thickness": 3}, {"0.5 is each side": 6})
    wall = [min(box[0][2] for box in boxes), max(box[1][2] for box in boxes)]
    part.check("height of the wall", wall, {"even on both sides": [1.75, 2.25]} if symmetric else
               {"on the side of the sketch's normal": [2, 2.5], "on the other side": [1.5, 2]},
               {"even on both sides": [1.75, 2.25]} if not symmetric else {})


def web(part):
    """A wall that stands on its sketch, across a pocket of 4 x 2 with its floor at z = 1."""
    body = part.block(0, 0, 6, 4, 3).bodies.item(0)
    part.block(1, 1, 5, 3, 2, z=1, how="cut", body=body)
    line = part.lines(part.sketch("xy", 2.5), [(1, 2, 2.5), (5, 2, 2.5)])[0]
    before = mass_of(body).volume
    feature = make_wall(part, "webFeatures", line, True, body)
    boxes = [box_of(face) for face in feature.faces]
    part.check("volume gained", mass_of(body).volume - before, {"down to the floor": 3}, {"0.5 is each side": 6, "up to the top": 1})
    part.check("the wall from side to side", [min(box[0][1] for box in boxes), max(box[1][1] for box in boxes)],
               {"even on both sides": [1.75, 2.25]}, {"0.5 is each side": [1.5, 2.5]})


def make_wall(part, name, line, symmetric, body):
    """A rib or a web of thickness 0.5 along one line."""
    part.snap("before")
    steps = getattr(part.features, name)
    part.tell("calls", told(lambda: calls(steps)))

    def finished(made):
        """The names below are guesses. One that isn't there stops this way and is named in the result."""
        part.tell("input", members(made))
        put(made, "isSymmetric", symmetric)
        return part.add(steps, made)

    feature = finished(steps.createInput([line], value(0.5), body))  # a list; a collection is refused
    part.tell("step", stated(feature, "thickness", "isSymmetric", "isFlipped", "depth", "extentType"))
    part.tell("wall_faces", [face_row(face) for face in feature.faces])
    part.snap("after")
    return feature


def emboss_cylinder(part):
    body = part.rod(0, 0, 2, 6).bodies.item(0)
    sketch = part.sketch("yz", 2)
    part.lines(sketch, [(2, -1, 2.5), (2, 1, 2.5), (2, 1, 3.5), (2, -1, 3.5)], closed=True)
    profile, wall, volume = sketch.profiles.item(0), part.rounded(body)[0], mass_of(body).volume
    part.snap("before")
    steps = part.features.embossFeatures
    part.tell("calls", told(lambda: calls(steps)))

    def finished(made):
        part.tell("input", members(made))
        return part.add(steps, made)
    feature = part.first_of("emboss", [
        ("createInput(profiles, faces, depth)", lambda: finished(steps.createInput(group(profile), group(wall), value(0.2)))),
        ("createInput([profile], [face], depth)", lambda: finished(steps.createInput([profile], [wall], value(0.2)))),
        ("createInput(profile, face, depth)", lambda: finished(steps.createInput(profile, wall, value(0.2))))])
    part.tell("step", stated(feature, "depth", "horizontalDistance", "verticalDistance", "rotationAngle", "isFlipped"))
    part.snap("after")
    raised = [face.area for face in part.rounded(body) if abs(face.geometry.radius - 2.2) <= 1e-5]
    straight_on = 2 * math.asin(0.5)  # the angle that a width of 2 covers on the wall when it is projected
    part.check("area of the raised face", raised, {"rolled onto the wall": [2.2]}, {"projected straight": [2.2 * straight_on]})
    part.check("volume gained", mass_of(body).volume - volume, {"rolled onto the wall": 0.42}, {"projected straight": 0.42 * straight_on})


# ---- the cases of threads

def try_hand(owner, stage, attempts):
    row = {"stage": stage, "members": members(owner)}
    attempts.append(row)
    try:
        put(owner, "isRightHanded", False)
    except Exception as exc:
        row["error"] = str(exc)
    row["read"] = stated(owner, "isRightHanded")


def thread(part, faces, right=True, modeled=False, length=None, offset=None):
    """An external M10x1.5 6g thread. Returns the step."""
    steps = part.features.threadFeatures
    size = ("ISO Metric profile", "M10x1.5", "6g")
    info = part.first_of("thread info", [
        ("ThreadInfo.create(tapered, internal, type, size, class, right-hand)",
         lambda: adsk.fusion.ThreadInfo.create(False, False, *size, right)),
        ("ThreadFeatures.createThreadInfo(internal, type, size, class)", lambda: steps.createThreadInfo(False, *size))])
    attempts = []
    part.tell("hand_attempts", attempts)
    if not right:
        try_hand(info, "before feature", attempts)
    made = steps.createInput(group(*faces), info)
    if not right:
        try_hand(made, "feature input", attempts)
    put(made, "isModeled", modeled)
    put(made, "isFullLength", length is None)
    if length is not None:
        put(made, "threadLength", value(length))
        put(made, "threadOffset", value(offset or 0))
    feature = part.add(steps, made)
    if not right:
        try:
            try_hand(feature.threadInfo, "after feature", attempts)
        except Exception as exc:
            attempts.append({"stage": "after feature", "error": str(exc)})
        part.tell("hand_attempts", attempts)
        hand = told(lambda: feature.threadInfo.isRightHanded)
        part.tell("hand", "left" if hand is False else "not shown")
        if hand is not False:
            raise NotMade("left thread not shown; see hand_attempts")
    part.tell("step", stated(feature, "isModeled", "isFullLength", "threadLength", "threadOffset", "threadLocation",
                             "isRightHanded"))
    part.tell("info", told(lambda: stated(feature.threadInfo, "threadType", "threadSize", "threadDesignation", "threadClass",
                                          "isInternal", "isRightHanded", "isTapered", "majorDiameter", "minorDiameter",
                                          "pitchDiameter", "threadPitch")))
    return feature


def thread_rod(part, right):
    body = part.rod(0, 0, 0.5, 4).bodies.item(0)
    part.snap("before")
    feature = thread(part, part.rounded(body), right, **({} if right else {"length": 1.5, "offset": 0.5}))
    part.snap("after")
    # The size that docs/fusion-partial-thread.md states for this thread.
    part.check("radius of the rod", [face.geometry.radius for face in part.rounded(body)], {"the middle of the limits": [0.4925]},
               {"as drawn": [0.5]}, near=1e-6)
    part.check("the hand that the thread info states", told(lambda: feature.threadInfo.isRightHanded),
               {"as asked for": right}, {"the other one": not right})


def thread_several(part):
    part.rod(0, 0, 0.5, 2)
    part.rod(0, 0, 0.3, 1, z=2, how="join")
    body = part.rod(0, 0, 0.5, 2, z=3, how="join").bodies.item(0)
    shafts = [face for face in part.rounded(body) if abs(face.geometry.radius - 0.5) <= 1e-6]
    if len(shafts) != 2:
        raise NotMade(f"{len(shafts)} round faces have the radius 0.5 instead of 2")
    feature = thread(part, shafts, modeled=True, length=1.0)
    part.tell("threaded_faces", [{"kind": kind(face.geometry), "z": [box_of(face)[0][2], box_of(face)[1][2]]}
                                 for face in feature.faces])
    part.snap("after", faces=False)


# ---- the cases of rigid-groups

def member_rows(rigid, owner):
    """The members of a group as Fusion lists them. One without an occurrence is None."""
    return [None if one is None else {"path": one.fullPathName, "is_the_owner": one.component == owner}
            for one in each(rigid.occurrences)]


def subassembly(part):
    """A component with two parts in it: (its occurrence, the occurrences of the parts inside it)."""
    above = new_component(part.component, 0)
    inner = [new_component(above.component, 5 * n) for n in range(2)]
    for one in inner:
        Pen(one.component).block(0, 0, 1, 1, 1)
    return above, inner


def rigid_group_inner(part):
    above, inner = subassembly(part)
    rigid = above.component.rigidGroups.add(group(*inner), True)
    if rigid is None:
        raise NotMade("RigidGroups.add gave nothing")
    own = member_rows(rigid, above.component)
    part.tell("group", stated(rigid, "name", "isSuppressed", "timelineObject"))
    part.tell("members_from_the_component", own)
    seen = member_rows(rigid.createForAssemblyContext(above), above.component)
    part.tell("members_through_the_placement", seen)
    part.check("named members, from the component and through the placement",
               [[row is not None for row in rows] for rows in (own, seen)], {"both parts": [[True, True]] * 2})


def rigid_group_children(part):
    above, _inner = subassembly(part)
    third = new_component(part.component, 20)
    Pen(third.component).block(0, 0, 1, 1, 1)
    for children in (False, True):
        rigid = part.component.rigidGroups.add(group(above, third), children)
        part.tell("members_with_children" if children else "members_without_children",
                  None if rigid is None else member_rows(rigid, part.component))
        if rigid is not None:
            rigid.deleteMe()


def rigid_group_owner(part):
    above, inner = subassembly(part)
    attempts = []
    part.tell("owner_attempts", attempts)
    rigid = None
    for label, owner, seeds in (
            ("local paths in nested owner", above.component, lambda: [above, inner[0]]),
            ("paths in root owner", part.component,
             lambda: [above, inner[0].createForAssemblyContext(above)])):
        try:
            rigid = owner.rigidGroups.add(group(*seeds()), False)
            attempts.append({"context": label, "made": rigid is not None})
            if rigid is not None:
                break
        except Exception as exc:
            attempts.append({"context": label, "error": str(exc)})
    part.tell("owner_attempts", attempts)
    if rigid is None:
        raise NotMade("neither owner context made a rigid group; see owner_attempts")
    rows = member_rows(rigid, above.component)
    part.tell("members", rows)
    part.check("the members", [None if row is None else row["is_the_owner"] for row in rows],
               {"the owner, then the part": [True, False], "the part, then the owner": [False, True]},
               {"the owner has no occurrence": [None, False], "the owner comes last without an occurrence": [False, None],
                "the owner isn't listed": [False]})


# ---- the cases of face-outlines

def outline(part, body, wanted):
    """Read the edges of the top face. Returns the row of the edge whose curve is one of the wanted kinds."""
    top = part.facing(body, (0, 0, 1))
    rows = []
    for edge in top.edges:
        row = {**curve_row(edge), "edge_extents": told(lambda: edge.evaluator.getParameterExtents()),
               "vertices": told(lambda: [spot(v.geometry) for v in (edge.startVertex, edge.endVertex)]),
               "point_on_edge": told(lambda: spot(edge.pointOnEdge)), "length": told(lambda: edge.length)}
        if "getData" in dir(edge.geometry):
            row["data"] = told(lambda: edge.geometry.getData())
        rows.append(row)
    part.tell("edges", rows)
    part.tell("area", top.area)
    part.tell("loops", [{"outer": loop.isOuter, "edges": loop.edges.count} for loop in top.loops])
    found = [row for row in rows if row["kind"] in wanted]
    part.check("edges that aren't straight", [row["kind"] for row in rows if row["kind"] != "Line3D"],
               {name: [name] for name in wanted})
    if not found:
        raise ValueError("the top has no edge of the kinds that the case is about")
    row = found[0]
    part.check("the point that Fusion gives on the edge is one of its ends",
               any(math.dist(row["point_on_edge"], end) <= 1e-6 for end in row["vertices"]), {"no": False})
    return row, top.area


def outline_spline(part):
    sketch = part.sketch()
    points = group(*(part.flat(sketch, (x, y, 0)) for x, y in ((0, 2), (2, 3), (4, 2), (6, 3))))
    spline = sketch.sketchCurves.sketchFittedSplines.add(points)
    draw = sketch.sketchCurves.sketchLines
    down = draw.addByTwoPoints(spline.startSketchPoint, part.flat(sketch, (0, 0, 0)))
    along = draw.addByTwoPoints(down.endSketchPoint, part.flat(sketch, (6, 0, 0)))
    draw.addByTwoPoints(along.endSketchPoint, spline.endSketchPoint)
    body = part.extrude(sketch.profiles.item(0), 1).bodies.item(0)
    part.block(5, -1, 7, 5, 1, how="cut", body=body)
    row, _area = outline(part, body, ("NurbsCurve3D",))
    low, high = sorted(row["edge_extents"][1:])
    first, last = row["knots"][0], row["knots"][-1]
    part.check("the edge's extents lie within the knots", first - 1e-9 <= low and high <= last + 1e-9, {"yes": True})
    part.tell("the_curve_is_cut_to_the_edge", abs(low - first) + abs(high - last) <= 1e-9)


def outline_ellipse(part):
    sketch = part.sketch()
    sketch.sketchCurves.sketchEllipses.add(*(part.flat(sketch, p) for p in ((0, 0, 0), (2, 0, 0), (0, 1, 0))))
    part.lines(sketch, [(-2, 0, 0), (2, 0, 0)])
    part.tell("profiles", [profile.areaProperties().area for profile in sketch.profiles])
    body = part.extrude(sketch.profiles.item(0), 1).bodies.item(0)
    _row, area = outline(part, body, ("EllipticalArc3D", "Ellipse3D", "NurbsCurve3D"))
    part.check("area", area, {"half of the ellipse": math.pi}, {"all of it": 2 * math.pi}, near=1e-3)


# ---- the cases of sheet-metal and contour-flange

POSITIONS = {"legacy": 0, "outside": 1, "inside": 2, "start-edge": 3, "tangent": 4}


def activate_rule(part):
    """Inspect only exposed rule/library members, recording every failed read or assignment."""
    places, candidates, visited = {}, [], set()

    def look(owner, path, depth=0):
        if owner is None or id(owner) in visited or depth > 4:
            return
        visited.add(id(owner))
        for name in members(owner):
            if not any(word in name.lower() for word in ("rule", "librar")):
                continue
            key = path + "." + name
            try:
                value = getattr(owner, name)
                if callable(value):
                    places[key] = "callable; not invoked"
                    continue
                places[key] = told(lambda: plain(value))
                if "rule" in name.lower() and "thickness" in members(value):
                    candidates.append((key, value))
                else:
                    try:
                        items = each(value)
                    except Exception:
                        items = []
                    for i, item in enumerate(items):
                        places[key + "[" + str(i) + "]"] = stated(item, "name")
                        if "thickness" in members(item):
                            candidates.append((key, item))
                        look(item, key + "[" + str(i) + "]", depth + 1)
                    look(value, key, depth + 1)
            except Exception as exc:
                places[key] = str(exc)

    look(part.design, "design")
    look(part.component, "component")
    look(adsk.core.Application.get(), "application")
    part.tell("rule_places", places)
    candidates = [one for one in candidates if "sheetmetal" in one[0].lower()]  # plastic has rules of its own
    attempts = []
    part.tell("rule_activation", attempts)

    def as_it_is(rule):
        return rule

    def copied(rule):  # ASSUMED: a library's rule may have to be copied into the design first
        return part.design.designSheetMetalRules.addByCopy(rule, "step-facts")
    for path, rule, ready in [(*one, ready) for ready in (as_it_is, copied) for one in candidates[:6]]:
        try:
            put(part.component, "activeSheetMetalRule", ready(rule))
            active = part.component.activeSheetMetalRule
            attempts.append({"place": path, "active": stated(active, "name")})
            part.tell("rule_activation", attempts)
            if active is not None and "thickness" in members(active):
                return active
        except Exception as exc:
            attempts.append({"place": path, "error": str(exc)})
    part.tell("rule_activation", attempts)
    raise NotMade("no sheet metal rule could be activated; see rule_places and rule_activation")


def set_rule(part, thickness, radius):
    """Give the sheet metal rule of the new design its sizes. A rule of the library stays as it is."""
    rule = activate_rule(part)
    # By name: Fusion may give a new object with every read. Activating a library rule may have made a copy.
    if rule.name not in [one.name for one in each(part.design.designSheetMetalRules)]:
        raise NotMade("the active rule is not design-owned; library rules are left unchanged")
    for name, size in (("thickness", thickness), ("bendRadius", radius)):
        def by_value():
            getattr(rule, name).value = size
            return True

        def by_text():
            getattr(rule, name).expression = f"{size * 10:g} mm"
            return True

        def by_input():
            put(rule, name, value(size), size)
            return True
        part.first_of(f"rule {name}", [("value", by_value), ("expression", by_text), ("the property", by_input)])
        now = getattr(rule, name)
        if abs(float(getattr(now, "value", now)) - size) > 1e-9:
            raise NotMade(f"the {name} of the rule didn't change")
    part.tell("rule", stated(rule, "name", "thickness", "bendRadius", "kFactor", "gap", "reliefShape"))


def make_flange(part, what, tries, finish=None):
    """Make a flange by one of the tries: (label, how the input is made). All of these names are guesses."""
    steps = part.features.flangeFeatures
    part.tell("calls", told(lambda: calls(steps)))

    def by(create):
        def make():
            made = create(steps)
            if made is None:
                raise NotMade("no input")
            part.tell(f"input_{what}", {"kind": kind(made), "members": members(made)})
            if finish is not None:
                finish(made)
            return part.add(steps, made)
        return make
    return part.first_of(what, [(label, by(create)) for label, create in tries])


def base_flange(part, x):
    sketch = part.sketch()
    part.lines(sketch, [(x, 0, 0), (x + 10, 0, 0), (x + 10, 6, 0), (x, 6, 0)], closed=True)
    profile = sketch.profiles.item(0)
    return make_flange(part, "base", [
        ("createBaseFlangeInput(profile)", lambda steps: steps.createBaseFlangeInput(profile)),
        ("createBaseFlangeInput(profiles)", lambda steps: steps.createBaseFlangeInput(group(profile))),
        ("createInput(profile)", lambda steps: steps.createInput(profile)),
        ("createInput(profile, operation)", lambda steps: steps.createInput(profile, operation("new")))]).bodies.item(0)


def flange(part, position, thickness, radius):
    """A flange of 60, 90, and 120 degrees at one bend position, each on a sheet of its own."""
    set_rule(part, thickness, radius)
    number, bends = POSITIONS[position], {}
    for n, angle in enumerate((60, 90, 120)):
        turn, x = math.radians(angle), 20 * n
        body = base_flange(part, x)
        edge = part.edge(body, (x + 5, 0, body.boundingBox.maxPoint.z))

        def finish(made):
            # Where the setting is isn't known: on the input, or on its definition.
            owner = made if "bendPositionType" in dir(type(made)) else getattr(made, "definition", made)
            put(owner, "bendPositionType", number)
        feature = make_flange(part, "edge", [
            ("createEdgeFlangeInput(edges, height, angle)",
             lambda steps: steps.createEdgeFlangeInput(group(edge), value(2), value(turn))),
            ("createEdgeFlangeInput([edge], height, angle)",
             lambda steps: steps.createEdgeFlangeInput([edge], value(2), value(turn))),
            ("createInput(edges, height, angle)", lambda steps: steps.createInput(group(edge), value(2), value(turn)))], finish)
        part.tell(f"step_{angle}", {**stated(feature, "definitionType"), "definition": told(lambda: stated(
            feature.definition, "bendPositionType", "heightDatumType", "angle", "distance", "isFlipped", "widthType"))})
        # The bend starts straight above or below its axis, and the picked edge is at y = 0.
        found = sorted({round(face.geometry.origin.y, 6) for face in part.rounded(feature)
                        if min(abs(face.geometry.radius - r) for r in (radius, radius + thickness)) <= 1e-5})
        bends[angle] = found
        half = math.tan(turn / 2)
        want = {"legacy": radius * half + thickness / math.sin(turn), "outside": radius * half,
                "inside": (radius + thickness) * half, "start-edge": 0.0, "tangent": radius + thickness}
        part.check(f"where the bend of {angle} degrees starts inside the edge", found, {position: [want[position]]},
                   {name: [size] for name, size in want.items() if name != position}, near=1e-5)
    part.tell("bend_axis_inside_the_edge", bends)
    part.snap("after")


def contour(part, points):
    """A sheet along lines that turn by right angles, 4 wide, 0.15 thick, and with a bend radius of 0.3."""
    thickness, radius = 0.15, 0.3
    set_rule(part, thickness, radius)
    curves = part.lines(part.sketch(), [(x, y, 0) for x, y in points])
    feature = make_flange(part, "contour", [
        ("createContourFlangeInput(path, distance)", lambda steps: steps.createContourFlangeInput(part.path(curves), value(4))),
        ("createContourFlangeInput(curves, distance)", lambda steps: steps.createContourFlangeInput(group(*curves), value(4))),
        ("createInput(path, distance)", lambda steps: steps.createInput(part.path(curves), value(4)))])
    part.tell("step", {**stated(feature, "definitionType", "bendRadiusOverride"), "definition": told(lambda: stated(
        feature.definition, "direction", "orientation", "distance", "profiles")),
        "curves": told(lambda: [kind(curve.sketchEntity) for profile in each(feature.definition.profiles)
                                for loop in profile.profileLoops for curve in loop.profileCurves])})
    after = part.snap("after")
    part.check("bodies", len(after), {"one": 1})
    round_faces = [face["radius"] for row in after for face in row["faces"] if face["kind"] == "Cylinder"]
    part.check("radii of the bends", sorted({round(size, 6) for size in round_faces}), {"R and R + T": [0.3, 0.45]}, near=1e-5)
    ways_ = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:])]
    lefts = [a[0] * b[1] - a[1] * b[0] > 0 for a, b in zip(ways_, ways_[1:])]
    whole = sum(math.hypot(*way) for way in ways_)

    def volume(side):
        """Every corner takes this much of both its lines: R + T with the sheet inside the turn, R outside."""
        taken = sum(radius + thickness * (0.5 if side == "middle" else float(left == (side == "left"))) for left in lefts)
        rounds = len(lefts) * math.pi / 4 * ((radius + thickness) ** 2 - radius ** 2)
        return 4 * (thickness * (whole - 2 * taken) + rounds)
    part.check("volume", sum(row["volume"] for row in after), {
        "the sheet is left of the lines": volume("left"), "the sheet is right of the lines": volume("right"),
        "the lines are in the middle of the sheet": volume("middle")})


# ---- the cases of thin-walls

def places_of(rows):
    """Where upright flat faces lie: (the axis they are square to, their place on it) for each."""
    found = set()
    for row in rows:
        if row["kind"] != "Plane":
            return f"a {row['kind']} among them"
        axis = max(range(3), key=lambda n: abs(row["normal"][n]))
        found.add((axis, round(row["corners"][0][axis], 6)))
    return sorted(found)


def thin_wall(part, closed, side):
    """A wall of 0.2 along two lines with a corner, or around a rectangle, 1 high. The numbers of each side are
    those of SolidCraft's wall, whose inside is where an open chain bends to and what a closed one goes around."""
    points = [(0, 0), (4, 0), (4, 3)] + ([(0, 3)] if closed else [])
    sketch = part.sketch()
    curves = part.lines(sketch, [(x, y, 0) for x, y in points], closed)
    profile = sketch.profiles.item(0) if closed else part.first_of("the open profile", [
        ("createOpenProfile(curves, False)", lambda: part.component.createOpenProfile(group(*curves), False)),
        ("createOpenProfile(curve, True)", lambda: part.component.createOpenProfile(curves[0], True))])
    part.tell("profile", kind(profile))
    extrudes = part.features.extrudeFeatures
    made = extrudes.createInput(profile, operation("new"))
    if not made.setOneSideExtent(adsk.fusion.DistanceExtentDefinition.create(value(1)),
                                 adsk.fusion.ExtentDirections.PositiveExtentDirection):
        raise NotMade("an extrude was refused")
    where = getattr(adsk.fusion.ThinExtrudeWallLocation, {"one": "Side1", "two": "Side2", "center": "Center"}[side])
    if made.setThinExtrude(where, value(0.2)) is False:
        raise NotMade("the thin wall was refused")
    feature = part.add(extrudes, made)
    part.tell("members", {name: told(lambda: getattr(feature, name)) for name in members(feature)
                          if not callable(getattr(type(feature), name, None))})
    part.tell("pieces of the profile", told(lambda: [kind(piece) for piece in each(feature.profile)]
                                            if "item" in dir(feature.profile) else kind(feature.profile)))
    lists = {name: told(lambda: [face_row(face) for face in each(getattr(feature, name))])
             for name in ("sideFaces", "startFaces", "endFaces", "faces")}
    for name, rows in lists.items():
        part.tell(name, rows)
    after = part.snap("after")

    def wall(x_faces, y_faces, volume):
        return sorted([(0, x) for x in x_faces] + [(1, y) for y in y_faces]), volume
    # An open wall also has its square ends, at x = 0 and y = 3.
    known = ({"inside": wall((0, 0.2, 3.8, 4), (0, 0.2, 2.8, 3), 2.64),
              "outside": wall((-0.2, 0, 4, 4.2), (-0.2, 0, 3, 3.2), 2.96),
              "center": wall((-0.1, 0.1, 3.9, 4.1), (-0.1, 0.1, 2.9, 3.1), 2.8)} if closed else
             {"inside": wall((0, 3.8, 4), (0, 0.2, 3), 1.36), "outside": wall((0, 4, 4.2), (-0.2, 0, 3), 1.44),
              "center": wall((0, 3.9, 4.1), (-0.1, 0.1, 3), 1.4)})
    right = {name: found for name, found in known.items() if (name == "center") == (side == "center")}
    wrong = {name: found for name, found in known.items() if name not in right}
    rows = lists["sideFaces"]
    if isinstance(rows, list):  # of an open wall, the list has its bottom and its top as well
        rows = [row for row in rows if abs(row["normal"][2]) < 0.5]
    part.check("where its side faces are", places_of(rows) if isinstance(rows, list) else rows,
               {name: found[0] for name, found in right.items()}, {name: found[0] for name, found in wrong.items()})
    part.check("volume", sum(row["volume"] for row in after), {name: found[1] for name, found in right.items()},
               {name: found[1] for name, found in wrong.items()})
    part.check("solid bodies", [row["solid"] for row in after], {"one": [True]})


# ---- the case of step-formulas

def everything(owner):
    """What every member of an object that isn't a call says. A face is written down with its place."""
    def read(name):
        found = getattr(owner, name)
        there = dir(found)
        inner = each(found) if "item" in there and "count" in there else [found]
        if inner and all(kind(one) == "BRepFace" for one in inner):
            return [face_row(one) for one in inner]
        if inner and all(kind(one) == "BRepEdge" for one in inner):
            return [curve_row(one) for one in inner]
        return found
    rows = {}
    for name in members(owner):
        try:
            if callable(getattr(owner, name)):
                continue
        except Exception:
            pass  # told() writes down what Fusion says about it
        rows[name] = told(lambda: read(name))
    return rows


def tell_fillet(part, feature):
    """Every member of a fillet, of its sets, and of whatever it calls settings, after the step and before it."""
    def read(when):
        part.tell(f"step just {when}", everything(feature))
        part.tell(f"sets just {when}", told(lambda: [{"kind": kind(one), **everything(one)} for one in each(feature.edgeSets)]))
        for name in members(feature):
            if "settings" in name.lower() or name.endswith("Sets"):
                part.tell(f"{name} just {when}", told(lambda: everything(getattr(feature, name))))
            if name.endswith("Sets"):
                part.tell(f"each of {name} just {when}", told(lambda: [
                    {"kind": kind(one), **everything(one)} for one in each(getattr(feature, name))]))
    read("after")
    feature.timelineObject.rollTo(True)
    read("before")
    part.design.timeline.moveToEnd()


def rib_on_a_block(part):
    """The body, with a rib from x = 2 to 3 and z = 1 to 3 all along y."""
    body = part.block(0, 0, 6, 4, 1).bodies.item(0)
    part.block(2, 0, 3, 4, 2, z=1, how="join", body=body)
    return part.component.bRepBodies.item(0)


def check_full_round(part, feature):
    """The top of the rib has to be round: radius 0.5 around the line at x = 2.5 and z = 2.5."""
    row = part.snap("after")[0]
    part.check("volume", row["volume"], {"two square corners less two quarter circles": 32 - 2 * (1 - math.pi / 4)})
    rounds = [face.geometry for face in part.rounded(part.component.bRepBodies.item(0))]
    part.tell("number of round faces", len(rounds))
    part.check("radius, and x and z of the axis", sorted({tuple(round(v, 6) for v in (
        shape.radius, shape.origin.x, shape.origin.z)) for shape in rounds}), {"in the middle": [[0.5, 2.5, 2.5]]})
    tell_fillet(part, feature)


def full_round_rib(part):
    body = rib_on_a_block(part)
    fillets = part.features.filletFeatures
    wall, one, other = (part.facing_at(body, way, spot) for way, spot in (
        ((0, 0, 1), (2.5, 2, 3)), ((-1, 0, 0), (2, 2, 2)), ((1, 0, 0), (3, 2, 2))))

    fillets_input = fillets.createFullRoundFilletInput()
    # The input's collection of face sets, whatever this Fusion calls it.
    found = [name for name in members(fillets_input) if "Set" in name and hasattr(getattr(fillets_input, name), "add")]
    part.tell("input", everything(fillets_input))
    part.tell("collections of the input", found)
    if not found:
        raise NotMade("the input of a full round has no collection with an add()")

    def made(*given):
        """The step of a new input with one set, so that a refused way leaves nothing behind."""
        fresh = fillets.createFullRoundFilletInput()
        if not getattr(fresh, found[0]).add(*given):
            raise NotMade("the set was refused")
        return fillets.addFullRoundFillet(fresh)
    feature = part.first_of("full round", [
        ("add(wall, [side], [side], False)", lambda: made(wall, [one], [other], False)),
        ("add(wall, [side], [side], True)", lambda: made(wall, [one], [other], True)),
        ("add(wall, [side], [side])", lambda: made(wall, [one], [other])),
        ("add(wall, [], [], True)", lambda: made(wall, [], [], True))])
    check_full_round(part, feature)
    part.check("kind of fillet", told(lambda: int(feature.filletFeatureType)), {"2, a full round": 2})
    # The names that addin/extract/full_round.py looks for.
    known = {name for one in each(feature.fullRoundFilletFaceSets) for name in dir(one)}
    for name in ("centerFace", "sideOneFaces", "sideTwoFaces"):
        part.check(f"the name {name}", name in known, {"it's there": True})


def full_round_two_rounds(part):
    body = rib_on_a_block(part)
    fillets = part.features.filletFeatures
    made = fillets.createInput()
    made.addConstantRadiusEdgeSet(group(part.edge(body, (2, 2, 3)), part.edge(body, (3, 2, 3))), value(0.5), False)
    check_full_round(part, part.add(fillets, made))


def full_round_wall_used_up(part):
    """The wall at x = 3 between y = 1 and 2 is as high as the round of its upper edge."""
    body = part.prism([(0, 0), (6, 0), (6, 1), (3, 1), (3, 2), (0, 2)], 4).bodies.item(0)
    fillets = part.features.filletFeatures
    made = fillets.createInput()
    made.addConstantRadiusEdgeSet(group(part.edge(body, (3, 2, 2)), part.edge(body, (3, 1, 2))), value(1), False)
    feature = part.add(fillets, made)
    part.snap("after")
    tell_fillet(part, feature)


def formulas(part):
    parameters = part.design.userParameters
    depth = parameters.add("depth", typed("20 mm"), "mm", "")
    parameters.add("copies", typed("3"), "", "")
    made = part.component.constructionPlanes.createInput()
    if not made.setByOffset(part.plane("xy"), typed("depth")):
        raise NotMade("a plane at a formula was refused")
    plane = part.component.constructionPlanes.add(made)
    sketch = part.component.sketches.addWithoutEdges(plane)
    part.lines(sketch, [(0, 0, 2), (1, 0, 2), (1, 1, 2), (0, 1, 2)], closed=True)
    block = part.extrude(sketch.profiles.item(0), "depth / 2")
    patterns = part.features.rectangularPatternFeatures
    row = part.add(patterns, patterns.createInput(
        group(block.bodies.item(0)), part.component.xConstructionAxis, typed("copies"), typed("depth * 2"),
        adsk.fusion.PatternDistanceType.SpacingPatternDistanceType))

    def read():
        return {"plane": plain(plane.definition.offset), "extrude": plain(block.extentOne.distance),
                "quantity": plain(row.quantityOne), "spacing": plain(row.distanceOne)}
    first = read()
    part.tell("sizes", first)
    part.snap("before", faces=False)
    depth.expression = "40 mm"
    second = read()
    part.tell("sizes_after_the_change", second)
    part.snap("after", faces=False)
    texts = {"plane": "depth", "extrude": "depth / 2", "quantity": "copies", "spacing": "depth * 2"}
    for name, text in texts.items():
        part.check(f"text of the {name}", first[name]["expression"], {"as typed": text})
    names = list(texts)
    part.check("values", [first[name]["value"] for name in names], {"in cm": [2, 1, 3, 4]})
    part.check("values after the change", [second[name]["value"] for name in names], {"they follow": [4, 2, 3, 8]},
               {"they stay": [2, 1, 3, 4]})


# ---- the cases of through-all-side

def every(owner):
    """Everything that an object says about itself. A call shows as its kind only."""
    return {name: told(lambda: getattr(owner, name)) for name in members(owner)}


def through_all(part, how, volume, pocket=False):
    part.block(0, 0, 4, 4, 4)
    body = part.component.bRepBodies.item(0)
    if pocket:
        part.block(0.5, 0.5, 3.5, 3.5, 2, how="cut", body=body)
        body = part.component.bRepBodies.item(0)
    sketch = part.sketch("xy", 2)
    part.lines(sketch, [(1, 1, 2), (3, 1, 2), (3, 3, 2), (1, 3, 2)], closed=True)
    extrudes, ways = part.features.extrudeFeatures, adsk.fusion.ExtentDirections
    made = extrudes.createInput(sketch.profiles.item(0), operation("cut"))
    through = adsk.fusion.ThroughAllExtentDefinition.create()
    if how in ("ahead", "back"):
        # The direction of setOneSideExtent doesn't turn a through-all: Fusion 2707 cut ahead with either one.
        through.isPositiveDirection = how == "ahead"
        part.tell("isPositiveDirection of the new definition", told(lambda: through.isPositiveDirection))
        way = ways.PositiveExtentDirection if how == "ahead" else ways.NegativeExtentDirection
        taken = made.setOneSideExtent(through, way)
    else:
        second = (adsk.fusion.ThroughAllExtentDefinition.create() if how == "both"
                  else adsk.fusion.DistanceExtentDefinition.create(value(-0.5)))
        taken = made.setTwoSidesExtent(through, second, value(0), value(0))
    if not taken:
        raise NotMade("a through-all was refused")
    made.participantBodies = [body]
    feature = part.add(extrudes, made)

    def definitions():
        return {"feature": every(feature), "one": told(lambda: every(feature.extentOne)),
                "two": told(lambda: every(feature.extentTwo))}

    def inside():
        """Whether a point of the profile's middle is in the block, a little behind the sketch and ahead of it."""
        found = []
        for z in (1.999, 2.001, 2.4, 2.6):
            place = adsk.core.Point3D.create(2, 2, z)
            found.append(any(int(body.pointContainment(place)) == 0 for body in part.component.bRepBodies))
        return found

    part.tell("definitions_after", definitions())
    after = inside()
    heights = [[spot(point)[2] - 2 for point in (face.pointOnFace, *(vertex.geometry for vertex in face.vertices))]
               for face in feature.sideFaces]
    rows = part.snap("after")
    if feature.timelineObject.rollTo(True):
        part.tell("definitions_before", definitions())
        before = inside()
        feature.timelineObject.rollTo(False)
    else:
        raise NotMade("the timeline couldn't be rolled to just before the step")
    part.tell("points", {"before": before, "after": after})
    part.tell("side_faces", heights)
    low, high = min(map(min, heights), default=0), max(map(max, heights), default=0)
    wanted = {"ahead": [0, 2], "back": [-2, 0], "both": [-2, 2], "same way": [0.5, 2]}
    part.check("heights of the side faces from the sketch", [low, high], {"the way it was made": wanted[how]},
               {name: reach for name, reach in wanted.items() if name != how})
    gone = [was and not left for was, left in zip(before, after)]
    points = {"ahead": [False, True, True, True], "back": [True, False, False, False],
              "both": [True, True, True, True], "same way": [False, False, False, True]}
    part.check("points inside the profile that lost their material", gone, {"the way it was made": points[how]},
               {name: lost for name, lost in points.items() if name != how})
    part.check("volume", sum(row["volume"] for row in rows), {"as made": volume})


# ---- running

CASES = {
    "offset-flat-out": lambda part: offset_flat(part, 0.5),
    "offset-flat-in": lambda part: offset_flat(part, -0.5),
    "offset-round": offset_round,
    "offset-chain": offset_chain,
    "offset-copy": offset_copy,
    "path-start-open": lambda part: path_case(part, open_path, 3, 2, start=0.25),
    "path-start-circle": circle_case,
    "path-start-circle-30": lambda part: circle_case(part, 0.3),
    "path-start-circle-60": lambda part: circle_case(part, 0.6),
    "path-start-closed": lambda part: path_case(part, rectangle_path, 4, 5, start=0.25),
    "path-symmetric-spacing": lambda part: path_case(part, open_path, 4, 1.5, symmetric=True, start=0.5),
    "path-symmetric-extent": lambda part: path_case(part, open_path, 4, 6, spacing=False, symmetric=True, start=0.5),
    "path-closed-extent": lambda part: path_case(part, rectangle_path, 4, 28, spacing=False),
    "path-turned": lambda part: path_case(part, open_path, 3, 4, turn=True),
    "path-suppressed": path_suppressed,
    "mirror-faces": mirror_faces,
    "mirror-body-feature": mirror_body_feature,
    "mirror-body-combined": mirror_body_combined,
    "grid-suppressed": grid_suppressed,
    "thicken-symmetric": thicken_symmetric,
    "thicken-chain": thicken_chain,
    "cut-paste": cut_paste,
    "extend-tangent": lambda part: extend_tangent(part, False),
    "extend-tangent-round": lambda part: extend_tangent(part, True),
    "extend-corner": extend_corner,
    "fill-join": fill_join,
    "fill-cut": fill_cut,
    "trim-surface-body": trim_surface_body,
    "split-face-curves": lambda part: split_face(part, [(2, -1, 0), (2, 3, 0), (7, 3, 0)], False),
    "split-face-short": lambda part: split_face(part, [(2, 1, 0), (2, 3, 0), (5, 3, 0)], True),
    "draft-chain": draft_chain,
    "draft-leaning": draft_leaning,
    "draft-two-sides": draft_two_sides,
    "draft-pin": draft_pin,
    "sweep-partial": sweep_partial,
    "sweep-partial-both": sweep_partial_both,
    "sweep-taper": sweep_taper,
    "sweep-twist": lambda part: sweep_twist(part, 1),
    "sweep-twist-partial": lambda part: sweep_twist(part, 0.5),
    "sweep-rail-scale": lambda part: sweep_rail(part, "SweepProfileScaleOption", 16),
    "sweep-rail-stretch": lambda part: sweep_rail(part, "SweepProfileStretchOption", 8),
    "sweep-rail-none": lambda part: sweep_rail(part, "SweepProfileNoScalingOption", 4),
    "sweep-rail-partial": lambda part: sweep_rail(part, "SweepProfileScaleOption", distanceOne=0.5),
    "sweep-rail-taper": lambda part: sweep_rail(part, "SweepProfileScaleOption", taperAngle=math.radians(5)),
    "sweep-rail-twist": lambda part: sweep_rail(part, "SweepProfileScaleOption", twistAngle=math.radians(30)),
    "rib-symmetric": lambda part: rib(part, True),
    "rib-one-side": lambda part: rib(part, False),
    "web": web,
    "emboss-cylinder": emboss_cylinder,
    "thread-right": lambda part: thread_rod(part, True),
    "thread-left": lambda part: thread_rod(part, False),
    "thread-several": thread_several,
    "rigid-group-inner": rigid_group_inner,
    "rigid-group-children": rigid_group_children,
    "rigid-group-owner": rigid_group_owner,
    "outline-spline": outline_spline,
    "outline-ellipse": outline_ellipse,
    "flange-legacy-1mm": lambda part: flange(part, "legacy", 0.1, 0.2),
    "flange-outside-1mm": lambda part: flange(part, "outside", 0.1, 0.2),
    "flange-inside-1mm": lambda part: flange(part, "inside", 0.1, 0.2),
    "flange-start-edge-1mm": lambda part: flange(part, "start-edge", 0.1, 0.2),
    "flange-tangent-1mm": lambda part: flange(part, "tangent", 0.1, 0.2),
    "flange-legacy-2mm": lambda part: flange(part, "legacy", 0.2, 0.1),
    "flange-outside-2mm": lambda part: flange(part, "outside", 0.2, 0.1),
    "flange-inside-2mm": lambda part: flange(part, "inside", 0.2, 0.1),
    "flange-start-edge-2mm": lambda part: flange(part, "start-edge", 0.2, 0.1),
    "flange-tangent-2mm": lambda part: flange(part, "tangent", 0.2, 0.1),
    "contour-l": lambda part: contour(part, [(0, 0), (3, 0), (3, 2)]),
    "contour-u": lambda part: contour(part, [(0, 2), (0, 0), (3, 0), (3, 2)]),
    "contour-z": lambda part: contour(part, [(0, 0), (2, 0), (2, 1.5), (4, 1.5)]),
    "full-round-rib": full_round_rib,
    "full-round-two-rounds": full_round_two_rounds,
    "full-round-wall-used-up": full_round_wall_used_up,
    "thin-open-one": lambda part: thin_wall(part, False, "one"),
    "thin-open-two": lambda part: thin_wall(part, False, "two"),
    "thin-open-center": lambda part: thin_wall(part, False, "center"),
    "thin-closed-one": lambda part: thin_wall(part, True, "one"),
    "thin-closed-two": lambda part: thin_wall(part, True, "two"),
    "thin-closed-center": lambda part: thin_wall(part, True, "center"),
    "formulas": formulas,
    "through-all-ahead": lambda part: through_all(part, "ahead", 56),
    "through-all-back": lambda part: through_all(part, "back", 56),
    "through-all-both": lambda part: through_all(part, "both", 48),
    "through-all-pocket": lambda part: through_all(part, "ahead", 38, pocket=True),
    "through-all-same-way": lambda part: through_all(part, "same way", 58),
}


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def assumed_names():
    """Whether this Fusion has each assumed name, with its description."""
    found = {}
    for entry in ASSUMED:
        owner, name = entry.split(".")
        thing = getattr(adsk.fusion, owner, None) or getattr(adsk.core, owner, None)
        if thing is None:
            found[entry] = "no such class"
        elif name not in dir(thing):
            found[entry] = "missing"
        else:
            found[entry] = " ".join(str(getattr(getattr(thing, name, None), "__doc__", None) or "there").split())[:900]
    return found


def known_calls():
    """Every call of the classes whose steps this script can only guess how to make."""
    return {name: told(lambda: calls(getattr(adsk.fusion, name))) for name in dir(adsk.fusion)
            if any(word in name for word in ("Flange", "SheetMetal", "Rib", "Web", "Emboss", "Thread", "Fillet"))}


def run_case(app, name):
    """Draw, read, and close one case. Returns (its result, whether its design is closed)."""
    said, document, part, closed = {"started": now()}, None, None, True
    try:
        if name not in CASES:
            raise NotMade("there is no case with this name")
        document = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
        part = Part(document, said)
        CASES[name](part)
        said["state"] = "read"
    except NotMade as why:
        said.update(state="not made", why=str(why))
    except Exception:
        said.update(state="failed", why=traceback.format_exc())
    # Nothing may hold an object of the design when it closes.
    if part is not None:
        part.let_go()
    part = None
    gc.collect()
    if document is not None:
        try:
            closed = document.close(False) is not False
        except Exception as exc:
            closed = False
            said["close"] = f"{type(exc).__name__}: {exc}"
    document = None
    checks = said.get("checks", [])
    said["verdict"] = ("wrong" if any(not check["holds"] for check in checks) else said["state"] if said["state"] != "read"
                       else "right" if checks else "facts only")
    said["ended"] = now()
    return said, closed


def write(path, result):
    """Write the whole file beside the old one first, so that a crash never leaves half of one."""
    with open(path + ".new", "w", encoding="utf-8") as stream:
        json.dump(result, stream, indent=1)
        stream.write("\n")
    os.replace(path + ".new", path)


def start(path, version):
    """The result file of an earlier run with this version of Fusion, or a new one."""
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as stream:
                old = json.load(stream)
            if old["fusion"] == version and isinstance(old["cases"], dict):
                return old
        except (KeyError, TypeError, ValueError):
            pass
        os.replace(path, f"{path[:-len('.json')]}-until-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.json")
    return {"fusion": version, "units": "cm, cm2, cm3, and radians", "cases": {}}


def run(_context):
    app = adsk.core.Application.get()

    def log(text):
        print(text)
        if "log" in dir(app):
            app.log(text)
    if not os.path.isabs(OUTPUT) or not os.path.isdir(OUTPUT):
        log("step-facts: set OUTPUT at the top of the script to an existing folder first")
        return
    try:
        path = os.path.join(OUTPUT, RESULT)
        result = start(path, str(app.version))
        result.update(assumed_names=assumed_names(), calls=known_calls())
        for number, name in enumerate(RUN, 1):
            result["cases"][name] = {"started": now(), "state": "running"}
            write(path, result)
            result["cases"][name], closed = run_case(app, name)
            write(path, result)
            log(f"step-facts {number}/{len(RUN)} {name}: {result['cases'][name]['verdict']}")
            if not closed:
                log("step-facts: stopped, because the design of this case is still open; close it without saving")
                return
            adsk.doEvents()
        log("step-facts: done, see " + path)
    except Exception:
        log(traceback.format_exc())
