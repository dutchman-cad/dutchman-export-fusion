//! Runs the built program the way Dutchman does.

use serde_json::Value;
use std::path::PathBuf;
use std::process::Command;

const MODELS: [&str; 7] = [
    "extrude_object_offset",
    "box",
    "revolve",
    "box_fillet",
    "box_hole",
    "box_counterbore",
    "assembly_hole",
];

fn bin() -> Command {
    Command::new(env!("CARGO_BIN_EXE_dutchman-export-fusion"))
}

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
}

#[test]
fn info_matches_the_module_contract() {
    let out = bin().args(["info", "--json"]).output().expect("run");
    assert!(out.status.success());
    let v: Value = serde_json::from_slice(&out.stdout).expect("json");
    assert_eq!(v["schema"], "dutchman.module-info/1");
    assert_eq!(v["name"], "export-fusion");
    assert_eq!(v["kind"], "cad-exporter");
    assert_eq!(v["interface"], 1);
    assert_eq!(v["version"], env!("CARGO_PKG_VERSION"));
    assert_eq!(v["app"], "fusion");
    assert_eq!(v["title"], "Fusion exporter");
    assert_eq!(v["author"], "Dutchman contributors");
    assert_eq!(
        v["homepage"],
        "https://github.com/dutchman-cad/dutchman-export-fusion"
    );
    assert_eq!(v["license"], "Apache-2.0");
}

#[test]
fn install_addin_copies_the_addin_into_the_given_folder() {
    let dir = tempfile::tempdir().expect("tempdir");
    let out = bin()
        .args(["install-addin", "--json", "--app-dir"])
        .arg(dir.path())
        .output()
        .expect("run");
    assert!(out.status.success());
    let v: Value = serde_json::from_slice(&out.stdout).expect("json");
    assert_eq!(v["installed"], true);
    let root = dir.path().join("DutchmanExport");
    assert!(root.join("DutchmanExport.manifest").is_file());
    assert!(root.join("DutchmanExport.py").is_file());
    assert!(root.join("extract").join("__init__.py").is_file());
    assert_eq!(v["path"], root.display().to_string());
    // The add-in runs the program beside it, so a second install from that copy works too.
    let program = root.join("bin").join(format!(
        "dutchman-export-fusion{}",
        std::env::consts::EXE_SUFFIX
    ));
    let info = Command::new(&program).arg("info").output().expect("run");
    assert!(info.status.success());
}

#[test]
fn emit_writes_a_script_for_every_model() {
    let dir = tempfile::tempdir().expect("tempdir");
    for name in MODELS {
        let model = repo_root().join(format!("tests/models/{name}.json"));
        let out_path = dir.path().join(format!("{name}.solidcraft.json"));
        let status = bin()
            .arg("emit")
            .arg(&model)
            .arg("-o")
            .arg(&out_path)
            .status()
            .expect("run");
        assert!(status.success(), "{name}");
        let v: Value =
            serde_json::from_str(&std::fs::read_to_string(&out_path).expect("read")).expect("json");
        assert!(
            v["commands"].as_array().is_some_and(|c| !c.is_empty()),
            "{name}"
        );
    }
}

/// Needs SolidCraft: set SOLIDCRAFT_CLI to a solidcraft-cli binary.
#[test]
fn emitted_scripts_validate_against_solidcraft() {
    let Ok(cli) = std::env::var("SOLIDCRAFT_CLI") else {
        eprintln!("SOLIDCRAFT_CLI is not set; skipping");
        return;
    };
    let dir = tempfile::tempdir().expect("tempdir");
    for name in MODELS {
        let model = repo_root().join(format!("tests/models/{name}.json"));
        let script = dir.path().join(format!("{name}.solidcraft.json"));
        let status = bin()
            .arg("emit")
            .arg(&model)
            .arg("-o")
            .arg(&script)
            .status()
            .expect("run emit");
        assert!(status.success(), "{name}: emit");
        let out = bin()
            .arg("validate")
            .arg(&model)
            .arg(&script)
            .arg("--solidcraft-cli")
            .arg(&cli)
            .output()
            .expect("run validate");
        assert!(
            out.status.success(),
            "{name}: validate failed:\n{}",
            String::from_utf8_lossy(&out.stdout)
        );
    }
}

#[test]
fn unsupported_base_keeps_refusal_without_writing_sidecars() {
    let dir = tempfile::tempdir().unwrap();
    let model = dir.path().join("model.json");
    let script = dir.path().join("part.json");
    std::fs::write(
        &model,
        serde_json::to_string(&serde_json::json!({
            "schema": "dutchman-export.model/1", "timeline": [{
                "kind": "unsupported", "name": "Base", "fusion_type": "BaseFeature",
                "reason": "body identity mapping is unverified",
                "step_bodies": [{"name": "../../body", "step_text": "STEP payload"}]
            }]
        }))
        .unwrap(),
    )
    .unwrap();
    let result = bin()
        .arg("emit")
        .arg(&model)
        .arg("-o")
        .arg(&script)
        .output()
        .unwrap();
    assert!(result.status.success());
    assert!(String::from_utf8_lossy(&result.stderr).contains("identity mapping"));
    assert!(!dir.path().join("base-0-0.step").exists());
}

/// Real Fusion exports in `tests/release`. The rebuild check before each release reads the
/// same folder. Needs SolidCraft: set SOLIDCRAFT_CLI to a solidcraft-cli binary.
#[test]
fn release_exports_match_fusion_in_solidcraft() {
    let Ok(cli) = std::env::var("SOLIDCRAFT_CLI") else {
        eprintln!("SOLIDCRAFT_CLI is not set; skipping");
        return;
    };
    let dir = tempfile::tempdir().expect("tempdir");
    let mut checked = 0;
    for entry in std::fs::read_dir(repo_root().join("tests/release")).expect("folder") {
        let model = entry.expect("entry").path();
        let name = model.file_stem().expect("name").to_string_lossy();
        let script = dir.path().join(format!("{name}.solidcraft.json"));
        let status = bin()
            .arg("emit")
            .arg(&model)
            .arg("-o")
            .arg(&script)
            .status()
            .expect("run emit");
        assert!(status.success(), "{name}: emit");
        let out = bin()
            .arg("validate")
            .arg(&model)
            .arg(&script)
            .arg("--solidcraft-cli")
            .arg(&cli)
            .output()
            .expect("run validate");
        assert!(
            out.status.success(),
            "{name}: validate failed:\n{}",
            String::from_utf8_lossy(&out.stdout)
        );
        checked += 1;
    }
    assert!(checked >= 6, "only {checked} exports in tests/release");
}
