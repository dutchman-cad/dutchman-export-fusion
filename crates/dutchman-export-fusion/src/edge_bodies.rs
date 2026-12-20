//! Names the body of fillets and chamfers in an assembly script.
//!
//! Every part is built where it was designed and moved afterwards, so a picked edge point
//! can lie on edges of two parts, and SolidCraft then asks for the body.

use serde_json::{json, Value};

/// Add `body` to the fillets and chamfers of each part that has a single body with a
/// known name. A feature that can make a second body, or rename one, ends that for the
/// rest of the part. A script for a single part stays as it is.
pub fn name(commands: &mut [Value]) {
    // `None` until the first component: a single part's script creates none.
    let mut part: Option<Part> = None;
    for command in commands {
        let kind = command["command"].as_str().unwrap_or("").to_string();
        if kind == "component.create" {
            part = Some(Part::default());
        } else if let Some(part) = &mut part {
            part.read(&kind, command);
        }
    }
}

#[derive(Default)]
struct Part {
    body: Option<String>,
    uncertain: bool,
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
            "solid.hole" | "solid.shell" | "solid.draft" | "solid.thread" | "solid.offset_face"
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
        name(&mut commands);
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
    }
}
