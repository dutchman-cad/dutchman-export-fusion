//! The Dutchman cad-exporter module program for Fusion.
//!
//! Subcommands: `info`, `install-addin`, `open-docs`, `emit`, `validate`, `complete`.

mod edge_bodies;
mod imports;
mod install;
mod kept;
mod surfaces;
mod validate;
mod versions;

use clap::{Parser, Subcommand};
use serde_json::{json, Value};
use solidcraft_emit::{part_name, Emitted, SINGLE_PART};
use std::collections::BTreeMap;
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
    let mut versions = Versions::default();
    let mut emitted = emit_parts(&model, &mut versions, &BTreeMap::new(), &forced)?;
    model = versions.applied(&model);
    write_script(&mut emitted, output)?;
    save_notes(model_path, &mut model, &emitted, versions.any_in_use())?;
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
    Differs,
    NotChecked,
}

/// Emit the model with the versions in use. A part that the emitter can't write from its steps goes
/// on to its next version before anything is built.
fn emit_parts(
    model: &Value,
    versions: &mut Versions,
    history: &BTreeMap<String, String>,
    forced: &BTreeMap<String, String>,
) -> Result<Emitted, String> {
    loop {
        match solidcraft_emit::emit_with(&with_history(versions.applied(model), history), forced) {
            Ok(emitted) => {
                if !versions.next_of_lost(model, &emitted, forced) {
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

/// Emit and validate, switching wrong parts to another version of their steps, and then to their
/// stored shape, until every body matches or nothing is left to switch. `forced` holds the parts to
/// store from the start. One build names every wrong part, so they are all switched together. Gives
/// the outcome and what each part came to.
fn run_complete(
    model_path: &Path,
    output: &Path,
    cli: Option<&Path>,
    mut forced: BTreeMap<String, String>,
    keep: Option<&Path>,
) -> Result<(Outcome, String), String> {
    let mut model = read_json(model_path)?;
    surfaces::drop_unreadable(&mut model, &validate::find_cli(cli))?;
    let mut written: Vec<PathBuf> = Vec::new();
    // The switched parts that keep sketches and steps before their stored shape, each with the
    // name of the step that stopped, or nothing.
    let mut history: BTreeMap<String, String> = BTreeMap::new();
    let mut versions = Versions::default();
    // The step and the reason that stopped a part's own steps, before any version was tried.
    let mut first: BTreeMap<String, (String, String)> = BTreeMap::new();
    // Every round tries one more version, switches at least one more part, or gives up a kept
    // history or the last version, so this ends.
    let (mut emitted, report) = loop {
        let mut emitted = emit_parts(&model, &mut versions, &history, &forced)?;
        let files = write_script(&mut emitted, output)?;
        for old in written {
            if !files.contains(&old) {
                // A file of an earlier round that the script no longer reads.
                let _ = std::fs::remove_file(old);
            }
        }
        written = files;
        // The script is written, so the export goes on even if it can't be checked.
        let report = loop {
            let report = validate::run(model_path, output, cli, &emitted.part_of_component, keep)
                .unwrap_or_else(|problem| validate::not_run(&problem));
            // A color of single faces and a cosmetic thread never decide how a part is written.
            let note = report.json["failed_step"]
                .as_u64()
                .and_then(|step| usize::try_from(step).ok())
                .and_then(|step| {
                    let problem = last_problem(&report.json);
                    validate::drop_face_color(&mut emitted.script, step, problem)
                        .or_else(|| validate::drop_hole_thread(&mut emitted.script, step, problem))
                });
            let Some(note) = note else {
                let untried = report.json["compared"] == json!(false)
                    && report.json.get("failed_step").is_none();
                if untried {
                    if let Some(note) = validate::drop_untried_threads(&mut emitted.script) {
                        emitted.infos.push(note);
                        write_commands(&emitted.script, output)?;
                    }
                }
                break report;
            };
            emitted.infos.push(note);
            write_commands(&emitted.script, output)?;
        };
        if report.ok {
            break (emitted, report);
        }
        // A part that is wrong with its history kept goes back to its stored shape alone.
        let kept = history.len();
        if let Some(wrong) = report.json["parts"].as_array() {
            history.retain(|key, _| !wrong.iter().any(|part| part == key));
        }
        if history.len() < kept {
            continue;
        }
        let stopped = report.json.get("failed_step").is_some();
        let command = report.json["failed_step"]
            .as_u64()
            .and_then(|step| usize::try_from(step).ok()?.checked_sub(1))
            .map(|at| &emitted.script["commands"][at]["params"]);
        let stopped_name = command.and_then(|params| params["name"].as_str());
        // A command that draws in a sketch names only that.
        let step = stopped_name.or(command.and_then(|params| params["sketch"].as_str()));
        let stopped_at = stopped_name.unwrap_or("").to_string();
        let mut found = validate::differences(&report.json).parts;
        let mut why = |key: &str| match found.remove(key) {
            _ if stopped => format!(
                "SolidCraft stopped at one of its steps: {}",
                last_problem(&report.json)
            ),
            Some(differs) => format!("its steps give another shape: {differs}"),
            None => format!(
                "SolidCraft could not build it from its steps: {}",
                last_problem(&report.json)
            ),
        };
        // First other ways to write the step, then the versions that do without it, and then the steps
        // before it and the stored shape.
        let mut moved = false;
        for (key, document) in solidcraft_emit::parts(&model) {
            let has_versions = versions::has_any(document);
            if !has_versions || !is_wrong(key, &emitted, &forced, &report.json) {
                continue;
            }
            let reason = why(key);
            if !versions.in_use(key) {
                first
                    .entry(key.to_string())
                    .or_insert_with(|| (stopped_at.clone(), reason.clone()));
            }
            match versions.next(document, key, step, last_problem(&report.json), &reason) {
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
        let switch = switchable(&model, &emitted, &forced, &report.json);
        let switch: Vec<String> = switch
            .into_iter()
            .filter(|key| !versions.in_use(key))
            .collect();
        if switch.is_empty() && !moved {
            if history.is_empty() {
                // Another way to write a step only counts when the finished body matches.
                let unproven = if report.json["compared"] == json!(false) {
                    versions.drop_ways()
                } else {
                    Vec::new()
                };
                if unproven.is_empty() {
                    break (emitted, report);
                }
                for (key, document) in solidcraft_emit::parts(&model) {
                    if let (true, Some((step, reason)), true) = (
                        unproven.iter().any(|part| part == key),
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
    };
    let outcome = if report.ok {
        Outcome::Matches
    } else if report.json["compared"] == json!(false) {
        Outcome::NotChecked
    } else {
        Outcome::Differs
    };
    // From here on a version is like the part itself, also in the saved model.
    model = versions.applied(&model);
    let notes = verdict(&model, &emitted, &report.json, outcome);
    emitted.warnings.extend(notes);
    let text = summary(&model, &emitted, &report.json);
    save_notes(model_path, &mut model, &emitted, versions.any_in_use())?;
    Ok((outcome, text))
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
    if !empty.is_empty() {
        lines.push(format!("parts without steps: {}", empty.len()));
        lines.append(&mut empty);
    }
    let wrong: Vec<String> = report["bodies"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|body| body["ok"] != json!(true))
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
                        println!("{action} at {}. In Fusion, open Utilities > Add-Ins and run DutchmanExport.", outcome.path.display());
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
                None,
            )?;
            println!(
                "{}",
                serde_json::to_string_pretty(&report.json).map_err(|e| e.to_string())?
            );
            Ok(if report.ok {
                ExitCode::SUCCESS
            } else {
                ExitCode::from(1)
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
        let (outcome, _) = run_complete(&path, &output, Some(&cli), BTreeMap::new(), None).unwrap();
        assert!(outcome == Outcome::Matches);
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
    fn a_later_step_that_no_version_does_without_gets_one_more_try() {
        let (outcome, names, model, builds) = tried(&offset_block(), &["Round2"], &[], &[0]);
        assert!(outcome == Outcome::Matches);
        assert_eq!(builds, 3);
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
}
