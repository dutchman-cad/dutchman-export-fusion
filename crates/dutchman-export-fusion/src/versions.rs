//! The other versions of a part, for a step that SolidCraft refuses.
//!
//! The exporter reads a part again without the steps that SolidCraft often refuses, and puts what
//! comes of it under `other`: the shape just after such a step is stored, and the steps after it
//! stay editable. When SolidCraft stops at a step of a part, or its steps give another shape, the
//! versions are tried one after another, the one with the most editable steps first.
//!
//! Before that, a single step can have other ways to write it, under its row's `other_ways`: a fillet
//! as several steps, or a chamfer without the flat corners. They cost no other step, so they come
//! first. A way is only kept while the finished bodies match Fusion's, like a version.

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

/// Whether a part has a version, or a step that can be written in another way.
pub fn has_any(document: &Value) -> bool {
    let written_twice = |timeline: &Value| rows(timeline).any(|row| !ways_of(row).is_empty());
    !of(document).is_empty() || written_twice(&document["timeline"])
}

/// The other ways to write a step.
fn ways_of(row: &Value) -> &[Value] {
    list(row, "other_ways")
}

/// A step that is written in another way now.
#[derive(Clone)]
struct Way {
    step: String,
    /// Which of its ways, from 0.
    at: usize,
    /// What went wrong with the step before it, in words.
    why: String,
}

fn step_named<'a>(timeline: &'a Value, name: &str) -> Option<&'a Value> {
    rows(timeline).find(|row| row["name"].as_str() == Some(name) && is_step(row))
}

/// The steps that `way` puts in place of its own.
fn steps_of<'a>(timeline: &'a Value, way: &Way) -> &'a [Value] {
    step_named(timeline, &way.step)
        .and_then(|row| ways_of(row).get(way.at))
        .map_or(&[], |found| list(found, "steps"))
}

/// `timeline` with the steps in `ways` written in another way. A pattern or mirror that repeats such a
/// step repeats all that stand for it.
fn rewritten(timeline: &Value, ways: &[Way]) -> Value {
    let mut result = timeline.clone();
    let Some(found) = result.as_array_mut() else {
        return result;
    };
    for way in ways {
        let mut steps = steps_of(timeline, way).to_vec();
        let at = found.iter().position(|row| {
            row["suppressed"] != json!(true)
                && row["name"].as_str() == Some(way.step.as_str())
                && is_step(row)
        });
        let (Some(at), false) = (at, steps.is_empty()) else {
            continue;
        };
        for step in &mut steps {
            // The export may have named the body only after it wrote the ways.
            if let Some(body) = found[at].get("body") {
                step["body"] = body.clone();
            }
        }
        let names: Vec<Value> = steps.iter().map(|step| step["name"].clone()).collect();
        drop(found.splice(at..=at, steps));
        for row in found.iter_mut() {
            for pointer in ["/features", "/parameters/features"] {
                let Some(repeated) = row.pointer_mut(pointer).and_then(Value::as_array_mut) else {
                    continue;
                };
                if let Some(place) = repeated
                    .iter()
                    .position(|name| name.as_str() == Some(way.step.as_str()))
                {
                    drop(repeated.splice(place..=place, names.clone()));
                }
            }
        }
    }
    result
}

/// What the report says about the steps in `ways`.
fn way_notes(timeline: &Value, ways: &[Way], part: &str) -> Vec<Value> {
    let mut notes = Vec::new();
    for way in ways {
        let steps = steps_of(timeline, way);
        let names: Vec<&str> = steps
            .iter()
            .filter_map(|step| step["name"].as_str())
            .collect();
        let how = if names == [way.step.as_str()] {
            "it's written in another way".to_string()
        } else {
            format!(
                "it's written as {} steps: {}",
                names.len(),
                names.join(", ")
            )
        };
        notes.push(json!(format!(
            "Info: {part}: {}: {}, so {how}",
            way.step, way.why
        )));
        let note = step_named(timeline, &way.step)
            .and_then(|row| ways_of(row).get(way.at))
            .and_then(|found| found["note"].as_str());
        if let Some(note) = note {
            notes.push(json!(note));
        }
    }
    notes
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

/// The step that a failed build names, when the build went on behind it and gives no number for it.
fn step_mentioned<'a>(timeline: &'a Value, problem: &str) -> Option<&'a str> {
    let output = problem.strip_prefix("solidcraft-cli eval failed: ")?;
    let part_of_word = |c: char| c.is_alphanumeric() || c == '_';
    let mentions = |name: &str| {
        output.match_indices(name).any(|(at, found)| {
            !output[..at].ends_with(part_of_word)
                && !output[at + found.len()..].starts_with(part_of_word)
        })
    };
    rows(timeline)
        .filter(|row| is_step(row))
        .filter_map(|row| row["name"].as_str())
        .filter(|name| !name.is_empty() && mentions(name))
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
    /// The steps written in another way, in the order they were changed. They belong to the timeline
    /// in use: another version begins without them.
    ways: BTreeMap<String, Vec<Way>>,
    /// How many ways of a step were tried, by document key, version, and step.
    ways_tried: BTreeMap<(String, Option<usize>, String), usize>,
}

/// The steps of the part `document` as its version `at` has them, or its own.
fn timeline_of(document: &Value, at: Option<usize>) -> &Value {
    at.and_then(|at| of(document).get(at).copied())
        .map_or(&document["timeline"], |version| &version["timeline"])
}

impl Versions {
    /// Whether a part has other steps than its own: a version, or a step written in another way.
    pub fn in_use(&self, key: &str) -> bool {
        self.using.contains_key(key) || self.ways.contains_key(key)
    }

    pub fn any_in_use(&self) -> bool {
        !self.using.is_empty() || !self.ways.is_empty()
    }

    /// Take back every step that is written in another way. Gives the keys of their parts.
    pub fn drop_ways(&mut self) -> Vec<String> {
        std::mem::take(&mut self.ways).into_keys().collect()
    }

    /// Write one step of a part in the next way it has. When SolidCraft refused a step, it's that one,
    /// or one that it repeats. Else it's a step that is written in another way already, the last one
    /// first, or one whose way is meant for another shape too. Gives whether there was such a step.
    /// Each way is used once, so this ends.
    fn next_way(&mut self, document: &Value, key: &str, failure: &Failure) -> bool {
        let at = self.using.get(key).copied();
        let timeline = timeline_of(document, at);
        let used = self.ways.get(key).cloned().unwrap_or_default();
        let named = |name: &str| {
            used.iter()
                .find(|way| {
                    steps_of(timeline, way)
                        .iter()
                        .any(|step| step["name"].as_str() == Some(name))
                })
                .map_or(name, |way| way.step.as_str())
                .to_string()
        };
        let mut wanted: Vec<String> = Vec::new();
        if let Some(step) = failure.step.as_deref() {
            wanted.push(named(step));
            if let Some(row) = step_named(timeline, step) {
                for pointer in ["/features", "/parameters/features"] {
                    let repeated = row.pointer(pointer).and_then(Value::as_array);
                    wanted.extend(
                        repeated
                            .into_iter()
                            .flatten()
                            .filter_map(Value::as_str)
                            .map(str::to_string),
                    );
                }
            }
        } else {
            wanted.extend(used.iter().rev().map(|way| way.step.clone()));
            wanted.extend(
                rows(timeline)
                    .filter(|row| {
                        ways_of(row)
                            .iter()
                            .any(|way| way["if_shape_differs"] == json!(true))
                    })
                    .filter_map(|row| row["name"].as_str().map(str::to_string)),
            );
        }
        for step in wanted {
            let ways = step_named(timeline, &step).map_or(&[][..], ways_of);
            let tried = self
                .ways_tried
                .entry((key.to_string(), at, step.clone()))
                .or_default();
            if *tried >= ways.len() {
                continue;
            }
            let way = Way {
                why: failure.said(Some(&step)),
                step,
                at: *tried,
            };
            *tried += 1;
            let used = self.ways.entry(key.to_string()).or_default();
            match used.iter_mut().find(|known| known.step == way.step) {
                // The reason stays the one why the step itself wasn't kept.
                Some(known) => known.at = way.at,
                None => used.push(way),
            }
            return true;
        }
        false
    }

    /// The steps of a part didn't work: write a step in another way, or go on to the part's next
    /// version when there is no other way. `stopped_at` is the name of the command that SolidCraft
    /// refused, if it is known, and `problem` its words about it. `why` is the full reason, for a
    /// failure that no step can be named for. A version is tried once. One that still has a refused
    /// step comes after the others: from another start the step can work. A step that was refused
    /// twice is not tried again.
    pub fn next(
        &mut self,
        document: &Value,
        key: &str,
        stopped_at: Option<&str>,
        problem: &str,
        why: &str,
    ) -> Turn {
        if !has_any(document) {
            return Turn::Nothing;
        }
        let versions = of(document);
        let timeline = rewritten(
            timeline_of(document, self.using.get(key).copied()),
            self.ways.get(key).map_or(&[][..], Vec::as_slice),
        );
        let step = stopped_at
            .and_then(|command| row_named(&timeline, command))
            .map(str::to_string);
        let mentioned = match (&step, stopped_at) {
            (None, None) => step_mentioned(&timeline, problem).map(str::to_string),
            _ => None,
        };
        let why = if step.is_some() { problem } else { why }.to_string();
        let mut failure = Failure { step, why };
        // A command that no row is known for says nothing about the shape, so no way fits it.
        let mut moved = false;
        if mentioned.is_some() {
            let refused = Failure {
                step: mentioned,
                why: problem.to_string(),
            };
            moved = self.next_way(document, key, &refused);
            if moved {
                failure = refused;
            }
        } else if failure.step.is_some() || stopped_at.is_none() {
            moved = self.next_way(document, key, &failure);
        }
        let failures = self.failures.entry(key.to_string()).or_default();
        failures.push(failure);
        if moved {
            return Turn::Version;
        }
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
            self.ways.remove(key);
            return Turn::Version;
        }
        let rewritten = self.ways.remove(key).is_some();
        if self.using.remove(key).is_some() || rewritten {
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
        for (key, ways) in &self.ways {
            let Some(document) = document_mut(&mut model, key) else {
                continue;
            };
            let notes = way_notes(&document["timeline"], ways, part_name(document));
            let timeline = rewritten(&document["timeline"], ways);
            let mut warnings = list(document, "warnings").to_vec();
            warnings.extend(notes);
            if let Some(fields) = document.as_object_mut() {
                fields.insert("timeline".into(), timeline);
                fields.insert("warnings".into(), Value::Array(warnings));
                // These steps were compared with the part's shape, so nothing is left to choose.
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

    /// A block with a fillet of two edges that has two other ways, a chamfer with flat corners, and a
    /// mirror of both.
    fn two_ways() -> Value {
        let way = |names: &[&str]| {
            let steps: Vec<Value> = names.iter().map(|name| row("fillet", name)).collect();
            json!({ "steps": steps })
        };
        let mut round = row("fillet", "Round1");
        round["body"] = json!("Body1");
        round["other_ways"] = json!([
            way(&["Round1_concave", "Round1_convex"]),
            way(&["Round1_s1", "Round1_s2"])
        ]);
        let mut chamfer = row("chamfer", "Chamfer1");
        chamfer["flat_corners"] = json!([[0, 0, 0]]);
        chamfer["other_ways"] = json!([{"steps": [row("chamfer", "Chamfer1")],
            "if_shape_differs": true, "note": "Chamfer1: a pointed corner"}]);
        let mut mirror = row("mirror", "Mirror1");
        mirror["features"] = json!(["Round1", "Chamfer1"]);
        json!({"source": {"document": "Block"}, "warnings": [],
            "timeline": [row("extrude", "Raise"), round, chamfer, mirror]})
    }

    #[test]
    fn a_refused_fillet_is_written_in_its_other_ways_first() {
        let part = two_ways();
        let mut versions = Versions::default();
        for (refused, first, second) in [
            ("Round1 (Block)", "Round1_concave", "Round1_convex"),
            ("Round1_convex (Block)", "Round1_s1", "Round1_s2"),
        ] {
            assert_eq!(
                versions.next(&part, "part", Some(refused), "no solid", "x"),
                Turn::Version
            );
            assert!(versions.in_use("part") && versions.any_in_use());
            let used = versions.applied(&part);
            assert_eq!(
                names(&used),
                ["Raise", first, second, "Chamfer1", "Mirror1"]
            );
            assert_eq!(used["timeline"][1]["body"], "Body1");
            assert_eq!(
                used["timeline"][4]["features"],
                json!([first, second, "Chamfer1"])
            );
            assert_eq!(
                used["warnings"],
                json!([format!("Info: Block: Round1: SolidCraft refused it: no solid, so it's written as 2 steps: {first}, {second}")])
            );
        }
        assert_eq!(
            versions.next(&part, "part", Some("Round1_s1"), "no", "no"),
            Turn::Original
        );
        assert!(!versions.any_in_use());
        assert_eq!(versions.applied(&part), part);
        assert_eq!(
            versions.next(&part, "part", Some("Round1"), "no", "no"),
            Turn::Nothing
        );
    }

    #[test]
    fn a_way_that_gives_another_shape_goes_on_to_the_next_one() {
        let part = two_ways();
        let mut versions = Versions::default();
        let differs = "its steps give another shape: x";
        for (stopped, second) in [(Some("Round1"), "Round1_concave"), (None, "Round1_s1")] {
            assert_eq!(
                versions.next(&part, "part", stopped, "", differs),
                Turn::Version
            );
            assert_eq!(names(&versions.applied(&part))[1], second);
        }
    }

    #[test]
    fn only_a_chamfer_changes_its_way_for_another_shape_alone() {
        let part = two_ways();
        let mut versions = Versions::default();
        assert_eq!(
            versions.next(&part, "part", None, "", "its steps give another shape: x"),
            Turn::Version
        );
        let used = versions.applied(&part);
        assert_eq!(names(&used), ["Raise", "Round1", "Chamfer1", "Mirror1"]);
        assert!(used["timeline"][2].get("flat_corners").is_none());
        assert_eq!(
            used["warnings"],
            json!([
                "Info: Block: Chamfer1: its steps give another shape: x, so it's written in another way",
                "Chamfer1: a pointed corner"
            ])
        );
        assert_eq!(versions.next(&part, "part", None, "", "x"), Turn::Original);
    }

    #[test]
    fn a_refused_corner_cut_or_mirror_of_it_leaves_the_plain_chamfer() {
        let part = two_ways();
        let mut versions = Versions::default();
        let refused = Some("Chamfer1 (corners) (Block)");
        assert_eq!(
            versions.next(&part, "part", refused, "unknown command", "x"),
            Turn::Version
        );
        let used = versions.applied(&part);
        assert!(used["timeline"][2].get("flat_corners").is_none());

        // The mirror repeats the fillet first, so that one's ways are tried before the chamfer's.
        let mut part = two_ways();
        part["timeline"][3]["features"] = json!(["Chamfer1"]);
        let mut versions = Versions::default();
        assert_eq!(
            versions.next(&part, "part", Some("Mirror1"), "no", "x"),
            Turn::Version
        );
        let used = versions.applied(&part);
        assert!(used["timeline"][2].get("flat_corners").is_none());
        let note = used["warnings"][0].as_str().unwrap();
        assert!(note.contains("SolidCraft refused Mirror1: no"), "{note}");
    }

    #[test]
    fn a_failed_build_that_goes_on_still_names_its_step() {
        let part = two_ways();
        let said = |text: &str| {
            step_mentioned(
                &part["timeline"],
                &format!("solidcraft-cli eval failed: {text}"),
            )
            .map(str::to_string)
        };
        assert_eq!(
            said("feature Round1 (Block) failed").as_deref(),
            Some("Round1")
        );
        assert_eq!(said("feature Round12 failed"), None);
        assert_eq!(said("MyRound1 failed"), None);
        assert_eq!(step_mentioned(&part["timeline"], "Round1 differs"), None);
    }

    #[test]
    fn another_way_comes_before_a_version_that_loses_steps() {
        let mut part = part();
        part["timeline"][2]["other_ways"] =
            json!([{"steps": [row("fillet", "Round1_s1"), row("fillet", "Round1_s2")]}]);
        let mut versions = Versions::default();
        versions.next(&part, "part", Some("Round1"), "no", "no");
        assert_eq!(
            names(&versions.applied(&part)),
            [
                "Raise",
                "Offset1",
                "Round1_s1",
                "Round1_s2",
                "Offset2",
                "Round2"
            ]
        );
        // Another step is refused then, and the version behind it begins without the way.
        versions.next(&part, "part", Some("Offset1"), "no", "no");
        assert_eq!(
            names(&versions.applied(&part)),
            ["start", "Round2"],
            "the fillet was refused once, so the version without it comes first"
        );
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
