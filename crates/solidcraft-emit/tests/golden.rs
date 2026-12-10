//! Each model in `tests/models` must emit exactly the script in `tests/golden`.
//! The goldens were built and measured with solidcraft-cli 0.59.0.

use serde_json::{json, Value};
use solidcraft_emit::{emit, normalize_numbers};
use std::path::PathBuf;

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn read(path: PathBuf) -> Value {
    let text = std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("{}: {e}", path.display()));
    serde_json::from_str(&text).unwrap_or_else(|e| panic!("{}: {e}", path.display()))
}

fn check(name: &str) {
    let model = read(repo_root().join(format!("tests/models/{name}.json")));
    let golden = read(repo_root().join(format!("tests/golden/{name}.solidcraft.json")));
    let emitted = emit(&model).expect("emit");
    assert_eq!(
        normalize_numbers(&emitted.script),
        normalize_numbers(&golden),
        "{name}: emitted script differs from the golden"
    );
    assert!(
        emitted.warnings.is_empty(),
        "{name}: {:?}",
        emitted.warnings
    );
}

#[test]
fn box_matches_golden() {
    check("box");
}

#[test]
fn revolve_matches_golden() {
    check("revolve");
}

#[test]
fn box_fillet_matches_golden() {
    check("box_fillet");
}

#[test]
fn box_hole_matches_golden() {
    check("box_hole");
}

#[test]
fn box_counterbore_matches_golden() {
    check("box_counterbore");
}

#[test]
fn wrong_schema_is_refused() {
    let err = emit(&json!({"schema": "something/9"})).unwrap_err();
    assert!(err.contains("unsupported model schema"));
}

#[test]
fn unsupported_and_suppressed_items_are_skipped_with_a_warning() {
    let model = json!({
        "schema": "dutchman-export.model/1",
        "timeline": [
            {"id": "t1", "name": "Loft1", "kind": "unsupported", "suppressed": false, "fusion_type": "LoftFeature"},
            {"id": "t2", "name": "Fillet1", "kind": "fillet", "suppressed": true}
        ]
    });
    let emitted = emit(&model).expect("emit");
    assert_eq!(emitted.script, json!({"commands": []}));
    assert_eq!(emitted.warnings.len(), 2);
    assert!(emitted.warnings[0].contains("LoftFeature"));
}

#[test]
fn an_extrude_of_an_unknown_sketch_is_an_error() {
    let model = json!({
        "schema": "dutchman-export.model/1",
        "timeline": [
            {"id": "t1", "name": "E", "kind": "extrude", "suppressed": false, "sketch": "nope",
             "operation": "new", "extent": {"type": "distance", "distance_mm": 1.0, "direction": "positive"}}
        ]
    });
    assert!(emit(&model).is_err());
}

#[test]
fn evaluated_construction_plane_needs_no_replay_command() {
    check("construction_plane");
}

#[test]
fn refusal_reason_survives_emission() {
    let model = json!({"schema": "dutchman-export.model/1", "timeline": [
        {"kind": "unsupported", "name": "Base", "fusion_type": "BaseFeature",
         "reason": "no serialized B-rep"}
    ]});
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings[0].contains("no serialized B-rep"));
    assert_eq!(emitted.script, json!({"commands": []}));
}

#[test]
fn single_loop_profile_keeps_outer_identity() {
    let model = read(repo_root().join("tests/models/box.json"));
    let emitted = emit(&model).unwrap();
    let commands = emitted.script["commands"].as_array().unwrap();
    let extrude = commands
        .iter()
        .find(|c| c["command"] == "solid.extrude")
        .unwrap();
    let profile = &extrude["params"]["profiles"][0];
    assert!(profile.get("curves").is_none());
    assert_eq!(profile["loops"][0]["outer"], json!(true));
}
