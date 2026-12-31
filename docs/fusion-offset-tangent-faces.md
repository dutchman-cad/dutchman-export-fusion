# Tangent faces across an offset

The reader first rolls to the marker before the step. `extract_offset_faces` reads
its picked faces, their interior points, the signed distance, and the tangent
chain found through their edges. `_tangent_state` saves points and normals and
`face_moves.shapes_of` saves the bodies' surfaces, bounds, areas, and neighbors.
The timeline reader's existing `finished` call puts the marker after the step;
`settle_offset_faces` first tests point containment, then compares those saved
surfaces with the bodies after the step. There is no added marker move or second
pass over the timeline. The existing later reading for an uncertain trial is
unchanged.

An ordinary offset can use up a narrow neighboring trim, split one trim into two,
join two trims on one surface, or remove a small chamfer or round in the slab swept
by a picked plane. Those changes invalidate a one-to-one face count comparison.
They do not by themselves say which surviving tangent surfaces were offset.

`tangent_offset` handles a changed face count. It groups candidates by surface kind
and queries a bounding-box tree before comparing surfaces. It checks oriented
plane normals and levels; cylinder axes, centers, senses, and radii; cone axes,
apices, and slopes (the angle); and torus axes, centers, senses, and both radii.
The existing distance and angular tolerances are unchanged. Position and trim
overlap reject a distant twin even if it has the same surface parameters. A dense
query with more than 200 candidates is refused rather than searched pairwise.

Connected split or merged trims with one surface and one motion are summed before
the existing motion, volume, box, and unchanged-face checks. Every surviving face
must be covered. A round traveling with a picked plane still has to pass the
existing tangent-travel check. A circular wall used up exactly at its axis has
zero final area; a trim entirely inside a neighboring picked plane's swept slab
can disappear. The volume check still has to pass. A disappearance elsewhere,
an unsupported surface change, or competing disconnected matches stays unproven.
The original refusal is kept, with the unmatched count when available.

When the step names its picked faces and signed distance but the changed topology
isn't proven, a trial takes those faces alone. This also covers a boss's foot round
or a small chamfer being used up where the remaining faces can't all be explained.
If the matcher has offset-matched neighbors, those go with the picks in the second
reading. One uncertain connected tangent patch can also offer the whole tangent
chain as a further reading. Duplicates are removed, and at most two alternatives
are saved. Each has a label and a reason. They enter through `ctx.tries`; the first
reading keeps exactly its previous refusal. Alternatives use `if_shape_differs`
and are accepted only after the rebuilt part matches all finished bodies. No
combinations of independent uncertainties in several bodies are generated. The
existing chamfer fallback is retained if this comparison cannot prove it.

A complete match still takes the proven selection without a trial. A step whose
picked faces or finite signed distance can't be read keeps its previous refusal;
this fallback doesn't infer missing picks or distances.

## Complete readings when a narrow face disappears

If the strict matcher cannot prove the move, one body's saved surfaces can also
be read one to one, excluding the consumed trims. A cylinder's radius must stay
the same or change by the signed offset. A torus's tube radius has the same two
choices. A torus with a different ring radius must still fit its coaxial cylinder
and its tangent plane before and after the move. A traveling cylinder must keep
two independent tangent contacts. These contacts must involve already explained
neighbors, with at least one driven by the offset. Traveling rounds cannot
explain one another in a circle without a moving support.

Every new face must have exactly one old image, and every old face without an
image must be explained. A lost face must lie wholly in an advancing plane's
swept slab, or in a gap whose two boundaries move toward each other far enough
to use up its old width. Its surviving neighbors must meet afterward. Box
projections bound the whole trim, rather than measuring only its sample point.
Several narrow trims can be consumed, but one unexplained trim refuses this
additional reading. Surviving split and merged trims still use the older matcher.

This search handles at most 200 old faces and visits at most 4,096 partial
correspondences. It retains at most two complete readings; a third reading or an
exhausted search budget refuses this fallback instead of choosing a result by
search order. The picks remain first. Only normal offsets are added to the
selection; rounds that keep their radii follow their supports. A changed torus
tube is selected, while a change to its ring radius alone follows the cylinder.
Each complete reading is only a trial through the same rebuild comparison as the
other tangent readings. It adds no face deletion or guessed healing command.
Whether the modeling kernel can actually consume the face is left to that
comparison, and a failed rebuild retains the refusal.

## Property reads and limits

The matcher uses only the snapshots already needed by the old body fallback. It
adds no surface, evaluator, area, box, or physical-property reads to either body
snapshot, and no calls per candidate comparison. Saving tangent keys adds one
`body`, one `name`, and one `tempId` property read per tangent neighbor. For a
500-face body with one picked face and 499 tangent neighbors, that is 1,497 extra
property reads; with no tangent neighbors it is zero. If a face has no integer
`tempId`, the existing token helper is used instead. All of these reads are inside
the guarded snapshot block. A property failure costs this step, not the export.
The 500-face stand-in test also bounds the number of surface comparisons.

The equal-count matcher and the point-containment proof remain in place. Complex
splits onto different surfaces, several uncertain patches, general curved-surface
travel outside the supported contacts, offsets past a circular wall's axis, and dense overlapping trims are not
newly proven. Linked designs retain the refusal because their timeline is not
rolled.

## To check in Fusion

There is no live application in this lane. Confirm the stand-in cases on small
parts: a boss whose round stays, pocket bottom rounds traveling with the bottom,
a used-up neighbor, a split trim, merged trims, and equal-distance mirrored twins.
Check the saved cone axis/slope and torus parameters before and after trimming,
and verify a disappearing chamfer against the volume check. Confirm that the
first export keeps its refusal when a boss's foot round is used up. Check that its
trial takes only the named picks first, then any offset-matched neighbors, then
the whole ambiguous chain when offered, and only a matching rebuilt part keeps
it. Verify the added key-read
count and that the timeline marker takes the same path. No new API names are
used; all surface and key properties already occur in the reader.

Also check a rounded rim meeting a shallow groove. Do it once with a gap that
survives, and once with one or two narrow walls consumed. Check traveling cylinders at slanted
corners and a torus following its moved cylinder without changing tube radius.
Check changed ring and tube radii separately. Confirm that an unexplained lost
face still refuses the new reading and that two complete readings are tried
separately. In particular, verify whether the offset command can consume each
trim by itself; the snapshot match does not establish kernel healing support.
