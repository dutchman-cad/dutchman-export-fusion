//! How many SolidCrafts run at the same time, how much one of them may take, and the new folders they
//! work in.

use serde_json::Value;
use std::io::{ErrorKind, Read};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Output, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};

/// More runs than this mostly wait for the memory and the disk.
const MOST: usize = 8;
/// As many at most where the system doesn't say how much memory is free. Fusion runs beside them there.
const MOST_UNKNOWN: usize = 4;
/// What one run may need. A run that reads large stored shapes takes more than a gigabyte, and a
/// computer that runs out of memory is slower than one that does less at a time.
const BYTES_EACH: u64 = 1_500_000_000;

/// SolidCraft isn't started with a script that has more stored bodies than this in files of their own. Its
/// memory grew with the square of their number: 0.7 GB for 500 and 11 GB for 3,000 surfaces. Another
/// number can be given in [`MOST_SINGLE_VARIABLE`].
const MOST_SINGLE: usize = 1500;
const MOST_SINGLE_VARIABLE: &str = "DUTCHMAN_MOST_SINGLE_FILES";
/// The key of a script that says why SolidCraft wasn't started with it, or was stopped. The add-in then
/// doesn't build a design from it either.
pub const NOT_BUILT: &str = "not_built";

/// How many stored bodies of a script are read from a file of their own. A file that is moved whole
/// counts as one, because the script doesn't say whether it holds a solid or several surfaces.
fn single_files(script: &Value) -> usize {
    let mut single = 0;
    // Whether a file is being read, and how many of its bodies were moved so far.
    let mut moved: Option<usize> = None;
    let commands = script["commands"].as_array().map_or(&[][..], Vec::as_slice);
    for command in commands {
        match command["command"].as_str().unwrap_or("") {
            "file.insert_step" | "file.insert_mesh" => {
                single += usize::from(moved == Some(1));
                moved = Some(0);
            }
            "component.move_bodies" | "component.move_features" => {
                moved = moved.map(|count| count + 1);
            }
            _ => {
                single += usize::from(moved == Some(1));
                moved = None;
            }
        }
    }
    single + usize::from(moved == Some(1))
}

/// Why SolidCraft isn't started with this script. None when it can be.
pub fn too_many(script: &Value) -> Option<String> {
    let most = std::env::var(MOST_SINGLE_VARIABLE)
        .ok()
        .and_then(|text| text.trim().parse().ok())
        .unwrap_or(MOST_SINGLE);
    more_than(script, most)
}

fn more_than(script: &Value, most: usize) -> Option<String> {
    let single = single_files(script);
    (single > most).then(|| {
        format!(
            "{single} stored bodies have a file of their own, and with more than {most} SolidCraft can use up the computer's memory, so it wasn't started"
        )
    })
}

/// What came of running SolidCraft.
pub enum Ran {
    Done(Output),
    /// It was ended here, for this reason.
    Stopped(String),
}

/// Run SolidCraft and take what it prints, as [`Command::output`] does. It is ended when it takes more
/// than three quarters of the computer's memory. Linux and macOS tell how much that is; on Windows it
/// can't be told here, and SolidCraft just runs.
pub fn output(command: &mut Command) -> std::io::Result<Ran> {
    command.stdin(Stdio::null());
    match total_bytes() {
        Some(total) => watched(command, total, taken, None),
        None => command.output().map(Ran::Done),
    }
}

/// Run within the remaining time for a version, including on systems without memory figures.
pub fn before(command: &mut Command, deadline: Instant) -> std::io::Result<Ran> {
    command.stdin(Stdio::null());
    watched(
        command,
        total_bytes().unwrap_or(u64::MAX),
        taken,
        Some(deadline),
    )
}

/// `taken` gives a process with all it started, and the memory these have together.
fn watched(
    command: &mut Command,
    total: u64,
    taken: impl Fn(u32) -> Option<(Vec<u32>, u64)>,
    deadline: Option<Instant>,
) -> std::io::Result<Ran> {
    fn all_of(mut from: impl Read + Send + 'static) -> std::thread::JoinHandle<Vec<u8>> {
        std::thread::spawn(move || {
            let mut text = Vec::new();
            let _ = from.read_to_end(&mut text);
            text
        })
    }
    let mut child = command
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()?;
    let stdout = child.stdout.take().map(all_of);
    let stderr = child.stderr.take().map(all_of);
    // A short run isn't held up, and a long one isn't asked more often than it can grow.
    let mut pause = Duration::from_millis(5);
    let status = loop {
        if let Some(status) = child.try_wait()? {
            break status;
        }
        if deadline.is_some_and(|limit| Instant::now() >= limit) {
            let all = taken(child.id()).map_or_else(Vec::new, |(all, _)| all);
            end(&mut child, &all);
            return Ok(Ran::Stopped("the reading time limit".into()));
        }
        if let Some((all, bytes)) = taken(child.id()) {
            if bytes > total / 4 * 3 {
                end(&mut child, &all);
                let gigabytes = |bytes: u64| bytes as f64 / 1e9;
                return Ok(Ran::Stopped(format!(
                    "SolidCraft took {:.1} of the computer's {:.1} GB of memory, so the export stopped it",
                    gigabytes(bytes),
                    gigabytes(total)
                )));
            }
        }
        std::thread::sleep(pause);
        pause = (pause * 2).min(Duration::from_millis(250));
    };
    let text = |reader: Option<std::thread::JoinHandle<Vec<u8>>>| {
        reader
            .and_then(|reader| reader.join().ok())
            .unwrap_or_default()
    };
    Ok(Ran::Done(Output {
        status,
        stdout: text(stdout),
        stderr: text(stderr),
    }))
}

/// End a run of ours, with what it started itself.
fn end(child: &mut Child, all: &[u32]) {
    let own = child.id();
    let others: Vec<String> = all
        .iter()
        .filter(|id| **id != own)
        .map(u32::to_string)
        .collect();
    let _ = child.kill();
    if !others.is_empty() {
        let _ = Command::new("kill")
            .arg("-KILL")
            .args(others)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
    let _ = child.wait();
}

/// The memory of this computer. None where the system doesn't tell it.
fn total_bytes() -> Option<u64> {
    if cfg!(target_os = "macos") {
        let said = said_by("/usr/sbin/sysctl", &["-n", "hw.memsize"])?;
        return said.trim().parse().ok();
    }
    let memory = std::fs::read_to_string("/proc/meminfo").ok()?;
    stated_bytes(&memory, "MemTotal:")
}

/// What a program of the system prints.
fn said_by(program: &str, args: &[&str]) -> Option<String> {
    let output = Command::new(program)
        .args(args)
        .stdin(Stdio::null())
        .output()
        .ok()?;
    let text = String::from_utf8(output.stdout).ok()?;
    output.status.success().then_some(text)
}

/// The process `id` with all it started, and the memory these have together. SolidCraft can be started by
/// a small program of its own.
fn taken(id: u32) -> Option<(Vec<u32>, u64)> {
    if cfg!(target_os = "macos") {
        return family(&said_by("/bin/ps", &["-axo", "pid=,ppid=,rss="])?, id);
    }
    let mut all = vec![id];
    let mut bytes = 0;
    let mut at = 0;
    while let Some(id) = all.get(at).copied() {
        at += 1;
        // One that has just ended has no memory any more.
        if let Ok(status) = std::fs::read_to_string(format!("/proc/{id}/status")) {
            // What was moved out to the disk counts too, or a full computer would look like a free one.
            bytes += stated_bytes(&status, "VmRSS:").unwrap_or(0)
                + stated_bytes(&status, "VmSwap:").unwrap_or(0);
        }
        for thread in std::fs::read_dir(format!("/proc/{id}/task"))
            .into_iter()
            .flatten()
            .flatten()
        {
            let children = std::fs::read_to_string(thread.path().join("children"));
            for child in children.unwrap_or_default().split_whitespace() {
                if let Ok(child) = child.parse() {
                    if !all.contains(&child) {
                        all.push(child);
                    }
                }
            }
        }
    }
    Some((all, bytes))
}

/// As [`taken`], from lines with a process, the one that started it, and its memory in KiB.
fn family(lines: &str, id: u32) -> Option<(Vec<u32>, u64)> {
    let rows: Vec<(u32, u32, u64)> = lines
        .lines()
        .filter_map(|line| {
            let mut fields = line.split_whitespace();
            Some((
                fields.next()?.parse().ok()?,
                fields.next()?.parse().ok()?,
                fields.next()?.parse().ok()?,
            ))
        })
        .collect();
    let mut all = vec![id];
    let mut at = 0;
    while let Some(parent) = all.get(at).copied() {
        at += 1;
        for (child, _, _) in rows.iter().filter(|(_, from, _)| *from == parent) {
            if !all.contains(child) {
                all.push(*child);
            }
        }
    }
    let kib: u64 = rows
        .iter()
        .filter(|(id, _, _)| all.contains(id))
        .map(|(_, _, kib)| kib)
        .sum();
    Some((all, kib.checked_mul(1024)?))
}

/// How many SolidCrafts to run at the same time: one for each processor but one, which is left for
/// Fusion and the rest of the computer, and only as many as the free memory holds. Windows and macOS
/// don't say here how much that is, so only half of the processors are used there, and no more than
/// [`MOST_UNKNOWN`]. SolidCraft builds a script on one core, so more runs than processors gain nothing.
pub fn at_once() -> usize {
    let cores = std::thread::available_parallelism().map_or(1, usize::from);
    let memory = std::fs::read_to_string("/proc/meminfo").ok();
    allowed(cores, memory.as_deref().and_then(free_bytes))
}

fn allowed(cores: usize, free: Option<u64>) -> usize {
    let runs = match free {
        Some(free) => {
            let by_memory = usize::try_from(free / BYTES_EACH).unwrap_or(MOST);
            cores.saturating_sub(1).min(by_memory)
        }
        None => (cores / 2).min(MOST_UNKNOWN),
    };
    runs.clamp(1, MOST)
}

/// The free memory that Linux states in /proc/meminfo.
fn free_bytes(meminfo: &str) -> Option<u64> {
    stated_bytes(meminfo, "MemAvailable:")
}

/// The number that Linux states behind `key`, in KiB.
fn stated_bytes(text: &str, key: &str) -> Option<u64> {
    let line = text.lines().find_map(|line| line.strip_prefix(key))?;
    let kib: u64 = line.split_whitespace().next()?.parse().ok()?;
    kib.checked_mul(1024)
}

/// A new, empty folder that is removed with everything in it when this goes, also after an error.
pub struct Folder(PathBuf);

impl Folder {
    pub fn new(purpose: &str) -> Result<Self, String> {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        loop {
            let number = NEXT.fetch_add(1, Ordering::Relaxed);
            let path = std::env::temp_dir().join(format!(
                "dutchman-{purpose}-{}-{number}",
                std::process::id()
            ));
            match std::fs::create_dir(&path) {
                Ok(()) => return Ok(Self(path)),
                // Left behind by a program that was stopped and had the same number.
                Err(error) if error.kind() == ErrorKind::AlreadyExists => {}
                Err(error) => return Err(format!("cannot create {}: {error}", path.display())),
            }
        }
    }

    pub fn path(&self) -> &Path {
        &self.0
    }
}

impl Drop for Folder {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn folders_left_behind_are_skipped_and_kept() {
        let first = Folder::new("left").unwrap();
        let name = first.path().file_name().unwrap().to_str().unwrap();
        let (stem, number) = name.rsplit_once('-').unwrap();
        let number: usize = number.parse().unwrap();
        // As from a program that was stopped and had the same process number.
        let left: Vec<PathBuf> = (1..=20)
            .map(|n| std::env::temp_dir().join(format!("{stem}-{}", number + n)))
            .collect();
        for folder in &left {
            std::fs::create_dir_all(folder).unwrap();
            std::fs::write(folder.join("old.json"), "{}").unwrap();
        }
        let next = Folder::new("left").unwrap();
        let empty = std::fs::read_dir(next.path()).unwrap().next().is_none();
        let kept = left.iter().all(|folder| folder.join("old.json").is_file());
        for folder in &left {
            let _ = std::fs::remove_dir_all(folder);
        }
        assert!(empty && kept && !left.iter().any(|folder| folder == next.path()));
    }

    #[test]
    fn files_that_no_other_body_shares_count_for_the_limit() {
        let one = |id: &str| json!({"command": id, "params": {}});
        let mut commands = Vec::new();
        for file in ["file.insert_step", "file.insert_step", "file.insert_mesh"] {
            commands.extend([
                one(file),
                one("component.move_bodies"),
                one("component.activate"),
            ]);
        }
        // A file that is moved whole, and one that two solids share.
        commands.extend([one("file.insert_step"), one("component.move_features")]);
        commands.extend([
            one("file.insert_step"),
            one("component.move_bodies"),
            one("component.move_bodies"),
        ]);
        let script = json!({ "commands": commands });
        assert_eq!(single_files(&script), 4);
        assert_eq!(more_than(&script, 4), None);
        let said = more_than(&script, 3).unwrap();
        assert!(
            said.starts_with("4 stored bodies have a file of their own"),
            "{said}"
        );
        assert!(said.contains("more than 3 SolidCraft"), "{said}");
    }

    #[cfg(unix)]
    #[test]
    fn a_version_deadline_ends_a_running_command() {
        let mut command = Command::new("sleep");
        command.arg("60");
        let Ran::Stopped(why) = before(&mut command, Instant::now()).unwrap() else {
            panic!("it wasn't stopped");
        };
        assert_eq!(why, "the reading time limit");
    }

    #[cfg(unix)]
    #[test]
    fn a_run_that_takes_too_much_memory_is_ended() {
        let mut long = Command::new("sleep");
        long.arg("60").stdin(Stdio::null());
        let much = |id: u32| Some((vec![id], 8_000_000_000));
        let Ran::Stopped(why) = watched(&mut long, 10_000_000_000, much, None).unwrap() else {
            panic!("it wasn't stopped");
        };
        assert!(why.contains("8.0 of the computer's 10.0 GB"), "{why}");
        let mut short = Command::new("sh");
        short.args(["-c", "echo out; echo err >&2; exit 3"]);
        let little = |id: u32| Some((vec![id], 7_000_000_000));
        let Ran::Done(output) = watched(&mut short, 10_000_000_000, little, None).unwrap() else {
            panic!("it was stopped");
        };
        assert_eq!(output.status.code(), Some(3));
        assert_eq!(
            (&output.stdout[..], &output.stderr[..]),
            (&b"out\n"[..], &b"err\n"[..])
        );
    }

    #[test]
    fn the_memory_of_a_run_is_that_of_all_it_started() {
        let lines = " 10 1 100\n 11 10 200\n 12 11 300\n 13 1 4000\n";
        assert_eq!(family(lines, 10), Some((vec![10, 11, 12], 600 * 1024)));
        assert_eq!(family(lines, 13), Some((vec![13], 4000 * 1024)));
    }

    #[test]
    fn processors_and_free_memory_limit_the_runs() {
        let gigabytes = |n: u64| Some(n * 1_000_000_000);
        for (cores, free, runs) in [
            (1, None, 1),
            (2, None, 1),
            (6, None, 3),
            (64, None, 4),
            (64, gigabytes(200), 8),
            (64, gigabytes(7), 4),
            (6, gigabytes(1), 1),
        ] {
            assert_eq!(allowed(cores, free), runs, "{cores} {free:?}");
        }
        let said = "MemTotal:       32000000 kB\nMemFree:  1000 kB\nMemAvailable:   2000000 kB\n";
        assert_eq!(free_bytes(said), Some(2_048_000_000));
        assert_eq!(free_bytes("MemTotal: 1 kB"), None);
    }

    #[test]
    fn a_folder_is_new_and_goes_with_its_files() {
        let first = Folder::new("test").unwrap();
        let second = Folder::new("test").unwrap();
        assert_ne!(first.path(), second.path());
        std::fs::write(first.path().join("file"), "text").unwrap();
        let path = first.path().to_path_buf();
        drop(first);
        assert!(!path.exists() && second.path().is_dir());
    }
}
