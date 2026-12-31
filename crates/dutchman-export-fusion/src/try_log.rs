//! Durable outcomes for readings. Pending records are always explicit, never missing outcomes.
use serde_json::{json, Value};

pub fn records(part: &Value) -> Vec<Value> {
    part["tries"].as_array().cloned().unwrap_or_default()
}

pub fn finish(record: &mut Value, outcome: &str, reason: &str) {
    record["outcome"] = json!(outcome);
    record["reason"] = json!(if outcome != "kept" && reason.is_empty() {
        "it gave no reason"
    } else {
        reason
    });
    record["pending"] = json!(false);
}

pub fn merge(part: &mut Value, incoming: Vec<Value>) {
    let mut all = records(part);
    for record in incoming {
        match all.iter_mut().find(|known| known["id"] == record["id"]) {
            Some(known) => *known = record,
            None => all.push(record),
        }
    }
    if !all.is_empty() {
        part["tries"] = json!(all);
    }
}

pub fn reason(lost: &Value) -> String {
    let refused = lost["refused"].as_array().map_or(&[][..], Vec::as_slice);
    let step = refused.iter().find(|step| step["name"].is_string());
    let step = step.or(refused.last()).unwrap_or(lost);
    let why = step["why"].as_str().unwrap_or("it gave no reason");
    match step["name"].as_str() {
        Some(name) => format!("SolidCraft refused {name}: {why}"),
        None => why.to_string(),
    }
}

/// A legacy trial has names but no ledger. Give it records before any path can remove it.
pub fn prepare(part: &mut Value) {
    if part.get("trial").is_none() {
        return;
    }
    let previous = part["trial"]["try_ids"]
        .as_array()
        .cloned()
        .unwrap_or_default();
    let names = part["trial"]["tries"]
        .as_array()
        .cloned()
        .unwrap_or_default();
    let mut all = records(part);
    let mut ids = Vec::new();
    for step in names {
        if let Some(record) = all.iter().find(|record| {
            previous.contains(&record["id"])
                && record["step"] == step
                && record["pending"] == json!(true)
        }) {
            ids.push(record["id"].clone());
            continue;
        }
        let id = format!("legacy{}", all.len() + 1);
        all.push(
            json!({"id": id, "part": "part", "step": step, "tried": "most likely reading",
            "outcome": "not reached", "reason": "no SolidCraft to check with", "pending": true}),
        );
        ids.push(json!(id));
    }
    part["tries"] = json!(all);
    part["trial"]["try_ids"] = json!(ids);
}

pub fn collect(model: &Value) -> Vec<Value> {
    solidcraft_emit::parts(model)
        .into_iter()
        .flat_map(|(key, part)| {
            records(part).into_iter().map(move |mut record| {
                record["part"] = json!(key);
                if let Some(fields) = record.as_object_mut() {
                    fields.remove("pending");
                }
                record
            })
        })
        .collect()
}

/// Preserve attempted readings before the add-in falls back to plain emission.
pub fn save_failure(
    path: &std::path::Path,
    model: &Value,
    versions: &crate::versions::Versions,
    why: &str,
) -> Result<(), String> {
    let mut model = model.clone();
    versions.abort_tries(&mut model, why);
    let keys: Vec<String> = solidcraft_emit::parts(&model)
        .into_iter()
        .map(|(key, _)| key.into())
        .collect();
    for key in keys {
        if let Some(part) = crate::document_mut(&mut model, &key) {
            let mut all = records(part);
            for record in &mut all {
                record["part"] = json!(key);
                if record["pending"] == json!(true) {
                    finish(record, "not reached", why);
                } else if record["outcome"] == "kept" {
                    finish(record, "refused", why);
                }
            }
            merge(part, all);
        }
    }
    let tries = collect(&model);
    if tries.is_empty() {
        return Ok(());
    }
    model["check"] = json!({"compared": false, "wrong_bodies": [], "extra_bodies": [],
        "editable_steps": 0, "fixed_steps": 0, "fell_back": [], "trials": [], "tries": tries});
    let staged = path.with_extension("json.tries-tmp");
    std::fs::write(&staged, model.to_string())
        .and_then(|()| std::fs::rename(&staged, path))
        .map_err(|why| format!("cannot save try outcomes: {why}"))
}

/// Trials proved alone still have to survive the delivered version of the part.
pub fn complete(
    model: &mut Value,
    emitted: &solidcraft_emit::Emitted,
    report: &Value,
    versions: &crate::versions::Versions,
) {
    let keys: Vec<String> = solidcraft_emit::parts(model)
        .into_iter()
        .map(|(key, _)| key.into())
        .collect();
    for key in keys {
        let wrong = report["parts"]
            .as_array()
            .is_some_and(|parts| parts.iter().any(|part| part == &key));
        let stored = emitted.stored.iter().find(|part| part.key == key);
        let Some(part) = crate::document_mut(model, &key) else {
            continue;
        };
        let mut all = records(part);
        for record in &mut all {
            record["part"] = json!(key);
            let removed = record["tried"] == "most likely reading"
                && !part["timeline"].as_array().is_some_and(|rows| {
                    rows.iter()
                        .any(|row| row["name"] == record["step"] && crate::versions::is_step(row))
                });
            if record["pending"] == json!(true) {
                let why = if report["compared"] != json!(true) {
                    crate::last_problem(report)
                } else {
                    stored.map_or(
                        if record["tried"] == "most likely reading" {
                            "the part comes as finished shape for another reason"
                        } else {
                            "a newer reading took its place or the version limit was reached"
                        },
                        |part| part.reason.as_str(),
                    )
                };
                finish(
                    record,
                    "not reached",
                    if why.is_empty() {
                        "no SolidCraft to check with"
                    } else {
                        why
                    },
                );
            } else if record["outcome"] == "kept"
                && (removed || stored.is_some() || wrong || report["compared"] != json!(true))
            {
                let fallback = versions.fell_back(&key).map(|lost| reason(&lost));
                let why = fallback.as_deref().unwrap_or_else(|| {
                    stored.map_or_else(|| crate::last_problem(report), |part| part.reason.as_str())
                });
                let outcome = if report["compared"] != json!(true) {
                    "not reached"
                } else {
                    "refused"
                };
                finish(
                    record,
                    outcome,
                    if why.is_empty() {
                        "the delivered part could not be confirmed"
                    } else {
                        why
                    },
                );
            }
        }
        merge(part, all);
    }
}

pub fn summaries(model: &Value) -> Vec<String> {
    solidcraft_emit::parts(model)
        .into_iter()
        .filter_map(|(_, part)| {
            let all = records(part);
            if all.is_empty() {
                return None;
            }
            let counts: Vec<String> = ["kept", "refused", "not reached"]
                .into_iter()
                .filter_map(|outcome| {
                    let count = all
                        .iter()
                        .filter(|record| record["outcome"] == outcome)
                        .count();
                    (count > 0).then(|| format!("{count} {outcome}"))
                })
                .collect();
            let mut reasons = Vec::new();
            for record in &all {
                if record["outcome"] != "kept" {
                    let reason = format!(
                        "{}: {}",
                        record["step"].as_str().unwrap_or("?"),
                        record["reason"].as_str().unwrap_or("?")
                    );
                    if !reasons.contains(&reason) {
                        reasons.push(reason);
                    }
                }
            }
            let detail = if reasons.is_empty() {
                String::new()
            } else {
                format!(" ({})", reasons.join("; "))
            };
            let noun = if all.len() == 1 { "try" } else { "tries" };
            Some(format!(
                "{}: {} {noun}: {}{detail}",
                solidcraft_emit::part_name(part),
                all.len(),
                counts.join(", ")
            ))
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_proved_reading_must_survive_in_the_delivered_part() {
        let emitted = solidcraft_emit::emit(
            &json!({"schema": "dutchman-export.model/1", "parameters": [], "timeline": []}),
        )
        .unwrap();
        for (timeline, compared, expected) in [
            (json!([{"kind": "fillet", "name": "Round1"}]), true, "kept"),
            (json!([]), true, "refused"),
            (
                json!([{"kind": "fillet", "name": "Round1"}]),
                false,
                "not reached",
            ),
        ] {
            let mut model = json!({"source": {"document": "Block"}, "timeline": timeline,
                "tries": [{"id": "read1", "part": "part", "step": "Round1", "tried": "most likely reading", "pending": false, "outcome": "kept", "reason": ""}]});
            complete(
                &mut model,
                &emitted,
                &json!({"compared": compared, "problems": ["volume is 5, not 4 (25% off)"]}),
                &crate::versions::Versions::default(),
            );
            let records = collect(&model);
            assert_eq!(records.len(), 1);
            assert_eq!(records[0]["outcome"], expected);
            assert!(expected == "kept" || !records[0]["reason"].as_str().unwrap().is_empty());
            assert_eq!(summaries(&model).len(), 1);
        }
    }
    #[test]
    fn an_export_error_saves_the_ledger_before_plain_emission() {
        let folder = crate::runs::Folder::new("try-log").unwrap();
        let path = folder.path().join("model.json");
        let model = json!({"timeline": [], "tries": [{"id": "read1", "part": "part", "step": "Round1",
            "tried": "most likely reading", "outcome": "not reached", "pending": true,
            "reason": "no SolidCraft to check with"}]});
        save_failure(
            &path,
            &model,
            &crate::versions::Versions::default(),
            "ValueError: no point",
        )
        .unwrap();
        let saved: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
        assert_eq!(saved["check"]["tries"].as_array().unwrap().len(), 1);
        assert_eq!(saved["check"]["tries"][0]["outcome"], "not reached");
        assert_eq!(saved["check"]["tries"][0]["reason"], "ValueError: no point");
    }
}
