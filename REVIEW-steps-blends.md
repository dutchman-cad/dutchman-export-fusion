# Review of fillets, chamfers, rules, full rounds, drafts, and shells

This reviews the refusal paths in `addin/extract/features.py`, `full_round.py`,
`chamfer_sides.py`, `draft_faces.py`, and `unpicked_blend.py`, including the older
`find_rounding` / `settle_rounding` path for steps shared between parts. Related
timeline checks still apply. Repeated messages with the same cause are grouped below;
the function names identify the corresponding checks.

The three groups mean:

- **Fusion gives no data:** the current read supplies no usable settings, selections,
  identity, or geometric proof. This includes contradictory geometry and invalid values.
  It does not claim that no future API or stronger proof could supply them.
- **SolidCraft has no such step:** the current shared schema and emitter cannot express
  this variant exactly, or their known behavior differs. It does not claim that a future
  target or a separately proven decomposition could never express it.
- **We could do it:** an exact reduction to an existing step was established and implemented
  here. Cases that would require an unverified API or a new geometric proof stay in one
  of the first two groups, with that limitation stated.

No design or real-world frequency data was available. Priority follows ordinary constant
sizes and face picks first. No new Fusion API property or enum name was introduced.
No network access, conversions, cargo builds, design edits, saves, or extra timeline
movements were used. The three excluded recording modules were left unchanged.

## We could do it: implemented

| Case previously refused | Exact reduction and remaining checks | Tests |
| --- | --- | --- |
| Constant-radius topology rule with readable face or feature picks | The face list does not list the subset of edges. Use the existing before/after lost-pick proof to recover that subset. Every removed sharp edge needs a round, every new face needs an explanation, unchanged surfaces must remain, and every stated radius must be shown. Numeric topology values are never interpreted as convex or concave. | `test_unpicked_blend.py`: topology rule tests cover both filter values, convex and concave results, a wrong radius, a vanished face, and two-offset refusal. |
| Face-picked two-distance chamfer with exactly equal distances | Read both finite positive distances, require exact equality, then use the equal-distance face reader. Keep its seam, sharpness, tangent-chain, corner, and multi-set separation checks. Flip is irrelevant when the two distances are equal. | `test_blend_equal_sets.py`: both flips, duplicate picks, unequal and nonfinite values, smooth edges, chain escape, independent formulas, and failed reads followed by a valid step. |
| Variable-radius set with setbacks whose end and middle radii are all equal | Apply the existing constant-law reduction before deciding whether the set has changing radii. The existing radius equality tolerance is unchanged. Nonfinite radii and positions now refuse explicitly. A genuinely changing middle radius still refuses setbacks. | `test_blend_equal_sets.py`: constant reduction, differing middle radius, all nonfinite fields, and independent formulas. |
| Several setback sets with exactly one radius | Require exact equality of every set's finite positive radius, expand each set's own tangent chain, deduplicate its edges, and write one constant set. Keep the equal setback distance, continuity, weight, edge-only selection, and single-radius restrictions. | `test_blend_equal_sets.py`: constant and reduced-variable sets, separate chain flags, duplicate edges, and unequal radii even very close together. |

Equal values with different formulas do not retain one arbitrarily chosen formula.
`formulas.only` keeps a shared formula only when every contributing size has it;
otherwise the normal export note says that only the number was kept.

Each reduction is described in `docs/fusion-steps.md`. No schema or emitter change was
needed: fillets still use constant edge sets and setbacks, chamfers use equal distance,
and rules use explicitly proven edge points with tangent expansion off.

## Fusion gives no data: keep refusing without proof

### Fillets and rules

| Refusal family | What is missing or contradictory |
| --- | --- |
| `_fillet_set_edges`: unreadable tangent chain; unspecified tangent-chain setting when additional edges exist | No proven list of edges for a split or merged set. The new setback merge uses this same check. |
| `extract_fillet`: no edge sets or readable edges; suppressed step or unopened linked design with no picks | No input edge selection at the required timeline position. Existing lost-pick recovery is still tried only where its before/after proof is available. |
| Separate `ChordLengthFilletEdgeSet` wrapper | The contract can emit `chord`, and an existing constant-set `isChordLength` path does. The separate wrapper has no verified size mapping in this repository. Do not invent a width property. |
| `_faces_picked`, `_fillet_of_faces`: feature supplies no faces; no sharp edge in a set; unreadable chain | No proven edge list for the selected face or feature. |
| `_fillet_of_faces`: suppressed face-picked fillet or unopened linked design | No result together with the original face boundaries. |
| `settle_fillet`: no generated faces, no unique round at an edge, unexplained generated face, unreadable result, or unavailable geometry module | The exact selection or radius cannot be proved. All these checks remain in effect. |
| `_rule_fillet_picks`, `_rule_fillet`: no settings, no readable faces, or no edge between the two sides | No rule selection. Existing shape recovery can already resolve some missing-pick cases. |
| `extract_rule_fillet`: legacy `RuleFilletFeature` has no evaluated edge sets | No verified selection for this separately registered legacy type. Do not invent settings properties for it; the implemented topology path is for the existing `FilletFeature` rule representation. |
| `extract_fillet`: missing setback distances or vertices; no evaluated setback corners | No corner distances or locations. |
| `_variable_radii`: missing end radii, mismatched middle radii and positions, invalid sizes, nonfinite values, too many or nonseparate positions | No valid radius law. The preexisting count, ordering, zero, and tolerance restrictions remain. |
| `_RoundedEdge`: missing arc center or axis; arc ends not on the arc | No exact arc geometry. |
| `_RoundedEdge.read_sides`, `_read_chain_sides`: unreadable faces or normals, a smooth or folded edge, faces not running straight away from the edge, or sides not continuing smoothly | No valid rolling-radius proof between those faces. |
| `_chain_proof`: unreadable chain; hidden finished round in a suppressed step or unopened link | No complete chain or result with which to prove the radius law. |
| `settle_variable_fillets`, `_prove_radii`: unreadable borders, missing measured radius, or finished radii inconsistent with any supported start and law | No exact mapping of the law to the finished round. Existing optional proof for a single straight edge is unchanged. |
| `_split_fillet_sets`: unavailable vertices | Cannot exclude a shared corner before splitting. |
| `_in_pick_order`: overlap with unavailable chain information or edge ends | Cannot establish a safe split in pick order. |
| `full_round.picked`, `_named`: missing or empty full-round face sets or side/center faces; wrong selection type | No verified full-round faces. Existing names are reused only; no alternative property is assumed. |
| `full_round.extract`: suppressed full round or unopened linked design | Cannot read the wall and its result together. |
| `full_round._plane`, `shape_of`: unknown outward normal, inconsistent side orientation, or bad adjacency | No proven wall with two outward-facing sides and one entire edge on each side. |
| `full_round._fields`: no side point surviving the other rounds | No stable way to select the later faces. |
| `full_round.settle`: missing or unreadable result, unavailable geometry module, wrong cylinder radius/axis, missing half of the round, or unexplained extra face | The result does not prove exactly the proposed full round. |

`full_round.of_two_rounds` also declines a substitution when the wall cannot be read,
the candidate walls share edges, or a later repeat may use the step. This leaves the
original rounds in place; it is not itself an unsupported step. A conflicting corner
still has to pass the ordinary fillet checks.

### Chamfers

| Refusal family | What is missing or contradictory |
| --- | --- |
| `_chamfer_entry`: empty or unknown edge-set kind | No recognized equal-distance, two-distance, or distance/angle definition. |
| `_chamfer_parts`: missing or invalid first/second distance or angle | No usable sizes. |
| `_chamfer_set_edges`: no selections, faces with no edges to cut, or other selection types | No usable edge list. Existing before/after recovery may still prove missing picks. |
| `_chamfer_face_edges`: boundary not between two faces, unreadable normals, or tangent chain extending beyond the selected face | No proven equal-distance face boundary. Normalizing equal two-distance picks retains these checks. |
| `chamfer_sides._read`: missing coedges or outward normals | Cannot identify the face for the first size. |
| `chamfer_sides._flips`, `_groups`: unknown smooth continuation or unreadable ends for mixed reference ordering | Cannot decide reference faces or exclude shared corners. |
| `_split_chamfer_sets`: unlisted tangent edges, unavailable angle reach, unreadable ends or boxes | Cannot prove that each split step leaves the other steps' edges unchanged. |
| `_check_chamfer_corners`: unavailable vertices for a special corner | Cannot establish whether the special corner is applicable. |
| `chamfer_sides.prove`: sizes shown on opposite faces or different sizes in the finished chamfer | The settings and the finished result disagree. The existing proof is a contradiction check, not complete result verification; this work does not broaden it. |

Failure to prove `_flat_corners` is normally a note and an alternate existing chamfer,
not an `Unsupported` or `LostInput` exception. This work does not change that behavior.

### Shells

| Refusal family | What is missing or contradictory |
| --- | --- |
| `shell_walls`: no positive valid inside or outside thickness | No valid shell wall size. |
| `extract_shell`: missing explicit removable face selections or body selections | Direct face export is unavailable. The existing recovery path already supports body picks and closed hollow bodies when every wall is proven. Replacing body picks by no opened faces without that proof would be unsafe. |
| `_check_openings`, `runs_smoothly`: unreadable face edges or outward normals | Cannot rule out the known tangent-opening mismatch. |
| `_box`, `_shell_growth`: missing evaluated box or outward normal | Cannot prove the two-sided shell's outside growth. |
| `settle_shell`: no unique result body or wrong grown box | The result does not prove the expected two-sided placement. |
| `unpicked_blend._walls`: coincident faces whose opened member is unknown, only one wall side, changed outline despite a retained wall, or no wall of the stated thickness | Before/after surfaces do not uniquely determine the openings and thickness. |
| `_walls`: new faces not accounted for by walls/opening rims, or no face with a wall | The result is not the proposed shell. |
| `_shell_rows`: unchanged bodies or inner-shell volume changing the wrong way | No shell effect or contradictory evidence. Unchanged bodies yield `NothingHere`, rather than an editable guessed step. |

### Drafts

| Refusal family | What is missing or contradictory |
| --- | --- |
| `_angles`, `extract_draft`: unknown draft type or angle definition, missing plane/input faces, nonplane pull reference, or invalid angle | No recognized settings sufficient for a plane/parting-line draft. No new angle or pull API is assumed. |
| `extract_draft`: suppressed draft or unopened linked design | No before/after surfaces to decide the sign and sides. |
| `_outline`, `_shape`: unreadable outline, outward normal or radius; inconsistent cylinder/cone normal | No valid analytic face to compare. |
| `_chained`: tangent chain cannot be read | Cannot establish which additional faces move. |
| `_why_not`: finished plane/cone has the wrong angle, hinge, or surface | The finished face is not exactly what the settings give. |
| `_solve`: result has multiple possible source faces; selected or tangent face has no explained result; side/face counts or angles do not match | No unique complete decomposition into drafts and, where necessary, face splits. |
| `_pick`, `_steps`: no point inside the wanted face or no point surviving earlier drafts | No stable selection for the proposed sequence. |
| `settle`: a face needs a split but no exported step names its body | No reliable target for the split. |

### Shared recovery paths

| Refusal family | What is missing or contradictory |
| --- | --- |
| `unpicked_blend._start`, `_read`, `_edge`: unreadable before/after bodies, no solid body, duplicate body names, unavailable edges, or unopened linked timeline | No complete, uniquely identified comparison set. |
| `_surfaces`: an original face disappears/changes surface or the number of faces on an original surface increases | Different selections could explain the change. |
| `_picked_edges`: gone edge beside freeform geometry, no new blend along it, or different sizes along the same edge | No unique size and edge explanation. |
| `_rolled_size`, `_check_new`: a freeform round fits two radii; a new face fits incompatible edges/sizes; an unexplained new face | No unique complete explanation of generated faces and corners. |
| `_check_radii`, `_chamfer_fields`, `_blend_rows`: measured and stated sizes disagree, or a stated radius/set has no new face | The proposed step is contradicted or incompletely proved. |
| `_check_away`: a face away from the blend changes | The blend does not explain the entire step. |
| `_check_listed`, `settle`: new face absent from the feature's list, changes on another component, or appeared/vanished bodies | The result cannot be attributed to the proposed local step. |
| `check_bodies`: necessary target body has no exported name | No unambiguous body selection, especially for a closed shell or touching bodies. |
| `find_rounding`, `settle_rounding`: unavailable bodies/geometry, vanished body, or new-face count and positions do not uniquely match gone edges | The older shared-part recovery also lacks proof. It retains all its checks. |

Failed property reads keep their exception text through the existing guarded feature
reader or the new guarded chamfer normalizer. No recursive object traversal was added;
tangent chains keep the existing bounded-by-deduplication traversal.

## SolidCraft has no such step: keep refusing these variants

The evidence is the shared schema's `fillet`, `chamfer`, shell fields, `draft`, and
`split_face`, together with `emit_fillet`, `emit_shell`, `emit_chamfer`, and the native
draft emission in `crates/solidcraft-emit/src/lib.rs`. A schema field alone is not proof
that the two kernels give the same shape.

| Variant / refusal family | Current target limitation |
| --- | --- |
| G2 continuity and nonunit tangency weight | No matching section/weight in the shared fillet contract. The corner option named `g2` is a setback policy, not a G2 section. |
| Asymmetric/two-radius fillet | The shared contract has one radius at a cross-section. Variable end radii are along an edge, not on opposite sides. |
| Several chord-length sets | Current emitter requires one set for `chord`. A split needs a separate proof that the sets cannot affect one another; no such proof is added here. |
| Unequal setbacks on the edges of one corner | Target takes one setback distance per vertex. |
| Setbacks with different radii, or with a genuinely variable radius | Target corner/setback policy requires one constant-radius set. Exactly equal sets are the implemented exception because they are that one set. |
| Setback corners split between parts | Current exporter cannot state proven per-part setback ownership. No decomposition is assumed. |
| Face/feature picks with setbacks or chord length | Existing face proof assumes a plain constant round, not those corner/section policies. Equal-variable sets without these policies already reduce to constant rounds. |
| Closed or branching changing-radius chain | No unique open start-to-end law in the contract. |
| Changing-radius chain on other curves, nonsmooth chain, or incomplete tangent chain | Current target law and rolling proof cover only a whole smooth open chain of lines/arcs with the supported sides. |
| Arc in a multi-edge radius law, sharp middle-radius changes on an arc, or arc seam splitting | Target curve parameterization may move the radii. Existing bounded-position proof may accept sufficiently small differences; otherwise the exact mapping is not established. |
| Overlapping rounds sharing a corner, or an earlier round consuming the wall | One target step needs a different overlap priority; splitting would lose the shared corner or later edge. Existing opt-in comparison paths are unchanged. |
| Full-round nonflat sides/wall, nonparallel sides, inward slot floor, multiple faces per side/center, nonrectangular wall, or nonsquare end faces | Existing full-round target takes three flat faces with parallel sides and the stated four-straight-edge/end conditions. |
| Repeat of an exported full round | Existing target cannot repeat a full round. Pair-of-round substitutions deliberately decline when a later repeat may need the original. |
| Unequal face-picked chamfer | No proven per-edge reference face for the picked face. The implemented exact-equality reduction removes this ambiguity only for equal distances. |
| Smooth edge in a chamfer face selection | No sharp edge to chamfer; it is not safe to reinterpret the face pick. A closed-face seam remains skipped as before. |
| Chamfer sets that meet or whose proven reaches overlap; open curved edges or nonsquare ends in a split | Sequential target steps cannot be proved independent. |
| Unequal chamfer faces tied upward, swapping upward order along an edge, or meeting edges needing opposite reference order | Target exposes one reference flip per step, with its own face ordering. No exact mapping for these cases. |
| Blended chamfer corner with three or more edges; unknown special corner at a meeting | No matching corner policy in the shared chamfer contract. |
| Rounded shell offsets | Current shell contract/emitter has no rounded-corner mode. |
| Unequal inside/outside shell thicknesses | Target's `both` puts half one thickness on each side. Composing two shells is not proved equivalent. |
| Tangent opened shell face beside a face that stays | Known different wall termination. Retain `SMOOTH_OPENING`, including in recovered shells. |
| Two-sided shell directly selecting faces on several bodies | One shell command targets one body; a proven per-body decomposition is not provided by this direct path. Existing recovered shells can split by body where their full wall proof succeeds. |
| Draft on other surfaces or a cylinder/cone not along the pull | Current analytic target/proof covers planes and coaxial cylinders/cones only. |
| Curved/oblique parting line on a round face, multiple hinges across one surface | No proven single-plane hinge for the target step. |
| Draft with unaccounted freeform tangent faces | No exact target surface or complete result proof. |

The remaining special cases are not promoted to “we could do it” based solely on a
schema field or the possibility of writing several commands. They need either verified
source data or a proof that those commands preserve the complete result.

## Validation

- `tests/py/test_blend_equal_sets.py`: **31 passed**, using small stand-ins and model
  schema validation. No conversion or real design was used.
- The added topology-rule tests and existing fillet, chamfer, draft, shell, and recovery
  regression tests remain for draft CI. The focused normalization run took about one
  minute; no full local suite was run.
- Syntax checks parsed all four changed/new Python files, and `git diff --check` passed.
- Fusion execution and geometric rebuilding were unavailable and were not attempted.
- URLs fetched: **none**. The task forbids network access; only existing API uses and
  repository evidence were used.

## To check in Fusion

- On a small stepped block, make each topology rule with constant radius and readable
  face picks. Verify that the before/after reader retains only the rounded convex or
  concave edges, and refuses a whole vanished wall or unreadable result.
- Confirm both all-edges and between-faces rule selection modes still expose the same
  settings before the step. No numeric convex/concave enum mapping is relied upon.
- Make a face-picked two-distance chamfer with equal sizes and each flip. Confirm its
  shape is the equal-distance chamfer, including multiple boundary edges and seams.
- Make one constant-law variable set with a setback, and multiple equal-radius setback
  sets with different tangent flags. Check the full corner shape and the expanded edges.
- Give equal sizes independent formulas and then change one size. The next export must
  take the ordinary unequal-size path, rather than preserving a false shared formula.
- Verify version-specific full-round properties already used by the exporter and any
  distinct chord-length wrapper against the public API reference before adding a new
  mapping. Their alternative API names and semantics remain unverified here.
