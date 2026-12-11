//! The Dutchman cad-exporter module program for Fusion.
//!
//! Subcommands: `info`, `install-addin`, `open-docs`, `emit`, `validate`.

mod install;
mod validate;

use clap::{Parser, Subcommand};
use serde_json::{json, Value};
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
fn write_step_sidecars(model: &mut Value, output: &Path) -> Result<(), String> {
    let parent = output.parent().unwrap_or_else(|| Path::new("."));
    let stem = output
        .file_name()
        .and_then(|s| s.to_str())
        .ok_or("output filename is not UTF-8")?;
    let mut manifest = Vec::new();
    if let Some(timeline) = model.get_mut("timeline").and_then(Value::as_array_mut) {
        for (i, feature) in timeline.iter_mut().enumerate() {
            if let Some(bodies) = feature.get_mut("step_bodies").and_then(Value::as_array_mut) {
                for (j, body) in bodies.iter_mut().enumerate() {
                    if let Some(text) = body.get("step_text").and_then(Value::as_str) {
                        let relative = format!("{stem}.base-{i}-{j}.step");
                        std::fs::write(parent.join(&relative), text)
                            .map_err(|e| format!("cannot write STEP sidecar {relative}: {e}"))?;
                        manifest.push(json!({"path": relative, "body_name": body.get("name")}));
                        body["step_path"] = json!(relative);
                    }
                }
            }
        }
    }
    if !manifest.is_empty() {
        let path = parent.join(format!("{stem}.sidecars.json"));
        let text = serde_json::to_string_pretty(&manifest).map_err(|e| e.to_string())?;
        std::fs::write(&path, text).map_err(|e| format!("cannot write {}: {e}", path.display()))?;
    }
    Ok(())
}

fn run_emit(model: &Path, output: &Path) -> Result<(), String> {
    let mut model = read_json(model)?;
    write_step_sidecars(&mut model, output)?;
    let emitted = solidcraft_emit::emit(&model)?;
    for w in &emitted.warnings {
        eprintln!("warning: {w}");
    }
    let mut text = serde_json::to_string_pretty(&emitted.script).map_err(|e| e.to_string())?;
    text.push('\n');
    std::fs::write(output, text).map_err(|e| format!("cannot write {}: {e}", output.display()))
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
            let report = match &result {
                Ok(path) => json!({"installed": true, "path": path.display().to_string()}),
                Err(reason) => json!({"installed": false, "reason": reason}),
            };
            if as_json {
                println!("{report}");
            } else {
                match result {
                    Ok(path) => println!("Installed the add-in to {}", path.display()),
                    Err(reason) => println!("Not installed: {reason}"),
                }
            }
            Ok(ExitCode::SUCCESS)
        }
        Cmd::OpenDocs => {
            open_docs()?;
            Ok(ExitCode::SUCCESS)
        }
        Cmd::Emit { model, output } => {
            run_emit(&model, &output)?;
            Ok(ExitCode::SUCCESS)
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
