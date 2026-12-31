//! Turns a neutral model (`dutchman-export.model/1`) into a SolidCraft command
//! script: `{"commands":[{"command":ID,"params":{...}}]}`.
//!
//! The command ids and parameters come from `solidcraft-cli commands --id <id>`
//! and the `solidcraft-modeling` skill that ships with SolidCraft.

mod formulas;
mod parameters;
mod sketch_relations;
mod step_file;

pub use parameters::{parameter_names, with_parameter_names, ParameterNames};

use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

/// The schema string a model must carry.
pub const MODEL_SCHEMA: &str = "dutchman-export.model/1";

/// The key of the only part of a model that is not an assembly.
pub const SINGLE_PART: &str = "part";

/// A part written as its stored shape instead of its steps.
#[derive(Debug, Clone)]
pub struct StoredPart {
    /// The part's document key in the assembly, or [`SINGLE_PART`].
    pub key: String,
    pub reason: String,
}

/// The result of an emit: the script and what could not be carried over.
#[derive(Debug, Clone)]
pub struct Emitted {
    pub script: Value,
    pub sidecars: Vec<Sidecar>,
    pub warnings: Vec<String>,
    /// Informational losses that do not prevent geometry emission.
    pub infos: Vec<String>,
    /// Emitted names of the solid bodies that a script command created under a
    /// known name. Only these can be addressed by `browser.visibility`.
    pub named_bodies: Vec<String>,
    /// The subset of `named_bodies` that the model records as hidden. The script
    /// hides them with a trailing `browser.visibility` command.
    pub hidden_bodies: Vec<String>,
    /// Names of the sketches that the model records as hidden and the script creates. The
    /// script of a part hides them; an assembly hides them once for all placements of the part.
    pub hidden_sketches: Vec<String>,
    /// Whether every solid body of the model is in `named_bodies`.
    pub all_bodies_named: bool,
    /// The parts written as their `stored` shape instead of their steps.
    pub stored: Vec<StoredPart>,
    /// In an assembly, the components of the parts that end with exactly one body.
    pub single_body_parts: Vec<String>,
    /// In an assembly, the key of the part that each component of the script holds. Parts can
    /// share a name, and a part with mirrored placements has a second component.
    pub part_of_component: BTreeMap<String, String>,
}

/// A relative, generated filename and its STEP contents. Writers save these
/// beside the script and run it with `--script-relative`.
#[derive(Debug, Clone)]
pub struct Sidecar {
    pub path: String,
    pub text: String,
    pub body_name: String,
    /// The names of all bodies in the file, `body_name` first: those of several Fusion bodies when
    /// their files were put together. A Fusion body of separate lumps has one for each.
    pub pieces: Vec<String>,
}

/// Where the label of each solid in a STEP file starts, right after `KEYWORD(`. A solid with an
/// inner void has a keyword of its own. A file without a solid gives its one surface body.
/// Empty when the file holds neither, or several surface bodies.
fn shape_labels(text: &str) -> Vec<usize> {
    let mut starts: Vec<usize> = ends_of(text, "MANIFOLD_SOLID_BREP(")
        .chain(ends_of(text, "BREP_WITH_VOIDS("))
        .collect();
    if starts.is_empty() {
        starts = surface_labels(text);
        if starts.len() != 1 {
            starts.clear();
        }
    }
    starts.sort_unstable();
    starts
}

/// The places right behind each `keyword`.
fn ends_of<'a>(text: &'a str, keyword: &'static str) -> impl Iterator<Item = usize> + 'a {
    text.match_indices(keyword)
        .map(move |(at, _)| at + keyword.len())
}

/// Where the label of each surface body in a STEP file starts.
fn surface_labels(text: &str) -> Vec<usize> {
    ends_of(text, "SHELL_BASED_SURFACE_MODEL(").collect()
}

/// A STEP string label with the comma behind it.
fn step_label(name: &str) -> String {
    format!("'{}',", name.replace('\'', "''"))
}

/// The text with its shapes labeled `names`, in order. None when a label is neither empty nor
/// the one in `old`, or the counts differ.
fn relabel(text: &str, old: &[String], names: &[String]) -> Option<String> {
    let mut starts = shape_labels(text);
    if starts.is_empty() && old.len() > 1 {
        // A file of several surface bodies that were put together here.
        starts = surface_labels(text);
    }
    if starts.is_empty() || starts.len() != names.len() || old.len() != names.len() {
        return None;
    }
    let mut out = String::with_capacity(text.len() + 64);
    let mut done = 0;
    for ((start, old), name) in starts.into_iter().zip(old).zip(names) {
        let gap = text[start..].len() - text[start..].trim_start().len();
        let label = start + gap;
        let old = step_label(old);
        let length = [old.as_str(), "'',"]
            .into_iter()
            .find(|had| text[label..].starts_with(had))?
            .len();
        out.push_str(&text[done..label]);
        out.push_str(&step_label(name));
        done = label + length;
    }
    out.push_str(&text[done..]);
    Some(out)
}

/// The text with a stated accuracy of 0.001 mm where Fusion states 0.01 mm. Fusion writes 0.01 mm
/// into every file, whatever the shape needs, and SolidCraft then reads a face of that size as
/// having no area: the body came over as an open surface, without that face.
pub fn fine_accuracy(text: String) -> String {
    stating(text, &["0.01"], "0.001")
}

/// The key of a stored row whose shapes state ten times that accuracy. SolidCraft takes the stated one
/// for the size of the gaps in a body, and refuses rounds and chamfers that pass a corner by less.
pub const FINER: &str = "finer";

/// Whether a stored row has a shape that can state a finer accuracy.
pub fn can_be_finer(item: &Value) -> bool {
    let known = |text: &str| stated(text, "0.01") || stated(text, "0.001");
    str_of(item, "kind") == Some("base_step")
        && arr_of(item, "step_bodies")
            .iter()
            .any(|body| str_of(body, "step_text").is_some_and(known))
}

fn accuracy(mm: &str) -> String {
    format!("UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE({mm}),")
}

fn stated(text: &str, mm: &str) -> bool {
    text.contains(&accuracy(mm)) && text.contains("SI_UNIT(.MILLI.,.METRE.)")
}

/// The text with the accuracy `to` where it states one of `from`.
fn stating(text: String, from: &[&str], to: &str) -> String {
    match from.iter().find(|mm| stated(&text, mm)) {
        Some(mm) => text.replace(&accuracy(mm), &accuracy(to)),
        None => text,
    }
}

// One face moved straight, or turned about an axis, with the faces around it following.
fn move_face(item: &Value, name: &str) -> Result<Value, String> {
    let triple = |key: &str| -> Result<Option<Value>, String> {
        let Some(value) = item.get(key) else {
            return Ok(None);
        };
        let finite = |v: &Value| v.as_f64().is_some_and(|n| n.is_finite() && n.abs() < 1e9);
        match value.as_array() {
            Some(a) if a.len() == 3 && a.iter().all(finite) => Ok(Some(value.clone())),
            _ => Err(format!("{name}: move face: {key} must be three numbers")),
        }
    };
    let face = triple("face")?.ok_or_else(|| format!("{name}: move face: no face"))?;
    let mut params = json!({"name": name, "face": face});
    if let Some(body) = item.get("body").and_then(Value::as_str) {
        params["body"] = body.into();
    }
    if item.get("angle_deg").is_some() {
        params["angle"] = need_num(item, "angle_deg", "move_face")?.into();
        for key in ["axis", "origin"] {
            params[key] = triple(key)?.ok_or_else(|| format!("{name}: move face: no {key}"))?;
        }
    }
    match triple("translate")? {
        Some(translate) => params["translate"] = translate,
        None if params.get("angle").is_none() => {
            return Err(format!("{name}: move face: no move"));
        }
        None => {}
    }
    Ok(params)
}

// Only explicitly named shapes can be mapped without guessing the importer's
// generated names. Wires, assemblies and shapes with another name refuse.
fn base_steps(
    item: &Value,
    index: usize,
    named_bodies: &HashSet<String>,
) -> Result<(Vec<Value>, Vec<Sidecar>), String> {
    let bodies = arr_of(item, "step_bodies");
    if bodies.is_empty() {
        return Err("the stored shape has no STEP geometry".into());
    }
    let mut commands = Vec::new();
    let mut sidecars = Vec::new();
    let mut taken = named_bodies.clone();
    taken.extend(
        bodies
            .iter()
            .filter_map(|body| str_of(body, "name").map(str::to_string)),
    );
    for (j, body) in bodies.iter().enumerate() {
        let name = need_str(body, "name", "base STEP")?;
        let text = need_str(body, "step_text", name)?;
        // Fusion keeps separate lumps as one body; SolidCraft reads a body for each. The file
        // states their names, so any that no other body has will do.
        let mut pieces = Vec::new();
        let mut number = 1;
        for _ in shape_labels(text) {
            let mut piece = name.to_string();
            while !pieces.is_empty() && !taken.insert(piece.clone()) {
                number += 1;
                piece = format!("{name} ({number})");
            }
            pieces.push(piece);
        }
        // A copy of another component's body has the name it has there in its file.
        let label = str_of(body, "label").unwrap_or(name);
        let had = vec![label.to_string(); pieces.len()];
        let text = Some(name)
            .filter(|name| !name.is_empty())
            .and_then(|_| relabel(text, &had, &pieces))
            .map(|text| match item[FINER] == json!(true) {
                true => stating(text, &["0.01", "0.001"], "0.0001"),
                false => fine_accuracy(text),
            })
            .ok_or_else(|| format!("stored body {name:?}: the STEP shapes must carry its Fusion name, so the same body can be found in the exported design"))?;
        let path = format!("base-{index}-{j}.step");
        let component = if item["fixed"] == true {
            format!("{} ({})", str_of(item, "name").unwrap_or("Fixed"), j + 1)
        } else {
            format!("__base_{index}_{j}")
        };
        commands.push(cmd(
            "file.insert_step",
            json!({"path":path,"name":component,"link":false,"names":"solid","up":"z"}),
        ));
        commands.push(cmd(
            "component.move_bodies",
            json!({"bodies":pieces,"component":"root"}),
        ));
        commands.push(cmd("component.activate", json!({"component":"root"})));
        // A fixed piece can contain several disconnected lumps. It is one tool body, just as
        // Fusion's snapshot is one body, so keep those lumps together before a later combine.
        if item["fixed"] == true && pieces.len() > 1 {
            commands.push(cmd(
                "solid.combine",
                json!({"target": pieces[0], "tools": pieces[1..], "operation": "join",
                    "keep_tools": false, "touching": "one_body",
                    "name": format!("{} grouped", str_of(item, "name").unwrap_or("Fixed"))}),
            ));
        }
        sidecars.push(Sidecar {
            path,
            text,
            body_name: name.into(),
            pieces,
        });
    }
    Ok((commands, sidecars))
}

/// The key of a stored body that has to keep a file of its own. [`surface_files`] says which could
/// share one, and this is set for those that SolidCraft didn't read right from it.
pub const OWN_FILE: &str = "own_file";

/// Several surface bodies of a stored step in one STEP file.
#[derive(Debug, Clone)]
pub struct SurfaceFile {
    /// Their places among the step's bodies.
    pub members: Vec<usize>,
    pub text: String,
    /// The name of each in the file, in the order of `members`. Each is there once.
    pub names: Vec<String>,
}

/// The files that [`emit`] would put the surface bodies of a stored step into, to try them in SolidCraft
/// first. The bodies only have other names in them.
pub fn surface_files(bodies: &[Value]) -> Vec<SurfaceFile> {
    let mut members = Vec::new();
    let mut texts = Vec::new();
    let mut taken = HashSet::new();
    for (at, body) in bodies.iter().enumerate() {
        let (Some(name), Some(text)) = (str_of(body, "name"), str_of(body, "step_text")) else {
            continue;
        };
        // As in `share_files`, a second body of the same name keeps a file of its own.
        if !taken.insert(name) || body[OWN_FILE] == json!(true) || surface_labels(text).len() != 1 {
            continue;
        }
        let label = str_of(body, "label").unwrap_or(name).to_string();
        if let Some(text) = relabel(text, &[label], &[format!("surface-{at}")]) {
            members.push(at);
            texts.push(fine_accuracy(text));
        }
    }
    let alone = vec![false; texts.len()];
    step_file::together(texts, &alone)
        .into_iter()
        .filter(|(group, _)| group.len() > 1)
        .filter(|(_, text)| shape_labels(text).is_empty())
        .map(|(group, text)| {
            let members: Vec<usize> = group.into_iter().map(|at| members[at]).collect();
            let names = members.iter().map(|at| format!("surface-{at}")).collect();
            SurfaceFile {
                members,
                text,
                names,
            }
        })
        .collect()
}

/// Move a file's single solid or several surface bodies with the import that made them. Moving a body
/// adds a step to SolidCraft's timeline, each step keeps a list of all bodies, and so the memory of
/// thousands of bodies grew with the square of their number. Moving the import adds none. A file with
/// several solids keeps its moves, because they also say which lumps are one body. This runs after
/// body names are tracked, colors assigned, files shared, and assembly names qualified: those still
/// use the body moves. The import is found by its name, so in an assembly it gets that of the part's
/// folder too: another part has a `__base_0_0` as well.
fn move_whole_files(commands: &mut Vec<Value>, sidecars: &[Sidecar]) {
    let whole: HashSet<&str> = sidecars
        .iter()
        .filter(|file| file.path.ends_with(".step"))
        .filter(|file| {
            if file.pieces.len() == 1 {
                file.text.contains("MANIFOLD_SOLID_BREP(") || file.text.contains("BREP_WITH_VOIDS(")
            } else {
                file.pieces.len() > 1 && shape_labels(&file.text).is_empty()
            }
        })
        .map(|file| file.path.as_str())
        .collect();
    if whole.is_empty() {
        return;
    }
    let mut import: Option<Value> = None;
    let old = std::mem::take(commands);
    for mut command in old {
        let kind = command["command"].as_str().unwrap_or("").to_string();
        if kind == "file.insert_step" {
            let path = str_of(&command["params"], "path").filter(|path| whole.contains(path));
            import = path.map(|path| {
                let name = command["params"]["name"].as_str().unwrap_or("");
                match path.split_once('/') {
                    Some((part, _)) => json!(format!("{name} ({part})")),
                    None => json!(name),
                }
            });
            if let Some(name) = &import {
                command["params"]["name"] = name.clone();
            }
        } else if kind == "component.move_bodies" {
            if let Some(feature) = &import {
                let moved = cmd(
                    "component.move_features",
                    json!({"features": [feature], "component": command["params"]["component"]}),
                );
                if commands.last() != Some(&moved) {
                    commands.push(moved);
                }
                continue;
            }
        } else {
            import = None;
        }
        commands.push(command);
    }
}

/// The places of a stored step's files among all of them, and which of those have to stay alone.
type StepFiles = (std::ops::Range<usize>, Vec<bool>);

/// Put the stored bodies of each step into one file where possible. This comes after the bodies
/// are painted: until then each has a file of its own, so a color read from a file or written into
/// it is that body's alone. `steps` holds each step's files in `sidecars`.
fn share_files(
    commands: &mut Vec<Value>,
    sidecars: &mut Vec<Sidecar>,
    steps: &[StepFiles],
    see_through: &HashSet<&str>,
) {
    let mut gone = HashSet::new();
    for (step, own) in steps {
        let mut texts = Vec::new();
        let mut alone = Vec::new();
        let mut taken: HashSet<String> = HashSet::new();
        let files = sidecars.get(step.clone()).into_iter().flatten();
        for (file, own) in files.zip(own) {
            // Two bodies of one name can't be told apart in one file. A see-through body keeps a
            // file of its own.
            let known = file.pieces.iter().any(|piece| taken.contains(piece));
            alone.push(*own || known || see_through.contains(file.body_name.as_str()));
            taken.extend(file.pieces.iter().cloned());
            texts.push(file.text.clone());
        }
        for (members, text) in step_file::together(texts, &alone) {
            let Some((&first, others)) = members.split_first() else {
                continue;
            };
            let first = step.start + first;
            let mut pieces = Vec::new();
            for other in others {
                let other = step.start + other;
                let Some(file) = sidecars.get(other) else {
                    continue;
                };
                if move_along(commands, sidecars.get(first), file) {
                    pieces.extend(file.pieces.iter().cloned());
                    gone.insert(other);
                }
            }
            if let Some(file) = sidecars.get_mut(first).filter(|_| !pieces.is_empty()) {
                file.text = text;
                file.pieces.extend(pieces);
            }
        }
    }
    let mut index = 0;
    sidecars.retain(|_| {
        index += 1;
        !gone.contains(&(index - 1))
    });
}

/// Take out the commands that read `file`, and move its body where `into` is read. Each Fusion
/// body keeps a move of its own: the names in a move are the lumps of one body.
fn move_along(commands: &mut Vec<Value>, into: Option<&Sidecar>, file: &Sidecar) -> bool {
    let read = |commands: &[Value], path: &str| {
        commands.iter().position(|command| {
            command["command"] == "file.insert_step" && command["params"]["path"] == path
        })
    };
    let Some(into) = into else {
        return false;
    };
    // The file is read, its body is moved, and the root is made active again.
    let Some(at) = read(commands, &file.path).filter(|at| at + 3 <= commands.len()) else {
        return false;
    };
    let block: Vec<Value> = commands.drain(at..at + 3).collect();
    let end = read(commands, &into.path).and_then(|start| {
        commands
            .iter()
            .skip(start)
            .position(|command| command["command"] == "component.activate")
            .map(|found| start + found)
    });
    match (end, block.into_iter().nth(1)) {
        (Some(end), Some(moved)) => {
            commands.insert(end, moved);
            true
        }
        _ => false,
    }
}

/// A split by curves of a sketch, `curve_tool`: a surface from them cuts exactly as it is, and is
/// removed after the split. SolidCraft's own sketch tool takes only a sketch's number, which a
/// script can't know. Older models have `cylinder` instead, one arc whose whole cylinder cuts.
fn emit_curve_split(
    item: &Value,
    index: usize,
    sketches: &HashMap<String, String>,
    named_bodies: &mut HashSet<String>,
    out: &mut Vec<Value>,
) -> Result<(), String> {
    let name = need_str(item, "name", "split")?;
    let body = need_str(item, "body", name)?;
    let (from, curves, exact) = match item.get("curve_tool") {
        Some(from) => (from, need_val(from, "curves", name)?.clone(), true),
        None => {
            let from = need_val(item, "cylinder", name)?;
            (from, json!([need_str(from, "curve", name)?]), false)
        }
    };
    let sketch = sketches
        .get(need_str(from, "sketch", name)?)
        .ok_or_else(|| format!("{name}: the sketch of the arc is not in the timeline before it"))?;
    let keep = need_val(item, "keep_name_at", name)?;
    let other = other_piece(item, name, body)?;
    let tool = format!("__split_tool_{index}");
    if named_bodies.contains(&tool) || named_bodies.contains(other) {
        return Err(format!(
            "{name}: an input body and a finished body have conflicting names"
        ));
    }
    out.push(cmd(
        "surface.extrude",
        json!({"name": format!("{name} tool"), "sketch": sketch,
            "curves": curves, "body_name": tool,
            "distance": need_num(from, "distance_mm", name)?, "direction": "symmetric"}),
    ));
    let mut params = json!({"body": body, "keep_name_at": keep, "body_name": other,
        "tool": {"body": tool, "point": need_val(from, "point", name)?}});
    if exact {
        params["tool_sheet"] = json!("body");
    }
    out.push(cmd("solid.split_body", params));
    out.push(cmd("solid.remove", json!({"bodies": [tool]})));
    named_bodies.insert(body.to_string());
    named_bodies.insert(other.to_string());
    Ok(())
}

/// The name of the piece that a split in two doesn't leave under the body's own name.
fn other_piece<'a>(item: &'a Value, name: &str, body: &str) -> Result<&'a str, String> {
    let others: Vec<&str> = arr_of(item, "result_bodies")
        .iter()
        .filter_map(|result| str_of(result, "name"))
        .filter(|made| *made != body)
        .collect();
    let [other] = others.as_slice() else {
        return Err(format!("{name}: a split needs two named pieces"));
    };
    Ok(other)
}

/// The names of the two pieces that a split in three doesn't leave under the body's own name, in the
/// order in which SolidCraft makes them.
fn two_other_pieces<'a>(item: &'a Value, name: &str, body: &str) -> Result<Vec<&'a str>, String> {
    let results = arr_of(item, "result_bodies");
    let others: Vec<&str> = results
        .iter()
        .filter_map(|result| str_of(result, "name"))
        .filter(|made| *made != body)
        .collect();
    match others.as_slice() {
        [first, second]
            if first != second
                && results.len() == 3
                && results
                    .iter()
                    .any(|result| str_of(result, "name") == Some(body)) =>
        {
            Ok(others)
        }
        _ => Err(format!("{name}: a split in three needs three named pieces")),
    }
}

/// A split that states which piece keeps the body's name: by a face of a body, by a whole surface
/// body, or by a plane.
fn emit_named_split(
    item: &Value,
    named_bodies: &mut HashSet<String>,
    out: &mut Vec<Value>,
) -> Result<(), String> {
    let name = need_str(item, "name", "split")?;
    let body = need_str(item, "body", name)?;
    let mut params = json!({"body": body, "keep_name_at": need_val(item, "keep_name_at", name)?});
    let others = if let Some(uncut) = str_of(item, "uncut_body") {
        let others = two_other_pieces(item, name, body)?;
        if !others.contains(&uncut) || !named_bodies.contains(uncut) {
            return Err(format!(
                "{name}: the untouched piece must already have its own name"
            ));
        }
        let other = others[usize::from(others[0] == uncut)];
        params["body_name"] = json!(other);
        vec![other]
    } else if item.get("plane").is_some() && arr_of(item, "result_bodies").len() == 3 {
        let others = two_other_pieces(item, name, body)?;
        params["body_names"] = json!(others);
        others
    } else {
        let other = other_piece(item, name, body)?;
        params["body_name"] = json!(other);
        vec![other]
    };
    match (item.get("tool"), item.get("plane")) {
        (Some(tool), None) => {
            let sheet = need_str(item, "tool_sheet", name)?;
            if !matches!(sheet, "extended" | "faces" | "body") {
                return Err(format!("{name}: unknown tool_sheet {sheet}"));
            }
            params["tool"] = json!({"body": need_str(tool, "body", name)?,
                "point": need_val(tool, "point", name)?});
            params["tool_sheet"] = json!(sheet);
        }
        (None, Some(plane)) => params["plane"] = plane.clone(),
        _ => {
            return Err(format!(
                "{name}: a split needs one tool: a face, a body, or a plane"
            ))
        }
    }
    if others.iter().any(|other| named_bodies.contains(*other)) {
        return Err(format!(
            "{name}: an input body and a finished body have conflicting names"
        ));
    }
    out.push(cmd("solid.split_body", params));
    named_bodies.insert(body.to_string());
    named_bodies.extend(others.iter().map(|other| other.to_string()));
    Ok(())
}

/// A cut or intersection may leave several solids where the source keeps one body. Join those
/// pieces into one body, unless the next plane split needs to name an untouched piece first.
fn emit_combine(
    item: &Value,
    next: Option<&Value>,
    index: usize,
    named_bodies: &HashSet<String>,
    out: &mut Vec<Value>,
) -> Result<(), String> {
    let name = need_str(item, "name", "combine")?;
    let target = need_str(item, "target", "combine")?;
    let tools = arr_of(item, "tools");
    let operation = need_str(item, "operation", "combine")?;
    if !matches!(operation, "join" | "cut" | "intersect")
        || tools.is_empty()
        || tools
            .iter()
            .any(|t| t.as_str().map_or(true, |n| n.is_empty() || n == target))
    {
        return Err(format!("{name}: combine: the operation or the names of the target and tool bodies are missing or inconsistent"));
    }
    let keep = item
        .get("keep_tools")
        .and_then(Value::as_bool)
        .ok_or_else(|| format!("{name}: combine: it must say whether the tool bodies are kept"))?;
    let count = match item.get("lump_count") {
        None => 1,
        Some(value) => value
            .as_u64()
            .filter(|count| (2..=4096).contains(count) && operation != "join")
            .ok_or_else(|| format!("{name}: combine: the piece count, when given, must be a whole number from 2 to 4096 for a cut or intersect. A join must not give a piece count"))?,
    };
    let split = next.filter(|split| {
        count == 2
            && split["suppressed"] != true
            && split["kind"] == "split"
            && split["body"] == target
            && split.get("plane").is_some()
            && split.get("keep_name_at").is_some()
            && split.get("uncut_body").is_some()
    });
    let mut taken = named_bodies.clone();
    taken.insert(target.to_string());
    taken.extend(tools.iter().filter_map(Value::as_str).map(str::to_string));
    if let Some(split) = split {
        let uncut = need_str(split, "uncut_body", "split")?;
        if !two_other_pieces(split, name, target)?.contains(&uncut) || taken.contains(uncut) {
            return Err(format!(
                "{name}: an input body and a finished body have conflicting names"
            ));
        }
        if split["uncut_first"].as_bool().is_none() {
            return Err(format!(
                "{name}: the following split must say whether the untouched piece is named first"
            ));
        }
        taken.extend(
            arr_of(split, "result_bodies")
                .iter()
                .filter_map(|body| str_of(body, "name").map(str::to_string)),
        );
    }
    let mut pieces = Vec::new();
    let mut number = 1;
    for _ in 1..count {
        loop {
            let piece = format!("__combine_piece_{index}_{number}");
            number += 1;
            if taken.insert(piece.clone()) {
                pieces.push(piece);
                break;
            }
        }
    }
    let mut params = json!({"name": name, "target": target, "tools": tools,
        "operation": operation, "keep_tools": keep});
    if item["fixed"] == true && operation == "join" {
        params["touching"] = json!("one_body");
    }
    if !pieces.is_empty() {
        params["body_names"] = json!(pieces);
    }
    out.push(cmd("solid.combine", params));
    if let Some(split) = split {
        let uncut = need_str(split, "uncut_body", "split")?;
        if split["uncut_first"] == true {
            out.push(cmd("body.rename", json!({"body": target, "name": uncut})));
            out.push(cmd(
                "body.rename",
                json!({"body": pieces[0], "name": target}),
            ));
        } else {
            out.push(cmd(
                "body.rename",
                json!({"body": pieces[0], "name": uncut}),
            ));
        }
    } else if !pieces.is_empty() {
        let mut params = json!({"target": target, "tools": pieces,
            "operation": "join", "keep_tools": false, "touching": "one_body"});
        if item["fixed"] == true {
            params["name"] = json!(format!("{name} pieces"));
        }
        out.push(cmd("solid.combine", params));
    }
    Ok(())
}

// The planar split in 0.60.1 keeps the positive half-space under the input
// name. Certify two separated pieces geometrically, never by Fusion collection order.
fn split_names(item: &Value) -> Result<Vec<String>, String> {
    let results = arr_of(item, "result_bodies");
    if results.is_empty() {
        return Ok(Vec::new());
    }
    let vector = |v: &Value| -> Result<Vec<f64>, String> {
        let a = v
            .as_array()
            .ok_or("split: a point or direction must have three coordinates")?;
        if a.len() != 3 {
            return Err("split: a point or direction must have three coordinates".into());
        }
        a.iter()
            .map(|x| {
                x.as_f64()
                    .filter(|n| n.is_finite())
                    .ok_or("split: invalid coordinate".into())
            })
            .collect()
    };
    let origin = vector(&item["plane"]["origin"])?;
    let normal = vector(&item["plane"]["normal"])?;
    if normal.iter().map(|v| v * v).sum::<f64>() < 1e-12 || results.len() != 2 {
        return Err("split: requires two geometrically separated result bodies".into());
    }
    let mut names = vec![String::new(), String::new()];
    for result in results {
        let name = need_str(result, "name", "split result")?;
        let center = vector(&result["center_of_mass_mm"])?;
        let lo = vector(&result["bounds_mm"][0])?;
        let hi = vector(&result["bounds_mm"][1])?;
        if name.is_empty()
            || num_of(result, "volume_mm3").map_or(true, |v| !v.is_finite() || v <= 0.0)
            || (0..3).any(|i| lo[i] > center[i] || center[i] > hi[i])
        {
            return Err("split: invalid result mass properties".into());
        }
        let dot = (0..3)
            .map(|i| (center[i] - origin[i]) * normal[i])
            .sum::<f64>();
        if dot.abs() < 1e-7 {
            return Err("split: a finished piece has its center of mass on the splitting plane, so its side is uncertain".into());
        }
        let side = if dot > 0.0 { 0 } else { 1 };
        for mask in 0..8 {
            let d = (0..3)
                .map(|i| {
                    ((if mask & (1 << i) == 0 { lo[i] } else { hi[i] }) - origin[i]) * normal[i]
                })
                .sum::<f64>();
            if (side == 0 && d < -1e-7) || (side == 1 && d > 1e-7) {
                return Err("split: result bounds cross splitting plane".into());
            }
        }
        if !names[side].is_empty() {
            return Err("split: both finished pieces lie on the same side of the splitting plane, so they cannot be paired with the two sides".into());
        }
        names[side] = name.into();
    }
    if names[0] == names[1] {
        return Err("split: duplicate result names".into());
    }
    Ok(names)
}

/// The name SolidCraft itself gives the second piece of a split that states none. `whole` is the
/// split body's final name, qualified with its component. This is the only place that knows that
/// rule. The exporter states the name of each piece instead wherever it can.
fn unstated_piece(whole: &str) -> String {
    format!("{whole} (1)")
}

/// The names a command states for the bodies it makes. An empty one belongs to a skipped copy.
fn stated_names(params: &Value) -> Vec<&str> {
    str_of(params, "body_name")
        .into_iter()
        .chain(
            arr_of(params, "body_names")
                .iter()
                .filter_map(Value::as_str),
        )
        .collect()
}

/// The names of the bodies that a command works on.
fn used_bodies(params: &Value, used: &mut Vec<String>) {
    match params {
        Value::Object(fields) => {
            for (key, value) in fields {
                if matches!(
                    key.as_str(),
                    "body" | "bodies" | "target" | "targets" | "tools"
                ) {
                    let list = value.as_array().map_or(std::slice::from_ref(value), |v| v);
                    let texts = list.iter().filter_map(Value::as_str);
                    used.extend(texts.filter(|text| *text != "*").map(str::to_string));
                }
                used_bodies(value, used);
            }
        }
        Value::Array(values) => values.iter().for_each(|value| used_bodies(value, used)),
        _ => {}
    }
}

/// The bodies that a command uses up. Their names are free for what it makes.
fn consumed(command: &Value) -> &[Value] {
    let params = &command["params"];
    match command["command"].as_str().unwrap_or("") {
        "solid.remove" => arr_of(params, "bodies"),
        // The others are sewn into the first one.
        "surface.stitch" => arr_of(params, "bodies").get(1..).unwrap_or(&[]),
        "solid.combine" if params["keep_tools"] == false => arr_of(params, "tools"),
        "solid.boundary_fill" if params["remove_tools"] == true => arr_of(params, "tools"),
        // The others become part of the first one.
        "solid.boundary_fill" if params["operation"] == "join" => {
            arr_of(params, "participants").get(1..).unwrap_or(&[])
        }
        _ => &[],
    }
}

/// What a command does to the set of bodies, beyond changing the ones it works on.
#[derive(PartialEq)]
enum Makes {
    Nothing,
    /// A new body, or several when more than one region is picked.
    Bodies,
    /// Copies or pieces, this many when that is known.
    Copies(Option<usize>),
}

fn makes(command: &Value, makers: &HashSet<String>) -> Makes {
    let params = &command["params"];
    let is_true = |key: &str| params[key].as_bool() == Some(true);
    let sources = arr_of(params, "bodies").len();
    // A repeated step makes a body where the step itself did.
    let repeats_maker = arr_of(params, "features")
        .iter()
        .filter_map(Value::as_str)
        .any(|feature| makers.contains(feature));
    let count = |key: &str| match params.get(key) {
        None => Some(1),
        Some(count) => count
            .as_f64()
            .filter(|n| n.fract() == 0.0 && (1.0..1e6).contains(n))
            .map(|n| n as usize),
    };
    match command["command"].as_str().unwrap_or("") {
        // A split in three states both new names; every other split makes one new piece.
        "solid.split_body" => Makes::Copies(Some(arr_of(params, "body_names").len().max(1))),
        "solid.combine" if !arr_of(params, "body_names").is_empty() => {
            Makes::Copies(Some(arr_of(params, "body_names").len()))
        }
        "solid.move" if sources > 0 && is_true("copy") => Makes::Copies(Some(sources)),
        "solid.mirror" if sources > 0 && !is_true("combine") => Makes::Copies(Some(sources)),
        "solid.pattern.rectangular" | "solid.pattern.circular" | "solid.pattern.path"
            if sources > 0 && !is_true("join") =>
        {
            let placed = if params.get("count").is_some() {
                count("count")
            } else {
                count("count1")
                    .zip(count("count2"))
                    .and_then(|(a, b)| a.checked_mul(b))
            };
            Makes::Copies(placed.and_then(|n| n.checked_sub(1)?.checked_mul(sources)))
        }
        "solid.mirror"
        | "solid.pattern.rectangular"
        | "solid.pattern.circular"
        | "solid.pattern.path"
            if repeats_maker && !is_true("join") =>
        {
            Makes::Copies(None)
        }
        "sheet.flange" if params["type"] == "base" || params["type"] == "contour" => Makes::Bodies,
        "surface.extrude" | "surface.revolve" | "surface.patch" | "surface.offset" => Makes::Bodies,
        "file.insert_step" | "file.insert_mesh" => Makes::Nothing,
        _ if params["operation"] == "new" => Makes::Bodies,
        _ => Makes::Nothing,
    }
}

/// The bodies that are in the design by a name the script stated. A step may only name one of
/// these: any other name would be a guess at what SolidCraft called the body, and can be the name
/// of another one.
#[derive(Clone, Default)]
struct BodyNames {
    known: HashSet<String>,
    /// Actual command name and the requested name, in creation order.
    pending: Vec<(String, String)>,
    ambiguous: HashSet<String>,
    /// Stored bodies that are more than one body in SolidCraft: one of separate pieces, or two
    /// of one name.
    several: HashSet<String>,
    /// The names of the steps that made a body.
    makers: HashSet<String>,
    /// Whether any command made a body.
    any: bool,
    /// The command that made the only body so far, when it didn't state a name.
    only: Option<usize>,
    /// Whether SolidCraft numbered copies or pieces itself, as `Body1 (2)`.
    numbered: bool,
    /// Whether a body besides `only` has a name that no step stated.
    unnamed: bool,
    /// Whether a step with one stated name can have made more than one body.
    unsure: bool,
}

impl BodyNames {
    /// Whether the design surely has no second body.
    fn at_most_one(&self) -> bool {
        !self.unnamed
            && !self.unsure
            && self.several.is_empty()
            && self.known.len() + usize::from(self.only.is_some()) <= 1
    }

    /// Whether every body has a name that a step stated.
    fn all_stated(&self) -> bool {
        !self.unnamed && self.only.is_none()
    }

    /// Follow the commands of one step, from `start` on. An error leaves the names as they were.
    fn follow(
        &mut self,
        commands: &mut Vec<Value>,
        start: usize,
        step: &str,
    ) -> Result<(), String> {
        self.follow_grouped(commands, start, step, false)
    }

    fn follow_grouped(
        &mut self,
        commands: &mut Vec<Value>,
        start: usize,
        step: &str,
        group_lumps: bool,
    ) -> Result<(), String> {
        let mut next = self.clone();
        let mut named_only = None;
        let end = commands.len();
        let mut settled = Vec::new();
        for (at, command) in commands.iter_mut().enumerate().take(end).skip(start) {
            // The fixed import explicitly joins all of a stored body's lumps. Its first name
            // identifies one imported solid here, and identifies the grouped body afterward.
            if group_lumps
                && command["command"] == "solid.combine"
                && command["params"]["operation"] == "join"
                && command["params"]["touching"] == "one_body"
            {
                if let Some(target) = command["params"]["target"].as_str() {
                    next.several.remove(target);
                }
                for tool in arr_of(&command["params"], "tools")
                    .iter()
                    .filter_map(Value::as_str)
                {
                    next.several.remove(tool);
                }
            }
            let renaming = command["command"] == "body.rename";
            let mut used = Vec::new();
            used_bodies(&command["params"], &mut used);
            for body in used {
                // Rename rows name the bodies before the rename sequence. Other steps
                // cannot choose between the old owner and a newly created namesake.
                if next.ambiguous.contains(&body)
                    || (!renaming && next.pending.iter().any(|(_, wanted)| wanted == &body))
                {
                    return Err(format!("{step}: another body already has the name {body}"));
                }
            }
            if let Some(found) = next.take_missing(command, step)? {
                named_only = Some(found);
            }
            let mut reserved = next.known.clone();
            for body in consumed(command).iter().filter_map(Value::as_str) {
                reserved.remove(body);
            }
            if renaming {
                if let Some(body) = str_of(&command["params"], "body") {
                    reserved.remove(body);
                }
            }
            let keys = if renaming {
                vec!["name"]
            } else {
                vec!["body_name", "body_names"]
            };
            for key in keys {
                if let Some(value) = command["params"].get_mut(key) {
                    let values = match value {
                        Value::Array(values) => values.as_mut_slice(),
                        value => std::slice::from_mut(value),
                    };
                    for value in values {
                        if let Some(wanted) = value.as_str().filter(|s| !s.is_empty()) {
                            let wanted = wanted.to_string();
                            let mut actual = wanted.clone();
                            let mut number = 2;
                            while reserved.contains(&actual) {
                                actual = format!("{wanted} ({number})");
                                number += 1;
                            }
                            reserved.insert(actual.clone());
                            if actual != wanted {
                                if !renaming {
                                    next.ambiguous.insert(wanted.clone());
                                }
                                next.pending.push((actual.clone(), wanted));
                                *value = json!(actual);
                            }
                        }
                    }
                }
            }
            next.apply(command, at, step)?;
            next.pending
                .retain(|(actual, _)| next.known.contains(actual));
        }
        // Settle only after the original commands of the step have all run.
        loop {
            let ready = next
                .pending
                .iter()
                .position(|(_, wanted)| !next.known.contains(wanted));
            let Some(ready) = ready else { break };
            let (actual, wanted) = next.pending.remove(ready);
            next.known.remove(&actual);
            next.known.insert(wanted.clone());
            settled.push(cmd("body.rename", json!({"body": actual, "name": wanted})));
        }
        commands.extend(settled);
        if let Some((maker, body)) = named_only {
            commands[maker]["params"]["body_name"] = json!(body);
        }
        *self = next;
        Ok(())
    }

    /// Check that every body the command works on is known. Returns the command that has to state
    /// a name, and the name.
    fn take_missing(
        &mut self,
        command: &Value,
        step: &str,
    ) -> Result<Option<(usize, String)>, String> {
        if command["command"] == "component.move_bodies" {
            return Ok(None);
        }
        let mut used = Vec::new();
        used_bodies(&command["params"], &mut used);
        let mut found = None;
        for body in used {
            if self.several.contains(&body) {
                return Err(format!(
                    "{step}: its body {body} is stored as more than one body, and this step can't be told to take all of them"
                ));
            }
            if self.known.contains(&body) || !self.any {
                continue;
            }
            let Some(maker) = self.only.take() else {
                return Err(format!(
                    "{step}: no exported step states the name of its body {body}, so it can't be told which body that is"
                ));
            };
            self.known.insert(body.clone());
            found = Some((maker, body));
        }
        Ok(found)
    }

    fn apply(&mut self, command: &Value, at: usize, step: &str) -> Result<(), String> {
        let params = &command["params"];
        let kind = command["command"].as_str().unwrap_or("");
        let gone = consumed(command);
        for body in gone.iter().filter_map(Value::as_str) {
            self.known.remove(body);
        }
        if kind == "component.move_bodies" {
            // The file they come from states these names.
            let moved = arr_of(params, "bodies");
            for (at, body) in moved.iter().filter_map(Value::as_str).enumerate() {
                let again = !self.known.insert(body.to_string());
                if again || (at == 0 && moved.len() > 1) {
                    self.several.insert(body.to_string());
                }
            }
            self.any = true;
            self.unnamed |= self.only.take().is_some();
        }
        let stated = if kind == "body.rename" {
            self.known.remove(str_of(params, "body").unwrap_or(""));
            str_of(params, "name").into_iter().collect()
        } else {
            stated_names(params)
        };
        let made = makes(command, &self.makers);
        let complete = match made {
            Makes::Copies(Some(count)) => stated.len() == count,
            Makes::Copies(None) => false,
            Makes::Nothing | Makes::Bodies => true,
        };
        for name in stated.iter().filter(|name| !name.is_empty()) {
            if self.known.contains(*name) {
                return Err(format!("{step}: another body already has the name {name}"));
            }
            // SolidCraft may have given this name to a copy, and then gives this body another one.
            let doubtful = self.numbered && name.ends_with(')');
            if complete && !doubtful {
                self.known.insert(name.to_string());
            } else {
                self.unnamed = true;
            }
        }
        if made == Makes::Nothing {
            return Ok(());
        }
        // A body from before that still has no stated name isn't the only one any more.
        self.unnamed |= self.only.is_some();
        if !complete {
            self.numbered = true;
            self.unnamed = true;
            if kind == "solid.split_body" {
                // Which piece keeps the body's name isn't stated either.
                self.known.remove(str_of(params, "body").unwrap_or(""));
            }
        }
        // More than one picked region can make more than one body.
        let one = made == Makes::Bodies && arr_of(params, "profiles").len() <= 1;
        self.unsure |= made == Makes::Bodies && !one;
        self.only = (!self.any && one && stated.is_empty()).then_some(at);
        self.unnamed |= made == Makes::Bodies && stated.is_empty() && self.only.is_none();
        self.any = true;
        self.makers
            .extend(str_of(params, "name").map(str::to_string));
        Ok(())
    }
}

/// A move that copies leaves its bodies where they are and makes one more of each. Its copies need
/// a name each, in the order of `bodies`.
fn copy_names(
    item: &Value,
    name: &str,
    count: usize,
    params: &mut Map<String, Value>,
) -> Result<(), String> {
    match item.get("copy") {
        None | Some(Value::Bool(false)) => return Ok(()),
        Some(Value::Bool(true)) => {}
        Some(_) => return Err(format!("{name}: copy must be true or false")),
    }
    let names = arr_of(item, "body_names");
    let stated = names
        .iter()
        .all(|name| name.as_str().is_some_and(|name| !name.is_empty()));
    if names.len() != count || !stated {
        return Err(format!(
            "{name}: a move that copies has to name each of its {count} copies"
        ));
    }
    params.insert("copy".into(), json!(true));
    params.insert("body_names".into(), json!(names));
    Ok(())
}

fn cmd(id: &str, params: Value) -> Value {
    json!({"command": id, "params": params})
}

fn str_of<'a>(v: &'a Value, key: &str) -> Option<&'a str> {
    v.get(key).and_then(Value::as_str)
}

fn num_of(v: &Value, key: &str) -> Option<f64> {
    v.get(key).and_then(Value::as_f64)
}

fn arr_of<'a>(v: &'a Value, key: &str) -> &'a [Value] {
    v.get(key)
        .and_then(Value::as_array)
        .map(|a| a.as_slice())
        .unwrap_or(&[])
}

fn need_str<'a>(v: &'a Value, key: &str, what: &str) -> Result<&'a str, String> {
    str_of(v, key).ok_or_else(|| format!("{what}: missing \"{key}\""))
}

fn need_num(v: &Value, key: &str, what: &str) -> Result<f64, String> {
    num_of(v, key).ok_or_else(|| format!("{what}: missing number \"{key}\""))
}

fn need_val<'a>(v: &'a Value, key: &str, what: &str) -> Result<&'a Value, String> {
    v.get(key)
        .ok_or_else(|| format!("{what}: missing \"{key}\""))
}

fn is_simple_expression(expr: &str) -> bool {
    !expr.is_empty()
        && expr
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || " _.+-*/()".contains(c))
}

// Names that SolidCraft reads as units, constants, or functions, so no parameter can have them.
const RESERVED_NAMES: [&str; 55] = [
    "mm", "cm", "m", "um", "nm", "mil", "in", "inch", "ft", "yd", "km", "deg", "rad", "g", "kg",
    "lb", "ml", "PI", "pi", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sinh", "cosh",
    "tanh", "sqrt", "abs", "floor", "ceil", "round", "min", "max", "if", "pow", "ln", "log",
    "log10", "exp", "sign", "mod", "hypot", "trunc", "lt", "le", "gt", "ge", "eq", "ne", "asinh",
    "acosh", "atanh",
];

// The ones that surely mean the same in the source program. An expression with any other name, such
// as another program's unit or a logarithm, is written as its value.
const SHARED_NAMES: [&str; 16] = [
    "mm", "cm", "m", "in", "ft", "deg", "rad", "PI", "sqrt", "abs", "floor", "ceil", "sin", "cos",
    "tan", "exp",
];

/// The names an expression uses: its words, without the numbers. "3in" uses "in", "1e5" nothing.
fn expression_names(expr: &str) -> impl Iterator<Item = &str> {
    expr.split(|c: char| !(c.is_ascii_alphanumeric() || c == '_'))
        .map(|word| {
            let name = word.trim_start_matches(|c: char| c.is_ascii_digit());
            let power = name.strip_prefix(['e', 'E']);
            let exponent =
                name != word && power.is_some_and(|rest| rest.chars().all(|c| c.is_ascii_digit()));
            if exponent {
                ""
            } else {
                name
            }
        })
        .filter(|name| !name.is_empty())
}

/// Whether SolidCraft reads an expression as the source program does.
fn is_portable_expression(expr: &str, quantities: &HashMap<&str, Option<&str>>) -> bool {
    let names: Vec<&str> = expression_names(expr).collect();
    // SolidCraft takes a plain number as degrees here, and another program may take radians.
    let turns = names.iter().any(|n| ["sin", "cos", "tan"].contains(n));
    let states_angle = names.iter().any(|n| {
        ["deg", "rad"].contains(n) || quantities.get(n).is_some_and(|q| *q == Some("angle"))
    });
    is_simple_expression(expr)
        && (!turns || states_angle)
        // A parameter with a unit's name leaves open which of the two a formula means.
        && names
            .iter()
            .all(|n| quantities.contains_key(n) != SHARED_NAMES.contains(n))
}

/// The units of a parameter that SolidCraft knows, apart from millimeters, which it assumes.
const STATED_UNITS: [&str; 9] = ["um", "cm", "m", "mil", "in", "ft", "yd", "deg", "rad"];

/// Whether a parameter can have this name: letters, digits, and "_", with no digit in front.
fn is_parameter_name(name: &str) -> bool {
    !name.starts_with(|c: char| c.is_numeric())
        && name.chars().all(|c| c.is_alphanumeric() || c == '_')
}

/// Whether SolidCraft reads a plain number in the parameter's expression as the source does.
fn has_known_unit(p: &Value) -> bool {
    let unit = str_of(p, "unit").unwrap_or("");
    str_of(p, "quantity") == Some("unitless") || unit == "mm" || STATED_UNITS.contains(&unit)
}

fn parameter_command(p: &Value, name: &str, expression: &str) -> Value {
    let mut params = Map::new();
    params.insert("name".into(), json!(name));
    params.insert("expression".into(), json!(expression));
    // Without a unit SolidCraft reads a plain number as millimeters: a count of 2 becomes 2 mm, a 5
    // in an inch parameter becomes 5 mm, and a 30 in a degree parameter becomes 30 mm.
    let unit = str_of(p, "unit").unwrap_or("");
    if str_of(p, "quantity") == Some("unitless") {
        params.insert("unit".into(), json!(""));
    } else if STATED_UNITS.contains(&unit) {
        params.insert("unit".into(), json!(unit));
    }
    cmd("parameters.add", Value::Object(params))
}

/// Write the user parameters, each after the ones its expression uses. The source lists them in the
/// order they were made, but an older one can use a newer one, and SolidCraft refuses the whole
/// script at a name it doesn't know yet.
fn emit_parameters(parameters: &[Value], out: &mut Vec<Value>, warnings: &mut Vec<String>) {
    let listed: HashMap<&str, Option<&str>> = parameters
        .iter()
        .filter_map(|p| Some((str_of(p, "name")?, str_of(p, "quantity"))))
        .collect();
    let mut written: HashSet<&str> = HashSet::new();
    let mut waiting: Vec<(&Value, &str)> = Vec::new();
    for p in parameters {
        match str_of(p, "name") {
            Some(name) if !name.is_empty() && str_of(p, "kind") == Some("user") => {
                if RESERVED_NAMES.contains(&name) {
                    warnings.push(format!(
                        "parameter {name}: SolidCraft reserves this name; left out"
                    ));
                } else if !is_parameter_name(name) {
                    warnings.push(format!(
                        "parameter {name}: SolidCraft doesn't take this name; left out"
                    ));
                } else {
                    waiting.push((p, name));
                }
            }
            _ => {}
        }
    }
    while !waiting.is_empty() {
        let before = waiting.len();
        let mut later = Vec::new();
        for (p, name) in waiting {
            let expr = str_of(p, "expression").unwrap_or("");
            if has_known_unit(p) && is_portable_expression(expr, &listed) {
                if expression_names(expr).all(|n| written.contains(n) || !listed.contains_key(n)) {
                    out.push(parameter_command(p, name, expr));
                    written.insert(name);
                } else {
                    later.push((p, name));
                }
            } else if emit_parameter_value(p, name, "is not portable", out, warnings) {
                written.insert(name);
            }
        }
        waiting = later;
        if waiting.len() == before {
            // The first one left uses a name that isn't written: a dimension of a feature, or a loop.
            let (p, name) = waiting.remove(0);
            if emit_parameter_value(
                p,
                name,
                "uses a parameter that is not exported",
                out,
                warnings,
            ) {
                written.insert(name);
            }
        }
    }
}

/// Write a parameter as the number its expression gave. False if the source states no number.
fn emit_parameter_value(
    p: &Value,
    name: &str,
    why: &str,
    out: &mut Vec<Value>,
    warnings: &mut Vec<String>,
) -> bool {
    let expr = str_of(p, "expression").unwrap_or("");
    let Some(value) = num_of(p, "value") else {
        warnings.push(format!("parameter {name}: no usable expression or value"));
        return false;
    };
    warnings.push(format!(
        "parameter {name}: expression \"{expr}\" {why}; used its value"
    ));
    let expression = match str_of(p, "quantity") {
        Some("length") => format!("{value} mm"),
        Some("angle") => format!("{value} deg"),
        _ => format!("{value}"),
    };
    out.push(parameter_command(p, name, &expression));
    true
}

fn plane_params(item: &Value, name: &str) -> Result<Value, String> {
    let what = format!("sketch {name}");
    let plane = need_val(item, "plane", &what)?;
    let mut params = Map::new();
    match str_of(plane, "standard") {
        Some(standard) => {
            params.insert("plane".into(), json!(standard));
            let offset = num_of(plane, "offset_mm").unwrap_or(0.0);
            if offset != 0.0 {
                params.insert("offset".into(), json!(offset));
            }
        }
        None => {
            params.insert(
                "plane".into(),
                json!({
                    "origin": need_val(plane, "origin", &what)?,
                    "x_dir": need_val(plane, "x_dir", &what)?,
                    "y_dir": need_val(plane, "y_dir", &what)?,
                }),
            );
        }
    }
    params.insert("name".into(), json!(name));
    Ok(Value::Object(params))
}

/// Draw an exact spline, as an ellipse, a conic, or a curve through fit points where the source
/// states that this is the same curve. SolidCraft gives each of them its id itself.
fn spline_command(spline: &Value, what: &str) -> Result<Value, String> {
    let mut p = Map::new();
    let command = if let Some(ellipse) = spline.get("ellipse") {
        for key in ["center", "major", "minor_radius"] {
            p.insert(key.into(), need_val(ellipse, key, what)?.clone());
        }
        // The two axes are lines of their own, which the source's sketch doesn't have.
        p.insert("axes".into(), json!(false));
        "sketch.ellipse"
    } else if let Some(conic) = spline.get("conic") {
        for key in ["start", "end", "apex", "rho"] {
            p.insert(key.into(), need_val(conic, key, what)?.clone());
        }
        "sketch.conic"
    } else if let Some(points) = spline.get("fit_points") {
        p.insert("points".into(), points.clone());
        "sketch.spline.fit_point"
    } else {
        p = spline.as_object().ok_or("invalid spline")?.clone();
        p.remove("construction");
        "sketch.spline.control_knots"
    };
    if spline.get("construction").and_then(Value::as_bool) == Some(true) {
        p.insert("construction".into(), json!(true));
    }
    Ok(cmd(command, Value::Object(p)))
}

/// Spatial commands assign w1 and on themselves; they take no curve-id parameter.
fn emit_sketch_3d(item: &Value, out: &mut Vec<Value>) -> Result<(), String> {
    let name = need_str(item, "name", "sketch_3d")?;
    out.push(cmd("sketch.create3d", json!({"name": name})));
    let mut next = 1;
    for curve in arr_of(item, "curves") {
        if need_str(curve, "id", name)? != format!("w{next}") {
            return Err(format!(
                "{name}: 3D curves must be numbered in the order they are written"
            ));
        }
        next += 1;
        let (command, params) = match need_str(curve, "type", name)? {
            "line" | "spline" => {
                let points = need_val(curve, "points", name)?;
                let count = points.as_array().map_or(0, Vec::len);
                let line = str_of(curve, "type") == Some("line");
                if (line && count != 2) || (!line && !(3..=500).contains(&count)) {
                    return Err(format!("{name}: a 3D line needs 2 points, and a 3D control spline needs 3 to 500 points"));
                }
                (
                    if line {
                        "sketch.line3d"
                    } else {
                        "sketch.spline3d.control_point"
                    },
                    json!({"points": points}),
                )
            }
            "arc" => (
                "sketch.arc3d",
                json!({"start": need_val(curve, "start", name)?,
                    "through": need_val(curve, "through", name)?,
                    "end": need_val(curve, "end", name)?}),
            ),
            other => return Err(format!("{name}: unsupported 3D curve {other}")),
        };
        out.push(cmd(command, params));
    }
    for point in arr_of(item, "points") {
        if need_str(point, "id", name)? != format!("w{next}") {
            return Err(format!(
                "{name}: 3D points must be numbered after the curves in the order they are written"
            ));
        }
        next += 1;
        out.push(cmd(
            "sketch.point3d",
            json!({"point": need_val(point, "position", name)?}),
        ));
    }
    out.push(cmd("sketch.finish", json!({})));
    Ok(())
}

fn emit_sketch(
    item: &Value,
    parameters: &[Value],
    out: &mut Vec<Value>,
    infos: &mut Vec<String>,
) -> Result<(), String> {
    let name = need_str(item, "name", "sketch")?;
    let what = format!("sketch {name}");
    let relations = sketch_relations::commands(item, parameters, out, infos);
    out.push(cmd("sketch.create", plane_params(item, name)?));
    for l in arr_of(item, "lines") {
        let mut p = Map::new();
        p.insert(
            "points".into(),
            json!([need_val(l, "start", &what)?, need_val(l, "end", &what)?]),
        );
        p.insert("ids".into(), json!([need_str(l, "id", &what)?]));
        if l.get("construction").and_then(Value::as_bool) == Some(true) {
            p.insert("construction".into(), json!(true));
        }
        out.push(cmd("sketch.line", Value::Object(p)));
    }
    for c in arr_of(item, "circles") {
        let mut p = Map::new();
        p.insert("center".into(), need_val(c, "center", &what)?.clone());
        p.insert("radius".into(), json!(need_num(c, "radius_mm", &what)?));
        p.insert("id".into(), json!(need_str(c, "id", &what)?));
        if c.get("construction").and_then(Value::as_bool) == Some(true) {
            p.insert("construction".into(), json!(true));
        }
        out.push(cmd("sketch.circle.center", Value::Object(p)));
    }
    for a in arr_of(item, "arcs") {
        let mut p = Map::new();
        p.insert("center".into(), need_val(a, "center", &what)?.clone());
        p.insert("start".into(), need_val(a, "start", &what)?.clone());
        p.insert("sweep".into(), json!(need_num(a, "sweep_deg", &what)?));
        p.insert("id".into(), json!(need_str(a, "id", &what)?));
        if a.get("construction").and_then(Value::as_bool) == Some(true) {
            p.insert("construction".into(), json!(true));
        }
        out.push(cmd("sketch.arc.center_point", Value::Object(p)));
    }
    // Before the splines: SolidCraft names their inner points itself, p1 and on, past the names in use.
    for pt in arr_of(item, "points") {
        out.push(cmd(
            "sketch.point",
            json!({
                "point": need_val(pt, "position", &what)?,
                "id": need_str(pt, "id", &what)?,
            }),
        ));
    }
    for spline in arr_of(item, "splines") {
        out.push(spline_command(spline, &what)?);
    }
    out.extend(relations);
    out.push(cmd("sketch.finish", json!({})));
    Ok(())
}

/// `profiles` for extrude and revolve. `None` means every region.
fn profiles_param(item: &Value) -> Option<Value> {
    let profiles = item.get("profiles").and_then(Value::as_array)?;
    if profiles.is_empty() {
        return None;
    }
    // Points are used when every profile has an interior point, else every profile goes by its
    // loops, except one whose outer curves another region of its sketch has too: the exporter
    // states `pick_point` for it, and SolidCraft takes points and curves in one list.
    let points = uses_points(item);
    let mut out = Vec::new();
    for prof in profiles {
        if let Some(point) = prof.get("pick_point") {
            out.push(json!({"point": point}));
            continue;
        }
        let shared = shares_outline(profiles, prof);
        if let (true, Some(point)) = (points || shared, prof.get("point")) {
            out.push(json!({"point": point}));
            continue;
        }
        let loops = arr_of(prof, "loops");
        // A single loop is a curve selection. Explicit loops request a separate
        // region and change overlap resolution in SolidCraft 0.60.1.
        if loops.len() == 1 && loops[0].get("outer").and_then(Value::as_bool) == Some(true) {
            out.push(json!({"curves": loops[0].get("curves").cloned().unwrap_or(json!([]))}));
            continue;
        }
        let ls: Vec<Value> = loops
            .iter()
            .map(|l| {
                json!({
                    "curves": l.get("curves").cloned().unwrap_or(json!([])),
                    "outer": l.get("outer").and_then(Value::as_bool).unwrap_or(false),
                })
            })
            .collect();
        out.push(json!({"loops": ls}));
    }
    Some(Value::Array(out))
}

fn validate_region_selection(item: &Value) -> Result<(), String> {
    let profiles = arr_of(item, "profiles");
    let source_count = item.get("source_region_count").and_then(Value::as_u64);
    // Mixing loops and points is only exact when every point-picked profile is also one
    // closed outer loop: then the loop bounds exactly that region and the point can go.
    let simple_loop = |p: &Value| {
        let loops = arr_of(p, "loops");
        loops.len() == 1 && loops[0].get("outer").and_then(Value::as_bool) == Some(true)
    };
    let mixed = !uses_points(item)
        && profiles
            .iter()
            .any(|p| p.get("point").is_some() && !simple_loop(p));
    if mixed || source_count.is_some_and(|count| count > profiles.len() as u64) {
        return Err("sketch profile: the selected outlines would merge regions or cover a larger area than in Fusion".into());
    }
    Ok(())
}

/// Whether any profile is written as a point, which must then take exactly its region.
fn picks_points(item: &Value) -> bool {
    let profiles = arr_of(item, "profiles");
    uses_points(item)
        || profiles.iter().any(|p| {
            p.get("pick_point").is_some()
                || (p.get("point").is_some() && shares_outline(profiles, p))
        })
}

/// Whether another chosen region has the same outer curves, so curves can't tell them apart.
fn shares_outline(profiles: &[Value], profile: &Value) -> bool {
    let outline = |profile: &Value| -> Vec<String> {
        let mut curves: Vec<String> = arr_of(profile, "loops")
            .iter()
            .filter(|l| l.get("outer").and_then(Value::as_bool) == Some(true))
            .flat_map(|l| arr_of(l, "curves"))
            .filter_map(Value::as_str)
            .map(str::to_owned)
            .collect();
        curves.sort();
        curves.dedup();
        curves
    };
    let own = outline(profile);
    !own.is_empty() && profiles.iter().filter(|p| outline(p) == own).count() > 1
}

/// Whether every profile of the feature is picked by an interior point.
fn uses_points(item: &Value) -> bool {
    let profiles = arr_of(item, "profiles");
    !profiles.is_empty() && profiles.iter().all(|p| p.get("point").is_some())
}

fn operation_of(item: &Value) -> &str {
    match str_of(item, "operation") {
        Some("join") => "join",
        Some("cut") => "cut",
        Some("intersect") => "intersect",
        _ => "new",
    }
}

// Sheets of their own that follow an open chain of curves. One built onto the edge of an
// existing body has no row.
fn emit_sheet_contour(
    item: &Value,
    sketches: &HashMap<String, String>,
    out: &mut Vec<Value>,
) -> Result<(), String> {
    let what = "contour flange";
    let name = need_str(item, "name", what)?;
    let sketch_id = need_str(item, "sketch", what)?;
    let sketch = sketches
        .get(sketch_id)
        .ok_or("contour flange: unknown sketch")?;
    let distance = need_num(item, "distance_mm", what)?;
    let curves = arr_of(item, "curves");
    if distance <= 0.0 || curves.is_empty() || curves.iter().any(|v| v.as_str().is_none()) {
        return Err("contour flange: positive distance and curve ids required".into());
    }
    let mut rule = item
        .get("rule")
        .ok_or("contour flange: missing rule")?
        .clone();
    let thickness = need_num(&rule, "thickness", what)?;
    let radius = need_num(&rule, "bend_radius", what)?;
    let k = need_num(&rule, "k_factor", what)?;
    if thickness <= 0.0 || radius < 0.0 || !(0.0..=1.0).contains(&k) {
        return Err("contour flange: invalid rule dimensions".into());
    }
    // The sheet has no relief of its own. A rule that states no shape leaves later flanges to
    // state theirs.
    match str_of(&rule, "bend_relief_shape") {
        None if rule.get("bend_relief_shape").is_none() => {}
        Some("tear") => {}
        Some("rectangular" | "obround") => {
            let w = need_num(&rule, "relief_width", what)?;
            let d = need_num(&rule, "relief_depth", what)?;
            if w <= 0.0
                || d <= 0.0
                || (str_of(&rule, "bend_relief_shape") == Some("obround") && d < w / 2.0)
            {
                return Err("contour flange: invalid relief dimensions".into());
            }
        }
        _ => return Err("contour flange: unsupported relief".into()),
    }
    let reverse = item
        .get("reverse")
        .and_then(Value::as_bool)
        .ok_or("contour flange: missing direction")?;
    let symmetric = item
        .get("symmetric")
        .and_then(Value::as_bool)
        .ok_or("contour flange: missing symmetry")?;
    // The curves lie on one face of the sheet, or in the middle of it.
    let orientation = match item.get("orientation") {
        None => "side1",
        Some(value) => match value.as_str() {
            Some(place @ ("side1" | "center")) => place,
            _ => return Err("contour flange: unknown place of the curves in the thickness".into()),
        },
    };
    let rule_name = format!("Dutchman {name}");
    rule["name"] = json!(rule_name);
    // SolidCraft takes a symmetric distance as the width of each half.
    let mut params = json!({"type":"contour", "name":name, "sketch":sketch,
        "curves":curves, "distance":if symmetric { distance / 2.0 } else { distance }, "orientation":orientation, "reverse":reverse,
        "symmetric":symmetric, "rule":rule_name});
    // The sheet is on the right of the curves' travel, or on the left when flipped.
    if let Some(flip) = item.get("flip") {
        let left = flip
            .as_bool()
            .ok_or("contour flange: the side must be true or false")?;
        params["flip"] = json!(left);
    }
    if item.get("radius_mm").is_some() {
        let own = need_num(item, "radius_mm", what)?;
        if own <= 0.0 {
            return Err("contour flange: its own bend radius must be positive".into());
        }
        params["radius"] = json!(own);
    }
    if let Some(body) = str_of(item, "body_name") {
        params["body_name"] = json!(body);
    }
    out.push(cmd("sheet.manage_rules", rule));
    out.push(cmd("sheet.flange", params));
    Ok(())
}

fn emit_sheet_face(
    item: &Value,
    sketches: &HashMap<String, String>,
    out: &mut Vec<Value>,
) -> Result<(), String> {
    let what = "sheet face";
    let name = need_str(item, "name", what)?;
    let sketch_id = need_str(item, "sketch", what)?;
    let sketch = sketches
        .get(sketch_id)
        .ok_or_else(|| format!("sheet face: unknown sketch {sketch_id}"))?;
    let thickness = need_num(item, "thickness_mm", what)?;
    let radius = need_num(item, "bend_radius_mm", what)?;
    let k = need_num(item, "k_factor", what)?;
    if thickness <= 0.0 || radius < 0.0 || !(0.0..=1.0).contains(&k) {
        return Err("sheet face: invalid thickness, radius, or K-factor".into());
    }
    let flip = item
        .get("flip")
        .and_then(Value::as_bool)
        .ok_or("sheet face: missing side")?;
    // sheet.flange takes the same profile picks as extrude (points, curves, or loops)
    // since SolidCraft 0.61; a point inside a region picks exactly that region.
    validate_region_selection(item)?;
    let rule = format!("Dutchman {name}");
    let mut settings = json!({"name":rule, "thickness":thickness,
        "bend_radius":radius, "k_factor":k, "unfold_method":"k_factor"});
    // Flange corners on this body are closed with this rule's gap, not the flange rule's.
    if item.get("gap_mm").is_some() {
        let gap = need_num(item, "gap_mm", what)?;
        if gap < 0.0 {
            return Err("sheet face: miter gap must be nonnegative".into());
        }
        settings["gap"] = json!(gap);
    }
    if item.get("bend_relief_shape").is_some()
        || item.get("relief_width_mm").is_some()
        || item.get("relief_depth_mm").is_some()
    {
        if str_of(item, "bend_relief_shape") != Some("rectangular") {
            return Err("sheet face: unsupported bend relief shape".into());
        }
        for (input, output) in [
            ("relief_width_mm", "relief_width"),
            ("relief_depth_mm", "relief_depth"),
        ] {
            let value = need_num(item, input, what)?;
            if value <= 0.0 {
                return Err("sheet face: relief dimensions must be positive".into());
            }
            settings[output] = json!(value);
        }
        settings["bend_relief_shape"] = json!("rectangular");
    }
    out.push(cmd("sheet.manage_rules", settings));
    let mut p = json!({"type":"base", "name":name, "sketch":sketch, "rule":rule, "flip":flip});
    if let Some(profiles) = profiles_param(item) {
        p["profiles"] = profiles;
    }
    if let Some(body) = str_of(item, "body_name") {
        p["body_name"] = json!(body);
    }
    out.push(cmd("sheet.flange", p));
    Ok(())
}

// Self-contained shared model extension: dimensions are already in mm.
fn emit_sheet_hem(item: &Value, out: &mut Vec<Value>) -> Result<(), String> {
    let p = item.get("parameters").ok_or("hem: missing parameters")?;
    let length = need_num(p, "length", "hem")?;
    let gap = need_num(p, "gap", "hem")?;
    if length <= 0.0 || gap < 0.0 || p.get("flip").and_then(Value::as_bool).is_none() {
        return Err("hem: invalid length, gap, or flip".into());
    }
    let edges = p
        .get("edges")
        .and_then(Value::as_array)
        .ok_or("hem: missing edges")?;
    if edges.is_empty()
        || edges.len() > 1000
        || edges.iter().any(|e| {
            !e.as_array()
                .is_some_and(|v| v.len() == 3 && v.iter().all(|n| n.as_f64().is_some()))
        })
    {
        return Err("hem: complete edge points required".into());
    }
    if p.as_object()
        .ok_or("hem: its settings are not in the expected format")?
        .keys()
        .any(|k| !["edges", "length", "gap", "flip", "name"].contains(&k.as_str()))
    {
        return Err("hem: unrecognized parameter override".into());
    }
    out.push(cmd("sheet.hem", p.clone()));
    Ok(())
}

// An edge flange uses the rule of the sheet it stands on; SolidCraft takes no other.
// Check the flange's own values against that rule, fill in the ones it leaves to
// SolidCraft's defaults, and refuse the ones it contradicts. Returns the K-factor the
// flange must state itself.
fn settle_flange_rule(rule: &Value, shape: &str, out: &mut [Value]) -> Result<Option<f64>, String> {
    let same = |a: f64, b: f64| (a - b).abs() <= 1e-9 * a.abs().max(b.abs()).max(1.0);
    let used: Vec<String> = out
        .iter()
        .filter(|c| str_of(c, "command") == Some("sheet.flange"))
        .filter_map(|c| c.get("params").and_then(|p| str_of(p, "rule")))
        .map(str::to_owned)
        .collect();
    let mut sheets: Vec<&mut Value> = out
        .iter_mut()
        .filter(|c| str_of(c, "command") == Some("sheet.manage_rules"))
        .filter_map(|c| c.get_mut("params"))
        .filter(|p| str_of(p, "name").is_some_and(|n| used.iter().any(|u| u == n)))
        .collect();
    let mut sizes = Vec::new();
    if num_of(rule, "gap").is_some() {
        sizes.push(("gap", "miter gap"));
    }
    if shape != "tear" {
        sizes.push(("relief_width", "bend relief width"));
        sizes.push(("relief_depth", "bend relief depth"));
    }
    if sheets.is_empty() && !sizes.is_empty() {
        return Err("flange: the sheet it stands on has no rule to carry its relief sizes".into());
    }
    let only = sheets.len() == 1;
    let k = need_num(rule, "k_factor", "flange relief rule")?;
    let mut own_k = sheets.is_empty();
    let thickness = need_num(rule, "thickness", "flange relief rule")?;
    for sheet in &mut sheets {
        if only && !num_of(sheet, "thickness").is_some_and(|t| same(t, thickness)) {
            return Err("flange: its thickness differs from the sheet it stands on".into());
        }
        own_k |= !num_of(sheet, "k_factor").is_some_and(|v| same(v, k));
        for (key, label) in &sizes {
            let value = need_num(rule, key, "flange relief rule")?;
            match num_of(sheet, key) {
                Some(v) if same(v, value) => {}
                // With several sheets, filling in one could change a sheet the flange is not on.
                None if only => sheet[*key] = json!(value),
                None => {
                    return Err(format!(
                        "flange: its {label} cannot be matched to one of several sheets"
                    ))
                }
                Some(v) => {
                    return Err(format!(
                        "flange: its {label} {value} mm differs from the sheet's {v} mm, and a sheet has one"
                    ))
                }
            }
        }
    }
    Ok(own_k.then_some(k))
}

// Inventor flange parameters are already converted to mm/degrees by ModelBuilder.
fn emit_sheet_flange(item: &Value, out: &mut Vec<Value>) -> Result<(), String> {
    let p = item.get("parameters").ok_or("flange: missing parameters")?;
    if str_of(p, "type") != Some("edge") {
        return Err("flange: contour attachment and material side are not mapped".into());
    }
    let height = need_num(p, "height", "flange")?;
    let angle = need_num(p, "angle", "flange")?;
    let radius = need_num(p, "radius", "flange")?;
    if height <= 0.0 || angle <= 0.0 || angle > 180.0 || radius < 0.0 {
        return Err("flange: invalid height, angle, or radius".into());
    }
    let edges = arr_of(p, "edges");
    if edges.is_empty()
        || edges.iter().any(|v| {
            v.as_array().map_or(true, |a| {
                a.len() != 3 || a.iter().any(|n| n.as_f64().is_none())
            })
        })
    {
        return Err("flange: complete edge points required".into());
    }
    if !matches!(
        str_of(p, "position"),
        Some("inside" | "outside" | "material_outside" | "tangent")
    ) || !matches!(
        str_of(p, "height_from"),
        Some("outer" | "inner" | "tangent")
    ) || !matches!(
        str_of(p, "bend_relief_shape"),
        Some("tear" | "rectangular" | "obround")
    ) || p.get("flip").and_then(Value::as_bool).is_none()
    {
        return Err("flange: unrecognized position, height datum, direction, or relief".into());
    }
    if p.get("corner_relief_shape").is_some() || p.get("corner_relief").is_some() {
        if !matches!(
            str_of(p, "corner_relief_shape"),
            Some("round" | "tear" | "notch" | "rectangular")
        ) || need_num(p, "corner_relief", "flange corner")? <= 0.0
        {
            return Err("flange corner relief has no exact mapping".into());
        }
        let rule = item
            .get("relief_rule")
            .ok_or("flange corner requires a miter gap rule")?;
        // A square relief matches only for Inside bends, from the size of the bend zone up.
        if str_of(p, "corner_relief_shape") == Some("rectangular")
            && (str_of(p, "position") != Some("inside")
                || str_of(p, "height_from") != Some("outer")
                || need_num(p, "corner_relief", "flange corner")?
                    < need_num(rule, "thickness", "flange corner")? + radius - 1e-9)
        {
            return Err("flange corner relief has no exact mapping".into());
        }
        if need_num(rule, "gap", "flange miter")? < 0.0 {
            return Err("flange miter gap must be nonnegative".into());
        }
    }
    let allowed = [
        "type",
        "height",
        "angle",
        "radius",
        "edges",
        "position",
        "height_from",
        "bend_relief_shape",
        "flip",
        "name",
        "corner_relief_shape",
        "corner_relief",
        "start_setback",
        "end_setback",
        "offset",
    ];
    if p.as_object()
        .ok_or("flange: its settings are not in the expected format")?
        .keys()
        .any(|k| !allowed.contains(&k.as_str()))
    {
        return Err("flange: unrecognized parameter override".into());
    }
    let setbacks = [p.get("start_setback"), p.get("end_setback")];
    if setbacks.iter().any(Option::is_some)
        && !setbacks
            .iter()
            .all(|v| v.and_then(Value::as_f64).is_some_and(|n| n >= 0.0))
    {
        return Err("flange: a partial width needs both setbacks, neither negative".into());
    }
    if p.get("offset").is_some() {
        need_num(p, "offset", "flange")?;
    }
    let mut p = p.clone();
    if let Some(rule) = item.get("relief_rule") {
        for key in ["thickness", "bend_radius", "k_factor"] {
            need_num(rule, key, "flange relief rule")?;
        }
        let shape = need_str(rule, "bend_relief_shape", "flange relief rule")?;
        if shape != str_of(&p, "bend_relief_shape").unwrap_or("") {
            return Err("flange relief shape differs from rule".into());
        }
        if shape != "tear" {
            let w = need_num(rule, "relief_width", "flange relief")?;
            let d = need_num(rule, "relief_depth", "flange relief")?;
            if w <= 0.0 || d <= 0.0 || (shape == "obround" && d < w / 2.0) {
                return Err("flange relief dimensions cannot be expressed exactly".into());
            }
        }
        if let Some(k) = settle_flange_rule(rule, shape, out)? {
            p["k_factor"] = json!(k);
        }
    } else if str_of(&p, "bend_relief_shape") != Some("tear") {
        return Err("flange relief requires explicit rule dimensions".into());
    }
    out.push(cmd("sheet.flange", p.clone()));
    Ok(())
}

/// The name of the command that cuts the flat corners of the chamfer `name`. A command that begins
/// with a step's name and " (" stands for that step.
fn corner_cut_name(name: &str) -> String {
    format!("{name} (corners)")
}

/// The names a pattern or mirror repeats, including a chamfer's corner or opposite reference cut.
fn with_chamfer_cuts(features: &Value, cut: &HashSet<String>, opposite: &HashSet<String>) -> Value {
    let Some(names) = features.as_array() else {
        return features.clone();
    };
    let mut all = Vec::new();
    for name in names {
        if let Some(step) = name.as_str().filter(|step| cut.contains(*step)) {
            all.push(json!(corner_cut_name(step)));
        }
        all.push(name.clone());
        if let Some(step) = name.as_str().filter(|step| opposite.contains(*step)) {
            all.push(json!(format!("{step} (opposite)")));
        }
    }
    Value::Array(all)
}

fn is_point(value: &Value) -> bool {
    value.as_array().is_some_and(|point| {
        point.len() == 3 && point.iter().all(|v| v.as_f64().is_some_and(f64::is_finite))
    })
}

/// A chamfer. Where three of its edges meet at a square corner, Fusion's default corner has a flat,
/// `flat_corners`. It is the plane that cuts the corner off at twice the distance along each edge, so
/// a vertex chamfer makes it before the edges are cut.
fn emit_chamfer(item: &Value, out: &mut Vec<Value>) -> Result<(), String> {
    let distance = need_num(item, "distance_mm", "chamfer")?;
    let edges = arr_of(item, "edges");
    if distance <= 0.0
        || edges.is_empty()
        || edges.iter().any(|p| {
            p.as_array().map_or(true, |a| {
                a.len() != 3 || a.iter().any(|v| v.as_f64().is_none())
            })
        })
    {
        return Err("chamfer: positive distance and complete edge points required".into());
    }
    let mut params = json!({"name":need_str(item,"name","chamfer")?,
        "edges":edges,"distance":distance,"tangent_chain":item["tangent_chain"] == json!(true)});
    let two = item.get("distance2_mm").is_some();
    let angle = item.get("angle_deg").is_some();
    if two || angle {
        if two && angle {
            return Err("chamfer: a second distance and an angle cannot both be set".into());
        }
        let flip = item
            .get("reference_flip")
            .and_then(Value::as_bool)
            .ok_or("chamfer: it is not known which face gets the first size")?;
        let key = if two { "distance2_mm" } else { "angle_deg" };
        let size = need_num(item, key, "chamfer")?;
        if size <= 0.0 || (angle && size >= 180.0) {
            return Err("chamfer: invalid second distance or angle".into());
        }
        params[if two { "distance2" } else { "angle" }] = json!(size);
        params["flip"] = json!(flip);
    }
    let body = str_of(item, "body");
    if let Some(body) = body {
        params["body"] = json!(body);
    }
    let opposite = if let Some(edges) = item.get("opposite_edges") {
        if !(two || angle)
            || edges.as_array().map_or(true, |edges| {
                edges.is_empty() || !edges.iter().all(is_point)
            })
        {
            return Err(
                "chamfer: opposite reference edges need two sizes and complete points".into(),
            );
        }
        let mut next = params.clone();
        next["name"] = json!(format!("{} (opposite)", need_str(item, "name", "chamfer")?));
        next["edges"] = edges.clone();
        next["flip"] = json!(params["flip"] != json!(true));
        Some(next)
    } else {
        None
    };
    if let Some(corners) = item.get("flat_corners") {
        let given = corners.as_array().map_or(&[][..], Vec::as_slice);
        if given.is_empty() || !given.iter().all(is_point) {
            return Err("chamfer: flat corners need complete points".into());
        }
        if two || angle {
            return Err("chamfer: flat corners need one equal distance".into());
        }
        // Without a name SolidCraft takes the nearest body, which can be the wrong one of two.
        let body = body.ok_or("chamfer: flat corners need the name of their body")?;
        out.push(cmd(
            "solid.vertex_chamfer",
            json!({"name": corner_cut_name(need_str(item, "name", "chamfer")?),
                "vertices": corners, "distance": 2.0 * distance, "body": body}),
        ));
    }
    out.push(cmd("solid.chamfer", params));
    if let Some(next) = opposite {
        out.push(cmd("solid.chamfer", next));
    }
    Ok(())
}

/// A pattern of two that takes no step is a copy where the body stands. SolidCraft 0.71 refuses
/// that as a pattern. Every version takes it as a move by nothing that keeps its source.
fn copy_in_place(params: &Value) -> Option<Value> {
    let bodies = arr_of(params, "bodies");
    let names: Vec<Value> = match str_of(params, "body_name") {
        Some(name) if bodies.len() == 1 => vec![json!(name)],
        _ => arr_of(params, "body_names").to_vec(),
    };
    let in_place = params["join"] == false
        && params["distance1"] == "count_spacing"
        && params["count1"].as_f64() == Some(2.0)
        && params["spacing1"].as_f64() == Some(0.0)
        && ["count2", "dir2", "skip"]
            .iter()
            .all(|key| params.get(*key).is_none());
    if !in_place || bodies.is_empty() || names.len() != bodies.len() {
        return None;
    }
    let mut copy = json!({"bodies": bodies, "copy": true, "body_names": names,
        "matrix": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]});
    if let Some(name) = str_of(params, "name") {
        copy["name"] = json!(name);
    }
    Some(cmd("solid.move", copy))
}

/// A face pattern names one owning body and picks each face strictly inside its boundary.
fn pattern_faces(params: &mut Value) -> Result<(), String> {
    let Some(faces) = params.get("faces") else {
        return Ok(());
    };
    let picks = faces
        .as_array()
        .filter(|faces| !faces.is_empty())
        .ok_or("pattern of faces: the selected faces are missing")?;
    let body = picks[0]["body"]
        .as_str()
        .filter(|body| !body.is_empty())
        .ok_or(
            "pattern of faces: every selected face must name the same body and an interior point",
        )?;
    let mut points = Vec::new();
    for face in picks {
        if face["body"].as_str() != Some(body) || !is_point(&face["point"]) {
            return Err("pattern of faces: every selected face must name the same body and an interior point".into());
        }
        points.push(face["point"].clone());
    }
    if ["features", "bodies", "components"]
        .iter()
        .any(|key| params.get(*key).is_some())
    {
        return Err(
            "pattern of faces: faces cannot be mixed with features, bodies, or components".into(),
        );
    }
    if params.get("body").is_some() && str_of(params, "body") != Some(body) {
        return Err(
            "pattern of faces: every selected face must name the same body and an interior point"
                .into(),
        );
    }
    let body = body.to_string();
    params["faces"] = json!(points);
    params["body"] = json!(body);
    Ok(())
}

/// `alone` says that the part surely has no second body, so a closed shell needs no name.
fn emit_shell(item: &Value, alone: bool, out: &mut Vec<Value>) -> Result<(), String> {
    let faces = need_val(item, "faces", "shell")?;
    let mut params = json!({
        "name": need_str(item, "name", "shell")?,
        "thickness": need_num(item, "thickness_mm", "shell")?,
        "direction": need_str(item, "direction", "shell")?,
        "faces": faces,
        "tangent_chain": false,
    });
    match str_of(item, "body") {
        Some(body) => params["body"] = json!(body),
        // No picked point says which body becomes a closed hollow one.
        None if !alone && faces.as_array().map_or(true, |f| f.is_empty()) => {
            return Err("shell: without an opened face it has to name its body".into());
        }
        None => {}
    }
    out.push(cmd("solid.shell", params));
    Ok(())
}

fn emit_extrude(
    item: &Value,
    sketches: &HashMap<String, String>,
    out: &mut Vec<Value>,
    warnings: &mut Vec<String>,
) -> Result<(), String> {
    let name = need_str(item, "name", "extrude")?;
    let what = format!("extrude {name}");
    let sketch_id = need_str(item, "sketch", &what)?;
    let sketch = sketches
        .get(sketch_id)
        .ok_or_else(|| format!("{what}: sketch {sketch_id} is not in the timeline before it"))?;
    let _ = warnings;
    let extent = need_val(item, "extent", &what)?;
    let mut p = Map::new();
    p.insert("sketch".into(), json!(sketch));
    p.insert("name".into(), json!(name));
    if let Some(body) = str_of(item, "body_name") {
        p.insert("body_name".into(), json!(body));
    }
    p.insert("operation".into(), json!(operation_of(item)));
    if let Some(thin) = item.get("thin") {
        let thickness = need_num(thin, "thickness_mm", &what)?;
        let side = str_of(thin, "side")
            .filter(|side| thickness > 0.0 && ["center", "inside", "outside"].contains(side))
            .ok_or_else(|| {
                format!("{what}: a thin wall needs a positive thickness and a proven side")
            })?;
        p.insert("thin".into(), json!(true));
        p.insert("thickness".into(), json!(thickness));
        p.insert("side".into(), json!(side));
    }
    // The curves of an open wall. SolidCraft takes them only with `thin`, and never beside regions.
    if let Some(curves) = item.get("curves") {
        let ids = arr_of(item, "curves");
        if item.get("thin").is_none()
            || !arr_of(item, "profiles").is_empty()
            || ids.is_empty()
            || ids.iter().any(|id| id.as_str().is_none())
        {
            return Err(format!(
                "{what}: only a thin wall can follow curves, and only without regions"
            ));
        }
        p.insert("curves".into(), curves.clone());
    }

    for (source, target) in [("taper_deg", "taper"), ("start_offset_mm", "start_offset")] {
        if let Some(value) = num_of(item, source).filter(|v| *v != 0.0) {
            p.insert(target.into(), json!(value));
        }
    }
    // Zero is significant: the engine otherwise inherits the first side's taper.
    if let Some(value) = num_of(item, "taper2_deg") {
        if str_of(extent, "type") != Some("two_sides") && extent.get("distance2_mm").is_none() {
            return Err(format!(
                "{what}: a taper on the second side requires a distance on both sides"
            ));
        }
        p.insert("taper2".into(), json!(value));
    }
    if !arr_of(item, "targets").is_empty() {
        p.insert("targets".into(), json!(arr_of(item, "targets")));
    }
    match str_of(extent, "type") {
        Some("to") => {
            p.insert("to".into(), need_val(extent, "to", &what)?.clone());
            p.insert(
                "extend_to_face".into(),
                json!(extent
                    .get("extend_to_face")
                    .and_then(Value::as_bool)
                    .unwrap_or(false)),
            );
            p.insert(
                "direction".into(),
                json!(str_of(extent, "direction").unwrap_or("positive")),
            );
        }
        Some("distance") => {
            p.insert(
                "distance".into(),
                json!(need_num(extent, "distance_mm", &what)?),
            );
            p.insert(
                "direction".into(),
                json!(str_of(extent, "direction").unwrap_or("positive")),
            );
        }
        Some("two_sides") => {
            p.insert(
                "distance".into(),
                json!(need_num(extent, "distance_mm", &what)?),
            );
            p.insert(
                "distance2".into(),
                json!(need_num(extent, "distance2_mm", &what)?),
            );
        }
        Some("to_entity") => {
            if extent.get("to_offset").is_some() {
                p.insert(
                    "to_offset".into(),
                    json!(need_num(extent, "to_offset", &what)?),
                );
            }
            // The second side is a distance and runs the other way from the object.
            if extent.get("distance2_mm").is_some() {
                let distance2 = need_num(extent, "distance2_mm", &what)?;
                if distance2 <= 0.0 {
                    return Err(format!(
                        "{what}: the side away from the object needs a positive distance"
                    ));
                }
                p.insert("distance2".into(), json!(distance2));
            }
            p.insert("to".into(), need_val(extent, "point_mm", &what)?.clone());
            p.insert(
                "extend_to_face".into(),
                json!(extent
                    .get("extend_to_face")
                    .and_then(Value::as_bool)
                    .unwrap_or(false)),
            );
        }
        Some("through_all") => {
            p.insert("through_all".into(), json!(true));
            p.insert(
                "direction".into(),
                json!(str_of(extent, "direction").unwrap_or("positive")),
            );
        }
        other => return Err(format!("{what}: unknown extent {other:?}")),
    }
    if let Some(profiles) = profiles_param(item) {
        p.insert("profiles".into(), profiles);
        if picks_points(item) {
            p.insert("exact_regions".into(), json!(true));
        }
    }
    out.push(cmd("solid.extrude", Value::Object(p)));
    Ok(())
}

fn emit_revolve(
    item: &Value,
    sketches: &HashMap<String, String>,
    out: &mut Vec<Value>,
) -> Result<(), String> {
    let name = need_str(item, "name", "revolve")?;
    let what = format!("revolve {name}");
    let sketch_id = need_str(item, "sketch", &what)?;
    let sketch = sketches
        .get(sketch_id)
        .ok_or_else(|| format!("{what}: sketch {sketch_id} is not in the timeline before it"))?;
    let axis = need_val(item, "axis", &what)?;
    let axis_param = match str_of(axis, "type") {
        Some("sketch_line") => json!(need_str(axis, "entity", &what)?),
        Some("sketch_axis") => json!({
            "type": "sketch_axis",
            "axis": need_str(axis, "axis", &what)?,
        }),
        other => return Err(format!("{what}: unknown axis {other:?}")),
    };
    let mut p = Map::new();
    p.insert("sketch".into(), json!(sketch));
    p.insert("name".into(), json!(name));
    if let Some(body) = str_of(item, "body_name") {
        p.insert("body_name".into(), json!(body));
    }
    p.insert("axis".into(), axis_param);
    if let Some(point) = item.get("to_point_mm") {
        p.insert("to".into(), point.clone());
    } else {
        p.insert("angle".into(), json!(need_num(item, "angle_deg", &what)?));
    }
    if let Some(angle) = num_of(item, "angle2_deg").filter(|v| *v != 0.0) {
        p.insert("angle2".into(), json!(angle));
    }
    if item.get("symmetric").and_then(Value::as_bool) == Some(true) {
        p.insert("direction".into(), json!("symmetric"));
    }
    p.insert("operation".into(), json!(operation_of(item)));
    if let Some(profiles) = profiles_param(item) {
        p.insert("profiles".into(), profiles);
        if picks_points(item) {
            p.insert("exact_regions".into(), json!(true));
        }
    }
    if !arr_of(item, "targets").is_empty() {
        p.insert("targets".into(), json!(arr_of(item, "targets")));
    }
    out.push(cmd("solid.revolve", Value::Object(p)));
    Ok(())
}

/// The ids of the sketch curves a surface step uses.
fn surface_curves<'a>(item: &'a Value, what: &str) -> Result<&'a [Value], String> {
    let curves = arr_of(item, "curves");
    if curves.is_empty()
        || curves
            .iter()
            .any(|c| c.as_str().unwrap_or_default().is_empty())
    {
        return Err(format!(
            "{what}: the sketch curves it uses must be identified"
        ));
    }
    Ok(curves)
}

/// A point or direction of three finite numbers.
fn is_triple(value: &Value) -> bool {
    value
        .as_array()
        .is_some_and(|p| p.len() == 3 && p.iter().all(|v| v.as_f64().is_some_and(f64::is_finite)))
}

/// A list of points, with at least one.
fn surface_points<'a>(item: &'a Value, key: &str, what: &str) -> Result<&'a [Value], String> {
    let points = arr_of(item, key);
    if points.is_empty() || !points.iter().all(is_triple) {
        return Err(format!("{what}: explicit numeric {key} points required"));
    }
    Ok(points)
}

/// An extrude or a revolve of open or closed sketch curves, as a surface.
fn emit_surface_sweep(
    item: &Value,
    sketches: &HashMap<String, String>,
    out: &mut Vec<Value>,
) -> Result<(), String> {
    let name = need_str(item, "name", "surface")?;
    let sketch_id = need_str(item, "sketch", name)?;
    let sketch = sketches
        .get(sketch_id)
        .ok_or_else(|| format!("{name}: sketch {sketch_id} is not in the timeline before it"))?;
    let mut params = json!({"sketch": sketch, "curves": surface_curves(item, name)?, "name": name});
    if let Some(body) = str_of(item, "body_name") {
        params["body_name"] = json!(body);
    }
    if str_of(item, "kind") == Some("surface_revolve") {
        let axis = need_val(item, "axis", name)?;
        params["axis"] = json!(need_str(axis, "entity", name)?);
        params["angle"] = json!(need_num(item, "angle_deg", name)?);
        if let Some(angle) = num_of(item, "angle2_deg").filter(|v| *v != 0.0) {
            params["angle2"] = json!(angle);
        }
        if item.get("symmetric").and_then(Value::as_bool) == Some(true) {
            params["symmetric"] = json!(true);
        }
        out.push(cmd("surface.revolve", params));
        return Ok(());
    }
    let extent = need_val(item, "extent", name)?;
    params["distance"] = json!(need_num(extent, "distance_mm", name)?);
    match str_of(extent, "type") {
        Some("distance") => {
            params["direction"] = json!(str_of(extent, "direction").unwrap_or("positive"));
        }
        Some("two_sides") => {
            params["distance2"] = json!(need_num(extent, "distance2_mm", name)?);
        }
        other => return Err(format!("{name}: a surface extrude can't end at {other:?}")),
    }
    if let Some(offset) = num_of(item, "start_offset_mm").filter(|v| *v != 0.0) {
        params["start_offset"] = json!(offset);
    }
    out.push(cmd("surface.extrude", params));
    Ok(())
}

/// Patch, Stitch, Trim, Extend, and Offset. They find the bodies they work on by name.
fn emit_surface_step(
    item: &Value,
    sketches: &HashMap<String, String>,
    named_bodies: &mut HashSet<String>,
    out: &mut Vec<Value>,
) -> Result<(), String> {
    let name = need_str(item, "name", "surface")?;
    let body = str_of(item, "body");
    let used = body
        .into_iter()
        .chain(arr_of(item, "bodies").iter().filter_map(Value::as_str));
    for used in used {
        if !named_bodies.contains(used) {
            return Err(format!("{name}: no exported step names its body {used}"));
        }
    }
    let sketch_curves = |from: &Value| -> Result<(String, Vec<Value>), String> {
        let id = need_str(from, "sketch", name)?;
        let sketch = sketches
            .get(id)
            .ok_or_else(|| format!("{name}: unknown sketch {id}"))?;
        Ok((sketch.clone(), surface_curves(from, name)?.to_vec()))
    };
    match need_str(item, "kind", name)? {
        "surface_patch" => {
            let mut params = json!({"name": name});
            if let Some(body) = body {
                params["body"] = json!(body);
                params["edges"] = json!(surface_points(item, "edges", name)?);
            } else {
                let (sketch, curves) = sketch_curves(item)?;
                params["sketch"] = json!(sketch);
                params["profiles"] = json!([{"curves": curves}]);
            }
            if let Some(made) = str_of(item, "body_name") {
                params["body_name"] = json!(made);
            }
            out.push(cmd("surface.patch", params));
        }
        "surface_stitch" => {
            let bodies: Vec<&str> = arr_of(item, "bodies")
                .iter()
                .filter_map(Value::as_str)
                .collect();
            if bodies.len() < 2 {
                return Err(format!("{name}: at least two surface bodies required"));
            }
            let tolerance = need_num(item, "tolerance_mm", name)?;
            out.push(cmd(
                "surface.stitch",
                json!({"name": name, "bodies": bodies, "tolerance": tolerance}),
            ));
            for used in &bodies {
                named_bodies.remove(*used);
            }
            // The others are sewn into the first body, which keeps its name.
            let made = str_of(item, "body_name").unwrap_or(bodies[0]);
            if made != bodies[0] {
                out.push(cmd("body.rename", json!({"body": bodies[0], "name": made})));
            }
            named_bodies.insert(made.to_string());
        }
        "surface_trim" => {
            let mut params = json!({"name": name, "body": need_str(item, "body", name)?,
                "keep": surface_points(item, "keep", name)?});
            match (item.get("plane"), item.get("curves"), item.get("tool")) {
                (Some(plane), None, None) => {
                    if !["origin", "normal"]
                        .iter()
                        .all(|key| plane.get(*key).is_some_and(is_triple))
                    {
                        return Err(format!("{name}: the plane needs an origin and a normal"));
                    }
                    params["plane"] = plane.clone();
                }
                (None, Some(tool), None) => {
                    let (sketch, curves) = sketch_curves(tool)?;
                    params["curves"] = json!({"sketch": sketch, "curves": curves});
                }
                // Another surface body. With a point, the face there cuts, extended. Without one, the
                // whole body cuts as it is and never past its end.
                (None, None, Some(tool)) => {
                    let sheet = need_str(tool, "body", name)?;
                    if Some(sheet) == body || !named_bodies.contains(sheet) {
                        return Err(format!("{name}: no exported step names its tool {sheet}"));
                    }
                    params["tool"] = json!({"body": sheet});
                    if let Some(point) = tool.get("point") {
                        if !is_triple(point) {
                            return Err(format!("{name}: the tool needs a numeric point"));
                        }
                        params["tool"]["point"] = point.clone();
                    }
                }
                _ => {
                    return Err(format!(
                        "{name}: a trim needs one tool: a plane, sketch curves, or a surface body"
                    ))
                }
            }
            out.push(cmd("surface.trim", params));
        }
        "surface_offset" => {
            let distance = need_num(item, "distance_mm", name)?;
            let made = need_str(item, "body_name", name)?;
            if !distance.is_finite() || made.is_empty() {
                return Err(format!(
                    "{name}: a finite distance and the name of its surface required"
                ));
            }
            // Every face is listed, so SolidCraft has no tangent ones to look for.
            out.push(cmd(
                "surface.offset",
                json!({"name": name, "body": need_str(item, "body", name)?,
                    "faces": surface_points(item, "faces", name)?, "distance": distance,
                    "chain": false, "body_name": made}),
            ));
        }
        _ => {
            let distance = need_num(item, "distance_mm", name)?;
            if distance <= 0.0 {
                return Err(format!("{name}: a positive distance required"));
            }
            let neighbours = item
                .get("neighbours")
                .and_then(Value::as_bool)
                .ok_or_else(|| format!("{name}: missing neighbours"))?;
            let mut params = json!({"name": name, "body": need_str(item, "body", name)?,
                "edges": surface_points(item, "edges", name)?, "distance": distance});
            match str_of(item, "mode").unwrap_or("natural") {
                "natural" => {
                    params["mode"] = json!("natural");
                    params["neighbours"] = json!(neighbours);
                }
                // A strip of its own that leaves the edge straight on, square to it.
                "tangent" => {
                    params["mode"] = json!("law");
                    params["angle"] = json!(0);
                }
                other => return Err(format!("{name}: unknown extension {other}")),
            }
            out.push(cmd("surface.extend", params));
        }
    }
    Ok(())
}

// Inventor's guarded coil and planar sweep readers only produce these exact forms.
fn emit_coil(
    item: &Value,
    sketches: &HashMap<String, String>,
    out: &mut Vec<Value>,
) -> Result<(), String> {
    let name = need_str(item, "name", "path feature")?;
    let kind = need_str(item, "kind", name)?;
    let sketch_id = need_str(item, "sketch", name)?;
    let sketch = sketches
        .get(sketch_id)
        .ok_or_else(|| format!("{name}: unknown sketch {sketch_id}"))?;
    let mut p = Map::new();
    p.insert("name".into(), json!(name));
    p.insert("sketch".into(), json!(sketch));
    p.insert("operation".into(), json!(operation_of(item)));
    let profiles =
        profiles_param(item).ok_or_else(|| format!("{name}: missing selected profiles"))?;
    p.insert("profiles".into(), profiles);
    if uses_points(item) {
        return Err(format!(
            "{name}: point-selected path profiles are not supported exactly"
        ));
    }
    if kind == "coil" {
        let axis = need_val(item, "axis", name)?;
        if !axis.is_string() {
            for key in ["origin", "dir"] {
                let v = axis
                    .get(key)
                    .and_then(Value::as_array)
                    .filter(|v| v.len() == 3 && v.iter().all(|n| n.as_f64().is_some()))
                    .ok_or_else(|| format!("{name}: invalid coil axis {key}"))?;
                if key == "dir" && v.iter().all(|n| n.as_f64() == Some(0.0)) {
                    return Err(format!("{name}: zero coil axis direction"));
                }
            }
        }
        p.insert("axis".into(), axis.clone());
        for (src, dst) in [("pitch_mm", "pitch"), ("revolutions", "revolutions")] {
            let value = need_num(item, src, name)?;
            if value <= 0.0 {
                return Err(format!("{name}: {src} must be positive"));
            }
            p.insert(dst.into(), json!(value));
        }
        for key in ["clockwise", "reversed"] {
            p.insert(
                key.into(),
                json!(item
                    .get(key)
                    .and_then(Value::as_bool)
                    .ok_or_else(|| format!("{name}: missing {key}"))?),
            );
        }
        // With a sketch section its plane defines the ends. SolidCraft refuses
        // end_cut (and built-in section parameters) in this form.
    }
    out.push(cmd(&format!("solid.{kind}"), Value::Object(p)));
    Ok(())
}

/// A pattern along curves of one sketch. SolidCraft measures it from `start`, so its copies don't
/// depend on where it finds the original on the path.
fn path_pattern(
    item: &Value,
    name: &str,
    sketches: &HashMap<String, String>,
) -> Result<Value, String> {
    let id = need_str(item, "sketch", name)?;
    let sketch = sketches
        .get(id)
        .ok_or_else(|| format!("{name}: unknown path sketch {id}"))?;
    let path = arr_of(item, "path");
    if path.is_empty() || !path.iter().all(Value::is_string) {
        return Err(format!("{name}: the path needs the ids of its curves"));
    }
    let mut params = need_val(item, "parameters", name)?
        .as_object()
        .ok_or_else(|| format!("pattern {name}: its settings are not in the expected format"))?
        .clone();
    for key in ["count", "spacing", "start", "flip", "orientation"] {
        if !params.contains_key(key) {
            return Err(format!("{name}: missing {key}"));
        }
    }
    params.insert("path_sketch".into(), json!(sketch));
    params.insert("path".into(), json!(path));
    Ok(cmd("solid.pattern.path", Value::Object(params)))
}

fn emit_sweep(
    item: &Value,
    sketches: &HashMap<String, String>,
    out: &mut Vec<Value>,
) -> Result<(), String> {
    let name = need_str(item, "name", "sweep")?;
    let sketch_id = need_str(item, "sketch", name)?;
    let sketch = sketches
        .get(sketch_id)
        .ok_or_else(|| format!("{name}: unknown profile sketch"))?;
    let orientation = need_str(item, "orientation", name)?;
    if !matches!(orientation, "perpendicular" | "parallel") {
        return Err(format!("{name}: unsupported sweep orientation"));
    }
    for key in ["taper_deg"] {
        if num_of(item, key).unwrap_or(0.0) != 0.0 {
            return Err(format!(
                "{name}: sweep {key} has no verified exact translation"
            ));
        }
    }
    if item.get("rails").is_some() {
        return Err(format!(
            "{name}: sweep guide rails have no verified exact translation"
        ));
    }
    let twist = match item.get("twist_deg") {
        None => 0.0,
        Some(value) => value
            .as_f64()
            .filter(|v| v.is_finite() && v.abs() <= 1440.0)
            .ok_or_else(|| format!("{name}: the sweep twist must be within +/-1440 degrees"))?,
    };
    // The profile's size at the end of the path, from 1 at its start.
    let end_scale = match item.get("end_scale") {
        None => 1.0,
        Some(value) => value
            .as_f64()
            .filter(|v| (0.01..=100.0).contains(v))
            .ok_or_else(|| format!("{name}: the size at the sweep's end has to be 0.01 to 100 times the one at its start"))?,
    };
    let guide_rail = match item.get("guide_rail") {
        None => None,
        Some(rail) => {
            // SolidCraft's rail sets the turn and the size of the profile itself.
            if twist != 0.0 || end_scale != 1.0 || orientation != "perpendicular" {
                return Err(format!(
                    "{name}: a sweep with a guide rail takes no twist, end scale, or orientation"
                ));
            }
            let sid = need_str(rail, "sketch", name)?;
            let sketch = sketches
                .get(sid)
                .ok_or_else(|| format!("{name}: the guide rail sketch was not exported"))?;
            let curves = arr_of(rail, "curves");
            if curves.is_empty() || !curves.iter().all(Value::is_string) {
                return Err(format!("{name}: the guide rail lists no curves"));
            }
            let fit = need_str(item, "rail_fit", name)?;
            if !matches!(fit, "scale" | "stretch") {
                return Err(format!(
                    "{name}: the model doesn't say how the sweep follows its rail"
                ));
            }
            Some((json!([{"sketch": sketch, "curves": curves}]), fit))
        }
    };
    let inventor_path = item.get("path_sketch").is_some();
    if inventor_path && (profiles_param(item).is_none() || uses_points(item)) {
        return Err(format!(
            "{name}: point-selected or missing path profiles are not supported exactly"
        ));
    }
    let path = arr_of(item, "path")
        .iter()
        .map(|entry| {
            if inventor_path {
                return entry
                    .as_str()
                    .map(|s| json!(s))
                    .ok_or_else(|| format!("{name}: invalid path"));
            }
            let sid = need_str(entry, "sketch", name)?;
            let sketch = sketches
                .get(sid)
                .ok_or_else(|| format!("{name}: unknown path sketch"))?;
            Ok(json!({"sketch": sketch, "curve": need_str(entry, "curve", name)?}))
        })
        .collect::<Result<Vec<Value>, String>>()?;
    if path.is_empty() {
        return Err(format!("{name}: empty sweep path"));
    }
    let path_sketch = if inventor_path {
        let sid = need_str(item, "path_sketch", name)?;
        json!(sketches
            .get(sid)
            .ok_or_else(|| format!("{name}: unknown path sketch {sid}"))?)
    } else {
        path[0]["sketch"].clone()
    };
    let mut params = json!({"name": name, "sketch": sketch, "path_sketch": path_sketch, "path": path,
        "orientation": orientation, "operation": operation_of(item)});
    if let Some(body) = str_of(item, "body_name") {
        params["body_name"] = json!(body);
    }
    if !arr_of(item, "targets").is_empty() {
        params["targets"] = json!(arr_of(item, "targets"));
    }
    if let Some(profiles) = profiles_param(item) {
        params["profiles"] = profiles;
        if picks_points(item) {
            params["exact_regions"] = json!(true);
        }
    }
    if twist != 0.0 {
        params["twist"] = json!(twist);
    }
    if end_scale != 1.0 {
        params["scale"] = json!(end_scale);
    }
    if let Some((rails, fit)) = guide_rail {
        params["rails"] = rails;
        params["rail_fit"] = json!(fit);
        // With rails, SolidCraft refuses an orientation, even the default one.
        if let Some(p) = params.as_object_mut() {
            p.remove("orientation");
        }
    }
    out.push(cmd("solid.sweep", params));
    Ok(())
}

// Sketch references in the neutral model are timeline ids, never display names.
fn emit_loft_wall(
    item: &Value,
    sketches: &HashMap<String, String>,
    out: &mut Vec<Value>,
) -> Result<(), String> {
    let kind = need_str(item, "kind", "feature")?;
    let name = need_str(item, "name", kind)?;
    let resolve = |v: &Value| -> Result<Value, String> {
        let id = need_str(v, "sketch", name)?;
        Ok(json!(sketches
            .get(id)
            .ok_or_else(|| format!("{name}: unknown sketch {id}"))?))
    };
    let mut p = json!({"name": name});
    if kind == "loft" {
        // Neither topology merging nor a closed loop has an equivalent loft parameter.
        // Do not silently drop explicit neutral-model options from another exporter.
        if item
            .get("merge_tangent_faces")
            .is_some_and(|v| v != &json!(true))
        {
            return Err(format!(
                "{name}: a loft that merges tangent faces cannot be reproduced exactly"
            ));
        }
        if item.get("closed").is_some_and(|v| v != &json!(false)) {
            return Err(format!(
                "{name}: a closed loft cannot be reproduced exactly"
            ));
        }
        let mut sections = Vec::new();
        for section in arr_of(item, "sections") {
            let mut section = section.clone();
            section["sketch"] = resolve(&section)?;
            if let Some(profiles) = profiles_param(&section) {
                section["profiles"] = profiles;
            }
            sections.push(section);
        }
        if !(2..=50).contains(&sections.len()) {
            return Err(format!("{name}: loft needs 2 to 50 sections"));
        }
        p["sections"] = json!(sections);
        for key in ["rails", "centerline"] {
            if let Some(value) = item.get(key) {
                if key == "rails" {
                    let mut rails = Vec::new();
                    for rail in value
                        .as_array()
                        .ok_or_else(|| format!("{name}: invalid rails"))?
                    {
                        let mut r = rail.clone();
                        r["sketch"] = resolve(rail)?;
                        rails.push(r);
                    }
                    p[key] = json!(rails);
                } else {
                    let mut r = value.clone();
                    r["sketch"] = resolve(value)?;
                    p[key] = r;
                }
            }
        }
        for key in [
            "connectors",
            "rail_fit",
            "leave",
            "continuity",
            "targets",
            "body_name",
        ] {
            if let Some(v) = item.get(key) {
                p[key] = v.clone();
            }
        }
        p["operation"] = json!(operation_of(item));
    } else {
        p["sketch"] = resolve(item)?;
        if arr_of(item, "curves").is_empty() {
            return Err(format!("{name}: empty wall curves"));
        }
        if need_num(item, "thickness_mm", name)? <= 0.0 {
            return Err(format!("{name}: thickness must be positive"));
        }
        p["thickness"] = item["thickness_mm"].clone();
        if let Some(v) = item.get("depth_mm") {
            p["depth"] = v.clone();
        }
        for key in ["curves", "direction", "extend", "symmetric", "flip"] {
            if let Some(v) = item.get(key) {
                p[key] = v.clone();
            }
        }
    }
    out.push(cmd(&format!("solid.{kind}"), p));
    Ok(())
}

/// A full round: a side, the flat face that becomes the round, and the parallel side. The sides give the
/// radius, and SolidCraft refuses any size beside them.
fn emit_full_round(item: &Value, name: &str, out: &mut Vec<Value>) -> Result<(), String> {
    let what = format!("fillet {name}");
    let faces = arr_of(item, "faces");
    let is_point = |point: &Value| {
        point
            .as_array()
            .is_some_and(|p| p.len() == 3 && p.iter().all(|v| v.as_f64().is_some()))
    };
    if faces.len() != 3 || !faces.iter().all(is_point) {
        return Err(format!(
            "{what}: a full round needs a point on each of its three faces"
        ));
    }
    if ["edge_sets", "corner", "setbacks", "tangent_chain"]
        .iter()
        .any(|key| item.get(*key).is_some())
    {
        return Err(format!("{what}: a full round takes only its three faces"));
    }
    let mut params = json!({"name": name, "type": "full_round", "faces": faces});
    if let Some(body) = str_of(item, "body") {
        params["body"] = json!(body);
    }
    out.push(cmd("solid.fillet", params));
    Ok(())
}

fn emit_fillet(item: &Value, out: &mut Vec<Value>) -> Result<(), String> {
    let name = need_str(item, "name", "fillet")?;
    if str_of(item, "fillet_type") == Some("full_round") {
        return emit_full_round(item, name, out);
    }
    let what = format!("fillet {name}");
    let sets = arr_of(item, "edge_sets");
    if sets.is_empty() {
        return Err(format!("{what}: no edge sets"));
    }
    let mut edges = Vec::new();
    let mut radii = Vec::new();
    for set in sets {
        let radius = need_num(set, "radius_mm", &what)?;
        if radius <= 0.0 {
            return Err(format!("{what}: radius must be positive"));
        }
        let points: Vec<Value> = arr_of(set, "edges")
            .iter()
            .map(|e| {
                let point = need_val(e, "point", &what)?;
                if point.as_array().map_or(true, |p| {
                    p.len() != 3 || p.iter().any(|v| v.as_f64().is_none())
                }) {
                    return Err(format!(
                        "{what}: edge point must have three numeric coordinates"
                    ));
                }
                Ok(point.clone())
            })
            .collect::<Result<_, String>>()?;
        if points.is_empty() {
            return Err(format!("{what}: an edge set has no edge points"));
        }
        radii.extend(points.iter().map(|_| json!(radius)));
        edges.extend(points);
    }
    let mut params = json!({"name": name, "edges": edges, "radius": radii[0]});
    if let Some(chain) = item.get("tangent_chain").and_then(Value::as_bool) {
        params["tangent_chain"] = json!(chain);
    }
    // The body that owns the selected edges: without it a point on edges of two
    // bodies is refused by the engine.
    if let Some(body) = str_of(item, "body") {
        params["body"] = json!(body);
    }
    if let Some(kind) = str_of(item, "fillet_type") {
        if !["chord", "variable"].contains(&kind) || sets.len() != 1 {
            return Err(format!(
                "{what}: a fillet by chord length or with a changing radius can only have one set of edges"
            ));
        }
        params["type"] = json!(kind);
    }
    if str_of(item, "fillet_type") == Some("variable") {
        let end = need_num(item, "radius2_mm", &what)?;
        if end < 0.0 {
            return Err(format!("{what}: negative end radius"));
        }
        let start = need_val(item, "start", &what)?;
        if start.as_array().map_or(true, |p| {
            p.len() != 3 || p.iter().any(|v| v.as_f64().is_none())
        }) {
            return Err(format!("{what}: start requires three coordinates"));
        }
        params["radius2"] = json!(end);
        params["start"] = need_val(item, "start", &what)?.clone();
        if let Some(mid) = item.get("mid") {
            params["mid"] = mid.clone();
        }
        if let Some(smooth) = item.get("smooth") {
            params["smooth"] = smooth.clone();
        }
    }
    if let Some(corner) = item.get("corner") {
        if sets.len() != 1 || item.get("fillet_type").is_some() {
            return Err(format!(
                "{what}: corner policy requires one constant radius"
            ));
        }
        params["corner"] = corner.clone();
    }
    if let Some(setbacks) = item.get("setbacks") {
        if sets.len() != 1 || item.get("fillet_type").is_some() {
            return Err(format!("{what}: setbacks require one constant radius"));
        }
        params["setbacks"] = setbacks.clone();
    }
    if sets.len() > 1 {
        params["edge_radii"] = json!(radii);
        params["tangent_chain"] = json!(false);
    }
    out.push(cmd("solid.fillet", params));
    Ok(())
}

/// The Unified threads that are named by a number instead of a size in inches. SolidCraft writes
/// them with a "#": without it, "1-64" would be a size in inches.
const NUMBER_SIZES: [&str; 21] = [
    "0-80", "1-64", "1-72", "2-56", "2-64", "3-48", "3-56", "4-40", "4-48", "5-40", "5-44", "6-32",
    "6-40", "8-32", "8-36", "10-24", "10-32", "12-24", "12-28", "12-32", "10-28",
];

/// SolidCraft's name for the size of a cosmetic thread, or None for a standard whose sizes it may
/// not know by Fusion's name for them.
fn thread_size(thread: &Value) -> Option<String> {
    let standard = str_of(thread, "standard")?;
    if !["ISO Metric profile", "ANSI Unified Screw Threads"].contains(&standard) {
        return None;
    }
    let designation = str_of(thread, "designation")?;
    let numbered = standard == "ANSI Unified Screw Threads"
        && NUMBER_SIZES.contains(&designation.split(' ').next().unwrap_or(""));
    let sign = if numbered { "#" } else { "" };
    Some(format!("{sign}{designation}"))
}

/// Whether a step only labels cylinders that already have their size: a cosmetic thread that states
/// its standard. The shape doesn't depend on it, so it never costs a part its steps.
fn is_thread_label(item: &Value) -> bool {
    let params = &item["parameters"];
    str_of(item, "kind") == Some("thread")
        && params["modeled"].as_bool() == Some(false)
        && params["standard"].is_string()
}

/// The parameters for a hole's cosmetic thread, or None when SolidCraft may not know its size.
/// SolidCraft then only lists the thread; the hole keeps the diameter it is given.
fn cosmetic_thread(thread: &Value) -> Option<Map<String, Value>> {
    let mut p = Map::new();
    p.insert("thread".into(), json!(thread_size(thread)?));
    if let Some(class) = str_of(thread, "class").filter(|class| !class.is_empty()) {
        p.insert("thread_class".into(), json!(class));
    }
    if thread.get("right_handed").and_then(Value::as_bool) == Some(false) {
        p.insert("hand".into(), json!("left"));
    }
    Some(p)
}

fn emit_hole(item: &Value, out: &mut Vec<Value>, warnings: &mut Vec<String>) -> Result<(), String> {
    let name = need_str(item, "name", "hole")?;
    let what = format!("hole {name}");
    let mut tapped = Map::new();
    if let Some(thread) = item.get("thread") {
        if thread.get("modeled").and_then(Value::as_bool) != Some(false) {
            return Err(format!("{what}: modeled or unknown tapped thread geometry"));
        }
        match cosmetic_thread(thread) {
            Some(params) => tapped = params,
            None => warnings.push(format!(
                "Info: {name}: its cosmetic thread {} isn't carried over; the hole has the diameter Fusion cut",
                str_of(thread, "designation").unwrap_or("")
            )),
        }
    }
    let positions = arr_of(item, "positions");
    if positions.is_empty() {
        return Err(format!("{what}: no positions"));
    }
    let hole_type = str_of(item, "hole_type").unwrap_or("simple");
    for (i, position) in positions.iter().enumerate() {
        let mut p = Map::new();
        p.insert("position".into(), position.clone());
        p.insert(
            "direction".into(),
            need_val(item, "direction", &what)?.clone(),
        );
        p.insert(
            "diameter".into(),
            json!(need_num(item, "diameter_mm", &what)?),
        );
        p.insert("type".into(), json!(hole_type));
        if let Some(angle) = num_of(item, "tip_angle_deg") {
            if !angle.is_finite() || angle <= 0.0 || angle > 180.0 {
                return Err(format!(
                    "{what}: hole tip angle {angle} degrees is outside the accepted range"
                ));
            }
            // Under a counterbore or countersink the drill point ends the narrow hole.
            p.insert("tip_angle".into(), json!(angle));
            if hole_type == "simple" && angle < 180.0 {
                p.insert("type".into(), json!("drilled"));
            }
        }
        match hole_type {
            "simple" => {}
            "counterbore" => {
                p.insert(
                    "cb_diameter".into(),
                    json!(need_num(item, "counterbore_diameter_mm", &what)?),
                );
                p.insert(
                    "cb_depth".into(),
                    json!(need_num(item, "counterbore_depth_mm", &what)?),
                );
            }
            "countersink" => {
                p.insert(
                    "cs_diameter".into(),
                    json!(need_num(item, "countersink_diameter_mm", &what)?),
                );
                p.insert(
                    "cs_angle".into(),
                    json!(need_num(item, "countersink_angle_deg", &what)?),
                );
            }
            other => return Err(format!("{what}: unknown hole type {other:?}")),
        }
        if let Some(extent) = item.get("extent") {
            if str_of(extent, "type") == Some("distance") {
                p.insert(
                    "depth".into(),
                    json!(need_num(extent, "distance_mm", &what)?),
                );
            }
        }
        let hole_name = if positions.len() == 1 {
            name.to_string()
        } else {
            format!("{name}_{}", i + 1)
        };
        p.insert("name".into(), json!(hole_name));
        p.extend(tapped.clone());
        out.push(cmd("solid.hole", Value::Object(p)));
    }
    Ok(())
}

/// Emit a SolidCraft command script from a model.
///
/// Suppressed timeline items are skipped with warnings. Unsupported or
/// incomplete active items are skipped with named warnings.
// Independently check the included definition volumes before emitting any commands.
fn assembly_volume(assembly: &Value, items: &[Value], depth: usize) -> Result<f64, String> {
    if depth > 60 {
        return Err("assembly nesting exceeds 60".into());
    }
    let mut total = 0.0;
    for item in items {
        if item["suppressed"].as_bool() == Some(true) {
            continue;
        }
        if let Some(doc) = item["document"].as_str() {
            let source = assembly["documents"]
                .get(doc)
                .ok_or("assembly volume: missing document")?;
            let bodies = source["bodies"]
                .as_array()
                .ok_or("assembly volume: missing bodies")?;
            for body in bodies.iter().filter(|b| str_of(b, "kind") != Some("mesh")) {
                let volume = need_num(body, "volume_mm3", "assembly volume")?;
                if !volume.is_finite() || volume < 0.0 {
                    return Err("assembly volume: invalid part volume".into());
                }
                total += volume;
            }
        } else {
            total += assembly_volume(assembly, arr_of(item, "children"), depth + 1)?;
        }
    }
    if !total.is_finite() {
        return Err("assembly volume: non-finite total".into());
    }
    Ok(total)
}

/// The determinant of a placement's rotation: negative when it shows the mirror image.
fn handedness(m: &[f64; 12]) -> f64 {
    m[0] * (m[5] * m[10] - m[6] * m[9]) - m[1] * (m[4] * m[10] - m[6] * m[8])
        + m[2] * (m[4] * m[9] - m[5] * m[8])
}

/// The key of the script's component for a placed part. A mirrored placement can't be moved
/// there, so it places a second component that holds the mirror image.
fn part_key(leaf: &Value) -> Option<String> {
    let doc = leaf["document"].as_str()?;
    Some(if leaf["mirrored"] == true {
        format!("{doc}\0mirrored")
    } else {
        doc.to_string()
    })
}

/// Whether every body the part's steps end with has a name, so that all of them can be
/// mirrored in SolidCraft and none is left as it was.
fn steps_can_be_mirrored(emitted: &Emitted) -> bool {
    let mut names = HashSet::new();
    emitted.sidecars.is_empty()
        && emitted.all_bodies_named
        && !emitted.named_bodies.is_empty()
        && emitted.named_bodies.iter().all(|name| names.insert(name))
        && emitted
            .warnings
            .iter()
            .all(|note| note.starts_with("Info:"))
        && !arr_of(&emitted.script, "commands").iter().any(|command| {
            command["command"]
                .as_str()
                .is_some_and(|id| id.starts_with("surface."))
        })
}

/// The script for a part that is placed mirrored, and the names of the bodies to mirror at its
/// end. The steps are kept when they name every body; else the stored shape is mirrored.
fn mirrorable(
    model: &Value,
    emitted: Emitted,
    kept: Option<Kept>,
) -> Result<(Emitted, Option<Kept>, Vec<String>), String> {
    let has_mesh = |emitted: &Emitted| emitted.sidecars.iter().any(|s| s.path.ends_with(".obj"));
    let pieces = |emitted: &Emitted| -> Vec<String> {
        emitted
            .sidecars
            .iter()
            .flat_map(|sidecar| sidecar.pieces.iter().cloned())
            .collect()
    };
    if has_mesh(&emitted) {
        return Err("it has a mesh body, which can't be mirrored".into());
    }
    // Stored geometry names every body it brings.
    let stored_only = arr_of(model, "timeline").iter().all(|item| {
        matches!(
            str_of(item, "kind"),
            Some("base_step" | "empty_base" | "base_wire")
        )
    });
    // Kept steps come before a stored shape of the same names, which a mirror can't tell apart.
    let (emitted, kept) = match kept {
        Some(Kept {
            reason,
            history: true,
            ..
        }) => {
            let mut plain = model.clone();
            if let Some(fields) = plain.as_object_mut() {
                fields.remove(KEEP_BEFORE);
            }
            let (emitted, kept) = stored_part(&plain, &reason)?;
            (emitted, Some(kept))
        }
        kept => (emitted, kept),
    };
    if kept.is_some() || stored_only {
        let bodies = pieces(&emitted);
        return Ok((emitted, kept, bodies));
    }
    if steps_can_be_mirrored(&emitted) {
        let bodies = emitted.named_bodies.clone();
        return Ok((emitted, kept, bodies));
    }
    let makes_bodies = !emitted.sidecars.is_empty()
        || arr_of(&emitted.script, "commands")
            .iter()
            .any(is_body_feature);
    if !makes_bodies && arr_of(model, "bodies").is_empty() {
        return Ok((emitted, kept, Vec::new()));
    }
    let (stored, kept) = stored_part(model, "its steps can't be mirrored safely")
        .map_err(|why| format!("its steps can't be mirrored safely, and {why}"))?;
    if has_mesh(&stored) {
        return Err("it has a mesh body, which can't be mirrored".into());
    }
    let bodies = pieces(&stored);
    Ok((stored, Some(kept), bodies))
}

/// The commands that turn `bodies` of the active component into their mirror image, under the
/// same names. The plane is the part's own YZ plane, which the placement allows for.
fn mirror_commands(bodies: &[String]) -> Vec<Value> {
    if bodies.is_empty() {
        return Vec::new();
    }
    let mut images: Vec<String> = Vec::new();
    for body in bodies {
        let mut image = format!("{body} mirrored");
        while bodies.contains(&image) || images.contains(&image) {
            image.push_str(" mirrored");
        }
        images.push(image);
    }
    let mut commands = vec![
        cmd(
            "solid.mirror",
            json!({"bodies":bodies,"plane":"YZ","combine":false,"body_names":images}),
        ),
        cmd("solid.remove", json!({"bodies":bodies})),
    ];
    commands.extend(
        images
            .iter()
            .zip(bodies)
            .map(|(image, body)| cmd("body.rename", json!({"body":image,"name":body}))),
    );
    commands
}

/// A name for a part in the assembly's tree: the part's own name, made unique.
/// SolidCraft finds components by name, and `root` is the design itself. It takes a plain number for
/// the id of a component, so the bodies of a part called `0` landed in the design instead.
fn component_name(
    document: &str,
    occurrence: &str,
    suffix: &str,
    used: &mut HashSet<String>,
) -> String {
    let file = document.trim();
    let stem = match file.rsplit_once('.') {
        Some((stem, end)) if end.eq_ignore_ascii_case("ipt") => stem.trim(),
        _ => file,
    };
    let base = if stem.is_empty() {
        occurrence.trim()
    } else {
        stem
    };
    let base = if base.is_empty() { "Part" } else { base };
    let base = format!("{base}{suffix}");
    let mut name = base.clone();
    let mut number = 1;
    let is_id = |name: &str| name.parse::<u64>().is_ok_and(|id| id.to_string() == name);
    while name.eq_ignore_ascii_case("root") || is_id(&name) || !used.insert(name.to_lowercase()) {
        number += 1;
        name = format!("{base} ({number})");
    }
    name
}

// SolidCraft owns geometry in the active component, but name lookup can still
// encounter another component's sketch. Qualify definitions and all name references.
// Parameters belong to the whole design and get the names in `shared`. Anything else that shares a
// parameter's name gets an identifier suffix; everything else names its component.
fn qualify_commands(
    commands: &[Value],
    id: u64,
    component: &str,
    shared: &BTreeMap<String, String>,
) -> Vec<Value> {
    let is_parameter = |command: &&Value| command["command"] == "parameters.add";
    let own = |name: &str| format!("{name}__component_{id}");
    let parameters: HashMap<String, String> = commands
        .iter()
        .filter(is_parameter)
        .filter_map(|command| command["params"]["name"].as_str())
        .map(|name| {
            let written = shared.get(name).cloned().unwrap_or_else(|| own(name));
            (name.to_string(), written)
        })
        .collect();
    let qualified = |name: &str| {
        if parameters.contains_key(name) {
            own(name)
        } else {
            format!("{name} ({component})")
        }
    };
    let mut names = HashMap::new();
    for command in commands.iter().filter(|command| !is_parameter(command)) {
        // The name of a skipped copy is empty, and stays empty.
        let listed = command["params"]["body_names"].as_array();
        for name in ["name", "body_name"]
            .iter()
            .filter_map(|key| command["params"][*key].as_str())
            .chain(listed.into_iter().flatten().filter_map(Value::as_str))
            .filter(|name| !name.is_empty())
        {
            names.insert(name.to_string(), qualified(name));
        }
    }
    // STEP imports name their solids in the payload, not in a body_name
    // parameter. Their move command supplies the certified imported names.
    for command in commands {
        if command.get("command").and_then(Value::as_str) == Some("component.move_bodies") {
            for body in command
                .get("params")
                .map_or(&[][..], |p| arr_of(p, "bodies"))
            {
                if let Some(name) = body.as_str() {
                    names.insert(name.into(), qualified(name));
                }
            }
        }
    }
    // In a text that isn't a size, a word that a parameter shares with a sketch, step, or body means
    // the latter.
    let mut words = parameters.clone();
    for (name, word) in &mut words {
        if let Some(qualified) = names.get(name) {
            word.clone_from(qualified);
        }
    }
    // Parameter expressions use identifiers, not substring replacement
    // (L must not rewrite Length or the mm unit).
    fn with_words(text: &str, words: &HashMap<String, String>) -> String {
        text.split_inclusive(|c: char| !(c.is_alphanumeric() || c == '_'))
            .fold(String::new(), |mut out, part| {
                let end = part.trim_end_matches(|c: char| !(c.is_alphanumeric() || c == '_'));
                out.push_str(words.get(end).map(String::as_str).unwrap_or(end));
                out.push_str(&part[end.len()..]);
                out
            })
    }
    struct Renamed<'a> {
        names: &'a HashMap<String, String>,
        words: &'a HashMap<String, String>,
        parameters: &'a HashMap<String, String>,
    }
    /// `size` says that the value is a size, whose text is a formula and never the name of a thing.
    fn rewrite(value: &mut Value, size: bool, to: &Renamed) {
        match value {
            Value::String(text) if size => *text = with_words(text, to.parameters),
            Value::String(text) => {
                *text = match to.names.get(text) {
                    Some(name) => name.clone(),
                    None => with_words(text, to.words),
                }
            }
            Value::Array(values) => {
                for value in values {
                    rewrite(value, size, to);
                }
            }
            Value::Object(values) => {
                for (key, value) in values {
                    // A thread's size and the words that pick a way are no names either: a design can
                    // have a parameter that is called M6, scale, or inside. A flange's position is such a
                    // word too, and a hole's is a point.
                    let word = key == "position" && value.is_string();
                    // A path is a file or curve ids, but each curve of a 3D path names its own sketch.
                    if key == "path" {
                        for curve in value.as_array_mut().into_iter().flatten() {
                            if let Some(sketch) = curve.get_mut("sketch") {
                                rewrite(sketch, false, to);
                            }
                        }
                    }
                    if !word
                        && ![
                            "command",
                            "operation",
                            "type",
                            "unit",
                            "quantity",
                            "path",
                            "designation",
                            "class",
                            "thread",
                            "thread_class",
                            "hand",
                            "extent",
                            "mode",
                            "orientation",
                            "rail_fit",
                            "alignment",
                            "alignment2",
                            "height_from",
                            "bend_relief_shape",
                            "corner_relief_shape",
                            "unfold_method",
                        ]
                        .contains(&key.as_str())
                    {
                        rewrite(value, formulas::SIZES.contains(&key.as_str()), to);
                    }
                }
            }
            _ => {}
        }
    }
    // A split that states no name for its second piece leaves the naming to SolidCraft, which goes by
    // the qualified body. Until that piece is renamed, `Body1 (1)` means it, even when a final name
    // is spelled the same. The exporter's own splits state the name, so nothing is replaced there.
    let mut pieces: HashMap<String, String> = HashMap::new();
    commands
        .iter()
        .cloned()
        .map(|mut command| {
            if command["command"] == "parameters.add" {
                for key in ["name", "expression"] {
                    let text = command["params"][key].as_str();
                    if let Some(text) = text.map(|text| with_words(text, &parameters)) {
                        command["params"][key] = json!(text);
                    }
                }
                return command;
            }
            let extended;
            let known = if pieces.is_empty() {
                &names
            } else {
                let mut all = names.clone();
                all.extend(pieces.clone());
                extended = all;
                &extended
            };
            let is = |kind: &str| command["command"] == kind;
            let split = is("solid.split_body") && stated_names(&command["params"]).is_empty();
            let rename = is("body.rename");
            let body = command["params"]["body"].as_str().map(str::to_string);
            let removed = if is("solid.remove") {
                arr_of(&command["params"], "bodies").to_vec()
            } else {
                Vec::new()
            };
            let new_name = command["params"].get("name").cloned();
            let to = |names| Renamed {
                names,
                words: &words,
                parameters: &parameters,
            };
            rewrite(&mut command, false, &to(known));
            if let Some(mut name) = new_name {
                rewrite(&mut name, false, &to(&names));
                command["params"]["name"] = name;
            }
            for gone in removed.iter().filter_map(Value::as_str) {
                pieces.remove(gone);
            }
            if let Some(body) = body {
                if split {
                    let whole = command["params"]["body"].as_str().unwrap_or(&body);
                    pieces.insert(unstated_piece(&body), unstated_piece(whole));
                } else if rename {
                    pieces.remove(&body);
                }
            }
            command
        })
        .collect()
}

// Native occurrence matrices are parent-relative, row-major affine 3x4 in mm.
// Compose before emitting: target moves then have only the root as their parent.
fn compose_placement(parent: &[f64; 12], child: &[f64; 12]) -> [f64; 12] {
    let mut out = [0.0; 12];
    for r in 0..3 {
        for c in 0..4 {
            out[r * 4 + c] = (0..3).map(|k| parent[r * 4 + k] * child[k * 4 + c]).sum();
            if c == 3 {
                out[r * 4 + c] += parent[r * 4 + 3];
            }
        }
    }
    out
}

fn flatten_placements_recover(
    items: &[Value],
    parent: &[f64; 12],
    path: &str,
    depth: usize,
    shown: bool,
    warnings: &mut Vec<String>,
) -> Result<Vec<Value>, String> {
    if depth > 60 {
        warnings.push(format!("{path}: assembly nesting exceeds 60; skipped"));
        return Ok(Vec::new());
    }
    let mut leaves = Vec::new();
    for item in items {
        if item["suppressed"].as_bool() == Some(true) {
            continue;
        }
        let result = (|| -> Result<(), String> {
            let name = need_str(item, "name", "occurrence")?;
            let name = if path.is_empty() {
                name.to_string()
            } else {
                format!("{path}/{name}")
            };
            let shown = shown
                && item["visible"].as_bool().ok_or_else(|| {
                    format!("{name}: Fusion does not say whether this placed part is visible")
                })?;
            let values = item["matrix_mm"].as_array().ok_or_else(|| {
                format!(
                    "{name}: the placed part has no position and rotation matrix in millimeters"
                )
            })?;
            if values.len() != 12 {
                return Err(format!("{name}: the placed part needs a position and rotation matrix with 3 rows of 4 finite numbers"));
            }
            let mut local = [0.0; 12];
            for (slot, value) in local.iter_mut().zip(values) {
                *slot = value.as_f64().filter(|v| v.is_finite()).ok_or_else(|| {
                    format!("{name}: the placement matrix has infinite or undefined values")
                })?;
            }
            let world = compose_placement(parent, &local);
            if item["document"].as_str().is_some() {
                let mut leaf = item.clone();
                leaf["name"] = json!(name);
                // A reflected placement is a mirror of the part's own X axis, which the
                // mirrored part holds, followed by a rigid placement. Two cancel out.
                let mut rigid = world;
                let mirrored = handedness(&world) < 0.0;
                if mirrored {
                    for row in 0..3 {
                        rigid[row * 4] = -rigid[row * 4] + 0.0;
                    }
                }
                leaf["mirrored"] = json!(mirrored);
                leaf["matrix_mm"] = json!(rigid);
                // Propagate ancestor visibility through every nesting level, including
                // visible children of a hidden assembly occurrence.
                leaf["visible"] = json!(shown);
                leaves.push(leaf);
            } else {
                leaves.extend(flatten_placements_recover(
                    arr_of(item, "children"),
                    &world,
                    &name,
                    depth + 1,
                    shown,
                    warnings,
                )?);
            }
            Ok(())
        })();
        if let Err(reason) = result {
            warnings.push(format!(
                "{}: {reason}; skipped",
                item["name"].as_str().unwrap_or("occurrence")
            ));
        }
    }
    Ok(leaves)
}

/// Whether the model records every solid body as hidden.
fn all_hidden(model: &Value) -> bool {
    let bodies = arr_of(model, "bodies");
    !bodies.is_empty()
        && bodies
            .iter()
            .all(|body| body["visible"].as_bool() == Some(false))
}

/// Whether a command is a feature that can make or change a body.
fn is_body_feature(command: &Value) -> bool {
    let kind = command["command"].as_str().unwrap_or("");
    ["solid.", "sheet.", "surface."]
        .iter()
        .any(|group| kind.starts_with(group))
        && kind != "sheet.manage_rules"
        // A cosmetic thread is only a label, which can still be taken out of the script.
        && !(kind == "solid.thread" && command["params"]["modeled"] == false)
}

/// The names of a part's features, which together hide all its bodies. A feature
/// written without a name gets one here, because SolidCraft would leave its body
/// visible. SolidCraft takes features that only change a body beside the one that
/// made it. Empty when a body comes from a file, which has no feature name.
fn name_body_features(commands: &mut [Value], suffix: &str) -> Vec<String> {
    let from_file = commands.iter().any(|command| {
        command["command"]
            .as_str()
            .is_some_and(|kind| kind.starts_with("file."))
    });
    if from_file {
        return Vec::new();
    }
    let mut taken: HashSet<String> = commands
        .iter()
        .filter_map(|command| command["params"]["name"].as_str().map(str::to_string))
        .collect();
    let mut features = Vec::new();
    for command in commands.iter_mut().filter(|c| is_body_feature(c)) {
        if let Some(name) = command["params"]["name"].as_str() {
            features.push(name.to_string());
            continue;
        }
        let kind = command["command"].as_str().unwrap_or("");
        let kind = kind.rsplit('.').next().unwrap_or(kind).replace('_', " ");
        let mut number = 1;
        let name = loop {
            let name = format!("{kind} {number}{suffix}");
            if taken.insert(name.clone()) {
                break name;
            }
            number += 1;
        };
        command["params"]["name"] = json!(name);
        features.push(name);
    }
    features
}

/// The parts, by [`part_key`], with a placement that shows in the design.
fn shown_documents(leaves: &[Value], documents: &Value) -> HashSet<String> {
    leaves
        .iter()
        .filter(|leaf| leaf["visible"].as_bool() != Some(false))
        .filter(|leaf| {
            leaf["document"]
                .as_str()
                .is_some_and(|doc| !documents.get(doc).is_some_and(all_hidden))
        })
        .filter_map(part_key)
        .collect()
}

/// The command for a motion link between two joints that were written, each named once.
///
/// SolidCraft sets the following joint from the other one when it opens the design. A link that says
/// something else than where that joint stands would move its part, so it is refused.
fn motion_link(
    link: &Value,
    standing: &HashMap<String, Vec<f64>>,
    shared_names: &HashSet<String>,
) -> Result<Value, String> {
    let number = |key: &str| {
        link[key]
            .as_f64()
            .filter(|value| value.is_finite())
            .ok_or_else(|| format!("missing {key}"))
    };
    let side = |name: &str, channel: &str| -> Result<(String, u64, f64), String> {
        let joint = need_str(link, name, "motion link")?;
        if shared_names.contains(joint) {
            return Err(format!("two joints have the name {joint}"));
        }
        let values = standing
            .get(joint)
            .ok_or_else(|| format!("the joint {joint} isn't exported"))?;
        let index = link[channel]
            .as_u64()
            .ok_or_else(|| format!("missing {channel}"))?;
        let value = usize::try_from(index)
            .ok()
            .and_then(|index| values.get(index))
            .ok_or_else(|| format!("the joint {joint} has no motion {index}"))?;
        Ok((joint.to_string(), index, *value))
    };
    let (a, ia, from) = side("a", "ia")?;
    let (b, ib, stands) = side("b", "ib")?;
    if a == b {
        return Err("it links a joint with itself".to_string());
    }
    let (ratio, offset) = (number("ratio")?, number("offset")?);
    if (ratio * from + offset - stands).abs() > 1e-4 {
        return Err(format!("it would move {b} from where it stands"));
    }
    Ok(cmd(
        "joint.motion_link",
        json!({"a": a, "ia": ia, "b": b, "ib": ib, "ratio": ratio, "offset": offset}),
    ))
}

/// `only` is the key of the one part to write. The others then only take their names and numbers, so
/// the part has the same commands as in the whole design.
///
/// `names` are the parameters' names, worked out from the whole design.
fn emit_assembly(
    assembly: &Value,
    names: &ParameterNames,
    forced: &BTreeMap<String, String>,
    only: Option<&str>,
) -> Result<Emitted, String> {
    let refusals = arr_of(assembly, "refusals");
    #[derive(Clone)]
    struct PartBodies {
        named: Vec<String>,
        hidden: Vec<String>,
        all_named: bool,
        /// The features that hide the whole part, when only they can.
        features: Vec<String>,
    }
    #[derive(Clone)]
    struct Builder<'a> {
        documents: &'a Value,
        names: &'a ParameterNames,
        /// Documents to write as their stored shape, each with the reason.
        forced: &'a BTreeMap<String, String>,
        stored: Vec<StoredPart>,
        /// Documents with a placement that isn't mirrored.
        upright: HashSet<String>,
        definitions: HashMap<String, String>,
        /// Per [`part_key`]: the definition's id and the part's body names, for
        /// naming bodies in each placement.
        parts: HashMap<String, PartBodies>,
        /// The parameters that are written, by their names in the script.
        parameters: HashSet<String>,
        copies: HashMap<String, u64>,
        commands: Vec<Value>,
        warnings: Vec<String>,
        sidecars: Vec<Sidecar>,
        infos: Vec<String>,
        next: u64,
        /// Parts, by [`part_key`], with a visible placement and a visible body.
        shown: HashSet<String>,
        /// Parts, by [`part_key`], with a visible placement.
        placed_in_view: HashSet<String>,
        /// Parts to hide by their features.
        hidden_parts: BTreeSet<String>,
        /// Commands that hide bodies. They run after every placement, because a
        /// copy takes over what is hidden in the part it copies.
        hides: Vec<Value>,
        /// Sketches are hidden by name, which the build already knows, so these stay out of the
        /// commands that `occurrence_visibility` replaces.
        sketch_hides: Vec<Value>,
        hidden_placements: Vec<usize>,
        body_hides: Vec<Value>,
        /// Component names taken so far, in lower case.
        used: HashSet<String>,
        occurrences: HashMap<String, String>,
    }
    impl Builder<'_> {
        /// Count a placement of a part that isn't written, and take the name of its component, as
        /// `walk` does.
        fn pass(&mut self, leaf: &Value) {
            self.next += 1;
            let Some(key) = part_key(leaf) else {
                return;
            };
            if self.definitions.contains_key(&key) {
                return;
            }
            let documents = self.documents;
            let document = leaf["document"]
                .as_str()
                .and_then(|doc| documents.get(doc))
                .and_then(|source| source["source"]["document"].as_str())
                .unwrap_or("");
            let suffix = if leaf["mirrored"] == true {
                " (mirrored)"
            } else {
                ""
            };
            let name = leaf["name"].as_str().unwrap_or("");
            let component = component_name(document, name, suffix, &mut self.used);
            self.definitions.insert(key, component);
        }

        /// Hide a placement's bodies: the part's hidden bodies, or all of them when
        /// the placement or every body of the part is hidden. SolidCraft finds a body
        /// by its name, or by the feature that made it. A feature name covers every
        /// placement of the part, so it only serves a part with no visible placement;
        /// stored geometry is hidden by the recorded occurrence path.
        fn hide(&mut self, key: &str, doc: &str, occurrence: &str, visible: bool) {
            let Some(part) = self.parts.get(key) else {
                return;
            };
            let visible = visible && !self.documents.get(doc).is_some_and(all_hidden);
            let whole = !visible && part.all_named;
            if !visible && !part.all_named {
                if !part.features.is_empty() {
                    // Once for the part, after its last placement.
                    self.hidden_parts.insert(key.into());
                    return;
                }
                // The placement is recorded in occurrence_visibility even when
                // stored geometry has no addressable bodies or features.
                return;
            }
            let names = if whole { &part.named } else { &part.hidden };
            if names.is_empty() {
                return;
            }
            let copy = occurrence
                .rsplit_once(':')
                .map_or("1", |(_, n)| n)
                .parse::<u64>()
                .unwrap_or(1);
            let items: Vec<String> = names
                .iter()
                .map(|body| {
                    if copy > 1 {
                        format!("{body} ({occurrence})")
                    } else {
                        body.clone()
                    }
                })
                .collect();
            self.hides.push(cmd(
                "browser.visibility",
                json!({"items": items, "visible": false}),
            ));
        }

        fn walk(&mut self, items: &[Value], parent: &str, depth: usize) -> Result<(), String> {
            if depth > 60 {
                return Err("assembly nesting exceeds 60".into());
            }
            for item in items {
                let name = need_str(item, "name", "occurrence")?;
                if item["suppressed"].as_bool() == Some(true) {
                    continue;
                }
                let matrix = item["matrix_mm"]
                    .as_array()
                    .ok_or_else(|| format!("{name}: the placed part has no position and rotation matrix in millimeters"))?;
                if matrix.len() != 12
                    || matrix
                        .iter()
                        .any(|x| x.as_f64().map_or(true, |n| !n.is_finite()))
                {
                    return Err(format!("{name}: the placed part needs a position and rotation matrix with 3 rows of 4 finite numbers"));
                }
                let grounded = item["grounded"]
                    .as_bool()
                    .ok_or("Fusion does not say whether this placed part is grounded")?;
                let visible = item["visible"]
                    .as_bool()
                    .ok_or("Fusion does not say whether this placed part is visible")?;
                self.next += 1;
                let id = self.next;
                let documents = self.documents;
                let document = item["document"]
                    .as_str()
                    .and_then(|doc| documents.get(doc))
                    .and_then(|source| source["source"]["document"].as_str())
                    .unwrap_or("");
                let key = part_key(item);
                let mirrored = item["mirrored"] == true;
                let known = key
                    .as_ref()
                    .is_some_and(|key| self.definitions.contains_key(key));
                let component = if known {
                    String::new()
                } else {
                    let suffix = if mirrored { " (mirrored)" } else { "" };
                    component_name(document, name, suffix, &mut self.used)
                };
                let mut occurrence = format!("{component}:1");
                if let (Some(doc), Some(key)) = (item["document"].as_str(), key.as_deref()) {
                    let below: Vec<&str> = arr_of(item, "children")
                        .iter()
                        .map(|child| str_of(child, "name").unwrap_or("?"))
                        .collect();
                    if !below.is_empty() {
                        self.warnings.push(format!(
                            "{name}: it is a part, so what is placed under it is left out: {}",
                            below.join(", ")
                        ));
                    }
                    if let Some(first) = self.definitions.get(key) {
                        let count = self.copies.entry(key.into()).or_insert(1);
                        *count += 1;
                        occurrence = format!("{first}:{count}");
                        self.commands.push(cmd(
                            "occurrence.copy",
                            json!({"component":first,"parent":parent}),
                        ));
                    } else {
                        let empty = json!({"schema": MODEL_SCHEMA, "timeline": [], "bodies": []});
                        let source = match self.documents.get(doc) {
                            Some(source) => source,
                            None => {
                                self.warnings.push(format!(
                                    "{name}: missing document; occurrence left empty"
                                ));
                                &empty
                            }
                        };
                        let linked = source["source"]["linked"].as_bool() == Some(true);
                        let result = emit_part(source, self.forced.get(doc).map(String::as_str));
                        let refused = result.as_ref().map_or(true, |(part, kept)| {
                            kept.is_none()
                                && (!part.sidecars.is_empty()
                                    || part.warnings.iter().any(|note| !note.starts_with("Info:")))
                        });
                        let (emitted, kept) = if linked && refused {
                            let reason = match &result {
                                Ok((part, _)) => part
                                    .warnings
                                    .iter()
                                    .find(|note| !note.starts_with("Info:"))
                                    .cloned()
                                    .unwrap_or_else(|| "it needs stored files".into()),
                                Err(reason) => reason.clone(),
                            };
                            match stored_part(source, &reason) {
                                Ok((emitted, kept)) => (emitted, Some(kept)),
                                Err(_) => {
                                    self.warnings.push(format!("{document} is linked from another design and one of its features could not be read; it is left empty"));
                                    let empty = json!({"schema": MODEL_SCHEMA, "timeline": [], "bodies": []});
                                    (emit(&empty)?, None)
                                }
                            }
                        } else {
                            match result {
                                Ok(part) => part,
                                Err(reason) => {
                                    self.warnings
                                        .push(format!("{name}: {reason}; document left empty"));
                                    let empty = json!({"schema": MODEL_SCHEMA, "timeline": [], "bodies": []});
                                    (emit(&empty)?, None)
                                }
                            }
                        };
                        let (emitted, kept, mirror) = if mirrored {
                            mirrorable(source, emitted, kept)
                                .map_err(|why| format!("mirrored placement: {why}"))?
                        } else {
                            (emitted, kept, Vec::new())
                        };
                        // A stored mirror image says nothing about the steps of the part itself.
                        if let Some(kept) = kept
                            .as_ref()
                            .filter(|_| !mirrored || !self.upright.contains(doc))
                        {
                            if !self.stored.iter().any(|part| part.key == doc) {
                                self.stored.push(StoredPart {
                                    key: doc.into(),
                                    reason: kept.reason.clone(),
                                });
                            }
                        }
                        let no_names = BTreeMap::new();
                        let names = self.names.get(doc).unwrap_or(&no_names);
                        for note in &emitted.warnings {
                            if note.starts_with("Info:") {
                                self.infos.push(note.clone());
                            } else if let Some(note) = parameters::shared_note(note, names) {
                                // It is about the design, and every part of it says so.
                                if !self.warnings.contains(&note) {
                                    self.warnings.push(note);
                                }
                            } else if kept.as_ref().is_some_and(|kept| &kept.note == note) {
                                // It names the part already.
                                self.warnings.push(note.clone());
                            } else {
                                self.warnings.push(format!("{name}: {note}"));
                            }
                        }
                        self.infos
                            .extend(emitted.infos.iter().map(|note| format!("{name}: {note}")));
                        let start = self.commands.len();
                        self.commands.push(cmd(
                            "component.create",
                            json!({"name":component,"parent":parent,"grounded":false}),
                        ));
                        let source_commands = arr_of(&emitted.script, "commands");
                        let mut commands = qualify_commands(source_commands, id, &component, names);
                        // Bodies are hidden by the names the commands gave them.
                        let qualified = |body: &String| {
                            let shares_parameter = source_commands.iter().any(|command| {
                                command["command"] == "parameters.add"
                                    && command["params"]["name"].as_str() == Some(body)
                            });
                            if shares_parameter {
                                format!("{body}__component_{id}")
                            } else {
                                format!("{body} ({component})")
                            }
                        };
                        let bodies: Vec<String> = mirror.iter().map(qualified).collect();
                        let face_colors = mirrored_face_colors(&mut commands, &bodies);
                        commands.extend(mirror_commands(&bodies));
                        commands.extend(face_colors);
                        let features = if self.shown.contains(key) || emitted.all_bodies_named {
                            Vec::new()
                        } else {
                            name_body_features(&mut commands, &format!(" ({component})"))
                        };
                        // Imported solids take their names from STEP, rather than a
                        // command parameter. Match the qualified references without
                        // changing any of the stored geometry.
                        let first_file = self.sidecars.len();
                        for sidecar in &emitted.sidecars {
                            let path = format!("document-{id}/{}", sidecar.path);
                            let body_name = qualified(&sidecar.body_name);
                            let pieces: Vec<String> =
                                sidecar.pieces.iter().map(qualified).collect();
                            let text = if sidecar.path.ends_with(".obj") {
                                let (_, geometry) = sidecar
                                    .text
                                    .split_once('\n')
                                    .ok_or("the mesh body has no name in its geometry file")?;
                                format!("o {body_name}\n{geometry}")
                            } else {
                                relabel(&sidecar.text, &sidecar.pieces, &pieces)
                                    .ok_or("the stored geometry file has no confirmed solid body")?
                            };
                            self.sidecars.push(Sidecar {
                                path: path.clone(),
                                text,
                                body_name,
                                pieces,
                            });
                            for (source, command) in source_commands.iter().zip(commands.iter_mut())
                            {
                                if source
                                    .get("command")
                                    .and_then(Value::as_str)
                                    .is_some_and(|id| {
                                        matches!(id, "file.insert_step" | "file.insert_mesh")
                                    })
                                    && source
                                        .get("params")
                                        .and_then(|p| p.get("path"))
                                        .and_then(Value::as_str)
                                        == Some(sidecar.path.as_str())
                                {
                                    if let Some(params) =
                                        command.get_mut("params").and_then(Value::as_object_mut)
                                    {
                                        params.insert("path".into(), json!(path));
                                    }
                                }
                            }
                        }
                        for command in &mut commands {
                            if matches!(
                                command.get("command").and_then(Value::as_str),
                                Some("component.move_bodies" | "component.activate")
                            ) {
                                if let Some(params) =
                                    command.get_mut("params").and_then(Value::as_object_mut)
                                {
                                    if params.get("component").and_then(Value::as_str)
                                        == Some("root")
                                    {
                                        params.insert("component".into(), json!(component));
                                    }
                                }
                            }
                        }
                        // Before anything counts the commands.
                        move_whole_files(&mut commands, &self.sidecars[first_file..]);
                        // A sketch belongs to the component, which its copies share, so
                        // one command hides it in every placement. A part that shows in no
                        // placement shows none of its sketches either.
                        let sketches: Vec<String> = if self.placed_in_view.contains(key) {
                            emitted.hidden_sketches.iter().map(qualified).collect()
                        } else {
                            source_commands
                                .iter()
                                .filter(|command| {
                                    matches!(
                                        command["command"].as_str(),
                                        Some("sketch.create" | "sketch.create3d")
                                    )
                                })
                                .filter_map(|command| command["params"]["name"].as_str())
                                .map(|name| qualified(&name.to_owned()))
                                .collect()
                        };
                        if !sketches.is_empty() {
                            self.sketch_hides.push(cmd(
                                "browser.visibility",
                                json!({"items": sketches, "visible": false}),
                            ));
                        }
                        // One name is one parameter, whichever part brings it. The first part that
                        // does has it before its component, so that the commands of a part are the
                        // same whether or not another one came first.
                        let mut parameters = Vec::new();
                        for command in commands {
                            // Hiding bodies is written per placement below.
                            if command["command"] == "browser.visibility" {
                                continue;
                            }
                            if command["command"] == "parameters.add" {
                                let name = command["params"]["name"]
                                    .as_str()
                                    .ok_or("parameter missing name")?;
                                if self.parameters.insert(name.into()) {
                                    parameters.push(command);
                                }
                                continue;
                            }
                            self.commands.push(command);
                        }
                        self.commands.splice(start..start, parameters);
                        if mirrored {
                            self.infos.push(format!(
                                "{name}: mirrored placement; placed as the mirrored part {component}"
                            ));
                        }
                        self.definitions.insert(key.into(), component.clone());
                        self.parts.insert(
                            key.into(),
                            PartBodies {
                                named: emitted.named_bodies.iter().map(qualified).collect(),
                                hidden: emitted.hidden_bodies.iter().map(qualified).collect(),
                                all_named: emitted.all_bodies_named,
                                features,
                            },
                        );
                    }
                } else {
                    self.commands.push(cmd(
                        "component.create",
                        json!({"name":component,"parent":parent,"grounded":false}),
                    ));
                    self.walk(arr_of(item, "children"), &component, depth + 1)?;
                }

                if depth == 0
                    && self
                        .occurrences
                        .insert(name.into(), occurrence.clone())
                        .is_some()
                {
                    return Err(format!("{name}: more than one placed part has this name"));
                }
                self.commands.push(cmd(
                    "occurrence.move",
                    json!({"occurrence":occurrence,"to_matrix":matrix,"move_grounded":true}),
                ));
                self.commands.push(cmd(
                    "occurrence.ground",
                    json!({"occurrence":occurrence,"grounded":grounded}),
                ));
                let hidden_stored_part =
                    item.get("document")
                        .and_then(Value::as_str)
                        .is_some_and(|doc| {
                            self.documents.get(doc).is_some_and(all_hidden)
                                && self
                                    .parts
                                    .get(key.as_deref().unwrap_or(doc))
                                    .is_some_and(|part| !part.all_named && part.features.is_empty())
                        });
                // The placement command returns the actual occurrence id.
                let placement = self.commands.iter().rposition(|command| {
                    command["command"] == "component.create"
                        || command["command"] == "occurrence.copy"
                });
                if !visible || hidden_stored_part {
                    self.hidden_placements.extend(placement);
                }
                if let (Some(doc), Some(key)) = (item["document"].as_str(), key.as_deref()) {
                    let start = self.hides.len();
                    self.hide(key, doc, &occurrence, visible);
                    if visible && self.hides.len() > start {
                        let part = &self.parts[key];
                        let bodies = if self.documents.get(doc).is_some_and(all_hidden) {
                            &part.named
                        } else {
                            &part.hidden
                        };
                        let mut hide = cmd(
                            "browser.visibility",
                            json!({"items": bodies, "visible": false}),
                        );
                        if known {
                            // Which name a copy's body has is known once every part is.
                            hide["placement"] = json!(placement);
                            hide["occurrence"] = json!(occurrence);
                        }
                        self.body_hides.push(hide);
                    }
                }
            }
            Ok(())
        }
    }
    let identity = [1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0.];
    let mut placement_warnings = Vec::new();
    let mut leaves = flatten_placements_recover(
        arr_of(assembly, "occurrences"),
        &identity,
        "",
        0,
        true,
        &mut placement_warnings,
    )?;
    let mut used_names = HashSet::new();
    let mut rename_notes = Vec::new();
    for leaf in &mut leaves {
        let base = leaf["name"].as_str().unwrap_or("occurrence").to_string();
        let mut name = base.clone();
        let mut suffix = 1;
        while !used_names.insert(name.clone()) {
            suffix += 1;
            name = format!("{base} ({suffix})");
        }
        if name != base {
            rename_notes.push(format!("{base}: renamed duplicate occurrence to {name}"));
        }
        leaf["name"] = json!(name);
    }
    let mut builder = Builder {
        documents: &assembly["documents"],
        names,
        forced,
        stored: Vec::new(),
        upright: leaves
            .iter()
            .filter(|leaf| leaf["mirrored"] != true)
            .filter_map(|leaf| leaf["document"].as_str().map(str::to_string))
            .collect(),
        definitions: HashMap::new(),
        parts: HashMap::new(),
        parameters: HashSet::new(),
        copies: HashMap::new(),
        commands: Vec::new(),
        warnings: refusals
            .iter()
            .filter_map(Value::as_str)
            .map(|note| format!("Info: {note}; skipped"))
            .collect(),
        sidecars: Vec::new(),
        infos: Vec::new(),
        next: 0,
        shown: shown_documents(&leaves, &assembly["documents"]),
        placed_in_view: leaves
            .iter()
            .filter(|leaf| leaf["visible"].as_bool() != Some(false))
            .filter_map(part_key)
            .collect(),
        hidden_parts: BTreeSet::new(),
        hides: Vec::new(),
        sketch_hides: Vec::new(),
        hidden_placements: Vec::new(),
        body_hides: Vec::new(),
        used: HashSet::new(),
        occurrences: HashMap::new(),
    };
    builder.warnings.extend(placement_warnings);
    builder.infos.extend(rename_notes);
    for leaf in &leaves {
        if only.is_some_and(|only| leaf["document"].as_str() != Some(only)) {
            builder.pass(leaf);
            continue;
        }
        // The commands and the stored files only grow. Copying all of them for every placement
        // took most of the time of a large assembly, so they are cut back instead.
        let commands = std::mem::take(&mut builder.commands);
        let sidecars = std::mem::take(&mut builder.sidecars);
        let (command_count, sidecar_count) = (commands.len(), sidecars.len());
        let checkpoint = builder.clone();
        builder.commands = commands;
        builder.sidecars = sidecars;
        if let Err(reason) = builder.walk(std::slice::from_ref(leaf), "root", 0) {
            let mut commands = std::mem::take(&mut builder.commands);
            let mut sidecars = std::mem::take(&mut builder.sidecars);
            commands.truncate(command_count);
            sidecars.truncate(sidecar_count);
            builder = checkpoint;
            builder.commands = commands;
            builder.sidecars = sidecars;
            builder
                .warnings
                .push(format!("{}: {reason}; skipped", leaf["name"]));
        }
    }
    if only.is_some() {
        // What is hidden changes no shape, and these commands name their items by the whole design.
        builder.sketch_hides.clear();
        builder.hides.clear();
        builder.hidden_parts.clear();
        builder.hidden_placements.clear();
        builder.body_hides.clear();
    }
    builder.commands.append(&mut builder.sketch_hides);
    let fallback_start = builder.commands.len();
    builder.commands.append(&mut builder.hides);
    for key in &builder.hidden_parts {
        if let Some(part) = builder.parts.get(key) {
            let hide = cmd(
                "browser.visibility",
                json!({"features": part.features, "visible": false}),
            );
            if leaves.iter().any(|leaf| {
                part_key(leaf).as_ref() == Some(key) && leaf["visible"].as_bool() == Some(true)
            }) {
                builder.body_hides.push(hide.clone());
            }
            builder.commands.push(hide);
        }
    }
    let fallback_end = builder.commands.len();
    builder
        .commands
        .push(cmd("component.activate", json!({"component":"root"})));
    // The values each joint stands at, for the motion links: name, then one value for each motion.
    let mut standing: HashMap<String, Vec<f64>> = HashMap::new();
    let mut shared_names: HashSet<String> = HashSet::new();
    let joints = match only {
        Some(_) => &[][..],
        None => arr_of(assembly, "joints"),
    };
    for joint in joints {
        let result = (|| -> Result<(), String> {
            let name = need_str(joint, "name", "joint")?;
            let kind = need_str(joint, "type", name)?;
            if ![
                "rigid",
                "revolute",
                "slider",
                "cylindrical",
                "pin_slot",
                "planar",
                "ball",
            ]
            .contains(&kind)
            {
                return Err(format!("{name}: unsupported joint type {kind}"));
            }
            let mut origins = Vec::new();
            for side in ["a", "b"] {
                let mut origin = joint[side].clone();
                let source = need_str(&origin, "occurrence", name)?;
                let target = builder
                    .occurrences
                    .get(source)
                    .ok_or_else(|| format!("{name}: missing or suppressed occurrence {source}"))?;
                for key in ["point", "x", "z"] {
                    let v = origin[key]
                        .as_array()
                        .ok_or_else(|| format!("{name}: missing origin {key}"))?;
                    if v.len() != 3
                        || v.iter()
                            .any(|v| v.as_f64().map_or(true, |n| !n.is_finite()))
                    {
                        return Err(format!("{name}: invalid origin {key}"));
                    }
                }
                let x: Vec<f64> = origin["x"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|v| v.as_f64().unwrap())
                    .collect();
                let z: Vec<f64> = origin["z"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|v| v.as_f64().unwrap())
                    .collect();
                if (x.iter().map(|v| v * v).sum::<f64>() - 1.0).abs() > 1e-7
                    || (z.iter().map(|v| v * v).sum::<f64>() - 1.0).abs() > 1e-7
                    || x.iter().zip(&z).map(|(a, b)| a * b).sum::<f64>().abs() > 1e-7
                {
                    return Err(format!("{name}: origin axes must be orthonormal"));
                }
                origin["occurrence"] = json!(target);
                origins.push(origin);
            }
            // Fusion allows it, SolidCraft refuses the whole design for it.
            if origins[0]["occurrence"] == origins[1]["occurrence"] {
                return Err(format!(
                    "both of its sides are on {}, which can't move against itself",
                    origins[0]["occurrence"]
                ));
            }
            let as_built = joint["as_built"]
                .as_bool()
                .ok_or_else(|| format!("{name}: the joint does not say whether it was made with its parts already in place"))?;
            if let Some(limits) = joint.get("limits") {
                let expected = match kind {
                    "rigid" => 0,
                    "revolute" | "slider" => 1,
                    "cylindrical" | "pin_slot" => 2,
                    _ => 3,
                };
                let limits = limits
                    .as_array()
                    .ok_or_else(|| format!("{name}: invalid limits"))?;
                if limits.len() != expected {
                    return Err(format!(
                        "{name}: the joint has the wrong number of movement limits for its type"
                    ));
                }
                for bounds in limits {
                    if bounds.is_null() {
                        continue;
                    }
                    let bounds = bounds
                        .as_array()
                        .ok_or_else(|| format!("{name}: invalid limit bounds"))?;
                    if bounds.len() != 2
                        || bounds
                            .iter()
                            .any(|v| v.as_f64().map_or(true, |v| !v.is_finite()))
                        || bounds[0].as_f64().unwrap() > bounds[1].as_f64().unwrap()
                    {
                        return Err(format!("{name}: invalid limit bounds"));
                    }
                }
            }
            let mut params = json!({"name":name,"type":kind,"a":origins[0],"b":origins[1]});
            if as_built {
                params["a"] = origins[0]["occurrence"].clone();
                params["b"] = origins[1]["occurrence"].clone();
                params["at"] = origins[0].clone();
            }
            for key in [
                "limits", "values", "offset", "offset_x", "offset_y", "angle", "flip",
            ] {
                if let Some(value) = joint.get(key) {
                    if as_built && key != "limits" {
                        return Err(format!("{name}: as-built joint cannot carry {key}"));
                    }
                    params[key] = value.clone();
                }
            }
            builder.commands.push(cmd(
                if as_built {
                    "joint.as_built"
                } else {
                    "joint.create"
                },
                params,
            ));
            let motions: usize = match kind {
                "rigid" => 0,
                "revolute" | "slider" => 1,
                "cylindrical" | "pin_slot" => 2,
                _ => 3,
            };
            let values = (0..motions)
                .map(|i| joint["values"][i].as_f64().unwrap_or(0.0))
                .collect();
            if standing.insert(name.to_string(), values).is_some() {
                shared_names.insert(name.to_string());
            }
            Ok(())
        })();
        if let Err(reason) = result {
            builder
                .warnings
                .push(format!("Info: joint {}: {reason}; skipped", joint["name"]));
        }
    }
    for link in arr_of(assembly, "motion_links") {
        match motion_link(link, &standing, &shared_names) {
            Ok(command) => builder.commands.push(command),
            Err(reason) => builder.warnings.push(format!(
                "motion link of {} and {}: {reason}; the joints move independently",
                link["a"], link["b"]
            )),
        }
    }
    // SolidCraft names a copy's body after the body and the placement. When a part's name holds a
    // slash, or another body has that name, it uses the placement's id, which the copy returns.
    let bodies: HashSet<&String> = builder
        .parts
        .values()
        .flat_map(|part| &part.named)
        .collect();
    let marked = |name: &str| name.contains("@occ[");
    let by_id = builder
        .definitions
        .values()
        .any(|part| part.contains('/') || marked(part.as_str()))
        || bodies.iter().any(|body| marked(body.as_str()));
    for hide in &mut builder.body_hides {
        let Some(fields) = hide.as_object_mut() else {
            continue;
        };
        let Some(occurrence) = fields.remove("occurrence") else {
            continue;
        };
        let names: Vec<String> = arr_of(&fields["params"], "items")
            .iter()
            .filter_map(Value::as_str)
            .map(|body| format!("{body} ({})", occurrence.as_str().unwrap_or("")))
            .collect();
        if !by_id && !names.iter().any(|name| bodies.contains(name)) {
            fields["params"]["items"] = json!(names);
            fields.remove("placement");
        }
    }
    let mut script = json!({"commands":builder.commands});
    let copied = |hide: &Value| hide.get("placement").is_some();
    if !builder.hidden_placements.is_empty() || builder.body_hides.iter().any(copied) {
        script["occurrence_visibility"] = json!({
            "placements": builder.hidden_placements,
            "body_hides": builder.body_hides,
            "fallback_start": fallback_start,
            "fallback_end": fallback_end,
        });
    }
    let mut single_body_parts: Vec<String> = builder
        .definitions
        .iter()
        .filter(|(doc, _)| arr_of(&assembly["documents"][doc.as_str()], "bodies").len() == 1)
        .map(|(_, component)| component.clone())
        .collect();
    single_body_parts.sort();
    let part_of_component = builder
        .definitions
        .iter()
        .map(|(key, component)| {
            let part = key.split_once('\0').map_or(key.as_str(), |(part, _)| part);
            (component.clone(), part.to_string())
        })
        .collect();
    Ok(Emitted {
        script,
        warnings: builder.warnings,
        infos: builder.infos,
        sidecars: builder.sidecars,
        named_bodies: Vec::new(),
        hidden_bodies: Vec::new(),
        hidden_sketches: Vec::new(),
        all_bodies_named: false,
        stored: builder.stored,
        single_body_parts,
        part_of_component,
    })
}

/// Timeline items with a sketch whose name is already taken, with a free one in its place. That
/// includes the sketches inside a stored wire. SolidCraft refuses the whole script at a second
/// feature of the same name, and features address a sketch by its id. Only the items that change
/// are copied: the others can hold hundreds of megabytes of stored geometry.
/// A hidden sketch also gives up the name of a body: SolidCraft takes that name for the body.
fn renamed_sketches(timeline: &[Value], bodies: &[Value]) -> HashMap<usize, Value> {
    /// The sketch names in an item, each with its JSON pointer.
    fn sketch_names(item: &Value) -> Vec<(String, &str)> {
        match str_of(item, "kind") {
            Some("sketch" | "sketch_3d") => str_of(item, "name")
                .map(|name| ("/name".to_owned(), name))
                .into_iter()
                .collect(),
            Some("base_wire") => arr_of(item, "sketches")
                .iter()
                .enumerate()
                .filter_map(|(at, sketch)| {
                    Some((format!("/sketches/{at}/name"), str_of(sketch, "name")?))
                })
                .collect(),
            _ => Vec::new(),
        }
    }
    // Names given so far. The other features keep theirs, so those come first.
    let mut given: HashSet<&str> = timeline
        .iter()
        .filter(|item| {
            !matches!(
                str_of(item, "kind"),
                Some("sketch" | "sketch_3d" | "base_wire")
            )
        })
        .filter_map(|item| str_of(item, "name"))
        .collect();
    // A new name must not be one that a later sketch has of its own either.
    let mut reserved: HashSet<String> = given.iter().map(|&name| name.to_owned()).collect();
    for item in timeline {
        reserved.extend(
            sketch_names(item)
                .into_iter()
                .map(|(_, name)| name.to_owned()),
        );
    }
    let bodies: HashSet<&str> = bodies
        .iter()
        .filter_map(|body| str_of(body, "name"))
        .collect();
    reserved.extend(bodies.iter().map(|&name| name.to_owned()));
    let mut renamed: HashMap<usize, Value> = HashMap::new();
    for (index, item) in timeline.iter().enumerate() {
        let hidden = item["visible"].as_bool() == Some(false);
        for (pointer, base) in sketch_names(item) {
            if given.insert(base) && !(hidden && bodies.contains(base)) {
                continue;
            }
            let mut number = 2;
            let mut name = format!("{base} {number}");
            while !reserved.insert(name.clone()) {
                number += 1;
                name = format!("{base} {number}");
            }
            let copy = renamed.entry(index).or_insert_with(|| item.clone());
            if let Some(slot) = copy.pointer_mut(&pointer) {
                *slot = json!(name);
            }
        }
    }
    renamed
}

/// The names of the sketches that the design hides, of those that `commands` create. A step
/// that was left out took its sketch with it.
fn hidden_sketches(
    timeline: &[Value],
    renamed: &HashMap<usize, Value>,
    commands: &[Value],
) -> Vec<String> {
    let created: HashSet<&str> = commands
        .iter()
        .filter(|command| {
            matches!(
                command["command"].as_str(),
                Some("sketch.create" | "sketch.create3d")
            )
        })
        .filter_map(|command| command["params"]["name"].as_str())
        .collect();
    timeline
        .iter()
        .enumerate()
        .map(|(index, item)| renamed.get(&index).unwrap_or(item))
        .filter(|item| matches!(str_of(item, "kind"), Some("sketch" | "sketch_3d")))
        .filter(|item| item["visible"].as_bool() == Some(false))
        .filter_map(|item| str_of(item, "name"))
        .filter(|name| created.contains(name))
        .map(str::to_owned)
        .collect()
}

/// The parts of a model with their documents: every placed document of an assembly by its
/// key, else the model itself as [`SINGLE_PART`].
pub fn parts(model: &Value) -> Vec<(&str, &Value)> {
    fn placed<'a>(items: &'a [Value], depth: usize, keys: &mut BTreeSet<&'a str>) {
        if depth > 60 {
            return;
        }
        for item in items {
            if item["suppressed"].as_bool() == Some(true) {
                continue;
            }
            if let Some(key) = item["document"].as_str() {
                keys.insert(key);
            }
            placed(arr_of(item, "children"), depth + 1, keys);
        }
    }
    let Some(assembly) = model.get("assembly") else {
        return vec![(SINGLE_PART, model)];
    };
    let mut keys = BTreeSet::new();
    placed(arr_of(assembly, "occurrences"), 0, &mut keys);
    keys.into_iter()
        .filter_map(|key| {
            assembly["documents"]
                .get(key)
                .map(|document| (key, document))
        })
        .collect()
}

/// The name of a part, as its document states it.
pub fn part_name(document: &Value) -> &str {
    document["source"]["document"]
        .as_str()
        .filter(|name| !name.is_empty())
        .unwrap_or(SINGLE_PART)
}

/// The key of the part `selector` names: a document key, or a part name that only one
/// part has.
pub fn resolve_part(model: &Value, selector: &str) -> Result<String, String> {
    let parts = parts(model);
    if parts.iter().any(|(key, _)| *key == selector) {
        return Ok(selector.to_string());
    }
    let named: Vec<&str> = parts
        .iter()
        .filter(|(_, document)| part_name(document) == selector)
        .map(|(key, _)| *key)
        .collect();
    match named.as_slice() {
        [key] => Ok((*key).to_string()),
        [] => Err(format!("no part has the key or name {selector:?}")),
        keys => Err(format!(
            "several parts are named {selector:?}; give one of their keys: {}",
            keys.join(", ")
        )),
    }
}

/// Why a part was written as its stored shape, and the warning that says so.
struct Kept {
    reason: String,
    note: String,
    /// Whether sketches or steps of the part are kept before the stored shape.
    history: bool,
}

/// A document's key for keeping its sketches, and its steps before the one of this name, ahead of
/// its stored shape. An empty name keeps the sketches only. Set it where the whole design is
/// compared with its source afterwards: a kept step isn't checked on its own.
pub const KEEP_BEFORE: &str = "keep_before";

/// The sketches of `timeline`, and its steps before the one that the command name `step` stands
/// for. Empty where there is nothing to keep. The names are those of the kept steps.
fn history_before(timeline: &[Value], step: &str) -> (Vec<Value>, Vec<String>) {
    let sketch = |item: &Value| {
        matches!(
            str_of(item, "kind"),
            Some("sketch" | "sketch_3d" | "base_wire")
        )
    };
    // A part's commands carry its component's name, as in `Fillet1 (Block)`.
    let stop = timeline
        .iter()
        .enumerate()
        .filter(|(_, item)| !sketch(item))
        .filter_map(|(at, item)| Some((at, str_of(item, "name")?)))
        .filter(|(_, name)| {
            step.strip_prefix(name)
                .is_some_and(|rest| rest.is_empty() || rest.starts_with(" ("))
        })
        .max_by_key(|(_, name)| name.len())
        .map_or(0, |(at, _)| at);
    let mut kept = Vec::new();
    let mut steps = Vec::new();
    let mut open = true;
    for (at, item) in timeline.iter().enumerate() {
        if item.get("suppressed").and_then(Value::as_bool) == Some(true) {
            continue;
        }
        if sketch(item) {
            kept.push(item.clone());
            continue;
        }
        let kind = str_of(item, "kind").unwrap_or("");
        // Extra surfaces aren't compared, and a thicken can leave some. Nothing after an
        // unreadable step can be built.
        open &= at < stop
            && !matches!(kind, "unsupported" | "thicken")
            && !kind.starts_with("surface_");
        if !open || matches!(kind, "base_mesh" | "empty_base") {
            continue;
        }
        if kind != "base_step" {
            steps.push(str_of(item, "name").unwrap_or("?").to_string());
        }
        kept.push(item.clone());
    }
    if steps.is_empty() {
        // A start shape that no step works on is of no use.
        kept.retain(sketch);
    }
    (kept, steps)
}

/// A part's `stored` shape in place of its steps, after what can be kept of them (see
/// [`KEEP_BEFORE`]). Meshes are not in the stored shape, so they stay.
fn stored_part(model: &Value, reason: &str) -> Result<(Emitted, Kept), String> {
    let mut item = model.get("stored").ok_or("no stored shape")?.clone();
    if str_of(&item, "kind") != Some("base_step") {
        return Err("the stored shape is not saved as STEP geometry".into());
    }
    let shapes: Vec<Value> = arr_of(&item, "step_bodies")
        .iter()
        .filter(|body| {
            str_of(body, "step_text").map_or(true, |text| !shape_labels(text).is_empty())
        })
        .cloned()
        .collect();
    item["step_bodies"] = Value::Array(shapes);
    let timeline = arr_of(model, "timeline");
    let build = |mut history: Vec<Value>| -> Result<Emitted, String> {
        if !history.is_empty() {
            history.push(json!({"kind": "replace_bodies"}));
        }
        history.push(item.clone());
        history.extend(
            timeline
                .iter()
                .filter(|step| str_of(step, "kind") == Some("base_mesh"))
                .cloned(),
        );
        let mut part = model.clone();
        part["timeline"] = Value::Array(history);
        let (emitted, loss) = emit_steps(&part)?;
        loss.map_or(Ok(emitted), Err)
    };
    // First with the steps before the one that stopped, then with the sketches alone.
    let mut kept = None;
    if let Some(step) = str_of(model, KEEP_BEFORE) {
        for step in [step, ""] {
            let (history, steps) = history_before(timeline, step);
            let sketches = history
                .iter()
                .filter(|item| matches!(str_of(item, "kind"), Some("sketch" | "sketch_3d")))
                .count();
            if history.is_empty() {
                continue;
            }
            if let Ok(emitted) = build(history) {
                kept = Some((emitted, sketches, steps));
                break;
            }
        }
    }
    let mut note = format!("{}: kept as stored shape: {reason}", part_name(model));
    let history = kept.is_some();
    let mut emitted = match kept {
        Some((emitted, sketches, steps)) => {
            note.push_str(&format!(
                ". Its sketches ({sketches}) are still in the timeline, before the stored shape"
            ));
            if !steps.is_empty() {
                note.push_str(&format!(
                    ", and so are these steps: {}. The stored shape replaces what they made, so changing them doesn't change the part",
                    steps.join(", ")
                ));
            }
            emitted
        }
        None => build(Vec::new())?,
    };
    emitted.warnings.push(note.clone());
    Ok((
        emitted,
        Kept {
            reason: reason.to_string(),
            note,
            history,
        },
    ))
}

/// One part: its steps, or its stored shape when that is asked for (`forced`, the reason) or
/// when the steps are refused or leave a body missing or incomplete.
fn emit_part(model: &Value, forced: Option<&str>) -> Result<(Emitted, Option<Kept>), String> {
    check_record(model)?;
    let mut unusable = None;
    if let Some(reason) = forced {
        match stored_part(model, reason) {
            Ok((emitted, kept)) => return Ok((emitted, Some(kept))),
            Err(why) => unusable = Some(why),
        }
    }
    match emit_steps(model) {
        Ok((mut emitted, loss)) => {
            let untried = unusable.is_none() && model.get("stored").is_some();
            if let (Some(reason), true) = (&loss, untried) {
                match stored_part(model, reason) {
                    Ok((emitted, kept)) => return Ok((emitted, Some(kept))),
                    Err(why) => unusable = Some(why),
                }
            }
            if let Some(why) = unusable {
                emitted.warnings.push(format!(
                    "{}: its stored shape can't be used, so its steps are kept: {why}",
                    part_name(model)
                ));
            }
            Ok((emitted, None))
        }
        Err(reason) => match stored_part(model, &reason) {
            Ok((emitted, kept)) => Ok((emitted, Some(kept))),
            Err(_) => Err(reason),
        },
    }
}

/// Refuse an error record and a model of another schema.
fn check_record(model: &Value) -> Result<(), String> {
    if let Some(error) = str_of(model, "error") {
        return Err(error.to_string());
    }
    let schema = str_of(model, "schema").unwrap_or("");
    if schema != MODEL_SCHEMA {
        return Err(format!(
            "unsupported model schema {schema:?}; expected {MODEL_SCHEMA:?}"
        ));
    }
    Ok(())
}

/// The script for a model.
pub fn emit(model: &Value) -> Result<Emitted, String> {
    emit_with(model, &BTreeMap::new())
}

/// [`emit`], writing the parts in `forced` (key to reason) as their stored shape.
pub fn emit_with(model: &Value, forced: &BTreeMap<String, String>) -> Result<Emitted, String> {
    check_record(model)?;
    if let Some(assembly) = model.get("assembly") {
        let metadata_result = (|| -> Result<(), String> {
            // Older synthetic models have no assembly mass record.
            let bodies = arr_of(model, "bodies");
            if !bodies.is_empty() {
                let mut expected = 0.0;
                for body in bodies.iter().filter(|b| str_of(b, "kind") != Some("mesh")) {
                    expected += need_num(body, "volume_mm3", "assembly volume")?;
                    if let Some(bounds) = body.get("range_box_mm") {
                        for key in ["min", "max"] {
                            if bounds.get(key).is_none() {
                                return Err(
                                    "assembly part positions: range box requires min and max"
                                        .into(),
                                );
                            }
                        }
                        let min = bounds["min"].as_array();
                        let max = bounds["max"].as_array();
                        if let (Some(min), Some(max)) = (min, max) {
                            if min.iter().zip(max).any(|(a, b)| {
                                a.as_f64().zip(b.as_f64()).is_some_and(|(a, b)| a > b)
                            }) {
                                return Err("assembly part positions: inverted range box".into());
                            }
                        }
                    }
                    for point in [
                        body.get("center_of_mass_mm"),
                        body.pointer("/range_box_mm/min"),
                        body.pointer("/range_box_mm/max"),
                    ]
                    .into_iter()
                    .flatten()
                    {
                        if point.as_array().map_or(true, |p| {
                            p.len() != 3
                                || p.iter()
                                    .any(|v| v.as_f64().map_or(true, |n| !n.is_finite()))
                        }) {
                            return Err(
                                "assembly part positions: expected three finite mm coordinates"
                                    .into(),
                            );
                        }
                    }
                }
                let actual = assembly_volume(assembly, arr_of(assembly, "occurrences"), 0)?;
                if !expected.is_finite()
                    || expected < 0.0
                    || (actual - expected).abs() > 1e-4 * expected.abs().max(1e-12)
                {
                    return Err(format!("assembly volume mismatch: exported {actual:.6} mm3, the source {expected:.6} mm3 (relative tolerance 0.0001)"));
                }
            }
            Ok(())
        })();
        let mut emitted = emit_assembly(assembly, &parameter_names(model), forced, None)?;
        if let Err(reason) = metadata_result {
            emitted.warnings.push(format!(
                "assembly measurements: {reason}; validation omitted"
            ));
        }
        emitted.warnings.extend(
            arr_of(model, "warnings")
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_owned),
        );
        return Ok(emitted);
    }
    let (mut emitted, kept) = emit_part(model, forced.get(SINGLE_PART).map(String::as_str))?;
    if let Some(kept) = kept {
        emitted.stored.push(StoredPart {
            key: SINGLE_PART.into(),
            reason: kept.reason,
        });
    }
    if let Some(commands) = emitted.script["commands"].as_array_mut() {
        move_whole_files(commands, &emitted.sidecars);
    }
    Ok(emitted)
}

/// The script that builds only the part `key` of an assembly, at each of its places. Its components,
/// bodies, steps, and files have the names they have in the whole design. So do its parameters where
/// `model` still has all parts, or states them (see [`with_parameter_names`]). Joints, and commands
/// that hide something, are left out. The warnings are those of this part.
pub fn emit_alone(
    model: &Value,
    forced: &BTreeMap<String, String>,
    key: &str,
) -> Result<Emitted, String> {
    check_record(model)?;
    let assembly = model.get("assembly").ok_or("the model is no assembly")?;
    emit_assembly(assembly, &parameter_names(model), forced, Some(key))
}

/// The script for one part's steps, and the first reason when a body is missing or incomplete
/// because a step was left out.
fn emit_steps(model: &Value) -> Result<(Emitted, Option<String>), String> {
    if model
        .get("timeline")
        .is_some_and(|steps| !steps.is_array() && !steps.is_null())
    {
        return Err("the model's timeline isn't a list of steps".into());
    }
    let mut first_skip: Option<String> = None;
    let mut body_lost = false;
    let mut commands: Vec<Value> = Vec::new();
    // Extractor diagnostics describe losses not necessarily encoded in timeline items.
    // Preserve them in the CLI report instead of reporting a silent conversion.
    let mut warnings: Vec<String> = arr_of(model, "warnings")
        .iter()
        .filter_map(Value::as_str)
        .map(str::to_owned)
        .collect();
    let mut sketches: HashMap<String, String> = HashMap::new();
    // Bodies a command named itself, so a later move or removal resolves to the same body in
    // SolidCraft. A split without result geometry invalidates its input identity.
    let mut names = BodyNames::default();
    let mut named_bodies: HashSet<String> = HashSet::new();
    let mut infos = Vec::new();
    // The chamfers with a command of their own for their flat corners.
    let mut corner_cuts: HashSet<String> = HashSet::new();
    let mut opposite_cuts: HashSet<String> = HashSet::new();

    emit_parameters(arr_of(model, "parameters"), &mut commands, &mut warnings);
    let mut formulas = formulas::Formulas::new(arr_of(model, "parameters"), &commands);

    let mut sidecars = Vec::new();
    let mut stored_files = Vec::new();
    // The stored files that a later `replace_bodies` doesn't take away again.
    let mut replaced = 0;
    let see_through: HashSet<&str> = arr_of(model, "bodies")
        .iter()
        .filter(|body| opacity_of(body).is_some())
        .filter_map(|body| str_of(body, "name"))
        .collect();
    let timeline = arr_of(model, "timeline");
    let renamed = renamed_sketches(timeline, arr_of(model, "bodies"));
    for (index, item) in timeline.iter().enumerate() {
        let item = renamed.get(&index).unwrap_or(item);
        let kind = str_of(item, "kind").unwrap_or("");
        let name = str_of(item, "name").unwrap_or("?");
        if item.get("suppressed").and_then(Value::as_bool) == Some(true) {
            warnings.push(format!("{kind} {name}: suppressed, skipped"));
            continue;
        }
        let alone = names.at_most_one();
        let all_stated = names.all_stated();
        let checkpoint = commands.len();
        let sidecar_checkpoint = sidecars.len();
        let info_checkpoint = infos.len();
        let result = (|| -> Result<(), String> {
            validate_region_selection(item)?;
            match kind {
                "sketch" | "sketch_3d" => {
                    if kind == "sketch_3d" {
                        emit_sketch_3d(item, &mut commands)?;
                    } else {
                        emit_sketch(item, arr_of(model, "parameters"), &mut commands, &mut infos)?;
                    }
                    if let Some(id) = str_of(item, "id") {
                        sketches.insert(id.to_string(), name.to_string());
                    }
                }
                "thicken" => {
                    let bodies = arr_of(item, "surface_bodies");
                    let thickness = need_num(item, "thickness_mm", "thicken")?;
                    if bodies.is_empty()
                        || bodies
                            .iter()
                            .any(|b| b.as_str().map_or(true, str::is_empty))
                        || thickness == 0.0
                    {
                        return Err(format!(
                            "thicken {name}: named surface bodies and nonzero thickness required"
                        ));
                    }
                    let symmetric = item
                        .get("symmetric")
                        .and_then(Value::as_bool)
                        .ok_or_else(|| format!("thicken {name}: symmetric mode required"))?;
                    let operation = need_str(item, "operation", "thicken")?;
                    if !["new", "join", "cut", "intersect"].contains(&operation) {
                        return Err(format!("thicken {name}: unsupported operation"));
                    }
                    let mut params = json!({"name": name, "bodies": bodies,
                        "thickness": thickness, "symmetric": symmetric, "operation": operation});
                    for key in ["targets", "body_name"] {
                        if let Some(value) = item.get(key) {
                            params[key] = value.clone();
                        }
                    }
                    for source in arr_of(item, "source_faces") {
                        // The copy is one sheet of all these faces.
                        let mut points = vec![need_val(source, "point", "thicken source face")?];
                        points.extend(arr_of(source, "other_points"));
                        if !points.iter().all(|point| is_triple(point)) {
                            return Err(format!("thicken {name}: source face point required"));
                        }
                        // Thickened to one side from here, it covers both sides of the faces.
                        let distance = source.get("distance_mm").cloned().unwrap_or(json!(0));
                        if !distance.is_number() {
                            return Err(format!("thicken {name}: source face distance required"));
                        }
                        commands.push(cmd(
                            "surface.offset",
                            json!({
                                "body": need_str(source, "body", "thicken source face")?,
                                "faces": points, "distance": distance, "chain": false,
                                "body_name": need_str(source, "body_name", "thicken source face")?
                            }),
                        ));
                    }
                    commands.push(cmd("surface.thicken", params));
                    // Face copies are construction geometry, not source surface bodies.
                    if item.get("remove_source_faces").and_then(Value::as_bool) == Some(true) {
                        let copies: Vec<Value> = arr_of(item, "source_faces")
                            .iter()
                            .map(|source| source["body_name"].clone())
                            .collect();
                        if !copies.is_empty() {
                            commands.push(cmd("solid.remove", json!({"bodies": copies})));
                        }
                    }
                }
                "sheet_contour" => emit_sheet_contour(item, &sketches, &mut commands)?,
                "sheet_face" => emit_sheet_face(item, &sketches, &mut commands)?,
                "sheet_flange" => emit_sheet_flange(item, &mut commands)?,
                "sheet_unfold" | "sheet_refold" => {
                    if item.get("all_bends").and_then(Value::as_bool) != Some(true) {
                        return Err(format!(
                            "{name}: unfold of selected bends: SolidCraft unfolds every bend only"
                        ));
                    }
                    let fixed = arr_of(item, "fixed");
                    if fixed.len() != 3 || fixed.iter().any(|v| v.as_f64().is_none()) {
                        return Err(format!(
                            "{name}: unfold/refold requires a stationary face point"
                        ));
                    }
                    let body = need_str(item, "body", "unfold/refold")?;
                    if !named_bodies.contains(body) {
                        return Err(format!(
                            "{name}: unfold/refold: no exported step identifies the body it changes"
                        ));
                    }
                    commands.push(cmd(
                        if kind == "sheet_unfold" {
                            "sheet.unfold"
                        } else {
                            "sheet.refold"
                        },
                        json!({"name": name, "body": body,
                            "fixed": fixed}),
                    ));
                }
                "sheet_hem" => emit_sheet_hem(item, &mut commands)?,
                "shell" => emit_shell(item, alone, &mut commands)?,
                "combine" => emit_combine(
                    item,
                    timeline.get(index + 1),
                    index,
                    &named_bodies,
                    &mut commands,
                )?,
                "delete_faces" => {
                    let faces = arr_of(item, "faces");
                    if faces.is_empty()
                        || faces.len() > 4096
                        || faces.iter().any(|p| {
                            p.as_array().map_or(true, |a| {
                                a.len() != 3
                                    || a.iter().any(|v| {
                                        v.as_f64()
                                            .map_or(true, |n| !n.is_finite() || n.abs() >= 1e9)
                                    })
                            })
                        })
                    {
                        return Err("delete faces: each selected face needs a point with three numeric coordinates".into());
                    }
                    let heal = item
                        .get("heal")
                        .and_then(Value::as_bool)
                        .ok_or("delete faces: it must say whether to heal the opening")?;
                    let mut params = json!({"name": name, "faces": faces, "heal": heal});
                    if let Some(body) = item.get("body").and_then(Value::as_str) {
                        params["body"] = body.into();
                    }
                    commands.push(cmd("face.delete", params));
                }
                "offset_faces" => {
                    let faces = arr_of(item, "faces");
                    if faces.is_empty()
                        || faces.iter().any(|p| {
                            p.as_array().map_or(true, |a| {
                                a.len() != 3 || a.iter().any(|v| v.as_f64().is_none())
                            })
                        })
                    {
                        return Err("offset faces: each selected face needs a point with three numeric coordinates".into());
                    }
                    let mut params = json!({"name": name,
                        "faces": faces, "distance": need_num(item, "distance_mm", "offset_faces")?});
                    if let Some(body) = item.get("body").and_then(Value::as_str) {
                        params["body"] = body.into();
                    }
                    commands.push(cmd("solid.offset_face", params));
                }
                "move_face" => commands.push(cmd("solid.transform_face", move_face(item, name)?)),
                "chamfer" => {
                    emit_chamfer(item, &mut commands)?;
                    if item.get("flat_corners").is_some() {
                        corner_cuts.insert(name.to_string());
                    }
                    if item.get("opposite_edges").is_some() {
                        opposite_cuts.insert(name.to_string());
                    }
                }
                "extrude" => {
                    // SolidCraft finds the object by the point. The name only shows that the
                    // surface it is on was exported.
                    let extent = item.get("extent");
                    let end = extent.and_then(|extent| str_of(extent, "body"));
                    if let Some(end) = end.filter(|end| !named_bodies.contains(*end)) {
                        return Err(format!(
                            "extrude {name}: no exported step names {end}, the surface it ends at"
                        ));
                    }
                    emit_extrude(item, &sketches, &mut commands, &mut warnings)?
                }
                "rectangular_pattern" | "circular_pattern" => {
                    let params = need_val(item, "parameters", "pattern")?;
                    if !params.is_object() {
                        return Err(format!(
                            "pattern {name}: its settings are not in the expected format"
                        ));
                    }
                    let mut params = params.clone();
                    pattern_faces(&mut params)?;
                    if let Some(features) = params.get_mut("features") {
                        *features = with_chamfer_cuts(features, &corner_cuts, &opposite_cuts);
                    }
                    commands.push(if kind == "circular_pattern" {
                        cmd("solid.pattern.circular", params)
                    } else if let Some(copy) = copy_in_place(&params) {
                        copy
                    } else {
                        cmd("solid.pattern.rectangular", params)
                    });
                }
                "path_pattern" => commands.push(path_pattern(item, name, &sketches)?),
                "mirror" => {
                    let selection = if item.get("bodies").is_some() {
                        "bodies"
                    } else {
                        "features"
                    };
                    let mut params = Map::new();
                    let selected = need_val(item, selection, "mirror")?;
                    params.insert(
                        selection.into(),
                        if selection == "features" {
                            with_chamfer_cuts(selected, &corner_cuts, &opposite_cuts)
                        } else {
                            selected.clone()
                        },
                    );
                    params.insert("plane".into(), need_val(item, "plane", "mirror")?.clone());
                    if let Some(combine) = item.get("combine") {
                        if selection != "bodies" || !combine.is_boolean() {
                            return Err(
                                "mirror: joining copies to their originals requires named bodies and a yes or no choice".into(),
                            );
                        }
                        params.insert("combine".into(), combine.clone());
                    }
                    if let Some(names) = item.get("body_names") {
                        params.insert("body_names".into(), names.clone());
                    }
                    commands.push(cmd("solid.mirror", Value::Object(params)));
                }
                "split" if item.get("curve_tool").is_some() || item.get("cylinder").is_some() => {
                    emit_curve_split(item, index, &sketches, &mut named_bodies, &mut commands)?;
                }
                "split" if item.get("keep_name_at").is_some() => {
                    if item.get("uncut_body").is_some()
                        && !index
                            .checked_sub(1)
                            .and_then(|at| timeline.get(at))
                            .is_some_and(|cut| {
                                cut["kind"] == "combine"
                                    && cut["suppressed"] != true
                                    && matches!(str_of(cut, "operation"), Some("cut" | "intersect"))
                                    && cut["target"] == item["body"]
                                    && cut["lump_count"] == 2
                            })
                    {
                        return Err(format!(
                            "{name}: split: its separate pieces must come from the immediately preceding combine of two pieces"
                        ));
                    }
                    emit_named_split(item, &mut named_bodies, &mut commands)?;
                }
                "split" => {
                    let body = need_str(item, "body", "split")?;
                    let keep = item.get("keep_side").map(|v| v.as_str().unwrap_or(""));
                    if keep.is_some() && !matches!(keep, Some("positive" | "negative")) {
                        return Err("split and remove: it must say whether to keep the positive or negative side of the plane".into());
                    }
                    if keep.is_some() && item.get("result_bodies").is_some() {
                        return Err(
                            "split and remove: renaming the finished pieces is not supported"
                                .into(),
                        );
                    }
                    if keep.is_some() && !named_bodies.contains(body) {
                        return Err(
                            "split and remove: no exported step identifies the body it cuts".into(),
                        );
                    }
                    let names = split_names(item)?;
                    if !names.is_empty()
                        && (!named_bodies.contains(body)
                            || names.iter().any(|n| n != body && named_bodies.contains(n)))
                    {
                        return Err(
                            "split: an input body and a finished body have conflicting names"
                                .into(),
                        );
                    }
                    if keep.is_some() && !alone {
                        return Err("split and remove: exactly one body must be selected".into());
                    }
                    // Explicit temporary names prevent swaps from colliding.
                    let temporary = [format!("__split_{index}_0"), format!("__split_{index}_1")];
                    if temporary
                        .iter()
                        .any(|n| named_bodies.contains(n) || names.contains(n))
                    {
                        return Err("split: temporary name collision".into());
                    }
                    let mut params = json!({
                        "body": body,
                        "plane": need_val(item, "plane", "split")?,
                    });
                    if keep.is_some() || !names.is_empty() {
                        params["body_name"] = json!(temporary[1]);
                    }
                    commands.push(cmd("solid.split_body", params));
                    if let Some(side) = keep {
                        let [_, second] = &temporary;
                        let removed = if side == "positive" {
                            second.as_str()
                        } else {
                            body
                        };
                        commands.push(cmd("solid.remove", json!({"bodies": [removed]})));
                        if side == "negative" {
                            commands
                                .push(cmd("body.rename", json!({"body": second, "name": body})));
                        }
                        infos.push(format!("{name}: one piece of this split is removed. If the plane cuts the body into more than two pieces, the others stay in the design; remove them there by hand"));
                    }
                    if !names.is_empty() {
                        commands.push(cmd(
                            "body.rename",
                            json!({"body": body, "name": temporary[0]}),
                        ));
                        for (piece, name) in temporary.iter().zip(&names) {
                            commands.push(cmd("body.rename", json!({"body": piece, "name": name})));
                        }
                    }
                }
                "split_face" => {
                    let body = need_str(item, "body", "split_face")?;
                    if !named_bodies.contains(body) {
                        return Err(
                            "split face: no exported step identifies the body whose faces it splits".into()
                        );
                    }
                    let faces = need_val(item, "faces", "split_face")?;
                    if !faces.as_array().is_some_and(|a| !a.is_empty()) {
                        return Err("split face: at least one face must be selected".into());
                    }
                    let mut params = Map::new();
                    params.insert("body".into(), json!(body));
                    params.insert("faces".into(), faces.clone());
                    match (
                        item.get("plane"),
                        item.get("sketch").and_then(Value::as_str),
                    ) {
                        (Some(plane), None) => {
                            params.insert("plane".into(), plane.clone());
                        }
                        (None, Some(id)) => {
                            let sketch = sketches
                                .get(id)
                                .ok_or_else(|| format!("{name}: unknown sketch {id}"))?;
                            params.insert("sketch".into(), json!(sketch));
                            if item.get("loops").and_then(Value::as_bool) == Some(true) {
                                // Curves that meet cut as one run instead of each on its own.
                                params.insert("loops".into(), json!(true));
                            }
                        }
                        _ => {
                            return Err("split face: it needs one tool: a plane or a sketch".into())
                        }
                    }
                    commands.push(cmd("solid.split_face", Value::Object(params)));
                }
                "scale" => {
                    let p = need_val(item, "parameters", "scale")?;
                    let bodies = arr_of(p, "bodies");
                    if bodies.is_empty()
                        || bodies
                            .iter()
                            .any(|b| b.as_str().map_or(true, |n| !named_bodies.contains(n)))
                    {
                        return Err(format!(
                            "{name}: every scaled body needs the name an exported step gave it"
                        ));
                    }
                    need_val(p, "origin", "scale")?;
                    if p.get("factor").is_none() && p.get("factors").is_none() {
                        return Err(format!("{name}: missing factor"));
                    }
                    commands.push(cmd("solid.scale", p.clone()));
                }
                "boundary_fill" => {
                    let p = need_val(item, "parameters", "boundary_fill")?;
                    let tools = arr_of(p, "tools");
                    if tools.is_empty()
                        || tools
                            .iter()
                            .any(|t| t.as_str().map_or(true, |n| !named_bodies.contains(n)))
                    {
                        return Err(format!(
                            "{name}: every tool body needs the name an exported step gave it"
                        ));
                    }
                    let operation = str_of(p, "operation").unwrap_or("new");
                    let participants = arr_of(p, "participants");
                    let fits = match operation {
                        "new" => participants.is_empty(),
                        "join" | "cut" => !participants.is_empty(),
                        _ => false,
                    };
                    if !fits {
                        let why = "a fill makes a new body, or names the bodies it joins or cuts";
                        return Err(format!("{name}: {why}"));
                    }
                    if participants
                        .iter()
                        .any(|b| b.as_str().map_or(true, |n| !named_bodies.contains(n)))
                    {
                        return Err(format!(
                            "{name}: every body it changes needs the name an exported step gave it"
                        ));
                    }
                    let mut planes = Vec::new();
                    for (number, plane) in arr_of(p, "planes").iter().enumerate() {
                        let made = format!("{name} plane {}", number + 1);
                        if plane.get("base").is_none() {
                            // A plane that isn't square to an axis is stated by a point and its normal.
                            if !["origin", "normal"]
                                .iter()
                                .all(|key| plane.get(*key).is_some_and(is_triple))
                            {
                                return Err(format!(
                                    "{name}: a plane needs an origin and a normal"
                                ));
                            }
                            commands.push(cmd(
                                "construct.plane.offset",
                                json!({"base": {"origin": plane["origin"], "normal": plane["normal"]},
                                    "offset": 0, "name": made}),
                            ));
                            planes.push(made);
                            continue;
                        }
                        let base = need_str(plane, "base", "boundary_fill plane")?;
                        let offset = need_num(plane, "offset_mm", "boundary_fill plane")?;
                        if offset == 0.0 {
                            planes.push(base.to_string());
                            continue;
                        }
                        commands.push(cmd(
                            "construct.plane.offset",
                            json!({"base": base, "offset": offset, "name": made}),
                        ));
                        planes.push(made);
                    }
                    let mut params = json!({"name": name, "tools": tools, "planes": planes,
                        "cells": need_val(p, "cells", "boundary_fill")?, "operation": operation,
                        "remove_tools": p.get("remove_tools").and_then(Value::as_bool).unwrap_or(false)});
                    if !participants.is_empty() {
                        params["participants"] = json!(participants);
                    }
                    if let Some(body) = str_of(item, "body_name") {
                        params["body_name"] = json!(body);
                    }
                    commands.push(cmd("solid.boundary_fill", params));
                }
                "surface_extrude" | "surface_revolve" => {
                    emit_surface_sweep(item, &sketches, &mut commands)?
                }
                "surface_patch" | "surface_stitch" | "surface_trim" | "surface_extend"
                | "surface_offset" => {
                    emit_surface_step(item, &sketches, &mut named_bodies, &mut commands)?
                }
                "revolve" => emit_revolve(item, &sketches, &mut commands)?,
                "coil" => emit_coil(item, &sketches, &mut commands)?,
                "coil_native" | "thread" | "emboss" | "draft" => {
                    let name = need_str(item, "name", "feature")?;
                    let mut p = item
                        .get("parameters")
                        .and_then(Value::as_object)
                        .cloned()
                        .ok_or_else(|| format!("{name}: missing parameters"))?;
                    let required: &[&str] = match kind {
                        "coil_native" => &[
                            "diameter",
                            "section_size",
                            "pitch",
                            "revolutions",
                            "base",
                            "axis",
                        ],
                        "thread" => &["faces", "designation", "modeled"],
                        "emboss" => &["sketch", "profiles", "face", "depth", "mode"],
                        _ => &["faces", "neutral", "pull", "angle"],
                    };
                    for key in required {
                        if !p.contains_key(*key) {
                            return Err(format!("{name}: missing {key}"));
                        }
                    }
                    if kind == "emboss" {
                        let id = p
                            .get("sketch")
                            .and_then(Value::as_str)
                            .ok_or_else(|| format!("{name}: missing sketch"))?;
                        let sketch = sketches
                            .get(id)
                            .ok_or_else(|| format!("{name}: unknown sketch {id}"))?;
                        p.insert("sketch".into(), json!(sketch));
                        // Loop picks, as a sketch text has, are written as an extrude writes them.
                        let view = Value::Object(p.clone());
                        let profiles = arr_of(&view, "profiles");
                        let has = |key: &str| profiles.iter().any(|p| p.get(key).is_some());
                        if has("pick_point") || (has("loops") && !uses_points(&view)) {
                            validate_region_selection(&view)?;
                            if let Some(profiles) = profiles_param(&view) {
                                p.insert("profiles".into(), profiles);
                            }
                        }
                    }
                    if is_thread_label(item) {
                        let size = thread_size(&item["parameters"]).ok_or_else(|| {
                            "SolidCraft may not know a size of this standard".to_string()
                        })?;
                        p.insert("name".into(), json!(name));
                        p.insert("designation".into(), json!(size));
                        p.remove("standard");
                    }
                    let command = if kind == "coil_native" { "coil" } else { kind };
                    commands.push(cmd(&format!("solid.{command}"), Value::Object(p)));
                }

                "loft" | "rib" | "web" => emit_loft_wall(item, &sketches, &mut commands)?,
                "sweep" => emit_sweep(item, &sketches, &mut commands)?,
                "fillet" => emit_fillet(item, &mut commands)?,
                "hole" => emit_hole(item, &mut commands, &mut warnings)?,
                // Sketches carry evaluated frames; no standalone plane command is needed.
                "construction_plane" => {
                    need_val(item, "plane", "construction plane")?;
                }
                "move" | "remove" => {
                    let bodies = arr_of(item, "bodies");
                    if bodies.is_empty()
                        || bodies
                            .iter()
                            .any(|b| b.as_str().map_or(true, |s| s.is_empty()))
                    {
                        return Err(format!("{name}: expected named body inputs"));
                    }
                    if let Some(unknown) = bodies
                        .iter()
                        .filter_map(Value::as_str)
                        .find(|b| !named_bodies.contains(*b))
                    {
                        return Err(format!(
                            "{name}: no exported step identifies body {unknown:?} as one it made or split off. Its Fusion name alone cannot identify the matching exported body; exporting the step that made it or identifying the split piece is not supported yet"
                        ));
                    }
                    let mut params = Map::new();
                    params.insert("bodies".into(), json!(bodies));
                    if kind == "move" {
                        params.insert("matrix".into(), need_val(item, "matrix", name)?.clone());
                        params.insert("name".into(), json!(name));
                        copy_names(item, name, bodies.len(), &mut params)?;
                    } else if item["fixed"] == true {
                        params.insert("name".into(), json!(name));
                    }
                    commands.push(cmd(
                        if kind == "move" {
                            "solid.move"
                        } else {
                            "solid.remove"
                        },
                        Value::Object(params),
                    ));
                }
                // A body that the design renamed when it moved it to another component.
                "rename_body" => {
                    let body = need_str(item, "body", name)?;
                    let made = need_str(item, "body_name", name)?;
                    if !named_bodies.contains(body) {
                        return Err(format!(
                            "{name}: body {body:?} can't be renamed to {made:?}"
                        ));
                    }
                    commands.push(cmd("body.rename", json!({"body": body, "name": made})));
                }
                "base_wire" => {
                    for sketch in arr_of(item, "sketches") {
                        emit_sketch(
                            sketch,
                            arr_of(model, "parameters"),
                            &mut commands,
                            &mut infos,
                        )?;
                        sketches.insert(
                            need_str(sketch, "id", name)?.into(),
                            need_str(sketch, "name", name)?.into(),
                        );
                    }
                }
                "base_mesh" => {
                    let body = need_str(item, "body_name", "mesh")?;
                    if body.is_empty() || body.contains(['\n', '\r']) || named_bodies.contains(body)
                    {
                        return Err(format!(
                            "{name}: mesh body name is empty, multiline, or already used"
                        ));
                    }
                    let geometry = need_str(item, "obj_text", "mesh")?;
                    let path = format!("mesh-{index}.obj");
                    commands.push(cmd(
                        "file.insert_mesh",
                        json!({
                            "path":path, "name":format!("__mesh_{index}"), "units":"mm"
                        }),
                    ));
                    commands.push(cmd(
                        "component.move_bodies",
                        json!({"bodies":[body],"component":"root"}),
                    ));
                    commands.push(cmd("component.activate", json!({"component":"root"})));
                    sidecars.push(Sidecar {
                        path,
                        text: format!("o {body}\n{geometry}"),
                        body_name: body.into(),
                        pieces: vec![body.into()],
                    });
                }
                "base_step" => {
                    let (steps, files) = base_steps(item, index, &named_bodies)?;
                    commands.extend(steps);
                    let start = sidecars.len();
                    sidecars.extend(files);
                    let own = arr_of(item, "step_bodies")
                        .iter()
                        .map(|body| body[OWN_FILE] == json!(true))
                        .collect();
                    stored_files.push((start..sidecars.len(), own));
                }
                "empty_base" => {}
                // What the steps so far made gives way to the stored shape that follows.
                "replace_bodies" => {
                    if !all_stated {
                        return Err(
                            "a body from the steps before has no stated name, so it can't be removed"
                                .into(),
                        );
                    }
                    let mut bodies: Vec<String> = named_bodies.drain().collect();
                    bodies.sort();
                    if !bodies.is_empty() {
                        commands.push(cmd("solid.remove", json!({ "bodies": bodies })));
                    }
                    replaced = sidecars.len();
                }
                "unsupported" => {
                    let ty = str_of(item, "source_type")
                        .or_else(|| str_of(item, "fusion_type"))
                        .unwrap_or("unknown");
                    let reason = str_of(item, "reason")
                        .unwrap_or("this kind of step cannot be rebuilt from its settings yet");
                    return Err(format!("{name}: {ty}: {reason}"));
                }
                other => {
                    return Err(format!(
                        "{name}: step type {other:?} cannot be rebuilt from its settings yet"
                    ))
                }
            }
            Ok(())
        })();
        let result = result.and_then(|()| {
            if item["fixed"] == true {
                names.follow_grouped(&mut commands, checkpoint, name, true)
            } else {
                names.follow(&mut commands, checkpoint, name)
            }
        });
        if let Err(reason) = result {
            commands.truncate(checkpoint);
            sidecars.truncate(sidecar_checkpoint);
            stored_files.retain(|(files, _): &StepFiles| files.end <= sidecar_checkpoint);
            infos.truncate(info_checkpoint);
            if is_thread_label(item) {
                warnings.push(format!(
                    "Info: {name}: the label of its cosmetic thread {} isn't carried over; the cylinder has the diameter Fusion gave it: {reason}",
                    str_of(&item["parameters"], "designation").unwrap_or("")
                ));
                continue;
            }
            let skip = format!("{kind} {name}: {reason}");
            warnings.push(format!("{skip}; skipped"));
            // These make no solid; a feature that needed one of them is refused itself.
            body_lost |= !matches!(
                kind,
                "sketch" | "sketch_3d" | "construction_plane" | "base_wire" | "base_mesh"
            );
            first_skip.get_or_insert(skip);
        } else {
            formulas.write(item, &mut commands[checkpoint..]);
        }
        named_bodies.clone_from(&names.known);
    }

    for (actual, wanted) in &names.pending {
        // Told like the other notes: the design adds which part it is about.
        infos.push(format!(
            "body {wanted} keeps the name {actual}, because its final name is still in use"
        ));
    }
    infos.extend(formulas.note());

    // Hidden solids are written like visible ones and then hidden, so geometry and
    // mass match. SolidCraft finds a body by name, and only bodies that a command
    // created under a known name have one here. When every body is hidden, the
    // features that made them name them; else the rest stay visible, with a note.
    // A final duplicate name provides no correspondence for per-body appearance or
    // visibility. Keep the geometry, but never assign one body's metadata to another.
    for (_, wanted) in &names.pending {
        named_bodies.remove(wanted);
    }
    let solids = arr_of(model, "bodies");
    let mut named: Vec<String> = Vec::new();
    let mut hidden_bodies: Vec<String> = Vec::new();
    let mut unnamed_hidden: Vec<&str> = Vec::new();
    for body in solids {
        let name = str_of(body, "name").unwrap_or("unnamed body");
        let known = named_bodies.contains(name);
        if known {
            named.push(name.to_string());
        }
        if body["visible"].as_bool() == Some(false) {
            if known {
                hidden_bodies.push(name.to_string());
            } else {
                unnamed_hidden.push(name);
            }
        }
    }
    let features = if !unnamed_hidden.is_empty() && all_hidden(model) {
        name_body_features(&mut commands, "")
    } else {
        Vec::new()
    };
    if !features.is_empty() {
        commands.push(cmd(
            "browser.visibility",
            json!({"features": features, "visible": false}),
        ));
        hidden_bodies.clear();
    } else {
        infos.extend(unnamed_hidden.iter().map(|name| {
            format!("{name}: this body is hidden in the design, but no exported name identifies the body or the step that makes the whole part. Hide it in SolidCraft by hand")
        }));
    }
    if !hidden_bodies.is_empty() {
        commands.push(cmd(
            "browser.visibility",
            json!({"items": hidden_bodies, "visible": false}),
        ));
    }
    let hidden_sketches = hidden_sketches(timeline, &renamed, &commands);
    if !hidden_sketches.is_empty() {
        commands.push(cmd(
            "browser.visibility",
            json!({"items": hidden_sketches, "visible": false}),
        ));
    }
    let all_bodies_named = named.len() == solids.len();
    let shown = sidecars.get_mut(replaced..).unwrap_or_default();
    paint_bodies(model, shown, &named_bodies, &mut commands);
    paint_faces(model, shown, &named_bodies, &mut commands, &mut infos);
    share_files(&mut commands, &mut sidecars, &stored_files, &see_through);

    for (actual, wanted) in &names.pending {
        for body in [wanted, actual] {
            if names.known.contains(body) && !named.contains(body) {
                named.push(body.clone());
            }
        }
    }
    let emitted = Emitted {
        script: json!({ "commands": commands }),
        warnings,
        infos,
        sidecars,
        named_bodies: named,
        hidden_bodies,
        hidden_sketches,
        all_bodies_named,
        stored: Vec::new(),
        single_body_parts: Vec::new(),
        part_of_component: BTreeMap::new(),
    };
    Ok((emitted, first_skip.filter(|_| body_lost)))
}

/// The color of a body without any that has to be see-through.
const PLAIN_COLOR: [u8; 3] = [160, 160, 160];

/// How see-through a body is: `None` for a solid look.
fn opacity_of(body: &Value) -> Option<f64> {
    body["opacity"]
        .as_f64()
        .filter(|opacity| (0.0..1.0).contains(opacity))
}

/// Color and see-through bodies. The design states the color it shows each body with, which
/// can differ from the one in a stored shape's STEP text: that is the material's, also where an
/// appearance on a component or an occurrence covers it. The STEP text brings no transparency,
/// and a body rebuilt from steps brings neither, so it takes the color of its stored shape when
/// the design states none. An assigned body appearance replaces the colors of single faces in
/// an imported shape, so where there are some, the color and the transparency go into the STEP
/// text instead.
fn paint_bodies(
    model: &Value,
    sidecars: &mut [Sidecar],
    named_bodies: &HashSet<String>,
    commands: &mut Vec<Value>,
) {
    let stored = arr_of(&model["stored"], "step_bodies");
    // A part can be left without body rows, as a linked one with a step that can't be read.
    // Its stored shape then says itself how it looks. A body's own row wins.
    let shapes = arr_of(model, "timeline")
        .iter()
        .filter(|item| str_of(item, "kind") == Some("base_step"))
        .flat_map(|item| arr_of(item, "step_bodies"))
        .filter(|shape| shape.get("color").is_some() || shape.get("opacity").is_some());
    let mut painted = HashSet::new();
    for body in arr_of(model, "bodies").iter().chain(shapes) {
        let Some(name) = str_of(body, "name") else {
            continue;
        };
        if str_of(body, "kind") == Some("mesh") || !painted.insert(name) {
            continue;
        }
        let opacity = opacity_of(body);
        let shown = shown_color(body);
        let imported = sidecars
            .iter_mut()
            .find(|sidecar| sidecar.body_name == name);
        let (bodies, color) = if let Some(sidecar) = imported {
            let stated = step_color(&sidecar.text);
            let color = match opacity {
                None => {
                    let Some(color) = shown.filter(|color| Some(*color) != stated) else {
                        continue;
                    };
                    color
                }
                Some(_) => shown.or(stated).unwrap_or(PLAIN_COLOR),
            };
            if let Some(text) = recolor_solids(&sidecar.text, color, opacity) {
                sidecar.text = text;
                continue;
            }
            (sidecar.pieces.clone(), shown.or(stated))
        } else if named_bodies.contains(name) {
            let color = shown.or_else(|| {
                stored
                    .iter()
                    .find(|shape| str_of(shape, "name") == Some(name))
                    .and_then(|shape| str_of(shape, "step_text"))
                    .and_then(step_color)
            });
            if color.is_none() && opacity.is_none() {
                continue;
            }
            (vec![name.to_string()], color)
        } else {
            continue;
        };
        let mut params = json!({"bodies": bodies, "color": color.unwrap_or(PLAIN_COLOR)});
        if let Some(opacity) = opacity {
            params["opacity"] = json!(opacity);
        }
        commands.push(cmd("appearance.assign", params));
    }
}

/// Color the faces that look other than their body, each picked by a point on it. A face's
/// appearance wins over its body's, in an imported shape too, so this follows the body's color.
fn paint_faces(
    model: &Value,
    sidecars: &[Sidecar],
    named_bodies: &HashSet<String>,
    commands: &mut Vec<Value>,
    infos: &mut Vec<String>,
) {
    for body in arr_of(model, "bodies") {
        let entries = arr_of(body, "face_colors");
        let Some(name) = str_of(body, "name") else {
            continue;
        };
        if entries.is_empty() || str_of(body, "kind") == Some("mesh") {
            continue;
        }
        let target = match sidecars.iter().find(|sidecar| sidecar.body_name == name) {
            Some(sidecar) => match sidecar.pieces.as_slice() {
                [piece] => Ok(piece.as_str()),
                _ => Err("it comes over as several bodies"),
            },
            None if named_bodies.contains(name) => Ok(name),
            None => Err("the script has no name for it"),
        };
        let target = match target {
            Ok(target) => target,
            Err(why) => {
                infos.push(format!(
                    "{name}: the colors of single faces are not exported: {why}"
                ));
                continue;
            }
        };
        for entry in entries {
            let points: Vec<&Value> = arr_of(entry, "points_mm")
                .iter()
                .filter(|point| is_triple(point))
                .collect();
            let Some(color) = shown_color(entry).filter(|_| !points.is_empty()) else {
                infos.push(format!(
                    "{name}: a color of single faces has no usable color or point and is not exported"
                ));
                continue;
            };
            let mut params = json!({"body": target, "faces": points, "color": color});
            if let Some(opacity) = entry["opacity"]
                .as_f64()
                .filter(|opacity| (0.0..1.0).contains(opacity))
            {
                params["opacity"] = json!(opacity);
            }
            commands.push(cmd("appearance.assign", params));
        }
    }
}

/// Take the face colors of `bodies` out of `commands`, with their points mirrored as
/// [`mirror_commands`] mirrors the bodies. They belong after it: before it the points don't lie
/// on the faces.
fn mirrored_face_colors(commands: &mut Vec<Value>, bodies: &[String]) -> Vec<Value> {
    let (mut moved, kept): (Vec<Value>, Vec<Value>) =
        std::mem::take(commands).into_iter().partition(|command| {
            command["command"] == "appearance.assign"
                && command["params"]["faces"].is_array()
                && bodies
                    .iter()
                    .any(|body| command["params"]["body"].as_str() == Some(body.as_str()))
        });
    *commands = kept;
    for command in &mut moved {
        let points = command
            .pointer_mut("/params/faces")
            .and_then(Value::as_array_mut);
        for x in points
            .into_iter()
            .flatten()
            .filter_map(|point| point.get_mut(0))
        {
            if let Some(value) = x.as_f64() {
                *x = json!(-value);
            }
        }
    }
    moved
}

/// The color that the design shows a body with, when it states one.
fn shown_color(body: &Value) -> Option<[u8; 3]> {
    let channels: Vec<u8> = arr_of(body, "color")
        .iter()
        .filter_map(Value::as_f64)
        .filter(|value| (0.0..=255.0).contains(value) && value.fract() == 0.0)
        .map(|value| value as u8)
        .collect();
    <[u8; 3]>::try_from(channels).ok()
}

/// One record of a STEP file.
struct StepRecord {
    /// Where it stands in the text, from its `#` through its semicolon.
    at: std::ops::Range<usize>,
    number: String,
    /// What follows `=`, without spaces and quoted names.
    body: String,
}

/// The numbered records of a STEP file, in the order of the text.
fn step_records(text: &str) -> Vec<StepRecord> {
    // Records end at a semicolon outside quotes; quoted names are dropped on the way.
    let mut records = Vec::new();
    let mut record = String::new();
    let mut start = None;
    let mut quoted = false;
    for (index, c) in text.char_indices() {
        if start.is_none() && !c.is_whitespace() {
            start = Some(index);
        }
        match c {
            '\'' => quoted = !quoted,
            _ if quoted || c.is_whitespace() => {}
            ';' => {
                if let Some((number, body)) = record
                    .strip_prefix('#')
                    .and_then(|record| record.split_once('='))
                {
                    records.push(StepRecord {
                        at: start.unwrap_or(index)..index + 1,
                        number: number.to_string(),
                        body: body.to_string(),
                    });
                }
                record.clear();
                start = None;
            }
            _ => record.push(c),
        }
    }
    records
}

/// The numbers of the records that a record refers to, in order.
fn references(record: &str) -> Vec<String> {
    record
        .split('#')
        .skip(1)
        .map(|part| part.chars().take_while(char::is_ascii_digit).collect())
        .collect()
}

fn is_solid(record: &str) -> bool {
    record.starts_with("MANIFOLD_SOLID_BREP(") || record.starts_with("BREP_WITH_VOIDS(")
}

/// The item that a styled item gives its styles to, and how many references follow the styles:
/// an overriding item names the item it styles before the styled item that it overrides.
fn styled_target(record: &str) -> Option<(String, usize)> {
    let after = if record.starts_with("STYLED_ITEM(") {
        1
    } else if record.starts_with("OVER_RIDING_STYLED_ITEM(") {
        2
    } else {
        return None;
    };
    let mut named = references(record);
    named.truncate(named.len().checked_sub(after - 1)?);
    Some((named.pop()?, after))
}

/// The number of the first color record behind the styles of a styled item.
fn style_color(records: &HashMap<&str, &str>, record: &str, after: usize) -> Option<String> {
    let mut queue = references(record);
    queue.truncate(queue.len().checked_sub(after)?);
    let mut seen = HashSet::new();
    while let Some(number) = queue.pop() {
        let Some(inside) = records.get(number.as_str()) else {
            continue;
        };
        if inside.starts_with("COLOUR_RGB(") {
            return Some(number);
        }
        if seen.insert(number) {
            queue.extend(references(inside));
        }
    }
    None
}

/// Add the records of a surface style that has the color of record `rgb`, see-through when an
/// opacity is given. They are numbered from `next`; the number of the assignment that a styled
/// item names is returned.
fn surface_style(added: &mut String, next: &mut u64, rgb: &str, opacity: Option<f64>) -> u64 {
    let mut number = || {
        *next += 1;
        *next - 1
    };
    let [fill_color, fill, surface_fill] = [number(), number(), number()];
    added.push_str(&format!(
        "#{fill_color}=FILL_AREA_STYLE_COLOUR('',#{rgb});\n\
         #{fill}=FILL_AREA_STYLE('',(#{fill_color}));\n\
         #{surface_fill}=SURFACE_STYLE_FILL_AREA(#{fill});\n"
    ));
    let mut elements = format!("#{surface_fill}");
    if let Some(opacity) = opacity {
        let [transparent, rendering] = [number(), number()];
        let transparency = format!("{:.15}", 1.0 - opacity);
        added.push_str(&format!(
            "#{transparent}=SURFACE_STYLE_TRANSPARENT({transparency});\n\
             #{rendering}=SURFACE_STYLE_RENDERING_WITH_PROPERTIES(.NORMAL_SHADING.,#{rgb},(#{transparent}));\n"
        ));
        elements.push_str(&format!(",#{rendering}"));
    }
    let [side, usage, style] = [number(), number(), number()];
    added.push_str(&format!(
        "#{side}=SURFACE_SIDE_STYLE('',({elements}));\n\
         #{usage}=SURFACE_STYLE_USAGE(.BOTH.,#{side});\n\
         #{style}=PRESENTATION_STYLE_ASSIGNMENT((#{usage}));\n"
    ));
    style
}

/// The STEP text with `color` on its solids and the colors of single faces left as they are.
/// With an opacity, the solids and the colored faces get it too. None for a file without
/// colored faces or without a solid.
fn recolor_solids(text: &str, color: [u8; 3], opacity: Option<f64>) -> Option<String> {
    let records = step_records(text);
    let bodies: HashMap<&str, &str> = records
        .iter()
        .map(|record| (record.number.as_str(), record.body.as_str()))
        .collect();
    let is_face = |number: &str| {
        bodies
            .get(number)
            .is_some_and(|body| body.starts_with("ADVANCED_FACE("))
    };
    let has_colored_faces = records
        .iter()
        .filter_map(|record| styled_target(&record.body))
        .any(|(number, _)| is_face(&number));
    let mut unstyled: Vec<&str> = records
        .iter()
        .filter(|record| is_solid(&record.body))
        .map(|record| record.number.as_str())
        .collect();
    if !has_colored_faces || unstyled.is_empty() {
        return None;
    }
    // Half the range is left free, so numbering the new records can't overflow.
    let last = records
        .iter()
        .filter_map(|record| record.number.parse::<u64>().ok())
        .max()
        .filter(|last| *last < u64::MAX / 2)?;
    let rgb = last + 1;
    let [r, g, b] = color.map(|channel| format!("{:.15}", f64::from(channel) / 255.0));
    let mut added = format!("#{rgb}=COLOUR_RGB('',{r},{g},{b});\n");
    let mut next = rgb + 1;
    let style = surface_style(&mut added, &mut next, &rgb.to_string(), opacity);
    let mut edits = Vec::new();
    // One see-through style for each color of a face, under the face's own color record.
    let mut face_styles: HashMap<String, u64> = HashMap::new();
    for record in &records {
        let Some((target, after)) = styled_target(&record.body) else {
            continue;
        };
        if bodies
            .get(target.as_str())
            .is_some_and(|body| is_solid(body))
        {
            // An overriding item of a solid keeps its style.
            if after != 1 {
                continue;
            }
            unstyled.retain(|number| *number != target);
            edits.push((
                record.at.clone(),
                format!("#{}=STYLED_ITEM('',(#{style}),#{target});", record.number),
            ));
        } else if opacity.is_some() && is_face(&target) {
            let Some(own) = style_color(&bodies, &record.body, after) else {
                continue;
            };
            let style = *face_styles
                .entry(own)
                .or_insert_with_key(|own| surface_style(&mut added, &mut next, own, opacity));
            let number = &record.number;
            let line = match references(&record.body).pop().filter(|_| after == 2) {
                Some(over) => {
                    format!("#{number}=OVER_RIDING_STYLED_ITEM('',(#{style}),#{target},#{over});")
                }
                None => format!("#{number}=STYLED_ITEM('',(#{style}),#{target});"),
            };
            edits.push((record.at.clone(), line));
        }
    }
    let mut new_items = String::new();
    for solid in &unstyled {
        let item = next;
        next += 1;
        added.push_str(&format!("#{item}=STYLED_ITEM('',(#{style}),#{solid});\n"));
        new_items.push_str(&format!("#{item},"));
    }
    // The file lists its styled items in one presentation record.
    let list = records.iter().find(|record| {
        record
            .body
            .starts_with("MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION(")
    });
    if let Some(list) = list.filter(|_| !new_items.is_empty()) {
        // The list is the first parenthesis that opens on a reference.
        if let Some(found) = text
            .get(list.at.clone())
            .and_then(|record| record.find("(#"))
        {
            let first = list.at.start + found + 1;
            edits.push((first..first, new_items));
        }
    }
    let end = text.rfind("ENDSEC;").unwrap_or(text.len());
    edits.push((end..end, added));
    edits.sort_by_key(|(at, _)| at.start);
    let mut out = String::with_capacity(text.len() + 1024);
    let mut done = 0;
    for (at, new) in edits {
        out.push_str(text.get(done..at.start)?);
        out.push_str(&new);
        done = at.end;
    }
    out.push_str(text.get(done..)?);
    Some(out)
}

/// The one color that a STEP file gives its solids, or none when it states none or several.
/// A color of some faces only is left out.
fn step_color(text: &str) -> Option<[u8; 3]> {
    let records: HashMap<String, String> = step_records(text)
        .into_iter()
        .map(|record| (record.number, record.body))
        .collect();
    let mut solid_colors = BTreeSet::new();
    let mut face_colors = BTreeSet::new();
    let mut styled_faces = HashSet::new();
    for record in records.values() {
        if !record.starts_with("STYLED_ITEM(") {
            continue;
        }
        let mut queue = references(record);
        // The styled shape comes last, after the styles.
        let Some(number) = queue.pop() else {
            continue;
        };
        let item = records.get(&number).map_or("", String::as_str);
        let colors = if is_solid(item) {
            &mut solid_colors
        } else if item.starts_with("ADVANCED_FACE(") {
            styled_faces.insert(number);
            &mut face_colors
        } else {
            continue;
        };
        let mut seen = HashSet::new();
        while let Some(number) = queue.pop() {
            let Some(inside) = records.get(&number) else {
                continue;
            };
            if !seen.insert(number) {
                continue;
            }
            if let Some(values) = inside.strip_prefix("COLOUR_RGB(") {
                let channels: Vec<u8> = values
                    .trim_end_matches(')')
                    .split(',')
                    .skip(1)
                    .filter_map(|value| value.parse::<f64>().ok())
                    .map(|value| (value.clamp(0.0, 1.0) * 255.0).round() as u8)
                    .collect();
                if let Ok(color) = <[u8; 3]>::try_from(channels) {
                    colors.insert(color);
                }
            }
            queue.extend(references(inside));
        }
    }
    // Face by face, the color is the body's only when every face has it.
    let faces = records
        .values()
        .filter(|record| record.starts_with("ADVANCED_FACE("))
        .count();
    let mut colors = if solid_colors.is_empty() && styled_faces.len() == faces {
        face_colors
    } else {
        solid_colors
    };
    colors.pop_first().filter(|_| colors.is_empty())
}

/// Turn every number in `v` into a float, so `40` and `40.0` compare equal.
pub fn normalize_numbers(v: &Value) -> Value {
    match v {
        Value::Number(n) => match n.as_f64().and_then(serde_json::Number::from_f64) {
            Some(f) => Value::Number(f),
            None => v.clone(),
        },
        Value::Array(a) => Value::Array(a.iter().map(normalize_numbers).collect()),
        Value::Object(o) => Value::Object(
            o.iter()
                .map(|(k, x)| (k.clone(), normalize_numbers(x)))
                .collect(),
        ),
        other => other.clone(),
    }
}

#[cfg(test)]
mod refusal_tests {
    use super::*;

    fn mesh_part() -> Value {
        json!({"schema":MODEL_SCHEMA,"timeline":[{"kind":"base_mesh", "name":"Mesh",
            "body_name":"Mesh", "obj_text":"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"}],
            "bodies":[{"name":"Mesh","kind":"mesh","visible":false}]})
    }

    #[test]
    fn hidden_mesh_is_named_and_hidden() {
        let emitted = emit(&mesh_part()).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        assert!(emitted.infos.is_empty());
        assert_eq!(emitted.named_bodies, vec!["Mesh"]);
        assert!(emitted.sidecars[0].text.starts_with("o Mesh\n"));
        assert!(arr_of(&emitted.script, "commands")
            .iter()
            .any(|c| c["command"] == "browser.visibility"
                && c["params"]["items"] == json!(["Mesh"])
                && c["params"]["visible"] == false));
        assert!(arr_of(&emitted.script, "commands")
            .iter()
            .any(|c| c["command"] == "file.insert_mesh"));
    }

    #[test]
    fn a_split_in_a_component_renames_the_piece_that_solidcraft_made() {
        let rename =
            |body: &str, name: &str| cmd("body.rename", json!({"body": body, "name": name}));
        let split = |body: &str| cmd("solid.split_body", json!({"body": body}));
        let commands = [
            cmd(
                "solid.extrude",
                json!({"name": "Extrude1", "body_name": "Block"}),
            ),
            split("Block"),
            rename("Block", "__split_1_0"),
            rename("Block (1)", "__split_1_1"),
            rename("__split_1_0", "Block"),
            rename("__split_1_1", "Block (1)"),
            cmd("solid.remove", json!({"bodies": ["Block (1)"]})),
        ];
        let got = qualify_commands(&commands, 2, "Part", &BTreeMap::new());
        assert_eq!(got[1]["params"]["body"], "Block (Part)");
        // The piece as SolidCraft named it, then the final name, qualified like any other.
        assert_eq!(got[3]["params"]["body"], "Block (Part) (1)");
        assert_eq!(got[5]["params"]["name"], "Block (1) (Part)");
        assert_eq!(got[6]["params"]["bodies"], json!(["Block (1) (Part)"]));

        // Without a rename, a later step still finds the second piece.
        let kept = [commands[0].clone(), split("Block"), commands[6].clone()];
        let got = qualify_commands(&kept, 2, "Part", &BTreeMap::new());
        assert_eq!(got[2]["params"]["bodies"], json!(["Block (Part) (1)"]));

        // Once that piece is removed, a later body with its name is that later body.
        let mut later = kept.to_vec();
        later.push(cmd(
            "solid.extrude",
            json!({"name": "Extrude2", "body_name": "Block (1)"}),
        ));
        later.push(commands[6].clone());
        let got = qualify_commands(&later, 2, "Part", &BTreeMap::new());
        assert_eq!(got[2]["params"]["bodies"], json!(["Block (Part) (1)"]));
        assert_eq!(got[3]["params"]["body_name"], "Block (1) (Part)");
        assert_eq!(got[4]["params"]["bodies"], json!(["Block (1) (Part)"]));
    }

    #[test]
    fn a_path_through_a_renamed_sketch_follows_its_new_name() {
        let commands = [
            cmd("sketch.create3d", json!({"name": "Rail"})),
            cmd(
                "solid.sweep",
                json!({"name": "Sweep1", "path": [{"curve": "Rail", "sketch": "Rail"}]}),
            ),
            cmd("file.insert_step", json!({"name": "Other", "path": "Rail"})),
        ];
        let got = qualify_commands(&commands, 2, "Part", &BTreeMap::new());
        assert_eq!(got[0]["params"]["name"], "Rail (Part)");
        // Curve ids and files keep their names.
        assert_eq!(
            got[1]["params"]["path"],
            json!([{"curve": "Rail", "sketch": "Rail (Part)"}])
        );
        assert_eq!(got[2]["params"]["path"], "Rail");
    }

    #[test]
    fn a_name_that_a_parameter_shares_means_the_parameter_only_in_a_size() {
        let commands = [
            cmd(
                "parameters.add",
                json!({"name": "wall", "expression": "4 mm"}),
            ),
            cmd(
                "parameters.add",
                json!({"name": "rim", "expression": "wall / 2"}),
            ),
            cmd("sketch.create", json!({"name": "wall", "offset": "wall"})),
            cmd(
                "solid.extrude",
                json!({"name": "Raise", "sketch": "wall", "distance": "wall", "distance2": "rim + wall",
                    "body_name": "rim"}),
            ),
            cmd(
                "solid.fillet",
                json!({"name": "Round", "body": "rim", "edge_radii": ["rim", 1.0]}),
            ),
        ];
        let shared = BTreeMap::from(
            [("wall", "wall"), ("rim", "rim_Lid")].map(|(a, b)| (a.to_string(), b.to_string())),
        );
        let got = qualify_commands(&commands, 7, "Part", &shared);
        let params: Vec<&Value> = got.iter().map(|command| &command["params"]).collect();
        assert_eq!(*params[0], json!({"name": "wall", "expression": "4 mm"}));
        assert_eq!(
            *params[1],
            json!({"name": "rim_Lid", "expression": "wall / 2"})
        );
        assert_eq!(
            *params[2],
            json!({"name": "wall__component_7", "offset": "wall"})
        );
        assert_eq!(
            *params[3],
            json!({"name": "Raise (Part)", "sketch": "wall__component_7", "distance": "wall",
                "distance2": "rim_Lid + wall", "body_name": "rim__component_7"})
        );
        assert_eq!(
            *params[4],
            json!({"name": "Round (Part)", "body": "rim__component_7", "edge_radii": ["rim_Lid", 1.0]})
        );
    }

    #[test]
    fn assembly_mesh_label_matches_qualified_visibility() {
        let model = json!({"schema":MODEL_SCHEMA,"assembly":{"documents":{"part":mesh_part()},
            "occurrences":[{"name":"Placed", "document":"part", "visible":true, "grounded":true,
                "matrix_mm":[1,0,0,0,0,1,0,0,0,0,1,0]}]}});
        let emitted = emit(&model).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        assert!(emitted.infos.is_empty(), "{:?}", emitted.infos);
        let sidecar = &emitted.sidecars[0];
        assert!(sidecar.path.starts_with("document-1/mesh-"));
        assert!(sidecar
            .text
            .starts_with(&format!("o {}\n", sidecar.body_name)));
        assert!(arr_of(&emitted.script, "commands")
            .iter()
            .any(|c| c["command"] == "browser.visibility"
                && c["params"]["items"] == json!([sidecar.body_name])));
    }

    #[test]
    fn relationship_refusals_and_bad_joints_do_not_abort() {
        let model = json!({"schema": MODEL_SCHEMA, "assembly": {
            "documents": {}, "occurrences": [],
            "refusals": ["Component A/item: unavailable", "Component B/item: unreadable"],
            "joints": [{"name": "broken", "type": "unknown"}]
        }});
        let result = emit(&model).unwrap();
        assert_eq!(result.warnings.len(), 3);
        assert!(result.warnings.iter().any(|note| note.contains("broken")));
    }

    #[test]
    fn referenced_refusals_keep_sidecars_and_other_part_history() {
        let base: Value =
            serde_json::from_str(include_str!("../../../tests/models/base_step.json")).unwrap();
        let mut refused = base.clone();
        refused["warnings"] = json!(["Info: stored result"]);
        refused["timeline"].as_array_mut().unwrap().push(json!({
            "kind":"unsupported", "name":"Unreadable feature", "reason":"selection unavailable"
        }));
        let placement = |document: &str| {
            json!({
                "name":document, "document":document,
                "matrix_mm":[1,0,0,0,0,1,0,0,0,0,1,0], "grounded":false, "visible":true
            })
        };
        let mut copy = placement("first");
        copy["name"] = json!("first copy");
        let model = json!({"schema":MODEL_SCHEMA, "assembly":{
            "documents":{"first":refused, "second":base},
            "occurrences":[placement("first"),placement("second"),copy],
            "refusals":[]
        }});
        let result = emit(&model).unwrap_or_else(|error| panic!("emit refused: {error}"));
        assert_eq!(result.sidecars.len(), 2);
        assert_eq!(result.sidecars[0].path, "document-1/base-0-0.step");
        assert_eq!(result.sidecars[1].path, "document-2/base-0-0.step");
        assert!(result
            .infos
            .iter()
            .any(|note| note == "Info: stored result"));
        assert_eq!(result.warnings.len(), 1);
        assert!(result.warnings[0].contains("first: unsupported Unreadable feature"));
        let commands = arr_of(&result.script, "commands");
        for sidecar in &result.sidecars {
            let imported = commands
                .iter()
                .position(|c| {
                    c["command"] == "file.insert_step" && c["params"]["path"] == sidecar.path
                })
                .unwrap();
            assert!(sidecar
                .text
                .contains(&format!("MANIFOLD_SOLID_BREP('{}',", sidecar.body_name)));
            assert_eq!(commands[imported + 1]["command"], "component.move_features");
            assert_eq!(
                commands[imported + 1]["params"]["features"],
                json!([commands[imported]["params"]["name"]])
            );
            assert_ne!(commands[imported + 1]["params"]["component"], "root");
        }
        let source = arr_of(&model["assembly"]["documents"]["second"], "timeline");
        assert_eq!(source.len(), 1);
        let (standalone, _) = emit_steps(&model["assembly"]["documents"]["second"]).unwrap();
        let component = commands
            .iter()
            .filter(|c| c["command"] == "component.create")
            .nth(1)
            .unwrap()["params"]["name"]
            .as_str()
            .unwrap();
        let mut expected = qualify_commands(
            arr_of(&standalone.script, "commands"),
            2,
            component,
            &BTreeMap::new(),
        );
        for command in &mut expected {
            match command["command"].as_str().unwrap() {
                "file.insert_step" => command["params"]["path"] = json!("document-2/base-0-0.step"),
                "component.move_bodies" | "component.activate" => {
                    command["params"]["component"] = json!(component)
                }
                _ => {}
            }
        }
        move_whole_files(&mut expected, &result.sidecars[1..]);
        assert!(commands
            .windows(expected.len())
            .any(|window| window == expected));
        assert_eq!(
            commands
                .iter()
                .filter(|c| c["command"] == "occurrence.copy")
                .count(),
            1
        );
    }

    /// The stored shape of the base STEP model, as the exporter adds it to a part.
    fn stored_shape() -> Value {
        let base: Value =
            serde_json::from_str(include_str!("../../../tests/models/base_step.json")).unwrap();
        base["timeline"][0].clone()
    }

    fn refused_part(document: &str, linked: bool) -> Value {
        json!({"schema": MODEL_SCHEMA, "source":{"document":document,"linked":linked},
            "stored": stored_shape(), "bodies":[{"name":"Seed"}], "timeline":[
                {"kind":"unsupported","name":"A","fusion_type":"LoftFeature","reason":"no loft"},
                {"kind":"unsupported","name":"B","reason":"no other"}]})
    }

    #[test]
    fn a_refused_step_gives_the_stored_shape_with_one_warning() {
        let emitted = emit(&refused_part("Block", false)).unwrap();
        assert_eq!(emitted.sidecars.len(), 1);
        assert_eq!(emitted.sidecars[0].body_name, "Seed");
        assert_eq!(emitted.named_bodies, ["Seed"]);
        assert_eq!(
            emitted.warnings,
            ["Block: kept as stored shape: unsupported A: A: LoftFeature: no loft"]
        );
        assert_eq!(emitted.stored.len(), 1);
        assert_eq!(emitted.stored[0].key, SINGLE_PART);
        let mut without = refused_part("Block", false);
        without.as_object_mut().unwrap().remove("stored");
        let emitted = emit(&without).unwrap();
        assert!(emitted.sidecars.is_empty() && emitted.stored.is_empty());
        assert_eq!(emitted.warnings.len(), 2);
    }

    #[test]
    fn a_stored_shape_without_body_rows_shows_the_look_it_carries() {
        let mut part = json!({"schema": MODEL_SCHEMA, "source":{"document":"Block"},
            "stored": stored_shape(), "bodies":[], "timeline":[]});
        part["stored"]["step_bodies"][0]["color"] = json!([0, 200, 0]);
        part["stored"]["step_bodies"][0]["opacity"] = json!(0.3);
        let forced = BTreeMap::from([(SINGLE_PART.to_string(), "asked for".to_string())]);
        let looks = |part: &Value| {
            let emitted = emit_with(part, &forced).unwrap();
            appearances(arr_of(&emitted.script, "commands"))
        };
        assert_eq!(
            looks(&part),
            [json!({"bodies":["Seed"],"color":[0, 200, 0],"opacity":0.3})]
        );
        // The body's own row wins over what the stored shape carries.
        part["bodies"] = json!([{"name":"Seed","color":[10, 10, 10]}]);
        assert_eq!(
            looks(&part),
            [json!({"bodies":["Seed"],"color":[10, 10, 10]})]
        );
    }

    #[test]
    fn a_stored_shape_waits_until_it_is_needed_or_asked_for() {
        let part = json!({"schema": MODEL_SCHEMA, "source":{"document":"Block"},
            "stored": stored_shape(), "bodies":[], "timeline":[]});
        assert!(emit(&part).unwrap().sidecars.is_empty());
        let forced = BTreeMap::from([(SINGLE_PART.to_string(), "asked for".to_string())]);
        let emitted = emit_with(&part, &forced).unwrap();
        assert_eq!(emitted.sidecars.len(), 1);
        assert_eq!(emitted.warnings, ["Block: kept as stored shape: asked for"]);
    }

    #[test]
    fn a_linked_part_in_an_assembly_keeps_its_stored_shape() {
        let place = |name: &str| json!({"name":name,"document":"c1","suppressed":false,"grounded":false,"visible":true,"matrix_mm":[1,0,0,0,0,1,0,0,0,0,1,0]});
        let model = json!({"schema": MODEL_SCHEMA, "bodies":[], "timeline":[], "assembly":{
            "documents":{"c1": refused_part("Block", true)},
            "occurrences":[place("Block:1"), place("Block:2")], "refusals":[]}});
        let emitted = emit(&model).unwrap();
        assert_eq!(
            emitted.warnings,
            ["Block: kept as stored shape: unsupported A: A: LoftFeature: no loft"]
        );
        assert_eq!(emitted.sidecars.len(), 1);
        assert_eq!(emitted.sidecars[0].path, "document-1/base-0-0.step");
        assert_eq!(emitted.sidecars[0].body_name, "Seed (Block)");
        assert_eq!(emitted.stored[0].key, "c1");
        assert_eq!(resolve_part(&model, "c1").unwrap(), "c1");
        assert_eq!(resolve_part(&model, "Block").unwrap(), "c1");
        assert!(resolve_part(&model, "Other").is_err());
    }

    /// A STEP file in the shape Fusion writes: one styled solid with a second style that no
    /// styled item uses, and a color of one face.
    fn styled_step(name: &str) -> String {
        format!(
            "#1=MANIFOLD_SOLID_BREP('{name}',#9);\n\
             #2=STYLED_ITEM('',(#3),#1);\n\
             #3=PRESENTATION_STYLE_ASSIGNMENT((#4));\n\
             #4=SURFACE_STYLE_FILL_AREA(#5);\n\
             #5=COLOUR_RGB('Opaque(40,80,120); #1',0.156862745098039,0.313725490196078,\n0.470588235294118);\n\
             #6=COLOUR_RGB('Steel',0.5,0.5,0.5);\n\
             #7=OVER_RIDING_STYLED_ITEM('',(#6),#8,#2);\n"
        )
    }

    /// [`styled_step`] with the face that it colors, listed as Fusion writes a STEP file.
    fn faced_step(name: &str) -> String {
        format!(
            "{}#8=ADVANCED_FACE('',(),#9,.T.);\nENDSEC;\n",
            styled_step(name)
        )
    }

    fn painted_part_of(opacity: Option<f64>, text: String) -> Value {
        let mut part = painted_part(opacity);
        part["stored"]["step_bodies"] = json!([{"name":"Body1","step_text":text}]);
        part
    }

    #[test]
    fn a_see_through_stored_shape_keeps_the_colors_of_its_faces() {
        let forced = BTreeMap::from([(SINGLE_PART.to_string(), "asked for".to_string())]);
        let part = painted_part_of(Some(0.3), faced_step("Body1"));
        let emitted = emit_with(&part, &forced).unwrap();
        // An assigned appearance would replace the face's color.
        assert!(appearances(arr_of(&emitted.script, "commands")).is_empty());
        let text = &emitted.sidecars[0].text;
        // Records 9 to 17 are the color and see-through style of the solid, 18 to 25 that of
        // the face, under the face's own color record.
        assert!(text.contains("#2=STYLED_ITEM('',(#17),#1);"));
        assert!(text.contains("#7=OVER_RIDING_STYLED_ITEM('',(#25),#8,#2);"));
        assert!(text.contains("#18=FILL_AREA_STYLE_COLOUR('',#6);"));
        assert!(text.contains("#13=SURFACE_STYLE_TRANSPARENT(0.700000000000000);"));
        assert!(text.contains("#21=SURFACE_STYLE_TRANSPARENT(0.700000000000000);"));
        assert!(text
            .contains("#14=SURFACE_STYLE_RENDERING_WITH_PROPERTIES(.NORMAL_SHADING.,#9,(#13));"));
        assert!(text.contains("#15=SURFACE_SIDE_STYLE('',(#12,#14));"));
        assert_eq!(step_color(text), Some([40, 80, 120]));
        // An opaque one needs nothing: its STEP text already has that color.
        let part = painted_part_of(None, faced_step("Body1"));
        let emitted = emit_with(&part, &forced).unwrap();
        assert!(appearances(arr_of(&emitted.script, "commands")).is_empty());
        assert!(!emitted.sidecars[0].text.contains("TRANSPARENT"));
    }

    #[test]
    fn an_opaque_stored_shape_keeps_overriding_face_colors_under_another_color() {
        let forced = BTreeMap::from([(SINGLE_PART.to_string(), "asked for".to_string())]);
        let mut part = painted_part_of(None, faced_step("Body1"));
        part["bodies"][0]["color"] = json!([10, 10, 10]);
        let emitted = emit_with(&part, &forced).unwrap();
        assert!(appearances(arr_of(&emitted.script, "commands")).is_empty());
        let text = &emitted.sidecars[0].text;
        assert_eq!(step_color(text), Some([10, 10, 10]));
        assert!(text.contains("#7=OVER_RIDING_STYLED_ITEM('',(#6),#8,#2);"));
    }

    fn appearances(commands: &[Value]) -> Vec<Value> {
        commands
            .iter()
            .filter(|command| command["command"] == "appearance.assign")
            .map(|command| command["params"].clone())
            .collect()
    }

    fn painted_part(opacity: Option<f64>) -> Value {
        let mut part: Value =
            serde_json::from_str(include_str!("../../../tests/models/box.json")).unwrap();
        part["timeline"][1]["body_name"] = json!("Body1");
        part["stored"] = stored_shape();
        part["stored"]["step_bodies"] = json!([{"name":"Body1","step_text":styled_step("Body1")}]);
        if let Some(opacity) = opacity {
            part["bodies"][0]["opacity"] = json!(opacity);
        }
        part
    }

    #[test]
    fn a_color_of_every_face_is_the_color_of_the_body() {
        let text = "#1=ADVANCED_FACE('',(),#8,.T.);\n#2=STYLED_ITEM('',(#3),#1);\n\
                    #3=COLOUR_RGB('a',1.,0.,0.);\n";
        assert_eq!(step_color(text), Some([255, 0, 0]));
        let partly = format!("{text}#4=ADVANCED_FACE('',(),#8,.T.);\n");
        assert_eq!(step_color(&partly), None);
    }

    #[test]
    fn a_rebuilt_body_takes_the_color_and_opacity_of_the_design() {
        let commands = |part: &Value| appearances(arr_of(&emit(part).unwrap().script, "commands"));
        assert_eq!(
            commands(&painted_part(None)),
            [json!({"bodies":["Body1"],"color":[40,80,120]})]
        );
        assert_eq!(
            commands(&painted_part(Some(0.3))),
            [json!({"bodies":["Body1"],"color":[40,80,120],"opacity":0.3})]
        );
        let mut plain = painted_part(Some(0.3));
        plain.as_object_mut().unwrap().remove("stored");
        assert_eq!(
            commands(&plain),
            [json!({"bodies":["Body1"],"color":PLAIN_COLOR,"opacity":0.3})]
        );
        plain["bodies"][0]
            .as_object_mut()
            .unwrap()
            .remove("opacity");
        assert!(commands(&plain).is_empty());
    }

    #[test]
    fn the_color_the_design_shows_wins_over_the_one_in_the_step_text() {
        let commands = |part: &Value| appearances(arr_of(&emit(part).unwrap().script, "commands"));
        let mut part = painted_part(None);
        part["bodies"][0]["color"] = json!([10, 10, 10]);
        assert_eq!(
            commands(&part),
            [json!({"bodies":["Body1"],"color":[10,10,10]})]
        );
        let forced = BTreeMap::from([(SINGLE_PART.to_string(), "asked for".to_string())]);
        let stored = emit_with(&part, &forced).unwrap();
        assert_eq!(
            appearances(arr_of(&stored.script, "commands")),
            [json!({"bodies":["Body1"],"color":[10,10,10]})]
        );
        // The color the STEP text already has needs no command.
        part["bodies"][0]["color"] = json!([40, 80, 120]);
        let stored = emit_with(&part, &forced).unwrap();
        assert!(appearances(arr_of(&stored.script, "commands")).is_empty());
    }

    #[test]
    fn colored_faces_stay_when_the_solid_gets_another_color() {
        let text = "#1=MANIFOLD_SOLID_BREP('a',#9);\n#2=ADVANCED_FACE('',(),#9,.T.);\n\
                    #3=STYLED_ITEM('',(#4),#1);\n#4=COLOUR_RGB('',0.5,0.5,0.5);\n\
                    #5=STYLED_ITEM('',(#6),#2);\n#6=COLOUR_RGB('',1.,0.,0.);\nENDSEC;\n";
        let painted = recolor_solids(text, [10, 20, 30], None).unwrap();
        assert_eq!(step_color(&painted), Some([10, 20, 30]));
        assert!(painted.contains("#5=STYLED_ITEM('',(#6),#2);"));
        assert!(painted.ends_with("ENDSEC;\n"));
        // A solid without a color of its own gets a styled item, listed with the others.
        let bare = text.replace("#3=STYLED_ITEM('',(#4),#1);\n", "").replace(
            "ENDSEC;",
            "#8=MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',(#5),#9);\nENDSEC;",
        );
        let painted = recolor_solids(&bare, [10, 20, 30], None).unwrap();
        assert_eq!(step_color(&painted), Some([10, 20, 30]));
        assert!(painted.contains("REPRESENTATION('',(#16,#5),#9);"));
        // Without colored faces, the assigned appearance does it.
        assert_eq!(recolor_solids(&styled_step("a"), [10, 20, 30], None), None);
    }

    #[test]
    fn a_see_through_stored_shape_stays_see_through_wherever_it_is_placed() {
        let forced = BTreeMap::from([(SINGLE_PART.to_string(), "asked for".to_string())]);
        let emitted = emit_with(&painted_part(None), &forced).unwrap();
        // Its STEP text brings the color.
        assert!(appearances(arr_of(&emitted.script, "commands")).is_empty());
        let emitted = emit_with(&painted_part(Some(0.3)), &forced).unwrap();
        assert_eq!(
            appearances(arr_of(&emitted.script, "commands")),
            [json!({"bodies":["Body1"],"color":[40,80,120],"opacity":0.3})]
        );

        let place = |name: &str, x: i32| json!({"name":name,"document":"c1","suppressed":false,"grounded":false,"visible":true,"matrix_mm":[x,0,0,0,0,1,0,0,0,0,1,0]});
        let mut part = painted_part(Some(0.3));
        part["source"]["document"] = json!("Door");
        let model = json!({"schema": MODEL_SCHEMA, "bodies":[], "timeline":[], "assembly":{
            "documents":{"c1": part},
            "occurrences":[place("Door:1", 1), place("Door:2", 1), place("Door:3", -1)],
            "refusals":[]}});
        let Emitted {
            script,
            part_of_component,
            ..
        } = emit(&model).unwrap();
        let both = [("Door", "c1"), ("Door (mirrored)", "c1")];
        assert_eq!(
            part_of_component,
            both.map(|(component, part)| (component.to_string(), part.to_string()))
                .into()
        );
        let commands = arr_of(&script, "commands");
        // Once for the part and once for its mirrored copy, each before any mirroring.
        assert_eq!(
            appearances(commands),
            [
                json!({"bodies":["Body1 (Door)"],"color":[40,80,120],"opacity":0.3}),
                json!({"bodies":["Body1 (Door (mirrored))"],"color":[40,80,120],"opacity":0.3}),
            ]
        );
    }

    fn face_colored(mut part: Value) -> Value {
        part["bodies"][0]["face_colors"] = json!([
            {"color":[250,250,250],"points_mm":[[5.0,6.0,7.0],[8.0,9.0,10.0]]},
            {"color":[200,0,0],"opacity":0.3,"points_mm":[[1.0,2.0,3.0]]}
        ]);
        part
    }

    fn face_commands() -> [Value; 2] {
        [
            json!({"body":"Body1","faces":[[5.0,6.0,7.0],[8.0,9.0,10.0]],"color":[250,250,250]}),
            json!({"body":"Body1","faces":[[1.0,2.0,3.0]],"color":[200,0,0],"opacity":0.3}),
        ]
    }

    #[test]
    fn face_colors_follow_the_color_of_the_body() {
        let forced = BTreeMap::from([(SINGLE_PART.to_string(), "asked for".to_string())]);
        let [white, red] = face_commands();
        let part = face_colored(painted_part(None));
        let rebuilt = emit(&part).unwrap();
        assert!(rebuilt.stored.is_empty());
        assert_eq!(
            appearances(arr_of(&rebuilt.script, "commands")),
            [
                json!({"bodies":["Body1"],"color":[40,80,120]}),
                white.clone(),
                red.clone()
            ]
        );
        // The STEP text of a stored shape already has the color of the body.
        let stored = emit_with(&part, &forced).unwrap();
        assert_eq!(
            appearances(arr_of(&stored.script, "commands")),
            [white, red]
        );
    }

    #[test]
    fn a_model_without_face_colors_is_written_as_before() {
        let part = painted_part(Some(0.3));
        let plain = emit(&part).unwrap();
        assert_eq!(
            appearances(arr_of(&plain.script, "commands")),
            [json!({"bodies":["Body1"],"color":[40,80,120],"opacity":0.3})]
        );
        let mut empty = part.clone();
        empty["bodies"][0]["face_colors"] = json!([]);
        let empty = emit(&empty).unwrap();
        assert_eq!(empty.script, plain.script);
        assert_eq!(empty.infos, plain.infos);
        // Face colors only add their own commands.
        let colored = emit(&face_colored(part)).unwrap();
        let others: Vec<&Value> = arr_of(&colored.script, "commands")
            .iter()
            .filter(|command| {
                command["command"] != "appearance.assign"
                    || command["params"].get("faces").is_none()
            })
            .collect();
        assert_eq!(
            others,
            arr_of(&plain.script, "commands").iter().collect::<Vec<_>>()
        );
    }

    #[test]
    fn face_colors_of_a_body_without_a_name_are_noted() {
        let mut part = face_colored(painted_part(None));
        part["bodies"][0]["name"] = json!("Elsewhere");
        let emitted = emit(&part).unwrap();
        assert!(appearances(arr_of(&emitted.script, "commands"))
            .iter()
            .all(|params| params.get("faces").is_none()));
        assert!(emitted.infos.contains(
            &"Elsewhere: the colors of single faces are not exported: the script has no name for it"
                .to_string()
        ));
    }

    #[test]
    fn face_colors_of_a_mirrored_part_are_mirrored_with_it() {
        let place = json!({"name":"Door:1","document":"c1","suppressed":false,"grounded":false,"visible":true,"matrix_mm":[-1,0,0,0,0,1,0,0,0,0,1,0]});
        let mut part = face_colored(painted_part(None));
        part["source"]["document"] = json!("Door");
        let model = json!({"schema": MODEL_SCHEMA, "bodies":[], "timeline":[], "assembly":{
            "documents":{"c1": part}, "occurrences":[place], "refusals":[]}});
        let script = emit(&model).unwrap().script;
        let commands = arr_of(&script, "commands");
        let mirror = commands
            .iter()
            .position(|command| command["command"] == "solid.mirror")
            .unwrap();
        let faces: Vec<(usize, &Value)> = commands
            .iter()
            .enumerate()
            .filter(|(_, command)| {
                command["params"].get("faces").is_some()
                    && command["command"] == "appearance.assign"
            })
            .collect();
        assert_eq!(faces.len(), 2);
        assert!(faces.iter().all(|(at, _)| *at > mirror));
        assert_eq!(
            faces[1].1["params"],
            json!({"body":"Body1 (Door (mirrored))","faces":[[-1.0,2.0,3.0]],"color":[200,0,0],"opacity":0.3})
        );
    }

    #[test]
    fn unreadable_linked_part_keeps_other_occurrences() {
        let placement = |name: &str, document: &str| {
            json!({
                "name":name, "document":document, "matrix_mm":[1,0,0,0,0,1,0,0,0,0,1,0],
                "grounded":false, "visible":true
            })
        };
        let model = json!({"schema": MODEL_SCHEMA, "assembly":{
            "documents":{
                "bad":{"schema": MODEL_SCHEMA, "source":{"document":"Block","linked":true},
                    "timeline":[{"kind":"unsupported","name":"Broken","reason":"unreadable"}]},
                "good":{"schema": MODEL_SCHEMA, "source":{"document":"Other"},"timeline":[]}
            },
            "occurrences":[placement("block:1","bad"),placement("other:1","good")],
            "refusals":[]
        }});
        let result = emit(&model).unwrap();
        assert_eq!(result.warnings, vec![
            "Block is linked from another design and one of its features could not be read; it is left empty"]);
        assert_eq!(
            arr_of(&result.script, "commands")
                .iter()
                .filter(|command| command["command"] == "component.create")
                .count(),
            2
        );
    }

    #[test]
    fn components_of_parts_with_the_same_name_state_their_part() {
        let placement = |name: &str, document: &str| {
            json!({
                "name":name, "document":document, "matrix_mm":[1,0,0,0,0,1,0,0,0,0,1,0],
                "grounded":false, "visible":true
            })
        };
        let part = json!({"schema": MODEL_SCHEMA, "source":{"document":"Block"}, "timeline":[]});
        let model = json!({"schema": MODEL_SCHEMA, "assembly":{
            "documents":{"c1":part, "c2":part},
            "occurrences":[placement("a:1","c2"),placement("b:1","c1"),placement("a:2","c2")],
            "refusals":[]
        }});
        let stated = emit(&model).unwrap().part_of_component;
        assert_eq!(stated.len(), 2);
        assert_eq!(stated["Block"], "c2");
        assert_eq!(stated["Block (2)"], "c1");
    }

    #[test]
    fn a_copy_where_the_body_stands_is_a_move_that_copies() {
        let row = json!({"bodies": ["Body1"], "body_name": "Body2", "count1": 2, "dir1": [1, 0, 0],
            "distance1": "count_spacing", "join": false, "name": "Copy", "spacing1": 0.0});
        let copy = copy_in_place(&row).unwrap();
        assert_eq!(copy["command"], "solid.move");
        assert_eq!(copy["params"]["copy"], true);
        assert_eq!(copy["params"]["bodies"], json!(["Body1"]));
        assert_eq!(copy["params"]["body_names"], json!(["Body2"]));
        assert_eq!(copy["params"]["name"], "Copy");
        for (key, other) in [
            ("spacing1", json!(5)),
            ("count1", json!(3)),
            ("join", json!(true)),
            ("count2", json!(2)),
        ] {
            let mut row = row.clone();
            row[key] = other;
            assert!(copy_in_place(&row).is_none(), "{key}");
        }
    }

    #[test]
    fn a_shell_without_an_opened_face_names_its_body() {
        let mut item = json!({"name":"Shell1", "thickness_mm":2, "direction":"inside", "faces":[]});
        assert!(emit_shell(&item, false, &mut Vec::new()).is_err());
        assert!(emit_shell(&item, true, &mut Vec::new()).is_ok());
        item["body"] = json!("Body1");
        let mut commands = Vec::new();
        emit_shell(&item, false, &mut commands).unwrap();
        assert_eq!(
            commands,
            vec![cmd(
                "solid.shell",
                json!({
                    "name":"Shell1", "thickness":2.0, "direction":"inside", "faces":[],
                    "tangent_chain":false, "body":"Body1"
                })
            )]
        );
    }

    #[test]
    fn a_chamfer_names_its_body_when_the_model_does() {
        let item = json!({"name":"Chamfer1", "distance_mm":2, "edges":[[1,2,3]], "body":"Body2"});
        let mut commands = Vec::new();
        emit_chamfer(&item, &mut commands).unwrap();
        assert_eq!(commands[0]["params"]["body"], "Body2");
    }

    #[test]
    fn a_chamfer_takes_its_tangent_chain_only_when_the_model_says_so() {
        for (given, wanted) in [(None, false), (Some(false), false), (Some(true), true)] {
            let mut item = json!({"name":"Chamfer1", "distance_mm":2, "edges":[[1,2,3]]});
            if let Some(given) = given {
                item["tangent_chain"] = json!(given);
            }
            let mut commands = Vec::new();
            emit_chamfer(&item, &mut commands).unwrap();
            assert_eq!(commands[0]["params"]["tangent_chain"], wanted);
        }
    }

    #[test]
    fn opposite_reference_groups_are_cut_together_in_each_trial_reading() {
        for (size, key, value) in [
            ("distance2_mm", "distance2", 1.0),
            ("angle_deg", "angle", 30.0),
        ] {
            for chain in [true, false] {
                for flip in [false, true] {
                    let mut item = json!({"name":"Chamfer1", "distance_mm":3,
                        "body":"Body1", "reference_flip":flip, "tangent_chain":chain,
                        "edges":[[20,30,10]], "opposite_edges":[[20,0,10]]});
                    item[size] = json!(value);
                    let mut commands = Vec::new();
                    emit_chamfer(&item, &mut commands).unwrap();
                    assert_eq!(commands.len(), 2);
                    for (i, command) in commands.iter().enumerate() {
                        assert_eq!(command["command"], "solid.chamfer");
                        assert_eq!(command["params"]["distance"], 3.0);
                        assert_eq!(command["params"][key], value);
                        assert_eq!(command["params"]["body"], "Body1");
                        assert_eq!(command["params"]["tangent_chain"], chain);
                        assert_eq!(command["params"]["flip"], if i == 0 { flip } else { !flip });
                    }
                    assert_eq!(commands[0]["params"]["name"], "Chamfer1");
                    assert_eq!(commands[1]["params"]["name"], "Chamfer1 (opposite)");
                    assert_eq!(commands[0]["params"]["edges"], item["edges"]);
                    assert_eq!(commands[1]["params"]["edges"], item["opposite_edges"]);
                }
            }
        }
    }

    #[test]
    fn opposite_reference_groups_require_two_sizes_and_complete_points() {
        let row = json!({"name":"Chamfer1", "distance_mm":3, "distance2_mm":1,
            "reference_flip":false, "edges":[[20,30,10]], "opposite_edges":[[20,0,10]]});
        for edges in [
            json!([]),
            json!([[20, 0]]),
            json!([[20, "zero", 10]]),
            json!(null),
        ] {
            let mut item = row.clone();
            item["opposite_edges"] = edges;
            let mut commands = Vec::new();
            assert!(emit_chamfer(&item, &mut commands).is_err());
            assert!(commands.is_empty());
        }
        let mut item = row;
        item.as_object_mut().unwrap().remove("distance2_mm");
        assert!(emit_chamfer(&item, &mut Vec::new()).is_err());
    }

    #[test]
    fn a_pattern_or_mirror_repeats_both_reference_groups() {
        let opposite = HashSet::from(["Chamfer1".to_string()]);
        assert_eq!(
            with_chamfer_cuts(&json!(["Boss", "Chamfer1"]), &HashSet::new(), &opposite),
            json!(["Boss", "Chamfer1", "Chamfer1 (opposite)"])
        );
    }

    #[test]
    fn chamfer_edges_with_opposite_first_faces_are_two_commands() {
        let mut commands = Vec::new();
        for (name, y, flip) in [("Chamfer1_s1", 30, false), ("Chamfer1_s2", 0, true)] {
            let item = json!({"name":name, "distance_mm":3, "distance2_mm":1,
                "reference_flip":flip, "edges":[[20,y,10]]});
            emit_chamfer(&item, &mut commands).unwrap();
        }
        assert_eq!(
            commands,
            [
                cmd(
                    "solid.chamfer",
                    json!({"name":"Chamfer1_s1", "edges":[[20,30,10]], "distance":3.0,
                        "tangent_chain":false, "distance2":1.0, "flip":false})
                ),
                cmd(
                    "solid.chamfer",
                    json!({"name":"Chamfer1_s2", "edges":[[20,0,10]], "distance":3.0,
                        "tangent_chain":false, "distance2":1.0, "flip":true})
                ),
            ]
        );
    }

    #[test]
    fn flat_corners_are_cut_off_before_the_edges() {
        let mut item = json!({"name":"Chamfer1", "distance_mm":3, "body":"Body1",
            "edges":[[17,0,20], [40,18,20], [40,0,7]], "flat_corners":[[40,0,20]]});
        let mut commands = Vec::new();
        emit_chamfer(&item, &mut commands).unwrap();
        assert_eq!(
            commands[0],
            cmd(
                "solid.vertex_chamfer",
                json!({"name":"Chamfer1 (corners)", "vertices":[[40,0,20]], "distance":6.0,
                    "body":"Body1"})
            )
        );
        assert_eq!(commands[1]["command"], "solid.chamfer");
        assert_eq!(commands[1]["params"]["distance"], json!(3.0));
        assert_eq!(commands.len(), 2);

        for (key, value) in [
            ("flat_corners", json!([])),
            ("flat_corners", json!([[40, 0]])),
            ("distance2_mm", json!(4)),
            ("body", Value::Null),
        ] {
            let mut wrong = item.clone();
            wrong[key] = value;
            wrong["reference_flip"] = json!(false);
            let mut commands = Vec::new();
            assert!(emit_chamfer(&wrong, &mut commands).is_err(), "{key}");
            assert!(commands.is_empty(), "{key}");
        }
        item.as_object_mut().unwrap().remove("flat_corners");
        commands.clear();
        emit_chamfer(&item, &mut commands).unwrap();
        assert_eq!(commands.len(), 1);
    }

    #[test]
    fn a_pattern_repeats_the_corner_cut_with_its_chamfer() {
        let cut = HashSet::from(["Chamfer1".to_string()]);
        assert_eq!(
            with_chamfer_cuts(&json!(["Boss", "Chamfer1"]), &cut, &HashSet::new()),
            json!(["Boss", "Chamfer1 (corners)", "Chamfer1"])
        );
        assert_eq!(
            with_chamfer_cuts(&json!(["Boss"]), &cut, &HashSet::new()),
            json!(["Boss"])
        );
    }

    #[test]
    fn fillet_refuses_partial_edge_sets_and_keeps_explicit_selection() {
        let mut item = json!({"name":"Round", "tangent_chain":false,
            "edge_sets":[{"radius_mm":2, "edges":[{"point":[1,2,3]}]}]});
        let mut commands = Vec::new();
        emit_fillet(&item, &mut commands).unwrap();
        assert_eq!(
            commands,
            vec![cmd(
                "solid.fillet",
                json!({
                    "name":"Round", "edges":[[1,2,3]], "radius":2.0, "tangent_chain":false
                })
            )]
        );
        item["edge_sets"][0]["edges"] = json!([{"point":[1,2,3]}, {}]);
        assert!(emit_fillet(&item, &mut Vec::new()).is_err());
        item["edge_sets"][0]["edges"] = json!([{"point":[1,2]}]);
        assert!(emit_fillet(&item, &mut Vec::new()).is_err());
        item["edge_sets"][0]["radius_mm"] = json!(-1);
        assert!(emit_fillet(&item, &mut Vec::new()).is_err());
    }

    #[test]
    fn a_full_round_is_written_as_its_three_faces_and_no_size() {
        let mut item = json!({"name":"Round", "fillet_type":"full_round", "body":"Rib",
            "faces":[[0,25,15], [5,25,30], [10,25,15]]});
        let mut commands = Vec::new();
        emit_fillet(&item, &mut commands).unwrap();
        assert_eq!(
            commands,
            vec![cmd(
                "solid.fillet",
                json!({
                    "name":"Round", "type":"full_round", "body":"Rib",
                    "faces":[[0,25,15], [5,25,30], [10,25,15]]
                })
            )]
        );
        item["edge_sets"] = json!([{"radius_mm":5, "edges":[{"point":[0,25,30]}]}]);
        assert!(emit_fillet(&item, &mut Vec::new()).is_err());
        item.as_object_mut().unwrap().remove("edge_sets");
        item["faces"] = json!([[0, 25, 15], [5, 25, 30]]);
        assert!(emit_fillet(&item, &mut Vec::new()).is_err());
        item["faces"] = json!([[0, 25, 15], [5, 25], [10, 25, 15]]);
        assert!(emit_fillet(&item, &mut Vec::new()).is_err());
    }

    #[test]
    fn unsupported_feature_names_the_missing_translation() {
        let model = json!({"schema": MODEL_SCHEMA, "timeline": [
            {"kind": "unsupported", "name": "RemoveBody-Body", "fusion_type": "RemoveFeature"}
        ]});
        let emitted = emit(&model).expect("partial emission");
        let reason = emitted.warnings.join("\n");
        assert!(reason.contains("RemoveBody-Body"));
        assert!(reason.contains("this kind of step cannot be rebuilt from its settings yet"));
    }
}

#[cfg(test)]
mod empty_base_tests {
    use super::*;
    #[test]
    fn empty_base_has_no_commands_or_warnings() {
        let result = emit(&json!({"schema": MODEL_SCHEMA, "timeline": [
            {"kind": "empty_base", "name": "Empty base"}
        ]}))
        .unwrap();
        assert_eq!(result.script["commands"], json!([]));
        assert!(result.warnings.is_empty());
    }
}

#[cfg(test)]
mod body_name_tests {
    use super::*;

    /// The removal test model (a box named Body1, then a removal), with a split of Body1 put
    /// before the removal and the removal naming `removed`.
    fn split_then_remove(removed: &str) -> Value {
        let mut model: Value = serde_json::from_str(include_str!(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../../tests/models/remove.json"
        )))
        .expect("remove model");
        let timeline = model
            .get_mut("timeline")
            .and_then(Value::as_array_mut)
            .expect("timeline");
        let at = timeline.len() - 1;
        timeline.insert(
            at,
            json!({"kind": "split", "name": "Split1", "body": "Body1",
                "plane": {"origin": [20.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]}}),
        );
        if let Some(remove) = timeline.last_mut().and_then(Value::as_object_mut) {
            remove.insert("bodies".into(), json!([removed]));
        }
        model
    }

    #[test]
    fn a_split_by_a_face_names_the_piece_that_keeps_the_name() {
        let item = json!({"name": "Split1", "body": "Body1", "keep_name_at": [1.0, 2.0, 3.0],
            "tool": {"body": "Cutter", "point": [4.0, 5.0, 6.0]}, "tool_sheet": "faces",
            "result_bodies": [{"name": "Body1"}, {"name": "Body4"}]});
        let (mut named, mut out) = (HashSet::new(), Vec::new());
        emit_named_split(&item, &mut named, &mut out).expect("split");
        assert_eq!(
            out,
            [cmd(
                "solid.split_body",
                json!({"body": "Body1", "keep_name_at": [1.0, 2.0, 3.0], "body_name": "Body4",
                        "tool": {"body": "Cutter", "point": [4.0, 5.0, 6.0]}, "tool_sheet": "faces"})
            ),]
        );
        assert!(named.contains("Body1") && named.contains("Body4"));
    }

    #[test]
    fn a_plane_split_in_three_names_both_other_pieces_in_their_order() {
        let split = |names: [&str; 3]| {
            let item = json!({"name": "Split1", "body": "Body1", "keep_name_at": [1.0, 2.0, 3.0],
                "plane": {"origin": [0.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]},
                "result_bodies": names.map(|name| json!({"name": name}))});
            let (mut named, mut out) = (HashSet::new(), Vec::new());
            emit_named_split(&item, &mut named, &mut out).map(|()| (named, out))
        };
        let (named, out) = split(["Body1", "Body3", "Body2"]).expect("split");
        assert_eq!(out[0]["params"]["body_names"], json!(["Body3", "Body2"]));
        assert!(out[0]["params"].get("body_name").is_none());
        assert_eq!(named.len(), 3);
        assert!(split(["Body1", "Body2", "Body2"]).is_err());
        assert!(split(["Body4", "Body3", "Body2"]).is_err());
    }

    #[test]
    fn a_combine_with_separate_pieces_joins_them_as_one_body() {
        for operation in ["cut", "intersect"] {
            let item = json!({"name": "Cut1", "target": "Plate", "tools": ["Tool"],
                "operation": operation, "keep_tools": true, "lump_count": 2});
            let named = HashSet::from(["Plate".into(), "Tool".into()]);
            let mut out = Vec::new();
            emit_combine(&item, None, 3, &named, &mut out).expect("combine");
            assert_eq!(
                out,
                [
                    cmd(
                        "solid.combine",
                        json!({"name": "Cut1", "target": "Plate", "tools": ["Tool"],
                            "operation": operation, "keep_tools": true, "body_names": ["__combine_piece_3_1"]})
                    ),
                    cmd(
                        "solid.combine",
                        json!({"target": "Plate", "tools": ["__combine_piece_3_1"],
                            "operation": "join", "keep_tools": false, "touching": "one_body"})
                    ),
                ]
            );
            let mut names = BodyNames {
                known: named,
                any: true,
                ..BodyNames::default()
            };
            names.follow(&mut out, 0, "Cut1").expect("names");
            assert_eq!(names.known, HashSet::from(["Plate".into(), "Tool".into()]));
            assert!(!names.unnamed && !names.numbered);
        }
    }

    #[test]
    fn combine_piece_names_avoid_existing_bodies_and_each_other() {
        let item = json!({"name": "Cut1", "target": "Plate", "tools": ["Tool"],
            "operation": "cut", "keep_tools": false, "lump_count": 3});
        let named = HashSet::from(["Plate".into(), "Tool".into(), "__combine_piece_3_1".into()]);
        let mut out = Vec::new();
        emit_combine(&item, None, 3, &named, &mut out).expect("combine");
        assert_eq!(
            out[0]["params"]["body_names"],
            json!(["__combine_piece_3_2", "__combine_piece_3_3"])
        );
        let mut names = BodyNames {
            known: named,
            any: true,
            ..BodyNames::default()
        };
        names.follow(&mut out, 0, "Cut1").expect("names");
        assert_eq!(
            names.known,
            HashSet::from(["Plate".into(), "__combine_piece_3_1".into()])
        );
        assert!(!names.unnamed);
    }

    #[test]
    fn a_combine_without_a_lump_count_keeps_its_old_command() {
        let item = json!({"name": "Cut1", "target": "Plate", "tools": ["Tool"],
            "operation": "cut", "keep_tools": false});
        let mut out = Vec::new();
        emit_combine(&item, None, 3, &HashSet::new(), &mut out).expect("combine");
        assert_eq!(out, [cmd("solid.combine", item)]);
    }

    #[test]
    fn a_cut_then_a_plane_split_names_the_untouched_piece_in_either_order() {
        for first in [true, false] {
            let cut = json!({"kind": "combine", "name": "Cut1", "target": "Plate", "tools": ["Tool"],
                "operation": "cut", "keep_tools": false, "lump_count": 2});
            let split = json!({"kind": "split", "name": "Split1", "body": "Plate",
                "plane": {"origin": [5, 0, 0], "normal": [1, 0, 0]},
                "keep_name_at": [10, 10, 10], "result_bodies": [{"name": "Plate"}, {"name": "B"}, {"name": "C"}],
                "uncut_body": "C", "uncut_first": first});
            let named = HashSet::from(["Plate".into(), "Tool".into()]);
            let mut out = Vec::new();
            emit_combine(&cut, Some(&split), 3, &named, &mut out).expect("combine");
            let mut expected = vec![cmd(
                "solid.combine",
                json!({"name": "Cut1", "target": "Plate",
                "tools": ["Tool"], "operation": "cut", "keep_tools": false, "body_names": ["__combine_piece_3_1"]}),
            )];
            if first {
                expected.push(cmd("body.rename", json!({"body": "Plate", "name": "C"})));
                expected.push(cmd(
                    "body.rename",
                    json!({"body": "__combine_piece_3_1", "name": "Plate"}),
                ));
            } else {
                expected.push(cmd(
                    "body.rename",
                    json!({"body": "__combine_piece_3_1", "name": "C"}),
                ));
            }
            let mut names = BodyNames {
                known: named,
                any: true,
                ..BodyNames::default()
            };
            names.follow(&mut out, 0, "Cut1").expect("cut names");
            assert_eq!(out, expected);
            let start = out.len();
            let mut named = names.known.clone();
            emit_named_split(&split, &mut named, &mut out).expect("split");
            names
                .follow(&mut out, start, "Split1")
                .expect("split names");
            expected.push(cmd(
                "solid.split_body",
                json!({"body": "Plate", "body_name": "B",
                "plane": {"origin": [5, 0, 0], "normal": [1, 0, 0]}, "keep_name_at": [10, 10, 10]}),
            ));
            assert_eq!(out, expected);
            assert_eq!(
                names.known,
                HashSet::from(["Plate".into(), "B".into(), "C".into()])
            );
            assert!(!names.unnamed && !names.numbered);

            // The timeline writer must see the next row too, including a replaced trial row.
            let model = part(&[
                block("p", Some("Plate")),
                block("t", Some("Tool")),
                cut,
                split,
            ]);
            let emitted = emit(&model).expect("timeline");
            assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
            let commands = arr_of(&emitted.script, "commands");
            assert!(commands
                .windows(expected.len())
                .any(|window| window == expected.as_slice()));
        }
    }

    #[test]
    fn an_unrelated_or_suppressed_split_does_not_leave_combine_pieces_apart() {
        let cut = json!({"name": "Cut1", "target": "Plate", "tools": ["Tool"],
            "operation": "cut", "keep_tools": false, "lump_count": 2});
        for split in [
            json!({"kind": "split", "body": "Elsewhere", "uncut_body": "C", "keep_name_at": [1, 1, 1], "plane": {}}),
            json!({"kind": "split", "body": "Plate", "uncut_body": "C", "keep_name_at": [1, 1, 1], "plane": {}, "suppressed": true}),
        ] {
            let mut out = Vec::new();
            emit_combine(&cut, Some(&split), 3, &HashSet::new(), &mut out).expect("combine");
            assert_eq!(out.len(), 2);
            assert_eq!(out[1]["params"]["touching"], "one_body");
        }
    }

    #[test]
    fn a_named_split_needs_one_tool_and_two_pieces() {
        let plane = json!({"origin": [0.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]});
        let tool = json!({"body": "Cutter", "point": [4.0, 5.0, 6.0]});
        let pieces = json!([{"name": "Body1"}, {"name": "Body1 (1)"}]);
        let base = json!({"name": "Split1", "body": "Body1", "keep_name_at": [1.0, 2.0, 3.0],
            "result_bodies": pieces});
        let refused = |edit: &dyn Fn(&mut Value)| {
            let mut item = base.clone();
            edit(&mut item);
            emit_named_split(&item, &mut HashSet::new(), &mut Vec::new()).is_err()
        };
        assert!(refused(&|_| {}));
        assert!(refused(&|item| {
            item["plane"] = plane.clone();
            item["tool"] = tool.clone();
        }));
        assert!(refused(&|item| {
            item["tool"] = tool.clone();
            item["tool_sheet"] = json!("whole");
        }));
        assert!(refused(&|item| {
            item["plane"] = plane.clone();
            item["result_bodies"] = json!([{"name": "Body1"}]);
        }));
        // A plane alone is enough, and the second piece already has the right name.
        let mut item = base.clone();
        item["plane"] = plane.clone();
        let mut out = Vec::new();
        emit_named_split(&item, &mut HashSet::new(), &mut out).expect("split");
        assert_eq!(out.len(), 1);
    }

    #[test]
    fn a_split_by_an_arc_cuts_with_a_surface_and_removes_it() {
        let item = json!({"name": "Split1", "body": "Body1", "keep_name_at": [0.0, 0.0, 5.0],
            "cylinder": {"sketch": "t3", "curve": "a1", "point": [10.0, 0.0, 0.0],
                "distance_mm": 22.0},
            "result_bodies": [{"name": "Body1"}, {"name": "Body2"}]});
        let sketches = HashMap::from([("t3".to_string(), "Sketch2".to_string())]);
        let (mut named, mut out) = (HashSet::new(), Vec::new());
        emit_curve_split(&item, 4, &sketches, &mut named, &mut out).expect("split");
        let commands: Vec<&str> = out.iter().filter_map(|c| str_of(c, "command")).collect();
        assert_eq!(
            commands,
            ["surface.extrude", "solid.split_body", "solid.remove"]
        );
        assert_eq!(out[0]["params"]["curves"], json!(["a1"]));
        assert_eq!(out[0]["params"]["distance"], json!(22.0));
        assert_eq!(
            out[1]["params"]["tool"],
            json!({"body": "__split_tool_4", "point": [10.0, 0.0, 0.0]})
        );
        assert_eq!(out[1]["params"]["keep_name_at"], json!([0.0, 0.0, 5.0]));
        assert_eq!(out[1]["params"]["body_name"], "Body2");
        assert!(named.contains("Body1") && named.contains("Body2"));
    }

    /// A block 40 long that a step names `body`.
    fn block(id: &str, body: Option<&str>) -> Value {
        json!({"id": id, "name": format!("Extrude {id}"), "kind": "extrude", "sketch": "s",
            "operation": "new", "body_name": body, "profiles": [{"point": [5.0, 5.0]}],
            "extent": {"type": "distance", "distance_mm": 10.0, "direction": "positive"}})
    }

    /// A split at `x`. The piece below it keeps the name of `body`, and the other one is `other`.
    fn split_at(x: f64, body: &str, other: &str) -> Value {
        json!({"name": format!("Split {body} {x}"), "kind": "split", "body": body,
            "keep_name_at": [x - 1.0, 5.0, 5.0],
            "plane": {"origin": [x, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]},
            "result_bodies": [{"name": body}, {"name": other}]})
    }

    fn move_of(body: &str) -> Value {
        json!({"name": format!("Move {body}"), "kind": "move", "bodies": [body],
            "matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 50]})
    }

    fn cut_with(target: &str, tool: &str) -> Value {
        json!({"name": format!("Cut {target}"), "kind": "combine", "target": target,
            "tools": [tool], "operation": "cut", "keep_tools": true})
    }

    fn part(steps: &[Value]) -> Value {
        let mut timeline = vec![json!({"id": "s", "name": "Sketch1", "kind": "sketch",
            "plane": {"standard": "XY"}, "lines": [
                {"id": "a", "start": [0, 0], "end": [40, 0]},
                {"id": "b", "start": [40, 0], "end": [40, 10]},
                {"id": "c", "start": [40, 10], "end": [0, 10]},
                {"id": "d", "start": [0, 10], "end": [0, 0]}]})];
        timeline.extend(steps.iter().cloned());
        json!({"schema": MODEL_SCHEMA, "source": {"document": "Part"}, "timeline": timeline,
            "bodies": []})
    }

    fn assembly(parts: &[(&str, Value)]) -> Value {
        let mut documents = Map::new();
        let mut occurrences = Vec::new();
        for (name, part) in parts {
            let mut part = part.clone();
            part["source"]["document"] = json!(name);
            documents.insert(name.to_string(), part);
            occurrences.push(json!({"name": format!("{name}:1"), "document": name,
                "suppressed": false, "grounded": false, "visible": true,
                "matrix_mm": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]}));
        }
        json!({"schema": MODEL_SCHEMA, "bodies": [], "timeline": [],
            "assembly": {"documents": documents, "occurrences": occurrences}})
    }

    /// The commands of `model` that use or make a body. Checks as SolidCraft would that each body
    /// a command names is there, by a name that a command before it stated.
    fn followed(model: &Value) -> (Vec<Value>, Vec<String>) {
        let emitted = emit(model).expect("emit");
        let commands = arr_of(&emitted.script, "commands").to_vec();
        let mut there: HashSet<String> = HashSet::new();
        for command in &commands {
            let mut used = Vec::new();
            used_bodies(&command["params"], &mut used);
            for body in &used {
                assert!(
                    there.contains(body),
                    "{body} is not stated before {command}"
                );
            }
            let params = &command["params"];
            match command["command"].as_str().unwrap_or("") {
                "solid.remove" => used.iter().for_each(|body| {
                    there.remove(body);
                }),
                "body.rename" => {
                    there.remove(&used[0]);
                    let name = params["name"].as_str().expect("name").to_string();
                    assert!(there.insert(name), "taken: {command}");
                }
                _ => {}
            }
            for name in stated_names(params).iter().filter(|name| !name.is_empty()) {
                assert!(there.insert(name.to_string()), "taken: {command}");
            }
        }
        (commands, emitted.warnings)
    }

    /// The parameters of the commands of one kind, for the part alone and as the component `Part`.
    fn both_ways(steps: &[Value], kind: &str) -> [Vec<Value>; 2] {
        let alone = part(steps);
        let inside = assembly(&[("Part", alone.clone())]);
        [alone, inside].map(|model| {
            let (commands, warnings) = followed(&model);
            assert!(warnings.is_empty(), "{warnings:?}");
            commands
                .iter()
                .filter(|command| command["command"] == kind)
                .map(|command| command["params"].clone())
                .collect()
        })
    }

    /// The step that `why` refuses, for the part alone and as a component.
    fn refused_both_ways(steps: &[Value], why: &str) {
        let alone = part(steps);
        for model in [assembly(&[("Part", alone.clone())]), alone] {
            let (_, warnings) = followed(&model);
            assert_eq!(warnings.len(), 1, "{warnings:?}");
            assert!(warnings[0].contains(why), "{warnings:?}");
        }
    }

    #[test]
    fn both_halves_of_a_split_are_found_by_the_names_the_split_states() {
        for half in ["Block (1)", "Lid"] {
            let steps = [
                block("e", Some("Block")),
                split_at(20.0, "Block", half),
                move_of("Block"),
                move_of(half),
            ];
            let [alone, inside] = both_ways(&steps, "solid.split_body");
            assert_eq!(alone[0]["body_name"], half);
            assert_eq!(inside[0]["body"], "Block (Part)");
            assert_eq!(inside[0]["body_name"], format!("{half} (Part)"));
            let [alone, inside] = both_ways(&steps, "solid.move");
            assert_eq!(alone[1]["bodies"], json!([half]));
            assert_eq!(inside[1]["bodies"], json!([format!("{half} (Part)")]));
        }
    }

    #[test]
    fn a_body_and_its_half_can_be_split_again() {
        let steps = [
            block("e", Some("Block")),
            split_at(20.0, "Block", "Block (1)"),
            split_at(10.0, "Block", "Block (2)"),
            split_at(30.0, "Block (1)", "Block (1) (1)"),
            move_of("Block (1) (1)"),
            move_of("Block (2)"),
        ];
        let [_, inside] = both_ways(&steps, "solid.split_body");
        let names: Vec<&Value> = inside.iter().map(|split| &split["body_name"]).collect();
        assert_eq!(
            names,
            [
                "Block (1) (Part)",
                "Block (2) (Part)",
                "Block (1) (1) (Part)"
            ]
        );
        assert_eq!(inside[2]["body"], "Block (1) (Part)");
    }

    #[test]
    fn a_body_that_already_has_the_name_of_a_half_stays_itself() {
        let steps = [
            block("e", Some("Block (1)")),
            block("f", Some("Block")),
            split_at(20.0, "Block", "Lid"),
            split_at(20.0, "Block (1)", "Foot"),
            cut_with("Block (1)", "Lid"),
        ];
        let [alone, inside] = both_ways(&steps, "solid.combine");
        assert_eq!(alone[0]["target"], "Block (1)");
        assert_eq!(inside[0]["target"], "Block (1) (Part)");
        // A half can't take the name of a body that is still there.
        refused_both_ways(
            &[
                block("e", Some("Lid")),
                block("f", Some("Block")),
                split_at(20.0, "Block", "Lid"),
            ],
            "an input body and a finished body have conflicting names",
        );
    }

    #[test]
    fn two_components_with_the_same_body_name_keep_their_own_halves() {
        let steps = part(&[
            block("e", Some("Block")),
            split_at(20.0, "Block", "Block (1)"),
            cut_with("Block (1)", "Block"),
        ]);
        let (commands, warnings) =
            followed(&assembly(&[("Left", steps.clone()), ("Right", steps)]));
        assert!(warnings.is_empty(), "{warnings:?}");
        let targets: Vec<&Value> = commands
            .iter()
            .filter(|command| command["command"] == "solid.combine")
            .map(|command| &command["params"]["target"])
            .collect();
        assert_eq!(targets, ["Block (1) (Left)", "Block (1) (Right)"]);
    }

    #[test]
    fn the_pieces_of_a_split_by_side_get_their_names_from_the_split() {
        let piece = |name: &str, low: f64, high: f64| {
            json!({"name": name, "volume_mm3": 2000.0,
                "center_of_mass_mm": [(low + high) / 2.0, 5.0, 5.0],
                "bounds_mm": [[low, 0.0, 0.0], [high, 10.0, 10.0]]})
        };
        let split = json!({"name": "Split", "kind": "split", "body": "Block",
            "plane": {"origin": [20.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]},
            "result_bodies": [piece("Block", 0.0, 20.0), piece("Block (1)", 20.0, 40.0)]});
        let steps = [block("e", Some("Block")), split, move_of("Block (1)")];
        let [alone, inside] = both_ways(&steps, "solid.split_body");
        assert_eq!(alone[0]["body_name"], "__split_2_1");
        assert_eq!(inside[0]["body_name"], "__split_2_1 (Part)");
        // The piece on the side of the normal keeps the name in SolidCraft, so the names change over.
        let [_, renames] = both_ways(&steps, "body.rename");
        assert_eq!(
            renames[2],
            json!({"body": "__split_2_1 (Part)", "name": "Block (Part)"})
        );
    }

    #[test]
    fn each_piece_of_a_split_in_three_can_be_named_by_a_later_step() {
        let split = json!({"name": "Split", "kind": "split", "body": "Block",
            "plane": {"origin": [20.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]},
            "keep_name_at": [30.0, 5.0, 5.0],
            "result_bodies": [{"name": "Block"}, {"name": "Tip"}, {"name": "Foot"}]});
        let steps = [
            block("e", Some("Block")),
            split,
            move_of("Tip"),
            move_of("Foot"),
            move_of("Block"),
        ];
        let [alone, inside] = both_ways(&steps, "solid.split_body");
        assert_eq!(alone[0]["body_names"], json!(["Tip", "Foot"]));
        assert_eq!(
            inside[0]["body_names"],
            json!(["Tip (Part)", "Foot (Part)"])
        );
        assert_eq!(
            both_ways(&steps, "solid.move").map(|moves| moves.len()),
            [3, 3]
        );
    }

    #[test]
    fn a_split_that_does_not_state_its_pieces_ends_what_is_known_of_the_body() {
        let split = json!({"name": "Split", "kind": "split", "body": "Block",
            "plane": {"origin": [20.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]}});
        for used in ["Block", "Block (1)"] {
            refused_both_ways(
                &[
                    block("e", Some("Block")),
                    block("f", Some("Tool")),
                    split.clone(),
                    cut_with(used, "Tool"),
                ],
                "no exported step states the name",
            );
        }
    }

    #[test]
    fn copies_are_only_found_by_stated_names() {
        let mirror = json!({"name": "Mirror", "kind": "mirror", "bodies": ["Block"],
            "plane": "YZ", "combine": false});
        let row = json!({"name": "Row", "kind": "rectangular_pattern", "parameters": {
            "name": "Row", "bodies": ["Block"], "dir1": [1, 0, 0], "count1": 3,
            "distance1": "count_spacing", "spacing1": 100, "join": false}});
        let ring = json!({"name": "Ring", "kind": "circular_pattern", "parameters": {
            "name": "Ring", "bodies": ["Block"], "axis": "Z", "count": 3, "angle": 360,
            "join": false}});
        for (step, names) in [
            (mirror, json!(["Block (1)"])),
            (row, json!(["Block (1)", "Block (2)"])),
            (ring, json!(["Block (1)", "Block (2)"])),
        ] {
            let steps = |step: &Value| {
                [
                    block("e", Some("Block")),
                    step.clone(),
                    cut_with("Block (1)", "Block"),
                ]
            };
            // SolidCraft numbers unnamed copies by its own rule, which isn't Fusion's.
            refused_both_ways(&steps(&step), "no exported step states the name");
            let mut stated = step.clone();
            let holder = if step["kind"] == "mirror" {
                &mut stated
            } else {
                &mut stated["parameters"]
            };
            holder["body_names"] = names;
            let [alone, inside] = both_ways(&steps(&stated), "solid.combine");
            assert_eq!(alone[0]["target"], "Block (1)");
            assert_eq!(inside[0]["target"], "Block (1) (Part)");
        }
    }

    #[test]
    fn rectangular_face_pattern_keeps_its_body_and_settings() {
        let row = json!({"name": "Row", "kind": "rectangular_pattern", "parameters": {
            "name": "Row", "faces": [{"body": "Block", "point": [5, 5, 10]},
                {"body": "Block", "point": [6, 5, 8]}], "dir1": [1, 0, 0], "count1": 4,
            "distance1": "count_spacing", "spacing1": 20, "dir2": [0, 1, 0], "count2": 2,
            "distance2": "count_spacing", "spacing2": 10, "alignment": "center",
            "reversed": true, "skip": [3]}});
        let [alone, inside] = both_ways(
            &[block("e", Some("Block")), row],
            "solid.pattern.rectangular",
        );
        assert_eq!(alone[0]["faces"], json!([[5, 5, 10], [6, 5, 8]]));
        assert_eq!(alone[0]["body"], "Block");
        assert_eq!(inside[0]["body"], "Block (Part)");
        assert_eq!(inside[0]["faces"], alone[0]["faces"]);
        assert_eq!(alone[0]["skip"], json!([3]));
        assert_eq!(alone[0]["count1"], 4);
        assert_eq!(alone[0]["spacing1"], 20);
        assert_eq!(alone[0]["count2"], 2);
        assert_eq!(alone[0]["alignment"], "center");
        assert_eq!(alone[0]["reversed"], true);
        assert!(alone[0].get("features").is_none());
        assert!(alone[0].get("bodies").is_none());
    }

    #[test]
    fn circular_face_pattern_keeps_its_body_and_settings() {
        let row = json!({"name": "Ring", "kind": "circular_pattern", "parameters": {
            "name": "Ring", "faces": [{"body": "Block", "point": [5, 5, 10]}],
            "axis": {"origin": [0, 0, 0], "dir": [0, 0, 1]}, "count": 4, "angle": 360,
            "reversed": true, "skip": [2]}});
        let [alone, inside] =
            both_ways(&[block("e", Some("Block")), row], "solid.pattern.circular");
        assert_eq!(alone[0]["faces"], json!([[5, 5, 10]]));
        assert_eq!(alone[0]["body"], "Block");
        assert_eq!(inside[0]["body"], "Block (Part)");
        assert_eq!(alone[0]["skip"], json!([2]));
        assert_eq!(alone[0]["angle"], 360);
        assert_eq!(alone[0]["count"], 4);
        assert_eq!(alone[0]["reversed"], true);
    }

    #[test]
    fn face_patterns_refuse_mixed_bodies_and_bad_points() {
        for faces in [
            json!([]),
            json!([{"body": "Block", "point": [5, 5]}]),
            json!([{"body": "Block", "point": [5, 5, 10]},
                {"body": "Other", "point": [6, 5, 8]}]),
        ] {
            let row = json!({"name": "Row", "kind": "rectangular_pattern", "parameters": {
                "name": "Row", "faces": faces, "dir1": [1, 0, 0], "count1": 3, "spacing1": 20}});
            refused_both_ways(&[block("e", Some("Block")), row], "pattern of faces:");
        }
    }

    #[test]
    fn a_path_pattern_names_its_sketch_and_its_copies() {
        let row = json!({"id": "t9", "name": "Along", "kind": "path_pattern", "suppressed": false,
            "sketch": "s", "path": ["a"], "parameters": {
            "name": "Along", "bodies": ["Block"], "count": 3, "spacing": 12.5, "start": 2.0,
            "flip": true, "orientation": "path", "body_names": ["Block (1)", "Block (2)"]}});
        let steps = [
            block("e", Some("Block")),
            row,
            cut_with("Block (2)", "Block"),
        ];
        let [alone, inside] = both_ways(&steps, "solid.pattern.path");
        assert_eq!(alone[0]["path"], json!(["a"]));
        assert_eq!(inside[0]["path"], json!(["a"]));
        assert_eq!(alone[0]["count"], 3);
        assert_eq!(alone[0]["start"], 2.0);
        assert_eq!(alone[0]["flip"], true);
        assert_eq!(alone[0]["orientation"], "path");
        assert!(alone[0]["path_sketch"].is_string());
        assert_eq!(
            inside[0]["body_names"],
            json!(["Block (1) (Part)", "Block (2) (Part)"])
        );
    }

    #[test]
    fn copies_with_too_few_names_are_not_told_apart() {
        let row = json!({"name": "Row", "kind": "rectangular_pattern", "parameters": {
            "name": "Row", "bodies": ["Block"], "dir1": [1, 0, 0], "count1": 3,
            "distance1": "count_spacing", "spacing1": 100, "join": false,
            "body_names": ["Copy"]}});
        refused_both_ways(
            &[block("e", Some("Block")), row, cut_with("Copy", "Block")],
            "no exported step states the name",
        );
    }

    #[test]
    fn a_repeated_step_that_makes_a_body_leaves_unnamed_copies() {
        let row = json!({"name": "Row", "kind": "rectangular_pattern", "parameters": {
            "name": "Row", "features": ["Extrude e"], "dir1": [1, 0, 0], "count1": 2,
            "distance1": "count_spacing", "spacing1": 100, "join": false}});
        // SolidCraft may have taken the name of the last body for a copy, so it isn't used either.
        for used in ["Block (2)", "Block (3)"] {
            refused_both_ways(
                &[
                    block("e", Some("Block")),
                    row.clone(),
                    block("f", Some("Block (3)")),
                    cut_with("Block", used),
                ],
                "no exported step states the name",
            );
        }
    }

    #[test]
    fn a_step_with_several_regions_does_not_name_its_bodies() {
        let mut two = block("e", None);
        two["profiles"] = json!([{"point": [5.0, 5.0]}, {"point": [35.0, 5.0]}]);
        refused_both_ways(
            &[two, block("f", Some("Tool")), cut_with("Body2", "Tool")],
            "no exported step states the name",
        );
    }

    #[test]
    fn the_only_body_gets_its_name_from_the_first_step_that_uses_it() {
        let step = json!({"name": "Offset", "kind": "offset_faces", "body": "Body1",
            "faces": [[40, 5, 5]], "distance_mm": 1});
        let [alone, inside] = both_ways(&[block("e", None), step], "solid.extrude");
        assert_eq!(alone[0]["body_name"], "Body1");
        assert_eq!(inside[0]["body_name"], "Body1 (Part)");
    }

    #[test]
    fn a_new_body_keeps_a_free_numbered_name() {
        let alone = part(&[block("e", Some("Block")), block("f", Some("Block"))]);
        let note = "body Block keeps the name Block (2), because its final name is still in use";
        for (model, whose) in [(assembly(&[("Part", alone.clone())]), "Part"), (alone, "")] {
            let (commands, warnings) = followed(&model);
            let made = commands
                .iter()
                .filter(|command| command["command"] == "solid.extrude")
                .count();
            assert_eq!(made, 2);
            assert!(warnings.is_empty(), "{warnings:?}");
            let infos = emit(&model).expect("emit").infos;
            let told = infos.iter().filter(|info| info.ends_with(note));
            assert_eq!(told.clone().count(), 1, "{infos:?}");
            assert!(
                told.clone().all(|info| info.starts_with(whose)),
                "{infos:?}"
            );
        }
    }

    #[test]
    fn a_name_that_the_step_itself_frees_is_taken_at_once() {
        let mut names = BodyNames::default();
        let mut commands = vec![
            cmd(
                "solid.extrude",
                json!({"operation": "new", "body_name": "A"}),
            ),
            cmd(
                "solid.boundary_fill",
                json!({"operation": "new", "tools": ["A"], "remove_tools": true, "body_name": "A"}),
            ),
        ];
        names.follow(&mut commands, 0, "Fill").unwrap();
        assert_eq!(commands.len(), 2);
        assert_eq!(commands[1]["params"]["body_name"], "A");
        assert!(names.pending.is_empty());
    }

    #[test]
    fn colliding_renames_settle_when_the_name_is_freed() {
        let mut names = BodyNames::default();
        let mut commands = vec![
            cmd(
                "solid.extrude",
                json!({"operation": "new", "body_name": "A"}),
            ),
            cmd(
                "solid.extrude",
                json!({"operation": "new", "body_name": "B"}),
            ),
        ];
        names.follow(&mut commands, 0, "Make").unwrap();
        let start = commands.len();
        commands.push(cmd("body.rename", json!({"body": "A", "name": "B"})));
        names.follow(&mut commands, start, "First").unwrap();
        assert_eq!(commands[start]["params"]["name"], "B (2)");
        let start = commands.len();
        commands.push(cmd("body.rename", json!({"body": "B", "name": "A"})));
        names.follow(&mut commands, start, "Second").unwrap();
        assert!(names.pending.is_empty());
        assert_eq!(
            commands.last().unwrap()["params"],
            json!({"body": "B (2)", "name": "B"})
        );
    }

    #[test]
    fn a_later_step_cannot_choose_between_namesakes() {
        refused_both_ways(
            &[
                block("e", Some("Block")),
                block("f", Some("Block")),
                move_of("Block"),
            ],
            "another body already has the name Block",
        );
    }

    #[test]
    fn a_used_up_tool_is_no_longer_known() {
        let mut join = cut_with("Block", "Tool");
        join["keep_tools"] = json!(false);
        refused_both_ways(
            &[
                block("e", Some("Block")),
                block("f", Some("Tool")),
                join,
                cut_with("Block", "Tool"),
            ],
            "no exported step states the name",
        );
    }

    #[test]
    fn a_trimmed_half_is_named_by_its_split() {
        for (side, removed) in [("positive", "__split_2_1"), ("negative", "Block")] {
            let trim = json!({"name": "Trim", "kind": "split", "body": "Block", "keep_side": side,
                "plane": {"origin": [20.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]}});
            let steps = [block("e", Some("Block")), trim, move_of("Block")];
            let [alone, inside] = both_ways(&steps, "solid.remove");
            assert_eq!(alone[0]["bodies"], json!([removed]));
            assert_eq!(inside[0]["bodies"], json!([format!("{removed} (Part)")]));
        }
    }

    #[test]
    fn fixed_imports_and_removals_keep_the_refused_steps_name() {
        let name = "Fillet1 (fixed, cut piece)";
        let model = json!({"schema": MODEL_SCHEMA, "timeline": [
            {"kind": "base_step", "name": name, "fixed": true, "step_bodies": [
                {"name": "Tool", "step_text": "DATA;\n#10=MANIFOLD_SOLID_BREP('Tool',#1);\n#11=MANIFOLD_SOLID_BREP('Tool',#2);\nENDSEC;"}]},
            {"kind": "remove", "name": "Fillet1 (fixed, cut)", "fixed": true, "bodies": ["Tool"]}]});
        let emitted = emit(&model).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        let commands = arr_of(&emitted.script, "commands");
        for id in ["file.insert_step", "solid.combine", "solid.remove"] {
            let command = commands
                .iter()
                .find(|command| command["command"] == id)
                .unwrap();
            assert!(command["params"]["name"]
                .as_str()
                .unwrap()
                .starts_with("Fillet1 (fixed,"));
        }
        let join = json!({"name": "Fillet1 (fixed, join)", "fixed": true,
            "target": "Block", "tools": ["Tool"], "operation": "join", "keep_tools": false});
        let mut commands = Vec::new();
        emit_combine(&join, None, 3, &HashSet::new(), &mut commands).unwrap();
        assert_eq!(commands[0]["params"]["touching"], "one_body");
    }

    #[test]
    fn the_pieces_of_a_stored_body_keep_clear_of_the_other_names() {
        let file = |name: &str, count: usize| {
            let solids = (0..count)
                .map(|n| format!("#{}=MANIFOLD_SOLID_BREP('{name}',#1);\n", n + 10))
                .collect::<Vec<_>>()
                .concat();
            json!({"name": name, "step_text": format!("DATA;\n{solids}ENDSEC;")})
        };
        let item = json!({"step_bodies": [file("Block", 2), file("Block (2)", 1)]});
        let (commands, files) = base_steps(&item, 0, &HashSet::new()).expect("stored bodies");
        assert_eq!(files[0].pieces, ["Block", "Block (3)"]);
        assert_eq!(files[1].pieces, ["Block (2)"]);

        // A step that names the body would only take one of its pieces.
        let mut names = BodyNames::default();
        let mut commands = commands;
        names.follow(&mut commands, 0, "Stored").expect("stored");
        let step = |body: &str| {
            let mut moved = vec![cmd("solid.move", json!({"bodies": [body]}))];
            names.clone().follow(&mut moved, 0, "Move")
        };
        assert!(step("Block").unwrap_err().contains("more than one body"));
        assert!(step("Block (2)").is_ok());

        let mut fixed = item;
        fixed["fixed"] = json!(true);
        let (mut commands, _) = base_steps(&fixed, 0, &HashSet::new()).unwrap();
        let group = commands
            .iter()
            .find(|command| command["command"] == "solid.combine")
            .unwrap();
        assert_eq!(group["params"]["target"], "Block");
        assert_eq!(group["params"]["tools"], json!(["Block (3)"]));
        assert_eq!(group["params"]["touching"], "one_body");
        let mut names = BodyNames::default();
        names
            .follow_grouped(&mut commands, 0, "Fixed", true)
            .unwrap();
        let mut moved = vec![cmd("solid.move", json!({"bodies": ["Block"]}))];
        names.follow(&mut moved, 0, "Move").unwrap();
    }

    #[test]
    fn bodies_without_a_stated_name_count_too() {
        let extrude = |body: Option<&str>, regions: usize| {
            let mut params = json!({"operation": "new", "profiles": vec![0; regions]});
            if let Some(body) = body {
                params["body_name"] = json!(body);
            }
            cmd("solid.extrude", params)
        };
        let split = cmd("solid.split_body", json!({"body": "Block"}));
        let copy = cmd("solid.move", json!({"bodies": ["Block"], "copy": true}));
        for (commands, at_most_one, all_stated) in [
            (vec![], true, true),
            (vec![extrude(Some("Block"), 1)], true, true),
            (vec![extrude(None, 1)], true, false),
            // One stated name, but each region can become a body of its own.
            (vec![extrude(Some("Block"), 2)], false, true),
            (
                vec![extrude(None, 1), extrude(Some("Lid"), 1)],
                false,
                false,
            ),
            (
                vec![extrude(Some("Lid"), 1), extrude(None, 1)],
                false,
                false,
            ),
            (vec![extrude(Some("Block"), 1), split], false, false),
            (vec![extrude(Some("Block"), 1), copy], false, false),
        ] {
            let mut commands = commands;
            let mut names = BodyNames::default();
            names.follow(&mut commands, 0, "Step").expect("names");
            assert_eq!(names.at_most_one(), at_most_one, "{commands:?}");
            assert_eq!(names.all_stated(), all_stated, "{commands:?}");
        }
    }

    #[test]
    fn a_stored_shape_never_stands_beside_a_body_that_cannot_be_removed() {
        let stored = json!({"id": "s", "name": "Stored", "kind": "base_step", "step_bodies": [
            {"name": "Block", "step_text": "DATA;\n#10=MANIFOLD_SOLID_BREP('Block',#1);\nENDSEC;"}]});
        let replace = json!({"kind": "replace_bodies"});
        for (name, lost) in [(Some("Block"), false), (None, true)] {
            let steps = [block("e", name), replace.clone(), stored.clone()];
            let (_, loss) = emit_steps(&part(&steps)).expect("emit");
            assert_eq!(loss.is_some(), lost, "{loss:?}");
        }
    }

    #[test]
    fn a_stored_tool_of_another_component_gets_its_name_in_this_part() {
        let text = "DATA;\n#10=MANIFOLD_SOLID_BREP('Block',#1);\nENDSEC;";
        let tool = json!({"id": "t", "name": "Combine tool 1", "kind": "base_step", "step_bodies": [
            {"name": "Arm Block tool original", "label": "Block", "step_text": text}]});
        let image = json!({"name": "Combine tool 1 image", "kind": "mirror", "combine": false,
            "bodies": ["Arm Block tool original"], "body_names": ["Arm Block tool"],
            "plane": {"origin": [0, 0, 0], "normal": [1, 0, 0]}});
        let original = json!({"name": "Combine tool 1 original", "kind": "remove",
            "bodies": ["Arm Block tool original"]});
        let mut cut = cut_with("Block", "Arm Block tool");
        cut["keep_tools"] = json!(false);
        let steps = [
            block("e", Some("Block")),
            tool,
            image,
            original,
            move_of("Arm Block tool"),
            cut,
        ];
        let alone = part(&steps);
        let inside = assembly(&[("Part", alone.clone())]);
        for (model, end) in [(alone, ""), (inside, " (Part)")] {
            let emitted = emit(&model).expect("emit");
            assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
            let label = format!("MANIFOLD_SOLID_BREP('Arm Block tool original{end}',");
            assert!(emitted.sidecars[0].text.contains(&label));
            let combine = arr_of(&emitted.script, "commands")
                .iter()
                .find(|command| command["command"] == "solid.combine")
                .expect("combine");
            assert_eq!(combine["params"]["target"], format!("Block{end}"));
            assert_eq!(
                combine["params"]["tools"],
                json!([format!("Arm Block tool{end}")])
            );
        }
    }

    #[test]
    fn a_split_by_an_arc_and_its_tangents_cuts_with_the_surface_as_it_is() {
        let item = json!({"name": "Split1", "body": "Body1", "keep_name_at": [0.0, 0.0, 5.0],
            "curve_tool": {"sketch": "t4_tool", "curves": ["e1", "e2", "e3"],
                "point": [10.0, 0.0, 0.0], "distance_mm": 22.0},
            "result_bodies": [{"name": "Body1"}, {"name": "Body2"}]});
        let sketches = HashMap::from([("t4_tool".to_string(), "Split1 tool".to_string())]);
        let (mut named, mut out) = (HashSet::new(), Vec::new());
        emit_curve_split(&item, 4, &sketches, &mut named, &mut out).expect("split");
        assert_eq!(out[0]["params"]["sketch"], json!("Split1 tool"));
        assert_eq!(out[0]["params"]["curves"], json!(["e1", "e2", "e3"]));
        assert_eq!(out[1]["params"]["tool_sheet"], json!("body"));
        assert_eq!(out[2]["command"], json!("solid.remove"));
    }

    #[test]
    fn removing_a_body_only_a_split_named_is_refused() {
        let emitted = emit(&split_then_remove("Body2")).expect("partial emission");
        let script = emitted.script.to_string();
        assert!(script.contains("solid.split_body"), "{script}");
        assert!(!script.contains("solid.remove"), "{script}");
        let warnings = emitted.warnings.join("\n");
        assert!(
            warnings
                .contains("no exported step identifies body \"Body2\" as one it made or split off"),
            "{warnings}"
        );
    }

    #[test]
    fn a_move_that_copies_states_the_names_of_its_copies() {
        let mut copying = move_of("Block");
        copying["copy"] = json!(true);
        // Without a name for each copy, a later step could work on another body.
        refused_both_ways(
            &[block("e", Some("Block")), copying.clone()],
            "has to name each of its 1 copies",
        );
        copying["body_names"] = json!(["Lid"]);
        let steps = [
            block("e", Some("Block")),
            copying,
            cut_with("Lid", "Block"),
            move_of("Lid"),
        ];
        let [alone, inside] = both_ways(&steps, "solid.move");
        assert_eq!(alone[0]["copy"], json!(true));
        assert_eq!(alone[0]["body_names"], json!(["Lid"]));
        assert_eq!(inside[0]["bodies"], json!(["Block (Part)"]));
        assert_eq!(inside[0]["body_names"], json!(["Lid (Part)"]));
        assert!(alone[1].get("copy").is_none());
        assert_eq!(inside[1]["bodies"], json!(["Lid (Part)"]));
    }

    #[test]
    fn a_skipped_copy_keeps_its_empty_name_in_a_component() {
        let row = json!({"name": "Row", "kind": "rectangular_pattern", "parameters": {
            "name": "Row", "bodies": ["Block"], "dir1": [1, 0, 0], "count1": 4,
            "distance1": "count_spacing", "spacing1": 100, "join": false, "skip": [3],
            "body_names": ["Near", "", "Far"]}});
        let steps = [block("e", Some("Block")), row, move_of("Far")];
        let [alone, inside] = both_ways(&steps, "solid.pattern.rectangular");
        assert_eq!(alone[0]["skip"], json!([3]));
        assert_eq!(alone[0]["body_names"], json!(["Near", "", "Far"]));
        assert_eq!(
            inside[0]["body_names"],
            json!(["Near (Part)", "", "Far (Part)"])
        );
    }

    #[test]
    fn a_thicken_to_two_sides_starts_from_a_copy_below_its_faces() {
        let thicken = json!({"name": "Thicken", "kind": "thicken", "surface_bodies": ["sheet"],
            "source_faces": [{"body": "Block", "point": [5.0, 5.0, 10.0],
                "other_points": [[25.0, 5.0, 10.0]], "distance_mm": -1.0, "body_name": "sheet"}],
            "remove_source_faces": true, "thickness_mm": 4.0, "symmetric": false,
            "operation": "new", "targets": [], "body_name": "Plate"});
        let steps = [block("e", Some("Block")), thicken, move_of("Plate")];
        let [alone, _] = both_ways(&steps, "surface.offset");
        assert_eq!(
            alone[0]["faces"],
            json!([[5.0, 5.0, 10.0], [25.0, 5.0, 10.0]])
        );
        assert_eq!(alone[0]["distance"], json!(-1.0));
        assert_eq!(alone[0]["chain"], json!(false));
        let [alone, _] = both_ways(&steps, "surface.thicken");
        assert_eq!(alone[0]["thickness"], json!(4.0));
    }

    #[test]
    fn a_renamed_body_is_known_by_its_new_name_only() {
        let mut model = split_then_remove("Body1");
        let timeline = model["timeline"].as_array_mut().expect("timeline");
        let split = timeline.len() - 2;
        timeline[split] = json!({"kind": "rename_body", "name": "Name Lid", "body": "Body1",
            "body_name": "Lid"});
        let emitted = emit(&model).expect("partial emission");
        let script = emitted.script.to_string();
        assert!(script.contains("body.rename"), "{script}");
        assert!(!script.contains("solid.remove"), "{script}");
        assert_eq!(emitted.warnings.len(), 1, "{:?}", emitted.warnings);
    }

    #[test]
    fn a_split_body_is_no_longer_known_by_its_old_name() {
        let emitted = emit(&split_then_remove("Body1")).expect("partial emission");
        assert!(!emitted.script.to_string().contains("solid.remove"));
        assert_eq!(emitted.warnings.len(), 1, "{:?}", emitted.warnings);
    }
}

#[cfg(test)]
mod wire_tests {
    use super::*;
    #[test]
    fn exact_wire_spline_command() {
        let mut out = Vec::new();
        emit_sketch(
            &json!({"name":"Path", "plane":{"standard":"XY"},
            "splines":[{"id":"e1","degree":2,"points":[[0,0],[1,1],[2,0]],
                "knots":[0,0,0,1,1,1],"weights":[1,0.5,1]}]}),
            &[],
            &mut out,
            &mut Vec::new(),
        )
        .unwrap();
        assert_eq!(out[1]["command"], "sketch.spline.control_knots");
        assert_eq!(out[1]["params"]["weights"], json!([1, 0.5, 1]));
    }

    // SolidCraft names a spline's inner points p1, p2 and so on, so a free point p2 has to be there first.
    #[test]
    fn free_points_come_before_splines() {
        let mut out = Vec::new();
        emit_sketch(
            &json!({"name":"Ellipse", "plane":{"standard":"XY"},
            "points":[{"id":"p2","position":[0,0]}],
            "splines":[{"id":"s1","degree":2,"points":[[0,0],[1,1],[2,0]],"knots":[0,0,0,1,1,1]}]}),
            &[],
            &mut out,
            &mut Vec::new(),
        )
        .unwrap();
        assert_eq!(out[1]["command"], "sketch.point");
        assert_eq!(out[2]["command"], "sketch.spline.control_knots");
    }
}

#[cfg(test)]
mod profile_compatibility_tests {
    use super::*;

    #[test]
    fn collapsed_and_mixed_region_selections_refuse() {
        assert!(validate_region_selection(&json!({"source_region_count":2,
            "profiles":[{"loops":[{"outer":true,"curves":["outer"]}]}]}))
        .unwrap_err()
        .starts_with("sketch profile: the selected outlines would merge regions or cover a larger area than in Fusion"));
        assert!(
            validate_region_selection(&json!({"profiles":[{"point":[1,1]},
            {"loops":[{"outer":true,"curves":["outer"]}]}]}))
            .is_err()
        );
    }

    #[test]
    fn crossed_rectangle_cells_use_exact_region_points() {
        let item = json!({"name":"Crossed", "sketch":"s", "operation":"new",
            "extent":{"type":"distance", "distance_mm":10},
            "profiles":[{"point":[1,1]},{"point":[3,1]}]});
        let mut sketches = HashMap::new();
        sketches.insert("s".into(), "Crossed sketch".into());
        let mut out = Vec::new();
        emit_extrude(&item, &sketches, &mut out, &mut Vec::new()).unwrap();
        assert_eq!(out[0]["params"]["exact_regions"], json!(true));
        assert_eq!(
            out[0]["params"]["profiles"],
            json!([{"point":[1,1]},{"point":[3,1]}])
        );
    }

    #[test]
    fn a_crossed_circle_with_holes_is_picked_by_points_beside_curve_picks() {
        let region = |hole: &str, x: f64| {
            json!({"pick_point":[x, 8.0], "loops":[{"outer":true,"curves":["c7","l6"]},
                {"outer":false,"curves":[hole]}]})
        };
        let item = json!({"name":"Halves", "sketch":"s", "operation":"new",
            "extent":{"type":"distance", "distance_mm":10},
            "profiles":[region("c1", -4.0), region("c2", 4.0),
                {"loops":[{"outer":true,"curves":["c8"]}]}]});
        let mut sketches = HashMap::new();
        sketches.insert("s".into(), "Sketch2".into());
        let mut out = Vec::new();
        validate_region_selection(&item).unwrap();
        emit_extrude(&item, &sketches, &mut out, &mut Vec::new()).unwrap();
        assert_eq!(out[0]["params"]["exact_regions"], json!(true));
        assert_eq!(
            out[0]["params"]["profiles"],
            json!([{"point":[-4.0, 8.0]}, {"point":[4.0, 8.0]}, {"curves":["c8"]}])
        );
    }

    #[test]
    fn emboss_of_loop_picks_is_written_as_an_extrude_writes_them() {
        let mut model: Value =
            serde_json::from_str(include_str!("../../../tests/models/emboss.json")).unwrap();
        let outer = json!({"outer":true,"curves":["l1","l2","l3","l4"]});
        let hole = json!({"outer":false,"curves":["hole"]});
        model["timeline"][2]["parameters"]["profiles"] =
            json!([{"loops":[outer.clone()]}, {"loops":[outer.clone(), hole.clone()]}]);
        let script = emit(&model).unwrap().script;
        let commands = script["commands"].as_array().unwrap();
        let emboss = commands
            .iter()
            .find(|c| c["command"] == "solid.emboss")
            .unwrap();
        assert_eq!(
            emboss["params"]["profiles"],
            json!([{"curves":["l1","l2","l3","l4"]}, {"loops":[outer.clone(), hole.clone()]}])
        );
        // A region that shares its outer curves goes by its point.
        let mut profiles = |picks: Value| {
            model["timeline"][2]["parameters"]["profiles"] = picks;
            let script = emit(&model).unwrap().script;
            let commands = script["commands"].as_array().unwrap();
            let emboss = commands.iter().find(|c| c["command"] == "solid.emboss");
            emboss.unwrap()["params"]["profiles"].clone()
        };
        let loops = json!([outer, hole]);
        assert_eq!(
            profiles(json!([{"loops": loops, "pick_point": [1.0, 2.0]}])),
            json!([{"point": [1.0, 2.0]}])
        );
        // Picks that already have points stay as they are.
        let picked = json!([{"loops": loops, "point": [1.0, 2.0]}]);
        assert_eq!(profiles(picked.clone()), picked);
    }

    #[test]
    fn single_outer_loop_uses_curve_selection_but_holes_keep_loops() {
        let outer = json!({"outer":true,"curves":["a","b","c"]});
        assert_eq!(
            profiles_param(&json!({"profiles":[{"loops":[outer.clone()]}]})),
            Some(json!([{"curves":["a","b","c"]}]))
        );
        let region = json!({"loops":[outer,{"outer":false,"curves":["hole"]}]});
        assert_eq!(
            profiles_param(&json!({"profiles":[region.clone()]})),
            Some(json!([region]))
        );
    }
}

#[cfg(test)]
mod nested_placement_tests {
    use super::*;
    #[test]
    fn nested_rotations_and_translations() {
        // Rz(90), translation (10,20,30); Rx(90), translation (2,3,4).
        let a = [0., -1., 0., 10., 1., 0., 0., 20., 0., 0., 1., 30.];
        let b = [1., 0., 0., 2., 0., 0., -1., 3., 0., 1., 0., 4.];
        let ab = compose_placement(&a, &b);
        assert_eq!(ab, [0., 0., 1., 7., 1., 0., 0., 22., 0., 1., 0., 34.]);
        let c = [0., 0., 1., 5., 0., 1., 0., 6., -1., 0., 0., 7.];
        assert_eq!(
            compose_placement(&ab, &c),
            [-1., 0., 0., 14., 0., 0., 1., 27., 0., 1., 0., 40.]
        );
        let tree = json!([{"name":"outer", "visible":false, "matrix_mm":a,"children":[
            {"name":"middle", "visible":true,"matrix_mm":b,"children":[
                {"name":"leaf", "visible":true,"grounded":false,"matrix_mm":c,"document":"part"}]}]}]);
        let identity = [1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0.];
        let leaves = flatten_placements_recover(
            tree.as_array().unwrap(),
            &identity,
            "",
            0,
            true,
            &mut Vec::new(),
        )
        .unwrap();
        assert_eq!(leaves.len(), 1);
        assert_eq!(leaves[0]["visible"], json!(false));
        assert_eq!(leaves[0]["name"], "outer/middle/leaf");
        assert_eq!(
            leaves[0]["matrix_mm"],
            json!([-1., 0., 0., 14., 0., 0., 1., 27., 0., 1., 0., 40.])
        );
    }
}

#[cfg(test)]
mod assembly_recovery_tests {
    use super::*;

    #[test]
    fn invalid_placement_does_not_lose_sibling_and_duplicates_are_unique() {
        let matrix = json!([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]);
        let leaf = json!({"name":"Item", "document":"missing", "matrix_mm":matrix,
                          "visible":true, "grounded":false});
        let bad = json!({"name":"Bad", "matrix_mm":[]});
        let model = json!({"schema":MODEL_SCHEMA, "assembly":{
            "documents":{}, "occurrences":[bad, leaf.clone(), leaf]}});
        let emitted = emit(&model).unwrap();
        assert!(emitted
            .warnings
            .iter()
            .any(|s| s.contains("Bad") && s.contains("skipped")));
        assert!(emitted.warnings.iter().any(|s| s.contains("left empty")));
        assert!(emitted.infos.iter().any(|s| s.contains("Item (2)")));
        assert_eq!(
            arr_of(&emitted.script, "commands")
                .iter()
                .filter(|c| c["command"] == "occurrence.move")
                .count(),
            2
        );
    }

    #[test]
    fn a_component_never_has_the_name_of_an_id() {
        let mut used = HashSet::new();
        let mut name = |part: &str| component_name(part, "", "", &mut used);
        assert_eq!(name("0"), "0 (2)");
        assert_eq!(name("0"), "0 (3)");
        assert_eq!(name("17"), "17 (2)");
        assert_eq!(name("Root"), "Root (2)");
        // SolidCraft finds these by their name.
        for part in ["01", "+1", "1.5", "M3 x 8", "0:1"] {
            assert_eq!(name(part), part);
        }
    }

    #[test]
    fn metadata_errors_are_diagnostics() {
        let model = json!({"schema":MODEL_SCHEMA, "bodies":[{"volume_mm3":-1}],
            "assembly":{"documents":{}, "occurrences":[]}});
        assert!(emit(&model)
            .unwrap()
            .warnings
            .iter()
            .any(|s| s.contains("assembly measurements")));
    }
}

#[cfg(test)]
mod move_face_tests {
    use super::*;

    fn params(row: Value) -> Value {
        let model = json!({"schema": MODEL_SCHEMA, "timeline": [row]});
        let output = emit(&model).unwrap();
        arr_of(&output.script, "commands")
            .iter()
            .find(|c| c["command"] == "solid.transform_face")
            .unwrap()["params"]
            .clone()
    }

    #[test]
    fn emits_a_moved_and_a_turned_face() {
        assert_eq!(
            params(
                json!({"id":"t1", "name":"Move", "kind":"move_face", "body":"Body1",
                "face":[20,15,10], "translate":[1,0,0]})
            ),
            json!({"name":"Move", "body":"Body1", "face":[20,15,10], "translate":[1,0,0]})
        );
        assert_eq!(
            params(
                json!({"id":"t1", "name":"Turn", "kind":"move_face", "face":[20,15,10],
                "axis":[0,1,0], "origin":[0,0,10], "angle_deg":5.5})
            ),
            json!({"name":"Turn", "face":[20,15,10], "axis":[0,1,0], "origin":[0,0,10],
                "angle":5.5})
        );
    }
}

#[cfg(test)]
mod delete_face_tests {
    use super::*;

    #[test]
    fn emits_delete_faces_with_explicit_healing() {
        for heal in [true, false] {
            let model = json!({"schema": MODEL_SCHEMA, "timeline": [
                {"id":"t1", "name":"Delete", "kind":"delete_faces",
                 "faces":[[20,15,10],[10,0,0]], "heal":heal}
            ]});
            let output = emit(&model).unwrap();
            let command = arr_of(&output.script, "commands")
                .iter()
                .find(|c| c["command"] == "face.delete")
                .unwrap();
            assert_eq!(
                command["params"],
                json!({"name":"Delete",
                "faces":[[20,15,10],[10,0,0]], "heal":heal})
            );
            // Another body can touch the face, so a stated body goes along.
            let mut model = model.clone();
            model["timeline"][0]["body"] = json!("Body1");
            let output = emit(&model).unwrap();
            let command = arr_of(&output.script, "commands")
                .iter()
                .find(|c| c["command"] == "face.delete")
                .unwrap();
            assert_eq!(command["params"]["body"], json!("Body1"));
        }
    }
}

#[cfg(test)]
mod extent_offset_tests {
    use super::*;

    #[test]
    fn a_turned_cut_names_the_bodies_it_may_cut() {
        let sketches = HashMap::from([("s1".to_string(), "Profile".to_string())]);
        let mut item = json!({"name": "Drill", "sketch": "s1", "operation": "cut", "angle_deg": 360.0,
            "axis": {"type": "sketch_line", "entity": "l1"}, "targets": ["Plate"]});
        let mut out = Vec::new();
        emit_revolve(&item, &sketches, &mut out).unwrap();
        assert_eq!(out[0]["params"]["targets"], json!(["Plate"]));
        item.as_object_mut().unwrap().remove("targets");
        emit_revolve(&item, &sketches, &mut out).unwrap();
        assert!(out[1]["params"].get("targets").is_none());
    }

    #[test]
    fn emits_signed_to_object_offset() {
        for offset in [-2.5, 3.0] {
            let item = json!({"name":"Sweep", "sketch":"s", "operation":"new",
                "extent":{"type":"to_entity", "point_mm":[2,3,7], "to_offset":offset}});
            let mut commands = Vec::new();
            emit_extrude(
                &item,
                &HashMap::from([("s".into(), "Profile".into())]),
                &mut commands,
                &mut Vec::new(),
            )
            .unwrap();
            assert_eq!(commands[0]["params"]["to_offset"], json!(offset));
        }
    }

    fn wall(change: Value) -> Result<Value, String> {
        let mut item = json!({"name":"Wall", "sketch":"s", "operation":"new",
            "thin":{"thickness_mm":2.0, "side":"inside"},
            "extent":{"type":"distance", "distance_mm":10.0, "direction":"positive"}});
        for (key, value) in change.as_object().unwrap() {
            item[key] = value.clone();
        }
        let mut commands = Vec::new();
        emit_extrude(
            &item,
            &HashMap::from([("s".into(), "Profile".into())]),
            &mut commands,
            &mut Vec::new(),
        )?;
        Ok(commands[0]["params"].clone())
    }

    #[test]
    fn a_thin_wall_keeps_its_side_along_a_region_and_along_open_curves() {
        for side in ["center", "inside", "outside"] {
            let thin = json!({"thickness_mm":2.0, "side":side});
            let ring = wall(json!({"thin":thin, "profiles":[{"loops":[
                {"outer":true, "curves":["l1","l2","l3","l4"]}]}]}))
            .unwrap();
            assert_eq!(ring["side"], json!(side));
            assert_eq!(ring["profiles"], json!([{"curves":["l1","l2","l3","l4"]}]));
            assert!(ring.get("curves").is_none());
            let open = wall(json!({"thin":thin, "curves":["l1","l2"]})).unwrap();
            assert_eq!(
                (&open["thin"], &open["thickness"], &open["side"]),
                (&json!(true), &json!(2.0), &json!(side))
            );
            assert_eq!(open["curves"], json!(["l1", "l2"]));
            assert!(open.get("profiles").is_none());
        }
    }

    #[test]
    fn a_thin_wall_without_a_proven_side_or_with_two_outlines_is_refused() {
        for side in [json!("side_one"), json!(null)] {
            let thin = json!({"thickness_mm":2.0, "side":side});
            assert!(wall(json!({"thin":thin}))
                .unwrap_err()
                .contains("proven side"));
        }
        let flat = json!({"thickness_mm":0.0, "side":"inside"});
        assert!(wall(json!({"thin":flat}))
            .unwrap_err()
            .contains("proven side"));
        for change in [
            json!({"curves":[]}),
            json!({"curves":["l1"], "thin":null}),
            json!({"curves":["l1"], "profiles":[{"point":[1, 1]}]}),
        ] {
            assert!(wall(change).is_err());
        }
    }

    fn two_ends(distance2: f64) -> Result<Vec<Value>, String> {
        let item = json!({"name":"Post", "sketch":"s", "operation":"join", "taper_deg":0.0,
            "taper2_deg":2.0,
            "extent":{"type":"to_entity", "point_mm":[2,3,7], "distance2_mm":distance2}});
        let mut commands = Vec::new();
        emit_extrude(
            &item,
            &HashMap::from([("s".into(), "Profile".into())]),
            &mut commands,
            &mut Vec::new(),
        )?;
        Ok(commands)
    }

    #[test]
    fn an_object_on_one_side_keeps_the_distance_and_taper_of_the_other_side() {
        let commands = two_ends(5.0).unwrap();
        let params = &commands[0]["params"];
        assert_eq!(params["to"], json!([2, 3, 7]));
        assert_eq!(params["distance2"], json!(5.0));
        assert_eq!(params["taper2"], json!(2.0));
        assert!(params.get("direction").is_none() && params.get("distance").is_none());
        assert!(two_ends(-5.0).unwrap_err().contains("positive distance"));
    }

    #[test]
    fn spatial_sketch_commands_use_only_supported_parameters() {
        let item = json!({"name":"Path", "curves":[
            {"id":"w1", "type":"line", "points":[[0,0,0],[0,0,10]]},
            {"id":"w2", "type":"arc", "start":[0,0,10], "through":[1,0,11], "end":[2,0,10]},
            {"id":"w3", "type":"spline", "points":[[2,0,10],[3,0,11],[4,1,12],[5,2,13]]}
        ], "points":[{"id":"w4", "position":[7,8,9]}]});
        let mut out = Vec::new();
        emit_sketch_3d(&item, &mut out).unwrap();
        assert_eq!(
            out,
            vec![
                cmd("sketch.create3d", json!({"name":"Path"})),
                cmd("sketch.line3d", json!({"points":[[0,0,0],[0,0,10]]})),
                cmd(
                    "sketch.arc3d",
                    json!({"start":[0,0,10], "through":[1,0,11], "end":[2,0,10]})
                ),
                cmd(
                    "sketch.spline3d.control_point",
                    json!({"points":[[2,0,10],[3,0,11],[4,1,12],[5,2,13]]})
                ),
                cmd("sketch.point3d", json!({"point":[7,8,9]})),
                cmd("sketch.finish", json!({})),
            ]
        );
    }

    #[test]
    fn spatial_ids_and_line_point_counts_are_checked() {
        for curve in [
            json!({"id":"w2", "type":"line", "points":[[0,0,0],[1,1,1]]}),
            json!({"id":"w1", "type":"line", "points":[[0,0,0],[1,1,1],[2,2,2]]}),
            json!({"id":"w1", "type":"circle", "points":[[0,0,0],[1,1,1]]}),
        ] {
            let item = json!({"name":"Path", "curves":[curve], "points":[]});
            assert!(emit_sketch_3d(&item, &mut Vec::new()).is_err());
        }
    }

    #[test]
    fn spatial_sketch_visibility_and_suppression_use_the_normal_lifecycle() {
        let mut model: Value =
            serde_json::from_str(include_str!("../../../tests/models/sweep_3d.json")).unwrap();
        model["timeline"][1]["visible"] = json!(false);
        let emitted = emit(&model).unwrap();
        assert_eq!(emitted.hidden_sketches, vec!["Path"]);
        model["timeline"][1]["suppressed"] = json!(true);
        model["timeline"][2]["suppressed"] = json!(true);
        let emitted = emit(&model).unwrap();
        assert!(!emitted.script["commands"]
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["command"] == "sketch.create3d"));
    }
}
