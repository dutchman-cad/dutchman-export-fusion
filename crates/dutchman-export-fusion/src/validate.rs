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

/// Compare the model's bodies with the bodies in `solidcraft-cli eval` output.
pub fn compare(model: &Value, eval: &Value) -> Report {
    let expected: Vec<Value> = model
        .get("bodies")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    let actual: Vec<Value> = eval
        .get("bodies")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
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
    let output = Command::new(&cli)
        .arg("eval")
        .arg(script)
        .output()
        .map_err(|e| format!("cannot run {cli}: {e}"))?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Ok(Report {
            ok: false,
            json: json!({
                "ok": false,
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

    #[test]
    fn a_missing_body_fails() {
        let report = compare(&model(), &json!({"bodies": []}));
        assert!(!report.ok);
    }
}
