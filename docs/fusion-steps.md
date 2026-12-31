# Which Fusion steps come over editable

"Editable" means that SolidCraft gets the step itself, with its numbers, and you can change it
there. "Finished shape" means that SolidCraft gets the solid as Fusion shows it, without the step.

A step that can't be exported doesn't cost the whole part. The part starts from its shape just
after the last such step, and the steps after it stay editable. The export list names the step and
says why. [When that isn't possible](fusion-timeline-marker.md#a-step-that-cant-be-exported), the
whole part comes over as finished shape.

Every step also has these limits:

- With SolidCraft installed, the export builds each part to compare it with Fusion: its solid
  bodies and its surface bodies. A part that comes out different comes over as finished shape.
- A part that comes over as finished shape this way keeps its sketches. When SolidCraft stopped at
  one of its steps, it keeps the steps before that one too. They're in the timeline before the
  finished shape, which replaces what they made: changing them doesn't change the part. The export
  list names them. You can delete the replacing steps and go on from there by hand. These steps
  aren't compared with Fusion one by one. A part that only comes out different keeps its sketches,
  because it isn't known at which step. A mirrored copy of a part keeps neither.
- A suppressed step doesn't change the shape in SolidCraft.
- A step that failed in Fusion (it's marked with an error) is left out when it changes no body of the
  part, and the export list names it. The steps before and after it stay editable. [How that is
  proven](#failed-steps).
- An extrude, revolve, sweep, or loft that lost one of its profiles in Fusion is refused where the
  exporter can tell ([when it can't](#lost-profiles)). Repair it in Fusion and export again.
- "Open linked designs" in the last column is the question the add-in asks when a design has
  linked parts. Answer Yes to read those steps.

The exporter is made for SolidCraft 0.78.0 or newer. An older one can refuse steps, or fail to open the
design. A design with 400 steps or more needs the SolidCraft
version that saved it, or a newer one.

When a face offset beside chamfers or rounds can't be proven, it can be tried with the picked wall
alone, then with separate offsets of the chamfers by their measured distances. A round whose travel
is known can also be removed and rebuilt at the new edge. These readings are only used when the
whole part built from them matches the finished bodies. The first reading keeps its refusal,
including when a hole is too close to prove that the solid between two offsets exists.

A rectangular or circular pattern of faces that can't repeat the steps that made them can be tried
as independent hole cuts when every selected face belongs to a whole round hole. Full cylindrical
walls can meet at flat rings and end in a flat or conical bottom. Cosmetic threads don't prevent
this reading; their labels aren't copied. The cuts go only as deep as the selected walls, including
for through holes, so copies don't cut other material farther down. The pattern keeps its directions,
counts, spacing, and suppressed copies. Its axes and numbers must be readable. This reading is used
only when the whole part matches the finished bodies, including where a copy has a different depth.

Such a pattern can also be tried with SolidCraft's own pattern of faces. That repeats the picked faces
themselves: only some faces of a step, faces that several steps made, or faces that no step made. All of
them have to be on one body of the part. This reading, too, is only used when the whole part matches the
finished bodies. In a linked design it isn't tried until the design is open.

An offset that splits, merges, or uses up a neighboring face can still come over when the
surviving surfaces prove which tangent faces moved. A small ambiguity can be tried with all
tangent neighbors, none, then only the offset-matched ones. [Matching and limits](fusion-offset-tangent-faces.md).

| Fusion step | Comes over editable when | Stays finished shape when | Needs |
| --- | --- | --- | --- |
| Extrude (`ExtrudeFeature`) | The profile is from one sketch, is sketch text, or is flat faces in one plane. It starts at its sketch, at an offset from it, or at a flat object parallel to it. It goes one side, two sides, symmetric, through all, or to an object, also with an offset. The object is a body, a plane, a point, or a face: flat, cylinder, cone, sphere, or torus. One side of two may end on a slanted or curved face. An end at the surface of an exported Offset follows that offset. A through-all that adds material may end on the last such face of the model. A through-all cut in the middle of a body goes the way that its side faces and the material left inside its profile show, also when Fusion doesn't say it. One side of a through-all cut may start away from the sketch, where its second side ends. A taper on a through-all, or on two sides that end on one side of the sketch, comes over when the side faces prove it. A surface extrude of curves or regions of one sketch by distances comes over as a new surface body. A thin extrude has its wall in the middle of its curves or on one side of them. The curves are the outline of a region, or open ones. The side faces of the finished step have to show the side, and for open curves also the middle. If Fusion has lost the profile, a new body, join, or cut by one distance takes it from the end face. A join that Fusion left as a body of its own becomes a new body. A join or cut that Fusion couldn't make is skipped. | The profile is lost, and neither the end faces nor a trial from the side walls can recover it. A thin extrude has different walls on its two sides, follows sketch text, or has a taper with its wall on one side or along open curves. Its side faces don't show where its wall is. It starts at a slanted or curved object. It ends on a spline face. Both sides end on slanted or curved faces. The last face that a through-all ends on isn't under the whole profile. The finished faces and the material left don't agree on which way a through-all cut goes. The outline of a taper on a through-all, or on two sides that end on one side of the sketch, has a spline, or it closes on the way. A surface extrude has a taper, goes through all, ends at an object, or joins another surface. Fusion doesn't give the object it ends at, and no flat end over the whole profile, on a body of its own component, proves the distance. | Open linked designs (for a linked part that starts or ends at another component). |
| Revolve (`RevolveFeature`) | The profile is from one sketch, or is flat faces in one plane. The axis is a sketch line, or a straight edge or axis in the profile's plane. It turns by angles, a full turn, or up to a vertex, face, or construction plane. A surface revolve by angles about a line of its own sketch comes over as a new surface body. | It has an offset from its object. It meets a construction plane at more than one angle, or with a curved profile. A surface revolve crosses its axis or goes up to an object. | |
| Sweep (`SweepFeature`) | The profile is from one sketch, or is flat faces in one plane. The path is planar or 3D sketch curves, or model edges that a sketch can hold exactly. Orientation is Perpendicular or Parallel. Twist is up to 1440 degrees. It may cover only a part of its path, also when it goes both ways from the profile. A taper works for one circle around a straight path, or for straight sides all equally far from it. One straight guide rail works beside a straight path. Fusion's end faces have to confirm each of these. [More](#sweep). | It has a guide surface. It has a taper and a twist. It has a guide rail and also a twist, a taper, or only a part of its path. The path has a curve that can't be held exactly. A twisted profile stands part way along its path. | Open linked designs (for a linked part with a taper, a guide rail, or a part of its path). |
| Loft (`LoftFeature`) | It joins two or more sketch profiles or flat faces with free ends. It may have two or more guide rails, or one center line, also from a 3D sketch. An end may be tangent or have a direction, also between sections at an angle to each other, as described in [fusion-loft-ends.md](fusion-loft-ends.md). | A tangent or direction end leaves in another way than SolidCraft can. Straight-sided sections at an angle join corners that can't be proven or stated. Such an end is on a loft with a third section, a center line, or guide rails. An end is smooth. The loft has one guide rail. It is closed, makes a surface, or makes a new component. | Open linked designs (for a tangent or direction end in a linked part). |
| Rib (`RibFeature`) | Its profile is curves from one sketch, or straight lines from several. Several sketches become one step for each. [More](#ribs-and-webs). | Lines of several sketches whose walls meet in a corner, or can't be checked against the faces and the volume in Fusion. The profile is something other than sketch curves. | Open linked designs (for several sketches in a linked part). |
| Web (`WebFeature`) | Its profile is curves from one sketch, or straight lines from several. Several sketches become one step for each. [More](#ribs-and-webs). | Lines of several sketches whose walls meet in a corner, or can't be checked against the faces and the volume in Fusion. The profile is something other than sketch curves. | Open linked designs (for several sketches in a linked part). |
| Emboss (`EmbossFeature`) | It goes onto a flat face that is parallel to the sketch, or onto a cylinder or bore whose axis is. It may be moved and turned there. Several faces in one plane or on one cylinder become one step for each. Both profiles and sketch text work. [More](#emboss). | The face is a cone or has another curved shape. The faces are in different planes. It goes onto several faces and is moved on them. It goes all the way around a cylinder. | Open linked designs (for a linked part). |
| Hole (`HoleFeature`) | Simple, counterbore, or countersink. Placed by sketch points, a point, edges, the center of a circle, or distances from straight edges (one or two). It goes a depth, through all, or to a flat face square to the hole. An ISO metric or Unified cosmetic thread keeps its size, class, and hand on the hole. For another standard, or a size SolidCraft doesn't know, a note says that only the diameter is kept. The thread is shown over the whole hole, also when it's shorter in Fusion. A simple hole whose mouth crosses the edge of the part becomes a turned cut when SolidCraft finds no face to drill on. | The thread is modeled or taper tapped. The target face is slanted or curved, or the hole has an offset from it. | Open linked designs (for a hole at the center of a circle or at distances from edges). |
| Thread (`ThreadFeature`) | A cosmetic thread. SolidCraft resizes the cylinder as Fusion did. An ISO metric or Unified thread also comes over as a cosmetic thread of its own, with its size, class, hand, length, and offset. A note says when only the diameter is kept: for another standard, a size SolidCraft doesn't know, or a partial thread on several faces that don't start at the same end. | The thread is modeled. A partial thread covers faces of different radius, or a hole and a shaft at once. | Open linked designs (for a linked part). |
| Box (`BoxFeature`) | Fusion shows all of its faces, or it is a new box that is square to the axes. | Its size and place can't be read from its faces. | Open linked designs (for a linked part). |
| Cylinder (`CylinderFeature`) | All of its faces are still complete just after the step. | A face of it is missing or cut. | Open linked designs (for a linked part). |
| Sphere (`SphereFeature`) | Its face is complete just after the step. | The face is cut. | Open linked designs (for a linked part). |
| Torus (`TorusFeature`) | It is a ring torus with its face complete. | The face is cut, or the ring closes its own hole. | Open linked designs (for a linked part). |
| Coil (`CoilFeature`) | Not today. Fusion doesn't give add-ins the settings of a coil. | Always. | |
| Press Pull (`PressPullFeature`) | Fusion says it made an offset, an extrude, or a fillet, and that step comes over. | Anything else. | |
| Fillet (`FilletFeature`) | A constant radius, or a radius that changes along one straight edge, along a straight chain of edges between two flat faces, or along one arc between flat, cylindrical, and conical faces, also with radii between the ends. Separate chains in one set are one step each. The finished round has to show the radii, except along one straight edge without radii between its ends. Picked faces and features work with a plain constant radius. Corners with setbacks work when the step has one radius and each corner has one distance for all its edges. A rule fillet with one radius works when it rounds all the edges that its rule finds. Where the rounds of a convex and a concave edge overlap on a flat wall, the step comes over as several steps in the order of the picks. A full round works on a flat wall with four straight edges, between two flat, parallel sides, when the faces at its ends are flat and square to it. Two rounds of half the thickness of such a wall come over as a full round too, with the other edges in a step after it. The finished step has to show the round in the middle of the wall. [More](#full-rounds). A constant fillet that SolidCraft refuses, or that gives another shape after such a refusal, is tried again [in other ways](#fillets-that-solidcraft-refuses). When Fusion doesn't give the picked edges, they're worked out from the shape. [More](#lost-picks). | It is a G2, chord length, or two-radius fillet, or a full round of any other shape. The tangency weight isn't 1. A corner has unequal setbacks, or a step with setbacks has several radii. A rule fillet has two offsets, or rounds only the edges that stick out or only those that go in. A changing radius runs along a closed chain, a chain that branches, a curve that is no arc, or an arc on a face that goes all the way around. It runs along a chain with an arc, or changes sharply between the ends of an arc, unless the change is so small that SolidCraft's place for it doesn't matter. The finished round doesn't show the radii. Two rounds overlap on a flat wall, and one of their edges meets another picked edge in a corner, or the first round uses up the whole wall. Two rounds use up a wall, and another picked edge meets them in a corner. | Open linked designs (for picked faces, lost picks, and a changing radius along a chain or an arc). |
| Rule fillet (`RuleFilletFeature`) | Fusion lists the edges that the step rounds, and they pass the fillet rules above. | Fusion lists no edges. | |
| Chamfer (`ChamferFeature`) | Equal distance, two distances, or distance and angle. Several sets work, also of different kinds, when they are well apart: each is a step of its own. SolidCraft puts the first distance of a whole step on the faces that face up more, or on the others. When the edges of a step need both, they become two steps. That needs edges that don't meet and are well apart. Where the finished chamfer in Fusion shows its two sizes, they have to be on the right faces. A face can be picked with equal distance. A mitered corner has the same shape in both programs, and so has a default or blended one of two edges. Where three edges of one equal-distance set meet square to each other at a default corner, the small flat that Fusion makes there comes over as a corner cut of its own before the chamfer. The three edges have to be straight and longer than twice the distance. At any other default corner of three or more edges the flat is left out, and the report says so. When Fusion doesn't give the picked edges, they're worked out from the shape. [More](#lost-picks). | Sets touch or are very close. One of several sets, or of the two steps that one set becomes, has an edge that is neither a full circle nor a straight line that ends square on flat faces. Edges that meet need the first distance on faces that SolidCraft takes in opposite order. A blended corner joins three or more chamfered edges. Two different distances are on faces that face up equally, such as at an upright edge, or on faces that change places along the edge, such as at the rim of a hole through a wall. An upright edge that goes on smoothly into another edge of the step can come over with it. | Open linked designs (for lost picks). |
| Shell (`ShellFeature`) | You removed at least one face, or the shape shows that none is removed. The wall goes inside, outside, or both with equal thickness. When Fusion doesn't give the removed faces, they're worked out from the shape. [More](#lost-picks). | The corners are rounded. The two thicknesses differ. An opened face runs smoothly into a face that stays, such as a flat top that goes over into a round. A picked face or body can't be read, and the shape doesn't prove what was removed. | Open linked designs (for lost picks). |
| Draft (`DraftFeature`) | Flat faces, also ones that lean already, and cylinders and cones along the pull direction. It goes from a fixed plane or a parting line, and has one or two angles. Tangent faces come along. A face with two sides takes a face split and a draft for each side. [More](#draft). | A face is on another surface. A cylinder or cone meets a parting line that isn't square to its axis. The parting line crosses a face along more than one line. A finished face isn't exactly the plane or cone that the angle gives. A face has two sides, and no exported step names its body. | Open linked designs (for a linked part). |
| Scale (`ScaleFeature`) | Bodies are scaled about a point by one factor, or by one for each axis. | Something other than a body is scaled, or no exported step names the body. | |
| Combine (`CombineFeature`) | Join, cut, or intersect of named bodies. Keep Tools may be on or off. Separate pieces left in one target body are kept together as one body. A tool of another component arrives as a stored body. [More](fusion-combine.md). | New Component is on, or two bodies of one component have the same name. A tool is in a linked design. Fusion doesn't say which placement of a component the step uses. | Open linked designs (for a linked part with tools of another component). |
| Offset Face (`OffsetFacesFeature`) | Picked faces move by one distance. Faces tangent to them that moved too come along, and so does a rounding that slides along a flat neighbor that stays. A chamfer that moved with a flat face takes an offset of its own. A picked face may merge with one on the same surface. Faces of several bodies take one step for each body. When Fusion doesn't give the picked faces, they're the ones that moved by the step's distance, as the bodies on either side of it in the timeline show. | It can't be told which faces moved. Without Fusion's list of picked faces: a face appears or vanishes, the change isn't one offset by the step's distance, or a linked design that wasn't opened. One step changes faces in several components. Another body touches the picked face, and no exported step names the face's body. In a linked design that wasn't opened, a freeform face, or a face whose place before the step can't be worked out. | Open linked designs, when tangent faces move too. |
| Move Face and other direct edits (`Feature`) | The faces show one offset, one straight move, or one turned flat face. A straight move of flat faces and cones along their axis can take one offset for each distance, when faces of different distances stand apart. A whole end of a body, with everything on it, can move along straight walls. | The move is anything else, or faces that touch move by different distances, such as the top of a post and its chamfer. | Open linked designs (for a linked part). |
| Delete (of faces) (`DeleteFaceFeature`) | The deleted faces can be read, and the gap heals. | Fusion doesn't give the deleted faces. | Open linked designs (for a linked part whose deleted faces are gone at its end). |
| Thicken (`ThickenFeature`) | Faces of one body, or whole surface bodies, get one thickness (one side or symmetric) with sharp corners. Two thicknesses, several picked faces, and Chain Selection need a new body that shows which faces and sides the step took. | Two different thicknesses go on a surface body. Such a step joins, cuts, or intersects. The picked faces are on several bodies. A solid body is thickened. The corners are rounded. | Open linked designs (for two thicknesses, several faces, and Chain Selection). |
| Split Face (`SplitFaceFeature`) | One plane, flat face, or straight sketch line cuts right across flat or cylindrical faces. All the curves of one sketch cut flat, cylindrical, or spherical faces along the sketch's normal. Faces of several bodies take one step for each body. | Any other tool, or other faces. A cut doesn't cross a face. Only some curves of the sketch are the tool. The curves, or their straight continuation, would cut where Fusion didn't. | Open linked designs (for a linked part). |
| Split Body (`SplitBodyFeature`) | A body is cut by a plane or flat face. A solid body is cut into two pieces by a round face, a surface body, an extended straight sketch line, or a sketch arc. Two or more solid bodies cut at once become one split each. [More](#split-body). | A solid body is the tool. A surface body of several faces, or a sphere, torus, or spline face, is extended. It then cuts past its edge. A sketch line isn't extended. A cut leaves more than three pieces of a body, or three pieces that aren't proven to match. Another sketch curve is the tool. | Open linked designs (for a tool other than a plane, and for several bodies). |
| Boundary Fill (`BoundaryFillFeature`) | It fills cells between solid bodies and planes at any angle. The cells become a new body, join a body, or are cut out of the tools they are in. | No body is among the tools, or one is a surface body. A join changes two bodies that stay apart. A cut changes a body that isn't a tool, or leaves it in separate pieces. No point inside a cell can be proven. | Open linked designs (for a join or a cut). |
| Move/Copy (`MoveFeature`) | Bodies move or turn. If Fusion has lost what the move refers to, the faces of the bodies have to show it. Flat faces move straight out, between faces that only change length. With Create Copy, the new bodies have to stand where the move puts them. [More](fusion-copied-bodies.md). | Create Copy is on for anything but bodies. Components are moved. The faces turn or are curved. | Open linked designs (for faces and copies). |
| Remove (`RemoveFeature`) | It removes bodies that an exported step names. | A body has no name that an earlier step gave it. | |
| Copy and Paste of a body (`CopyPasteBody`) | A solid body is pasted in place. From another component it arrives as a stored body. [More](fusion-copied-bodies.md). | It can't be told which body was copied. | Open linked designs (for a linked part). |
| Cut and Paste of a body (`CutPasteBody`) | Within one component the body gets its new name. In another component it's stored as finished shape. [More](fusion-copied-bodies.md). | The bodies before and after don't show which one moved. A surface comes from another component. | Open linked designs. |
| Rectangular Pattern (`RectangularPatternFeature`) | It repeats features or bodies, or all the faces of earlier features. A pattern of a Move that makes new bodies repeats the bodies that it moved. When it makes no new body, the Move itself is repeated, once for every instance after the first. This is tried for one Move that only translates, and kept only when the rebuilt part matches the finished bodies. It runs along a line, straight edge, or axis. It can be symmetric in one direction or both. Copies can be suppressed. [More](fusion-patterns.md). | Fusion doesn't show which copies are suppressed. Bodies and features are picked together. Only some faces of a feature are picked, unless the pattern of faces above matches. Components are patterned: [their copies come over as parts](#components). | Open linked designs (for a pattern of faces). |
| Circular Pattern (`CircularPatternFeature`) | It repeats features, bodies, or all the faces of earlier features, full, partial, or symmetric. Copies can be suppressed. | Fusion doesn't show where the copies are. Bodies and features are picked together. Only some faces of a feature are picked, unless the pattern of faces above matches. Components are patterned: [their copies come over as parts](#components). | Open linked designs (for a pattern of faces). |
| Pattern on Path (`PathPatternFeature`) | It repeats features or bodies along lines, arcs, circles, ellipses, splines, or edges that meet end to end. It goes one way or is symmetric. The copies keep their direction or turn with the path. [More](fusion-patterns.md#patterns-on-a-path). | Neither the length along the path nor Fusion's placement of the copies matches the faces after the step. Copies are suppressed, and the faces don't show which ones. Bodies and features are picked together. Faces are patterned. Components are patterned: [their copies come over as parts](#components). | |
| Mirror (`MirrorFeature`) | It mirrors bodies, features, both, or all the faces of earlier features across a flat face or plane. [More](fusion-patterns.md#mirrors). | Only some faces of a feature are picked. With both bodies and features, a feature makes a body, or the finished bodies don't show which is mirrored first. | Open linked designs (never for faces, or for bodies with features). |
| Patch (`PatchFeature`) | One flat closed loop of sketch curves or of edges of one body. It may be tangent to faces, or pass through inner curves or points, when the finished face is flat all the same. | The loop isn't flat: SolidCraft fits a surface of its own over such a loop, and it isn't known that Fusion's is the same. A tangent face, or an inner curve or point, bends the patch. The sketch has other curves inside the loop. The edges are on several bodies, or are mixed with sketch curves. | |
| Stitch (`StitchFeature`) | Two or more surface bodies that all meet. A closed result becomes a solid. | The surfaces don't all meet. They close, and Fusion keeps them a surface or joins the solid to another body. | |
| Trim (`TrimFeature`) | A plane, flat face, straight sketch line, sketch curve, or surface body cuts one surface body. A cut by the flat surface of an exported Offset follows that offset. | The tool is a solid body, a curved face of a larger body, or construction geometry. It is a surface body or sketch curve of another component. A flat face of a body trims a curved surface. A surface body or curve ends before the cut does. A curve would cut where Fusion didn't. | |
| Extend (`ExtendFeature`) | A natural extension of straight edges of flat faces, or of the round end of a cylinder. Edges that meet work on one flat face with straight edges and no hole, when they are aligned with the edges beside them. A tangent extension of one such edge works when the edges beside it are square to it. | A perpendicular extension. Edges that meet are free or on another surface. The edge beside an extended one isn't a single straight edge. A free edge has slanted edges beside it. A tangent extension has several edges. | |
| Offset (`OffsetFeature`) | Faces of one solid body become a surface body at a distance on either side, with the tangent faces that came along. The finished surface shows which side it is on. A copy at distance 0 may also be of a surface body. | A picked face is gone. Picked faces meet at a sharp edge. The surface isn't the picked faces at the step's distance, such as when Fusion trimmed it. A surface body is offset by a distance. The faces are in another component. | Open linked designs. |
| Base feature, imported body (`BaseFeature`) | Never: it has no steps. Its bodies come over as they are, and later steps stay editable. A base feature of loose curves comes over as sketch curves. | Always. | |
| Construction plane (`ConstructionPlane`) | Sketches on it keep their place. SolidCraft gets no plane object. | | |
| Flange (`FlangeFeature`) | A base flange with its thickness to one side. An edge flange on straight edges, with any width and [bend position](fusion-bend-positions.md), and with a distance for its height. [Every option](#flange-options). | The thickness is centered. The height goes to an object. A bend relief or [corner relief](fusion-corner-reliefs.md) that isn't supported. | |
| Contour flange (`ContourFlangeFeature`) | A sheet of its own along an open chain of lines and tangent arcs. The profile is on either face of the sheet or in its middle. Any width works. On the whole edge of a plain plate, a profile of lines becomes edge flanges. The faces of the finished sheet have to prove the side. [More](fusion-contour-flange.md). | It is built onto any other existing body. An arc meets a line at an angle. The finished faces fit no side. The step is suppressed. | Open linked designs (when later steps change the sheet). |
| Hem (`HemFeature`) | Not yet. | Always. It isn't proven how the size and position of a hem map. | |
| Bend (`BendFeature`) | Never. SolidCraft has no such step. | Always. | |
| Unfold (`UnfoldFeature`) | Never. | Always. | |
| Refold (`RefoldFeature`) | Never. | Always. | |
| Flat pattern (`FlatPatternFeature`) | Never. It doesn't change the part. | Always. | |
| Sheet metal rule change (`SheetMetalRuleFeature`) | Never. It changes earlier steps. | Always. | |
| New or inserted component (`Occurrence`) | Each placement comes over as a part where it stands. The placing itself isn't a step. | | |
| Joint (`Joint`) | See [Joints](#joints). | | |
| As-built Joint (`AsBuiltJoint`) | See [Joints](#joints). | | |
| Constraints between components (`AssemblyConstraintSet`) | Never. SolidCraft has nothing exact for them. The parts stay where they stand. | Always. | |

## Lost profiles

When a step has lost one of its sketch profiles, Fusion still shows the shape it made and marks the
step with a warning. The step is refused with Fusion's message, and the part is kept as finished
shape up to there. An extrude with straight sides is recognized by its side faces, in any language.
For a revolve, sweep, loft, or drafted or thin extrude, only Fusion's message says so, and it's
understood only when Fusion is set to English. In another language, such a step comes over with the
profiles that are left, so repair steps with a warning before you export.

When a lost extrude profile leaves only straight planar walls, a closed section of those walls on
one earlier exported sketch plane can be tried. The walls must stand square to that plane or show
the stated taper, and their section must close with the existing curve joining tolerance. Several
usable start planes are refused. A parallel target gives a distance through the usual target reader;
a tilted or curved target uses that reader without a volume proof from end faces. These readings
are only kept when the trial part matches Fusion. Curved walls, multiple outlines, and starts at
objects are not recovered this way.

## Failed steps

Fusion keeps a step that it couldn't make in the timeline and marks it with an error. The add-in compares
the part's bodies just before and just after such a step. The step is left out when these are the same:

- The names of the bodies, and whether each is a solid or a surface
- The volume, area, center of mass, and box of each body
- The number of faces, edges, and vertices of each body

If anything differs, or a body can't be read, the step is handled like any other. When it can't be
exported, the part starts from its shape just after it, and the export list says why the step wasn't left
out. That is also the case in a linked design that is only read in place, and for a step that changes
bodies of another component.

- A pattern or mirror that repeats a failed step is refused.
- A sketch, a construction plane, or a base feature that failed isn't left out this way, because the
  bodies don't show what it holds.
- A step with a warning isn't left out. Fusion still shows its shape.

## Draft

The add-in compares the faces just after the step with the planes and cones that its angle gives, and
refuses the step when one of them is something else.

- Both Fusion and SolidCraft's Draft turn a face by the angle. A face that leaned outward by
  3 degrees leans inward by 2 after a draft of 5 degrees. SolidCraft's pull direction then lies in the
  face. If a face leans by the angle itself in the end, the exported angle is the difference, with a
  note.
- A cylinder along the pull direction becomes a cone. It keeps its radius at the neutral plane or
  parting line.
- SolidCraft's Draft has one angle and never splits a face. A step with two sides, or with faces that
  need different angles, comes over as several steps. A pattern or mirror can repeat the drafts, but
  not a face split, so it's refused then.
- A parting line isn't exported as a line. The add-in takes it from where each finished face meets the
  face before it, and writes planes through it.

## Flange options

What the add-in reads of a flange, and what it writes in SolidCraft. T is the thickness, R the inner
bend radius, and a the bend angle. The rule is the sheet metal rule that is active just after the step.

A base flange becomes `sheet.flange` with `type` `base`, and its rule becomes `sheet.manage_rules`:

| Fusion's option | As the add-in reads it | SolidCraft | Exported? |
| --- | --- | --- | --- |
| Profiles | `definition.profiles` | `sketch`, `profiles` | Yes. |
| Orientation | `definition.orientation` | `flip` | Side one and side two. Centered is refused. |
| Body | the name of the one body in `bodies` | `body_name` | Yes. No body, several bodies, or a body without a name is refused. |
| Thickness, bend radius, K-factor | the rule's `thickness`, `bendRadius`, `kFactor` | the rule's `thickness`, `bend_radius`, `k_factor` | Yes. An override of the radius on a base flange is refused. |
| Miter gap | the rule's `gap` | the rule's `gap` | Yes. |
| Straight relief | the rule's `reliefShape` 0, `reliefWidth`, `reliefDepth` | the rule's `bend_relief_shape` `rectangular`, `relief_width`, `relief_depth` | Yes. Refused without both sizes. |

An edge flange becomes `sheet.flange` with `type` `edge`:

| Fusion's option | As the add-in reads it | SolidCraft | Exported? |
| --- | --- | --- | --- |
| Edges | `edgeDefinitions`, `edge` | `edges` | Yes. |
| Height | `extentType` 0, `distance` | `height` | Yes. A height up to an object is refused. |
| Height datum | `heightDatumType`: 0 inner faces, 1 outer faces, 2 tangent to bend | `height_from`: `inner`, `outer`, `tangent` | Yes. |
| Angle, flip | `angle`, `isFlipped` | `angle`, `flip` | Yes. |
| Bend radius | the rule's, or `bendRadiusOverride` | `radius` | Yes. |
| Bend position Inside | `bendPositionType` 2 | `position` `inside` | Yes. The bend starts (R + T) tan(a/2) inside the edge. |
| Start Edge | 3 | `outside` | Yes. It starts at the edge. |
| Outside | 1 | `material_outside` | Yes. It starts R tan(a/2) inside. |
| Tangent to Side | 4 | `tangent`, and below 90 degrees an `offset` of -(R + T)(1 - sin(a)) | Yes, when the bend that Fusion made starts R + T inside the edge. A bend of 180 degrees is refused. |
| Legacy | 0 | `material_outside` with an `offset` of -T / sin(a) | Yes, when the bend that Fusion made starts R tan(a/2) + T / sin(a) inside the edge. A bend of 180 degrees is refused. |
| Width: full edge | `widthType` 0 | no setbacks | Yes. |
| Width: symmetric, two-sided, two offsets | 1, 2, 3; measured on the bend that Fusion made | `start_setback`, `end_setback` | Yes. [Unequal setbacks](fusion-two-offsets-flange.md#which-end-is-the-start) only where smooth faces join the edge to a base flange. Refused where flange edges meet at a corner. |
| Widths that differ between the edges | the same | one `sheet.flange` for each width | Yes. No two of the edges may meet at a corner. |
| Bend relief Tear | `reliefShape` 1, or `bendReliefOverride` | `bend_relief_shape` `tear` | Yes. |
| Straight, beside a partial width | 0. The sizes are those of the rule or the override | `rectangular`; the sizes go on the rule of the sheet | Yes, with [these limits](fusion-two-offsets-flange.md#straight-relief-body-rule). Refused with bend position Tangent to Side or Legacy. |
| Straight, on a full edge | 0 | nothing is cut at a free corner | Only where the sheet ends with the edge. |
| Round | 2 | not proven | Only on a full edge where the sheet ends with the edge. |
| Corner relief trim-to-bend | `twoBendReliefShape` 3, placement 0 | `corner_relief_shape` `notch` | Yes. Only with bend position Inside or Start Edge. |
| Square and round corner relief | 1 and 0, placement 1 (Intersection) | `rectangular` and `round`, `corner_relief` | Yes. Only with bend position Inside and a height from the outer faces. The size of a square one is at least T + R. That of a round one is at least 2(T + R). |
| Tear and weld corner relief, other placements | 2, 4, 5, 6 | nothing that matches | [Refused](fusion-corner-reliefs.md). |
| Overrides of a corner relief | `twoBendCornerOverride`, `threeBendCornerOverride` | not proven | Refused. |
| Corners without a miter | `isMiteredCorners` | not proven | Refused where flange edges meet. |

A bend relief belongs to the whole flange in what the add-in reads. No separate one for each edge is
known.

## Full rounds

A full round takes the place of a whole wall. SolidCraft makes it from three flat faces, and the distance
between the two sides gives the radius, so the round follows the wall when its thickness changes.

- It needs SolidCraft 0.71 or newer. When SolidCraft refuses the full round that stands for two rounds,
  the export writes the two rounds instead.
- A flat slot floor between parallel flat walls is tried as two edge rounds with half the slot's width as
  radius. They are made together or one after the other. The floor needs four straight edges and has to be square to
  the walls. The faces at its ends have to be flat and square to the round. The step is kept when the
  finished round has that radius and place, and the part matches Fusion's finished shape. Other slots
  stay finished shape.
- A strip with split long edges, a notch, or slanted or curved ends can also be tried. The sides must
  still be flat and parallel, and the finished cylinder must prove the half-width round. Every straight
  edge piece bordering a side is picked for the edge-round alternative. Each strip in a step must be
  readable, and the reading is kept only when all rebuilt bodies match Fusion.
- SolidCraft can't repeat a full round. A full round that a pattern or mirror repeats makes that step stay
  finished shape. Two rounds that a later pattern or mirror repeats stay two rounds.
- When Fusion doesn't give the picked faces, the step stays finished shape. The export list then says what
  was missing.

## Fillets that SolidCraft refuses

When SolidCraft refuses a fillet with constant radii, the export first tries these other ways:

1. As two steps. The edges that go in come first, then those that stick out.
2. As one step for each edge set.

In a trial, two rounds that meet on a narrow wall can have another reading after the existing
tries, including the groups in pick order. When their radii together use up the wall, a full round
can stand for them if the finished cylinder proves it. Overlapping rounds can become a cut whose
profile follows their two exact circular arcs to the ridge. The cut goes exactly between the
original edge ends. The finished cylinders must share that straight ridge. The wall needs four
straight edges, flat parallel sides square to the wall, and flat ends square to the edges.
Other picked edges keep their radii in an ordinary fillet after the pair. Curved edges, tapered
walls, different end planes, and corners shared with another picked edge get no such reading.
For a convex and a concave edge on a low flat wall, a further trial reads the two axes from
the finished cylinders, never from a predicted position. Each cylinder must have its picked radius,
touch its own flat outer face, and touch the other cylinder, with exactly one matching pair for
every wall. The outer faces may be nonparallel, and the wall may lean. The wall must be
a single rectangular strip between two flat end planes square to the edges. The outer faces are flat.
They may be larger than the wall, and may have holes. Tangent points
must fit on the original outer faces. Exact line-circle intersections split the S-curve and the
old outline into closed profiles: a join and a cut on the pair's body, omitting regions with
next to no area. Several independent pairs and ordinary free edges can share one step; no new
offer is made for a shared picked edge or corner, for different ends, or when a cylinder is missing or not clear.
These new readings are never used on the first reading of the part.

A way is only kept when the finished bodies match Fusion's volume, area, and box. The report then names
the new steps and SolidCraft's reason. When no way works, the part goes on as for any
[other refused step](fusion-timeline-marker.md#a-step-that-solidcraft-refuses).

## Lost picks

Fusion sometimes doesn't give the edges or faces that a fillet, chamfer, or shell was made on. The
export then compares the faces of the part just before and just after the step. The step stays
editable when that comparison leaves only one answer, and a note in the export list says so.

- Fillet and chamfer: every sharp edge that is gone has a new face along it, and every new face
  belongs to such an edge or to a corner where such edges meet. The size is measured from the new
  face. If Fusion still states the size, the two have to agree. A rule fillet with one radius
  that lost its faces works the same way.
- Shell: every closed face has a wall of the stated thickness, and the opened ones have none.

The step is refused, with the reason, in these cases:

- A face is gone altogether. Edges on either side of it could then have been picked.
- An edge is gone without a face of its own, as when the rounds beside it use it up.
- A face beside a gone edge, or a wall of the shell, is freeform.
- Chamfers of different sizes in one step meet or are close to each other.
- The design is a linked one that wasn't opened, because its earlier shapes can't be read then.

## Joints

Rigid, revolute, slider, cylindrical, pin-slot, planar, and ball joints come over as joints, with
their limits when both a minimum and a maximum are set. A rest value doesn't come over, and neither
do the limits of a ball joint. Some are skipped, and the export list says why: a joint that Fusion
shows as failed, for example, or one whose position doesn't fit where its parts stand.
[First steps](fusion-assemblies-first-steps.md), and
[the details](fusion-assemblies.md#which-joint-becomes-which).

A rigid group comes over as rigid joints from one of its parts to each other one, so the parts are
held where they stand. A group can also hold the component it's in, or a subassembly without bodies of
its own. When a member can't be told, the others are still held, and a warning says what is missing.
[Details](fusion-assemblies.md#rigid-groups).

## Components

Each component is a part, and each placement of it shows that part where it stands. A part keeps
its own steps. A mirrored placement gets a mirrored copy of the part. Patterns and mirrors of
components come over as parts. You can't edit them as a pattern or mirror. Motion links
don't come over, and a warning names each. The same goes for contact sets, tangent relationships,
and a user coordinate system. What was
built on it keeps its place. A design without a timeline (direct modeling)
comes over as finished shape.

A step can use a sketch, face, or body of another component. It's read with both where they stood at
that step, so a captured position, a joint, or a move later in the timeline doesn't change it. When
a component was moved, or a joint turned, without a captured position, that isn't known, and the
step is refused by name. Capture or revert the position, and export again.

The same holds for an axis, direction, plane, or point that a step names in another component.
Examples are the axis of a revolve, the direction of a pattern, the plane of a mirror, and the
sketch point of a hole. It's moved into the step's part. A move along or about one that stands elsewhere is refused,
and so is a loft, rib, or web on a sketch of another component that no earlier step brought over. A
linked design that's only read in place is never rolled, so there a reference to another component
is refused.

## Linked designs

A linked part is read at the end of its own design's timeline. When that isn't enough for a step,
the part keeps its finished shape. The add-in offers to open the linked designs and read them like
any other. That is off unless you say Yes, because Fusion may recompute designs in memory. Save
your own changes first. [What to answer](fusion-linked-designs.md), and
[the details](fusion-assemblies.md#opening-a-linked-design).

## Colors

Each body gets the color and see-through setting that Fusion shows. A face with an appearance of its
own keeps its color too, up to 2,000 such faces for each body. A note names the faces whose color
can't be placed. Placements of one part with different colors get the most common one of the first
eight, and a note names the bodies. When those placements differ in how see-through they are, the part
keeps its own setting. Decals and canvases don't come over. [More about colors](fusion-colors.md).

An imported STEP file can give a design many appearances with the same internal ID, and so can
copies of one library appearance. Fusion's API can then name the wrong one for a part of a linked
design. For the bodies with such an appearance, the add-in has Fusion write a 3MF file into a
temporary folder, reads the colors on screen from it, and deletes it. That makes the export of such
a design longer. For a large assembly, writing that file can take many minutes. The progress dialog
says so just before, but it stands still until Fusion is done, and a click on **Cancel** takes effect
only then. A body that can't be found in that file with certainty gets its material's color, and a
note names it and says why. See-through settings still come from the API.

## While an export runs

A dialog says what the export is doing, such as "Reading steps: part 3 of 41". In a part with many
steps, it counts those too. The count stands still while Fusion works on one long step.

**Cancel** stops the export before the next step or part. The timeline marker, joints, and components
go back to where they were, unfinished files are deleted, and a message says that nothing was
exported. If something couldn't be put back, the message names it. While SolidCraft checks the
steps, Cancel takes effect when the check is done. After that, the design is only saved, and Cancel
does nothing more.

An export that a program starts, such as the [runner](../tools/fusion-runner/README.md), shows no
dialog. The runner writes the same lines to its log, with the seconds that each stage took.

## Hidden things

Hidden bodies, parts, and sketches come over and are hidden. When SolidCraft has no way to hide
one, it stays visible, and a note names it.

## Sketches

- **What comes over:** lines, arcs, circles, points, and construction geometry, on the sketch's
  plane. A sketch doesn't follow the face it was drawn on.
- **Constraints:** those that SolidCraft has with the same meaning come over. One that the others
  already give, that would move a curve, or that has no match is left out, and a note names or counts
  it. The curves always arrive where Fusion has them.
- **Dimensions:** lengths, angles, radii, and diameters come over. A dimension keeps its parameter's
  name if you gave it one, and its formula if that uses only parameters that come over. Otherwise it
  has the number. A driven dimension stays driven.
- **Projected, included, and intersected curves:** they are fixed at their place, with a note. They
  don't follow the edge or curve they came from.
- **Offsets and patterns:** an offset comes over as parallel lines and shared centers with its
  distance. The copies of a pattern keep their size, but not their spacing.
- **Parameters:** they come over with their formulas, and the sizes of steps and the dimensions of
  sketches follow them. See [Formulas](#formulas).
- **Splines, ellipses, and conics:** a whole ellipse and a conic come over as such, and every other
  one as an exact spline with control points. A spline keeps its fit points only when SolidCraft draws
  the same curve through them. One with two control points in one place gets one more knot, which leaves
  the curve as it is. One that SolidCraft can't hold, such as a closed (periodic) spline, is
  left out of the sketch, and a step that uses it stays finished shape.
- **Names:** SolidCraft drops a space at the start or end of a name. Names of bodies and steps come
  over without it. A second one of the same name gets a number, such as `Plate (2)`.
- **Center lines:** they stay center lines, unless one may bound a region.
- **Faces as a profile:** an extrude, revolve, sweep, or loft of a flat model face gets a sketch of
  its own with the outline of the face. Splines and ellipses in it are exact. The step stays finished
  shape when the outline doesn't close, or doesn't enclose the area that Fusion states for the face.
  It also does when a spline has unequal weights and can't be stated exactly at degree 2: SolidCraft
  holds unequal weights only there.
- **Picking regions:** a region is named by the curves around it. When another region has the same
  curves, or a line runs along one of them, it's picked by a point inside it.
- **Text:** an extrude or emboss of text gets the outlines of the letters. You can't edit it as
  text. Text used by any other step stays finished shape.
- **3D sketches:** lines, arcs, and free points come over as editable 3D curves. So does a spline
  with evenly spaced knots that Fusion states exactly. Circles, construction curves, and other
  splines are left out by name, and a step that needs one of them is refused. A sketch that Fusion
  calls 3D but that is flat comes over as a normal sketch. Constraints and dimensions of the 3D
  curves don't come over yet, and one note for each sketch says so.
- **Flat curves in a 3D sketch:** a sketch whose complete curves lie in one plane becomes a normal
  sketch, even when Fusion calls it 3D. It keeps the normal constraint and dimension reader. When a
  sketch mixes an outline on its own plane with spatial curves, that outline stays a normal sketch
  usable as a profile; a second row holds the spatial curves. Later paths resolve each curve to its
  own row. A moved or turned sketch carries both rows into the part's space.
- **Steps using 3D curves:** sweep paths and loft rails or center lines can use them. Every chain
  must meet end to end in order; a gap names both ends and their distances in millimeters. A loft
  chain crossing the two rows of a mixed sketch gets its own exact 3D row. A partial sweep can cut
  a spatial line or arc exactly, but a cut spatial spline is refused. A straight sweep guide rail
  can come from a 3D sketch under the same checks as a planar rail. Other spatial sweep rails are
  tried only in a second reading, keeping the existing refusal in the first reading; the entire
  rebuilt part must match Fusion before that trial can be kept.

## Formulas

A step size that uses a user parameter keeps its formula, such as `depth / 2`, so changing the
parameter in SolidCraft changes the step.

- **Assemblies:** all parts of a design share its parameters, so changing one changes every part, as in
  Fusion. A linked design keeps its own parameters, also when they are equal. Where a name is taken, it
  gets the name of its design as well, such as `wall_Bracket`.
- **Which sizes:** the distances, start, taper, and wall of an extrude; the angles of a revolve;
  the sizes of a fillet, chamfer, hole, shell, thicken, face offset, draft, scale, coil, emboss, rib,
  web, edge flange, or contour flange; the twist and end scale of a sweep; the length and offset of a
  thread; the distance of a surface extend; the tolerance of a stitch; the number, spacing, and angle
  of a pattern, also along a path.
- **Sketch planes:** a sketch on a plane that is offset from an origin plane by a formula moves with it.
  It stays where it is when a step measures from it to the model, as an extrude up to an object does,
  or revolves it about an axis outside the sketch.
- **Dimensions of other steps:** SolidCraft has no `d7`, so its own formula is written in its place.
- **When a size stays a number:** the export calculates each formula with SolidCraft's rules and
  compares it with Fusion's size. It keeps the number when they differ, when a number has no unit
  beside a length, when a function may mean something else in SolidCraft, when a name may, or when a part of
  the size was measured on the model, as with an extrude up to an object. One note for each part says
  how many sizes that are.
- **Two sizes that belong together:** the start and distance of an extrude follow together or not at
  all, and so do the two thicknesses of a thicken.
- **Number of copies:** it stays a number in a symmetric pattern, in one with suppressed copies, and
  along a path when Fusion states the whole extent. The spacing still follows.
- **Copies of a sketch:** when a step gets its own copy of a sketch, or a sketch the exporter draws for
  it, the copy stays where it is.
- **Tapered sweeps:** the end scale follows the taper angle. It doesn't follow the length of the path or the
  size of the profile.
- **What doesn't move along:** the curves of sketches, the places of holes, and the points by which
  later steps pick an edge or face. After a large change, check the steps that pick something on the
  changed face.

## Emboss

SolidCraft rolls a sketch onto a cylinder. Lengths around the wall are measured on the wall itself,
and the depth goes along the radius. The export lays the faces that Fusion made flat by that rule and
compares them with the sketch: the area, every corner, and a point on every edge. The volume has to
change by just as much. Otherwise the step is refused.

When Fusion moved or turned the sketch on the face, or when the sketch doesn't touch the cylinder,
SolidCraft gets a copy of the sketch at the right place. Change the copy there, not the first sketch.

## Ribs and webs

A rib or web on several sketches becomes one step for each sketch. The sides of the walls that Fusion
made, times the thickness, have to give the volume that the body gained. A piece that two crossing
walls share counts once. The faces also show the side that the thickness is on, the depth of a wall
with a free end, and how far an end stretches. Where SolidCraft has no setting for that, it gets a
copy of the sketch that is moved, or that has longer lines.

A rib or web on one sketch gets the same corrections when its walls are straight and can be checked.
When they can't, it comes over as Fusion states it, and the comparison of the finished part decides.

## After a pasted body

A copy lies exactly on its source. From then on, a step comes over only when it can name the body
it works on. [Details](fusion-copied-bodies.md).

## Sweep

SolidCraft's sweep has a twist, an end size, and guide rails. It has no taper angle and no way to stop part
way along a path. This is how the two compare:

| | SolidCraft | Fusion | Exported as |
|---|---|---|---|
| Twist | Degrees, right-handed along the direction of travel. It starts at the path's start and grows evenly with the length. At most four turns. | A total angle. Its direction isn't stated. | The twist that the end face and side edges show. When they can't be read or look the same both ways, Fusion's number comes over with a warning. |
| Taper | None. The end size scales the profile about the path, evenly with the length, from 0.01 to 100. | An angle that moves every side by the same distance. | The end size, where both are the same: a circle around a straight path, or straight sides that are all equally far from it. For sides at a distance `r` and a length `L`, it's `1 + L tan(angle) / r`. |
| Part of the path | None. A sweep follows its whole path. | A share for each side of the profile. | A path that is only that part, cut at its true length. Both sides are one path through the profile, so they make one body. |
| Profile part way along | The whole path is followed, and the twist, end size, and rails still start at the path's start. | Side one and side two start at the profile. | As above. With a twist, taper, or guide rail it's refused. |
| One guide rail | The profile's point where the rail starts stays on it. The profile is scaled both ways, or only stretched toward the rail. | Scale, stretch, or no scaling. | The rail with the fit that the end face shows, for a straight rail in one plane with a straight path. A profile that keeps its size while the rail moves away is refused. |
| Guide surface | None. | The profile keeps its angle to the surface. | Refused. |
| Orientation | Perpendicular turns the profile with the path by the least turn. Parallel only moves it. | The same two. | As it is. |

Fusion doesn't state in which direction an angle goes, or what a share is measured from. So the
export works out where each possible meaning would end, and takes the one that Fusion's own end faces
show. When none or several fit, a taper, a guide rail, and a part of a path are refused.

A path of several curves is cut in the curve where the sweep ends, and the other curves keep their
sketches. A closed path has no end faces, so a part of one is refused, and a twist around one comes
over with a warning. So does a twist whose path crosses the profile's plane more than once.

When the path misses the profile plane, existing readings still come first, including the whole-path
reading for a share of 1. If a straight end is
square to that plane and no farther away than the path's length, a trial can extend that end to
the plane and sweep the whole path. Another trial also continues the other straight end by the
share of the original length that `distanceOne` states beyond 1. A final trial moves an independent
copy of the profile along the end line to the path end. Shares from 1 to 2 are eligible; twists,
tapers, guide rails, two sides, and parallel orientation are outside these new readings. A curved
or slanted start and a gap longer than the path stay refused. An extension that would double back
is omitted. All these readings need the rebuilt part to match before they can be kept; matching
the removed volume alone is not proof.

## Split Body

Fusion's switch for an extended tool decides what cuts:

| Tool | Extended | Not extended |
|---|---|---|
| Cylinder or cone face | The whole surface. | The face as it is. |
| Sphere, torus, or spline face | The face as it is, when the pieces show that the cut stays on it. Otherwise refused. | The face as it is. |
| Surface body of one flat, cylinder, or cone face | The whole surface. | The body as it is. |
| Other surface bodies | The body as it is, when the pieces show that the cut stays on it. Otherwise refused. | The body as it is. |
| Straight sketch line | The plane through the line. | Refused. |
| Sketch arc | The arc and its tangents at both ends. | The arc as it is drawn. |

A construction plane, or a flat face that is extended, cuts along the whole plane. A flat face that isn't extended is written as its plane where the boxes of the pieces show that this cuts the same, and as the face itself where they don't. A tool that the split uses up is removed after it. A flat face of an exported Offset surface is always written as that face, so the split follows the offset.

When a plane cuts a body into three pieces, a point finds the piece that keeps the name. SolidCraft makes the other two in the order in which their material was built. Fusion doesn't state that order, so both are tried, and one is kept only when the rebuilt part matches.

A cut or intersect can leave separate pieces inside one body. When its lump count can be read just after the step, the pieces get unused names. A join with `touching: "one_body"` then puts them back into one body. If the very next step is a plane split that leaves three bodies from two such pieces, the pieces stay apart instead. Boxes relative to the plane and readable lump volumes identify the untouched piece. The two naming orders are tried; if the untouched piece is uncertain, up to four ways are tried. Each is kept only when the rebuilt part matches. Missing optional readings keep the earlier translation.

Offset Faces trials can include up to four selections, with fewer explicitly moved faces first.
Surviving offset surfaces and tangent edge neighbors suggest these selections; they do not
prove a split, a merge, or a consumed face. The first reading keeps its refusal, and a trial
is accepted only after every rebuilt body matches the finished shape.

Variable fillets along evaluable open curves can be tried in both directions, using length shares and, for a single edge, parameter shares when these differ. These sampled readings are never proof: they are kept only after the whole part matches. Tangent chains keep the existing completeness and smoothness checks.

A closed selection with a flat floor, straight walls (planar or cylindrical), and one flat mouth can be tried as a separate cut for a face pattern or mirror, including faces from a stored base shape. The first reading keeps its refusal. The extrusion seed cuts the original pocket again before its copies; this reading is kept only if SolidCraft builds every body to match. Threads and other changed faces retain their existing checks.

The same goes for a pocket whose floor, walls, and mouth are all round about one axis, such as a seat for a ball. Its walls can be cylinders, cones, spheres, and flat rings, and the separate cut is a revolution. A selected flat face that touches none of the other selected faces is left out.

A displaced tangent sweep cut can be tried when each line or arc has a side plane or
cylinder at the same offset from the path and at the profile’s distance. A missing
cap allows a straight continuation past the path end. This reading is kept only
when the rebuilt part matches the finished bodies.

When several chamfer edge sets can't be proven to leave each other's edges unchanged, they can
be tried as separate steps in definition order, including sets that share a vertex. This reading
is only kept when the rebuilt part matches the finished bodies. Unreadable sizes, sides, or edges
remain refused.

Matched flat faces moved by different distances or directions can be tried in up to three orders: outward offsets first, shortest moves first, and the original face order. Trimmed faces on unchanged surfaces are left alone. These readings are kept only when the rebuilt part matches every finished body.

