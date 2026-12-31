//! `validate`: build a script in SolidCraft and compare each body with the
//! model's mass properties.

use crate::runs::{self, Folder, Ran};
use crate::surfaces::LEFT_OUT;
use serde_json::{json, Value};
use solidcraft_emit::{part_name, parts, SINGLE_PART};
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::ops::Range;
use std::path::{Path, PathBuf};
use std::process::Command;

/// Relative tolerance for volume, area and center of mass.
pub const TOLERANCE: f64 = 1e-4;

/// How far a body may reach out of its box in Fusion: a part of its size, or this many mm.
/// The two programs measure the box of a curved body a little differently.
const BOX_TOLERANCE: f64 = 1e-3;
const BOX_TOLERANCE_MM: f64 = 0.1;

/// Fusion's own volume of a solid with spline faces can be off at every accuracy. The model then has
/// the volume of a fine mesh too. This is how far SolidCraft's volume may be off that one ...
const MESH_TOLERANCE: f64 = 5e-5;
/// ... and how far that one may be off the volume that Fusion states.
const MESH_FROM_STATED: f64 = 1e-3;
/// The same for a solid in which an edge has no curve. Its faces don't meet there, and Fusion's volume of
/// such an imported solid was 4e-3 off.
const MESH_FROM_STATED_WITHOUT_CURVE: f64 = 6e-3;

fn mesh_from_stated(expected: &Value) -> f64 {
    match expected.get("edge_without_curve") {
        Some(Value::Bool(true)) => MESH_FROM_STATED_WITHOUT_CURVE,
        _ => MESH_FROM_STATED,
    }
}

/// The two programs measure the area of threads and other free-form faces a little differently. This is
/// how far it may be off for a body that is Fusion's own finished shape, when all else is right.
const STORED_AREA_TOLERANCE: f64 = 1e-3;

/// The volume of a body that is Fusion's own finished shape may be off by this much over its surface, in mm,
/// before the body counts as wrong. Such a body doesn't count as matching either: see [`slight`].
const SLIGHT_MM: f64 = 1e-3;

/// Beyond the ordinary tolerance, the center of such a body may be off by as much as its volume difference can
/// cause, and by no more than this, in mm. On a large thin sheet the difference alone would excuse a hole in
/// another place.
const SLIGHT_CENTER_MM: f64 = 5e-3;

/// Where [`run`] puts the part of each component into the assembly it checks.
const COMPONENTS: &str = "part_of_component";
/// The parts whose bodies the script writes as finished shapes, whatever steps the model has for them.
const STORED: &str = "stored_parts";
/// The parts with fixed changes in the script. Their original reading may be entirely stored,
/// but their replacements must meet the ordinary tolerances in the final comparison too.
pub const FIXED: &str = "fixed_parts";

/// Names the folder where SolidCraft keeps the files it read.
pub const IMPORT_CACHE: &str = "SOLIDCRAFT_IMPORT_CACHE_DIR";

/// The field of a report that says SolidCraft was stopped while it built the script.
pub const STOPPED: &str = "stopped";

/// How a report begins what SolidCraft said when it failed.
const FAILED: &str = "solidcraft-cli eval failed: ";

pub struct Report {
    /// Nothing is wrong. Some bodies can still differ slightly, and then `json["ok"]` is false.
    pub ok: bool,
    pub json: Value,
}

fn rel_error(actual: f64, expected: f64) -> f64 {
    (actual - expected).abs() / expected.abs().max(1e-12)
}

/// The volume of a fine mesh of a body, where it shows that Fusion's stated one is imprecise.
struct MeshVolume {
    volume: f64,
    /// How far SolidCraft's volume is off the mesh.
    built_off: f64,
    /// How far the mesh is off the volume that Fusion states.
    stated_off: f64,
}

/// How far a built volume is off Fusion's. Everything that judges a volume asks this.
struct VolumeOff {
    /// Against the volume that Fusion states.
    stated: f64,
    /// Only when the stated volume is too far off, and the mesh and SolidCraft agree on another one.
    /// It counts only for a body whose area, center, and box are right.
    mesh: Option<MeshVolume>,
}

fn volume_off(expected: &Value, stated: f64, built: f64) -> VolumeOff {
    let off = rel_error(built, stated);
    let mesh = expected
        .get("mesh_volume_mm3")
        .and_then(Value::as_f64)
        .filter(|mesh| off > TOLERANCE && stated > NO_VOLUME_MM3 && *mesh > NO_VOLUME_MM3)
        .map(|mesh| MeshVolume {
            volume: mesh,
            built_off: rel_error(built, mesh),
            stated_off: rel_error(mesh, stated),
        })
        .filter(|mesh| {
            mesh.built_off <= MESH_TOLERANCE && mesh.stated_off <= mesh_from_stated(expected)
        });
    VolumeOff { stated: off, mesh }
}

/// How far a built area and center are off the ones of a fine mesh, where only the mesh confirms them.
#[derive(Default)]
struct ByMesh {
    area: Option<f64>,
    center: Option<f64>,
    /// The center is further off than an imprecise one can be. Only the mesh is right about it then.
    center_misstated: bool,
}

/// The mesh speaks for the area and the center when it has the built volume. It has to be as close to Fusion's
/// own numbers as it has to be for the volume. A center can be off by any amount, though, where the volume and
/// the area that Fusion states agree with both SolidCraft and the mesh: Fusion then measured the same shape, and
/// two of three put its center in one place.
fn by_mesh(expected: &Value, actual: &Value) -> ByMesh {
    let number = |v: &Value, key: &str| v.get(key).and_then(Value::as_f64);
    let confirmed = match (
        number(expected, "mesh_volume_mm3"),
        number(actual, "volume_mm3"),
    ) {
        (Some(mesh), Some(built)) => {
            mesh > NO_VOLUME_MM3 && rel_error(built, mesh) <= MESH_TOLERANCE
        }
        _ => false,
    };
    if !confirmed || expected.get("bounds_mm").is_none() {
        return ByMesh::default();
    }
    let areas = match (
        number(expected, "area_mm2"),
        number(expected, "mesh_area_mm2"),
        number(actual, "area_mm2"),
    ) {
        (Some(stated), Some(mesh), Some(built)) => Some((
            rel_error(built, stated),
            rel_error(built, mesh),
            rel_error(mesh, stated),
        )),
        _ => None,
    };
    let scale = bbox_diagonal(actual).max(1e-9);
    let far = |a: [f64; 3], b: [f64; 3]| {
        (0..3)
            .map(|k| (a[k] - b[k]).abs() / scale)
            .fold(0.0, f64::max)
    };
    let center = match (
        vec3(expected.get("center_of_mass_mm")),
        vec3(expected.get("mesh_center_mm")),
        vec3(actual.get("center_of_mass")),
    ) {
        (Some(stated), Some(mesh), Some(built)) => {
            Some((far(built, stated), far(built, mesh), far(mesh, stated)))
        }
        _ => None,
    };
    let most = mesh_from_stated(expected);
    let only_mesh = |(stated, mesh, between): (f64, f64, f64)| {
        (stated > TOLERANCE && mesh <= MESH_TOLERANCE && between <= most).then_some(mesh)
    };
    let same_shape = areas.is_some_and(|(stated, mesh, between)| {
        stated <= TOLERANCE && mesh <= TOLERANCE && between <= TOLERANCE
    }) && match (number(expected, "volume_mm3"), number(actual, "volume_mm3")) {
        (Some(stated), Some(built)) => rel_error(built, stated) <= TOLERANCE,
        _ => false,
    };
    let misstated = center
        .filter(|&(_, mesh, between)| same_shape && mesh <= MESH_TOLERANCE && between > most)
        .map(|(_, mesh, _)| mesh);
    ByMesh {
        area: areas.and_then(only_mesh),
        center: center.and_then(only_mesh).or(misstated),
        center_misstated: misstated.is_some(),
    }
}

fn vec3(v: Option<&Value>) -> Option<[f64; 3]> {
    let a = v?.as_array()?;
    if a.len() != 3 {
        return None;
    }
    Some([a[0].as_f64()?, a[1].as_f64()?, a[2].as_f64()?])
}

fn bbox_diagonal(body: &Value) -> f64 {
    let (min, max) = (
        vec3(body.pointer("/bbox/min")),
        vec3(body.pointer("/bbox/max")),
    );
    match (min, max) {
        (Some(a), Some(b)) => ((0..3).map(|i| (b[i] - a[i]).powi(2)).sum::<f64>()).sqrt(),
        _ => 0.0,
    }
}

fn list(v: &Value, key: &str) -> Vec<Value> {
    v.get(key)
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default()
}

/// The bodies that a model lists under `key`. A row that is no object says nothing about a body.
fn body_rows(v: &Value, key: &str) -> Vec<Value> {
    let mut rows = list(v, key);
    rows.retain(Value::is_object);
    rows
}

/// A row-major 3x4 placement, or identity when the model states none.
fn placement(v: &Value) -> [f64; 12] {
    let mut m = [1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0.];
    if let Some(values) = v.get("matrix_mm").and_then(Value::as_array) {
        for (slot, value) in m.iter_mut().zip(values) {
            *slot = value.as_f64().unwrap_or(f64::NAN);
        }
    }
    m
}

fn compose(a: &[f64; 12], b: &[f64; 12]) -> [f64; 12] {
    let mut m = [0.0; 12];
    for row in 0..3 {
        for col in 0..4 {
            m[row * 4 + col] = (0..3).map(|k| a[row * 4 + k] * b[k * 4 + col]).sum::<f64>()
                + if col == 3 { a[row * 4 + 3] } else { 0.0 };
        }
    }
    m
}

/// A box as `[min, max]`.
fn bounds(v: Option<&Value>) -> Option<[[f64; 3]; 2]> {
    let corners = v?.as_array()?;
    Some([vec3(corners.first())?, vec3(corners.get(1))?])
}

/// The box around a box after placing it. It holds the body, and at right angles fits it.
fn placed_bounds(own: [[f64; 3]; 2], world: &[f64; 12]) -> [[f64; 3]; 2] {
    let mut placed = [[f64::INFINITY; 3], [f64::NEG_INFINITY; 3]];
    for corner in 0..8 {
        let p: Vec<f64> = (0..3).map(|k| own[(corner >> k) & 1][k]).collect();
        for k in 0..3 {
            let r = 4 * k;
            let at = world[r] * p[0] + world[r + 1] * p[1] + world[r + 2] * p[2] + world[r + 3];
            placed[0][k] = placed[0][k].min(at);
            placed[1][k] = placed[1][k].max(at);
        }
    }
    placed
}

/// Add the bodies under `key` of every placed part, each at its place in the assembly.
fn placed_bodies(
    key: &str,
    occurrences: &[Value],
    documents: &Value,
    parent: &[f64; 12],
    depth: usize,
    out: &mut Vec<Value>,
) {
    if depth > 60 {
        return;
    }
    for occurrence in occurrences {
        if occurrence["suppressed"].as_bool() == Some(true) {
            continue;
        }
        let world = compose(parent, &placement(occurrence));
        if let Some(id) = occurrence["document"].as_str() {
            let part = occurrence["name"].as_str().unwrap_or("?");
            for mut body in body_rows(&documents[id], key) {
                let name = body["name"].as_str().unwrap_or("?").to_string();
                body["name"] = json!(format!("{part}/{name}"));
                body["own_name"] = json!(name);
                body["part"] = json!(id);
                place_numbers(&mut body, &world);
                if let Some(again) = body.get_mut("recomputed").filter(|again| again.is_object()) {
                    place_numbers(again, &world);
                }
                out.push(body);
            }
        }
        placed_bodies(
            key,
            &list(occurrence, "children"),
            documents,
            &world,
            depth + 1,
            out,
        );
    }
}

/// Put the points and the box of a body row where the assembly has the part.
fn place_numbers(row: &mut Value, world: &[f64; 12]) {
    for key in ["center_of_mass_mm", "mesh_center_mm"] {
        if let Some(c) = vec3(row.get(key)) {
            let at = |r: usize| {
                world[r] * c[0] + world[r + 1] * c[1] + world[r + 2] * c[2] + world[r + 3]
            };
            row[key] = json!([at(0), at(4), at(8)]);
        }
    }
    if let Some(own) = bounds(row.get("bounds_mm")) {
        row["bounds_mm"] = json!(placed_bounds(own, world));
    }
}

/// The body as Fusion has it since it computed an outdated linked design again, when that is the shape
/// that SolidCraft built and the one from before isn't.
fn as_recomputed(expected: &Value, actual: &Value) -> Option<Value> {
    let again = expected.get("recomputed")?.as_object()?;
    let mut row = expected.clone();
    let own = row.as_object_mut()?;
    own.retain(|key, _| key != "recomputed" && key != "bounds_mm" && !key.starts_with("mesh_"));
    own.extend(again.clone());
    (distance(expected, actual) > TOLERANCE && distance(&row, actual) <= TOLERANCE).then_some(row)
}

/// The bodies the script must build: the part's own, or those of every placed part. An
/// assembly that lists none per part is compared with its own total. `key` is "bodies" for
/// the solids and "surface_bodies" for the surfaces.
fn expected_bodies(model: &Value, key: &str) -> Vec<Value> {
    let mut bodies = Vec::new();
    if let Some(assembly) = model.get("assembly") {
        placed_bodies(
            key,
            &list(assembly, "occurrences"),
            &assembly["documents"],
            &placement(&Value::Null),
            0,
            &mut bodies,
        );
    }
    if bodies.is_empty() {
        bodies = body_rows(model, key);
        if model.get("assembly").is_none() {
            for body in &mut bodies {
                body["part"] = json!(SINGLE_PART);
            }
        }
    }
    bodies
}

/// Whether the model names every surface body of `part`, or of some part when none is known. A
/// model without the list says nothing about surfaces, so what is built of them isn't judged.
fn lists_surfaces(model: &Value, part: Option<&str>) -> bool {
    let lists = |document: &Value| document.get("surface_bodies").is_some();
    match model
        .pointer("/assembly/documents")
        .and_then(Value::as_object)
    {
        Some(documents) => match part.and_then(|part| documents.get(part)) {
            Some(document) => lists(document),
            None => documents.values().any(lists),
        },
        None => lists(model),
    }
}

/// The part called `name`, when only one has that name.
fn only_part(model: &Value, matches: impl Fn(&str) -> bool) -> Option<&str> {
    let mut found = parts(model)
        .into_iter()
        .filter(|(_, document)| matches(part_name(document)));
    let (key, _) = found.next()?;
    found.next().is_none().then_some(key)
}

/// The part that a component of the script holds, as the writer of the script stated it.
/// `matches` can fit the two components of a part that is also placed mirrored.
fn stated_part(model: &Value, matches: impl Fn(&str) -> bool) -> Option<&str> {
    let mut found = model["assembly"][COMPONENTS]
        .as_object()?
        .iter()
        .filter(|(component, _)| matches(component))
        .filter_map(|(_, part)| part.as_str());
    let part = found.next()?;
    found.all(|other| other == part).then_some(part)
}

/// The part a qualified name such as `Body1 (Block)` belongs to.
fn part_of_name<'a>(model: &'a Value, name: &str) -> Option<&'a str> {
    if model.get("assembly").is_none() {
        return Some(SINGLE_PART);
    }
    let stated = stated_part(model, |component| name.contains(&format!("({component})")));
    if stated.is_some() {
        return stated;
    }
    only_part(model, |part| {
        name.contains(&format!("({part})")) || name.contains(&format!("({part} (mirrored))"))
    })
}

/// The part whose commands hold step `step` (counted from 1) of the script.
fn part_of_step<'a>(model: &'a Value, script: &Value, step: usize) -> Option<&'a str> {
    if model.get("assembly").is_none() {
        return Some(SINGLE_PART);
    }
    let before = script["commands"].as_array()?.get(..step)?;
    // The assembly's own steps follow the last part, after the root is made active again.
    if before
        .iter()
        .any(|c| c["command"] == "component.activate" && c["params"]["component"] == "root")
    {
        return None;
    }
    let creates = |c: &&Value| c["command"] == "component.create";
    let own = before.last()?;
    let created = if own["command"] == "parameters.add" {
        // A part's parameters come before its component.
        script["commands"].as_array()?[step..]
            .iter()
            .find(creates)?
    } else {
        before.iter().rev().find(creates)?
    };
    let component = created["params"]["name"].as_str()?;
    let stated = stated_part(model, |name| name == component);
    if stated.is_some() {
        return stated;
    }
    only_part(model, |part| {
        component == part || component.strip_suffix(" (mirrored)") == Some(part)
    })
}

/// The number of the step that stopped a script, from what `solidcraft-cli` printed.
pub(crate) fn failed_step(stderr: &str) -> Option<usize> {
    stderr.lines().find_map(|line| {
        let (_, rest) = line.split_once("step ")?;
        let (number, rest) = rest.split_once(" (")?;
        if !rest.contains("): ") {
            return None;
        }
        number.parse().ok()
    })
}

/// `text` with another number for the step that stopped the script, where it quotes SolidCraft about
/// one. The number is the place of the command in the script, so it changes with the script.
pub fn with_step(text: &str, number: impl Fn(usize) -> usize) -> String {
    let Some(said) = text.find(FAILED).map(|at| at + FAILED.len()) else {
        return text.to_string();
    };
    // As `failed_step` finds it: the first in a line.
    let mut line_start = said;
    for line in text[said..].split_inclusive('\n') {
        if let (Some(step), Some(at)) = (failed_step(line), line.find("step ")) {
            let start = line_start + at + "step ".len();
            let digits = text[start..]
                .bytes()
                .take_while(|byte| *byte != b' ')
                .count();
            return format!(
                "{}{}{}",
                &text[..start],
                number(step),
                &text[start + digits..]
            );
        }
        line_start += line.len();
    }
    text.to_string()
}

/// A color of single faces that SolidCraft can't place stops its script like any failing step,
/// but says nothing about the shape: take that step out of the script. Gives what to say about
/// it, or nothing when the step is another one.
pub fn drop_face_color(script: &mut Value, step: usize, problem: &str) -> Option<String> {
    let commands = script.get_mut("commands")?.as_array_mut()?;
    let at = step.checked_sub(1)?;
    let command = commands.get(at)?;
    if command["command"] != "appearance.assign" {
        return None;
    }
    let faces = command["params"]["faces"].as_array()?.len();
    let body = command["params"]["body"]
        .as_str()
        .unwrap_or("a body")
        .to_string();
    commands.remove(at);
    Some(format!(
        "{body}: the color of {faces} single faces couldn't be placed, so they have the body's color: {problem}"
    ))
}

/// What is hidden, the color of a whole body, a joint, or whether a part is grounded can stop the
/// script too, and says nothing about a shape. Without this no design at all would be saved, not even
/// one of finished shapes. Of several hidden things only the one that `problem` names is taken out.
/// Gives what to say about it, or nothing when the step is another one.
pub fn drop_extra(script: &mut Value, step: usize, problem: &str) -> Option<String> {
    let commands = script.get_mut("commands")?.as_array_mut()?;
    let at = step.checked_sub(1)?;
    let command = commands.get_mut(at)?;
    let named = |key: &str| command["params"][key].as_str().unwrap_or("").to_string();
    let note = match command["command"].as_str()? {
        "browser.visibility" => {
            for key in ["items", "features"] {
                let Some(items) = command["params"][key].as_array_mut() else {
                    continue;
                };
                let is_named = |item: &Value| {
                    item.as_str()
                        .is_some_and(|name| problem.contains(&format!("`{name}`")))
                };
                let count = items.len();
                if let Some(item) = items.iter().find(|item| is_named(item)).cloned() {
                    if count > 1 {
                        items.retain(|other| *other != item);
                        return Some(format!(
                            "{}: it is hidden in Fusion and shown in SolidCraft: {problem}",
                            item.as_str().unwrap_or("")
                        ));
                    }
                }
            }
            "What is hidden in Fusion is partly shown in SolidCraft".to_string()
        }
        "appearance.assign" if !command["params"]["faces"].is_array() => {
            "The color of a body couldn't be set".to_string()
        }
        "joint.create" | "joint.as_built" | "joint.motion_link" => format!(
            "{}: this joint is left out, and its parts stand where they are in Fusion",
            named("name")
        ),
        "occurrence.ground" => "A part that is grounded in Fusion can be moved".to_string(),
        _ => return None,
    };
    commands.remove(at);
    Some(format!("{note}: {problem}"))
}

/// Take commands out of `script` with `change`, and keep the places of the others that
/// `occurrence_visibility` states. The add-in leaves out the commands between two of them. Each command
/// carries its old place meanwhile, because two that follow each other can look the same.
pub fn keeping_places<T>(script: &mut Value, change: impl FnOnce(&mut Value) -> T) -> T {
    const PLACE: &str = "place before";
    if script.get("occurrence_visibility").is_none() {
        return change(script);
    }
    let commands = script["commands"].as_array_mut();
    let count = commands.as_ref().map_or(0, |commands| commands.len());
    for (place, command) in commands.into_iter().flatten().enumerate() {
        if let Some(command) = command.as_object_mut() {
            command.insert(PLACE.to_string(), json!(place));
        }
    }
    let changed = change(script);
    let mut kept = vec![false; count];
    for command in script["commands"].as_array_mut().into_iter().flatten() {
        let place = command
            .as_object_mut()
            .and_then(|command| command.remove(PLACE))
            .and_then(|place| usize::try_from(place.as_u64()?).ok());
        if let Some(kept) = place.and_then(|place| kept.get_mut(place)) {
            *kept = true;
        }
    }
    // For each old place, how many commands before it are left.
    let mut left = vec![0];
    let mut total = 0;
    for kept in kept {
        total += usize::from(kept);
        left.push(total);
    }
    let moved = |place: &mut Value| {
        let at = place.as_u64().and_then(|at| usize::try_from(at).ok());
        if let Some(new) = at.and_then(|at| left.get(at)) {
            *place = json!(new);
        }
    };
    let visibility = &mut script["occurrence_visibility"];
    for key in ["fallback_start", "fallback_end"] {
        moved(&mut visibility[key]);
    }
    for place in visibility["placements"]
        .as_array_mut()
        .into_iter()
        .flatten()
    {
        moved(place);
    }
    for hide in visibility["body_hides"]
        .as_array_mut()
        .into_iter()
        .flatten()
    {
        if let Some(place) = hide.get_mut("placement") {
            moved(place);
        }
    }
    changed
}

fn remove_thread(command: &mut Value) {
    if let Some(params) = command["params"].as_object_mut() {
        for name in ["thread", "thread_class", "hand"] {
            params.remove(name);
        }
    }
}

/// Whether a command only labels a cylinder with a cosmetic thread, which changes no shape.
fn is_thread_label(command: &Value) -> bool {
    command["command"] == "solid.thread" && command["params"]["modeled"] == false
}

/// Takes the thread labels that `wanted` picks out of the script, and gives their names.
fn remove_labels(
    commands: &mut Vec<Value>,
    mut wanted: impl FnMut(usize, &Value) -> bool,
) -> Vec<String> {
    let mut names = Vec::new();
    let mut index = 0;
    commands.retain(|command| {
        let drop = is_thread_label(command) && wanted(index, command);
        index += 1;
        if drop {
            let name = command["params"]["name"].as_str().unwrap_or("a thread");
            names.push(name.to_string());
        }
        !drop
    });
    names
}

/// The label of a cosmetic thread that SolidCraft doesn't take stops the script, and says nothing
/// about the shape: take it out. One whose size SolidCraft doesn't know goes wherever it is; any
/// other problem is a fault of this one cylinder. Gives what to say about it, or nothing when the
/// step is another one.
pub fn drop_thread_label(script: &mut Value, step: usize, problem: &str) -> Option<String> {
    let commands = script.get_mut("commands")?.as_array_mut()?;
    let at = step.checked_sub(1)?;
    let failed = commands
        .get(at)
        .filter(|command| is_thread_label(command))?;
    let key = |command: &Value| {
        let params = &command["params"];
        (params["designation"].clone(), params["class"].clone())
    };
    let wanted = key(failed);
    let alone = ["fit", "face", "body", "Body", "end"]
        .iter()
        .any(|word| problem.contains(word));
    let names = remove_labels(commands, |index, command| {
        index == at || (!alone && key(command) == wanted)
    });
    Some(format!(
        "{}: the label of the cosmetic thread {} couldn't be kept; the cylinder has the diameter Fusion gave it: {problem}",
        names.join(", "),
        wanted.0.as_str().unwrap_or("")
    ))
}

/// Without SolidCraft nobody has tried the cosmetic threads, and one that it refuses would stop
/// the script later. Leaves them all out. Gives what to say about it, or nothing without a thread.
pub fn drop_untried_threads(script: &mut Value) -> Option<String> {
    let commands = script.get_mut("commands")?.as_array_mut()?;
    let mut holes = remove_labels(commands, |_, _| true);
    for command in commands.iter_mut() {
        if command["command"] == "solid.hole" && command["params"]["thread"].is_string() {
            holes.push(
                command["params"]["name"]
                    .as_str()
                    .unwrap_or("a hole")
                    .to_string(),
            );
            remove_thread(command);
        }
    }
    (!holes.is_empty()).then(|| {
        format!(
            "{}: the cosmetic thread is left out, because SolidCraft wasn't there to try it; the diameter is the one Fusion gave it",
            holes.join(", ")
        )
    })
}

/// A cosmetic thread that SolidCraft doesn't take stops the script too, and says nothing about the
/// shape: leave it out of every hole that has the same one. Gives what to say about it, or nothing
/// when the step failed for another reason.
pub fn drop_hole_thread(script: &mut Value, step: usize, problem: &str) -> Option<String> {
    let commands = script.get_mut("commands")?.as_array_mut()?;
    let failed = commands.get(step.checked_sub(1)?)?;
    let key = |command: &Value| {
        let params = &command["params"];
        (command["command"] == "solid.hole" && params["thread"].is_string())
            .then(|| (params["thread"].clone(), params["thread_class"].clone()))
    };
    let wanted = key(failed)?;
    if !["thread", "tapped"]
        .iter()
        .any(|word| problem.contains(word))
    {
        return None;
    }
    // A diameter that doesn't fit the thread is a fault of this one hole.
    let only = problem.contains("diameter").then(|| step - 1);
    let mut holes = Vec::new();
    for (index, command) in commands.iter_mut().enumerate() {
        if key(command).as_ref() != Some(&wanted) || only.is_some_and(|only| only != index) {
            continue;
        }
        holes.push(
            command["params"]["name"]
                .as_str()
                .unwrap_or("a hole")
                .to_string(),
        );
        remove_thread(command);
    }
    Some(format!(
        "{}: the cosmetic thread {} couldn't be kept; the hole has the diameter Fusion cut: {problem}",
        holes.join(", "),
        wanted.0.as_str().unwrap_or("")
    ))
}

/// Whether a command only holds a sketch together. The curves are drawn by others.
fn holds_sketch(command: &Value) -> bool {
    command["command"].as_str().is_some_and(|id| {
        id.starts_with("sketch.constraint.")
            || id == "sketch.dimension"
            || id == "sketch.centerline"
    })
}

/// The commands of the sketch that `at` is in, from its start to its end.
fn sketch_around(commands: &[Value], at: usize) -> Option<(usize, usize)> {
    let start = commands[..at]
        .iter()
        .rposition(|command| command["command"] == "sketch.create")?;
    let length = commands[at..]
        .iter()
        .position(|command| command["command"] == "sketch.finish")?;
    Some((start, at + length))
}

/// A constraint or dimension that SolidCraft refuses stops its script too, but the curves are where
/// they belong without it: leave it out. At the second one of a sketch, all that are left in that
/// sketch go, so that this ends soon. `failed` holds the sketches that had one. Gives what to say
/// about it, or nothing when the step is another one.
pub fn drop_sketch_relation(
    script: &mut Value,
    step: usize,
    problem: &str,
    failed: &mut BTreeSet<(String, usize)>,
) -> Option<String> {
    let commands = script.get_mut("commands")?.as_array_mut()?;
    let at = step.checked_sub(1)?;
    let command = commands.get(at).filter(|command| holds_sketch(command))?;
    let what = command["command"]
        .as_str()
        .unwrap_or("")
        .trim_start_matches("sketch.")
        .replace("constraint.", "")
        .replace('_', " ");
    let (start, end) = sketch_around(commands, at)?;
    let sketch = commands[start]["params"]["name"]
        .as_str()
        .unwrap_or("a sketch")
        .to_string();
    // Sketches of two parts can have one name.
    let twins = commands[..start]
        .iter()
        .filter(|command| {
            command["command"] == "sketch.create" && command["params"]["name"] == sketch.as_str()
        })
        .count();
    if failed.insert((sketch.clone(), twins)) {
        commands.remove(at);
        return Some(format!(
            "sketch {sketch}: SolidCraft refused the {what}, so it is left out. The curves stay where they are: {problem}"
        ));
    }
    let mut index = 0;
    let mut count = 0;
    commands.retain(|command| {
        let gone = (at..end).contains(&index) && holds_sketch(command);
        index += 1;
        count += usize::from(gone);
        !gone
    });
    Some(format!(
        "sketch {sketch}: SolidCraft refused the {what} too, so the last {count} constraints and dimensions of the sketch are left out, and the curves stay where they are: {problem}"
    ))
}

/// Without SolidCraft nobody has tried the constraints and dimensions, and one that it refuses would
/// stop the script later. Leaves them all out. Gives what to say about it, or nothing without one.
pub fn drop_untried_relations(script: &mut Value) -> Option<String> {
    let commands = script.get_mut("commands")?.as_array_mut()?;
    let before = commands.len();
    commands.retain(|command| !holds_sketch(command));
    let count = before - commands.len();
    (count > 0).then(|| {
        format!(
            "{count} constraints and dimensions of sketches are left out, because SolidCraft wasn't there to try them; the curves are where Fusion has them"
        )
    })
}

fn add_once(names: &mut Vec<String>, name: &str) {
    if !names.iter().any(|n| n == name) {
        names.push(name.to_string());
    }
}

/// How far apart two bodies are: the largest difference among volume, area and center.
fn distance(expected: &Value, actual: &Value) -> f64 {
    let number = |v: &Value, key: &str| v.get(key).and_then(Value::as_f64);
    let (Some(stated), Some(built), Some(area), Some(built_area)) = (
        number(expected, "volume_mm3"),
        number(actual, "volume_mm3"),
        number(expected, "area_mm2"),
        number(actual, "area_mm2"),
    ) else {
        return f64::INFINITY;
    };
    let volume = volume_off(expected, stated, built);
    let volume = volume.mesh.map_or(volume.stated, |mesh| mesh.built_off);
    let meshed = by_mesh(expected, actual);
    let worst = volume.max(meshed.area.unwrap_or_else(|| rel_error(built_area, area)));
    if let Some(center) = meshed.center {
        return worst.max(center);
    }
    match (
        vec3(expected.get("center_of_mass_mm")),
        vec3(actual.get("center_of_mass")),
    ) {
        (Some(e), Some(a)) => {
            let scale = bbox_diagonal(actual).max(1e-9);
            (0..3)
                .map(|k| (a[k] - e[k]).abs() / scale)
                .fold(worst, f64::max)
        }
        // A body the model gives no center for is matched by size alone.
        (None, _) => worst,
        _ => f64::INFINITY,
    }
}

/// The box of a body that SolidCraft built.
fn built_bounds(actual: &Value) -> Option<[[f64; 3]; 2]> {
    bounds(Some(&json!([
        actual.pointer("/bbox/min"),
        actual.pointer("/bbox/max")
    ])))
}

/// How far a built body may be off its box in Fusion, in mm.
fn box_allowance(actual: &Value) -> f64 {
    (bbox_diagonal(actual) * BOX_TOLERANCE).max(BOX_TOLERANCE_MM)
}

/// Two measured solids at a fixed change, with names matched by the caller. Unlike a stored
/// finished part, these must agree at the ordinary tolerance, including their face counts.
pub fn same_solid(expected: &Value, actual: &Value) -> bool {
    let (Some(e), Some(a)) = (built_bounds(expected), built_bounds(actual)) else {
        return false;
    };
    let faces = expected["faces"].as_u64();
    let normalized = json!({"volume_mm3": expected["volume_mm3"],
        "area_mm2": expected["area_mm2"], "center_of_mass_mm": expected["center_of_mass"],
        "bounds_mm": e});
    faces.is_some()
        && faces == actual["faces"].as_u64()
        && vec3(expected.get("center_of_mass")).is_some()
        && distance(&normalized, actual) <= TOLERANCE
        && (0..3).all(|k| {
            (e[0][k] - a[0][k]).abs() <= box_allowance(actual)
                && (e[1][k] - a[1][k]).abs() <= box_allowance(actual)
        })
}

/// How far apart two surface bodies are, by area and by box: they have no volume or center.
pub fn surface_distance(expected: &Value, actual: &Value) -> f64 {
    let number = |v: &Value| v.get("area_mm2").and_then(Value::as_f64);
    let (Some(e), Some(a)) = (number(expected), number(actual)) else {
        return f64::INFINITY;
    };
    let area = rel_error(a, e);
    let Some(place) = bounds(expected.get("bounds_mm")) else {
        return area;
    };
    let Some(built) = built_bounds(actual) else {
        return f64::INFINITY;
    };
    let apart = (0..3)
        .map(|k| {
            (place[0][k] - built[0][k])
                .abs()
                .max((place[1][k] - built[1][k]).abs())
        })
        .fold(0.0, f64::max);
    if apart <= box_allowance(actual) {
        area
    } else {
        area.max(apart / bbox_diagonal(actual).max(1e-9))
            .max(2.0 * TOLERANCE)
    }
}

/// Note in `entry` whether a built body stays in its box in Fusion, and say when it doesn't.
fn check_box(
    named: &str,
    expected: &Value,
    actual: &Value,
    entry: &mut Value,
    problems: &mut Vec<String>,
) -> bool {
    let (Some(place), Some(built)) = (bounds(expected.get("bounds_mm")), built_bounds(actual))
    else {
        return true;
    };
    let outside = (0..3)
        .map(|k| (place[0][k] - built[0][k]).max(built[1][k] - place[1][k]))
        .fold(0.0, f64::max);
    let fits = outside <= box_allowance(actual);
    if !fits {
        problems.push(format!(
            "{named}: reaches {outside:.2} mm out of its place in Fusion"
        ));
    }
    entry["bounds_mm"] = json!({"expected": place, "actual": built, "outside_mm": outside,
        "ok": fits});
    fits
}

/// Put the built bodies in the model's order: SolidCraft lists them in its own. Gives the
/// body built for each expected one, and the bodies left over.
fn in_model_order(
    model: &Value,
    expected: &[Value],
    mut actual: Vec<Value>,
    apart: fn(&Value, &Value) -> f64,
) -> (Vec<Option<Value>>, Vec<Value>) {
    let mut order: Vec<Option<Value>> = vec![None; expected.len()];
    // Exact matches first, so that one wrong body does not take a right one's partner. Then the
    // bodies of the same part, so that it doesn't take another wrong body's partner either.
    // A surface that is left out of the finished shape can still come from the part's steps. Then it's an
    // exact match that no other body needs.
    for (pass, own, left_out) in [
        (TOLERANCE, false, false),
        (TOLERANCE, false, true),
        (f64::INFINITY, true, false),
        (f64::INFINITY, false, false),
    ] {
        let parts: Vec<Option<&str>> = actual
            .iter()
            .filter(|_| own)
            .map(|body| part_of_name(model, body["name"].as_str().unwrap_or("")))
            .collect();
        let mut left: Vec<usize> = (0..actual.len()).collect();
        for (slot, e) in order.iter_mut().zip(expected) {
            if slot.is_some() || e.get(LEFT_OUT).is_some() != left_out {
                continue;
            }
            let part = e.get("part").and_then(Value::as_str);
            let best = left
                .iter()
                .enumerate()
                .filter(|(_, i)| {
                    !own || part.is_some() && parts.get(**i).copied().flatten() == part
                })
                .filter_map(|(at, i)| Some((at, apart(e, actual.get(*i)?))))
                .min_by(|a, b| a.1.total_cmp(&b.1));
            if let Some((at, d)) = best {
                if d <= pass {
                    *slot = actual.get(left.remove(at)).cloned();
                }
            }
        }
        actual = left
            .into_iter()
            .filter_map(|i| actual.get(i).cloned())
            .collect();
    }
    (order, actual)
}

/// Compare the model's bodies with the bodies in `solidcraft-cli eval` output.
pub fn compare(model: &Value, eval: &Value) -> Report {
    let expected = expected_bodies(model, "bodies");
    let sheets = expected_bodies(model, "surface_bodies");
    let actual = list(eval, "bodies");
    let built_sheets = list(eval, "surface_bodies");
    let listed = built_sheets.iter().any(|body| {
        let name = body.get("name").and_then(Value::as_str).unwrap_or("?");
        lists_surfaces(model, part_of_name(model, name))
    });
    if expected.is_empty() && sheets.is_empty() && !listed {
        return Report {
            ok: false,
            json: json!({
                "ok": false,
                "compared": false,
                "tolerance": TOLERANCE,
                "bodies": [],
                "parts": [],
                "problems": [format!(
                    "the model lists no bodies, so there was nothing to compare; SolidCraft built {}",
                    actual.len()
                )],
            }),
        };
    }
    let built = actual.len();
    let (matched, extra) = in_model_order(model, &expected, actual, distance);
    let (matched_sheets, mut extra_sheets) =
        in_model_order(model, &sheets, built_sheets, surface_distance);
    extra_sheets.retain(|body| {
        let name = body.get("name").and_then(Value::as_str).unwrap_or("?");
        lists_surfaces(model, part_of_name(model, name))
    });
    let mut wrong: Vec<String> = Vec::new();
    let mut problems: Vec<String> = Vec::new();
    if expected.len() != built {
        problems.push(format!(
            "the model has {} bodies, SolidCraft built {built}",
            expected.len(),
        ));
    }
    let built = matched_sheets.iter().flatten().count() + extra_sheets.len();
    if sheets.len() != built {
        problems.push(format!(
            "the model has {} surface bodies, SolidCraft built {built}",
            sheets.len(),
        ));
    }
    let recomputed: Vec<Option<Value>> = expected
        .iter()
        .zip(matched.iter())
        .map(|(e, a)| {
            let part = e.get("part").and_then(Value::as_str);
            let a = a.as_ref()?;
            only_stored(model, part)
                .then(|| as_recomputed(e, a))
                .flatten()
        })
        .collect();
    let mut bodies = Vec::new();
    let mut notes: Vec<String> = Vec::new();
    // The placed copies of a part say the same about its bodies.
    let mut noted: BTreeSet<(Option<&str>, &str)> = BTreeSet::new();
    let mut noted_too: BTreeSet<(Option<&str>, &str)> = BTreeSet::new();
    let mut noted_center: BTreeSet<(Option<&str>, &str)> = BTreeSet::new();
    let mut slight_notes: Vec<String> = Vec::new();
    let mut noted_slight: BTreeSet<(Option<&str>, &str)> = BTreeSet::new();
    for (i, (e, a)) in expected.iter().zip(matched.iter()).enumerate() {
        let name = e.get("name").and_then(Value::as_str).unwrap_or("?");
        let part = e.get("part").and_then(Value::as_str);
        let Some(a) = a else {
            problems.push(format!("body {name}: SolidCraft did not build it"));
            if let Some(part) = part {
                add_once(&mut wrong, part);
            }
            bodies
                .push(json!({"index": i, "name": name, "part": part, "ok": false, "built": false}));
            continue;
        };
        let finished = only_stored(model, part);
        let again = recomputed[i].as_ref();
        let e = again.unwrap_or(e);
        let ev = e.get("volume_mm3").and_then(Value::as_f64);
        let av = a.get("volume_mm3").and_then(Value::as_f64);
        let ea = e.get("area_mm2").and_then(Value::as_f64);
        let aa = a.get("area_mm2").and_then(Value::as_f64);
        let ec = vec3(e.get("center_of_mass_mm"));
        let ac = vec3(a.get("center_of_mass"));
        let mut entry = json!({"index": i, "name": name, "part": part});
        if finished {
            entry["finished_shape"] = json!(true);
        }
        // Whether everything but the size of the volume is right.
        let mut body_ok = true;
        let mut volume_ok = false;
        let mut mesh = None;
        let mut area_off = None;
        let meshed = by_mesh(e, a);
        if let (Some(ev), Some(av)) = (ev, av) {
            let off = volume_off(e, ev, av);
            volume_ok = off.stated <= TOLERANCE;
            mesh = off.mesh;
            entry["volume_mm3"] = json!({"expected": ev, "actual": av, "rel_error": off.stated});
        } else {
            body_ok = false;
            problems.push(format!("body {name}: volume missing"));
        }
        if let (Some(ea), Some(aa)) = (ea, aa) {
            let err = rel_error(aa, ea);
            entry["area_mm2"] = json!({"expected": ea, "actual": aa, "rel_error": err});
            if let Some(off) = meshed.area {
                entry["area_mm2"]["mesh_rel_error"] = json!(off);
            } else if err > TOLERANCE && err <= STORED_AREA_TOLERANCE && finished {
                area_off = Some(err);
            } else {
                body_ok &= err <= TOLERANCE;
            }
        } else {
            body_ok = false;
            problems.push(format!("body {name}: area missing"));
        }
        let but_center = body_ok;
        let mut center_off = None;
        if let (Some(ec), Some(ac)) = (ec, ac) {
            let scale = bbox_diagonal(a).max(1e-9);
            let err = (0..3)
                .map(|k| (ac[k] - ec[k]).abs() / scale)
                .fold(0.0, f64::max);
            let center_ok = err <= TOLERANCE || meshed.center.is_some();
            if err > TOLERANCE {
                center_off = Some((0..3).map(|k| (ac[k] - ec[k]).powi(2)).sum::<f64>().sqrt());
            }
            body_ok &= center_ok;
            entry["center_of_mass_mm"] = json!({"expected": ec, "actual": ac, "rel_error": err});
            if let Some(off) = meshed.center {
                entry["center_of_mass_mm"]["mesh_rel_error"] = json!(off);
            }
        } else {
            body_ok = false;
            problems.push(format!("body {name}: center of mass missing"));
        }
        // A part turned about its own center keeps all the numbers above, but not its box.
        let fits = check_box(&format!("body {name}"), e, a, &mut entry, &mut problems);
        // Without a box in the model nothing says that it fits, so the mesh doesn't count then.
        let rest_ok = body_ok && fits && entry.get("bounds_mm").is_some();
        if let (true, None, Some(mesh)) = (rest_ok, area_off, mesh) {
            volume_ok = true;
            entry["volume_mm3"]["imprecise"] = json!(true);
            entry["volume_mm3"]["mesh"] = json!(mesh.volume);
            entry["volume_mm3"]["mesh_rel_error"] = json!(mesh.built_off);
            entry["volume_mm3"]["stated_rel_error"] = json!(mesh.stated_off);
            let own = e.get("own_name").and_then(Value::as_str).unwrap_or(name);
            if noted.insert((part, own)) {
                notes.push(imprecise_note(model, part, own, &mesh));
            }
        }
        // The size of the volume is all that is left to judge here, and a center that it can have moved. Only
        // what Fusion states counts for that: a mesh either settles all of it above, or nothing.
        let slight_fit = rest_ok
            || (but_center && center_off.is_some() && fits && entry.get("bounds_mm").is_some());
        if let (true, true, false, Some(ev), Some(av), Some(ea)) =
            (finished, slight_fit, volume_ok, ev, av, ea)
        {
            let over = (av - ev).abs() / ea.max(1e-12);
            let can_move = (av - ev).abs() * bbox_diagonal(a) / 2.0 / ev.max(NO_VOLUME_MM3);
            let too_far = center_off.is_some_and(|off| off > can_move.min(SLIGHT_CENTER_MM));
            let area_fits = entry["area_mm2"]["rel_error"]
                .as_f64()
                .is_some_and(|off| off <= STORED_AREA_TOLERANCE);
            if ev > NO_VOLUME_MM3 && over <= SLIGHT_MM && !too_far && area_fits {
                entry["ok"] = json!(false);
                entry["slight"] = json!(true);
                entry["over_surface_mm"] = json!(over);
                let own = e.get("own_name").and_then(Value::as_str).unwrap_or(name);
                if noted_slight.insert((part, own)) {
                    let moved = center_off
                        .map(|off| format!(" Its center of mass is {} mm away.", two_digits(off)))
                        .unwrap_or_default();
                    slight_notes.push(slight_note(
                        model,
                        part,
                        own,
                        [(av - ev).abs(), ev, over],
                        &moved,
                    ));
                }
                bodies.push(entry);
                continue;
            }
        }
        if rest_ok && volume_ok && area_off.is_none() {
            let too: Vec<&str> = [
                (meshed.area, "area_mm2", "area"),
                (meshed.center, "center_of_mass_mm", "center"),
            ]
            .into_iter()
            .filter(|(off, _, _)| off.is_some())
            .map(|(_, key, label)| {
                entry[key]["imprecise"] = json!(true);
                label
            })
            .filter(|label| *label != "center" || !meshed.center_misstated)
            .collect();
            let own = e.get("own_name").and_then(Value::as_str).unwrap_or(name);
            if !too.is_empty() && noted_too.insert((part, own)) {
                notes.push(imprecise_too_note(model, part, own, &too));
            }
            if let (true, Some(off)) = (meshed.center_misstated, center_off) {
                if noted_center.insert((part, own)) {
                    notes.push(center_note(model, part, own, off));
                }
            }
        }
        if let Some(off) = area_off {
            // Only a volume that agrees by itself, the center, and the box speak for such an area.
            if rest_ok && volume_ok {
                entry["area_mm2"]["imprecise"] = json!(true);
                let own = e.get("own_name").and_then(Value::as_str).unwrap_or(name);
                if noted.insert((part, own)) {
                    notes.push(area_note(model, part, own, off));
                }
            } else {
                body_ok = false;
            }
        }
        let mass_ok = body_ok && volume_ok;
        body_ok = mass_ok && fits;
        if body_ok && again.is_some() {
            let own = e.get("own_name").and_then(Value::as_str).unwrap_or(name);
            let note = recomputed_note(model, part, own);
            if !notes.contains(&note) {
                notes.push(note);
            }
        }
        if !mass_ok {
            problems.push(format!("body {name}: mass properties differ from Fusion (tolerance {TOLERANCE}); see body comparison"));
        }
        if let (false, Some(part)) = (body_ok, part) {
            add_once(&mut wrong, part);
        }
        entry["ok"] = json!(body_ok);
        bodies.push(entry);
    }
    for (e, a) in sheets.iter().zip(matched_sheets.iter()) {
        let name = e.get("name").and_then(Value::as_str).unwrap_or("?");
        let part = e.get("part").and_then(Value::as_str);
        let named = format!("surface body {name}");
        let mut entry = json!({"index": bodies.len(), "name": name, "part": part, "surface": true});
        let mut body_ok = false;
        let mut imprecise = None;
        if let Some(a) = a {
            let ea = e.get("area_mm2").and_then(Value::as_f64);
            let aa = a.get("area_mm2").and_then(Value::as_f64);
            if let (Some(ea), Some(aa)) = (ea, aa) {
                let err = rel_error(aa, ea);
                body_ok = err <= TOLERANCE;
                entry["area_mm2"] = json!({"expected": ea, "actual": aa, "rel_error": err});
                // As for the solids: Fusion's area of a stored shape can be that imprecise.
                if !body_ok && err <= STORED_AREA_TOLERANCE && only_stored(model, part) {
                    body_ok = true;
                    imprecise = Some(err);
                }
                if !body_ok {
                    problems.push(format!("{named}: area differs from Fusion (tolerance {TOLERANCE}); see body comparison"));
                }
            } else {
                problems.push(format!("{named}: area missing"));
            }
            body_ok &= check_box(&named, e, a, &mut entry, &mut problems);
            // Only the box speaks for such an area, so there has to be one.
            if body_ok && imprecise.is_some() && entry.get("bounds_mm").is_none() {
                body_ok = false;
                problems.push(format!("{named}: area differs from Fusion (tolerance {TOLERANCE}); see body comparison"));
            }
            if let (true, Some(off)) = (body_ok, imprecise) {
                entry["area_mm2"]["imprecise"] = json!(true);
                let own = e.get("own_name").and_then(Value::as_str).unwrap_or(name);
                if noted.insert((part, own)) {
                    notes.push(sheet_note(model, part, own, off));
                }
            }
        } else {
            problems.push(format!("{named}: SolidCraft did not build it"));
            entry["built"] = json!(false);
        }
        if let (false, Some(part)) = (body_ok, part) {
            add_once(&mut wrong, part);
        }
        entry["ok"] = json!(body_ok);
        bodies.push(entry);
    }
    let mut extras = Vec::new();
    for (surface, body) in extra
        .iter()
        .map(|body| (false, body))
        .chain(extra_sheets.iter().map(|body| (true, body)))
    {
        let name = body.get("name").and_then(Value::as_str).unwrap_or("?");
        let part = part_of_name(model, name);
        if let Some(part) = part {
            add_once(&mut wrong, part);
        }
        extras.push(json!({"name": name, "part": part, "surface": surface}));
    }
    let slight_bodies = bodies.iter().filter(|body| is_slight(body)).count();
    let ok = problems.is_empty()
        && bodies
            .iter()
            .all(|b| b["ok"] == json!(true) || is_slight(b));
    Report {
        ok,
        json: json!({
            "ok": ok && slight_bodies == 0,
            "slight": slight_bodies,
            "slight_notes": slight_notes,
            "compared": true,
            "tolerance": TOLERANCE,
            "bodies": bodies,
            "extra": extras,
            "parts": wrong,
            "problems": problems,
            "notes": notes,
        }),
    }
}

/// Whether a report's body is Fusion's own finished shape and differs so little that it counts neither as
/// matching nor as wrong.
pub fn is_slight(body: &Value) -> bool {
    body["slight"] == json!(true)
}

/// How many bodies of a report differ slightly.
pub fn slight(report: &Value) -> usize {
    report["slight"]
        .as_u64()
        .and_then(|count| usize::try_from(count).ok())
        .unwrap_or(0)
}

/// What a report says about them.
pub fn slight_notes(report: &Value) -> Vec<String> {
    list(report, "slight_notes")
        .iter()
        .filter_map(|note| note.as_str().map(str::to_string))
        .collect()
}

/// The document of the part with this key.
fn document_of<'a>(model: &'a Value, part: Option<&str>) -> Option<&'a Value> {
    parts(model)
        .into_iter()
        .find(|(key, _)| Some(*key) == part)
        .map(|(_, document)| document)
}

/// Whether the bodies of a part are finished shapes from Fusion, and no step builds them.
fn only_stored(model: &Value, part: Option<&str>) -> bool {
    let key = part.unwrap_or(SINGLE_PART);
    if list(model, STORED).iter().any(|stored| stored == key) {
        return true;
    }
    if list(model, FIXED).iter().any(|fixed| fixed == key) {
        return false;
    }
    let rows = document_of(model, part).and_then(|document| document["timeline"].as_array());
    let mut stored = false;
    for row in rows.into_iter().flatten() {
        if row["suppressed"] == json!(true) {
            continue;
        }
        if row["fixed"] == true {
            return false;
        }
        match row["kind"].as_str() {
            Some("base_step") => stored = true,
            Some("sketch" | "sketch_3d" | "construction_plane") => {}
            _ => return false,
        }
    }
    stored
}

/// How a note calls a body: with its part, when that is known.
fn place_of(model: &Value, part: Option<&str>, body: &str) -> String {
    match document_of(model, part) {
        Some(document) => format!("{}/{body}", part_name(document)),
        None => body.to_string(),
    }
}

/// What to say about a finished shape whose area the two programs measure differently.
fn area_note(model: &Value, part: Option<&str>, body: &str, off: f64) -> String {
    format!(
        "Info: {}: this body is Fusion's own finished shape and counts as right, although the area that SolidCraft measures is {:.4}% off the one that Fusion states; its volume, center of mass, and box agree",
        place_of(model, part, body),
        off * 100.0
    )
}

/// The same for a surface body, which has no volume.
fn sheet_note(model: &Value, part: Option<&str>, body: &str, off: f64) -> String {
    format!(
        "Info: {}: this surface body is Fusion's own finished shape and counts as right, although the area that SolidCraft measures is {:.4}% off the one that Fusion states; its box agrees",
        place_of(model, part, body),
        off * 100.0
    )
}

/// What to say about a body that is right although its volume isn't the one that Fusion states.
fn imprecise_note(model: &Value, part: Option<&str>, body: &str, mesh: &MeshVolume) -> String {
    let place = place_of(model, part, body);
    format!(
        "Info: {place}: the volume that Fusion states is the imprecise one, so this body counts as right: a fine mesh of it is {:.4}% off that volume, and SolidCraft's volume is {:.4}% off the mesh",
        mesh.stated_off * 100.0,
        mesh.built_off * 100.0
    )
}

/// `value` with as many decimals as it takes to show two digits of it.
fn two_digits(value: f64) -> String {
    let digits = (2..=9).find(|&n| value >= 10f64.powi(1 - n)).unwrap_or(9);
    format!("{value:.*}", usize::try_from(digits).unwrap_or(9))
}

/// What to say about a finished shape that differs slightly. It says neither "right" nor "wrong".
fn slight_note(
    model: &Value,
    part: Option<&str>,
    body: &str,
    [apart, stated, over]: [f64; 3],
    moved: &str,
) -> String {
    format!(
        "{}: this body came from Fusion as a finished shape. Its volume in SolidCraft differs from Fusion's by {} mm3 ({}%), about {} micrometers over its surface.{moved} Look at it before you use it.",
        place_of(model, part, body),
        two_digits(apart),
        two_digits(apart / stated * 100.0),
        two_digits(over * 1000.0)
    )
}

/// The same for its area and its center of mass, named in `what`.
fn imprecise_too_note(model: &Value, part: Option<&str>, body: &str, what: &[&str]) -> String {
    format!(
        "Info: {}: Fusion states an imprecise {} for this body, which counts as right: a fine mesh of it agrees with SolidCraft",
        place_of(model, part, body),
        what.join(" and ")
    )
}

/// The same for a center that Fusion states in a wrong place, `off` mm away.
fn center_note(model: &Value, part: Option<&str>, body: &str, off: f64) -> String {
    format!(
        "Info: {}: SolidCraft's body agrees with a fine mesh of Fusion's. Only the center of mass that Fusion states is {} mm away, so the body counts as right",
        place_of(model, part, body),
        two_digits(off)
    )
}

/// What to say about a finished shape that Fusion computed again when it wrote it.
fn recomputed_note(model: &Value, part: Option<&str>, body: &str) -> String {
    format!(
        "{}: the linked design is outdated in Fusion. Fusion computed this body again when it was exported, and the design has that shape, not the one on screen before. Update the linked design in Fusion to see it",
        place_of(model, part, body)
    )
}

/// What a report says about bodies that are right.
pub fn notes(report: &Value) -> Vec<String> {
    list(report, "notes")
        .iter()
        .filter_map(|note| note.as_str().map(str::to_string))
        .collect()
}

/// A volume below this, in mm3, is one that Fusion didn't measure.
const NO_VOLUME_MM3: f64 = 1e-6;

/// The most differences named for one part.
const DIFFERENCES_NAMED: usize = 3;

/// What a report's body is called.
fn called(body: &Value) -> &'static str {
    if body["surface"] == json!(true) {
        "surface body"
    } else {
        "body"
    }
}

/// What one body of a report differs in, and by how much.
fn body_differences(body: &Value) -> Vec<String> {
    let name = body["name"].as_str().unwrap_or("?");
    let kind = called(body);
    if is_slight(body) {
        return Vec::new();
    }
    if body["built"] == json!(false) {
        return vec![format!("SolidCraft did not build {kind} {name}")];
    }
    // No step of ours made such a body, so all its numbers are said, also those that agree.
    let finished = body["finished_shape"] == json!(true) && body["ok"] != json!(true);
    let mut found = Vec::new();
    // Fusion can state 0 for the volume of a solid, and then its center means nothing either.
    let unmeasured = body["volume_mm3"]["expected"]
        .as_f64()
        .is_some_and(|volume| volume.abs() < NO_VOLUME_MM3)
        && body["volume_mm3"]["actual"]
            .as_f64()
            .is_some_and(|volume| volume.abs() >= NO_VOLUME_MM3);
    if unmeasured {
        found.push(format!(
            "Fusion gives no volume and no usable center of mass for {kind} {name}"
        ));
    }
    let off = |value: &Value| {
        value["rel_error"]
            .as_f64()
            .filter(|error| finished || *error > TOLERANCE)
    };
    let mut numbers = Vec::new();
    for (key, label, unit) in [("volume_mm3", "volume", "mm3"), ("area_mm2", "area", "mm2")] {
        if unmeasured && key == "volume_mm3" {
            continue;
        }
        let value = &body[key];
        if value["imprecise"] == json!(true) {
            continue;
        }
        if let (Some(error), Some(expected), Some(actual)) = (
            off(value),
            value["expected"].as_f64(),
            value["actual"].as_f64(),
        ) {
            // As many decimals as it takes to show the difference: 0.5700 and 0.5711, not 0.57 twice.
            let digits = (2..=6)
                .find(|&n| format!("{actual:.n$}") != format!("{expected:.n$}"))
                .unwrap_or(6);
            numbers.push(if error <= TOLERANCE {
                format!("{kind} {name} {label} agrees ({actual:.2} {unit})")
            } else {
                format!(
                    "{kind} {name} {label} is {actual:.digits$} {unit}, not {expected:.digits$} ({:.3}% off)",
                    error * 100.0
                )
            });
        }
    }
    let center = &body["center_of_mass_mm"];
    if let (Some(_), Some(expected), Some(actual)) = (
        off(center).filter(|_| !unmeasured && center["imprecise"] != json!(true)),
        vec3(center.get("expected")),
        vec3(center.get("actual")),
    ) {
        let apart = (0..3)
            .map(|k| (actual[k] - expected[k]).powi(2))
            .sum::<f64>()
            .sqrt();
        numbers.push(format!(
            "{kind} {name} center of mass is {apart:.3} mm away"
        ));
    }
    if finished && !numbers.is_empty() {
        // One entry, so that the limit on the entries of a part cuts none of them off.
        found.push(numbers.join(", "));
    } else {
        found.append(&mut numbers);
    }
    if body["bounds_mm"]["ok"] == json!(false) {
        let outside = body["bounds_mm"]["outside_mm"].as_f64().unwrap_or(0.0);
        found.push(format!(
            "{kind} {name} reaches {outside:.2} mm out of its box"
        ));
    }
    if found.is_empty() && body["ok"] != json!(true) {
        found.push(format!("{kind} {name} lacks numbers to compare"));
    }
    found
}

/// What a report found wrong, in words.
pub struct Differences {
    /// Per part key.
    pub parts: BTreeMap<String, String>,
    /// What no part can be named for.
    pub others: Option<String>,
}

fn in_one_line(found: &[String]) -> String {
    let mut line = found[..found.len().min(DIFFERENCES_NAMED)].join("; ");
    if found.len() > DIFFERENCES_NAMED {
        line.push_str(&format!("; and {} more", found.len() - DIFFERENCES_NAMED));
    }
    line
}

pub fn differences(report: &Value) -> Differences {
    let mut parts: BTreeMap<String, Vec<String>> = BTreeMap::new();
    let mut others = Vec::new();
    let mut add = |part: Option<&str>, found: Vec<String>| {
        if found.is_empty() {
            return;
        }
        match part {
            Some(part) => parts.entry(part.to_string()).or_default().extend(found),
            None => others.extend(found),
        }
    };
    for body in list(report, "bodies") {
        add(body["part"].as_str(), body_differences(&body));
    }
    for body in list(report, "extra") {
        let name = body["name"].as_str().unwrap_or("?");
        add(
            body["part"].as_str(),
            vec![format!(
                "SolidCraft built an extra {} {name}",
                called(&body)
            )],
        );
    }
    Differences {
        parts: parts
            .into_iter()
            .map(|(part, found)| (part, in_one_line(&found)))
            .collect(),
        others: (!others.is_empty()).then(|| in_one_line(&others)),
    }
}

/// The report of a build that could not be run or read.
pub fn not_run(problem: &str) -> Report {
    Report {
        ok: false,
        json: json!({"ok": false, "compared": false, "tolerance": TOLERANCE, "bodies": [],
            "parts": [], "problems": [problem]}),
    }
}

/// The report of a script that SolidCraft wasn't started with, or was stopped with. The reason goes into
/// the script too, so that nothing else builds it.
pub fn not_built(why: &str) -> Report {
    let mut report = not_run(why);
    report.json[runs::NOT_BUILT] = json!(why);
    report
}

pub fn find_cli(explicit: Option<&Path>) -> String {
    if let Some(p) = explicit {
        return p.display().to_string();
    }
    match std::env::var("SOLIDCRAFT_CLI") {
        Ok(v) if !v.is_empty() => v,
        _ => "solidcraft-cli".to_string(),
    }
}

/// Run `solidcraft-cli eval` on `script` and compare with `model`. `part_of_component` gives the
/// part of each component of the script; it is empty for a script that is read from a file. `stored`
/// names the parts whose bodies the script writes as finished shapes.
///
/// With `alone`, other SolidCrafts run at the same time. SolidCraft keeps the last files it read in one
/// folder, where such runs would push out each other's, so this one gets a new folder of its own.
pub fn run(
    model: &Path,
    script: &Path,
    cli: Option<&Path>,
    part_of_component: &BTreeMap<String, String>,
    stored: &[&String],
    keep: Option<&Path>,
    alone: bool,
) -> Result<Report, String> {
    let model_text = std::fs::read_to_string(model)
        .map_err(|e| format!("cannot read {}: {e}", model.display()))?;
    let mut model_json: Value = serde_json::from_str(&model_text)
        .map_err(|e| format!("{} is not valid JSON: {e}", model.display()))?;
    if let Some(assembly) = model_json
        .get_mut("assembly")
        .and_then(Value::as_object_mut)
    {
        assembly.insert(COMPONENTS.to_string(), json!(part_of_component));
    }
    if let Some(model) = model_json.as_object_mut() {
        model.insert(STORED.to_string(), json!(stored));
    }
    let script_json = read_script(script);
    model_json[FIXED] = script_json[FIXED].clone();
    if let Some(why) = runs::too_many(&script_json) {
        return Ok(not_built(&why));
    }
    let cli = find_cli(cli);
    let folder = script.parent().unwrap_or_else(|| Path::new(""));
    let own_folder = if alone {
        Some(Folder::new("cache")?)
    } else {
        crate::imports::read_ahead(&script_json, folder, &cli);
        None
    };
    if let Some(design) = keep {
        match crate::kept::measure(script, &cli, design) {
            Ok(Some(mut eval)) => {
                join_lumps(&script_json, &mut eval);
                return Ok(compare(&model_json, &eval));
            }
            Ok(None) => {}
            Err(why) => return Ok(stopped(&why)),
        }
    }
    // Hiding a body changes no shape, and SolidCraft's name for the body of a copy isn't always
    // known, so the comparison goes without those commands. The add-in hides them by their place.
    let hides = hiding_steps(&script_json);
    let shown = match &hides {
        Some(range) => Some(without_steps(script, &script_json, range)?),
        None => None,
    };
    let measured = shown.as_deref().unwrap_or(script);
    // SolidCraft reads a script's stored-geometry STEP files relative to its
    // working folder, so run it from the script's folder.
    let mut command = Command::new(&cli);
    command.arg("eval");
    if let Some(own) = &own_folder {
        command.env(IMPORT_CACHE, own.path());
    }
    match (measured.parent(), measured.file_name()) {
        (Some(folder), Some(name)) if !folder.as_os_str().is_empty() => {
            command.current_dir(folder).arg(name);
        }
        _ => {
            command.arg(measured);
        }
    }
    let output = runs::output(&mut command);
    drop(own_folder);
    if let Some(shown) = &shown {
        let _ = std::fs::remove_file(shown);
    }
    let output = match output.map_err(|e| format!("cannot run {cli}: {e}"))? {
        Ran::Done(output) => output,
        Ran::Stopped(why) => return Ok(stopped(&why)),
    };
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let left_out = hides.unwrap_or(0..0);
        return Ok(failed(
            &model_json,
            &script_json,
            &output.stdout,
            &stderr,
            &left_out,
        ));
    }
    let eval: Value = serde_json::from_slice(&output.stdout)
        .map_err(|e| format!("solidcraft-cli eval printed invalid JSON: {e}"))?;
    let mut eval = eval;
    join_lumps(&script_json, &mut eval);
    Ok(compare(&model_json, &eval))
}

/// The report of a run that took too much memory. The same script would again.
fn stopped(why: &str) -> Report {
    let mut report = not_built(why);
    report.json[STOPPED] = json!(true);
    report
}

/// The commands of an assembly's script that only hide bodies, for a SolidCraft that can't hide them
/// by their place. The add-in leaves them out too (see `_hide_by_path` in runner.py).
fn hiding_steps(script: &Value) -> Option<Range<usize>> {
    let visibility = script.get("occurrence_visibility")?;
    let start = usize::try_from(visibility["fallback_start"].as_u64()?).ok()?;
    let end = usize::try_from(visibility["fallback_end"].as_u64()?).ok()?;
    let hides = script["commands"].as_array()?.get(start..end)?;
    let only_hides = hides.iter().all(|c| c["command"] == "browser.visibility");
    (!hides.is_empty() && only_hides).then_some(start..end)
}

/// Write `script` without the commands in `range` beside it, and give the new file.
fn without_steps(path: &Path, script: &Value, range: &Range<usize>) -> Result<PathBuf, String> {
    let mut commands = list(script, "commands");
    commands.drain(range.clone());
    let mut name = path.as_os_str().to_owned();
    name.push(".measured.json");
    let measured = PathBuf::from(name);
    std::fs::write(&measured, json!({ "commands": commands }).to_string())
        .map_err(|e| format!("cannot write {}: {e}", measured.display()))?;
    Ok(measured)
}

/// The commands of a script without those that only hide bodies.
pub fn building_commands(script: &Path) -> Vec<Value> {
    let script = read_script(script);
    let mut commands = list(&script, "commands");
    if let Some(range) = hiding_steps(&script) {
        commands.drain(range);
    }
    commands
}

fn read_script(script: &Path) -> Value {
    std::fs::read_to_string(script)
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or(Value::Null)
}

/// Fusion keeps separate lumps as one body and SolidCraft reads a body for each, so add them up
/// before comparing. The script names the lumps of a body in one `component.move_bodies`. An
/// open body has no volume: it is a surface body, and is listed apart under "surface_bodies".
/// An open mesh has none either, and is left out.
fn join_lumps(script: &Value, eval: &mut Value) {
    let mut first: HashMap<String, String> = Default::default();
    for command in list(script, "commands") {
        if command["command"] == "component.move_bodies" {
            let names: Vec<String> = list(&command["params"], "bodies")
                .iter()
                .filter_map(|name| name.as_str().map(String::from))
                .collect();
            for name in names.iter().skip(1) {
                first.insert(name.clone(), names[0].clone());
            }
        }
    }
    let (mut open, solids): (Vec<Value>, Vec<Value>) =
        list(eval, "bodies").into_iter().partition(|body| {
            body["volume_mm3"].as_f64().is_none() && body["area_mm2"].as_f64().is_some()
        });
    open.retain(|body| body["measured_by"] != "mesh");
    eval["bodies"] = Value::Array(joined(solids, &first));
    eval["surface_bodies"] = Value::Array(joined(open, &first));
}

/// Add each lump to the body that `first` names for it.
fn joined(bodies: Vec<Value>, first: &HashMap<String, String>) -> Vec<Value> {
    let number = |body: &Value, key: &str| body.get(key).and_then(Value::as_f64);
    let mut joined: Vec<Value> = Vec::new();
    for mut body in bodies {
        // A copy's body is named "name"@occ[id].
        let name = body["name"].as_str().unwrap_or("").to_string();
        let (own, copy) = match name
            .strip_prefix('"')
            .and_then(|rest| rest.split_once("\"@"))
        {
            Some((own, copy)) => (own.to_string(), Some(copy.to_string())),
            None => (name, None),
        };
        let whole = match first.get(&own) {
            Some(whole) => whole.clone(),
            // The first lump, which can come after the others.
            None if first.values().any(|whole| *whole == own) => own,
            None => {
                joined.push(body);
                continue;
            }
        };
        let whole = copy.map_or(whole.clone(), |copy| format!("\"{whole}\"@{copy}"));
        let Some(into) = joined.iter_mut().find(|b| b["name"] == whole.as_str()) else {
            body["name"] = json!(whole);
            joined.push(body);
            continue;
        };
        if let (Some(a), Some(b)) = (number(into, "volume_mm3"), number(&body, "volume_mm3")) {
            if let (Some(p), Some(q)) = (
                vec3(into.get("center_of_mass")),
                vec3(body.get("center_of_mass")),
            ) {
                let center: Vec<f64> = (0..3).map(|k| (p[k] * a + q[k] * b) / (a + b)).collect();
                into["center_of_mass"] = json!(center);
            }
            into["volume_mm3"] = json!(a + b);
        }
        if let (Some(a), Some(b)) = (number(into, "area_mm2"), number(&body, "area_mm2")) {
            into["area_mm2"] = json!(a + b);
        }
        for (key, pick) in [("min", f64::min as fn(f64, f64) -> f64), ("max", f64::max)] {
            let at = format!("/bbox/{key}");
            if let (Some(p), Some(q)) = (vec3(into.pointer(&at)), vec3(body.pointer(&at))) {
                into["bbox"][key] = json!([pick(p[0], q[0]), pick(p[1], q[1]), pick(p[2], q[2])]);
            }
        }
    }
    joined
}

/// What SolidCraft said, without its warnings when it also names an error. The warnings are about
/// bodies that it built, mostly of other parts, and stand before the error.
fn without_warnings(stderr: &str) -> String {
    let said = stderr.trim();
    if !said.lines().any(|line| line.starts_with("error:")) {
        return said.to_string();
    }
    said.lines()
        .filter(|line| !line.contains(": warning: ") || line.starts_with("error:"))
        .collect::<Vec<_>>()
        .join("\n")
}

/// The report of an `eval` that failed. A failing feature still leaves a measurement to
/// compare; a step that stops the script leaves only its number. `left_out` are the commands of
/// `script` that weren't run, so the steps after them have a higher number in `script`.
fn failed(
    model: &Value,
    script: &Value,
    stdout: &[u8],
    stderr: &str,
    left_out: &Range<usize>,
) -> Report {
    let problem = format!("{FAILED}{}", without_warnings(stderr));
    let measured = serde_json::from_slice::<Value>(stdout)
        .ok()
        .filter(|eval| eval["bodies"].is_array())
        .map(|mut eval| {
            join_lumps(script, &mut eval);
            eval
        });
    let step = if measured.is_none() {
        failed_step(stderr).map(|step| {
            if step > left_out.start {
                step + left_out.len()
            } else {
                step
            }
        })
    } else {
        None
    };
    let mut json = match &measured {
        Some(eval) => compare(model, eval).json,
        None => json!({"compared": false, "tolerance": TOLERANCE, "bodies": [], "parts": [],
            "problems": []}),
    };
    let mut wrong: Vec<String> = list(&json, "parts")
        .iter()
        .filter_map(Value::as_str)
        .map(str::to_string)
        .collect();
    if let Some(step) = step {
        if let Some(part) = part_of_step(model, script, step) {
            add_once(&mut wrong, part);
        }
        json["failed_step"] = json!(step);
    } else if measured.is_some() {
        for line in stderr.lines() {
            if let Some(part) = part_of_name(model, line) {
                add_once(&mut wrong, part);
            }
        }
    }
    let mut problems = list(&json, "problems");
    problems.push(json!(problem));
    json["ok"] = json!(false);
    json["parts"] = json!(wrong);
    json["problems"] = Value::Array(problems);
    Report { ok: false, json }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_quoted_step_gets_its_number_in_the_whole_script() {
        let said = "it stopped at step 3 (a): solidcraft-cli eval failed: a warning\nerror: step 14 (solid.fillet): no step 2 (x): y";
        assert_eq!(
            with_step(said, |step| step + 100),
            said.replace("step 14", "step 114")
        );
        for other in [
            "error: step 4 (solid.fillet): no",
            "solidcraft-cli eval failed: a crash",
        ] {
            assert_eq!(with_step(other, |step| step + 1), other);
        }
    }

    #[test]
    fn a_reason_leaves_out_warnings_about_other_bodies() {
        let warning =
            "x.json: step 3: warning: solid 'Other': 4 edges lie off their faces' surfaces";
        let error =
            "error: step 9 (solid.hole): `position` is not on a face\n  a second line: warning";
        assert_eq!(
            without_warnings(&format!("{warning}\n{warning}\n{error}\n")),
            error
        );
        assert_eq!(
            without_warnings("error: step 9 (a): said: warning: b"),
            "error: step 9 (a): said: warning: b"
        );
        assert_eq!(without_warnings(&format!("{warning}\n")), warning);
    }

    #[test]
    fn only_a_face_color_that_stops_the_script_is_taken_out() {
        let color = json!({"command": "appearance.assign", "params": {"bodies": ["Body1"], "color": [1, 2, 3]}});
        let faces = json!({"command": "appearance.assign", "params": {"body": "Body1", "faces": [[1, 2, 3]], "color": [4, 5, 6]}});
        let mut script = json!({"commands": [color.clone(), faces]});
        assert_eq!(drop_face_color(&mut script, 1, "no"), None);
        assert_eq!(drop_face_color(&mut script, 0, "no"), None);
        assert_eq!(drop_face_color(&mut script, 3, "no"), None);
        let note = drop_face_color(&mut script, 2, "no face there").unwrap();
        assert!(note.starts_with("Body1: ") && note.ends_with("no face there"));
        assert_eq!(script, json!({"commands": [color]}));
    }

    #[test]
    fn what_changes_no_shape_never_stops_the_design_from_being_saved() {
        let command = |id: &str, params: Value| json!({"command": id, "params": params});
        let block = command("solid.box", json!({"name": "Box1"}));
        let hide = |items: Value| {
            command(
                "browser.visibility",
                json!({"items": items, "visible": false}),
            )
        };
        let after = |second: Value, problem: &str| {
            let mut script = json!({"commands": [block.clone(), second]});
            let note = drop_extra(&mut script, 2, problem);
            (script["commands"].as_array().unwrap()[1..].to_vec(), note)
        };
        let (left, note) = after(hide(json!(["Lid", "pan "])), "no body `pan `");
        assert_eq!(left, [hide(json!(["Lid"]))]);
        assert!(note.unwrap().starts_with("pan : it is hidden in Fusion"));
        // The only one, and one that the problem doesn't name.
        assert!(after(hide(json!(["pan "])), "no body `pan `").0.is_empty());
        assert!(after(hide(json!(["Lid", "Pin"])), "no").0.is_empty());
        let color = command(
            "appearance.assign",
            json!({"bodies": ["Lid"], "color": [1, 2, 3]}),
        );
        assert!(after(color, "no").0.is_empty());
        for id in ["joint.create", "joint.as_built", "joint.motion_link"] {
            let (left, note) = after(command(id, json!({"name": "Hinge"})), "no such face");
            assert!(left.is_empty());
            assert!(note.unwrap().starts_with("Hinge: this joint is left out"));
        }
        assert!(after(command("occurrence.ground", json!({})), "no")
            .0
            .is_empty());
        // A step that makes a shape stays, and so does the color of single faces, which has its own note.
        let faces = command(
            "appearance.assign",
            json!({"body": "Lid", "faces": [[1, 2, 3]]}),
        );
        for other in [block.clone(), faces] {
            assert_eq!(after(other.clone(), "no"), (vec![other], None));
        }
        assert_eq!(drop_extra(&mut json!({"commands": []}), 1, "no"), None);
    }

    #[test]
    fn the_places_of_hidden_parts_follow_when_a_command_is_taken_out() {
        let command = |id: &str, name: &str| json!({"command": id, "params": {"name": name}});
        let label = |name: &str| json!({"command": "solid.thread", "params": {"name": name, "modeled": false}});
        let hide = |item: &str| json!({"command": "browser.visibility", "params": {"items": [item], "visible": false}});
        let mut hole = command("solid.hole", "Hole1");
        hole["params"]["thread"] = json!("M3");
        let whole = json!({
            "commands": [command("component.create", "Lid"), label("Thread1"), hole, label("Thread2"),
                command("occurrence.copy", "Pin"), hide("a sketch"), hide("Lid"), hide("Pin"),
                command("joint.create", "Hinge")],
            "occurrence_visibility": {"placements": [4], "body_hides": [{"placement": 0}, {"placement": 4}, {}],
                "fallback_start": 6, "fallback_end": 8}});
        let places = |script: &Value| script["occurrence_visibility"].clone();
        let mut script = whole.clone();
        keeping_places(&mut script, |_| ());
        assert_eq!(script, whole);
        // Both labels before the placement go, and the hole only loses its thread.
        assert!(keeping_places(&mut script, drop_untried_threads).is_some());
        assert_eq!(script["commands"].as_array().unwrap().len(), 7);
        assert_eq!(
            places(&script),
            json!({"placements": [2], "body_hides": [{"placement": 0}, {"placement": 2}, {}],
                "fallback_start": 4, "fallback_end": 6})
        );
        // Commands that look alike follow each other here: the range still starts and ends at its own.
        for (step, start, end) in [(6, 5, 7), (7, 6, 7), (8, 6, 7), (9, 6, 8)] {
            let mut script = whole.clone();
            assert!(keeping_places(&mut script, |script| drop_extra(script, step, "no")).is_some());
            let range = places(&script);
            assert_eq!(range["fallback_start"], start, "step {step}");
            assert_eq!(range["fallback_end"], end, "step {step}");
            let mut left = whole["commands"].as_array().unwrap().clone();
            left.remove(step - 1);
            assert_eq!(script["commands"], json!(left));
        }
    }

    #[test]
    fn a_refused_constraint_is_left_out_and_at_the_second_one_the_rest_of_its_sketch() {
        let command = |id: &str, params: Value| json!({"command": id, "params": params});
        let sketch = |name: &str| {
            vec![
                command("sketch.create", json!({"name": name})),
                command("sketch.line", json!({"ids": ["l1"]})),
                command("sketch.constraint.horizontal", json!({"line": "l1"})),
                command("sketch.constraint.vertical", json!({"line": "l1"})),
                command("sketch.dimension", json!({"entities": ["l1"]})),
                command("sketch.finish", json!({})),
            ]
        };
        let count = |script: &Value| script["commands"].as_array().unwrap().len();
        let commands = [sketch("A"), sketch("B")].concat();
        let mut script = json!({"commands": commands});
        let mut failed = BTreeSet::new();
        // Drawing a line says something about the shape.
        assert_eq!(
            drop_sketch_relation(&mut script, 2, "no", &mut failed),
            None
        );
        let note = drop_sketch_relation(&mut script, 3, "no", &mut failed).unwrap();
        assert!(note.starts_with("sketch A: SolidCraft refused the horizontal,"));
        assert_eq!(count(&script), 11);
        drop_sketch_relation(&mut script, 3, "no", &mut failed).unwrap();
        assert_eq!(count(&script), 9);
        assert_eq!(script["commands"][2]["command"], "sketch.finish");
        // The other sketch keeps its own.
        assert_eq!(
            script["commands"][5]["command"],
            "sketch.constraint.horizontal"
        );
        assert!(drop_untried_relations(&mut script)
            .unwrap()
            .starts_with("3 constraints and dimensions"));
        assert_eq!(count(&script), 6);
        assert_eq!(drop_untried_relations(&mut script), None);
    }

    #[test]
    fn a_thread_that_solidcraft_refuses_is_left_out_of_the_holes_that_have_it() {
        let hole = |name: &str, thread: &str| {
            json!({"command": "solid.hole", "params": {"name": name, "diameter": 5, "thread": thread,
                "thread_class": "6H", "hand": "left"}})
        };
        let plain =
            |name: &str| json!({"command": "solid.hole", "params": {"name": name, "diameter": 5}});
        let given = [
            hole("A", "M6x1"),
            hole("B", "M8x1.25"),
            hole("C", "M6x1"),
            plain("D"),
        ];
        let mut script = json!({"commands": given});
        assert_eq!(drop_hole_thread(&mut script, 1, "not on a face"), None);
        assert_eq!(drop_hole_thread(&mut script, 4, "unknown thread"), None);
        let note = drop_hole_thread(&mut script, 1, "unknown thread").unwrap();
        assert!(
            note.starts_with("A, C: ") && note.contains("M6x1"),
            "{note}"
        );
        assert_eq!(
            script,
            json!({"commands": [plain("A"), given[1], plain("C"), plain("D")]})
        );
    }

    #[test]
    fn a_thread_label_that_solidcraft_refuses_is_taken_out() {
        let label = |name: &str, size: &str, modeled: bool| {
            json!({"command": "solid.thread", "params": {"name": name, "designation": size,
                "class": "6g", "modeled": modeled}})
        };
        let given = [
            label("A", "M6x1", false),
            label("B", "M8x1.25", false),
            label("C", "M6x1", false),
            label("D", "M6x1", true),
        ];
        let mut script = json!({"commands": given});
        assert_eq!(drop_thread_label(&mut script, 4, "unknown thread"), None);
        assert_eq!(drop_thread_label(&mut script, 0, "unknown thread"), None);
        let mut one = script.clone();
        let note = drop_thread_label(&mut one, 1, "it does not fit a 9 mm shaft").unwrap();
        assert!(note.starts_with("A: ") && note.contains("M6x1"), "{note}");
        assert_eq!(one, json!({"commands": [given[1], given[2], given[3]]}));
        let note = drop_thread_label(&mut script, 1, "unknown thread").unwrap();
        assert!(note.starts_with("A, C: "), "{note}");
        assert_eq!(script, json!({"commands": [given[1], given[3]]}));
        let note = drop_untried_threads(&mut script).unwrap();
        assert!(note.starts_with("B: "), "{note}");
        assert_eq!(script, json!({"commands": [given[3]]}));
    }

    #[test]
    fn a_wrong_diameter_costs_only_its_own_hole_the_thread() {
        let hole = |name: &str| json!({"command": "solid.hole", "params": {"name": name, "diameter": 5, "thread": "M6x1"}});
        let plain =
            |name: &str| json!({"command": "solid.hole", "params": {"name": name, "diameter": 5}});
        let mut script = json!({"commands": [hole("A"), hole("B")]});
        let note = drop_hole_thread(&mut script, 2, "the drill diameter doesn't fit thread M6x1");
        assert!(note.unwrap().starts_with("B: "));
        assert_eq!(script, json!({"commands": [hole("A"), plain("B")]}));
        let note = drop_untried_threads(&mut script).unwrap();
        assert!(note.starts_with("A: "), "{note}");
        assert_eq!(script, json!({"commands": [plain("A"), plain("B")]}));
        assert_eq!(drop_untried_threads(&mut script), None);
    }

    #[test]
    fn separate_lumps_are_compared_as_the_one_body_fusion_has() {
        let script = json!({"commands": [
            {"command": "component.move_bodies", "params": {"bodies": ["Clip (Part)", "Clip (2) (Part)"]}}]});
        let lump = |name: &str, volume: f64, x: f64| {
            json!({"name": name, "volume_mm3": volume, "area_mm2": 6.0, "center_of_mass": [x, 0.0, 0.0],
                "bbox": {"min": [x - 1.0, 0.0, 0.0], "max": [x + 1.0, 1.0, 1.0]}})
        };
        let mut eval = json!({"bodies": [
            lump("Clip (Part)", 1.0, 0.0), lump("Clip (2) (Part)", 3.0, 4.0),
            lump("\"Clip (2) (Part)\"@occ[7]", 3.0, 14.0), lump("\"Clip (Part)\"@occ[7]", 1.0, 10.0),
            {"name": "Sheet (Part)", "volume_mm3": null, "area_mm2": 2.0}]});
        join_lumps(&script, &mut eval);
        let bodies = eval["bodies"].as_array().unwrap();
        assert_eq!(bodies.len(), 2);
        for (body, name, x) in [
            (&bodies[0], "Clip (Part)", 0.0),
            (&bodies[1], "\"Clip (Part)\"@occ[7]", 10.0),
        ] {
            assert_eq!(body["name"], name);
            assert_eq!(body["volume_mm3"], json!(4.0));
            assert_eq!(body["area_mm2"], json!(12.0));
            assert_eq!(body["center_of_mass"], json!([x + 3.0, 0.0, 0.0]));
            assert_eq!(body["bbox"]["min"][0], json!(x - 1.0));
            assert_eq!(body["bbox"]["max"][0], json!(x + 5.0));
        }
    }

    fn model() -> Value {
        json!({"bodies": [{"name": "Body1", "volume_mm3": 12000.0, "area_mm2": 3800.0,
            "center_of_mass_mm": [20.0, 15.0, 5.0]}]})
    }

    fn eval(volume: f64) -> Value {
        json!({"bodies": [{"volume_mm3": volume, "area_mm2": 3800.0,
            "center_of_mass": [20.0, 14.999999999999998, 5.0],
            "bbox": {"min": [0.0, 0.0, 0.0], "max": [40.0, 30.0, 10.0]}}]})
    }

    #[test]
    fn matching_bodies_pass() {
        assert!(compare(&model(), &eval(12000.0)).ok);
    }

    #[test]
    fn a_wrong_volume_fails() {
        let report = compare(&model(), &eval(11000.0));
        assert!(!report.ok);
        assert_eq!(report.json["bodies"][0]["ok"], json!(false));
    }

    #[test]
    fn a_finished_shape_that_changed_since_it_was_on_screen_is_reported() {
        // The model has what Fusion showed before the export; the shape can be from after a change.
        let mut model = model();
        model["timeline"] = json!([{"id": "stored", "kind": "base_step", "name": "Block",
            "step_bodies": [{"name": "Body1", "step_text": "STEP"}]}]);
        assert!(compare(&model, &eval(12000.0)).ok);
        let report = compare(&model, &eval(18000.0));
        assert!(!report.ok);
        assert_eq!(
            differences(&report.json).parts[SINGLE_PART],
            "body Body1 volume is 18000.00 mm3, not 12000.00 (50.000% off), body Body1 area agrees (3800.00 mm2), body Body1 center of mass is 0.000 mm away"
        );
    }

    #[test]
    fn a_small_difference_is_shown_with_enough_decimals() {
        let body = json!({"name": "Body1", "ok": false,
            "volume_mm3": {"expected": 0.5711, "actual": 0.5722, "rel_error": 0.0011 / 0.5711},
            "area_mm2": {"expected": 4.78, "actual": 4.83, "rel_error": 0.05 / 4.78}});
        let said = body_differences(&body).join("; ");
        assert!(
            said.contains("volume is 0.572 mm3, not 0.571 (0.193% off)"),
            "{said}"
        );
        assert!(
            said.contains("area is 4.83 mm2, not 4.78 (1.046% off)"),
            "{said}"
        );
    }

    fn assembly(second: Value) -> Value {
        let part = model();
        json!({"bodies": [], "assembly": {"documents": {"c1": part}, "occurrences": [
            {"name": "A:1", "document": "c1", "suppressed": false,
             "matrix_mm": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]},
            {"name": "Sub:1", "suppressed": false,
             "matrix_mm": [1, 0, 0, 100, 0, 1, 0, 0, 0, 0, 1, 0],
             "children": [{"name": "A:2", "document": "c1", "suppressed": false,
                           "matrix_mm": second}]}]}})
    }

    fn built(centers: &[[f64; 3]]) -> Value {
        let bodies: Vec<Value> = centers
            .iter()
            .map(|c| {
                json!({"volume_mm3": 12000.0, "area_mm2": 3800.0, "center_of_mass": c,
                    "bbox": {"min": [0.0, 0.0, 0.0], "max": [40.0, 30.0, 10.0]}})
            })
            .collect();
        json!({ "bodies": bodies })
    }

    #[test]
    fn an_assembly_compares_each_part_where_it_stands() {
        // The nested part is turned a quarter about Z: (20, 15, 5) goes to (-15, 20, 5).
        let model = assembly(json!([0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0]));
        let right = built(&[[85.0, 20.0, 5.0], [20.0, 15.0, 5.0]]);
        let report = compare(&model, &right);
        assert!(report.ok, "{}", report.json);
        assert_eq!(report.json["bodies"][1]["name"], json!("A:2/Body1"));
        let moved = built(&[[85.0, 20.0, 35.0], [20.0, 15.0, 5.0]]);
        let report = compare(&model, &moved);
        assert!(!report.ok);
        assert_eq!(report.json["bodies"][0]["ok"], json!(true));
        assert_eq!(report.json["bodies"][1]["ok"], json!(false));
    }

    #[test]
    fn a_mirrored_placement_compares_the_mirrored_center_and_names_its_part() {
        let mut model = assembly(json!([-1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]));
        let report = compare(&model, &built(&[[80.0, 15.0, 5.0], [20.0, 15.0, 5.0]]));
        assert!(report.ok, "{}", report.json);
        model["assembly"]["documents"]["c1"]["source"] = json!({"document": "Block"});
        assert_eq!(part_of_name(&model, "Body1 (Block (mirrored))"), Some("c1"));
        let script = json!({"commands": [
            {"command": "component.create", "params": {"name": "Block (mirrored)"}},
            {"command": "solid.mirror", "params": {}},
        ]});
        assert_eq!(part_of_step(&model, &script, 2), Some("c1"));
    }

    #[test]
    fn a_stopped_step_names_its_part_among_parts_of_the_same_name() {
        let mut model = assembly(json!([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]));
        let block = model["assembly"]["documents"]["c1"].clone();
        model["assembly"]["documents"] = json!({"c1": block, "c2": block, "c3": block});
        for key in ["c1", "c2", "c3"] {
            model["assembly"]["documents"][key]["source"] = json!({"document": "Block"});
        }
        // Only a placed part counts, so each of them stands somewhere.
        model["assembly"]["occurrences"][1]["children"][0]["document"] = json!("c2");
        let mut third = model["assembly"]["occurrences"][0].clone();
        third["name"] = json!("A:3");
        third["document"] = json!("c3");
        model["assembly"]["occurrences"]
            .as_array_mut()
            .unwrap()
            .push(third);
        let script = json!({"commands": [
            {"command": "component.create", "params": {"name": "Block"}},
            {"command": "solid.extrude", "params": {}},
            {"command": "component.create", "params": {"name": "Block (2)"}},
            {"command": "face.delete", "params": {}},
            {"command": "component.create", "params": {"name": "Block (mirrored)"}},
            {"command": "solid.mirror", "params": {}},
        ]});
        // Only the names: three parts fit, so none is named.
        assert_eq!(part_of_step(&model, &script, 2), None);
        model["assembly"][COMPONENTS] =
            json!({"Block": "c1", "Block (2)": "c2", "Block (mirrored)": "c1"});
        assert_eq!(part_of_step(&model, &script, 2), Some("c1"));
        assert_eq!(part_of_step(&model, &script, 4), Some("c2"));
        assert_eq!(part_of_step(&model, &script, 6), Some("c1"));
        assert_eq!(part_of_name(&model, "Body1 (Block (2))"), Some("c2"));
        assert_eq!(part_of_name(&model, "\"Body1 (Block)\"@occ[7]"), Some("c1"));
        let stderr = "error: step 4 (face.delete): invalid input: Delete Face";
        assert_eq!(
            failed(&model, &script, b"", stderr, &(0..0)).json["parts"],
            json!(["c2"])
        );
    }

    #[test]
    fn a_part_turned_about_its_own_center_is_noticed() {
        // A quarter turn about Z through (20, 15): the center stays, the 40 x 30 box doesn't.
        let mut model = assembly(json!([0, -1, 0, -65, 1, 0, 0, -5, 0, 0, 1, 0]));
        model["assembly"]["documents"]["c1"]["bodies"][0]["bounds_mm"] =
            json!([[0.0, 0.0, 0.0], [40.0, 30.0, 10.0]]);
        let body = |min: [f64; 3], max: [f64; 3]| {
            let center: Vec<f64> = (0..3).map(|k| (min[k] + max[k]) / 2.0).collect();
            json!({"volume_mm3": 12000.0, "area_mm2": 3800.0, "center_of_mass": center,
                "bbox": {"min": min, "max": max}})
        };
        let first = body([0.0, 0.0, 0.0], [40.0, 30.0, 10.0]);
        let turned = json!({"bodies": [first, body([5.0, -5.0, 0.0], [35.0, 35.0, 10.0])]});
        let report = compare(&model, &turned);
        assert!(report.ok, "{}", report.json);
        let unturned = json!({"bodies": [first, body([0.0, 0.0, 0.0], [40.0, 30.0, 10.0])]});
        let report = compare(&model, &unturned);
        assert_eq!(report.json["bodies"][0]["ok"], json!(true));
        assert_eq!(report.json["bodies"][1]["ok"], json!(false));
        assert_eq!(
            report.json["bodies"][1]["bounds_mm"]["outside_mm"],
            json!(5.0)
        );
    }

    #[test]
    fn bodies_of_one_part_match_in_any_order() {
        let body = |name: &str, x: f64| {
            json!({"name": name, "volume_mm3": 12000.0, "area_mm2": 3800.0,
                "center_of_mass_mm": [x, 15.0, 5.0]})
        };
        let model = json!({"bodies": [body("Body1", 20.0), body("Body2", 120.0)]});
        let report = compare(&model, &built(&[[120.0, 15.0, 5.0], [20.0, 15.0, 5.0]]));
        assert!(report.ok, "{}", report.json);
        assert_eq!(report.json["bodies"][1]["name"], json!("Body2"));
        // Two bodies at one place are not a match for bodies at two places.
        let report = compare(&model, &built(&[[20.0, 15.0, 5.0], [20.0, 15.0, 5.0]]));
        assert!(!report.ok);
    }

    #[test]
    fn a_wrong_body_is_compared_with_the_one_of_its_own_part() {
        let part = |name: &str, volume: f64, x: f64| {
            json!({"source": {"document": name}, "bodies": [{"name": "Body1", "volume_mm3": volume,
                "area_mm2": 3800.0, "center_of_mass_mm": [x, 15.0, 5.0]}]})
        };
        let place = |key: &str| {
            json!({"name": format!("{key}:1"), "document": key, "suppressed": false,
                "matrix_mm": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]})
        };
        // Fusion states no volume for the first part, so the other part's body is nearer to it.
        let model = json!({"assembly": {
            "documents": {"c1": part("Motor", 1e-3, 20.0), "c2": part("Jig", 5000.0, 20.0)},
            "occurrences": [place("c1"), place("c2")]}});
        let mut eval = built(&[[20.0, 15.0, 5.0], [20.0, 15.0, 5.0]]);
        for (at, name, volume) in [(0, "Body1 (Motor)", 12000.0), (1, "Body1 (Jig)", 5010.0)] {
            eval["bodies"][at]["name"] = json!(name);
            eval["bodies"][at]["volume_mm3"] = json!(volume);
        }
        let report = compare(&model, &eval);
        for (at, volume) in [(0, 12000.0), (1, 5010.0)] {
            let body = &report.json["bodies"][at];
            assert_eq!(body["volume_mm3"]["actual"], json!(volume), "{body}");
        }
    }

    #[test]
    fn a_body_that_fusion_gives_no_volume_for_is_named_without_a_percentage() {
        let mut model = model();
        model["bodies"][0]["volume_mm3"] = json!(1e-12);
        model["bodies"][0]["center_of_mass_mm"] = json!([0.0, 0.0, 0.0]);
        let report = compare(&model, &eval(12000.0));
        assert!(!report.ok);
        let said = &differences(&report.json).parts[SINGLE_PART];
        assert_eq!(
            said,
            "Fusion gives no volume and no usable center of mass for body Body1"
        );
    }

    #[test]
    fn nothing_to_compare_is_neither_a_pass_nor_a_mismatch() {
        let report = compare(&json!({"bodies": []}), &eval(12000.0));
        assert!(!report.ok);
        assert_eq!(report.json["compared"], json!(false));
    }

    #[test]
    fn a_wrong_volume_names_the_part() {
        let model = assembly(json!([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]));
        let mut eval = built(&[[20.0, 15.0, 5.0], [120.0, 15.0, 5.0]]);
        eval["bodies"][1]["volume_mm3"] = json!(11000.0);
        let report = compare(&model, &eval);
        assert!(!report.ok);
        assert_eq!(report.json["parts"], json!(["c1"]));
        assert_eq!(report.json["bodies"][0]["ok"], json!(true));
        assert_eq!(report.json["bodies"][1]["part"], json!("c1"));
    }

    #[test]
    fn a_missing_body_is_the_one_named() {
        let body = |name: &str, x: f64| {
            json!({"name": name, "volume_mm3": 12000.0, "area_mm2": 3800.0,
                "center_of_mass_mm": [x, 15.0, 5.0]})
        };
        let model = json!({"bodies": [body("Body1", 20.0), body("Body2", 120.0)]});
        let report = compare(&model, &built(&[[120.0, 15.0, 5.0]]));
        assert_eq!(report.json["bodies"][0]["ok"], json!(false));
        assert_eq!(report.json["bodies"][1]["ok"], json!(true));
        assert_eq!(report.json["parts"], json!([SINGLE_PART]));
    }

    #[test]
    fn a_refused_parameter_belongs_to_the_part_after_it() {
        let mut model = assembly(json!([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]));
        model["assembly"][COMPONENTS] = json!({"Block": "c1", "Peg": "c2"});
        let script = json!({"commands": [
            {"command": "parameters.add", "params": {"name": "wall"}},
            {"command": "component.create", "params": {"name": "Block"}},
            {"command": "parameters.add", "params": {"name": "wall_Peg"}},
            {"command": "component.create", "params": {"name": "Peg"}},
        ]});
        assert_eq!(part_of_step(&model, &script, 1), Some("c1"));
        assert_eq!(part_of_step(&model, &script, 2), Some("c1"));
        assert_eq!(part_of_step(&model, &script, 3), Some("c2"));
    }

    #[test]
    fn a_step_that_stops_the_script_names_its_part() {
        let mut model = assembly(json!([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]));
        model["assembly"]["documents"]["c1"]["source"] = json!({"document": "Block"});
        let script = json!({"commands": [
            {"command": "component.create", "params": {"name": "Block"}},
            {"command": "solid.fillet", "params": {}},
            {"command": "component.activate", "params": {"component": "root"}},
        ]});
        let report = failed(
            &model,
            &script,
            b"",
            "error: step 2 (solid.fillet): no edge",
            &(0..0),
        );
        assert_eq!(report.json["parts"], json!(["c1"]));
        assert_eq!(report.json["failed_step"], json!(2));
        let report = failed(
            &model,
            &script,
            b"",
            "error: step 3 (component.activate): no",
            &(0..0),
        );
        assert_eq!(report.json["parts"], json!([]));
    }

    fn hiding_script() -> Value {
        json!({"commands": [
            {"command": "component.create", "params": {"name": "Block"}},
            {"command": "solid.fillet", "params": {}},
            {"command": "browser.visibility", "params": {"items": ["Body1 (Block:2)"], "visible": false}},
            {"command": "browser.visibility", "params": {"items": ["Body1 (Block:3)"], "visible": false}},
            {"command": "component.activate", "params": {"component": "root"}},
            {"command": "joint.create", "params": {}}],
            "occurrence_visibility": {"fallback_start": 2, "fallback_end": 4}})
    }

    #[test]
    fn only_the_commands_that_hide_bodies_are_left_out() {
        let mut script = hiding_script();
        assert_eq!(hiding_steps(&script), Some(2..4));
        script["commands"][3]["command"] = json!("solid.remove");
        assert_eq!(hiding_steps(&script), None);
        script["occurrence_visibility"]["fallback_end"] = json!(9);
        assert_eq!(hiding_steps(&script), None);
        assert_eq!(hiding_steps(&json!({"commands": []})), None);
    }

    #[test]
    fn a_step_after_the_hiding_ones_keeps_its_number_in_the_script() {
        let model = assembly(json!([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]));
        let step = |stderr: &str| {
            failed(&model, &hiding_script(), b"", stderr, &(2..4)).json["failed_step"].clone()
        };
        assert_eq!(step("error: step 2 (solid.fillet): no edge"), json!(2));
        assert_eq!(step("error: step 4 (joint.create): no"), json!(6));
    }

    /// A stand-in `solidcraft-cli` that doesn't know the name of any hidden body.
    #[cfg(unix)]
    #[test]
    fn a_body_that_cannot_be_hidden_by_name_does_not_stop_the_comparison() {
        use std::os::unix::fs::PermissionsExt;
        let dir = tempfile::tempdir().unwrap();
        let write = |name: &str, text: &str| {
            let path = dir.path().join(name);
            std::fs::write(&path, text).unwrap();
            path
        };
        let cli = write(
            "fake-cli",
            &r#"#!/bin/sh
if grep -q browser.visibility "$2"; then echo "error: step 3 (browser.visibility): no body" >&2; exit 1; fi
echo 'MEASURED'
"#
            .replace("MEASURED", &eval(1000.0).to_string()),
        );
        std::fs::set_permissions(&cli, std::fs::Permissions::from_mode(0o755)).unwrap();
        let model = write("model.json", &model().to_string());
        let script = write("part.json", &hiding_script().to_string());
        let report = run(
            &model,
            &script,
            Some(&cli),
            &BTreeMap::new(),
            &[],
            None,
            false,
        )
        .unwrap();
        assert_eq!(report.json["compared"], json!(true), "{}", report.json);
        assert!(!dir.path().join("part.json.measured.json").exists());
        assert_eq!(read_script(&script), hiding_script());
    }

    fn surface_model() -> Value {
        json!({"bodies": [], "surface_bodies": [{"name": "Body1", "visible": true,
            "area_mm2": 1000.0, "bounds_mm": [[-8.0, -8.0, 0.0], [8.0, 8.0, 20.0]]}]})
    }

    fn surface(area: f64, top: f64) -> Value {
        json!({"name": "Body1", "volume_mm3": null, "area_mm2": area, "center_of_mass": null,
            "measured_by": "smlib",
            "bbox": {"min": [-8.0, -8.0, 0.0], "max": [8.0, 8.0, top]}})
    }

    fn compared(model: &Value, bodies: Vec<Value>) -> Report {
        let mut eval = json!({ "bodies": bodies });
        join_lumps(&Value::Null, &mut eval);
        compare(model, &eval)
    }

    #[test]
    fn surface_bodies_are_compared_by_area_and_box() {
        let report = compared(&surface_model(), vec![surface(1000.0, 20.0)]);
        assert!(report.ok, "{}", report.json);
        assert_eq!(report.json["compared"], json!(true));
        assert_eq!(report.json["bodies"][0]["surface"], json!(true));
        for wrong in [surface(900.0, 20.0), surface(1000.0, 25.0)] {
            let report = compared(&surface_model(), vec![wrong]);
            assert!(!report.ok);
            assert_eq!(report.json["parts"], json!([SINGLE_PART]));
        }
        let report = compared(&surface_model(), vec![]);
        assert!(!report.ok);
        assert_eq!(
            differences(&report.json).parts[SINGLE_PART],
            "SolidCraft did not build surface body Body1"
        );
    }

    #[test]
    fn a_surface_that_is_left_out_takes_no_other_ones_place() {
        let mut model = surface_model();
        let mut gone = model["surface_bodies"][0].clone();
        gone["name"] = json!("Gone");
        gone["area_mm2"] = json!(80.0);
        gone[LEFT_OUT] = json!(true);
        model["surface_bodies"]
            .as_array_mut()
            .unwrap()
            .insert(0, gone);
        // 0.05 % off: not an exact match, so it is only paired in the last pass.
        let report = compared(&model, vec![surface(1000.5, 20.0)]);
        let found = differences(&report.json).parts[SINGLE_PART].clone();
        assert!(
            found.starts_with("SolidCraft did not build surface body Gone"),
            "{found}"
        );
        assert!(!found.contains("80"), "{found}");
    }

    #[test]
    fn a_surface_of_a_finished_shape_may_have_a_slightly_different_area() {
        let mut model = surface_model();
        model["timeline"] = json!([{"id": "t1", "name": "Body", "kind": "base_step"}]);
        let report = compared(&model, vec![surface(1000.5, 20.0)]);
        assert!(report.ok, "{}", report.json);
        assert!(notes(&report.json)[0].contains("0.0500% off"));
        assert!(!compared(&model, vec![surface(1000.5, 25.0)]).ok);
        assert!(!compared(&model, vec![surface(1002.0, 20.0)]).ok);
    }

    #[test]
    fn a_surface_without_a_box_has_to_have_the_exact_area() {
        let mut model = surface_model();
        model["timeline"] = json!([{"id": "t1", "name": "Body", "kind": "base_step"}]);
        model["surface_bodies"][0]
            .as_object_mut()
            .unwrap()
            .remove("bounds_mm");
        assert!(compared(&model, vec![surface(1000.0, 20.0)]).ok);
        let report = compared(&model, vec![surface(1000.5, 20.0)]);
        assert!(!report.ok);
        assert_eq!(report.json["parts"], json!([SINGLE_PART]));
    }

    #[test]
    fn a_surface_that_is_left_out_but_built_by_the_steps_is_found() {
        let mut model = surface_model();
        model["surface_bodies"][0][LEFT_OUT] = json!(true);
        assert!(compared(&model, vec![surface(1000.0, 20.0)]).ok);
        assert!(!compared(&model, vec![surface(1000.5, 20.0)]).ok);
    }

    #[test]
    fn a_part_that_was_switched_to_its_finished_shape_is_compared_as_one() {
        let mut model = surface_model();
        model["timeline"] = json!([{"id": "t1", "name": "Pull", "kind": "extrude"}]);
        assert!(!compared(&model, vec![surface(1000.5, 20.0)]).ok);
        model[STORED] = json!([SINGLE_PART]);
        let report = compared(&model, vec![surface(1000.5, 20.0)]);
        assert!(report.ok, "{}", report.json);
        assert!(!compared(&model, vec![surface(1002.0, 20.0)]).ok);
    }

    #[test]
    fn a_design_of_solids_and_surfaces_checks_both() {
        let mut model = model();
        model["surface_bodies"] = surface_model()["surface_bodies"].clone();
        let solid = eval(12000.0)["bodies"][0].clone();
        let report = compared(&model, vec![surface(1000.0, 20.0), solid.clone()]);
        assert!(report.ok, "{}", report.json);
        let report = compared(&model, vec![surface(1000.0, 20.0)]);
        assert!(!report.ok);
        let report = compared(&model, vec![solid]);
        assert!(!report.ok);
    }

    #[test]
    fn an_extra_surface_counts_only_where_the_model_lists_surfaces() {
        let solid = eval(12000.0)["bodies"][0].clone();
        let bodies = vec![solid, surface(1000.0, 20.0)];
        assert!(compared(&model(), bodies.clone()).ok);
        let mut listed = model();
        listed["surface_bodies"] = json!([]);
        let report = compared(&listed, bodies);
        assert!(!report.ok);
        assert_eq!(
            differences(&report.json).parts[SINGLE_PART],
            "SolidCraft built an extra surface body Body1"
        );
        let mut mesh = surface(50.0, 20.0);
        mesh["measured_by"] = json!("mesh");
        assert!(compared(&listed, vec![eval(12000.0)["bodies"][0].clone(), mesh]).ok);
    }

    #[test]
    fn only_a_finished_shape_may_have_a_slightly_different_area() {
        let stored = json!({"id": "t1", "name": "Import", "kind": "base_step"});
        let with = |rows: Value| {
            let mut model = meshed_model();
            model["bodies"][0]
                .as_object_mut()
                .unwrap()
                .remove("mesh_volume_mm3");
            model["timeline"] = rows;
            model
        };
        let mut built = eval(10000.0);
        built["bodies"][0]["area_mm2"] = json!(3800.9); // 0.024% more
        let shape = with(json!([stored]));
        let report = compare(&shape, &built);
        assert!(report.ok, "{}", report.json);
        let said = notes(&report.json);
        assert_eq!(said.len(), 1, "{said:?}");
        assert!(said[0].starts_with("Info: Shell/Body1: "), "{said:?}");
        assert!(said[0].contains("0.0237%"), "{said:?}");
        // A step can make such a body wrong, so its area has to agree.
        for rows in [
            json!([]),
            json!([stored, {"id": "t2", "name": "Fillet1", "kind": "fillet"}]),
        ] {
            assert!(!compare(&with(rows), &built).ok);
        }
        // The comparison reads Fusion's original model. Script metadata states that its stored
        // reading was replaced by fixed changes, even before that new timeline is saved.
        let mut fixed = shape.clone();
        fixed[FIXED] = json!([SINGLE_PART]);
        assert!(!compare(&fixed, &built).ok);
        fixed[STORED] = json!([SINGLE_PART]);
        assert!(compare(&fixed, &built).ok);
        let mut generated = stored;
        generated["fixed"] = json!(true);
        assert!(!compare(&with(json!([generated])), &built).ok);
        // Nothing else may be off, and the area not by much.
        for (at, value) in [
            ("/bodies/0/area_mm2", json!(3804.0)),
            ("/bodies/0/volume_mm3", json!(10004.0)),
            ("/bodies/0/center_of_mass", json!([20.0, 15.1, 5.0])),
            ("/bodies/0/bbox/max", json!([40.0, 31.0, 10.0])),
        ] {
            let mut other = built.clone();
            *other.pointer_mut(at).unwrap() = value;
            let report = compare(&shape, &other);
            assert!(!report.ok, "{at}");
            assert!(notes(&report.json).is_empty(), "{at}");
        }
    }

    /// Fusion states 10000 mm3, and a fine mesh of the body has 10005: 5e-4 more.
    fn meshed_model() -> Value {
        json!({"source": {"document": "Shell"}, "bodies": [{"name": "Body1",
            "volume_mm3": 10000.0, "mesh_volume_mm3": 10005.0, "area_mm2": 3800.0,
            "center_of_mass_mm": [20.0, 15.0, 5.0],
            "bounds_mm": [[0.0, 0.0, 0.0], [40.0, 30.0, 10.0]]}]})
    }

    #[test]
    fn a_volume_that_only_a_fine_mesh_confirms_is_right_with_a_note() {
        let report = compare(&meshed_model(), &eval(10005.1));
        assert!(report.ok, "{}", report.json);
        assert_eq!(report.json["problems"], json!([]));
        assert_eq!(
            notes(&report.json),
            ["Info: Shell/Body1: the volume that Fusion states is the imprecise one, so this body counts as right: a fine mesh of it is 0.0500% off that volume, and SolidCraft's volume is 0.0010% off the mesh"]
        );
        assert!(differences(&report.json).parts.is_empty());
        // A volume that agrees with Fusion's own needs no mesh and no note.
        let report = compare(&meshed_model(), &eval(10000.5));
        assert!(report.ok, "{}", report.json);
        assert!(notes(&report.json).is_empty());
    }

    /// The body of [`eval`] as a finished shape, with 10000 mm3 and 3800 mm2.
    fn finished_model() -> Value {
        let mut model = meshed_model();
        model["bodies"][0]
            .as_object_mut()
            .unwrap()
            .remove("mesh_volume_mm3");
        model["timeline"] = json!([{"id": "t1", "name": "Import", "kind": "base_step"}]);
        model
    }

    #[test]
    fn a_finished_shape_just_under_a_micrometer_off_is_neither_right_nor_wrong() {
        // 3.7 mm3 over 3800 mm2 are 0.97 micrometers, and 3.9 mm3 are 1.03.
        for volume in [10003.7, 9996.3] {
            let report = compare(&finished_model(), &eval(volume));
            assert!(report.ok, "{}", report.json);
            assert_eq!(report.json["ok"], json!(false));
            assert_eq!(report.json["bodies"][0]["ok"], json!(false));
            assert_eq!(slight(&report.json), 1);
            assert_eq!(report.json["parts"], json!([]));
            assert!(notes(&report.json).is_empty());
            assert!(differences(&report.json).parts.is_empty());
            assert_eq!(
                slight_notes(&report.json),
                ["Shell/Body1: this body came from Fusion as a finished shape. Its volume in SolidCraft differs from Fusion's by 3.70 mm3 (0.037%), about 0.97 micrometers over its surface. Look at it before you use it."]
            );
        }
        let report = compare(&finished_model(), &eval(10003.9));
        assert!(!report.ok);
        assert_eq!(slight(&report.json), 0);
        assert!(slight_notes(&report.json).is_empty());
        assert_eq!(report.json["parts"], json!([SINGLE_PART]));
    }

    #[test]
    fn only_the_volume_of_a_finished_shape_may_differ_slightly() {
        let built = eval(10003.7);
        // The area may be off as far as before.
        let mut area = built.clone();
        area["bodies"][0]["area_mm2"] = json!(3800.9);
        assert_eq!(slight(&compare(&finished_model(), &area).json), 1);
        for (at, value) in [
            ("/bodies/0/area_mm2", json!(3804.0)),
            ("/bodies/0/center_of_mass", json!([20.0, 15.1, 5.0])),
            ("/bodies/0/bbox/max", json!([40.0, 31.0, 10.0])),
        ] {
            let mut other = built.clone();
            *other.pointer_mut(at).unwrap() = value;
            let report = compare(&finished_model(), &other);
            assert!(!report.ok, "{at}");
            assert_eq!(slight(&report.json), 0, "{at}");
        }
        // A step of ours can have made the difference.
        let mut stepped = finished_model();
        stepped["timeline"] = json!([
            {"id": "t1", "name": "Import", "kind": "base_step"},
            {"id": "t2", "name": "Fillet1", "kind": "fillet"}
        ]);
        let report = compare(&stepped, &built);
        assert!(!report.ok);
        assert_eq!(slight(&report.json), 0);
    }

    /// A finished shape of its own size: volume, area, center, and box corners.
    fn finished(volume: f64, area: f64, center: [f64; 3], corners: [[f64; 3]; 2]) -> Value {
        json!({"source": {"document": "Bush"}, "timeline": [{"id": "t1", "name": "Import", "kind": "base_step"}],
            "bodies": [{"name": "Body1", "volume_mm3": volume, "area_mm2": area,
                "center_of_mass_mm": center, "bounds_mm": corners}]})
    }

    fn built_as(volume: f64, area: f64, center: [f64; 3], corners: [[f64; 3]; 2]) -> Value {
        json!({"bodies": [{"volume_mm3": volume, "area_mm2": area, "center_of_mass": center,
            "bbox": {"min": corners[0], "max": corners[1]}}]})
    }

    #[test]
    fn a_center_that_the_volume_difference_can_have_moved_is_slight() {
        // A bush of 8 x 8 x 6 mm. 0.1 mm3 of its 150 can move the center by 0.1 x 6.40 / 150 = 0.0043 mm,
        // and the center alone may be 0.0013 mm off.
        let corners = [[-4.0, -4.0, 0.0], [4.0, 4.0, 6.0]];
        let model = finished(150.0, 400.0, [0.0, 0.0, 3.0], corners);
        let at = |volume, z| compare(&model, &built_as(volume, 400.0, [0.0, 0.0, z], corners));
        let report = at(149.9, 3.004);
        assert!(report.ok, "{}", report.json);
        assert_eq!(slight(&report.json), 1);
        assert_eq!(
            slight_notes(&report.json),
            ["Bush/Body1: this body came from Fusion as a finished shape. Its volume in SolidCraft differs from Fusion's by 0.100 mm3 (0.067%), about 0.25 micrometers over its surface. Its center of mass is 0.0040 mm away. Look at it before you use it."]
        );
        // Further than the volume difference can move it, also with a smaller difference, and a body that is
        // only moved.
        for (volume, z) in [(149.9, 3.0045), (149.95, 3.004), (150.0, 3.002)] {
            let report = at(volume, z);
            assert!(!report.ok, "{volume} {z}");
            assert_eq!(slight(&report.json), 0, "{volume} {z}");
        }
        // More than 0.005 mm stays wrong, also where the difference could cause it.
        assert_eq!(slight(&at(149.85, 3.0049).json), 1);
        let report = at(149.85, 3.0052);
        assert!(!report.ok);
        assert_eq!(slight(&report.json), 0);
    }

    #[test]
    fn a_mesh_widens_no_limit_of_a_slightly_different_body() {
        // A box diagonal of 20 mm.
        let corners = [[0.0, 0.0, 0.0], [12.0, 12.0, 112.0_f64.sqrt()]];
        // The mesh confirms an area that is 0.5% off, and says nothing about the center.
        let mut model = finished(1000.0, 600.0, [6.0, 6.0, 5.0], corners);
        let body = &mut model["bodies"][0];
        body["edge_without_curve"] = json!(true);
        body["mesh_volume_mm3"] = json!(1000.5);
        body["mesh_area_mm2"] = json!(603.0);
        let report = compare(&model, &built_as(1000.5, 603.0, [6.0, 6.0, 5.004], corners));
        assert!(!report.ok, "{}", report.json);
        assert_eq!(slight(&report.json), 0);
        // The mesh confirms a center that is 0.015 mm off, and says nothing about the area.
        let mut model = finished(1000.0, 600.0, [6.0, 6.0, 5.0], corners);
        let body = &mut model["bodies"][0];
        body["mesh_volume_mm3"] = json!(1000.2);
        body["mesh_center_mm"] = json!([6.0, 6.0, 5.015]);
        let report = compare(&model, &built_as(1000.2, 600.3, [6.0, 6.0, 5.015], corners));
        assert!(!report.ok, "{}", report.json);
        assert_eq!(slight(&report.json), 0);
        // With the center where the volume difference can have moved it, the same body is slightly different.
        let report = compare(&model, &built_as(1000.5, 600.3, [6.0, 6.0, 5.004], corners));
        assert_eq!(slight(&report.json), 1, "{}", report.json);
    }

    #[test]
    fn a_hole_in_another_place_of_a_thin_sheet_stays_wrong() {
        // 700 x 700 x 1 mm with 900 mm3 less: 0.92 micrometers, which could move the center by 0.9 mm.
        let corners = [[0.0, 0.0, 0.0], [700.0, 700.0, 1.0]];
        let model = finished(489000.0, 981000.0, [350.0, 350.0, 0.5], corners);
        let at = |x| {
            compare(
                &model,
                &built_as(488100.0, 981000.0, [x, 350.0, 0.5], corners),
            )
        };
        assert_eq!(slight(&at(350.0).json), 1);
        let report = at(350.5);
        assert!(!report.ok);
        assert_eq!(slight(&report.json), 0);
        assert_eq!(report.json["parts"], json!([SINGLE_PART]));
    }

    #[test]
    fn a_finished_shape_that_lacks_a_number_stays_wrong() {
        for missing in ["volume_mm3", "area_mm2", "center_of_mass_mm", "bounds_mm"] {
            let mut model = finished_model();
            model["bodies"][0].as_object_mut().unwrap().remove(missing);
            let report = compare(&model, &eval(10003.7));
            assert!(!report.ok, "{missing}");
            assert_eq!(slight(&report.json), 0, "{missing}");
            assert_eq!(report.json["parts"], json!([SINGLE_PART]), "{missing}");
        }
    }

    #[test]
    fn a_wrong_finished_shape_is_named_with_all_its_numbers() {
        let mut built = eval(10010.0);
        built["bodies"][0]["center_of_mass"] = json!([20.0, 15.002, 5.0]);
        let report = compare(&finished_model(), &built);
        assert_eq!(
            differences(&report.json).parts[SINGLE_PART],
            "body Body1 volume is 10010.00 mm3, not 10000.00 (0.100% off), body Body1 area agrees (3800.00 mm2), body Body1 center of mass is 0.002 mm away"
        );
    }

    #[test]
    fn a_mesh_excuses_nothing_but_the_stated_volume() {
        let right = eval(10005.1);
        for (at, value) in [
            ("/bodies/0/area_mm2", json!(3801.0)),
            ("/bodies/0/center_of_mass", json!([20.0, 15.1, 5.0])),
            ("/bodies/0/bbox/max", json!([40.0, 31.0, 10.0])),
            // Neither Fusion's volume nor the mesh's.
            ("/bodies/0/volume_mm3", json!(10003.0)),
            ("/bodies/0/volume_mm3", json!(10006.0)),
        ] {
            let mut built = right.clone();
            *built.pointer_mut(at).unwrap() = value;
            let report = compare(&meshed_model(), &built);
            assert!(!report.ok, "{at}");
            assert!(notes(&report.json).is_empty(), "{at}");
            assert_eq!(report.json["parts"], json!([SINGLE_PART]), "{at}");
        }
    }

    /// The mesh has another area and center than Fusion states: 2.6e-4 and 4e-4 of the body's size.
    fn all_from_the_mesh() -> (Value, Value) {
        let mut model = meshed_model();
        model["bodies"][0]["mesh_area_mm2"] = json!(3801.0);
        model["bodies"][0]["mesh_center_mm"] = json!([20.0, 15.02, 5.0]);
        let mut built = eval(10005.1);
        built["bodies"][0]["area_mm2"] = json!(3801.05);
        built["bodies"][0]["center_of_mass"] = json!([20.0, 15.0205, 5.0]);
        (model, built)
    }

    /// Fusion states a center 0.5 mm away, and the right volume and area.
    fn misstated_center() -> (Value, Value) {
        let mut model = meshed_model();
        let stated = model["bodies"][0]["volume_mm3"].as_f64().unwrap();
        let area = model["bodies"][0]["area_mm2"].as_f64().unwrap();
        model["bodies"][0]["mesh_volume_mm3"] = json!(stated);
        model["bodies"][0]["mesh_area_mm2"] = json!(area);
        model["bodies"][0]["mesh_center_mm"] = json!([20.0, 15.5, 5.0]);
        let mut built = eval(stated);
        built["bodies"][0]["area_mm2"] = json!(area);
        built["bodies"][0]["center_of_mass"] = json!([20.0, 15.5, 5.0]);
        (model, built)
    }

    #[test]
    fn a_center_that_fusion_states_in_a_wrong_place_is_no_fault_of_the_body() {
        let (model, built) = misstated_center();
        let report = compare(&model, &built);
        assert!(report.ok, "{}", report.json);
        assert_eq!(report.json["problems"], json!([]));
        assert_eq!(
            notes(&report.json),
            ["Info: Shell/Body1: SolidCraft's body agrees with a fine mesh of Fusion's. Only the center of mass that Fusion states is 0.50 mm away, so the body counts as right"]
        );
    }

    #[test]
    fn a_misstated_center_needs_the_mesh_the_volume_and_the_area() {
        // SolidCraft's center isn't where the mesh has it.
        let (model, mut built) = misstated_center();
        built["bodies"][0]["center_of_mass"] = json!([20.0, 15.4, 5.0]);
        assert!(!compare(&model, &built).ok);
        for (key, by) in [
            ("volume_mm3", 1.0005),
            ("area_mm2", 1.0005),
            ("mesh_area_mm2", 1.0005),
        ] {
            let (mut model, built) = misstated_center();
            let was = model["bodies"][0][key].as_f64().unwrap();
            model["bodies"][0][key] = json!(was * by);
            assert!(!compare(&model, &built).ok, "{key}");
        }
        for key in [
            "mesh_volume_mm3",
            "mesh_area_mm2",
            "mesh_center_mm",
            "bounds_mm",
        ] {
            let (mut model, built) = misstated_center();
            model["bodies"][0].as_object_mut().unwrap().remove(key);
            assert!(!compare(&model, &built).ok, "{key}");
        }
    }

    #[test]
    fn a_shape_that_fusion_computed_again_is_compared_with_its_new_numbers() {
        let mut model = finished_model();
        model["bodies"][0]["recomputed"] = json!({"volume_mm3": 12000.0, "area_mm2": 4600.0,
            "center_of_mass_mm": [20.0, 18.0, 5.0],
            "bounds_mm": [[0.0, 0.0, 0.0], [40.0, 30.0, 10.0]]});
        let mut built = eval(12000.0);
        built["bodies"][0]["area_mm2"] = json!(4600.0);
        built["bodies"][0]["center_of_mass"] = json!([20.0, 18.0, 5.0]);
        let report = compare(&model, &built);
        assert!(report.ok, "{}", report.json);
        assert_eq!(notes(&report.json).len(), 1);
        assert!(notes(&report.json)[0].contains("outdated in Fusion"));
        // Any other shape stays wrong, and the one from before is right without a note.
        assert!(!compare(&model, &eval(11000.0)).ok);
        let mut before = model.clone();
        before["bodies"][0]
            .as_object_mut()
            .unwrap()
            .remove("recomputed");
        let volume = before["bodies"][0]["volume_mm3"].as_f64().unwrap();
        let (with, without) = (
            compare(&model, &eval(volume)),
            compare(&before, &eval(volume)),
        );
        assert_eq!(with.ok, without.ok);
        assert_eq!(notes(&with.json), notes(&without.json));
    }

    #[test]
    fn an_area_and_a_center_that_only_a_fine_mesh_confirms_are_right_with_a_note() {
        let (model, built) = all_from_the_mesh();
        let report = compare(&model, &built);
        assert!(report.ok, "{}", report.json);
        assert_eq!(report.json["problems"], json!([]));
        assert!(differences(&report.json).parts.is_empty());
        let said = notes(&report.json);
        assert_eq!(said.len(), 2, "{said:?}");
        assert_eq!(
            said[1],
            "Info: Shell/Body1: Fusion states an imprecise area and center for this body, which counts as right: a fine mesh of it agrees with SolidCraft"
        );
        // Placed in an assembly, the mesh's center moves along with the body.
        let mut whole = assembly(json!([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]));
        whole["assembly"]["documents"]["c1"] = model;
        let own = built["bodies"][0].clone();
        let far = json!({"volume_mm3": 10005.1, "area_mm2": 3801.05, "center_of_mass": [120.0, 15.0205, 5.0],
            "bbox": {"min": [100.0, 0.0, 0.0], "max": [140.0, 30.0, 10.0]}});
        let mut placed = json!({"bodies": [own, far]});
        let report = compare(&whole, &placed);
        assert!(report.ok, "{}", report.json);
        assert_eq!(notes(&report.json).len(), 2);
        placed["bodies"][1]["center_of_mass"] = json!([120.03, 15.0205, 5.0]);
        assert!(!compare(&whole, &placed).ok);
    }

    #[test]
    fn a_mesh_that_disagrees_excuses_no_area_and_no_center() {
        let (model, built) = all_from_the_mesh();
        for (at, value) in [
            ("/bodies/0/area_mm2", json!(3801.5)),
            ("/bodies/0/center_of_mass", json!([20.0, 15.03, 5.0])),
            ("/bodies/0/volume_mm3", json!(10003.0)),
            ("/bodies/0/bbox/max", json!([40.0, 31.0, 10.0])),
        ] {
            let mut other = built.clone();
            *other.pointer_mut(at).unwrap() = value;
            assert!(!compare(&model, &other).ok, "{at}");
        }
        // The mesh is too far from what Fusion states, or says nothing about it, or the box is missing.
        for (key, value) in [
            ("area_mm2", json!(3790.0)),
            ("center_of_mass_mm", json!([20.0, 14.9, 5.0])),
            ("mesh_area_mm2", Value::Null),
            ("mesh_center_mm", Value::Null),
            ("mesh_volume_mm3", Value::Null),
            ("bounds_mm", Value::Null),
        ] {
            let mut other = model.clone();
            if value.is_null() {
                other["bodies"][0].as_object_mut().unwrap().remove(key);
            } else {
                other["bodies"][0][key] = value;
            }
            assert!(!compare(&other, &built).ok, "{key}");
        }
    }

    #[test]
    fn a_mesh_far_from_the_stated_volume_or_without_a_box_proves_nothing() {
        let mut far = meshed_model();
        far["bodies"][0]["mesh_volume_mm3"] = json!(10011.0);
        assert!(!compare(&far, &eval(10011.0)).ok);
        // Fusion's volume of a solid with an edge that has no curve may be further off, but not by any amount.
        far["bodies"][0]["mesh_volume_mm3"] = json!(9960.0);
        assert!(!compare(&far, &eval(9960.1)).ok);
        far["bodies"][0]["edge_without_curve"] = json!(true);
        let report = compare(&far, &eval(9960.1));
        assert!(report.ok, "{}", report.json);
        assert_eq!(notes(&report.json).len(), 1);
        assert!(!compare(&far, &eval(9970.0)).ok);
        far["bodies"][0]["mesh_volume_mm3"] = json!(9930.0);
        assert!(!compare(&far, &eval(9930.0)).ok);
        for missing in ["mesh_volume_mm3", "bounds_mm"] {
            let mut model = meshed_model();
            model["bodies"][0].as_object_mut().unwrap().remove(missing);
            assert!(!compare(&model, &eval(10005.1)).ok, "{missing}");
        }
    }

    #[test]
    fn the_copies_of_a_part_give_one_note_about_a_mesh() {
        let mut model = assembly(json!([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]));
        model["assembly"]["documents"]["c1"] = meshed_model();
        let mut eval = built(&[[120.0, 15.0, 5.0], [20.0, 15.0, 5.0]]);
        for body in eval["bodies"].as_array_mut().unwrap() {
            body["volume_mm3"] = json!(10005.1);
        }
        eval["bodies"][0]["bbox"] = json!({"min": [100.0, 0.0, 0.0], "max": [140.0, 30.0, 10.0]});
        let report = compare(&model, &eval);
        assert!(report.ok, "{}", report.json);
        let said = notes(&report.json);
        assert_eq!(said.len(), 1, "{said:?}");
        assert!(said[0].starts_with("Info: Shell/Body1: "), "{said:?}");
    }

    #[test]
    fn a_missing_body_fails() {
        let report = compare(&model(), &json!({"bodies": []}));
        assert!(!report.ok);
    }
}
