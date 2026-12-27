//! Runs the built program the way Dutchman does.

use serde_json::Value;
use std::path::PathBuf;
use std::process::Command;

const MODELS: [&str; 9] = [
    "extrude_object_offset",
    "sweep_3d",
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

/// With more single files than the limit, SolidCraft isn't started and the script says why.
#[cfg(unix)]
#[test]
fn a_script_with_too_many_single_files_is_written_and_not_built() {
    use std::os::unix::fs::PermissionsExt;
    let dir = tempfile::tempdir().unwrap();
    let mut model: Value = serde_json::from_str(
        &std::fs::read_to_string(repo_root().join("tests/models/base_step.json")).unwrap(),
    )
    .unwrap();
    let seed = model["timeline"][0]["step_bodies"][0].clone();
    let shapes: Vec<Value> = ["One", "Two", "Three"]
        .iter()
        .enumerate()
        .map(|(at, name)| {
            let text = seed["step_text"].as_str().unwrap();
            let text = text.replace(
                "MANIFOLD_SOLID_BREP('Seed',",
                &format!("MANIFOLD_SOLID_BREP('{name}',"),
            );
            // A record of its own keeps each file apart.
            let end = format!("#90{at}=NOTE{at}();\nENDSEC;\nEND-ISO");
            let text = text.replace("ENDSEC;\nEND-ISO", &end);
            serde_json::json!({"name": name, "step_text": text})
        })
        .collect();
    model["timeline"][0]["step_bodies"] = Value::from(shapes);
    let model_path = dir.path().join("model.json");
    std::fs::write(&model_path, model.to_string()).unwrap();
    let cli = dir.path().join("fake-cli");
    std::fs::write(
        &cli,
        "#!/bin/sh\necho \"$1\" >> \"$(dirname \"$0\")/asked.txt\"\necho '{\"bodies\":[]}'\n",
    )
    .unwrap();
    std::fs::set_permissions(&cli, std::fs::Permissions::from_mode(0o755)).unwrap();
    let complete = |most: &str| -> (Value, String) {
        let output = dir.path().join("part.json");
        let out = bin()
            .arg("complete")
            .arg(&model_path)
            .arg("-o")
            .arg(&output)
            .arg("--solidcraft-cli")
            .arg(&cli)
            .env("DUTCHMAN_MOST_SINGLE_FILES", most)
            .output()
            .unwrap();
        let said = String::from_utf8_lossy(&out.stdout).to_string()
            + &String::from_utf8_lossy(&out.stderr);
        let script = std::fs::read_to_string(output).unwrap();
        (serde_json::from_str(&script).unwrap(), said)
    };
    let asked = dir.path().join("asked.txt");
    let (script, said) = complete("2");
    let why = "3 stored bodies have a file of their own, and with more than 2 SolidCraft can use up the computer's memory, so it wasn't started";
    assert_eq!(script["not_built"], why);
    assert!(said.contains(why), "{said}");
    assert!(!asked.exists());
    assert_eq!(stored_files(dir.path(), "part.json").len(), 3);
    let (script, _) = complete("3");
    assert!(script.get("not_built").is_none());
    assert!(asked.exists());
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

/// A stand-in `solidcraft-cli` for `box_assembly`. It builds the parts that the script has. A part
/// named in `wrong` measures too small unless the script reads its stored shape; one in `always`
/// measures too small either way. Each build of all parts adds a line to `builds` beside the program,
/// and one of a single part to `alone`.
#[cfg(unix)]
fn fake_assembly_cli(
    folder: &std::path::Path,
    names: &[&str],
    wrong: &[&str],
    always: &[&str],
) -> PathBuf {
    use std::os::unix::fs::PermissionsExt;
    let mut script = String::from("#!/bin/sh\nbodies=\nparts=0\n");
    for (i, name) in names.iter().enumerate() {
        let n = i + 1;
        let volume = if always.contains(name) {
            "v=900.0\n".to_string()
        } else if wrong.contains(name) {
            format!("v=900.0\ngrep -q 'document-{n}/' \"$2\" && v=1000.0\n")
        } else {
            "v=1000.0\n".to_string()
        };
        let at = 100 * i;
        script.push_str(&format!(
            "if grep -q '\"name\": \"{name}\"' \"$2\"; then\nparts=$((parts+1))\n{volume}\
             bodies=\"$bodies${{bodies:+,}}\"'{{\"name\":\"Seed ({name})\",\"volume_mm3\":'$v',\"area_mm2\":600.0,\
             \"center_of_mass\":[{},5,5],\"bbox\":{{\"min\":[{at},0,0],\"max\":[{},10,10]}}}}'\nfi\n",
            at + 5,
            at + 10
        ));
    }
    script.push_str(&format!(
        "list=alone\n[ $parts = {} ] && list=builds\necho build >> \"$(dirname \"$0\")/$list\"\n\
         echo '{{\"bodies\":['\"$bodies\"']}}'\n",
        names.len()
    ));
    let cli = folder.join("fake-cli");
    std::fs::write(&cli, script).unwrap();
    std::fs::set_permissions(&cli, std::fs::Permissions::from_mode(0o755)).unwrap();
    cli
}

/// Run `complete` on a box assembly: the exit code, what it printed, and the number of builds
/// of the whole design.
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
    // The part's own builds find it out, and the whole design is only built to check the result.
    assert_eq!(builds, 1, "{text}");
    let alone = std::fs::read_to_string(dir.path().join("alone")).unwrap();
    assert_eq!(alone.lines().count(), 3, "{text}");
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
fn two_wrong_parts_are_found_without_a_build_of_the_whole_design() {
    let dir = tempfile::tempdir().unwrap();
    let names = ["Block", "Peg", "Cap"];
    let (code, text, builds) = complete_assembly(dir.path(), &names, &["Block", "Cap"], &[]);
    assert_eq!(code, Some(0), "{text}");
    assert_eq!(builds, 1, "{text}");
    assert!(text.contains("parts kept as stored shapes: 2"), "{text}");
    assert!(text.contains("parts with editable steps: 1"), "{text}");
    assert!(text.contains("bodies still wrong: 0"), "{text}");
}

#[cfg(unix)]
#[test]
fn right_parts_keep_their_steps_after_one_build_of_the_whole_design() {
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

/// Run the program on a model file with this content: the exit code and what it printed as an
/// error or a warning. A crash fails the test, whatever the model holds.
fn emit_bytes(folder: &std::path::Path, content: &[u8], options: &[&str]) -> (i32, String) {
    let model = folder.join("model.json");
    std::fs::write(&model, content).unwrap();
    let out = bin()
        .arg("emit")
        .arg(&model)
        .arg("-o")
        .arg(folder.join("design.json"))
        .args(options)
        .output()
        .unwrap();
    without_crash(&out)
}

fn without_crash(out: &std::process::Output) -> (i32, String) {
    let text = String::from_utf8_lossy(&out.stderr).into_owned();
    // Rust's own exit code for a panic is 101. A program ended by a signal has none.
    let code = out.status.code().unwrap_or(101);
    assert!(
        code != 101 && !text.contains("panicked"),
        "the program crashed: {text}"
    );
    (code, text)
}

fn sample(name: &str) -> Value {
    let path = repo_root().join(format!("tests/models/{name}.json"));
    serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}

fn written(folder: &std::path::Path) -> Value {
    let text = std::fs::read_to_string(folder.join("design.json")).unwrap();
    serde_json::from_str(&text).unwrap()
}

/// A placement of `document` at the origin, or a group when `document` is null.
fn placed(name: &str, document: Value, children: Value) -> Value {
    serde_json::json!({"name": name, "document": document, "children": children,
        "suppressed": false, "grounded": false, "visible": true,
        "matrix_mm": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]})
}

fn assembly_of(documents: Value, occurrences: Value) -> Value {
    serde_json::json!({"schema": "dutchman-export.model/1", "timeline": [], "bodies": [],
        "assembly": {"documents": documents, "occurrences": occurrences, "refusals": []}})
}

#[test]
fn a_model_file_that_is_cut_off_is_refused_with_a_message() {
    let text = std::fs::read_to_string(repo_root().join("tests/models/box.json")).unwrap();
    // Without the line break, which can be two characters, the last one is the closing bracket.
    let whole = text.trim_end().as_bytes();
    for end in [0, 1, 20, whole.len() / 3, whole.len() / 2, whole.len() - 1] {
        let dir = tempfile::tempdir().unwrap();
        let (code, text) = emit_bytes(dir.path(), &whole[..end], &[]);
        assert_eq!(code, 2, "cut at {end}: {text}");
        assert!(text.contains("is not valid JSON"), "cut at {end}: {text}");
        assert!(!dir.path().join("design.json").exists(), "cut at {end}");
    }
}

#[test]
fn a_file_that_is_no_model_is_refused_with_a_message() {
    let dir = tempfile::tempdir().unwrap();
    let cases: [(&[u8], &str); 9] = [
        (b"\xff\xfe{}", "cannot read"),
        (b"null", "unsupported model schema"),
        (b"[]", "unsupported model schema"),
        (b"5", "unsupported model schema"),
        (b"\"model\"", "unsupported model schema"),
        (b"{}", "unsupported model schema"),
        (b"{\"schema\": 1}", "unsupported model schema"),
        (b"{\"schema\": \"another/1\"}", "unsupported model schema"),
        (b"{\"error\": \"the export stopped\"}", "the export stopped"),
    ];
    for (content, reason) in cases {
        let (code, text) = emit_bytes(dir.path(), content, &[]);
        assert_eq!(code, 2, "{text}");
        assert!(
            text.starts_with("error: ") && text.contains(reason),
            "{text}"
        );
        assert!(!dir.path().join("design.json").exists(), "{text}");
    }
}

#[test]
fn entries_of_a_wrong_type_are_named_as_skipped() {
    let dir = tempfile::tempdir().unwrap();
    let mut model = sample("box");
    let steps = model["timeline"].as_array_mut().unwrap();
    steps.extend([
        serde_json::json!(5),
        Value::Null,
        serde_json::json!("Sketch"),
        serde_json::json!([]),
        serde_json::json!({"kind": 5, "name": "Number"}),
        serde_json::json!({"kind": "extrude", "name": "Words", "sketch": "t1",
            "extent": {"type": "distance", "distance_mm": "ten"}}),
        serde_json::json!({"kind": "fillet", "name": "Flat", "edge_sets": {"radius_mm": 1}}),
        serde_json::json!({"kind": "split", "name": "Half", "body": [], "plane": 1}),
    ]);
    let (code, text) = emit_bytes(dir.path(), model.to_string().as_bytes(), &[]);
    assert_eq!(code, 0, "{text}");
    for name in ["Number", "Words", "Flat", "Half"] {
        let line = text.lines().find(|line| line.contains(name));
        assert!(
            line.is_some_and(|line| line.ends_with("; skipped")),
            "{name}: {text}"
        );
    }
    // The four entries that aren't even objects have no name to give.
    let unnamed = text.lines().filter(|line| line.contains(" ?: "));
    assert_eq!(unnamed.count(), 4, "{text}");
    let script = written(dir.path());
    assert!(script["commands"].as_array().is_some_and(|c| !c.is_empty()));

    let model = assembly_of(
        serde_json::json!({"c1": sample("box"), "c2": 7}),
        serde_json::json!([5, null, {"name": 3}, placed("Bad:1", "c2".into(), Value::Null),
            placed("Block:1", "c1".into(), "none".into())]),
    );
    let (code, text) = emit_bytes(dir.path(), model.to_string().as_bytes(), &[]);
    assert_eq!(code, 0, "{text}");
    let skipped = text.lines().filter(|line| line.ends_with("; skipped"));
    assert_eq!(skipped.count(), 3, "{text}");
    assert!(text.contains("Bad:1: unsupported model schema"), "{text}");
}

/// A timeline of another type would otherwise give an empty script without a word about it.
#[test]
fn a_timeline_that_is_no_list_is_not_silently_empty() {
    let dir = tempfile::tempdir().unwrap();
    let mut model = sample("box");
    model["timeline"] = "Sketch1, Extrude1".into();
    let (_, text) = emit_bytes(dir.path(), model.to_string().as_bytes(), &[]);
    assert!(!text.trim().is_empty(), "nothing was said");
}

#[test]
fn numbers_past_every_limit_end_with_a_message() {
    let dir = tempfile::tempdir().unwrap();
    let model = sample("box").to_string();
    let too_large = model.replacen("40.0", "1e400", 1);
    assert_ne!(too_large, model);
    let (code, text) = emit_bytes(dir.path(), too_large.as_bytes(), &[]);
    assert_eq!(code, 2, "{text}");
    assert!(text.contains("is not valid JSON"), "{text}");

    // Each number is still one, but the two placements together are not.
    let huge = serde_json::json!([1e200, 0, 0, 0, 0, 1e200, 0, 0, 0, 0, 1e200, 0]);
    let mut part = placed("Block:1", "c1".into(), serde_json::json!([]));
    part["matrix_mm"] = huge.clone();
    let mut group = placed("Group:1", Value::Null, serde_json::json!([part]));
    group["matrix_mm"] = huge;
    let model = assembly_of(
        serde_json::json!({"c1": sample("box")}),
        serde_json::json!([group]),
    );
    let (code, text) = emit_bytes(dir.path(), model.to_string().as_bytes(), &[]);
    assert_eq!(code, 0, "{text}");
    assert!(
        text.contains(
            "the placed part needs a position and rotation matrix with 3 rows of 4 finite numbers"
        ),
        "{text}"
    );
}

#[test]
fn names_with_quotes_and_line_breaks_stay_whole() {
    let dir = tempfile::tempdir().unwrap();
    let name = "Lid \"A\" 'B'\nC\\";
    let mut model = sample("base_step");
    model["source"]["document"] = name.into();
    let body = &mut model["timeline"][0]["step_bodies"][0];
    let text = body["step_text"].as_str().unwrap();
    let label = format!("BREP('{}',", name.replace('\'', "''"));
    let text = text.replacen("BREP('Seed',", &label, 1);
    assert!(text.contains(&label));
    body["name"] = name.into();
    body["step_text"] = text.into();
    let (code, said) = emit_bytes(dir.path(), model.to_string().as_bytes(), &[]);
    assert_eq!(code, 0, "{said}");
    // The file holds the body's name, and the script moves the file's step whole.
    let moved = |script: &Value| -> Vec<Value> {
        let commands = script["commands"].as_array().unwrap();
        commands
            .iter()
            .filter(|command| command["command"] == "component.move_features")
            .map(|command| command["params"]["features"].clone())
            .collect()
    };
    let import = serde_json::json!(["__base_0_0"]);
    assert_eq!(moved(&written(dir.path())), [import]);
    let files = stored_files(dir.path(), "design.json");
    assert_eq!(files.len(), 1);
    let file = std::fs::read_to_string(dir.path().join(&files[0])).unwrap();
    assert!(file.contains(&label));

    // In an assembly the part's name follows the body's, and both hold the same signs.
    let model = assembly_of(
        serde_json::json!({ "c1": model }),
        serde_json::json!([placed(name, "c1".into(), serde_json::json!([]))]),
    );
    let (code, said) = emit_bytes(dir.path(), model.to_string().as_bytes(), &[]);
    assert_eq!(code, 0, "{said}");
    let body = format!("{name} ({name})");
    let import = serde_json::json!([format!("__base_0_0 ({name}) (document-1)")]);
    assert_eq!(moved(&written(dir.path())), [import]);
    let file = dir.path().join("design.json.document-1/base-0-0.step");
    let file = std::fs::read_to_string(file).unwrap();
    let label = format!("BREP('{}',", body.replace('\'', "''"));
    assert!(file.contains(&label));
}

#[test]
fn two_parts_with_one_name_stay_two_parts() {
    let dir = tempfile::tempdir().unwrap();
    let mut block = sample("box");
    block["source"]["document"] = "Block".into();
    let model = assembly_of(
        serde_json::json!({"c1": block, "c2": block}),
        serde_json::json!([
            placed("Block:1", "c1".into(), serde_json::json!([])),
            placed("Block:1", "c2".into(), serde_json::json!([]))
        ]),
    )
    .to_string();
    let (code, text) = emit_bytes(dir.path(), model.as_bytes(), &[]);
    assert_eq!(code, 0, "{text}");
    assert!(text.contains("renamed duplicate occurrence"), "{text}");
    let script = written(dir.path());
    let names: Vec<&str> = script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|command| command["command"] == "component.create")
        .filter_map(|command| command["params"]["name"].as_str())
        .collect();
    assert_eq!(names, ["Block", "Block (2)"]);

    // The name alone doesn't say which of them to store.
    let (code, text) = emit_bytes(dir.path(), model.as_bytes(), &["--stored", "Block"]);
    assert_eq!(code, 2, "{text}");
    assert!(text.contains("several parts are named"), "{text}");
}

#[test]
fn a_part_that_contains_itself_is_built_once() {
    let dir = tempfile::tempdir().unwrap();
    let mut block = sample("box");
    block["source"]["document"] = "Block".into();
    let occurrences = serde_json::json!([placed("Block:1", "c1".into(), serde_json::json!([]))]);
    // The part's own record holds the assembly that places the part.
    let inner = assembly_of(serde_json::json!({"c1": block}), occurrences.clone());
    block["assembly"] = inner["assembly"].clone();
    let model = assembly_of(serde_json::json!({ "c1": block }), occurrences);
    let (code, text) = emit_bytes(dir.path(), model.to_string().as_bytes(), &[]);
    assert_eq!(code, 0, "{text}");
    let script = written(dir.path());
    let commands = script["commands"].as_array().unwrap();
    let made = commands
        .iter()
        .filter(|command| command["command"] == "component.create");
    assert_eq!(made.count(), 1);
}

#[test]
fn groups_inside_groups_without_end_are_refused_with_a_message() {
    let dir = tempfile::tempdir().unwrap();
    let nested = |levels: usize| -> String {
        let mut item = placed("Block:1", "c1".into(), serde_json::json!([]));
        for _ in 0..levels {
            item = placed("Group:1", Value::Null, serde_json::json!([item]));
        }
        assembly_of(
            serde_json::json!({"c1": sample("box")}),
            serde_json::json!([item]),
        )
        .to_string()
    };
    let (code, text) = emit_bytes(dir.path(), nested(40).as_bytes(), &[]);
    assert_eq!(code, 0, "{text}");
    let (code, text) = emit_bytes(dir.path(), nested(100).as_bytes(), &[]);
    assert_eq!(code, 2, "{text}");
    assert!(text.contains("is not valid JSON"), "{text}");
}

/// A placement with a part of its own is written as that part alone. The add-in doesn't write one
/// with something placed under it.
#[test]
fn a_part_placed_under_a_part_is_not_lost_without_a_word() {
    let dir = tempfile::tempdir().unwrap();
    let mut peg = sample("box");
    peg["source"]["document"] = "Peg".into();
    let inner = serde_json::json!([placed("Peg:1", "c2".into(), serde_json::json!([]))]);
    let model = assembly_of(
        serde_json::json!({"c1": sample("box"), "c2": peg}),
        serde_json::json!([placed("Block:1", "c1".into(), inner)]),
    );
    let (_, text) = emit_bytes(dir.path(), model.to_string().as_bytes(), &[]);
    let known = text.contains("Peg") || written(dir.path()).to_string().contains("Peg");
    assert!(known, "nothing names the lost part");
}

/// The records of a second file get numbers above the highest one of the first. At the highest number
/// there is, the two files have to stay apart.
#[test]
fn a_stored_shape_with_the_highest_record_number_is_kept() {
    let shape = |name: &str| -> Value {
        let text = format!(
            "ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n\
             #0=MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',(#2),#6);\n\
             #1=ADVANCED_BREP_SHAPE_REPRESENTATION('',(#3),#6);\n\
             #2=STYLED_ITEM('',(#5),#3);\n\
             #3=MANIFOLD_SOLID_BREP('{name}',#4);\n\
             #4=CLOSED_SHELL('',());\n\
             #5=COLOUR_RGB('',1.,0.,0.);\n\
             #6=(LENGTH_UNIT()SI_UNIT(.MILLI.,.METRE.));\n\
             #{}=APPLICATION_CONTEXT('');\n\
             ENDSEC;\nEND-ISO-10303-21;\n",
            u64::MAX
        );
        serde_json::json!({"name": name, "step_text": text})
    };
    let dir = tempfile::tempdir().unwrap();
    let model = serde_json::json!({"schema": "dutchman-export.model/1", "timeline": [
        {"kind": "base_step", "name": "Base", "step_bodies": [shape("Case"), shape("Lid")]}]});
    emit_bytes(dir.path(), model.to_string().as_bytes(), &[]);
    for entry in std::fs::read_dir(dir.path()).unwrap() {
        let path = entry.unwrap().path();
        if path.extension().is_some_and(|end| end == "step") {
            let text = std::fs::read_to_string(&path).unwrap();
            assert!(
                text.matches("\n#0=").count() <= 1,
                "the program crashed or gave two records the number 0"
            );
        }
    }
}

/// The check writes the part into each body row, and a row that is text can't hold it.
#[cfg(unix)]
#[test]
fn a_body_row_that_is_no_object_does_not_stop_the_check() {
    use std::os::unix::fs::PermissionsExt;
    let dir = tempfile::tempdir().unwrap();
    let cli = dir.path().join("fake-cli");
    std::fs::write(&cli, "#!/bin/sh\necho '{\"bodies\":[]}'\n").unwrap();
    std::fs::set_permissions(&cli, std::fs::Permissions::from_mode(0o755)).unwrap();
    let mut model = sample("box");
    model["bodies"] = serde_json::json!(["Block"]);
    let path = dir.path().join("model.json");
    std::fs::write(&path, model.to_string()).unwrap();
    let out = bin()
        .arg("complete")
        .arg(&path)
        .arg("-o")
        .arg(dir.path().join("design.json"))
        .arg("--solidcraft-cli")
        .arg(&cli)
        .output()
        .unwrap();
    without_crash(&out);
}
