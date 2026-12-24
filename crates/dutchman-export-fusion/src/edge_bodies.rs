//! Names the body of fillets, chamfers, face offsets, and holes in an assembly script.
//!
//! Every part is built where it was designed and moved afterwards, so two parts can stand
//! at the same place while they are built. A picked edge point then lies on edges of both,
//! and SolidCraft asks for the body. For a hole it doesn't ask: it drills the first body. A face
//! offset takes the face nearest to the point, on any body.
//! Where the body has no single known name, the finished parts wait far away instead.

use serde_json::{json, Value};

/// Where finished parts wait, in millimeters along X, while a later part is built.
const AWAY: f64 = 1_000_000.0;

/// Name the body in the fillets, chamfers, face offsets, and holes of each part that has a
/// single body with a known name. A feature that can make a second body, or rename one, ends that for
/// the rest of the part. A script for a single part stays as it is.
///
/// `single` lists the components that end with one body. Only their holes and face offsets get
/// a name: a cut can split a part, and the old name then stands for one half. A hole in the
/// other half would silently be left out, and a face offset there would stop the build.
///
/// Where a body isn't known and an earlier part could stand at the same place, the earlier
/// parts are built out of the way. They get their places when the last part is finished.
pub fn name(commands: &mut Vec<Value>, single: &[String]) {
    // `None` until the first component: a single part's script creates none.
    let mut part: Option<Part> = None;
    // Whether an earlier part has a body that a feature could pick by mistake.
    let mut others = false;
    let mut bodies = false;
    let mut last_unknown = None;
    for (index, command) in commands.iter_mut().enumerate() {
        let kind = command["command"].as_str().unwrap_or("").to_string();
        if kind == "component.create" {
            let component = command["params"]["name"].as_str();
            part = Some(Part {
                single: single.iter().any(|name| Some(name.as_str()) == component),
                ..Part::default()
            });
            others = bodies;
        } else if let Some(part) = &mut part {
            part.read(&kind, command);
            let body = match kind.as_str() {
                "solid.hole" => "targets",
                "solid.fillet" | "solid.chamfer" | "solid.offset_face" => "body",
                _ => "",
            };
            if others && !body.is_empty() && command["params"].get(body).is_none() {
                last_unknown = Some(index);
            }
        }
        bodies |= makes_a_body(&kind);
    }
    if let Some(index) = last_unknown {
        build_apart(commands, index);
    }
}

/// Keep every part placed before `last` far away until all parts are built.
///
/// The places are set right after the assembly becomes active: joints need them, and the
/// positions of the commands before that, which the add-in uses to hide parts, stay the same.
fn build_apart(commands: &mut Vec<Value>, last: usize) {
    let active = commands.iter().enumerate().position(|(index, command)| {
        index > last
            && command["command"] == "component.activate"
            && command["params"]["component"] == "root"
    });
    let Some(active) = active else { return };
    let mut places = Vec::new();
    for command in &mut commands[..last] {
        if command["command"] == "occurrence.move" {
            places.push(command.clone());
            command["params"]["to_matrix"] =
                json!([1.0, 0.0, 0.0, AWAY, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0]);
        }
    }
    commands.splice(active + 1..active + 1, places);
}

/// Whether a command can put a body into the design.
fn makes_a_body(kind: &str) -> bool {
    ["solid.", "sheet.", "surface.", "file."]
        .iter()
        .any(|group| kind.starts_with(group))
}

#[derive(Default)]
struct Part {
    body: Option<String>,
    uncertain: bool,
    single: bool,
}

impl Part {
    fn read(&mut self, kind: &str, command: &mut Value) {
        match kind {
            "solid.offset_face" => {
                let known =
                    self.single && !self.uncertain && command["params"].get("body").is_none();
                if let Some(body) = self.body.as_ref().filter(|_| known) {
                    command["params"]["body"] = json!(body);
                }
            }
            "solid.fillet" | "solid.chamfer" => {
                let named = command["params"].get("body").is_some();
                if let Some(body) = self.body.as_ref().filter(|_| !self.uncertain && !named) {
                    command["params"]["body"] = json!(body);
                }
            }
            // `solid.hole` takes a `body` too, but ignores it.
            "solid.hole" => {
                let known =
                    self.single && !self.uncertain && command["params"].get("targets").is_none();
                if let Some(body) = self.body.as_ref().filter(|_| known) {
                    command["params"]["targets"] = json!([body]);
                }
            }
            "solid.shell" | "solid.draft" | "solid.thread" | "solid.scale"
            | "sheet.manage_rules" => {}
            "solid.extrude" | "solid.revolve" | "solid.sweep" | "solid.loft" => {
                let operation = command["params"]["operation"].as_str().unwrap_or("new");
                if operation != "join" && operation != "cut" {
                    let body = command["params"]["body_name"].as_str();
                    if operation != "new" || self.body.is_some() || body.is_none() {
                        self.uncertain = true;
                    }
                    self.body = body.map(str::to_string);
                }
            }
            _ => {
                if [
                    "solid.",
                    "sheet.",
                    "surface.",
                    "face.",
                    "file.",
                    "body.",
                    "component.",
                ]
                .iter()
                .any(|group| kind.starts_with(group))
                {
                    self.uncertain = true;
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn create(name: &str) -> Value {
        json!({"command": "component.create", "params": {"name": name}})
    }

    fn extrude(body: Option<&str>) -> Value {
        let mut command = json!({"command": "solid.extrude", "params": {"operation": "new"}});
        if let Some(body) = body {
            command["params"]["body_name"] = json!(body);
        }
        command
    }

    fn fillet() -> Value {
        json!({"command": "solid.fillet", "params": {"edges": [[0.0, 0.0, 5.0]]}})
    }

    fn fillet_bodies(mut commands: Vec<Value>) -> Vec<Value> {
        name(&mut commands, &[]);
        commands
            .iter()
            .filter(|c| c["command"] == "solid.fillet")
            .map(|c| c["params"]["body"].clone())
            .collect()
    }

    #[test]
    fn each_part_names_its_own_body() {
        let script = vec![
            create("first"),
            extrude(Some("Body1 (first)")),
            fillet(),
            create("second"),
            extrude(Some("Body1 (second)")),
            fillet(),
        ];
        assert_eq!(fillet_bodies(script), ["Body1 (first)", "Body1 (second)"]);
    }

    #[test]
    fn an_unknown_or_second_body_is_not_guessed() {
        for extrudes in [
            vec![extrude(None)],
            vec![extrude(Some("Body1")), extrude(Some("Body2"))],
            vec![
                extrude(Some("Body1")),
                json!({"command": "solid.split", "params": {}}),
            ],
        ] {
            let mut script = vec![create("part")];
            script.extend(extrudes);
            script.push(fillet());
            assert_eq!(fillet_bodies(script), [Value::Null]);
        }
    }

    #[test]
    fn a_single_part_stays_as_it_is() {
        let script = vec![extrude(Some("Body1")), fillet()];
        assert_eq!(fillet_bodies(script), [Value::Null]);
        let mut script = vec![extrude(Some("Body1")), hole()];
        name(&mut script, &both());
        assert_eq!(script[1], hole());
    }

    fn both() -> [String; 2] {
        ["first".into(), "second".into()]
    }

    fn hole() -> Value {
        json!({"command": "solid.hole", "params": {"name": "Hole1", "diameter": 6.0}})
    }

    #[test]
    fn each_hole_drills_its_own_part() {
        let mut script = vec![
            create("first"),
            extrude(Some("Body1 (first)")),
            create("second"),
            extrude(Some("Body1 (second)")),
            hole(),
        ];
        name(&mut script, &both());
        assert_eq!(script[4]["params"]["targets"], json!(["Body1 (second)"]));
        // SolidCraft accepts `body` here and drills the wrong part all the same.
        assert!(script[4]["params"].get("body").is_none());
    }

    fn offset() -> Value {
        json!({"command": "solid.offset_face", "params": {"faces": [[5.0, 5.0, 10.0]], "distance": 2.0}})
    }

    #[test]
    fn each_face_offset_stays_on_its_own_part() {
        let mut script = vec![
            create("first"),
            extrude(Some("Body1 (first)")),
            offset(),
            create("second"),
            extrude(Some("Body1 (second)")),
            offset(),
        ];
        // The first part ends with several bodies, so the name could stand for the wrong one.
        name(&mut script, &["second".into()]);
        assert!(script[2]["params"].get("body").is_none());
        assert_eq!(script[5]["params"]["body"], json!("Body1 (second)"));
        name(&mut script, &both());
        assert_eq!(script[2]["params"]["body"], json!("Body1 (first)"));
    }

    #[test]
    fn a_part_that_a_cut_split_gets_no_guess() {
        // A slot leaves two halves. The first body's name stands for only one of them, and
        // SolidCraft leaves out a hole that isn't in the named body, without a word.
        let slot = json!({"command": "solid.extrude", "params": {"operation": "cut"}});
        let mut script = vec![
            create("first"),
            extrude(Some("Body1 (first)")),
            create("second"),
            extrude(Some("Body1 (second)")),
            slot,
            hole(),
        ];
        name(&mut script, &["first".into()]);
        assert_eq!(script[5], hole());
        // The same cut without a split: the part still ends with one body.
        name(&mut script, &both());
        assert_eq!(script[5]["params"]["targets"], json!(["Body1 (second)"]));
    }

    fn place(occurrence: &str, x: f64) -> Value {
        json!({"command": "occurrence.move", "params": {
            "occurrence": occurrence, "move_grounded": true,
            "to_matrix": [1.0, 0.0, 0.0, x, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0]}})
    }

    fn assembly(feature: Value) -> Vec<Value> {
        vec![
            create("first"),
            extrude(Some("Body1 (first)")),
            place("first:1", 5.0),
            create("second"),
            extrude(Some("Body1 (second)")),
            extrude(Some("Body2 (second)")),
            feature,
            place("second:1", 80.0),
            json!({"command": "component.activate", "params": {"component": "root"}}),
            json!({"command": "joint.create", "params": {}}),
        ]
    }

    #[test]
    fn a_feature_on_an_unknown_body_is_built_away_from_other_parts() {
        for feature in [hole(), fillet(), offset()] {
            let before = assembly(feature);
            let mut script = before.clone();
            name(&mut script, &both());
            // The first part waits far away, and gets its place before the joint.
            assert_eq!(script[2], place("first:1", AWAY));
            assert_eq!(script[9], place("first:1", 5.0));
            script.remove(9);
            script[2] = before[2].clone();
            assert_eq!(script, before);
        }
    }

    #[test]
    fn parts_stay_in_place_when_every_body_is_known() {
        let mut script = assembly(hole());
        script.remove(5);
        let places = |script: &[Value]| -> Vec<Value> {
            let moves = script.iter().filter(|c| c["command"] == "occurrence.move");
            moves.cloned().collect()
        };
        let before = places(&script);
        name(&mut script, &both());
        assert_eq!(places(&script), before);
        // Nothing else stands there while the first part is built.
        let mut script = vec![
            create("first"),
            extrude(Some("Body1")),
            extrude(Some("Body2")),
            hole(),
            place("first:1", 5.0),
        ];
        let before = script.clone();
        name(&mut script, &[]);
        assert_eq!(script, before);
    }
}
