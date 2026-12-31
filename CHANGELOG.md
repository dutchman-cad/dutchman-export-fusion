# Changelog

All notable changes to this project are listed here.

## Unreleased

- Try a rectangular or circular pattern of selected faces with SolidCraft's own pattern of faces, after the existing readings. It also repeats only some faces of a step, and faces that no step made. A reading is kept only when every rebuilt body matches Fusion's.
- Try shared cuts at their timeline placements and up to eight receiving occurrences, and copy a reused sketch at its later place, keeping each reading only when every rebuilt body matches Fusion's.
- Try full rounds with other edge descriptions or nonsquare ends from their three flat faces, and then successive straight edge rounds 0.0005 mm under half the wall thickness after the existing readings, keeping them only when the rebuilt part matches.
- Try variable radius fillets along sampled curves with parameter positions inside each edge, both chain directions, and smooth radius changes, after the existing readings. Keep them only when every rebuilt body matches Fusion's.
- When one step of a part can't be exported, the steps before it now stay editable as well. What that step cut away or added comes as a fixed change. It is used only where the steps before it and the finished part both match Fusion; elsewhere the part begins behind that step, as before. The result window, the list you can copy, and the file with the steps that aren't editable now count editable, fixed, and lost steps separately. A fixed step stays where it is when you edit an earlier step, and SolidCraft may not say so.
- Make a fixed change of a step that SolidCraft refuses, or with which it gives another shape, without reading the part in Fusion once for each of them. A part that is read again brings its shape after every step. A part can have up to 32 fixed changes, 16 of them for steps that can't be exported.
- Try a sweep whose path misses its profile plane from the nearest path end, moving a square profile to that end or linking its plane to the end. Use flat start faces to order these readings after existing ones, and keep them only when every rebuilt body matches.
- Try close chamfer edges that need opposite reference faces in both group orders, then with tangent chains disabled in both orders, keeping a reading only when the rebuilt part matches Fusion.
- Compare the finished shape of an outdated linked part with what Fusion computes for it when it writes the shape, and say that the design has that shape. It counted as wrong.
- Say in the result window that a design is made for SolidCraft 0.78.0 or newer.
- When the time for reading parts again runs out, say how many steps weren't tried, and name them. **Time Limit...** in the Add-Ins panel can turn the limit off.
- Don't call a body wrong when SolidCraft agrees with Fusion's volume, area, and mesh, and only the center of mass that Fusion states is somewhere else. A second copy of a body in one component is compared with the center at its own place.
- Copy a Fusion sketch again for the next extrude when the one before it took its outline from the faces it left. The next one could get that outline instead of the sketch.
- Say in the progress window that Cancel keeps the result there is already, while parts are read again.
- Give a finished shape from Fusion a message of its own when only its volume differs, by at most 1 micrometer over its surface. Its center may be off by as much as that can cause, up to 0.005 mm. Such a body counts neither as matching nor as wrong, and the summary counts it separately. Before, it got the same warning as a wrong shape. A finished shape that is wrong is now named with its volume, area, and center.
- Pressing Return in **About Dutchman Export...** no longer switches the daily version check off. Only **No** changes that setting; **Yes**, **Cancel**, and Esc keep it.
- Pressing Return at the installers' question about a running Fusion now ends the installer. Before, it replaced the add-in in use.
- The add-in has its own icons and starts with Fusion. **About Dutchman Export...** shows the version, the license, and what leaves the computer. Both that window and the export tell people about a newer release; the daily question to GitHub can be switched off.
- Add a per-user Windows setup wizard and a Mac installer disk image beside the zips. The Mac program now runs on Intel Macs too.
- Say in the result window when the saved design has 400 steps or more. Such a design needs the SolidCraft version that saved it, or a newer one: an older one can lose steps.
- Try every radius that the new rounds of a part show, when a fillet stands in another component. Fusion then lists only the sets with edges there, so a second radius was left out, and the next step stopped at a sharp edge. Kept only when the rebuilt part matches.
- Read parts again after SolidCraft refused a step also in a design whose first check takes long. That may add 30 minutes, or three times the first check if that is more. Before, a check of more than 30 minutes left no time for it.
- Leave out the first sketch of an extrude whose outline is then taken from the faces it left. Both had one id, and the unused one was shown in the saved design although Fusion hides it.
- Give SolidCraft's error as the reason for a step, without its warnings. They were about other bodies and stood in front of the error.
- Name the pieces of a split also when Fusion can't tell which points lie outside a piece, by a point beside the other pieces' boxes. The split was refused, and the steps around it became a stored shape.
- Find each hole that a thread resized by its axis. When Fusion listed several holes in another order after the step, the thread was refused, and the steps before it became a stored shape.
- Try nearby straight sweep ends carried to the profile plane, with an optional straight continuation, then a profile moved to the path end. Keep existing readings first and accept trials only when the rebuilt part matches.
- Read shared rounds and equal-distance chamfers from their new faces and surviving neighbors, and try listed edges translated or mirrored onto another part after existing readings; identify unexplained faces and edges in refusals.
- Give each check of stored shapes a temporary folder of its own. An export could stop with "File exists" when a folder was left behind by an earlier one, or when two checks ran at once.
- Show a small difference from Fusion with enough decimals. The report said "0.57 mm3, not 0.57".
- Try face patterns of stepped holes with mouth chamfers and holes trimmed by curved tube walls, and keep their independent cuts available to patterns after a stored start. Kept only when every rebuilt body matches.
- Try whole-end face moves across split surfaces and walls of different heights as cut, move, fill, and join steps, and flat-face groups whose trimmed neighbors change. Kept only when the rebuilt body matches.
- Try lost through-cut profiles from closed plate rims, including round walls, islands, and separate openings, using the plate thickness. Keep the warning and accept only when the rebuilt part matches.
- Try a flat face offset that carries its chamfers beside nearby round walls when every face and the body measurements fit the move, with a cut, move, and join as another reading when a separating cut fits. Kept only when the rebuilt part matches.
- Try complete offset face readings when traveling rounds and a closing gap explain one or more vanished narrow faces. Keep them only when every rebuilt body matches.
- Compare an uncomputed step in each part before leaving it out, describe every refusing part without names, and try a missing extrude operation and profile from its new faces only when the rebuilt part matches.
- Read from the finished step which of two overlapping rounds Fusion built first. The order of the picks is mostly right, and where it isn't, the rounds were up to about 0.01 mm off.
- Round or chamfer the whole edge when SolidCraft has it in several pieces and Fusion in one, such as the rim of a recess that two extrudes cut. SolidCraft took just the piece that was picked, without a word, and the part was kept as a finished shape because it differed. Kept only when the rebuilt part matches.
- Give bodies and faces with picture appearances the picture's average color, with texture settings. A body whose picture can't be read is plain gray. Only pictures on this computer are read, never one that a design names on another computer. Both came out black.
- Make export refusals name affected steps or parts and explain the problem in plain words; identify suppressed face splits without blaming their tools.
- Try a thin extrude whose wall ends inside other material, when all its visible faces fit only one side. Kept only when the rebuilt part matches.
- Try a mirror of faces whose copy meets other faces of the part and is cut short there. Kept only when the rebuilt part matches.
- Try a Move that stands in another component and also moves bodies of this part, which Fusion doesn't list. The faces show in which component's space its matrix is stated. Kept only when the rebuilt part matches.
- Move a stored shape's single solid with its import to keep memory from growing with the square of the body count. Bodies with separate lumps keep their grouped moves.
- Keep separate pieces of a Combine cut or intersect together, and try their names separately before an immediate plane split into three bodies.
- Say which body a round or chamfer is on when another body has an edge at the same place, as where a tool is kept in the pocket that it cut. SolidCraft refused the step.
- Try a split by a plane that leaves three pieces. A point finds the piece that keeps the name, and the other two are named in both orders. Kept only when the rebuilt part matches.
- Write a drilled hole around a narrower one also as a turned cut, because its center isn't on a face any more.
- Try meeting face moves as grouped offsets in two opposite orders, with face points updated between rows. Kept only when the rebuilt part matches.
- Try an offset's named faces alone when a neighboring round or chamfer disappears, with matched neighbors as another reading. Kept only when every rebuilt body matches.
- Try the likely edges of a round or chamfer whose step stands in another component and doesn't name them, when no stricter reading fits. The new faces and the changed ones beside them show the edges. Kept only when the rebuilt part matches.
- Try a step that moved a flat face until it is flush with another face. The faces between them are gone after it, so it was refused before. Kept only when the rebuilt part matches.
- Try a sweep whose profile stands a bit before the start of its path. Fusion goes straight back to the profile and measures the length from there, which the plane of the end face shows. Kept only when the rebuilt part matches.
- Measure shared bodies afresh around the steps of a part, each in the space of its own component. A name or a revision mark that Fusion uses twice can no longer hide a change.
- Account for every attempted reading in the saved model, check JSON, and part summary. That covers refused and unreached readings too.
- Follow a path in a 3D sketch in a design with several parts. SolidCraft stopped at such a sweep, because the path still named the sketch as it was called in its own part.
- Read what a Move did from its own step when a pattern repeats it, because Fusion no longer gives that behind the step.
- Export 3D sketches as editable 3D sketches when SolidCraft can hold their curves exactly, and with them the sweeps and lofts that follow them. A flat outline in such a sketch stays usable as a profile. Curves that can't be exact are named. Constraints and dimensions of a 3D sketch don't come over yet.
- Recover a new body's missing name when a later step uses it, including an unambiguous rename, so consumed bodies keep their editable steps.
- When a second reading of a part's uncertain steps can't be used, the report names the step that stopped it, and why.
- Try straight rounds that meet on a narrow wall as a full round or an exact arc-profile cut, after the existing fillet tries, only when the finished faces show that shape and the rebuilt part matches.
- Follow tangent neighbors through face offsets that split, merge, or use up faces, and try up to three distinct selections when the remaining matches are uncertain.
- Try a rectangular pattern of one Move that translates bodies without copying them as repeated translations when it makes no new body, keeping it only when the rebuilt part matches the finished bodies.
- Compare an imported solid that has an edge without a curve with a fine mesh as well. Fusion states a wrong volume for some of them, and the report then called a right shape wrong.
- Try a pattern whose picked faces are the walls of whole round holes. The holes are cut once more and repeated, and the pattern stays editable when the rebuilt part matches Fusion's. Before, it was refused because only some faces of the step that made the holes were picked.
- Write a simple hole as a turned cut when its mouth crosses the edge of the part and SolidCraft finds no face to drill on there. Kept only when the rebuilt part matches.
- Keep a fillet or chamfer whose edge SolidCraft has in several pieces. It is written once more with its tangent chain, and kept only when the rebuilt part matches.
- Give a body with a picture as its appearance the color of its material, when the material has a plain color. A body whose material is a picture itself, such as oak, still comes out black.
- Try the measured S-curve of convex and concave rounds on a low wall as exact joins and cuts, after the existing fillet tries, only when every cylinder pair is proven and the rebuilt bodies match.
- Tell two new bodies apart when Fusion gives both the same name, because one was joined to the other later. The step that joins them was refused before.
- Add a recorded-timeline comparison tool to locate the first differing body state or refused editable step in each part.

- Save designs whose bodies or steps have names that begin or end in a space. SolidCraft drops such a space, so a later step didn't find the name, and no design was saved. If two names would be the same without it, one gets a number.
- Always save the design when SolidCraft refuses to hide something, to color a body, or to add a joint. That command is left out, with a note. One such command stopped the whole design from being saved.
- Export a region where two sketch lines that continue each other make one straight side. Fusion gives that side as one piece, and the step was refused because no single line holds it.
- Keep the right commands when the design has hidden parts and a color, a thread label, or a constraint was left out. Another command near the end, such as a joint, could get lost in the saved design.
- Write splines with two control points in one place, by adding a knot between them. SolidCraft refused them, and the design with them.
- Try a variable radius fillet whose edges Fusion lists as one tangent chain, even when a free curve among them ends a little beside the next edge. It was refused as a corner.
- Leave out the first direction of a rectangular pattern when it has one instance and no length. SolidCraft refused it.
- Keep more steps of a part that starts from an imported or stored shape. When SolidCraft refuses one of them, the part is tried again with a finer accuracy stated in the shape's file, because Fusion states the same coarse one for every shape. It stays only when SolidCraft gets further with it and builds Fusion's body.
- Export a pattern of a Move as a pattern of the bodies that it moved, when Fusion makes new bodies with it. Later steps on the copies find them now. When Fusion makes none, the part is kept as a finished shape.
- Export a step that moves a whole end of a body along straight walls. Everything on that end goes along. The step becomes a cut, a move, and a join, and that only happens when all faces before and after the step show it.
- Export a contour flange that goes on from the whole edge of a plain plate as edge flanges with the sizes of its profile. Every face of the finished sheet has to match. A later change of its sketch doesn't change them, and a note says so.
- Try a pattern or mirror of the faces of a pocket that is round about one axis, such as a seat for a ball, by cutting the pocket once more as a revolution. A straight pocket already gets such a cut. A flat face that was selected with the pocket and touches none of its faces is left out.
- Try a fillet on both edges of a step that is lower than the radius. Fusion makes an S of two rounds there, SolidCraft another one. The S is built from a sketch with the two rounds of the finished part, and kept only when the rebuilt part matches Fusion's.
- Try that S also where the face in front of the step or behind it is larger than the step, such as a mounting plate.
- Refuse a contour flange whose sheet metal rule SolidCraft doesn't take, with the reason: a bend radius of zero, or a gap under 0.01 mm.
- Say what stopped a variable radius fillet along free curves from being tried. The note only gave the general reason.
- Write sketch points without the last digits of calculation noise. Two lines on top of each other could differ by less than a millionth of a millimeter, and SolidCraft then found no profile between them.
- Let hinge, slider, cylindrical, and pin-slot joints about X or Y move when they have an offset. The part swings around the origin of the other side, as in Fusion. They came over held in place.
- Finish the full record of a part with many linked sketches. Sketches that aren't there yet at a step are read once and flat.
- Write a thicken to both sides as thick as the body that Fusion made. It came out half as thick, so the part was kept as a finished shape.
- Try readable chamfer edge sets in definition order when their separation is unproven, keeping them only when the rebuilt part matches.
- Store a pasted solid that differs from its source as a finished shape. Later steps stay editable, and a note says that the copy no longer follows its source.
- Prove shared occurrence placements for sketches and pattern directions, and try up to six distinct sketch placements against the finished part.
- Try tangent lofts whose sections are bounded by pieces of longer sketch curves, keeping them only when the rebuilt part matches.
- Keep a step whose new body has the name of another body. The body gets a numbered name until its own is free.
- Try full rounds on strips with split edges, notches, or nonsquare ends, keeping them only when the rebuilt part matches.
- Keep a hole editable when Fusion doesn't give its position: it is read from the faces that the hole made. When they don't prove it fully, it is only kept when the rebuilt part matches.
- Try a sweep along model edges whose cut runs out of the material, so that an end face is missing. Its side faces show the path. It is only kept when the rebuilt part matches.
- Try to rebuild an extrude that Fusion never computed in the other part that it changes. The part's new walls and end faces show its length, for profiles of lines, arcs, and circles. It is only kept when the rebuilt part matches.
- Leave a step that Fusion never computed, or that failed there, out of a part whose bodies it doesn't change, also when it changes another part's. The part it stands in lost all the steps before it.
- Offer checked trial readings of variable fillets along sampled curves.
- Measure a hole with a depth from the face it starts on when its sketch point lies in the air before the part. The hole no longer comes out too deep.
- Keep disconnected flat surface offset groups editable with unique area and center matches and separate body names.
- Give shared threads and asymmetric chamfers to each part whose cylinders or edges they change.
- Try a closed straight pocket or blind hole selected from a stored shape or a larger step as a separate extrusion seed for a face pattern or mirror. Keep it only when the rebuilt part matches.
- Try an uncertain face offset beside chamfers or rounds in more than one way, including when a nearby hole prevents proving the intermediate shape. Keep a reading only when the part it builds matches the finished shape.
- Try a lost extrude profile from a closed section of its straight planar walls. This also works for a cut through everything or an end at an object; keep it only when the trial part matches the finished shape.
- Pick sketch profiles away from their borders and holes when their existing point is too close or outside, and report regions too narrow for a safe point.
- Try the edges of a fillet on another part from its new round faces and stated radius, keeping the original refusal until the rebuilt part matches.
- Try up to four Offset Faces selections when tangent neighbors split or merge. Each trial must rebuild every body to match the finished shape.
- Try a mirror whose selections or plane Fusion no longer gives: the bodies before and after the step show them. It is only kept when the part it builds matches Fusion's finished shape.
- Retry disposable step probes with target bodies, surface inputs, rule discovery, timeline editing, owner contexts, and verified thread hands.

- Add a disposable-design Fusion script that records joint and design data questions, member errors, and unproven exporter assumptions.

- Try a full round fillet on the flat floor of a slot as two rounds of half the slot's width. It is only kept when the finished step has that round and the part it builds matches Fusion's finished shape.
- Try a sweep whose flat path doesn't touch its profile, with the path moved to where the finished end faces show it. A mirror of faces also follows several offsets in a row, and an offset that is exported as several steps. Both are only kept when the part they build matches Fusion's finished shape.
- Try a fillet whose rounds overlap on a low wall and use it up, or meet in a corner, in more than one way: all edges at once, in the order in which they were picked, and one pick at a time. A way is only kept when the part it builds matches Fusion's finished shape. Until now such a fillet was refused.
- Keep a chamfer with two distances editable when its longer side changes from one face to the other along the edges. It becomes two chamfers. Where the change is at a corner, the two steps are only kept when the part they build matches Fusion's finished shape.
- Keep a thin wall or groove along open sketch lines editable, also when it runs along several lines that don't touch. A thickness or depth that Fusion doesn't give is measured on the finished step's faces. Such a step was refused because its profile "is a Path".
- Leave out a step that Fusion never computed when it changes no body of the part, as is done for a step that failed. Fusion gives almost nothing of such a step. It couldn't be exported, and that cost the part all the steps before it.
- Don't call a body with spline faces different when the area or the center of mass that Fusion states is imprecise too. The two fine meshes that already confirm such a body's volume now also confirm these. A lead screw nut read as wrong because Fusion places its center of mass 0.03 mm beside where it is.
- Keep the parameters of two designs apart, even when they are equal. Two linked designs that both had `L = 40 mm` shared one parameter, so changing it changed the parts of both. The second one gets the name of its design as well, such as `L_Bracket`. Parts of one design still share theirs.
- Name the body in every step that picks a face: deleted, offset, and moved faces, shells, drafts, and split faces. A flange and a hem name their sheet, and other parts stand out of the way while an extrude ends at a face. Where two bodies or parts touched, SolidCraft changed the first one, and only a warning said so. The check against Fusion's shape found that, but the part then lost its steps, and an export without SolidCraft installed wasn't checked.
- Keep a cut editable whose second side has a negative distance next to a through-all, when the cut runs from that distance across its sketch. The finished step's side faces and points inside its profile both have to show it.
- Keep an extrude editable when a line of its sketch ends inside the region. Fusion lists such a line, and a hole that it leads to, with the outline, and the step was refused because "a curve is missing".
- Allow a part that was switched to its finished shape the same small difference in area, 0.1%, as one that is finished shape from the start. The limit was ten times tighter for it, so such a part could read as wrong.
- Describe every step that couldn't stay editable in a file of its own, `<design>.steps-to-report.json`: its settings, the picked faces, edges, and profiles as geometry, and what it did to the bodies. You get it without SolidCraft installed too. The file holds no names, texts, or paths of the design, and nothing is sent by itself.
- Try a move of a flat face that takes the chamfers or rounds beside it along, such as a screw made shorter. SolidCraft moves one face at a time, so the part gets three steps: the chamfers and rounds are deleted, the face moves, and they come back on its new edges. Two steps are enough when the move cuts them off anyway.
- Keep a cut editable that goes through several parts which don't stand together, and deleted faces of several parts. Each part gets its own step, with the sketch moved to where the part stood.
- Try the uncertain steps of large parts too. The try had five minutes at most, and a part that takes longer than that to read could never finish one. It now gets up to three times what the first reading took, and 30 minutes at most.
- Try steps that Fusion says too little about to be certain of them. The part is read once more with the most likely step, SolidCraft builds it, and the step is only kept when every body matches Fusion's in volume, area, place, and box, and SolidCraft measures no more than 0.003 mm between its surface and Fusion's finished shape. Surface bodies are compared by area and box only. That covers moved faces, offsets of faces that end at a chamfer, fillets with changing radii, rounds that overlap, rounds in several parts, and surface offsets across a sharp edge. It also covers a pattern or mirror of single faces of a step, a mirror of faces that an offset moved, and a revolve whose axis lies beside the plane of its profile. When SolidCraft refuses an earlier step of such a part, it is read again from behind that step, and the report names the step and the reason.
- Compare a surface body only with its own shape when SolidCraft can't read another one of the part. The report named a wrong surface before. A surface of a finished shape may be off by 0.1% in area only when its box was compared.
- Keep a sweep that is set to more than its whole path, when its end faces show where it stops.
- Give a part its steps back when Fusion lists the same bodies in another order the second time.
- Keep a move editable that takes bodies of several components along. Each part gets the move of its own bodies, and only when they stand where that move puts them. A part whose body moved although Fusion doesn't list it keeps its finished shape.
- Keep a move editable when it names a point, an axis, or an edge of another component that stands elsewhere. Where the moved bodies stand after the step shows in which component's space Fusion states the move, and every face has to be there. Such a move cost its part all the steps up to it.
- Never delete a folder that the export didn't make. A folder of yours was deleted when it was beside the design and had the design's name with `.solidcraft.json.checked` at the end. The export takes the next free name now when a file or folder begins with the name of its script.
- Keep the bodies of a component whose name is a plain number, such as `0`, in that component. SolidCraft took the name for an id, so its bodies landed in another component or in the design itself. It's called `0 (2)` in SolidCraft now.
- Count a finished shape from Fusion as right when only its area is off, by up to 0.1%, and say so in a note. The two programs measure threads and other free-form faces a little differently, so two kinds of screws made a whole design read as "doesn't match". A body with steps still has to have the area within 0.01%.
- Export a through-all cut in the middle of a body when Fusion doesn't say which way it goes. The side faces of the finished step now show the way, and points inside the profile have to show the same. A cut whose second side goes the same way as its through-all is exported on the same proof. Both were refused.
- Export a chamfer with two distances, or a distance and an angle, when its edges need the first size on different sides. Edges that are well apart become two steps, and several sets of any kind become one step each. Such a step was refused, with every step before it. An upright edge comes over when both sizes are the same, or when it goes on smoothly into another edge of the step. The finished chamfer in Fusion now has to show the sizes on the right faces, because swapped sizes can have the same volume and area. An edge whose faces change places along it, such as the rim of a hole through a wall, is refused now, since the sizes could come out swapped.
- Export a full round fillet as SolidCraft's full round, when it's on a flat wall between two parallel sides and Fusion gives its faces. Two rounds that use up the wall between them are exported as a full round of that wall. The finished step in Fusion has to show the round in the middle of the wall. When another edge of the step meets two such rounds in a corner, the step is now refused, with the place. A full round needs SolidCraft 0.71 or newer.
- Export thin extrudes with the wall on one side of the profile, and thin extrudes along open curves. The side faces of the finished step show which side it is, and a step whose faces don't show it is still refused with what was found. An open curve was refused before as "a surface", although it makes a wall.
- Say about twenty notes in plainer words. A suppressed split of faces no longer blames its splitting tool.
- Don't call a body with spline faces different when only the volume that Fusion states is imprecise. Fusion can be off by up to about 0.07% there, so a right part could lose its steps. The add-in now measures such a body on two fine meshes as well. The body counts as right when SolidCraft has the volume of the mesh, the mesh is within 0.1% of Fusion's volume, and area, center of mass, and box pass as before. A note says so.
- Leave out a step that failed in Fusion when it changes no body of the part, and name it in the export list. The steps before and after it stay editable. Such a step cost the part all the steps before it. The bodies just before and just after the step have to be the same.
- Keep the later steps of a part also when SolidCraft refuses a step that no second version was read for. Once the check is done, the add-in asks Fusion for just these parts again, without the refused step, and checks the design once more, up to eight times in all. The new result is only used when every body that was right stays right and more steps are editable. Before, the whole part came over as finished shape.
- The page of messages explains every text that the exporter can show now, and no longer lists those it doesn't have. The guide to the steps says again what comes over editable, such as the objects an extrude can end at and the fillets, patterns, and surface steps that stay finished shape.
- Keep the later steps of a part when SolidCraft refuses one of its fillets, chamfers, shells, deleted faces, or combines. Only an offset or moved face had such a second version of the part before, and any other refusal cost all the steps behind it. Reading the versions of a part takes at most four times as long as its steps did, and never more than five minutes. When SolidCraft can't tell an edge because its body has a corner in the middle of it, the edge is given by another point first.
- Export a part with thousands of loose surfaces in less time and memory. Up to 500 of them share one STEP file now, and each is still checked against its name, place, area, and box in Fusion. Each had a file of its own before. Fusion needed many minutes for them, SolidCraft many gigabytes. With more than 1,500 single files left, or when SolidCraft takes three quarters of the computer's memory, the export writes the script, builds no design, and says why.
- Write the parameters of a design once, not once for every part. Each part of an assembly brought its own copy, such as `wall__component_12`, so changing one changed only that part, and a large design got thousands of them. All parts use the same parameter now, as in Fusion. When a linked design has another parameter with the same name, that one gets the name of its design as well, such as `wall_Bracket`. A note about a parameter is given once, too.
- Extruded text now lies on the side where Fusion has it. For some texts Fusion states the other side, so the letters were cut into empty space beside the part. The end faces of the finished step now show the side.
- Leave out a joint whose two sides are on one component, and say so. Fusion allows one, but SolidCraft refused the whole design for it.
- Say it when a later copy of a part has another color. Only the first eight copies were read, so a ninth in another color changed its color without a note. All copies count now for the color that the part gets.
- Go on with the export when Fusion can't read the bodies of one component at the end of the timeline. The whole export stopped there.
- Name a part that a model file places under another part, and refuse a model whose timeline isn't a list. Both were lost without a word. The add-in writes neither.
- Compare large assemblies with Fusion in less time. Each part with steps of its own is first built alone, several at the same time, so a step, color, or thread that SolidCraft refuses costs a build of that part and no longer one of the whole design. The whole design is still built and compared at the end, and the result stays the same. A part that a joint holds, or that uses something of another part, is still checked with the whole design only.
- Compare a linked part with what was on screen before the export. Fusion can compute a linked body anew when the export first moves the timeline, and the part's finished shape could still be the one from before, so the report warned of a difference that wasn't there. A shape that really changed is still reported. A note now names each body that Fusion changed, and by how much. A part whose steps can't be read at all is compared with Fusion too, instead of being called an extra body.
- Export Offset Surface as an editable step, when the finished surface in Fusion proves on which side of the picked faces it is and which tangent faces came along. A Split Body, Trim, or Extrude that uses the surface afterward follows it when the distance changes. Such a step was refused before, so the part was kept as finished shape.
- Export a loft with a tangent or direction end also between flat sections at an angle to each other. The end may lean if one angle and strength of SolidCraft's loft give all of its walls. The finished loft in Fusion still has to prove it at points all over its walls. Where Fusion joins other corners than SolidCraft would, a loft with straight-sided sections now gets connectors at its corners. When that can't be stated, the step is refused with the pair of corners that differs. The same check now holds for plain ends between such sections at an angle, which were exported without it.
- Export a draft of a face that leaned already. Fusion turns the face by the angle, but the add-in expected it to lean by the angle in the end, so it refused the step.
- Export a Pattern on Path whose copies turn along an arc or a circle, or that starts partway along its path. Fusion turns a copy about the point of the path nearest to the original, and measures the distance from the path's beginning, so these were refused. Each turned copy is a step of its own then.
- Show what an export is doing in a dialog that counts the parts and steps and says when Fusion will take minutes to write the colors. Fusion showed nothing before, so a long export looked like a crash. Cancel stops between two steps, puts the timeline back, and deletes unfinished files. When Fusion computed a body anew in between, the message names it. The runner shows no dialog and writes the same lines to its log, with the seconds of each stage.
- Export more corners, and more fillets that SolidCraft refuses. The small flat where three equal, square chamfers meet at Fusion's default corner comes over as a corner cut before the chamfer, and a blended corner of two edges is exported. A refused fillet with constant radii is tried as two steps, the edges that go in before those that stick out, and then as one step for each edge set. Such a way only counts when the finished bodies match Fusion's. A shell that opens a face running smoothly into its neighbor is now refused with that reason, because SolidCraft makes another shape there.
- Count a part that goes on after a step SolidCraft refused as stored geometry in the result window. It was counted as skipped.
- Add `scripts/step-facts.py` for people who work on the exporter. It draws a small part for each open question about Fusion, reads what Fusion says, and writes the answers to one file. It changes nothing in an export.
- Count a part that the comparison with Fusion brought over as finished shape in the result window. The window said "0 kept as stored geometry" for it. A note about a chamfer corner is no longer counted as a skipped step, because the step is exported.
- Keep the steps of a part whose sketch holds a spline or an ellipse together with a free point. SolidCraft refused such a sketch because of a name used twice, and the whole part came over as a finished shape. A Patch over one closed sketch curve can be read now too.
- Export more surface steps as editable steps: a Boundary Fill that joins or cuts, or has slanted planes; a Trim by a surface body or a sketch curve; a Split Face on cylinders, on several bodies, or along the curves of a sketch; an Extend of edges that meet or that is tangent; a Patch that is tangent or has inner curves but stays flat; and a Split Body by an extended sphere, torus, or spline face that cuts no farther than its edge. Each one is compared with what Fusion left, and refused with the reason when that doesn't show the same cut.
- Export a Pattern on Path along arcs, circles, ellipses, splines, edges, and several pieces, also when it's symmetric, its copies turn with the path, or some are suppressed. Export a mirror of all the faces of earlier features, a rectangular pattern that is symmetric in both directions, and a mirror of bodies and features whose finished bodies show which is mirrored first. Each was refused. They still are when Fusion's result doesn't prove the exported one.
- Export a Move/Copy with Create Copy on, a pasted body, a Thicken with two thicknesses, with Chain Selection, or of several picked faces, and rectangular patterns with suppressed copies. They were all refused. The bodies or faces that Fusion shows just before and after the step have to prove the result, otherwise the step is still refused, with the reason.
- Export a draft of faces that lean already, cylinders, cones, and tangent faces. It may start from a parting line, or have two sides with an angle each. Such a draft was refused. A face with two sides becomes a face split and a draft for each side. Each finished face has to be exactly the plane or cone that the angle gives, or the step is refused and the face named.
- Export a sweep over a part of its path, with a taper, or with one straight guide rail, when Fusion's end faces show how it was measured. These sweeps were refused. A taper needs a straight path with a circle around it, or straight sides that are all equally far from it. The direction of a twist is now checked too: a twist that can't be checked gets a warning, and one that would start in the wrong place is refused.
- Export an Emboss on a cylinder or in a bore. It may be moved and turned on its face, and it may be on several faces in one plane or on one cylinder. Also export a Rib or Web on straight lines of several sketches, as one step for each. Such steps were refused, and still are when the faces and the volume in Fusion don't prove the same shape.
- Keep the size, class, hand, and length of an ISO metric or Unified cosmetic thread, as a cosmetic thread beside the step that sizes its cylinder. Only the size of the cylinder came over. A partial thread on several faces of one radius is now exported too, and the refusal of a modeled thread names its size and class.
- Export a rigid group that holds the component it's in, a mirrored part, or a subassembly without naming every part inside it. Such a group was refused. A joint on a subassembly without bodies of its own now goes to a part that a rigid group holds to it. A warning names each part that a group leaves loose.
- Export a step whose profile is a flat model face when an edge of the face is a spline, an ellipse, or a part of one. It was refused, and a sweep or a loft took no model face at all. The curves are exact, they have to close, and they have to enclose the area that Fusion states for the face, or the step is refused with the difference. This also applies now to faces with only lines and arcs.
- Export more edge flanges: symmetric and two-sided widths, widths that differ between the edges, two different offsets on the far edge of another flange, the bend position Tangent to Side, the bend position Legacy, a Straight bend relief with a size of its own, and a square corner relief. They were refused. The width and the bend position are checked against the bend that Fusion made. A table lists every option ([docs/fusion-steps.md](docs/fusion-steps.md#flange-options)).
- Export a contour flange that makes a sheet of its own. Its lines and tangent arcs stay editable. The side of the profile, the width, and the bend radius are taken from the faces of the finished sheet, which have to match one side exactly. Every contour flange was refused before. One built onto an existing body still is, with the reason.
- Keep the formula of a step size that follows a parameter, such as the distance of an extrude, the radius of a fillet, the number of copies in a pattern, or the offset of the plane a sketch is on. Changing the parameter in SolidCraft then changes the step. Each formula is calculated and must give Fusion's size exactly, otherwise the number is exported as before, and a note says how many sizes that are. A parameter whose name SolidCraft doesn't take is now left out by name.
- Export a chamfer with a mitered corner where its edges meet. It was refused, although SolidCraft makes the same shape. Where three or more edges meet at a default corner, Fusion cuts a small flat that SolidCraft leaves out, and the report now names it.
- Use the colors on screen also when Fusion takes minutes to write their file, as for a large assembly of linked designs. The finished file was thrown away after three minutes, so most parts got the gray of their material.
- Name the right difference when bodies of several parts differ from Fusion. A body could be compared with the one of another part, so the note gave a size that was far off. When Fusion itself gives no volume for a body, the note now says that instead of a percentage.
- Go on with the export when Fusion fails to give one value of a joint. The whole export stopped there. The joint is now exported without that value when only a note needs it, and otherwise it's left out with a note that names the value.
- Compare an assembly with Fusion also when it has copies of a hidden part and SolidCraft names their bodies in another way than we expected. The comparison stopped at the command that hides them, so the steps weren't checked. It now goes without those commands, since hiding changes no shape.
- Refuse a Combine across components when its tool stands both at the top of the design and in the subassembly of the step, at different places. The one from the top was taken.
- Carry over a rigid group that also holds the component it is in. Its path was doubled, so no part was found for it, and the group was left out with a note.
- Give a body with a glowing appearance, such as a lit display, about the color Fusion shows. Only the base color was read before, so a white display came over as black. This also holds for single faces, and in a design whose other appearances share an ID.
- Export a body copied where it stands so that SolidCraft 0.71 takes it. That version refuses a pattern without a distance, so a design with such a copy wasn't built, or the part was stored as a shape. It's a copying move now, which every supported version builds. Models that were already exported only need to be written again.
- Keep the steps after an Offset Face or a moved face editable when SolidCraft refuses that step, or when it gives another shape. The part then goes on from its shape just after the step, and the report names the step with SolidCraft's reason. Before, the part became its finished shape, and only the steps before the refused one were kept. Such a part takes longer to export, because its timeline is read up to three more times. A step that SolidCraft refuses is also tried once more behind such a shape, since it can work from there.
- Export a fillet, chamfer, or shell when Fusion doesn't give its picked edges or faces, if the bodies on either side of it in the timeline prove them. Each new face has to fit one edge or opened face, with a size that agrees with any that Fusion still states, and a note says that the picks were worked out from the shape. A shell that opens no face is exported as a closed hollow body. Such steps were refused. They still are when a face is gone, when an edge is gone without a face of its own, or when a linked design wasn't opened.
- Export more ends of an extrude: two sides of which one ends on a slanted or curved face, a cut through all on one side only, added material through all up to a slanted or curved last face, and an object behind its side or on both sides of the sketch. An offset from a point is read from the end face. A taper on a through-all, or on two sides that end on one side of the sketch, comes over when the side faces of the finished extrude prove it. All of these were refused.
- Export a Combine whose bodies belong to different components. The part with the target keeps the step, and each tool of another component arrives there as a stored body that looks and stands as it did just before the step. When Fusion uses the tools up, they're removed from their own part at that step. Such a step was refused, and the steps before it were lost too.
- Keep a step of another component in the timeline of a body that was moved into a component of its own afterward, with Create Components from Bodies. The step was missing there, and the part came over as finished shape.
- Export a loft with a tangent or direction end when the finished loft in Fusion proves it: its walls have to be the ones that SolidCraft makes, compared at points all over them. The end has to leave square to its section, a tangent one from a flat model face with square walls beside it, and the loft has two sections in parallel planes, without rails, a center line, or connectors. Any other end of these kinds is still refused, now with what stands in the way. A section with a free end may be a flat model face too.
- Export a fillet whose radius changes along an arc between flat, cylindrical, and conical faces, when the finished round in Fusion has the same radii as SolidCraft's, within 0.001 mm at several places. It needs SolidCraft 0.69 or newer, and a note says so. Separate chains of edges in one set are exported as one step each. Both were refused, or an arc was exported without a proof. Still refused are a closed chain, a curve that isn't an arc, an arc on a face that goes all the way around, and a chain with an arc or a sharp change of the radius within an arc where SolidCraft's place for the radii isn't known closely enough. The report names the place and the radii there.
- Start the changing radius of a fillet along one straight edge at the end that the finished round shows. The start of the edge was taken, which could turn the round around.
- Export a fillet whose radius changes along several edges in one straight line, or that has radii between its ends, when the finished round shows where the radii are and from which end they start. One radius all along is exported as a constant round on any edges. A closed chain and a branching chain are still refused.
- Export more joints: ball joints away from rest, sliders with an offset, planar joints with an offset, joints whose axis is the X axis or the Y axis of their frame, pin-slot joints, flipped joint origins, locked joints, and joints with a tilted side when Fusion states their axis. They were skipped. A joint that Fusion shows as failed, or that stands past its own limits, is now left out by name, because it could move a part. Contact sets and tangent relationships are named, too.
- Keep exported sketches editable: their constraints come over, and so do their dimensions with the name or the formula of each parameter. This holds wherever SolidCraft can keep them without moving a curve. The sketches came over as loose curves. Curves that are fixed or projected stay fixed. Whole ellipses come over as ellipses, and so do conics as conics. A note says what is left out.
- Docs: explain every message the exporter can print, with what you can do about it, and add guides for assemblies and joints, linked designs, colors, stored shapes, and the notes after an export. The step guide now says what the code does today.
- Export a two-sided extrude whose one side has a distance of exactly 0. It was refused, although it's only a plain extrude to the other side.
- Export an Offset Face step when Fusion doesn't give its picked faces if the bodies on either side of it in the timeline show which faces moved by the step's distance. Such a step was refused. It's still refused when a face appears or vanishes, or when the faces of the solid bodies show another change.
- Export as a distance an extrude to an object that Fusion doesn't give, when the finished extrude proves it: flat end faces that are parallel to the sketch, are at one height, and cover the whole profile. Such a step was refused with "target entity is unavailable". A slanted, curved, stepped, or partial end, and an end in a body of another component, are still refused, with the reason.
- Leave a line that's too short to mean anything out of the exported sketch, with a note, when both of its ends are on one point and no region or step uses it, or when it's shorter than SolidCraft can draw. The design in Fusion isn't changed.
- Name each sketch curve that isn't written, with the reason. A curve that no step used could be left out without a word.
- Refuse a step when Fusion's list of curves for a sketch region is incomplete, instead of exporting it that way without a warning. The curves have to close and enclose the area that Fusion states, and the warning names the sketch and the size of the gap. Where curves run along one another, the one under each part of the outline is now listed.
- Pick a sketch region by a point inside it when another curve runs along one of its sides, such as a short leftover line with both ends on an arc. SolidCraft could take that line into the outline and refuse the step.
- Pick a face by a point that is well inside it. A point could be on an edge or in a hole before. The point is taken as the face is just before the step.
- Pick the faces of an offset in a linked design where they were before the step. Such a design is only open for reading, so its faces stand where its last step left them, and the point was off by the distance. Flat, round, and conical faces are traced back, also over later offsets of the same face. A freeform face is refused with the reason.
- Name the body of the faces that a press or pull, an offset, a face move, or a thread works on, and export one step for each body. SolidCraft refused such a step when another body touched the face, or when the faces were on two bodies. Where the body has no name to give, the step is refused with the reason.
- Pick a sketch region by a point inside it when another curve cuts one of its splines or ellipses into pieces, or list that curve once. SolidCraft refused the step when it counted the pieces in another way than Fusion.
- Keep a tapped hole editable in a linked design when its faces show the diameter of its thread. Such a hole was always refused there.
- Export a revolve of a flat model face as an editable step. The face's outline becomes a sketch of its own, as for an extrude.
- Start an extrude of a face of another component where that face stands at the step. It could come out in the wrong place when the two components stood apart.
- Draw a revolve axis that is a line of another sketch in the profile's sketch, or refuse the step when the line isn't in that plane. It could be taken for a line of the profile's own sketch. A loft connector on a curve that isn't in its section's sketch is refused.
- Let the edges of a flat profile face lie as far from its plane as Fusion's own accuracy allows. The step was refused.
- Export a hole placed by distances from edges when its plane, edges, and distances agree with where Fusion puts it.
- Skip a user coordinate system with a note. Its part was kept as finished shape.
- Read what a mirror in an assembly repeats just before the step, where Fusion states it. The mirror was left out.
- Refuse a step that has lost one of its sketch profiles in Fusion, instead of exporting it with the profiles that are left. A hole could go missing without a warning. An extrude with straight sides is recognized in every language, other steps only when Fusion is set to English.
- Give parts of linked assemblies the color that Fusion shows when several appearances of a design share one internal ID, as the colors of an imported STEP file do. Such a part could get the color of any of them, another one at each export. The colors now come from a 3MF file that Fusion writes into a temporary folder. A body that can't be found in it with certainty gets its material's color, and a note names it.
- State the name of each body that a split, mirror, or pattern makes, instead of expecting the one SolidCraft gives it. In a design with components, or with a body already called `Block (1)`, a later step could miss its body or use another one. A step whose body has no stated name is now left out, with the reason.
- Tell the appearances of an assembly and of a linked design apart when both have the same ID and name. A body could get the color, or the transparency, of the one that was read first.
- Compare more than the bodies with Fusion: `check.py` now also compares the place of every component, names, colors, joints, and which bodies, sketches, and construction planes are shown. `results.csv` has a column for each, which says "not compared" where a program doesn't give the value. Surface bodies are no longer reported as extra or missing.
- Draw most of the steps that the exporter knows with the runner's job `build`, so that a problem can be shown on a made-up part: ellipses, splines, slots, polygons, and text, bodies that are shelled, drafted, split, combined, scaled, or moved, sweeps, lofts, threads, holes with a head, construction planes, axes, surfaces, and components with joints. Sheet metal steps are checked and refused, because the calls that make them aren't confirmed.
- Show every place where a text you want to publish has a name from your designs that is also an ordinary word. `check.py words` said that the text could be sent and listed only some of these names. It now prints each place and exits with 3, because a person has to read them first. The runner notes a design as exported only when its files are there and written to the disk, on a Mac also out of the drive's own cache.
- A linked design that Fusion had already loaded is no longer closed by the export, and when the export moved its timeline it now says that Fusion may ask to save it, and advises "Don't save" only for designs that had no unsaved changes before.
- In a design without a timeline, leave out only the solid that can't be exported, and name it. The export stops when no body is left.
- Export designs with many stored solids in much less time. Each solid was copied into new components of the open design, which takes Fusion seconds in a big design. The copies are now made in one unsaved document, which the add-in closes without saving.
- Measure the center of mass on a mesh of the body when Fusion states one that can't be right: outside the body's box, or at the origin where the body isn't. A right body was then reported as different, or came over as finished shape. A note names the body, also when the mesh couldn't confirm the center.
- Keep the order of the picks in a fillet with a convex and a concave edge on a flat wall too low for both rounds. Fusion leaves the round picked first in its place, and SolidCraft always the convex one, so the shape could come out slightly different. Such a fillet is now exported as one step after the other. It's refused with the reason when one of the two edges meets another edge of the step in a corner, or when the first round uses up the whole wall.
- Export an Offset Face step when a rounding beside the pushed face slides along a flat face that stays: between a flat face and a slanted one, or between a round face and a flat one. The rounding moves further than the pushed face, and the step was refused.
- Move a chamfer along with the flat face that an Offset Face pushes, as Fusion does. Only the face was exported, so the chamfer could come out too small, too large, or not at all. The chamfer and the face now get an offset each, in the order that keeps the face. When the chamfer would use up the face first, the step is refused with the reason.
- Export an Offset Face whose picked face merges with a face on the same surface, such as a step raised level with the top beside it, also when faces tangent to it move too. Such a step was left out. A flat face between square walls that merges is written as an extrude of its outline, with a note, because SolidCraft's Offset Face refuses to merge two faces. When faces are gone for another reason, the refusal names their kinds.
- Keep an extrude editable when Fusion no longer gives its profile, such as when the face it was drawn on is gone. Its sketch is taken from the faces it left, when the volume that the body gained or lost and its new center agree. A join that starts inside the body, or a cut that starts outside it, then starts at the face of the body where it shows. A join or cut that Fusion can't make without its profile changes nothing, so it's skipped with a note. A move that lost what it refers to is kept when the faces of its bodies stand where it puts them. For any other step, the note now names the property that Fusion doesn't give, and a suppressed step no longer counts as a loss.
- Read the bodies before a fillet or chamfer on smooth edges from before that step. A stored start shape could already hold the step.
- Name the parts and joints that an export left in another place when it also stopped with an error. They were only named when the export went through.
- Store a body where a Move step of another component, or of the whole design, moved it to. The step was left out with a note that it does nothing, and the body arrived in its old place.
- Keep the size, class, and hand of an ISO metric or Unified cosmetic thread on its tapped hole. It was left out without a note. A thread SolidCraft doesn't take is left out with one.
- Export designs on Windows whose names have letters such as Á or Í, or a closing curly quote. The add-in read the program's messages in the Windows code page, and the export could stop with a decoding error.
- Export a part where it stands on screen when its move was never captured and the timeline has closed groups. The part arrived in its old place, and could be left there in the open design too, without a warning.
- Keep sketches hidden in an assembly that also has a hidden part. The add-in showed all of them in the saved design, as lines that Fusion doesn't show.
- Move an axis, direction, plane, or point that a step names in another component into the step's part, such as the axis of a revolve or circular pattern, a mirror plane, or the sketch point of a hole. It was read in its own component, so the step was built in the wrong place. A move along or about such a reference is refused by name.
- Fix a revolve or coil about a straight edge of a body, which Fusion states by its two ends. The revolve was kept as finished shape.
- Read a step that reaches into another component with both where they stood at that step, also when one of them was moved later. A cut through two parts could be built in the wrong place. After a move that wasn't captured, or a turned joint, such a step is refused by name.
- Build a large assembly once instead of twice. The design that was compared with Fusion is now the one the add-in saves, when the script only places finished shapes. It took as long again to build it for saving.
- Keep a part's sketches, and the steps before the one SolidCraft stopped at, when the part comes over as finished shape. They're in the timeline before the finished shape, which replaces what they made. A part that only comes out different keeps its sketches.
- Pick a sketch region by a point inside it when a line runs along one of its sides, such as a line drawn twice. SolidCraft could name that side after the other line and refuse the step.
- Pick the chosen regions that share their outer curves by their points, also when another chosen region has holes. The step was refused.
- Fix Split Body by a flat face that isn't extended, which was written as a whole plane, and export a split whose pieces can't be told apart by their boxes, such as one along a slanted plane.
- Export Split Body when its tool is a round face, a surface body, or an extended straight sketch line, and a split of two or more solid bodies at once, which becomes one split for each. A solid body as the tool stays refused.
- Keep an extrude editable when it stands in one component and cuts or joins a body of a component that's moved or turned, or placed several times. It's exported with that part, with its sketch moved into the part's own frame. The part was kept as finished shape.
- Give each body its own color when several appearances of a design were copied from the same one in Fusion's library. All of them got the color of the first one that was read, so most of an assembly could arrive in one color.
- Keep the colors of single faces, such as the white glass of a display on a dark body. A note said that they were lost, and now only names the ones that are. A body with one appearance set on every face gets that color.
- Remove the copy of a face that a Thicken is built from. It stayed in the design as an extra surface.
- Compare surface bodies with Fusion, by their count, area, and box. The model now lists them, and a part of surfaces alone has a finished shape to fall back on. A design of surfaces alone was reported as not checked, and a wrong surface beside solids wasn't noticed.
- Fix a Patch or Extend on the round edge of a tube, which SolidCraft refused because the exporter pointed at the seam of the tube.
- Pick a sketch region by a point inside it when another region of the sketch has the same outer curves, also when the region has holes, such as the two halves of a circle that a line crosses, each with a hole. SolidCraft stopped at such a step because the curves didn't say which region was meant.
- Export a Move Face step or another plain feature of Fusion when faces need different offset distances and stand apart, such as a countersink that moves along its axis with a face far from it. Each distance becomes its own offset. Faces with different distances that touch, such as the top of a post and its chamfer, stay refused.
- Move the sketch of an extrude, revolve, or sweep into the step's component when it stands in another component that is placed differently, along with the model axis, path edge, and target that the step reads. Such a step was built in the wrong place. Where the placements don't prove where it lies, the part is kept as finished shape with a note that names the other component.
- Export parts where they stand on screen, also when a move was never captured in the timeline and
  the export has to roll it to sort the steps.
- Notice when an export would leave a surface body changed in the open design.
- Export a rigid group as rigid joints that hold its parts where they stand. Parts inside a component or a linked design are held too. Its parts could be dragged apart. When a member can't be told, the others are still held, and a warning says how many are missing and why.
- Hide the sketches of a part that's hidden, and the profiles that were taken from a face.
- Export a sheet metal base flange whose sketch stands in another component than the flange, as Fusion can leave it when the flange and its body end up in the root component. It was refused, and the part stayed finished shape.
- Name each timeline step that no part gets, such as a step of a component that holds no body or isn't written. It was left out without a word.
- State the volume and center of a solid body for which Fusion gives a volume of zero at its highest accuracy, by asking at the next one. Such a part couldn't be compared with Fusion.
- Fix a body that came over twice after it was moved to a component that isn't under its own, such as one beside it. Where it isn't certain that a body was moved, the part it came from is kept as a finished shape, with a note.
- Keep the solid bodies of a component that has no steps and also holds a mesh, such as a mirrored copy of a component with a scan in it. Only the mesh arrived.
- Give a linked part that loses its steps its finished shape in the color that Fusion shows. A transparent part stays transparent. Until now such a part could arrive empty, such as one with a mesh whose own design can't be read.
- Fix a body that came over twice after it was moved into a component under its own, when that component kept other bodies. The steps now remove the moved body, and the component below gets the steps that made it, or its finished shape.
- Fix Fusion closing by itself when a design was closed some time after its export, or when an export read linked designs. The exporter now lets go of everything it read before a document can close.
- Name the first face that doesn't fit and count the faces that differ in the refusal of a press or pull that took tangent faces along. Also refuse such a step when a rounding only touches the plane of a moved flat face without running on from it, because SolidCraft would leave that rounding where it was.
- Say in plain words why a step stays finished shape, for steps such as extrude, sweep, fillet, chamfer, shape moves, remove, combine, thicken, and split, instead of naming internal fields.
- Add a table of what keeps every kind of Fusion step editable or leaves it as finished shape ([docs/fusion-steps.md](docs/fusion-steps.md)). Correct the pages that said hems and contour flanges are exported, and that split faces are refused.
- Keep the color and transparency of a part that comes over as a finished shape when the export lists none of its bodies, such as a part that can't be read. It showed the color in its STEP file.
- Say when the placed copies of a linked part show different colors, also when its steps come from its opened design. A part has one color, and the other colors were dropped without a note.
- Give a body the color of its faces when all, or at least nine in ten, have the same appearance, however many faces it has. A body with more than 60 painted faces arrived in its material's color.
- Keep the colors of single faces on a body that comes over as a finished shape. This holds for a see-through body too, and for one that gets another color than its STEP file states. They were replaced by one color for the whole body.
- The exporter now needs SolidCraft 0.62 or newer. SolidCraft 0.61 ignores which piece of a split body keeps the name.
- Keep only the refused part of an assembly as a finished shape when other parts have the same name. Until now the exporter couldn't tell which part SolidCraft had stopped at, so the whole design wasn't built.
- Export the color and transparency that an assembly gives a part linked from another design, such as a printed part that the assembly paints green. Until now only the linked design's own look was read, so such a part arrived in its material's gray.
- Hide the sketches that Fusion hides, in every placement of a part. Until now SolidCraft showed every sketch that no extrude, revolve, or similar step uses, so hidden outlines floated beside the model.
- Export an Emboss or Deboss of a sketch text on a flat face as an editable step. The letters keep their shape as outline curves, but they can't be edited as text, and the faces and volume in Fusion have to agree with the outlines, or the step is refused. It was refused before.
- Export a symmetric circular pattern as one editable pattern, when the faces of its copies show where they are. It was refused.
- Export a circular pattern with suppressed copies, and skip the same copies in SolidCraft, when the faces show which ones are missing. It was refused.
- Prove a circular pattern by the faces of its copies, and no longer by the transforms of its elements, which don't say where the copies are. A pattern whose transforms can't be read now exports when its faces show its direction.
- Export a split by a sketch arc. An extended arc goes on along its tangents, as in Fusion, and any other cuts as it is drawn. The faces of the two pieces have to show the same. SolidCraft makes a surface from the arc, splits the body with it, and removes it. It was refused.
- Export a Move Face step or another plain feature of Fusion when its faces show one offset, one straight move, or one turned flat face. Until now such a step left every step before it as stored shape. The volume, box, and unchanged faces of the body have to agree, and a step they don't prove is refused with what didn't match.
- Keep a press or pull that took tangent faces along when the faces of the body before and after it show which ones moved. Points on the faces did not always show it, and then every step before it stayed as stored shape.
- Give a face offset to the one component whose bodies it changes, also when its faces are gone at the end of the timeline. An offset that changes several components is still refused, and the warning says why.
- Export a profile with a fixed spline, such as a projected curve, when a SolidCraft sketch can hold the exact curve. A refused spline now says what is missing.
- Export a blind counterbore hole that ends in a drill tip. It was refused.
- Skip a fillet or chamfer that Fusion shows as failed and that selects only smooth edges, such as the line of a split face. It changes no shape, but SolidCraft refused it, so the part stayed as stored shape.
- Refuse a loft with one guide rail by name, and keep the steps before it. SolidCraft grows every side of such a loft with the rail, so it gave another shape than in Fusion.
- Keep the steps of a part that works on the copies of a patterned or mirrored body, such as combining them with a plate. SolidCraft gave the copies other names than Fusion, so the later step found no body. Each pattern or mirror now states the names that Fusion gave.
- Give a fillet, chamfer, or cut that changes the bodies of several components to each of their parts. Each part gets its own edges or cut. Only the component the step stands in got it, so the others came out without it. A part whose share can't be taken out keeps its finished shape, and the warning names the step and the component it stands in.
- Color each body as Fusion shows it. Parts that were black or green through an appearance on their component or occurrence arrived gray, the color of their material. Colors of single faces are kept.
- Export a circular pattern when the faces of its instances prove it and their transforms don't. When neither does, the warning now shows where up to three instances were expected. It also shows where Fusion put them.
- Export a boundary fill when a point of each cell is proven inside the body it makes. Asking Fusion about the cells themselves gave wrong answers. It could also end Fusion. When no point is proven, the warning gives the numbers.
- Export a cosmetic tapped hole when Fusion doesn't say whether its thread is modeled and the hole's faces are all flat, round, or conical.
- Export a new-body extrude of several regions as one step for each region, so that each body has its name. A paste of those bodies no longer stays as stored shape.
- Bring a part whose steps give another shape than in Fusion over as its finished shape, and name what differs and by how much. The export now checks every part with SolidCraft as it makes the script, and `emit --solidcraft-cli` does too.
- Say when the steps weren't checked against Fusion. That happens without SolidCraft, or when it can't build the design. A part that still differs after the fallback is named as such.
- Export extrudes and revolves of open sketch curves as editable surface steps, when the area of the surface proves them. Before, one of them cost the part every step up to it. Tapers, ends at an object, and curves of model edges are refused by name.
- Export a surface extrude or a surface revolve of a closed profile as a surface. It came over as a solid.
- Export flat patches as editable steps. Their boundary is curves of one sketch or edges of one body. Other patches are refused by name.
- Export stitches as editable steps, including those that close into a new solid.
- Export trims as editable steps, when a plane, a flat face, or a straight sketch line cuts one surface body, or a sketch circle cuts a flat one.
- Export natural extensions of straight edges of flat surfaces, and of the round ends of cylinders, as editable steps. Other extensions are refused by name.
- Say in the warning that a coil can't be exported because Fusion's API gives none of its settings.
- Say why a fillet with a different radius on each side, a chord length, or setback corners stays out. The notes spoke of an unresolved edge selection or a missing property.
- Say when some faces of a body have an appearance of their own. A body that is rebuilt from its steps gets one color, and the others were lost without a note.
- Keep the user parameters of a design that also has a text parameter; all of them were lost. A parameter that is an area or a mass is left out by name. Its number was off by the difference between Fusion's units and ours.
- Say in the note when a joint is skipped because it is moved or tilted across its axis. The note only said that the joint doesn't match its parts.
- Export rigid as-built joints. Fusion gives no position for them, so every one was skipped; they now hold the two parts where they stand.
- Name the kind of a hem, and the direction of a contour flange, when it can't be exported. The notes said that Fusion didn't give them.
- Keep curves in a sketch that come from projecting or intersecting other shapes. Fusion lists them apart from drawn splines, so profiles that used them were refused.
- Refuse a thickened surface with rounded corners where its faces meet, by name. It came over with sharp corners.
- Refuse a chamfer with a mitered or blended corner where its edges meet, by name. It came over with the default corner.
- Refuse a fillet with a tangency weight other than 1, by name. It came over as a plain round of the same radius.
- Say that a fillet couldn't be read when Fusion doesn't give the direction of a face beside its edge. The note spoke of a face offset.
- Export rule fillets with one radius, once the faces they made show which edges they round. Refuse other rule fillets and full round fillets with the real reason; they were all called fillets without edge sets.
- Export mesh bodies. A mesh with larger faces comes over as triangles. Every mesh was left out, because the add-in asked Fusion for a property it doesn't have.
- Read which body a split divides from the property Fusion has for it, just before the step. Splits of several bodies at once are refused by name; only the first one was split.
- Leave out the steps behind the timeline marker when an assembly is exported, and name them. A part could get steps that the design doesn't show.
- Export the steps inside a closed timeline group. Fusion doesn't list them while the group is closed, so they were lost without a note. The export now opens the groups, reads the steps, and closes the groups again. It stops with the group's name when one can't be opened.
- Build large assemblies faster. SolidCraft now reads the stored shapes several at a time before it builds the design, instead of one after the other during the build. The stored bodies of a part share a file where they can. A design with hidden parts is built once, not twice. The exporter also no longer copies every stored shape again for each placed part. Bodies, places, and what is hidden stay the same.
- Drill tapped holes with the diameter the design cuts. They were drilled as plain holes with the tap drill diameter, which left too much material, and a modeled thread was lost without a note. Taper tapped holes are refused by name.
- Move the tangent faces along when pressing or pulling a face moved them in the design, such as the two sides of a rounding. Only the picked face was moved, which made the rounding smaller instead of the part bigger. The step is refused by name when the moved faces aren't certain. A rounded corner that travels along with a moved flat edge keeps the step editable.
- Join a mirrored body to its source when the design does. The join was lost without a note, so the part was rebuilt as two halves. A mirror whose join can't be read is now refused by name.
- Export an equal-distance chamfer that selects a face, as a chamfer of the edges that face has just before the step.
- Export Move Face as a face offset when flat faces move straight along their normals and the faces beside them only get longer or shorter. Other face moves are refused with the reason.
- Say in the warning why a Delete Face step's faces couldn't be read.
- Carry a flat face, construction plane, or vertex of another component into the extruded component's space for an extrude that starts or ends there. Its place was read as if both components stood at the same spot. The step is now refused, with the reason, when a placement is not certain.
- Export a hole placed at the center of a circular edge if its position and direction agree with that edge as it is just before the step. These holes stayed as stored shape.
- Export extrudes of sketch text as the exact outlines of the letters, with their holes, so the shape is right without the font. The text can't be edited as text, and the report says so.
- Export a rectangular pattern whose second direction has a count above one and a distance of zero, with no line for that direction, as a pattern in the first direction alone. This covers patterns that only join or cut, and only when the instances prove it.
- Export a paste of several bodies as one copy step for each body, when each copy's geometry fits only one source. Bodies that can't be told apart stay as stored shape.
- Export a chamfer with several equal-distance edge sets as one step for each set, when the edges prove that no set changes another. Sets that meet, or lie close together, stay as stored shape.
- Export boundary fills as editable steps when they make a new body from bodies and planes square to an axis.
- Export embosses and debosses on one flat face. Fusion was asked for the faces the step made instead of the face it wraps onto, so they were skipped as wrapping across several faces. Text, offsets, and rotations stay stored shapes.
- Export shells to both sides as editable steps, when the two thicknesses are equal. With different thicknesses they stay stored shapes.
- Export split faces as editable steps, when the tool is a plane, a flat face, or a straight line that cuts right across. Other splitting tools stay stored shapes.
- Export scaled bodies as editable steps, when the bodies afterward are where their factors put them.
- Export patterns along a straight line as editable steps, when their instances show where they run. Every pattern on a path was skipped, because the add-in asked for a property Fusion doesn't have. Patterns along a curve stay stored shapes.
- Export loft steps with free ends, guided ones too, as editable steps. Every loft was skipped, because the add-in asked Fusion for properties it doesn't have.
- Export draft steps about a fixed plane on flat faces, as editable steps. Every draft was skipped, because the add-in asked Fusion for a property it doesn't have. A draft that splits a face at the plane, follows a parting line, or turns a curved face stays a stored shape.
- Export face offsets that were made in one component on a body of another one. The step now goes to the part with that body; before, it cost the other part all its steps.
- Move only a part's own faces with a face offset. Parts are built at the same place before they are moved, so a neighbor's face could be moved instead. The export now names the body, and builds the part away from the others when that body isn't known.
- Say why a fillet has no readable edges: the step is suppressed or in a linked design, or its edges are gone in Fusion itself. The note then gives Fusion's own warning.
- Export fillets that round picked faces or whole features. The part lost all its steps to one of them. The export now writes the edges themselves, and refuses the step by name unless the faces Fusion made show that exactly those edges were rounded.
- Say what a body was split with when it isn't a plane or a flat face, such as a curved face, another body, or a sketch curve. The warning only showed a program error before.
- Keep the steps after the last one that can't be exported. One such step used to turn its whole part into a finished shape. The part now starts from its bodies as they are just after that step, and every later step stays editable. The export list says which step it was, why, and how many steps the starting shape replaces.
- Open linked designs that sit inside other linked designs too, so their parts keep editable steps. Fusion gives no reference to them on the occurrence, so they all stayed stored shapes. A design that still can't be used is named in one warning that gives the reason. It also lists the parts.
- Keep the editable steps of a body that a linked design moved into a component under the one that made it. The steps were dropped, and the body stayed a stored shape. This needs the design opened, and the moved body to be exactly what those steps made.
- Keep the steps that work on a moved body, such as cuts, fillets, and face offsets. They were refused as working on a body of another component, and the whole part became a stored shape.
- Keep the editable steps of a body that was moved into a component under the one that made it in the same design, not only in a linked one.
- Keep the steps when several components share the bodies that the component above them made. Each gets the steps and removes the bodies that aren't its own.
- Keep the steps of a moved body when its component has been moved or turned since. Its placement carries the body with it.
- Offer to open linked designs, off by default, to export editable steps that can't be read from inside the assembly. Fusion may recompute designs in memory then, so close them without saving. The part keeps its finished shape, with the reason, if that design can't be opened. The same applies if its version or bodies differ from those the assembly uses.
- Keep panels of acrylic, polycarbonate, and glass see-through. They arrived opaque and hid everything inside.
- Give a body that is rebuilt from its steps the color it has in the design. It came over in SolidCraft's blue-gray.
- Export parts that an assembly places as a mirror image. Each was left out; it now comes over as a mirrored part, with its steps when they name every body and as its mirrored stored shape otherwise. Joints on such a placement are still skipped by name.
- Export assemblies that hold direct-modeling designs. Fusion gives those no timeline and no parameters, which stopped the whole export; their parts now come over as stored shapes, in place.
- Keep a stored body made of separate lumps, as one body for each lump, and stored surface bodies. One of them used to take all the other bodies of its part with it.
- Keep the color of a body when its shape is exported as stored geometry.
- Leave out a surface body that SolidCraft can't read, by name. One of them stopped the whole design.
- Hide a part where the assembly hides it, also when its own design shows it.
- Read sketches with an ellipse or another weighted curve that is kept as a spline. The weights were asked for in a way Fusion doesn't have, which lost the sketch with its extrudes.
- Say in the warning where the exporter was reading when Fusion fails to give a feature's data.
- Save the design also when SolidCraft refuses a step or builds a part wrong. The add-in now brings just that part over as its finished shape and names it; before, one refused step cost the whole design.
- Name the right sketch lines for a profile whose sides lie on one straight line. Fusion names the first of those lines for all of them, and SolidCraft then refused the extrude.
- Keep stored bodies with very small faces, such as a rounding of 0.01 mm. Fusion states an accuracy of 0.01 mm in every file, which made SolidCraft drop those faces. The body then had no volume. The exporter now states 0.001 mm.
- Say what is wrong when a feature lost its sketch profile, face, or body in Fusion itself. The step comes over as a finished shape. The note now gives Fusion's own warning. With it you can repair the feature and export again.
- Notice a part that is turned about its own center. The check compared volume, area, and center of mass, which such a turn doesn't change; it now also compares where each body reaches.
- Hide each copy of a part by the name SolidCraft gives its body. A wrong name left every hidden part of the design visible.
- Name hidden bodies of repeated parts the way SolidCraft does. A wrong name stopped the build. A large assembly with hidden parts also builds in seconds now, not minutes, and a part that can't be hidden is shown instead of losing the design.
- Keep every body of a large assembly. A part whose steps are refused or left incomplete now comes over as its stored shape, with one warning, and the new `complete` command also switches the parts that `validate` finds wrong. `emit --stored` does it for parts you name.
- Export patterns whose direction or axis can't be read, and symmetric patterns with an even count, when every instance proves where they run. Patterns that stay out now say what is missing.
- Export box, cylinder, sphere, and torus steps when Fusion doesn't give their operation. Every box was skipped. The operation now comes from the part's bodies just before and just after the step, and a step that isn't certain is refused with the reason.
- Export patterns of complete feature faces, along edges, and with an odd symmetric count when their instances prove the result; refuse unproven or suppressed patterns by name.
- Start a two-sided extrude in the right place when one or both of its distances are negative. The minus was dropped, and the shape came over too long and in the wrong place, without a warning. A negative distance together with a taper is refused with a reason.
- Add a guide for improving the export of your own designs with an AI agent. One prompt sets everything up, exports your designs, compares them with Fusion, and works through what is missing. It asks before it publishes anything, and your designs stay on your computer.
- Split a body inside a component. The script asked for the second piece by a name that SolidCraft doesn't use in an assembly, and the whole design stopped there.
- Export many designs without a click. `tools/fusion-runner` is a small Fusion add-in that takes jobs as JSON files: open, export, build a made-up part, close, and quit. It runs no code from a job, and it never saves into your designs. `check.py` beside it compares the exports with Fusion's own numbers in SolidCraft.
- Drill each hole in its own part of an assembly. Parts are built at the same place before they are moved, and a hole in a later part could go into an earlier one, without a warning. The export now names the hole's body. When that body isn't known, for example in a part with several bodies, the finished parts wait out of the way while this one is built. The same goes for fillets and chamfers, which could stop the whole design.
- Use less memory when a large design is exported. Giving sketches with the same name their own names copied all the stored geometry of the design; now only the renamed sketches are copied.
- Check before each release that exported designs rebuild in SolidCraft. The new check counts the steps that were rebuilt, left out with a reason, or lost, and fails when a step is lost or a body differs from Fusion.
- Finish the export of large assemblies. It could stop at the end with "Export changed the design" when Fusion measured the area of some bodies very slightly differently after the timeline moved.
- Rebuild 32 real exports in SolidCraft for every change, up from 6. They cover many more kinds of steps, and the check fails when a step comes back as stored geometry.
- Compare the bodies of a part with Fusion's in any order. `validate` reported a difference when SolidCraft had made the same bodies in another order.
- Build designs with several extrudes from model faces. Our helper sketches all had the same name, and SolidCraft stopped the whole design at the second one.
- Keep the finished shape of a part that is hidden, has other parts below it, or has a closed inner void. It came over empty.
- Rebuild parts whose first step changes a body that comes from outside the part, such as a pattern, a removal, or a face offset on a body that another component's feature made. The body's shape just before that step is now stored first. These parts came out empty.
- Export a mirror of both bodies and features as two mirrors: first the bodies, then the features. It is still refused, with the reason, when it also joins the mirrored bodies, when its plane cuts through a selected body, or when a selected feature makes a body, and so is a later step that names a body it made when that body's name can't be told. A mirror of bodies only now stays joined to the original when Fusion joins it.
- Put a joint's axis in the right direction when its parts are turned. A hinge, slider, or other moving joint between two parts turned the same way could come out with a wrong axis, without a warning.
- Give each place of a repeated component its own joint positions. Parts inside it now stand where they do in that place, not where they do in the first one, and a joint whose stated position doesn't fit its parts is skipped by name.
- Export joints with a one-sided limit or a rest value, and name what was left out: SolidCraft's joint limit needs both sides and has no rest value. Export as-built revolute, slider, and cylindrical joints that stand away from zero, with their limits counted from where the parts stand, and sliders of the top design along a custom direction when that direction is certain. All of these were skipped.
- Export joints that sit inside a component of the assembly, once for each place where the component stands. They were skipped. A joint is still skipped, with the reason, when its placement is mirrored, an occurrence is missing, or a side can't be tied to one placed part. Joints of the top design whose part sits deeper in a subassembly now name the right part, and rigid joints whose two axes aren't parallel are exported when both origins are at one point.
- Keep the features of a component that has a rigid group, motion link, canvas, or decal in its timeline. One such item, which makes no shape, turned the whole component into finished shape. The export now names each one that isn't carried over.
- Export cosmetic threads in holes, on several holes at once, and of every standard and class. The new size is measured in Fusion; only some external metric threads came over before.
- Start the Linux program on older systems. Debian 12 and Ubuntu 22.04 now work. It needed glibc 2.39; now it needs 2.35 or lower.
- Write each parameter after the ones its formula uses. An older parameter can use a newer one in Fusion; the whole design then failed to build in SolidCraft.
- State the unit of counts and of every parameter that isn't in millimeters, angles too. A count of 2 arrived as 2 mm, and a plain 5 in an inch parameter as 5 mm.
- Export copied bodies (`CopyPasteBody`) and keep the part's other steps editable. A copy from another component arrives as a stored body. Later steps that can't say whether they work on the copy or on its source are refused by name.
- Read each extrude's profile and each chamfer's edges just before the feature, and its results just after it, from a feature object fetched again at each position. A through-all extrude from a model face was refused because its profile was read after the feature had used the face up.
- Keep the shape of a mirrored component. It came over empty, without a warning.
- Keep every body of a part that is exported as finished shape. Only the first one came over when it had several.
- Export extrudes that stop at a slanted or curved face or at a body, in either direction. The exporter looked for the target the wrong way, or at a single point of the face that often isn't under the profile, and kept the finished shape instead.
- Measure an offset from a target or start object the way Fusion does, outward from the object. The exported extrude was too long or too short when the object faced the sketch.
- Put the two distances of a chamfer, or its distance and angle, on the right faces. They came out swapped for about half of all edges.
- The copied list no longer starts with an invisible character on Windows.
- Copy the export list on Windows when a body or feature name has a symbol, an emoji, or another character outside the Windows code page; the copy failed with "'charmap' codec can't encode characters".
- Preserve mesh body names and hide hidden meshes in parts and assemblies using named OBJ imports.
- Export a hole feature whose holes stop on a face at different depths as one hole step per depth, and a fillet that mixes variable and constant edge sets as one step per set. Sets that share a vertex, setback corners on a variable radius, blind counterbores with a drill tip, and to-object holes with an offset are refused by name.
- Hide stored-geometry placements by occurrence path and name unnamed imported STEP solids so individual hidden bodies can be hidden.
- Export extrudes whose profile is several flat faces in one plane. Holes and shared edges are kept. A curved face, or faces in different planes, are refused with that reason.
- Export Delete Face input face picks and explicit healing through SolidCraft `face.delete`; refuse unavailable selections or healing settings.
- Export extrudes whose profile is a flat model face, and offset faces whose chosen faces Fusion provides; otherwise the feature is still refused with the reason.
- Fix the rebuild check and design save failing with "cannot find the path specified" when a part keeps features as stored geometry: SolidCraft now runs from the script's folder. The export summary asks its question first and shows at most 25 lines of the list.
- Recover assembly occurrences and document failures independently, preserve multi-body evaluated geometry, and separate unique recovery counts from Info notices.
- Continue past refused features and joints, preserve available stored geometry, and show a grouped export report with a copy option.

### Documentation
- Explain why Fusion can show a save prompt after an export: reading the design steps its timeline back and forth, and the add-in can't clear Fusion's modified mark.

### Fixed
- Keep stored geometry and feature refusal notes for assembly parts, with separate sidecars for each referenced document.
- Export assemblies containing component mirrors: skip their creation records while exporting the mirrored components as parts.
- Allow Fusion mass-property recomputation noise during export while still detecting design changes, and report the exceeded tolerance when the guard fails.
- Export assemblies with captured positions instead of refusing their timeline items; occurrence transforms already carry their positions.
- Install the add-in on Mac when Terminal may not change files in Downloads. Install.command stopped with "Could not clear the download mark"; it now leaves the download folder alone and runs a copy of the program from a temporary folder. When macOS doesn't let Terminal read the folder at all, the window says how to fix it.
- Hide exported assembly parts in the SolidCraft browser after the build when placement visibility is supported; keep body-level hiding for older targets.
- Name the components, features, and bodies of an exported assembly after their parts: `block`, not `__inv_component_1`.
- Hide a hidden part by the features that made it when its body has no name SolidCraft knows, such as a revolved part. It was shown before. A copy placed after a hidden one no longer gets hidden too. The export message names each hidden copy that SolidCraft still shows.
- Name the body of a fillet or chamfer in an assembly. SolidCraft refused one when two parts had an edge at the same point while the design was built.
- Use the newest SolidCraft found on the computer instead of the first one on `PATH`, and say which version built the design. A version older than 0.61 is refused with the version to install.

### Formats
- Build sheet-metal edge flanges in SolidCraft 0.65, which refuses a rule on them. A flange's miter gap and bend relief sizes now go on its sheet's rule, where SolidCraft applies them; before, it ignored them. A flange whose sizes or thickness contradict its sheet is refused by name, and a different K-factor stays on the flange.
- Docs: explain the one rule of a sheet in docs/fusion-corner-reliefs.md.
- Emit neutral internal names `__base_<a>_<b>` and `__split_<a>_<b>`; continue accepting legacy names as input. Only these names change in the three updated goldens; geometry and commands are unchanged.
- Refuse full-length modeled threads as unverified geometry; check four live Fusion cosmetic diameter probes and use the second tolerance class part for major diameter.
- Docs: record probe radii, volumes, and modeled shape limits in docs/fusion-partial-thread.md.
- Generalize cosmetic external metric diameters using ISO 965-1 tolerance-zone midpoints for grades 4/6/8 and positions e/f/g/h.
- Docs: explain tolerance calculations and named refusals in docs/fusion-partial-thread.md.
- Resize verified cosmetic M20x2.5 6g cylinders to their class major diameter; refuse unknown cosmetic table rows and unverified modeled partial thread shapes by name.
- Docs: record live Fusion thread measurements, the confirmed end mapping, and remaining shape limits in docs/fusion-partial-thread.md.
- Map two-offsets Straight bend relief through the matching named body rule; refuse overrides and unverified rules.
- Docs: explain the body rule mapping in docs/fusion-two-offsets-flange.md.
- Export verified Fusion Intersection round corner reliefs as round cuts; refuse overrides, other placements, and sizes below twice the thickness plus bend radius.
- Docs: record both CLI comparisons in docs/fusion-corner-reliefs.md.
- Export verified Fusion Intersection square corner reliefs as rectangular cuts; retain named refusals for small sizes and unmeasured options.
- Docs: record the square centre formula and both CLI comparisons in docs/fusion-corner-reliefs.md.
- Export Fusion parts at the timeline marker, report excluded features with names plus a count, and refuse an empty start position.
- Docs: explain marker restoration and rolled-back entries in docs/fusion-timeline-marker.md.
- Preserve Fusion pattern spacing and extent modes and name base flange result bodies for later cuts; refuse unverified base body identity.
- Docs: explain placement and body identity in docs/fusion-pattern-spacing.md.
- Set Fusion's miter gap on the base flange's rule, so flange corners no longer lose extra material.
- Say that Fusion's tear corner relief is not supported yet.
- Say that a Fusion corner relief at an unsupported placement, such as a round relief at the Vertex, is not supported yet. The message names the feature, relief shape, and placement.
- Docs: compare the Fusion Vertex round relief with SolidCraft in docs/fusion-corner-reliefs.md.
- Say that the Fusion edge flange bend positions Outside, Tangent to Side, and Legacy are not supported yet. The message names the feature and position.
- Docs: record where each SolidCraft flange position puts the bend, and what would map the other Fusion positions, in docs/fusion-bend-positions.md.
- Refuse unreadable Fusion hem types by feature name without calling the type "None".
- Docs: explain hem type read failures and the unverified recovery path in docs/fusion-hem.md.
- Export Fusion two-offsets width edge flanges as SolidCraft start and end setbacks.
- Docs: describe the measurement, the setback convention, and the named refusals in docs/fusion-two-offsets-flange.md.
- Name Fusion corner enums and distinguish rule placements from override placements.
- Map Fusion rule TrimToBend with placement No to notch size T+R across measured bend angles.
- Docs: record topology, volume, and corner clearance in docs/fusion-corner-reliefs.md.
- Explain unverified Fusion corner relief refusals for rule and override shapes.
- Docs: record reproducible relief geometry measurements for Fusion and Inventor in docs/fusion-corner-reliefs.md.
- Classify circular occurrence selections as components; name mixed selection kinds and refuse unsafe assembly replay.
- Docs: record the component selection schema and assembly identity blocker in NOTES.md.

### Formats
- Map mitered Fusion edge flange corners with rule gaps; name unsupported shapes and placements.
- Docs: record the corner API contract and validation in NOTES.md.
- Map unique construction-plane revolve contacts to exact angle extents.
- Docs: describe the solver and named refusals in docs/fusion-revolve-to-entity.md.
- Name the target kind when a to-entity revolve has no evaluated point.
- Docs: describe target lookup and plane refusals in docs/fusion-revolve-to-entity.md.

### Formats
- Export standalone open-line contour flanges with distance widths and sheet rule values; refuse edge attachments by name.
- Docs: record contour API assumptions and mapping limits in docs/fusion-bundle-6.md.

### Formats
- Name the unverified automatic miter gap and corner relief mapping when meeting
  edge flanges are refused. Check corner overrides on both the feature and its
  definition, refusing unreadable override states.
- Docs: describe the SolidCraft corner contract and Fusion API limits in docs/fusion-bundle-6.md
  and README.md.
- Accept short Fusion thin-extrude wall enum members and report missing or
  unknown wall locations precisely while preserving centered thickness.
- Docs: explain thin-wall API assumptions and exact mapping limits in NOTES.md.
- Export Fusion chamfers with two distances and with a distance and an angle. Each distance runs
  along the face Fusion names (the first face of the edge, or the second when flipped), as the
  matching SolidCraft chamfer's `flip` setting. Edges that disagree about the order, vertical
  edges, and non-positive second distances or angles keep named refusals.
- Docs: list the chamfer kinds and their face rule in README.md.
- Export Fusion one-sided to-object revolves from evaluated target points; retain symmetric angle support. Name unsupported mixed pattern seeds and explain G2 fillet refusals.
- Docs: document the SolidCraft 0.61 extent and blend limits in README.md.
### History
- Preserve signed offsets on slanted extrude face targets and resolve body targets using the first positive evaluated ray hit; refuse bodies with no hit.
- Export zero-offset slanted and analytic curved extrude face targets when their interior pick is proven inside the profile sweep.
- Export mixed distance/to-entity extrudes as two distances when the target plane is parallel.
  Recover from failed target reads using the alternative entity property and name unsupported
  face/body limits and mixed point-target sides explicitly.
- Read delete-face input selections past empty result collections.
- Resolve removed body proxies to their bodies, including the bodies of occurrences.
- Group mirror proxies by their native component owner.
- Recover rotated and boolean box operands from creation-time feature planes and corners; export cylindrical, spherical, and ring-torus operands from analytic feature faces as extrusions or revolves. Refuse incomplete or inconsistent face sets.
- Retry failed timeline rolls once, refuse geometry-dependent reads when rollback remains unavailable, and reset the marker only after refused rolls and at the end. Retry marker restoration while always restoring joint poses and component placements; stop with recovery instructions if the marker stays moved.
- Translate box primitives to sketches and extrudes, and keep the existing coil reader.
- Map single hems using the verified Fusion outer-apex length datum.
- Docs: derive the exact hem conversion in docs/fusion-hem.md.

### Assemblies
- Preserve ownerless construction planes in the root component and skip construction
  axes and points with Info notes instead of refusing the assembly.
- Read grounding only for top-level occurrences so nested components export safely.
- Docs: describe assembly construction geometry and nested grounding in README.md.
- Export construction planes made in an assembly's root timeline. They now belong to the root component instead of refusing the whole export with "timeline feature has no component owner".
- Export a Joint Origin as the frame it defines (origin point with its X/Y/Z offsets, axes from its geometry), and no longer refuse Joint Origin timeline entries in a part. A flipped or angled Joint Origin keeps its refusal.
- Export sliders that slide along X or Y by rotating the joint frame so the slide axis is its Z; custom directions, or X/Y sliders with a joint offset or angle, keep their refusal.
- Treat a nested occurrence as not grounded (Fusion has no grounded flag there) instead of refusing.
- Docs: docs/fusion-bundle-6.md lists what each case does.

### Formats
- Export exact resolved sketch NURBS for supported fitted splines, control-point
  splines, ellipses, elliptical arcs, and conics while preserving profile IDs.
- Docs: describe profile curve coverage and evidence limits in README.md and docs/fusion-bundle-6.md.

### Formats
- Export Fusion single sketch-point hole placements alongside multiple sketch points,
  retaining diameter, extent, drill tip, and counterbore or countersink dimensions.
- Docs: describe sketch-point hole placement and supported extents in README.md.

### Formats
- Read Fusion thread input cylindrical faces and accept ANSI Unified designations
  alongside ISO metric threads, preserving class, hand, and modeled mode. Keep
  named refusals for partial lengths and unsupported standards.
- Docs: describe thread coverage and length limitations in README.md.

### Formats
- Name unsupported spatial spline and helix path geometry; refuse 3D sketches
  before dropping spatial coordinates. Verify nonplanar chains of planar edges.
- Docs: explain SolidCraft 0.61 spatial path limits in README.md.
- Export sweep chains from missing path sketches and exactly representable model
  edges using auxiliary sketches. Preserve orientation and twist.
- Docs: describe supported sweep geometry and named option refusals in README.md.

### Formats
- Keep exact sketch loop selections for base flanges when optional profile evaluation
  fails. Unreadable definition or rule values produce named refusals.
- Docs: README.md describes the fallback; docs/fusion-bundle-6.md lists pending Fusion API checks.
- Export Fusion sheet metal base flanges and edge flanges on full edges (height and datum,
  angle, bend radius, flip, and bend position Inside or Start Edge) to SolidCraft's flange. The
  height, angle, and the Inside and Start Edge volumes were checked against Fusion's own bodies.
  Partial widths, corner overrides, edges that meet at a corner, and other bend positions stop
  with a named reason. Docs: README.md lists what maps and what is refused.

### History
- Read centered thin extrudes with Fusion's plural wall-location enum.
  Keep the earlier spelling compatible. Unverified wall placements retain named refusals.
- Docs: describe thin-wall coverage and placement limits in README.md.

### Formats

### Formats

### Formats
- Preserve base sheet body names and refuse unfold/refold when the input body identity is not established.
- Docs: record SolidCraft 0.61.0 golden verification in docs/fusion-bundle-6.md.
- The shared emitter writes whole-sheet unfold and refold steps, so an exporter can map a sheet-metal unfold that covers every bend.

### History
- Map explicit full-edge single hems to sheet.hem with outer-face length, inner-radius gap, and flip. Refuse rolled, teardrop, double, and partial hems by name.
- Docs: describe the hem contract and pending Fusion API verification in docs/fusion-hem.md and README.md.

### Formats
- Identify the splitting tool type when refusing split-face features. Report a
  named reason if the tool type cannot be read.
- Docs: describe the split-face limitation in README.md.

### Formats
- Refuse non-free loft end conditions with their section location and required
  evaluation instead of mapping continuity numbers to a different reference.
- Docs: describe loft end limitations in README.md and API verification in docs/fusion-bundle-6.md.

### Formats
- Give to-object revolve extents a precise surface-termination refusal instead of a generic extent blocker.
- Docs: describe supported revolve extents and the to-object limitation in README.md.

### History
- Distinguish unsupported face, occurrence, and unknown pattern selections.
  Refuse mixed body/feature selections explicitly and preserve feature-only
  and body-only patterns.
- Docs: document pattern selection boundaries and validation in docs/fusion-bundle-6.md.

### History
- Name the SolidCraft limitation when refusing independent tapers on two through-all
  extrusion sides; retain distance-based per-side taper mapping.
- Docs: clarify supported per-side tapers and the through-all limitation in README.md.
- Map slider X/Y joint-frame axes and signed travel limits; name unsupported custom directions and non-Z origin adjustments precisely.
- Docs: describe slider mappings and remaining verification in docs/fusion-bundle-6.md.

### Formats
- Export ANSI Unified thread designations, classes, handedness, and modeled or cosmetic settings.
- Read cylindrical thread face selections defensively and name unavailable selections.
- Docs: describe thread coverage and live Fusion verification limits in README.md.

### History
- Clarify the G2 fillet refusal: exact Fusion section and radius mapping to
  SolidCraft's restricted curvature section is not supported yet. Detect edge-set
  continuity before reading variable-radius geometry.
- Docs: explain the G2 mapping limitation in README.md.

### Assemblies
- Skip suppressed joints with an Info note and name unavailable joint API members.
  Planar root-component endpoints identify the missing root-local frame mapping.
- Docs: describe planar joint limitations and suppressed joint handling in README.md.

### Assemblies
- Isolate unreadable timeline ownership to a named item warning and explain missing exact body correspondence.
- Docs: record API verification and the shared emitter follow-up in docs/fusion-bundle-6.md.

### Command line and install
- `install-addin` puts the program beside the add-in, which runs it from there. Nothing has to be on `PATH`.

### Fixed
- **Export to SolidCraft** saves a `.sc` design under the name you choose when SolidCraft is installed. The script and model files go beside it, and no file is ever replaced. When SolidCraft is installed but does not start, as before Windows 10, the message says so instead of reporting a mismatch.
- `install-addin` replaces an earlier add-in only once the new one is complete, and puts the earlier one back when that fails.
- Keep assembly parts where Fusion shows them: a joint no longer turns or moves a part when SolidCraft opens the design. A joint that states a position the parts don't have is refused by name.
- Read every part position before the timeline is rolled back, so a posed joint exports at its pose, and put posed joints and moved components back after the export.
- Read axes, edges, and faces of a part in an assembly in the part's own space.
- Skip suppressed features and occurrences; they were exported as active.
- Export perpendicular and parallel sweeps as Fusion states them; the two were swapped.
- Measure a through-all extrude that adds material on the finished feature, so it ends where Fusion ends it.
- Refuse sketches with a curve that leaves the sketch plane instead of flattening it.
- Keep hidden bodies hidden.
- `validate` compares every body of an assembly where it stands, and says when a model lists no bodies to compare (`"compared": false`).
- Add per-OS release zips, SHA256 checksums, prerelease publishing, and offline packaging checks.
- Docs: describe zip installation and batch conversion in README.md.
- Add neutral-model extraction and emission for full-length sketch-path sweeps with
  perpendicular or parallel orientation. Twist, taper, guides, partial paths, and
  paths outside exported sketches retain named refusals. Recipe validation is pending.
- First version: the Fusion add-in, the neutral model schema, the `solidcraft-emit`
  library, and the `dutchman-export-fusion` module program.
- Exports sketches, construction planes, extrudes (distance, symmetric, two-sided, through
  all, up to a face or plane, start offsets, tapers), revolves, constant-radius fillets,
  holes (simple, counterbore, countersink, drill tips), mirrors, and splits. Profiles are
  picked by region. Features it can't rebuild stop with a named reason.
- A feature it can't rebuild is skipped with its reason and the rest of the design still
  exports; it never writes a shape that differs from Fusion's without a warning.
- The export never changes your design: it reads each feature with the timeline rolled to
  it, always puts the timeline back, never saves, and stops with an error if a body's
  volume, area, or center of mass changed.
