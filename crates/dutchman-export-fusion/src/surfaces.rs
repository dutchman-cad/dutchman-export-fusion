//! Surface bodies SolidCraft can't read.
//!
//! One step that fails stops a whole script, so a single surface body that SolidCraft can't import
//! would cost the complete design. Each stored surface body is tried alone first, and one that
//! can't be read is left out with a warning.
//!
//! A part with many of them gets files that hold up to 500 each. Such a file is tried first, as a whole.
//! SolidCraft names each body as the file does, and each has to have the area and the box that it has in
//! Fusion. When one doesn't, the bodies of that file get a file each again and are tried alone.

use crate::runs::Ran;
use crate::{runs, validate, versions};
use serde_json::{json, Value};
use solidcraft_emit::SurfaceFile;
use std::collections::HashMap;
use std::path::Path;
use std::process::Command;

/// Whether a STEP file holds a surface only. Solids have a keyword of their own.
fn is_surface(text: &str) -> bool {
    text.contains("SHELL_BASED_SURFACE_MODEL(")
        && !text.contains("MANIFOLD_SOLID_BREP(")
        && !text.contains("BREP_WITH_VOIDS(")
}

/// Marks the row of a surface body that is left out.
pub const LEFT_OUT: &str = "left_out";

/// Leave out every surface body for which `refused` gives a reason, and say so in the warnings. `shared`
/// gives the reason why a file of several, for these bodies of a step, can't be used.
fn drop_refused(
    model: &mut Value,
    mut shared: impl FnMut(&SurfaceFile, &[Value]) -> Option<String>,
    mut refused: impl FnMut(&str) -> Option<String>,
) {
    let mut known: HashMap<String, Option<String>> = HashMap::new();
    let mut known_files: HashMap<String, Option<String>> = HashMap::new();
    let mut notes = Vec::new();
    let mut check = |document: &mut Value| {
        let part = document["source"]["document"]
            .as_str()
            .unwrap_or("the design")
            .to_string();
        let mut gone: Vec<String> = Vec::new();
        let mut check_step = |step: &mut Value, gone: &mut Vec<String>| {
            let Some(bodies) = step.get_mut("step_bodies").and_then(Value::as_array_mut) else {
                return;
            };
            for file in solidcraft_emit::surface_files(bodies) {
                let reason = known_files
                    .entry(file.text.clone())
                    .or_insert_with(|| shared(&file, bodies))
                    .clone();
                for at in &file.members {
                    match (&reason, bodies[*at]["step_text"].as_str()) {
                        (Some(_), _) => bodies[*at][solidcraft_emit::OWN_FILE] = json!(true),
                        (None, Some(text)) => {
                            known.insert(text.to_string(), None);
                        }
                        (None, None) => {}
                    }
                }
                if let Some(reason) = reason {
                    let note = format!(
                        "Info: {part}: {} surface bodies are read one by one, because SolidCraft can't use their shared file: {reason}",
                        file.members.len()
                    );
                    if !notes.contains(&note) {
                        notes.push(note);
                    }
                }
            }
            let before = bodies.len();
            bodies.retain(|body| {
                let text = body["step_text"].as_str().unwrap_or("");
                if !is_surface(text) {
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
                gone.push(name.to_string());
                false
            });
            if bodies.is_empty() && before > 0 {
                step["kind"] = json!("empty_base");
            }
        };
        // Before the part's own rows, which a version can name in place of a text. A surface that only a
        // version can't have is not gone from the part.
        let mut of_versions = Vec::new();
        let other = document.as_object_mut().and_then(|d| d.remove("other"));
        if let Some(mut other) = other {
            for version in versions::of_mut(&mut other) {
                let Some(timeline) = version.get_mut("timeline") else {
                    continue;
                };
                versions::fill_texts(timeline, document, is_surface);
                timeline
                    .as_array_mut()
                    .into_iter()
                    .flatten()
                    .for_each(|step| check_step(step, &mut of_versions));
            }
            document["other"] = other;
        }
        for step in document
            .get_mut("timeline")
            .and_then(Value::as_array_mut)
            .into_iter()
            .flatten()
        {
            check_step(step, &mut gone);
        }
        if let Some(stored) = document.get_mut("stored") {
            check_step(stored, &mut gone);
        }
        // The comparison must not take another surface for one that is left out.
        for row in document
            .get_mut("surface_bodies")
            .and_then(Value::as_array_mut)
            .into_iter()
            .flatten()
        {
            if row["name"]
                .as_str()
                .is_some_and(|name| gone.iter().any(|each| each == name))
            {
                row[LEFT_OUT] = json!(true);
            }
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
    // The versions of the only part have all its warnings, as one of them can take its place.
    let mut versions = match model.get_mut("other") {
        Some(other) => versions::of_mut(other),
        None => Vec::new(),
    };
    for version in &mut versions {
        add_notes(version, &notes);
    }
    add_notes(model, &notes);
}

/// Put the marks of the surfaces that [`drop_unreadable`] left out into the model's file, which the
/// comparison of the whole design reads. Nothing else in the file changes.
pub fn save_marks(path: &Path, model: &Value) -> Result<(), String> {
    fn copy(from: &Value, to: &mut Value) -> bool {
        let rows = from["surface_bodies"].as_array().into_iter().flatten();
        let Some(copies) = to.get_mut("surface_bodies").and_then(Value::as_array_mut) else {
            return false;
        };
        let mut any = false;
        for (row, copy) in rows.zip(copies) {
            if row.get(LEFT_OUT).is_some() && copy.get(LEFT_OUT).is_none() {
                copy[LEFT_OUT] = json!(true);
                any = true;
            }
        }
        any
    }
    let text = std::fs::read_to_string(path)
        .map_err(|e| format!("cannot read {}: {e}", path.display()))?;
    let mut saved: Value = serde_json::from_str(&text)
        .map_err(|e| format!("{} is not valid JSON: {e}", path.display()))?;
    let mut any = copy(model, &mut saved);
    for (key, document) in model["assembly"]["documents"]
        .as_object()
        .into_iter()
        .flatten()
    {
        let own = saved
            .pointer_mut("/assembly/documents")
            .and_then(|all| all.get_mut(key));
        if let Some(own) = own {
            any |= copy(document, own);
        }
    }
    if !any {
        return Ok(());
    }
    // In one step, so that a reader never sees half of the file.
    let staged = path.with_extension("json.marks-tmp");
    std::fs::write(&staged, saved.to_string())
        .and_then(|()| std::fs::rename(&staged, path))
        .map_err(|e| format!("cannot save {}: {e}", path.display()))
}

fn add_notes(model: &mut Value, notes: &[String]) {
    if !model["warnings"].is_array() {
        model["warnings"] = json!([]);
    }
    if let Some(warnings) = model["warnings"].as_array_mut() {
        warnings.extend(notes.iter().map(|note| json!(note)));
    }
}

/// Try each stored surface body in SolidCraft and leave out the ones it can't read. Without a
/// SolidCraft to ask, nothing changes.
pub fn drop_unreadable(model: &mut Value, cli: &str) -> Result<(), String> {
    let folder = runs::Folder::new("surfaces")?;
    drop_refused(
        model,
        |file, bodies| try_file(folder.path(), cli, file, bodies),
        |text| try_surface(folder.path(), cli, text),
    );
    Ok(())
}

/// Why the bodies of this shared file can't be told from what SolidCraft makes of it. None when they
/// can, or when SolidCraft can't be asked. `bodies` are those of the whole step.
fn try_file(folder: &Path, cli: &str, file: &SurfaceFile, bodies: &[Value]) -> Option<String> {
    // The way the script brings them over.
    let script = json!({"commands": [
        {"command": "file.insert_step", "params": {"path": "surfaces.step", "name": "__surfaces",
            "link": false, "names": "solid", "up": "z"}},
        {"command": "component.move_features",
            "params": {"features": ["__surfaces"], "component": "root"}}]});
    std::fs::write(folder.join("surfaces.step"), &file.text).ok()?;
    std::fs::write(folder.join("surfaces.json"), script.to_string()).ok()?;
    let mut command = Command::new(cli);
    command.args(["eval", "surfaces.json"]).current_dir(folder);
    let output = match runs::output(&mut command).ok()? {
        Ran::Done(output) => output,
        Ran::Stopped(why) => return Some(why),
    };
    if !output.status.success() {
        let said = String::from_utf8_lossy(&output.stderr);
        let last = said.lines().rev().find(|line| !line.trim().is_empty());
        return Some(last.unwrap_or("it gave no reason").trim().to_string());
    }
    match serde_json::from_slice(&output.stdout) {
        Ok(eval) => mistaken(file, bodies, &eval),
        Err(_) => Some("it gave no measurement".to_string()),
    }
}

/// What is wrong with the bodies in `eval`, which SolidCraft made of `file`.
fn mistaken(file: &SurfaceFile, bodies: &[Value], eval: &Value) -> Option<String> {
    let mut built: HashMap<&str, Vec<&Value>> = HashMap::new();
    let all = eval["bodies"]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or_default();
    for body in all {
        let name = body["name"].as_str().unwrap_or("");
        built.entry(name).or_default().push(body);
    }
    for (label, at) in file.names.iter().zip(&file.members) {
        let body = &bodies[*at];
        let name = body["name"].as_str().unwrap_or("?");
        let Some([found]) = built.get(label.as_str()).map(Vec::as_slice) else {
            return Some(format!("surface body {name} isn't found in it"));
        };
        if found["volume_mm3"].is_number() {
            return Some(format!("surface body {name} comes out as a solid"));
        }
        // An older model doesn't state the area. The names tell the bodies apart, and the whole
        // design is compared afterward.
        if body.get("area_mm2").is_some()
            && validate::surface_distance(body, found) > validate::TOLERANCE
        {
            return Some(format!(
                "surface body {name} has another area or place than in Fusion"
            ));
        }
    }
    (all.len() != file.names.len()).then(|| {
        format!(
            "it gives {} bodies for {} surfaces",
            all.len(),
            file.names.len()
        )
    })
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
    let mut command = Command::new(cli);
    command.args(["eval", "surface.json"]).current_dir(folder);
    let output = match runs::output(&mut command).ok()? {
        Ran::Done(output) => output,
        Ran::Stopped(why) => return Some(why),
    };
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
    fn something_left_in_the_temporary_folder_stops_no_export() {
        // The name that earlier versions gave their folder, here taken by something else.
        let left = std::env::temp_dir().join(format!("dutchman-surfaces-{}", std::process::id()));
        std::fs::write(&left, "left behind").unwrap();
        let mut model = json!({"timeline": []});
        let done = drop_unreadable(&mut model, "no-such-solidcraft");
        let kept = std::fs::read_to_string(&left).unwrap_or_default();
        let _ = std::fs::remove_file(&left);
        assert_eq!(done, Ok(()));
        assert_eq!(kept, "left behind");
    }

    #[test]
    fn a_surface_that_a_version_shares_with_the_part_is_left_out_of_both() {
        let bad = "#1=SHELL_BASED_SURFACE_MODEL('Bad',(#2));";
        let solid = "#1=MANIFOLD_SOLID_BREP('Solid',#2);";
        let same = |name: &str| json!({"name": name, "same_as": {"row": "t1", "body": name}});
        let mut model = json!({"source": {"document": "Clip"}, "warnings": [], "timeline": [
            {"id": "t1", "kind": "base_step", "step_bodies": [body("Bad", bad), body("Solid", solid)]}],
            "other": {"without": ["Offset1"], "warnings": [], "timeline": [
                {"id": "t1", "kind": "base_step", "step_bodies": [same("Bad"), same("Solid")]}]}});
        drop_refused(&mut model, |_, _| None, |_| Some("no bodies".to_string()));
        assert_eq!(
            model["timeline"][0]["step_bodies"],
            json!([body("Solid", solid)])
        );
        assert_eq!(
            model["other"]["timeline"][0]["step_bodies"],
            json!([same("Solid")])
        );
        assert_eq!(model["warnings"].as_array().unwrap().len(), 1);
        assert_eq!(model["other"]["warnings"], model["warnings"]);
    }

    #[test]
    fn a_surface_that_only_a_version_cannot_have_stays_in_the_comparison() {
        let good = "#1=SHELL_BASED_SURFACE_MODEL('Sheet',(#2));";
        let bad = "#1=SHELL_BASED_SURFACE_MODEL('Sheet',(#3));";
        let mut model = json!({"source": {"document": "Clip"}, "warnings": [],
            "surface_bodies": [{"name": "Sheet"}],
            "timeline": [{"id": "t1", "kind": "base_step", "step_bodies": [body("Sheet", good)]}],
            "other": {"without": ["Offset1"], "warnings": [], "timeline": [
                {"id": "t1", "kind": "base_step", "step_bodies": [body("Sheet", bad)]}]}});
        drop_refused(
            &mut model,
            |_, _| None,
            |text| (text == bad).then(|| "no bodies".to_string()),
        );
        assert_eq!(model["surface_bodies"], json!([{"name": "Sheet"}]));
        assert_eq!(model["warnings"].as_array().unwrap().len(), 1);
    }

    #[test]
    fn the_marks_of_surfaces_that_are_left_out_reach_the_file() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("clip.model.json");
        let rows = |marked: bool| {
            let mut gone = json!({"name": "Gone"});
            if marked {
                gone[LEFT_OUT] = json!(true);
            }
            json!({"note": "kept", "surface_bodies": [gone, {"name": "Good"}],
                "assembly": {"documents": {"a": {"surface_bodies": [{"name": "Good"}, gone]},
                    "b": {"timeline": []}}}})
        };
        std::fs::write(&path, rows(false).to_string()).unwrap();
        let mut model = rows(true);
        model["note"] = json!("changed since");
        save_marks(&path, &model).unwrap();
        let saved: Value = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
        assert_eq!(saved, rows(true));
    }

    /// The STEP file of one surface, as the add-in takes it out of a shared one.
    fn sheet(name: &str) -> String {
        format!(
            "ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n\
             #1=MANIFOLD_SURFACE_SHAPE_REPRESENTATION('',(#2),#4);\n\
             #2=SHELL_BASED_SURFACE_MODEL('{name}',(#3));\n#3=OPEN_SHELL('',());\n\
             #4=REPRESENTATION_CONTEXT('','3D');\nENDSEC;\nEND-ISO-10303-21;\n"
        )
    }

    /// Surfaces of 100 mm2 in a row, 20 mm apart. The last two are the same, in one place.
    fn row_of(count: usize) -> (Vec<Value>, Vec<Value>) {
        (0..count)
            .map(|at| {
                let x = 20.0 * at.min(count - 2) as f64;
                let name = format!("Sheet{at}");
                let (low, high) = ([x, 0.0, 0.0], [x + 10.0, 10.0, 0.0]);
                let mut stored = body(&name, &sheet(&name));
                stored["area_mm2"] = json!(100.0);
                stored["bounds_mm"] = json!([low, high]);
                let built = json!({"name": format!("surface-{at}"), "volume_mm3": null,
                    "area_mm2": 100.0, "bbox": {"min": low, "max": high}});
                (stored, built)
            })
            .unzip()
    }

    #[test]
    fn each_surface_of_a_shared_file_has_to_be_where_it_is_in_fusion() {
        let (bodies, built) = row_of(30);
        let files = solidcraft_emit::surface_files(&bodies);
        assert_eq!(files.len(), 1);
        assert_eq!(files[0].members, (0..30).collect::<Vec<_>>());
        // SolidCraft's own order says nothing.
        let turned: Vec<Value> = built.iter().rev().cloned().collect();
        let look = |built: &[Value]| mistaken(&files[0], &bodies, &json!({ "bodies": built }));
        assert_eq!(look(&turned), None);
        let mut lost = turned.clone();
        lost.remove(3);
        assert_eq!(
            look(&lost).unwrap(),
            "surface body Sheet26 isn't found in it"
        );
        // The same area and size in two places, with the names exchanged.
        let mut exchanged = built.clone();
        exchanged[4]["name"] = json!("surface-5");
        exchanged[5]["name"] = json!("surface-4");
        assert_eq!(
            look(&exchanged).unwrap(),
            "surface body Sheet4 has another area or place than in Fusion"
        );
        let mut solid = built.clone();
        solid[7]["volume_mm3"] = json!(12.0);
        assert_eq!(
            look(&solid).unwrap(),
            "surface body Sheet7 comes out as a solid"
        );
        let mut more = built;
        more.push(json!({"name": "surface-30"}));
        assert_eq!(look(&more).unwrap(), "it gives 31 bodies for 30 surfaces");
    }

    #[test]
    fn the_bodies_of_a_shared_file_that_fails_are_tried_alone_once() {
        for failing in [false, true] {
            let (bodies, _) = row_of(30);
            let mut model = json!({"schema": solidcraft_emit::MODEL_SCHEMA, "source": {"document": "Hull"},
                "warnings": [], "timeline": [
                {"id": "t1", "kind": "base_step", "step_bodies": bodies}],
                "stored": {"id": "stored", "kind": "base_step", "step_bodies": bodies}});
            let (mut shared, mut single) = (0, 0);
            drop_refused(
                &mut model,
                |_, _| {
                    shared += 1;
                    failing.then(|| "surface body Sheet3 isn't found in it".to_string())
                },
                |_| {
                    single += 1;
                    None
                },
            );
            // The part's stored shape has the same file.
            assert_eq!((shared, single), (1, if failing { 30 } else { 0 }));
            let emitted = solidcraft_emit::emit(&model).unwrap();
            assert_eq!(emitted.sidecars.len(), if failing { 30 } else { 1 });
            let notes = model["warnings"].as_array().unwrap();
            assert_eq!(notes.len(), usize::from(failing));
            if failing {
                assert_eq!(
                    notes[0],
                    "Info: Hull: 30 surface bodies are read one by one, because SolidCraft can't use their shared file: surface body Sheet3 isn't found in it"
                );
            }
        }
    }

    #[test]
    fn only_the_refused_surface_bodies_are_left_out() {
        let good = "#1=SHELL_BASED_SURFACE_MODEL('Good',(#2));";
        let bad = "#1=SHELL_BASED_SURFACE_MODEL('Bad',(#2));";
        let solid = "#1=MANIFOLD_SOLID_BREP('Solid',#2);";
        let mut model = json!({"assembly": {"documents": {
            "mixed": {"source": {"document": "Clip"}, "surface_bodies": [{"name": "Bad"}, {"name": "Good"}], "timeline": [{"kind": "base_step",
                "step_bodies": [body("Good", good), body("Bad", bad), body("Solid", solid)]}]},
            "alone": {"source": {"document": "Pin"}, "timeline": [{"kind": "base_step",
                "step_bodies": [body("Bad", bad)]}],
                "stored": {"kind": "base_step", "step_bodies": [body("Bad", bad)]}}}}});
        let mut asked = Vec::new();
        drop_refused(
            &mut model,
            |_, _| None,
            |text| {
                asked.push(text.to_string());
                text.contains("'Bad'").then(|| "no bodies".to_string())
            },
        );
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
        let rows = documents["mixed"]["surface_bodies"].as_array().unwrap();
        assert_eq!(rows[0], json!({"name": "Bad", "left_out": true}));
        assert_eq!(rows[1], json!({"name": "Good"}));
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
