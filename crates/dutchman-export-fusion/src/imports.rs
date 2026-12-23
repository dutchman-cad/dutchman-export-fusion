//! Reads a script's stored shapes ahead of the build, several at a time.
//!
//! A build reads one shape after the other, and in a large assembly nearly all of its time goes
//! into reading and checking them. SolidCraft keeps what it read, by the file's contents, so a shape
//! that another run has read is ready when the build comes to it. The script and the design stay
//! the same. What can't be read here is read by the build, which then also says what is wrong.

use serde_json::{json, Value};
use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;

/// The files read so far: `complete` builds a script several times, mostly with the same files.
static READ: Mutex<Vec<(PathBuf, u64)>> = Mutex::new(Vec::new());

/// Below this many bytes of shapes, starting SolidCraft more often costs more than it saves.
const WORTH_IT: u64 = 2_000_000;
/// One run reads files of up to this many bytes together, or one larger file.
const GROUP: u64 = 1_000_000;
/// SolidCraft keeps the last 500 files it read. The build adds what isn't read here.
const KEPT: usize = 450;
/// Each run can take more than a gigabyte of memory.
const MOST_RUNS: usize = 4;

/// The imports of a script, each once, with the size of its file.
fn imports(script: &Value, size: impl Fn(&str) -> Option<u64>) -> Vec<(u64, Value)> {
    let mut seen = HashSet::new();
    script["commands"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|command| command["command"] == "file.insert_step")
        .filter_map(|command| {
            let path = command["params"]["path"].as_str()?;
            let bytes = size(path)?;
            seen.insert(path.to_string())
                .then(|| (bytes, command.clone()))
        })
        .collect()
}

/// The scripts that read them, the one with the most to read first. Empty when it isn't worth it.
/// Of more files than SolidCraft keeps, only the largest are read, and those last: the build then
/// pushes out the oldest, which are the quickest to read again.
fn groups(mut imports: Vec<(u64, Value)>) -> Vec<Value> {
    let total: u64 = imports.iter().map(|(bytes, _)| bytes).sum();
    if total < WORTH_IT || imports.len() < 2 {
        return Vec::new();
    }
    imports.sort_by_key(|(bytes, _)| std::cmp::Reverse(*bytes));
    if imports.len() > KEPT {
        imports.truncate(KEPT);
        imports.reverse();
    }
    let mut groups: Vec<(u64, Vec<Value>)> = Vec::new();
    for (bytes, command) in imports {
        match groups.last_mut() {
            Some((sum, commands)) if *sum + bytes <= GROUP => {
                *sum += bytes;
                commands.push(command);
            }
            _ => groups.push((bytes, vec![command])),
        }
    }
    groups
        .into_iter()
        .map(|(_, commands)| json!({ "commands": commands }))
        .collect()
}

/// Read the shapes of `script`, whose files are relative to `folder`.
pub fn read_ahead(script: &Value, folder: &Path, cli: &str) {
    let mut found = imports(script, |path| {
        std::fs::metadata(folder.join(path))
            .ok()
            .map(|file| file.len())
    });
    if let Ok(mut read) = READ.lock() {
        found.retain(|(bytes, command)| {
            let path = command["params"]["path"].as_str().unwrap_or("");
            let file = (folder.join(path), *bytes);
            let new = !read.contains(&file);
            if new {
                read.push(file);
            }
            new
        });
    }
    let scripts = groups(found);
    let cores = std::thread::available_parallelism().map_or(1, usize::from);
    let runs = (cores / 2).min(MOST_RUNS).min(scripts.len());
    if runs < 2 {
        return;
    }
    let scratch = std::env::temp_dir().join(format!("dutchman-imports-{}", std::process::id()));
    if std::fs::create_dir_all(&scratch).is_err() {
        return;
    }
    let next = AtomicUsize::new(0);
    std::thread::scope(|scope| {
        for _ in 0..runs {
            scope.spawn(|| loop {
                let index = next.fetch_add(1, Ordering::Relaxed);
                let Some(part) = scripts.get(index) else {
                    break;
                };
                let file = scratch.join(format!("{index}.json"));
                if std::fs::write(&file, part.to_string()).is_err() {
                    break;
                }
                let mut command = Command::new(cli);
                command.arg("run").arg(&file).arg("--quiet");
                if !folder.as_os_str().is_empty() {
                    command.current_dir(folder);
                }
                let _ = command
                    .stdin(Stdio::null())
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .status();
            });
        }
    });
    let _ = std::fs::remove_dir_all(&scratch);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn import(path: &str) -> Value {
        json!({"command": "file.insert_step", "params": {"path": path, "names": "solid"}})
    }

    #[test]
    fn every_shape_is_read_once_and_the_largest_first() {
        let script = json!({"commands": [
            import("small"), import("large"), import("small"), import("gone"), import("middle"),
            {"command": "component.move_bodies", "params": {"path": "large"}}]});
        let size = |path: &str| match path {
            "small" => Some(300_000),
            "middle" => Some(600_000),
            "large" => Some(5_000_000),
            _ => None,
        };
        let found = groups(imports(&script, size));
        assert_eq!(
            found,
            [
                json!({"commands": [import("large")]}),
                json!({"commands": [import("middle"), import("small")]}),
            ]
        );
    }

    #[test]
    fn of_too_many_shapes_the_largest_are_read_last() {
        let many = (0..KEPT as u64 + 50).map(|n| (2 * GROUP + n, import(&n.to_string())));
        let found = groups(many.collect());
        assert_eq!(found.len(), KEPT);
        assert_eq!(found[0], json!({"commands": [import("50")]}));
        let last = (KEPT + 49).to_string();
        assert_eq!(found[KEPT - 1], json!({"commands": [import(&last)]}));
    }

    #[test]
    fn a_small_design_is_left_to_the_build() {
        let few = vec![(1000, import("a")), (1000, import("b"))];
        assert!(groups(few).is_empty());
        assert!(groups(vec![(9_000_000, import("only"))]).is_empty());
    }
}
