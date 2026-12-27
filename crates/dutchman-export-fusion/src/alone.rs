//! Builds single parts of an assembly alone, several at the same time, before the whole design.
//!
//! A build of a large design takes minutes, and every step that SolidCraft refuses or builds
//! differently costs another one. Most of that can be found out with the part alone. What comes of it
//! is where the rounds of the whole design begin. The whole design is still built and compared, and
//! has the last word.

use crate::runs::Folder;
use crate::{drop_label, emit_parts, run_rounds, validate, versions, Found, Job, Refused};
use serde_json::{json, Map, Value};
use solidcraft_emit::{Emitted, ParameterNames, StoredPart};
use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::ffi::OsStr;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};

/// What came of building a part alone.
pub struct Part {
    pub key: String,
    /// What the part's rounds switched.
    pub found: Found,
    pub labels: Labels,
}

/// The colors of faces, cosmetic threads, and constraints of sketches that SolidCraft refused in a part.
pub struct Labels {
    key: String,
    /// The part's commands with them. They only count where the part is written the same way.
    commands: Vec<Value>,
    refused: Vec<Refused>,
    /// How many commands were taken out for them.
    removed: usize,
}

/// The commands of each part, by its key, with their places in the script. The commands that place or
/// hide something aren't among them, and neither are parameters: only the first part that uses one has
/// it in the whole design.
fn blocks<'a>(
    commands: &'a [Value],
    part_of_component: &'a BTreeMap<String, String>,
) -> BTreeMap<&'a str, Vec<(usize, &'a Value)>> {
    let mut blocks: BTreeMap<&str, Vec<(usize, &Value)>> = BTreeMap::new();
    let mut part = None;
    for (at, command) in commands.iter().enumerate() {
        let id = command["command"].as_str().unwrap_or("");
        if id == "component.create" {
            part = command["params"]["name"]
                .as_str()
                .and_then(|name| part_of_component.get(name));
        } else if id == "component.activate" && command["params"]["component"] == "root" {
            break;
        } else if id.starts_with("occurrence.")
            || ["browser.visibility", "parameters.add"].contains(&id)
        {
            continue;
        }
        if let Some(key) = part {
            blocks.entry(key).or_default().push((at, command));
        }
    }
    blocks
}

fn commands_of(script: &Value) -> &[Value] {
    script["commands"].as_array().map_or(&[], Vec::as_slice)
}

fn same(block: &[(usize, &Value)], commands: &[Value]) -> bool {
    block.len() == commands.len() && block.iter().zip(commands).all(|((_, a), b)| *a == b)
}

/// The names that a command gives to a sketch, a step, or a body.
fn given_names(command: &Value) -> Vec<&str> {
    let params = &command["params"];
    let mut names: Vec<&Value> = Vec::new();
    // A component's name can be any word, such as `cut`, so it's looked for where it belongs only.
    if command["command"] != "component.create" {
        names.extend([&params["name"], &params["body_name"]]);
    }
    names.extend(params["body_names"].as_array().into_iter().flatten());
    if command["command"] == "component.move_bodies" {
        names.extend(params["bodies"].as_array().into_iter().flatten());
    }
    names
        .into_iter()
        .filter_map(Value::as_str)
        .filter(|name| !name.is_empty())
        .collect()
}

fn any_text(value: &Value, wanted: &impl Fn(&str) -> bool) -> bool {
    match value {
        Value::String(text) => wanted(text),
        Value::Array(values) => values.iter().any(|value| any_text(value, wanted)),
        Value::Object(fields) => fields.values().any(|value| any_text(value, wanted)),
        _ => false,
    }
}

/// The parts that a joint holds. Joints name placements by their path, and a path that is there twice
/// has a number behind it. The model has no pattern across parts: its copies are placements.
fn held_by_joints(assembly: &Value) -> BTreeSet<&str> {
    fn walk<'a>(
        items: &'a Value,
        path: &str,
        depth: usize,
        named: &dyn Fn(&str) -> bool,
        held: &mut BTreeSet<&'a str>,
    ) {
        if depth > 60 {
            return;
        }
        for item in items.as_array().into_iter().flatten() {
            let name = item["name"].as_str().unwrap_or("");
            let path = if path.is_empty() {
                name.to_string()
            } else {
                format!("{path}/{name}")
            };
            if let Some(key) = item["document"].as_str().filter(|_| named(&path)) {
                held.insert(key);
            }
            walk(&item["children"], &path, depth + 1, named, held);
        }
    }
    let sides: BTreeSet<&str> = assembly["joints"]
        .as_array()
        .into_iter()
        .flatten()
        .flat_map(|joint| ["a", "b"].map(|side| joint[side]["occurrence"].as_str()))
        .flatten()
        .collect();
    let named = |path: &str| {
        sides.iter().any(|side| {
            side.strip_prefix(path)
                .is_some_and(|rest| rest.is_empty() || rest.starts_with(" ("))
        })
    };
    let mut held = BTreeSet::new();
    walk(&assembly["occurrences"], "", 0, &named, &mut held);
    held
}

/// The parts to build alone, each with its commands in `whole`. A part stays for the whole design when
/// it has no steps, is written as its stored shape anyway, uses something of another part, or is held
/// by a joint.
fn candidates<'a>(model: &'a Value, whole: &'a Emitted) -> Vec<(&'a str, Vec<&'a Value>)> {
    let parts = solidcraft_emit::parts(model);
    if model.get("assembly").is_none() || parts.len() < 2 {
        return Vec::new();
    }
    let mut blocks = blocks(commands_of(&whole.script), &whole.part_of_component);
    let mut givers: HashMap<&str, BTreeSet<&str>> = HashMap::new();
    let names_in: HashMap<&str, &[String]> = whole
        .sidecars
        .iter()
        .map(|file| (file.path.as_str(), file.pieces.as_slice()))
        .collect();
    for (key, block) in &blocks {
        for name in block.iter().flat_map(|&(_, command)| given_names(command)) {
            givers.entry(name).or_default().insert(*key);
        }
        // No command names the bodies of a file that is moved whole.
        for (_, command) in block {
            if command["command"] != "file.insert_step" {
                continue;
            }
            if let Some(names) = names_in.get(command["params"]["path"].as_str().unwrap_or("")) {
                for name in *names {
                    givers.entry(name.as_str()).or_default().insert(*key);
                }
            }
        }
    }
    let uses_another = |key: &str, command: &Value| {
        let params = &command["params"];
        let elsewhere = params["component"]
            .as_str()
            .is_some_and(|name| whole.part_of_component.get(name).map(String::as_str) != Some(key));
        elsewhere
            || any_text(params, &|text: &str| {
                givers.get(text).is_some_and(|parts| !parts.contains(key))
            })
    };
    let held = held_by_joints(&model["assembly"]);
    let is_stored = |key: &str| whole.stored.iter().any(|part: &StoredPart| part.key == key);
    let mut chosen = Vec::new();
    for (key, document) in parts {
        let has_steps = document["timeline"]
            .as_array()
            .into_iter()
            .flatten()
            .any(versions::is_step);
        if !has_steps || is_stored(key) || held.contains(key) {
            continue;
        }
        let Some(block) = blocks.remove(key) else {
            continue;
        };
        if block.iter().any(|(_, command)| uses_another(key, command)) {
            continue;
        }
        chosen.push((key, block.into_iter().map(|(_, command)| command).collect()));
    }
    chosen
}

/// `model` with the part `key` alone. The other parts only keep their names, and every placement
/// stays, so that all names are those of the whole design. `names` are the parameters' there.
pub fn model_of(model: &Value, names: &ParameterNames, key: &str) -> Value {
    let documents: Map<String, Value> = solidcraft_emit::parts(model)
        .into_iter()
        .map(|(other, document)| {
            let document = if other == key {
                document.clone()
            } else {
                json!({"source": {"document": document["source"]["document"]}})
            };
            (other.to_string(), document)
        })
        .collect();
    let alone = json!({"schema": model["schema"], "assembly": {"documents": documents,
        "occurrences": model["assembly"]["occurrences"], "refusals": []}});
    let own = names.get(key).cloned().unwrap_or_default();
    solidcraft_emit::with_parameter_names(alone, &BTreeMap::from([(key.to_string(), own)]))
}

/// The rounds of the part `key` alone. None when that says nothing about it: it is written in another
/// way without the rest of the design, SolidCraft can't be run or fails itself, or it refuses a step
/// that nothing can take the place of. The part then goes into the whole design unchanged.
fn build(
    model: &Value,
    names: &ParameterNames,
    (key, expected): (&str, &[&Value]),
    name: &OsStr,
    cli: &Path,
) -> Option<Part> {
    let model = model_of(model, names, key);
    let nothing = BTreeMap::new();
    let plain = emit_parts(
        &model,
        &mut versions::Versions::probe(),
        &nothing,
        &BTreeSet::new(),
        &nothing,
        Some(key),
    )
    .ok()?;
    let own = blocks(commands_of(&plain.script), &plain.part_of_component).remove(key)?;
    if own.len() != expected.len() || own.iter().zip(expected).any(|((_, a), b)| a != b) {
        return None;
    }
    let folder = Folder::new("part").ok()?;
    // The comparison only reads the bodies.
    let mut compared = model.clone();
    if let Some(document) = compared["assembly"]["documents"][key].as_object_mut() {
        for field in ["timeline", "stored", "other"] {
            document.remove(field);
        }
    }
    let model_path = folder.path().join("model.json");
    std::fs::write(&model_path, compared.to_string()).ok()?;
    // The files of the script are named after it, so it has the same name here.
    let output = folder.path().join("script");
    std::fs::create_dir(&output).ok()?;
    let output = output.join(name);
    let mut found = Found::default();
    let ran = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        run_rounds(
            &Job {
                model: &model,
                model_path: &model_path,
                output: &output,
                cli: Some(cli),
                keep: None,
                only: Some(key),
                labels: &[],
                stopped: RefCell::new(None),
            },
            &mut found,
            &mut Vec::new(),
        )
    }));
    let done = match ran {
        Ok(Ok(done)) => done,
        failed => {
            let why = match failed {
                Ok(Err(why)) => format!("build error: {why}"),
                _ => "panic: part build stopped".to_string(),
            };
            let mut logged = model.clone();
            found.versions.abort_tries(&mut logged, &why);
            // Keep only the ledger; the whole design starts again from its own steps.
            found = Found::default();
            found.versions.import_tries(&logged);
            return Some(Part {
                key: key.to_string(),
                found,
                labels: Labels {
                    key: key.to_string(),
                    commands: Vec::new(),
                    refused: Vec::new(),
                    removed: 0,
                },
            });
        }
    };
    if done.report.json["compared"] != json!(true) {
        let previous = std::mem::take(&mut found.versions);
        found = Found::default();
        found
            .versions
            .carry_tries(previous, crate::last_problem(&done.report.json));
        return Some(Part {
            key: key.to_string(),
            found,
            labels: Labels {
                key: key.to_string(),
                commands: Vec::new(),
                refused: Vec::new(),
                removed: 0,
            },
        });
    }
    let removed = done
        .written
        .len()
        .saturating_sub(commands_of(&done.emitted.script).len());
    let commands = blocks(&done.written, &done.emitted.part_of_component)
        .remove(key)
        .unwrap_or_default()
        .into_iter()
        .map(|(_, command)| command.clone())
        .collect();
    Some(Part {
        key: key.to_string(),
        found,
        labels: Labels {
            key: key.to_string(),
            commands,
            refused: done.refused,
            removed,
        },
    })
}

/// `cli` for a run in another folder: a path is relative to where this program was started.
pub fn from_anywhere(cli: &str) -> PathBuf {
    let path = PathBuf::from(cli);
    if path.components().count() < 2 {
        return path;
    }
    match std::env::current_dir() {
        Ok(folder) => folder.join(path),
        Err(_) => path,
    }
}

/// Build the parts that can be built alone, at most `runs` at the same time. `whole` is the script of
/// the whole design as it would be built first. The parts come in the order of their keys, whichever
/// was done first.
pub fn build_parts(
    model: &Value,
    whole: &Emitted,
    output: &Path,
    cli: Option<&Path>,
    runs: usize,
) -> Vec<Part> {
    let Some(name) = output.file_name() else {
        return Vec::new();
    };
    let candidates = candidates(model, whole);
    let names = solidcraft_emit::parameter_names(model);
    let runs = runs.min(candidates.len());
    let cli = from_anywhere(&validate::find_cli(cli));
    // The longest first, so that none of them is left for the end.
    let mut order: Vec<usize> = (0..candidates.len()).collect();
    order.sort_by_key(|at| std::cmp::Reverse(candidates[*at].1.len()));
    let next = AtomicUsize::new(0);
    let mut done: Vec<(usize, Part)> = std::thread::scope(|scope| {
        let workers: Vec<_> = (0..runs)
            .map(|_| {
                scope.spawn(|| {
                    let mut done = Vec::new();
                    while let Some(at) = order.get(next.fetch_add(1, Ordering::Relaxed)) {
                        let (key, expected) = &candidates[*at];
                        let wanted = (*key, expected.as_slice());
                        if let Ok(Some(part)) =
                            std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                                build(model, &names, wanted, name, &cli)
                            }))
                        {
                            done.push((*at, part));
                        }
                    }
                    done
                })
            })
            .collect();
        workers
            .into_iter()
            .flat_map(|worker| worker.join().unwrap_or_default())
            .collect()
    });
    done.sort_by_key(|(at, _)| *at);
    done.into_iter().map(|(_, part)| part).collect()
}

/// By how much the steps of each part have a higher number in the whole script than counted from the
/// part's component: by the commands before that, without those that are taken out of them.
pub fn offsets(parts: &[Part], whole: &Emitted) -> BTreeMap<String, usize> {
    let blocks = blocks(commands_of(&whole.script), &whole.part_of_component);
    let start = |key: &str| Some(blocks.get(key)?.first()?.0);
    parts
        .iter()
        .filter_map(|part| {
            let own = start(&part.key)?;
            let gone: usize = parts
                .iter()
                .filter(|other| start(&other.key).is_some_and(|at| at < own))
                .map(|other| other.labels.removed)
                .sum();
            Some((part.key.clone(), own.saturating_sub(gone)))
        })
        .collect()
}

/// Take out of the whole `script` what SolidCraft refused in the parts alone, each as if the script had
/// stopped there. Gives the command and the note for each.
pub fn drop_known(
    script: &mut Value,
    part_of_component: &BTreeMap<String, String>,
    labels: &[Labels],
) -> Vec<(Value, String)> {
    let mut known: Vec<(usize, &Labels)> = {
        let blocks = blocks(commands_of(script), part_of_component);
        labels
            .iter()
            .filter_map(|part| {
                let block = blocks.get(part.key.as_str())?;
                same(block, &part.commands).then_some((block.first()?.0, part))
            })
            .collect()
    };
    known.sort_by_key(|(at, _)| *at);
    let mut notes = Vec::new();
    for (_, part) in &known {
        let mut failed = BTreeSet::new();
        for refused in &part.refused {
            // The part's own one: another sketch or part can have the same command.
            let at = blocks(commands_of(script), part_of_component)
                .get(part.key.as_str())
                .and_then(|block| {
                    block
                        .iter()
                        .filter(|(_, command)| **command == refused.command)
                        .nth(refused.before)
                        .map(|(at, _)| *at)
                });
            let Some(at) = at else { continue };
            let problem = validate::with_step(&refused.problem, |_| at + 1);
            if let Some(note) = drop_label(script, at + 1, &problem, &mut failed) {
                notes.push((refused.command.clone(), note));
            }
        }
    }
    notes
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_joint_holds_the_parts_at_both_ends() {
        let assembly = json!({"occurrences": [
            {"name": "Arm:1", "document": "arm"},
            {"name": "Box:1", "children": [{"name": "Pin:1", "document": "pin"},
                {"name": "Lid:1", "document": "lid"}]},
            {"name": "Cap:1", "document": "cap"}],
            "joints": [{"a": {"occurrence": "Box:1/Pin:1"}, "b": {"occurrence": "Cap:1 (2)"}}]});
        assert_eq!(
            held_by_joints(&assembly).into_iter().collect::<Vec<_>>(),
            ["cap", "pin"]
        );
    }

    #[test]
    fn a_refused_constraint_is_taken_out_of_its_own_sketch() {
        let command = |id: &str, params: Value| json!({"command": id, "params": params});
        let level = command("sketch.constraint.horizontal", json!({"line": "l1"}));
        let part = |name: &str| {
            let mut all = vec![command("component.create", json!({"name": name}))];
            for sketch in ["Sketch1", "Sketch2"] {
                all.push(command("sketch.create", json!({"name": sketch})));
                all.push(level.clone());
                all.push(command("sketch.finish", json!({})));
            }
            all
        };
        let commands = [part("A"), part("B")].concat();
        let mut script = json!({"commands": commands});
        let keys = BTreeMap::from([("A", "a"), ("B", "b")].map(|(a, b)| (a.into(), b.into())));
        let labels = Labels {
            key: "b".into(),
            commands: part("B"),
            refused: vec![Refused {
                command: level.clone(),
                before: 1,
                problem: "no".into(),
            }],
            removed: 1,
        };
        let notes = drop_known(&mut script, &keys, &[labels]);
        assert_eq!(notes.len(), 1);
        assert!(notes[0].1.starts_with("sketch Sketch2: "));
        // The same constraint stays in the three other sketches.
        let left = commands_of(&script);
        assert_eq!(left.len(), 13);
        let places: Vec<usize> = (0..13).filter(|at| left[*at] == level).collect();
        assert_eq!(places, [2, 5, 9]);
    }

    #[test]
    fn the_commands_of_a_part_are_the_same_with_and_without_its_parameters() {
        let command = |id: &str, name: &str| json!({"command": id, "params": {"name": name}});
        let keys = BTreeMap::from([("A", "a"), ("B", "b")].map(|(a, b)| (a.into(), b.into())));
        let whole = [
            command("parameters.add", "wall"),
            command("component.create", "A"),
            command("sketch.create", "Sketch1"),
            command("parameters.add", "wall_B"),
            command("component.create", "B"),
            command("sketch.create", "Sketch2"),
        ];
        let places = |commands: &[Value], key: &str| -> Vec<usize> {
            blocks(commands, &keys)[key]
                .iter()
                .map(|(at, _)| *at)
                .collect()
        };
        assert_eq!(places(&whole, "a"), [1, 2]);
        assert_eq!(places(&whole, "b"), [4, 5]);
        let alone = [vec![whole[0].clone()], whole[3..].to_vec()].concat();
        assert_eq!(places(&alone, "b"), [2, 3]);
    }

    #[test]
    fn a_bare_program_name_is_left_to_the_path() {
        assert_eq!(from_anywhere("solidcraft-cli"), Path::new("solidcraft-cli"));
        let found = from_anywhere("tools/solidcraft-cli");
        assert!(found.is_absolute() && found.ends_with("tools/solidcraft-cli"));
    }
}
