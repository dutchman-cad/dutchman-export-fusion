//! Steps that only SolidCraft can prove.
//!
//! What Fusion says about a step isn't always enough to be certain what it did. The add-in then keeps the
//! shape that the step leaves, and also reads the part with the most likely step, under `trial`. Here
//! such a part is built alone from the trial. Only when all its bodies match Fusion's, also laid over their
//! finished shapes ([`crate::overlay`]), does the trial take
//! the place of the part's own steps. Those become a version of the part, so they are still there when
//! the whole design comes out differently.
//!
//! A trial begins further ahead than the part does, so SolidCraft can refuse a step of it that the part never
//! had. What it refused goes back to the add-in, which reads the trial again from behind that step.

use crate::runs::Folder;
use crate::{alone, overlay, run_rounds, try_log, validate, versions, Found, Job};
use serde_json::{json, Value};
use solidcraft_emit::ParameterNames;
use std::cell::RefCell;
use std::collections::BTreeMap;
use std::ffi::OsStr;
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};

const TRIAL: &str = "trial";

/// Build every trial, at most `runs` at the same time, and put those that match in the place of the
/// part's steps. The others are dropped. Gives what became of each of those, so that none ends without a
/// word, or None when the design has no trial at all.
pub fn settle(
    model: &mut Value,
    output: &Path,
    cli: Option<&Path>,
    forced: &BTreeMap<String, String>,
    runs: usize,
) -> Option<Vec<Value>> {
    let all_keys: Vec<String> = solidcraft_emit::parts(model)
        .into_iter()
        .map(|(key, _)| key.into())
        .collect();
    for key in all_keys {
        if let Some(part) = crate::document_mut(model, &key) {
            try_log::prepare(part);
        }
    }
    let keys: Vec<String> = solidcraft_emit::parts(model)
        .into_iter()
        .filter(|(_, document)| document.get(TRIAL).is_some())
        .map(|(key, _)| key.to_string())
        .collect();
    if keys.is_empty() {
        return None;
    }
    let tries: BTreeMap<String, Value> = solidcraft_emit::parts(model)
        .into_iter()
        .filter_map(|(key, document)| {
            Some((key.to_string(), document.get(TRIAL)?["tries"].clone()))
        })
        .collect();
    let wanted: Vec<&String> = keys
        .iter()
        .filter(|key| !forced.contains_key(*key))
        .collect();
    let cli = alone::from_anywhere(&validate::find_cli(cli));
    let names = solidcraft_emit::parameter_names(model);
    let next = AtomicUsize::new(0);
    let whole = &*model;
    let came: Vec<(String, Came)> = std::thread::scope(|scope| {
        let workers: Vec<_> = (0..runs.min(wanted.len()))
            .map(|_| {
                scope.spawn(|| {
                    let mut came = Vec::new();
                    while let Some(key) = wanted.get(next.fetch_add(1, Ordering::Relaxed)) {
                        let name = output.file_name().unwrap_or(OsStr::new("trial.json"));
                        let mut one = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| build(whole, &names, key, name, &cli)))
                            .unwrap_or_else(|_| Came::Lost(json!({"part": key, "refused": [], "why": "an internal error stopped building this reading of the part"})));
                        if let Came::Lost(said) = &mut one {
                            said["tries"] = tries[*key].clone();
                        }
                        came.push(((*key).clone(), one));
                    }
                    came
                })
            })
            .collect();
        workers
            .into_iter()
            .flat_map(|worker| worker.join().unwrap_or_default())
            .collect()
    });
    for key in &keys {
        if let Some(document) = crate::document_mut(model, key) {
            let right = came
                .iter()
                .any(|(of, one)| of == key && matches!(one, Came::Right(_)));
            let ids = document[TRIAL]["try_ids"]
                .as_array()
                .cloned()
                .unwrap_or_default();
            let came = came.iter().find(|(of, _)| of == key).map(|(_, one)| one);
            let (outcome, why) = match came {
                Some(Came::Right(_)) => ("kept", String::new()),
                Some(Came::Lost(said)) => (
                    said["outcome"].as_str().unwrap_or("refused"),
                    try_log::reason(said),
                ),
                None => (
                    "not reached",
                    forced.get(key).cloned().unwrap_or_else(|| {
                        "the part comes as finished shape for another reason".into()
                    }),
                ),
            };
            let mut records = try_log::records(document);
            for record in &mut records {
                if ids.contains(&record["id"]) {
                    try_log::finish(record, outcome, &why);
                }
            }
            let nested = match came {
                Some(Came::Right(records)) => records.clone(),
                Some(Came::Lost(said)) => {
                    said["try_records"].as_array().cloned().unwrap_or_default()
                }
                None => Vec::new(),
            };
            take(document, right);
            try_log::merge(document, records);
            try_log::merge(document, nested);
        }
    }
    let lost = |key: &String| {
        let why = match came.iter().find(|(of, _)| of == key) {
            Some((_, Came::Right(_))) => return None,
            Some((_, Came::Lost(said))) => {
                let mut said = said.clone();
                if let Some(fields) = said.as_object_mut() {
                    fields.remove("try_records");
                    fields.remove("outcome");
                }
                return Some(said);
            }
            None => "the part comes as finished shape for another reason",
        };
        Some(json!({"part": key, "tries": tries[key], "refused": [], "why": why}))
    };
    Some(keys.iter().filter_map(lost).collect())
}

/// What came of building a trial.
enum Came {
    /// Its bodies are exactly Fusion's.
    Right(Vec<Value>),
    /// What SolidCraft refused in it, as [`versions::Versions::fell_back`] says it, or `why` alone.
    Lost(Value),
}

/// What to say about a trial that wasn't taken, from what [`settle`] gives.
pub fn note(model: &Value, lost: &Value) -> Option<String> {
    let refused = lost["refused"].as_array().map_or(&[][..], Vec::as_slice);
    let step = refused.iter().find(|step| step["name"].is_string());
    let step = step.or(refused.last()).unwrap_or(lost);
    let said = step["why"].as_str().unwrap_or("it gave no reason");
    let why = match step["name"].as_str() {
        Some(name) => format!("SolidCraft refused {name} in it: {said}"),
        None => said.to_string(),
    };
    let key = lost["part"].as_str()?;
    let (_, part) = solidcraft_emit::parts(model)
        .into_iter()
        .find(|(known, _)| *known == key)?;
    let tries: Vec<&str> = lost["tries"]
        .as_array()?
        .iter()
        .filter_map(Value::as_str)
        .collect();
    Some(format!(
        "{}: the most likely reading of {} wasn't used, because {why}",
        crate::part_name(part),
        tries.join(", "),
    ))
}

/// Drop the trial of a part, or put it in the place of its steps when it is `right`.
fn take(document: &mut Value, right: bool) {
    if right {
        *document = with_trial(document, true);
    } else if let Some(fields) = document.as_object_mut() {
        fields.remove(TRIAL);
    }
}

/// The part `document` with the steps of its trial. `keep` says whether its own ones become a version.
fn with_trial(document: &Value, keep: bool) -> Value {
    let trial = &document[TRIAL];
    let mut timeline = trial["timeline"].clone();
    versions::fill_texts(&mut timeline, document, |_| true);
    let mut others: Vec<Value> = versions::of(document).into_iter().cloned().collect();
    // Their texts can be in the steps that go.
    for other in &mut others {
        versions::fill_texts(&mut other["timeline"], document, |_| true);
    }
    // They keep their places: the add-in finds a version by its number.
    others.push(
        json!({"timeline": document["timeline"], "warnings": document["warnings"],
        "without": trial["tries"]}),
    );
    let mut part = document.clone();
    if let Some(fields) = part.as_object_mut() {
        fields.remove(TRIAL);
        fields.remove("other");
        // A prepared fixed candidate is already among `others`; retain it exactly once.
        if crate::fixed::ready(document) {
            fields.remove("fixed");
        }
        fields.insert("timeline".into(), timeline);
        fields.insert("warnings".into(), trial["warnings"].clone());
        if keep {
            let other = if others.len() > 1 {
                Value::Array(others)
            } else {
                others.remove(0)
            };
            fields.insert("other".into(), other);
        }
    }
    part
}

/// Build the trial of the part `key` alone.
fn build(model: &Value, names: &ParameterNames, key: &str, name: &OsStr, cli: &Path) -> Came {
    build_alone(model, names, key, name, cli)
        .unwrap_or_else(|why| Came::Lost(json!({"part": key, "refused": [], "why": why})))
}

/// The part `key` alone in a model of its own, as [`steps_before`] takes it.
pub fn home_of(model: &Value, names: &ParameterNames, key: &str) -> Value {
    if model.get("assembly").is_none() {
        solidcraft_emit::with_parameter_names(model.clone(), names)
    } else {
        at_home(alone::model_of(model, names, key), key)
    }
}

/// Build the rows `timeline` of the part `key` in `home`, and compare them with `bodies`, what Fusion says
/// there, and with `shapes`, the same bodies as finished shapes, when there are any. Gives the rows in the
/// way that they were built, or what was wrong as [`settle`] says it.
pub fn steps_before(
    home: &Value,
    key: &str,
    timeline: &[Value],
    bodies: &Value,
    shapes: Option<&Value>,
    cli: &Path,
) -> Result<Vec<Value>, Value> {
    let lost = |why: String| json!({"part": key, "refused": [], "why": why});
    let mut model = home.clone();
    let Some(part) = crate::document_mut(&mut model, key).and_then(Value::as_object_mut) else {
        return Err(lost("the part for this reading is missing".into()));
    };
    for other in ["stored", "other", "fixed", "surface_bodies", "tries"] {
        part.remove(other);
    }
    part.insert("bodies".into(), bodies.clone());
    part.insert(
        TRIAL.into(),
        json!({"timeline": timeline, "warnings": [], "tries": []}),
    );
    let finished = shapes.map(|shapes| {
        json!({"timeline": [], "bodies": bodies,
        "stored": {"kind": "base_step", "id": "stored", "step_bodies": shapes}})
    });
    let single = home.get("assembly").is_none();
    match built(
        model,
        single,
        key,
        OsStr::new("steps.json"),
        cli,
        Some(finished),
    ) {
        Err(why) => Err(lost(why)),
        Ok((Came::Lost(said), _)) => Err(said),
        Ok((Came::Right(_), rows)) => match rows {
            Value::Array(rows) => Ok(rows),
            _ => Err(lost("the part for this reading is missing".into())),
        },
    }
}

/// `model` with the part `key` placed once, where its own origin is. Its finished shapes are stated
/// there, and a part that stands in several places would be built as often.
fn at_home(mut model: Value, key: &str) -> Value {
    model["assembly"]["occurrences"] = json!([{"name": "Part:1", "document": key, "visible": true,
        "suppressed": false, "grounded": false,
        "matrix_mm": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]}]);
    model
}

/// None when nothing says why the trial doesn't fit.
fn build_alone(
    model: &Value,
    names: &ParameterNames,
    key: &str,
    name: &OsStr,
    cli: &Path,
) -> Result<Came, String> {
    let single = model.get("assembly").is_none();
    let model = if single {
        model.clone()
    } else {
        at_home(alone::model_of(model, names, key), key)
    };
    built(model, single, key, name, cli, None).map(|(came, _)| came)
}

/// [`build_alone`] for the model of the part alone. `finished` is the part whose finished shapes the bodies
/// are laid over: its own without one, and none at all when it holds nothing. With the outcome come the rows
/// in the way that they were built.
fn built(
    mut model: Value,
    single: bool,
    key: &str,
    name: &OsStr,
    cli: &Path,
    finished: Option<Option<Value>>,
) -> Result<(Came, Value), String> {
    let document =
        crate::document_mut(&mut model, key).ok_or("the part for this reading is missing")?;
    let whole = document.clone();
    *document = with_trial(document, false);
    let folder = Folder::new("trial").map_err(|why| format!("I/O error: {why}"))?;
    let model_path = folder.path().join("model.json");
    std::fs::write(&model_path, model.to_string()).map_err(|why| format!("I/O error: {why}"))?;
    let output = folder.path().join("script");
    std::fs::create_dir(&output).map_err(|why| format!("I/O error: {why}"))?;
    let mut found = Found::default();
    let ran = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        run_rounds(
            &Job {
                model: &model,
                model_path: &model_path,
                output: &output.join(name),
                cli: Some(cli),
                keep: None,
                only: (!single).then_some(key),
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
                _ => "an internal error stopped building this reading of the part".to_string(),
            };
            found.versions.abort_tries(&mut model, &why);
            let ids = whole["trial"]["try_ids"]
                .as_array()
                .cloned()
                .unwrap_or_default();
            let nested: Vec<Value> = try_log::collect(&model)
                .into_iter()
                .filter(|record| !ids.contains(&record["id"]))
                .collect();
            return Ok((
                Came::Lost(json!({"part": key, "refused": [], "why": why, "try_records": nested})),
                Value::Null,
            ));
        }
    };
    found
        .versions
        .finish_tries(&mut model, &done.emitted, &done.report.json, &found.forced);
    let trial_ids = whole["trial"]["try_ids"]
        .as_array()
        .cloned()
        .unwrap_or_default();
    let nested: Vec<Value> = solidcraft_emit::parts(&model)
        .into_iter()
        .flat_map(|(_, part)| try_log::records(part))
        .filter(|record| !trial_ids.contains(&record["id"]) && record["pending"] == json!(false))
        .collect();
    let outcome = if done.report.json["compared"] != json!(true)
        && done.report.json.get("failed_step").is_none()
    {
        "not reached"
    } else {
        "refused"
    };
    let lost = |mut said: Value| {
        said["try_records"] = json!(nested);
        said["outcome"] = json!(outcome);
        Came::Lost(said)
    };
    // A part that went back to a stored shape matches too, and proves nothing about the steps.
    let from_steps = found.forced.is_empty()
        && found.history.is_empty()
        && !done.emitted.stored.iter().any(|part| part.key == key);
    if done.report.ok && done.report.json["compared"] == json!(true) && from_steps {
        let over = match &finished {
            None => Some(&whole),
            Some(finished) => finished.as_ref(),
        };
        if let Some(why) = over.and_then(|over| overlay::differs(&output.join(name), over, cli)) {
            let said = json!({"part": key, "refused": [], "why": why});
            return Ok((lost(said), Value::Null));
        }
        let mut model = found.versions.applied(&model);
        if found.loose.contains(key) {
            crate::drop_relations(&mut model, key);
        }
        let rows = crate::document_mut(&mut model, key)
            .map_or(Value::Null, |document| document["timeline"].take());
        return Ok((Came::Right(nested.clone()), rows));
    }
    if let Some(said) = found.versions.fell_back(key) {
        return Ok((lost(said), Value::Null));
    }
    let stored = || done.emitted.stored.iter().find(|part| part.key == key);
    let problem = crate::last_problem(&done.report.json);
    let why = found
        .forced
        .get(key)
        .cloned()
        .or_else(|| stored().map(|part| part.reason.clone()))
        .or_else(|| (!problem.is_empty()).then(|| problem.to_string()))
        .unwrap_or_else(|| "it couldn't be built or compared".into());
    let said = json!({"part": key, "refused": [], "why": why});
    Ok((lost(said), Value::Null))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn part() -> Value {
        let row = |kind: &str, name: &str| json!({"id": name, "kind": kind, "name": name});
        json!({"timeline": [{"id": "t2_start", "kind": "base_step", "name": "Move1 start",
                "step_bodies": [{"name": "Body1", "step_text": "after"}]}, row("fillet", "Round1")],
            "warnings": ["Move1: refused"],
            "stored": {"id": "stored", "kind": "base_step", "step_bodies": [{"name": "Body1", "step_text": "end"}]},
            "other": {"without": ["Round1"], "warnings": [], "timeline": [{"id": "t3_start", "kind": "base_step",
                "step_bodies": [{"name": "Body1", "same_as": {"row": "t2_start", "body": "Body1"}}]}]},
            "trial": {"tries": ["Move1"], "warnings": ["Info: Move1: tried"],
                "timeline": [row("extrude", "Raise"), row("offset_faces", "Move1"), row("fillet", "Round1")]}})
    }

    #[test]
    fn a_trial_that_matches_takes_the_place_of_the_steps() {
        let mut document = part();
        take(&mut document, true);
        assert!(document.get(TRIAL).is_none());
        assert_eq!(document["timeline"][1]["name"], "Move1");
        assert_eq!(document["warnings"], json!(["Info: Move1: tried"]));
        // The version before it no longer finds its text in the part's own steps.
        assert_eq!(
            document["other"][0]["timeline"][0]["step_bodies"][0]["step_text"],
            "after"
        );
        assert_eq!(document["other"][1]["without"], json!(["Move1"]));
        assert_eq!(document["other"][1]["timeline"], part()["timeline"]);
    }

    #[test]
    fn a_trial_that_was_refused_is_named_with_the_step_and_the_reason() {
        let mut model = part();
        model["source"] = json!({"document": "Block"});
        let lost = json!({"part": "part", "tries": ["Move1"],
            "refused": [{"step": "t3", "name": "Round1", "why": "no solid"}]});
        assert_eq!(
            note(&model, &lost).unwrap(),
            "Block: the most likely reading of Move1 wasn't used, because SolidCraft refused Round1 in it: no solid"
        );
        // A trial that only gives another shape names no step.
        for differs in [
            json!({"part": "part", "tries": ["Move1"], "refused": [{"why": "another shape"}]}),
            json!({"part": "part", "tries": ["Move1"], "refused": [], "why": "another shape"}),
        ] {
            assert_eq!(
                note(&model, &differs).unwrap(),
                "Block: the most likely reading of Move1 wasn't used, because another shape"
            );
        }
    }

    #[test]
    fn no_trial_ends_without_a_word() {
        let mut whole = part();
        whole["source"] = json!({"document": "Block"});
        let missing = Path::new("/no/such/solidcraft-cli");
        let forced = BTreeMap::from([("part".to_string(), "no solid".to_string())]);
        let mut model = whole.clone();
        let lost = settle(
            &mut model,
            Path::new("part.json"),
            Some(missing),
            &forced,
            1,
        )
        .unwrap();
        assert_eq!(lost.len(), 1);
        let records = try_log::collect(&model);
        assert_eq!(records.len(), 1);
        assert_eq!(records[0]["outcome"], "not reached");
        assert_eq!(records[0]["reason"], "no solid");
        assert!(model.get(TRIAL).is_none());
        assert_eq!(
            note(&model, &lost[0]).unwrap(),
            "Block: the most likely reading of Move1 wasn't used, because the part comes as finished shape for another reason"
        );
        // One that can't be built says so too.
        let mut model = whole.clone();
        let lost = settle(
            &mut model,
            Path::new("part.json"),
            Some(missing),
            &BTreeMap::new(),
            1,
        );
        let lost = lost.unwrap();
        let records = try_log::collect(&model);
        assert_eq!(records.len(), 1);
        assert!(records[0]["reason"]
            .as_str()
            .is_some_and(|why| !why.is_empty()));
        let said = note(&model, &lost[0]).unwrap();
        assert!(said.contains("Move1 wasn't used, because"), "{said}");
        // Without a trial there is nothing to say.
        assert!(settle(
            &mut model,
            Path::new("part.json"),
            None,
            &BTreeMap::new(),
            1
        )
        .is_none());
    }

    /// Needs SolidCraft: set SOLIDCRAFT_CLI to a solidcraft-cli binary.
    #[test]
    fn a_right_trial_is_kept_for_a_part_that_stands_elsewhere_in_an_assembly() {
        let Ok(cli) = std::env::var("SOLIDCRAFT_CLI") else {
            eprintln!("SOLIDCRAFT_CLI is not set; skipping");
            return;
        };
        let folder = Folder::new("placed").unwrap();
        let models = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/models");
        let text = std::fs::read_to_string(models.join("box_hole.json")).unwrap();
        let steps: Value = serde_json::from_str(&text).unwrap();
        let script = solidcraft_emit::emit(&steps).unwrap().script;
        std::fs::write(folder.path().join("box.json"), script.to_string()).unwrap();
        let made = std::process::Command::new(&cli)
            .args(["run", "box.json", "--out", "box.step"])
            .current_dir(folder.path())
            .output()
            .unwrap();
        assert!(made.status.success(), "{made:?}");
        let finished = std::fs::read_to_string(folder.path().join("box.step")).unwrap();
        let shape = |id: &str| {
            json!({"id": id, "name": id, "kind": "base_step", "suppressed": false,
                "step_bodies": [{"name": steps["bodies"][0]["name"], "step_text": finished}]})
        };
        let mut document = steps.clone();
        document["timeline"] = json!([shape("start")]);
        document["stored"] = shape("end");
        document[TRIAL] =
            json!({"tries": ["Hole1"], "warnings": [], "timeline": steps["timeline"]});
        // Beside the origin, and a second time turned by a quarter.
        let mut model = json!({"schema": steps["schema"], "assembly": {"documents": {"c1": document},
            "refusals": [], "occurrences": [
                {"name": "Box:1", "document": "c1", "visible": true, "suppressed": false,
                    "grounded": false, "matrix_mm": [1, 0, 0, 100, 0, 1, 0, 50, 0, 0, 1, 25]},
                {"name": "Box:2", "document": "c1", "visible": true, "suppressed": false,
                    "grounded": false, "matrix_mm": [0, -1, 0, -80, 1, 0, 0, 0, 0, 0, 1, 0]}]}});
        let lost = settle(
            &mut model,
            Path::new("design.solidcraft.json"),
            Some(Path::new(&cli)),
            &BTreeMap::new(),
            1,
        );
        assert_eq!(lost, Some(Vec::new()));
        let part = &model["assembly"]["documents"]["c1"];
        assert_eq!(part["timeline"], steps["timeline"]);
        assert!(part.get(TRIAL).is_none());
        assert_eq!(
            model["assembly"]["occurrences"].as_array().unwrap().len(),
            2
        );
    }

    #[test]
    fn a_trial_that_differs_leaves_nothing_behind() {
        let mut document = part();
        take(&mut document, false);
        let mut before = part();
        before.as_object_mut().unwrap().remove(TRIAL);
        assert_eq!(document, before);
    }
}
