//! Writes what holds a sketch together: constraints, dimensions, and fixed curves.
//!
//! The curves are drawn where the source has them, and nothing here may move them. So each relation
//! is first tried on a small model of the sketch: it's written only if it holds there, still decides
//! something after the ones before it, and moves no point by more than [`MOVE_MM`] when SolidCraft
//! solves the sketch. The others are left out in a fixed order and named.

use super::*;
use std::cell::RefCell;

/// How far solving may move a point, in mm: the source program's own point tolerance.
const MOVE_MM: f64 = 1e-5;
/// Points nearer than this are one point once SolidCraft has drawn them.
const SAME_MM: f64 = 1e-6;
/// How well a relation that decides nothing more has to agree with the others, as SolidCraft asks.
const CONSISTENT: f64 = 1e-6;
/// The share of a relation that the others must leave open for it to decide something.
const OPEN: f64 = 1e-5;
/// How far a value may be from what the curves measure to tell which measure is meant.
const VALUE: f64 = 1e-4;
/// The most coordinates that hang together, and the most relations of a sketch, that are tried.
const MAX_COORDINATES: usize = 600;
const MAX_RELATIONS: usize = 1500;
/// How many left out relations a note names one by one.
const NAMED: usize = 6;

type Pair = (usize, usize);

/// A drawn curve, by where its points and radii are in the list of coordinates.
#[derive(Clone, Copy)]
enum Shape {
    Line(usize, usize),
    Circle {
        center: usize,
        radius: usize,
    },
    Arc {
        center: usize,
        start: usize,
        end: usize,
        sweep: f64,
    },
    Ellipse {
        center: usize,
        major: usize,
        minor: usize,
    },
    /// The ends of a spline, each with the control point that gives its direction there.
    Spline {
        start: (usize, Option<usize>),
        end: (usize, Option<usize>),
    },
}

/// The direction of a curve at one of its ends.
#[derive(Clone, Copy)]
enum Heading {
    Along(usize, usize),
    /// Across the line from the center to the end.
    Across(usize, usize),
}

/// What a relation asks for, as equations that are zero when it holds.
#[derive(Clone, Copy)]
enum Rule {
    Same(usize, usize),
    /// One coordinate alike: 0 for x, 1 for y.
    Level(usize, usize, usize),
    OnLine(usize, Pair),
    OnRound(usize, Shape),
    OnEllipse(usize, usize, usize, usize),
    Parallel(Pair, Pair),
    Square(Pair, Pair),
    Middle(usize, Pair),
    MiddleOfArc(usize, Shape),
    LineTouches(Pair, Shape),
    RoundsTouch(Shape, Shape),
    Heads(Heading, Heading),
    SameLength(Pair, Pair),
    SameRadius(Shape, Shape),
    SameMinor(usize, usize),
    Mirror(usize, usize, Pair),
    MirrorLines(Pair, Pair, Pair),
    Apart(usize, usize, f64),
    ApartAlong(usize, usize, usize, f64),
    FromLine(usize, Pair, f64),
    Radius(Shape, f64),
    Minor(usize, f64),
    /// The angle from one line to the other, in radians, with its sign.
    Angle(Pair, Pair, f64),
    /// From the edge of a circle to the one around it.
    Between(Shape, Shape, f64),
}

/// Reads coordinates, and keeps which ones were asked for.
struct Eye<'a> {
    values: &'a [f64],
    seen: RefCell<Vec<usize>>,
}

type V2 = [f64; 2];

fn sub(a: V2, b: V2) -> V2 {
    [a[0] - b[0], a[1] - b[1]]
}

fn dot(a: V2, b: V2) -> f64 {
    a[0] * b[0] + a[1] * b[1]
}

fn cross(a: V2, b: V2) -> f64 {
    a[0] * b[1] - a[1] * b[0]
}

fn len(a: V2) -> f64 {
    a[0].hypot(a[1])
}

fn dist(a: V2, b: V2) -> f64 {
    len(sub(a, b))
}

fn wrapped(angle: f64) -> f64 {
    let turn = std::f64::consts::TAU;
    angle - turn * (angle / turn).round()
}

impl Eye<'_> {
    fn x(&self, at: usize) -> f64 {
        self.seen.borrow_mut().push(at);
        self.values[at]
    }

    fn p(&self, at: usize) -> V2 {
        [self.x(at), self.x(at + 1)]
    }

    /// The distance of a point from an endless line, with its side.
    fn aside(&self, p: V2, line: Pair) -> f64 {
        let (a, b) = (self.p(line.0), self.p(line.1));
        let d = sub(b, a);
        cross(d, sub(p, a)) / len(d).max(1e-12)
    }

    fn round(&self, shape: Shape) -> (V2, f64) {
        match shape {
            Shape::Circle { center, radius } => (self.p(center), self.x(radius)),
            Shape::Arc { center, start, .. } => {
                let c = self.p(center);
                (c, dist(self.p(start), c))
            }
            _ => ([0.0; 2], 0.0),
        }
    }

    fn heading(&self, heading: Heading) -> V2 {
        let d = match heading {
            Heading::Along(a, b) => sub(self.p(b), self.p(a)),
            Heading::Across(c, p) => {
                let d = sub(self.p(p), self.p(c));
                [-d[1], d[0]]
            }
        };
        let l = len(d).max(1e-12);
        [d[0] / l, d[1] / l]
    }

    fn rows(&self, rule: Rule) -> Vec<f64> {
        let line = |l: Pair| sub(self.p(l.1), self.p(l.0));
        match rule {
            Rule::Same(p, q) => sub(self.p(p), self.p(q)).to_vec(),
            Rule::Level(p, q, axis) => vec![self.x(q + axis) - self.x(p + axis)],
            Rule::OnLine(p, l) => vec![self.aside(self.p(p), l)],
            Rule::OnRound(p, shape) => {
                let (c, r) = self.round(shape);
                vec![dist(self.p(p), c) - r]
            }
            Rule::OnEllipse(p, center, major, minor) => {
                let c = self.p(center);
                let axis = sub(self.p(major), c);
                let (a, b) = (len(axis).max(1e-12), self.x(minor));
                let d = sub(self.p(p), c);
                let (u, v) = (dot(d, axis) / (a * a), cross(axis, d) / (a * b));
                vec![(u.hypot(v) - 1.0) * a.min(b)]
            }
            Rule::Parallel(l, m) | Rule::Square(l, m) => {
                let (d, e) = (line(l), line(m));
                let size = (len(d) * len(e)).max(1e-12);
                let square = matches!(rule, Rule::Square(..));
                vec![if square { dot(d, e) } else { cross(d, e) } / size]
            }
            Rule::Middle(p, l) => {
                let (p, a, b) = (self.p(p), self.p(l.0), self.p(l.1));
                vec![p[0] - (a[0] + b[0]) / 2.0, p[1] - (a[1] + b[1]) / 2.0]
            }
            Rule::MiddleOfArc(p, shape) => {
                let (c, r) = self.round(shape);
                let Shape::Arc {
                    start, end, sweep, ..
                } = shape
                else {
                    return vec![1.0];
                };
                let (from, to) = (sub(self.p(start), c), sub(self.p(end), c));
                let first = from[1].atan2(from[0]);
                // The turn that the ends give now, of all with the same ends the one drawn.
                let turn = sweep + wrapped(to[1].atan2(to[0]) - first - sweep);
                let p = self.p(p);
                let (sin, cos) = (first + turn / 2.0).sin_cos();
                vec![p[0] - c[0] - r * cos, p[1] - c[1] - r * sin]
            }
            Rule::LineTouches(l, shape) => {
                let (c, r) = self.round(shape);
                vec![self.aside(c, l).abs() - r]
            }
            Rule::RoundsTouch(a, b) => {
                let ((c, r), (d, s)) = (self.round(a), self.round(b));
                let apart = dist(c, d);
                let (outside, inside) = (apart - (r + s), apart - (r - s).abs());
                vec![if outside.abs() <= inside.abs() {
                    outside
                } else {
                    inside
                }]
            }
            Rule::Heads(a, b) => vec![cross(self.heading(a), self.heading(b))],
            Rule::SameLength(l, m) => vec![len(line(l)) - len(line(m))],
            Rule::SameRadius(a, b) => vec![self.round(a).1 - self.round(b).1],
            Rule::SameMinor(a, b) => vec![self.x(a) - self.x(b)],
            Rule::Mirror(p, q, l) => {
                let (p, q) = (self.p(p), self.p(q));
                let d = line(l);
                vec![
                    self.aside([(p[0] + q[0]) / 2.0, (p[1] + q[1]) / 2.0], l),
                    dot(sub(q, p), d) / len(d).max(1e-12),
                ]
            }
            Rule::MirrorLines(l, m, axis) => {
                let o = self.p(axis.0);
                let d = line(axis);
                let size = len(d).max(1e-12);
                let u = [d[0] / size, d[1] / size];
                let image = |v: V2| {
                    let along = 2.0 * dot(v, u);
                    [along * u[0] - v[0], along * u[1] - v[1]]
                };
                let from = image(sub(self.p(l.0), o));
                let way = image(line(l));
                let way_size = len(way).max(1e-12);
                [m.0, m.1]
                    .iter()
                    .map(|end| cross(way, sub(sub(self.p(*end), o), from)) / way_size)
                    .collect()
            }
            Rule::Apart(p, q, value) => vec![dist(self.p(p), self.p(q)) - value],
            Rule::ApartAlong(p, q, axis, value) => {
                vec![(self.x(q + axis) - self.x(p + axis)).abs() - value]
            }
            Rule::FromLine(p, l, value) => vec![self.aside(self.p(p), l).abs() - value],
            Rule::Radius(shape, value) => vec![self.round(shape).1 - value],
            Rule::Minor(minor, value) => vec![self.x(minor) - value],
            Rule::Angle(l, m, value) => {
                let (d, e) = (line(l), line(m));
                let size = (len(d) + len(e)) / 2.0;
                vec![wrapped(cross(d, e).atan2(dot(d, e)) - value) * size.max(1e-6)]
            }
            Rule::Between(a, b, value) => {
                let ((c, r), (d, s)) = (self.round(a), self.round(b));
                vec![(r - s).abs() - dist(c, d) - value]
            }
        }
    }
}

/// The drawn sketch.
#[derive(Default)]
struct Drawing {
    values: Vec<f64>,
    locked: Vec<bool>,
    points: BTreeMap<String, usize>,
    curves: BTreeMap<String, Shape>,
    /// The points that a new one on the same place becomes part of.
    joins: Vec<usize>,
}

fn point2(value: &Value) -> Option<V2> {
    let list = value.as_array()?;
    let (x, y) = (list.first()?.as_f64()?, list.get(1)?.as_f64()?);
    (x.is_finite() && y.is_finite()).then_some([x, y])
}

impl Drawing {
    fn of(item: &Value) -> Option<Drawing> {
        let mut drawing = Drawing::default();
        let origin = drawing.add([0.0, 0.0]);
        drawing.locked[origin] = true;
        drawing.locked[origin + 1] = true;
        drawing.joins.push(origin);
        drawing.points.insert("origin".into(), origin);
        for line in arr_of(item, "lines") {
            let id = str_of(line, "id")?;
            let start = drawing.join(point2(&line["start"])?, id, ".start");
            let end = drawing.join(point2(&line["end"])?, id, ".end");
            drawing.curves.insert(id.into(), Shape::Line(start, end));
        }
        for circle in arr_of(item, "circles") {
            let id = str_of(circle, "id")?;
            let center = drawing.join(point2(&circle["center"])?, id, ".center");
            let radius = drawing.number(num_of(circle, "radius_mm")?);
            drawing
                .curves
                .insert(id.into(), Shape::Circle { center, radius });
        }
        for arc in arr_of(item, "arcs") {
            let id = str_of(arc, "id")?;
            let (c, a) = (point2(&arc["center"])?, point2(&arc["start"])?);
            let sweep = num_of(arc, "sweep_deg")?.to_radians();
            // SolidCraft works the end out from the sweep.
            let (sin, cos) = sweep.sin_cos();
            let d = sub(a, c);
            let b = [
                c[0] + d[0] * cos - d[1] * sin,
                c[1] + d[0] * sin + d[1] * cos,
            ];
            let shape = Shape::Arc {
                center: drawing.join(c, id, ".center"),
                start: drawing.join(a, id, ".start"),
                end: drawing.join(b, id, ".end"),
                sweep,
            };
            drawing.curves.insert(id.into(), shape);
        }
        for spline in arr_of(item, "splines") {
            let id = str_of(spline, "id")?;
            if let Some(ellipse) = spline.get("ellipse") {
                let shape = Shape::Ellipse {
                    center: drawing.join(point2(&ellipse["center"])?, id, ".center"),
                    major: drawing.join(point2(&ellipse["major"])?, id, ".major"),
                    minor: drawing.number(num_of(ellipse, "minor_radius")?),
                };
                drawing.curves.insert(id.into(), shape);
                continue;
            }
            let places: Option<Vec<V2>> = arr_of(spline, "points").iter().map(point2).collect();
            let places = places.filter(|places| places.len() > 1)?;
            // The direction of a curve through fit points hangs on all of them.
            let guided = spline.get("fit_points").is_none();
            let last = places.len() - 1;
            let at: Vec<usize> = [0, 1, last - 1, last]
                .iter()
                .enumerate()
                .map(|(i, index)| match i {
                    1 if last == 1 => 0,
                    2 if last <= 2 => 0,
                    _ => drawing.add(places[*index]),
                })
                .collect();
            let (start, end) = (at[0], at[3]);
            let after = if last == 1 { end } else { at[1] };
            let before = match last {
                1 => start,
                2 => at[1],
                _ => at[2],
            };
            let guide = |point: usize, own: V2, place: V2| {
                (guided && dist(own, place) > SAME_MM).then_some(point)
            };
            let shape = Shape::Spline {
                start: (start, guide(after, places[0], places[1])),
                end: (end, guide(before, places[last], places[last - 1])),
            };
            drawing.points.insert(format!("{id}.start"), start);
            drawing.points.insert(format!("{id}.end"), end);
            drawing.curves.insert(id.into(), shape);
        }
        for point in arr_of(item, "points") {
            let id = str_of(point, "id")?;
            drawing.join(point2(&point["position"])?, id, "");
        }
        Some(drawing)
    }

    fn number(&mut self, value: f64) -> usize {
        self.values.push(value);
        self.locked.push(false);
        self.values.len() - 1
    }

    fn add(&mut self, place: V2) -> usize {
        let at = self.number(place[0]);
        self.number(place[1]);
        at
    }

    fn place(&self, at: usize) -> V2 {
        [self.values[at], self.values[at + 1]]
    }

    /// Add a point as SolidCraft draws it: on another one, it becomes that one.
    fn join(&mut self, place: V2, id: &str, name: &str) -> usize {
        let found = self
            .joins
            .iter()
            .copied()
            .find(|at| dist(self.place(*at), place) < SAME_MM);
        let at = found.unwrap_or_else(|| {
            let at = self.add(place);
            self.joins.push(at);
            at
        });
        self.points.insert(format!("{id}{name}"), at);
        at
    }

    /// Keep a curve or point where it is.
    fn lock(&mut self, id: &str) -> bool {
        let held = match (self.points.get(id), self.curves.get(id)) {
            (Some(at), _) => vec![*at, at + 1],
            (None, Some(shape)) => {
                let mut held = Vec::new();
                let mut point = |at: usize| held.extend([at, at + 1]);
                match *shape {
                    Shape::Line(a, b) => [a, b].into_iter().for_each(point),
                    Shape::Circle { center, radius } => {
                        point(center);
                        held.push(radius);
                    }
                    Shape::Arc {
                        center, start, end, ..
                    } => [center, start, end].into_iter().for_each(point),
                    Shape::Ellipse {
                        center,
                        major,
                        minor,
                    } => {
                        point(center);
                        point(major);
                        held.push(minor);
                    }
                    Shape::Spline { start, end } => {
                        [Some(start.0), start.1, Some(end.0), end.1]
                            .into_iter()
                            .flatten()
                            .for_each(point);
                    }
                }
                held
            }
            _ => return false,
        };
        for at in held {
            self.locked[at] = true;
        }
        true
    }

    fn eye(&self) -> Eye<'_> {
        Eye {
            values: &self.values,
            seen: RefCell::new(Vec::new()),
        }
    }

    /// The free coordinates that a rule hangs on.
    fn hangs_on(&self, rule: Rule) -> Vec<usize> {
        let eye = self.eye();
        eye.rows(rule);
        let mut seen = eye.seen.into_inner();
        seen.sort_unstable();
        seen.dedup();
        seen.retain(|at| !self.locked[*at]);
        seen
    }
}

/// Why a relation is left out.
#[derive(Clone, Copy, PartialEq)]
enum Out {
    /// The others already give it.
    Given,
    /// It doesn't agree with the others, or with where the curves are.
    Against,
    /// Solving it would move a curve.
    Moves,
    TooLarge,
    /// SolidCraft has nothing with this meaning for these curves.
    Unknown(&'static str),
}

/// Curves that hang together: an orthonormal basis of what the rules so far decide, and the
/// smallest move that makes them all hold.
#[derive(Default)]
struct Group {
    size: usize,
    basis: Vec<(Vec<f64>, f64)>,
    shift: Vec<f64>,
}

struct Trial {
    drawing: Drawing,
    /// The group of each coordinate, and its place there.
    home: Vec<(usize, usize)>,
    groups: Vec<Group>,
    /// Where everything is; one at a time is nudged to see what a rule makes of it.
    values: Vec<f64>,
}

fn root(parents: &mut [usize], mut at: usize) -> usize {
    while parents[at] != at {
        parents[at] = parents[parents[at]];
        at = parents[at];
    }
    at
}

impl Trial {
    fn new(drawing: Drawing, rules: &[Vec<Rule>]) -> Trial {
        let count = drawing.values.len();
        let mut parents: Vec<usize> = (0..count).collect();
        let arcs: Vec<Rule> = drawing.curves.values().filter_map(ring).collect();
        for rule in rules.iter().flatten().chain(&arcs) {
            let seen = drawing.hangs_on(*rule);
            for pair in seen.windows(2) {
                let (a, b) = (root(&mut parents, pair[0]), root(&mut parents, pair[1]));
                parents[a] = b;
            }
        }
        let mut groups: Vec<Group> = Vec::new();
        let mut known: HashMap<usize, usize> = HashMap::new();
        let mut home = Vec::with_capacity(count);
        for at in 0..count {
            let top = root(&mut parents, at);
            let group = *known.entry(top).or_insert_with(|| {
                groups.push(Group::default());
                groups.len() - 1
            });
            home.push((group, groups[group].size));
            groups[group].size += 1;
        }
        for group in &mut groups {
            group.shift = vec![0.0; group.size];
        }
        let values = drawing.values.clone();
        let mut trial = Trial {
            drawing,
            home,
            groups,
            values,
        };
        for rule in arcs {
            // An arc keeps both ends on one circle by itself.
            let _ = trial.admit(&[rule]);
        }
        trial
    }

    fn rows_at(&self, rule: Rule) -> Vec<f64> {
        Eye {
            values: &self.values,
            seen: RefCell::new(Vec::new()),
        }
        .rows(rule)
    }

    /// Take a relation in when nothing speaks against it. Otherwise everything stays as it was.
    fn admit(&mut self, rules: &[Rule]) -> Result<(), Out> {
        const STEP: f64 = 1e-5;
        let mut touched: Vec<(usize, usize, Vec<f64>)> = Vec::new();
        let mut failed = None;
        let mut decides = false;
        'rules: for rule in rules {
            let seen = self.drawing.hangs_on(*rule);
            let now = self.rows_at(*rule);
            let Some(group) = seen.first().map(|at| self.home[*at].0) else {
                if now.iter().any(|r| r.abs() > CONSISTENT) {
                    failed = Some(Out::Against);
                    break;
                }
                continue;
            };
            let size = self.groups[group].size;
            if size > MAX_COORDINATES {
                failed = Some(Out::TooLarge);
                break;
            }
            let mut slopes = vec![vec![0.0; size]; now.len()];
            for at in seen {
                let own = self.values[at];
                self.values[at] = own + STEP;
                let up = self.rows_at(*rule);
                self.values[at] = own - STEP;
                let down = self.rows_at(*rule);
                self.values[at] = own;
                for ((slope, up), down) in slopes.iter_mut().zip(up).zip(down) {
                    slope[self.home[at].1] = (up - down) / (2.0 * STEP);
                }
            }
            for (mut slope, now) in slopes.into_iter().zip(now) {
                let steep = slope.iter().map(|v| v * v).sum::<f64>().sqrt();
                if !now.is_finite() || !steep.is_finite() {
                    failed = Some(Out::Against);
                    break 'rules;
                }
                if steep < 1e-9 {
                    if now.abs() > CONSISTENT {
                        failed = Some(Out::Against);
                        break 'rules;
                    }
                    continue;
                }
                slope.iter_mut().for_each(|v| *v /= steep);
                let group_now = &mut self.groups[group];
                let mut wanted = -now / steep;
                // Twice, so that rounding leaves nothing of the others in it.
                for _ in 0..2 {
                    for (other, share) in &group_now.basis {
                        let part: f64 = slope.iter().zip(other).map(|(a, b)| a * b).sum();
                        if part != 0.0 {
                            wanted -= part * share;
                            slope
                                .iter_mut()
                                .zip(other)
                                .for_each(|(a, b)| *a -= part * b);
                        }
                    }
                }
                let left = slope.iter().map(|v| v * v).sum::<f64>().sqrt();
                if left < OPEN {
                    if wanted.abs() * steep.min(1.0) > CONSISTENT {
                        failed = Some(Out::Against);
                        break 'rules;
                    }
                    continue;
                }
                slope.iter_mut().for_each(|v| *v /= left);
                let share = wanted / left;
                touched.push((group, group_now.basis.len(), group_now.shift.clone()));
                group_now
                    .shift
                    .iter_mut()
                    .zip(&slope)
                    .for_each(|(shift, v)| *shift += share * v);
                let far = group_now.shift.iter().any(|v| v.abs() > MOVE_MM);
                group_now.basis.push((slope, share));
                decides = true;
                if far {
                    failed = Some(Out::Moves);
                    break 'rules;
                }
            }
        }
        if failed.is_none() && decides {
            return Ok(());
        }
        for (group, length, shift) in touched.into_iter().rev() {
            self.groups[group].basis.truncate(length);
            self.groups[group].shift = shift;
        }
        Err(failed.unwrap_or(Out::Given))
    }
}

/// The rule that an arc brings along.
fn ring(shape: &Shape) -> Option<Rule> {
    match *shape {
        Shape::Arc { end, .. } => Some(Rule::OnRound(end, *shape)),
        _ => None,
    }
}

/// The order in which relations are taken: what makes up the shape first, then what sizes it, and
/// within that as the source lists them. When too much is said, the later one is left out.
fn rank(kind: &str) -> usize {
    [
        "coincident",
        "horizontal",
        "vertical",
        "parallel",
        "perpendicular",
        "collinear",
        "concentric",
        "midpoint",
        "tangent",
        "equal",
        "polygon",
        "symmetry",
        "curvature",
        "distance",
        "linear_diameter",
        "radius",
        "diameter",
        "major_radius",
        "minor_radius",
        "angle",
    ]
    .iter()
    .position(|known| *known == kind)
    .unwrap_or(usize::MAX)
}

fn is_dimension(kind: &str) -> bool {
    rank(kind) >= rank("distance")
}

/// What a reference names.
enum Named {
    Point(usize),
    Curve(Shape),
}

impl Drawing {
    fn named(&self, id: &str) -> Option<Named> {
        let curve = self.curves.get(id).copied().map(Named::Curve);
        curve.or_else(|| self.points.get(id).copied().map(Named::Point))
    }

    /// The ends that two curves share, each with the curve's direction there.
    fn shared_end(&self, a: Shape, b: Shape) -> Option<(Option<Heading>, Option<Heading>)> {
        let ends = |shape: Shape| -> Vec<(usize, Option<Heading>)> {
            match shape {
                Shape::Line(p, q) => vec![
                    (p, Some(Heading::Along(p, q))),
                    (q, Some(Heading::Along(p, q))),
                ],
                Shape::Arc {
                    center, start, end, ..
                } => vec![
                    (start, Some(Heading::Across(center, start))),
                    (end, Some(Heading::Across(center, end))),
                ],
                Shape::Spline { start, end } => [start, end]
                    .iter()
                    .map(|(p, guide)| (*p, guide.map(|guide| Heading::Along(*p, guide))))
                    .collect(),
                _ => Vec::new(),
            }
        };
        let (first, second) = (ends(a), ends(b));
        first.iter().find_map(|(p, one)| {
            second
                .iter()
                .find(|(q, _)| p == q || dist(self.place(*p), self.place(*q)) < SAME_MM)
                .map(|(_, two)| (*one, *two))
        })
    }

    /// A regular polygon: SolidCraft draws a construction circle around it and holds its corners
    /// there, with sides of one length.
    fn polygon(&mut self, ids: &[&str]) -> Result<Vec<Rule>, Out> {
        let other = Out::Unknown("its sides aren't one closed chain of lines");
        let mut sides = Vec::new();
        for id in ids {
            match self.curves.get(*id) {
                Some(Shape::Line(a, b)) => sides.push((*a, *b)),
                _ => return Err(other),
            }
        }
        let mut corners: Vec<usize> = sides.iter().flat_map(|(a, b)| [*a, *b]).collect();
        corners.sort_unstable();
        corners.dedup();
        if !(3..=200).contains(&sides.len()) || corners.len() != sides.len() {
            return Err(other);
        }
        let count = corners.len() as f64;
        let mean =
            |axis: usize| corners.iter().map(|at| self.values[at + axis]).sum::<f64>() / count;
        let place = [mean(0), mean(1)];
        let radius = corners
            .iter()
            .map(|at| dist(self.place(*at), place))
            .sum::<f64>()
            / count;
        let around = Shape::Circle {
            center: self.add(place),
            radius: self.number(radius),
        };
        let even = sides
            .windows(2)
            .map(|pair| Rule::SameLength(pair[0], pair[1]));
        Ok(even
            .chain(corners.iter().map(|at| Rule::OnRound(*at, around)))
            .collect())
    }

    fn measured(&self, rule: Rule) -> f64 {
        self.eye().rows(rule).first().copied().unwrap_or(f64::NAN)
    }

    /// The rules and the command of a relation, or why SolidCraft can't take it.
    fn relation(&self, row: &Value) -> Result<(Vec<Rule>, Value), Out> {
        use Named::{Curve, Point};
        let kind = str_of(row, "type").unwrap_or("");
        let ids: Vec<&str> = arr_of(row, "refs")
            .iter()
            .filter_map(Value::as_str)
            .collect();
        let named: Option<Vec<Named>> = ids.iter().map(|id| self.named(id)).collect();
        let Some(named) = named else {
            return Err(Out::Unknown("it names a curve that isn't in the sketch"));
        };
        let other = Out::Unknown("SolidCraft has nothing with this meaning for these curves");
        let pair = |rules: Vec<Rule>, command: &str| {
            Ok((rules, cmd(command, json!({"a": ids[0], "b": ids[1]}))))
        };
        if is_dimension(kind) {
            return self.dimension(row, kind, &ids, &named);
        }
        match (kind, named.as_slice()) {
            ("coincident", [Point(p), Point(q)]) => {
                pair(vec![Rule::Same(*p, *q)], "sketch.constraint.coincident")
            }
            ("coincident", [Point(p), Curve(c)]) => {
                let rule = match *c {
                    Shape::Line(a, b) => Rule::OnLine(*p, (a, b)),
                    Shape::Ellipse {
                        center,
                        major,
                        minor,
                    } => Rule::OnEllipse(*p, center, major, minor),
                    Shape::Spline { .. } => {
                        return Err(Out::Unknown("a point along a spline can't be tried here"))
                    }
                    round => Rule::OnRound(*p, round),
                };
                pair(vec![rule], "sketch.constraint.coincident")
            }
            ("horizontal", [Curve(Shape::Line(a, b))]) => Ok((
                vec![Rule::Level(*a, *b, 1)],
                cmd("sketch.constraint.horizontal", json!({"line": ids[0]})),
            )),
            ("vertical", [Curve(Shape::Line(a, b))]) => Ok((
                vec![Rule::Level(*a, *b, 0)],
                cmd("sketch.constraint.vertical", json!({"line": ids[0]})),
            )),
            ("horizontal", [Point(p), Point(q)]) => Ok((
                vec![Rule::Level(*p, *q, 1)],
                cmd("sketch.constraint.horizontal", json!({"points": ids})),
            )),
            ("vertical", [Point(p), Point(q)]) => Ok((
                vec![Rule::Level(*p, *q, 0)],
                cmd("sketch.constraint.vertical", json!({"points": ids})),
            )),
            ("parallel", [Curve(Shape::Line(a, b)), Curve(Shape::Line(c, d))]) => pair(
                vec![Rule::Parallel((*a, *b), (*c, *d))],
                "sketch.constraint.parallel",
            ),
            ("perpendicular", [Curve(Shape::Line(a, b)), Curve(Shape::Line(c, d))]) => pair(
                vec![Rule::Square((*a, *b), (*c, *d))],
                "sketch.constraint.perpendicular",
            ),
            ("collinear", [Curve(Shape::Line(a, b)), Curve(Shape::Line(c, d))]) => pair(
                vec![Rule::OnLine(*c, (*a, *b)), Rule::OnLine(*d, (*a, *b))],
                "sketch.constraint.collinear",
            ),
            ("concentric", [Curve(a), Curve(b)]) => match (middle(*a), middle(*b)) {
                (Some(p), Some(q)) if is_round(*a) && is_round(*b) => {
                    pair(vec![Rule::Same(p, q)], "sketch.constraint.concentric")
                }
                (Some(p), Some(q)) => Ok((
                    vec![Rule::Same(p, q)],
                    cmd(
                        "sketch.constraint.coincident",
                        json!({"a": format!("{}.center", ids[0]), "b": format!("{}.center", ids[1])}),
                    ),
                )),
                _ => Err(other),
            },
            ("midpoint", [Point(p), Curve(c)]) => {
                let rule = match *c {
                    Shape::Line(a, b) => Rule::Middle(*p, (a, b)),
                    Shape::Arc { .. } => Rule::MiddleOfArc(*p, *c),
                    _ => return Err(other),
                };
                Ok((
                    vec![rule],
                    cmd(
                        "sketch.constraint.midpoint",
                        json!({"point": ids[0], "line": ids[1]}),
                    ),
                ))
            }
            ("tangent", [Curve(a), Curve(b)]) => {
                let loose = matches!(a, Shape::Spline { .. } | Shape::Ellipse { .. })
                    || matches!(b, Shape::Spline { .. } | Shape::Ellipse { .. });
                let rule = match (self.shared_end(*a, *b), *a, *b) {
                    (_, Shape::Line(..), Shape::Line(..)) => return Err(other),
                    (Some((Some(one), Some(two))), _, _) => Rule::Heads(one, two),
                    _ if loose => {
                        return Err(Out::Unknown(
                            "SolidCraft finds where a spline or an ellipse touches only roughly, so it could move the curve",
                        ))
                    }
                    (_, Shape::Line(p, q), round) | (_, round, Shape::Line(p, q)) => {
                        Rule::LineTouches((p, q), round)
                    }
                    (_, one, two) => Rule::RoundsTouch(one, two),
                };
                pair(vec![rule], "sketch.constraint.tangent")
            }
            ("equal", [Curve(a), Curve(b)]) => {
                let rules = match (*a, *b) {
                    (Shape::Line(p, q), Shape::Line(r, s)) => {
                        vec![Rule::SameLength((p, q), (r, s))]
                    }
                    (
                        Shape::Ellipse {
                            center: c,
                            major: m,
                            minor: r,
                        },
                        Shape::Ellipse {
                            center: d,
                            major: n,
                            minor: s,
                        },
                    ) => vec![Rule::SameLength((c, m), (d, n)), Rule::SameMinor(r, s)],
                    (one, two) if is_round(one) && is_round(two) => {
                        vec![Rule::SameRadius(one, two)]
                    }
                    _ => return Err(other),
                };
                pair(rules, "sketch.constraint.equal")
            }
            ("symmetry", [one, two, Curve(Shape::Line(a, b))]) => {
                let axis = (*a, *b);
                let mut params = json!({"a": ids[0], "b": ids[1], "line": ids[2]});
                let rules = match (one, two) {
                    (Point(p), Point(q)) => vec![Rule::Mirror(*p, *q, axis)],
                    (Curve(Shape::Line(p, q)), Curve(Shape::Line(r, s))) => {
                        params["mode"] = json!("lines");
                        vec![Rule::MirrorLines((*p, *q), (*r, *s), axis)]
                    }
                    (Curve(one), Curve(two)) if is_round(*one) && is_round(*two) => {
                        match (middle(*one), middle(*two)) {
                            (Some(p), Some(q)) => {
                                vec![Rule::Mirror(p, q, axis), Rule::SameRadius(*one, *two)]
                            }
                            _ => return Err(other),
                        }
                    }
                    _ => return Err(other),
                };
                Ok((rules, cmd("sketch.constraint.symmetry", params)))
            }
            ("curvature", [Curve(a), Curve(b)]) => match (*a, *b) {
                (Shape::Arc { center: c, .. }, Shape::Arc { center: d, .. })
                    if self.shared_end(*a, *b).is_some() =>
                {
                    pair(vec![Rule::Same(c, d)], "sketch.constraint.curvature")
                }
                _ => Err(Out::Unknown(
                    "SolidCraft measures the curvature of a spline only roughly, so it could move the curve",
                )),
            },
            _ => Err(other),
        }
    }

    fn dimension(
        &self,
        row: &Value,
        kind: &str,
        ids: &[&str],
        named: &[Named],
    ) -> Result<(Vec<Rule>, Value), Out> {
        use Named::{Curve, Point};
        let other = Out::Unknown("SolidCraft has no dimension with this meaning for these curves");
        let Some(value) = num_of(row, "value").map(f64::abs).filter(|v| v.is_finite()) else {
            return Err(Out::Unknown("it has no value"));
        };
        let done = |rule: Rule, ty: &str| {
            Ok((
                vec![rule],
                cmd("sketch.dimension", json!({"entities": ids, "type": ty})),
            ))
        };
        match (kind, named) {
            ("distance", [Point(p), Point(q)]) => {
                let ways = [
                    ("aligned", "distance", Rule::Apart(*p, *q, value)),
                    (
                        "horizontal",
                        "horizontal",
                        Rule::ApartAlong(*p, *q, 0, value),
                    ),
                    ("vertical", "vertical", Rule::ApartAlong(*p, *q, 1, value)),
                ];
                let stated = str_of(row, "orientation");
                // The value says which way is meant, as long as the source doesn't.
                ways.into_iter()
                    .filter(|(way, _, _)| stated.map_or(true, |stated| stated == *way))
                    .find(|(_, _, rule)| self.measured(*rule).abs() <= VALUE)
                    .map_or(Err(Out::Against), |(_, ty, rule)| {
                        // Two points on one place are coincident, not at a distance.
                        if value <= VALUE {
                            return Err(other);
                        }
                        done(rule, ty)
                    })
            }
            ("distance", [Point(p), Curve(Shape::Line(a, b))]) if value > VALUE => {
                done(Rule::FromLine(*p, (*a, *b), value), "distance")
            }
            ("linear_diameter", [Point(p), Curve(Shape::Line(a, b))]) if value > VALUE => {
                done(Rule::FromLine(*p, (*a, *b), value / 2.0), "diameter")
            }
            ("distance", [Curve(a), Curve(b)]) if is_round(*a) && is_round(*b) => {
                let rule = Rule::Between(*a, *b, value);
                // Only for one circle inside the other is it certain which edges are meant.
                if value <= VALUE || self.measured(rule).abs() > VALUE {
                    return Err(other);
                }
                done(rule, "distance")
            }
            ("radius", [Curve(c)]) if is_round(*c) => done(Rule::Radius(*c, value), "radius"),
            ("diameter", [Curve(c)]) if is_round(*c) => {
                done(Rule::Radius(*c, value / 2.0), "diameter")
            }
            ("major_radius", [Curve(Shape::Ellipse { center, major, .. })]) => {
                done(Rule::Apart(*center, *major, value), "major")
            }
            ("minor_radius", [Curve(Shape::Ellipse { minor, .. })]) => {
                done(Rule::Minor(*minor, value), "minor")
            }
            ("angle", [Curve(Shape::Line(a, b)), Curve(Shape::Line(c, d))]) => {
                let one = sub(self.place(*b), self.place(*a));
                let two = sub(self.place(*d), self.place(*c));
                let turn = cross(one, two).atan2(dot(one, two));
                let value = value.to_radians();
                let half = std::f64::consts::PI;
                let target = [value, -value, half - value, value - half]
                    .into_iter()
                    .find(|target| wrapped(turn - target).abs() <= VALUE);
                match target {
                    // Along one another, the two angles of a pair of lines can't be told apart.
                    Some(target) if value > VALUE && half - value > VALUE => {
                        done(Rule::Angle((*a, *b), (*c, *d), target), "angle")
                    }
                    _ => Err(Out::Unknown(
                        "SolidCraft measures only the angles up to 180 degrees between two lines",
                    )),
                }
            }
            _ => Err(other),
        }
    }
}

fn is_round(shape: Shape) -> bool {
    matches!(shape, Shape::Circle { .. } | Shape::Arc { .. })
}

fn middle(shape: Shape) -> Option<usize> {
    match shape {
        Shape::Circle { center, .. }
        | Shape::Arc { center, .. }
        | Shape::Ellipse { center, .. } => Some(center),
        _ => None,
    }
}

/// A number with the powers of length and angle in it, in mm and radians. A plain number may be
/// one in the design's unit, which SolidCraft doesn't share.
#[derive(Clone, Copy)]
struct Quantity {
    value: f64,
    length: i32,
    angle: i32,
}

impl Quantity {
    fn plain(value: f64) -> Quantity {
        Quantity {
            value,
            length: 0,
            angle: 0,
        }
    }
}

const MOST_BRACKETS: usize = 40;

/// Works out a formula the way both programs do, or gives up where they could differ.
struct Formula<'a> {
    rest: &'a str,
    names: &'a HashMap<String, Quantity>,
}

impl Formula<'_> {
    fn work_out(text: &str, names: &HashMap<String, Quantity>) -> Option<Quantity> {
        // Each open bracket goes one call deeper, so a formula with very many would use up the stack.
        if text.matches('(').count() > MOST_BRACKETS {
            return None;
        }
        let mut formula = Formula { rest: text, names };
        let found = formula.sum()?;
        formula.rest.trim().is_empty().then_some(found)
    }

    fn peek(&mut self) -> Option<char> {
        self.rest = self.rest.trim_start();
        self.rest.chars().next()
    }

    fn take(&mut self, wanted: &[char]) -> Option<char> {
        let found = self.peek().filter(|c| wanted.contains(c))?;
        self.rest = &self.rest[found.len_utf8()..];
        Some(found)
    }

    fn sum(&mut self) -> Option<Quantity> {
        let mut total = self.product()?;
        while let Some(sign) = self.take(&['+', '-']) {
            let next = self.product()?;
            if (next.length, next.angle) != (total.length, total.angle) {
                return None;
            }
            total.value += if sign == '+' { next.value } else { -next.value };
        }
        Some(total)
    }

    fn product(&mut self) -> Option<Quantity> {
        let mut total = self.signed()?;
        while let Some(sign) = self.take(&['*', '/']) {
            let next = self.signed()?;
            let up = if sign == '*' { 1 } else { -1 };
            total = Quantity {
                value: if up == 1 {
                    total.value * next.value
                } else {
                    total.value / next.value
                },
                length: total.length + up * next.length,
                angle: total.angle + up * next.angle,
            };
        }
        Some(total)
    }

    fn signed(&mut self) -> Option<Quantity> {
        let mut sign = 1.0;
        while let Some(found) = self.take(&['+', '-']) {
            if found == '-' {
                sign = -sign;
            }
        }
        let found = self.single()?;
        Some(Quantity {
            value: sign * found.value,
            ..found
        })
    }

    fn word(&mut self) -> &str {
        self.peek();
        let rest = self.rest;
        let end = rest
            .find(|c: char| !(c.is_ascii_alphanumeric() || c == '_'))
            .unwrap_or(rest.len());
        self.rest = &rest[end..];
        &rest[..end]
    }

    fn single(&mut self) -> Option<Quantity> {
        let first = self.peek()?;
        if first == '(' {
            self.take(&['(']);
            let found = self.sum()?;
            self.take(&[')'])?;
            // What follows a bracket without a sign can be read in more than one way.
            return self
                .peek()
                .map_or(true, |c| "+-*/)".contains(c))
                .then_some(found);
        }
        if first.is_ascii_digit() || first == '.' {
            let end = self
                .rest
                .find(|c: char| !(c.is_ascii_digit() || c == '.'))
                .unwrap_or(self.rest.len());
            let number: f64 = self.rest[..end].parse().ok()?;
            self.rest = &self.rest[end..];
            if self.peek().map_or(true, |c| "+-*/)".contains(c)) {
                return Some(Quantity::plain(number));
            }
            let unit = unit_of(self.word())?;
            return Some(Quantity {
                value: number * unit.value,
                ..unit
            });
        }
        let names = self.names;
        let word = self.word().to_string();
        if self.peek() == Some('(') {
            self.take(&['(']);
            let inner = self.sum()?;
            self.take(&[')'])?;
            let turn = (inner.length, inner.angle) == (0, 1);
            return match word.as_str() {
                "sin" if turn => Some(Quantity::plain(inner.value.sin())),
                "cos" if turn => Some(Quantity::plain(inner.value.cos())),
                "tan" if turn => Some(Quantity::plain(inner.value.tan())),
                "abs" => Some(Quantity {
                    value: inner.value.abs(),
                    ..inner
                }),
                "sqrt" if inner.length % 2 == 0 && inner.angle % 2 == 0 => Some(Quantity {
                    value: inner.value.sqrt(),
                    length: inner.length / 2,
                    angle: inner.angle / 2,
                }),
                _ => None,
            };
        }
        if word == "PI" {
            return Some(Quantity::plain(std::f64::consts::PI));
        }
        names.get(&word).copied().or_else(|| unit_of(&word))
    }
}

fn unit_of(word: &str) -> Option<Quantity> {
    let length = |value: f64| {
        Some(Quantity {
            value,
            length: 1,
            angle: 0,
        })
    };
    let angle = |value: f64| {
        Some(Quantity {
            value,
            length: 0,
            angle: 1,
        })
    };
    match word {
        "mm" => length(1.0),
        "cm" => length(10.0),
        "m" => length(1000.0),
        "in" => length(25.4),
        "ft" => length(304.8),
        "deg" => angle(1f64.to_radians()),
        "rad" => angle(1.0),
        _ => None,
    }
}

/// The parameters of the part that are written, by what they come to.
struct Known<'a> {
    parameters: &'a [Value],
    quantities: HashMap<&'a str, Option<&'a str>>,
    written: HashMap<String, Quantity>,
}

impl<'a> Known<'a> {
    fn new(parameters: &'a [Value], out: &[Value]) -> Known<'a> {
        let written: HashSet<&str> = out
            .iter()
            .filter(|command| command["command"] == "parameters.add")
            .filter_map(|command| str_of(&command["params"], "name"))
            .collect();
        let quantities = parameters
            .iter()
            .filter_map(|p| Some((str_of(p, "name")?, str_of(p, "quantity"))))
            .collect();
        let written = parameters
            .iter()
            .filter_map(|p| {
                let name = str_of(p, "name").filter(|name| written.contains(name))?;
                Some((name.to_string(), quantity(p)?))
            })
            .collect();
        Known {
            parameters,
            quantities,
            written,
        }
    }

    /// The formula if it uses only parameters that are written and gives exactly this value.
    fn formula<'f>(&self, text: &'f str, value: Quantity) -> Option<&'f str> {
        let named = expression_names(text).any(|name| self.quantities.contains_key(name));
        let known = expression_names(text)
            .all(|name| !self.quantities.contains_key(name) || self.written.contains_key(name));
        if !named || !known || !is_portable_expression(text, &self.quantities) {
            return None;
        }
        let found = Formula::work_out(text, &self.written)?;
        let same = (found.length, found.angle) == (value.length, value.angle)
            && (found.value - value.value).abs() <= CONSISTENT;
        same.then_some(text)
    }
}

fn quantity(parameter: &Value) -> Option<Quantity> {
    let value = num_of(parameter, "value").filter(|value| value.is_finite())?;
    Some(match str_of(parameter, "quantity") {
        Some("length") => Quantity {
            value,
            length: 1,
            angle: 0,
        },
        Some("angle") => Quantity {
            value: value.to_radians(),
            length: 0,
            angle: 1,
        },
        _ => Quantity::plain(value),
    })
}

/// Whether somebody gave a dimension's parameter this name. Unnamed ones are d1, d2, and so on,
/// which SolidCraft uses for its own.
pub(super) fn is_given_name(name: &str) -> bool {
    let numbered = name
        .strip_prefix('d')
        .is_some_and(|rest| rest.chars().all(|c| c.is_ascii_digit()));
    !numbered
        && name.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
        && name.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')
        && !RESERVED_NAMES.contains(&name)
}

/// A number without the last digits, which only come from the change of units.
fn tidy(value: f64) -> f64 {
    let round = (value * 1e9).round() / 1e9;
    if round.is_finite() && (round - value).abs() < 1e-9 {
        round
    } else {
        value
    }
}

/// What a driving dimension is set to: its parameter if that has a name, its formula, or its number.
/// A named parameter that isn't there yet is added to `out`. The flag says that a formula is lost.
fn value_text(row: &Value, known: &mut Known, out: &mut Vec<Value>) -> (String, bool) {
    let stated = num_of(row, "value").unwrap_or(0.0);
    let turns = str_of(row, "type") == Some("angle");
    let unit = if turns { "deg" } else { "mm" };
    let number = format!("{} {unit}", tidy(stated.abs()));
    let expression = str_of(row, "expression").unwrap_or("");
    let uses_names = expression_names(expression).any(|name| known.quantities.contains_key(name));
    if stated < 0.0 {
        return (number, uses_names);
    }
    let value = Quantity {
        value: if turns { stated.to_radians() } else { stated },
        length: i32::from(!turns),
        angle: i32::from(turns),
    };
    let formula = known.formula(expression, value).map(str::to_string);
    let lost = uses_names && formula.is_none();
    let text = formula.unwrap_or(number);
    let Some(name) = str_of(row, "parameter").filter(|name| is_given_name(name)) else {
        return (text, lost);
    };
    if let Some(there) = known.written.get(name) {
        // The same sketch can be written a second time, for a step of another component.
        let same = (there.length, there.angle) == (value.length, value.angle)
            && (there.value - value.value).abs() <= CONSISTENT;
        return if same {
            (name.to_string(), false)
        } else {
            (text, lost)
        };
    }
    let taken = out
        .iter()
        .any(|command| command["command"] == "parameters.add" && command["params"]["name"] == name);
    if taken {
        return (text, lost);
    }
    let parameter = known
        .parameters
        .iter()
        .find(|p| str_of(p, "name") == Some(name))
        .cloned()
        .unwrap_or_else(
            || json!({"unit": unit, "quantity": if turns { "angle" } else { "length" }}),
        );
    out.push(parameter_command(&parameter, name, &text));
    known.written.insert(name.to_string(), value);
    (name.to_string(), lost)
}

fn spoken(row: &Value) -> String {
    let kind = str_of(row, "type").unwrap_or("relation").replace('_', " ");
    let refs: Vec<&str> = arr_of(row, "refs")
        .iter()
        .filter_map(Value::as_str)
        .collect();
    format!("{kind} ({})", refs.join(", "))
}

fn note(infos: &mut Vec<String>, sketch: &str, rows: &[&Value], why: &str) {
    if rows.is_empty() {
        return;
    }
    let mut names: Vec<String> = rows.iter().take(NAMED).map(|row| spoken(row)).collect();
    if rows.len() > NAMED {
        names.push(format!("and {} more", rows.len() - NAMED));
    }
    infos.push(format!("sketch {sketch}: {why}: {}", names.join(", ")));
}

/// The commands that hold a drawn sketch, to be written before it is finished. The parameters its
/// dimensions bring along go to `out`, so call this before the sketch is started.
pub(super) fn commands(
    item: &Value,
    parameters: &[Value],
    out: &mut Vec<Value>,
    infos: &mut Vec<String>,
) -> Vec<Value> {
    let name = str_of(item, "name").unwrap_or("");
    let centers: Vec<&str> = arr_of(item, "lines")
        .iter()
        .filter(|line| line["centerline"] == true)
        .filter_map(|line| str_of(line, "id"))
        .collect();
    let mut written = Vec::new();
    if !centers.is_empty() {
        written.push(cmd(
            "sketch.centerline",
            json!({"curves": centers, "value": true}),
        ));
    }
    let rows = arr_of(item, "relations");
    if rows.is_empty() {
        return written;
    }
    let Some(mut drawing) = Drawing::of(item) else {
        note(
            infos,
            name,
            &rows.iter().collect::<Vec<_>>(),
            "its curves can't be read here, so these are left out",
        );
        return written;
    };
    let mut left: Vec<(Out, &Value)> = Vec::new();
    let fixed: Vec<&str> = rows
        .iter()
        .filter(|row| str_of(row, "type") == Some("fix"))
        .flat_map(|row| arr_of(row, "refs"))
        .filter_map(Value::as_str)
        .filter(|id| *id != "origin" && drawing.lock(id))
        .collect();
    if !fixed.is_empty() {
        written.push(cmd(
            "sketch.constraint.fix",
            json!({"entities": fixed, "fixed": true}),
        ));
    }
    let mut order: Vec<&Value> = rows
        .iter()
        .filter(|row| str_of(row, "type") != Some("fix"))
        .collect();
    order.sort_by_key(|row| rank(str_of(row, "type").unwrap_or("")));
    let mut found: Vec<(&Value, Vec<Rule>, Value)> = Vec::new();
    for (index, row) in order.into_iter().enumerate() {
        let read = if index >= MAX_RELATIONS {
            Err(Out::TooLarge)
        } else if str_of(row, "type") == Some("polygon") {
            let lines: Vec<&str> = arr_of(row, "refs")
                .iter()
                .filter_map(Value::as_str)
                .collect();
            drawing.polygon(&lines).map(|rules| {
                (
                    rules,
                    cmd("sketch.constraint.polygon", json!({"lines": lines})),
                )
            })
        } else {
            drawing.relation(row)
        };
        match read {
            // Two places that are one point once they are drawn.
            Ok((rules, _))
                if rules
                    .iter()
                    .all(|r| matches!(r, Rule::Same(p, q) if p == q)) => {}
            Ok((rules, command)) => found.push((row, rules, command)),
            Err(why) => left.push((why, row)),
        }
    }
    let rules: Vec<Vec<Rule>> = found.iter().map(|(_, rules, _)| rules.clone()).collect();
    let mut trial = Trial::new(drawing, &rules);
    let mut known = Known::new(parameters, out);
    let mut numbers = Vec::new();
    for (row, rules, mut command) in found {
        let dimension = command["command"] == "sketch.dimension";
        if dimension && row["driven"] == true {
            // It measures, so it can't be in the way.
            command["params"]["driven"] = json!(true);
            written.push(command);
            continue;
        }
        match trial.admit(&rules) {
            Ok(()) => {
                if dimension {
                    let (text, lost) = value_text(row, &mut known, out);
                    if lost {
                        numbers.push(row);
                    }
                    command["params"]["value"] = json!(text);
                    // Where SolidCraft still finds that the others give it, it only measures.
                    command["params"]["if_redundant"] = json!("driven");
                }
                written.push(command);
            }
            // One of several that state one relation of the source: the others are enough.
            Err(Out::Given) if row["part"] == true => {}
            Err(Out::Given) if dimension => {
                command["params"]["driven"] = json!(true);
                written.push(command);
                left.push((Out::Given, row));
            }
            Err(why) => left.push((why, row)),
        }
    }
    let of = |wanted: fn(&Value) -> bool, out: Out| -> Vec<&Value> {
        left.iter()
            .filter(|(why, row)| *why == out && wanted(row))
            .map(|(_, row)| *row)
            .collect()
    };
    fn sizes(row: &Value) -> bool {
        is_dimension(str_of(row, "type").unwrap_or(""))
    }
    fn holds(row: &Value) -> bool {
        !sizes(row)
    }
    fn any(_: &Value) -> bool {
        true
    }
    let reasons = [
        (
            of(holds, Out::Given),
            "left out, because the others already give it",
        ),
        (
            of(sizes, Out::Given),
            "written as a driven dimension, because the others already give it",
        ),
        (
            of(any, Out::Against),
            "left out, because it doesn't agree with the others or with the curves",
        ),
        (
            of(any, Out::Moves),
            "left out, because solving it would move a curve",
        ),
        (
            of(any, Out::TooLarge),
            "left out, because the sketch is too large to try it here",
        ),
    ];
    let mut unknown: Vec<&'static str> = Vec::new();
    for (why, _) in &left {
        if let Out::Unknown(why) = why {
            if !unknown.contains(why) {
                unknown.push(*why);
            }
        }
    }
    for (rows, why) in reasons {
        note(infos, name, &rows, why);
    }
    for why in unknown {
        note(
            infos,
            name,
            &of(any, Out::Unknown(why)),
            &format!("left out, because {why}"),
        );
    }
    note(
        infos,
        name,
        &numbers,
        "set to a number, because the formula uses something that isn't exported",
    );
    written
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A rectangle of 40 x 30 mm on the origin, with a circle of 5 mm in its middle.
    fn plate(relations: Value) -> Value {
        json!({"kind": "sketch", "id": "t1", "name": "Plate", "plane": {"standard": "XY"},
            "lines": [
                {"id": "l1", "start": [0, 0], "end": [40, 0]},
                {"id": "l2", "start": [40, 0], "end": [40, 30]},
                {"id": "l3", "start": [40, 30], "end": [0, 30]},
                {"id": "l4", "start": [0, 30], "end": [0, 0]}],
            "circles": [{"id": "c1", "center": [20, 15], "radius_mm": 5}],
            "arcs": [], "points": [], "relations": relations})
    }

    fn width() -> Value {
        json!([{"name": "Width", "kind": "user", "expression": "20 mm", "unit": "mm",
                "quantity": "length", "value": 20.0}])
    }

    /// The commands that hold the sketch, the parameters it added, and the notes.
    fn held(sketch: &Value, parameters: &Value) -> (Vec<Value>, Vec<Value>, Vec<String>) {
        let mut out = Vec::new();
        emit_parameters(parameters.as_array().unwrap(), &mut out, &mut Vec::new());
        let before = out.len();
        let mut infos = Vec::new();
        let written = commands(sketch, parameters.as_array().unwrap(), &mut out, &mut infos);
        (written, out.split_off(before), infos)
    }

    fn ids(commands: &[Value]) -> Vec<&str> {
        commands
            .iter()
            .filter_map(|command| str_of(command, "command"))
            .map(|id| id.trim_start_matches("sketch."))
            .collect()
    }

    #[test]
    fn constraints_come_before_dimensions_and_name_curves_and_points() {
        let sketch = plate(json!([
            {"type": "distance", "refs": ["l1.start", "l1.end"], "value": 40},
            {"type": "horizontal", "refs": ["l1"]},
            {"type": "parallel", "refs": ["l1", "l3"]},
            {"type": "perpendicular", "refs": ["l1", "l2"]},
            {"type": "vertical", "refs": ["l4.start", "l4.end"]},
            {"type": "diameter", "refs": ["c1"], "value": 10}]));
        let (written, added, infos) = held(&sketch, &json!([]));
        assert_eq!(
            ids(&written),
            [
                "constraint.horizontal",
                "constraint.vertical",
                "constraint.parallel",
                "constraint.perpendicular",
                "dimension",
                "dimension"
            ]
        );
        assert_eq!(
            written[1]["params"],
            json!({"points": ["l4.start", "l4.end"]})
        );
        assert_eq!(
            written[4]["params"],
            json!({"entities": ["l1.start", "l1.end"], "type": "distance", "value": "40 mm",
                   "if_redundant": "driven"})
        );
        assert_eq!(written[5]["params"]["value"], "10 mm");
        assert!(added.is_empty() && infos.is_empty(), "{infos:?}");
    }

    #[test]
    fn what_the_others_already_give_is_left_out_and_named() {
        let sketch = plate(json!([
            {"type": "horizontal", "refs": ["l1"]},
            {"type": "horizontal", "refs": ["l3"]},
            {"type": "parallel", "refs": ["l1", "l3"]},
            {"type": "distance", "refs": ["l1.start", "l1.end"], "value": 40},
            {"type": "distance", "refs": ["l1.end", "l1.start"], "value": 40},
            {"type": "equal", "refs": ["l1", "l3"], "part": true},
            {"type": "equal", "refs": ["l1", "l3"], "part": true}]));
        let (written, _, infos) = held(&sketch, &json!([]));
        assert_eq!(
            ids(&written),
            [
                "constraint.horizontal",
                "constraint.horizontal",
                "constraint.equal",
                "dimension",
                "dimension"
            ]
        );
        assert_eq!(written[4]["params"]["driven"], true);
        assert!(written[4]["params"].get("value").is_none());
        assert_eq!(infos.len(), 2, "{infos:?}");
        assert!(infos[0].contains("left out") && infos[0].contains("parallel (l1, l3)"));
        assert!(infos[1].contains("driven") && infos[1].contains("distance (l1.end, l1.start)"));
    }

    #[test]
    fn nothing_that_would_move_a_curve_is_written() {
        let sketch = plate(json!([
            {"type": "distance", "refs": ["l1.start", "l1.end"], "value": 40.00005},
            {"type": "distance", "refs": ["l2.start", "l2.end"], "value": 31},
            {"type": "radius", "refs": ["c1"], "value": 6},
            {"type": "equal", "refs": ["l1", "l2"]},
            {"type": "coincident", "refs": ["c1.center", "origin"]}]));
        let (written, _, infos) = held(&sketch, &json!([]));
        assert!(written.is_empty(), "{written:?}");
        assert!(!infos.is_empty());
    }

    #[test]
    fn a_formula_is_kept_only_when_it_gives_the_same_length() {
        let size = |expression: &str| {
            let sketch = plate(json!([{"type": "distance", "refs": ["l1.start", "l1.end"],
                "value": 40, "expression": expression, "parameter": "d1"}]));
            let (written, added, infos) = held(&sketch, &width());
            assert!(added.is_empty());
            (written[0]["params"]["value"].clone(), infos.len())
        };
        assert_eq!(size("Width * 2"), (json!("Width * 2"), 0));
        assert_eq!(
            size("(Width + 1 cm) * 2 - 20 mm"),
            (json!("(Width + 1 cm) * 2 - 20 mm"), 0)
        );
        assert_eq!(size("40 mm"), (json!("40 mm"), 0));
        // 20 is 20 of the design's unit, whatever that is.
        assert_eq!(size("Width + 20"), (json!("40 mm"), 1));
        assert_eq!(size("Width * 3"), (json!("40 mm"), 1));
        // Brackets inside brackets by the thousand would use up the stack.
        let deep = |count: usize| format!("{}Width * 2{}", "(".repeat(count), ")".repeat(count));
        assert_eq!(size(&deep(MOST_BRACKETS)), (json!(deep(MOST_BRACKETS)), 0));
        assert_eq!(size(&deep(1_000_000)), (json!("40 mm"), 1));
    }

    #[test]
    fn a_named_dimension_brings_its_parameter_along_once() {
        let sketch = plate(json!([
            {"type": "distance", "refs": ["l1.start", "l1.end"], "value": 40,
             "expression": "Width * 2", "parameter": "Length", "orientation": "horizontal"}]));
        let mut out = Vec::new();
        let parameters = width();
        let parameters = parameters.as_array().unwrap();
        emit_parameters(parameters, &mut out, &mut Vec::new());
        for _ in 0..2 {
            let written = commands(&sketch, parameters, &mut out, &mut Vec::new());
            assert_eq!(written[0]["params"]["type"], "horizontal");
        }
        assert_eq!(out[1]["params"]["name"], "Length");
        assert_eq!(out[1]["params"]["expression"], "Width * 2");
        // The source doesn't list it here, so the second time the formula stands in.
        assert_eq!(out.len(), 2, "{out:?}");
    }

    #[test]
    fn a_driven_dimension_stays_driven() {
        let sketch = plate(json!([
            {"type": "angle", "refs": ["l1", "l2"], "value": 90, "driven": true}]));
        let (written, _, infos) = held(&sketch, &json!([]));
        assert_eq!(
            written[0]["params"],
            json!({"entities": ["l1", "l2"], "type": "angle", "driven": true})
        );
        assert!(infos.is_empty());
    }

    #[test]
    fn a_fixed_curve_leaves_nothing_to_decide() {
        let sketch = plate(json!([
            {"type": "horizontal", "refs": ["l1"]},
            {"type": "fix", "refs": ["l1"], "why": "projected"}]));
        let (written, _, infos) = held(&sketch, &json!([]));
        assert_eq!(ids(&written), ["constraint.fix"]);
        assert_eq!(
            written[0]["params"],
            json!({"entities": ["l1"], "fixed": true})
        );
        assert_eq!(infos.len(), 1);
    }

    #[test]
    fn a_line_and_an_arc_are_tangent_where_they_meet() {
        let sketch = json!({"name": "Slot", "plane": {"standard": "XY"},
            "lines": [{"id": "l1", "start": [0, 5], "end": [20, 5]},
                      {"id": "l2", "start": [20, -5], "end": [0, -5]}],
            "arcs": [{"id": "a1", "center": [20, 0], "start": [20, 5], "end": [20, -5],
                      "radius_mm": 5, "sweep_deg": -180}],
            "circles": [], "points": [], "relations": [
                {"type": "tangent", "refs": ["l1", "a1"]},
                {"type": "tangent", "refs": ["a1", "l2"]},
                {"type": "radius", "refs": ["a1"], "value": 5}]});
        let (written, _, infos) = held(&sketch, &json!([]));
        assert_eq!(
            ids(&written),
            ["constraint.tangent", "constraint.tangent", "dimension"]
        );
        assert!(infos.is_empty(), "{infos:?}");
    }

    #[test]
    fn mirrored_lines_and_a_polygon_have_their_own_forms() {
        let sketch = json!({"name": "Forms", "plane": {"standard": "XY"},
            "lines": [{"id": "l1", "start": [0, 0], "end": [0, 10], "construction": true, "centerline": true},
                      {"id": "l2", "start": [5, 0], "end": [8, 10]},
                      {"id": "l3", "start": [-5, 0], "end": [-6.5, 5]},
                      {"id": "l4", "start": [30, 0], "end": [40, 0]},
                      {"id": "l5", "start": [40, 0], "end": [40, 10]},
                      {"id": "l6", "start": [40, 10], "end": [30, 10]},
                      {"id": "l7", "start": [30, 10], "end": [30, 0]}],
            "arcs": [], "circles": [], "points": [], "relations": [
                {"type": "polygon", "refs": ["l4", "l5", "l6", "l7"]},
                {"type": "symmetry", "refs": ["l2", "l3", "l1"]},
                {"type": "polygon", "refs": ["l1", "l2", "l3"]}]});
        let (written, _, infos) = held(&sketch, &json!([]));
        assert_eq!(
            ids(&written),
            ["centerline", "constraint.polygon", "constraint.symmetry"]
        );
        assert_eq!(written[2]["params"]["mode"], "lines");
        assert_eq!(infos.len(), 1);
        assert!(infos[0].contains("closed chain"), "{infos:?}");
    }

    #[test]
    fn a_spline_is_held_only_where_that_is_certain() {
        let sketch = json!({"name": "Curve", "plane": {"standard": "XY"},
            "lines": [{"id": "l1", "start": [-10, 0], "end": [0, 0]}],
            "arcs": [], "circles": [], "points": [{"id": "p9", "position": [10, 5]}],
            "splines": [{"id": "s1", "degree": 2, "points": [[0, 0], [10, 0], [20, 10]],
                         "knots": [0, 0, 0, 1, 1, 1]}],
            "relations": [
                {"type": "coincident", "refs": ["l1.end", "s1.start"], "part": true},
                {"type": "tangent", "refs": ["l1", "s1"]},
                {"type": "curvature", "refs": ["l1", "s1"]},
                {"type": "coincident", "refs": ["p9", "s1"]}]});
        let (written, _, infos) = held(&sketch, &json!([]));
        assert_eq!(
            ids(&written),
            ["constraint.coincident", "constraint.tangent"]
        );
        assert_eq!(infos.len(), 2, "{infos:?}");
    }

    #[test]
    fn plain_forms_of_a_spline_have_their_own_commands() {
        let spline = |id: &str, key: &str, form: Value| {
            let mut spline = json!({"id": id, "degree": 1, "points": [[0, 0], [1, 1]],
                "knots": [0, 0, 1, 1], "construction": true});
            spline[key] = form;
            spline_command(&spline, "sketch S").unwrap()
        };
        let ellipse = spline(
            "e1",
            "ellipse",
            json!({"center": [0, 0], "major": [9, 0], "minor_radius": 3}),
        );
        assert_eq!(ellipse["command"], "sketch.ellipse");
        assert_eq!(
            ellipse["params"],
            json!({"center": [0, 0], "major": [9, 0], "minor_radius": 3, "axes": false, "construction": true})
        );
        let conic = spline(
            "n1",
            "conic",
            json!({"start": [0, 0], "end": [9, 0], "apex": [4, 4], "rho": 0.5}),
        );
        assert_eq!(conic["command"], "sketch.conic");
        let fitted = spline("s1", "fit_points", json!([[0, 0], [1, 1]]));
        assert_eq!(fitted["command"], "sketch.spline.fit_point");
        assert_eq!(fitted["params"]["points"], json!([[0, 0], [1, 1]]));
    }

    #[test]
    fn two_components_with_one_parameter_name_keep_their_own() {
        let sketch = plate(
            json!([{"type": "distance", "refs": ["l1.start", "l1.end"], "value": 40,
            "expression": "40 mm", "parameter": "Length"}]),
        );
        let mut out = Vec::new();
        emit_sketch(&sketch, &[], &mut out, &mut Vec::new()).unwrap();
        for (id, name) in [(1, "Length"), (2, "Length_Lid")] {
            let names = BTreeMap::from([("Length".to_string(), name.to_string())]);
            let own = qualify_commands(&out, id, "Part", &names);
            assert_eq!(own[0]["params"]["name"], json!(name));
            let size = own
                .iter()
                .find(|command| command["command"] == "sketch.dimension")
                .unwrap();
            assert_eq!(size["params"]["value"], json!(name));
            assert_eq!(size["params"]["entities"], json!(["l1.start", "l1.end"]));
        }
    }
}
