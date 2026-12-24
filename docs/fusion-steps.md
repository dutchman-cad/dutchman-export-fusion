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
- An extrude, revolve, sweep, or loft that lost one of its profiles in Fusion is refused. Repair it in
  Fusion and export again.
- "Open linked designs" in the last column is the question the add-in asks when a design has
  linked parts. Answer Yes to read those steps.

The exporter needs SolidCraft 0.62 or newer.

| Fusion step | Comes over editable when | Stays finished shape when | Needs |
| --- | --- | --- | --- |
| Extrude (`ExtrudeFeature`) | The profile is from one sketch, is sketch text, or is flat faces in one plane. It goes one side, two sides, symmetric, through all, or to an object, also with an offset. One side of two may end on a slanted or curved face. A through-all that adds material may end on the last such face of the model. A taper on a through-all, or on two sides that end on one side of the sketch, comes over when the side faces prove it. Open curves make a surface. If Fusion has lost the profile, a new body, join, or cut by one distance takes it from the end face. A join that Fusion left as a body of its own becomes a new body. A join or cut that Fusion couldn't make is skipped. | The profile is lost, and the end face doesn't prove what it was. A thin extrude has its wall to one side. Both sides end on slanted or curved faces. The last face that a through-all ends on isn't under the whole profile. The outline of a taper on a through-all, or on two sides that end on one side of the sketch, has a spline, or it closes on the way. A surface extrude has a taper or ends at an object. Fusion doesn't give the object it ends at, and no flat end over the whole profile, on a body of its own component, proves the distance. | Open linked designs (for a linked part that starts or ends at another component). |
| Revolve (`RevolveFeature`) | The profile is from one sketch, or is flat faces in one plane. The axis is a sketch line, or a straight edge or axis in the profile's plane. It turns by angles, a full turn, or up to a vertex, face, or construction plane. | It has an offset from its object. It meets a construction plane at more than one angle, or with a curved profile. A surface revolve crosses its axis or goes up to an object. | |
| Sweep (`SweepFeature`) | The path is sketch curves or model edges that a sketch can hold exactly. Orientation is Perpendicular or Parallel. Twist is up to 1440 degrees. | It has a taper angle, a guide rail, a guide surface, or covers only part of its path. The path is a 3D sketch or a curve that can't be held. | |
| Loft (`LoftFeature`) | It joins two or more sketch profiles or flat faces with free ends. It may have two or more guide rails, or one center line. An end may be tangent or have a direction, as described in [fusion-loft-ends.md](fusion-loft-ends.md). | A tangent or direction end leaves in another way than SolidCraft can. An end is smooth. It has one guide rail. It is closed, or makes a surface. | |
| Rib (`RibFeature`) | Its profile is curves from one sketch. | The profile is from several sketches or from something else. | |
| Web (`WebFeature`) | Its profile is curves from one sketch. | The profile is from several sketches or from something else. | |
| Emboss (`EmbossFeature`) | It goes onto one flat face that is parallel to the sketch. Both profiles and sketch text work. | The face is curved. There are several faces. The emboss is moved or turned on the face. | |
| Hole (`HoleFeature`) | Simple, counterbore, or countersink. Placed by sketch points, a point, edges, the center of a circle, or distances from straight edges (one or two). It goes a depth, through all, or to a flat face square to the hole. An ISO metric or Unified cosmetic thread keeps its size, class, and hand on the hole. For another standard, or a size SolidCraft doesn't know, a note says that only the diameter is kept. | The thread is modeled or taper tapped. The target face is slanted, or the hole has an offset from it. | Open linked designs (for a hole at the center of a circle or at distances from edges). |
| Thread (`ThreadFeature`) | A cosmetic thread. SolidCraft resizes the cylinder as Fusion did. The thread's name and class don't come over. | The thread is modeled. A partial thread covers several faces. | Open linked designs (for a linked part). |
| Box (`BoxFeature`) | Fusion shows all of its faces, or it is a new box that is square to the axes. | Its size and place can't be read from its faces. | Open linked designs (for a linked part). |
| Cylinder (`CylinderFeature`) | All of its faces are still complete just after the step. | A face of it is missing or cut. | Open linked designs (for a linked part). |
| Sphere (`SphereFeature`) | Its face is complete just after the step. | The face is cut. | Open linked designs (for a linked part). |
| Torus (`TorusFeature`) | It is a ring torus with its face complete. | The face is cut, or the ring closes its own hole. | Open linked designs (for a linked part). |
| Coil (`CoilFeature`) | Not today. Fusion doesn't give add-ins the settings of a coil. | Always. | |
| Press Pull (`PressPullFeature`) | Fusion says it made an offset, an extrude, or a fillet, and that step comes over. | Anything else. | |
| Fillet (`FilletFeature`) | A constant radius, a radius that changes along one open edge, or a radius that changes along a straight chain of edges between two flat faces, also with radii between the ends. Picked faces and features work with a plain constant radius. Corners with equal setbacks work. A rule fillet with one radius works. Where the rounds of a convex and a concave edge overlap on a flat wall, the step comes over as several steps in the order of the picks. A constant fillet that SolidCraft refuses, or that gives another shape after such a refusal, is tried again [in other ways](#fillets-that-solidcraft-refuses). When Fusion doesn't give the picked edges, they're worked out from the shape. [More](#lost-picks). | It is a G2, full round, chord length, or two-radius fillet. The tangency weight isn't 1. A changing radius runs along a chain with a curved edge, a closed chain, a chain that branches, or separate edges in one set. A curved edge has radii between its ends. The finished round doesn't show where the radii of a chain are. Two rounds overlap on a flat wall, and one of their edges meets another picked edge in a corner, or the first round uses up the whole wall. | Open linked designs (for picked faces, lost picks, and a changing radius along a chain). |
| Rule fillet (`RuleFilletFeature`) | Fusion lists the edges that the step rounds, and they pass the fillet rules above. | Fusion lists no edges. | |
| Chamfer (`ChamferFeature`) | Equal distance, two distances, or distance and angle. Several equal-distance sets work when they are well apart. A face can be picked with equal distance. A mitered corner has the same shape in both programs, and so has a default or blended one of two edges. Where three edges of one equal-distance set meet square to each other at a default corner, the small flat that Fusion makes there comes over as a corner cut of its own before the chamfer. The three edges have to be straight and longer than twice the distance. At any other default corner of three or more edges the flat is left out, and the report says so. When Fusion doesn't give the picked edges, they're worked out from the shape. [More](#lost-picks). | Sets touch or are very close. A blended corner joins three or more chamfered edges. The first distance can't be told which face it is on, such as between two faces that face up equally. | Open linked designs (for lost picks). |
| Shell (`ShellFeature`) | You removed at least one face, or the shape shows that none is removed. The wall goes inside, outside, or both with equal thickness. When Fusion doesn't give the removed faces, they're worked out from the shape. [More](#lost-picks). | The corners are rounded. The two thicknesses differ. An opened face runs smoothly into a face that stays, such as a flat top that goes over into a round. A picked face or body can't be read, and the shape doesn't prove what was removed. | Open linked designs (for lost picks). |
| Draft (`DraftFeature`) | A fixed plane, flat faces square to it, and one angle. | A parting line, a curved face, a face that splits, or different angles. | |
| Scale (`ScaleFeature`) | Bodies are scaled about a point by one factor, or by one for each axis. | Something other than a body is scaled, or no exported step names the body. | |
| Combine (`CombineFeature`) | Join, cut, or intersect of named bodies. Keep Tools may be on or off. A tool of another component arrives as a stored body. [More](fusion-combine.md). | New Component is on, or two bodies of one component have the same name. A tool is in a linked design. Fusion doesn't say which placement of a component the step uses. | Open linked designs (for a linked part with tools of another component). |
| Offset Face (`OffsetFacesFeature`) | Picked faces move by one distance. Faces tangent to them that moved too come along, and so does a rounding that slides along a flat neighbor that stays. A chamfer that moved with a flat face takes an offset of its own. A picked face may merge with one on the same surface. Faces of several bodies take one step for each body. When Fusion doesn't give the picked faces, they're the ones that moved by the step's distance, as the bodies on either side of it in the timeline show. | It can't be told which faces moved. Without Fusion's list of picked faces: a face appears or vanishes, the change isn't one offset by the step's distance, or a linked design that wasn't opened. One step changes faces in several components. Another body touches the picked face, and no exported step names the face's body. In a linked design that wasn't opened, a freeform face, or a face whose place before the step can't be worked out. | Open linked designs, when tangent faces move too. |
| Move Face and other direct edits (`Feature`) | The faces show one offset, one straight move, or one turned flat face. A straight move of flat faces and cones along their axis can take one offset for each distance, when faces of different distances stand apart. | The move is anything else, or faces that touch move by different distances, such as the top of a post and its chamfer. | Open linked designs (for a linked part). |
| Delete (of faces) (`DeleteFaceFeature`) | The deleted faces can be read, and the gap heals. | Fusion doesn't give the deleted faces. | |
| Thicken (`ThickenFeature`) | One face or whole surface bodies get one thickness (one side or symmetric) with sharp corners. | Several faces are picked one by one. Chain Selection is on. A solid body is thickened. The corners are rounded. | |
| Split Face (`SplitFaceFeature`) | One plane, flat face, or straight sketch line cuts right across flat faces of one body. | Any other tool, curved faces, several bodies, or a cut that doesn't cross a face. | Open linked designs (for a linked part). |
| Split Body (`SplitBodyFeature`) | A body is cut by a plane or flat face. A solid body is cut into two pieces by a round face, a surface body, an extended straight sketch line, or a sketch arc. Two or more solid bodies cut at once become one split each. [More](#split-body). | A solid body is the tool. A surface body of several faces, or a sphere, torus, or spline face, is extended. A sketch line isn't extended. A cut leaves more than two pieces of a body. Another sketch curve is the tool. | Open linked designs (for a tool other than a plane, and for several bodies). |
| Boundary Fill (`BoundaryFillFeature`) | It makes a new body from bodies and planes square to an axis. | It joins or cuts. A tool is slanted. No body is among the tools. | |
| Move/Copy (`MoveFeature`) | Bodies move or turn. If Fusion has lost what the move refers to, the faces of the bodies have to show it. Flat faces move straight out, between faces that only change length. | Create Copy is on. Components are moved. The faces turn or are curved. | Open linked designs (for faces). |
| Remove (`RemoveFeature`) | It removes bodies that an exported step names. | A body has no name that an earlier step gave it. | |
| Copy and Paste of a body (`CopyPasteBody`) | A solid body is pasted in place. From another component it arrives as a stored body. [More](fusion-copied-bodies.md). | It can't be told which body was copied. | Open linked designs (for a linked part). |
| Cut and Paste of a body (`CutPasteBody`) | Not yet. | Always. | |
| Rectangular Pattern (`RectangularPatternFeature`) | It repeats features or bodies, or all the faces of earlier features. It runs along a line, straight edge, or axis, symmetric in one direction. [More](fusion-patterns.md). | Copies are suppressed. Both directions would be symmetric. Components are patterned. Only some faces of a feature are picked. | Open linked designs (for a pattern of faces). |
| Circular Pattern (`CircularPatternFeature`) | It repeats features, bodies, or all the faces of earlier features, full, partial, or symmetric. Copies can be suppressed. | Fusion doesn't show where the copies are. Components are patterned. | Open linked designs (for a pattern of faces). |
| Pattern on Path (`PathPatternFeature`) | The path is one straight line, and the copies stay on it. | The path is curved or has several pieces. The pattern is symmetric. | |
| Mirror (`MirrorFeature`) | It mirrors bodies, features, or both across a flat face or plane. | It mirrors faces. With both bodies and features, the bodies are joined, the plane cuts a body, or a feature makes a body. | Open linked designs (for bodies with features). |
| Patch (`PatchFeature`) | One flat closed loop of sketch curves or of edges of one body. | The loop isn't flat, the patch is tangent to faces, or it passes through inner curves or points. | |
| Stitch (`StitchFeature`) | Two or more surface bodies that all meet. A closed result becomes a solid. | The surfaces don't all meet. | |
| Trim (`TrimFeature`) | A plane, flat face, or straight sketch line cuts one surface body. A sketch circle cuts a flat one. | Another tool, or a tool that ends on a curved surface. | |
| Extend (`ExtendFeature`) | A natural extension of straight edges of flat faces, or of the round end of a cylinder. | Tangent or perpendicular extension, or two edges that meet. | |
| Base feature, imported body (`BaseFeature`) | Never: it has no steps. Its bodies come over as they are, and later steps stay editable. A base feature of loose curves comes over as sketch curves. | Always. | |
| Construction plane (`ConstructionPlane`) | Sketches on it keep their place. SolidCraft gets no plane object. | | |
| Flange (`FlangeFeature`) | A base flange with its thickness to one side. An edge flange on straight full edges, or with two offsets, with a distance for its height. [More](fusion-two-offsets-flange.md). | The thickness is centered. The height goes to an object. The width is symmetric or two-sided. A [bend position](fusion-bend-positions.md), bend relief, or [corner relief](fusion-corner-reliefs.md) that isn't supported. | |
| Contour flange (`ContourFlangeFeature`) | Not yet. | Always. It isn't proven which side the sheet goes to. | |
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

When a step has lost one of its sketch profiles, Fusion still shows the shape it made and marks the
step with a warning. The step is refused with Fusion's message, and the part is kept as finished
shape up to there. An extrude with straight sides is recognized by its side faces, in any language.
For a revolve, sweep, loft, or drafted or thin extrude, only Fusion's message says so, and it's
understood only when Fusion is set to English. In another language, such a step comes over with the
profiles that are left, so repair steps with a warning before you export.

## Fillets that SolidCraft refuses

When SolidCraft refuses a fillet with constant radii, the export writes it in up to two other ways:

1. As two steps, first the edges that go in and then the edges that stick out.
2. As one step for each edge set.

A way is only kept when the finished bodies match Fusion's volume, area, and box. The report then names
the new steps and SolidCraft's reason. When no way works, the part goes on as for any other refused step.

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
their limits when both a minimum and a maximum are set. A rest value doesn't come over. Some are
skipped, and the export list says why: ball joints away from rest, for example, or a joint whose
position doesn't fit where its parts stand. [Details](fusion-assemblies.md#joints-inside-a-component).

A rigid group comes over as rigid joints from one of its parts to each other one, so the parts are
held where they stand. When a member can't be told, such as a mirrored part, or a subassembly whose
parts the group doesn't name, the group isn't exported. A warning says why.
[Details](fusion-assemblies.md#rigid-groups).

## Components

Each component is a part, and each placement of it shows that part where it stands. A part keeps
its own steps. A mirrored placement gets a mirrored copy of the part. Patterns and mirrors of
components come over as parts. You can't edit them as a pattern or mirror. Motion links
don't come over, and a warning names each. The same goes for a user coordinate system. What was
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
your own changes first. [Details](fusion-assemblies.md#opening-a-linked-design).

## Colors

Each body gets the color and see-through setting that Fusion shows. A face with an appearance of its
own keeps its color too, up to 2,000 such faces for each body. A note names the faces whose color
can't be placed. Placements of one part with different colors get the most common one. Decals and
canvases don't come over.

An imported STEP file can give a design many appearances with the same internal ID, and so can
copies of one library appearance. Fusion's API can then name the wrong one for a part of a linked
design. For the bodies with such an appearance, the add-in has Fusion write a 3MF file into a
temporary folder, reads the colors on screen from it, and deletes it. That makes the export of such
a design longer. For a large assembly it can take many minutes, and Fusion doesn't respond
meanwhile. A body that can't be found in that file with certainty gets its material's color,
and a note names it and says why. See-through settings still come from the API.

## Hidden things

Hidden bodies, parts, and sketches come over and are hidden. When SolidCraft has no way to hide
one, it stays visible, and a note names it.

## Sketches

- **What comes over:** lines, arcs, circles, points, and construction geometry, on the sketch's
  plane. A sketch doesn't follow the face it was drawn on.
- **Constraints and dimensions:** they don't come over. The curves arrive where Fusion has them,
  and nothing holds them.
- **Parameters:** they come over with their formulas. The steps use plain numbers, so changing a
  parameter doesn't change the shape.
- **Splines, ellipses, and conics:** they come over as exact splines. One that SolidCraft can't
  hold, such as a closed (periodic) spline, is left out of the sketch, and a step that uses it stays
  finished shape.
- **Picking regions:** a region is named by the curves around it. When another region has the same
  curves, or a line runs along one of them, it's picked by a point inside it.
- **Text:** an extrude or emboss of text gets the outlines of the letters. You can't edit it as
  text. Text used by any other step stays finished shape.
- **3D sketches:** they don't come over, and neither does a step that needs one.

## After a pasted body

A copy lies exactly on its source. From then on, a step comes over only when it can name the body
it works on. [Details](fusion-copied-bodies.md).

## Split Body

Fusion's switch for an extended tool decides what cuts:

| Tool | Extended | Not extended |
|---|---|---|
| Cylinder or cone face | The whole surface. | The face as it is. |
| Sphere, torus, or spline face | Refused. | The face as it is. |
| Surface body of one flat, cylinder, or cone face | The whole surface. | The body as it is. |
| Other surface bodies | Refused. | The body as it is. |
| Straight sketch line | The plane through the line. | Refused. |
| Sketch arc | The arc and its tangents at both ends. | The arc as it is drawn. |

A construction plane, or a flat face that is extended, cuts along the whole plane. A flat face that isn't extended is written as its plane where the boxes of the pieces show that this cuts the same, and as the face itself where they don't. A tool that the split uses up is removed after it.
