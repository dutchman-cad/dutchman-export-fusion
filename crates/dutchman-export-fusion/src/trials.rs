//! Steps that only SolidCraft can prove.
//!
//! What Fusion says about a step isn't always enough to be certain what it did. The add-in then keeps the
//! shape that the step leaves, and also reads the part with the most likely step, under `trial`. Here
//! such a part is built alone from the trial. Only when all its bodies match Fusion's does the trial take
//! the place of the part's own steps. Those become a version of the part, so they are still there when
//! the whole design comes out differently.
//!
//! A trial begins further ahead than the part does, so SolidCraft can refuse a step of it that the part never
//! had. What it refused goes back to the add-in, which reads the trial again from behind that step.

use crate::runs::Folder;
use crate::{alone, run_rounds, validate, versions, Found, Job};
use serde_json::{json, Value};
use solidcraft_emit::ParameterNames;
use std::cell::RefCell;
use std::collections::BTreeMap;
use std::ffi::OsStr;
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};

const TRIAL: &str = "trial";

/// Build every trial, at most `runs` at the same time, and put those that match in the place of the
/// part's steps. The others are dropped. Gives what SolidCraft refused in those, or None when the design
/// has no trial at all.
pub fn settle(
    model: &mut Value,
    output: &Path,
    cli: Option<&Path>,
    forced: &BTreeMap<String, String>,
    runs: usize,
) -> Option<Vec<Value>> {
    let keys: Vec<String> = solidcraft_emit::parts(model)
        .into_iter()
        .filter(|(_, document)| document.get(TRIAL).is_some())
        .map(|(key, _)| key.to_string())
        .collect();
    if keys.is_empty() {
        return None;
    }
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
                        if let Some(one) = build(whole, &names, key, name, &cli) {
                            came.push(((*key).clone(), one));
                        }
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
                .any(|(of, one)| of == key && matches!(one, Came::Right));
            take(document, right);
        }
    }
    let mut refused: Vec<(String, Value)> = came
        .into_iter()
        .filter_map(|(key, one)| match one {
            Came::Refused(said) => Some((key, said)),
            Came::Right => None,
        })
        .collect();
    refused.sort_by(|a, b| a.0.cmp(&b.0));
    Some(refused.into_iter().map(|(_, said)| said).collect())
}

/// What came of building a trial.
enum Came {
    /// Its bodies are exactly Fusion's.
    Right,
    /// What SolidCraft refused in it, as [`versions::Versions::fell_back`] says it.
    Refused(Value),
}

/// What to say about a trial that wasn't taken, from what [`settle`] gives. None when no step is named.
pub fn note(model: &Value, lost: &Value) -> Option<String> {
    let refused = lost["refused"].as_array()?;
    let step = refused.iter().find(|step| step["name"].is_string())?;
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
        "{}: the most likely reading of {} wasn't used, because SolidCraft refused {} in it: {}",
        crate::part_name(part),
        tries.join(", "),
        step["name"].as_str()?,
        step["why"].as_str().unwrap_or("it gave no reason")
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

/// Build the trial of the part `key` alone. None when it can't be built or compared, and SolidCraft names
/// no step for that.
fn build(
    model: &Value,
    names: &ParameterNames,
    key: &str,
    name: &OsStr,
    cli: &Path,
) -> Option<Came> {
    let single = model.get("assembly").is_none();
    let mut model = if single {
        model.clone()
    } else {
        alone::model_of(model, names, key)
    };
    let document = crate::document_mut(&mut model, key)?;
    let tries = document[TRIAL]["tries"].clone();
    *document = with_trial(document, false);
    let folder = Folder::new("trial").ok()?;
    let model_path = folder.path().join("model.json");
    std::fs::write(&model_path, model.to_string()).ok()?;
    let output = folder.path().join("script");
    std::fs::create_dir(&output).ok()?;
    let mut found = Found::default();
    let done = run_rounds(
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
    .ok()?;
    // A part that went back to a stored shape matches too, and proves nothing about the steps.
    let from_steps = found.forced.is_empty()
        && found.history.is_empty()
        && !done.emitted.stored.iter().any(|part| part.key == key);
    if done.report.ok && done.report.json["compared"] == json!(true) && from_steps {
        return Some(Came::Right);
    }
    let mut said = found.versions.fell_back(key)?;
    said["tries"] = tries;
    Some(Came::Refused(said))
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
        let differs =
            json!({"part": "part", "tries": ["Move1"], "refused": [{"why": "another shape"}]});
        assert_eq!(note(&model, &differs), None);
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
