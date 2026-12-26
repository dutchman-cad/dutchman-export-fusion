//! Names the body of fillets, chamfers, holes, and the steps that pick faces in an assembly script.
//!
//! Every part is built where it was designed and moved afterwards, so two parts can stand
//! at the same place while they are built. A picked edge point then lies on edges of both,
//! and SolidCraft asks for the body. For a hole it doesn't ask: it drills the first body. The steps in
//! [`PICKS_FACES`] take the first body with a face at the point, and only a warning says so. A flange or
//! a hem on an edge takes the first sheet without a word, and so does an extrude that ends at a face: it
//! has no way to name the body at all.
//! Where the body has no single known name, the finished parts wait far away instead.

use serde_json::{json, Value};

/// Where finished parts wait, in millimeters along X, while a later part is built.
const AWAY: f64 = 1_000_000.0;

/// The commands that pick faces by a point and take the `body` they are on.
const PICKS_FACES: [&str; 6] = [
    "solid.offset_face",
    "solid.transform_face",
    "solid.shell",
    "solid.draft",
    "solid.split_face",
    "face.delete",
];

/// Whether a command that picks faces says already which bodies they are on.
fn states_body(command: &Value) -> bool {
    let params = &command["params"];
    params.get("body").is_some() || params.get("face_bodies").is_some()
}

/// Whether a command bends sheet metal at picked edges. A flange that starts a sheet picks none.
fn picks_sheet_edges(kind: &str, command: &Value) -> bool {
    kind == "sheet.hem" || kind == "sheet.flange" && command["params"].get("edges").is_some()
}

/// Whether a command picks a face by a point and has no field for its body: the object that an extrude,
/// a revolve, or a hole ends at, and the face of an emboss.
fn picks_nameless(kind: &str, command: &Value) -> bool {
    kind.starts_with("solid.") && command["params"]["to"].is_array()
        || kind == "solid.emboss" && command["params"]["face"].is_array()
}

/// Name the body in the fillets, chamfers, face steps, and holes of each part that has a
/// single body with a known name. A feature that can make a second body, or rename one, ends that for
/// the rest of the part. A script for a single part stays as it is.
///
/// `single` lists the components that end with one body. Only their holes and face steps get
/// a name: a cut can split a part, and the old name then stands for one half. A hole in the
/// other half would silently be left out, and a face step there would stop the build.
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
            let unknown = match kind.as_str() {
                "solid.hole" => command["params"].get("targets").is_none(),
                "solid.fillet" | "solid.chamfer" => command["params"].get("body").is_none(),
                kind if PICKS_FACES.contains(&kind) => !states_body(command),
                kind => picks_sheet_edges(kind, command) && !states_body(command),
            };
            if others && (unknown || picks_nameless(&kind, command)) {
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
        let bends = picks_sheet_edges(kind, command);
        if bends || PICKS_FACES.contains(&kind) {
            let known = self.single && !self.uncertain && !states_body(command);
            if let Some(body) = self.body.as_ref().filter(|_| known) {
                command["params"]["body"] = json!(body);
            }
        }
        match kind {
            "solid.offset_face" => {}
            "sheet.flange" | "sheet.hem" if bends => {}
            "sheet.flange" => {
                let body = command["params"]["body_name"].as_str();
                self.uncertain |= self.body.is_some() || body.is_none();
                self.body = body.map(str::to_string);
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
    fn each_step_that_picks_faces_stays_on_its_own_part() {
        for kind in PICKS_FACES {
            let step = json!({"command": kind, "params": {"faces": [[5.0, 5.0, 10.0]]}});
            let mut script = vec![
                create("first"),
                extrude(Some("Body1 (first)")),
                create("second"),
                extrude(Some("Body1 (second)")),
                step.clone(),
            ];
            name(&mut script, &both());
            assert_eq!(script[4]["params"]["body"], json!("Body1 (second)"));
            // The body isn't known here, so the first part waits far away.
            let mut script = assembly(step);
            name(&mut script, &both());
            assert_eq!(script[2], place("first:1", AWAY));
        }
        for step in [
            json!({"command": "solid.extrude", "params": {"operation": "join", "to": [5.0, 5.0, 10.0]}}),
            json!({"command": "solid.emboss", "params": {"face": [5.0, 5.0, 10.0]}}),
        ] {
            // No field names the body, so the other part goes also when this one's body is known.
            let mut script = assembly(step);
            script.remove(5);
            name(&mut script, &both());
            assert_eq!(script[2], place("first:1", AWAY));
        }
        // One that says it for each face is left alone.
        let named = json!({"command": "solid.split_face", "params": {
            "faces": [[5.0, 5.0, 10.0]], "face_bodies": ["Body2 (second)"]}});
        let mut script = assembly(named.clone());
        name(&mut script, &both());
        assert_eq!(script[2], place("first:1", 5.0));
        assert_eq!(script[6], named);
    }

    #[test]
    fn a_flange_stays_on_its_own_sheet() {
        let sheet = |body: &str| json!({"command": "sheet.flange", "params": {"type": "base", "body_name": body}});
        let bend = |kind: &str| json!({"command": kind, "params": {"edges": [[30.0, 10.0, 0.0]]}});
        let mut script = vec![
            create("first"),
            sheet("Body1 (first)"),
            create("second"),
            sheet("Body1 (second)"),
            bend("sheet.flange"),
            bend("sheet.hem"),
        ];
        let before = script.clone();
        name(&mut script, &both());
        assert_eq!(script[..4], before[..4]);
        for at in [4, 5] {
            assert_eq!(script[at]["params"]["body"], json!("Body1 (second)"));
        }
        // With a second body in the part, the first part waits far away.
        let mut script = assembly(bend("sheet.flange"));
        name(&mut script, &both());
        assert_eq!(script[2], place("first:1", AWAY));
        assert!(script[6]["params"].get("body").is_none());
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
