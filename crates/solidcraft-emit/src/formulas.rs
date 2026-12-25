//! Writes a step's size as a formula of the exported parameters, so that it follows them in SolidCraft.
//!
//! The model states a size as a number and, under `formulas`, as the text that Fusion has for it. The
//! text is only used when it is certain to mean the same in SolidCraft: it is calculated here with the
//! parameters that the script adds, in SolidCraft's way, and must give the number that the command
//! already has. Otherwise the number stays, and one note for the part says how many did.

use super::{arr_of, num_of, str_of, SHARED_NAMES};
use serde_json::{json, Value};
use std::collections::{BTreeSet, HashMap};

/// How far a formula may be from the size, as a share of it.
const SAME: f64 = 1e-9;
/// The longest formula that is written, and how deep one may go through dimensions of other steps.
const LONGEST: usize = 1000;
const DEEPEST: usize = 12;

/// The parameters of a command that hold a size, by which [`places`] and the dimensions of sketches
/// write a formula. A text there is never the name of a sketch, step, or body.
pub(super) const SIZES: &[&str] = &[
    "angle",
    "angle2",
    "cb_depth",
    "cb_diameter",
    "count",
    "count1",
    "count2",
    "cs_angle",
    "cs_diameter",
    "depth",
    "diameter",
    "distance",
    "distance2",
    "edge_radii",
    "extent1",
    "extent2",
    "factor",
    "factors",
    "height",
    "length",
    "offset",
    "pitch",
    "radius",
    "radius2",
    "revolutions",
    "scale",
    "section_size",
    "spacing",
    "spacing1",
    "spacing2",
    "start",
    "start_angle",
    "start_offset",
    "taper",
    "taper2",
    "thickness",
    "tip_angle",
    "to_offset",
    "tolerance",
    "twist",
    "value",
];

const DEGREE: f64 = std::f64::consts::PI / 180.0;

/// A formula that can be written: the size's path in the model, where it goes in the commands, and its text.
type Linked<'a> = (&'a str, Vec<(usize, String)>, String);

/// A value in millimeters and radians, with the powers of length and angle in it.
#[derive(Clone, Copy, Debug, PartialEq)]
struct Quantity {
    value: f64,
    length: i32,
    angle: i32,
}

/// What a size is measured in: millimeters, degrees, or nothing.
#[derive(Clone, Copy, Debug, PartialEq)]
enum Measure {
    Length,
    Angle,
    Number,
}

impl Quantity {
    fn new(value: f64, length: i32, angle: i32) -> Self {
        Quantity {
            value,
            length,
            angle,
        }
    }

    fn number(value: f64) -> Self {
        Self::new(value, 0, 0)
    }

    fn is_number(&self) -> bool {
        self.length == 0 && self.angle == 0
    }

    /// The number in the model's units, or `None` when this is no such measure.
    fn as_measure(&self, measure: Measure) -> Option<f64> {
        match (measure, self.length, self.angle) {
            (Measure::Length, 1, 0) | (Measure::Number, 0, 0) => Some(self.value),
            (Measure::Angle, 0, 1) => Some(self.value / DEGREE),
            _ => None,
        }
    }
}

fn near(a: f64, b: f64) -> bool {
    (a - b).abs() <= SAME * a.abs().max(b.abs())
}

/// The size of a unit in millimeters or radians.
fn unit(name: &str) -> Option<Quantity> {
    let length = |value| Some(Quantity::new(value, 1, 0));
    match name {
        "um" => length(0.001),
        "mm" => length(1.0),
        "cm" => length(10.0),
        "m" => length(1000.0),
        "mil" => length(0.0254),
        "in" => length(25.4),
        "ft" => length(304.8),
        "yd" => length(914.4),
        "deg" => Some(Quantity::new(DEGREE, 0, 1)),
        "rad" => Some(Quantity::new(1.0, 0, 1)),
        _ => None,
    }
}

fn is_unit(name: &str) -> bool {
    SHARED_NAMES.contains(&name) && unit(name).is_some()
}

fn is_function(name: &str) -> bool {
    SHARED_NAMES.contains(&name) && !is_unit(name) && name != "PI"
}

#[derive(Clone, Debug, PartialEq)]
enum Token {
    Number(f64),
    Name(String),
    Sign(char),
}

/// The tokens of a text, each with where it is. `None` for anything that isn't surely read the same way.
fn tokens(text: &str) -> Option<Vec<(Token, std::ops::Range<usize>)>> {
    let bytes = text.as_bytes();
    let digit = |i: usize| bytes.get(i).is_some_and(u8::is_ascii_digit);
    let mut out: Vec<(Token, std::ops::Range<usize>)> = Vec::new();
    let mut at = 0;
    while let Some(c) = text[at..].chars().next() {
        let start = at;
        if c.is_whitespace() {
            at += c.len_utf8();
            continue;
        }
        let token = if c.is_ascii_digit() || c == '.' {
            while digit(at) || bytes.get(at) == Some(&b'.') {
                at += 1;
            }
            // An exponent, but not the start of a name: "1e3", not "2em".
            if matches!(bytes.get(at), Some(b'e' | b'E')) {
                let signed = matches!(bytes.get(at + 1), Some(b'+' | b'-'));
                let first = at + if signed { 2 } else { 1 };
                if digit(first) {
                    at = first;
                    while digit(at) {
                        at += 1;
                    }
                }
            }
            Token::Number(text[start..at].parse().ok()?)
        } else if c.is_alphabetic() || c == '_' {
            let rest = &text[start..];
            let end = rest
                .find(|c: char| !(c.is_alphanumeric() || c == '_'))
                .unwrap_or(rest.len());
            at += end;
            if text[at..].starts_with('.') {
                return None; // SolidCraft reads this as one name, or as a sketch point
            }
            Token::Name(rest[..end].to_string())
        } else if "+-*/^()".contains(c) {
            at += 1;
            Token::Sign(c)
        } else {
            return None;
        };
        out.push((token, start..at));
    }
    // SolidCraft takes "1/2 in" as half an inch, and another program may divide by two inches.
    let split = out.windows(4).any(|w| {
        matches!(w[0].0, Token::Number(_))
            && w[1].0 == Token::Sign('/')
            && matches!(w[2].0, Token::Number(_))
            && matches!(&w[3].0, Token::Name(name) if unit(name).is_some())
    });
    (!split).then_some(out)
}

/// Calculates a text. `bare` is what a plain number next to a length or an angle is worth. Without it,
/// such a number is refused, because its meaning depends on the units of the design.
struct Reader<'a> {
    tokens: Vec<Token>,
    at: usize,
    depth: usize,
    bare: Option<(f64, f64)>,
    values: &'a HashMap<String, Quantity>,
}

fn calculate(
    text: &str,
    values: &HashMap<String, Quantity>,
    bare: Option<(f64, f64)>,
) -> Option<Quantity> {
    let mut reader = Reader {
        tokens: tokens(text)?.into_iter().map(|(token, _)| token).collect(),
        at: 0,
        depth: 0,
        bare,
        values,
    };
    let found = reader.sum()?;
    (reader.at == reader.tokens.len() && found.value.is_finite()).then_some(found)
}

impl Reader<'_> {
    fn sign(&self) -> Option<char> {
        match self.tokens.get(self.at) {
            Some(Token::Sign(c)) => Some(*c),
            _ => None,
        }
    }

    fn take(&mut self, sign: char) -> bool {
        let found = self.sign() == Some(sign);
        self.at += usize::from(found);
        found
    }

    fn sum(&mut self) -> Option<Quantity> {
        self.depth += 1;
        if self.depth > 40 {
            return None;
        }
        let mut total = self.product()?;
        while let Some(c @ ('+' | '-')) = self.sign() {
            self.at += 1;
            let mut next = self.product()?;
            if c == '-' {
                next.value = -next.value;
            }
            total = self.add(total, next)?;
        }
        self.depth -= 1;
        Some(total)
    }

    fn add(&self, a: Quantity, b: Quantity) -> Option<Quantity> {
        let like = if a.is_number() { b } else { a };
        let a = self.like(a, like)?;
        let b = self.like(b, like)?;
        Some(Quantity {
            value: a.value + b.value,
            ..like
        })
    }

    /// `a` as a quantity that can be added to `like`.
    fn like(&self, a: Quantity, like: Quantity) -> Option<Quantity> {
        if (a.length, a.angle) == (like.length, like.angle) {
            return Some(a);
        }
        if !a.is_number() {
            return None;
        }
        let scale = match (like.length, like.angle, self.bare) {
            _ if a.value == 0.0 => 1.0,
            (1, 0, Some((length, _))) => length,
            (0, 1, Some((_, angle))) => angle,
            _ => return None,
        };
        Some(Quantity {
            value: a.value * scale,
            ..like
        })
    }

    fn product(&mut self) -> Option<Quantity> {
        let mut total = self.signed()?;
        while let Some(c @ ('*' | '/')) = self.sign() {
            self.at += 1;
            let next = self.signed()?;
            total = if c == '*' {
                Quantity::new(
                    total.value * next.value,
                    total.length + next.length,
                    total.angle + next.angle,
                )
            } else if next.value == 0.0 {
                return None;
            } else {
                Quantity::new(
                    total.value / next.value,
                    total.length - next.length,
                    total.angle - next.angle,
                )
            };
        }
        // A factor written without a sign, as "2 width", isn't used: only some programs take it.
        match self.tokens.get(self.at) {
            None | Some(Token::Sign('+' | '-' | ')')) => Some(total),
            _ => None,
        }
    }

    fn signed(&mut self) -> Option<Quantity> {
        let mut turned = false;
        while let Some(c @ ('+' | '-')) = self.sign() {
            self.at += 1;
            turned ^= c == '-';
        }
        let mut found = self.power()?;
        if turned {
            found.value = -found.value;
        }
        Some(found)
    }

    fn power(&mut self) -> Option<Quantity> {
        let base = self.atom()?;
        if !self.take('^') {
            return Some(base);
        }
        let turned = self.take('-');
        let Some(Token::Number(size)) = self.tokens.get(self.at) else {
            return None;
        };
        let size = *size;
        self.at += 1;
        // Whole powers only. In "a^2^3" programs differ in which one comes first.
        if size.fract() != 0.0 || size >= 16.0 || self.sign() == Some('^') {
            return None;
        }
        let power = if turned { -(size as i32) } else { size as i32 };
        Some(Quantity::new(
            base.value.powi(power),
            base.length * power,
            base.angle * power,
        ))
    }

    fn atom(&mut self) -> Option<Quantity> {
        let token = self.tokens.get(self.at)?.clone();
        self.at += 1;
        match token {
            Token::Number(value) => {
                let Some(Token::Name(name)) = self.tokens.get(self.at) else {
                    return Some(Quantity::number(value));
                };
                let size = unit(name)?;
                self.at += 1;
                // "3 mm^2" is three square millimeters in SolidCraft.
                (self.sign() != Some('^')).then_some(Quantity {
                    value: value * size.value,
                    ..size
                })
            }
            Token::Sign('(') => {
                let inner = self.sum()?;
                self.take(')').then_some(inner)
            }
            Token::Sign(_) => None,
            Token::Name(name) if self.take('(') => {
                let inner = self.sum()?;
                if !self.take(')') {
                    return None;
                }
                self.call(&name, inner)
            }
            Token::Name(name) if name == "PI" => Some(Quantity::number(std::f64::consts::PI)),
            Token::Name(name) => self.values.get(&name).copied(),
        }
    }

    fn call(&self, name: &str, a: Quantity) -> Option<Quantity> {
        // SolidCraft gives exactly 0 at a full turn, and the machine's sine a rest of 1e-16.
        let turned = |f: fn(f64) -> f64| {
            let angle = match (a.length, a.angle, self.bare) {
                (0, 1, _) => a.value,
                (0, 0, Some((_, angle))) => a.value * angle,
                _ => return None,
            };
            let value = f(angle);
            Some(Quantity::number(if value.abs() < 1e-15 {
                0.0
            } else {
                value
            }))
        };
        // A length would be rounded in the units of the design.
        let rounded = |f: fn(f64) -> f64| {
            let whole = a.value.round();
            let noise = (a.value - whole).abs() <= 4.0 * f64::EPSILON * whole.abs();
            a.is_number()
                .then(|| Quantity::number(if noise { whole } else { f(a.value) }))
        };
        match name {
            "sin" => turned(f64::sin),
            "cos" => turned(f64::cos),
            "tan" => turned(f64::tan),
            "floor" => rounded(f64::floor),
            "ceil" => rounded(f64::ceil),
            "abs" => Some(Quantity {
                value: a.value.abs(),
                ..a
            }),
            "exp" => a.is_number().then(|| Quantity::number(a.value.exp())),
            "sqrt" => (a.value >= 0.0 && a.length % 2 == 0 && a.angle % 2 == 0)
                .then(|| Quantity::new(a.value.sqrt(), a.length / 2, a.angle / 2)),
            _ => None,
        }
    }
}

/// The value of each parameter that a script adds, as SolidCraft works it out.
fn parameter_values(commands: &[Value]) -> HashMap<String, Quantity> {
    let mut values = HashMap::new();
    for command in commands
        .iter()
        .filter(|command| command["command"] == "parameters.add")
    {
        let params = &command["params"];
        let (Some(name), Some(text)) = (str_of(params, "name"), str_of(params, "expression"))
        else {
            continue;
        };
        let stated = str_of(params, "unit");
        let own = match stated {
            // Without a unit it is a length in millimeters, unless its expression says something else.
            None => Quantity::new(1.0, 1, 0),
            Some("") => Quantity::number(1.0),
            Some(name) => match unit(name) {
                Some(size) => size,
                None => continue,
            },
        };
        let bare = (
            if own.length == 1 { own.value } else { 1.0 },
            if own.angle == 1 { own.value } else { DEGREE },
        );
        let Some(found) = calculate(text, &values, Some(bare)) else {
            continue;
        };
        let same = (found.length, found.angle) == (own.length, own.angle);
        let value = if same || (stated.is_none() && !found.is_number()) {
            found
        } else if found.is_number() {
            Quantity {
                value: found.value * own.value,
                ..own
            }
        } else {
            continue;
        };
        values.insert(name.to_string(), value);
    }
    values
}

/// Whether a value is the one that the model states for a parameter.
fn is_stated(parameter: &Value, value: Quantity) -> bool {
    let measure = match str_of(parameter, "quantity") {
        Some("length") => Measure::Length,
        Some("angle") => Measure::Angle,
        _ => Measure::Number,
    };
    let found = value.as_measure(measure);
    matches!((found, num_of(parameter, "value")), (Some(a), Some(b)) if near(a, b))
}

/// The command and the parameters of it that a size of a step goes to, and what it is measured in.
fn places(item: &Value, path: &str) -> Option<(Measure, String, Vec<String>)> {
    use Measure::{Angle, Length, Number};
    let kind = str_of(item, "kind")?;
    let key = path.strip_prefix("parameters.").unwrap_or(path);
    let (measure, command, name) = match (kind, key) {
        ("sketch", "plane.offset_mm") => (Length, "sketch.create", "offset"),
        ("extrude" | "surface_extrude", _) => {
            let (measure, name) = match key {
                "extent.distance_mm" => (Length, "distance"),
                "extent.distance2_mm" => (Length, "distance2"),
                "extent.to_offset" => (Length, "to_offset"),
                "start_offset_mm" => (Length, "start_offset"),
                "thin.thickness_mm" => (Length, "thickness"),
                "taper_deg" => (Angle, "taper"),
                "taper2_deg" => (Angle, "taper2"),
                _ => return None,
            };
            let command = if kind == "extrude" {
                "solid.extrude"
            } else {
                "surface.extrude"
            };
            (measure, command, name)
        }
        ("revolve", "angle_deg") => (Angle, "solid.revolve", "angle"),
        ("revolve", "angle2_deg") => (Angle, "solid.revolve", "angle2"),
        ("surface_revolve", "angle_deg") => (Angle, "surface.revolve", "angle"),
        ("surface_revolve", "angle2_deg") => (Angle, "surface.revolve", "angle2"),
        ("sweep", "twist_deg") => (Angle, "solid.sweep", "twist"),
        ("sweep", "end_scale") => (Number, "solid.sweep", "scale"),
        ("fillet", "radius2_mm") => (Length, "solid.fillet", "radius2"),
        ("fillet", _) => return fillet_places(item, key),
        ("chamfer", "distance_mm") => (Length, "solid.chamfer", "distance"),
        ("chamfer", "distance2_mm") => (Length, "solid.chamfer", "distance2"),
        ("chamfer", "angle_deg") => (Angle, "solid.chamfer", "angle"),
        ("hole", "diameter_mm") => (Length, "solid.hole", "diameter"),
        ("hole", "extent.distance_mm") => (Length, "solid.hole", "depth"),
        ("hole", "tip_angle_deg") => (Angle, "solid.hole", "tip_angle"),
        ("hole", "counterbore_diameter_mm") => (Length, "solid.hole", "cb_diameter"),
        ("hole", "counterbore_depth_mm") => (Length, "solid.hole", "cb_depth"),
        ("hole", "countersink_diameter_mm") => (Length, "solid.hole", "cs_diameter"),
        ("hole", "countersink_angle_deg") => (Angle, "solid.hole", "cs_angle"),
        ("shell", "thickness_mm") => (Length, "solid.shell", "thickness"),
        ("thicken", "thickness_mm") => (Length, "surface.thicken", "thickness"),
        ("thicken", "source_faces.0.distance_mm") => (Length, "surface.offset", "distance"),
        ("offset_faces", "distance_mm") => (Length, "solid.offset_face", "distance"),
        ("rib", "thickness_mm") => (Length, "solid.rib", "thickness"),
        ("web", "thickness_mm") => (Length, "solid.web", "thickness"),
        ("rib", "depth_mm") => (Length, "solid.rib", "depth"),
        ("web", "depth_mm") => (Length, "solid.web", "depth"),
        ("thread", "length" | "offset") => (Length, "solid.thread", key),
        ("surface_stitch", "tolerance_mm") => (Length, "surface.stitch", "tolerance"),
        ("surface_extend", "distance_mm") => (Length, "surface.extend", "distance"),
        ("rectangular_pattern", "count1" | "count2") => (Number, "solid.pattern.rectangular", key),
        ("rectangular_pattern", "spacing1" | "spacing2" | "extent1" | "extent2") => {
            (Length, "solid.pattern.rectangular", key)
        }
        ("path_pattern", "count") => (Number, "solid.pattern.path", key),
        ("path_pattern", "spacing" | "start") => (Length, "solid.pattern.path", key),
        ("circular_pattern", "count") => (Number, "solid.pattern.circular", key),
        ("circular_pattern", "angle") => (Angle, "solid.pattern.circular", key),
        ("coil_native", "diameter" | "section_size" | "pitch") => (Length, "solid.coil", key),
        ("coil_native", "revolutions") => (Number, "solid.coil", key),
        ("coil_native", "start_angle") => (Angle, "solid.coil", key),
        ("emboss", "depth") => (Length, "solid.emboss", key),
        ("draft", "angle") => (Angle, "solid.draft", key),
        ("scale", "factor") => (Number, "solid.scale", key),
        ("scale", "factors.0") => (Number, "solid.scale", "factors/0"),
        ("scale", "factors.1") => (Number, "solid.scale", "factors/1"),
        ("scale", "factors.2") => (Number, "solid.scale", "factors/2"),
        ("sheet_flange", "height" | "radius") => (Length, "sheet.flange", key),
        ("sheet_flange", "angle") => (Angle, "sheet.flange", key),
        ("sheet_contour", "distance_mm") => (Length, "sheet.flange", "distance"),
        _ => return None,
    };
    Some((measure, command.into(), vec![format!("/params/{name}")]))
}

/// A radius of a fillet goes to each edge of its set when there are several sets, and the first one
/// also to the radius of the whole step.
fn fillet_places(item: &Value, path: &str) -> Option<(Measure, String, Vec<String>)> {
    let mut parts = path.split('.');
    let list = parts.next()?;
    let index: usize = parts.next()?.parse().ok()?;
    let size = parts.next()?;
    let mut names = Vec::new();
    match (list, size, parts.next()) {
        ("edge_sets", "radius_mm", None) => {
            let sets = arr_of(item, "edge_sets");
            if index == 0 {
                names.push("/params/radius".to_string());
            }
            if sets.len() > 1 {
                let count = |set: &Value| arr_of(set, "edges").len();
                let start: usize = sets.iter().take(index).map(count).sum();
                let edges = start..start + count(sets.get(index)?);
                names.extend(edges.map(|edge| format!("/params/edge_radii/{edge}")));
            }
        }
        ("setbacks", "distance", None) => names.push(format!("/params/setbacks/{index}/distance")),
        _ => return None,
    }
    Some((Measure::Length, "solid.fillet".into(), names))
}

/// The names in a text, or `None` when it can't be read.
fn names(text: &str) -> Option<Vec<String>> {
    let mut out = Vec::new();
    for (token, _) in tokens(text)? {
        if let Token::Name(name) = token {
            out.push(name);
        }
    }
    Some(out)
}

/// What to do with the text of a size.
#[derive(Debug, PartialEq)]
enum Text {
    /// It uses no parameter, so the number says all.
    Plain,
    /// It follows something, but can't be written.
    Kept,
    Linked(String, Quantity),
}

/// The parameters of a part, for the formulas of its steps.
pub(super) struct Formulas {
    /// All parameters that the model lists, also the ones that aren't written.
    listed: HashMap<String, Value>,
    /// The ones that the script adds, when their value there is the model's.
    values: HashMap<String, Quantity>,
    /// The ones that the script adds with another value, or with one that can't be told.
    doubtful: BTreeSet<String>,
    followed: usize,
    kept: usize,
    kept_steps: Vec<String>,
}

impl Formulas {
    /// `commands` are the ones that add the parameters.
    pub(super) fn new(parameters: &[Value], commands: &[Value]) -> Self {
        let listed: HashMap<String, Value> = parameters
            .iter()
            .filter_map(|p| Some((str_of(p, "name")?.to_string(), p.clone())))
            .collect();
        let mut values = parameter_values(commands);
        values.retain(|name, value| listed.get(name).is_some_and(|p| is_stated(p, *value)));
        let doubtful = commands
            .iter()
            .filter(|command| command["command"] == "parameters.add")
            .filter_map(|command| str_of(&command["params"], "name"))
            .filter(|name| !values.contains_key(*name))
            .map(str::to_string)
            .collect();
        Formulas {
            listed,
            values,
            doubtful,
            followed: 0,
            kept: 0,
            kept_steps: Vec::new(),
        }
    }

    /// The text with every parameter that the script doesn't add, such as a dimension of another
    /// step, replaced by its own formula. `None` when one of them can't be said that way.
    fn spelled_out(&self, text: &str, depth: usize) -> Option<String> {
        if depth > DEEPEST || text.len() > LONGEST {
            return None;
        }
        let found = tokens(text)?;
        let mut out = String::new();
        let mut done = 0;
        for (i, (token, range)) in found.iter().enumerate() {
            let Token::Name(name) = token else {
                continue;
            };
            let called = matches!(found.get(i + 1), Some((Token::Sign('('), _)));
            let shared = if called {
                is_function(name)
            } else {
                is_unit(name) || name == "PI"
            };
            let Some(parameter) = self.listed.get(name) else {
                if shared {
                    continue;
                }
                return None;
            };
            // A parameter with the name of a unit or a function leaves open which of them is meant.
            if shared || called || self.doubtful.contains(name) {
                return None;
            }
            if self.values.contains_key(name) {
                continue;
            }
            let inner = self.spelled_out(str_of(parameter, "expression")?, depth + 1)?;
            if !is_stated(parameter, calculate(&inner, &self.values, None)?) {
                return None;
            }
            out.push_str(&text[done..range.start]);
            out.push_str(&format!("({inner})"));
            done = range.end;
        }
        out.push_str(&text[done..]);
        (out.len() <= LONGEST).then_some(out)
    }

    fn read(&self, text: &str) -> Text {
        let Some(found) = names(text) else {
            return Text::Kept;
        };
        let plain = |name: &String| {
            !self.listed.contains_key(name) && SHARED_NAMES.contains(&name.as_str())
        };
        if !text.trim().is_empty() && found.iter().all(plain) {
            return Text::Plain;
        }
        let Some(written) = self.spelled_out(text, 0) else {
            return Text::Kept;
        };
        let follows = names(&written)
            .unwrap_or_default()
            .iter()
            .any(|name| self.values.contains_key(name));
        match calculate(&written, &self.values, None) {
            Some(value) if follows => Text::Linked(written, value),
            _ => Text::Kept,
        }
    }

    /// Where the text of a size goes in the commands of its step, or `None` when one of the places
    /// doesn't hold just that number.
    fn slots(
        item: &Value,
        path: &str,
        value: Quantity,
        commands: &[Value],
    ) -> Option<Vec<(usize, String)>> {
        let (measure, command, names) = places(item, path)?;
        let value = value.as_measure(measure)?;
        let mut slots = Vec::new();
        for (index, _) in commands
            .iter()
            .enumerate()
            .filter(|(_, c)| c["command"] == command.as_str())
        {
            for name in &names {
                let number = commands[index].pointer(name)?.as_f64()?;
                if !near(number, value) {
                    return None;
                }
                slots.push((index, name.clone()));
            }
        }
        (!slots.is_empty()).then_some(slots)
    }

    /// Put the formulas of a step into the commands that were written for it.
    pub(super) fn write(&mut self, item: &Value, commands: &mut [Value]) {
        let Some(formulas) = item.get("formulas").and_then(Value::as_object) else {
            return;
        };
        let mut linked: Vec<Linked> = Vec::new();
        let mut kept: Vec<&str> = Vec::new();
        for (path, text) in formulas {
            let found = match self.read(text.as_str().unwrap_or("")) {
                Text::Plain => continue,
                Text::Kept => None,
                Text::Linked(text, value) => {
                    Self::slots(item, path, value, commands).map(|slots| (slots, text))
                }
            };
            match found {
                Some((slots, text)) => linked.push((path.as_str(), slots, text)),
                None => kept.push(path.as_str()),
            }
        }
        // An extrude's end is counted from its start, and a thicken to two sides from a copy of its
        // faces. With only one of them on the move, the other end of the shape would move as well.
        let ends = [
            "extent.distance_mm",
            "start_offset_mm",
            "thickness_mm",
            "source_faces.0.distance_mm",
        ];
        if kept.iter().any(|path| ends.contains(path)) {
            linked.retain(|(path, _, _)| {
                let stays = !ends.contains(path);
                if !stays {
                    kept.push(*path);
                }
                stays
            });
        }
        self.followed += linked.len() + kept.len();
        self.kept += kept.len();
        if !kept.is_empty() {
            let step = str_of(item, "name").unwrap_or("?").to_string();
            if !self.kept_steps.contains(&step) {
                self.kept_steps.push(step);
            }
        }
        for (_, slots, text) in linked {
            for (index, name) in slots {
                if let Some(slot) = commands[index].pointer_mut(&name) {
                    *slot = json!(text);
                }
            }
        }
    }

    /// One note for the part when some of its sizes no longer follow their formula.
    pub(super) fn note(&self) -> Option<String> {
        if self.kept == 0 {
            return None;
        }
        let shown: Vec<&str> = self.kept_steps.iter().take(5).map(String::as_str).collect();
        let more = match self.kept_steps.len() - shown.len() {
            0 => String::new(),
            more => format!(" + {more} more"),
        };
        Some(format!(
            "step sizes that follow a formula in Fusion, but are exported as plain numbers that don't change with a parameter: {} of {} (steps: {}{more})",
            self.kept,
            self.followed,
            shown.join(", ")
        ))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{emit, qualify_commands};
    use std::collections::BTreeMap;

    /// width = 40 mm, wall = width / 8, copies = 4, and lean = 30 deg, with a dimension d7 = wall * 2
    /// of another step.
    fn parameters() -> Value {
        json!([
            {"name": "width", "kind": "user", "expression": "40 mm", "unit": "mm", "quantity": "length", "value": 40.0},
            {"name": "wall", "kind": "user", "expression": "width / 8", "unit": "mm", "quantity": "length", "value": 5.0},
            {"name": "copies", "kind": "user", "expression": "4", "unit": "", "quantity": "unitless", "value": 4.0},
            {"name": "lean", "kind": "user", "expression": "30 deg", "unit": "deg", "quantity": "angle", "value": 30.0},
            {"name": "d7", "kind": "model", "expression": "wall * 2", "unit": "mm", "quantity": "length", "value": 10.0},
        ])
    }

    fn formulas(parameters: &Value) -> (Formulas, Vec<Value>) {
        let mut commands = Vec::new();
        let list = parameters.as_array().unwrap();
        crate::emit_parameters(list, &mut commands, &mut Vec::new());
        (Formulas::new(list, &commands), commands)
    }

    fn linked(text: &str) -> Option<String> {
        match formulas(&parameters()).0.read(text) {
            Text::Linked(text, _) => Some(text),
            _ => None,
        }
    }

    #[test]
    fn a_formula_is_calculated_with_its_units() {
        let value = |text: &str| {
            let (_, commands) = formulas(&parameters());
            calculate(text, &parameter_values(&commands), None)
        };
        for (text, expected) in [
            ("width - 2 * wall", 30.0),
            ("-(wall + 1 in)", -30.4),
            ("2 cm + 1 m + 1 ft", 1324.8),
            ("width * wall / (10 mm)", 20.0),
            ("sqrt(width ^ 2)", 40.0),
            ("width * sin(lean)", 20.0),
        ] {
            let found = value(text).and_then(|found| found.as_measure(Measure::Length));
            assert!(near(found.unwrap(), expected), "{text}: {found:?}");
        }
        assert_eq!(value("copies * 2 - 1"), Some(Quantity::number(7.0)));
    }

    #[test]
    fn a_text_that_may_mean_something_else_is_not_calculated() {
        let (_, commands) = formulas(&parameters());
        for text in [
            "",
            "wall + 2",            // in the units of the design
            "1 / 2 in",            // half an inch, or one over two inches
            "2 wall",              // not every program multiplies here
            "wall ^ 2 ^ 1",        // which power is first
            "3 mm ^ 2",            // the unit's power, or the whole length's
            "sin(copies)",         // degrees or radians
            "floor(width)",        // rounded in which unit
            "wall + lean",         // no sum
            "wall / (copies - 4)", // no value
            "log(copies)",
            "wall.x",
            "(wall",
            "wall)",
            "wall; 2",
        ] {
            let found = calculate(text, &parameter_values(&commands), None);
            assert_eq!(found, None, "{text}");
        }
    }

    #[test]
    fn a_dimension_of_another_step_is_spelled_out() {
        assert_eq!(linked("width / 2").as_deref(), Some("width / 2"));
        assert_eq!(linked("-(d7)").as_deref(), Some("-((wall * 2))"));
        // It uses no parameter.
        assert_eq!(formulas(&parameters()).0.read("10 mm"), Text::Plain);
        assert_eq!(formulas(&parameters()).0.read("PI * 2 mm"), Text::Plain);
        // It uses one that nobody knows, or none that can be told.
        assert_eq!(formulas(&parameters()).0.read("height / 2"), Text::Kept);
        assert_eq!(formulas(&parameters()).0.read(""), Text::Kept);
    }

    #[test]
    fn dimensions_that_use_each_other_end() {
        let list = json!([
            {"name": "d1", "kind": "model", "expression": "d2", "quantity": "length", "value": 1.0},
            {"name": "d2", "kind": "model", "expression": "d1", "quantity": "length", "value": 1.0},
        ]);
        assert_eq!(formulas(&list).0.read("d1"), Text::Kept);
    }

    #[test]
    fn a_name_that_solidcraft_does_not_take_is_not_linked() {
        // `m` and `min` are a unit and a function there, `le` a comparison, and `a$b` no name.
        for name in ["m", "min", "le", "a$b", "sin"] {
            let list = json!([{"name": name, "kind": "user", "expression": "20 mm", "unit": "mm",
                "quantity": "length", "value": 20.0}]);
            let (found, commands) = formulas(&list);
            assert!(commands.is_empty(), "{name}");
            assert_eq!(found.read(&format!("{name} * 2")), Text::Kept, "{name}");
        }
        // One that is left out, but follows another parameter, is spelled out.
        let list = json!([
            {"name": "size", "kind": "user", "expression": "8 mm", "unit": "mm", "quantity": "length", "value": 8.0},
            {"name": "le", "kind": "user", "expression": "size / 2", "unit": "mm", "quantity": "length", "value": 4.0},
        ]);
        let Text::Linked(text, value) = formulas(&list).0.read("le * 3") else {
            panic!("not linked");
        };
        assert_eq!(text, "(size / 2) * 3");
        assert_eq!(value, Quantity::new(12.0, 1, 0));
    }

    #[test]
    fn a_parameter_with_another_value_in_the_script_is_not_used() {
        let mut list = parameters();
        list[1]["value"] = json!(6.0);
        assert_eq!(formulas(&list).0.read("wall * 2"), Text::Kept);
        assert!(matches!(
            formulas(&list).0.read("width / 2"),
            Text::Linked(..)
        ));
    }

    /// The parameters of a command after the formulas of its step went in.
    fn written(item: Value, command: &str, params: Value) -> (Value, Option<String>) {
        let (mut found, _) = formulas(&parameters());
        let mut commands = vec![json!({"command": command, "params": params})];
        found.write(&item, &mut commands);
        (commands[0]["params"].clone(), found.note())
    }

    #[test]
    fn each_kind_of_step_takes_its_formulas() {
        let cases = [
            (
                json!({"kind": "sketch", "formulas": {"plane.offset_mm": "-(wall)"}}),
                "sketch.create",
                json!({"plane": "XZ", "offset": -5.0}),
                json!({"plane": "XZ", "offset": "-(wall)"}),
            ),
            (
                json!({"kind": "extrude", "formulas": {"extent.distance_mm": "wall", "extent.distance2_mm": "d7",
                    "taper_deg": "lean / 6", "thin.thickness_mm": "wall / 5"}}),
                "solid.extrude",
                json!({"distance": 5.0, "distance2": 10.0, "taper": 5.0, "thickness": 1.0}),
                json!({"distance": "wall", "distance2": "(wall * 2)", "taper": "lean / 6", "thickness": "wall / 5"}),
            ),
            (
                json!({"kind": "revolve", "formulas": {"angle_deg": "(lean) * 2", "angle2_deg": "-(lean)"}}),
                "solid.revolve",
                json!({"angle": 60.0, "angle2": -30.0}),
                json!({"angle": "(lean) * 2", "angle2": "-(lean)"}),
            ),
            (
                json!({"kind": "chamfer", "formulas": {"distance_mm": "wall / 5", "angle_deg": "lean"}}),
                "solid.chamfer",
                json!({"distance": 1.0, "angle": 30.0}),
                json!({"distance": "wall / 5", "angle": "lean"}),
            ),
            (
                json!({"kind": "fillet", "edge_sets": [{"edges": [1, 2]}, {"edges": [3]}],
                    "formulas": {"edge_sets.0.radius_mm": "wall / 5", "edge_sets.1.radius_mm": "wall / 2"}}),
                "solid.fillet",
                json!({"radius": 1.0, "edge_radii": [1.0, 1.0, 2.5]}),
                json!({"radius": "wall / 5", "edge_radii": ["wall / 5", "wall / 5", "wall / 2"]}),
            ),
            (
                json!({"kind": "hole", "formulas": {"diameter_mm": "wall", "extent.distance_mm": "d7",
                    "counterbore_diameter_mm": "2 * wall", "counterbore_depth_mm": "wall / 2", "tip_angle_deg": "lean * 4"}}),
                "solid.hole",
                json!({"diameter": 5.0, "depth": 10.0, "cb_diameter": 10.0, "cb_depth": 2.5, "tip_angle": 120.0}),
                json!({"diameter": "wall", "depth": "(wall * 2)", "cb_diameter": "2 * wall", "cb_depth": "wall / 2",
                    "tip_angle": "lean * 4"}),
            ),
            (
                json!({"kind": "shell", "formulas": {"thickness_mm": "wall"}}),
                "solid.shell",
                json!({"thickness": 5.0}),
                json!({"thickness": "wall"}),
            ),
            (
                json!({"kind": "thicken", "formulas": {"thickness_mm": "-(wall)"}}),
                "surface.thicken",
                json!({"thickness": -5.0}),
                json!({"thickness": "-(wall)"}),
            ),
            (
                json!({"kind": "sweep", "formulas": {"end_scale": "1 - tan(lean) * 0.5", "twist_deg": "lean"}}),
                "solid.sweep",
                json!({"scale": 1.0 - (30.0_f64).to_radians().tan() * 0.5, "twist": 30.0}),
                json!({"scale": "1 - tan(lean) * 0.5", "twist": "lean"}),
            ),
            (
                json!({"kind": "rib", "formulas": {"thickness_mm": "wall", "depth_mm": "d7"}}),
                "solid.rib",
                json!({"thickness": 5.0, "depth": 10.0}),
                json!({"thickness": "wall", "depth": "(wall * 2)"}),
            ),
            (
                json!({"kind": "thread", "formulas": {"parameters.length": "width / 2", "parameters.offset": "wall"}}),
                "solid.thread",
                json!({"extent": "length", "length": 20.0, "offset": 5.0}),
                json!({"extent": "length", "length": "width / 2", "offset": "wall"}),
            ),
            (
                json!({"kind": "path_pattern", "formulas": {"parameters.count": "copies", "parameters.spacing": "d7"}}),
                "solid.pattern.path",
                json!({"count": 4, "spacing": 10.0, "start": 0.0}),
                json!({"count": "copies", "spacing": "(wall * 2)", "start": 0.0}),
            ),
            (
                json!({"kind": "offset_faces", "formulas": {"distance_mm": "-(wall)"}}),
                "solid.offset_face",
                json!({"distance": -5.0}),
                json!({"distance": "-(wall)"}),
            ),
            (
                json!({"kind": "rectangular_pattern", "formulas": {"parameters.count1": "copies", "parameters.spacing1": "d7"}}),
                "solid.pattern.rectangular",
                json!({"count1": 4, "spacing1": 10.0}),
                json!({"count1": "copies", "spacing1": "(wall * 2)"}),
            ),
            (
                json!({"kind": "circular_pattern", "formulas": {"parameters.count": "copies", "parameters.angle": "lean * 3"}}),
                "solid.pattern.circular",
                json!({"count": 4, "angle": 90.0}),
                json!({"count": "copies", "angle": "lean * 3"}),
            ),
            (
                json!({"kind": "draft", "formulas": {"parameters.angle": "lean / 10"}}),
                "solid.draft",
                json!({"angle": 3.0}),
                json!({"angle": "lean / 10"}),
            ),
            (
                json!({"kind": "scale", "formulas": {"parameters.factors.1": "copies / 2"}}),
                "solid.scale",
                json!({"factors": [1.0, 2.0, 1.0]}),
                json!({"factors": [1.0, "copies / 2", 1.0]}),
            ),
        ];
        for (item, command, before, after) in cases {
            // Where the names of an assembly go in, a formula has to be known as one.
            for (key, value) in after.as_object().unwrap() {
                let known = SIZES.contains(&key.as_str());
                assert!(known || before[key] == *value, "{command} {key}");
            }
            assert_eq!(written(item, command, before), (after, None));
        }
    }

    #[test]
    fn a_formula_that_gives_another_size_stays_a_number() {
        let (params, note) = written(
            json!({"kind": "shell", "name": "Shell1", "formulas": {"thickness_mm": "wall * 2"}}),
            "solid.shell",
            json!({"thickness": 5.0}),
        );
        assert_eq!(params, json!({"thickness": 5.0}));
        assert_eq!(
            note.as_deref(),
            Some("step sizes that follow a formula in Fusion, but are exported as plain numbers that don't change with a parameter: 1 of 1 (steps: Shell1)")
        );
        // A length can't be a number of copies, though the number is the same.
        let (params, _) = written(
            json!({"kind": "circular_pattern", "formulas": {"parameters.count": "wall"}}),
            "solid.pattern.circular",
            json!({"count": 5}),
        );
        assert_eq!(params, json!({"count": 5}));
    }

    #[test]
    fn the_start_and_the_end_of_an_extrude_follow_together() {
        let (params, note) = written(
            json!({"kind": "extrude", "name": "Extrude1",
                "formulas": {"extent.distance_mm": "", "start_offset_mm": "wall"}}),
            "solid.extrude",
            json!({"distance": 12.0, "start_offset": 5.0}),
        );
        assert_eq!(params, json!({"distance": 12.0, "start_offset": 5.0}));
        assert!(note.unwrap().contains("2 of 2"));
    }

    #[test]
    fn both_sides_of_a_thicken_follow_together() {
        let before = || {
            vec![
                json!({"command": "surface.offset", "params": {"distance": -5.0}}),
                json!({"command": "surface.thicken", "params": {"thickness": 15.0}}),
            ]
        };
        let sides = |back: &str| {
            json!({"kind": "thicken", "name": "Thicken1", "formulas":
                {"thickness_mm": "(d7) + (wall)", "source_faces.0.distance_mm": back}})
        };
        let (mut found, _) = formulas(&parameters());
        let mut commands = before();
        found.write(&sides("-(wall)"), &mut commands);
        assert_eq!(commands[0]["params"]["distance"], json!("-(wall)"));
        assert_eq!(
            commands[1]["params"]["thickness"],
            json!("((wall * 2)) + (wall)")
        );
        assert_eq!(found.note(), None);
        let mut commands = before();
        found.write(&sides(""), &mut commands);
        assert_eq!(commands, before());
        assert!(found.note().unwrap().contains("2 of 4"));
    }

    fn box_with_a_formula() -> Value {
        let mut model: Value =
            serde_json::from_str(include_str!("../../../tests/models/box.json")).unwrap();
        model["parameters"] = parameters();
        let steps = model["timeline"].as_array_mut().unwrap();
        let extrude = steps.iter_mut().find(|s| s["kind"] == "extrude").unwrap();
        extrude["extent"] =
            json!({"type": "distance", "distance_mm": 15.0, "direction": "positive"});
        extrude["formulas"] = json!({"extent.distance_mm": "d7 + wall"});
        model
    }

    /// The distance of the extrude in a script, worked out with the parameters in it.
    fn distance(commands: &[Value]) -> f64 {
        let extrude = commands
            .iter()
            .find(|c| c["command"] == "solid.extrude")
            .unwrap();
        let text = extrude["params"]["distance"].as_str().unwrap();
        calculate(text, &parameter_values(commands), None)
            .and_then(|found| found.as_measure(Measure::Length))
            .unwrap()
    }

    #[test]
    fn a_step_follows_a_parameter_that_changes_afterward() {
        let emitted = emit(&box_with_a_formula()).unwrap();
        let mut commands = arr_of(&emitted.script, "commands").to_vec();
        assert!(near(distance(&commands), 15.0));
        let width = commands
            .iter_mut()
            .find(|c| c["params"]["name"] == "width")
            .unwrap();
        width["params"]["expression"] = json!("64 mm");
        // wall is 64 / 8 = 8 then, and the distance 8 * 2 + 8.
        assert!(near(distance(&commands), 24.0));
    }

    #[test]
    fn two_components_with_other_parameters_of_one_name_keep_their_own() {
        let emitted = emit(&box_with_a_formula()).unwrap();
        let named = |suffix: &str| -> BTreeMap<String, String> {
            ["width", "wall", "copies", "lean"]
                .map(|name| (name.to_string(), format!("{name}{suffix}")))
                .into()
        };
        let commands = arr_of(&emitted.script, "commands");
        let first = qualify_commands(commands, 1, "Lid", &named(""));
        let mut both = qualify_commands(commands, 2, "Box", &named("_Box"));
        for command in &mut both {
            if command["params"]["name"] == "width_Box" {
                command["params"]["expression"] = json!("80 mm");
            }
        }
        assert!(near(distance(&first), 15.0));
        both.extend(first);
        // The first extrude is the one of the second component: 80 / 8 * 3.
        assert!(near(distance(&both), 30.0));
        let text = &both
            .iter()
            .find(|c| c["command"] == "solid.extrude")
            .unwrap()["params"]["distance"];
        assert_eq!(text, "(wall_Box * 2) + wall_Box");
    }

    #[test]
    fn a_model_without_formulas_is_written_as_before() {
        let mut model = box_with_a_formula();
        for step in model["timeline"].as_array_mut().unwrap() {
            step.as_object_mut().unwrap().remove("formulas");
        }
        let emitted = emit(&model).unwrap();
        let extrude = arr_of(&emitted.script, "commands")
            .iter()
            .find(|c| c["command"] == "solid.extrude")
            .unwrap();
        assert_eq!(extrude["params"]["distance"], 15.0);
        assert!(!emitted.infos.iter().any(|note| note.contains("formula")));
    }
}
