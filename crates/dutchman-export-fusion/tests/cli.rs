//! Runs the built program the way Dutchman does.

use serde_json::Value;
use std::path::PathBuf;
use std::process::Command;

const MODELS: [&str; 8] = [
    "extrude_object_offset",
    "box",
    "revolve",
    "box_fillet",
    "box_hole",
    "box_counterbore",
    "assembly_hole",
    "mirror_body_and_hole",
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

/// The files of stored shapes that the script `name` in `folder` reads. Each one has to be there.
#[cfg(unix)]
fn stored_files(folder: &std::path::Path, name: &str) -> Vec<String> {
    let text = std::fs::read_to_string(folder.join(name)).unwrap();
    let script: Value = serde_json::from_str(&text).unwrap();
    let commands = script["commands"].as_array().unwrap();
    let files: Vec<String> = commands
        .iter()
        .filter(|command| command["command"] == "file.insert_step")
        .map(|command| command["params"]["path"].as_str().unwrap().to_string())
        .collect();
    for file in &files {
        assert!(folder.join(file).is_file(), "{file}");
    }
    files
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
    assert!(
        text.contains(
            "its steps give another shape: body Seed volume is 900.00 mm3, not 1000.00 (10.000% off)"
        ),
        "{text}"
    );
    assert!(text.contains("bodies still wrong: 0"), "{text}");
    assert_eq!(stored_files(dir.path(), "part.json").len(), 1);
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
        // The comparison with Fusion asks too, with `eval`.
        let mut asked: Vec<&str> = asked
            .lines()
            .filter(|line| line.starts_with("run "))
            .collect();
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

#[cfg(unix)]
#[test]
fn a_script_of_stored_shapes_is_built_once_and_its_design_kept() {
    use std::os::unix::fs::PermissionsExt;
    let dir = tempfile::tempdir().unwrap();
    let model_path = dir.path().join("model.json");
    std::fs::copy(repo_root().join("tests/models/base_step.json"), &model_path).unwrap();
    let cli = dir.path().join("fake-cli");
    std::fs::write(
        &cli,
        r#"#!/bin/sh
echo "$1" >> "$(dirname "$0")/asked.txt"
[ "$1" = run ] || exit 1
while [ $# -gt 0 ]; do
  [ "$1" = --save ] && echo design > "$2"
  [ "$1" = --json-out ] && echo '{"bodies":[]}' > "$2"
  shift
done
"#,
    )
    .unwrap();
    std::fs::set_permissions(&cli, std::fs::Permissions::from_mode(0o755)).unwrap();
    let design = dir.path().join("checked/part.sc");
    let out = bin()
        .arg("complete")
        .arg(&model_path)
        .arg("-o")
        .arg(dir.path().join("part.json"))
        .arg("--solidcraft-cli")
        .arg(&cli)
        .arg("--keep-design")
        .arg(&design)
        .output()
        .unwrap();
    assert!(
        matches!(out.status.code(), Some(0 | 1 | 3)),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert_eq!(std::fs::read_to_string(&design).unwrap(), "design\n");
    let said: Value = serde_json::from_str(
        &std::fs::read_to_string(dir.path().join("checked/part.sc.json")).unwrap(),
    )
    .unwrap();
    let script: Value =
        serde_json::from_str(&std::fs::read_to_string(dir.path().join("part.json")).unwrap())
            .unwrap();
    assert_eq!(said["commands"], script["commands"]);
    let asked = std::fs::read_to_string(dir.path().join("asked.txt")).unwrap();
    assert_eq!(asked, "run\n");
}

/// An assembly of box parts, each with a stored shape, 100 mm apart along X.
#[cfg(unix)]
fn box_assembly(names: &[&str]) -> Value {
    let read = |name: &str| -> Value {
        serde_json::from_str(
            &std::fs::read_to_string(repo_root().join(format!("tests/models/{name}.json")))
                .unwrap(),
        )
        .unwrap()
    };
    let stored = read("base_step")["timeline"][0].clone();
    let mut documents = serde_json::Map::new();
    let mut occurrences = Vec::new();
    for (i, name) in names.iter().enumerate() {
        let mut part = read("box");
        part["source"]["document"] = serde_json::json!(name);
        part["stored"] = stored.clone();
        part["bodies"] = serde_json::json!([{"name": "Seed", "volume_mm3": 1000.0,
            "area_mm2": 600.0, "center_of_mass_mm": [5.0, 5.0, 5.0]}]);
        let key = format!("c{}", i + 1);
        documents.insert(key.clone(), part);
        occurrences.push(
            serde_json::json!({"name": format!("{name}:1"), "document": key,
            "suppressed": false, "grounded": false, "visible": true,
            "matrix_mm": [1, 0, 0, 100 * i, 0, 1, 0, 0, 0, 0, 1, 0]}),
        );
    }
    serde_json::json!({"schema": "dutchman-export.model/1", "timeline": [], "bodies": [],
        "assembly": {"documents": documents, "occurrences": occurrences, "refusals": []}})
}

/// A stand-in `solidcraft-cli` for `box_assembly`. A part named in `wrong` measures too small
/// unless the script reads its stored shape; one in `always` measures too small either way.
/// Each build adds a line to `builds` beside the program.
#[cfg(unix)]
fn fake_assembly_cli(
    folder: &std::path::Path,
    names: &[&str],
    wrong: &[&str],
    always: &[&str],
) -> PathBuf {
    use std::os::unix::fs::PermissionsExt;
    let mut script = String::from("#!/bin/sh\necho build >> \"$(dirname \"$0\")/builds\"\n");
    let mut bodies = Vec::new();
    let mut values = String::new();
    for (i, name) in names.iter().enumerate() {
        let n = i + 1;
        if always.contains(name) {
            script.push_str(&format!("v{n}=900.0\n"));
        } else if wrong.contains(name) {
            script.push_str(&format!(
                "v{n}=900.0\ngrep -q 'document-{n}/' \"$2\" && v{n}=1000.0\n"
            ));
        } else {
            script.push_str(&format!("v{n}=1000.0\n"));
        }
        let at = 100 * i;
        bodies.push(format!(
            "{{\"name\":\"Seed ({name})\",\"volume_mm3\":%s,\"area_mm2\":600.0,\
             \"center_of_mass\":[{},5,5],\"bbox\":{{\"min\":[{at},0,0],\"max\":[{},10,10]}}}}",
            at + 5,
            at + 10
        ));
        values.push_str(&format!(" \"$v{n}\""));
    }
    script.push_str(&format!(
        "printf '{{\"bodies\":[{}]}}'{values}\n",
        bodies.join(",")
    ));
    let cli = folder.join("fake-cli");
    std::fs::write(&cli, script).unwrap();
    std::fs::set_permissions(&cli, std::fs::Permissions::from_mode(0o755)).unwrap();
    cli
}

/// Run `complete` on a box assembly: the exit code, what it printed, and the number of builds.
#[cfg(unix)]
fn complete_assembly(
    folder: &std::path::Path,
    names: &[&str],
    wrong: &[&str],
    always: &[&str],
) -> (Option<i32>, String, usize) {
    let model = folder.join("model.json");
    std::fs::write(&model, box_assembly(names).to_string()).unwrap();
    let cli = fake_assembly_cli(folder, names, wrong, always);
    let out = bin()
        .arg("complete")
        .arg(&model)
        .arg("-o")
        .arg(folder.join("design.json"))
        .arg("--solidcraft-cli")
        .arg(&cli)
        .output()
        .unwrap();
    let text = format!(
        "{}{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    let builds =
        std::fs::read_to_string(folder.join("builds")).map_or(0, |lines| lines.lines().count());
    (out.status.code(), text, builds)
}

#[cfg(unix)]
#[test]
fn a_wrong_part_of_an_assembly_is_stored_and_the_rest_keeps_its_steps() {
    let dir = tempfile::tempdir().unwrap();
    let (code, text, builds) = complete_assembly(dir.path(), &["Block", "Peg"], &["Peg"], &[]);
    assert_eq!(code, Some(0), "{text}");
    assert_eq!(builds, 2, "{text}");
    assert!(text.contains("parts with editable steps: 1"), "{text}");
    assert!(
        text.contains("Peg: kept as stored shape: its steps give another shape: body Peg:1/Seed volume is 900.00 mm3, not 1000.00"),
        "{text}"
    );
    assert!(!text.contains("Block: kept"), "{text}");
    let stored = stored_files(dir.path(), "design.json");
    assert_eq!(stored.len(), 1, "{stored:?}");
    assert!(
        stored[0].starts_with("design.json.document-2/"),
        "{stored:?}"
    );
    assert!(!dir.path().join("design.json.document-1").exists());
}

#[cfg(unix)]
#[test]
fn two_wrong_parts_are_found_by_one_build() {
    let dir = tempfile::tempdir().unwrap();
    let names = ["Block", "Peg", "Cap"];
    let (code, text, builds) = complete_assembly(dir.path(), &names, &["Block", "Cap"], &[]);
    assert_eq!(code, Some(0), "{text}");
    // One build names both, and one more checks the result.
    assert_eq!(builds, 2, "{text}");
    assert!(text.contains("parts kept as stored shapes: 2"), "{text}");
    assert!(text.contains("parts with editable steps: 1"), "{text}");
    assert!(text.contains("bodies still wrong: 0"), "{text}");
}

#[cfg(unix)]
#[test]
fn right_parts_keep_their_steps_after_one_build() {
    let dir = tempfile::tempdir().unwrap();
    let (code, text, builds) = complete_assembly(dir.path(), &["Block", "Peg"], &[], &[]);
    assert_eq!(code, Some(0), "{text}");
    assert_eq!(builds, 1, "{text}");
    assert!(text.contains("parts with editable steps: 2"), "{text}");
    assert!(!text.contains("another shape"), "{text}");
    assert!(!text.contains("weren't checked"), "{text}");
}

#[cfg(unix)]
#[test]
fn a_part_that_still_differs_is_said_plainly() {
    let dir = tempfile::tempdir().unwrap();
    let (code, text, _) = complete_assembly(dir.path(), &["Block", "Peg"], &[], &["Peg"]);
    assert_eq!(code, Some(1), "{text}");
    assert!(
        text.contains("Peg: still differs from Fusion: body Peg:1/Seed volume is 900.00 mm3"),
        "{text}"
    );
}

#[cfg(unix)]
#[test]
fn emit_with_solidcraft_compares_the_parts_too() {
    let dir = tempfile::tempdir().unwrap();
    let names = ["Block", "Peg"];
    let model = dir.path().join("model.json");
    std::fs::write(&model, box_assembly(&names).to_string()).unwrap();
    let cli = fake_assembly_cli(dir.path(), &names, &["Block"], &[]);
    let out = bin()
        .arg("emit")
        .arg(&model)
        .arg("-o")
        .arg(dir.path().join("design.json"))
        .arg("--solidcraft-cli")
        .arg(&cli)
        .output()
        .unwrap();
    let text = String::from_utf8_lossy(&out.stdout);
    assert!(out.status.success(), "{text}");
    assert!(text.contains("parts kept as stored shapes: 1"), "{text}");
}

#[test]
fn without_solidcraft_the_report_says_the_steps_were_not_checked() {
    let dir = tempfile::tempdir().unwrap();
    let model = dir.path().join("model.json");
    std::fs::copy(repo_root().join("tests/models/box.json"), &model).unwrap();
    let script = dir.path().join("design.json");
    let out = bin()
        .arg("emit")
        .arg(&model)
        .arg("-o")
        .arg(&script)
        .output()
        .unwrap();
    assert!(out.status.success());
    let said = "The steps weren't checked against Fusion";
    assert!(String::from_utf8_lossy(&out.stderr).contains(said));

    // A SolidCraft that can't be run leaves the script, and nothing is called wrong.
    let out = bin()
        .arg("complete")
        .arg(&model)
        .arg("-o")
        .arg(&script)
        .arg("--solidcraft-cli")
        .arg(dir.path().join("no-such-cli"))
        .output()
        .unwrap();
    let text = String::from_utf8_lossy(&out.stderr);
    assert_eq!(out.status.code(), Some(3), "{text}");
    assert!(text.contains(said) && text.contains("cannot run"), "{text}");
    assert!(script.is_file());
}

/// How many timeline steps a script builds. Finished shape comes in through `file.` commands, so a
/// step that turned into stored geometry isn't counted.
fn steps_built(script: &Value) -> usize {
    let commands = script["commands"].as_array().expect("commands");
    commands
        .iter()
        .filter(|command| {
            let id = command["command"].as_str().unwrap_or("");
            let shapes = ["solid.", "surface.", "sheet.", "face."]
                .iter()
                .any(|group| id.starts_with(group));
            shapes && !(id == "solid.hole" && is_later_point(&command["params"]["name"]))
        })
        .count()
}

/// A hole at several points is one step, but one command per point: "Hole1_1", "Hole1_2". In an
/// assembly the part follows: "Hole1_2 (lid)".
fn is_later_point(name: &Value) -> bool {
    let name = name.as_str().unwrap_or("");
    let name = name.split(" (").next().unwrap_or(name);
    name.rsplit_once('_')
        .and_then(|(_, point)| point.parse::<usize>().ok())
        .is_some_and(|point| point > 1)
}

#[test]
fn a_hole_at_several_points_is_one_step_and_stored_shape_is_none() {
    let command =
        |id: &str, name: &str| serde_json::json!({"command": id, "params": {"name": name}});
    let script = serde_json::json!({"commands": [
        command("sketch.create", "Sketch1"),
        command("solid.extrude", "Extrude1 (lid)"),
        command("solid.hole", "Hole1_1 (lid)"),
        command("solid.hole", "Hole1_2 (lid)"),
        command("solid.hole", "Hole1_3 (lid)"),
        command("solid.hole", "Hole2"),
        command("file.insert_step", "__base_0_0"),
        command("face.delete", "DeleteFace1"),
    ]});
    assert_eq!(steps_built(&script), 4);
}

/// Real Fusion exports in `tests/release`, each with the number of steps that must come back as
/// real steps in `steps.json`. The rebuild check before each release reads the same folder.
/// The build and its comparison with Fusion need SolidCraft: set SOLIDCRAFT_CLI to a
/// solidcraft-cli binary.
#[test]
fn release_exports_match_fusion_in_solidcraft() {
    let cli = std::env::var("SOLIDCRAFT_CLI").ok();
    if cli.is_none() {
        eprintln!("SOLIDCRAFT_CLI is not set; only the steps are counted");
    }
    let folder = repo_root().join("tests/release");
    let table = std::fs::read_to_string(folder.join("steps.json")).expect("steps.json");
    let mut table: serde_json::Map<String, Value> = serde_json::from_str(&table).expect("table");
    let dir = tempfile::tempdir().expect("tempdir");
    let mut problems: Vec<String> = Vec::new();
    let mut checked = 0;
    for entry in std::fs::read_dir(&folder).expect("folder") {
        let source = entry.expect("entry").path();
        let file = source.file_name().expect("name").to_string_lossy();
        let Some(name) = file.strip_suffix(".model.json") else {
            continue;
        };
        checked += 1;
        // `emit` writes its notes into the model, so give it a copy.
        let model = dir.path().join(&*file);
        std::fs::copy(&source, &model).expect("copy");
        let script = dir.path().join(format!("{name}.solidcraft.json"));
        let out = bin()
            .arg("emit")
            .arg(&model)
            .arg("-o")
            .arg(&script)
            .output()
            .expect("run emit");
        let notes = String::from_utf8_lossy(&out.stderr);
        if !out.status.success() {
            problems.push(format!("{name}: emit failed:\n{notes}"));
            continue;
        }
        let text = std::fs::read_to_string(&script).expect("read");
        let steps = steps_built(&serde_json::from_str(&text).expect("json"));
        let expected = table.remove(name).and_then(|steps| steps.as_u64());
        eprintln!("{name}: {steps} real steps, {expected:?} expected");
        if expected != Some(steps as u64) {
            problems.push(format!(
                "{name}: {steps} real steps, but steps.json says {expected:?}:\n{notes}"
            ));
        }
        let Some(cli) = &cli else { continue };
        let out = bin()
            .arg("validate")
            .arg(&model)
            .arg(&script)
            .arg("--solidcraft-cli")
            .arg(cli)
            .output()
            .expect("run validate");
        if !out.status.success() {
            problems.push(format!(
                "{name}: validate failed:\n{}{}",
                String::from_utf8_lossy(&out.stdout),
                String::from_utf8_lossy(&out.stderr)
            ));
        }
    }
    problems.extend(
        table
            .keys()
            .map(|name| format!("{name}: in steps.json, but it has no file")),
    );
    assert!(problems.is_empty(), "{}", problems.join("\n"));
    assert!(checked >= 32, "only {checked} exports in tests/release");
}
