//! `install-addin`: copy the embedded add-in into Fusion's AddIns folder.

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

/// Install the add-in. `Ok(path)` is the installed folder; `Err` is one
/// sentence saying why nothing was installed.
pub fn install_addin(app_dir: Option<&Path>) -> Result<PathBuf, String> {
    let addins = match app_dir {
        Some(dir) => dir.to_path_buf(),
        None => {
            let dir = default_addins_dir()?;
            let api = dir.parent().map(Path::to_path_buf).unwrap_or_default();
            if !api.is_dir() {
                return Err(
                    "Fusion's API folder was not found; start Fusion once, or pass --app-dir."
                        .to_string(),
                );
            }
            dir
        }
    };
    let target = addins.join(ADDIN_FOLDER);
    if target.exists() {
        fs::remove_dir_all(&target)
            .map_err(|e| format!("could not replace {}: {e}", target.display()))?;
    }
    fs::create_dir_all(&target)
        .map_err(|e| format!("could not create {}: {e}", target.display()))?;
    write_dir(&ADDIN, &target)
        .map_err(|e| format!("could not write to {}: {e}", target.display()))?;
    Ok(target)
}
