//! What belongs to a design besides its shape: part numbers, descriptions, materials, construction
//! geometry, timeline groups, units, named views, and selection sets.
//!
//! None of these commands changes a shape. The exporter takes one that SolidCraft refuses out of
//! the script again, see [`is_design_data`].

use crate::{arr_of, cmd, is_body_feature, num_of, str_of, Sidecar};
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, HashMap, HashSet};

/// The commands that only carry design data, each with what to call it. Leaving one out changes
/// no shape.
const COMMANDS: [(&str, &str); 13] = [
    ("browser.visibility", "the light bulb of"),
    (
        "component.metadata.set",
        "the part number and the description of",
    ),
    (
        "document.metadata.set",
        "the part number and the description of the design",
    ),
    ("construct.axis.two_points", "the construction axis"),
    ("construct.plane.offset", "the construction plane"),
    ("construct.point.vertex", "the construction point"),
    ("document.units", "the units of the design"),
    ("material.assign", "the assignment of the material"),
    ("material.create", "the material"),
    ("named_selection.save", "the selection set"),
    ("parameters.move", "the place in the list of the parameter"),
    ("timeline.group", "the timeline group"),
    ("view.save", "the named view"),
];

fn label(command: &Value) -> Option<&'static str> {
    let id = command["command"].as_str()?;
    COMMANDS
        .iter()
        .find(|(known, _)| *known == id)
        .map(|(_, label)| *label)
}

/// Whether a command only carries design data, so the script gives the same shape without it.
pub fn is_design_data(command: &Value) -> bool {
    label(command).is_some()
}

/// What to call a command of [`is_design_data`] in a note.
pub fn design_data_label(command: &Value) -> &'static str {
    label(command).unwrap_or("a step")
}

/// The commands whose `name` isn't the name of a step, sketch, or body. It stays as the person
/// wrote it, also in an assembly, where the names of steps and bodies get their part's name.
pub(crate) fn keeps_name(command: &Value) -> bool {
    command["command"] == "material.create" || command["command"] == "timeline.group"
}

/// Whether a command holds what a person wrote, in which no name of a step, body, or parameter
/// may be replaced.
pub(crate) fn holds_text(command: &Value) -> bool {
    command["command"] == "material.create"
        || command["command"] == "parameters.add" && command["params"]["unit"] == "text"
}

/// The materials that every SolidCraft design has, with their density in g/cm3. A design can't
/// have one of its own by such a name.
const BUILT_IN: [(&str, f64); 14] = [
    ("Default", 1.29),
    ("Steel", 7.85),
    ("Stainless Steel", 8.0),
    ("Aluminum", 2.70),
    ("Brass", 8.50),
    ("Copper", 8.96),
    ("Titanium", 4.43),
    ("Cast Iron", 7.20),
    ("ABS Plastic", 1.06),
    ("PLA", 1.24),
    ("Nylon", 1.14),
    ("Polycarbonate", 1.20),
    ("Oak", 0.75),
    ("Glass", 2.50),
];

/// Whether two densities are the same material's. They come from a measured mass and volume.
fn same_density(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-3 * a.abs().max(b.abs())
}

/// The materials of a script, by their name in lower case: SolidCraft doesn't tell `Steel` from
/// `STEEL`.
#[derive(Clone, Default)]
pub(crate) struct Materials(BTreeMap<String, f64>);

impl Materials {
    /// The name for a material, and whether the script still has to make it. One that shares its
    /// name with a material of another density gets the density into its name.
    fn place(&mut self, name: &str, density: f64) -> (String, bool) {
        let mut name = name.trim().to_string();
        loop {
            let built_in = BUILT_IN
                .iter()
                .find(|(known, _)| known.eq_ignore_ascii_case(&name));
            // `Default` is no material: SolidCraft takes it for none assigned. `Glass` would make a
            // body see-through that the design shows solid.
            if let Some((known, stated)) = built_in {
                if !["Default", "Glass"].contains(known) && same_density(*stated, density) {
                    return ((*known).to_string(), false);
                }
            } else {
                match self.0.get(&name.to_lowercase()) {
                    Some(stated) if same_density(*stated, density) => return (name, false),
                    Some(_) => {}
                    None => {
                        self.0.insert(name.to_lowercase(), density);
                        return (name, true);
                    }
                }
            }
            name.push_str(&format!(" ({density} g/cm3)"));
        }
    }

    /// Give the materials that a part's commands make their place among those of the whole
    /// assembly. A material that is there already isn't made again.
    pub(crate) fn merge(&mut self, commands: &mut Vec<Value>) {
        let mut renamed: BTreeMap<String, String> = BTreeMap::new();
        commands.retain_mut(|command| {
            if command["command"] == "material.create" {
                let name = str_of(&command["params"], "name").unwrap_or("").to_string();
                let density = num_of(&command["params"], "density_g_cm3").unwrap_or(0.0);
                let (placed, new) = self.place(&name, density);
                command["params"]["name"] = json!(placed);
                renamed.insert(name, placed);
                return new;
            }
            if command["command"] == "material.assign" {
                let placed = str_of(&command["params"], "material")
                    .and_then(|name| renamed.get(name))
                    .cloned();
                if let Some(placed) = placed {
                    command["params"]["material"] = json!(placed);
                }
            }
            true
        });
    }
}

/// Make the materials that the bodies of a part have, and give each body its own. `sidecars` are
/// the stored shapes that the part ends with, `named_bodies` the bodies its steps name.
pub(crate) fn assign_materials(
    model: &Value,
    sidecars: &[Sidecar],
    named_bodies: &HashSet<String>,
    commands: &mut Vec<Value>,
    infos: &mut Vec<String>,
) {
    let mut materials = Materials::default();
    // The bodies of each material, in the order the materials come up in.
    let mut assigned: Vec<(String, Vec<String>)> = Vec::new();
    let mut seen = HashSet::new();
    for body in arr_of(model, "bodies") {
        let (Some(body_name), Some(material)) = (str_of(body, "name"), body.get("material")) else {
            continue;
        };
        let (Some(name), Some(density)) = (
            str_of(material, "name").filter(|name| !name.trim().is_empty()),
            num_of(material, "density_g_cm3").filter(|density| *density > 0.0),
        ) else {
            continue;
        };
        if !seen.insert(body_name) {
            continue;
        }
        let stored = sidecars
            .iter()
            .find(|sidecar| sidecar.body_name == body_name);
        let bodies = if let Some(sidecar) = stored {
            sidecar.pieces.clone()
        } else if named_bodies.contains(body_name) {
            vec![body_name.to_string()]
        } else {
            infos.push(format!(
                "{body_name}: no exported step names this body, so its material {name} is left out"
            ));
            continue;
        };
        let (placed, new) = materials.place(name, density);
        if new {
            commands.push(cmd(
                "material.create",
                json!({"name": placed, "density_g_cm3": density}),
            ));
        }
        match assigned.iter_mut().find(|(known, _)| *known == placed) {
            Some((_, all)) => all.extend(bodies),
            None => assigned.push((placed, bodies)),
        }
    }
    for (material, bodies) in assigned {
        commands.push(cmd(
            "material.assign",
            json!({"bodies": bodies, "material": material}),
        ));
    }
}

/// Whether a command makes a construction plane, axis, or point.
pub fn makes_construction(command: &Value) -> bool {
    command["command"]
        .as_str()
        .is_some_and(|id| id.starts_with("construct."))
}

/// What a part's bodies and construction items are called in the script, by their names in the
/// design. A part of an assembly has this only when it stands in one place.
#[derive(Debug, Clone, Default)]
pub struct PartNames {
    /// By the kind (`body`, `plane`, `axis`, or `point`) and the name in the design. None for a
    /// name that two of them have.
    names: BTreeMap<(String, String), Option<String>>,
}

impl PartNames {
    pub(crate) fn add(&mut self, kind: &str, name: &str, written: &str) {
        self.names
            .entry((kind.to_string(), name.to_string()))
            .and_modify(|known| *known = None)
            .or_insert_with(|| Some(written.to_string()));
    }

    /// The names after each of them has gone through `rename`.
    pub(crate) fn renamed(&self, rename: impl Fn(&String) -> String) -> Self {
        let names = self
            .names
            .iter()
            .map(|(key, written)| (key.clone(), written.as_ref().map(&rename)))
            .collect();
        PartNames { names }
    }

    fn get(&self, kind: &str, name: &str) -> Option<&str> {
        self.names
            .get(&(kind.to_string(), name.to_string()))?
            .as_deref()
    }
}

/// The construction planes, axes, and points of a part, written each after the timeline item it
/// follows.
pub(crate) struct Construction<'a> {
    waiting: Vec<(&'a Value, String)>,
    /// The planes written so far: the name of each by its id.
    planes: HashMap<&'a str, String>,
    pub(crate) hidden: Vec<String>,
    pub(crate) names: PartNames,
}

impl<'a> Construction<'a> {
    /// `names` are those of the part's sketches, steps, and bodies. SolidCraft finds all of them
    /// and the construction items by name alone, whatever their case.
    pub(crate) fn new(model: &'a Value, names: impl Iterator<Item = &'a str>) -> Self {
        // SolidCraft calls its own origin planes and axes by these.
        const ORIGIN: [&str; 12] = [
            "xy", "xz", "yz", "x", "y", "z", "top", "bottom", "front", "back", "left", "right",
        ];
        let rows = arr_of(model, "construction");
        let mut taken: HashSet<String> = HashSet::new();
        if !rows.is_empty() {
            taken.extend(ORIGIN.iter().map(|name| (*name).to_string()));
            taken.extend(names.map(str::to_lowercase));
        }
        let mut waiting = Vec::new();
        for row in rows {
            let base = str_of(row, "name").unwrap_or("").trim();
            let base = if base.is_empty() {
                str_of(row, "kind").unwrap_or("item")
            } else {
                base
            };
            let mut name = base.to_string();
            let mut number = 1;
            while !taken.insert(name.to_lowercase()) {
                number += 1;
                name = format!("{base} {number}");
            }
            waiting.push((row, name));
        }
        Construction {
            waiting,
            planes: HashMap::new(),
            hidden: Vec::new(),
            names: PartNames::default(),
        }
    }

    /// Write the items that follow the timeline item `after`, or come before the first one.
    pub(crate) fn write_after(
        &mut self,
        after: Option<&str>,
        commands: &mut Vec<Value>,
        folders: &mut Folders,
    ) {
        while let Some(at) = self
            .waiting
            .iter()
            .position(|(row, _)| str_of(row, "after") == after)
        {
            let (row, name) = self.waiting.remove(at);
            self.write(row, name, commands);
            folders.note(row, commands.len());
        }
    }

    /// Write the items left over: a stored shape has taken the place of the steps they follow.
    pub(crate) fn write_rest(&mut self, commands: &mut Vec<Value>, folders: &mut Folders) {
        for (row, name) in std::mem::take(&mut self.waiting) {
            self.write(row, name, commands);
            folders.note(row, commands.len());
        }
    }

    fn write(&mut self, row: &'a Value, name: String, commands: &mut Vec<Value>) {
        let triple = |value: &Value| -> Option<[f64; 3]> {
            let found: Vec<f64> = value.as_array()?.iter().filter_map(Value::as_f64).collect();
            found.try_into().ok()
        };
        let made = match str_of(row, "kind") {
            Some("plane") => {
                let base = str_of(row, "base").and_then(|base| {
                    if ["XY", "XZ", "YZ"].contains(&base) {
                        Some(base.to_string())
                    } else {
                        self.planes.get(base).cloned()
                    }
                });
                let (base, offset) = match (base, num_of(row, "offset_mm")) {
                    (Some(base), Some(offset)) => (json!(base), offset),
                    _ => (row["plane"].clone(), 0.0),
                };
                if base.is_null() {
                    return;
                }
                if let Some(id) = str_of(row, "id") {
                    self.planes.insert(id, name.clone());
                }
                cmd(
                    "construct.plane.offset",
                    json!({"base": base, "offset": offset, "name": name}),
                )
            }
            Some("axis") => {
                let (Some(a), Some(direction)) = (triple(&row["origin"]), triple(&row["direction"]))
                else {
                    return;
                };
                let b: Vec<f64> = a.iter().zip(direction).map(|(a, d)| a + 10.0 * d).collect();
                cmd(
                    "construct.axis.two_points",
                    json!({"a": {"point": a}, "b": {"point": b}, "name": name}),
                )
            }
            Some("point") => {
                let Some(at) = triple(&row["point"]) else {
                    return;
                };
                cmd(
                    "construct.point.vertex",
                    json!({"point": {"point": at}, "name": name}),
                )
            }
            _ => return,
        };
        commands.push(made);
        self.names.add(
            str_of(row, "kind").unwrap_or(""),
            str_of(row, "name").unwrap_or(""),
            &name,
        );
        if row["visible"] == false {
            self.hidden.push(name);
        }
    }
}

/// Whether a command puts a step of its own into the timeline.
fn makes_step(command: &Value) -> bool {
    command["command"] == "sketch.create" || makes_construction(command) || is_body_feature(command)
}

/// Which commands of a part come from the steps of which timeline group.
#[derive(Default)]
pub(crate) struct Folders {
    /// Where the commands of each step end, with the id and the name of its group.
    marks: Vec<(usize, Option<(String, String)>)>,
}

impl Folders {
    /// The commands up to `end` that no earlier row has are those of `row`.
    pub(crate) fn note(&mut self, row: &Value, end: usize) {
        let group = row.get("group").and_then(|group| {
            Some((
                str_of(group, "id")?.to_string(),
                str_of(group, "name")?.to_string(),
            ))
        });
        self.marks.push((end, group));
    }

    /// Group the steps again. `start` is where the commands of the first step begin. A group of
    /// SolidCraft's timeline is one run of steps, and names them, so a step without a name gets
    /// one here.
    pub(crate) fn write(&self, start: usize, commands: &mut Vec<Value>, infos: &mut Vec<String>) {
        // The runs of steps by group, in the order of the groups' first steps.
        let mut groups: Vec<(&(String, String), Vec<Vec<usize>>)> = Vec::new();
        let mut open: Option<&str> = None;
        let mut from = start;
        for (end, group) in &self.marks {
            for (at, command) in commands.iter().enumerate().take(*end).skip(from) {
                // A stored file brings steps that the script can't name.
                let id = command["command"].as_str().unwrap_or("");
                if id.starts_with("file.") || id.starts_with("component.") {
                    open = None;
                    continue;
                }
                if !makes_step(command) {
                    continue;
                }
                let Some(group) = group else {
                    open = None;
                    continue;
                };
                let found = groups.iter().position(|(known, _)| known.0 == group.0);
                let place = found.unwrap_or(groups.len());
                if found.is_none() {
                    groups.push((group, Vec::new()));
                }
                let runs = &mut groups[place].1;
                if open != Some(group.0.as_str()) {
                    runs.push(Vec::new());
                    open = Some(group.0.as_str());
                }
                if let Some(run) = runs.last_mut() {
                    run.push(at);
                }
            }
            from = from.max(*end);
        }
        if groups.is_empty() {
            return;
        }
        let mut taken: HashMap<String, usize> = HashMap::new();
        for command in commands.iter().filter(|command| makes_step(command)) {
            if let Some(name) = str_of(&command["params"], "name") {
                *taken.entry(name.to_lowercase()).or_default() += 1;
            }
        }
        let mut made = Vec::new();
        for ((_, name), runs) in groups {
            let all: usize = runs.iter().map(Vec::len).sum();
            // The first of the longest runs.
            let Some(run) = runs.iter().rev().max_by_key(|run| run.len()) else {
                continue;
            };
            let mut steps = Vec::new();
            for &at in run {
                if let Some(step) = str_of(&commands[at]["params"], "name") {
                    steps.push(step.to_string());
                    continue;
                }
                let id = commands[at]["command"].as_str().unwrap_or("step");
                let kind = id.rsplit('.').next().unwrap_or(id).replace('_', " ");
                let mut number = 1;
                let step = loop {
                    let step = format!("{kind} {number}");
                    if !taken.contains_key(&step.to_lowercase()) {
                        break step;
                    }
                    number += 1;
                };
                taken.insert(step.to_lowercase(), 1);
                commands[at]["params"]["name"] = json!(step);
                steps.push(step);
            }
            if let Some(twice) = steps
                .iter()
                .find(|step| taken.get(&step.to_lowercase()).is_some_and(|n| *n > 1))
            {
                infos.push(format!(
                    "the timeline group {name} is left out, because more than one step is named {twice}"
                ));
                continue;
            }
            if steps.len() < all {
                infos.push(format!(
                    "the timeline group {name} holds {} of its {all} steps, because they don't all follow one another",
                    steps.len()
                ));
            }
            made.push(cmd(
                "timeline.group",
                json!({"name": name, "features": steps}),
            ));
        }
        commands.extend(made);
    }
}

/// Add a parameter's comment, and whether it is a favorite.
pub(crate) fn note_parameter(p: &Value, params: &mut Map<String, Value>) {
    if let Some(comment) = str_of(p, "comment").filter(|comment| !comment.is_empty()) {
        params.insert("comment".into(), json!(comment));
    }
    if p["favorite"] == true {
        params.insert("favorite".into(), json!(true));
    }
}

/// The command for a text parameter. `text` is in quotes.
pub(crate) fn text_parameter(p: &Value, name: &str, text: &str) -> Value {
    let mut params = Map::new();
    params.insert("name".into(), json!(name));
    params.insert("expression".into(), json!(text));
    params.insert("unit".into(), json!("text"));
    note_parameter(p, &mut params);
    cmd("parameters.add", Value::Object(params))
}

/// Give the parameters written from `first` on the order that the design lists them in. Each is
/// written after the ones its formula uses, and an older one can use a newer one.
pub(crate) fn restore_order(parameters: &[Value], first: usize, out: &mut Vec<Value>) {
    let mut now: Vec<String> = out[first..]
        .iter()
        .filter_map(|command| str_of(&command["params"], "name"))
        .map(str::to_string)
        .collect();
    let mut wanted: Vec<&str> = Vec::new();
    for name in parameters.iter().filter_map(|p| str_of(p, "name")) {
        if !wanted.contains(&name) && now.iter().any(|written| written == name) {
            wanted.push(name);
        }
    }
    for (at, name) in wanted.iter().enumerate() {
        if now[at] == *name {
            continue;
        }
        let Some(from) = now.iter().position(|written| written == name) else {
            continue;
        };
        out.push(cmd(
            "parameters.move",
            json!({"name": name, "before": now[at]}),
        ));
        let moved = now.remove(from);
        now.insert(at, moved);
    }
}

/// The part number and the description in `model`, for a metadata command. None without either.
fn properties(model: &Value) -> Option<Map<String, Value>> {
    let mut found = Map::new();
    for key in ["part_number", "description"] {
        if let Some(text) = str_of(&model["properties"], key).filter(|text| !text.is_empty()) {
            found.insert(key.into(), json!(text));
        }
    }
    (!found.is_empty()).then_some(found)
}

/// The command that gives a component of an assembly the part number and description of its part.
pub(crate) fn component_properties(source: &Value, component: &str) -> Option<Value> {
    let mut params = properties(source)?;
    params.insert("component".into(), json!(component));
    Some(cmd("component.metadata.set", Value::Object(params)))
}

/// A camera as SolidCraft states it: the direction from the target to the eye as a turn about Z
/// and a height above the XY plane, and the turn of the picture about that direction.
fn camera(view: &Value) -> Option<Value> {
    type Vector = [f64; 3];
    let read = |key: &str| -> Option<Vector> {
        let found: Vec<f64> = arr_of(view, key).iter().filter_map(Value::as_f64).collect();
        let found: Vector = found.try_into().ok()?;
        found.iter().all(|v| v.abs() < 1e9).then_some(found)
    };
    let dot = |a: Vector, b: Vector| a.iter().zip(b).map(|(a, b)| a * b).sum::<f64>();
    let (eye, target, up) = (read("eye_mm")?, read("target_mm")?, read("up")?);
    let away: Vector = [eye[0] - target[0], eye[1] - target[1], eye[2] - target[2]];
    let distance = dot(away, away).sqrt();
    if distance < 1e-6 {
        return None;
    }
    let back = away.map(|v| v / distance);
    let flat = back[0].hypot(back[1]);
    let pitch = back[2].atan2(flat);
    let yaw = if flat > 1e-9 {
        (-back[0]).atan2(-back[1])
    } else {
        // Straight from above or below, any turn about Z looks the same way: take the one with the
        // picture upright.
        (back[2].signum() * up[0]).atan2(back[2].signum() * up[1])
    };
    let right: Vector = [yaw.cos(), -yaw.sin(), 0.0];
    let upright: Vector = [
        back[1] * right[2] - back[2] * right[1],
        back[2] * right[0] - back[0] * right[2],
        back[0] * right[1] - back[1] * right[0],
    ];
    let (across, along) = (dot(up, right), dot(up, upright));
    let roll = if across.hypot(along) > 1e-9 {
        (-across).atan2(along)
    } else {
        0.0
    };
    let fov = num_of(view, "fov_deg").map_or(0.0, f64::to_radians);
    Some(json!({"target": target, "yaw": yaw, "pitch": pitch, "distance": distance, "fov": fov,
        "roll": roll, "up": "z", "frame": null}))
}

fn save_views(views: &[Value], commands: &mut Vec<Value>, infos: &mut Vec<String>) {
    // SolidCraft reads these as its own views first.
    const STANDARD: [&str; 9] = [
        "front",
        "back",
        "top",
        "bottom",
        "left",
        "right",
        "iso",
        "isometric",
        "home",
    ];
    let mut taken = HashSet::new();
    for view in views {
        let Some(base) = str_of(view, "name").filter(|name| !name.trim().is_empty()) else {
            continue;
        };
        let Some(camera) = camera(view) else {
            infos.push(format!(
                "the named view {base} is left out, because its camera states no direction"
            ));
            continue;
        };
        let mut name = base.trim().to_string();
        let mut number = 1;
        while STANDARD.contains(&name.to_lowercase().as_str()) || !taken.insert(name.clone()) {
            number += 1;
            name = format!("{} {number}", base.trim());
        }
        commands.push(cmd("view.save", json!({"name": name, "camera": camera})));
    }
}

/// Save the selection sets. `parts` has the names of each part, by its document key.
fn save_selections(
    sets: &[Value],
    parts: &BTreeMap<String, PartNames>,
    commands: &mut Vec<Value>,
    infos: &mut Vec<String>,
) {
    let mut taken = HashSet::new();
    for set in sets {
        let base = str_of(set, "name").unwrap_or("Selection set").trim();
        let mut items = Vec::new();
        let mut others = set["others"].as_u64().unwrap_or(0);
        for item in arr_of(set, "items") {
            let kind = str_of(item, "kind").unwrap_or("");
            // The body of a face or an edge is found like a body of its own.
            let named = if ["face", "edge"].contains(&kind) {
                "body"
            } else {
                kind
            };
            let written = parts
                .get(str_of(item, "document").unwrap_or(crate::SINGLE_PART))
                .and_then(|part| part.get(named, str_of(item, "name")?));
            match (kind, written) {
                ("body" | "plane" | "axis", Some(name)) => {
                    items.push(json!({"type": kind, "name": name}));
                }
                ("point", Some(name)) => {
                    items.push(json!({"type": "construction_point", "name": name}));
                }
                ("face" | "edge", Some(body)) => {
                    items.push(json!({"type": kind, "body": body, "point": item["point_mm"]}));
                }
                _ => others += 1,
            }
        }
        if others > 0 {
            infos.push(format!(
                "the selection set {base}: {others} of its {} entries can't be named in SolidCraft, so {}",
                others + items.len() as u64,
                if items.is_empty() { "it is left out" } else { "they are left out" }
            ));
        }
        if items.is_empty() {
            continue;
        }
        let mut name = base.to_string();
        let mut number = 1;
        while !taken.insert(name.to_lowercase()) {
            number += 1;
            name = format!("{base} {number}");
        }
        commands.push(cmd(
            "named_selection.save",
            json!({"name": name, "items": items}),
        ));
    }
}

/// Close a script with what the whole design has. It comes last, so no place of an earlier command
/// changes.
pub(crate) fn finish(
    model: &Value,
    parts: &BTreeMap<String, PartNames>,
    commands: &mut Vec<Value>,
    infos: &mut Vec<String>,
) {
    if let Some(values) = properties(model) {
        commands.push(cmd("document.metadata.set", json!({ "values": values })));
    }
    let design = &model["design_data"];
    if let Some(units) = str_of(design, "units") {
        commands.push(cmd("document.units", json!({ "units": units })));
    }
    save_views(arr_of(design, "views"), commands, infos);
    save_selections(arr_of(design, "selections"), parts, commands, infos);
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{emit, MODEL_SCHEMA};

    /// A part of boxes, one for each body row.
    fn part(bodies: Value) -> Value {
        let timeline: Vec<Value> = arr_of(&json!({ "bodies": bodies }), "bodies")
            .iter()
            .enumerate()
            .flat_map(|(at, body)| {
                let id = format!("s{at}");
                let line = |id: &str, a: [i32; 2], b: [i32; 2]| json!({"id": id, "start": a, "end": b});
                [
                    json!({"kind": "sketch", "id": id, "name": format!("Sketch{at}"),
                        "plane": {"standard": "XY"}, "lines": [
                            line("a", [0, 0], [4, 0]), line("b", [4, 0], [4, 4]),
                            line("c", [4, 4], [0, 4]), line("d", [0, 4], [0, 0])]}),
                    json!({"kind": "extrude", "id": format!("e{at}"), "name": format!("Extrude{at}"),
                        "sketch": id, "operation": "new", "body_name": body["name"],
                        "profiles": [{"loops": [{"curves": ["a", "b", "c", "d"], "outer": true}]}],
                        "extent": {"type": "distance", "distance_mm": 4}}),
                ]
            })
            .collect();
        json!({"schema": MODEL_SCHEMA, "source": {"document": "Block"}, "bodies": bodies,
            "timeline": timeline})
    }

    fn body(name: &str, material: &str, density: f64) -> Value {
        json!({"name": name, "material": {"name": material, "density_g_cm3": density}})
    }

    /// The parameters of each command with this id.
    fn params(model: &Value, id: &str) -> Vec<Value> {
        arr_of(&emit(model).unwrap().script, "commands")
            .iter()
            .filter(|command| command["command"] == id)
            .map(|command| command["params"].clone())
            .collect()
    }

    fn placed(name: &str, document: &str) -> Value {
        json!({"name": name, "document": document, "suppressed": false, "grounded": false,
            "visible": true, "matrix_mm": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]})
    }

    fn assembly(documents: Value, occurrences: Value) -> Value {
        json!({"schema": MODEL_SCHEMA, "bodies": [], "timeline": [], "assembly": {
            "documents": documents, "occurrences": occurrences, "refusals": []}})
    }

    #[test]
    fn bodies_get_their_material() {
        let model = part(json!([
            body("A", "Oak, Red", 0.7),
            body("B", "Steel", 7.85),
            body("C", "oak, red", 0.7),
            body("D", "Steel", 7.6),
        ]));
        assert_eq!(
            params(&model, "material.create"),
            [
                json!({"name": "Oak, Red", "density_g_cm3": 0.7}),
                json!({"name": "Steel (7.6 g/cm3)", "density_g_cm3": 7.6}),
            ]
        );
        assert_eq!(
            params(&model, "material.assign"),
            [
                json!({"bodies": ["A"], "material": "Oak, Red"}),
                json!({"bodies": ["B"], "material": "Steel"}),
                json!({"bodies": ["C"], "material": "oak, red"}),
                json!({"bodies": ["D"], "material": "Steel (7.6 g/cm3)"}),
            ]
        );
    }

    #[test]
    fn the_parts_of_an_assembly_share_a_material() {
        let documents = json!({
            "c1": part(json!([body("A", "Oak, Red", 0.7)])),
            "c2": part(json!([body("A", "Oak, Red", 0.7)])),
            "c3": part(json!([body("A", "Oak, Red", 0.9)])),
        });
        let model = assembly(
            documents,
            json!([
                placed("One:1", "c1"),
                placed("Two:1", "c2"),
                placed("Three:1", "c3")
            ]),
        );
        assert_eq!(
            params(&model, "material.create"),
            [
                json!({"name": "Oak, Red", "density_g_cm3": 0.7}),
                json!({"name": "Oak, Red (0.9 g/cm3)", "density_g_cm3": 0.9}),
            ]
        );
        let assigned: Vec<Value> = params(&model, "material.assign")
            .iter()
            .map(|params| params["material"].clone())
            .collect();
        assert_eq!(assigned, ["Oak, Red", "Oak, Red", "Oak, Red (0.9 g/cm3)"]);
    }

    fn parameter(name: &str, expression: &str) -> Value {
        json!({"name": name, "kind": "user", "expression": expression, "unit": "mm",
            "quantity": "length", "value": 1})
    }

    #[test]
    fn parameters_keep_their_order_comment_and_mark() {
        let mut width = parameter("Width", "Height * 2");
        width["comment"] = json!("twice the Height");
        width["favorite"] = json!(true);
        let label = json!({"name": "Label", "kind": "user", "expression": "'Width A'", "unit": "",
            "quantity": "text"});
        let mut block = part(json!([{"name": "A"}]));
        block["parameters"] = json!([width, label, parameter("Height", "5 mm")]);
        assert_eq!(
            params(&block, "parameters.add"),
            [
                json!({"name": "Label", "expression": "'Width A'", "unit": "text"}),
                json!({"name": "Height", "expression": "5 mm"}),
                json!({"name": "Width", "expression": "Height * 2",
                    "comment": "twice the Height", "favorite": true}),
            ]
        );
        assert_eq!(
            params(&block, "parameters.move"),
            [json!({"name": "Width", "before": "Label"})]
        );
        // In an assembly the names change, and what a person wrote doesn't.
        let model = assembly(json!({ "c1": block }), json!([placed("Block:1", "c1")]));
        assert_eq!(
            params(&model, "parameters.add"),
            [
                json!({"name": "Label__component_1", "expression": "'Width A'", "unit": "text"}),
                json!({"name": "Height__component_1", "expression": "5 mm"}),
                json!({"name": "Width__component_1", "expression": "Height__component_1 * 2",
                    "comment": "twice the Height", "favorite": true}),
            ]
        );
        assert_eq!(
            params(&model, "parameters.move"),
            [json!({"name": "Width__component_1", "before": "Label__component_1"})]
        );
    }

    fn with_construction() -> Value {
        let frame = json!({"origin": [0, 0, 5], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]});
        let mut block = part(json!([{"name": "A"}]));
        block["construction"] = json!([
            {"id": "k1", "kind": "plane", "name": "Top", "after": null, "plane": frame,
                "base": "XY", "offset_mm": 5},
            {"id": "k2", "kind": "plane", "name": "Upper", "after": "s0", "plane": frame,
                "base": "k1", "offset_mm": 3, "visible": false},
            {"id": "k3", "kind": "plane", "name": "Extrude0", "after": "e0", "plane": frame},
            {"id": "k4", "kind": "axis", "name": "Pin", "after": "gone", "origin": [1, 2, 3],
                "direction": [0, 0, 1]},
            {"id": "k5", "kind": "point", "name": "Pin", "after": "gone", "point": [1, 2, 3]},
        ]);
        block
    }

    #[test]
    fn construction_items_stand_at_their_place_in_the_timeline() {
        let script = emit(&with_construction()).unwrap().script;
        let frame = json!({"origin": [0, 0, 5], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]});
        let made: Vec<(&str, Value)> = arr_of(&script, "commands")
            .iter()
            .map(|c| (c["command"].as_str().unwrap(), c["params"].clone()))
            .filter(|(id, _)| id.starts_with("construct.") || *id == "solid.extrude")
            .map(|(id, params)| match id {
                "solid.extrude" => (id, params["name"].clone()),
                _ => (id, params),
            })
            .collect();
        assert_eq!(
            made,
            [
                (
                    "construct.plane.offset",
                    json!({"base": "XY", "offset": 5.0, "name": "Top 2"})
                ),
                (
                    "construct.plane.offset",
                    json!({"base": "Top 2", "offset": 3.0, "name": "Upper"})
                ),
                ("solid.extrude", json!("Extrude0")),
                (
                    "construct.plane.offset",
                    json!({"base": frame, "offset": 0.0, "name": "Extrude0 2"})
                ),
                (
                    "construct.axis.two_points",
                    json!({"a": {"point": [1.0, 2.0, 3.0]}, "b": {"point": [1.0, 2.0, 13.0]}, "name": "Pin"})
                ),
                (
                    "construct.point.vertex",
                    json!({"point": {"point": [1.0, 2.0, 3.0]}, "name": "Pin 2"})
                ),
            ]
        );
        assert_eq!(
            params(&with_construction(), "browser.visibility"),
            [json!({"items": ["Upper"], "visible": false})]
        );
    }

    #[test]
    fn a_mirrored_part_has_no_construction_items() {
        let documents = json!({ "c1": with_construction() });
        let model = assembly(documents.clone(), json!([placed("Block:1", "c1")]));
        let planes = params(&model, "construct.plane.offset");
        assert_eq!(planes[1]["base"], "Top 2 (Block)");
        assert_eq!(planes[1]["name"], "Upper (Block)");
        assert_eq!(
            params(&model, "browser.visibility"),
            [json!({"items": ["Upper (Block)"], "visible": false})]
        );
        let mut mirrored = placed("Block:1", "c1");
        mirrored["matrix_mm"][0] = json!(-1);
        let model = assembly(documents, json!([mirrored]));
        assert!(params(&model, "construct.plane.offset").is_empty());
    }

    fn grouped(groups: &[Option<&str>]) -> Value {
        let mut block = part(json!([{"name": "A"}, {"name": "B"}]));
        for (at, group) in groups.iter().enumerate() {
            if let Some(name) = group {
                block["timeline"][at]["group"] = json!({"id": name, "name": name});
            }
        }
        block
    }

    #[test]
    fn a_timeline_group_holds_its_steps() {
        let block = grouped(&[Some("Base"), Some("Base"), Some("Extrude1"), None]);
        assert_eq!(
            params(&block, "timeline.group"),
            [
                json!({"name": "Base", "features": ["Sketch0", "Extrude0"]}),
                json!({"name": "Extrude1", "features": ["Sketch1"]}),
            ]
        );
        let model = assembly(json!({ "c1": block }), json!([placed("Block:1", "c1")]));
        assert_eq!(
            params(&model, "timeline.group"),
            [
                json!({"name": "Base", "features": ["Sketch0 (Block)", "Extrude0 (Block)"]}),
                json!({"name": "Extrude1", "features": ["Sketch1 (Block)"]}),
            ]
        );
    }

    #[test]
    fn a_timeline_group_is_one_run_of_steps() {
        let block = grouped(&[Some("Base"), None, Some("Base"), Some("Base")]);
        assert_eq!(
            params(&block, "timeline.group"),
            [json!({"name": "Base", "features": ["Sketch1", "Extrude1"]})]
        );
        assert_eq!(
            emit(&block).unwrap().infos,
            ["the timeline group Base holds 2 of its 3 steps, because they don't all follow one another"]
        );
    }

    #[test]
    fn a_construction_item_joins_the_group_of_the_steps_around_it() {
        let mut block = grouped(&[Some("Base"), Some("Base"), None, None]);
        block["construction"] = json!([{"id": "k1", "kind": "point", "name": "Pin", "after": "s0",
            "point": [1, 2, 3], "group": {"id": "Base", "name": "Base"}}]);
        assert_eq!(
            params(&block, "timeline.group"),
            [json!({"name": "Base", "features": ["Sketch0", "Pin", "Extrude0"]})]
        );
    }

    /// The right, up, and back directions that SolidCraft works out of a camera.
    fn basis(camera: &Value) -> [[f64; 3]; 3] {
        let of = |key: &str| camera[key].as_f64().unwrap();
        let ((sy, cy), (sp, cp)) = (of("yaw").sin_cos(), of("pitch").sin_cos());
        let back = [-sy * cp, -cy * cp, sp];
        let right = [cy, -sy, 0.0];
        let up = [
            back[1] * right[2] - back[2] * right[1],
            back[2] * right[0] - back[0] * right[2],
            back[0] * right[1] - back[1] * right[0],
        ];
        let (s, c) = of("roll").sin_cos();
        let turned = |a: [f64; 3], b: [f64; 3], sign: f64| {
            [0, 1, 2].map(|k: usize| a[k] * c + sign * b[k] * s)
        };
        [turned(right, up, 1.0), turned(up, right, -1.0), back]
    }

    #[test]
    fn named_views_look_the_same_way() {
        // The way to the eye, the way up in the picture, and the way to its right.
        for (away, up, right) in [
            ([0, -1, 0], [0, 0, 1], [1, 0, 0]),
            ([1, 0, 0], [0, 0, 1], [0, 1, 0]),
            ([0, 0, 1], [0, 1, 0], [1, 0, 0]),
            ([0, 0, 1], [1, 0, 0], [0, -1, 0]),
            ([0, 0, -1], [0, 1, 0], [-1, 0, 0]),
            ([0, 1, 0], [1, 0, 0], [0, 0, 1]),
        ] {
            let eye = [0, 1, 2].map(|k: usize| away[k] * 50 + 7);
            let mut block = part(json!([{"name": "A"}]));
            block["design_data"] = json!({"units": "in", "views": [
                {"name": "Front", "eye_mm": eye, "target_mm": [7, 7, 7], "up": up, "fov_deg": 90}]});
            let saved = params(&block, "view.save");
            assert_eq!(saved.len(), 1);
            assert_eq!(saved[0]["name"], "Front 2");
            let camera = &saved[0]["camera"];
            assert_eq!(camera["distance"], 50.0);
            assert_eq!(camera["target"], json!([7.0, 7.0, 7.0]));
            assert!((camera["fov"].as_f64().unwrap() - std::f64::consts::FRAC_PI_2).abs() < 1e-12);
            for (found, wanted) in basis(camera).iter().zip([right, up, away]) {
                for (found, wanted) in found.iter().zip(wanted) {
                    assert!((found - f64::from(wanted)).abs() < 1e-9, "{away:?} {camera}");
                }
            }
            assert_eq!(params(&block, "document.units"), [json!({"units": "in"})]);
        }
    }

    #[test]
    fn a_selection_set_names_what_it_holds() {
        let mut block = with_construction();
        let set = |document: Option<&str>| {
            let mut items = json!([
                {"kind": "body", "name": "A"},
                {"kind": "face", "name": "A", "point_mm": [1, 2, 4]},
                {"kind": "plane", "name": "Top"},
                {"kind": "point", "name": "Pin"},
                {"kind": "body", "name": "Gone"},
            ]);
            if let Some(document) = document {
                for item in items.as_array_mut().unwrap() {
                    item["document"] = json!(document);
                }
            }
            json!({"selections": [{"name": "Mine", "items": items, "others": 1}]})
        };
        block["design_data"] = set(None);
        assert_eq!(
            params(&block, "named_selection.save"),
            [json!({"name": "Mine", "items": [
                {"type": "body", "name": "A"},
                {"type": "face", "body": "A", "point": [1, 2, 4]},
                {"type": "plane", "name": "Top 2"},
                {"type": "construction_point", "name": "Pin 2"},
            ]})]
        );
        assert!(emit(&block).unwrap().infos.contains(
            &"the selection set Mine: 2 of its 6 entries can't be named in SolidCraft, so they are left out"
                .to_string()
        ));
        let documents = json!({ "c1": with_construction() });
        let mut once = assembly(documents.clone(), json!([placed("Block:1", "c1")]));
        once["design_data"] = set(Some("c1"));
        let saved = params(&once, "named_selection.save");
        assert_eq!(saved[0]["items"][0]["name"], "A (Block)");
        assert_eq!(saved[0]["items"][2]["name"], "Top 2 (Block)");
        // With two placements, a name doesn't say which one is meant.
        let mut twice = assembly(
            documents,
            json!([placed("Block:1", "c1"), placed("Block:2", "c1")]),
        );
        twice["design_data"] = set(Some("c1"));
        assert!(params(&twice, "named_selection.save").is_empty());
    }

    #[test]
    fn a_hidden_surface_body_is_hidden() {
        let mut block = part(json!([{"name": "A"}, {"name": "B"}]));
        block["surface_bodies"] = json!([{"name": "B", "visible": false, "area_mm2": 1},
            {"name": "C", "visible": false, "area_mm2": 1}, {"name": "A", "visible": true, "area_mm2": 1}]);
        assert_eq!(
            params(&block, "browser.visibility"),
            [json!({"items": ["B"], "visible": false})]
        );
        assert_eq!(
            emit(&block).unwrap().infos,
            ["C: this surface body is hidden in the design, but no exported step names it; hide it in SolidCraft by hand"]
        );
    }

    #[test]
    fn part_numbers_and_descriptions_come_over() {
        let mut block = part(json!([{"name": "A"}]));
        block["properties"] = json!({"part_number": "P-1", "description": "Extrude0"});
        assert_eq!(
            params(&block, "document.metadata.set"),
            [json!({"values": {"part_number": "P-1", "description": "Extrude0"}})]
        );
        let mut model = assembly(json!({ "c1": block }), json!([placed("Block:1", "c1")]));
        model["properties"] = json!({"description": "All of it"});
        assert_eq!(
            params(&model, "component.metadata.set"),
            [json!({"component": "Block", "part_number": "P-1", "description": "Extrude0"})]
        );
        assert_eq!(
            params(&model, "document.metadata.set"),
            [json!({"values": {"description": "All of it"}})]
        );
    }
}
