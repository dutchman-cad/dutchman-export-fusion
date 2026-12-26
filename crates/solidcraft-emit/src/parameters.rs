//! The names that the parameters of an assembly have in its script.
//!
//! SolidCraft has one list of parameters for the whole design, and each part of the model brings the
//! full list of the design it was made in. So parts of one design share its parameters, and linked
//! designs can have different ones with the same name. Which is which is worked out here once, from the
//! whole model. A part then has the same names in the whole design, alone, and in all its versions.

use super::sketch_relations::is_given_name;
use super::{arr_of, num_of, part_name, str_of, RESERVED_NAMES};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap, HashSet};

/// By document key, the name in the script for each name that the part's own design uses.
pub type ParameterNames = BTreeMap<String, BTreeMap<String, String>>;

/// A document's key for its row of [`ParameterNames`]. Names that a model states there are used as they
/// are. Set it on a changed copy of a model, so that the names stay those of the model itself.
const PARAMETER_NAMES: &str = "parameter_names";

/// How far apart two values of a parameter may be, as a share of them.
const SAME: f64 = 1e-9;
/// How far a sketch dimension may be from its parameter, in millimeters or degrees.
const SAME_SIZE: f64 = 1e-6;
/// The most characters of a design's name that go into a parameter's.
const LONGEST: usize = 40;

/// What a parameter is, apart from its name.
struct Row<'a> {
    /// The kind, expression, unit, and quantity.
    texts: [&'a str; 4],
    value: Option<f64>,
}

impl PartialEq for Row<'_> {
    fn eq(&self, other: &Self) -> bool {
        let same_value = match (self.value, other.value) {
            (Some(a), Some(b)) => (a - b).abs() <= SAME * a.abs().max(b.abs()),
            (a, b) => a.is_none() && b.is_none(),
        };
        self.texts == other.texts && same_value
    }
}

/// A parameter and all that it depends on, by their names. Two parameters of one design with one name
/// are the same when these are.
type Meaning<'a> = BTreeMap<&'a str, Row<'a>>;

/// Which design a part was made in.
#[derive(Clone, Copy, PartialEq)]
enum Origin<'a> {
    /// The open design.
    Open,
    /// A linked design, by its name.
    Linked(&'a str),
    /// A file of its own, as each part of Inventor is, by its document key.
    Own(&'a str),
}

impl<'a> Origin<'a> {
    fn of(key: &'a str, document: &'a Value) -> Self {
        let source = &document["source"];
        if str_of(source, "app") != Some("fusion") {
            return Origin::Own(key);
        }
        match str_of(source, "design") {
            Some(name) => Origin::Linked(name),
            None if source["linked"] == true => Origin::Own(key),
            None => Origin::Open,
        }
    }
}

/// The parts of one design that bring the same list of parameters.
struct Design<'a> {
    origin: Origin<'a>,
    parameters: &'a [Value],
    rows: HashMap<&'a str, &'a Value>,
    /// What the names became, once a part of the design was reached.
    names: Option<BTreeMap<String, String>>,
}

/// The words of an expression, without the numbers in front of them.
fn words(expression: &str) -> impl Iterator<Item = &str> {
    expression
        .split(|c: char| !(c.is_alphanumeric() || c == '_'))
        .map(|word| word.trim_start_matches(|c: char| c.is_ascii_digit()))
        .filter(|word| !word.is_empty())
}

impl<'a> Design<'a> {
    fn new(origin: Origin<'a>, parameters: &'a [Value]) -> Self {
        Design {
            origin,
            parameters,
            rows: parameters
                .iter()
                .filter_map(|p| Some((str_of(p, "name")?, p)))
                .collect(),
            names: None,
        }
    }

    fn meaning(&self, name: &'a str) -> Meaning<'a> {
        let mut found = Meaning::new();
        let mut open = vec![name];
        while let Some(name) = open.pop() {
            let Some(&parameter) = self.rows.get(name) else {
                continue;
            };
            if found.contains_key(name) {
                continue;
            }
            let text = |key: &str| str_of(parameter, key).unwrap_or("").trim();
            let expression = text("expression");
            found.insert(
                name,
                Row {
                    texts: [text("kind"), expression, text("unit"), text("quantity")],
                    value: num_of(parameter, "value"),
                },
            );
            open.extend(words(expression).filter(|word| self.rows.contains_key(word)));
        }
        found
    }
}

/// A parameter that has its name in the script. One without a meaning belongs to a single part.
struct Named<'a> {
    origin: Origin<'a>,
    meaning: Option<Meaning<'a>>,
    written: String,
}

/// The names given so far.
struct Given<'a> {
    /// The parameters by the name that their own design uses.
    known: HashMap<&'a str, Vec<Named<'a>>>,
    /// In lower case, what no new name may be.
    taken: HashSet<String>,
}

impl<'a> Given<'a> {
    fn name(
        &mut self,
        name: &'a str,
        origin: Origin<'a>,
        meaning: Option<Meaning<'a>>,
        design: &str,
    ) -> String {
        let known = self.known.entry(name).or_default();
        let same = known
            .iter()
            .find(|other| meaning.is_some() && other.origin == origin && other.meaning == meaning);
        if let Some(same) = same {
            return same.written.clone();
        }
        // SolidCraft calls the dimensions of sketches d1, d2, and so on, and the sketches of other
        // parts can come before this parameter.
        let numbered = name
            .strip_prefix('d')
            .is_some_and(|rest| !rest.is_empty() && rest.chars().all(|c| c.is_ascii_digit()));
        let mut written = name.to_string();
        if numbered || !known.is_empty() {
            let base = format!("{name}_{design}");
            written.clone_from(&base);
            let mut number = 1;
            while !self.taken.insert(written.to_lowercase()) {
                number += 1;
                written = format!("{base}_{number}");
            }
        }
        known.push(Named {
            origin,
            meaning,
            written: written.clone(),
        });
        written
    }
}

/// The name of the design that a part was made in, as the end of a parameter's name.
fn design_suffix(model: &Value, document: &Value) -> String {
    let source = &document["source"];
    // The add-in names the design of a linked part. The others were made in the open one. In Inventor
    // each part is a file of its own.
    let open = str_of(&model["source"], "document")
        .filter(|_| str_of(source, "app") == Some("fusion") && source["linked"] != true);
    let name = str_of(source, "design")
        .or(open)
        .filter(|name| !name.trim().is_empty())
        .unwrap_or_else(|| part_name(document))
        .trim();
    // Fusion adds the version to the name: "Bracket v3".
    let name = match name.rsplit_once(" v") {
        Some((stem, version)) if version.chars().all(|c| c.is_ascii_digit()) => stem,
        _ => name,
    };
    let name = match name.rsplit_once('.') {
        Some((stem, end)) if end.eq_ignore_ascii_case("ipt") => stem,
        _ => name,
    };
    let words: Vec<&str> = name
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|word| !word.is_empty())
        .collect();
    let suffix: String = words.join("_").chars().take(LONGEST).collect();
    if suffix.is_empty() {
        "design".to_string()
    } else {
        suffix
    }
}

/// The keys of the placed parts, in the order in which the script writes them.
fn placed<'a>(items: &'a [Value], depth: usize, keys: &mut Vec<&'a str>) {
    if depth > 60 {
        return;
    }
    for item in items {
        if item["suppressed"].as_bool() == Some(true) {
            continue;
        }
        match item["document"].as_str() {
            Some(key) if !keys.contains(&key) => keys.push(key),
            Some(_) => {}
            None => placed(arr_of(item, "children"), depth + 1, keys),
        }
    }
}

/// The sketch dimensions in `timeline` whose parameter has a name of its own.
fn named_dimensions<'a>(timeline: &'a [Value], found: &mut Vec<(&'a str, &'a Value)>) {
    for item in timeline {
        for sketch in std::iter::once(item).chain(arr_of(item, "sketches")) {
            found.extend(
                arr_of(sketch, "relations")
                    .iter()
                    .filter(|row| row["driven"] != true)
                    .filter_map(|row| Some((str_of(row, "parameter")?, row)))
                    .filter(|(name, _)| is_given_name(name)),
            );
        }
        for way in arr_of(item, "other_ways") {
            named_dimensions(arr_of(way, "steps"), found);
        }
    }
}

/// The dimensions with a named parameter in all versions of a part.
fn dimensions_of(document: &Value) -> Vec<(&str, &Value)> {
    let mut found = Vec::new();
    named_dimensions(arr_of(document, "timeline"), &mut found);
    let other = &document["other"];
    let one = std::slice::from_ref(other);
    for version in other.as_array().map_or(one, Vec::as_slice) {
        named_dimensions(arr_of(version, "timeline"), &mut found);
    }
    found
}

/// Whether a dimension has the size that the design's list states for its parameter.
fn has_listed_size(dimension: &Value, parameter: &Value) -> bool {
    let turns = str_of(dimension, "type") == Some("angle");
    let quantity = if turns { "angle" } else { "length" };
    let size = num_of(dimension, "value").unwrap_or(0.0).abs();
    str_of(parameter, "quantity") == Some(quantity)
        && num_of(parameter, "value").is_some_and(|value| (value - size).abs() <= SAME_SIZE)
}

/// The names of the parameters of every part of an assembly. None for a single part, which keeps its
/// own names.
///
/// Parameters are the same when they come from one design and their name, expression, and unit are
/// equal, and so is everything they depend on. Equal parameters of two designs stay two, because
/// changing one of them never changed the other. The first one with a name keeps it. Another one gets
/// the name of its design as well.
pub fn parameter_names(model: &Value) -> ParameterNames {
    let Some(assembly) = model.get("assembly") else {
        return ParameterNames::new();
    };
    let documents = &assembly["documents"];
    let stated: ParameterNames = documents
        .as_object()
        .into_iter()
        .flatten()
        .filter_map(|(key, document)| {
            let names = document.get(PARAMETER_NAMES)?.as_object()?;
            let names = names
                .iter()
                .filter_map(|(name, written)| Some((name.clone(), written.as_str()?.to_string())))
                .collect();
            Some((key.clone(), names))
        })
        .collect();
    if !stated.is_empty() {
        return stated;
    }

    let mut keys = Vec::new();
    placed(arr_of(assembly, "occurrences"), 0, &mut keys);
    let mut designs: Vec<Design> = Vec::new();
    let mut parts = Vec::new();
    for key in keys {
        let Some(document) = documents.get(key) else {
            continue;
        };
        let parameters = arr_of(document, "parameters");
        let origin = Origin::of(key, document);
        let known = designs
            .iter()
            .position(|design| design.origin == origin && design.parameters == parameters);
        let at = known.unwrap_or(designs.len());
        if known.is_none() {
            designs.push(Design::new(origin, parameters));
        }
        parts.push((key, document, at, dimensions_of(document)));
    }
    let listed = designs
        .iter()
        .flat_map(|design| design.rows.keys().copied());
    let drawn = parts
        .iter()
        .flat_map(|(_, _, _, dimensions)| dimensions.iter().map(|(name, _)| *name));
    let mut given = Given {
        known: HashMap::new(),
        taken: listed
            .chain(drawn)
            .chain(RESERVED_NAMES)
            .map(str::to_lowercase)
            .collect(),
    };

    let mut result = ParameterNames::new();
    for (key, document, at, dimensions) in parts {
        let suffix = design_suffix(model, document);
        let design = &mut designs[at];
        let origin = design.origin;
        let mut names = design.names.take().unwrap_or_else(|| {
            design
                .parameters
                .iter()
                .filter(|p| str_of(p, "kind") == Some("user"))
                .filter_map(|p| str_of(p, "name"))
                .map(|name| {
                    let written = given.name(name, origin, Some(design.meaning(name)), &suffix);
                    (name.to_string(), written)
                })
                .collect()
        });
        // A sketch brings the named parameters of its dimensions along. One that the design doesn't
        // list, or lists with another size, can't be told to be another part's.
        let mut shared: BTreeMap<&str, bool> = BTreeMap::new();
        for (name, dimension) in dimensions {
            let parameter = design.rows.get(name).copied();
            if parameter.is_some_and(|p| str_of(p, "kind") == Some("user")) {
                continue;
            }
            *shared.entry(name).or_insert(true) &=
                parameter.is_some_and(|p| has_listed_size(dimension, p));
        }
        let mut own = Vec::new();
        for (name, shared) in shared {
            if !shared {
                own.push((name.to_string(), given.name(name, origin, None, &suffix)));
            } else if !names.contains_key(name) {
                let written = given.name(name, origin, Some(design.meaning(name)), &suffix);
                names.insert(name.to_string(), written);
            }
        }
        design.names = Some(names.clone());
        names.extend(own);
        result.insert(key.to_string(), names);
    }
    result
}

/// A part's note about a parameter, with the name that it has in the script. None for another note.
pub(super) fn shared_note(note: &str, names: &BTreeMap<String, String>) -> Option<String> {
    let (name, said) = note.strip_prefix("parameter ")?.split_once(": ")?;
    // One that is left out has no name in the script.
    let written = names
        .get(name)
        .filter(|_| said.ends_with("used its value"))
        .map_or(name, String::as_str);
    Some(format!("parameter {written}: {said}"))
}

/// `model` with these names for its parameters, whatever its parts have become.
pub fn with_parameter_names(mut model: Value, names: &ParameterNames) -> Value {
    let mut documents = model
        .get_mut("assembly")
        .and_then(|assembly| assembly.get_mut("documents"));
    for (key, names) in names {
        let document = documents
            .as_deref_mut()
            .and_then(|documents| documents.get_mut(key.as_str()))
            .and_then(Value::as_object_mut);
        if let Some(document) = document {
            document.insert(PARAMETER_NAMES.into(), json!(names));
        }
    }
    model
}

#[cfg(test)]
mod tests {
    use super::*;

    fn length(name: &str, kind: &str, expression: &str, value: f64) -> Value {
        json!({"name": name, "kind": kind, "expression": expression, "unit": "mm",
            "quantity": "length", "value": value})
    }

    fn part(design: &str, parameters: Vec<Value>, timeline: Value) -> Value {
        json!({"source": {"app": "fusion", "document": "Part", "design": design},
            "parameters": parameters, "timeline": timeline})
    }

    /// A sketch with one dimension, whose parameter is `name`.
    fn sketch(name: &str, value: f64) -> Value {
        json!({"kind": "sketch", "relations": [
            {"type": "distance", "refs": [], "value": value, "parameter": name}]})
    }

    /// The names in each part of an assembly, whose parts stand in this order.
    fn names(parts: &[Value]) -> Vec<BTreeMap<String, String>> {
        let documents: serde_json::Map<String, Value> = parts
            .iter()
            .enumerate()
            // The keys are in another order than the places.
            .map(|(at, part)| (format!("c{}", 9 - at), part.clone()))
            .collect();
        let places: Vec<Value> = (0..parts.len())
            .map(|at| json!({"name": "Part", "document": format!("c{}", 9 - at)}))
            .collect();
        let model = json!({"source": {"document": "Top v4"},
            "assembly": {"documents": documents, "occurrences": [{"name": "Group", "children": places}]}});
        parameter_names(&model).into_values().rev().collect()
    }

    #[test]
    fn a_difference_one_level_down_makes_another_parameter() {
        let list = |depth: &str, value: f64| {
            vec![
                length("wall", "user", "rim * 2", 8.0),
                length("rim", "user", "4 mm", 4.0),
                length("depth", "user", "d1 / 2", 5.0),
                length("d1", "model", depth, value),
            ]
        };
        let found = names(&[
            part("Top", list("10 mm", 10.0), json!([])),
            part("Lid v3", list("5 mm * 2", 10.0), json!([])),
            part("Lid v3", list("5 mm * 2", 10.0), json!([])),
        ]);
        assert_eq!(found[0]["depth"], "depth");
        // Both parts of the linked design use one set. Nothing is shared with the other design.
        for part in &found[1..] {
            assert_eq!(part["depth"], "depth_Lid");
            assert_eq!(part["wall"], "wall_Lid");
            assert_eq!(part["rim"], "rim_Lid");
        }
        // In one design, only what uses the other dimension is another parameter.
        let found = names(&[
            part("Top", list("10 mm", 10.0), json!([])),
            part("Top", list("5 mm * 2", 10.0), json!([])),
        ]);
        assert_eq!(found[1]["depth"], "depth_Top");
        assert_eq!(found[1]["wall"], "wall");
        assert_eq!(found[1]["rim"], "rim");
        // Dimensions that nobody named are never written.
        assert!(!found[0].contains_key("d1"));
    }

    #[test]
    fn equal_parameters_of_two_designs_stay_two() {
        let list = || vec![length("L", "user", "40 mm", 40.0)];
        let from = |source: Value| json!({"source": source, "parameters": list(), "timeline": []});
        let written = |parts: &[Value]| -> Vec<String> {
            names(parts).iter().map(|part| part["L"].clone()).collect()
        };
        // Two linked designs, one of them with two parts, beside the open design.
        assert_eq!(
            written(&[
                from(json!({"app": "fusion", "document": "Plate"})),
                part("Lid v3", list(), json!([])),
                part("Box v1", list(), json!([])),
                part("Lid v3", list(), json!([])),
                from(json!({"app": "fusion", "document": "Rail"})),
            ]),
            ["L", "L_Lid", "L_Box", "L_Lid", "L"]
        );
        // Each part of Inventor is a file with a list of its own.
        let ipt = |name: &str| from(json!({"app": "inventor", "document": name}));
        assert_eq!(
            written(&[ipt("Plate.ipt"), ipt("Rail.ipt")]),
            ["L", "L_Rail"]
        );
        // One file that is placed twice has one parameter.
        let twice = json!({"source": {"app": "inventor", "document": "Top.iam"}, "assembly": {
            "documents": {"c1": ipt("Plate.ipt")},
            "occurrences": [{"document": "c1"}, {"document": "c1"}]}});
        let found = parameter_names(&twice);
        assert_eq!((found.len(), found["c1"]["L"].as_str()), (1, "L"));
    }

    #[test]
    fn a_new_name_is_readable_and_free() {
        let wall = |value: f64| vec![length("wall", "user", &format!("{value} mm"), value)];
        let mut first = wall(1.0);
        first.push(length("wall_Lid_plate", "user", "9 mm", 9.0));
        let found = names(&[
            part("Top", first, json!([])),
            part("Lid - plate v12", wall(2.0), json!([])),
            part("Lid plate.ipt", wall(3.0), json!([])),
            part("\u{76d6}", wall(4.0), json!([])),
        ]);
        let walls: Vec<&str> = found.iter().map(|part| part["wall"].as_str()).collect();
        assert_eq!(
            walls,
            [
                "wall",
                "wall_Lid_plate_2",
                "wall_Lid_plate_3",
                "wall_design"
            ]
        );
    }

    #[test]
    fn a_name_that_sketch_dimensions_get_by_themselves_is_never_plain() {
        let found = names(&[part(
            "Top",
            vec![length("d5", "user", "9 mm", 9.0)],
            json!([]),
        )]);
        assert_eq!(found[0]["d5"], "d5_Top");
    }

    #[test]
    fn a_named_dimension_is_shared_only_where_the_design_lists_it() {
        let list = || vec![length("Span", "model", "30 mm", 30.0)];
        let found = names(&[
            part("Top", list(), json!([sketch("Span", 30.0)])),
            part("Top", list(), json!([sketch("Span", 30.0)])),
            // Another size than the list says, and no list at all.
            part("Top", list(), json!([sketch("Span", 31.0)])),
            part("Lid", vec![], json!([sketch("Span", 30.0)])),
        ]);
        let spans: Vec<&str> = found.iter().map(|part| part["Span"].as_str()).collect();
        assert_eq!(spans, ["Span", "Span", "Span_Top", "Span_Lid"]);
    }

    #[test]
    fn a_part_has_one_set_of_names_in_all_its_versions() {
        let list = vec![length("Span", "model", "30 mm", 30.0)];
        let mut part = part("Top", list, json!([]));
        part["other"] = json!({"timeline": [sketch("Span", 30.0)]});
        assert_eq!(names(&[part])[0]["Span"], "Span");
    }

    #[test]
    fn names_that_are_stated_stay_whatever_the_parts_become() {
        let two = |value: f64| vec![length("wall", "user", &format!("{value} mm"), value)];
        let model = json!({"source": {"document": "Top"}, "assembly": {
            "documents": {"a": part("Top", two(1.0), json!([])), "b": part("Lid", two(2.0), json!([]))},
            "occurrences": [{"document": "a"}, {"document": "b"}]}});
        let known = parameter_names(&model);
        assert_eq!(known["b"]["wall"], "wall_Lid");
        let mut alone = model.clone();
        alone["assembly"]["documents"]["a"] = json!({});
        assert_eq!(parameter_names(&alone)["b"]["wall"], "wall");
        assert_eq!(
            parameter_names(&with_parameter_names(alone, &known))["b"]["wall"],
            "wall_Lid"
        );
        // A single part keeps its own names.
        assert!(parameter_names(&part("Top", two(1.0), json!([]))).is_empty());
    }
}
