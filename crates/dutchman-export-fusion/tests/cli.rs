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

/// A stand-in `solidcraft-cli` that measures a body as right only when the script reads a
/// stored shape.
#[cfg(unix)]
#[test]
fn complete_switches_a_wrong_part_to_its_stored_shape() {
    use std::os::unix::fs::PermissionsExt;
    let dir = tempfile::tempdir().unwrap();
    let model_path = dir.path().join("model.json");
    let script = dir.path().join("part.json");
    let cli = dir.path().join("fake-cli");
    let base: Value = serde_json::from_str(
        &std::fs::read_to_string(repo_root().join("tests/models/base_step.json")).unwrap(),
    )
    .unwrap();
    let mut model: Value = serde_json::from_str(
        &std::fs::read_to_string(repo_root().join("tests/models/box.json")).unwrap(),
    )
    .unwrap();
    model["stored"] = base["timeline"][0].clone();
    model["bodies"] = serde_json::json!([{"name": "Seed", "volume_mm3": 1000.0,
        "area_mm2": 600.0, "center_of_mass_mm": [5.0, 5.0, 5.0]}]);
    std::fs::write(&model_path, model.to_string()).unwrap();
    std::fs::write(
        &cli,
        r#"#!/bin/sh
volume=900.0
grep -q file.insert_step "$2" && volume=1000.0
printf '{"bodies":[{"name":"Seed","volume_mm3":%s,"area_mm2":600.0,"center_of_mass":[5,5,5],"bbox":{"min":[0,0,0],"max":[10,10,10]}}]}' "$volume"
"#,
    )
    .unwrap();
    std::fs::set_permissions(&cli, std::fs::Permissions::from_mode(0o755)).unwrap();
    let out = bin()
        .arg("complete")
        .arg(&model_path)
        .arg("-o")
        .arg(&script)
        .arg("--solidcraft-cli")
        .arg(&cli)
        .output()
        .unwrap();
    let text = String::from_utf8_lossy(&out.stdout);
    assert!(out.status.success(), "{text}");
    assert!(text.contains("parts kept as stored shapes: 1"), "{text}");
    assert!(text.contains("its bodies did not match"), "{text}");
    assert!(text.contains("bodies still wrong: 0"), "{text}");
    assert!(dir.path().join("part.json.base-0-0.step").is_file());
}

/// A stand-in `solidcraft-cli` that notes what it was asked to read.
#[cfg(unix)]
#[test]
fn stored_shapes_are_read_ahead_and_the_script_stays_the_same() {
    use std::os::unix::fs::PermissionsExt;
    let dir = tempfile::tempdir().unwrap();
    let mut model: Value = serde_json::from_str(
        &std::fs::read_to_string(repo_root().join("tests/models/base_step.json")).unwrap(),
    )
    .unwrap();
    // Three shapes, each large enough for a run of its own.
    let seed = model["timeline"][0]["step_bodies"][0].clone();
    let shapes: Vec<Value> = ["One", "Two", "Three"]
        .iter()
        .map(|name| {
            let text = seed["step_text"].as_str().unwrap();
            let text = text.replace(
                "MANIFOLD_SOLID_BREP('Seed',",
                &format!("MANIFOLD_SOLID_BREP('{name}',"),
            );
            serde_json::json!({"name": name, "step_text": text + &" ".repeat(900_000)})
        })
        .collect();
    model["timeline"][0]["step_bodies"] = Value::from(shapes);
    let model_path = dir.path().join("model.json");
    std::fs::write(&model_path, model.to_string()).unwrap();
    let cli = dir.path().join("fake-cli");
    std::fs::write(
        &cli,
        "#!/bin/sh\necho \"$1 $(grep -o 'base-0-[0-9].step' \"$2\")\" >> asked.txt\nexit 1\n",
    )
    .unwrap();
    std::fs::set_permissions(&cli, std::fs::Permissions::from_mode(0o755)).unwrap();
    let emit = |script: &str, ahead: bool| {
        let mut command = bin();
        command
            .arg("emit")
            .arg(&model_path)
            .arg("-o")
            .arg(dir.path().join(script));
        if ahead {
            command.arg("--solidcraft-cli").arg(&cli);
        }
        // A run that fails is left to the build to report.
        assert!(command.output().unwrap().status.success());
        std::fs::read_to_string(dir.path().join(script)).unwrap()
    };
    let plain = emit("a.json", false);
    assert!(!dir.path().join("asked.txt").exists());
    assert_eq!(emit("b.json", true).replace("b.json.", "a.json."), plain);
    let cores = std::thread::available_parallelism().map_or(1, usize::from);
    if cores >= 4 {
        let asked = std::fs::read_to_string(dir.path().join("asked.txt")).unwrap();
        let mut asked: Vec<&str> = asked.lines().collect();
        asked.sort_unstable();
        assert_eq!(
            asked,
            [
                "run base-0-0.step",
                "run base-0-1.step",
                "run base-0-2.step"
            ]
        );
    }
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
