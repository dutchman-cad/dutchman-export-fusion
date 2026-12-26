//! Lays a part that was built from its steps over Fusion's own finished shape of it.
//!
//! Volume, area, center, and box can all agree for a wrong shape: a hole that sits beside its place, or
//! a pattern that is turned. So SolidCraft reads the finished shape beside the built one and measures how
//! far each surface is from the other, in both directions.

use crate::runs::{self, Folder, Ran};
use crate::versions;
use serde_json::{json, Value};
use std::path::Path;
use std::process::Command;

/// The two surfaces may be this far apart, in mm. The STEP text that Fusion writes is about that precise.
const APART_MM: f64 = 0.003;

/// The finished shape of every solid of the part: its name and its STEP text. None when one isn't there.
fn finished(document: &Value) -> Option<Vec<(String, String)>> {
    let row = match document.get("stored") {
        Some(stored) => stored.clone(),
        // A part without steps of its own is its finished shape.
        None => match document["timeline"].as_array()?.as_slice() {
            [only] => only.clone(),
            _ => return None,
        },
    };
    if row["kind"] != "base_step" {
        return None;
    }
    let mut rows = json!([row]);
    versions::fill_texts(&mut rows, document, |_| true);
    let shapes = rows[0]["step_bodies"].as_array()?;
    let bodies = document["bodies"].as_array()?;
    let found: Option<Vec<(String, String)>> = bodies
        .iter()
        .map(|body| {
            let name = body["name"].as_str()?;
            let shape = shapes.iter().find(|shape| shape["name"] == name)?;
            Some((name.to_string(), shape["step_text"].as_str()?.to_string()))
        })
        .collect();
    found.filter(|found| !found.is_empty())
}

/// What `run --results` printed: one entry for each command.
fn results(printed: &[u8]) -> Option<Vec<Value>> {
    match serde_json::from_slice(printed).ok()? {
        Value::Array(rows) => Some(rows),
        Value::Object(mut fields) => match fields.remove("results")? {
            Value::Array(rows) => Some(rows),
            _ => None,
        },
        _ => None,
    }
}

/// Which finished body belongs to which built one: the nearest in place and size, each taken once.
/// None when there aren't as many of one as of the other.
fn pairs(bodies: &[Value], finished: &[String]) -> Option<Vec<(String, String)>> {
    let is_finished = |body: &Value| {
        finished
            .iter()
            .any(|name| body["name"].as_str() == Some(name))
    };
    let (mut wanted, built): (Vec<&Value>, Vec<&Value>) =
        bodies.iter().partition(|body| is_finished(body));
    if built.is_empty() || built.len() != wanted.len() {
        return None;
    }
    let far = |a: &Value, b: &Value| -> Option<f64> {
        let mut sum = 0.0;
        for k in 0..3 {
            let step = a["center_of_mass"][k].as_f64()? - b["center_of_mass"][k].as_f64()?;
            sum += step * step;
        }
        let size = a["volume_mm3"].as_f64()? - b["volume_mm3"].as_f64()?;
        Some(sum.sqrt() + size.abs().cbrt())
    };
    let mut found = Vec::new();
    for body in built {
        let mut best: Option<(usize, f64)> = None;
        for (at, other) in wanted.iter().enumerate() {
            let off = far(body, other)?;
            if best.map_or(true, |(_, least)| off < least) {
                best = Some((at, off));
            }
        }
        let other = wanted.remove(best?.0);
        found.push((
            body["name"].as_str()?.to_string(),
            other["name"].as_str()?.to_string(),
        ));
    }
    Some(found)
}

/// Why this comparison of two bodies says that they differ. None when they are the same.
fn judged(compared: &Value) -> Option<String> {
    let most = ["a_to_b", "b_to_a"]
        .iter()
        .map(|way| compared["deviation"][way]["max_mm"].as_f64())
        .try_fold(0.0_f64, |most, one| Some(most.max(one?)));
    let sure = compared["warnings"].as_array().map_or(true, Vec::is_empty);
    match most {
        Some(most) if most > APART_MM => Some(format!(
            "its surface is up to {most:.3} mm away from Fusion's"
        )),
        Some(_) if sure && compared["identical"] == json!(true) => None,
        _ => Some(NOT_COMPARED.to_string()),
    }
}

const NOT_COMPARED: &str = "SolidCraft couldn't lay it over Fusion's finished shape";

const NOTHING_TO_COMPARE: &str = "its finished shape isn't stored, so nothing was compared";

fn run(cli: &Path, folder: &Path, cache: &Path, args: &[&str]) -> Option<Vec<u8>> {
    let mut command = Command::new(cli);
    command.args(args).current_dir(folder);
    command.env(crate::validate::IMPORT_CACHE, cache);
    match runs::output(&mut command).ok()? {
        Ran::Done(output) if output.status.success() => Some(output.stdout),
        _ => None,
    }
}

/// Why the part that `script` builds isn't the finished shape of `document`. None when it is.
pub fn differs(script: &Path, document: &Value, cli: &Path) -> Option<String> {
    compared(script, document, cli).unwrap_or_else(|| Some(NOT_COMPARED.to_string()))
}

fn compared(script: &Path, document: &Value, cli: &Path) -> Option<Option<String>> {
    // Said apart, so that a count shows how often a right try is lost only for this.
    let Some(shapes) = finished(document) else {
        return Some(Some(NOTHING_TO_COMPARE.to_string()));
    };
    let folder = script.parent()?;
    let cache = Folder::new("cache").ok()?;
    let write = |name: &str, commands: &[Value]| {
        std::fs::write(
            folder.join(name),
            json!({ "commands": commands }).to_string(),
        )
        .ok()
    };
    let mut commands = crate::validate::building_commands(script);
    let steps = commands.len();
    for (at, (_, text)) in shapes.iter().enumerate() {
        let file = format!("finished-{at}.step");
        std::fs::write(folder.join(&file), text).ok()?;
        commands.push(json!({"command": "file.insert_step",
            "params": {"path": file, "name": format!("__finished{at}"), "flatten": true}}));
    }
    write("overlay.json", &commands)?;
    let run = |args: &[&str]| run(cli, folder, cache.path(), args);
    let made = results(&run(&[
        "run",
        "overlay.json",
        "--results",
        "--quiet",
        "--save",
        "overlay.sc",
    ])?)?;
    let names: Vec<String> = made
        .get(steps..)?
        .iter()
        .flat_map(|row| row["created_bodies"].as_array().into_iter().flatten())
        .filter_map(|name| name.as_str().map(str::to_string))
        .collect();
    run(&["eval", "overlay.sc", "--json-out", "eval.json", "--quiet"])?;
    let eval = std::fs::read_to_string(folder.join("eval.json")).ok()?;
    let eval: Value = serde_json::from_str(&eval).ok()?;
    // An open body has no volume: a surface body is compared by its area and box.
    let solids: Vec<Value> = eval["bodies"]
        .as_array()?
        .iter()
        .filter(|body| body["volume_mm3"].is_number())
        .cloned()
        .collect();
    let Some(pairs) = pairs(&solids, &names) else {
        return Some(Some("it has another number of bodies".to_string()));
    };
    let asked: Vec<Value> = pairs
        .iter()
        .map(|(built, finished)| {
            json!({"command": "inspect.compare", "params": {"a": built, "b": finished,
            "tolerance": APART_MM, "measure_regions": false}})
        })
        .collect();
    write("compare.json", &asked)?;
    let told = results(&run(&[
        "run",
        "compare.json",
        "--in",
        "overlay.sc",
        "--results",
        "--quiet",
    ])?)?;
    if told.len() != pairs.len() {
        return None;
    }
    Some(told.iter().find_map(judged))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn body(name: &str, x: f64, volume: f64) -> Value {
        json!({"name": name, "center_of_mass": [x, 0.0, 0.0], "volume_mm3": volume})
    }

    #[test]
    fn each_built_body_gets_the_finished_one_in_its_place() {
        let bodies = [
            body("A", 0.0, 10.0),
            body("B", 50.0, 10.0),
            body("C", 0.0, 900.0),
            body("F1", 0.01, 900.0),
            body("F2", 0.0, 10.0),
            body("F3", 50.0, 10.1),
        ];
        let names = ["F1", "F2", "F3"].map(str::to_string);
        let found = pairs(&bodies, &names).unwrap();
        let want = [("A", "F2"), ("B", "F3"), ("C", "F1")];
        assert_eq!(found, want.map(|(a, b)| (a.to_string(), b.to_string())));
        assert!(pairs(&bodies[1..], &names).is_none());
        assert!(pairs(&bodies[3..], &names).is_none());
    }

    #[test]
    fn a_surface_that_is_away_or_not_compared_is_named() {
        let told = |there: f64, back: f64, identical: bool, warnings: Value| {
            judged(
                &json!({"identical": identical, "warnings": warnings, "deviation":
                {"a_to_b": {"max_mm": there}, "b_to_a": {"max_mm": back}}}),
            )
        };
        assert_eq!(told(0.0007, 0.0, true, json!([])), None);
        assert_eq!(
            told(0.0, 0.117, false, json!([])).unwrap(),
            "its surface is up to 0.117 mm away from Fusion's"
        );
        assert!(told(0.5, 0.0, false, json!([])).is_some());
        for unsure in [
            told(0.0, 0.0, true, json!(["2 of its faces do not mesh"])),
            told(0.0, 0.0, false, json!([])),
            judged(&json!({"identical": true})),
        ] {
            assert_eq!(unsure.unwrap(), NOT_COMPARED);
        }
    }

    #[test]
    fn the_finished_shape_is_the_stored_one() {
        let shape = |id: &str, text: &str| {
            json!({"id": id, "kind": "base_step", "step_bodies": [
            {"name": "Lid", "step_text": text}, {"name": "Sheet", "step_text": "surface"}]})
        };
        let mut part = json!({"bodies": [{"name": "Lid"}], "timeline": [shape("start", "early"),
            {"id": "t2", "kind": "fillet"}], "stored": shape("stored", "end")});
        let lid = |text: &str| Some(vec![("Lid".to_string(), text.to_string())]);
        assert_eq!(finished(&part), lid("end"));
        // It can name a body of the first row that has the same text.
        part["stored"]["step_bodies"][0] =
            json!({"name": "Lid", "same_as": {"row": "start", "body": "Lid"}});
        assert_eq!(finished(&part), lid("early"));
        // Without one, a row that has steps behind it isn't the finished shape.
        part.as_object_mut().unwrap().remove("stored");
        assert_eq!(finished(&part), None);
        part["timeline"] = json!([shape("stored1", "all")]);
        assert_eq!(finished(&part), lid("all"));
        part["bodies"] = json!([{"name": "Lid"}, {"name": "Pin"}]);
        assert_eq!(finished(&part), None);
        // That is a reason of its own.
        let missing = Path::new("/no/such/solidcraft-cli");
        assert_eq!(
            differs(Path::new("/no/such/part.json"), &part, missing).as_deref(),
            Some(NOTHING_TO_COMPARE)
        );
    }

    /// Needs SolidCraft: set SOLIDCRAFT_CLI to a solidcraft-cli binary.
    #[test]
    fn a_hole_that_is_missing_or_beside_its_place_is_seen() {
        let Ok(cli) = std::env::var("SOLIDCRAFT_CLI") else {
            eprintln!("SOLIDCRAFT_CLI is not set; skipping");
            return;
        };
        let cli = Path::new(&cli);
        let folder = Folder::new("overlay").unwrap();
        // Two holes in a plate. Moving both apart by the same way keeps volume, area, center, and box.
        let plate = |holes: &[f64]| {
            let mut commands = vec![
                json!({"command": "solid.box", "params": {"length": 40, "width": 25,
                "height": 1, "center": [0, 0, 0.5], "operation": "new", "body_name": "Plate"}}),
            ];
            commands.extend(holes.iter().map(|x| {
                json!({"command": "solid.box", "params": {"length": 1,
                "width": 1, "height": 1, "center": [x, 0, 0.5], "operation": "cut"}})
            }));
            commands
        };
        let script = folder.path().join("part.json");
        let write = |holes: &[f64]| {
            std::fs::write(&script, json!({"commands": plate(holes)}).to_string()).unwrap()
        };
        write(&[-10.0, 10.0]);
        let made = Command::new(cli)
            .args(["run", "part.json", "--out", "plate.step"])
            .current_dir(folder.path())
            .output()
            .unwrap();
        assert!(made.status.success(), "{made:?}");
        let text = std::fs::read_to_string(folder.path().join("plate.step")).unwrap();
        let part = json!({"bodies": [{"name": "Plate"}], "timeline": [{"id": "stored1",
            "kind": "base_step", "step_bodies": [{"name": "Plate", "step_text": text}]}]});
        assert_eq!(differs(&script, &part, cli), None);
        for (holes, away) in [
            (vec![-10.1, 10.1], "0.100 mm"),
            (vec![-10.0], "0.500 mm"),
            (vec![], "0.500 mm"),
        ] {
            write(&holes);
            let why = differs(&script, &part, cli).expect("the holes differ");
            assert!(why.contains(away), "{holes:?}: {why}");
        }
    }
}
