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

fn check_script(name: &str) -> solidcraft_emit::Emitted {
    let model = read(repo_root().join(format!("tests/models/{name}.json")));
    let golden = read(repo_root().join(format!("tests/golden/{name}.solidcraft.json")));
    let emitted = emit(&model).expect("emit");
    assert_eq!(
        normalize_numbers(&emitted.script),
        normalize_numbers(&golden),
        "{name}: emitted script differs from the golden"
    );
    emitted
}

fn check(name: &str) {
    let emitted = check_script(name);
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

/// The rounds of a convex and a concave edge overlap on a wall 18 high. The one made first keeps its
/// place, so the two orders of the picks are different shapes: 153954.886934 and 154045.113066 mm3.
#[test]
fn overlapping_fillets_match_golden_in_both_pick_orders() {
    check("fillet_convex_first");
    check("fillet_concave_first");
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
fn active_unsupported_items_keep_partial_model() {
    let model = json!({
        "schema": "dutchman-export.model/1",
        "timeline": [
            {"id": "t1", "name": "Loft1", "kind": "unsupported", "suppressed": false, "fusion_type": "LoftFeature"},
            {"id": "t2", "name": "Fillet1", "kind": "fillet", "suppressed": true}
        ]
    });
    let result = emit(&model).unwrap();
    assert!(result.warnings.iter().any(|w| w.contains("LoftFeature")));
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
    assert!(emit(&model).unwrap().warnings[0].contains("sketch nope"));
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
    assert!(emit(&model).unwrap().warnings[0].contains("no serialized B-rep"));
}

#[test]
fn single_outer_loop_is_a_curve_selection() {
    let model = read(repo_root().join("tests/models/box.json"));
    let emitted = emit(&model).unwrap();
    let commands = emitted.script["commands"].as_array().unwrap();
    let extrude = commands
        .iter()
        .find(|c| c["command"] == "solid.extrude")
        .unwrap();
    let profile = &extrude["params"]["profiles"][0];
    assert!(profile.get("loops").is_none());
    assert_eq!(profile["curves"], json!(["l1", "l2", "l3", "l4"]));
}

#[test]
fn evaluated_feature_parameters_are_preserved() {
    let mut model = read(repo_root().join("tests/models/revolve.json"));
    let timeline = model["timeline"].as_array_mut().unwrap();
    let revolve = timeline
        .iter_mut()
        .find(|v| v["kind"] == "revolve")
        .unwrap();
    revolve["angle_deg"] = json!(-270.0);
    revolve["angle2_deg"] = json!(30.0);
    let result = emit(&model).unwrap();
    let commands = result.script["commands"].as_array().unwrap();
    let params = &commands
        .iter()
        .find(|c| c["command"] == "solid.revolve")
        .unwrap()["params"];
    assert_eq!(params["angle"], -270.0);
    assert_eq!(params["angle2"], 30.0);
    // Negative rotation about an axis equals positive rotation about its reverse.
    // Test points on a unit circle across the complete sweep, including endpoints.
    for step in 0..=100 {
        let t = (-270.0_f64 * step as f64 / 100.0).to_radians();
        let reverse = -t;
        assert!((t.cos() - reverse.cos()).abs() < 1e-12);
        assert!((t.sin() + reverse.sin()).abs() < 1e-12);
    }
}

fn parameter(name: &str, kind: &str, expression: &str, unit: &str, value: f64) -> Value {
    let quantity = match unit {
        "" => "unitless",
        "deg" | "rad" | "grad" => "angle",
        _ => "length",
    };
    json!({"name": name, "kind": kind, "expression": expression, "unit": unit,
           "quantity": quantity, "value": value})
}

fn written_parameters(parameters: Value) -> (Vec<Value>, Vec<String>) {
    let mut model = read(repo_root().join("tests/models/box.json"));
    model["parameters"] = parameters;
    let result = emit(&model).unwrap();
    let commands = result.script["commands"].as_array().unwrap();
    let written = commands
        .iter()
        .filter(|c| c["command"] == "parameters.add")
        .map(|c| c["params"].clone())
        .collect();
    (written, result.warnings)
}

#[test]
fn a_parameter_follows_the_ones_it_uses_and_counts_have_no_unit() {
    let (written, _) = written_parameters(json!([
        parameter("Frame", "user", "Rail + 5 mm", "mm", 125.0),
        parameter("Rail", "user", "Count * 60 mm", "mm", 120.0),
        parameter("Count", "user", "2", "", 2.0),
        parameter("Width", "user", "5", "in", 127.0),
    ]));
    // Count needs nothing, and Width comes after it in the source's order.
    assert_eq!(
        written,
        [
            json!({"name": "Count", "expression": "2", "unit": ""}),
            json!({"name": "Width", "expression": "5", "unit": "in"}),
            json!({"name": "Rail", "expression": "Count * 60 mm"}),
            json!({"name": "Frame", "expression": "Rail + 5 mm"}),
        ]
    );
}

#[test]
fn a_plain_number_keeps_the_unit_of_its_parameter() {
    let (written, warnings) = written_parameters(json!([
        parameter("Tilt", "user", "30", "deg", 30.0),
        parameter("Twice", "user", "Tilt * 2", "deg", 60.0),
        parameter("Turn", "user", "2", "rad", 114.59155902616465),
        parameter("Gap", "user", "5", "mil", 0.127),
        parameter("Length", "user", "5", "mm", 5.0),
        parameter("Slope", "user", "50", "grad", 45.0),
    ]));
    assert_eq!(
        written,
        [
            json!({"name": "Tilt", "expression": "30", "unit": "deg"}),
            json!({"name": "Twice", "expression": "Tilt * 2", "unit": "deg"}),
            json!({"name": "Turn", "expression": "2", "unit": "rad"}),
            json!({"name": "Gap", "expression": "5", "unit": "mil"}),
            json!({"name": "Length", "expression": "5"}),
            // SolidCraft has no gradians, so the value is written.
            json!({"name": "Slope", "expression": "45 deg"}),
        ]
    );
    assert!(warnings.iter().any(|w| w.contains("Slope")));
}

#[test]
fn a_parameter_that_uses_an_unexported_one_keeps_its_value() {
    let (written, warnings) = written_parameters(json!([
        parameter("d1", "model", "10 mm", "mm", 10.0),
        parameter("Half", "user", "d1 / 2", "mm", 5.0),
        parameter("Third", "user", "Half / 3", "mm", 5.0 / 3.0),
    ]));
    assert_eq!(
        written,
        [
            json!({"name": "Half", "expression": "5 mm"}),
            json!({"name": "Third", "expression": "Half / 3"}),
        ]
    );
    assert!(warnings
        .iter()
        .any(|w| w.contains("Half") && w.contains("used its value")));
}

#[test]
fn a_name_solidcraft_does_not_know_never_reaches_it() {
    let (written, warnings) = written_parameters(json!([
        parameter("Turns", "user", "2ul * 3", "", 6.0),
        parameter("Half", "user", "sin(30)", "", -0.988),
        parameter("Rise", "user", "10 mm * sin(30 deg)", "mm", 5.0),
        parameter("Large", "user", "1e3", "", 1000.0),
        parameter("Decades", "user", "log(100)", "", 2.0),
        parameter("cm", "user", "4 mm", "mm", 4.0),
        parameter("Unclear", "user", "2 cm + 1 mm", "mm", 21.0),
        parameter("Base", "user", "Turns * 10 mm", "mm", 60.0),
    ]));
    assert_eq!(
        written,
        [
            json!({"name": "Turns", "expression": "6", "unit": ""}),
            json!({"name": "Half", "expression": "-0.988", "unit": ""}),
            json!({"name": "Rise", "expression": "10 mm * sin(30 deg)"}),
            json!({"name": "Large", "expression": "1e3", "unit": ""}),
            json!({"name": "Decades", "expression": "2", "unit": ""}),
            json!({"name": "Unclear", "expression": "21 mm"}),
            json!({"name": "Base", "expression": "Turns * 10 mm"}),
        ]
    );
    assert!(warnings.iter().any(|w| w.contains("reserves this name")));
}

#[test]
fn extrude_offset_draft_and_targets_are_preserved() {
    let mut model = read(repo_root().join("tests/models/box.json"));
    let item = model["timeline"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|v| v["kind"] == "extrude")
        .unwrap();
    item["start_offset_mm"] = json!(5.0);
    item["taper_deg"] = json!(3.0);
    item["targets"] = json!(["Body1"]);
    let result = emit(&model).unwrap();
    let p = &result.script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["command"] == "solid.extrude")
        .unwrap()["params"];
    assert_eq!(p["start_offset"], 5.0);
    assert_eq!(p["taper"], 3.0);
    assert_eq!(p["targets"], json!(["Body1"]));
}

#[test]
fn error_record_is_never_emitted_as_an_empty_success() {
    assert!(
        emit(&json!({"schema": solidcraft_emit::MODEL_SCHEMA, "error": "guard failure"})).is_err()
    );
}

#[test]
fn mirror_split_and_drill_tip_have_commands() {
    let model = json!({"schema": "dutchman-export.model/1", "timeline": [
        {"kind": "mirror", "features": ["Extrude1"], "plane": "YZ"},
        {"kind": "split", "body": "Body1", "plane": "XY"},
        {"kind": "hole", "name": "Hole", "positions": [[0,0,10]], "direction": [0,0,-1],
         "diameter_mm": 5, "tip_angle_deg": 118, "extent": {"type": "distance", "distance_mm": 6}}
    ]});
    let result = emit(&model).unwrap();
    assert_eq!(result.script["commands"][0]["command"], "solid.mirror");
    assert_eq!(result.script["commands"][1]["command"], "solid.split_body");
    assert_eq!(result.script["commands"][2]["params"]["tip_angle"], 118.0);
    assert_eq!(result.script["commands"][2]["params"]["type"], "drilled");
}

#[test]
fn symmetric_revolve_retains_the_total_sweep() {
    let mut model = read(repo_root().join("tests/models/revolve.json"));
    let item = model["timeline"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|v| v["kind"] == "revolve")
        .unwrap();
    item["angle_deg"] = json!(180.0);
    item["symmetric"] = json!(true);
    let result = emit(&model).unwrap();
    let p = &result.script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["command"] == "solid.revolve")
        .unwrap()["params"];
    assert_eq!(p["direction"], "symmetric");
    assert_eq!(p["angle"], 180.0);
    // The native symmetric sweep covers [-90,90], exactly Fusion's
    // first-side angle mirrored about its start plane.
    for i in 0..=100 {
        let fusion = (-90.0_f64 + 180.0 * i as f64 / 100.0).to_radians();
        let emitted = (-p["angle"].as_f64().unwrap() / 2.0
            + p["angle"].as_f64().unwrap() * i as f64 / 100.0)
            .to_radians();
        assert!((fusion.cos() - emitted.cos()).abs() < 1e-12);
        assert!((fusion.sin() - emitted.sin()).abs() < 1e-12);
    }
}

#[test]
fn point_profile_pick_is_an_exact_region() {
    let model = json!({"schema": "dutchman-export.model/1", "timeline": [
        {"kind":"sketch", "id":"s", "name":"Sketch", "plane":{"standard":"XY"}},
        {"kind":"extrude", "name":"Lens", "sketch":"s",
         "profiles":[{"loops":[], "point":[0,-18]}],
         "extent":{"type":"distance", "distance_mm":10}}
    ]});
    let result = emit(&model).unwrap();
    let params = &result.script["commands"][2]["params"];
    assert_eq!(params["profiles"], json!([{"point":[0,-18]}]));
    assert_eq!(params["exact_regions"], true);
}

#[test]
fn profiles_without_a_point_each_drop_every_point_pick() {
    // SolidCraft refuses one command mixing loop and point picks.
    let model = json!({"schema": "dutchman-export.model/1", "timeline": [
        {"kind":"sketch", "id":"s", "name":"Sketch", "plane":{"standard":"XY"}},
        {"kind":"extrude", "name":"Pair", "sketch":"s",
         "profiles":[{"loops":[{"curves":["a"], "outer":true}]},
                     {"loops":[{"curves":["b"], "outer":true}], "point":[1,2]}],
         "extent":{"type":"distance", "distance_mm":10}}
    ]});
    let result = emit(&model).unwrap();
    let params = &result.script["commands"][2]["params"];
    assert_eq!(
        params["profiles"],
        json!([{"curves":["a"]}, {"curves":["b"]}])
    );
    assert!(params.get("exact_regions").is_none());
}

#[test]
fn supported_commands_survive_a_refused_item() {
    let mut model = read(repo_root().join("tests/models/box.json"));
    let baseline = emit(&model).unwrap().script;
    model["timeline"].as_array_mut().unwrap().insert(
        0,
        json!({"kind":"unsupported", "name":"Removed", "reason":"no body-delete command"}),
    );
    let result = emit(&model).unwrap();
    assert_eq!(result.script, baseline);
    assert!(result.warnings[0].contains("Removed"));
}

#[test]
fn several_fillet_radii_are_one_command() {
    let result = emit(&json!({"schema": "dutchman-export.model/1", "timeline": [
    {"kind":"fillet", "name":"Rounds", "edge_sets":[
        {"radius_mm":1, "edges":[{"point":[1,0,0]}]},
        {"radius_mm":2, "edges":[{"point":[0,1,0]}]}
    ]}]}))
    .unwrap();
    let commands = result.script["commands"].as_array().unwrap();
    assert_eq!(commands.len(), 1);
    assert_eq!(commands[0]["params"]["edge_radii"], json!([1.0, 2.0]));
}

#[test]
fn body_move_matches_golden() {
    check("move");
}

#[test]
fn body_remove_matches_golden() {
    check("remove");
}

#[test]
fn two_sided_revolve_matches_golden() {
    check("revolve_two_sides");
    check("revolve_inventor_two_sides");
}

#[test]
fn sheet_face_matches_golden() {
    check("sheet_face");
}

#[test]
fn sheet_face_passes_point_profile_picks_through() {
    let mut model = read(repo_root().join("tests/models/sheet_face.json"));
    let item = model["timeline"]
        .as_array_mut()
        .unwrap()
        .last_mut()
        .unwrap();
    item["profiles"] = json!([{"point": [5.0, 5.0]}]);
    let result = emit(&model).unwrap();
    assert!(result.warnings.is_empty(), "{:?}", result.warnings);
    let flange = result.script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["command"] == "sheet.flange")
        .unwrap();
    assert_eq!(flange["params"]["profiles"], json!([{"point": [5.0, 5.0]}]));
}

#[test]
fn sheet_face_sets_the_miter_gap_on_the_base_rule() {
    let mut model = read(repo_root().join("tests/models/sheet_face.json"));
    let index = model["timeline"].as_array().unwrap().len() - 1;
    model["timeline"][index]["gap_mm"] = json!(0.7);
    let result = emit(&model).unwrap();
    assert!(result.warnings.is_empty(), "{:?}", result.warnings);
    let rule = result.script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["command"] == "sheet.manage_rules")
        .unwrap();
    assert_eq!(rule["params"]["gap"], json!(0.7));
    for bad in [json!(-0.1), json!("0.7")] {
        model["timeline"][index]["gap_mm"] = bad;
        let result = emit(&model).unwrap();
        assert_eq!(result.warnings.len(), 1);
        assert!(!result.script["commands"]
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["command"] == "sheet.manage_rules"));
    }
}

#[test]
fn chamfer_matches_golden() {
    check("chamfer");
}

#[test]
fn sheet_face_and_chamfer_refuse_incomplete_or_asymmetric_inputs() {
    for name in ["sheet_face", "chamfer"] {
        let mut model = read(repo_root().join(format!("tests/models/{name}.json")));
        let item = model["timeline"]
            .as_array_mut()
            .unwrap()
            .last_mut()
            .unwrap();
        if name == "sheet_face" {
            item.as_object_mut().unwrap().remove("k_factor");
        } else {
            item["angle_deg"] = json!(30);
        }
        let result = emit(&model).unwrap();
        assert_eq!(result.warnings.len(), 1);
        assert!(!result.script["commands"]
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["command"] == "sheet.manage_rules" || c["command"] == "solid.chamfer"));
    }
}

#[test]
fn sweep_matches_golden() {
    check("sweep");
}

#[test]
fn sweep_refuses_missing_path_sketch_and_unverified_taper() {
    let mut model = read(repo_root().join("tests/models/sweep.json"));
    model["timeline"][2]["path"][0]["sketch"] = json!("missing");
    let result = emit(&model).unwrap();
    assert!(result
        .warnings
        .iter()
        .any(|w| w.contains("unknown path sketch")));
    model["timeline"][2]["path"][0]["sketch"] = json!("path");
    model["timeline"][2]["taper_deg"] = json!(2);
    let result = emit(&model).unwrap();
    assert!(result.warnings.iter().any(|w| w.contains("taper_deg")));
    assert!(!result.script.to_string().contains("solid.sweep"));
}

#[test]
fn centered_thin_wall_matches_golden() {
    check("thin_center");
}

#[test]
fn base_step_matches_golden_and_returns_sidecar() {
    check("base_step");
    let model = read(repo_root().join("tests/models/base_step.json"));
    let emitted = emit(&model).unwrap();
    assert_eq!(emitted.sidecars.len(), 1);
    assert_eq!(emitted.sidecars[0].path, "base-0-0.step");
    assert_eq!(
        emitted.sidecars[0].text,
        model["timeline"][0]["step_bodies"][0]["step_text"]
    );
}

#[test]
fn a_stored_solid_with_a_void_is_kept_and_two_solids_are_not() {
    let base = read(repo_root().join("tests/models/base_step.json")).to_string();
    let hollow: Value =
        serde_json::from_str(&base.replace("MANIFOLD_SOLID_BREP(", "BREP_WITH_VOIDS(")).unwrap();
    let emitted = emit(&hollow).unwrap();
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
    assert_eq!(emitted.sidecars.len(), 1);
    assert!(commands_named(&emitted.script, "component.move_bodies").is_empty());
    assert_eq!(
        commands_named(&emitted.script, "component.move_features"),
        [json!({"features": ["__base_0_0"], "component": "root"})]
    );

    let mut two = hollow.clone();
    let text = hollow["timeline"][0]["step_bodies"][0]["step_text"]
        .as_str()
        .unwrap();
    two["timeline"][0]["step_bodies"][0]["step_text"] =
        json!(format!("{text}#999=MANIFOLD_SOLID_BREP('Other',#1);"));
    assert!(emit(&two).unwrap().sidecars.is_empty());
}

#[test]
fn sketches_with_the_same_name_get_their_own() {
    let mut model = read(repo_root().join("tests/models/box.json"));
    let rows = model["timeline"].as_array().unwrap().clone();
    let sketch = rows.iter().find(|row| row["kind"] == "sketch").unwrap();
    let extrude = rows.iter().find(|row| row["kind"] == "extrude").unwrap();
    let copy = |row: &Value, key: &str, value: &str, name: &str| {
        let mut row = row.clone();
        row[key] = json!(value);
        row["name"] = json!(name);
        row
    };
    let mut second = copy(extrude, "sketch", "s2", "Second");
    second["id"] = json!("e2");
    model["timeline"] = json!([
        copy(sketch, "id", "s1", "Model face profile"),
        copy(extrude, "sketch", "s1", "First"),
        copy(sketch, "id", "s2", "Model face profile"),
        second,
        copy(sketch, "id", "s3", "First"),
    ]);
    let result = emit(&model).unwrap();
    let commands = result.script["commands"].as_array().unwrap();
    let values = |id: &str, key: &str| -> Vec<Value> {
        commands
            .iter()
            .filter(|command| command["command"] == id)
            .map(|command| command["params"][key].clone())
            .collect()
    };
    assert_eq!(
        values("sketch.create", "name"),
        ["Model face profile", "Model face profile 2", "First 2"]
    );
    assert_eq!(
        values("solid.extrude", "sketch"),
        ["Model face profile", "Model face profile 2"]
    );
}

#[test]
fn a_stored_wire_shares_sketch_names_and_a_later_sketch_keeps_its_own() {
    let mut model = read(repo_root().join("tests/models/box.json"));
    let rows = model["timeline"].as_array().unwrap().clone();
    let sketch = rows.iter().find(|row| row["kind"] == "sketch").unwrap();
    let named = |id: &str, name: &str| {
        let mut row = sketch.clone();
        row["id"] = json!(id);
        row["name"] = json!(name);
        row
    };
    let wire = |id: &str, sketches: Vec<Value>| json!({"kind":"base_wire","id":id,"name":"Path","suppressed":false,"sketches":sketches});
    model["timeline"] = json!([
        wire("w1", vec![named("a", "Path"), named("b", "Path")]),
        named("c", "Path"),
        wire("w2", vec![named("d", "Path")]),
        named("e", "Path 2"),
    ]);
    let result = emit(&model).unwrap();
    let names: Vec<&Value> = result.script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|command| command["command"] == "sketch.create")
        .map(|command| &command["params"]["name"])
        .collect();
    assert_eq!(names, ["Path", "Path 3", "Path 4", "Path 5", "Path 2"]);
}

#[test]
fn equal_sketch_names_around_a_stored_solid_leave_the_solid_as_it_is() {
    let mut model = read(repo_root().join("tests/models/box.json"));
    let rows = model["timeline"].as_array().unwrap().clone();
    let sketch = rows.iter().find(|row| row["kind"] == "sketch").unwrap();
    let named = |id: &str| {
        let mut row = sketch.clone();
        row["id"] = json!(id);
        row["name"] = json!("Profile");
        row
    };
    let stored = read(repo_root().join("tests/models/base_step.json"))["timeline"][0].clone();
    model["timeline"] = json!([
        named("a"),
        stored.clone(),
        {"kind":"base_wire","id":"w","name":"Wire","suppressed":false,"sketches":[named("b")]},
        named("c"),
    ]);
    let result = emit(&model).unwrap();
    let names: Vec<&Value> = result.script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|command| command["command"] == "sketch.create")
        .map(|command| &command["params"]["name"])
        .collect();
    assert_eq!(names, ["Profile", "Profile 2", "Profile 3"]);
    assert_eq!(result.sidecars.len(), 1);
    assert_eq!(result.sidecars[0].path, "base-1-0.step");
    assert_eq!(
        result.sidecars[0].text,
        stored["step_bodies"][0]["step_text"]
    );
}

#[test]
fn base_step_refuses_wire_payload_by_body_name() {
    let result = emit(&json!({"schema":solidcraft_emit::MODEL_SCHEMA,"timeline":[{
        "kind":"base_step","name":"Base","step_bodies":[{"name":"Wire","step_text":"ISO-10303-21;"}]
    }]}))
    .unwrap();
    assert!(result.sidecars.is_empty());
    assert_eq!(result.script["commands"], json!([]));
    assert!(result.warnings[0].contains("Wire"));
}

#[test]
fn a_stored_body_of_separate_lumps_and_a_surface_body_keep_their_neighbors() {
    let part = json!({"schema": solidcraft_emit::MODEL_SCHEMA, "source": {"document": "Plug"}, "timeline": [{
        "kind": "base_step", "name": "Base", "step_bodies": [
            {"name": "Sheet", "step_text": "#1=SHELL_BASED_SURFACE_MODEL('Sheet',(#2));"},
            {"name": "Case", "step_text": "#1=MANIFOLD_SOLID_BREP('Case',#2);\n#3=BREP_WITH_VOIDS('',#4,(#5));"},
            {"name": "Pin", "step_text": "#1=MANIFOLD_SOLID_BREP('Pin',#2);"}]}]});
    let identity = json!([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]);
    let assembly = json!({"schema": solidcraft_emit::MODEL_SCHEMA, "assembly": {"documents": {"plug": part.clone()},
        "joints": [], "refusals": [], "occurrences": [{"name": "Plug:1", "document": "plug", "matrix_mm": identity,
            "suppressed": false, "visible": true, "grounded": false}]}});
    for (model, end) in [(part, ""), (assembly, " (Plug)")] {
        let emitted = emit(&model).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        let names =
            |names: &[&str]| -> Vec<String> { names.iter().map(|n| format!("{n}{end}")).collect() };
        let pieces: Vec<_> = emitted.sidecars.iter().map(|s| s.pieces.clone()).collect();
        assert_eq!(
            pieces,
            [
                names(&["Sheet"]),
                names(&["Case", "Case (2)"]),
                names(&["Pin"])
            ]
        );
        for sidecar in &emitted.sidecars {
            for name in &sidecar.pieces {
                assert!(
                    sidecar.text.contains(&format!("('{name}',")),
                    "{}",
                    sidecar.text
                );
            }
            let commands = emitted.script["commands"].as_array().unwrap();
            let at = commands
                .iter()
                .position(|c| {
                    c["command"] == "file.insert_step" && c["params"]["path"] == sidecar.path
                })
                .unwrap();
            let moved = &commands[at + 1];
            if sidecar.body_name == format!("Pin{end}") {
                assert_eq!(moved["command"], "component.move_features");
                assert_eq!(
                    moved["params"]["features"],
                    json!([commands[at]["params"]["name"]])
                );
            } else {
                assert_eq!(moved["command"], "component.move_bodies");
                assert_eq!(moved["params"]["bodies"], json!(sidecar.pieces));
            }
        }
    }
}

#[test]
fn stored_bodies_that_differ_only_in_shape_and_color_share_a_file() {
    let file = |name: &str| {
        format!(
            "ISO-10303-21;\nDATA;\n\
             #1=MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',(#3),#6);\n\
             #2=ADVANCED_BREP_SHAPE_REPRESENTATION('',(#4),#6);\n\
             #3=STYLED_ITEM('',(#5),#4);\n#4=MANIFOLD_SOLID_BREP('{name}',#7);\n\
             #5=COLOUR_RGB('',1.,0.,0.);\n#6=REPRESENTATION_CONTEXT('','3D');\n\
             #7=CLOSED_SHELL('',());\nENDSEC;\nEND-ISO-10303-21;\n"
        )
    };
    let body = |name: &str| json!({"name": name, "step_text": file(name)});
    let part = json!({"schema": solidcraft_emit::MODEL_SCHEMA, "source": {"document": "Plug"},
        "timeline": [{"kind": "base_step", "name": "Base",
            "step_bodies": [body("Case"), body("Window"), body("Pin")]}],
        "bodies": [{"name": "Case"}, {"name": "Window", "opacity": 0.3}, {"name": "Pin"}]});
    let identity = json!([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]);
    let assembly = json!({"schema": solidcraft_emit::MODEL_SCHEMA, "assembly": {"documents": {"plug": part.clone()},
        "joints": [], "refusals": [], "occurrences": [{"name": "Plug:1", "document": "plug", "matrix_mm": identity,
            "suppressed": false, "visible": true, "grounded": false}]}});
    for (model, end) in [(part, ""), (assembly, " (Plug)")] {
        let emitted = emit(&model).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        let name = |name: &str| format!("{name}{end}");
        let pieces: Vec<_> = emitted.sidecars.iter().map(|s| s.pieces.clone()).collect();
        // The see-through body is painted with the color of its own file.
        assert_eq!(
            pieces,
            [vec![name("Case"), name("Pin")], vec![name("Window")]]
        );
        for solid in &pieces[0] {
            let label = format!("MANIFOLD_SOLID_BREP('{solid}',");
            assert!(emitted.sidecars[0].text.contains(&label));
        }
        // A shared solid file keeps one move per Fusion body; the lone solid moves with its import.
        let moved: Vec<_> = commands_named(&emitted.script, "component.move_bodies")
            .iter()
            .map(|params| params["bodies"].clone())
            .collect();
        assert_eq!(moved, [json!([name("Case")]), json!([name("Pin")])]);
        let read = commands_named(&emitted.script, "file.insert_step");
        assert_eq!(read.len(), 2);
        let moved = commands_named(&emitted.script, "component.move_features");
        assert_eq!(moved.len(), 1);
        assert_eq!(moved[0]["features"], json!([read[1]["name"]]));
        let painted = commands_named(&emitted.script, "appearance.assign");
        assert_eq!(painted.len(), 1);
        assert_eq!(painted[0]["bodies"], json!([name("Window")]));
        assert_eq!(painted[0]["color"], json!([255.0, 0.0, 0.0]));
    }
}

/// A part of `count` stored surfaces, alone and in an assembly, with what its body names end with there.
fn loose_surfaces(count: usize, change: impl Fn(&mut Value)) -> [(Value, &'static str); 2] {
    let file = |name: &str| {
        format!(
            "ISO-10303-21;\nDATA;\n\
             #1=MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',(#3),#6);\n\
             #2=MANIFOLD_SURFACE_SHAPE_REPRESENTATION('',(#4),#6);\n\
             #3=STYLED_ITEM('',(#5),#4);\n#4=SHELL_BASED_SURFACE_MODEL('{name}',(#7));\n\
             #5=COLOUR_RGB('',1.,0.,0.);\n#6=REPRESENTATION_CONTEXT('','3D');\n\
             #7=OPEN_SHELL('',());\nENDSEC;\nEND-ISO-10303-21;\n"
        )
    };
    let names: Vec<String> = (0..count).map(|n| format!("Skin{n}")).collect();
    let stored: Vec<Value> = names
        .iter()
        .map(|name| json!({"name": name, "step_text": file(name)}))
        .collect();
    let rows: Vec<Value> = names.iter().map(|name| json!({ "name": name })).collect();
    let mut part = json!({"schema": solidcraft_emit::MODEL_SCHEMA, "source": {"document": "Hull"},
        "timeline": [{"kind": "base_step", "name": "Base", "step_bodies": stored}], "bodies": rows});
    change(&mut part);
    let identity = json!([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]);
    let assembly = json!({"schema": solidcraft_emit::MODEL_SCHEMA, "assembly": {"documents": {"hull": part.clone()},
        "joints": [], "refusals": [], "occurrences": [{"name": "Hull:1", "document": "hull", "matrix_mm": identity,
            "suppressed": false, "visible": true, "grounded": false}]}});
    [(part, ""), (assembly, " (Hull)")]
}

#[test]
fn many_stored_surfaces_share_files_that_are_moved_whole() {
    for (count, sizes) in [(30, vec![30]), (1200, vec![500, 500, 200])] {
        for (model, end) in loose_surfaces(count, |_| {}) {
            let emitted = emit(&model).unwrap();
            assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
            let found: Vec<usize> = emitted.sidecars.iter().map(|s| s.pieces.len()).collect();
            assert_eq!(found, sizes);
            let pieces: Vec<&String> = emitted.sidecars.iter().flat_map(|s| &s.pieces).collect();
            for (at, piece) in pieces.iter().enumerate() {
                assert_eq!(**piece, format!("Skin{at}{end}"));
            }
            for sidecar in &emitted.sidecars {
                for piece in &sidecar.pieces {
                    let label = format!("SHELL_BASED_SURFACE_MODEL('{piece}',");
                    assert_eq!(sidecar.text.matches(&label).count(), 1);
                }
            }
            // One step for each file, not one for each body.
            assert!(commands_named(&emitted.script, "component.move_bodies").is_empty());
            let read = commands_named(&emitted.script, "file.insert_step");
            let moved = commands_named(&emitted.script, "component.move_features");
            assert_eq!((read.len(), moved.len()), (sizes.len(), sizes.len()));
            for (read, moved) in read.iter().zip(&moved) {
                assert_eq!(moved["features"], json!([read["name"]]));
                assert_eq!(moved["component"] == "root", end.is_empty());
            }
        }
    }
}

#[test]
fn imports_of_two_parts_that_are_moved_whole_have_different_names() {
    let [_, (mut model, _)] = loose_surfaces(30, |_| {});
    let documents = &mut model["assembly"]["documents"];
    documents["keel"] = documents["hull"].clone();
    documents["keel"]["source"]["document"] = json!("Keel");
    let mut placed = model["assembly"]["occurrences"][0].clone();
    placed["name"] = json!("Keel:1");
    placed["document"] = json!("keel");
    let placements = model["assembly"]["occurrences"].as_array_mut().unwrap();
    placements.push(placed);
    let emitted = emit(&model).unwrap();
    let read = commands_named(&emitted.script, "file.insert_step");
    let moved = commands_named(&emitted.script, "component.move_features");
    assert_eq!((read.len(), moved.len()), (2, 2));
    assert_ne!(read[0]["name"], read[1]["name"]);
    for (read, moved) in read.iter().zip(&moved) {
        assert_eq!(moved["features"], json!([read["name"]]));
    }
}

/// Three stored 10 x 10 x 10 mm blocks, each keeping its own file.
fn stored_blocks(with_lumps: bool) -> Value {
    let mut part = read(repo_root().join("tests/models/base_step.json"));
    let seed = part["timeline"][0]["step_bodies"][0].clone();
    let mut stored = Vec::new();
    let mut bodies = Vec::new();
    for at in 0..3 {
        let name = format!("Block{at}");
        let mut body = seed.clone();
        body["step_text"] = json!(seed["step_text"].as_str().unwrap().replace(
            "MANIFOLD_SOLID_BREP('Seed',",
            &format!("MANIFOLD_SOLID_BREP('{name}',")
        ));
        body["name"] = json!(name);
        body[solidcraft_emit::OWN_FILE] = json!(true);
        stored.push(body);
        bodies.push(json!({"name": name}));
    }
    if with_lumps {
        // Only the shape labels matter to the emitter: these stand in for two separate lumps.
        stored.push(json!({"name": "Pair", "step_text":
            "#1=MANIFOLD_SOLID_BREP('Pair',#2);\n#3=BREP_WITH_VOIDS('Pair',#4,(#5));",
            "own_file": true}));
        bodies.push(json!({"name": "Pair"}));
    }
    part["source"]["document"] = json!("Blocks");
    part["timeline"][0]["step_bodies"] = json!(stored);
    part["bodies"] = json!(bodies);
    part
}

fn two_block_parts(part: &Value) -> Value {
    let mut other = part.clone();
    other["source"]["document"] = json!("Other blocks");
    let placed = |key: &str| {
        json!({"name": key, "document": key,
            "matrix_mm": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0],
            "visible": true, "grounded": false})
    };
    json!({"schema": solidcraft_emit::MODEL_SCHEMA, "assembly": {
        "documents": {"first": part, "second": other},
        "occurrences": [placed("first"), placed("second")]}})
}

#[test]
fn stored_single_solids_move_with_their_imports_but_lumps_stay_grouped() {
    for with_lumps in [false, true] {
        let emitted = emit(&stored_blocks(with_lumps)).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        let count = if with_lumps { 4 } else { 3 };
        assert_eq!(emitted.sidecars.len(), count);
        let mut expected = Vec::new();
        for at in 0..count {
            let name = format!("__base_0_{at}");
            expected.push(json!({"command": "file.insert_step", "params": {
                "path": format!("base-0-{at}.step"), "name": name,
                "link": false, "names": "solid", "up": "z"}}));
            expected.push(if at == 3 {
                json!({"command": "component.move_bodies", "params": {
                    "bodies": ["Pair", "Pair (2)"], "component": "root"}})
            } else {
                assert_eq!(emitted.sidecars[at].pieces, [format!("Block{at}")]);
                json!({"command": "component.move_features", "params": {
                    "features": [name], "component": "root"}})
            });
            expected
                .push(json!({"command": "component.activate", "params": {"component": "root"}}));
        }
        assert_eq!(emitted.script, json!({"commands": expected}));
    }
}

#[test]
fn stored_single_solid_imports_find_their_own_part_in_an_assembly() {
    for with_lumps in [false, true] {
        let emitted = emit(&two_block_parts(&stored_blocks(with_lumps))).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        let count = if with_lumps { 4 } else { 3 };
        assert_eq!(emitted.sidecars.len(), 2 * count);
        let commands = emitted.script["commands"].as_array().unwrap();
        let mut imports = std::collections::HashSet::new();
        for (part, component) in [(1, "Blocks"), (2, "Other blocks")] {
            for at in 0..count {
                let path = format!("document-{part}/base-0-{at}.step");
                let imported = commands
                    .iter()
                    .position(|c| c["command"] == "file.insert_step" && c["params"]["path"] == path)
                    .unwrap();
                let name = &commands[imported]["params"]["name"];
                assert!(imports.insert(name.as_str().unwrap()));
                let moved = &commands[imported + 1];
                assert_eq!(moved["params"]["component"], component);
                if at == 3 {
                    assert_eq!(moved["command"], "component.move_bodies");
                    assert_eq!(
                        moved["params"]["bodies"],
                        json!([
                            format!("Pair ({component})"),
                            format!("Pair (2) ({component})")
                        ])
                    );
                } else {
                    assert_eq!(
                        name,
                        &json!(format!("__base_0_{at} ({component}) (document-{part})"))
                    );
                    assert_eq!(moved["command"], "component.move_features");
                    assert_eq!(moved["params"]["features"], json!([name]));
                }
                assert_eq!(
                    commands[imported + 2],
                    json!({"command": "component.activate", "params": {"component": component}})
                );
            }
        }
        assert_eq!(
            commands_named(&emitted.script, "component.move_features").len(),
            6
        );
        assert_eq!(
            commands_named(&emitted.script, "component.move_bodies").len(),
            if with_lumps { 2 } else { 0 }
        );
    }
}

#[test]
fn a_stored_combine_tool_keeps_its_name_and_color_after_an_import_move() {
    let mut part = stored_blocks(false);
    part["timeline"].as_array_mut().unwrap().extend([
        json!({"kind": "rename_body", "name": "Rename", "body": "Block0", "body_name": "Blank"}),
        json!({"kind": "combine", "name": "Cut", "operation": "cut",
            "target": "Blank", "tools": ["Block1"], "keep_tools": true}),
    ]);
    part["bodies"][0]["name"] = json!("Blank");
    part["bodies"][1]["color"] = json!([0, 0, 255]);
    for (model, components) in [
        (part.clone(), vec![""]),
        (two_block_parts(&part), vec![" (Blocks)", " (Other blocks)"]),
    ] {
        let emitted = emit(&model).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        if components.len() == 1 {
            assert!(emitted.all_bodies_named);
            assert_eq!(emitted.named_bodies, ["Blank", "Block1", "Block2"]);
        }
        assert!(commands_named(&emitted.script, "component.move_bodies").is_empty());
        assert_eq!(
            commands_named(&emitted.script, "component.move_features").len(),
            3 * components.len()
        );
        let renamed = commands_named(&emitted.script, "body.rename");
        let combined = commands_named(&emitted.script, "solid.combine");
        let painted = commands_named(&emitted.script, "appearance.assign");
        assert_eq!(
            (renamed.len(), combined.len(), painted.len()),
            (components.len(), components.len(), components.len())
        );
        for (at, end) in components.iter().enumerate() {
            assert_eq!(
                renamed[at],
                json!({"body": format!("Block0{end}"), "name": format!("Blank{end}")})
            );
            assert_eq!(combined[at]["target"], format!("Blank{end}"));
            assert_eq!(combined[at]["tools"], json!([format!("Block1{end}")]));
            assert_eq!(
                painted[at],
                json!({"bodies": [format!("Block1{end}")], "color": [0.0, 0.0, 255.0]})
            );
            assert_eq!(
                emitted.sidecars[at * 3 + 1].pieces,
                [format!("Block1{end}")]
            );
            assert!(emitted.sidecars[at * 3 + 1]
                .text
                .contains(&format!("MANIFOLD_SOLID_BREP('Block1{end}',")));
        }
    }
}

#[test]
fn a_few_stored_surfaces_and_those_marked_keep_files_of_their_own() {
    let mark = |part: &mut Value| {
        for body in part["timeline"][0]["step_bodies"].as_array_mut().unwrap() {
            body[solidcraft_emit::OWN_FILE] = json!(true);
        }
    };
    let few = loose_surfaces(10, |_| {});
    let marked = loose_surfaces(30, mark);
    for ((model, _), count) in few
        .into_iter()
        .zip([10; 2])
        .chain(marked.into_iter().zip([30; 2]))
    {
        let emitted = emit(&model).unwrap();
        assert_eq!(emitted.sidecars.len(), count);
        let moved = commands_named(&emitted.script, "component.move_bodies");
        assert_eq!(moved.len(), count);
        assert!(commands_named(&emitted.script, "component.move_features").is_empty());
    }
}

#[test]
fn surfaces_of_a_shared_file_stay_hidden_and_colored() {
    let change = |part: &mut Value| {
        part["bodies"][4]["visible"] = json!(false);
        part["bodies"][7]["color"] = json!([0, 0, 255]);
        part["bodies"][7]["opacity"] = json!(0.3);
    };
    for (model, end) in loose_surfaces(30, change) {
        let emitted = emit(&model).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        // The see-through one is painted, so it isn't in the shared file.
        let sizes: Vec<usize> = emitted.sidecars.iter().map(|s| s.pieces.len()).collect();
        assert_eq!(sizes, [29, 1]);
        assert_eq!(emitted.sidecars[1].pieces, [format!("Skin7{end}")]);
        let painted = commands_named(&emitted.script, "appearance.assign");
        assert_eq!(painted.len(), 1);
        assert_eq!(painted[0]["bodies"], json!([format!("Skin7{end}")]));
        assert_eq!(painted[0]["color"], json!([0.0, 0.0, 255.0]));
        let hidden = visibility_commands(&emitted.script);
        assert_eq!(hidden.len(), 1);
        assert!(hidden[0].to_string().contains(&format!("Skin4{end}")));
    }
}

#[test]
fn colors_of_bodies_in_a_shared_file_go_to_their_own_body() {
    let file = |name: &str, rgb: &str| {
        format!(
            "ISO-10303-21;\nDATA;\n\
             #1=MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',(#3),#6);\n\
             #2=ADVANCED_BREP_SHAPE_REPRESENTATION('',(#4),#6);\n\
             #3=STYLED_ITEM('',(#5),#4);\n#4=MANIFOLD_SOLID_BREP('{name}',#7);\n\
             #5=COLOUR_RGB('',{rgb});\n#6=REPRESENTATION_CONTEXT('','3D');\n\
             #7=CLOSED_SHELL('',());\nENDSEC;\nEND-ISO-10303-21;\n"
        )
    };
    let part = |case: [u8; 3]| {
        json!({"schema": solidcraft_emit::MODEL_SCHEMA, "source": {"document": "Plug"},
            "timeline": [{"kind": "base_step", "name": "Base", "step_bodies": [
                {"name": "Case", "step_text": file("Case", "1.,0.,0.")},
                {"name": "Window", "step_text": file("Window", "0.,0.,1.")}]}],
            "bodies": [{"name": "Case", "color": case},
                {"name": "Window", "color": [0, 0, 255],
                    "face_colors": [{"color": [250, 250, 250], "points_mm": [[1.0, 2.0, 3.0]]}]}]})
    };
    let identity = json!([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]);
    let assembly = json!({"schema": solidcraft_emit::MODEL_SCHEMA, "assembly": {"documents": {"plug": part([255, 0, 0])},
        "joints": [], "refusals": [], "occurrences": [{"name": "Plug:1", "document": "plug", "matrix_mm": identity,
            "suppressed": false, "visible": true, "grounded": false}]}});
    // The design shows each body with the color of its file, or the case with another one.
    for (model, end, case) in [
        (part([255, 0, 0]), "", None),
        (assembly, " (Plug)", None),
        (part([0, 255, 0]), "", Some([0.0, 255.0, 0.0])),
    ] {
        let emitted = emit(&model).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        let name = |name: &str| format!("{name}{end}");
        assert_eq!(emitted.sidecars.len(), 1);
        assert_eq!(emitted.sidecars[0].pieces, [name("Case"), name("Window")]);
        // Each solid still has the color of its own file.
        for rgb in ["COLOUR_RGB('',1.,0.,0.)", "COLOUR_RGB('',0.,0.,1.)"] {
            assert!(emitted.sidecars[0].text.contains(rgb));
        }
        let mut expected = Vec::new();
        if let Some(color) = case {
            expected.push(json!({"bodies": [name("Case")], "color": color}));
        }
        expected.push(json!({"body": name("Window"), "faces": [[1.0, 2.0, 3.0]],
            "color": [250.0, 250.0, 250.0]}));
        assert_eq!(
            commands_named(&emitted.script, "appearance.assign"),
            expected
        );
    }
}

#[test]
fn a_stored_shape_states_an_accuracy_finer_than_its_small_faces() {
    let file = |accuracy: &str, unit: &str| {
        format!("#1=MANIFOLD_SOLID_BREP('Pin',#2);\n#3=UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE({accuracy}),#4,\n'','');\n#4=(LENGTH_UNIT()NAMED_UNIT(*){unit});")
    };
    let millimeters = "SI_UNIT(.MILLI.,.METRE.)";
    for (accuracy, unit, written) in [
        ("0.01", millimeters, "0.001"),
        ("0.0001", millimeters, "0.0001"),
        ("0.01", "SI_UNIT($,.METRE.)", "0.01"),
    ] {
        let part = json!({"schema": solidcraft_emit::MODEL_SCHEMA, "source": {"document": "Plug"}, "timeline": [{
            "kind": "base_step", "name": "Base", "step_bodies": [
                {"name": "Pin", "step_text": file(accuracy, unit)}]}]});
        let emitted = emit(&part).unwrap();
        assert_eq!(emitted.sidecars[0].text, file(written, unit));
    }
}

#[test]
fn split_names_match_geometry_not_collection_order() {
    check("split_names");
}

// Body names are opaque input data, including names from existing exports.
#[test]
fn old_and_new_internal_body_names_still_read() {
    for prefix in ["__fusion_", "__"] {
        let base_name = format!("{prefix}base_0_0");
        let split_name = format!("{prefix}split_2_0");
        let other_split_name = format!("{prefix}split_2_1");
        let base = read(repo_root().join("tests/models/base_step.json"));
        let base: Value =
            serde_json::from_str(&base.to_string().replace("Seed", &base_name)).unwrap();
        let emitted = emit(&base).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        assert_eq!(emitted.sidecars[0].body_name, base_name);
        assert_eq!(emitted.sidecars[0].pieces, [base_name]);
        assert_eq!(
            emitted.script["commands"][1]["command"],
            "component.move_features"
        );
        assert_eq!(
            emitted.script["commands"][1]["params"]["features"],
            json!([emitted.script["commands"][0]["params"]["name"]])
        );

        // The new spelling is the split replay's own temporary name, so a model may only
        // carry the old spelling as final split body names.
        if prefix != "__fusion_" {
            continue;
        }
        let split = read(repo_root().join("tests/models/split_names.json"));
        let split: Value = serde_json::from_str(
            &split
                .to_string()
                .replace("Right", &split_name)
                .replace("Left", &other_split_name),
        )
        .unwrap();
        let emitted = emit(&split).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        let commands = emitted.script["commands"].as_array().unwrap();
        assert!(commands
            .iter()
            .any(|c| c["command"] == "body.rename" && c["params"]["name"] == split_name));
        assert!(commands
            .iter()
            .any(|c| c["command"] == "body.rename" && c["params"]["name"] == other_split_name));
        assert_eq!(
            commands.last().unwrap()["params"]["bodies"],
            json!([split_name])
        );
    }
}

#[test]
fn ambiguous_split_names_are_refused() {
    let mut model = read(repo_root().join("tests/models/split_names.json"));
    let split = model["timeline"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|t| t["kind"] == "split")
        .unwrap();
    split["result_bodies"][0]["center_of_mass_mm"] = json!([20, 15, 5]);
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.iter().any(|w| w.contains(
        "a finished piece has its center of mass on the splitting plane, so its side is uncertain"
    )));
    assert!(!emitted.script.to_string().contains("body.rename"));
}

#[test]
fn refused_two_sided_extrusion_cannot_become_an_empty_script() {
    let model = json!({"schema":"dutchman-export.model/1", "timeline":[{
        "kind":"unsupported", "name":"SyntheticExtrude", "fusion_type":"ExtrudeFeature",
        "reason":"two-sided extrusion extents must have opposite directions"
    }]});
    assert!(emit(&model)
        .unwrap()
        .warnings
        .join("\n")
        .contains("two-sided extrusion"));
}

#[test]
fn crossed_rectangle_matches_golden() {
    check("crossed_rectangle");
}

#[test]
fn disconnected_new_body_regions_are_emitted() {
    let mut model = read(repo_root().join("tests/models/box.json"));
    let feature = model["timeline"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|f| f["kind"] == "extrude")
        .unwrap();
    let profile = feature["profiles"][0].clone();
    feature["profiles"] = json!([profile.clone(), profile]);
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.is_empty());
    assert!(emitted.script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .any(|c| c["command"] == "solid.extrude"
            && c["params"]["profiles"].as_array().unwrap().len() == 2));
}

#[test]
fn sheet_flange_matches_golden() {
    check("sheet_flange");
}

#[test]
fn flange_setbacks_reach_the_command() {
    let mut model = read(repo_root().join("tests/models/sheet_flange.json"));
    let flange = model["timeline"]
        .as_array_mut()
        .unwrap()
        .last_mut()
        .unwrap();
    flange["parameters"]["start_setback"] = json!(5.0);
    flange["parameters"]["end_setback"] = json!(12.0);
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
    let command = emitted.script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["command"] == "sheet.flange" && c["params"]["type"] == "edge")
        .unwrap();
    assert_eq!(command["params"]["start_setback"], json!(5.0));
    assert_eq!(command["params"]["end_setback"], json!(12.0));
}

#[test]
fn flange_one_sided_or_negative_setback_is_refused() {
    for (start, end) in [(Some(5.0), None), (Some(-1.0), Some(2.0))] {
        let mut model = read(repo_root().join("tests/models/sheet_flange.json"));
        let flange = model["timeline"]
            .as_array_mut()
            .unwrap()
            .last_mut()
            .unwrap();
        for (key, value) in [("start_setback", start), ("end_setback", end)] {
            if let Some(value) = value {
                flange["parameters"][key] = json!(value);
            }
        }
        let emitted = emit(&model).unwrap();
        assert!(emitted.warnings.iter().any(|w| w.contains("both setbacks")));
    }
}

#[test]
fn flange_relief_rule_preserves_dimensions() {
    let mut model = read(repo_root().join("tests/models/sheet_flange.json"));
    let flange = model["timeline"]
        .as_array_mut()
        .unwrap()
        .last_mut()
        .unwrap();
    flange["parameters"]["bend_relief_shape"] = json!("rectangular");
    flange["relief_rule"] = json!({"thickness":2.0,"bend_radius":1.0,
        "k_factor":0.44,"unfold_method":"k_factor","bend_relief_shape":"rectangular",
        "relief_width":1.25,"relief_depth":2.5});
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
    let commands = emitted.script["commands"].as_array().unwrap();
    let rule = commands
        .iter()
        .filter(|c| c["command"] == "sheet.manage_rules")
        .last()
        .unwrap();
    assert_eq!(rule["params"]["relief_width"], json!(1.25));
    assert_eq!(rule["params"]["relief_depth"], json!(2.5));
    model["timeline"]
        .as_array_mut()
        .unwrap()
        .last_mut()
        .unwrap()["relief_rule"]["relief_depth"] = json!(-1);
    assert!(emit(&model)
        .unwrap()
        .warnings
        .iter()
        .any(|w| w.contains("relief dimensions")));
}

#[test]
fn flange_unknown_override_is_refused() {
    let mut model = read(repo_root().join("tests/models/sheet_flange.json"));
    model["timeline"]
        .as_array_mut()
        .unwrap()
        .last_mut()
        .unwrap()["parameters"]["start_extension"] = json!(5);
    let emitted = emit(&model).unwrap();
    assert!(emitted
        .warnings
        .iter()
        .any(|w| w.contains("unrecognized parameter")));
}

#[test]
fn flange_position_and_offset_reach_the_command() {
    // Tangent to Side at 60 degrees: thickness 1, inner radius 2.
    let mut model = read(repo_root().join("tests/models/sheet_flange.json"));
    let last = model["timeline"].as_array().unwrap().len() - 1;
    model["timeline"][last]["parameters"]["position"] = json!("tangent");
    model["timeline"][last]["parameters"]["offset"] = json!(-0.401923789);
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
    let flanges = sheet_commands(&emitted.script, "sheet.flange");
    let edge = flanges.iter().find(|p| p["type"] == "edge").unwrap();
    assert_eq!(edge["position"], json!("tangent"));
    assert_eq!(edge["offset"], json!(-0.401923789));
    model["timeline"][last]["parameters"]["offset"] = json!("deep");
    let emitted = emit(&model).unwrap();
    let flanges = sheet_commands(&emitted.script, "sheet.flange");
    assert!(!flanges.iter().any(|p| p["type"] == "edge"));
}

#[test]
fn rectangular_pattern_matches_golden() {
    check("rectangular_pattern");
}

#[test]
fn circular_pattern_matches_golden() {
    check("circular_pattern");
}

#[test]
fn coil_matches_golden() {
    check("coil");
}

#[test]
fn inventor_sweep_matches_golden() {
    check("sweep_inventor");
}

#[test]
fn shell_matches_golden() {
    check("shell");
}
#[test]
fn split_matches_golden() {
    check("split");
}

#[test]
fn extrude_to_matches_golden() {
    check("extrude_to");
}

#[test]
fn both_sweep_forms_keep_translation_refusals() {
    for fixture in ["sweep", "sweep_inventor"] {
        for (key, value) in [
            ("twist_deg", json!(1441)),
            ("taper_deg", json!(2)),
            ("rails", json!([])),
        ] {
            let mut model = read(repo_root().join(format!("tests/models/{fixture}.json")));
            model["timeline"][2][key] = value;
            let emitted = emit(&model).unwrap();
            assert!(emitted
                .warnings
                .iter()
                .any(|w| w.contains(key)
                    || w.contains("the sweep twist must be within +/-1440 degrees")));
            assert!(!emitted.script["commands"]
                .as_array()
                .unwrap()
                .iter()
                .any(|c| c["command"] == "solid.sweep"));
        }
    }
}

#[test]
fn named_reader_refusals_preserve_only_the_prior_solid() {
    for (name, reason) in [
        ("assembly_refusal", "AssemblyConstraintSet Pin"),
        (
            "profile_curve_refusal",
            "Boundary (SketchControlPointSpline)",
        ),
    ] {
        let model = read(repo_root().join(format!("tests/models/{name}.json")));
        let golden = read(repo_root().join(format!("tests/golden/{name}.solidcraft.json")));
        let result = emit(&model).expect("partial model");
        assert_eq!(
            normalize_numbers(&result.script),
            normalize_numbers(&golden)
        );
        assert!(result
            .warnings
            .iter()
            .any(|warning| warning.contains(reason)));
    }
}

#[test]
fn inventor_edge_readers_match_goldens() {
    check("inventor_chamfer_reader");
    check("inventor_fillet_reader");
}

#[test]
fn inventor_named_refusals_preserve_only_verified_geometry() {
    let model = read(repo_root().join("tests/models/inventor_named_refusals.json"));
    let emitted = emit(&model).unwrap();
    let golden = read(repo_root().join("tests/golden/inventor_named_refusals.solidcraft.json"));
    assert_eq!(
        normalize_numbers(&emitted.script),
        normalize_numbers(&golden)
    );
    for name in ["Mirror1", "Loft1", "Taper1", "FromTo1"] {
        assert!(
            emitted
                .warnings
                .iter()
                .any(|warning| warning.contains(name)),
            "{name}"
        );
    }
}

#[test]
fn chamfer_reference_faces_match_goldens() {
    check("chamfer_two_distances");
    check("chamfer_distance_angle");
}

#[test]
fn chamfer_reference_face_refusals() {
    for patch in [
        json!({"angle_deg":30}),
        json!({"distance2_mm":2,"reference_flip":"false"}),
        json!({"distance2_mm":2,"angle_deg":30,"reference_flip":false}),
        json!({"angle_deg":180,"reference_flip":true}),
        json!({"distance2_mm":0,"reference_flip":false}),
    ] {
        let mut model = read(repo_root().join("tests/models/inventor_chamfer_reader.json"));
        let item = model["timeline"]
            .as_array_mut()
            .unwrap()
            .last_mut()
            .unwrap();
        item.as_object_mut()
            .unwrap()
            .extend(patch.as_object().unwrap().clone());
        let result = emit(&model).unwrap();
        assert_eq!(result.warnings.len(), 1);
        assert!(!result.script["commands"]
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["command"] == "solid.chamfer"));
    }
}

#[test]
fn assembly_instances_matches_golden() {
    check("assembly_instances");
}

#[test]
fn a_part_alone_has_the_commands_it_has_in_the_whole_assembly() {
    let mut model = read(repo_root().join("tests/models/assembly_instances.json"));
    let block = model["assembly"]["documents"]["block"].clone();
    // The two parts share the name of their file, so the second component gets another one.
    model["assembly"]["documents"]["second"] = block;
    model["assembly"]["occurrences"][1]["document"] = json!("second");
    let whole = emit(&model).unwrap();
    let alone = solidcraft_emit::emit_alone(&model, &Default::default(), "second").unwrap();
    let commands = whole.script["commands"].as_array().unwrap();
    let ids = |id: &str| -> Vec<usize> {
        (0..commands.len())
            .filter(|at| commands[*at]["command"] == id)
            .collect()
    };
    let (start, end) = (ids("component.create")[1], ids("occurrence.ground")[1]);
    assert_eq!(commands[start]["params"]["name"], "box (2)");
    let own = alone.script["commands"].as_array().unwrap();
    // The first part has brought the parameter that both use.
    assert_eq!(own[0], commands[0]);
    assert_eq!(own[0]["command"], "parameters.add");
    assert_eq!(own[1..own.len() - 1], commands[start..=end]);
    assert_eq!(own[own.len() - 1]["command"], "component.activate");
    assert_eq!(alone.part_of_component, whole.part_of_component);
}

/// The assembly of instances with these two placements of its one part.
fn mirrored_instances(first: [i32; 12], second: [i32; 12]) -> Value {
    let mut model = read(repo_root().join("tests/models/assembly_instances.json"));
    model["assembly"]["documents"]["block"]["timeline"][1]["body_name"] = json!("Body1");
    model["assembly"]["occurrences"][0]["matrix_mm"] = json!(first);
    model["assembly"]["occurrences"][1]["matrix_mm"] = json!(second);
    model
}

fn commands_named(script: &Value, id: &str) -> Vec<Value> {
    script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|command| command["command"] == id)
        .map(|command| normalize_numbers(&command["params"]))
        .collect()
}

const UPRIGHT: [i32; 12] = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0];
const MIRRORED: [i32; 12] = [-1, 0, 0, 100, 0, 1, 0, 0, 0, 0, 1, 0];

#[test]
fn a_mirrored_placement_places_a_mirrored_part_that_keeps_its_steps() {
    let emitted = emit(&mirrored_instances(UPRIGHT, MIRRORED)).unwrap();
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
    let script = &emitted.script;
    let components = commands_named(script, "component.create");
    assert_eq!(components[0]["name"], "box");
    assert_eq!(components[1]["name"], "box (mirrored)");
    assert_eq!(commands_named(script, "solid.extrude").len(), 2);
    assert_eq!(
        commands_named(script, "solid.mirror"),
        [
            json!({"bodies":["Body1 (box (mirrored))"], "plane":"YZ", "combine":false,
            "body_names":["Body1 (box (mirrored)) mirrored"]})
        ]
    );
    assert_eq!(
        commands_named(script, "solid.remove"),
        [json!({"bodies":["Body1 (box (mirrored))"]})]
    );
    assert_eq!(
        commands_named(script, "body.rename"),
        [json!({"body":"Body1 (box (mirrored)) mirrored", "name":"Body1 (box (mirrored))"})]
    );
    // The reflection is in the part, so the placement that is left is rigid.
    let moves = commands_named(script, "occurrence.move");
    assert_eq!(moves[1]["occurrence"], "box (mirrored):1");
    assert_eq!(
        moves[1]["to_matrix"],
        normalize_numbers(&json!([1, 0, 0, 100, 0, 1, 0, 0, 0, 0, 1, 0]))
    );
}

#[test]
fn mirrored_placements_share_one_mirrored_part() {
    let turned = [0, 1, 0, 40, 1, 0, 0, 0, 0, 0, 1, 0];
    let mut model = mirrored_instances(MIRRORED, turned);
    model["assembly"]["occurrences"][1]["visible"] = json!(false);
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
    let script = &emitted.script;
    assert_eq!(commands_named(script, "component.create").len(), 1);
    assert_eq!(commands_named(script, "occurrence.copy").len(), 1);
    assert_eq!(commands_named(script, "solid.mirror").len(), 1);
    assert_eq!(
        commands_named(script, "occurrence.move")[1]["to_matrix"],
        normalize_numbers(&json!([0, 1, 0, 40, -1, 0, 0, 0, 0, 0, 1, 0]))
    );
    assert_eq!(
        commands_named(script, "browser.visibility"),
        [normalize_numbers(
            &json!({"items":["Body1 (box (mirrored)) (box (mirrored):2)"], "visible":false})
        )]
    );
}

#[test]
fn two_reflections_down_a_subassembly_cancel() {
    let mut model = mirrored_instances(UPRIGHT, UPRIGHT);
    let mut child = model["assembly"]["occurrences"][1].clone();
    child["matrix_mm"] = json!(MIRRORED);
    let mut upright = child.clone();
    upright["name"] = json!("plain");
    upright["matrix_mm"] = json!(UPRIGHT);
    model["assembly"]["occurrences"] = json!([{"name":"Sub", "suppressed":false, "visible":true,
        "grounded":false, "matrix_mm":MIRRORED, "children":[child, upright]}]);
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
    let script = &emitted.script;
    let components = commands_named(script, "component.create");
    assert_eq!(components[0]["name"], "box");
    assert_eq!(components[1]["name"], "box (mirrored)");
    assert_eq!(commands_named(script, "solid.mirror").len(), 1);
}

#[test]
fn a_mirrored_part_with_an_unnamed_body_mirrors_its_stored_shape() {
    let stored = read(repo_root().join("tests/models/base_step.json"))["timeline"][0].clone();
    let mut model = mirrored_instances(UPRIGHT, MIRRORED);
    let part = &mut model["assembly"]["documents"]["block"];
    part["bodies"][0]["name"] = json!("Unnamed");
    part["stored"] = stored.clone();
    let emitted = emit(&model).unwrap();
    let script = &emitted.script;
    // The part that isn't mirrored keeps its steps, and isn't counted as stored.
    assert_eq!(commands_named(script, "solid.extrude").len(), 1);
    assert!(emitted.stored.is_empty());
    assert_eq!(commands_named(script, "file.insert_step").len(), 1);
    let name = stored["step_bodies"][0]["name"].as_str().unwrap();
    assert_eq!(
        commands_named(script, "solid.mirror")[0]["bodies"],
        json!([format!("{name} (box (mirrored))")])
    );
    assert!(
        emitted
            .warnings
            .join("\n")
            .contains("can't be mirrored safely"),
        "{:?}",
        emitted.warnings
    );
    // Without a stored shape the placement is left out by name.
    model["assembly"]["documents"]["block"]
        .as_object_mut()
        .unwrap()
        .remove("stored");
    let emitted = emit(&model).unwrap();
    assert!(commands_named(&emitted.script, "solid.mirror").is_empty());
    assert_eq!(commands_named(&emitted.script, "component.create").len(), 1);
    let warnings = emitted.warnings.join("\n");
    assert!(
        warnings.contains("block2") && warnings.contains("mirrored placement"),
        "{warnings}"
    );
}

#[test]
fn assembly_relationship_refuses_by_name() {
    let model = json!({"schema":"dutchman-export.model/1", "assembly":{
        "documents":{}, "occurrences":[], "refusals":["Mate1: MateConstraint requires verified frames"]}});
    assert!(emit(&model).unwrap().warnings.join("\n").contains("Mate1"));
}

#[test]
fn assembly_suppressed_unresolved_reference_is_not_dereferenced() {
    let model = json!({"schema":"dutchman-export.model/1", "assembly":{
        "documents":{}, "refusals":[], "occurrences":[{"name":"missing", "suppressed":true}]}});
    assert!(emit(&model).is_ok());
}

/// The commands of a script, without its visibility commands.
fn without_visibility(script: &Value) -> Vec<Value> {
    script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["command"] != "browser.visibility")
        .cloned()
        .collect()
}

fn visibility_commands(script: &Value) -> Vec<&Value> {
    script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["command"] == "browser.visibility")
        .collect()
}

/// The feature names of each command that hides bodies by feature.
fn hidden_features(script: &Value) -> Vec<Vec<String>> {
    visibility_commands(script)
        .iter()
        // The others hide the sketches of a hidden part.
        .filter(|command| !command["params"]["features"].is_null())
        .map(|command| {
            assert_eq!(command["params"]["visible"], false);
            arr(&command["params"]["features"])
        })
        .collect()
}

fn arr(names: &Value) -> Vec<String> {
    let names = names.as_array().unwrap();
    names
        .iter()
        .map(|name| name.as_str().unwrap().to_string())
        .collect()
}

#[test]
fn hidden_body_matches_golden() {
    check("hidden_body");
}

#[test]
fn assembly_hidden_matches_golden() {
    check("assembly_hidden");
}

#[test]
fn hidden_named_body_is_hidden_without_a_note() {
    let mut model = read(repo_root().join("tests/models/hidden_body.json"));
    let hidden = emit(&model).unwrap();
    model["bodies"][0]["visible"] = json!(true);
    let visible = emit(&model).unwrap();
    assert_eq!(
        without_visibility(&hidden.script),
        without_visibility(&visible.script)
    );
    assert!(visibility_commands(&visible.script).is_empty());
    assert_eq!(visibility_commands(&hidden.script).len(), 1);
    assert!(hidden.infos.is_empty() && hidden.warnings.is_empty());
}

#[test]
fn hidden_occurrence_keeps_geometry_and_is_hidden_without_a_note() {
    let mut model = read(repo_root().join("tests/models/assembly_hidden.json"));
    let hidden = emit(&model).unwrap();
    model["assembly"]["occurrences"][1]["visible"] = json!(true);
    let visible = emit(&model).unwrap();
    assert_eq!(
        without_visibility(&hidden.script),
        without_visibility(&visible.script)
    );
    assert!(visibility_commands(&visible.script).is_empty());
    assert!(hidden.warnings.is_empty() && hidden.infos.is_empty());
}

#[test]
fn hidden_parent_hides_every_part_below_it() {
    let mut model = read(repo_root().join("tests/models/assembly_hidden.json"));
    model["assembly"]["occurrences"] = json!([{
        "name": "sub", "suppressed": false, "visible": false, "grounded": false,
        "matrix_mm": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0],
        "children": model["assembly"]["occurrences"].clone()
    }]);
    let hidden = emit(&model).unwrap();
    let names: Vec<_> = visibility_commands(&hidden.script)
        .iter()
        .flat_map(|c| c["params"]["items"].as_array().unwrap().clone())
        .collect();
    assert_eq!(
        names,
        ["Sketch1 (box)", "Plate (box)", "Plate (box) (box:2)"].map(|name| json!(name))
    );
}

#[test]
fn one_hidden_copy_without_body_names_is_hidden_by_occurrence_path() {
    // A feature name covers every copy, and the other copy must stay visible.
    let mut model = read(repo_root().join("tests/models/assembly_instances.json"));
    let visible = emit(&model).unwrap();
    for hidden_copy in [0, 1] {
        model["assembly"]["occurrences"][hidden_copy]["visible"] = json!(false);
        let hidden = emit(&model).unwrap();
        assert_eq!(hidden.script["commands"], visible.script["commands"]);
        assert!(hidden.warnings.is_empty());
        assert!(hidden.infos.is_empty());
        let placements = hidden.script["occurrence_visibility"]["placements"]
            .as_array()
            .unwrap();
        assert_eq!(placements.len(), 1);
        let index = placements[0].as_u64().unwrap() as usize;
        assert_eq!(
            hidden.script["commands"][index]["command"],
            if hidden_copy == 0 {
                "component.create"
            } else {
                "occurrence.copy"
            }
        );
        model["assembly"]["occurrences"][hidden_copy]["visible"] = json!(true);
    }
}

#[test]
fn a_part_with_every_body_hidden_is_hidden_by_its_features() {
    let mut model = read(repo_root().join("tests/models/assembly_instances.json"));
    let visible = emit(&model).unwrap();
    for (_, document) in model["assembly"]["documents"].as_object_mut().unwrap() {
        for body in document["bodies"].as_array_mut().unwrap() {
            body["name"] = json!("Synthetic solid");
            body["visible"] = json!(false);
        }
    }
    let hidden = emit(&model).unwrap();
    assert_eq!(
        without_visibility(&hidden.script),
        without_visibility(&visible.script)
    );
    assert_eq!(hidden_features(&hidden.script), [["Extrude1 (box)"]]);
    assert!(hidden.warnings.is_empty() && hidden.infos.is_empty());
    let part = emit(&model["assembly"]["documents"]["block"]).unwrap();
    assert_eq!(hidden_features(&part.script), [["Extrude1"]]);
    assert!(part.infos.is_empty());
}

#[test]
fn a_feature_without_a_name_gets_one_only_to_hide_its_body() {
    let mut model = read(repo_root().join("tests/models/mirror_bodies.json"));
    let visible = emit(&model).unwrap();
    assert!(!visible.script.to_string().contains("mirror 1"));
    model["bodies"] = json!([
        {"name": "Seed", "volume_mm3": 1000.0, "visible": false},
        {"name": "Copy", "volume_mm3": 1000.0, "visible": false}
    ]);
    let hidden = emit(&model).unwrap();
    assert_eq!(hidden_features(&hidden.script), [["Seed", "mirror 1"]]);
    assert!(hidden.infos.is_empty());
}

#[test]
fn one_hidden_body_without_a_name_stays_visible_and_is_named() {
    let mut model = read(repo_root().join("tests/models/box.json"));
    let mut second = model["bodies"][0].clone();
    second["name"] = json!("Cover");
    second["visible"] = json!(false);
    model["bodies"].as_array_mut().unwrap().push(second);
    let hidden = emit(&model).unwrap();
    assert!(visibility_commands(&hidden.script).is_empty());
    assert_eq!(hidden.infos.len(), 1);
    assert!(hidden.infos[0].starts_with("Cover: this body is hidden in the design"));
}

#[test]
fn a_hidden_revolve_with_later_features_is_hidden() {
    let mut model = read(repo_root().join("tests/models/assembly_sketch_names.json"));
    let fillet = read(repo_root().join("tests/models/box_fillet.json"));
    model["assembly"]["documents"]["box"] = fillet;
    let visible = emit(&model).unwrap();
    for occurrence in model["assembly"]["occurrences"].as_array_mut().unwrap() {
        occurrence["visible"] = json!(false);
    }
    let hidden = emit(&model).unwrap();
    assert_eq!(
        without_visibility(&hidden.script),
        without_visibility(&visible.script)
    );
    let features = hidden_features(&hidden.script);
    assert_eq!(features.len(), 2);
    assert!(features[0].iter().any(|name| name.starts_with("Fillet1 (")));
    assert_eq!(features[1], ["Revolve1 (revolve)"]);
    assert!(hidden.infos.is_empty());
}

#[test]
fn a_hidden_parent_hides_the_parts_below_it_by_their_features() {
    let mut model = read(repo_root().join("tests/models/assembly_nested.json"));
    let visible = emit(&model).unwrap();
    model["assembly"]["occurrences"][0]["visible"] = json!(false);
    let hidden = emit(&model).unwrap();
    assert_eq!(
        without_visibility(&hidden.script),
        without_visibility(&visible.script)
    );
    assert_eq!(hidden_features(&hidden.script), [["Extrude1 (box)"]]);
    assert!(hidden.warnings.is_empty() && hidden.infos.is_empty());
}

#[test]
fn assembly_nested_matches_golden() {
    check("assembly_nested");
}

#[test]
fn path_pattern_line_matches_golden() {
    check("path_pattern_line");
}

#[test]
fn fusion_batch3_matches_goldens() {
    for name in [
        "combine_join",
        "combine_cut",
        "combine_intersect",
        "offset_faces",
        "fillet_chord",
    ] {
        check(name);
    }
}

#[test]
fn coil_native_matches_golden() {
    check("coil_native");
}

#[test]
fn thread_cosmetic_matches_golden() {
    check("thread_cosmetic");
}

#[test]
fn a_thread_label_is_written_as_solidcraft_names_it_or_left_out_with_a_note() {
    let model = |standard: &str, designation: &str, body: &str| {
        json!({"schema":"dutchman-export.model/1", "timeline":[
            {"kind":"sketch", "id":"s", "name":"Sketch1", "plane":{"origin":[0,0,0], "x_dir":[1,0,0], "y_dir":[0,1,0]},
             "circles":[{"id":"c1", "center":[0,0], "radius_mm":5}]},
            {"kind":"extrude", "id":"e", "name":"Extrude1", "sketch":"s", "operation":"new", "body_name":"Body1",
             "profiles":[{"loops":[{"outer":true, "curves":["c1"]}]}],
             "extent":{"type":"distance", "distance_mm":20.0, "direction":"positive"}},
            {"kind":"thread", "id":"t", "name":"Thread1 (cosmetic)", "parameters":{"standard":standard,
             "designation":designation, "class":"6g", "hand":"left", "modeled":false,
             "faces":[{"body":body, "point":[5,0,10]}]}}]})
    };
    for (standard, designation, written) in [
        ("ISO Metric profile", "M10x1.5", "M10x1.5"),
        ("ANSI Unified Screw Threads", "10-24 UNC", "#10-24 UNC"),
    ] {
        let emitted = emit(&model(standard, designation, "Body1")).unwrap();
        let labels = commands_named(&emitted.script, "solid.thread");
        assert_eq!(labels.len(), 1, "{:?}", emitted.warnings);
        assert_eq!(labels[0]["designation"], written);
        assert_eq!(labels[0]["name"], "Thread1 (cosmetic)");
        assert_eq!(labels[0]["class"], "6g");
        assert_eq!(labels[0]["hand"], "left");
        assert!(labels[0].get("standard").is_none());
    }
    for (standard, body) in [
        ("ISO Pipe Threads", "Body1"),
        ("ISO Metric profile", "Body9"),
    ] {
        let emitted = emit(&model(standard, "M10x1.5", body)).unwrap();
        assert!(commands_named(&emitted.script, "solid.thread").is_empty());
        assert_eq!(commands_named(&emitted.script, "solid.extrude").len(), 1);
        let notes: Vec<_> = emitted
            .warnings
            .iter()
            .filter(|note| note.starts_with("Info: Thread1") && note.contains("isn't carried over"))
            .collect();
        assert_eq!(notes.len(), 1, "{:?}", emitted.warnings);
    }
}

#[test]
fn thread_modeled_matches_golden() {
    check("thread_modeled");
}

#[test]
fn draft_matches_golden() {
    check("draft");
}

/// A face with two sides: split at half height, then drafted 5 degrees above and 10 below. The block
/// is 40 x 30 x 10, so 12000 - 30 * 5 * 5 * (tan 5 + tan 10) / 2 = 11901.069133 mm3 are left.
#[test]
fn a_draft_with_two_sides_is_a_face_split_and_two_drafts() {
    let mut model = read(repo_root().join("tests/models/draft.json"));
    let timeline = model["timeline"].as_array_mut().unwrap();
    let extrude = timeline
        .iter_mut()
        .find(|row| row["kind"] == "extrude")
        .unwrap();
    extrude["body_name"] = json!("Body1");
    timeline.pop();
    let neutral = json!({"origin": [0, 0, 5], "normal": [0, 0, 1]});
    let upper = json!({"faces": [[40, 15, 7.5]], "angle": 5, "neutral": neutral, "pull": [0, 0, 1],
        "name": "Draft1_d1", "body": "Body1"});
    let lower = json!({"faces": [[40, 15, 2.5]], "angle": -10, "neutral": neutral, "pull": [0, 0, 1],
        "name": "Draft1_d2", "body": "Body1"});
    timeline.extend([
        json!({"id": "t3", "name": "Draft1_s1", "kind": "split_face", "suppressed": false,
            "body": "Body1", "faces": [[40, 15, 5]], "plane": neutral}),
        json!({"id": "t3_d1", "name": "Draft1_d1", "kind": "draft", "suppressed": false,
            "parameters": upper}),
        json!({"id": "t3_d2", "name": "Draft1_d2", "kind": "draft", "suppressed": false,
            "parameters": lower}),
    ]);
    let emitted = emit(&model).expect("emit");
    let commands = emitted.script["commands"].as_array().unwrap();
    assert_eq!(
        commands[commands.len() - 3..],
        [
            json!({"command": "solid.split_face", "params":
                {"body": "Body1", "faces": [[40, 15, 5]], "plane": neutral}}),
            json!({"command": "solid.draft", "params": upper}),
            json!({"command": "solid.draft", "params": lower}),
        ]
    );
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
}

#[test]
fn emboss_matches_golden() {
    check("emboss");
}

#[test]
fn loft_matches_golden() {
    check("loft");
}

#[test]
fn rib_matches_golden() {
    check("rib");
}

#[test]
fn web_matches_golden() {
    check("web");
}

#[test]
fn loft_guides_resolve_timeline_sketch_ids() {
    let mut model = read(repo_root().join("tests/models/loft.json"));
    let loft = model["timeline"]
        .as_array_mut()
        .unwrap()
        .last_mut()
        .unwrap();
    loft["rails"] = json!([{"sketch": "t1", "curves": ["l1"]}]);
    loft["rail_fit"] = json!("stretch");
    loft["connectors"] = json!([[{"curve":"l1", "at":0.5}, {"curve":"l1", "at":0.5}]]);
    let result = emit(&model).unwrap();
    let params = &result.script["commands"]
        .as_array()
        .unwrap()
        .last()
        .unwrap()["params"];
    assert_eq!(params["rails"][0]["sketch"], "Sketch1");
    assert_eq!(params["rail_fit"], "stretch");
    assert_eq!(params["connectors"][0][0]["at"], 0.5);
}

#[test]
fn loft_ends_reach_the_command() {
    for (key, value) in [
        ("continuity", json!(["g1", "g0"])),
        ("leave", json!([{"angle": -5.5, "strength": 0.8}, null])),
    ] {
        let mut model = read(repo_root().join("tests/models/loft.json"));
        let loft = model["timeline"]
            .as_array_mut()
            .unwrap()
            .last_mut()
            .unwrap();
        loft[key] = value.clone();
        let result = emit(&model).unwrap();
        let command = result.script["commands"]
            .as_array()
            .unwrap()
            .last()
            .unwrap();
        assert_eq!(command["command"], "solid.loft");
        assert_eq!(command["params"][key], value);
    }
}

#[test]
fn a_variable_fillet_along_a_chain_keeps_its_radii_and_follows_the_chain() {
    let result = emit(&json!({"schema": "dutchman-export.model/1", "timeline": [
    {"kind":"fillet", "name":"Round", "fillet_type":"variable", "tangent_chain":true,
     "start":[60,0,10], "radius2_mm":0, "mid":[[0.25,2.0]], "smooth":true,
     "edge_sets":[{"radius_mm":3, "edges":[{"point":[5,0,10]}]}]}]}))
    .unwrap();
    assert_eq!(
        commands_named(&result.script, "solid.fillet")[0],
        normalize_numbers(&json!({
            "name":"Round", "type":"variable", "tangent_chain":true, "start":[60,0,10],
            "radius":3, "radius2":0, "mid":[[0.25,2]], "smooth":true, "edges":[[5,0,10]]
        }))
    );
}

#[test]
fn variable_and_setback_fillet_goldens() {
    check("fillet_variable");
    check("fillet_setback");
    check("inventor_fillet_variable");
    check("inventor_fillet_setback");
}

/// A wall 10 thick, 50 long, and 30 high whose top is one round of radius 5. SolidCraft has full rounds since
/// 0.71.0. The numbers of the body in the model are calculated from the outline, not measured.
#[test]
fn full_round_matches_golden() {
    check("fillet_full_round");
}

#[test]
fn coil_native_inventor_matches_golden() {
    check("coil_native_inventor");
}

#[test]
fn inventor_extrusion_options_match_goldens() {
    for name in [
        "inventor_from_to",
        "inventor_to_plane",
        "inventor_distance_from_plane",
        "inventor_two_sides",
    ] {
        check(name);
    }
}

#[test]
fn sheet_flange_reverse_matches_golden() {
    check("sheet_flange_reverse");
}

#[test]
fn inventor_rib_normal_symmetric_matches_golden() {
    check("inventor_rib_normal_symmetric");
}

#[test]
fn inventor_corner_round_matches_golden() {
    check("inventor_corner_round");
}

#[test]
fn mirror_bodies_offset_matches_golden() {
    check("mirror_bodies_offset");
}

#[test]
fn rectangular_pattern_suppressed_matches_golden() {
    check("rectangular_pattern_suppressed");
}

#[test]
fn circular_pattern_suppressed_matches_golden() {
    check("circular_pattern_suppressed");
}

#[test]
fn rule_fillet_and_thicken_goldens() {
    check("rule_fillet");
    check("thicken");
    check("thicken_inventor");
}

#[test]
fn assembly_joint_goldens() {
    for kind in [
        "rigid",
        "revolute",
        "slider",
        "cylindrical",
        "pin_slot",
        "planar",
        "ball",
    ] {
        check(&format!("joint_{kind}"));
        check(&format!("joint_{kind}_as_built"));
    }
}

#[test]
fn inventor_slider_and_cylindrical_as_built_preserve_axis_and_limits() {
    for (kind, limits) in [
        ("slider", json!([[-20, 30]])),
        ("cylindrical", json!([[-90, 180], [-20, 30]])),
    ] {
        let mut model = read(repo_root().join(format!("tests/models/joint_{kind}_as_built.json")));
        model["source"]["app"] = json!("inventor");
        let joint = &mut model["assembly"]["joints"][0];
        joint["a"]["x"] = json!([0, 1, 0]);
        joint["a"]["z"] = json!([1, 0, 0]);
        joint["b"]["x"] = json!([0, 1, 0]);
        joint["b"]["z"] = json!([1, 0, 0]);
        joint["limits"] = limits.clone();
        let result = emit(&model).unwrap();
        let command = result.script["commands"]
            .as_array()
            .unwrap()
            .last()
            .unwrap();
        assert_eq!(command["command"], json!("joint.as_built"));
        assert_eq!(command["params"]["type"], json!(kind));
        assert_eq!(command["params"]["at"]["z"], json!([1, 0, 0]));
        assert_eq!(command["params"]["limits"], limits);
    }
}

#[test]
fn joint_missing_occurrence_refuses_by_name() {
    let mut model = read(repo_root().join("tests/models/joint_rigid.json"));
    model["assembly"]["joints"][0]["a"]["occurrence"] = json!("Absent");
    let error = emit(&model).unwrap().warnings.join("\n");
    assert!(error.contains("joint_rigid") && error.contains("Absent"));
}

#[test]
fn a_joint_of_a_component_with_itself_is_named_and_the_others_stay() {
    let mut model = read(repo_root().join("tests/models/joint_rigid.json"));
    let alone = emit(&model).unwrap();
    let mut own = model["assembly"]["joints"][0].clone();
    own["name"] = json!("Own");
    own["b"] = own["a"].clone();
    model["assembly"]["joints"]
        .as_array_mut()
        .unwrap()
        .insert(0, own);
    let result = emit(&model).unwrap();
    assert_eq!(result.script["commands"], alone.script["commands"]);
    assert!(result
        .warnings
        .iter()
        .any(|w| w.contains("\"Own\"") && w.contains("can't move against itself")));
}

#[test]
fn joint_values_and_lateral_offsets_are_preserved() {
    let mut model = read(repo_root().join("tests/models/joint_cylindrical.json"));
    model["assembly"]["joints"][0]["values"] = json!([20, 3]);
    model["assembly"]["joints"][0]["offset_x"] = json!(4);
    model["assembly"]["joints"][0]["offset_y"] = json!(5);
    let result = emit(&model).unwrap();
    let params = &result.script["commands"]
        .as_array()
        .unwrap()
        .last()
        .unwrap()["params"];
    assert_eq!(params["values"], json!([20, 3]));
    assert_eq!(params["offset_x"], json!(4));
    assert_eq!(params["offset_y"], json!(5));
}

#[test]
fn a_motion_link_keeps_the_joints_where_they_stand() {
    let mut model = read(repo_root().join("tests/models/joint_cylindrical.json"));
    model["assembly"]["joints"][0]["name"] = json!("Crank");
    model["assembly"]["joints"][0]["values"] = json!([20, 0]);
    let mut slide = model["assembly"]["joints"][0].clone();
    slide["name"] = json!("Slide");
    slide["values"] = json!([0, 3]);
    model["assembly"]["joints"]
        .as_array_mut()
        .unwrap()
        .push(slide);
    let link = json!({"a": "Crank", "ia": 0, "b": "Slide", "ib": 1, "ratio": 0.1, "offset": 1.0});
    model["assembly"]["motion_links"] = json!([link]);
    let result = emit(&model).unwrap();
    let last = result.script["commands"]
        .as_array()
        .unwrap()
        .last()
        .unwrap();
    assert_eq!(last["command"], json!("joint.motion_link"));
    assert_eq!(last["params"], link);

    // Another offset would move the slide, and a joint that isn't there can't be linked.
    for (key, value, reason) in [
        ("offset", json!(2), "would move Slide"),
        ("a", json!("Absent"), "Absent isn't exported"),
        ("ib", json!(2), "has no motion 2"),
    ] {
        model["assembly"]["motion_links"] = json!([link]);
        model["assembly"]["motion_links"][0][key] = value;
        let result = emit(&model).unwrap();
        assert!(result.warnings.iter().any(|note| note.contains(reason)));
        let commands = result.script["commands"].as_array().unwrap();
        assert!(commands
            .iter()
            .all(|command| command["command"] != "joint.motion_link"));
    }
}

#[test]
fn joint_invalid_axes_refuse_by_name() {
    let mut model = read(repo_root().join("tests/models/joint_rigid.json"));
    model["assembly"]["joints"][0]["a"]["x"] = json!([0, 0, 1]);
    let error = emit(&model).unwrap().warnings.join("\n");
    assert!(error.contains("joint_rigid") && error.contains("orthonormal"));
}

#[test]
fn hole_variants_match_goldens() {
    check("box_hole_drilled");
    check("box_hole_countersink");
    check("box_hole_tapped");
}

#[test]
fn modeled_hole_thread_is_refused() {
    let model = json!({"schema":"dutchman-export.model/1", "timeline":[{
        "kind":"hole", "name":"Tap1", "thread":{"modeled":true}
    }]});
    let emitted = emit(&model).unwrap();
    assert!(emitted
        .warnings
        .iter()
        .any(|w| w.contains("Tap1") && w.contains("modeled")));
}

#[test]
fn a_hole_keeps_its_cosmetic_thread_or_says_that_it_does_not() {
    let model = |standard: &str| {
        json!({"schema":"dutchman-export.model/1", "timeline":[{
            "kind":"hole", "name":"Tap1", "positions":[[0,0,0],[9,0,0]], "direction":[0,0,-1],
            "diameter_mm":5.035, "thread":{"modeled":false, "standard":standard, "designation":"M6x1",
            "class":"6H", "right_handed":false}
        }]})
    };
    let emitted = emit(&model("ISO Metric profile")).unwrap();
    let holes = commands_named(&emitted.script, "solid.hole");
    assert_eq!(holes.len(), 2);
    for hole in holes {
        assert_eq!(hole["diameter"], 5.035);
        assert_eq!(hole["thread"], "M6x1");
        assert_eq!(hole["thread_class"], "6H");
        assert_eq!(hole["hand"], "left");
    }
    for (fusion, solidcraft) in [
        ("10-24 UNC", "#10-24 UNC"),
        ("#10-24 UNC", "#10-24 UNC"),
        ("1-8 UNC", "1-8 UNC"),
        ("1/4-20 UNC", "1/4-20 UNC"),
    ] {
        let mut unified = model("ANSI Unified Screw Threads");
        unified["timeline"][0]["thread"]["designation"] = json!(fusion);
        let emitted = emit(&unified).unwrap();
        assert_eq!(
            commands_named(&emitted.script, "solid.hole")[0]["thread"],
            solidcraft
        );
    }
    let emitted = emit(&model("Metric Forming Screw Threads")).unwrap();
    let holes = commands_named(&emitted.script, "solid.hole");
    assert!(holes.iter().all(|hole| hole.get("thread").is_none()));
    let notes: Vec<_> = emitted
        .warnings
        .iter()
        .filter(|w| w.contains("isn't carried over"))
        .collect();
    assert_eq!(notes.len(), 1, "{:?}", emitted.warnings);
    assert!(notes[0].starts_with("Info: Tap1: "));
}

#[test]
fn twisted_sweep_matches_golden() {
    check("sweep_twist");
}

/// A 20 x 20 square around a path 10 long grows to 30 x 30: 10 (400 + 600 + 900) / 3 = 6333.33 mm3.
#[test]
fn scaled_sweep_matches_golden() {
    check("sweep_end_scale");
}

/// The same square, stretched from 20 to 30 wide by a rail and still 20 deep: 20 x 10 x 25 = 5000 mm3.
#[test]
fn guided_sweep_matches_golden() {
    check("sweep_guide_rail");
}

#[test]
fn sweep_refuses_a_scale_or_rail_solidcraft_does_not_take() {
    for (fixture, key, value, why) in [
        (
            "sweep_end_scale",
            "end_scale",
            json!(0),
            "size at the sweep's end",
        ),
        (
            "sweep_end_scale",
            "end_scale",
            json!(101),
            "size at the sweep's end",
        ),
        (
            "sweep_guide_rail",
            "end_scale",
            json!(2),
            "a sweep with a guide rail takes no twist, end scale, or orientation",
        ),
        (
            "sweep_guide_rail",
            "twist_deg",
            json!(90),
            "a sweep with a guide rail takes no twist, end scale, or orientation",
        ),
        (
            "sweep_guide_rail",
            "rail_fit",
            json!("none"),
            "follows its rail",
        ),
        (
            "sweep_guide_rail",
            "guide_rail",
            json!({"sketch": "gone", "curves": ["r1"]}),
            "the guide rail sketch was not exported",
        ),
    ] {
        let mut model = read(repo_root().join(format!("tests/models/{fixture}.json")));
        model["timeline"][2][key] = value;
        let emitted = emit(&model).unwrap();
        assert!(
            emitted.warnings.iter().any(|w| w.contains(why)),
            "{:?}",
            emitted.warnings
        );
        assert!(!emitted.script.to_string().contains("solid.sweep"));
    }
}

#[test]
fn work_plane_frame_matches_golden() {
    check("work_plane_frame");
}

#[test]
fn inventor_hole_variants_match_goldens() {
    check("box_blind_drilled");
    check("box_spotface");
    check("box_blind_countersink");
}

#[test]
fn countersink_conical_bottom_is_preserved() {
    let mut model = read(repo_root().join("tests/models/box_hole_countersink.json"));
    for angle in [90, 118, 180] {
        model["timeline"][2]["tip_angle_deg"] = json!(angle);
        let emitted = emit(&model).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        let hole = emitted.script["commands"]
            .as_array()
            .unwrap()
            .last()
            .unwrap();
        assert_eq!(hole["command"], "solid.hole");
        assert_eq!(hole["params"]["type"], "countersink");
        assert_eq!(hole["params"]["tip_angle"], json!(f64::from(angle)));
    }
}

#[test]
fn counterbore_conical_bottom_is_preserved() {
    let model = json!({"schema": solidcraft_emit::MODEL_SCHEMA, "timeline": [{
        "kind": "hole", "name": "BlindHole", "positions": [[0,0,10], [20,0,10]],
        "direction": [0,0,-1], "diameter_mm": 6, "hole_type": "counterbore",
        "counterbore_diameter_mm": 10, "counterbore_depth_mm": 2,
        "tip_angle_deg": 118, "extent": {"type": "distance", "distance_mm": 6}
    }]});
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
    let holes = emitted.script["commands"].as_array().unwrap();
    assert_eq!(holes.len(), 2);
    for (i, hole) in holes.iter().enumerate() {
        assert_eq!(hole["command"], "solid.hole");
        assert_eq!(hole["params"]["name"], format!("BlindHole_{}", i + 1));
        assert_eq!(hole["params"]["type"], "counterbore");
        assert_eq!(hole["params"]["diameter"], json!(6.0));
        assert_eq!(hole["params"]["depth"], json!(6.0));
        assert_eq!(hole["params"]["cb_diameter"], json!(10.0));
        assert_eq!(hole["params"]["cb_depth"], json!(2.0));
        assert_eq!(hole["params"]["tip_angle"], json!(118.0));
    }
}

#[test]
fn unsupported_hole_bottoms_refuse_by_name() {
    for (kind, angle) in [("counterbore", 181), ("simple", 0), ("simple", 181)] {
        let model = json!({"schema": solidcraft_emit::MODEL_SCHEMA, "timeline": [{
            "kind": "hole", "name": "BlindHole", "positions": [[0,0,10]],
            "direction": [0,0,-1], "diameter_mm": 6, "hole_type": kind,
            "tip_angle_deg": angle, "extent": {"type": "distance", "distance_mm": 6}
        }]});
        let emitted = emit(&model).expect("unsupported holes are skipped with warnings");
        assert_eq!(emitted.warnings.len(), 1);
        let warning = &emitted.warnings[0];
        assert!(warning.contains("BlindHole"), "{warning}");
        assert!(
            warning.contains("degrees is outside the accepted range"),
            "{warning}"
        );
        assert!(emitted.script["commands"].as_array().unwrap().is_empty());
    }
}

#[test]
fn extrude_two_tapers_match_golden() {
    check("extrude_two_tapers");
    check("extrude_two_tapers_zero");
}

#[test]
fn sheet_flange_inner_matches_golden() {
    check("sheet_flange_inner");
}

#[test]
fn rectangular_pattern_inventor_fitted_matches_golden() {
    check("rectangular_pattern_inventor_fitted");
}

#[test]
fn rectangular_pattern_inventor_bodies_matches_golden() {
    check("rectangular_pattern_inventor_bodies");
}

#[test]
fn inventor_disconnected_extrude_matches_golden() {
    check("extrude_disconnected");
}

#[test]
fn inventor_to_body_face_matches_golden() {
    check("extrude_to_body_face");
}

#[test]
fn inventor_expanded_occurrences_match_goldens() {
    check("assembly_rectangular_occurrences");
    check("assembly_circular_occurrences");
    check("assembly_feature_based_occurrences");
    check("assembly_mirrored_occurrences");
}

#[test]
fn inventor_thread_reader_matches_golden() {
    check("inventor_thread_reader");
}

#[test]
fn assembly_volume_mismatch_warns_after_emission() {
    let mut model = read(repo_root().join("tests/models/assembly_instances.json"));
    model["bodies"] = json!([{"volume_mm3": 999999999.0}]);
    let emitted = emit(&model).unwrap();
    assert!(
        emitted
            .warnings
            .iter()
            .any(|note| note.contains("assembly volume mismatch")
                && note.contains("999999999.000000"))
    );
}

#[test]
fn assembly_sketch_names_match_golden() {
    check("assembly_sketch_names");
    let model = read(repo_root().join("tests/models/assembly_sketch_names.json"));
    let emitted = emit(&model).unwrap();
    let commands = emitted.script["commands"].as_array().unwrap();
    for (command, sketch) in [
        ("solid.extrude", "Sketch1 (box)"),
        ("solid.revolve", "Sketch1 (revolve)"),
    ] {
        let feature = commands.iter().find(|c| c["command"] == command).unwrap();
        assert_eq!(feature["params"]["sketch"], sketch);
    }
}

#[test]
fn assembly_optional_placement_metadata_is_validated() {
    let mut model = read(repo_root().join("tests/models/assembly_instances.json"));
    let volume: f64 = model["assembly"]["documents"]
        .as_object()
        .unwrap()
        .values()
        .next()
        .unwrap()["bodies"]
        .as_array()
        .unwrap()
        .iter()
        .map(|b| b["volume_mm3"].as_f64().unwrap())
        .sum::<f64>()
        * 2.0;
    model["bodies"] = json!([{"volume_mm3": volume, "center_of_mass_mm": [0, 0]}]);
    assert!(emit(&model)
        .unwrap()
        .warnings
        .iter()
        .any(|note| note.contains("assembly part positions")));
}

#[test]
fn complete_timeline_refuses_active_translation_failures_by_name() {
    for item in [
        json!({"kind":"unsupported", "name":"Coil1", "source_type":"CoilFeature", "reason":"axial section has no exact mapping"}),
        json!({"kind":"extrude", "name":"BrokenExtrusion"}),
        json!({"kind":"future_feature", "name":"Future1"}),
    ] {
        let model = json!({"schema":"dutchman-export.model/1", "require_complete_timeline":true,
            "timeline":[item.clone()]});
        let error = emit(&model).unwrap().warnings.join("\n");
        assert!(error.contains(item["name"].as_str().unwrap()), "{error}");
        let mut suppressed = model;
        suppressed["timeline"][0]["suppressed"] = json!(true);
        assert!(emit(&suppressed).is_ok());
    }
}

#[test]
fn inventor_coil_preserves_section_plane_and_axis() {
    let mut model = read(repo_root().join("tests/models/coil.json"));
    let coil = model["timeline"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|v| v["kind"] == "coil")
        .unwrap();
    coil["axis"] = json!({"origin": [10, 20, 30], "dir": [0, 0.6, 0.8]});
    let result = emit(&model).unwrap();
    let command = result.script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .find(|v| v["command"] == "solid.coil")
        .unwrap();
    assert_eq!(
        command["params"]["axis"],
        json!({"origin": [10, 20, 30], "dir": [0, 0.6, 0.8]})
    );
    assert!(command["params"].get("sketch").is_some());
    assert!(command["params"].get("section_size").is_none());
    let coil = model["timeline"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|v| v["kind"] == "coil")
        .unwrap();
    coil["axis"]["dir"] = json!([0, 0, 0]);
    assert!(emit(&model)
        .unwrap()
        .warnings
        .join("\n")
        .contains("zero coil axis"));
}

#[test]
fn trim_split_removes_only_the_opposite_side() {
    for (side, removed) in [("positive", "__split_2_1"), ("negative", "Body1")] {
        let mut model = read(repo_root().join("tests/models/box.json"));
        // The split only trims a body whose name an earlier command established.
        model["timeline"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .find(|v| v["kind"] == "extrude")
            .unwrap()["body_name"] = json!("Body1");
        model["timeline"].as_array_mut().unwrap().push(json!({
            "kind": "split", "name": "Trim", "body": "Body1",
            "plane": {"origin": [20, 0, 0], "normal": [1, 0, 0]},
            "keep_side": side
        }));
        let emitted = emit(&model).unwrap();
        assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
        let commands = emitted.script["commands"].as_array().unwrap();
        let removal = commands
            .iter()
            .find(|c| c["command"] == "solid.remove")
            .unwrap();
        assert_eq!(removal["params"]["bodies"], json!([removed]));
        assert_eq!(
            commands
                .iter()
                .filter(|c| c["command"] == "body.rename")
                .count(),
            if side == "negative" { 1 } else { 0 }
        );
    }
}

#[test]
fn loft_topology_options_are_not_silently_discarded() {
    for (key, value, reason) in [
        (
            "merge_tangent_faces",
            json!(false),
            "a loft that merges tangent faces cannot be reproduced exactly",
        ),
        (
            "closed",
            json!(true),
            "a closed loft cannot be reproduced exactly",
        ),
    ] {
        let mut model = read(repo_root().join("tests/models/loft.json"));
        model["timeline"]
            .as_array_mut()
            .unwrap()
            .last_mut()
            .unwrap()[key] = value;
        let result = emit(&model).unwrap();
        assert!(result.warnings.iter().any(|w| w.contains(reason)));
        assert!(!result.script["commands"]
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["command"] == "solid.loft"));
    }
}

#[test]
fn spatial_sweep_reuses_cross_sketch_path_model() {
    let mut model = read(repo_root().join("tests/models/sweep_inventor.json"));
    let sweep = model["timeline"]
        .as_array_mut()
        .unwrap()
        .last_mut()
        .unwrap();
    let sid = sweep["path_sketch"].as_str().unwrap().to_owned();
    sweep.as_object_mut().unwrap().remove("path_sketch");
    sweep["path"] = json!([{"sketch": sid, "curve": "l1"}, {"sketch": "t1", "curve": "l1"}]);
    let result = emit(&model).unwrap();
    let commands = result.script["commands"].as_array().unwrap();
    let params = &commands
        .iter()
        .find(|c| c["command"] == "solid.sweep")
        .unwrap()["params"];
    assert_eq!(params["path"][0]["curve"], "l1");
    assert_eq!(params["path"][1]["sketch"], "Sketch1");
}

#[test]
fn sheet_unfold_refold_all_bends_match_goldens() {
    check("sheet_unfold");
    check("sheet_refold");
}

#[test]
fn sheet_partial_bends_are_refused_by_name() {
    for kind in ["sheet_unfold", "sheet_refold"] {
        let mut model = read(repo_root().join(format!("tests/models/{kind}.json")));
        model["require_complete_timeline"] = json!(true);
        model["timeline"]
            .as_array_mut()
            .unwrap()
            .last_mut()
            .unwrap()["all_bends"] = json!(false);
        let result = emit(&model);
        // Legacy models may return a named warning; strict models refuse the timeline.
        let message = match result {
            Ok(output) => output.warnings.join("\n"),
            Err(error) => error,
        };
        assert!(message.contains("FoldAll"), "{message}");
        assert!(
            message.contains("unfold of selected bends: SolidCraft unfolds every bend only"),
            "{message}"
        );
    }
}

#[test]
fn assembly_nested_mate_matches_golden() {
    check("assembly_nested_mate");
}

#[test]
fn sheet_hem_matches_golden() {
    check("sheet_hem");
}

#[test]
fn hidden_occurrence_keeps_geometry_and_preserves_visibility() {
    let model = read(repo_root().join("tests/models/assembly_hidden.json"));
    let expected = read(repo_root().join("tests/golden/assembly_hidden.solidcraft.json"));
    let result = emit(&model).unwrap();
    assert_eq!(
        normalize_numbers(&result.script),
        normalize_numbers(&expected)
    );
    assert!(result.warnings.is_empty());
}

#[test]
fn every_model_matches_its_golden() {
    let mut models: Vec<_> = std::fs::read_dir(repo_root().join("tests/models"))
        .unwrap()
        .map(|entry| entry.unwrap().path())
        .filter(|path| path.extension().is_some_and(|ext| ext == "json"))
        .collect();
    models.sort();
    for model in models {
        // Refusal fixtures intentionally carry warnings; compare their scripts too.
        check_script(model.file_stem().unwrap().to_str().unwrap());
    }
}

#[test]
fn sheet_unfold_refold_require_established_body_identity() {
    for kind in ["sheet_unfold", "sheet_refold"] {
        for strict in [false, true] {
            for body_name in [None, Some("OtherSheet")] {
                let mut model = read(repo_root().join(format!("tests/models/{kind}.json")));
                model["require_complete_timeline"] = json!(strict);
                let face = model["timeline"]
                    .as_array_mut()
                    .unwrap()
                    .iter_mut()
                    .find(|item| item["kind"] == "sheet_face")
                    .unwrap();
                face.as_object_mut().unwrap().remove("body_name");
                if let Some(body) = body_name {
                    face["body_name"] = json!(body);
                }
                let message = match emit(&model) {
                    Ok(output) => {
                        assert!(!output.script["commands"]
                            .as_array()
                            .unwrap()
                            .iter()
                            .any(|c| c["command"] == "sheet.unfold"
                                || c["command"] == "sheet.refold"));
                        output.warnings.join("\n")
                    }
                    Err(error) => error,
                };
                assert!(
                    message.contains(
                        "FoldAll: unfold/refold: no exported step identifies the body it changes"
                    ),
                    "{message}"
                );
            }
        }
    }
}

// Inventor flange datum and multi-edge regression fixtures.
#[test]
fn sheet_flange_60_datums_match_golden() {
    check("sheet_flange_outer_60");
    check("sheet_flange_inner_60");
}

#[test]
fn sheet_flange_multiple_matches_golden() {
    check("sheet_flange_multiple");
}

#[test]
fn inventor_loft_mapping_refusal_is_named_and_preserves_source_warnings() {
    let emitted = check_script("inventor_loft_mapping_refusal");
    assert!(emitted
        .warnings
        .iter()
        .any(|w| w.starts_with("Transition:") && w.contains("mass may differ")));
    assert!(emitted
        .warnings
        .iter()
        .any(|w| w.contains("automatic section mapping") && w.contains("skipped")));
}

#[test]
fn mirror_body_options_match_goldens() {
    check("mirror_bodies_join");
    check("mirror_bodies_new");
}

// Two plates with one hole each, as Fusion makes them. `cli.rs` measures the bodies in SolidCraft.
#[test]
fn mirror_of_a_body_and_its_hole_matches_golden() {
    check("mirror_body_and_hole");
}

#[test]
fn mirror_combine_requires_body_selection_and_boolean() {
    for (selection, combine) in [("features", json!(true)), ("bodies", json!("join"))] {
        let mut model = read(repo_root().join("tests/models/mirror_bodies.json"));
        model["require_complete_timeline"] = json!(true);
        let mirror = model["timeline"]
            .as_array_mut()
            .unwrap()
            .last_mut()
            .unwrap();
        let sources = mirror.as_object_mut().unwrap().remove("bodies").unwrap();
        mirror[selection] = sources;
        mirror["combine"] = combine;
        assert!(emit(&model)
            .unwrap()
            .warnings
            .join("\n")
            .contains("mirror: joining copies to their originals requires named bodies and a yes or no choice"));
    }
}

// Command serialization coverage only: geometry replay belongs to SolidCraft.
#[test]
fn selected_feature_mirror_command_goldens() {
    for name in ["mirror_hole", "mirror_fillet"] {
        check(name);
    }
}

#[test]
fn standalone_contour_directions_match_goldens() {
    for name in [
        "sheet_contour_positive",
        "sheet_contour_negative",
        "sheet_contour_symmetric",
    ] {
        check_script(name);
    }
}

/// A step with a bend radius of its own: the side, the place in the thickness, the
/// radius, and the body reach the command, and a rule without a relief shape is taken.
#[test]
fn contour_states_its_side_radius_and_body() {
    let mut model = read(repo_root().join("tests/models/sheet_contour_positive.json"));
    let item = &mut model["timeline"][1];
    item["rule"] = json!({"thickness": 1.5, "bend_radius": 3, "k_factor": 0.44,
        "unfold_method": "k_factor", "gap": 0.5});
    for (key, value) in [
        ("flip", json!(true)),
        ("orientation", json!("center")),
        ("radius_mm", json!(4)),
        ("body_name", json!("Bracket")),
    ] {
        item[key] = value;
    }
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
    let commands = emitted.script["commands"].as_array().unwrap();
    let rule = &commands[commands.len() - 2]["params"];
    assert!(rule.get("bend_relief_shape").is_none(), "{rule}");
    let params = &commands[commands.len() - 1]["params"];
    assert_eq!(params["type"], "contour");
    assert_eq!(params["flip"], true);
    assert_eq!(params["orientation"], "center");
    assert_eq!(params["radius"], 4.0);
    assert_eq!(params["body_name"], "Bracket");
    assert_eq!(params["rule"], rule["name"]);
}

#[test]
fn contour_rejects_invalid_inputs() {
    let original = read(repo_root().join("tests/models/sheet_contour_positive.json"));
    for (key, value) in [
        ("distance_mm", json!(0)),
        ("curves", json!([])),
        ("reverse", json!(null)),
        ("rule", json!({})),
        ("flip", json!("left")),
        ("orientation", json!("side2")),
        ("radius_mm", json!(0)),
    ] {
        let mut model = original.clone();
        model["timeline"][1][key] = value;
        let emitted = emit(&model).expect("invalid feature is skipped");
        assert!(!emitted.warnings.is_empty(), "accepted invalid {key}");
        assert!(!emitted.script["commands"]
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["command"] == "sheet.flange"));
    }
}

#[test]
fn assembly_item_ownership_warning_preserves_other_components() {
    let mut model = read(repo_root().join("tests/models/assembly_instances.json"));
    let baseline = emit(&model).unwrap();
    model["warnings"] = json!(["Unreadable operation: timeline item refused: component ownership is unavailable: InternalValidationError referenceKey"]);
    let emitted = emit(&model).unwrap();
    assert_eq!(emitted.script, baseline.script);
    assert!(emitted
        .warnings
        .iter()
        .any(|w| w.contains("Unreadable operation")));
}

#[test]
fn remove_without_exact_body_correspondence_refuses_by_name() {
    let model = json!({"schema":"dutchman-export.model/1", "timeline":[
        {"id":"t1", "name":"Discard solid", "kind":"remove", "bodies":["Detached solid"]}
    ]});
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.iter().any(|w| w.contains("Discard solid")
        && w.contains("Detached solid")
        && w.contains("no exported step identifies body")));
}

#[test]
fn components_take_their_parts_names() {
    let mut model = read(repo_root().join("tests/models/assembly_sketch_names.json"));
    let mut names = |first: &str, second: &str| -> Vec<String> {
        let documents = &mut model["assembly"]["documents"];
        documents["box"]["source"]["document"] = json!(first);
        documents["ring"]["source"]["document"] = json!(second);
        let emitted = emit(&model).unwrap();
        emitted.script["commands"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|c| c["command"] == "component.create")
            .map(|c| c["params"]["name"].as_str().unwrap().to_string())
            .collect()
    };
    assert_eq!(names("block", "ring"), ["block", "ring"]);
    assert_eq!(names("Block.ipt", " ring v1.2 "), ["Block", "ring v1.2"]);
    assert_eq!(names("block", "Block"), ["block", "Block (2)"]);
    assert_eq!(names("root", ""), ["root (2)", "ring"]);
}

#[test]
fn two_parts_with_the_same_names_stay_apart() {
    let mut model = read(repo_root().join("tests/models/assembly_sketch_names.json"));
    for part in ["box", "ring"] {
        model["assembly"]["documents"][part]["source"]["document"] = json!("block");
    }
    let emitted = emit(&model).unwrap();
    let commands = emitted.script["commands"].as_array().unwrap();
    let named: Vec<&str> = commands
        .iter()
        .filter_map(|c| c["params"]["name"].as_str())
        .collect();
    let unique: std::collections::HashSet<&str> = named.iter().copied().collect();
    assert_eq!(named.len(), unique.len(), "{named:?}");
    for (command, sketch) in [
        ("solid.extrude", "Sketch1 (block)"),
        ("solid.revolve", "Sketch1 (block (2))"),
    ] {
        let feature = commands.iter().find(|c| c["command"] == command).unwrap();
        assert_eq!(feature["params"]["sketch"], sketch);
    }
}

#[test]
fn a_name_shared_with_a_parameter_stays_an_identifier() {
    let mut model = read(repo_root().join("tests/models/assembly_hidden.json"));
    model["assembly"]["documents"]["block"]["bodies"][0]["name"] = json!("L");
    let text = model.to_string().replace("\"Plate\"", "\"L\"");
    let emitted = emit(&serde_json::from_str(&text).unwrap()).unwrap();
    let script = emitted.script.to_string();
    assert!(script.contains("\"L__component_1\""));
    assert!(!script.contains("\"L (box)\""));
    // The parameter itself keeps its name.
    let parameters = commands_named(&emitted.script, "parameters.add");
    assert_eq!(parameters, [json!({"name": "L", "expression": "40 mm"})]);
}

/// The box of a design, extruded by a formula. `parameters` are those of the design.
fn formula_part(design: &str, formula: &str, height: f64, parameters: &Value) -> Value {
    let mut part = read(repo_root().join("tests/models/box.json"));
    part["source"] =
        json!({"app": "fusion", "app_version": "1", "document": "Plate", "design": design});
    part["parameters"] = parameters.clone();
    let extrude = part["timeline"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|item| item["kind"] == "extrude")
        .unwrap();
    extrude["extent"] = json!({"type": "distance", "distance_mm": height, "direction": "positive"});
    extrude["formulas"] = json!({"extent.distance_mm": formula});
    part
}

/// An assembly of these parts, `c1`, `c2`, and so on, each placed once.
fn assembly_of(parts: &[Value]) -> Value {
    let key = |at: usize| format!("c{}", at + 1);
    let documents: serde_json::Map<String, Value> = parts
        .iter()
        .enumerate()
        .map(|(at, part)| (key(at), part.clone()))
        .collect();
    let places: Vec<Value> = (0..parts.len())
        .map(|at| {
            json!({"name": format!("Plate:{}", at + 1), "document": key(at), "visible": true,
                "grounded": false, "matrix_mm": [1, 0, 0, 100 * at, 0, 1, 0, 0, 0, 0, 1, 0]})
        })
        .collect();
    json!({"schema": "dutchman-export.model/1", "source": {"app": "fusion", "document": "Top v2"},
        "assembly": {"documents": documents, "occurrences": places, "refusals": []}})
}

/// The names of the parameters in the order of the script, and the distances of its extrudes.
fn parameters_and_distances(script: &Value) -> (Vec<String>, Vec<Value>) {
    let of = |id: &str, key: &str| -> Vec<Value> {
        commands_named(script, id)
            .iter()
            .map(|params| params[key].clone())
            .collect()
    };
    let names = of("parameters.add", "name");
    (
        names
            .iter()
            .map(|name| name.as_str().unwrap().to_string())
            .collect(),
        of("solid.extrude", "distance"),
    )
}

/// The older `wall` uses the newer `width`, and no step uses `spare`.
fn plate_parameters(width: &str, value: f64) -> Value {
    json!([
        parameter("wall", "user", "width / 8", "mm", value / 8.0),
        parameter("width", "user", width, "mm", value),
        parameter("spare", "user", "3", "", 3.0),
    ])
}

#[test]
fn parts_of_one_design_share_its_parameters() {
    let parameters = plate_parameters("40 mm", 40.0);
    let model = assembly_of(&[
        formula_part("Top v2", "wall * 2", 10.0, &parameters),
        formula_part("Top v2", "wall + width", 45.0, &parameters),
    ]);
    let emitted = emit(&model).unwrap();
    let (names, distances) = parameters_and_distances(&emitted.script);
    // Each comes after the ones it uses, and the unused one is there too.
    assert_eq!(names, ["width", "spare", "wall"]);
    assert_eq!(distances, ["wall * 2", "wall + width"]);
    // They stand before the first part.
    let commands = emitted.script["commands"].as_array().unwrap();
    assert_eq!(commands[3]["command"], "component.create");
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
    assert!(emitted.infos.is_empty(), "{:?}", emitted.infos);
}

#[test]
fn linked_designs_with_one_name_for_two_parameters_keep_both() {
    let model = assembly_of(&[
        formula_part("Top v2", "wall * 2", 10.0, &plate_parameters("40 mm", 40.0)),
        formula_part(
            "Side-plate v12",
            "wall * 2",
            20.0,
            &plate_parameters("80 mm", 80.0),
        ),
    ]);
    let emitted = emit(&model).unwrap();
    let (names, distances) = parameters_and_distances(&emitted.script);
    // `spare` is equal in both, but each design has its own, as in Fusion.
    assert_eq!(
        names,
        [
            "width",
            "spare",
            "wall",
            "width_Side_plate",
            "spare_Side_plate",
            "wall_Side_plate"
        ]
    );
    assert_eq!(distances, ["wall * 2", "wall_Side_plate * 2"]);
    let written = commands_named(&emitted.script, "parameters.add");
    assert_eq!(
        written[5],
        json!({"name": "wall_Side_plate", "expression": "width_Side_plate / 8"})
    );
}

#[test]
fn a_part_alone_or_stored_has_the_parameter_names_of_the_whole_design() {
    let mut model = assembly_of(&[
        formula_part("Top v2", "wall * 2", 10.0, &plate_parameters("40 mm", 40.0)),
        formula_part(
            "Side v1",
            "wall * 2",
            20.0,
            &plate_parameters("80 mm", 80.0),
        ),
    ]);
    let alone = solidcraft_emit::emit_alone(&model, &Default::default(), "c2").unwrap();
    let (names, distances) = parameters_and_distances(&alone.script);
    assert_eq!(names, ["width_Side", "spare_Side", "wall_Side"]);
    assert_eq!(distances, ["wall_Side * 2"]);

    // The first part as its finished shape still brings the parameters under the same names.
    let base = read(repo_root().join("tests/models/base_step.json"));
    model["assembly"]["documents"]["c1"]["stored"] = base["timeline"][0].clone();
    let whole = emit(&model).unwrap();
    let forced = [("c1".to_string(), "asked for".to_string())];
    let stored = solidcraft_emit::emit_with(&model, &forced.into_iter().collect()).unwrap();
    assert_eq!(stored.stored.len(), 1);
    assert_eq!(
        commands_named(&stored.script, "parameters.add"),
        commands_named(&whole.script, "parameters.add")
    );
    assert_eq!(
        parameters_and_distances(&stored.script).1,
        ["wall_Side * 2"]
    );

    // Without the rest of the design, a part keeps the names that were worked out from all of it.
    let known = solidcraft_emit::parameter_names(&model);
    model["assembly"]["documents"]["c1"] = json!({"source": {"document": "Plate"}});
    let bare = solidcraft_emit::with_parameter_names(model, &known);
    let again = solidcraft_emit::emit_alone(&bare, &Default::default(), "c2").unwrap();
    assert_eq!(again.script, alone.script);
}

#[test]
fn what_is_said_about_a_shared_parameter_is_said_once() {
    let parameters = |width: &str, value: f64| {
        json!([
            parameter("width", "user", width, "mm", value),
            parameter("turns", "user", &format!("log({value})"), "", value.log10()),
            parameter("min", "user", "2 mm", "mm", 2.0),
        ])
    };
    let part = |design: &str, width: &str, value: f64| {
        formula_part(design, "width / 4", value / 4.0, &parameters(width, value))
    };
    let emitted = emit(&assembly_of(&[
        part("Top v2", "40 mm", 40.0),
        part("Top v2", "40 mm", 40.0),
        part("Lid", "80 mm", 80.0),
    ]))
    .unwrap();
    assert_eq!(
        emitted.warnings,
        [
            "parameter min: SolidCraft reserves this name; left out",
            "parameter turns: expression \"log(40)\" is not portable; used its value",
            "parameter turns_Lid: expression \"log(80)\" is not portable; used its value",
        ]
    );
}

#[test]
fn a_parameter_and_a_sketch_with_one_name_stay_apart() {
    let mut part = formula_part("Top", "wall * 2", 10.0, &plate_parameters("40 mm", 40.0));
    for item in part["timeline"].as_array_mut().unwrap() {
        if item["kind"] == "sketch" {
            item["name"] = json!("wall");
        }
    }
    let emitted = emit(&assembly_of(&[part.clone(), part])).unwrap();
    let (names, distances) = parameters_and_distances(&emitted.script);
    assert_eq!(names, ["width", "spare", "wall"]);
    assert_eq!(distances, ["wall * 2", "wall * 2"]);
    let sketches: Vec<Value> = commands_named(&emitted.script, "sketch.create")
        .iter()
        .map(|params| params["name"].clone())
        .collect();
    assert_eq!(sketches, ["wall__component_1", "wall__component_2"]);
    for (extrude, sketch) in commands_named(&emitted.script, "solid.extrude")
        .iter()
        .zip(&sketches)
    {
        assert_eq!(&extrude["sketch"], sketch);
    }
}

#[test]
fn named_first_occurrence_hides_only_its_own_bodies() {
    let mut model = read(repo_root().join("tests/models/assembly_hidden.json"));
    model["assembly"]["occurrences"][0]["visible"] = json!(false);
    model["assembly"]["occurrences"][1]["visible"] = json!(true);
    let hidden = emit(&model).unwrap();
    let visibility = visibility_commands(&hidden.script);
    assert_eq!(visibility.len(), 1);
    assert_eq!(
        visibility[0]["params"],
        json!({
            "items": ["Plate (box)"], "visible": false
        })
    );
    // A copy takes over what is hidden, so nothing may be hidden before the last copy.
    let order = hidden.script["commands"].as_array().unwrap();
    let place = |command: &str| order.iter().rposition(|c| c["command"] == command);
    assert!(place("occurrence.copy") < place("browser.visibility"));
    assert!(hidden.warnings.is_empty() && hidden.infos.is_empty());
    model["assembly"]["occurrences"][0]["visible"] = json!(true);
    let visible = emit(&model).unwrap();
    assert_eq!(
        without_visibility(&hidden.script),
        without_visibility(&visible.script)
    );
    assert!(visibility_commands(&visible.script).is_empty());
}

#[test]
fn sheet_flange_corner_matches_golden() {
    check("sheet_flange_corner");
}

#[test]
fn sheet_flange_corner_passes_a_trim_to_bend_notch_through() {
    let mut model = read(repo_root().join("tests/models/sheet_flange_corner.json"));
    let flange = model["timeline"]
        .as_array_mut()
        .unwrap()
        .last_mut()
        .unwrap();
    flange["parameters"]["corner_relief_shape"] = json!("notch");
    flange["parameters"]["corner_relief"] = json!(3.0);
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
    let edge = emitted.script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["command"] == "sheet.flange" && c["params"]["type"] == "edge")
        .unwrap();
    assert_eq!(edge["params"]["corner_relief_shape"], json!("notch"));
    assert_eq!(edge["params"]["corner_relief"], json!(3.0));
}

#[test]
fn sheet_flange_corner_passes_a_measured_square_relief_through() {
    // Thickness 2 and inner radius 2: the bend zone is 4 mm.
    for (size, kept) in [(8.0, true), (4.0, true), (3.0, false)] {
        let mut model = read(repo_root().join("tests/models/sheet_flange_corner.json"));
        let last = model["timeline"].as_array().unwrap().len() - 1;
        let parameters = &mut model["timeline"][last]["parameters"];
        parameters["position"] = json!("inside");
        parameters["corner_relief_shape"] = json!("rectangular");
        parameters["corner_relief"] = json!(size);
        let emitted = emit(&model).unwrap();
        let flanges = sheet_commands(&emitted.script, "sheet.flange");
        let edge = flanges.iter().find(|p| p["type"] == "edge");
        assert_eq!(edge.is_some(), kept, "{size}: {:?}", emitted.warnings);
        if let Some(edge) = edge {
            assert_eq!(edge["corner_relief_shape"], json!("rectangular"));
            assert_eq!(edge["corner_relief"], json!(size));
        }
    }
}

#[test]
fn sheet_flange_corner_refuses_incomplete_mapping() {
    for (shape, size, gap) in [
        ("rectangular", 3.0, 0.6),
        ("round", 0.0, 0.6),
        ("round", 3.0, -0.6),
    ] {
        let mut model = read(repo_root().join("tests/models/sheet_flange_corner.json"));
        let flange = model["timeline"]
            .as_array_mut()
            .unwrap()
            .last_mut()
            .unwrap();
        flange["parameters"]["corner_relief_shape"] = json!(shape);
        flange["parameters"]["corner_relief"] = json!(size);
        flange["relief_rule"]["gap"] = json!(gap);
        let emitted = emit(&model).unwrap();
        assert!(!emitted.warnings.is_empty());
        assert!(!emitted.script["commands"]
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["command"] == "sheet.flange" && c["params"]["type"] == "edge"));
    }
}

#[test]
fn sheet_face_straight_relief_is_validated() {
    let mut model = read(repo_root().join("tests/models/sheet_face.json"));
    let index = model["timeline"].as_array().unwrap().len() - 1;
    model["timeline"][index]["bend_relief_shape"] = json!("rectangular");
    model["timeline"][index]["relief_width_mm"] = json!(3);
    model["timeline"][index]["relief_depth_mm"] = json!(4);
    let result = emit(&model).unwrap();
    assert!(result.warnings.is_empty());
    let rule = result.script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["command"] == "sheet.manage_rules")
        .unwrap();
    assert_eq!(rule["params"]["relief_width"], json!(3.0));
    assert_eq!(rule["params"]["relief_depth"], json!(4.0));
    for bad in [json!(0), json!(-1), json!("4"), json!(null)] {
        model["timeline"][index]["relief_depth_mm"] = bad;
        assert_eq!(emit(&model).unwrap().warnings.len(), 1);
    }
}

#[test]
fn sheet_face_straight_matches_golden() {
    check("sheet_face_straight");
}

fn corner_model(sheet: &[(&str, Value)], rule: &[(&str, Value)]) -> Value {
    let mut model = read(repo_root().join("tests/models/sheet_flange_corner.json"));
    let timeline = model["timeline"].as_array_mut().unwrap();
    let last = timeline.len() - 1;
    for (key, value) in sheet {
        timeline[last - 1][*key] = value.clone();
    }
    for (key, value) in rule {
        timeline[last]["relief_rule"][*key] = value.clone();
    }
    model
}

fn sheet_commands(script: &Value, command: &str) -> Vec<Value> {
    script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["command"] == command)
        .map(|c| c["params"].clone())
        .collect()
}

#[test]
fn edge_flange_rule_values_go_on_the_sheet() {
    let model = corner_model(&[], &[("k_factor", json!(0.3))]);
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
    let rules = sheet_commands(&emitted.script, "sheet.manage_rules");
    assert_eq!(rules.len(), 1, "a sheet has one rule");
    assert_eq!(rules[0]["gap"], json!(0.6));
    assert_eq!(rules[0]["k_factor"], json!(0.44));
    let flanges = sheet_commands(&emitted.script, "sheet.flange");
    let edge = flanges.iter().find(|p| p["type"] == "edge").unwrap();
    assert!(edge.get("rule").is_none());
    assert_eq!(edge["k_factor"], json!(0.3));
}

#[test]
fn edge_flange_that_contradicts_its_sheet_is_refused() {
    for (sheet, rule, reason) in [
        (vec![("gap_mm", json!(0.5))], vec![], "miter gap"),
        (vec![], vec![("thickness", json!(1.5))], "thickness"),
    ] {
        let emitted = emit(&corner_model(&sheet, &rule)).unwrap();
        assert!(
            emitted.warnings.iter().any(|w| w.contains(reason)),
            "{reason}: {:?}",
            emitted.warnings
        );
        let flanges = sheet_commands(&emitted.script, "sheet.flange");
        assert!(!flanges.iter().any(|p| p["type"] == "edge"));
    }
}

#[test]
fn edge_flange_relief_sizes_reach_the_sheet_rule() {
    let mut model = corner_model(
        &[],
        &[
            ("bend_relief_shape", json!("rectangular")),
            ("relief_width", json!(1.0)),
            ("relief_depth", json!(2.5)),
        ],
    );
    let last = model["timeline"].as_array().unwrap().len() - 1;
    model["timeline"][last]["parameters"]["bend_relief_shape"] = json!("rectangular");
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.is_empty(), "{:?}", emitted.warnings);
    let rules = sheet_commands(&emitted.script, "sheet.manage_rules");
    assert_eq!(rules[0]["relief_width"], json!(1.0));
    assert_eq!(rules[0]["relief_depth"], json!(2.5));
}

#[test]
fn placement_visibility_records_build_results_for_top_level_and_nested_parts() {
    let mut model = read(repo_root().join("tests/models/assembly_hidden.json"));
    for nested in [false, true] {
        let mut input = model.clone();
        if nested {
            let children = input["assembly"]["occurrences"].take();
            input["assembly"]["occurrences"] = json!([{
                "name":"parent", "visible":false, "grounded":false,
                "matrix_mm":[1,0,0,0,0,1,0,0,0,0,1,0], "children":children
            }]);
        }
        let emitted = emit(&input).unwrap();
        let visibility = &emitted.script["occurrence_visibility"];
        let indices = visibility["placements"].as_array().unwrap();
        assert_eq!(indices.len(), if nested { 2 } else { 1 });
        for index in indices {
            let command = &emitted.script["commands"][index.as_u64().unwrap() as usize]["command"];
            assert!(command == "component.create" || command == "occurrence.copy");
        }
    }
    model["assembly"]["occurrences"][1]["visible"] = json!(true);
    model["assembly"]["documents"]["block"]["bodies"][0]["visible"] = json!(false);
    let emitted = emit(&model).unwrap();
    // A copy's body is hidden by the name SolidCraft shows, so one build is enough.
    assert!(emitted.script.get("occurrence_visibility").is_none());
    let hides = visibility_commands(&emitted.script);
    assert!(hides.iter().any(|hide| hide["params"]["items"][0]
        .as_str()
        .is_some_and(|name| name.ends_with(" (box:2)"))));

    // With a slash in a part's name, SolidCraft names the bodies of copies after their placement.
    model["assembly"]["documents"]["block"]["source"]["document"] = json!("1/4 box");
    let emitted = emit(&model).unwrap();
    let visibility = &emitted.script["occurrence_visibility"];
    assert!(visibility["placements"].as_array().unwrap().is_empty());
    let hides = visibility["body_hides"].as_array().unwrap();
    assert!(hides.len() > 1 && hides[0].get("placement").is_none());
    for hide in &hides[1..] {
        let index = hide["placement"].as_u64().unwrap() as usize;
        assert_eq!(
            emitted.script["commands"][index]["command"],
            "occurrence.copy"
        );
        assert_eq!(hide["params"]["items"], hides[0]["params"]["items"]);
        assert!(hide.get("occurrence").is_none());
    }
    assert!(!visibility_commands(&emitted.script).is_empty());
}

#[test]
fn unnamed_stored_solids_receive_names_and_hidden_bodies_are_hidden() {
    let mut model = read(repo_root().join("tests/models/base_step.json"));
    let mut second = model["timeline"][0]["step_bodies"][0].clone();
    second["name"] = json!("Cover");
    let text = second["step_text"]
        .as_str()
        .unwrap()
        .replace("MANIFOLD_SOLID_BREP('Seed',", "MANIFOLD_SOLID_BREP('',");
    second["step_text"] = json!(text);
    model["timeline"][0]["step_bodies"]
        .as_array_mut()
        .unwrap()
        .push(second);
    model["bodies"] = json!([{"name":"Seed","visible":true}, {"name":"Cover","visible":false}]);
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.is_empty() && emitted.infos.is_empty());
    assert!(emitted.all_bodies_named);
    assert!(emitted.sidecars[1]
        .text
        .contains("MANIFOLD_SOLID_BREP('Cover',"));
    assert_eq!(
        visibility_commands(&emitted.script)[0]["params"],
        json!({"items":["Cover"],"visible":false})
    );
    for command in emitted.script["commands"].as_array().unwrap() {
        if command["command"] == "file.insert_step" {
            assert_eq!(command["params"]["names"], "solid");
        }
    }
}

#[test]
fn hidden_stored_placement_without_addressable_bodies_has_no_manual_hide_note() {
    let mut part = read(repo_root().join("tests/models/base_step.json"));
    // Synthetic legacy metadata lacks the imported solid's addressable name.
    part["bodies"] = json!([{"name":"Legacy solid","visible":true}]);
    let model = json!({"schema":solidcraft_emit::MODEL_SCHEMA,"assembly":{
        "documents":{"stored":part},
        "occurrences":[{"name":"Stored placement","document":"stored",
            "visible":false,"grounded":false,
            "matrix_mm":[1,0,0,0,0,1,0,0,0,0,1,0]}]
    }});
    let emitted = emit(&model).unwrap();
    assert!(emitted.warnings.is_empty() && emitted.infos.is_empty());
    let placements = emitted.script["occurrence_visibility"]["placements"]
        .as_array()
        .unwrap();
    assert_eq!(placements.len(), 1);
    let index = placements[0].as_u64().unwrap() as usize;
    assert_eq!(
        emitted.script["commands"][index]["command"],
        "component.create"
    );
}

#[test]
fn extrude_object_offset_matches_golden() {
    check("extrude_object_offset");
}

/// A wedge of 16000 mm3 with a slanted top, and a post of 10 x 10 mm that goes down to that top and
/// 5 mm up from its sketch: 100 * (32.5 + 5) = 3750 mm3 more.
#[test]
fn extrude_to_slanted_face_and_distance_matches_golden() {
    check("extrude_to_slanted_face_and_distance");
}

#[test]
fn surface_steps_match_goldens() {
    for name in [
        "surface_extrude",
        "surface_revolve",
        "surface_patch",
        "surface_stitch",
        "surface_trim",
        "surface_extend",
        "surface_offset",
    ] {
        check(name);
    }
}

#[test]
fn a_surface_step_on_an_unnamed_body_is_refused() {
    for name in ["surface_stitch", "surface_trim", "surface_extend"] {
        let mut model = read(repo_root().join(format!("tests/models/{name}.json")));
        let step = model["timeline"]
            .as_array_mut()
            .unwrap()
            .last_mut()
            .unwrap();
        if name == "surface_stitch" {
            step["bodies"][1] = json!("Elsewhere");
        } else {
            step["body"] = json!("Elsewhere");
        }
        let emitted = emit(&model).unwrap();
        assert!(
            emitted
                .warnings
                .iter()
                .any(|note| note.contains("no exported step names its body Elsewhere")),
            "{name}: {:?}",
            emitted.warnings
        );
    }
}

#[test]
fn a_trim_by_sketch_curves_names_its_sketch() {
    let mut model = read(repo_root().join("tests/models/surface_trim.json"));
    let step = &mut model["timeline"][2];
    step.as_object_mut().unwrap().remove("plane");
    step["curves"] = json!({"sketch": "t1", "curves": ["l1"]});
    let emitted = emit(&model).unwrap();
    let trims = commands_named(&emitted.script, "surface.trim");
    assert_eq!(trims.len(), 1, "{:?}", emitted.warnings);
    assert_eq!(
        trims[0]["curves"],
        json!({"sketch": "Sketch1", "curves": ["l1"]})
    );
    assert!(trims[0].get("plane").is_none());
}

#[test]
fn a_trim_by_a_surface_body_names_it() {
    let mut model = read(repo_root().join("tests/models/surface_trim.json"));
    let mut tool = model["timeline"][1].clone();
    tool["id"] = json!("t9");
    tool["name"] = json!("Extrude2");
    tool["body_name"] = json!("Tool");
    model["timeline"].as_array_mut().unwrap().insert(2, tool);
    let step = &mut model["timeline"][3];
    step.as_object_mut().unwrap().remove("plane");
    step["tool"] = json!({"body": "Tool"});
    let emitted = emit(&model).unwrap();
    let trims = commands_named(&emitted.script, "surface.trim");
    assert_eq!(trims.len(), 1, "{:?}", emitted.warnings);
    assert_eq!(trims[0]["tool"], json!({"body": "Tool"}));
    model["timeline"][3]["tool"] = json!({"body": "Elsewhere"});
    let emitted = emit(&model).unwrap();
    assert!(commands_named(&emitted.script, "surface.trim").is_empty());
    assert!(emitted
        .warnings
        .iter()
        .any(|note| note.contains("no exported step names its tool Elsewhere")));
}

#[test]
fn a_tangent_extension_is_a_strip_square_to_its_edge() {
    let mut model = read(repo_root().join("tests/models/surface_extend.json"));
    let step = model["timeline"]
        .as_array_mut()
        .unwrap()
        .last_mut()
        .unwrap();
    step["mode"] = json!("tangent");
    let emitted = emit(&model).unwrap();
    let steps = commands_named(&emitted.script, "surface.extend");
    assert_eq!(steps.len(), 1, "{:?}", emitted.warnings);
    assert_eq!(steps[0]["mode"], json!("law"));
    assert_eq!(steps[0]["angle"].as_f64(), Some(0.0));
    assert!(steps[0].get("neighbours").is_none());
}

/// A box named Body1, and a step on it.
fn box_with(step: Value) -> Value {
    let mut model = read(repo_root().join("tests/models/box.json"));
    let steps = model["timeline"].as_array_mut().unwrap();
    steps[1]["body_name"] = json!("Body1");
    steps.push(step);
    model
}

#[test]
fn a_boundary_fill_joins_the_bodies_it_names() {
    let step = json!({"id": "t3", "name": "Fill1", "kind": "boundary_fill", "suppressed": false,
        "parameters": {"tools": ["Body1"], "planes": [{"origin": [10, 0, 0], "normal": [0.6, 0, 0.8]}],
            "cells": [[5, 5, 15]], "remove_tools": false, "operation": "join",
            "participants": ["Body1"]}});
    let model = box_with(step);
    let emitted = emit(&model).unwrap();
    let fills = commands_named(&emitted.script, "solid.boundary_fill");
    assert_eq!(fills.len(), 1, "{:?}", emitted.warnings);
    assert_eq!(fills[0]["operation"], "join");
    assert_eq!(fills[0]["participants"], json!(["Body1"]));
    assert_eq!(fills[0]["planes"], json!(["Fill1 plane 1"]));
    assert!(fills[0].get("body_name").is_none());
    let planes = commands_named(&emitted.script, "construct.plane.offset");
    assert_eq!(planes.len(), 1);
    assert_eq!(planes[0]["name"], "Fill1 plane 1");
    assert_eq!(planes[0]["base"]["normal"][2].as_f64(), Some(0.8));
}

#[test]
fn a_boundary_fill_that_joins_no_named_body_is_refused() {
    let step = json!({"id": "t3", "name": "Fill1", "kind": "boundary_fill", "suppressed": false,
        "parameters": {"tools": ["Body1"], "planes": [], "cells": [[5, 5, 5]], "remove_tools": false,
            "operation": "cut", "participants": []}});
    let model = box_with(step);
    let emitted = emit(&model).unwrap();
    assert!(commands_named(&emitted.script, "solid.boundary_fill").is_empty());
    assert!(emitted
        .warnings
        .iter()
        .any(|note| note.contains("names the bodies it joins or cuts")));
}

#[test]
fn a_face_split_along_a_sketch_joins_the_curves_that_meet() {
    let step = json!({"id": "t3", "name": "Division", "kind": "split_face", "suppressed": false,
        "body": "Body1", "faces": [[20, 15, 10]], "sketch": "t1", "loops": true});
    let model = box_with(step);
    let emitted = emit(&model).unwrap();
    let splits = commands_named(&emitted.script, "solid.split_face");
    assert_eq!(splits.len(), 1, "{:?}", emitted.warnings);
    assert_eq!(splits[0]["loops"], true);
    assert_eq!(splits[0]["sketch"], "Sketch1");
}

/// The model of `surface_offset` with a change to one row, and the commands and notes it gives.
fn offset_with(row: usize, change: impl Fn(&mut Value)) -> solidcraft_emit::Emitted {
    let mut model = read(repo_root().join("tests/models/surface_offset.json"));
    change(&mut model["timeline"][row]);
    emit(&model).unwrap()
}

fn says(emitted: &solidcraft_emit::Emitted, words: &str) -> bool {
    emitted.warnings.iter().any(|note| note.contains(words))
}

#[test]
fn an_offset_into_the_solid_has_a_negative_distance() {
    let emitted = offset_with(2, |row| row["distance_mm"] = json!(-5));
    let offsets = commands_named(&emitted.script, "surface.offset");
    assert_eq!(offsets.len(), 1, "{:?}", emitted.warnings);
    assert_eq!(offsets[0]["distance"].as_f64(), Some(-5.0));
}

#[test]
fn an_offset_of_an_unnamed_body_is_refused() {
    let emitted = offset_with(2, |row| row["body"] = json!("Elsewhere"));
    assert!(
        says(&emitted, "no exported step names its body Elsewhere"),
        "{:?}",
        emitted.warnings
    );
}

#[test]
fn an_extrude_up_to_a_surface_that_no_step_names_is_refused() {
    let emitted = offset_with(4, |row| row["extent"]["body"] = json!("Elsewhere"));
    assert!(
        says(
            &emitted,
            "no exported step names Elsewhere, the surface it ends at"
        ),
        "{:?}",
        emitted.warnings
    );
}

#[test]
fn one_of_two_sides_ends_at_the_surface() {
    let emitted = offset_with(4, |row| row["extent"]["distance2_mm"] = json!(5));
    let extrudes = commands_named(&emitted.script, "solid.extrude");
    assert_eq!(extrudes.len(), 2, "{:?}", emitted.warnings);
    assert_eq!(extrudes[1]["distance2"].as_f64(), Some(5.0));
    assert_eq!(extrudes[1]["extend_to_face"], json!(true));
    assert!(extrudes[1].get("direction").is_none());
}

#[test]
fn a_trim_names_the_surface_that_cuts() {
    let trim = |tool: Value| {
        json!({"id": "t5", "name": "Trim1", "kind": "surface_trim", "suppressed": false,
            "body": "Sheet", "keep": [[5, 5, 15]], "tool": tool})
    };
    // With a point, one face cuts, extended. Without one, the whole body cuts as it is.
    for tool in [
        json!({"body": "Block", "point": [20, 15, 10]}),
        json!({"body": "Block"}),
    ] {
        let emitted = offset_with(4, |row| *row = trim(tool.clone()));
        let trims = commands_named(&emitted.script, "surface.trim");
        assert_eq!(trims.len(), 1, "{:?}", emitted.warnings);
        assert_eq!(trims[0]["tool"], normalize_numbers(&tool));
        assert!(trims[0].get("plane").is_none());
    }
    let emitted = offset_with(4, |row| *row = trim(json!({"body": "Elsewhere"})));
    assert!(commands_named(&emitted.script, "surface.trim").is_empty());
    assert!(says(&emitted, "Elsewhere"), "{:?}", emitted.warnings);
}

fn hidden_sketch_box() -> Value {
    let mut part = read(repo_root().join("tests/models/box.json"));
    part["timeline"][0]["visible"] = json!(false);
    part
}

#[test]
fn a_sketch_that_the_design_hides_is_hidden() {
    let emitted = emit(&hidden_sketch_box()).unwrap();
    assert_eq!(emitted.hidden_sketches, ["Sketch1"]);
    assert_eq!(
        visibility_commands(&emitted.script),
        [&json!({"command":"browser.visibility",
            "params":{"items":["Sketch1"],"visible":false}})]
    );
    // A model that says nothing about it keeps what SolidCraft does.
    let plain = emit(&read(repo_root().join("tests/models/box.json"))).unwrap();
    assert!(plain.hidden_sketches.is_empty());
    assert!(visibility_commands(&plain.script).is_empty());
}

#[test]
fn a_hidden_sketch_of_a_part_is_hidden_once_for_all_its_placements() {
    let placed = |name: &str, x: f64| {
        json!({"name":name, "document":"box", "visible":true, "grounded":false,
            "matrix_mm":[1,0,0,x, 0,1,0,0, 0,0,1,0]})
    };
    let model = json!({"schema":solidcraft_emit::MODEL_SCHEMA,"assembly":{
        "documents":{"box":hidden_sketch_box()},
        "occurrences":[placed("box:1", 0.0), placed("box:2", 100.0)]
    }});
    let emitted = emit(&model).unwrap();
    assert_eq!(
        visibility_commands(&emitted.script),
        [&json!({"command":"browser.visibility",
            "params":{"items":["Sketch1 (box)"],"visible":false}})]
    );
}

#[test]
fn a_part_hidden_in_every_placement_shows_no_sketch() {
    let placed = |name: &str, visible: bool| {
        json!({"name":name, "document":"box", "visible":visible, "grounded":false,
            "matrix_mm":[1,0,0,0, 0,1,0,0, 0,0,1,0]})
    };
    let sketches = |second: bool| {
        let model = json!({"schema":solidcraft_emit::MODEL_SCHEMA,"assembly":{
            "documents":{"box":read(repo_root().join("tests/models/box.json"))},
            "occurrences":[placed("box:1", false), placed("box:2", second)]
        }});
        visibility_commands(&emit(&model).unwrap().script)
            .iter()
            .filter(|command| command["params"]["items"] == json!(["Sketch1 (box)"]))
            .count()
    };
    assert_eq!(sketches(false), 1);
    // The copies share the sketch, so one that shows keeps it.
    assert_eq!(sketches(true), 0);
}

#[test]
fn a_hidden_sketch_stays_hidden_when_placements_are_hidden_after_the_build() {
    let placed = |name: &str, visible: bool| {
        json!({"name":name, "document":"box", "visible":visible, "grounded":false,
            "matrix_mm":[1,0,0,0, 0,1,0,0, 0,0,1,0]})
    };
    let model = json!({"schema":solidcraft_emit::MODEL_SCHEMA,"assembly":{
        "documents":{"box":hidden_sketch_box()},
        "occurrences":[placed("box:1", true), placed("box:2", false)]
    }});
    let script = emit(&model).unwrap().script;
    // The add-in builds without the commands from `fallback_start` to `fallback_end`.
    let start = script["occurrence_visibility"]["fallback_start"]
        .as_u64()
        .unwrap() as usize;
    assert!(script["commands"].as_array().unwrap()[..start]
        .iter()
        .any(|command| command["command"] == "browser.visibility"
            && command["params"]["items"] == json!(["Sketch1 (box)"])));
}

#[test]
fn a_hidden_sketch_gives_up_the_name_of_a_body() {
    let mut part = hidden_sketch_box();
    part["timeline"][0]["name"] = json!("Body1");
    let emitted = emit(&part).unwrap();
    assert_eq!(emitted.hidden_sketches, ["Body1 2"]);
    assert_eq!(
        visibility_commands(&emitted.script)[0]["params"],
        json!({"items":["Body1 2"],"visible":false})
    );
}

/// A block that is extruded, rounded, and drawn on again, with its finished shape beside it.
/// `stop` is the step the part keeps its history up to.
fn block_with_history(stop: &str) -> Value {
    let stored = read(repo_root().join("tests/models/base_step.json"))["timeline"][0].clone();
    json!({"schema": "dutchman-export.model/1", "source": {"document": "Block"},
        "bodies": [{"name": "Seed"}], "stored": stored, "keep_before": stop, "timeline": [
        {"kind":"sketch", "id":"s", "name":"Outline", "plane":{"standard":"XY"}},
        {"kind":"extrude", "name":"Raise", "sketch":"s", "body_name":"Seed",
         "extent":{"type":"distance", "distance_mm":7}},
        {"kind":"fillet", "name":"Round",
         "edge_sets":[{"radius_mm":2, "edges":[{"point":[0,0,3]}]}]},
        {"kind":"sketch", "id":"t", "name":"Later", "plane":{"standard":"XY"}}
    ]})
}

fn ids(script: &Value) -> Vec<&str> {
    script["commands"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|command| command["command"].as_str())
        .filter(|id| !id.starts_with("component.") && *id != "appearance.assign")
        .collect()
}

fn as_stored(model: &Value) -> solidcraft_emit::Emitted {
    let forced = [(
        solidcraft_emit::SINGLE_PART.to_string(),
        "no round".to_string(),
    )];
    solidcraft_emit::emit_with(model, &forced.into_iter().collect()).unwrap()
}

#[test]
fn a_stored_part_keeps_its_sketches_and_the_steps_before_the_stop() {
    let emitted = as_stored(&block_with_history("Round"));
    assert_eq!(
        ids(&emitted.script),
        [
            "sketch.create",
            "sketch.finish",
            "solid.extrude",
            "sketch.create",
            "sketch.finish",
            "solid.remove",
            "file.insert_step"
        ]
    );
    assert_eq!(
        commands_named(&emitted.script, "solid.remove")[0]["bodies"],
        json!(["Seed"])
    );
    assert_eq!(emitted.sidecars.len(), 1);
    assert_eq!(emitted.stored[0].reason, "no round");
    let note = &emitted.warnings[0];
    assert!(note.contains("Its sketches (2)"), "{note}");
    assert!(note.contains("these steps: Raise."), "{note}");
    assert!(note.contains("replaces what they made"), "{note}");
}

#[test]
fn a_stored_part_without_a_known_step_keeps_its_sketches_only() {
    // Nothing is known about where it differs, or the steps before the stop can't be written.
    let mut unreadable = block_with_history("Round");
    unreadable["timeline"][1] = json!({"kind":"unsupported", "name":"Raise"});
    for model in [
        block_with_history(""),
        block_with_history("Nowhere"),
        unreadable,
    ] {
        let emitted = as_stored(&model);
        assert_eq!(
            ids(&emitted.script),
            [
                "sketch.create",
                "sketch.finish",
                "sketch.create",
                "sketch.finish",
                "file.insert_step"
            ]
        );
        assert!(
            !emitted.warnings[0].contains("these steps"),
            "{:?}",
            emitted.warnings
        );
    }
    // Without the mark, the part is its stored shape alone, as before.
    let mut plain = block_with_history("");
    plain.as_object_mut().unwrap().remove("keep_before");
    assert_eq!(ids(&as_stored(&plain).script), ["file.insert_step"]);
}

#[test]
fn a_kept_step_is_found_by_the_name_an_assembly_gives_it() {
    let emitted = as_stored(&block_with_history("Round (Block)"));
    assert_eq!(commands_named(&emitted.script, "solid.extrude").len(), 1);
    assert!(commands_named(&emitted.script, "solid.fillet").is_empty());
}

#[test]
fn a_mirrored_stored_part_keeps_no_history() {
    let mut model = mirrored_instances(UPRIGHT, MIRRORED);
    let mut part = block_with_history("Round");
    part["bodies"] = model["assembly"]["documents"]["block"]["bodies"].clone();
    model["assembly"]["documents"]["block"] = part;
    let forced = [("block".to_string(), "no round".to_string())];
    let emitted = solidcraft_emit::emit_with(&model, &forced.into_iter().collect()).unwrap();
    // The upright part keeps its history, and its mirror image is the stored shape alone.
    assert_eq!(commands_named(&emitted.script, "solid.extrude").len(), 1);
    assert_eq!(commands_named(&emitted.script, "solid.mirror").len(), 1);
    assert_eq!(commands_named(&emitted.script, "file.insert_step").len(), 2);
}

#[test]
fn regions_that_share_their_outer_curves_are_picked_by_their_points() {
    // One other region has holes and no point, so the rest go by their curves.
    let ring =
        |points: [i32; 2]| json!({"loops":[{"curves":["a","b"], "outer":true}], "point": points});
    let model = json!({"schema": "dutchman-export.model/1", "timeline": [
        {"kind":"sketch", "id":"s", "name":"Sketch", "plane":{"standard":"XY"}},
        {"kind":"extrude", "name":"Halves", "sketch":"s",
         "profiles":[ring([1,3]), {"loops":[{"curves":["b","a"], "outer":true}], "point":[1,-3]},
                     {"loops":[{"curves":["c"], "outer":true}, {"curves":["d"], "outer":false}]}],
         "extent":{"type":"distance", "distance_mm":4}}
    ]});
    let params = &emit(&model).unwrap().script["commands"][2]["params"];
    assert_eq!(params["profiles"][0], json!({"point":[1,3]}));
    assert_eq!(params["profiles"][1], json!({"point":[1,-3]}));
    assert!(params["profiles"][2].get("loops").is_some());
    assert_eq!(params["exact_regions"], true);
}

#[test]
fn spatial_sweep_matches_golden() {
    check("sweep_3d");
}
