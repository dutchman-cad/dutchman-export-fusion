//! `install-addin`: copy the embedded add-in and this program into Fusion's AddIns folder.
//!
//! The add-in runs the copy beside it: Fusion started from the Dock or the Start menu does
//! not see a shell's `PATH`.

use include_dir::{include_dir, Dir};
use std::fs;
use std::path::{Path, PathBuf};

static ADDIN: Dir<'_> = include_dir!("$CARGO_MANIFEST_DIR/../../addin");

/// The folder name Fusion expects: it must match the add-in's manifest and
/// `.py` file name.
pub const ADDIN_FOLDER: &str = "DutchmanExport";

fn default_addins_dir() -> Result<PathBuf, String> {
    if cfg!(target_os = "windows") {
        let appdata = std::env::var_os("APPDATA")
            .ok_or_else(|| "the APPDATA folder is not set".to_string())?;
        Ok(PathBuf::from(appdata)
            .join("Autodesk")
            .join("Autodesk Fusion 360")
            .join("API")
            .join("AddIns"))
    } else if cfg!(target_os = "macos") {
        let home = std::env::var_os("HOME").ok_or_else(|| "HOME is not set".to_string())?;
        Ok(PathBuf::from(home)
            .join("Library")
            .join("Application Support")
            .join("Autodesk")
            .join("Autodesk Fusion 360")
            .join("API")
            .join("AddIns"))
    } else {
        Err("Fusion runs on Windows and macOS only; pass --app-dir to choose a folder.".to_string())
    }
}

fn skip(path: &Path) -> bool {
    path.components().any(|c| c.as_os_str() == "__pycache__")
        || path.extension().is_some_and(|e| e == "pyc")
}

fn write_dir(dir: &Dir<'_>, dest: &Path) -> std::io::Result<()> {
    for file in dir.files() {
        if skip(file.path()) {
            continue;
        }
        let target = dest.join(file.path());
        if let Some(parent) = target.parent() {
            fs::create_dir_all(parent)?;
        }
        fs::write(target, file.contents())?;
    }
    for sub in dir.dirs() {
        write_dir(sub, dest)?;
    }
    Ok(())
}

/// Where the program goes inside the add-in folder; the add-in looks here first.
fn program_path(target: &Path) -> PathBuf {
    target.join("bin").join(format!(
        "dutchman-export-fusion{}",
        std::env::consts::EXE_SUFFIX
    ))
}

/// Write the program by content, so a download mark on the source is not carried over.
fn write_program(program: &[u8], path: &Path) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(path, program)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(path, fs::Permissions::from_mode(0o755))?;
    }
    Ok(())
}

pub struct Installation {
    pub path: PathBuf,
    pub replaced: bool,
}

/// Install the add-in, reporting whether an earlier copy was replaced.
pub fn install_addin(app_dir: Option<&Path>) -> Result<Installation, String> {
    let addins = match app_dir {
        Some(dir) => dir.to_path_buf(),
        None => {
            let dir = default_addins_dir()?;
            let api = dir.parent().map(Path::to_path_buf).unwrap_or_default();
            if !api.is_dir() {
                return Err(
                    "Fusion's add-in folder was not found; start Fusion once, or pass --app-dir."
                        .to_string(),
                );
            }
            dir
        }
    };
    // Read before the old folder goes: this may be the copy inside it.
    let program = std::env::current_exe()
        .and_then(fs::read)
        .map_err(|e| format!("could not read this program: {e}"))?;
    install_into(&addins, &program)
}

fn install_into(addins: &Path, program: &[u8]) -> Result<Installation, String> {
    let target = addins.join(ADDIN_FOLDER);
    let replaced = target.exists();
    // The new copy is complete before the old one moves, and the old one comes back if the swap fails.
    let fresh = addins.join(format!(".{ADDIN_FOLDER}-new"));
    let old = addins.join(format!(".{ADDIN_FOLDER}-old"));
    for left in [&fresh, &old] {
        if left.exists() {
            fs::remove_dir_all(left)
                .map_err(|e| format!("could not remove {}: {e}", left.display()))?;
        }
    }
    let written = fs::create_dir_all(&fresh)
        .and_then(|()| write_dir(&ADDIN, &fresh))
        .and_then(|()| write_program(program, &program_path(&fresh)));
    if let Err(e) = written {
        let _ = fs::remove_dir_all(&fresh);
        return Err(format!("could not write to {}: {e}", addins.display()));
    }
    if replaced {
        if let Err(e) = fs::rename(&target, &old) {
            let _ = fs::remove_dir_all(&fresh);
            return Err(format!(
                "could not replace {}: {e}. Close Fusion and try again.",
                target.display()
            ));
        }
    }
    if let Err(e) = fs::rename(&fresh, &target) {
        let _ = fs::rename(&old, &target);
        let _ = fs::remove_dir_all(&fresh);
        return Err(format!("could not write to {}: {e}", target.display()));
    }
    // The new add-in is in place; a leftover copy is removed by the next install.
    let _ = fs::remove_dir_all(&old);
    Ok(Installation {
        path: target,
        replaced,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn replaces_earlier_addin_without_stale_files() {
        fs::create_dir_all(Path::new(env!("CARGO_MANIFEST_DIR")).join("../../.lane")).unwrap();
        let temp = tempfile::tempdir_in(Path::new(env!("CARGO_MANIFEST_DIR")).join("../../.lane"))
            .unwrap();
        let target = temp.path().join(ADDIN_FOLDER);
        fs::create_dir_all(target.join("extract")).unwrap();
        fs::write(target.join("obsolete.py"), b"old").unwrap();
        fs::write(target.join("extract/model.py"), b"old model").unwrap();
        let result = install_into(temp.path(), b"synthetic new executable").unwrap();
        assert!(result.replaced);
        assert_eq!(result.path, target);
        assert!(!target.join("obsolete.py").exists());
        assert_ne!(
            fs::read(target.join("extract/model.py")).unwrap(),
            b"old model"
        );
        assert_eq!(
            fs::read(program_path(&target)).unwrap(),
            b"synthetic new executable"
        );
        assert!(!temp.path().join(".DutchmanExport-new").exists());
        assert!(!temp.path().join(".DutchmanExport-old").exists());
    }

    #[test]
    fn installs_command_icons_and_release_checker() {
        let lane = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../.lane");
        fs::create_dir_all(&lane).unwrap();
        let temp = tempfile::tempdir_in(lane).unwrap();
        let target = install_into(temp.path(), b"executable").unwrap().path;
        for command in ["export", "about"] {
            for source in ["icon.svg", "icon-dark.svg"] {
                let path = format!("resources/{command}/{source}");
                let embedded = ADDIN.get_file(&path).unwrap();
                assert_eq!(fs::read(target.join(&path)).unwrap(), embedded.contents());
            }
            for size in [16, 32, 64] {
                for theme in ["", "-dark"] {
                    for scale in ["", "@2x"] {
                        let path = format!("resources/{command}/{size}x{size}{theme}{scale}.png");
                        let embedded = ADDIN.get_file(&path).unwrap();
                        assert_eq!(fs::read(target.join(&path)).unwrap(), embedded.contents());
                    }
                }
            }
        }
        assert!(target.join("extract/new_version.py").is_file());
    }

    #[test]
    fn fresh_install_and_reinstall_report_the_outcome() {
        fs::create_dir_all(Path::new(env!("CARGO_MANIFEST_DIR")).join("../../.lane")).unwrap();
        let temp = tempfile::tempdir_in(Path::new(env!("CARGO_MANIFEST_DIR")).join("../../.lane"))
            .unwrap();
        assert!(!install_into(temp.path(), b"first").unwrap().replaced);
        assert!(install_into(temp.path(), b"second").unwrap().replaced);
        assert_eq!(
            fs::read(program_path(&temp.path().join(ADDIN_FOLDER))).unwrap(),
            b"second"
        );
    }
}
