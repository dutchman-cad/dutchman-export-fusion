//! Names the body of fillets, chamfers, and holes in an assembly script.
//!
//! Every part is built where it was designed and moved afterwards, so two parts can stand
//! at the same place while they are built. A picked edge point then lies on edges of both,
//! and SolidCraft asks for the body. For a hole it doesn't ask: it drills the first body.

use serde_json::{json, Value};

/// Name the body in the fillets, chamfers, and holes of each part that has a single body
/// with a known name. A feature that can make a second body, or rename one, ends that for
/// the rest of the part. A script for a single part stays as it is.
///
/// `single` lists the components that end with one body. Only their holes get a name: a cut
/// can split a part, and the old name then stands for one half. A hole in the other half
/// would silently be left out.
///
/// Returns a warning for each hole whose body isn't known, unless it is in the first part
/// that has one: nothing else stands there yet.
pub fn name(commands: &mut [Value], single: &[String]) -> Vec<String> {
    // `None` until the first component: a single part's script creates none.
    let mut part: Option<Part> = None;
    let mut warnings = Vec::new();
    // Whether an earlier part has a body that a hole could drill by mistake.
    let mut others = false;
    let mut bodies = false;
    for command in commands {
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
            if kind == "solid.hole" && others && command["params"].get("targets").is_none() {
                let name = command["params"]["name"].as_str().unwrap_or("?");
                warnings.push(format!(
                    "hole {name}: its body has no single known name, so SolidCraft can drill another part that stands at the same place; check this hole"
                ));
            }
        }
        bodies |= makes_a_body(&kind);
    }
    warnings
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
            "solid.shell" | "solid.draft" | "solid.thread" | "solid.offset_face"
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
        assert!(name(&mut script, &both()).is_empty());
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
        assert!(name(&mut script, &both()).is_empty());
        assert_eq!(script[4]["params"]["targets"], json!(["Body1 (second)"]));
        // SolidCraft accepts `body` here and drills the wrong part all the same.
        assert!(script[4]["params"].get("body").is_none());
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
        let warnings = name(&mut script, &["first".into()]);
        assert_eq!(warnings.len(), 1);
        assert_eq!(script[5], hole());
        // The same cut without a split: the part still ends with one body.
        assert!(name(&mut script, &both()).is_empty());
        assert_eq!(script[5]["params"]["targets"], json!(["Body1 (second)"]));
    }

    #[test]
    fn a_hole_that_could_drill_another_part_is_named() {
        let part = |name| vec![create(name), extrude(Some("Body1")), extrude(Some("Body2"))];
        // Nothing else stands there while the first part is built.
        let mut script = part("first");
        script.push(hole());
        assert!(name(&mut script, &both()).is_empty());
        script.extend(part("second"));
        script.push(hole());
        let warnings = name(&mut script, &both());
        assert_eq!(warnings.len(), 1);
        assert!(warnings[0].starts_with("hole Hole1: "), "{warnings:?}");
        assert!(script
            .iter()
            .all(|command| command["params"].get("targets").is_none()));
    }
}
