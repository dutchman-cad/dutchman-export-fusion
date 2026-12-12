# Shared drawings and SolidCraft 0.61

## CLI inventory

Verified with the released executable:

```sh
SC=/var/home/ray/builds/solidcraft-releases/0.61.0/solidcraft-0.61.0-linux-x86_64/bin/solidcraft-cli
"$SC" --help
"$SC" commands drawing --schemas
"$SC" commands --id drawing.view.base
```

`commands [FILTER] --schemas` lists the registry with input and output schemas.
`commands --id COMMAND` describes one command with its schemas. There is no
separate schema subcommand. The exact six input schemas, including all nested
parameter definitions, are preserved in
[solidcraft-drawing-commands.json](../model-schema/solidcraft-drawing-commands.json).
They preserve the registry parameter contracts. Headless support is verified separately.

| Command | Required parameters | Relevant optional parameters |
| --- | --- | --- |
| `drawing.create` | none | `name`, `source` (design file path), `projection` (`first` or `third`), `units`, `first_sheet_name`, `first_sheet_paper`, `omit_first_sheet_title_block`, `standard_views`, `template`, `font`, `language`, `line_group`, `tangent_edges` |
| `drawing.sheet.add` | none | `name`, `after` (sheet ID or name), `size`, `orientation`, `dpi`, `documents`, `excluded`, `line_group`, `title_block`, `title_block_overrides` |
| `drawing.view.base` | `sheet` (ID or name) | `view`, `scale`, `position_mm`, `source`, `shows`, `hide`, `hide_bodies`, `visual_style`, `reference_style`, `reference_hides_model`, `reference_shown_percent`, `tangent_edges`, `configuration`, `exploded`, `pose`, `overlays` |
| `drawing.view.projected` | `parent` (generated view ID), `side` | `place`, `axonometry` |
| `drawing.view.section` | `parent` (generated view ID), `line` | `place` |
| `drawing.dimension.add` | `view` (generated view ID), `kind` | `decimals`, `dry_run`, `line_through_mm`, `offset_mm`, `override_text`, `text`, `text_to_mm`, `tolerance` |

Paper `size` is `{standard: "a3"}` or `{custom: {sides_mm: [w, h]}}`.
Orientation is `landscape` or `portrait`. `first_sheet_paper` wraps `size`,
`orientation`, and optional `dpi`. Base `view` accepts front, back, top, bottom,
left, right, iso_front_right, iso_front_left, iso_back_right, iso_back_left,
and iso, or `{direction: [x,y,z], up: [x,y,z], origin?: [x,y,z]}`.
Scale is paper:model text such as `1:2`, between 1:100000 and 1000:1.
`position_mm` is the view centre in paper millimetres from the lower-left corner.
Base `source` selects occurrence subtrees with `{occurrences: [[ids…]]}`;
it is different from `drawing.create`'s external file source.

Projected `side` accepts left, right, above, below, above_right, above_left,
below_right, and below_left. `place` is `{at: [x,y]}` in paper millimetres or
`{aligned: distance}` for projected views. Section `line` requires `kind`,
`points`, and `arrows`; its points are in model millimetres on the parent's plane.
See the snapshot for exact section kind and arrow enums.

Dimension `kind` has one of linear, length, angle, radial, cylinder, sphere,
cone, silhouettes, faces, overall, chain, baseline, and ordinate. Radial takes
an edge with an optional `diameter` flag. References are associative model
corners, edges, or faces, including occurrence paths. Arbitrary paper points do
not establish association. `text_to_mm` uses absolute sheet coordinates;
`text: {at: [x,y]}` is relative to the view centre. Tolerance accepts
`{plus, minus}`, `{upper, lower}`, or `{fit: "H7"}`. Override text changes the
shown text while retaining the measurement.

Registry `enabled: false` for sheet and view commands means “open a drawing
first (drawing.open, or drawing.create)” in an empty session. These commands
exist. It does not mean drawings are absent.

## Shared contract and refusals

The optional `drawing` entity retains `dutchman-export.model/1`: adding an
optional property is additive. Drawing-only models still supply the existing
required source, units, parameters, timeline, bodies, and warnings fields;
the last four can be empty arrays. No schema bump is necessary.

A drawing names its `source_model`: `current` draws the emitted model; another
string is a SolidCraft design file path. Run with `--script-relative` to resolve
relative paths beside the script. The caller must supply that file; the emitter
does not open local files or substitute a model when a reference is missing.
Each view repeats its source reference and must match the drawing's source.
Multiple sources and source CAD paths are not mapped into a SolidCraft design.

Sheets have unique names, paper sizes in millimetres, ordered views, and
ordered dimensions. The emitter explicitly sets paper orientation, omits title
blocks, and preserves sheet order. Base views have unique names within a sheet,
a named orientation, a scale, and a position. Names are source identities for
refusals; SolidCraft allocates its own view IDs.

The whole drawing is refused on unsupported fields, source refusal records,
invalid paper, invalid placement, invalid scale, unsupported orientations,
source mismatches, dependent views, or dimensions. These errors include the
sheet and entity name where available. No drawing is partially emitted.
Custom camera bases, section depth, title blocks, annotations, tolerances,
and measured versus overridden dimension text have no exporter mapping yet.

Two verified blockers limit replay:

- `drawing.view.base` returns a generated ID. Projected views, sections, and
  dimensions require that ID. A name such as `front` is rejected with
  “`parent` must be a view's id”. The documented `run` script format has no
  result binding. The `.planned` registry entries have no input schemas and
  are not used as a substitute. These entities receive named refusals until a
  verified ID binding or another replay mechanism is available.
- `drawing.create` accepts a linked design, but adding its base view fails with
  “not supported yet: reading a linked design (#3890)”. External source views
  are refused. Drawing-only export currently holds sheets with an external
  source reference; it cannot replay the referenced model's views.

This is a foundation for the shared representation, not completed drawing
recipe support. Fusion D recipes and Inventor D05a, D07a, and D11a–D18a remain
blocked. Fusion extraction is outside this lane. Inventor must later add its
DrawingDocument adapter, centimetre conversion, reference resolution, and
explicit `.idw` routing before claiming support.

## Validation

`drawing_base` is a synthetic box with two sheets and front and top base views.
`drawing_external` is a drawing-only model with two empty sheets linked to
`source.sc`. Both goldens build with the released CLI. For the latter, first
build `tests/golden/box.solidcraft.json --save source.sc`, copy the drawing
script beside it, and use `--script-relative`. Keep generated files in `.lane/`.

Rust golden coverage compares both scripts and checks named refusals for
projected, section, detail, auxiliary, and broken views; dimensions; duplicate
sheets; source mismatches; linked source views; malformed positions; unsupported fields; invalid
scales; and unsupported orientations. The targeted Rust test was refused by
buildq's public-code CI policy and remains for GitHub CI.

## SolidCraft 0.62 replay investigation

Rechecked with the released 0.62.0 CLI. No verified way to assign a base view
an ID or bind its result inside a single command script was found. Dependent
views and dimensions remain refused. No emitter changes are warranted.

```sh
SC=/var/home/ray/builds/solidcraft-releases/0.62.0/solidcraft-0.62.0-linux-x86_64/bin/solidcraft-cli
"$SC" --help > .lane/cli-062-help.txt
"$SC" commands drawing --schemas > .lane/drawing-062-registry.json
"$SC" run .lane/control.json --results --param-check strict
```

To reproduce, copy the first ten commands of
`tests/golden/drawing_base.solidcraft.json` into `.lane/control.json`, keeping
the `commands` envelope. This ends with the Main sheet's base view. The
control exits 0 and returns a generated `view` ID with its sheet and scale.
Each probe below starts from that control independently and runs with the
same flags. Inputs and captured output are retained under `.lane/`.

| Probe | Change to control | Result (exit 1) |
| --- | --- | --- |
| Explicit ID | Add `"id":"front"` to base params | unknown key `id` |
| Explicit name | Add `"name":"front"` to base params | unknown key `name` |
| Name reference | Append `drawing.view.projected` with `{"parent":"front","side":"right"}` | `parent` must be a view's id |
| Fixed ID | Use parent `0000000000001` | the drawing has no view 0000000000001 |
| Expressions | Use parent `$front`, `${front.view}` or `{{front.view}}` | `parent` must be a view's id |
| Step bindings | Add `"bind":"front"`, `"result":"front"`, `"output":"front"` or `"as":"front"` to the base command object; append projected with parent `$front.view` | `parent` must be a view's id |
| Section name | Append `drawing.view.section` with `{"parent":"front","line":{"kind":"full","points":[[0,-20],[0,20]],"arrows":"right"}}` | `parent` must be a view's id |
| Dimension name | Append `drawing.dimension.add` with `{"view":"front","kind":{"linear":{"a":[0,0,0],"b":[40,0,0]}}}` | `view` must be a view's id |

The tested step-binding fields were accepted as extra envelope fields but
performed no substitution. They are probes, not documented runner features.
`run --results` exposes output to the caller; its usage documents no binding
or interpolation syntax. The 0.62 base input schema has neither `id` nor
`name`. Projected and section `parent` and dimension `view` still require a
13-character lowercase Crockford base32 ID. A valid ID alone does not create
or identify a view.

What is missing is a caller-assigned view identity or a documented runner
binding that substitutes the returned `view` into later parameters. An
external caller collecting results between separate invocations is not the
shared emitter's single static script. Projected views, sections and linear,
radial or angular dimensions therefore remain blocked. The existing 0.61
schema snapshot remains version-specific and was not replaced with 0.62 data.
