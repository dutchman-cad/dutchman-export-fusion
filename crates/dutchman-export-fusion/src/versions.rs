//! The other versions of a part, for a step that SolidCraft refuses.
//!
//! The exporter reads a part again from behind some of the steps that SolidCraft may refuse, and puts
//! what comes of it under `other`: the shape just after such a step is stored, and the steps after it
//! stay editable. When SolidCraft stops at a step of a part, or its steps give another shape, the
//! versions are tried one after another, the one with the most editable steps first. A version that
//! still has a step that SolidCraft refused is left out.
//!
//! Before that, a single step can have other ways to write it, under its row's `other_ways`: a fillet
//! as several steps, or a chamfer without the flat corners. They cost no other step, so they come
//! first. A way is only kept while the finished bodies match Fusion's, like a version.
//!
//! A fillet or chamfer picks an edge by the point in its middle. SolidCraft's body can have a corner
//! there, and SolidCraft then says that edges meet at the point. The row has another point of each edge
//! under `other_points`, and the edge that SolidCraft names is given by that one, once.
//!
//! SolidCraft can also have an edge in several pieces that is one edge in Fusion. The step then picks only
//! the middle piece, and SolidCraft says that the edge continues tangentially into one that isn't picked.
//! The step is written once more with its tangent chain, which has all the pieces.
//! A chamfer can also cut just the one piece without a word, and the part then has another shape. The
//! exporter marks a step with `whole_chains` when its edges go on smoothly only into each other, so that
//! it means the same with its tangent chain. All those steps are then written that way, once.

use crate::document_mut;
use serde_json::{json, Value};
use solidcraft_emit::{part_name, Emitted};
use std::cmp::Reverse;
use std::collections::{BTreeMap, BTreeSet};

/// The exporter writes this where the reason belongs, in the note about the step that a version
/// does without. addin/extract/versions.py has the same text.
const WITHOUT: &str = "this version of the part does without the step";

/// SolidCraft's words about a picked edge that goes on smoothly into an edge that isn't picked.
const GOES_ON: &str = " continues tangentially into the edge at ";

/// How many versions of a part are built at most. Each costs a build, or two.
const MOST: usize = 4;

/// SolidCraft's words about a point that doesn't pick one edge, before and after the number of edges.
const POINT_IS: &str = " is where ";
const EDGES_MEET: &str = " edges meet: give a point along one edge";

/// Rows that are no editable step.
const NO_STEP: [&str; 8] = [
    "base_step",
    "base_mesh",
    "base_wire",
    "empty_base",
    "unsupported",
    "sketch",
    "construction_plane",
    "fixed_change",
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
        && row["fixed"] != json!(true)
        && !row["kind"]
            .as_str()
            .is_some_and(|kind| NO_STEP.contains(&kind))
}

/// The versions of a part beside its own steps.
pub fn of(document: &Value) -> Vec<&Value> {
    let mut versions = match &document["other"] {
        Value::Array(versions) => versions.iter().collect(),
        Value::Null => Vec::new(),
        version => vec![version],
    };
    // Keep the indices of `other`: the add-in uses them when it reads a part again.
    versions.extend(crate::fixed::prepared(document));
    versions
}

/// Whether a part has a version, or a step that can be written in another way.
pub fn has_any(document: &Value) -> bool {
    let written_twice = |timeline: &Value| {
        rows(timeline).any(|row| {
            !ways_of(row).is_empty()
                || !list(row, "other_points").is_empty()
                || picks_edges_alone(row)
        })
    };
    !of(document).is_empty()
        || written_twice(&document["timeline"])
        || starts_from_a_shape(&document["timeline"])
}

/// Whether a timeline has a stored shape that can state a finer accuracy.
fn starts_from_a_shape(timeline: &Value) -> bool {
    rows(timeline).any(solidcraft_emit::can_be_finer)
}

/// Whether a row is a fillet or chamfer of just the edges that it picks, without their tangent chains.
fn picks_edges_alone(row: &Value) -> bool {
    match row["kind"].as_str() {
        // Without the field, a fillet takes its chains and a chamfer doesn't.
        Some("fillet") => row["tangent_chain"] == json!(false),
        Some("chamfer") => row["tangent_chain"] != json!(true),
        _ => false,
    }
}

/// The steps of a timeline that mean the same with their tangent chains, and are written without them.
fn whole_chains(timeline: &Value) -> Vec<String> {
    rows(timeline)
        .filter(|row| row["whole_chains"] == json!(true) && picks_edges_alone(row))
        .filter_map(|row| row["name"].as_str().map(str::to_string))
        .collect()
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

/// An edge of a step that is given by another point now.
#[derive(Clone)]
struct Moved {
    step: String,
    from: Value,
    to: Value,
    /// What SolidCraft said about the point before it.
    why: String,
}

fn step_named<'a>(timeline: &'a Value, name: &str) -> Option<&'a Value> {
    rows(timeline).find(|row| row["name"].as_str() == Some(name) && is_step(row))
}

/// The numbers in a text, each with how far the exact one can be from it.
fn numbers(text: &str) -> Vec<(f64, f64)> {
    text.split(|c: char| !(c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '+')))
        .filter_map(|word| {
            let word = word.trim_end_matches("mm").trim_end_matches('.');
            let number: f64 = word
                .parse()
                .ok()
                .filter(|number: &f64| number.is_finite())?;
            let places = word.split_once('.').map_or(0, |(_, rest)| rest.len());
            let last_place = 0.1_f64.powi(places.clamp(1, 9) as i32);
            Some((number, last_place / 2.0 + 1e-6))
        })
        .collect()
}

/// The numbers that SolidCraft names in front of its words that edges meet at a point.
fn where_edges_meet(problem: &str) -> Option<Vec<(f64, f64)>> {
    let before = &problem[..problem.find(EDGES_MEET)?];
    let before = &before[..before.rfind(POINT_IS)?];
    Some(numbers(before.rsplit('\n').next().unwrap_or("")))
}

/// Whether three of the numbers in a row are the point.
fn is_at(point: &Value, said: &[(f64, f64)]) -> bool {
    let point: Vec<f64> = point
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_f64)
        .collect();
    point.len() == 3
        && said.windows(3).any(|three| {
            three
                .iter()
                .zip(&point)
                .all(|((number, off), exact)| (number - exact).abs() <= *off)
        })
}

/// Put the point `to` where a row, or one of its other ways, has `from`.
fn move_point(value: &mut Value, from: &Value, to: &Value) {
    if value == from {
        *value = to.clone();
        return;
    }
    match value {
        Value::Array(values) => {
            for value in values {
                move_point(value, from, to);
            }
        }
        Value::Object(fields) => {
            for (_, value) in fields
                .iter_mut()
                .filter(|(name, _)| *name != "other_points")
            {
                move_point(value, from, to);
            }
        }
        _ => {}
    }
}

/// The step that the row called `name` belongs to: its own, or the one that it's a way to write.
fn own_step(timeline: &Value, used: &[Way], name: &str) -> String {
    used.iter()
        .find(|way| {
            steps_of(timeline, way)
                .iter()
                .any(|step| step["name"].as_str() == Some(name))
        })
        .map_or(name, |way| way.step.as_str())
        .to_string()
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
        // A way can bring its own sketch, which belongs to no body and is never repeated.
        for step in steps.iter_mut().filter(|step| is_step(step)) {
            // The export may have named the body only after it wrote the ways.
            if let Some(body) = found[at].get("body") {
                step["body"] = body.clone();
            }
        }
        let names: Vec<Value> = steps
            .iter()
            .filter(|step| is_step(step))
            .map(|step| step["name"].clone())
            .collect();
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
#[derive(Clone)]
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

/// A build that went wrong at a part, for the add-in: it can ask Fusion for the part without the step.
#[derive(Clone, PartialEq)]
pub struct Report {
    /// Which version of the part was built, or its own steps.
    version: Option<usize>,
    /// The id and the name of the row that SolidCraft stopped at, when it is known.
    step: Option<(Value, String)>,
    /// SolidCraft's own words for that step, or a full reason without one.
    why: String,
}

impl Report {
    fn to_json(&self) -> Value {
        let mut said = json!({"why": self.why});
        if let Some(version) = self.version {
            said["version"] = json!(version);
        }
        if let Some((id, name)) = &self.step {
            said["step"] = id.clone();
            said["name"] = json!(name);
        }
        said
    }
}

/// Whether `version` still has a step that SolidCraft refused.
fn has_refused(version: &Value, failures: &[Failure]) -> bool {
    rows(&version["timeline"])
        .filter_map(|row| row["name"].as_str())
        .any(|name| {
            failures
                .iter()
                .any(|failure| failure.step.as_deref() == Some(name))
        })
}

/// What is left to try for a part.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Turn {
    /// The same steps, with another point for the edge that SolidCraft couldn't tell from the first, or
    /// with the tangent chain of an edge that SolidCraft has in several pieces.
    Point,
    /// Another version is in use now.
    Version,
    /// No version worked, and the part has its own steps again.
    Original,
    /// The part has no version to try, and nothing changed.
    Nothing,
}

/// Which version of each part is in use, by document key.
#[derive(Clone, Default)]
pub struct Versions {
    probe_only: bool,
    try_records: BTreeMap<String, Vec<Value>>,
    active_tries: BTreeMap<String, Vec<usize>>,
    using: BTreeMap<String, usize>,
    tried: BTreeMap<String, BTreeSet<usize>>,
    failures: BTreeMap<String, Vec<Failure>>,
    /// The steps written in another way, in the order they were changed. They belong to the timeline
    /// in use: another version begins without them.
    ways: BTreeMap<String, Vec<Way>>,
    /// How many ways of a step were tried, by document key, version, and step.
    ways_tried: BTreeMap<(String, Option<usize>, String), usize>,
    /// The edges given by another point, by document key. They count in every version that has the step.
    points: BTreeMap<String, Vec<Moved>>,
    /// The document key, step, and point of each edge that was given another one, even if it's taken back.
    points_tried: BTreeSet<(String, String, String)>,
    /// The fillets and chamfers written with their tangent chains, and why, by document key.
    chains: BTreeMap<String, Vec<(String, String)>>,
    /// The document key and step of each of those, even if it's taken back.
    chains_tried: BTreeSet<(String, String)>,
    /// Why the steps that mean the same with their tangent chains are written with them, by document key.
    all_chains: BTreeMap<String, String>,
    /// The document key and version of each of those, even if it's taken back.
    all_chains_tried: BTreeSet<(String, Option<usize>)>,
    /// The step that SolidCraft refused, and why, in each part whose stored shapes state a finer
    /// accuracy since, by document key.
    finer: BTreeMap<String, (String, String)>,
    /// The document keys of those, even if it's taken back.
    finer_tried: BTreeSet<String>,
    /// What SolidCraft refused in each part, by document key, in the order it was found.
    reports: BTreeMap<String, Vec<Report>>,
    fixed_failures: BTreeMap<String, String>,
}

/// The steps of the part `document` as its version `at` has them, or its own.
fn timeline_of(document: &Value, at: Option<usize>) -> &Value {
    at.and_then(|at| of(document).get(at).copied())
        .map_or(&document["timeline"], |version| &version["timeline"])
}

impl Versions {
    /// A prepared fixed version can improve an otherwise successful stored reading. Start with
    /// the most editable candidate, including `other`, when fixed offers such an improvement.
    /// All choices still have to pass the ordinary finished-body comparison.
    pub fn prefer_fixed(&mut self, model: &Value, forced: &BTreeMap<String, String>) {
        for (key, document) in solidcraft_emit::parts(model) {
            if forced.contains_key(key)
                || self.tried.contains_key(key)
                || !crate::fixed::ready(document)
            {
                continue;
            }
            let count = |timeline: &Value| rows(timeline).filter(|row| is_step(row)).count();
            let most = crate::fixed::prepared(document)
                .iter()
                .map(|version| count(&version["timeline"]))
                .max();
            if most <= Some(count(&document["timeline"])) {
                continue;
            }
            let choices = of(document);
            let Some((at, version)) = choices
                .iter()
                .enumerate()
                .min_by_key(|(_, version)| Reverse(count(&version["timeline"])))
            else {
                continue;
            };
            self.using.insert(key.to_string(), at);
            self.tried.entry(key.to_string()).or_default().insert(at);
            let tried = if version["prepared"] == true {
                "fixed changes"
            } else {
                "read from behind this step"
            };
            self.begin_try(document, key, "Step", tried, list(version, "try_ids"));
        }
    }

    pub fn import_tries(&mut self, model: &Value) {
        for (key, part) in solidcraft_emit::parts(model) {
            self.try_records
                .insert(key.to_string(), crate::try_log::records(part));
        }
    }
    /// Command-position probes do not build or judge a reading.
    pub fn probe() -> Self {
        Self {
            probe_only: true,
            ..Self::default()
        }
    }

    pub fn mute_probe(&mut self) {
        self.probe_only = true;
    }

    pub fn carry_tries(&mut self, mut previous: Self, why: &str) {
        let keys: Vec<String> = previous.active_tries.keys().cloned().collect();
        for key in keys {
            previous.end_tries(&key, "not reached", why);
        }
        self.try_records.extend(previous.try_records);
    }

    /// Whether a part has other steps than its own: a version, or a step written in another way. Another
    /// point for an edge leaves the step what it is.
    pub fn in_use(&self, key: &str) -> bool {
        self.using.contains_key(key) || self.ways.contains_key(key)
    }

    pub fn any_in_use(&self) -> bool {
        !self.using.is_empty()
            || !self.ways.is_empty()
            || !self.points.is_empty()
            || !self.chains.is_empty()
            || !self.all_chains.is_empty()
            || !self.finer.is_empty()
    }

    /// Take over what `other` found out about parts that nothing is known of here.
    pub fn add(&mut self, other: Versions) {
        self.try_records.extend(other.try_records);
        self.active_tries.extend(other.active_tries);
        self.using.extend(other.using);
        self.tried.extend(other.tried);
        self.failures.extend(other.failures);
        self.ways.extend(other.ways);
        self.ways_tried.extend(other.ways_tried);
        self.points.extend(other.points);
        self.points_tried.extend(other.points_tried);
        self.chains.extend(other.chains);
        self.chains_tried.extend(other.chains_tried);
        self.all_chains.extend(other.all_chains);
        self.all_chains_tried.extend(other.all_chains_tried);
        self.finer.extend(other.finer);
        self.finer_tried.extend(other.finer_tried);
        self.reports.extend(other.reports);
        self.fixed_failures.extend(other.fixed_failures);
    }

    /// Change the words about every failure.
    pub fn reword(&mut self, change: impl Fn(&str) -> String) {
        for record in self.try_records.values_mut().flatten() {
            if let Some(reason) = record["reason"].as_str() {
                record["reason"] = json!(change(reason));
            }
        }
        let failures = self.failures.values_mut().flatten();
        let ways = self.ways.values_mut().flatten();
        let points = self.points.values_mut().flatten();
        let chains = self.chains.values_mut().flatten();
        let reports = self.reports.values_mut().flatten();
        for why in failures
            .map(|failure| &mut failure.why)
            .chain(ways.map(|way| &mut way.why))
            .chain(points.map(|point| &mut point.why))
            .chain(chains.map(|(_, why)| why))
            .chain(self.all_chains.values_mut())
            .chain(self.finer.values_mut().map(|(_, why)| why))
            .chain(reports.map(|report| &mut report.why))
            .chain(self.fixed_failures.values_mut())
        {
            *why = change(why);
        }
    }

    /// Take back every step that is written in another way, and every other point. Gives the keys of
    /// their parts.
    pub fn drop_ways(&mut self) -> BTreeSet<String> {
        let keys: Vec<String> = self
            .ways
            .keys()
            .chain(self.points.keys())
            .chain(self.chains.keys())
            .chain(self.all_chains.keys())
            .chain(self.finer.keys())
            .cloned()
            .collect();
        for key in keys {
            self.end_tries(
                &key,
                "not reached",
                "no SolidCraft comparison confirmed this reading",
            );
        }
        let points = std::mem::take(&mut self.points).into_keys();
        let chains = std::mem::take(&mut self.chains).into_keys();
        let all_chains = std::mem::take(&mut self.all_chains).into_keys();
        let finer = std::mem::take(&mut self.finer).into_keys();
        std::mem::take(&mut self.ways)
            .into_keys()
            .chain(points)
            .chain(chains)
            .chain(all_chains)
            .chain(finer)
            .collect()
    }

    /// Give the edge that SolidCraft couldn't tell by its point another one, when its words name the
    /// point and the step has another for it. Gives whether it did. Each point is replaced once.
    fn next_point(&mut self, document: &Value, key: &str, failure: &Failure) -> bool {
        let (Some(step), Some(said)) = (&failure.step, where_edges_meet(&failure.why)) else {
            return false;
        };
        let timeline = timeline_of(document, self.using.get(key).copied());
        let used = self.ways.get(key).map_or(&[][..], Vec::as_slice);
        let step = own_step(timeline, used, step);
        let fitting: Vec<&Value> = step_named(timeline, &step)
            .map_or(&[][..], |row| list(row, "other_points"))
            .iter()
            .filter(|other| is_at(&other["point"], &said))
            .collect();
        // Which of several edges it is can't be told.
        let [other] = fitting.as_slice() else {
            return false;
        };
        let (from, to) = (other["point"].clone(), other["instead"].clone());
        if !self
            .points_tried
            .insert((key.to_string(), step.clone(), from.to_string()))
        {
            return false;
        }
        self.points.entry(key.to_string()).or_default().push(Moved {
            why: failure.said(Some(&step)),
            step: step.clone(),
            from,
            to,
        });
        self.begin_try(document, key, &step, "another edge point", &[]);
        true
    }

    /// Write the refused fillet or chamfer with its tangent chain, when SolidCraft says that a picked edge
    /// goes on smoothly into one that isn't picked. Gives whether it did, which is once for each step.
    fn next_chain(&mut self, document: &Value, key: &str, failure: &Failure) -> bool {
        let Some(step) = failure.step.as_deref() else {
            return false;
        };
        if !failure.why.contains(GOES_ON) {
            return false;
        }
        let timeline = timeline_of(document, self.using.get(key).copied());
        let used = self.ways.get(key).map_or(&[][..], Vec::as_slice);
        let written = rewritten(timeline, used);
        if !step_named(&written, step).is_some_and(picks_edges_alone)
            || !self
                .chains_tried
                .insert((key.to_string(), step.to_string()))
        {
            return false;
        }
        self.chains
            .entry(key.to_string())
            .or_default()
            .push((step.to_string(), failure.said(Some(step))));
        self.begin_try(document, key, step, "the whole tangent chain", &[]);
        true
    }

    /// Write every step that means the same with its tangent chain with it, when the steps give another
    /// shape. Gives whether there was one, which is once for each version of the part.
    fn next_all_chains(&mut self, document: &Value, key: &str, failure: &Failure) -> bool {
        let at = self.using.get(key).copied();
        let used = self.ways.get(key).map_or(&[][..], Vec::as_slice);
        let steps = whole_chains(&rewritten(timeline_of(document, at), used));
        let Some(first) = steps.first() else {
            return false;
        };
        if !self.all_chains_tried.insert((key.to_string(), at)) {
            return false;
        }
        self.all_chains.insert(key.to_string(), failure.said(None));
        self.begin_try(document, key, first, "the whole tangent chain", &[]);
        true
    }

    /// State a finer accuracy for the stored shapes that a part starts from, when SolidCraft refused a
    /// step. Gives whether the part has to be built again, which is twice at most: it's taken back when
    /// SolidCraft doesn't get past that step with it, or builds another shape.
    fn next_finer(&mut self, document: &Value, key: &str, failure: &Failure) -> bool {
        let timeline = timeline_of(document, self.using.get(key).copied());
        let used = self.ways.get(key).map_or(&[][..], Vec::as_slice);
        let place = |step: &str| {
            let step = own_step(timeline, used, step);
            rows(timeline).position(|row| row["name"].as_str() == Some(step.as_str()))
        };
        if let Some((known, _)) = self.finer.get(key).cloned() {
            let further = match (&failure.step, place(&known)) {
                (Some(step), Some(known)) => place(step).is_some_and(|at| at > known),
                _ => false,
            };
            if further {
                return false;
            }
            self.finer.remove(key);
            // What was refused with it is no word about the part without it.
            return failure.step.as_deref() != Some(known.as_str());
        }
        let Some(step) = failure.step.as_deref() else {
            return false;
        };
        if !starts_from_a_shape(timeline) || !self.finer_tried.insert(key.to_string()) {
            return false;
        }
        self.finer.insert(
            key.to_string(),
            (step.to_string(), failure.said(Some(step))),
        );
        self.begin_try(document, key, step, "a finer accuracy of the shape", &[]);
        true
    }

    /// Write one step of a part in the next way it has. When SolidCraft refused a step, it's that one,
    /// or one that it repeats. Else it's a step that is written in another way already, the last one
    /// first, or one whose way is meant for another shape too. Gives whether there was such a step.
    /// Each way is used once, so this ends.
    fn next_way(&mut self, document: &Value, key: &str, failure: &Failure) -> bool {
        let at = self.using.get(key).copied();
        let timeline = timeline_of(document, at);
        let used = self.ways.get(key).cloned().unwrap_or_default();
        let mut wanted: Vec<String> = Vec::new();
        if let Some(step) = failure.step.as_deref() {
            wanted.push(own_step(timeline, &used, step));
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
            let tried_step = way.step.clone();
            let used = self.ways.entry(key.to_string()).or_default();
            match used.iter_mut().find(|known| known.step == way.step) {
                // The reason stays the one why the step itself wasn't kept.
                Some(known) => known.at = way.at,
                None => used.push(way),
            }
            self.begin_try(
                document,
                key,
                &tried_step,
                "another way to write the step",
                &[],
            );
            return true;
        }
        false
    }

    /// The name of the row, as it is written now, that a build of the part stopped at.
    fn step_at(
        &self,
        document: &Value,
        key: &str,
        stopped_at: Option<&str>,
        problem: &str,
    ) -> Option<String> {
        let timeline = rewritten(
            timeline_of(document, self.using.get(key).copied()),
            self.ways.get(key).map_or(&[][..], Vec::as_slice),
        );
        let step = match stopped_at {
            Some(command) => row_named(&timeline, command),
            None => step_mentioned(&timeline, problem),
        };
        step.map(str::to_string)
    }

    /// What the add-in is told about a build that went wrong at the part, in the words that `next` takes.
    /// Ask before `next`, which changes the steps in use.
    pub fn report_of(
        &self,
        document: &Value,
        key: &str,
        stopped_at: Option<&str>,
        problem: &str,
        why: &str,
    ) -> Report {
        let version = self.using.get(key).copied();
        let timeline = timeline_of(document, version);
        let used = self.ways.get(key).map_or(&[][..], Vec::as_slice);
        let step = self
            .step_at(document, key, stopped_at, problem)
            .map(|name| own_step(timeline, used, &name))
            .and_then(|name| {
                let row = rows(timeline).find(|row| row["name"].as_str() == Some(name.as_str()))?;
                Some((row["id"].clone(), name))
            });
        let why = if step.is_some() { problem } else { why }.to_string();
        Report { version, step, why }
    }

    /// Keep a report for `fell_back`, once.
    pub fn keep_report(&mut self, key: &str, report: Report) {
        let reports = self.reports.entry(key.to_string()).or_default();
        if !reports.contains(&report) {
            reports.push(report);
        }
    }

    /// What SolidCraft refused in the part, with the version that is used in the end. None when no build
    /// went wrong at it.
    pub fn fell_back(&self, key: &str) -> Option<Value> {
        let refused: Vec<Value> = self.reports.get(key)?.iter().map(Report::to_json).collect();
        let mut said = json!({"part": key, "refused": refused});
        if let Some(version) = self.using.get(key) {
            said["version"] = json!(version);
        }
        Some(said)
    }

    /// The steps of a part didn't work: give an edge by another point, write a step in another way, or
    /// go on to the part's next version. `stopped_at` is the name of the command that SolidCraft
    /// refused, if it is known, and `problem` its words about it. `why` is the full reason, for a
    /// failure that no step can be named for. A version is tried once, the one with the most editable
    /// steps first, and one that still has a refused step is not tried. After MOST versions the part
    /// has its own steps again.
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
        let step = self.step_at(document, key, stopped_at, problem);
        let why = if step.is_some() { problem } else { why }.to_string();
        let mut failure = Failure { step, why };
        let was_fixed = self
            .using
            .get(key)
            .and_then(|at| versions.get(*at))
            .is_some_and(|version| version["prepared"] == true);
        if was_fixed {
            self.fixed_failures
                .insert(key.to_string(), failure.said(None));
        }
        self.end_tries(key, "refused", &failure.said(None));
        // A command that no row is known for says nothing about the shape.
        let mut about_shape = failure.step.is_none() && stopped_at.is_none();
        // The chains didn't help, so what went wrong without them counts.
        if let Some(why) = self.all_chains.remove(key) {
            failure = Failure { step: None, why };
            about_shape = true;
        }
        // The step itself isn't refused yet, so nothing is noted against it.
        if !was_fixed
            && (self.next_point(document, key, &failure)
                || self.next_chain(document, key, &failure)
                || (about_shape && self.next_all_chains(document, key, &failure))
                || self.next_finer(document, key, &failure))
        {
            return Turn::Point;
        }
        // No way fits a command that says nothing about the shape.
        let moved = !was_fixed
            && (failure.step.is_some() || about_shape)
            && self.next_way(document, key, &failure);
        let failures = self.failures.entry(key.to_string()).or_default();
        failures.push(failure);
        if moved {
            return Turn::Version;
        }
        let tried = self.tried.entry(key.to_string()).or_default();
        let next = versions
            .iter()
            .enumerate()
            .filter(|(at, version)| {
                tried.len() < MOST && !tried.contains(at) && !has_refused(version, failures)
            })
            .min_by_key(|(_, version)| {
                let steps = rows(&version["timeline"]).filter(|row| is_step(row));
                Reverse(steps.count())
            })
            .map(|(at, _)| at);
        if let Some(at) = next {
            tried.insert(at);
            let version = versions[at];
            let step = list(version, "without")
                .last()
                .and_then(Value::as_str)
                .unwrap_or("Step");
            self.begin_try(
                document,
                key,
                step,
                "read from behind this step",
                list(version, "try_ids"),
            );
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
                fields.remove("fixed");
            }
        }
        // Before the other ways: each of them has the same points.
        for (key, points) in &self.points {
            let Some(document) = document_mut(&mut model, key) else {
                continue;
            };
            let part = part_name(document).to_string();
            let mut warnings = list(document, "warnings").to_vec();
            for point in points {
                let row = document
                    .get_mut("timeline")
                    .and_then(Value::as_array_mut)
                    .into_iter()
                    .flatten()
                    .find(|row| is_step(row) && row["name"].as_str() == Some(point.step.as_str()));
                // The version in use can do without the step.
                let Some(row) = row else {
                    continue;
                };
                move_point(row, &point.from, &point.to);
                warnings.push(json!(format!(
                    "Info: {part}: {}: {}, so the edge is given by another point on it",
                    point.step, point.why
                )));
            }
            if let Some(fields) = document.as_object_mut() {
                fields.insert("warnings".into(), Value::Array(warnings));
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
        // Last, because a step that was written in another way can be one of them.
        for (key, chains) in &self.chains {
            let Some(document) = document_mut(&mut model, key) else {
                continue;
            };
            let part = part_name(document).to_string();
            let mut warnings = list(document, "warnings").to_vec();
            for (step, why) in chains {
                let row = document
                    .get_mut("timeline")
                    .and_then(Value::as_array_mut)
                    .into_iter()
                    .flatten()
                    .find(|row| is_step(row) && row["name"].as_str() == Some(step.as_str()));
                // The version in use can do without the step.
                let Some(row) = row else {
                    continue;
                };
                row["tangent_chain"] = json!(true);
                warnings.push(json!(format!(
                    "Info: {part}: {step}: {why}, so the step takes the whole tangent chain of its edges"
                )));
            }
            if let Some(fields) = document.as_object_mut() {
                fields.insert("warnings".into(), Value::Array(warnings));
            }
        }
        for (key, why) in &self.all_chains {
            let Some(document) = document_mut(&mut model, key) else {
                continue;
            };
            let steps = whole_chains(&document["timeline"]);
            let note = format!(
                "Info: {}: {why}, so these steps take the whole tangent chains of their edges: {}",
                part_name(document),
                steps.join(", ")
            );
            let timeline = document.get_mut("timeline").and_then(Value::as_array_mut);
            for row in timeline.into_iter().flatten() {
                if row["name"]
                    .as_str()
                    .is_some_and(|name| steps.iter().any(|step| step == name))
                {
                    row["tangent_chain"] = json!(true);
                }
            }
            let mut warnings = list(document, "warnings").to_vec();
            warnings.push(json!(note));
            if let Some(fields) = document.as_object_mut() {
                fields.insert("warnings".into(), Value::Array(warnings));
            }
        }
        for (key, (step, why)) in &self.finer {
            let Some(document) = document_mut(&mut model, key) else {
                continue;
            };
            let part = part_name(document).to_string();
            let mut warnings = list(document, "warnings").to_vec();
            let rows = document.get_mut("timeline").and_then(Value::as_array_mut);
            for row in rows.into_iter().flatten() {
                if solidcraft_emit::can_be_finer(row) {
                    row[solidcraft_emit::FINER] = json!(true);
                }
            }
            warnings.push(json!(format!(
                "Info: {part}: {step}: {why}, so the shape that the part starts from is given with a finer accuracy"
            )));
            if let Some(fields) = document.as_object_mut() {
                fields.insert("warnings".into(), Value::Array(warnings));
            }
        }
        for (key, why) in &self.fixed_failures {
            if let Some(document) = document_mut(&mut model, key) {
                let mut warnings = list(document, "warnings").to_vec();
                warnings.push(json!(crate::fixed::dropped(part_name(document), why)));
                document["warnings"] = json!(warnings);
            }
        }
        model
    }

    fn begin_try(&mut self, document: &Value, key: &str, step: &str, tried: &str, ids: &[Value]) {
        if self.probe_only {
            return;
        }
        let all = self.try_records.entry(key.to_string()).or_default();
        let existing = crate::try_log::records(document);
        let mut records: Vec<Value> = existing
            .iter()
            .filter(|record| {
                ids.contains(&record["id"])
                    && record["pending"] == json!(true)
                    && !all.iter().any(|known| known["id"] == record["id"])
            })
            .cloned()
            .collect();
        if records.is_empty() {
            let mut number = all.len() + 1;
            while existing
                .iter()
                .chain(all.iter())
                .any(|record| record["id"] == format!("build{number}"))
            {
                number += 1;
            }
            records.push(json!({"id": format!("build{number}"), "part": key, "step": step, "tried": tried,
                "outcome": "not reached", "reason": "no SolidCraft to check with", "pending": true}));
        }
        for record in records {
            self.active_tries
                .entry(key.to_string())
                .or_default()
                .push(all.len());
            all.push(record);
        }
    }

    fn end_tries(&mut self, key: &str, outcome: &str, why: &str) {
        for at in self.active_tries.remove(key).unwrap_or_default() {
            if let Some(record) = self
                .try_records
                .get_mut(key)
                .and_then(|all| all.get_mut(at))
            {
                crate::try_log::finish(record, outcome, why);
            }
        }
    }

    pub fn not_reached(&mut self, key: &str, why: &str) {
        self.end_tries(key, "not reached", why);
    }

    pub fn abort_tries(&self, model: &mut Value, why: &str) {
        let mut failed = self.clone();
        let keys: Vec<String> = failed.active_tries.keys().cloned().collect();
        for key in keys {
            failed.end_tries(&key, "refused", why);
        }
        for (key, records) in failed.try_records {
            if let Some(part) = document_mut(model, &key) {
                crate::try_log::merge(part, records);
            }
        }
    }

    pub fn finish_tries(
        &self,
        model: &mut Value,
        emitted: &Emitted,
        report: &Value,
        forced: &BTreeMap<String, String>,
    ) {
        let mut settled = self.clone();
        let keys: Vec<String> = settled.active_tries.keys().cloned().collect();
        for key in keys {
            let stored = emitted.stored.iter().find(|part| part.key == key);
            let wrong = crate::is_wrong(&key, emitted, forced, report);
            let reason = forced
                .get(&key)
                .map(String::as_str)
                .or_else(|| stored.map(|part| part.reason.as_str()))
                .unwrap_or_else(|| crate::last_problem(report));
            let (outcome, reason) =
                if report["compared"] != json!(true) && report.get("failed_step").is_none() {
                    ("not reached", reason)
                } else if stored.is_some() || wrong || forced.contains_key(&key) {
                    ("refused", reason)
                } else {
                    ("kept", "")
                };
            settled.end_tries(
                &key,
                outcome,
                if outcome != "kept" && reason.is_empty() {
                    "the rebuilt part could not be confirmed"
                } else {
                    reason
                },
            );
        }
        for (key, records) in settled.try_records {
            if let Some(part) = document_mut(model, &key) {
                crate::try_log::merge(part, records);
            }
        }
        let snapshot = model.clone();
        for (key, document) in solidcraft_emit::parts(&snapshot) {
            let failures = self.failures.get(key).map_or(&[][..], Vec::as_slice);
            for version in of(document) {
                let reason = failures
                    .iter()
                    .find(|failure| has_refused(version, std::slice::from_ref(failure)))
                    .map_or_else(
                        || {
                            "a newer reading took its place or the version limit was reached"
                                .to_string()
                        },
                        |failure| failure.said(None),
                    );
                if let Some(part) = document_mut(model, key) {
                    let mut records = crate::try_log::records(part);
                    for record in &mut records {
                        if list(version, "try_ids").contains(&record["id"])
                            && record["pending"] == json!(true)
                        {
                            crate::try_log::finish(record, "not reached", &reason);
                        }
                    }
                    crate::try_log::merge(part, records);
                }
            }
        }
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
    // A version with fixed changes comes first without anything that SolidCraft refused.
    if !told && !failures.is_empty() {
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
fn shared_text<'a>(body: &'a Value, document: &'a Value) -> Option<&'a str> {
    let all: Vec<&Value> = list(document, "timeline")
        .iter()
        .chain(document.get("stored"))
        .chain(crate::fixed::all(document).into_iter().flat_map(|version| {
            list(version, "timeline")
                .iter()
                .chain(list(version, "step_shapes"))
        }))
        .chain(
            of(document)
                .into_iter()
                .flat_map(|version| list(version, "timeline")),
        )
        .collect();
    let mut current = body;
    // Shared snapshots may refer to an earlier snapshot. Bound the walk also for malformed cycles.
    for _ in 0..=all.len() {
        if let Some(text) = current["step_text"].as_str() {
            return Some(text);
        }
        let same = current.get("same_as")?;
        current = all
            .iter()
            .filter(|row| {
                matches!(row["kind"].as_str(), Some("base_step" | "fixed_change"))
                    && row["id"] == same["row"]
            })
            .flat_map(|row| list(row, "step_bodies"))
            .find(|other| other["name"] == same["body"])?;
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_fixed_version_is_preferred_by_editable_count_and_dropped_after_a_refusal() {
        let mut document = part();
        let original = document["timeline"].clone();
        document["timeline"] = json!([row("base_step", "Start")]);
        document["fixed"] = json!({"prepared": true, "warnings": [], "timeline": [
            row("extrude", "Raise"), {"kind": "combine", "name": "Offset1 (fixed, cut)", "fixed": true},
            row("fillet", "Round1"), row("fillet", "Round2"), row("extrude", "Finish")]});
        let mut versions = Versions::default();
        versions.prefer_fixed(&document, &BTreeMap::new());
        assert_eq!(
            names(&versions.applied(&document)),
            [
                "Raise",
                "Offset1 (fixed, cut)",
                "Round1",
                "Round2",
                "Finish"
            ]
        );
        // Existing `other` indices are unchanged; fixed is last, although it was tried first.
        assert_eq!(versions.using["part"], 2);
        assert_eq!(
            versions.next(&document, "part", Some("Round1"), "no edge", "no edge"),
            Turn::Version
        );
        let used = versions.applied(&document);
        assert_eq!(names(&used), ["start", "Round2"]);
        assert!(used["warnings"]
            .as_array()
            .unwrap()
            .iter()
            .any(|warning| warning
                .as_str()
                .unwrap()
                .contains("SolidCraft refused Round1: no edge")));
        // It is also dropped when the finished bodies differ, without a failed command.
        let mut versions = Versions::default();
        versions.prefer_fixed(&document, &BTreeMap::new());
        assert_eq!(
            versions.next(&document, "part", None, "wrong body", "wrong body"),
            Turn::Version
        );
        assert!(versions.applied(&document)["warnings"]
            .as_array()
            .unwrap()
            .iter()
            .any(|warning| warning
                .as_str()
                .unwrap()
                .contains("the version with fixed changes was dropped: wrong body")));
        let mut ranked = document.clone();
        ranked["fixed"]["timeline"] = json!([row("extrude", "Raise")]);
        let mut versions = Versions::default();
        versions.prefer_fixed(&ranked, &BTreeMap::new());
        assert_eq!(versions.using["part"], 0);
        // It is not preferred over a reading that keeps more editable steps.
        document["timeline"] = original;
        let mut versions = Versions::default();
        versions.prefer_fixed(&document, &BTreeMap::new());
        assert!(!versions.any_in_use());
    }

    #[test]
    fn shared_texts_can_follow_fixed_snapshots_and_cycles_are_refused() {
        let reference =
            |row: &str| json!({"name": "Body1", "same_as": {"row": row, "body": "Body1"}});
        let mut document = json!({"timeline": [], "fixed": {"timeline": [
            {"kind": "fixed_change", "id": "f1", "step_bodies": [{"name": "Body1", "step_text": "shape"}]},
            {"kind": "fixed_change", "id": "f2", "step_bodies": [reference("f1")]},
            {"kind": "fixed_change", "id": "f3", "step_bodies": [reference("f2")]}]}});
        let mut timeline = document["fixed"]["timeline"].clone();
        fill_texts(&mut timeline, &document, |_| true);
        assert_eq!(timeline[2]["step_bodies"][0]["step_text"], "shape");
        document["fixed"]["timeline"][0]["step_bodies"] = json!([reference("f3")]);
        let mut cycle = document["fixed"]["timeline"].clone();
        fill_texts(&mut cycle, &document, |_| true);
        assert!(cycle[2]["step_bodies"][0].get("step_text").is_none());
    }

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
    fn the_report_names_the_refused_row_and_the_version_it_was_in() {
        let (part, mut versions) = (part(), Versions::default());
        assert_eq!(versions.fell_back("part"), None);
        for (step, problem) in [("Offset1 (Block)", "no solid"), ("Offset2", "a gap")] {
            let report = versions.report_of(&part, "part", Some(step), problem, "x");
            versions.keep_report("part", report.clone());
            versions.keep_report("part", report);
            versions.next(&part, "part", Some(step), problem, "x");
        }
        assert_eq!(
            versions.fell_back("part").unwrap(),
            json!({"part": "part", "version": 1, "refused": [
                {"step": "Offset1", "name": "Offset1", "why": "no solid"},
                {"step": "Offset2", "name": "Offset2", "why": "a gap", "version": 0}]})
        );
    }

    #[test]
    fn a_report_of_another_shape_names_no_step() {
        let differs = "its steps give another shape: x";
        let mut versions = Versions::default();
        let report = versions.report_of(&part(), "part", None, "body Body1: volume", differs);
        versions.keep_report("part", report);
        assert_eq!(
            versions.fell_back("part").unwrap(),
            json!({"part": "part", "refused": [{"why": differs}]})
        );
    }

    #[test]
    fn a_version_that_still_has_the_refused_step_is_left_out() {
        let part = part();
        let mut versions = Versions::default();
        assert_eq!(
            versions.next(&part, "part", Some("Offset2"), "no", "no"),
            Turn::Version
        );
        assert_eq!(names(&versions.applied(&part)), ["start", "Round2"]);

        // Both versions have the last fillet.
        let mut versions = Versions::default();
        assert_eq!(
            versions.next(&part, "part", Some("Round2"), "no", "no"),
            Turn::Nothing
        );
        // The fillet is refused behind the first offset only then, and the second version has it too.
        let mut versions = Versions::default();
        for (step, turn) in [("Offset1", Turn::Version), ("Round2", Turn::Original)] {
            assert_eq!(versions.next(&part, "part", Some(step), "no", "no"), turn);
        }
    }

    /// A part of six fillets with a version behind each of the first five.
    fn six_rounds() -> Value {
        let round = |number: usize| row("fillet", &format!("Round{number}"));
        let version = |cut: usize| {
            let mut timeline = vec![json!({"id": "start", "kind": "base_step", "name": "start"})];
            timeline.extend((cut + 1..=6).map(round));
            json!({"without": [format!("Round{cut}")], "warnings": [], "timeline": timeline})
        };
        let mut timeline = vec![row("extrude", "Raise")];
        timeline.extend((1..=6).map(round));
        json!({"source": {"document": "Block"}, "warnings": [], "timeline": timeline,
            "other": (1..=5).map(version).collect::<Vec<Value>>()})
    }

    #[test]
    fn the_version_with_the_most_steps_behind_the_refused_one_comes_first() {
        let part = six_rounds();
        for (refused, first) in [("Round1", 5), ("Round3", 3), ("Round5", 1)] {
            let mut versions = Versions::default();
            assert_eq!(
                versions.next(&part, "part", Some(refused), "no", "no"),
                Turn::Version
            );
            let used = versions.applied(&part);
            assert_eq!(names(&used).len(), first + 1, "{refused}");
            assert!(!names(&used).contains(&refused));
        }
    }

    #[test]
    fn a_part_tries_four_versions_at_most() {
        let part = six_rounds();
        let mut versions = Versions::default();
        for turn in [Turn::Version; MOST] {
            assert_eq!(
                versions.next(&part, "part", None, "", "its steps give another shape: x"),
                turn
            );
        }
        assert_eq!(
            versions.next(&part, "part", None, "", "its steps give another shape: x"),
            Turn::Original
        );
    }

    /// The part of `two_ways` with another point for two edges of its fillet, which picks both.
    fn with_points() -> Value {
        let mut part = two_ways();
        let sets =
            json!([{"radius_mm": 2, "edges": [{"point": [60, 38.5, 25]}, {"point": [0, 0, 25]}]}]);
        part["timeline"][1]["edge_sets"] = sets.clone();
        part["timeline"][1]["other_ways"][0]["steps"][0]["edge_sets"] = sets;
        part["timeline"][1]["other_points"] = json!([
            {"point": [60, 38.5, 25], "instead": [60, 38.5, 15]},
            {"point": [0, 0, 25], "instead": [0, 0, 15]}
        ]);
        part
    }

    fn corner(point: &str) -> String {
        format!("solidcraft-cli eval failed: error: step 4 (solid.fillet): {point} is where 2 edges meet: give a point along one edge, such as its midpoint")
    }

    #[test]
    fn an_edge_with_a_corner_at_its_middle_gets_another_point() {
        let part = with_points();
        for point in ["the point (60, 38.5, 25)", "point [60.0, 38.500, 25.0] mm"] {
            let mut versions = Versions::default();
            let refused = Some("Round1 (Block)");
            assert_eq!(
                versions.next(&part, "part", refused, &corner(point), "x"),
                Turn::Point
            );
            assert!(versions.any_in_use() && !versions.in_use("part"));
            let used = versions.applied(&part);
            assert_eq!(
                used["timeline"][1]["edge_sets"][0]["edges"],
                json!([{"point": [60, 38.5, 15]}, {"point": [0, 0, 25]}])
            );
            let note = used["warnings"][0].as_str().unwrap();
            assert!(note.starts_with("Info: Block: Round1: SolidCraft refused it: "));
            assert!(note.ends_with("so the edge is given by another point on it"));

            // The same words again: the point was tried, and the step's other ways keep it.
            assert_eq!(
                versions.next(&part, "part", refused, &corner(point), "x"),
                Turn::Version
            );
            let used = versions.applied(&part);
            assert_eq!(names(&used)[1], "Round1_concave");
            assert_eq!(
                used["timeline"][1]["edge_sets"][0]["edges"][0]["point"],
                json!([60, 38.5, 15])
            );
        }
    }

    #[test]
    fn a_shape_states_a_finer_accuracy_until_that_does_not_help() {
        let mut part = two_ways();
        let text = "UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(0.01),SI_UNIT(.MILLI.,.METRE.))";
        part["timeline"][0] = json!({"kind": "base_step", "name": "Base",
            "step_bodies": [{"name": "Body1", "step_text": text}]});
        let finer = |versions: &Versions| {
            versions.applied(&part)["timeline"][0][solidcraft_emit::FINER] == json!(true)
        };
        let refused = Some("Round1 (Block)");
        let mut versions = Versions::default();
        let turn = versions.next(&part, "part", refused, "too large", "x");
        assert_eq!(turn, Turn::Point);
        assert!(finer(&versions) && versions.any_in_use());
        let used = versions.applied(&part);
        assert_eq!(
            used["warnings"],
            json!(["Info: Block: Round1: SolidCraft refused it: too large, so the shape that the part \
                    starts from is given with a finer accuracy"])
        );

        // Another step is refused now, so it helped, and stays.
        let mut further = Versions::default();
        further.add(versions.clone());
        let turn = further.next(&part, "part", Some("Chamfer1 (Block)"), "too large", "x");
        assert_eq!(turn, Turn::Version);
        assert!(finer(&further));

        // The same step is refused again: its other ways are next, without it.
        let turn = versions.next(&part, "part", refused, "too large", "x");
        assert_eq!(turn, Turn::Version);
        assert!(!finer(&versions));

        // An earlier step, or another shape, takes it back too, and the part is built again without it.
        for (stopped, problem) in [(Some("Round1 (Block)"), "too large"), (None, "")] {
            let mut versions = Versions::default();
            let turn = versions.next(&part, "part", Some("Chamfer1 (Block)"), "too large", "x");
            assert_eq!(turn, Turn::Point);
            let turn = versions.next(&part, "part", stopped, problem, "another volume");
            assert_eq!(turn, Turn::Point);
            assert!(!finer(&versions));
            let turn = versions.next(&part, "part", Some("Chamfer1 (Block)"), "too large", "x");
            assert_eq!(turn, Turn::Version);
        }

        // A different shape says nothing about it, and a part without a stored shape has none.
        let mut versions = Versions::default();
        versions.next(&part, "part", None, "", "another volume");
        assert!(!finer(&versions));
        let part = two_ways();
        let mut versions = Versions::default();
        let turn = versions.next(&part, "part", refused, "too large", "x");
        assert_eq!(turn, Turn::Version);
    }

    #[test]
    fn an_edge_in_several_pieces_is_picked_with_its_tangent_chain_once() {
        let mut part = two_ways();
        part["timeline"][1]["tangent_chain"] = json!(false);
        let goes_on =
            "invalid input: the chamfer cannot end on the edge at (1, 2, 3): it continues \
                       tangentially into the edge at (4, 2, 3), which is not blended with it";
        let mut versions = Versions::default();
        let refused = Some("Round1 (Block)");
        assert_eq!(
            versions.next(&part, "part", refused, goes_on, "x"),
            Turn::Point
        );
        assert!(versions.any_in_use() && !versions.in_use("part"));
        let used = versions.applied(&part);
        assert_eq!(names(&used), names(&part));
        assert_eq!(used["timeline"][1]["tangent_chain"], json!(true));
        let note = used["warnings"][0].as_str().unwrap();
        assert!(note.starts_with("Info: Block: Round1: SolidCraft refused it: "));
        assert!(note.ends_with("so the step takes the whole tangent chain of its edges"));

        // The same words again: the chain didn't help, so the step's other ways are next.
        assert_eq!(
            versions.next(&part, "part", refused, goes_on, "x"),
            Turn::Version
        );

        // Any other refusal, or a step that has its chain already, changes nothing about it.
        for (chain, problem) in [(json!(false), "too large"), (json!(true), goes_on)] {
            part["timeline"][1]["tangent_chain"] = chain;
            let mut versions = Versions::default();
            versions.next(&part, "part", refused, problem, "x");
            let used = versions.applied(&part).to_string();
            assert!(!used.contains("whole tangent chain"), "{problem}");
        }

        // The chamfer is written without the field, as the add-in does.
        let mut versions = Versions::default();
        assert!(part["timeline"][2].get("tangent_chain").is_none());
        let turn = versions.next(&part, "part", Some("Chamfer1 (Block)"), goes_on, "x");
        assert_eq!(turn, Turn::Point);
        let used = versions.applied(&part);
        assert_eq!(used["timeline"][2]["tangent_chain"], json!(true));

        // What a part found out on its own counts in the whole design too.
        let mut whole = Versions::default();
        whole.add(versions);
        assert_eq!(whole.applied(&part), used);
        let turn = whole.next(&part, "part", Some("Chamfer1 (Block)"), goes_on, "x");
        assert_eq!(turn, Turn::Version);

        // Without a comparison nothing shows that the chain is right.
        part["timeline"][1]["tangent_chain"] = json!(false);
        let mut versions = Versions::default();
        versions.next(&part, "part", refused, goes_on, "x");
        assert_eq!(
            versions.drop_ways().into_iter().collect::<Vec<_>>(),
            ["part"]
        );
        assert_eq!(versions.applied(&part), part);
    }

    #[test]
    fn only_the_edge_that_solidcraft_names_gets_another_point() {
        let part = with_points();
        for problem in [
            corner("the point (1, 2, 3)"),
            corner("a point"),
            "no solid at (60, 38.5, 25)".to_string(),
        ] {
            let mut versions = Versions::default();
            versions.next(&part, "part", Some("Round1"), &problem, "x");
            let used = versions.applied(&part).to_string();
            assert!(!used.contains("given by another point"), "{problem}");
        }
        // Without a comparison nothing shows that the point is right.
        let mut versions = Versions::default();
        versions.next(&part, "part", Some("Round1"), &corner("(0, 0, 25)"), "x");
        assert_eq!(
            versions.drop_ways().into_iter().collect::<Vec<_>>(),
            ["part"]
        );
        assert_eq!(versions.applied(&part), part);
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
    fn a_sketch_in_another_way_gets_no_body_and_is_not_repeated() {
        let mut part = two_ways();
        part["timeline"][1]["other_ways"] =
            json!([{"steps": [row("sketch", "Round1_place"), row("extrude", "Round1")]}]);
        let mut versions = Versions::default();
        assert_eq!(
            versions.next(&part, "part", Some("Round1 (Block)"), "no solid", "x"),
            Turn::Version
        );
        let used = versions.applied(&part);
        assert!(used["timeline"][1].get("body").is_none());
        assert_eq!(used["timeline"][2]["body"], "Body1");
        assert_eq!(
            used["timeline"][4]["features"],
            json!(["Round1", "Chamfer1"])
        );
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
    fn another_shape_takes_the_whole_chains_once_before_anything_else() {
        let mut part = two_ways();
        part["timeline"][1]["tangent_chain"] = json!(false);
        part["timeline"][1]["whole_chains"] = json!(true);
        let differs = "its steps give another shape: x";
        let mut versions = Versions::default();
        assert_eq!(versions.next(&part, "part", None, "", differs), Turn::Point);
        assert!(versions.any_in_use() && !versions.in_use("part"));
        let used = versions.applied(&part);
        assert_eq!(names(&used), names(&part));
        assert_eq!(used["timeline"][1]["tangent_chain"], json!(true));
        // The chamfer isn't marked, so it stays what it is.
        assert!(used["timeline"][2].get("tangent_chain").is_none());
        assert_eq!(
            used["warnings"],
            json!([
                "Info: Block: its steps give another shape: x, so these steps take the whole tangent \
                    chains of their edges: Round1"
            ])
        );

        // It didn't help, even if SolidCraft refuses the step now: the chain is taken back, and the
        // part goes on as if it had never been tried.
        let turn = versions.next(&part, "part", Some("Round1"), "too large", "x");
        assert_eq!(turn, Turn::Version);
        let used = versions.applied(&part);
        assert_eq!(names(&used)[2], "Chamfer1");
        assert_eq!(used["timeline"][1]["tangent_chain"], json!(false));
        assert!(!used.to_string().contains("whole tangent"));

        // A refused step, or a command that no step is known for, says nothing about the shape.
        for stopped in [Some("Round1"), Some("A part's name")] {
            let mut versions = Versions::default();
            versions.next(&part, "part", stopped, "too large", "x");
            let used = versions.applied(&part).to_string();
            assert!(!used.contains("whole tangent"));
        }

        // Without a comparison nothing shows that the chain is right.
        let mut versions = Versions::default();
        versions.next(&part, "part", None, "", differs);
        assert_eq!(versions.drop_ways().len(), 1);
        assert_eq!(versions.applied(&part), part);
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
    #[test]
    fn a_version_without_a_failure_says_nothing_about_one() {
        let said = [json!("Info: Block: read")];
        assert_eq!(noted(&said, &[], "Block"), json!(said));
    }

    #[test]
    fn every_started_way_ends_once_in_the_check() {
        for ending in ["kept", "refused", "not reached", "exception"] {
            let document = two_ways();
            let mut versions = Versions::default();
            assert_eq!(
                versions.next(&document, "part", Some("Round1"), "no solid", "no solid"),
                Turn::Version
            );
            if ending == "refused" {
                versions.next(&document, "part", Some("Round1_convex"), "gap", "gap");
            } else if ending == "not reached" {
                versions.drop_ways();
            }
            let started: usize = versions.ways_tried.values().sum();
            let mut model = versions.applied(&document);
            if ending == "exception" {
                versions.abort_tries(&mut model, "ValueError: no point");
            } else {
                versions.finish_tries(
                    &mut model,
                    &solidcraft_emit::emit(
                        &json!({"schema": "dutchman-export.model/1", "parameters": [], "timeline": [], "bodies": [], "warnings": []}),
                    )
                    .unwrap(),
                    &json!({"ok": true, "compared": true}),
                    &BTreeMap::new(),
                );
            }
            let all = crate::try_log::collect(&model);
            assert_eq!(started, all.len());
            assert!(all.iter().all(|record| record["outcome"] == "kept"
                || record["reason"].as_str().is_some_and(|why| !why.is_empty())));
            let expected = if ending == "exception" {
                "refused"
            } else {
                ending
            };
            assert!(all.iter().any(|record| record["outcome"] == expected));
        }
    }

    #[test]
    fn every_started_version_survives_being_taken_back() {
        let document = part();
        let mut versions = Versions::default();
        versions.next(&document, "part", Some("Offset1"), "gap", "gap");
        versions.next(&document, "part", Some("Offset2"), "gap", "gap");
        versions.next(&document, "part", Some("Round2"), "gap", "gap");
        let started: usize = versions.tried.values().map(BTreeSet::len).sum();
        let mut model = versions.applied(&document);
        versions.finish_tries(
            &mut model,
            &solidcraft_emit::emit(
                &json!({"schema": "dutchman-export.model/1", "parameters": [], "timeline": [], "bodies": [], "warnings": []}),
            )
            .unwrap(),
            &json!({"ok": true, "compared": true}),
            &BTreeMap::new(),
        );
        let records = crate::try_log::collect(&model);
        assert_eq!(started, records.len());
        assert!(records.iter().all(|record| record["outcome"] == "refused"
            && record["reason"]
                .as_str()
                .unwrap()
                .contains("SolidCraft refused")));
    }
    #[test]
    fn points_and_discarded_runs_never_lose_their_records() {
        let document = with_points();
        let mut versions = Versions::default();
        assert_eq!(
            versions.next(
                &document,
                "part",
                Some("Round1"),
                &corner("the point (60, 38.5, 25)"),
                "x"
            ),
            Turn::Point
        );
        let started = versions.points_tried.len();
        let mut restarted = Versions::default();
        restarted.carry_tries(versions, "no SolidCraft to check with");
        let mut model = document;
        restarted.finish_tries(
            &mut model,
            &solidcraft_emit::emit(
                &json!({"schema": "dutchman-export.model/1", "parameters": [], "timeline": []}),
            )
            .unwrap(),
            &json!({"compared": false}),
            &BTreeMap::new(),
        );
        let records = crate::try_log::collect(&model);
        assert_eq!(records.len(), started);
        assert_eq!(records[0]["outcome"], "not reached");
        assert_eq!(records[0]["reason"], "no SolidCraft to check with");
    }
}
