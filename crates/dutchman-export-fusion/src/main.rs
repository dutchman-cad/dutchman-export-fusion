//! The Dutchman cad-exporter module program for Fusion.
//!
//! Subcommands: `info`, `install-addin`, `open-docs`, `emit`, `validate`, `complete`.

mod edge_bodies;
mod imports;
mod install;
mod surfaces;
mod validate;

use clap::{Parser, Subcommand};
use serde_json::{json, Value};
use solidcraft_emit::{part_name, Emitted};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};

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
        /// Leave out stored surface bodies that this solidcraft-cli can't read, and let it read the
        /// other stored shapes several at a time, so that the build after this finds them ready.
        #[arg(long)]
        solidcraft_cli: Option<PathBuf>,
    },
    /// Emit, validate, and switch wrong parts to their stored shape until every body
    /// matches or nothing changes.
    Complete {
        model: PathBuf,
        #[arg(short = 'o', long = "output")]
        output: PathBuf,
        /// Path to solidcraft-cli (default: $SOLIDCRAFT_CLI, then PATH).
        #[arg(long)]
        solidcraft_cli: Option<PathBuf>,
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
) -> Result<(), String> {
    let mut model = read_json(model_path)?;
    if cli.is_some() {
        surfaces::drop_unreadable(&mut model, &validate::find_cli(cli))?;
    }
    let mut forced = BTreeMap::new();
    for selector in stored {
        forced.insert(
            solidcraft_emit::resolve_part(&model, selector)?,
            "asked for with --stored".to_string(),
        );
    }
    let mut emitted = solidcraft_emit::emit_with(&model, &forced)?;
    write_script(&mut emitted, output)?;
    if cli.is_some() {
        let folder = output.parent().unwrap_or_else(|| Path::new(""));
        imports::read_ahead(&emitted.script, folder, &validate::find_cli(cli));
    }
    save_notes(model_path, &mut model, &emitted)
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
    let mut text = serde_json::to_string_pretty(&emitted.script).map_err(|e| e.to_string())?;
    text.push('\n');
    std::fs::write(output, text).map_err(|e| format!("cannot write {}: {e}", output.display()))?;
    Ok(written)
}

/// Persist emitter diagnostics in the same model the add-in and private report read, and
/// print them.
fn save_notes(model_path: &Path, model: &mut Value, emitted: &Emitted) -> Result<(), String> {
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
    if !unchanged {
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

/// The most comparisons `complete` makes. A step that stops the script is not one: nothing
/// was compared, and each such stop switches one more part.
const ROUNDS: usize = 3;

/// Emit and validate, switching wrong parts to their stored shape, then print what each
/// part came to. True when every body matches.
fn run_complete(model_path: &Path, output: &Path, cli: Option<&Path>) -> Result<bool, String> {
    let mut model = read_json(model_path)?;
    surfaces::drop_unreadable(&mut model, &validate::find_cli(cli))?;
    let mut forced: BTreeMap<String, String> = BTreeMap::new();
    let mut written: Vec<PathBuf> = Vec::new();
    let mut rounds = 0;
    let (emitted, report) = loop {
        let mut emitted = solidcraft_emit::emit_with(&model, &forced)?;
        let files = write_script(&mut emitted, output)?;
        for old in written {
            if !files.contains(&old) {
                // A file of an earlier round that the script no longer reads.
                let _ = std::fs::remove_file(old);
            }
        }
        written = files;
        let report = validate::run(model_path, output, cli)?;
        if report.ok {
            break (emitted, report);
        }
        let stopped = report.json.get("failed_step").is_some();
        if !stopped {
            rounds += 1;
        }
        let switch = switchable(&model, &emitted, &forced, &report.json);
        if switch.is_empty() || rounds >= ROUNDS {
            break (emitted, report);
        }
        let reason = if stopped {
            let problem = report.json["problems"][0].as_str().unwrap_or("");
            format!("SolidCraft stopped at one of its steps: {problem}")
        } else {
            "its bodies did not match".to_string()
        };
        for key in switch {
            forced.insert(key, reason.clone());
        }
    };
    print!("{}", summary(&model, &emitted, &report.json));
    save_notes(model_path, &mut model, &emitted)?;
    Ok(report.ok)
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
    if report.get("failed_step").is_some() {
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
        } => {
            run_emit(&model, &output, &stored, solidcraft_cli.as_deref())?;
            Ok(ExitCode::SUCCESS)
        }
        Cmd::Complete {
            model,
            output,
            solidcraft_cli,
        } => {
            let ok = run_complete(&model, &output, solidcraft_cli.as_deref())?;
            Ok(if ok {
                ExitCode::SUCCESS
            } else {
                ExitCode::from(1)
            })
        }
        Cmd::Validate {
            model,
            script,
            solidcraft_cli,
        } => {
            let report = validate::run(&model, &script, solidcraft_cli.as_deref())?;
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
