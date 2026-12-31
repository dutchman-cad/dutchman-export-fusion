//! The Dutchman cad-exporter module program for Fusion.
//!
//! Subcommands: `info`, `install-addin`, `open-docs`, `emit`, `validate`, `complete`.

mod alone;
mod edge_bodies;
mod fixed;
mod imports;
mod install;
mod kept;
mod overlay;
mod runs;
mod surfaces;
mod trials;
mod try_log;
mod validate;
mod versions;

use clap::{Parser, Subcommand};
use serde_json::{json, Value};
use solidcraft_emit::{part_name, Emitted, SINGLE_PART};
use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};
use versions::{Turn, Versions};

const HOMEPAGE: &str = "https://github.com/dutchman-cad/dutchman-export-fusion";

#[derive(Parser)]
#[command(
    name = "dutchman-export-fusion",
    version,
    about = "Export a Fusion timeline to a SolidCraft command script"
)]
struct Cli {
    #[command(subcommand)]
    command: Cmd,
}

#[derive(Subcommand)]
enum Cmd {
    /// Print what this module is (Dutchman reads this).
    Info {
        #[arg(long)]
        json: bool,
    },
    /// Copy the Fusion add-in into Fusion's AddIns folder.
    InstallAddin {
        /// Use this folder as the AddIns folder instead of Fusion's own.
        #[arg(long)]
        app_dir: Option<PathBuf>,
        #[arg(long)]
        json: bool,
    },
    /// Open the project homepage.
    OpenDocs,
    /// Turn a model file into a SolidCraft command script.
    Emit {
        model: PathBuf,
        #[arg(short = 'o', long = "output")]
        output: PathBuf,
        /// Use the stored shape for these parts instead of their steps. Give document keys,
        /// as `validate` lists them under "parts" ("part" for a model that is not an
        /// assembly), or part names that only one part has. Keys always work; a name with a
        /// comma in it has to be given as its key.
        #[arg(long, value_name = "PART", value_delimiter = ',')]
        stored: Vec<String>,
        /// Compare each part with Fusion in this SolidCraft, as `complete` does, and leave out
        /// stored surface bodies that it can't read.
        #[arg(long)]
        solidcraft_cli: Option<PathBuf>,
        /// Save the design that was compared here, for the add-in to take.
        #[arg(long, value_name = "DESIGN")]
        keep_design: Option<PathBuf>,
    },
    /// Emit, validate, and switch wrong parts to their stored shape until every body
    /// matches or nothing changes. Exits with 1 when bodies still differ, and with 3 when
    /// nothing could be compared.
    Complete {
        model: PathBuf,
        #[arg(short = 'o', long = "output")]
        output: PathBuf,
        /// Path to solidcraft-cli (default: $SOLIDCRAFT_CLI, then PATH).
        #[arg(long)]
        solidcraft_cli: Option<PathBuf>,
        /// Save the design that was compared here, for the add-in to take.
        #[arg(long, value_name = "DESIGN")]
        keep_design: Option<PathBuf>,
    },
    /// Build a script in SolidCraft and compare each body with the model.
    Validate {
        model: PathBuf,
        script: PathBuf,
        /// Path to solidcraft-cli (default: $SOLIDCRAFT_CLI, then PATH).
        #[arg(long)]
        solidcraft_cli: Option<PathBuf>,
    },
}

fn info() -> Value {
    json!({
        "schema": "dutchman.module-info/1",
        "name": "export-fusion",
        "kind": "cad-exporter",
        "interface": 1,
        "version": env!("CARGO_PKG_VERSION"),
        "app": "fusion",
        "title": "Fusion exporter",
        "author": "Dutchman contributors",
        "homepage": HOMEPAGE,
        "license": "Apache-2.0",
    })
}

fn read_json(path: &Path) -> Result<Value, String> {
    let text = std::fs::read_to_string(path)
        .map_err(|e| format!("cannot read {}: {e}", path.display()))?;
    serde_json::from_str(&text).map_err(|e| format!("{} is not valid JSON: {e}", path.display()))
}

// Sidecars belong to the output, never to a temporary extraction directory.
// Numeric names avoid treating Fusion feature/body names as filesystem paths.

fn run_emit(
    model_path: &Path,
    output: &Path,
    stored: &[String],
    cli: Option<&Path>,
    keep: Option<&Path>,
) -> Result<(), String> {
    let mut model = read_json(model_path)?;
    let mut forced = BTreeMap::new();
    for selector in stored {
        forced.insert(
            solidcraft_emit::resolve_part(&model, selector)?,
            "asked for with --stored".to_string(),
        );
    }
    if cli.is_some() {
        // With a SolidCraft at hand, the parts are compared as `complete` does.
        let (_, text) = run_complete(model_path, output, cli, forced, keep)?;
        print!("{text}");
        return Ok(());
    }
    let keys: Vec<String> = solidcraft_emit::parts(&model)
        .into_iter()
        .map(|(key, _)| key.into())
        .collect();
    for key in keys {
        if let Some(part) = document_mut(&mut model, &key) {
            try_log::prepare(part);
        }
    }
    let mut versions = Versions::default();
    let mut emitted = emit_parts(
        &model,
        &mut versions,
        &BTreeMap::new(),
        &BTreeSet::new(),
        &forced,
        None,
    )?;
    let report = validate::not_run("no SolidCraft to check with");
    versions.finish_tries(&mut model, &emitted, &report.json, &forced);
    model = versions.applied(&model);
    try_log::complete(&mut model, &emitted, &report.json, &versions);
    let check = check_of(&model, &emitted, &report.json, &forced, &versions, None);
    let has_tries = !try_log::collect(&model).is_empty();
    if let Some(check) = check {
        model[CHECK] = check;
    }
    write_script(&mut emitted, output)?;
    save_notes(
        model_path,
        &mut model,
        &emitted,
        versions.any_in_use() || has_tries,
    )?;
    // Not saved in the model: a later check would leave it standing there.
    if has_steps(&model, &emitted) {
        eprintln!("warning: {NOT_CHECKED}, because no SolidCraft was given.");
    }
    Ok(())
}

/// Write the script and the files it reads; gives the paths of those files.
fn write_script(emitted: &mut Emitted, output: &Path) -> Result<Vec<PathBuf>, String> {
    if let Some(commands) = emitted.script["commands"].as_array_mut() {
        edge_bodies::name(commands, &emitted.single_body_parts);
    }
    // The add-in builds the script too, also one that wasn't checked.
    if let Some(why) = runs::too_many(&emitted.script) {
        emitted.script[runs::NOT_BUILT] = json!(why);
    }
    let parent = output.parent().unwrap_or_else(|| Path::new("."));
    let stem = output
        .file_name()
        .and_then(|s| s.to_str())
        .ok_or("output filename is not UTF-8")?;
    let mut written = Vec::new();
    for sidecar in &emitted.sidecars {
        let relative = format!("{stem}.{}", sidecar.path);
        let commands = emitted.script["commands"]
            .as_array_mut()
            .ok_or("the emitted script has no command list")?;
        for command in commands {
            if matches!(
                command["command"].as_str(),
                Some("file.insert_step" | "file.insert_mesh")
            ) && command["params"]["path"] == sidecar.path
            {
                command["params"]["path"] = json!(relative);
            }
        }
        let destination = parent.join(&relative);
        if let Some(directory) = destination.parent() {
            std::fs::create_dir_all(directory)
                .map_err(|e| format!("cannot create sidecar directory: {e}"))?;
        }
        std::fs::write(&destination, &sidecar.text)
            .map_err(|e| format!("cannot write STEP sidecar {}: {e}", sidecar.path))?;
        written.push(destination);
    }
    write_commands(&emitted.script, output)?;
    Ok(written)
}

fn write_commands(script: &Value, output: &Path) -> Result<(), String> {
    let mut text = serde_json::to_string_pretty(script).map_err(|e| e.to_string())?;
    text.push('\n');
    std::fs::write(output, text).map_err(|e| format!("cannot write {}: {e}", output.display()))
}

/// Persist emitter diagnostics in the same model the add-in and private report read, and
/// print them. `changed` says that the model differs from its file already.
fn save_notes(
    model_path: &Path,
    model: &mut Value,
    emitted: &Emitted,
    changed: bool,
) -> Result<(), String> {
    let mut notes: Vec<Value> = model["warnings"].as_array().cloned().unwrap_or_default();
    for note in emitted.warnings.iter().chain(&emitted.infos) {
        let value = json!(note);
        if !notes.contains(&value) {
            notes.push(value);
        }
    }
    // Save the notes into the model only when they add something, and replace the
    // file in one step, so a reader never sees a half-written model.
    let unchanged = model["warnings"].as_array().map(Vec::len).unwrap_or(0) == notes.len();
    if changed || !unchanged {
        model["warnings"] = Value::Array(notes);
        let mut model_text = serde_json::to_string_pretty(&model).map_err(|e| e.to_string())?;
        model_text.push('\n');
        let staged = model_path.with_extension("json.notes-tmp");
        std::fs::write(&staged, model_text)
            .map_err(|e| format!("cannot save export notes: {e}"))?;
        std::fs::rename(&staged, model_path)
            .map_err(|e| format!("cannot save export notes: {e}"))?;
    }
    for w in emitted.warnings.iter().chain(&emitted.infos) {
        eprintln!("warning: {w}");
    }
    Ok(())
}

/// How the sentence starts that says nothing was compared. The add-in looks for it.
const NOT_CHECKED: &str = "The steps weren't checked against Fusion";

/// What came of comparing the built bodies with Fusion's.
#[derive(Clone, Copy, PartialEq)]
enum Outcome {
    Matches,
    /// Nothing is wrong, but some finished shapes from Fusion differ slightly.
    Slightly,
    Differs,
    NotChecked,
}

/// Emit the model with the versions in use. A part that the emitter can't write from its steps goes
/// on to its next version before anything is built. The sketches of the parts in `loose` are drawn
/// without constraints and dimensions. `only` is the part to write alone. The parameters have the names
/// that `model` gives them, whichever steps its parts are written with.
fn emit_parts(
    model: &Value,
    versions: &mut Versions,
    history: &BTreeMap<String, String>,
    loose: &BTreeSet<String>,
    forced: &BTreeMap<String, String>,
    only: Option<&str>,
) -> Result<Emitted, String> {
    let names = solidcraft_emit::parameter_names(model);
    versions.prefer_fixed(model, forced);
    loop {
        let written = with_history(versions.applied(model), history);
        let mut written = solidcraft_emit::with_parameter_names(written, &names);
        for key in loose {
            drop_relations(&mut written, key);
        }
        let emitted = match only {
            Some(key) => solidcraft_emit::emit_alone(&written, forced, key),
            None => solidcraft_emit::emit_with(&written, forced),
        };
        match emitted {
            Ok(mut emitted) => {
                if !versions.next_of_lost(model, &emitted, forced) {
                    let fixed: Vec<&str> = solidcraft_emit::parts(&written)
                        .into_iter()
                        .filter(|(key, document)| {
                            fixed::count(document) > 0
                                && !emitted.stored.iter().any(|part| part.key == *key)
                        })
                        .map(|(key, _)| key)
                        .collect();
                    if !fixed.is_empty() {
                        emitted.script[validate::FIXED] = json!(fixed);
                    }
                    return Ok(emitted);
                }
            }
            Err(reason) => {
                // An assembly leaves a part empty instead, so this is about the only one.
                let only = model.get("assembly").is_none() && !forced.contains_key(SINGLE_PART);
                if !only || versions.next(model, SINGLE_PART, None, "", &reason) == Turn::Nothing {
                    return Err(reason);
                }
            }
        }
    }
}

/// What the rounds have found out about the parts.
#[derive(Default)]
struct Found {
    /// The parts to write as their stored shape, each with the reason.
    forced: BTreeMap<String, String>,
    /// The switched parts that keep sketches and steps before their stored shape, each with the
    /// name of the step that stopped, or nothing.
    history: BTreeMap<String, String>,
    versions: Versions,
    /// The step and the reason that stopped a part's own steps, before any version was tried.
    first: BTreeMap<String, (String, String)>,
    /// The parts whose sketches are drawn without constraints and dimensions, because the part was
    /// wrong with them.
    loose: BTreeSet<String>,
    /// The parts that were wrong without them too, so that they keep them.
    tight: BTreeSet<String>,
}

impl Found {
    /// Take over what a part's own build found. Its steps, counted from its component, have a number
    /// that is `offset` higher in the script of the whole design, and the notes name that one.
    fn add(&mut self, mut part: Found, offset: usize) {
        let moved = |text: &str| validate::with_step(text, |step| step + offset);
        part.versions.reword(moved);
        self.versions.add(part.versions);
        self.history.extend(part.history);
        self.loose.extend(part.loose);
        self.tight.extend(part.tight);
        self.forced.extend(
            part.forced
                .into_iter()
                .map(|(key, reason)| (key, moved(&reason))),
        );
        self.first.extend(
            part.first
                .into_iter()
                .map(|(key, (step, reason))| (key, (step, moved(&reason)))),
        );
    }
}

/// A color of faces, a cosmetic thread, or a constraint of a sketch that SolidCraft refused, and its
/// words about it.
struct Refused {
    command: Value,
    /// How many commands like it came before it: a constraint says nothing about its sketch.
    before: usize,
    problem: String,
}

/// What to build in rounds: the whole design, or one part of it.
struct Job<'a> {
    model: &'a Value,
    model_path: &'a Path,
    output: &'a Path,
    cli: Option<&'a Path>,
    keep: Option<&'a Path>,
    /// The part to build alone.
    only: Option<&'a str>,
    /// What SolidCraft refused already when the parts were built alone.
    labels: &'a [alone::Labels],
    /// Why SolidCraft was stopped in an earlier round. It isn't started again then.
    stopped: RefCell<Option<String>>,
}

/// The last round.
struct Done {
    emitted: Emitted,
    report: validate::Report,
    /// The commands before any color or thread was taken out.
    written: Vec<Value>,
    /// What this round took out itself.
    refused: Vec<Refused>,
}

/// Take a color of single faces, a cosmetic thread, or what holds a sketch together out of the script
/// that it stopped. None of them ever decides how a part is written. `failed` holds the sketches that
/// had one. Gives what to say about it, or nothing for another step.
fn drop_label(
    script: &mut Value,
    step: usize,
    problem: &str,
    failed: &mut BTreeSet<(String, usize)>,
) -> Option<String> {
    validate::keeping_places(script, |script| {
        validate::drop_face_color(script, step, problem)
            .or_else(|| validate::drop_hole_thread(script, step, problem))
            .or_else(|| validate::drop_thread_label(script, step, problem))
            .or_else(|| validate::drop_sketch_relation(script, step, problem, failed))
            .or_else(|| validate::drop_extra(script, step, problem))
    })
}

/// Emit and validate, switching wrong parts to another version of their steps, and then to their
/// stored shape, until every body matches or nothing is left to switch. `forced` holds the parts to
/// store from the start. One build names every wrong part, so they are all switched together. Gives
/// the outcome and what each part came to.
fn run_complete(
    model_path: &Path,
    output: &Path,
    cli: Option<&Path>,
    forced: BTreeMap<String, String>,
    keep: Option<&Path>,
) -> Result<(Outcome, String), String> {
    complete_with(model_path, output, cli, forced, keep, runs::at_once())
}

/// [`run_complete`] with at most `runs` parts built alone at the same time before the whole design. With
/// 0 there is only the whole design, which gives the same result.
fn complete_with(
    model_path: &Path,
    output: &Path,
    cli: Option<&Path>,
    forced: BTreeMap<String, String>,
    keep: Option<&Path>,
    runs: usize,
) -> Result<(Outcome, String), String> {
    let mut model = read_json(model_path)?;
    // What an earlier run found out says nothing about this one.
    let had_check = model
        .as_object_mut()
        .is_some_and(|fields| fields.remove(CHECK).is_some());
    surfaces::drop_unreadable(&mut model, &validate::find_cli(cli))?;
    surfaces::save_marks(model_path, &model)?;
    let trials = trials::settle(&mut model, output, cli, &forced, runs.max(1));
    let had_trials = trials.is_some();
    let fixed::Prepared {
        any: had_fixed,
        refused: fixed_refused,
    } = fixed::prepare(&mut model, &validate::find_cli(cli), &forced);
    // The add-in has to hear of these, also when nothing else was refused.
    let trials = if fixed_refused.is_empty() {
        trials
    } else {
        Some(trials.unwrap_or_default())
    };
    let start = || Found {
        forced: forced.clone(),
        ..Found::default()
    };
    let mut found = start();
    let mut labels = Vec::new();
    let mut built_alone = false;
    if runs > 0 && model.get("assembly").is_some() {
        let mut versions = Versions::probe();
        let whole = emit_parts(
            &model,
            &mut versions,
            &BTreeMap::new(),
            &BTreeSet::new(),
            &forced,
            None,
        )?;
        let mut parts = alone::build_parts(&model, &whole, output, cli, runs);
        // The parts before one count with the steps that they have in the end.
        let mut settled = start();
        for part in &parts {
            settled.forced.extend(part.found.forced.clone());
            settled.history.extend(part.found.history.clone());
            settled.loose.extend(part.found.loose.clone());
            settled.versions.add(part.found.versions.clone());
        }
        settled.versions.mute_probe();
        let whole = emit_parts(
            &model,
            &mut settled.versions,
            &settled.history,
            &settled.loose,
            &settled.forced,
            None,
        )?;
        let offsets = alone::offsets(&parts, &whole);
        built_alone = !parts.is_empty();
        for part in parts.drain(..) {
            let offset = offsets.get(&part.key).copied().unwrap_or(0);
            found.add(part.found, offset);
            labels.push(part.labels);
        }
    }
    let mut files = Vec::new();
    let mut job = Job {
        model: &model,
        model_path,
        output,
        cli,
        keep,
        only: None,
        labels: &labels,
        stopped: RefCell::new(None),
    };
    let mut done = run_accounted(&job, &mut found, &mut files)?;
    if built_alone && done.report.json["compared"] == json!(false) {
        // The whole design can't be compared, so nothing confirms what the parts gave alone.
        let previous = found.versions;
        found = start();
        found
            .versions
            .carry_tries(previous, last_problem(&done.report.json));
        job.labels = &[];
        done = run_accounted(&job, &mut found, &mut files)?;
    }
    let Done {
        mut emitted,
        report,
        ..
    } = done;
    if let Some(why) = report.json.get(runs::NOT_BUILT) {
        emitted.script[runs::NOT_BUILT] = why.clone();
        write_commands(&emitted.script, output)?;
    }
    let versions = found.versions;
    for (key, part) in solidcraft_emit::parts(&model) {
        if found.loose.contains(key) && !found.forced.contains_key(key) {
            emitted.infos.push(format!(
                "{}: its sketches come without constraints and dimensions, because the part came out wrong with them",
                part_name(part)
            ));
        }
    }
    for lost in trials.iter().flatten() {
        emitted.infos.extend(trials::note(&model, lost));
    }
    emitted.infos.extend(validate::notes(&report.json));
    let outcome = if report.ok && validate::slight(&report.json) > 0 {
        Outcome::Slightly
    } else if report.ok {
        Outcome::Matches
    } else if report.json["compared"] == json!(false) {
        Outcome::NotChecked
    } else {
        Outcome::Differs
    };
    // From here on a version is like the part itself, also in the saved model.
    versions.finish_tries(&mut model, &emitted, &report.json, &found.forced);
    model = versions.applied(&model);
    try_log::complete(&mut model, &emitted, &report.json, &versions);
    let notes = verdict(&model, &emitted, &report.json, outcome);
    emitted.warnings.extend(notes);
    let text = summary(&model, &emitted, &report.json);
    let mut check = check_of(
        &model,
        &emitted,
        &report.json,
        &found.forced,
        &versions,
        trials,
    );
    if let (Some(check), false) = (&mut check, fixed_refused.is_empty()) {
        check["fixed_refused"] = json!(fixed_refused);
    }
    let changed = had_check || had_trials || had_fixed || check.is_some() || versions.any_in_use();
    if let (Some(check), Some(fields)) = (check, model.as_object_mut()) {
        fields.insert(CHECK.into(), check);
    }
    save_notes(model_path, &mut model, &emitted, changed)?;
    Ok((outcome, text))
}

/// Where the saved model has what [`check_of`] gives.
const CHECK: &str = "check";

/// What the add-in needs to ask Fusion for a part again: the parts that lost steps because SolidCraft
/// stopped at one of them, or because they gave another shape. With it comes what a later run is held
/// against: the bodies that are wrong, by their place in the comparison, and how many steps can be
/// edited. `model` has the versions in use already. `trials` is what SolidCraft refused in the trials that
/// weren't taken. None when no part lost anything that way and there was no trial.
fn check_of(
    model: &Value,
    emitted: &Emitted,
    report: &Value,
    forced: &BTreeMap<String, String>,
    versions: &Versions,
    trials: Option<Vec<Value>>,
) -> Option<Value> {
    let parts = solidcraft_emit::parts(model);
    let fell_back: Vec<Value> = parts
        .iter()
        .filter_map(|(key, _)| {
            let said = versions.fell_back(key)?;
            // A step that was written in another way costs nothing when the part is right.
            let lost = forced.contains_key(*key)
                || said.get("version").is_some()
                || is_wrong(key, emitted, forced, report);
            lost.then_some(said)
        })
        .collect();
    let tries = try_log::collect(model);
    let fixed: usize = parts
        .iter()
        .filter(|(key, _)| !emitted.stored.iter().any(|part| part.key == *key))
        .map(|(_, document)| fixed::count(document))
        .sum();
    if fell_back.is_empty()
        && trials.is_none()
        && tries.is_empty()
        && fixed == 0
        && emitted.stored.is_empty()
    {
        return None;
    }
    let editable: usize = parts
        .iter()
        .filter(|(key, _)| !emitted.stored.iter().any(|part| part.key == *key))
        .filter_map(|(_, document)| document["timeline"].as_array())
        .map(|timeline| timeline.iter().filter(|row| versions::is_step(row)).count())
        .sum();
    let listed = |key: &str| report[key].as_array().map_or(&[][..], Vec::as_slice);
    let wrong: Vec<&Value> = listed("bodies")
        .iter()
        .filter(|body| body["ok"] != json!(true) && !validate::is_slight(body))
        .map(|body| &body["index"])
        .collect();
    let slight: Vec<&Value> = listed("bodies")
        .iter()
        .filter(|body| validate::is_slight(body))
        .map(|body| &body["index"])
        .collect();
    let finished: Vec<&str> = emitted
        .stored
        .iter()
        .map(|part| part.key.as_str())
        .collect();
    let extra: Vec<&Value> = listed("extra").iter().map(|body| &body["name"]).collect();
    Some(
        json!({"compared": report["compared"] == json!(true), "wrong_bodies": wrong,
        "slight_bodies": slight, "extra_bodies": extra, "editable_steps": editable, "fixed_steps": fixed, "finished_parts": finished, "fell_back": fell_back,
        "trials": trials.unwrap_or_default(), "tries": tries}),
    )
}

/// Build in rounds until every body matches or nothing is left to switch. `found` is where they begin
/// and what they came to. `written` holds the stored files that the script of the last round reads.
fn run_accounted(job: &Job, found: &mut Found, written: &mut Vec<PathBuf>) -> Result<Done, String> {
    match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        run_rounds(job, found, written)
    })) {
        Ok(Ok(done)) => Ok(done),
        failed => {
            let why = match failed {
                Ok(Err(why)) => format!("build error: {why}"),
                _ => "panic: part build stopped".to_string(),
            };
            try_log::save_failure(job.model_path, job.model, &found.versions, &why)?;
            Err(why)
        }
    }
}

fn run_rounds(job: &Job, found: &mut Found, written: &mut Vec<PathBuf>) -> Result<Done, String> {
    let Job {
        model, output, cli, ..
    } = *job;
    let Found {
        forced,
        history,
        versions,
        first,
        loose,
        tight,
    } = found;
    // Every round tries one more version, switches at least one more part, or gives up a kept
    // history or the last version, so this ends.
    loop {
        let mut emitted = emit_parts(model, versions, history, loose, forced, job.only)?;
        let files = write_script(&mut emitted, output)?;
        for old in written.iter() {
            if !files.contains(old) {
                // A file of an earlier round that the script no longer reads.
                let _ = std::fs::remove_file(old);
            }
        }
        *written = files;
        let mut refused: Vec<Refused> = Vec::new();
        let commands = emitted.script["commands"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        // What is taken out, in the order of the script.
        let place = |command: &Value| commands.iter().position(|known| known == command);
        let mut notes: Vec<(Option<usize>, String)> =
            alone::drop_known(&mut emitted.script, &emitted.part_of_component, job.labels)
                .into_iter()
                .map(|(command, note)| (place(&command), note))
                .collect();
        if !notes.is_empty() {
            write_commands(&emitted.script, output)?;
        }
        // The script is written, so the export goes on even if it can't be checked.
        let mut failed = BTreeSet::new();
        // The bodies of these are finished shapes, also where sketches or steps are kept before them.
        let stored: Vec<&String> = forced.keys().collect();
        let report = loop {
            let earlier = job.stopped.borrow().clone();
            let report = match earlier {
                Some(why) => validate::not_built(&why),
                None => validate::run(
                    job.model_path,
                    output,
                    cli,
                    &emitted.part_of_component,
                    &stored,
                    job.keep,
                    job.only.is_some(),
                )
                .unwrap_or_else(|problem| validate::not_run(&problem)),
            };
            if report.json[validate::STOPPED] == json!(true) {
                *job.stopped.borrow_mut() = Some(last_problem(&report.json).to_string());
            }
            // A color of single faces and a cosmetic thread never decide how a part is written.
            let step = report.json["failed_step"]
                .as_u64()
                .and_then(|step| usize::try_from(step).ok());
            let command = step
                .and_then(|step| emitted.script["commands"].get(step.checked_sub(1)?))
                .cloned();
            let before = step.map_or(0, |step| alike_before(&emitted.script, step));
            let count = command_count(&emitted.script);
            let note = step.and_then(|step| {
                let problem = last_problem(&report.json);
                drop_label(&mut emitted.script, step, problem, &mut failed)
            });
            let Some(note) = note else {
                let untried = report.json["compared"] == json!(false)
                    && report.json.get("failed_step").is_none();
                if untried {
                    let untried = validate::keeping_places(&mut emitted.script, |script| {
                        [
                            validate::drop_untried_threads(script),
                            validate::drop_untried_relations(script),
                        ]
                    });
                    if untried.iter().any(Option::is_some) {
                        notes.extend(
                            untried
                                .into_iter()
                                .flatten()
                                .map(|note| (Some(usize::MAX), note)),
                        );
                        write_commands(&emitted.script, output)?;
                    }
                }
                break report;
            };
            let command = command.unwrap_or(Value::Null);
            let at = place(&command);
            let gone = count - command_count(&emitted.script);
            for (_, later) in notes.iter_mut().filter(|(known, _)| *known > at) {
                *later = validate::with_step(later, |step| step.saturating_sub(gone));
            }
            notes.push((at, note));
            refused.push(Refused {
                command,
                before,
                problem: last_problem(&report.json).to_string(),
            });
            write_commands(&emitted.script, output)?;
        };
        notes.sort_by_key(|(at, _)| *at);
        emitted
            .infos
            .extend(notes.into_iter().map(|(_, note)| note));
        let done = |emitted, report| Done {
            emitted,
            report,
            written: commands,
            refused,
        };
        if report.ok {
            return Ok(done(emitted, report));
        }
        // A part that is wrong with its history kept goes back to its stored shape alone.
        let kept = history.len();
        if let Some(wrong) = report.json["parts"].as_array() {
            history.retain(|key, _| !wrong.iter().any(|part| part == key));
        }
        if history.len() < kept {
            continue;
        }
        // A part keeps its steps rather than its constraints: try it without them first. If it's wrong
        // then too, they weren't the reason, and it has them again from here on.
        let mut loosened = false;
        for (key, document) in solidcraft_emit::parts(model) {
            if !is_wrong(key, &emitted, forced, &report.json) {
                continue;
            }
            if loose.remove(key) {
                tight.insert(key.to_string());
            } else if !tight.contains(key) && has_relations(document) {
                loosened |= loose.insert(key.to_string());
            }
        }
        if loosened {
            continue;
        }
        // What is said about a part alone counts its steps from its component. In the whole design
        // the parameters before that can be another part's.
        let parameters = match job.only {
            Some(_) => leading_parameters(&emitted.script),
            None => 0,
        };
        let problem = validate::with_step(last_problem(&report.json), |step| {
            step.saturating_sub(parameters)
        });
        let stopped = report.json.get("failed_step").is_some();
        let command = report.json["failed_step"]
            .as_u64()
            .and_then(|step| usize::try_from(step).ok()?.checked_sub(1))
            .map(|at| &emitted.script["commands"][at]["params"]);
        let stopped_name = command.and_then(|params| params["name"].as_str());
        // A command that draws in a sketch names only that.
        let step = stopped_name.or(command.and_then(|params| params["sketch"].as_str()));
        let stopped_at = stopped_name.unwrap_or("").to_string();
        let found = validate::differences(&report.json).parts;
        let why = |key: &str| match found.get(key) {
            _ if stopped => format!("SolidCraft stopped at one of its steps: {problem}"),
            Some(differs) => format!("its steps give another shape: {differs}"),
            None => format!("SolidCraft could not build it from its steps: {problem}"),
        };
        // First another point for its edge and other ways to write the step, then the versions that do
        // without it, and then the steps before it and the stored shape.
        let mut moved = false;
        let mut pointed: BTreeSet<&str> = BTreeSet::new();
        for (key, document) in solidcraft_emit::parts(model) {
            if !is_wrong(key, &emitted, forced, &report.json) {
                continue;
            }
            let reason = why(key);
            let refused = versions.report_of(document, key, step, &problem, &reason);
            if !versions::has_any(document) {
                versions.keep_report(key, refused);
                continue;
            }
            let own_steps = !versions.in_use(key);
            if report.json["compared"] != json!(true) && report.json.get("failed_step").is_none() {
                versions.not_reached(key, &reason);
            }
            let turn = versions.next(document, key, step, &problem, &reason);
            if turn != Turn::Point {
                versions.keep_report(key, refused);
            }
            if turn != Turn::Point && own_steps {
                first
                    .entry(key.to_string())
                    .or_insert_with(|| (stopped_at.clone(), reason.clone()));
            }
            match turn {
                Turn::Point => {
                    moved = true;
                    pointed.insert(key);
                }
                Turn::Version => moved = true,
                Turn::Original => {
                    moved = true;
                    if let (Some((step, reason)), true) =
                        (first.get(key), document.get("stored").is_some())
                    {
                        history.insert(key.to_string(), step.clone());
                        forced.insert(key.to_string(), reason.clone());
                    }
                }
                // `switchable` takes it from here.
                Turn::Nothing => {}
            }
        }
        let switch = switchable(model, &emitted, forced, &report.json);
        let switch: Vec<String> = switch
            .into_iter()
            .filter(|key| !versions.in_use(key) && !pointed.contains(key.as_str()))
            .collect();
        if switch.is_empty() && !moved {
            if history.is_empty() {
                // Another way to write a step only counts when the finished body matches.
                let unproven = if report.json["compared"] == json!(false) {
                    versions.drop_ways()
                } else {
                    BTreeSet::new()
                };
                if unproven.is_empty() {
                    return Ok(done(emitted, report));
                }
                for (key, document) in solidcraft_emit::parts(model) {
                    if let (true, Some((step, reason)), true) = (
                        unproven.contains(key),
                        first.get(key),
                        document.get("stored").is_some(),
                    ) {
                        history.insert(key.to_string(), step.clone());
                        forced.insert(key.to_string(), reason.clone());
                    }
                }
                continue;
            }
            // A kept step may still be what spoils another part.
            history.clear();
            continue;
        }
        for key in switch {
            // A part that has versions was asked about above.
            let reason = match first.get(&key) {
                Some((_, reason)) => reason.clone(),
                None => why(&key),
            };
            history.insert(key.clone(), stopped_at.clone());
            forced.insert(key, reason);
        }
    }
}

/// Whether a part's sketches have constraints, dimensions, or center lines.
fn has_relations(document: &Value) -> bool {
    document["timeline"].as_array().is_some_and(|timeline| {
        timeline.iter().any(|item| {
            item.get("relations").is_some()
                || item["lines"]
                    .as_array()
                    .is_some_and(|lines| lines.iter().any(|line| line.get("centerline").is_some()))
        })
    })
}

/// Take the constraints, dimensions, and center lines out of a part's sketches. Whether there were
/// any.
fn drop_relations(model: &mut Value, key: &str) -> bool {
    let mut any = false;
    let timeline = document_mut(model, key).and_then(|part| part.get_mut("timeline"));
    for item in timeline.and_then(Value::as_array_mut).into_iter().flatten() {
        let Some(item) = item.as_object_mut() else {
            continue;
        };
        any |= item.remove("relations").is_some();
        for line in item
            .get_mut("lines")
            .and_then(Value::as_array_mut)
            .into_iter()
            .flatten()
            .filter_map(Value::as_object_mut)
        {
            any |= line.remove("centerline").is_some();
        }
    }
    any
}

/// `model` with the parts in `history` marked to keep what they can before their stored shape.
fn with_history(mut model: Value, history: &BTreeMap<String, String>) -> Value {
    for (key, step) in history {
        if let Some(document) = document_mut(&mut model, key).and_then(Value::as_object_mut) {
            document.insert(solidcraft_emit::KEEP_BEFORE.into(), json!(step));
        }
    }
    model
}

/// The document of the part `key`: one of an assembly, or the model itself.
fn document_mut<'a>(model: &'a mut Value, key: &str) -> Option<&'a mut Value> {
    if model.get("assembly").is_none() {
        return Some(model);
    }
    model
        .get_mut("assembly")?
        .get_mut("documents")?
        .get_mut(key)
}

/// How many commands before this step are the same as its own.
fn alike_before(script: &Value, step: usize) -> usize {
    let commands = script["commands"].as_array().map_or(&[][..], Vec::as_slice);
    let at = step.saturating_sub(1).min(commands.len());
    commands.get(at).map_or(0, |own| {
        commands[..at].iter().filter(|other| *other == own).count()
    })
}

/// How many parameters a script adds before anything else.
fn leading_parameters(script: &Value) -> usize {
    let commands = script["commands"].as_array().map_or(&[][..], Vec::as_slice);
    commands
        .iter()
        .take_while(|command| command["command"] == "parameters.add")
        .count()
}

fn command_count(script: &Value) -> usize {
    script["commands"].as_array().map_or(0, Vec::len)
}

fn last_problem(report: &Value) -> &str {
    report["problems"]
        .as_array()
        .and_then(|problems| problems.last())
        .and_then(Value::as_str)
        .unwrap_or("")
}

/// What the report has to say plainly about the script that is delivered.
fn verdict(model: &Value, emitted: &Emitted, report: &Value, outcome: Outcome) -> Vec<String> {
    match outcome {
        Outcome::Matches => return Vec::new(),
        Outcome::Slightly => return validate::slight_notes(report),
        Outcome::NotChecked => return vec![format!("{NOT_CHECKED}: {}", last_problem(report))],
        Outcome::Differs => {}
    }
    let found = validate::differences(report);
    let mut notes = Vec::new();
    for (key, document) in solidcraft_emit::parts(model) {
        let Some(differs) = found.parts.get(key) else {
            continue;
        };
        let stored = emitted.stored.iter().any(|part| part.key == key);
        let why = if !stored && document.get("stored").is_none() {
            " (it has no finished shape to use instead)"
        } else {
            ""
        };
        notes.push(format!(
            "{}: still differs from Fusion{why}: {differs}",
            part_name(document)
        ));
    }
    if let Some(others) = &found.others {
        notes.push(format!("The design still differs from Fusion: {others}"));
    }
    if notes.is_empty() {
        notes.push(format!(
            "The design still differs from Fusion: {}",
            last_problem(report)
        ));
    }
    notes.extend(validate::slight_notes(report));
    notes
}

/// Whether the script rebuilds any part from steps.
fn has_steps(model: &Value, emitted: &Emitted) -> bool {
    solidcraft_emit::parts(model).iter().any(|(key, document)| {
        !emitted.stored.iter().any(|part| part.key == *key)
            && document["timeline"]
                .as_array()
                .into_iter()
                .flatten()
                .any(versions::is_step)
    })
}

/// Whether the report finds the steps of a part wrong. One that is written as its stored shape has
/// none.
fn is_wrong(
    key: &str,
    emitted: &Emitted,
    forced: &BTreeMap<String, String>,
    report: &Value,
) -> bool {
    report["parts"]
        .as_array()
        .is_some_and(|wrong| wrong.iter().any(|part| part == key))
        && !forced.contains_key(key)
        && !emitted.stored.iter().any(|part| part.key == key)
}

/// The wrong parts that have a stored shape not tried yet.
fn switchable(
    model: &Value,
    emitted: &Emitted,
    forced: &BTreeMap<String, String>,
    report: &Value,
) -> Vec<String> {
    let parts = solidcraft_emit::parts(model);
    report["parts"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|key| !forced.contains_key(*key))
        .filter(|key| !emitted.stored.iter().any(|part| part.key == *key))
        .filter(|key| {
            parts
                .iter()
                .any(|(k, document)| k == key && document.get("stored").is_some())
        })
        .map(str::to_string)
        .collect()
}

/// Why the export itself kept a part as stored geometry, from what it noted.
fn extraction_reason(model: &Value, document: &Value) -> String {
    let notes = |v: &Value| -> Vec<String> {
        v["warnings"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .map(str::to_string)
            .collect()
    };
    let name = part_name(document);
    let own = notes(document);
    own.iter()
        .find(|note| !note.starts_with("Info:"))
        .cloned()
        .or_else(|| {
            notes(model).into_iter().find(|note| {
                note.starts_with(&format!("{name} ")) || note.starts_with(&format!("{name}:"))
            })
        })
        .or_else(|| {
            own.iter()
                .find_map(|note| note.strip_prefix("Info: ").map(str::to_string))
        })
        .unwrap_or_else(|| "the export could only read its shape".to_string())
}

fn summary(model: &Value, emitted: &Emitted, report: &Value) -> String {
    let parts = solidcraft_emit::parts(model);
    let mut editable = 0;
    let mut stored = Vec::new();
    let mut empty = Vec::new();
    for (key, document) in &parts {
        let name = part_name(document);
        let steps = document["timeline"]
            .as_array()
            .map_or(&[][..], Vec::as_slice);
        if let Some(part) = emitted.stored.iter().find(|part| part.key == *key) {
            stored.push(format!("  {key} {name}: {}", part.reason));
        } else if steps.is_empty() {
            empty.push(format!("  {key} {name}"));
        } else if steps.iter().all(|step| {
            matches!(
                step["kind"].as_str(),
                Some("base_step" | "base_mesh" | "base_wire" | "empty_base")
            )
        }) {
            let reason = extraction_reason(model, document);
            stored.push(format!("  {key} {name}: {reason}"));
        } else {
            editable += 1;
        }
    }
    let mut lines = vec![
        format!("parts: {}", parts.len()),
        format!("parts with editable steps: {editable}"),
        format!("parts kept as stored shapes: {}", stored.len()),
    ];
    lines.append(&mut stored);
    lines.extend(try_log::summaries(model));
    if !empty.is_empty() {
        lines.push(format!("parts without steps: {}", empty.len()));
        lines.append(&mut empty);
    }
    let wrong: Vec<String> = report["bodies"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|body| body["ok"] != json!(true) && !validate::is_slight(body))
        .map(|body| {
            format!(
                "  {} (part {})",
                body["name"].as_str().unwrap_or("?"),
                body["part"].as_str().unwrap_or("?")
            )
        })
        .collect();
    if report["compared"] == json!(false) {
        lines.push("bodies still wrong: not compared".to_string());
    } else {
        lines.push(format!("bodies still wrong: {}", wrong.len()));
        lines.extend(wrong);
        lines.push(format!(
            "finished shapes that differ slightly: {}",
            validate::slight(report)
        ));
    }
    if report["ok"] != json!(true) {
        lines.extend(
            report["problems"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .map(|problem| format!("problem: {problem}")),
        );
    }
    lines.push(String::new());
    lines.join("\n")
}

fn open_docs() -> Result<(), String> {
    let status = if cfg!(target_os = "windows") {
        Command::new("cmd")
            .args(["/C", "start", "", HOMEPAGE])
            .status()
    } else if cfg!(target_os = "macos") {
        Command::new("open").arg(HOMEPAGE).status()
    } else {
        Command::new("xdg-open").arg(HOMEPAGE).status()
    };
    match status {
        Ok(s) if s.success() => Ok(()),
        Ok(s) => Err(format!("could not open {HOMEPAGE} ({s})")),
        Err(e) => Err(format!("could not open {HOMEPAGE}: {e}")),
    }
}

fn run() -> Result<ExitCode, String> {
    let cli = Cli::parse();
    match cli.command {
        Cmd::Info { json: as_json } => {
            if as_json {
                println!("{}", info());
            } else {
                let i = info();
                println!(
                    "{} {} ({})",
                    i["title"].as_str().unwrap_or(""),
                    i["version"].as_str().unwrap_or(""),
                    HOMEPAGE
                );
            }
            Ok(ExitCode::SUCCESS)
        }
        Cmd::InstallAddin {
            app_dir,
            json: as_json,
        } => {
            let result = install::install_addin(app_dir.as_deref());
            let failed = result.is_err();
            let report = match &result {
                Ok(outcome) => {
                    json!({"installed": true, "path": outcome.path.display().to_string(), "replaced": outcome.replaced})
                }
                Err(reason) => json!({"installed": false, "reason": reason}),
            };
            if as_json {
                println!("{report}");
            } else {
                match result {
                    Ok(outcome) => {
                        let action = if outcome.replaced {
                            "Replaced the earlier add-in"
                        } else {
                            "Installed the add-in"
                        };
                        println!("{action} at {}. Start Fusion again, then choose Utilities > Add-Ins > Export to SolidCraft... Not there? Open Scripts and Add-Ins in the same menu, select DutchmanExport, and turn on Run.", outcome.path.display());
                    }
                    Err(reason) => println!("Not installed: {reason}"),
                }
            }
            Ok(if failed {
                ExitCode::FAILURE
            } else {
                ExitCode::SUCCESS
            })
        }
        Cmd::OpenDocs => {
            open_docs()?;
            Ok(ExitCode::SUCCESS)
        }
        Cmd::Emit {
            model,
            output,
            stored,
            solidcraft_cli,
            keep_design,
        } => {
            run_emit(
                &model,
                &output,
                &stored,
                solidcraft_cli.as_deref(),
                keep_design.as_deref(),
            )?;
            Ok(ExitCode::SUCCESS)
        }
        Cmd::Complete {
            model,
            output,
            solidcraft_cli,
            keep_design,
        } => {
            let (outcome, text) = run_complete(
                &model,
                &output,
                solidcraft_cli.as_deref(),
                BTreeMap::new(),
                keep_design.as_deref(),
            )?;
            print!("{text}");
            Ok(match outcome {
                Outcome::Matches => ExitCode::SUCCESS,
                Outcome::Differs => ExitCode::from(1),
                Outcome::NotChecked => ExitCode::from(3),
                Outcome::Slightly => ExitCode::from(4),
            })
        }
        Cmd::Validate {
            model,
            script,
            solidcraft_cli,
        } => {
            let report = validate::run(
                &model,
                &script,
                solidcraft_cli.as_deref(),
                &BTreeMap::new(),
                &[],
                None,
                false,
            )?;
            println!(
                "{}",
                serde_json::to_string_pretty(&report.json).map_err(|e| e.to_string())?
            );
            Ok(if !report.ok {
                ExitCode::from(1)
            } else if validate::slight(&report.json) > 0 {
                ExitCode::from(4)
            } else {
                ExitCode::SUCCESS
            })
        }
    }
}

fn main() -> ExitCode {
    match run() {
        Ok(code) => code,
        Err(message) => {
            eprintln!("error: {message}");
            ExitCode::from(2)
        }
    }
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn like_commands_before_a_step_are_counted() {
        let [a, b] = ["a", "b"].map(|id| json!({"command": id}));
        let script = json!({"commands": [a.clone(), b, a.clone(), a]});
        assert_eq!(
            [1, 2, 3, 4].map(|step| alike_before(&script, step)),
            [0, 0, 1, 2]
        );
        assert_eq!([0, 9].map(|step| alike_before(&script, step)), [0, 0]);
    }

    #[test]
    fn a_part_loses_only_what_holds_its_sketches() {
        let part = json!({"timeline": [
            {"kind": "sketch", "lines": [{"id": "l1", "centerline": true}, {"id": "l2"}],
             "relations": [{"type": "horizontal", "refs": ["l1"]}]},
            {"kind": "extrude", "name": "Raise"}
        ]});
        let bare = json!({"timeline": [
            {"kind": "sketch", "lines": [{"id": "l1"}, {"id": "l2"}]},
            {"kind": "extrude", "name": "Raise"}
        ]});
        let mut model = part.clone();
        assert!(drop_relations(&mut model, solidcraft_emit::SINGLE_PART));
        assert_eq!(model, bare);
        assert!(!drop_relations(&mut model, solidcraft_emit::SINGLE_PART));
        let mut assembly = json!({"assembly": {"documents": {"c1": part, "c2": part}}});
        assert!(drop_relations(&mut assembly, "c2"));
        assert_eq!(
            assembly["assembly"]["documents"],
            json!({"c1": part, "c2": bare})
        );
    }

    /// Run `complete` on a block whose fillet a stand-in SolidCraft refuses. It measures the
    /// finished shape right, and `spoiled` wrong. Gives the script's command names and the notes.
    fn completed(spoiled: &str) -> (Vec<String>, Value) {
        let folder = tempfile::tempdir().unwrap();
        let cli = folder.path().join("cli");
        let body = |volume: u32| {
            format!(
                "echo '{{\"bodies\":[{{\"name\":\"Seed\",\"volume_mm3\":{volume},\"area_mm2\":600,\"center_of_mass\":[5,5,5]}}]}}'"
            )
        };
        std::fs::write(
            &cli,
            format!(
                "#!/bin/sh\nif grep -q solid.fillet \"$2\"; then\n echo 'error: step 4 (solid.fillet): no' >&2; exit 1\nfi\nif grep -q {spoiled} \"$2\"; then {}; else {}; fi\n",
                body(900),
                body(1000)
            ),
        )
        .unwrap();
        std::fs::set_permissions(&cli, std::fs::Permissions::from_mode(0o755)).unwrap();
        let seed: Value =
            serde_json::from_str(include_str!("../../../tests/models/base_step.json")).unwrap();
        let model = json!({"schema": "dutchman-export.model/1", "source": {"document": "Block"},
            "bodies": [{"name": "Seed", "volume_mm3": 1000, "area_mm2": 600,
                "center_of_mass_mm": [5, 5, 5]}],
            "stored": seed["timeline"][0], "timeline": [
            {"kind":"sketch", "id":"s", "name":"Outline", "plane":{"standard":"XY"}},
            {"kind":"extrude", "name":"Raise", "sketch":"s", "body_name":"Seed",
             "extent":{"type":"distance", "distance_mm":7}},
            {"kind":"fillet", "name":"Round",
             "edge_sets":[{"radius_mm":2, "edges":[{"point":[0,0,3]}]}]}
        ]});
        let path = folder.path().join("model.json");
        std::fs::write(&path, model.to_string()).unwrap();
        let output = folder.path().join("s.json");
        let (outcome, text) =
            run_complete(&path, &output, Some(&cli), BTreeMap::new(), None).unwrap();
        assert!(outcome == Outcome::Matches);
        // Steps that are kept before the finished shape don't change it, so they don't count.
        assert!(text.contains("parts with editable steps: 0"), "{text}");
        assert!(text.contains("parts kept as stored shapes: 1"), "{text}");
        let names = read_json(&output).unwrap()["commands"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|command| command["command"].as_str().map(str::to_string))
            .collect();
        (names, read_json(&path).unwrap())
    }

    #[test]
    fn a_refused_step_leaves_the_steps_before_it() {
        let (commands, model) = completed("no-such-command");
        assert!(commands.iter().any(|id| id == "solid.extrude"));
        assert!(commands.iter().any(|id| id == "solid.remove"));
        let notes = model["warnings"].to_string();
        assert!(notes.contains("these steps: Raise."), "{notes}");
        // The mark is the check's own; the saved model doesn't get it.
        assert!(model.get("keep_before").is_none());
    }

    #[test]
    fn a_kept_history_that_spoils_the_shape_is_given_up() {
        let (commands, _) = completed("solid.remove");
        assert!(!commands.iter().any(|id| id == "solid.extrude"));
        assert!(!commands.iter().any(|id| id == "solid.remove"));
    }

    /// A block with two offsets, a fillet behind each, and a version behind each offset.
    fn offset_block() -> Value {
        let seed: Value =
            serde_json::from_str(include_str!("../../../tests/models/base_step.json")).unwrap();
        let start = |id: &str| {
            let mut row = seed["timeline"][0].clone();
            row["id"] = json!(id);
            row["name"] = json!("start");
            row
        };
        let sketch =
            json!({"kind":"sketch", "id":"s", "name":"Outline", "plane":{"standard":"XY"}});
        let cut = json!({"kind":"extrude", "name":"Slot", "sketch":"s", "operation":"cut",
            "targets":["Seed"], "extent":{"type":"distance", "distance_mm":2}});
        let offset = |name: &str| json!({"kind":"offset_faces", "name":name, "faces":[[1,1,7]], "distance_mm":1});
        let round = |name: &str| {
            json!({"kind":"fillet", "name":name,
                "edge_sets":[{"radius_mm":2, "edges":[{"point":[0,0,3]}]}]})
        };
        let note = |name: &str, gone: usize, left: usize| {
            format!("Block/{name}: OffsetFacesFeature {name}: this version of the part does without the step; {gone} steps up to and including this one are kept as stored geometry, and the {left} steps after it stay editable")
        };
        let steps = json!([sketch.clone(),
            {"kind":"extrude", "name":"Raise", "sketch":"s", "body_name":"Seed",
             "extent":{"type":"distance", "distance_mm":7}},
            offset("Offset1"), round("Round1"), offset("Offset2"), cut.clone(), round("Round2")]);
        let first = json!({"without": ["Offset1"], "warnings": [note("Offset1", 2, 4)],
            "timeline": [sketch.clone(), start("t3_start"), round("Round1"), offset("Offset2"),
                cut.clone(), round("Round2")]});
        let mut shared = start("t5_start");
        shared["step_bodies"] =
            json!([{"name": "Seed", "same_as": {"row": "stored", "body": "Seed"}}]);
        let second = json!({"without": ["Offset1", "Offset2"], "warnings": [note("Offset2", 4, 2)],
            "timeline": [sketch, shared, cut, round("Round2")]});
        json!({"schema": "dutchman-export.model/1", "source": {"document": "Block"},
            "warnings": ["Info: Block: only the whole part says this"],
            "bodies": [{"name": "Seed", "volume_mm3": 1000, "area_mm2": 600,
                "center_of_mass_mm": [5, 5, 5]}],
            "stored": start("stored"), "timeline": steps, "other": [first, second]})
    }

    /// Run `complete` with a stand-in SolidCraft that stops at the steps in `refused`, and measures a
    /// wrong size while a step of `wrong` is there. `places` are where the bodies stand along X.
    /// Gives the outcome, the names in the script, the saved model, and the number of builds.
    fn tried(
        model: &Value,
        refused: &[&str],
        wrong: &[&str],
        places: &[u32],
    ) -> (Outcome, Vec<String>, Value, usize) {
        let folder = tempfile::tempdir().unwrap();
        let cli = folder.path().join("cli");
        let bodies: Vec<String> = places
            .iter()
            .map(|x| {
                format!(
                    "{{\"name\":\"Seed (Block)\",\"volume_mm3\":'$v',\"area_mm2\":600,\"center_of_mass\":[{},5,5],\"bbox\":{{\"min\":[{x},0,0],\"max\":[{},10,10]}}}}",
                    x + 5,
                    x + 10
                )
            })
            .collect();
        std::fs::write(
            &cli,
            format!(
                r#"#!/bin/sh
echo build >> "$(dirname "$0")/builds"
for step in {}; do
  n=$(awk -v name="\"name\": \"$step" '/"command": /{{n++}} index($0, name){{print n; exit}}' "$2")
  if [ -n "$n" ]; then echo "error: step $n (solid.any): no $step" >&2; exit 1; fi
done
v=1000
for step in {}; do
  grep -q "\"name\": \"$step" "$2" && v=900
done
echo '{{"bodies":[{}]}}'
"#,
                refused.join(" "),
                wrong.join(" "),
                bodies.join(",")
            ),
        )
        .unwrap();
        std::fs::set_permissions(&cli, std::fs::Permissions::from_mode(0o755)).unwrap();
        let path = folder.path().join("model.json");
        std::fs::write(&path, model.to_string()).unwrap();
        let output = folder.path().join("s.json");
        let (outcome, _) = run_complete(&path, &output, Some(&cli), BTreeMap::new(), None).unwrap();
        let names = read_json(&output).unwrap()["commands"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|command| command["params"]["name"].as_str().map(str::to_string))
            .collect();
        let builds = std::fs::read_to_string(folder.path().join("builds")).unwrap();
        (
            outcome,
            names,
            read_json(&path).unwrap(),
            builds.lines().count(),
        )
    }

    fn has(names: &[String], step: &str) -> bool {
        names.iter().any(|name| name.starts_with(step))
    }

    #[test]
    fn the_saved_model_says_what_a_part_lost_and_why() {
        let (outcome, _, model, _) = tried(&offset_block(), &["Round1"], &[], &[0]);
        assert!(outcome == Outcome::Matches);
        let check = &model[CHECK];
        assert_eq!(check["compared"], json!(true));
        assert_eq!(check["wrong_bodies"], json!([]));
        assert_eq!(check["extra_bodies"], json!([]));
        // Only the version behind the second offset does without the fillet.
        assert_eq!(check["editable_steps"], json!(2));
        let tries = check["tries"].as_array().unwrap();
        assert_eq!(tries.len(), 1);
        assert_eq!(tries[0]["outcome"], "kept");
        assert_eq!(tries[0]["reason"], "");
        assert_eq!(tries[0]["part"], SINGLE_PART);
        let lost = &check["fell_back"][0];
        assert_eq!(lost["part"], json!(SINGLE_PART));
        assert_eq!(lost["version"], json!(1));
        // The first of its builds had the part's own steps.
        assert_eq!(lost["refused"][0]["name"], json!("Round1"));
        assert!(lost["refused"][0].get("version").is_none());
        let why = lost["refused"][0]["why"].as_str().unwrap();
        assert!(why.contains("no Round1"), "{why}");
        // A part that is right with all its steps has nothing to say.
        let (_, _, model, _) = tried(&offset_block(), &[], &[], &[0]);
        assert!(model.get(CHECK).is_none());
    }

    #[test]
    fn the_check_counts_fixed_changes_without_counting_their_rows_as_editable() {
        let mut model: Value =
            serde_json::from_str(include_str!("../../../tests/models/box.json")).unwrap();
        model["timeline"].as_array_mut().unwrap().extend([
            json!({"kind": "empty_base", "name": "Fillet1 (fixed, unchanged)", "fixed": true,
                "fixed_change": {"id": "t3", "name": "Fillet1"}}),
            json!({"kind": "empty_base", "name": "Fillet2 (fixed, unchanged)", "fixed": true,
                "fixed_change": {"id": "t4", "name": "Fillet2"}}),
        ]);
        let emitted = emit_parts(
            &model,
            &mut Versions::default(),
            &BTreeMap::new(),
            &BTreeSet::new(),
            &BTreeMap::new(),
            None,
        )
        .unwrap();
        assert_eq!(emitted.script[validate::FIXED], json!([SINGLE_PART]));
        let report = json!({"compared": true, "bodies": []});
        let check = check_of(
            &model,
            &emitted,
            &report,
            &BTreeMap::new(),
            &Versions::default(),
            None,
        )
        .unwrap();
        assert_eq!(check["editable_steps"], 1);
        assert_eq!(check["fixed_steps"], 2);
        let mut stored = emitted;
        stored.stored.push(solidcraft_emit::StoredPart {
            key: SINGLE_PART.into(),
            reason: "refused".into(),
        });
        let check = check_of(
            &model,
            &stored,
            &report,
            &BTreeMap::new(),
            &Versions::default(),
            Some(Vec::new()),
        )
        .unwrap();
        assert_eq!(check["fixed_steps"], 0);
        assert_eq!(check["editable_steps"], 0);
    }

    #[test]
    fn another_shape_is_reported_without_a_step_and_an_old_report_is_dropped() {
        let mut block = offset_block();
        let fields = block.as_object_mut().unwrap();
        fields.remove("other");
        fields.insert(CHECK.into(), json!({"editable_steps": 99}));
        let (_, _, model, _) = tried(&block, &[], &["Round1"], &[0]);
        let check = &model[CHECK];
        // The part is its finished shape now.
        assert_eq!(check["editable_steps"], json!(0));
        let refused = check["fell_back"][0]["refused"].as_array().unwrap();
        assert_eq!(refused.len(), 1);
        assert!(refused[0].get("step").is_none());
        let why = refused[0]["why"].as_str().unwrap();
        assert!(why.starts_with("its steps give another shape: "), "{why}");
        let (_, _, model, _) = tried(&block, &[], &[], &[0]);
        assert!(model.get(CHECK).is_none());
    }

    #[test]
    fn a_refused_offset_keeps_the_steps_after_it() {
        let (outcome, names, model, builds) = tried(&offset_block(), &["Offset1"], &[], &[0]);
        assert!(outcome == Outcome::Matches);
        assert_eq!(builds, 2);
        assert!(
            !has(&names, "Raise") && !has(&names, "Offset1"),
            "{names:?}"
        );
        for step in ["Outline", "Round1", "Offset2", "Slot", "Round2"] {
            assert!(has(&names, step), "{step}: {names:?}");
        }
        // The saved model is the version that was used, with its warnings alone.
        assert!(model.get("other").is_none());
        let notes = model["warnings"].to_string();
        assert!(notes.contains("SolidCraft refused it: "), "{notes}");
        assert!(notes.contains("no Offset1; 2 steps up to and including this one are kept as stored geometry, and the 4 steps after it stay editable"), "{notes}");
        assert!(!notes.contains("whole part says"), "{notes}");
        assert!(!notes.contains("kept as stored shape"), "{notes}");
    }

    /// A block with four fillets and a version behind each of the first three.
    fn rounded_block() -> Value {
        let mut model = offset_block();
        let raise = model["timeline"][1].clone();
        let sketch = model["timeline"][0].clone();
        let round = |number: usize| {
            json!({"kind":"fillet", "name":format!("Round{number}"),
                "edge_sets":[{"radius_mm":2, "edges":[{"point":[0, 0, number]}]}]})
        };
        let version = |cut: usize| {
            let mut start = model["stored"].clone();
            start["id"] = json!(format!("t{cut}_start"));
            let mut timeline = vec![start];
            timeline.extend((cut + 1..=4).map(round));
            json!({"without": [format!("Round{cut}")], "timeline": timeline,
                "warnings": [format!("Block/Round{cut}: FilletFeature Round{cut}: this version of the part does without the step; the steps after it stay editable")]})
        };
        let other: Vec<Value> = (1..=3).map(version).collect();
        let mut timeline = vec![sketch, raise];
        timeline.extend((1..=4).map(round));
        model["timeline"] = Value::Array(timeline);
        model["other"] = Value::Array(other);
        model
    }

    #[test]
    fn a_refused_fillet_keeps_the_steps_behind_it_wherever_it_is() {
        for (refused, kept) in [
            ("Round1", &["Round2", "Round3", "Round4"][..]),
            ("Round2", &["Round3", "Round4"][..]),
            ("Round3", &["Round4"][..]),
        ] {
            let (outcome, names, model, builds) = tried(&rounded_block(), &[refused], &[], &[0]);
            assert!(outcome == Outcome::Matches);
            assert_eq!(builds, 2, "{refused}");
            let rounds = names.iter().filter(|name| name.starts_with("Round"));
            assert_eq!(rounds.count(), kept.len(), "{names:?}");
            assert!(kept.iter().all(|step| has(&names, step)), "{names:?}");
            let notes = model["warnings"].to_string();
            assert!(notes.contains("SolidCraft refused it: "), "{notes}");
        }
        // The last one has no version, so the steps before it stay in front of the finished shape.
        let (outcome, names, model, builds) = tried(&rounded_block(), &["Round4"], &[], &[0]);
        assert!(outcome == Outcome::Matches && builds == 2);
        assert!(has(&names, "Round3") && !has(&names, "Round4"), "{names:?}");
        let notes = model["warnings"].to_string();
        assert!(notes.contains("kept as stored shape"), "{notes}");
        assert!(
            notes.contains("changing them doesn't change the part"),
            "{notes}"
        );
    }

    #[test]
    fn the_best_version_whose_shape_is_right_is_taken() {
        // The version with the most steps gives another shape, because of its second fillet.
        let (outcome, names, _, builds) = tried(&rounded_block(), &["Round1"], &["Round2"], &[0]);
        assert!(outcome == Outcome::Matches);
        assert_eq!(builds, 3);
        assert!(!has(&names, "Round2") && has(&names, "Round3"), "{names:?}");
    }

    /// Run `complete` on the block with four fillets. The stand-in SolidCraft finds a corner at the
    /// middle of an edge of the second one, and refuses the steps in `refused`.
    fn with_a_corner(refused: &str) -> (Vec<String>, Value) {
        let folder = tempfile::tempdir().unwrap();
        let cli = folder.path().join("cli");
        std::fs::write(
            &cli,
            format!(
                r#"#!/bin/sh
at() {{ awk -v text="$1" '/"command": /{{n++}} index($0, text){{print n; exit}}' "$2"; }}
n=$(at '7.125' "$2")
if [ -n "$n" ]; then
  echo "error: step $n (solid.fillet): the point (0, 7.125, 2) is where 2 edges meet: give a point along one edge, such as its midpoint" >&2
  exit 1
fi
n=$(at '"name": "{refused}' "$2")
if [ -n "$n" ]; then echo "error: step $n (solid.fillet): no" >&2; exit 1; fi
echo '{{"bodies":[{{"name":"Seed","volume_mm3":1000,"area_mm2":600,"center_of_mass":[5,5,5]}}]}}'
"#
            ),
        )
        .unwrap();
        std::fs::set_permissions(&cli, std::fs::Permissions::from_mode(0o755)).unwrap();
        let mut model = rounded_block();
        let (middle, other) = (json!([0, 7.125, 2]), json!([0, 3.25, 2]));
        model["timeline"][3]["edge_sets"][0]["edges"][0]["point"] = middle.clone();
        model["timeline"][3]["other_points"] = json!([{"point": middle, "instead": other}]);
        // The version behind the first fillet has the same step.
        model["other"][0]["timeline"][1] = model["timeline"][3].clone();
        let path = folder.path().join("model.json");
        std::fs::write(&path, model.to_string()).unwrap();
        let output = folder.path().join("s.json");
        let (outcome, _) = run_complete(&path, &output, Some(&cli), BTreeMap::new(), None).unwrap();
        assert!(outcome == Outcome::Matches);
        let names = read_json(&output).unwrap()["commands"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|command| command["params"]["name"].as_str().map(str::to_string))
            .collect();
        (names, read_json(&path).unwrap())
    }

    #[test]
    fn a_corner_at_the_middle_of_an_edge_costs_no_step() {
        let (names, model) = with_a_corner("nothing");
        for step in ["Raise", "Round1", "Round2", "Round3", "Round4"] {
            assert!(has(&names, step), "{step}: {names:?}");
        }
        let notes = model["warnings"].to_string();
        assert!(
            notes.contains("so the edge is given by another point on it"),
            "{notes}"
        );
        assert!(!notes.contains("kept as stored shape"), "{notes}");

        // Another step is refused then, and the version behind it still has the new point.
        let (names, _) = with_a_corner("Round1");
        assert!(!has(&names, "Round1") && has(&names, "Round2"), "{names:?}");
    }

    /// The block with two other ways to write its first fillet.
    fn fillet_block() -> Value {
        let mut model = offset_block();
        let round = model["timeline"][3].clone();
        let way = |names: [&str; 2]| {
            let steps = names.map(|name| {
                let mut step = round.clone();
                step["name"] = json!(name);
                step
            });
            json!({ "steps": steps })
        };
        model["timeline"][3]["other_ways"] =
            json!([way(["Inner1", "Outer1"]), way(["One1", "Two1"])]);
        model
    }

    #[test]
    fn a_refused_fillet_is_written_as_several_steps() {
        // The first way gives another shape in the second round, so the next one is taken.
        for (wrong, used, builds) in [
            (&[][..], ["Inner1", "Outer1"], 2),
            (&["Inner1"], ["One1", "Two1"], 3),
        ] {
            let (outcome, names, model, built) = tried(&fillet_block(), &["Round1"], wrong, &[0]);
            assert!(outcome == Outcome::Matches);
            assert_eq!(built, builds);
            for step in ["Raise", "Offset1", used[0], used[1], "Offset2", "Round2"] {
                assert!(has(&names, step), "{step}: {names:?}");
            }
            assert!(!has(&names, "Round1"), "{names:?}");
            let notes = model["warnings"].to_string();
            let said = format!("so it's written as 2 steps: {}, {}", used[0], used[1]);
            assert!(notes.contains(&said), "{notes}");
            assert!(model["timeline"][3].get("other_ways").is_none());
        }
    }

    #[test]
    fn a_fillet_that_no_way_makes_leaves_a_version_or_the_stored_shape() {
        let refused = ["Round1", "Inner1", "One1"];
        let (outcome, names, _, builds) = tried(&fillet_block(), &refused, &[], &[0]);
        assert!(outcome == Outcome::Matches);
        assert_eq!(builds, 4);
        assert!(!has(&names, "Raise") && has(&names, "Slot"), "{names:?}");

        let mut model = fillet_block();
        model.as_object_mut().unwrap().remove("other");
        let (outcome, names, model, builds) = tried(&model, &refused, &[], &[0]);
        assert!(outcome == Outcome::Matches);
        assert_eq!(builds, 4);
        assert!(has(&names, "Offset1"), "{names:?}");
        for step in ["Round1", "Inner1", "One1", "Slot"] {
            assert!(!has(&names, step), "{step}: {names:?}");
        }
        let notes = model["warnings"].to_string();
        assert!(notes.contains("kept as stored shape"), "{notes}");
    }

    #[test]
    fn a_way_that_was_never_compared_is_not_kept() {
        // The second fillet has no other way, and there is neither a version nor a stored shape.
        let mut model = fillet_block();
        model.as_object_mut().unwrap().remove("other");
        model.as_object_mut().unwrap().remove("stored");
        let (outcome, names, _, _) = tried(&model, &["Round1", "Round2"], &[], &[0]);
        assert!(outcome == Outcome::NotChecked);
        assert!(has(&names, "Round1") && !has(&names, "Inner1"), "{names:?}");
    }

    #[test]
    fn a_corner_cut_that_does_not_work_leaves_the_plain_chamfer() {
        let mut model = offset_block();
        let plain = json!({"kind":"chamfer", "name":"Edge1", "distance_mm":1, "body":"Seed",
            "edges":[[5,0,7], [10,5,7], [10,0,3]]});
        let mut cut = plain.clone();
        cut["flat_corners"] = json!([[10, 0, 7]]);
        cut["other_ways"] = json!([{"steps":[plain], "if_shape_differs":true,
            "note":"Edge1: a pointed corner"}]);
        model["timeline"][3] = cut;
        let corner = [r"Edge1\ \(corners"];

        let (outcome, names, saved, builds) = tried(&model, &[], &[], &[0]);
        assert!(outcome == Outcome::Matches && builds == 1);
        assert!(has(&names, "Edge1 (corners)"), "{names:?}");
        assert!(!saved["warnings"].to_string().contains("a pointed corner"));

        // An older SolidCraft refuses the command, and another one could give another shape.
        for (refused, wrong) in [(&corner[..], &[][..]), (&[], &corner)] {
            let (outcome, names, saved, builds) = tried(&model, refused, wrong, &[0]);
            assert!(outcome == Outcome::Matches && builds == 2);
            assert!(has(&names, "Edge1"), "{names:?}");
            assert!(!has(&names, "Edge1 (corners)"), "{names:?}");
            assert!(has(&names, "Offset1") && has(&names, "Round2"), "{names:?}");
            assert!(saved["warnings"].to_string().contains("a pointed corner"));
        }
    }

    #[test]
    fn the_last_of_two_refused_offsets_leaves_the_steps_behind_it() {
        for refused in [&["Offset2"][..], &["Offset1", "Offset2"]] {
            let (outcome, names, model, builds) = tried(&offset_block(), refused, &[], &[0]);
            assert!(outcome == Outcome::Matches);
            assert_eq!(builds, refused.len() + 1);
            assert!(
                !has(&names, "Round1") && !has(&names, "Offset"),
                "{names:?}"
            );
            assert!(has(&names, "Slot") && has(&names, "Round2"), "{names:?}");
            // The sketch from before the cut is still there for the step that uses it.
            assert!(has(&names, "Outline"), "{names:?}");
            let text = model["timeline"][1]["step_bodies"][0]["step_text"].as_str();
            assert!(text.is_some_and(|text| !text.is_empty()));
        }
    }

    #[test]
    fn a_later_step_that_no_version_does_without_costs_no_build_of_one() {
        let (outcome, names, model, builds) = tried(&offset_block(), &["Round2"], &[], &[0]);
        assert!(outcome == Outcome::Matches);
        assert_eq!(builds, 2);
        assert!(has(&names, "Raise") && has(&names, "Offset2"), "{names:?}");
        assert!(!has(&names, "Round2"), "{names:?}");
        // The versions weren't used, so they say nothing.
        assert!(model.get("other").is_some());
        let notes = model["warnings"].to_string();
        assert!(notes.contains("kept as stored shape"), "{notes}");
        assert!(!notes.contains("does without the step"), "{notes}");
    }

    #[test]
    fn a_version_that_gives_another_shape_is_not_used() {
        // Only the last version is right: Offset2 spoils the shape.
        let (outcome, names, _, builds) = tried(&offset_block(), &["Offset1"], &["Offset2"], &[0]);
        assert!(outcome == Outcome::Matches);
        assert_eq!(builds, 3);
        assert!(!has(&names, "Offset") && has(&names, "Round2"), "{names:?}");
    }

    #[test]
    fn when_every_version_fails_the_part_keeps_what_stands_before_the_step() {
        let (outcome, names, model, builds) =
            tried(&offset_block(), &["Offset1"], &["Round2"], &[0]);
        assert!(outcome == Outcome::Matches);
        assert_eq!(builds, 4);
        assert!(has(&names, "Raise") && !has(&names, "Offset1"), "{names:?}");
        assert!(!has(&names, "Round2"), "{names:?}");
        let notes = model["warnings"].to_string();
        assert!(notes.contains("these steps: Raise."), "{notes}");
        // Without a finished shape its own steps come back, and the report says that they failed.
        let mut bare = offset_block();
        bare["other"][1]["timeline"][1] = bare["other"][0]["timeline"][1].clone();
        bare.as_object_mut().unwrap().remove("stored");
        let (outcome, names, _, _) = tried(&bare, &["Offset1"], &["Round2"], &[0]);
        assert!(outcome == Outcome::NotChecked);
        assert!(has(&names, "Raise") && has(&names, "Offset1"), "{names:?}");
    }

    #[test]
    fn a_part_placed_twice_is_handled_once() {
        let place = |number: u32, x: u32| {
            json!({"name": format!("Block:{number}"), "document": "c1", "suppressed": false,
                "grounded": false, "visible": true, "matrix_mm": [1, 0, 0, x, 0, 1, 0, 0, 0, 0, 1, 0]})
        };
        let model = json!({"schema": "dutchman-export.model/1", "source": {"document": "Top"},
            "timeline": [], "bodies": [], "warnings": [],
            "assembly": {"documents": {"c1": offset_block()}, "refusals": [],
                "occurrences": [place(1, 0), place(2, 100)]}});
        let (outcome, names, model, builds) = tried(&model, &["Offset1"], &[], &[0, 100]);
        assert!(outcome == Outcome::Matches);
        assert_eq!(builds, 2);
        let rounds = names.iter().filter(|name| name.starts_with("Round1"));
        assert_eq!(rounds.count(), 1, "{names:?}");
        let part = &model["assembly"]["documents"]["c1"];
        assert!(part.get("other").is_none());
        assert_eq!(part["warnings"].as_array().unwrap().len(), 1);
        let said = model["warnings"].to_string();
        assert_eq!(said.matches("SolidCraft refused it").count(), 1, "{said}");
    }

    /// An assembly of `parts`, each placed once, 100 mm apart along X.
    fn assembly(parts: &[(&str, Value)]) -> Value {
        let mut documents = serde_json::Map::new();
        let mut places = Vec::new();
        for (at, (name, part)) in parts.iter().enumerate() {
            let mut part = part.clone();
            part["source"]["document"] = json!(name);
            let key = format!("c{}", at + 1);
            documents.insert(key.clone(), part);
            places.push(json!({"name": format!("{name}:1"), "document": key,
                "suppressed": false, "grounded": false, "visible": true,
                "matrix_mm": [1, 0, 0, 100 * at, 0, 1, 0, 0, 0, 0, 1, 0]}));
        }
        json!({"schema": "dutchman-export.model/1", "source": {"document": "Top"},
            "timeline": [], "bodies": [], "warnings": [],
            "assembly": {"documents": documents, "refusals": [], "occurrences": places}})
    }

    /// What `complete` made of an assembly.
    struct Made {
        outcome: Outcome,
        text: String,
        script: Value,
        model: Value,
        /// The parts that each build had, with a space between them.
        builds: Vec<String>,
    }

    impl Made {
        /// The builds of the whole design of `parts` parts.
        fn whole(&self, parts: usize) -> usize {
            let all = |build: &&String| build.split(' ').count() == parts;
            self.builds.iter().filter(all).count()
        }

        fn alone(&self) -> Vec<&str> {
            let mut alone: Vec<&str> = self
                .builds
                .iter()
                .filter(|build| !build.contains(' '))
                .map(String::as_str)
                .collect();
            alone.sort_unstable();
            alone
        }
    }

    /// Run `complete` on an `assembly` of the parts in `names`, with at most `runs` of them built alone
    /// at the same time. The stand-in SolidCraft stops at each command with one of the texts in `refused`
    /// and builds a body for each part in its script. One in `broken` makes it fail when that part is
    /// alone. A build with a folder of its own for read files fails unless the folder is there, is empty,
    /// and is no other build's.
    fn made(model: &Value, names: &[&str], refused: &[&str], broken: &str, runs: usize) -> Made {
        let folder = tempfile::tempdir().unwrap();
        let cli = folder.path().join("cli");
        let mut script = String::from(
            r#"#!/bin/sh
here=$(dirname "$0")
own=$SOLIDCRAFT_IMPORT_CACHE_DIR
if [ -n "$own" ]; then
  if ! [ -d "$own" ] || [ -n "$(ls -A "$own")" ] || ! mkdir "$here/used-$(basename "$own")"; then
    echo "bad folder" >> "$here/problems"
  fi
  echo read > "$own/file"
  echo "$own" >> "$here/folders"
fi
built=
bodies=
"#,
        );
        for (at, name) in names.iter().enumerate() {
            let x = 100 * at;
            let body = json!({"name": format!("Seed ({name})"), "volume_mm3": 1000,
                "area_mm2": 600, "center_of_mass": [x + 5, 5, 5],
                "bbox": {"min": [x, 0, 0], "max": [x + 10, 10, 10]}});
            script.push_str(&format!(
                "if grep -q '\"name\": \"{name}\"' \"$2\"; then\n built=\"$built${{built:+ }}{name}\"\n bodies=\"$bodies${{bodies:+,}}\"'{body}'\nfi\n"
            ));
        }
        script.push_str("echo \"$built\" >> \"$here/builds\"\n");
        script.push_str(&format!(
            "if [ \"$built\" = '{broken}' ]; then echo 'a crash' >&2; exit 3; fi\n"
        ));
        // SolidCraft stops at the first command that it refuses.
        for text in refused {
            script.push_str(&format!(
                "n=$(awk -v text='{text}' '/\"command\": /{{n++}} index($0, text){{print n; exit}}' \"$2\")\n[ -n \"$n\" ] && [ \"$n\" -lt \"${{first:-999999}}\" ] && first=$n && what='{text}'\n"
            ));
        }
        script.push_str(
            r#"if [ -n "$first" ]; then echo "error: step $first (solid.any): no $what" >&2; exit 1; fi
echo '{"bodies":['"$bodies"']}'
"#,
        );
        std::fs::write(&cli, script).unwrap();
        std::fs::set_permissions(&cli, std::fs::Permissions::from_mode(0o755)).unwrap();
        let path = folder.path().join("model.json");
        std::fs::write(&path, model.to_string()).unwrap();
        let output = folder.path().join("s.json");
        let (outcome, text) =
            complete_with(&path, &output, Some(&cli), BTreeMap::new(), None, runs).unwrap();
        let lines = |name: &str| -> Vec<String> {
            std::fs::read_to_string(folder.path().join(name))
                .unwrap_or_default()
                .lines()
                .map(str::to_string)
                .collect()
        };
        assert!(lines("problems").is_empty());
        let builds = lines("builds");
        let folders = lines("folders");
        // The whole design uses the folder that its shapes were read into ahead.
        let alone = builds.iter().filter(|build| !build.contains(' ')).count();
        assert_eq!(folders.len(), alone, "{builds:?}");
        for own in folders {
            assert!(!Path::new(&own).exists(), "{own}");
        }
        Made {
            outcome,
            text,
            script: read_json(&output).unwrap(),
            model: read_json(&path).unwrap(),
            builds,
        }
    }

    /// Check that parts built alone, one or four at a time, change nothing but the number of builds.
    fn same_as_whole(model: &Value, names: &[&str], refused: &[&str]) -> Made {
        same_after(model, names, refused, |made| made)
    }

    /// The same, with `change` applied to each result before they are compared.
    fn same_after(
        model: &Value,
        names: &[&str],
        refused: &[&str],
        change: impl Fn(Made) -> Made,
    ) -> Made {
        let whole = change(made(model, names, refused, "none", 0));
        assert!(whole.alone().is_empty());
        let [one, four] = [1, 4].map(|runs| change(made(model, names, refused, "none", runs)));
        for made in [&one, &four] {
            assert!(made.outcome == whole.outcome);
            assert_eq!(made.text, whole.text);
            assert_eq!(made.script, whole.script);
            assert_eq!(made.model, whole.model);
        }
        assert_eq!(one.alone(), four.alone());
        four
    }

    #[test]
    fn a_step_refused_in_one_of_two_parts_costs_no_second_build_of_both() {
        let names = ["Block", "Peg"];
        let model = assembly(&[("Block", offset_block()), ("Peg", offset_block())]);
        let made = same_as_whole(&model, &names, &["Offset1 (Peg)"]);
        assert!(made.outcome == Outcome::Matches);
        assert_eq!(made.whole(2), 1, "{:?}", made.builds);
        assert_eq!(made.alone(), ["Block", "Peg", "Peg"]);
        // The other part keeps the step of the same name.
        let script = made.script.to_string();
        assert!(script.contains("Offset1 (Block)") && !script.contains("Offset1 (Peg)"));
    }

    #[test]
    fn several_refused_parts_give_the_same_notes_as_the_whole_design() {
        // A part with a version, one with another way, and one that is stored in the end.
        let names = ["Block", "Peg", "Cap"];
        let model = assembly(&[
            ("Block", offset_block()),
            ("Peg", fillet_block()),
            ("Cap", offset_block()),
        ]);
        let refused = ["Offset1 (Block)", "Round1 (Peg)", "Round2 (Cap)"];
        let made = same_as_whole(&model, &names, &refused);
        assert!(made.outcome == Outcome::Matches);
        assert_eq!(made.whole(3), 1, "{:?}", made.builds);
        let notes = made.model["warnings"].to_string();
        for said in ["no Offset1 (Block)", "no Round1 (Peg)", "no Round2 (Cap)"] {
            assert!(notes.contains(said), "{said}: {notes}");
        }
    }

    #[test]
    fn a_part_alone_counts_its_steps_as_in_the_whole_design_when_it_shares_parameters() {
        let mut part = offset_block();
        // Both are parts of the open Fusion design, which has one list of parameters.
        part["source"]["app"] = json!("fusion");
        // Only the first part has them in the whole design, and each one has them alone.
        part["parameters"] = json!([
            {"name": "wall", "kind": "user", "expression": "4 mm", "unit": "mm", "quantity": "length", "value": 4},
            {"name": "rim", "kind": "user", "expression": "wall / 2", "unit": "mm", "quantity": "length", "value": 2}]);
        let model = assembly(&[("Block", part.clone()), ("Peg", part)]);
        let made = same_as_whole(&model, &["Block", "Peg"], &["Offset1 (Peg)"]);
        assert!(made.outcome == Outcome::Matches);
        assert_eq!(made.alone(), ["Block", "Peg", "Peg"]);
        let script = made.script.to_string();
        assert_eq!(script.matches("parameters.add").count(), 2, "{script}");
    }

    #[test]
    fn a_refused_cosmetic_thread_is_found_in_the_part_alone() {
        let names = ["Block", "Peg"];
        let mut part = offset_block();
        part.as_object_mut().unwrap().remove("other");
        part["timeline"] = json!([part["timeline"][0], part["timeline"][1],
            {"kind": "hole", "name": "Hole1", "hole_type": "simple", "diameter_mm": 5,
             "positions": [[2, 2, 7]], "direction": [0, 0, -1],
             "extent": {"type": "distance", "distance_mm": 3},
             "thread": {"modeled": false, "standard": "ISO Metric profile", "designation": "M6x1",
                "class": "6H", "right_handed": true}}]);
        let model = assembly(&[("Block", part.clone()), ("Peg", part)]);
        let plain = solidcraft_emit::emit(&model).unwrap();
        let thread = "\"thread\": \"M6x1\"";
        let written = serde_json::to_string_pretty(&plain.script).unwrap();
        assert!(written.contains(thread), "{written} {:?}", plain.warnings);
        let made = same_as_whole(&model, &names, &[thread]);
        assert!(made.outcome == Outcome::Matches);
        assert_eq!(made.whole(2), 1, "{:?}", made.builds);
        // One sentence for both holes, as they have the same thread.
        let notes = made.model["warnings"].to_string();
        assert!(
            notes.contains("Hole1 (Block), Hole1 (Peg): the cosmetic thread"),
            "{notes}"
        );
    }

    #[test]
    fn a_part_that_needs_another_is_left_to_the_whole_design() {
        let names = ["Block", "Peg", "Cap"];
        let parts = |cap: Value| {
            assembly(&[
                ("Block", offset_block()),
                ("Peg", offset_block()),
                ("Cap", cap),
            ])
        };
        // A step on a body of another part. Once the part has a body, such a step is refused, as no step
        // of the part states that name.
        let mut cap = offset_block();
        let steps = cap["timeline"].as_array_mut().unwrap();
        let mut round = steps.remove(3);
        round["body"] = json!("Seed (Peg)");
        steps.insert(1, round);
        let model = parts(cap);
        let text = solidcraft_emit::emit(&model).unwrap().script.to_string();
        assert!(text.contains("\"body\":\"Seed (Peg)\""), "{text}");
        assert_eq!(
            made(&model, &names, &[], "none", 4).alone(),
            ["Block", "Peg"]
        );

        // A joint between two parts, and a part without steps.
        let mut stored = offset_block();
        stored["timeline"] = json!([stored["stored"]]);
        stored.as_object_mut().unwrap().remove("other");
        let mut model = parts(stored);
        assert_eq!(
            made(&model, &names, &[], "none", 4).alone(),
            ["Block", "Peg"]
        );
        let end = |name: &str| json!({"occurrence": name, "point": [0, 0, 0], "x": [1, 0, 0], "z": [0, 0, 1]});
        model["assembly"]["joints"] = json!([{"name": "Joint1", "type": "rigid", "as_built": true,
            "a": end("Peg:1"), "b": end("Cap:1")}]);
        assert_eq!(made(&model, &names, &[], "none", 4).alone(), ["Block"]);
    }

    #[test]
    fn a_part_that_fails_alone_goes_into_the_whole_design_unchanged() {
        let names = ["Block", "Peg"];
        let model = assembly(&[("Block", offset_block()), ("Peg", offset_block())]);
        let refused = ["Offset1 (Peg)"];
        let whole = made(&model, &names, &refused, "none", 0);
        // `made` checks that the folder of the failed build is gone too.
        let broken = made(&model, &names, &refused, "Peg", 4);
        assert_eq!(broken.alone(), ["Block", "Peg"]);
        assert_eq!(broken.whole(2), whole.whole(2));
        assert!(broken.outcome == Outcome::Matches);
        assert_eq!((broken.text, broken.script), (whole.text, whole.script));
        assert_eq!(broken.model, whole.model);
    }

    #[test]
    fn a_step_that_nothing_can_replace_leaves_the_result_of_the_whole_design() {
        // Without versions and a stored shape, the build stops at the first part for good.
        let mut bare = offset_block();
        for field in ["other", "stored"] {
            bare.as_object_mut().unwrap().remove(field);
        }
        let names = ["Block", "Peg"];
        let model = assembly(&[("Block", bare), ("Peg", offset_block())]);
        // Built alone, the second part gets as far as a try, and the report accounts for it. The whole
        // design stops before that part. Nothing else may differ.
        let untried = |mut made: Made| {
            let kept: Vec<&str> = made
                .text
                .lines()
                .filter(|line| !line.starts_with("Peg: 1 try: "))
                .collect();
            made.text = kept.join("\n") + "\n";
            for part in made.model["assembly"]["documents"]
                .as_object_mut()
                .unwrap()
                .values_mut()
            {
                part.as_object_mut().unwrap().remove("tries");
            }
            made.model["check"].as_object_mut().unwrap().remove("tries");
            made
        };
        let made = same_after(
            &model,
            &names,
            &["Round1 (Block)", "Offset1 (Peg)"],
            untried,
        );
        assert!(made.outcome == Outcome::NotChecked);
    }
}
