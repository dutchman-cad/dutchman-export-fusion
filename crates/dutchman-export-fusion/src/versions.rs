//! The other versions of a part, for a step that SolidCraft refuses.
//!
//! The exporter reads a part again without the steps that SolidCraft often refuses, and puts what
//! comes of it under `other`: the shape just after such a step is stored, and the steps after it
//! stay editable. When SolidCraft stops at a step of a part, or its steps give another shape, the
//! versions are tried one after another, the one with the most editable steps first.

use crate::document_mut;
use serde_json::{json, Value};
use solidcraft_emit::{part_name, Emitted};
use std::cmp::Reverse;
use std::collections::{BTreeMap, BTreeSet};

/// The exporter writes this where the reason belongs, in the note about the step that a version
/// does without. addin/extract/versions.py has the same text.
const WITHOUT: &str = "this version of the part does without the step";

/// Rows that are no editable step.
const NO_STEP: [&str; 7] = [
    "base_step",
    "base_mesh",
    "base_wire",
    "empty_base",
    "unsupported",
    "sketch",
    "construction_plane",
];

fn list<'a>(value: &'a Value, key: &str) -> &'a [Value] {
    value[key].as_array().map_or(&[], Vec::as_slice)
}

fn rows(timeline: &Value) -> impl Iterator<Item = &Value> {
    timeline
        .as_array()
        .into_iter()
        .flatten()
        .filter(|row| row["suppressed"] != json!(true))
}

/// Whether a timeline row is a step that can be edited, not a finished shape or a sketch.
pub fn is_step(row: &Value) -> bool {
    row["suppressed"] != json!(true)
        && !row["kind"]
            .as_str()
            .is_some_and(|kind| NO_STEP.contains(&kind))
}

/// The versions of a part beside its own steps.
pub fn of(document: &Value) -> Vec<&Value> {
    match &document["other"] {
        Value::Array(versions) => versions.iter().collect(),
        Value::Null => Vec::new(),
        version => vec![version],
    }
}

/// The versions under a part's `other`, to change them.
pub fn of_mut(other: &mut Value) -> Vec<&mut Value> {
    match other {
        Value::Array(versions) => versions.iter_mut().collect(),
        Value::Null => Vec::new(),
        version => vec![version],
    }
}

/// The name of the row that a command called `command` was written for. A command carries its
/// component's name, as in `Fillet1 (Block)`, and its number where one step takes several, as in
/// `Hole1_2 (Block)`.
fn row_named<'a>(timeline: &'a Value, command: &str) -> Option<&'a str> {
    rows(timeline)
        .filter_map(|row| row["name"].as_str())
        .filter(|name| {
            command.strip_prefix(name).is_some_and(|rest| {
                let rest = rest.strip_prefix('_').map_or(rest, |number| {
                    let left = number.trim_start_matches(|c: char| c.is_ascii_digit());
                    if left.len() < number.len() {
                        left
                    } else {
                        rest
                    }
                });
                rest.is_empty() || rest.starts_with(" (")
            })
        })
        .max_by_key(|name| name.len())
}

/// What went wrong with the steps of a part, or of one of its versions.
struct Failure {
    /// The step that SolidCraft stopped at, when it is known.
    step: Option<String>,
    /// SolidCraft's own words for that step, or a full reason without one.
    why: String,
}

impl Failure {
    /// The failure in words, for a note that starts with the step `at`.
    fn said(&self, at: Option<&str>) -> String {
        match self.step.as_deref() {
            Some(step) if Some(step) == at => format!("SolidCraft refused it: {}", self.why),
            Some(step) => format!("SolidCraft refused {step}: {}", self.why),
            None => self.why.clone(),
        }
    }
}

/// How often SolidCraft has refused the step of `version` that it refused most.
fn most_refusals(version: &Value, failures: &[Failure]) -> usize {
    rows(&version["timeline"])
        .filter_map(|row| row["name"].as_str())
        .map(|name| {
            failures
                .iter()
                .filter(|failure| failure.step.as_deref() == Some(name))
                .count()
        })
        .max()
        .unwrap_or(0)
}

/// What is left to try for a part.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Turn {
    /// Another version is in use now.
    Version,
    /// No version worked, and the part has its own steps again.
    Original,
    /// The part has no version to try, and nothing changed.
    Nothing,
}

/// Which version of each part is in use, by document key.
#[derive(Default)]
pub struct Versions {
    using: BTreeMap<String, usize>,
    tried: BTreeMap<String, BTreeSet<usize>>,
    failures: BTreeMap<String, Vec<Failure>>,
}

impl Versions {
    /// Whether a part has another version than its own steps.
    pub fn in_use(&self, key: &str) -> bool {
        self.using.contains_key(key)
    }

    pub fn any_in_use(&self) -> bool {
        !self.using.is_empty()
    }

    /// The steps of a part didn't work: go on to its next version. `stopped_at` is the name of the
    /// command that SolidCraft refused, if it is known, and `problem` its words about it. `why` is
    /// the full reason, for a failure that no step can be named for. A version is tried once. One
    /// that still has a refused step comes after the others: from another start the step often
    /// works. A step that was refused twice is not tried again.
    pub fn next(
        &mut self,
        document: &Value,
        key: &str,
        stopped_at: Option<&str>,
        problem: &str,
        why: &str,
    ) -> Turn {
        let versions = of(document);
        if versions.is_empty() {
            return Turn::Nothing;
        }
        let timeline = self
            .using
            .get(key)
            .and_then(|at| versions.get(*at))
            .map_or(&document["timeline"], |version| &version["timeline"]);
        let step = stopped_at
            .and_then(|command| row_named(timeline, command))
            .map(str::to_string);
        let failures = self.failures.entry(key.to_string()).or_default();
        let why = if step.is_some() { problem } else { why }.to_string();
        failures.push(Failure { step, why });
        let tried = self.tried.entry(key.to_string()).or_default();
        let next = versions
            .iter()
            .enumerate()
            .filter(|(at, _)| !tried.contains(at))
            .map(|(at, version)| (at, version, most_refusals(version, failures)))
            .filter(|(_, _, refusals)| *refusals < 2)
            .min_by_key(|(_, version, refusals)| {
                let steps = rows(&version["timeline"])
                    .filter(|row| is_step(row))
                    .count();
                (*refusals, Reverse(steps))
            })
            .map(|(at, _, _)| at);
        if let Some(at) = next {
            tried.insert(at);
            self.using.insert(key.to_string(), at);
            return Turn::Version;
        }
        if self.using.remove(key).is_some() {
            Turn::Original
        } else {
            Turn::Nothing
        }
    }

    /// Go on to the next version of every part that the emitter itself couldn't write from its
    /// steps. Gives whether that changed anything, so the script has to be written again.
    pub fn next_of_lost(
        &mut self,
        model: &Value,
        emitted: &Emitted,
        forced: &BTreeMap<String, String>,
    ) -> bool {
        let mut changed = false;
        for (key, document) in solidcraft_emit::parts(model) {
            if forced.contains_key(key) {
                continue;
            }
            if let Some(part) = emitted.stored.iter().find(|part| part.key == key) {
                changed |= self.next(document, key, None, "", &part.reason) != Turn::Nothing;
            }
        }
        changed
    }

    /// `model` with the versions that are in use in place of the parts' own steps. Such a part is
    /// then like any other: it has no `other` any more, and the warnings are the version's.
    pub fn applied(&self, model: &Value) -> Value {
        let mut model = model.clone();
        for (key, at) in &self.using {
            let Some(document) = document_mut(&mut model, key) else {
                continue;
            };
            let Some(version) = of(document).get(*at).copied() else {
                continue;
            };
            let mut timeline = version["timeline"].clone();
            fill_texts(&mut timeline, document, |_| true);
            let failures = self.failures.get(key).map_or(&[][..], Vec::as_slice);
            let warnings = noted(list(version, "warnings"), failures, part_name(document));
            if let Some(fields) = document.as_object_mut() {
                fields.insert("timeline".into(), timeline);
                fields.insert("warnings".into(), warnings);
                fields.remove("other");
            }
        }
        model
    }
}

/// A version's warnings, with what went wrong in the note about the step it does without.
fn noted(warnings: &[Value], failures: &[Failure], part: &str) -> Value {
    let why = |at: Option<&str>| {
        let mut said: Vec<String> = Vec::new();
        for failure in failures {
            let one = failure.said(at);
            if !said.contains(&one) {
                said.push(one);
            }
        }
        said.join("; ")
    };
    let mut told = false;
    let mut notes: Vec<Value> = warnings
        .iter()
        .map(|note| {
            let Some((lead, rest)) = note.as_str().and_then(|text| text.split_once(WITHOUT)) else {
                return note.clone();
            };
            told = true;
            // The lead ends with the type and the name of the step.
            let at = failures
                .iter()
                .filter_map(|failure| failure.step.as_deref())
                .find(|step| lead.ends_with(&format!(" {step}: ")));
            json!(format!("{lead}{}{rest}", why(at)))
        })
        .collect();
    if !told {
        // The part begins behind a later step, and the note about that one has its own reason.
        notes.push(json!(format!(
            "{part}: {}; that step is part of the stored geometry",
            why(None)
        )));
    }
    Value::Array(notes)
}

/// Give the bodies that only name another one with the same STEP text that text, where `wanted`
/// takes it. One that isn't found stays without, and the emitter refuses it.
pub fn fill_texts(timeline: &mut Value, document: &Value, wanted: fn(&str) -> bool) {
    for body in timeline
        .as_array_mut()
        .into_iter()
        .flatten()
        .filter_map(|row| row.get_mut("step_bodies")?.as_array_mut())
        .flatten()
    {
        let text = shared_text(body, document)
            .filter(|text| wanted(text))
            .map(str::to_string);
        if let (Some(text), Some(fields)) = (text, body.as_object_mut()) {
            fields.remove("same_as");
            fields.insert("step_text".into(), json!(text));
        }
    }
}

/// The STEP text of the body that `body` says it is the same as.
fn shared_text<'a>(body: &Value, document: &'a Value) -> Option<&'a str> {
    let same = body.get("same_as")?;
    list(document, "timeline")
        .iter()
        .chain(document.get("stored"))
        .filter(|row| row["kind"] == "base_step" && row["id"] == same["row"])
        .flat_map(|row| list(row, "step_bodies"))
        .find(|other| other["name"] == same["body"])?["step_text"]
        .as_str()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(kind: &str, name: &str) -> Value {
        json!({"id": name, "kind": kind, "name": name})
    }

    /// Two offsets and two fillets, with a version behind each offset.
    fn part() -> Value {
        let cut = |step: &str, left: usize| {
            format!("Block/{step}: OffsetFacesFeature {step}: {WITHOUT}; 2 steps up to and including this one are kept as stored geometry, and the {left} steps after it stay editable")
        };
        json!({"source": {"document": "Block"}, "warnings": ["Info: of the steps"],
            "stored": {"id": "stored", "kind": "base_step",
                "step_bodies": [{"name": "Body1", "step_text": "the end"}]},
            "timeline": [row("extrude", "Raise"), row("offset_faces", "Offset1"),
                row("fillet", "Round1"), row("offset_faces", "Offset2"), row("fillet", "Round2")],
            "other": [
                {"without": ["Offset1"], "warnings": [cut("Offset1", 3)], "timeline": [
                    {"id": "a", "kind": "base_step", "name": "start", "step_bodies": [
                        {"name": "Body1", "step_text": "after Offset1"}]},
                    row("fillet", "Round1"), row("offset_faces", "Offset2"), row("fillet", "Round2")]},
                {"without": ["Offset1", "Offset2"], "warnings": [cut("Offset2", 1)], "timeline": [
                    {"id": "b", "kind": "base_step", "name": "start", "step_bodies": [
                        {"name": "Body1", "same_as": {"row": "stored", "body": "Body1"}}]},
                    row("fillet", "Round2")]}]})
    }

    fn names(model: &Value) -> Vec<&str> {
        rows(&model["timeline"])
            .filter_map(|row| row["name"].as_str())
            .collect()
    }

    #[test]
    fn a_command_is_traced_to_the_step_it_was_written_for() {
        let timeline = json!([
            row("hole", "Hole1"),
            row("fillet", "Fillet1"),
            row("fillet", "Fillet1 (2)")
        ]);
        for (command, step) in [
            ("Hole1", Some("Hole1")),
            ("Hole1_2 (Block)", Some("Hole1")),
            ("Fillet1 (Block)", Some("Fillet1")),
            ("Fillet1 (2) (Block)", Some("Fillet1 (2)")),
            ("Fillet12", None),
            ("Hole1_b", None),
            ("__base_0_0", None),
        ] {
            assert_eq!(row_named(&timeline, command), step, "{command}");
        }
    }

    #[test]
    fn the_first_of_two_refused_steps_costs_only_the_steps_before_it() {
        let part = part();
        let mut versions = Versions::default();
        let turn = versions.next(&part, "part", Some("Offset1"), "no solid", "no solid");
        assert_eq!(turn, Turn::Version);
        let used = versions.applied(&part);
        assert_eq!(names(&used), ["start", "Round1", "Offset2", "Round2"]);
        assert!(used.get("other").is_none());
        assert_eq!(
            used["warnings"],
            json!(["Block/Offset1: OffsetFacesFeature Offset1: SolidCraft refused it: no solid; 2 steps up to and including this one are kept as stored geometry, and the 3 steps after it stay editable"])
        );

        // The second offset is refused too: the other version is left, then the part's own steps.
        let turn = versions.next(&part, "part", Some("Offset2"), "a gap", "a gap");
        assert_eq!(turn, Turn::Version);
        let used = versions.applied(&part);
        assert_eq!(names(&used), ["start", "Round2"]);
        assert_eq!(
            used["timeline"][0]["step_bodies"][0],
            json!({"name": "Body1", "step_text": "the end"})
        );
        let note = used["warnings"][0].as_str().unwrap();
        assert!(
            note.contains("Offset2: SolidCraft refused Offset1: no solid; SolidCraft refused it: a gap; 2 steps"),
            "{note}"
        );
        assert_eq!(
            versions.next(&part, "part", Some("Round2"), "no", "no"),
            Turn::Original
        );
        assert_eq!(versions.applied(&part), part);
        assert_eq!(
            versions.next(&part, "part", Some("Offset1"), "no", "no"),
            Turn::Nothing
        );
    }

    #[test]
    fn a_version_that_still_has_the_refused_step_comes_last() {
        let part = part();
        let mut versions = Versions::default();
        assert_eq!(
            versions.next(&part, "part", Some("Offset2"), "no", "no"),
            Turn::Version
        );
        assert_eq!(names(&versions.applied(&part)), ["start", "Round2"]);

        // The fillet is refused behind the first offset, and may still work behind the second.
        let mut versions = Versions::default();
        for (step, left) in [
            ("Offset1", &["start", "Round1", "Offset2", "Round2"][..]),
            ("Round2", &["start", "Round2"]),
        ] {
            assert_eq!(
                versions.next(&part, "part", Some(step), "no", "no"),
                Turn::Version
            );
            assert_eq!(names(&versions.applied(&part)), left);
        }
    }

    #[test]
    fn a_step_that_was_refused_twice_is_not_tried_again() {
        let part = part();
        let mut versions = Versions::default();
        for turn in [Turn::Version, Turn::Original] {
            assert_eq!(
                versions.next(&part, "part", Some("Round2"), "no", "no"),
                turn
            );
        }
    }

    #[test]
    fn another_shape_tries_every_version_with_the_most_steps_first() {
        let mut part = part();
        part["other"].as_array_mut().unwrap().reverse();
        let mut versions = Versions::default();
        for steps in [3, 1] {
            assert_eq!(
                versions.next(&part, "part", None, "", "its steps give another shape: x"),
                Turn::Version
            );
            let used = versions.applied(&part);
            assert_eq!(
                rows(&used["timeline"]).filter(|r| is_step(r)).count(),
                steps
            );
        }
        assert_eq!(
            versions.next(&part, "part", None, "", "its steps give another shape: x"),
            Turn::Original
        );
    }

    #[test]
    fn a_part_that_begins_behind_a_later_step_still_names_the_refused_one() {
        let failures = [Failure {
            step: Some("Offset1".into()),
            why: "no".into(),
        }];
        let notes = noted(
            &[json!("Block/Mirror1: it repeats Offset1")],
            &failures,
            "Block",
        );
        assert_eq!(
            notes[1],
            "Block: SolidCraft refused Offset1: no; that step is part of the stored geometry"
        );
    }
}
