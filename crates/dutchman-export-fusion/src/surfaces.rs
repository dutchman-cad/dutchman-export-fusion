//! Surface bodies SolidCraft can't read.
//!
//! One step that fails stops a whole script, so a single surface body that SolidCraft can't import
//! would cost the complete design. Each stored surface body is tried alone first, and one that
//! can't be read is left out with a warning.

use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::Path;
use std::process::Command;

/// Leave out every surface body for which `refused` gives a reason, and say so in the warnings.
fn drop_refused(model: &mut Value, mut refused: impl FnMut(&str) -> Option<String>) {
    let mut known: HashMap<String, Option<String>> = HashMap::new();
    let mut notes = Vec::new();
    let mut check = |document: &mut Value| {
        let part = document["source"]["document"]
            .as_str()
            .unwrap_or("the design")
            .to_string();
        let mut check_step = |step: &mut Value| {
            let Some(bodies) = step.get_mut("step_bodies").and_then(Value::as_array_mut) else {
                return;
            };
            let before = bodies.len();
            bodies.retain(|body| {
                let text = body["step_text"].as_str().unwrap_or("");
                // Solids have a keyword of their own, so this file holds a surface only.
                if !text.contains("SHELL_BASED_SURFACE_MODEL(")
                    || text.contains("MANIFOLD_SOLID_BREP(")
                    || text.contains("BREP_WITH_VOIDS(")
                {
                    return true;
                }
                if !known.contains_key(text) {
                    known.insert(text.to_string(), refused(text));
                }
                let Some(Some(reason)) = known.get(text) else {
                    return true;
                };
                let name = body["name"].as_str().unwrap_or("?");
                let note = format!(
                    "{part}: surface body {name} is left out, because SolidCraft can't read it: {reason}"
                );
                if !notes.contains(&note) {
                    notes.push(note);
                }
                false
            });
            if bodies.is_empty() && before > 0 {
                step["kind"] = json!("empty_base");
            }
        };
        for step in document
            .get_mut("timeline")
            .and_then(Value::as_array_mut)
            .into_iter()
            .flatten()
        {
            check_step(step);
        }
        if let Some(stored) = document.get_mut("stored") {
            check_step(stored);
        }
        let empty = document["stored"]["kind"] == "empty_base";
        if let (true, Some(document)) = (empty, document.as_object_mut()) {
            document.remove("stored");
        }
    };
    if model["assembly"]["documents"].is_object() {
        for document in model["assembly"]["documents"]
            .as_object_mut()
            .into_iter()
            .flat_map(|documents| documents.values_mut())
        {
            check(document);
        }
    } else {
        check(model);
    }
    if notes.is_empty() {
        return;
    }
    if !model["warnings"].is_array() {
        model["warnings"] = json!([]);
    }
    if let Some(warnings) = model["warnings"].as_array_mut() {
        warnings.extend(notes.into_iter().map(Value::from));
    }
}

/// Try each stored surface body in SolidCraft and leave out the ones it can't read. Without a
/// SolidCraft to ask, nothing changes.
pub fn drop_unreadable(model: &mut Value, cli: &str) -> Result<(), String> {
    let folder = std::env::temp_dir().join(format!("dutchman-surfaces-{}", std::process::id()));
    std::fs::create_dir_all(&folder)
        .map_err(|e| format!("cannot create {}: {e}", folder.display()))?;
    drop_refused(model, |text| try_surface(&folder, cli, text));
    let _ = std::fs::remove_dir_all(&folder);
    Ok(())
}

/// Why SolidCraft can't read this file. None when it can, or can't be asked.
fn try_surface(folder: &Path, cli: &str, text: &str) -> Option<String> {
    let script = json!({"commands": [
        {"command": "file.insert_step", "params": {"path": "surface.step"}}]});
    std::fs::write(
        folder.join("surface.step"),
        solidcraft_emit::fine_accuracy(text.to_string()),
    )
    .ok()?;
    std::fs::write(folder.join("surface.json"), script.to_string()).ok()?;
    let output = Command::new(cli)
        .args(["eval", "surface.json"])
        .current_dir(folder)
        .output()
        .ok()?;
    if output.status.success() {
        return None;
    }
    let said = String::from_utf8_lossy(&output.stderr);
    let reason = said.split_once("STEP import: ")?.1;
    Some(reason.lines().next().unwrap_or("").trim().to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn body(name: &str, text: &str) -> Value {
        json!({"name": name, "step_text": text})
    }

    #[test]
    fn only_the_refused_surface_bodies_are_left_out() {
        let good = "#1=SHELL_BASED_SURFACE_MODEL('Good',(#2));";
        let bad = "#1=SHELL_BASED_SURFACE_MODEL('Bad',(#2));";
        let solid = "#1=MANIFOLD_SOLID_BREP('Solid',#2);";
        let mut model = json!({"assembly": {"documents": {
            "mixed": {"source": {"document": "Clip"}, "timeline": [{"kind": "base_step",
                "step_bodies": [body("Good", good), body("Bad", bad), body("Solid", solid)]}]},
            "alone": {"source": {"document": "Pin"}, "timeline": [{"kind": "base_step",
                "step_bodies": [body("Bad", bad)]}],
                "stored": {"kind": "base_step", "step_bodies": [body("Bad", bad)]}}}}});
        let mut asked = Vec::new();
        drop_refused(&mut model, |text| {
            asked.push(text.to_string());
            text.contains("'Bad'").then(|| "no bodies".to_string())
        });
        asked.sort();
        assert_eq!(asked, [bad, good]);
        let documents = &model["assembly"]["documents"];
        let left = documents["mixed"]["timeline"][0]["step_bodies"]
            .as_array()
            .unwrap();
        let names: Vec<&str> = left.iter().map(|b| b["name"].as_str().unwrap()).collect();
        assert_eq!(names, ["Good", "Solid"]);
        assert_eq!(documents["alone"]["timeline"][0]["kind"], "empty_base");
        assert!(documents["alone"].get("stored").is_none());
        let mut notes: Vec<&str> = model["warnings"]
            .as_array()
            .unwrap()
            .iter()
            .map(|note| note.as_str().unwrap())
            .collect();
        notes.sort_unstable();
        assert_eq!(
            notes,
            [
                "Clip: surface body Bad is left out, because SolidCraft can't read it: no bodies",
                "Pin: surface body Bad is left out, because SolidCraft can't read it: no bodies",
            ]
        );
    }
}
