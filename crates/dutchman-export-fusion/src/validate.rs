//! `validate`: build a script in SolidCraft and compare each body with the
//! model's mass properties.

use serde_json::{json, Value};
use std::path::Path;
use std::process::Command;

/// Relative tolerance for volume, area and center of mass.
pub const TOLERANCE: f64 = 1e-4;

pub struct Report {
    pub ok: bool,
    pub json: Value,
}

fn rel_error(actual: f64, expected: f64) -> f64 {
    (actual - expected).abs() / expected.abs().max(1e-12)
}

fn vec3(v: Option<&Value>) -> Option<[f64; 3]> {
    let a = v?.as_array()?;
    if a.len() != 3 {
        return None;
    }
    Some([a[0].as_f64()?, a[1].as_f64()?, a[2].as_f64()?])
}

fn bbox_diagonal(body: &Value) -> f64 {
    let (min, max) = (
        vec3(body.pointer("/bbox/min")),
        vec3(body.pointer("/bbox/max")),
    );
    match (min, max) {
        (Some(a), Some(b)) => ((0..3).map(|i| (b[i] - a[i]).powi(2)).sum::<f64>()).sqrt(),
        _ => 0.0,
    }
}

fn list(v: &Value, key: &str) -> Vec<Value> {
    v.get(key)
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default()
}

/// A row-major 3x4 placement, or identity when the model states none.
fn placement(v: &Value) -> [f64; 12] {
    let mut m = [1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0.];
    if let Some(values) = v.get("matrix_mm").and_then(Value::as_array) {
        for (slot, value) in m.iter_mut().zip(values) {
            *slot = value.as_f64().unwrap_or(f64::NAN);
        }
    }
    m
}

fn compose(a: &[f64; 12], b: &[f64; 12]) -> [f64; 12] {
    let mut m = [0.0; 12];
    for row in 0..3 {
        for col in 0..4 {
            m[row * 4 + col] = (0..3).map(|k| a[row * 4 + k] * b[k * 4 + col]).sum::<f64>()
                + if col == 3 { a[row * 4 + 3] } else { 0.0 };
        }
    }
    m
}

/// Add the bodies of every placed part, each at its place in the assembly.
fn placed_bodies(
    occurrences: &[Value],
    documents: &Value,
    parent: &[f64; 12],
    depth: usize,
    out: &mut Vec<Value>,
) {
    if depth > 60 {
        return;
    }
    for occurrence in occurrences {
        if occurrence["suppressed"].as_bool() == Some(true) {
            continue;
        }
        let world = compose(parent, &placement(occurrence));
        if let Some(id) = occurrence["document"].as_str() {
            let part = occurrence["name"].as_str().unwrap_or("?");
            for mut body in list(&documents[id], "bodies") {
                let name = body["name"].as_str().unwrap_or("?").to_string();
                body["name"] = json!(format!("{part}/{name}"));
                if let Some(c) = vec3(body.get("center_of_mass_mm")) {
                    let at = |r: usize| {
                        world[r] * c[0] + world[r + 1] * c[1] + world[r + 2] * c[2] + world[r + 3]
                    };
                    body["center_of_mass_mm"] = json!([at(0), at(4), at(8)]);
                }
                out.push(body);
            }
        }
        placed_bodies(
            &list(occurrence, "children"),
            documents,
            &world,
            depth + 1,
            out,
        );
    }
}

/// The bodies the script must build: the part's own, or those of every placed part. An
/// assembly that lists none per part is compared with its own total.
fn expected_bodies(model: &Value) -> Vec<Value> {
    let mut bodies = Vec::new();
    if let Some(assembly) = model.get("assembly") {
        placed_bodies(
            &list(assembly, "occurrences"),
            &assembly["documents"],
            &placement(&Value::Null),
            0,
            &mut bodies,
        );
    }
    if bodies.is_empty() {
        bodies = list(model, "bodies");
    }
    bodies
}

/// How far apart two bodies are: the largest difference among volume, area and center.
fn distance(expected: &Value, actual: &Value) -> f64 {
    let number = |v: &Value, key: &str| v.get(key).and_then(Value::as_f64);
    let mut worst: f64 = 0.0;
    for key in ["volume_mm3", "area_mm2"] {
        match (number(expected, key), number(actual, key)) {
            (Some(e), Some(a)) => worst = worst.max(rel_error(a, e)),
            _ => return f64::INFINITY,
        }
    }
    match (
        vec3(expected.get("center_of_mass_mm")),
        vec3(actual.get("center_of_mass")),
    ) {
        (Some(e), Some(a)) => {
            let scale = bbox_diagonal(actual).max(1e-9);
            (0..3)
                .map(|k| (a[k] - e[k]).abs() / scale)
                .fold(worst, f64::max)
        }
        // A body the model gives no center for is matched by size alone.
        (None, _) => worst,
        _ => f64::INFINITY,
    }
}

/// Put the built bodies in the model's order: SolidCraft lists them in its own.
fn in_model_order(expected: &[Value], mut actual: Vec<Value>) -> Vec<Value> {
    let mut order: Vec<Option<Value>> = vec![None; expected.len()];
    // Exact matches first, so that one wrong body does not take a right one's partner.
    for pass in [TOLERANCE, f64::INFINITY] {
        for (slot, e) in order.iter_mut().zip(expected) {
            if slot.is_some() {
                continue;
            }
            let best = actual
                .iter()
                .enumerate()
                .map(|(i, a)| (i, distance(e, a)))
                .min_by(|a, b| a.1.total_cmp(&b.1));
            if let Some((i, d)) = best {
                if d <= pass {
                    *slot = Some(actual.remove(i));
                }
            }
        }
    }
    order.into_iter().flatten().chain(actual).collect()
}

/// Compare the model's bodies with the bodies in `solidcraft-cli eval` output.
pub fn compare(model: &Value, eval: &Value) -> Report {
    let expected = expected_bodies(model);
    let mut actual = list(eval, "bodies");
    if expected.is_empty() {
        return Report {
            ok: false,
            json: json!({
                "ok": false,
                "compared": false,
                "tolerance": TOLERANCE,
                "bodies": [],
                "problems": [format!(
                    "the model lists no bodies, so there was nothing to compare; SolidCraft built {}",
                    actual.len()
                )],
            }),
        };
    }
    actual = in_model_order(&expected, actual);
    let mut problems: Vec<String> = Vec::new();
    if expected.len() != actual.len() {
        problems.push(format!(
            "the model has {} bodies, SolidCraft built {}",
            expected.len(),
            actual.len()
        ));
    }
    let mut bodies = Vec::new();
    for (i, (e, a)) in expected.iter().zip(actual.iter()).enumerate() {
        let name = e.get("name").and_then(Value::as_str).unwrap_or("?");
        let ev = e.get("volume_mm3").and_then(Value::as_f64);
        let av = a.get("volume_mm3").and_then(Value::as_f64);
        let ea = e.get("area_mm2").and_then(Value::as_f64);
        let aa = a.get("area_mm2").and_then(Value::as_f64);
        let ec = vec3(e.get("center_of_mass_mm"));
        let ac = vec3(a.get("center_of_mass"));
        let mut entry = json!({"index": i, "name": name});
        let mut body_ok = true;
        if let (Some(ev), Some(av)) = (ev, av) {
            let err = rel_error(av, ev);
            body_ok &= err <= TOLERANCE;
            entry["volume_mm3"] = json!({"expected": ev, "actual": av, "rel_error": err});
        } else {
            body_ok = false;
            problems.push(format!("body {name}: volume missing"));
        }
        if let (Some(ea), Some(aa)) = (ea, aa) {
            let err = rel_error(aa, ea);
            body_ok &= err <= TOLERANCE;
            entry["area_mm2"] = json!({"expected": ea, "actual": aa, "rel_error": err});
        } else {
            body_ok = false;
            problems.push(format!("body {name}: area missing"));
        }
        if let (Some(ec), Some(ac)) = (ec, ac) {
            let scale = bbox_diagonal(a).max(1e-9);
            let err = (0..3)
                .map(|k| (ac[k] - ec[k]).abs() / scale)
                .fold(0.0, f64::max);
            body_ok &= err <= TOLERANCE;
            entry["center_of_mass_mm"] = json!({"expected": ec, "actual": ac, "rel_error": err});
        } else {
            body_ok = false;
            problems.push(format!("body {name}: center of mass missing"));
        }
        if !body_ok {
            problems.push(format!("body {name}: mass properties differ from Fusion (tolerance {TOLERANCE}); see body comparison"));
        }
        entry["ok"] = json!(body_ok);
        bodies.push(entry);
    }
    let ok = problems.is_empty() && bodies.iter().all(|b| b["ok"] == json!(true));
    Report {
        ok,
        json: json!({
            "ok": ok,
            "compared": true,
            "tolerance": TOLERANCE,
            "bodies": bodies,
            "problems": problems,
        }),
    }
}

fn find_cli(explicit: Option<&Path>) -> String {
    if let Some(p) = explicit {
        return p.display().to_string();
    }
    match std::env::var("SOLIDCRAFT_CLI") {
        Ok(v) if !v.is_empty() => v,
        _ => "solidcraft-cli".to_string(),
    }
}

/// Run `solidcraft-cli eval` on `script` and compare with `model`.
pub fn run(model: &Path, script: &Path, cli: Option<&Path>) -> Result<Report, String> {
    let model_text = std::fs::read_to_string(model)
        .map_err(|e| format!("cannot read {}: {e}", model.display()))?;
    let model_json: Value = serde_json::from_str(&model_text)
        .map_err(|e| format!("{} is not valid JSON: {e}", model.display()))?;
    let cli = find_cli(cli);
    // SolidCraft reads a script's stored-geometry STEP files relative to its
    // working folder, so run it from the script's folder.
    let mut command = Command::new(&cli);
    command.arg("eval");
    match (script.parent(), script.file_name()) {
        (Some(folder), Some(name)) if !folder.as_os_str().is_empty() => {
            command.current_dir(folder).arg(name);
        }
        _ => {
            command.arg(script);
        }
    }
    let output = command
        .output()
        .map_err(|e| format!("cannot run {cli}: {e}"))?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Ok(Report {
            ok: false,
            json: json!({
                "ok": false,
                "compared": true,
                "tolerance": TOLERANCE,
                "bodies": [],
                "problems": [format!("solidcraft-cli eval failed: {}", stderr.trim())],
            }),
        });
    }
    let eval: Value = serde_json::from_slice(&output.stdout)
        .map_err(|e| format!("solidcraft-cli eval printed invalid JSON: {e}"))?;
    Ok(compare(&model_json, &eval))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn model() -> Value {
        json!({"bodies": [{"name": "Body1", "volume_mm3": 12000.0, "area_mm2": 3800.0,
            "center_of_mass_mm": [20.0, 15.0, 5.0]}]})
    }

    fn eval(volume: f64) -> Value {
        json!({"bodies": [{"volume_mm3": volume, "area_mm2": 3800.0,
            "center_of_mass": [20.0, 14.999999999999998, 5.0],
            "bbox": {"min": [0.0, 0.0, 0.0], "max": [40.0, 30.0, 10.0]}}]})
    }

    #[test]
    fn matching_bodies_pass() {
        assert!(compare(&model(), &eval(12000.0)).ok);
    }

    #[test]
    fn a_wrong_volume_fails() {
        let report = compare(&model(), &eval(11000.0));
        assert!(!report.ok);
        assert_eq!(report.json["bodies"][0]["ok"], json!(false));
    }

    fn assembly(second: Value) -> Value {
        let part = model();
        json!({"bodies": [], "assembly": {"documents": {"c1": part}, "occurrences": [
            {"name": "A:1", "document": "c1", "suppressed": false,
             "matrix_mm": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]},
            {"name": "Sub:1", "suppressed": false,
             "matrix_mm": [1, 0, 0, 100, 0, 1, 0, 0, 0, 0, 1, 0],
             "children": [{"name": "A:2", "document": "c1", "suppressed": false,
                           "matrix_mm": second}]}]}})
    }

    fn built(centers: &[[f64; 3]]) -> Value {
        let bodies: Vec<Value> = centers
            .iter()
            .map(|c| {
                json!({"volume_mm3": 12000.0, "area_mm2": 3800.0, "center_of_mass": c,
                    "bbox": {"min": [0.0, 0.0, 0.0], "max": [40.0, 30.0, 10.0]}})
            })
            .collect();
        json!({ "bodies": bodies })
    }

    #[test]
    fn an_assembly_compares_each_part_where_it_stands() {
        // The nested part is turned a quarter about Z: (20, 15, 5) goes to (-15, 20, 5).
        let model = assembly(json!([0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0]));
        let right = built(&[[85.0, 20.0, 5.0], [20.0, 15.0, 5.0]]);
        let report = compare(&model, &right);
        assert!(report.ok, "{}", report.json);
        assert_eq!(report.json["bodies"][1]["name"], json!("A:2/Body1"));
        let moved = built(&[[85.0, 20.0, 35.0], [20.0, 15.0, 5.0]]);
        let report = compare(&model, &moved);
        assert!(!report.ok);
        assert_eq!(report.json["bodies"][0]["ok"], json!(true));
        assert_eq!(report.json["bodies"][1]["ok"], json!(false));
    }

    #[test]
    fn bodies_of_one_part_match_in_any_order() {
        let body = |name: &str, x: f64| {
            json!({"name": name, "volume_mm3": 12000.0, "area_mm2": 3800.0,
                "center_of_mass_mm": [x, 15.0, 5.0]})
        };
        let model = json!({"bodies": [body("Body1", 20.0), body("Body2", 120.0)]});
        let report = compare(&model, &built(&[[120.0, 15.0, 5.0], [20.0, 15.0, 5.0]]));
        assert!(report.ok, "{}", report.json);
        assert_eq!(report.json["bodies"][1]["name"], json!("Body2"));
        // Two bodies at one place are not a match for bodies at two places.
        let report = compare(&model, &built(&[[20.0, 15.0, 5.0], [20.0, 15.0, 5.0]]));
        assert!(!report.ok);
    }

    #[test]
    fn nothing_to_compare_is_neither_a_pass_nor_a_mismatch() {
        let report = compare(&json!({"bodies": []}), &eval(12000.0));
        assert!(!report.ok);
        assert_eq!(report.json["compared"], json!(false));
    }

    #[test]
    fn a_missing_body_fails() {
        let report = compare(&model(), &json!({"bodies": []}));
        assert!(!report.ok);
    }
}
