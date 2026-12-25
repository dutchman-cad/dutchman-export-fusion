//! Builds a script of stored shapes once for the comparison and for the design.
//!
//! In a large assembly nearly all of an export's time goes into building the script, and the
//! add-in built it twice: once to compare the bodies with Fusion's, and once more to save the
//! design. The comparison can save the design it measures, and the add-in then takes that one.
//! A file beside the design says which commands built it, so only the same build is taken.

use crate::runs::Ran;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

/// Only these are kept: scripts of placed stored shapes. A step that can fail would stop the
/// build that saves, and the comparison would then need a second build to say which one.
fn kept_command(command: &Value) -> bool {
    let id = command["command"].as_str().unwrap_or("");
    [
        "file.",
        "component.",
        "occurrence.",
        "appearance.",
        "browser.",
        "joint.",
    ]
    .iter()
    .any(|group| id.starts_with(group))
}

/// The commands the add-in saves the design with, and whether it then hides parts in the saved
/// design, for which it needs the result of each command.
fn saved_commands(script: &Value, hides_after: bool) -> Option<(Vec<Value>, bool)> {
    let mut commands = script["commands"].as_array()?.clone();
    if !commands.iter().all(kept_command) {
        return None;
    }
    let visibility = &script["occurrence_visibility"];
    if visibility.is_null() || !hides_after {
        return Some((commands, false));
    }
    let start = usize::try_from(visibility["fallback_start"].as_u64()?).ok()?;
    let end = usize::try_from(visibility["fallback_end"].as_u64()?).ok()?;
    if start > end || end > commands.len() {
        return None;
    }
    commands.drain(start..end);
    Some((commands, true))
}

/// Whether this SolidCraft can hide a placement by its path, as the add-in asks.
fn hides_by_path(cli: &str) -> bool {
    Command::new(cli)
        .args(["commands", "--id", "browser.visibility"])
        .stdin(Stdio::null())
        .output()
        .ok()
        .filter(|output| output.status.success())
        .and_then(|output| serde_json::from_slice::<Value>(&output.stdout).ok())
        .is_some_and(|schema| schema["input"]["properties"].get("paths").is_some())
}

fn read_json(path: &Path) -> Option<Value> {
    serde_json::from_str(&std::fs::read_to_string(path).ok()?).ok()
}

/// `name` with `suffix` added.
fn beside(path: &Path, suffix: &str) -> PathBuf {
    let mut name = path.as_os_str().to_owned();
    name.push(suffix);
    PathBuf::from(name)
}

/// Build `script`, save it as `design`, and give the measurement of its bodies. None when this
/// script isn't kept or the build didn't go through; the comparison then builds it as before. An error
/// is the reason why SolidCraft was stopped, and nothing should build the script again.
pub fn measure(script: &Path, cli: &str, design: &Path) -> Result<Option<Value>, String> {
    let mut stopped = None;
    let measured = build(script, cli, design, &mut stopped);
    match stopped {
        Some(why) => {
            let _ = std::fs::remove_file(design);
            Err(why)
        }
        None => Ok(measured),
    }
}

fn build(script: &Path, cli: &str, design: &Path, stopped: &mut Option<String>) -> Option<Value> {
    // Never leave a design of an earlier round to be taken.
    let stamp = beside(design, ".json");
    let _ = std::fs::remove_file(design);
    let _ = std::fs::remove_file(&stamp);
    let parsed = read_json(script)?;
    let hides_after = !parsed["occurrence_visibility"].is_null() && hides_by_path(cli);
    let (commands, needs_results) = saved_commands(&parsed, hides_after)?;
    let folder = script.parent().filter(|p| !p.as_os_str().is_empty());
    let design = std::env::current_dir().ok()?.join(design);
    std::fs::create_dir_all(design.parent()?).ok()?;
    let build = std::env::current_dir()
        .ok()?
        .join(beside(script, ".checked.json"));
    std::fs::write(&build, json!({ "commands": commands }).to_string()).ok()?;
    let report = beside(&design, ".report.json");
    // SolidCraft reads a script's stored files relative to its working folder.
    let mut solidcraft = |args: &[&std::ffi::OsStr]| {
        let mut command = Command::new(cli);
        command.args(args);
        if let Some(folder) = folder {
            command.current_dir(folder);
        }
        match crate::runs::output(&mut command).ok()? {
            Ran::Done(output) => Some(output).filter(|out| out.status.success()),
            Ran::Stopped(why) => {
                *stopped = Some(why);
                None
            }
        }
    };
    // With --results, `run` reports the commands and not the bodies.
    let mut args = vec![
        "run".as_ref(),
        build.as_os_str(),
        "--save".as_ref(),
        design.as_os_str(),
    ];
    if needs_results {
        args.extend::<[&std::ffi::OsStr; 2]>(["--results".as_ref(), "--quiet".as_ref()]);
    } else {
        args.extend::<[&std::ffi::OsStr; 2]>(["--json-out".as_ref(), report.as_os_str()]);
    }
    let built = solidcraft(&args);
    let _ = std::fs::remove_file(&build);
    let built = built.filter(|_| design.is_file())?;
    let (results, eval) = if needs_results {
        let results: Value = serde_json::from_slice(&built.stdout).ok()?;
        let measured = solidcraft(&["eval".as_ref(), design.as_os_str()])?;
        (results, serde_json::from_slice(&measured.stdout).ok()?)
    } else {
        let eval = read_json(&report);
        let _ = std::fs::remove_file(&report);
        (Value::Null, eval?)
    };
    let said = json!({"cli": cli, "commands": commands, "results": results});
    std::fs::write(&stamp, said.to_string()).ok()?;
    Some(eval)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn command(id: &str) -> Value {
        json!({"command": id, "params": {}})
    }

    #[test]
    fn only_placed_stored_shapes_are_kept() {
        let stored = json!({"commands": [command("component.create"), command("file.insert_step"),
            command("occurrence.copy"), command("appearance.assign")]});
        assert!(saved_commands(&stored, false).is_some());
        let steps = json!({"commands": [command("file.insert_step"), command("solid.fillet")]});
        assert!(saved_commands(&steps, false).is_none());
    }

    #[test]
    fn hiding_commands_are_left_to_the_saved_design() {
        let script = json!({"commands": [command("component.create"),
            command("browser.visibility"), command("component.activate")],
            "occurrence_visibility": {"fallback_start": 1, "fallback_end": 2}});
        let (commands, results) = saved_commands(&script, true).unwrap();
        assert_eq!(
            commands,
            [command("component.create"), command("component.activate")]
        );
        assert!(results);
        let (all, results) = saved_commands(&script, false).unwrap();
        assert_eq!(all.len(), 3);
        assert!(!results);
    }
}
