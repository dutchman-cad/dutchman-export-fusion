//! Keep the editable steps around a refused step by storing only its cut and joined material.
//! Every proposed replacement is rebuilt at its own place before it becomes a version candidate.

use crate::runs::{self, Folder, Ran};
use crate::{trials, validate, versions};
use serde_json::{json, Value};
use solidcraft_emit::{part_name, ParameterNames};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;
use std::process::Command;
use std::time::{Duration, Instant};

const MOST: usize = 16;
/// With those that SolidCraft refuses here. Each costs several builds.
const MOST_IN_ALL: usize = 32;
// A part with many refused steps needs several builds for each. The parent conversion's remaining time
// still applies, and every subprocess here shares this deadline rather than getting a fresh one.
const SECONDS: u64 = 900;
const MARGINS: [f64; 3] = [0.237, 0.613, 1.37];
const NO_BEFORE: &str =
    "Fusion doesn't show the bodies just before it, so nothing proves the steps up to there";
const DIFFERENT: &str = "the replacement does not match the stored bodies";
const NO_BOXES: &str = "the changed faces give no boxes that leave part of the body outside";

fn list<'a>(value: &'a Value, key: &str) -> &'a [Value] {
    value[key].as_array().map_or(&[], Vec::as_slice)
}

pub fn dropped(part: &str, why: &str) -> String {
    format!("{part}: the version with fixed changes was dropped: {why}")
}

/// The versions of a part with fixed changes: one, or several with the one that has the most steps first.
pub fn all(document: &Value) -> Vec<&Value> {
    match &document["fixed"] {
        Value::Array(versions) => versions.iter().collect(),
        Value::Object(_) => vec![&document["fixed"]],
        _ => Vec::new(),
    }
}

/// Only a checked replacement is offered to the ordinary version chooser.
pub fn prepared(document: &Value) -> Vec<&Value> {
    let mut versions = all(document);
    versions.retain(|version| version["prepared"] == true);
    versions
}

pub fn ready(document: &Value) -> bool {
    !prepared(document).is_empty()
}

/// Why steps can't be kept, and the ones that SolidCraft refused, as `Versions::fell_back` names them.
#[derive(Debug)]
struct Lost {
    why: String,
    refused: Vec<Value>,
    /// Whether the editable steps are at fault, not the pieces.
    steps: bool,
}

impl From<String> for Lost {
    fn from(why: String) -> Self {
        Self {
            why,
            refused: Vec::new(),
            steps: false,
        }
    }
}

impl From<&str> for Lost {
    fn from(why: &str) -> Self {
        why.to_string().into()
    }
}

/// What [`prepare`] did.
pub struct Prepared {
    /// Whether a part had such a version.
    pub any: bool,
    /// The steps that SolidCraft refused before a fixed change, by part. The part's own reading never had them.
    pub refused: Vec<Value>,
}

pub fn count(document: &Value) -> usize {
    list(document, "timeline")
        .iter()
        .filter(|row| row["suppressed"] != true && row["fixed_change"].is_object())
        .count()
}

fn note(part: &str, row: &Value) -> String {
    let name = row["name"].as_str().unwrap_or("Step");
    let reason = row["reason"].as_str().unwrap_or("it gave no reason");
    let reason = reason.trim_end_matches('.');
    format!("{part}/{name}: kept as a fixed change: {reason}. It can't be edited, and it stays where it is when an earlier step changes")
}

/// Prepare candidates once, without changing any part's current timeline. A failed preparation
/// leaves that timeline, its stored shape, and its other versions available exactly as before.
pub fn prepare(model: &mut Value, cli: &str, forced: &BTreeMap<String, String>) -> Prepared {
    let keys: Vec<String> = solidcraft_emit::parts(model)
        .into_iter()
        .filter(|(key, part)| !all(part).is_empty() && !forced.contains_key(*key))
        .map(|(key, _)| key.to_string())
        .collect();
    let any = !keys.is_empty();
    let mut said = Vec::new();
    let cli = crate::alone::from_anywhere(cli);
    let names = solidcraft_emit::parameter_names(model);
    for key in keys {
        let home = trials::home_of(model, &names, &key);
        let Some(document) = crate::document_mut(model, &key) else {
            continue;
        };
        // A saved preparation is checked afresh against the delivered part, like an `other`
        // version. It no longer has fixed_change rows to turn into pieces.
        if ready(document) {
            continue;
        }
        let mut refused: Vec<Value> = Vec::new();
        let results = all(document)
            .into_iter()
            .map(|version| {
                let mut engine = Engine::new(&home, &names, &key, &cli)?;
                rewrite(document, version, &mut engine, &mut refused)
            })
            .collect();
        let mut steps: Vec<Value> = Vec::new();
        for step in refused {
            if step["name"].is_string() && !steps.iter().any(|known| known["step"] == step["step"])
            {
                steps.push(step);
            }
        }
        if !steps.is_empty() {
            said.push(json!({"part": key, "refused": steps}));
        }
        install(document, results);
    }
    Prepared { any, refused: said }
}

fn install(document: &mut Value, results: Vec<Result<Value, String>>) {
    let mut kept = Vec::new();
    let mut warnings = list(document, "warnings").to_vec();
    for result in results {
        match result {
            Ok(version) => kept.push(version),
            Err(why) => {
                let warning = json!(dropped(part_name(document), &why));
                if !warnings.contains(&warning) {
                    warnings.push(warning);
                }
            }
        }
    }
    let Some(fields) = document.as_object_mut() else {
        return;
    };
    fields.insert("warnings".into(), json!(warnings));
    if kept.is_empty() {
        fields.remove("fixed");
    } else {
        fields.insert("fixed".into(), json!(kept));
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Method {
    Thin,
    Boxes(f64),
}

/// The retry order is independent of the geometry runner, so a stopped or wrong thin cut follows
/// the same path as any other unsuccessful attempt.
fn first_exact<T>(mut attempt: impl FnMut(Method) -> Result<T, String>) -> Result<T, String> {
    let mut why = String::new();
    for method in std::iter::once(Method::Thin).chain(MARGINS.map(Method::Boxes)) {
        match attempt(method) {
            Ok(value) => return Ok(value),
            Err(problem) => why = problem,
        }
    }
    Err(why)
}

#[derive(Clone)]
struct Snapshot {
    file: String,
    bodies: BTreeMap<String, Value>,
}

#[derive(Clone)]
struct Piece {
    text: String,
    label: String,
}

#[derive(Default)]
struct Pieces {
    removed: Vec<Piece>,
    added: Vec<Piece>,
    /// The number of bodies after the cut, before its pieces are grouped again.
    left: usize,
}

trait Builder {
    /// The rows in the way that SolidCraft builds them, when that gives the `bodies` that Fusion states
    /// there, and `shapes`, if any.
    fn proven(
        &mut self,
        timeline: &[Value],
        bodies: &Value,
        shapes: Option<&Value>,
    ) -> Result<Vec<Value>, Lost>;
    fn build(&mut self, timeline: &[Value]) -> Result<Snapshot, String>;
    fn pieces(
        &mut self,
        before: &Snapshot,
        after: &Snapshot,
        body: &str,
        method: Method,
    ) -> Result<Pieces, String>;
}

/// Reserve every input text, including names and ids used only by later rows.
struct Names {
    taken: BTreeSet<String>,
    next: usize,
}

/// Every text in a value.
fn texts(value: &Value, taken: &mut BTreeSet<String>) {
    match value {
        Value::String(text) => {
            taken.insert(text.clone());
        }
        Value::Array(values) => values.iter().for_each(|value| texts(value, taken)),
        Value::Object(fields) => fields.values().for_each(|value| texts(value, taken)),
        _ => {}
    }
}

impl Names {
    fn new(document: &Value) -> Self {
        let mut taken = BTreeSet::new();
        texts(document, &mut taken);
        Self { taken, next: 0 }
    }

    fn take(&mut self) -> String {
        loop {
            self.next += 1;
            let name = format!("__fixed_{}", self.next);
            if self.taken.insert(name.clone()) {
                return name;
            }
        }
    }

    fn row(&mut self, step: &Value, kind: &str, what: &str) -> Value {
        let step_name = step["name"].as_str().unwrap_or("Step");
        let stem = format!("{step_name} (fixed, {what})");
        let mut name = stem.clone();
        let mut number = 1;
        while !self.taken.insert(name.clone()) {
            number += 1;
            name = format!("{stem} {number}");
        }
        json!({"kind": kind, "id": self.take(), "name": name,
            "suppressed": false, "fixed": true})
    }
}

fn base(names: &mut Names, step: &Value, body: &str, piece: &Piece, what: &str) -> Value {
    let mut row = names.row(step, "base_step", what);
    row["step_bodies"] = json!([{"name": body, "label": piece.label, "step_text": piece.text}]);
    row
}

fn remove(names: &mut Names, step: &Value, body: &str) -> Value {
    let mut row = names.row(step, "remove", "cut");
    row["bodies"] = json!([body]);
    row
}

fn replacement(names: &mut Names, step: &Value, body: &str, pieces: Pieces) -> Vec<Value> {
    let mut rows = Vec::new();
    let mut tools = Vec::new();
    if pieces.left == 0 {
        rows.push(remove(names, step, body));
    } else {
        for piece in &pieces.removed {
            let tool = names.take();
            rows.push(base(names, step, &tool, piece, "cut piece"));
            tools.push(tool);
        }
        if !tools.is_empty() {
            let mut cut = names.row(step, "combine", "cut");
            cut["target"] = json!(body);
            cut["tools"] = json!(tools);
            cut["operation"] = json!("cut");
            cut["keep_tools"] = json!(false);
            if pieces.left > 1 {
                cut["lump_count"] = json!(pieces.left);
            }
            rows.push(cut);
        }
    }
    let mut tools = Vec::new();
    for (at, piece) in pieces.added.iter().enumerate() {
        let tool = if pieces.left == 0 && at == 0 {
            body.to_string()
        } else {
            names.take()
        };
        rows.push(base(names, step, &tool, piece, "join piece"));
        if tool != body {
            tools.push(tool);
        }
    }
    if !tools.is_empty() {
        let mut join = names.row(step, "combine", "join");
        join["target"] = json!(body);
        join["tools"] = json!(tools);
        join["operation"] = json!("join");
        join["keep_tools"] = json!(false);
        rows.push(join);
    }
    rows
}

fn same_bodies(expected: &Snapshot, actual: &Snapshot) -> bool {
    expected.bodies.len() == actual.bodies.len()
        && expected.bodies.iter().all(|(name, body)| {
            actual
                .bodies
                .get(name)
                .is_some_and(|other| validate::same_solid(body, other))
        })
}

/// The part from behind a refused step: its finished bodies there, and what draws the later steps.
fn begin_behind(written: &[Value], step: &Value, later: &[Value]) -> Vec<Value> {
    let mut used = BTreeSet::new();
    later.iter().for_each(|row| texts(row, &mut used));
    let mut rows = Vec::new();
    for row in written.iter().rev() {
        let draws = matches!(
            row["kind"].as_str(),
            Some("sketch" | "sketch_3d" | "construction_plane")
        );
        let named = ["id", "name"]
            .iter()
            .any(|key| row[*key].as_str().is_some_and(|text| used.contains(text)));
        if draws && named {
            texts(row, &mut used); // a sketch can stand on a plane before it
            rows.push(row.clone());
        }
    }
    rows.reverse();
    if !list(step, "step_bodies").is_empty() {
        let text = |key: &str| step[key].as_str().unwrap_or("step").to_string();
        rows.push(json!({"kind": "base_step", "id": text("id") + "_start",
            "name": text("name") + " start", "suppressed": false, "step_bodies": step["step_bodies"]}));
    }
    rows
}

/// Put pieces in the place of the refused `step`, behind the rows `written`. The first `proven` of these
/// are known to be right. With `tried`, a step before it was only guessed.
fn replace(
    written: &mut Vec<Value>,
    step: &Value,
    names: &mut Names,
    builder: &mut impl Builder,
    proven: usize,
    tried: bool,
) -> Result<(), Lost> {
    step["step_bodies"].as_array().ok_or(DIFFERENT)?;
    let mut before = None;
    if written.len() > proven {
        // The pieces would hide what is wrong with the steps up to here.
        let bodies = step.get("before").ok_or(NO_BEFORE)?;
        if list(step, "before").is_empty() {
            let built = builder.build(written)?;
            if !built.bodies.is_empty() {
                return Err(DIFFERENT.into());
            }
            before = Some(built);
        } else {
            let shapes = step.get("before_shapes");
            if tried && shapes.is_none() {
                return Err(NO_BEFORE.into());
            }
            *written = builder.proven(written, bodies, shapes)?;
        }
    }
    let before = match before {
        Some(before) => before,
        None => builder.build(written)?,
    };
    let mut stored = step.clone();
    stored["kind"] = json!("base_step");
    stored["fixed"] = json!(true);
    // An empty list means the step removed the last body.
    let stored_rows = if list(&stored, "step_bodies").is_empty() {
        Vec::new()
    } else {
        vec![stored]
    };
    let after = builder.build(&stored_rows)?;
    let wanted: BTreeSet<String> = list(step, "step_bodies")
        .iter()
        .filter_map(|body| body["name"].as_str().map(str::to_string))
        .collect();
    if wanted.len() != list(step, "step_bodies").len()
        || wanted != after.bodies.keys().cloned().collect()
    {
        return Err(DIFFERENT.into());
    }
    let start = written.len();
    for body in before
        .bodies
        .keys()
        .filter(|name| !after.bodies.contains_key(*name))
    {
        written.push(remove(names, step, body));
    }
    for (body, expected) in &after.bodies {
        let Some(actual) = before.bodies.get(body) else {
            let shape = list(step, "step_bodies")
                .iter()
                .find(|shape| shape["name"] == *body)
                .ok_or(DIFFERENT)?;
            let piece = Piece {
                text: shape["step_text"].as_str().ok_or(DIFFERENT)?.into(),
                label: shape["label"].as_str().unwrap_or(body).into(),
            };
            written.push(base(names, step, body, &piece, "join"));
            continue;
        };
        if validate::same_solid(expected, actual) {
            continue;
        }
        let rows = first_exact(|method| {
            let pieces = builder.pieces(&before, &after, body, method)?;
            let rows = replacement(names, step, body, pieces);
            let mut trial = written.clone();
            trial.extend(rows.clone());
            let built = builder.build(&trial)?;
            if built
                .bodies
                .get(body)
                .is_some_and(|built| validate::same_solid(expected, built))
            {
                Ok(rows)
            } else {
                Err(DIFFERENT.into())
            }
        })?;
        written.extend(rows);
    }
    if written.len() == start {
        written.push(names.row(step, "empty_base", "unchanged"));
    }
    if !same_bodies(&after, &builder.build(written)?) {
        return Err(DIFFERENT.into());
    }
    let mut change = json!({"id": step["id"], "name": step["name"], "reason": step["reason"]});
    if let Some(with) = step.get("with") {
        change["with"] = with.clone();
    }
    written[start]["fixed_change"] = change;
    Ok(())
}

/// The number of the timeline step that a row belongs to, as in `t7` and `t7_2`.
fn step_of(row: &Value) -> Option<&str> {
    let id = row["id"].as_str()?.split('_').next()?;
    let number = id.strip_prefix('t')?;
    (!number.is_empty() && number.bytes().all(|byte| byte.is_ascii_digit())).then_some(id)
}

/// The part's finished bodies just after each of its steps, as far as the version has them.
fn step_shapes(fixed: &Value, document: &Value) -> BTreeMap<String, Value> {
    let mut shapes = fixed["step_shapes"].clone();
    versions::fill_texts(&mut shapes, document, |_| true);
    shapes
        .as_array()
        .into_iter()
        .flatten()
        .filter(|row| {
            list(row, "step_bodies")
                .iter()
                .all(|body| body["step_text"].is_string())
        })
        .filter_map(|row| Some((step_of(row)?.to_string(), row["step_bodies"].clone())))
        .collect()
}

/// The part's finished bodies just before the row `at`, when they are known.
fn shapes_before(rows: &[Value], at: usize, shapes: &BTreeMap<String, Value>) -> Option<Value> {
    let is_shape = |row: &Value| row["kind"] == "base_step";
    let changes = |row: &&Value| {
        row["suppressed"] != true
            && (row["kind"] == "fixed_change" || is_shape(row) || versions::is_step(row))
    };
    let mut before = rows[..at].iter().rev().filter(changes);
    let Some(row) = before.next() else {
        return Some(json!([]));
    };
    if row["kind"] == "fixed_change" {
        return row.get("step_bodies").cloned();
    }
    // A shape that the part starts from isn't all there is, once something stands before it.
    if is_shape(row) && !step_of(row).is_some_and(|step| shapes.contains_key(step)) {
        return before
            .next()
            .is_none()
            .then(|| row["step_bodies"].clone())
            .filter(|_| {
                list(row, "step_bodies")
                    .iter()
                    .all(|body| body["step_text"].is_string())
            });
    }
    shapes.get(step_of(row)?).cloned()
}

/// What `before` of a fixed change says about these finished bodies.
fn numbers_of(shapes: &Value, builder: &mut impl Builder) -> Option<Value> {
    if shapes.as_array()?.is_empty() {
        return Some(json!([]));
    }
    let row = json!({"kind": "base_step", "id": "shapes", "name": "Finished bodies", "suppressed": false,
        "fixed": true, "step_bodies": shapes});
    let built = builder.build(&[row]).ok()?;
    Some(
        built
            .bodies
            .iter()
            .map(|(name, body)| {
                json!({"name": name, "volume_mm3": body["volume_mm3"], "area_mm2": body["area_mm2"],
                    "center_of_mass_mm": body["center_of_mass"]})
            })
            .collect(),
    )
}

/// Make a fixed change of the editable step that spoiled the rows from `first` up to `end`: the one that
/// SolidCraft refused, or the first one after which the bodies aren't Fusion's any more. `written` stands
/// before them and is right. Gives whether there was one whose bodies before and after it are known.
fn fix_step(
    rows: &mut Vec<Value>,
    first: usize,
    end: usize,
    written: &[Value],
    shapes: &BTreeMap<String, Value>,
    lost: &Lost,
    builder: &mut impl Builder,
) -> bool {
    let changes = rows.iter().filter(|row| row["kind"] == "fixed_change");
    if !lost.steps || shapes.is_empty() || changes.count() >= MOST_IN_ALL {
        return false;
    }
    let mut steps: Vec<String> = Vec::new();
    for row in rows[first..end].iter().filter(|row| versions::is_step(row)) {
        if let Some(step) =
            step_of(row).filter(|step| steps.last().map(String::as_str) != Some(*step))
        {
            steps.push(step.to_string());
        }
    }
    let refused = lost.refused.iter().find(|step| step["name"].is_string());
    let (step, reason) = if let Some(refused) = refused {
        let known = json!({"id": refused["step"]});
        let why = refused["why"].as_str().unwrap_or("it gave no reason");
        match step_of(&known).filter(|step| steps.iter().any(|known| known == step)) {
            Some(step) => (step.to_string(), format!("SolidCraft refused it: {why}")),
            None => return false,
        }
    } else {
        steps.retain(|step| shapes.contains_key(step));
        // Everything before `low` is right. The rows as a whole aren't.
        let (mut low, mut high) = (0, steps.len());
        while low < high {
            let middle = (low + high) / 2;
            let after = &shapes[&steps[middle]];
            let until = rows[..end]
                .iter()
                .rposition(|row| step_of(row) == Some(&steps[middle]))
                .unwrap_or(first);
            let mut part = written.to_vec();
            part.extend_from_slice(&rows[first..=until]);
            let Some(numbers) = numbers_of(after, builder) else {
                return false;
            };
            let right = if numbers == json!([]) {
                builder
                    .build(&part)
                    .is_ok_and(|built| built.bodies.is_empty())
            } else {
                builder.proven(&part, &numbers, Some(after)).is_ok()
            };
            if right {
                low = middle + 1;
            } else {
                high = middle;
            }
        }
        match steps.get(low) {
            Some(step) => (
                step.clone(),
                "SolidCraft gives another shape with it than Fusion".to_string(),
            ),
            None => return false,
        }
    };
    let is_own = |row: &Value| step_of(row) == Some(&step) && versions::is_step(row);
    let Some(at) = rows[first..end]
        .iter()
        .position(is_own)
        .map(|at| first + at)
    else {
        return false;
    };
    let before = shapes_before(rows, at, shapes);
    let (Some(after), Some(before)) = (shapes.get(&step), before) else {
        return false;
    };
    let Some(numbers) = numbers_of(&before, builder) else {
        return false;
    };
    let mut change = json!({"kind": "fixed_change", "id": format!("{step}_fixed"), "name": rows[at]["name"], "suppressed": false,
        "reason": reason, "step_bodies": after, "before": numbers});
    if !list(&change, "before").is_empty() {
        change["before_shapes"] = before;
    }
    let mut at_row = first;
    let mut taken = false;
    while at_row < rows.len() {
        if !is_own(&rows[at_row]) {
            at_row += 1;
        } else if taken {
            rows.remove(at_row);
        } else {
            rows[at_row] = change.clone();
            taken = true;
        }
    }
    true
}

/// The version `fixed` of the part with pieces in the place of its fixed changes. Where that can't be done,
/// the part begins behind that change. `refused` gets the steps that SolidCraft refused on the way.
fn rewrite(
    document: &Value,
    fixed: &Value,
    builder: &mut impl Builder,
    refused: &mut Vec<Value>,
) -> Result<Value, String> {
    let mut timeline = fixed["timeline"].clone();
    let is_change = |row: &Value| row["kind"] == "fixed_change" && row["suppressed"] != true;
    let changes = list(fixed, "timeline")
        .iter()
        .filter(|row| is_change(row))
        .count();
    if changes > MOST {
        return Err(format!(
            "the part has {changes} fixed changes; at most {MOST} can be kept"
        ));
    }
    versions::fill_texts(&mut timeline, document, |_| true);
    let part = part_name(document);
    let tried = !list(fixed, "tries").is_empty();
    let mut names = Names::new(document);
    let mut written: Vec<Value> = Vec::new();
    let mut proven = 0;
    let mut kept: Vec<String> = Vec::new();
    let mut begins = None;
    let mut last = DIFFERENT.to_string();
    let mut rows = timeline.as_array().ok_or(DIFFERENT)?.clone();
    let shapes = step_shapes(fixed, document);
    // The first row that isn't proven yet, and what was written up to there.
    let mut open = (0, Vec::new());
    let mut at = 0;
    loop {
        let Some(step) = rows.get(at).cloned() else {
            let bodies = document
                .get("bodies")
                .filter(|_| written.len() > proven && !kept.is_empty());
            let Some(bodies) = bodies else { break };
            // The finished shapes prove guessed steps here, as they do for a trial.
            let finished = document["stored"].get("step_bodies").filter(|_| tried);
            match builder.proven(&written, bodies, finished) {
                Ok(right) => {
                    written = right;
                    break;
                }
                Err(lost) => {
                    if fix_step(&mut rows, open.0, at, &open.1, &shapes, &lost, builder) {
                        (at, written) = (open.0, open.1.clone());
                        continue;
                    }
                    refused.extend(lost.refused);
                    return Err(lost.why);
                }
            }
        };
        at += 1;
        if !is_change(&step) {
            written.push(step);
            continue;
        }
        let mut next = written.clone();
        match replace(&mut next, &step, &mut names, builder, proven, tried) {
            Ok(()) => {
                written = next;
                kept.push(note(part, &step));
            }
            Err(lost) => {
                if fix_step(&mut rows, open.0, at - 1, &open.1, &shapes, &lost, builder) {
                    (at, written) = (open.0, open.1.clone());
                    continue;
                }
                refused.extend(lost.refused);
                let name = step["name"].as_str().unwrap_or("Step");
                last = format!("{name}: {}", lost.why);
                begins = Some(format!(
                    "Info: {part}/{name}: the steps before it couldn't be kept beside a fixed change: {}",
                    lost.why
                ));
                written = begin_behind(&written, &step, &rows[at..]);
                kept.clear();
            }
        }
        proven = written.len();
        open = (at, written.clone());
    }
    if kept.is_empty() {
        return Err(last);
    }
    let mut warnings = list(fixed, "warnings").to_vec();
    warnings.extend(begins.into_iter().chain(kept).map(|note| json!(note)));
    let mut version = json!({"timeline": written, "warnings": warnings, "prepared": true});
    for key in ["tries", "try_ids"] {
        if let Some(value) = fixed.get(key) {
            version[key] = value.clone();
        }
    }
    Ok(version)
}

#[derive(Clone, Copy, Debug, PartialEq)]
struct Box3 {
    min: [f64; 3],
    max: [f64; 3],
}

impl Box3 {
    fn of(body: &Value) -> Option<Self> {
        let vector =
            |value: &Value| Some([value[0].as_f64()?, value[1].as_f64()?, value[2].as_f64()?]);
        let bounds = Self {
            min: vector(&body["bbox"]["min"])?,
            max: vector(&body["bbox"]["max"])?,
        };
        (0..3)
            .all(|k| {
                bounds.min[k].is_finite()
                    && bounds.max[k].is_finite()
                    && bounds.min[k] <= bounds.max[k]
            })
            .then_some(bounds)
    }

    fn grown(self, margin: f64) -> Self {
        Self {
            min: self.min.map(|x| x - margin),
            max: self.max.map(|x| x + margin),
        }
    }

    fn meets(self, other: Self) -> bool {
        (0..3).all(|k| self.min[k] <= other.max[k] && other.min[k] <= self.max[k])
    }

    fn union(self, other: Self) -> Self {
        let mut result = self;
        for k in 0..3 {
            result.min[k] = result.min[k].min(other.min[k]);
            result.max[k] = result.max[k].max(other.max[k]);
        }
        result
    }

    fn covers(self, other: Self) -> bool {
        (0..3).all(|k| self.min[k] <= other.min[k] && self.max[k] >= other.max[k])
    }
}

/// A union can reach a box it did not meet before: restart after every merge.
fn merged(mut boxes: Vec<Box3>) -> Vec<Box3> {
    loop {
        let meeting = (0..boxes.len()).find_map(|i| {
            (i + 1..boxes.len())
                .find(|&j| boxes[i].meets(boxes[j]))
                .map(|j| (i, j))
        });
        let Some((i, j)) = meeting else {
            return boxes;
        };
        boxes[i] = boxes[i].union(boxes.remove(j));
    }
}

fn local_boxes(boxes: Vec<Box3>, margin: f64, bodies: &[Box3]) -> Option<Vec<Box3>> {
    let boxes = merged(
        boxes
            .into_iter()
            .map(|bounds| bounds.grown(margin))
            .collect(),
    );
    (!boxes.is_empty()
        && !boxes
            .iter()
            .any(|bounds| bodies.iter().any(|body| bounds.covers(*body))))
    .then_some(boxes)
}

fn point(value: &Value) -> Option<[f64; 3]> {
    let result = [value[0].as_f64()?, value[1].as_f64()?, value[2].as_f64()?];
    result
        .iter()
        .all(|value| value.is_finite())
        .then_some(result)
}

fn dot(a: [f64; 3], b: [f64; 3]) -> f64 {
    a.iter().zip(b).map(|(a, b)| a * b).sum()
}

fn delta(a: [f64; 3], b: [f64; 3]) -> [f64; 3] {
    [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
}

fn axis(value: &Value) -> Option<[f64; 3]> {
    let vector = point(value)?;
    let length = dot(vector, vector).sqrt();
    (length > 1e-12).then(|| vector.map(|v| v / length))
}

fn same_point(a: &Value, b: &Value) -> bool {
    point(a).zip(point(b)).is_some_and(|(a, b)| {
        let off = delta(a, b);
        dot(off, off) <= 1e-12
    })
}

fn same_number(a: &Value, b: &Value) -> bool {
    a.as_f64().zip(b.as_f64()).is_some_and(|(a, b)| {
        a.is_finite() && b.is_finite() && (a - b).abs() <= 1e-6 * a.abs().max(b.abs()).max(1.0)
    })
}

fn parallel(a: &Value, b: &Value) -> bool {
    axis(a)
        .zip(axis(b))
        .is_some_and(|(a, b)| dot(a, b).abs() >= 1.0 - 1e-10)
}

fn same_face(a: &Value, b: &Value) -> bool {
    // Match the supporting surfaces, including faces trimmed by the change. Matching their areas
    // instead would box the entire neighboring planes of a round, and merge into the whole block.
    // Free surfaces stay unmatched: area and centroid do not describe their surface.
    if a["surface_type"] != b["surface_type"] {
        return false;
    }
    match a["surface_type"].as_str() {
        Some("plane") => {
            let data =
                axis(&a["plane_normal"]).zip(point(&a["centroid"]).zip(point(&b["centroid"])));
            parallel(&a["plane_normal"], &b["plane_normal"])
                && data.is_some_and(|(normal, (a, b))| dot(normal, delta(a, b)).abs() <= 1e-6)
        }
        Some("cylinder") => {
            let a = &a["cylinder"];
            let b = &b["cylinder"];
            let data = axis(&a["axis"]).zip(point(&a["origin"]).zip(point(&b["origin"])));
            parallel(&a["axis"], &b["axis"])
                && same_number(&a["radius"], &b["radius"])
                && data.is_some_and(|(axis, (a, b))| {
                    let off = delta(a, b);
                    let along = dot(axis, off);
                    let across = delta(off, axis.map(|v| v * along));
                    dot(across, across) <= 1e-12
                })
        }
        Some("cone") => {
            let a = &a["cone"];
            let b = &b["cone"];
            same_point(&a["apex"], &b["apex"])
                && same_point(&a["axis"], &b["axis"])
                && same_number(&a["half_angle_deg"], &b["half_angle_deg"])
        }
        Some("sphere") => {
            same_point(&a["sphere"]["center"], &b["sphere"]["center"])
                && same_number(&a["sphere"]["radius"], &b["sphere"]["radius"])
        }
        Some("torus") => {
            let a = &a["torus"];
            let b = &b["torus"];
            same_point(&a["center"], &b["center"])
                && parallel(&a["axis"], &b["axis"])
                && ["major", "minor"]
                    .iter()
                    .all(|key| same_number(&a[*key], &b[*key]))
        }
        _ => false,
    }
}

fn unmatched<'a>(before: &'a [Value], after: &'a [Value]) -> (Vec<&'a Value>, Vec<&'a Value>) {
    let mut remaining: Vec<&Value> = after.iter().collect();
    let mut missing = Vec::new();
    for face in before {
        match remaining.iter().position(|other| same_face(face, other)) {
            Some(at) => {
                remaining.remove(at);
            }
            None => missing.push(face),
        }
    }
    (missing, remaining)
}

fn cmd(command: &str, params: Value) -> Value {
    json!({"command": command, "params": params})
}

/// All files, imports, and subprocesses for one part have one owner and one time budget.
struct Engine<'a> {
    folder: Folder,
    cli: &'a Path,
    home: &'a Value,
    key: &'a str,
    part: Value,
    deadline: Instant,
    next: usize,
    /// The command that stopped the last run, and what SolidCraft said.
    stopped: Option<(usize, String)>,
}

impl<'a> Engine<'a> {
    fn new(
        home: &'a Value,
        names: &ParameterNames,
        key: &'a str,
        cli: &'a Path,
    ) -> Result<Self, String> {
        let document = solidcraft_emit::parts(home)
            .into_iter()
            .find(|(known, _)| *known == key)
            .map(|(_, document)| document)
            .ok_or("the part for this reading is missing")?;
        let mut part = document.clone();
        part["schema"] = home["schema"].clone();
        let own = names.get(key).cloned().unwrap_or_default();
        part = solidcraft_emit::with_parameter_names(
            part,
            &BTreeMap::from([(solidcraft_emit::SINGLE_PART.to_string(), own)]),
        );
        if let Some(fields) = part.as_object_mut() {
            for key in [
                "stored",
                "other",
                "fixed",
                "trial",
                "warnings",
                "bodies",
                "surface_bodies",
            ] {
                fields.remove(key);
            }
        }
        Ok(Self {
            folder: Folder::new("fixed")?,
            cli,
            home,
            key,
            part,
            deadline: Instant::now() + Duration::from_secs(SECONDS),
            next: 0,
            stopped: None,
        })
    }

    fn name(&mut self, extension: &str) -> String {
        self.next += 1;
        format!("fixed-{}.{extension}", self.next)
    }

    fn write(&self, name: &str, text: &str) -> Result<(), String> {
        std::fs::write(self.folder.path().join(name), text).map_err(|error| error.to_string())
    }

    fn run(
        &mut self,
        commands: &[Value],
        input: Option<&str>,
        save: Option<&str>,
    ) -> Result<Vec<Value>, String> {
        if Instant::now() >= self.deadline {
            return Err("the reading time limit".into());
        }
        let script = self.name("json");
        self.write(&script, &json!({"commands": commands}).to_string())?;
        let mut command = Command::new(self.cli);
        command
            .args(["run", &script, "--results", "--quiet"])
            .current_dir(self.folder.path());
        command.env(validate::IMPORT_CACHE, self.folder.path().join("cache"));
        if let Some(input) = input {
            command.args(["--in", input]);
        }
        if let Some(save) = save {
            command.args(["--save", save]);
        }
        let output =
            match runs::before(&mut command, self.deadline).map_err(|error| error.to_string())? {
                Ran::Stopped(why) => return Err(why),
                Ran::Done(output) => output,
            };
        if !output.status.success() {
            let why = String::from_utf8_lossy(&output.stderr).trim().to_string();
            self.stopped = validate::failed_step(&why).map(|step| (step, why.clone()));
            let name = validate::failed_step(&why)
                .and_then(|step| step.checked_sub(1))
                .and_then(|at| commands.get(at))
                .and_then(|command| command["params"]["name"].as_str());
            return Err(match name {
                Some(name) => format!("SolidCraft refused {name}: {why}"),
                None => why,
            });
        }
        let result: Value =
            serde_json::from_slice(&output.stdout).map_err(|error| error.to_string())?;
        let rows = result
            .as_array()
            .or_else(|| result["results"].as_array())
            .ok_or(DIFFERENT)?;
        if rows.len() != commands.len() {
            return Err(DIFFERENT.into());
        }
        for (row, command) in rows.iter().zip(commands) {
            if let Some(why) = row["error"].as_str() {
                let name = command["params"]["name"].as_str().unwrap_or("Step");
                return Err(format!("SolidCraft refused {name}: {why}"));
            }
        }
        Ok(rows.clone())
    }

    fn measured(
        &mut self,
        mut commands: Vec<Value>,
        input: Option<&str>,
    ) -> Result<Snapshot, String> {
        commands.push(cmd("inspect.measure", json!({})));
        let file = self.name("sc");
        let results = self.run(&commands, input, Some(&file))?;
        let measured = results.last().ok_or(DIFFERENT)?;
        let bodies = measured["bodies"].as_array().ok_or(DIFFERENT)?;
        if !list(measured, "unmeasured_bodies").is_empty()
            || !list(measured, "warnings").is_empty()
            || measured["body_count"].as_u64() != Some(bodies.len() as u64)
        {
            return Err(DIFFERENT.into());
        }
        let named: BTreeMap<String, Value> = bodies
            .iter()
            .map(|body| {
                Ok((
                    body["name"].as_str().ok_or(DIFFERENT)?.to_string(),
                    body.clone(),
                ))
            })
            .collect::<Result<_, String>>()?;
        if named.len() != bodies.len() {
            return Err(DIFFERENT.into());
        }
        Ok(Snapshot {
            file,
            bodies: named,
        })
    }

    fn export(&mut self, snapshot: &Snapshot, body: &str) -> Result<Piece, String> {
        let file = self.name("step");
        self.run(
            &[cmd(
                "file.export_step",
                json!({"path": file, "bodies": [body]}),
            )],
            Some(&snapshot.file),
            None,
        )?;
        let text = std::fs::read_to_string(self.folder.path().join(file))
            .map_err(|error| error.to_string())?;
        Ok(Piece {
            text,
            label: body.into(),
        })
    }

    fn pair(
        &mut self,
        before: &Snapshot,
        after: &Snapshot,
        body: &str,
    ) -> Result<Snapshot, String> {
        let a = self.export(before, body)?;
        let b = self.export(after, body)?;
        let pair = self.build(&[
            json!({"kind": "base_step", "name": "Fixed comparison", "fixed": true,
            "step_bodies": [{"name": "__before", "label": a.label, "step_text": a.text},
                {"name": "__after", "label": b.label, "step_text": b.text}]}),
        ])?;
        if pair.bodies.len() != 2
            || !pair.bodies.contains_key("__before")
            || !pair.bodies.contains_key("__after")
        {
            return Err(DIFFERENT.into());
        }
        Ok(pair)
    }

    fn grouped_piece(
        &mut self,
        mut snapshot: Snapshot,
        ignored: &str,
    ) -> Result<Option<Piece>, String> {
        let mut names: Vec<String> = snapshot
            .bodies
            .keys()
            .filter(|name| name.as_str() != ignored)
            .cloned()
            .collect();
        if names.is_empty() {
            return Ok(None);
        }
        let first = names.remove(0);
        if !names.is_empty() {
            snapshot = self.measured(
                vec![cmd(
                    "solid.combine",
                    json!({"target": first,
                "tools": names, "operation": "join", "keep_tools": false, "touching": "one_body"}),
                )],
                Some(&snapshot.file),
            )?;
        }
        self.export(&snapshot, &first).map(Some)
    }

    fn clip(
        &mut self,
        pair: &Snapshot,
        target: &str,
        tool: &str,
        operation: &str,
        boxes: &[Box3],
    ) -> Result<Vec<Piece>, String> {
        let mut pieces = Vec::new();
        if operation == "cut" {
            let snapshot = self.measured(
                vec![cmd(
                    "solid.combine",
                    json!({"target": target, "tools": [tool],
                "operation": "cut", "keep_tools": true}),
                )],
                Some(&pair.file),
            )?;
            pieces.extend(self.grouped_piece(snapshot, tool)?);
        } else {
            for bounds in boxes {
                let commands = vec![
                    cmd(
                        "solid.box",
                        json!({"length": bounds.max[0] - bounds.min[0],
                    "width": bounds.max[1] - bounds.min[1], "height": bounds.max[2] - bounds.min[2],
                    "corner": bounds.min, "operation": "new", "body_name": "__box"}),
                    ),
                    cmd(
                        "solid.combine",
                        json!({"target": target, "tools": ["__box"], "operation": "intersect", "keep_tools": false}),
                    ),
                ];
                let snapshot = self.measured(commands, Some(&pair.file))?;
                pieces.extend(self.grouped_piece(snapshot, tool)?);
            }
        }
        Ok(pieces)
    }

    fn face_boxes(&mut self, pair: &Snapshot) -> Result<Vec<Box3>, String> {
        let result = self.run(
            &[
                cmd("model.faces", json!({"body": "__before"})),
                cmd("model.faces", json!({"body": "__after"})),
            ],
            Some(&pair.file),
            None,
        )?;
        let a = result[0]["faces"].as_array().ok_or(DIFFERENT)?;
        let b = result[1]["faces"].as_array().ok_or(DIFFERENT)?;
        let (a, b) = unmatched(a, b);
        let mut boxes = Vec::new();
        for (body, faces) in [("__before", a), ("__after", b)] {
            for face in faces {
                let point = face["point"]
                    .as_array()
                    .filter(|point| point.len() == 3)
                    .ok_or(NO_BOXES)?;
                let snapshot = self.measured(
                    vec![cmd(
                        "surface.offset",
                        json!({"body": body,
                    "faces": [point], "distance": 0, "chain": false, "body_name": "__face"}),
                    )],
                    Some(&pair.file),
                )?;
                let mut bounds = None;
                for (_, shape) in snapshot
                    .bodies
                    .iter()
                    .filter(|(name, _)| !pair.bodies.contains_key(*name))
                {
                    let one = Box3::of(shape).ok_or(NO_BOXES)?;
                    bounds = Some(bounds.map_or(one, |bounds: Box3| bounds.union(one)));
                }
                boxes.push(bounds.ok_or(NO_BOXES)?);
            }
        }
        Ok(boxes)
    }

    fn cut_count(
        &mut self,
        before: &Snapshot,
        body: &str,
        removed: &[Piece],
    ) -> Result<usize, String> {
        if removed.is_empty() {
            return Ok(1);
        }
        let original = self.export(before, body)?;
        let mut shapes =
            vec![json!({"name": "__target", "label": original.label, "step_text": original.text})];
        let mut tools = Vec::new();
        for (at, piece) in removed.iter().enumerate() {
            let name = format!("__tool{at}");
            shapes.push(json!({"name": name, "label": piece.label, "step_text": piece.text}));
            tools.push(name);
        }
        let input = self.build(&[json!({"kind": "base_step", "name": "Fixed pieces", "fixed": true, "step_bodies": shapes})])?;
        let cut = self.measured(
            vec![cmd(
                "solid.combine",
                json!({"target": "__target", "tools": tools,
            "operation": "cut", "keep_tools": false}),
            )],
            Some(&input.file),
        )?;
        Ok(cut.bodies.len())
    }
}

impl Builder for Engine<'_> {
    fn build(&mut self, timeline: &[Value]) -> Result<Snapshot, String> {
        let mut model = self.part.clone();
        model["timeline"] = json!(timeline);
        let mut emitted = solidcraft_emit::emit(&model)?;
        // The emitter can omit an ordinary refused step and still return a script. Such a script
        // never proves a fixed version, even if a later stored piece would hide the omission.
        if !emitted.stored.is_empty()
            || emitted
                .warnings
                .iter()
                .any(|warning| !warning.ends_with(": suppressed, skipped"))
        {
            return Err(emitted.warnings.join("; "));
        }
        let script = self.name("json");
        let path = self.folder.path().join(&script);
        crate::write_script(&mut emitted, &path)?;
        if let Some(why) = runs::too_many(&emitted.script) {
            return Err(why);
        }
        // A color, a cosmetic thread, or a constraint that SolidCraft refuses decides no shape.
        let mut failed = BTreeSet::new();
        loop {
            self.stopped = None;
            let why = match self.measured(validate::building_commands(&path), None) {
                Ok(built) => return Ok(built),
                Err(why) => why,
            };
            let Some((step, problem)) = self.stopped.take() else {
                return Err(why);
            };
            if crate::drop_label(&mut emitted.script, step, &problem, &mut failed).is_none() {
                return Err(why);
            }
            crate::write_commands(&emitted.script, &path)?;
        }
    }

    fn proven(
        &mut self,
        timeline: &[Value],
        bodies: &Value,
        shapes: Option<&Value>,
    ) -> Result<Vec<Value>, Lost> {
        // Its rounds have their own limits, so they don't count against the time for the pieces.
        let began = Instant::now();
        let came = trials::steps_before(self.home, self.key, timeline, bodies, shapes, self.cli);
        self.deadline += began.elapsed();
        came.map_err(|said| {
            let refused = list(&said, "refused").to_vec();
            let step = refused.iter().find(|step| step["name"].is_string());
            let why = step.or(refused.last()).unwrap_or(&said)["why"]
                .as_str()
                .unwrap_or("it gave no reason");
            let why = match step.and_then(|step| step["name"].as_str()) {
                Some(name) => format!("SolidCraft refused {name}: {why}"),
                None => why.to_string(),
            };
            Lost {
                why,
                refused,
                steps: true,
            }
        })
    }

    fn pieces(
        &mut self,
        before: &Snapshot,
        after: &Snapshot,
        body: &str,
        method: Method,
    ) -> Result<Pieces, String> {
        let pair = self.pair(before, after, body)?;
        let boxes = match method {
            Method::Thin => Vec::new(),
            Method::Boxes(margin) => {
                let a = Box3::of(&pair.bodies["__before"]).ok_or(NO_BOXES)?;
                let b = Box3::of(&pair.bodies["__after"]).ok_or(NO_BOXES)?;
                local_boxes(self.face_boxes(&pair)?, margin, &[a, b]).ok_or(NO_BOXES)?
            }
        };
        let operation = if method == Method::Thin {
            "cut"
        } else {
            "intersect"
        };
        let removed = self.clip(&pair, "__before", "__after", operation, &boxes)?;
        let added = self.clip(&pair, "__after", "__before", operation, &boxes)?;
        let left = self.cut_count(before, body, &removed)?;
        Ok(Pieces {
            removed,
            added,
            left,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn block(name: &str) -> Value {
        json!({"name": name, "volume_mm3": 1000, "area_mm2": 600, "faces": 6,
            "center_of_mass": [5, 5, 5], "bbox": {"min": [0, 0, 0], "max": [10, 10, 10]}})
    }

    fn pocket() -> Value {
        // A centered 2 by 2 pocket, 2 deep, in a 10 mm block.
        json!({"name": "Block", "volume_mm3": 992, "area_mm2": 616, "faces": 11,
            "center_of_mass": [5, 5, 4928.0 / 992.0],
            "bbox": {"min": [0, 0, 0], "max": [10, 10, 10]}})
    }

    fn shape(body: &Value) -> Value {
        json!({"name": body["name"], "step_text": body.to_string()})
    }

    fn change(name: &str, bodies: &[Value]) -> Value {
        json!({"kind": "fixed_change", "id": name, "name": name, "suppressed": false, "before": [{"name": "Block"}],
            "reason": "the edge could not be rounded", "step_bodies": bodies.iter().map(shape).collect::<Vec<_>>()})
    }

    fn part() -> Value {
        let raise = json!({"kind": "extrude", "name": "Raise", "after": block("Block")});
        let round = change("Fillet1", &[pocket()]);
        json!({"source": {"document": "Part"}, "timeline": [{"kind": "base_step", "name": "Start"}],
            "stored": {"kind": "base_step", "name": "Finished"},
            "other": [{"timeline": [], "warnings": []}], "warnings": [],
            "fixed": {"timeline": [raise, round], "warnings": []}})
    }

    /// A stand-in for the geometry runner. The stored text is made-up body measurements; a join
    /// installs them. A bad cut can deliberately give the wrong result without stopping.
    struct Built {
        tried: Vec<Method>,
        thin_stops: bool,
        thin_wrong: bool,
        boxes_stop: bool,
        ordinary_stops: bool,
        /// The step with which the part has another shape than Fusion's.
        spoiled_by: &'static str,
        left: usize,
    }

    impl Default for Built {
        fn default() -> Self {
            Self {
                tried: Vec::new(),
                thin_stops: false,
                thin_wrong: false,
                boxes_stop: false,
                ordinary_stops: false,
                spoiled_by: "",
                left: 1,
            }
        }
    }

    /// [`rewrite`] for the only version of the part.
    fn rewritten(document: &Value, built: &mut impl Builder) -> Result<Value, String> {
        rewrite(document, &document["fixed"], built, &mut Vec::new())
    }

    impl Builder for Built {
        fn proven(
            &mut self,
            timeline: &[Value],
            _: &Value,
            _: Option<&Value>,
        ) -> Result<Vec<Value>, Lost> {
            let raised = |row: &Value| row["kind"] == "extrude" && row["name"] == "Raise";
            if self.ordinary_stops && timeline.iter().any(raised) {
                return Err(Lost {
                    why: "Raise: refused".into(),
                    refused: vec![json!({"step": "t2", "name": "Raise", "why": "refused"})],
                    steps: true,
                });
            }
            if timeline
                .iter()
                .any(|row| versions::is_step(row) && row["name"] == self.spoiled_by)
            {
                return Err(Lost {
                    why: "its steps give another shape".into(),
                    refused: vec![json!({"why": "its steps give another shape"})],
                    steps: true,
                });
            }
            Ok(timeline.to_vec())
        }

        fn build(&mut self, timeline: &[Value]) -> Result<Snapshot, String> {
            let mut bodies = BTreeMap::new();
            for row in timeline {
                if row["suppressed"] == true {
                    continue;
                }
                match row["kind"].as_str() {
                    Some("extrude") => {
                        let body = row["after"].clone();
                        bodies.insert(body["name"].as_str().unwrap().to_string(), body);
                    }
                    Some("base_step") => {
                        for shape in list(row, "step_bodies") {
                            let body: Value =
                                serde_json::from_str(shape["step_text"].as_str().unwrap()).unwrap();
                            bodies.insert(shape["name"].as_str().unwrap().to_string(), body);
                        }
                    }
                    Some("combine") => {
                        let target = row["target"].as_str().unwrap();
                        for tool in list(row, "tools") {
                            let body = bodies.remove(tool.as_str().unwrap()).unwrap();
                            if row["operation"] == "join" {
                                bodies.insert(target.to_string(), body);
                            }
                        }
                    }
                    Some("remove") => {
                        for body in list(row, "bodies") {
                            bodies.remove(body.as_str().unwrap());
                        }
                    }
                    _ => {}
                }
            }
            Ok(Snapshot {
                file: String::new(),
                bodies,
            })
        }

        fn pieces(
            &mut self,
            _: &Snapshot,
            after: &Snapshot,
            body: &str,
            method: Method,
        ) -> Result<Pieces, String> {
            self.tried.push(method);
            match method {
                Method::Thin if self.thin_stops => return Err("thin stopped".into()),
                Method::Boxes(_) if self.boxes_stop => return Err("boxes stopped".into()),
                _ => {}
            }
            let desired = if method == Method::Thin && self.thin_wrong {
                block(body)
            } else {
                after.bodies[body].clone()
            };
            let piece = Piece {
                text: desired.to_string(),
                label: body.into(),
            };
            Ok(Pieces {
                removed: vec![piece.clone()],
                added: vec![piece],
                left: self.left,
            })
        }
    }

    #[test]
    fn thin_keeps_the_earlier_editable_step_and_writes_cut_before_join() {
        let mut built = Built::default();
        let version = rewritten(&part(), &mut built).unwrap();
        assert_eq!(built.tried, [Method::Thin]);
        let rows = list(&version, "timeline");
        assert_eq!(rows[0]["name"], "Raise");
        let operations: Vec<_> = rows
            .iter()
            .filter(|row| row["kind"] == "combine")
            .map(|row| row["operation"].as_str().unwrap())
            .collect();
        assert_eq!(operations, ["cut", "join"]);
        assert!(rows[1..]
            .iter()
            .all(|row| row["name"].as_str().unwrap().starts_with("Fillet1 (fixed,")));
        assert!(version["warnings"][0]
            .as_str()
            .unwrap()
            .contains("Part/Fillet1: kept as a fixed change:"));
        assert!(same_bodies(
            &built.build(rows).unwrap(),
            &Snapshot {
                file: String::new(),
                bodies: BTreeMap::from([("Block".into(), pocket())])
            }
        ));
    }

    #[test]
    fn a_stopped_or_wrong_thin_cut_tries_boxes() {
        for wrong in [false, true] {
            let mut built = Built {
                thin_stops: !wrong,
                thin_wrong: wrong,
                ..Built::default()
            };
            rewritten(&part(), &mut built).unwrap();
            assert_eq!(built.tried, [Method::Thin, Method::Boxes(0.237)]);
        }
        let mut methods = Vec::new();
        let chosen = first_exact(|method| {
            methods.push(method);
            if method == Method::Boxes(1.37) {
                Ok(method)
            } else {
                Err("refused".into())
            }
        })
        .unwrap();
        assert_eq!(chosen, Method::Boxes(1.37));
        assert_eq!(
            methods,
            [
                Method::Thin,
                Method::Boxes(0.237),
                Method::Boxes(0.613),
                Method::Boxes(1.37)
            ]
        );
    }

    #[test]
    fn neither_way_works_so_the_current_part_and_other_versions_stay() {
        let mut document = part();
        let original = document.clone();
        let mut built = Built {
            thin_stops: true,
            boxes_stop: true,
            ..Built::default()
        };
        let result = rewritten(&document, &mut built);
        assert!(result.is_err());
        install(&mut document, vec![result]);
        for key in ["timeline", "stored", "other"] {
            assert_eq!(document[key], original[key]);
        }
        assert!(document.get("fixed").is_none());
        assert!(document["warnings"][0]
            .as_str()
            .unwrap()
            .contains("Fillet1: boxes stopped"));
    }

    #[test]
    fn an_ordinary_refusal_names_the_step_and_drops_the_candidate() {
        let mut built = Built {
            ordinary_stops: true,
            ..Built::default()
        };
        assert!(rewritten(&part(), &mut built)
            .unwrap_err()
            .contains("Raise: refused"));
        assert!(built.tried.is_empty());
    }

    /// A part that was read again: three editable steps, a fixed change, and what Fusion has after each step.
    fn read_again() -> Value {
        let step = |id: &str, name: &str| json!({"kind": "extrude", "id": id, "name": name, "after": block("Block")});
        let after = |id: &str, body: &Value| json!({"kind": "base_step", "id": id, "name": id, "suppressed": false, "step_bodies": [shape(body)]});
        let mut document = part();
        let mut last = change("Fillet1", &[pocket()]);
        last["id"] = json!("t4_fixed");
        document["fixed"] = json!({"warnings": [], "timeline": [
                step("t1", "Base"), {"kind": "sketch", "id": "t2_profile", "name": "Sketch1"},
                step("t2", "Raise"), step("t3", "Grow"), last],
            "step_shapes": [after("t1_fixed", &block("Block")), after("t2_fixed", &pocket()),
                after("t3_fixed", &block("Block"))]});
        document
    }

    fn names_and_changes(version: &Value) -> (Vec<&str>, Vec<(&str, &str)>) {
        (
            list(version, "timeline")
                .iter()
                .filter(|row| versions::is_step(row))
                .filter_map(|row| row["name"].as_str())
                .collect(),
            list(version, "timeline")
                .iter()
                .filter_map(|row| {
                    let change = &row["fixed_change"];
                    Some((change["name"].as_str()?, change["reason"].as_str()?))
                })
                .collect(),
        )
    }

    #[test]
    fn a_step_that_solidcraft_refuses_becomes_a_fixed_change_without_another_reading() {
        let document = read_again();
        let mut built = Built {
            ordinary_stops: true,
            ..Built::default()
        };
        let mut refused = Vec::new();
        let version = rewrite(&document, &document["fixed"], &mut built, &mut refused).unwrap();
        let (steps, changes) = names_and_changes(&version);
        assert_eq!(steps, ["Base", "Grow"]);
        assert_eq!(
            changes,
            [
                ("Raise", "SolidCraft refused it: refused"),
                ("Fillet1", "the edge could not be rounded")
            ]
        );
        // The sketch of the step stays, and nothing has to be asked again.
        assert!(list(&version, "timeline")
            .iter()
            .any(|row| row["name"] == "Sketch1"));
        assert!(refused.is_empty());
        assert!(version.get("step_shapes").is_none());
    }

    #[test]
    fn the_first_step_that_gives_another_shape_becomes_a_fixed_change() {
        for wrong in ["Base", "Raise", "Grow"] {
            let document = read_again();
            let mut built = Built {
                spoiled_by: wrong,
                ..Built::default()
            };
            let version = rewritten(&document, &mut built).unwrap();
            let (steps, changes) = names_and_changes(&version);
            assert_eq!(steps.len(), 2, "{wrong}");
            assert!(!steps.contains(&wrong), "{wrong}");
            assert_eq!(
                changes[0],
                (wrong, "SolidCraft gives another shape with it than Fusion")
            );
        }
    }

    #[test]
    fn a_refused_step_without_the_bodies_around_it_is_still_asked_for() {
        let mut document = read_again();
        document["fixed"]["step_shapes"]
            .as_array_mut()
            .unwrap()
            .remove(1);
        let mut built = Built {
            ordinary_stops: true,
            ..Built::default()
        };
        let mut refused = Vec::new();
        let version = rewrite(&document, &document["fixed"], &mut built, &mut refused);
        assert_eq!(refused[0]["name"], "Raise");
        // No step is left before the only change that could be kept.
        assert!(version.is_err());
    }

    #[test]
    fn a_part_begins_behind_a_change_whose_earlier_steps_are_refused() {
        let mut document = part();
        let mut later = change("Fillet2", &[pocket()]);
        later["id"] = json!("t5");
        let plane = |id: &str| json!({"kind": "construction_plane", "id": id, "name": id});
        let sketch =
            |id: &str, plane: &str| json!({"kind": "sketch", "id": id, "name": id, "plane": plane});
        let rows = document["fixed"]["timeline"].as_array_mut().unwrap();
        rows.splice(
            0..0,
            [
                plane("p1"),
                plane("p2"),
                sketch("s1", "p1"),
                sketch("s2", "p2"),
            ],
        );
        rows.push(json!({"kind": "sweep", "id": "t4", "name": "Sweep1", "sketch": "s1"}));
        rows.push(later);
        document["fixed"]["tries"] = json!([]);
        let mut built = Built {
            ordinary_stops: true,
            ..Built::default()
        };
        let mut refused = Vec::new();
        let version = rewrite(&document, &document["fixed"], &mut built, &mut refused).unwrap();
        let rows = list(&version, "timeline");
        let names: Vec<_> = rows[..4]
            .iter()
            .map(|row| row["name"].as_str().unwrap())
            .collect();
        assert_eq!(names, ["p1", "s1", "Fillet1 start", "Sweep1"]);
        assert_eq!(count(&version), 1);
        assert_eq!(refused[0]["name"], "Raise");
        let said = list(&version, "warnings")[0].as_str().unwrap();
        assert!(
            said.contains("Part/Fillet1: the steps before it couldn't be kept"),
            "{said}"
        );
    }

    #[test]
    fn steps_that_nothing_proves_are_not_kept_before_a_fixed_change() {
        let mut document = part();
        document["fixed"]["tries"] = json!(["Raise"]);
        assert!(rewritten(&document, &mut Built::default())
            .unwrap_err()
            .contains("nothing proves the steps"));
        document["fixed"]["timeline"][1]["before_shapes"] = json!([shape(&block("Block"))]);
        assert!(rewritten(&document, &mut Built::default()).is_ok());
        document["fixed"]["timeline"][1]
            .as_object_mut()
            .unwrap()
            .remove("before");
        assert!(rewritten(&document, &mut Built::default()).is_err());
    }

    #[test]
    fn fixed_steps_count_once_and_generated_rows_are_never_editable() {
        let mut document = part();
        let mut row = document["fixed"]["timeline"][1].clone();
        row["id"] = json!("t4");
        row["name"] = json!("Fillet2");
        document["fixed"]["timeline"]
            .as_array_mut()
            .unwrap()
            .push(row);
        let version = rewritten(&document, &mut Built::default()).unwrap();
        assert_eq!(count(&version), 2);
        assert_eq!(
            list(&version, "timeline")
                .iter()
                .filter(|row| versions::is_step(row))
                .count(),
            1
        );
        assert_eq!(list(&version, "warnings").len(), 2);
        assert!(!versions::is_step(&change("Fillet1", &[])));
        document["fixed"]["timeline"] = json!((0..17)
            .map(|at| change(&format!("Fillet{at}"), &[]))
            .collect::<Vec<_>>());
        assert!(rewritten(&document, &mut Built::default())
            .unwrap_err()
            .contains("at most 16"));
    }

    #[test]
    fn a_removed_body_stays_removed_including_the_last_body() {
        let mut document = part();
        document["fixed"]["timeline"][1] = change("Remove1", &[]);
        let mut built = Built::default();
        let version = rewritten(&document, &mut built).unwrap();
        assert_eq!(list(&version, "timeline")[1]["kind"], "remove");
        assert!(built
            .build(list(&version, "timeline"))
            .unwrap()
            .bodies
            .is_empty());
        assert_eq!(count(&version), 1);
        assert!(built.tried.is_empty());
    }

    #[test]
    fn a_new_body_is_joined_on_without_replacing_the_existing_one() {
        let mut document = part();
        document["fixed"]["timeline"][1] = change("Add1", &[block("Block"), block("Pin")]);
        let mut built = Built::default();
        let version = rewritten(&document, &mut built).unwrap();
        let bodies = built.build(list(&version, "timeline")).unwrap().bodies;
        assert_eq!(bodies.len(), 2);
        assert_eq!(bodies["Block"], block("Block"));
        assert_eq!(bodies["Pin"], block("Pin"));
        assert!(built.tried.is_empty());
    }

    #[test]
    fn cut_piece_counts_and_names_survive_split_results() {
        let mut built = Built {
            left: 3,
            ..Built::default()
        };
        let version = rewritten(&part(), &mut built).unwrap();
        let cut = list(&version, "timeline")
            .iter()
            .find(|row| row["operation"] == "cut")
            .unwrap();
        assert_eq!(cut["lump_count"], 3);
        let mut names = Names::new(&json!({"body": "__fixed_1", "later": "Fillet1 (fixed, cut)"}));
        assert_eq!(names.take(), "__fixed_2");
        assert_eq!(
            names.row(&change("Fillet1", &[]), "combine", "cut")["name"],
            "Fillet1 (fixed, cut) 2"
        );
    }

    #[test]
    fn comparisons_follow_names_and_refuse_wrong_faces_or_positions() {
        let a = block("Block");
        let mut b = a.clone();
        assert!(validate::same_solid(&a, &b));
        b["faces"] = json!(7);
        assert!(!validate::same_solid(&a, &b));
        b = a.clone();
        b["center_of_mass"] = json!([6, 5, 5]);
        assert!(!validate::same_solid(&a, &b));
        b = a.clone();
        b["bbox"]["min"] = json!([1, 0, 0]);
        assert!(!validate::same_solid(&a, &b));
        let first = Snapshot {
            file: String::new(),
            bodies: BTreeMap::from([("Block".into(), a.clone()), ("Pin".into(), block("Pin"))]),
        };
        let second = Snapshot {
            file: String::new(),
            bodies: BTreeMap::from([("Pin".into(), block("Pin")), ("Block".into(), a)]),
        };
        assert!(same_bodies(&first, &second));
        let renamed = Snapshot {
            file: String::new(),
            bodies: BTreeMap::from([
                ("Other".into(), block("Block")),
                ("Pin".into(), block("Pin")),
            ]),
        };
        assert!(!same_bodies(&first, &renamed));
    }

    #[test]
    fn boxes_are_merged_again_when_the_union_reaches_another_box() {
        let box_at = |min, max| Box3 { min, max };
        let a = box_at([0.0, 0.0, 0.0], [2.0, 1.0, 1.0]);
        let b = box_at([1.0, 1.0, 0.0], [2.0, 3.0, 1.0]);
        let c = box_at([0.0, 2.0, 0.0], [0.5, 3.0, 1.0]);
        assert!(!a.meets(c) && !b.meets(c));
        let joined = merged(vec![c, a, b]);
        assert_eq!(joined, [box_at([0.0, 0.0, 0.0], [2.0, 3.0, 1.0])]);
        assert!(joined[0].grown(0.237).covers(joined[0]));
        assert!(!joined[0].covers(Box3::of(&block("Block")).unwrap()));
        let whole = Box3::of(&block("Block")).unwrap();
        assert!(local_boxes(Vec::new(), 0.237, &[whole]).is_none());
        assert!(local_boxes(vec![whole], 0.237, &[whole]).is_none());
        let local = box_at([0.0, 0.0, 0.0], [2.0, 2.0, 10.0]);
        assert!(local_boxes(vec![local], 0.237, &[whole]).is_some());
    }

    #[test]
    fn face_matching_ignores_names_and_order_but_matches_each_face_only_once() {
        let face = |x| {
            json!({"name": "face", "surface_type": "plane", "area": 100,
            "centroid": [x, 5, 5], "plane_normal": [1, 0, 0]})
        };
        let a = [face(0), face(10), face(10)];
        let mut same = face(10);
        same["name"] = json!("another name");
        let b = [same, face(0), face(5)];
        let (missing, added) = unmatched(&a, &b);
        assert_eq!(missing, [&a[2]]);
        assert_eq!(added, [&b[2]]);
        assert!(!same_face(&json!({}), &json!({})));
        let spline = json!({"surface_type": "spline", "area": 100, "centroid": [5, 5, 5]});
        assert!(!same_face(&spline, &spline));
    }

    #[test]
    fn trimmed_planes_and_cylinders_still_match_their_supporting_surfaces() {
        let plane = json!({"surface_type": "plane", "area": 100,
            "centroid": [0, 5, 5], "plane_normal": [-1, 0, 0]});
        let mut trimmed = plane.clone();
        trimmed["area"] = json!(80);
        trimmed["centroid"] = json!([0, 6, 5]);
        assert!(same_face(&plane, &trimmed));
        trimmed["centroid"][0] = json!(1);
        assert!(!same_face(&plane, &trimmed));
        let cylinder = json!({"surface_type": "cylinder", "cylinder": {
            "origin": [2, 2, 0], "axis": [0, 0, 1], "radius": 2}});
        let mut trimmed = cylinder.clone();
        trimmed["cylinder"]["origin"] = json!([2, 2, 10]);
        trimmed["cylinder"]["axis"] = json!([0, 0, -1]);
        assert!(same_face(&cylinder, &trimmed));
        trimmed["cylinder"]["origin"][0] = json!(3);
        assert!(!same_face(&cylinder, &trimmed));
        assert!(!same_face(&plane, &cylinder));
    }

    #[test]
    fn a_stored_start_and_suppressed_changes_do_not_count_as_editable_or_fixed() {
        let mut document = part();
        document["fixed"]["timeline"][0] = json!({"kind": "base_step", "name": "Start",
            "step_bodies": [shape(&block("Block"))]});
        let mut suppressed = change("Fillet2", &[pocket()]);
        suppressed["suppressed"] = json!(true);
        document["fixed"]["timeline"]
            .as_array_mut()
            .unwrap()
            .push(suppressed);
        let version = rewritten(&document, &mut Built::default()).unwrap();
        assert_eq!(count(&version), 1);
        assert!(!list(&version, "timeline").iter().any(versions::is_step));
    }

    /// Optional geometry coverage: both shapes are made here from round dimensions.
    #[test]
    fn a_block_with_a_pocket_and_a_rounded_edge_rebuilds_in_solidcraft() {
        let Ok(cli) = std::env::var("SOLIDCRAFT_CLI") else {
            eprintln!("SOLIDCRAFT_CLI is not set; skipping");
            return;
        };
        let cli = crate::alone::from_anywhere(&cli);
        let mut document: Value =
            serde_json::from_str(include_str!("../../../tests/models/box_fillet.json")).unwrap();
        // Keep one rounded vertical edge, with a 2 mm radius.
        document["timeline"][2]["edge_sets"][0]["radius_mm"] = json!(2);
        document["timeline"][2]["edge_sets"][0]["edges"] = json!([{"point": [0, 0, 5]}]);
        document["timeline"][1]["body_name"] = json!("Body1");
        let names = solidcraft_emit::parameter_names(&document);
        let home = trials::home_of(&document, &names, solidcraft_emit::SINGLE_PART);
        let mut engine = Engine::new(&home, &names, solidcraft_emit::SINGLE_PART, &cli).unwrap();
        let original = list(&document, "timeline")[..2].to_vec();
        let before = engine.build(&original).unwrap();
        let block = &before.bodies["Body1"];
        let numbers = json!([{"name": "Body1", "volume_mm3": block["volume_mm3"],
            "area_mm2": block["area_mm2"], "center_of_mass_mm": block["center_of_mass"],
            "bounds_mm": [block["bbox"]["min"], block["bbox"]["max"]]}]);
        let shapes = json!([{"name": "Body1", "label": "Body1",
            "step_text": engine.export(&before, "Body1").unwrap().text}]);
        // The steps before a change are held against Fusion's numbers and shapes there.
        assert!(engine.proven(&original, &numbers, Some(&shapes)).is_ok());
        let mut other = numbers.clone();
        other[0]["volume_mm3"] = json!(block["volume_mm3"].as_f64().unwrap() * 1.01);
        assert!(engine.proven(&original, &other, None).is_err());
        let rounded = engine.build(list(&document, "timeline")).unwrap();
        let pocketed = engine
            .measured(
                vec![cmd(
                    "solid.box",
                    json!({"length": 10, "width": 10,
            "height": 2, "corner": [15, 10, 8], "operation": "cut", "targets": ["Body1"]}),
                )],
                Some(&before.file),
            )
            .unwrap();
        for after in [rounded, pocketed] {
            let stored = engine.export(&after, "Body1").unwrap();
            let mut timeline = original.clone();
            timeline.push(
                json!({"kind": "fixed_change", "id": "t3", "name": "Change1",
                "reason": "this step was refused", "before": numbers, "step_bodies": [
                    {"name": "Body1", "label": stored.label, "step_text": stored.text}]}),
            );
            document["fixed"] = json!({"timeline": timeline, "warnings": []});
            let version = rewritten(&document, &mut engine).unwrap();
            let rebuilt = engine.build(list(&version, "timeline")).unwrap();
            assert!(same_bodies(&after, &rebuilt));
            assert_eq!(count(&version), 1);
            // Exercise face copying and merging independently, even if THIN already worked.
            let pieces = engine
                .pieces(&before, &after, "Body1", Method::Boxes(0.237))
                .unwrap();
            let mut rows = original.clone();
            rows.extend(replacement(
                &mut Names::new(&document),
                &document["fixed"]["timeline"][2],
                "Body1",
                pieces,
            ));
            assert!(same_bodies(&after, &engine.build(&rows).unwrap()));
        }
    }
}
