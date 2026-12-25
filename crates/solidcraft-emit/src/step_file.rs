//! Several stored bodies in one STEP file.
//!
//! SolidCraft keeps the last 500 files it has read, so a design made of more files than that is read
//! from the start each time it is built. The files of one part differ only in their shapes and
//! colors: those go into the first file, and everything else has to be the same in all of them.
//!
//! Surface bodies go together too, apart from the solids, when a part has many of them. SolidCraft makes
//! one body of each `SHELL_BASED_SURFACE_MODEL` and gives it the name the file states.

use std::collections::{HashMap, HashSet};

const SHAPES: &str = "ADVANCED_BREP_SHAPE_REPRESENTATION('',(";
const STYLES: &str = "MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',(";

/// The most text put together. Larger files are read at the same time when they are apart.
const LARGEST: usize = 2_000_000;

/// Up to this many surface bodies keep a file each. The add-in's `step_groups.py` has both numbers too.
const FEW_SURFACES: usize = 20;
/// The most surface bodies in one file, whatever its size: a design of thousands is held up by the
/// number of its files.
const MOST_SURFACES: usize = 500;

/// The records of a file: each number with the text behind its equals sign.
struct File<'a> {
    /// All text up to and with `DATA;`.
    head: &'a str,
    order: Vec<u64>,
    records: HashMap<u64, &'a str>,
    /// The record that lists the shapes, and the one that lists their colors. Surfaces can have none.
    lists: Vec<Listed>,
    /// Whether the shapes are surface bodies and not solids.
    surfaces: bool,
    /// The records of the shapes and their colors.
    shapes: HashSet<u64>,
    /// The other records with numbers that don't depend on the file: product, units, material.
    rest: Vec<String>,
}

/// A record that lists others: its number, those it lists, and the context behind them.
struct Listed {
    number: u64,
    /// The text up to its first item.
    start: String,
    items: Vec<u64>,
    /// What a list of surfaces names beside them, such as the origin.
    also: Vec<u64>,
    context: u64,
}

fn is_solid(record: &str) -> bool {
    record.starts_with("MANIFOLD_SOLID_BREP(") || record.starts_with("BREP_WITH_VOIDS(")
}

fn is_surface(record: &str) -> bool {
    record.starts_with("SHELL_BASED_SURFACE_MODEL(")
}

/// The number at the start of the text behind a `#`, and what follows it.
fn split_number(text: &str) -> Option<(u64, &str)> {
    let end = text
        .find(|c: char| !c.is_ascii_digit())
        .unwrap_or(text.len());
    Some((text[..end].parse().ok()?, &text[end..]))
}

/// The text of a record with each reference replaced. `None` when `new` knows no number for one.
/// Quoted text stays as it is.
fn renumbered(record: &str, new: impl Fn(u64) -> Option<u64>) -> Option<String> {
    let mut out = String::with_capacity(record.len() + 16);
    for (index, piece) in record.split('\'').enumerate() {
        if index > 0 {
            out.push('\'');
        }
        if index % 2 == 1 {
            out.push_str(piece);
            continue;
        }
        let mut parts = piece.split('#');
        out.push_str(parts.next().unwrap_or(""));
        for part in parts {
            let (number, behind) = split_number(part)?;
            out.push('#');
            out.push_str(&new(number)?.to_string());
            out.push_str(behind);
        }
    }
    Some(out)
}

fn references(record: &str) -> Vec<u64> {
    record
        .split('\'')
        .step_by(2)
        .flat_map(|piece| piece.split('#').skip(1))
        .filter_map(|part| split_number(part).map(|(number, _)| number))
        .collect()
}

/// Whether quoted text is the time of the export, as Fusion writes it into the product:
/// `2026-01-31-20-58-48-723`.
fn is_time(text: &str) -> bool {
    text.matches('-').count() == 6 && text.chars().all(|c| c.is_ascii_digit() || c == '-')
}

/// The record without the time of the export, on one line.
fn without_time(record: &str) -> String {
    let pieces: Vec<&str> = record
        .split('\'')
        .enumerate()
        .map(|(index, piece)| {
            if index % 2 == 1 && is_time(piece) {
                ""
            } else {
                piece
            }
        })
        .collect();
    let line = pieces.join("'");
    line.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// A record that starts with a text and a list, read as such.
fn read_list(number: u64, record: &str) -> Option<Listed> {
    let (_, behind) = record.split_once('(')?;
    let (_, behind) = behind.trim_start().strip_prefix('\'')?.split_once('\'')?;
    let behind = behind.trim_start().strip_prefix(',')?;
    let behind = behind.trim_start().strip_prefix('(')?;
    let start = record[..record.len() - behind.len()].to_string();
    let (items, context) = behind.split_once(')')?;
    let context = context.trim().strip_prefix(',')?.strip_suffix(')')?;
    let number_of = |text: &str| -> Option<u64> { text.trim().strip_prefix('#')?.parse().ok() };
    Some(Listed {
        number,
        start,
        items: items.split(',').map(number_of).collect::<Option<_>>()?,
        also: Vec::new(),
        context: number_of(context)?,
    })
}

/// The only record that starts as `start` does, read as a list.
fn listed(order: &[u64], records: &HashMap<u64, &str>, start: &str) -> Option<Listed> {
    let kind = &start[..=start.find('(')?];
    let mut found = order.iter().filter(|n| records[*n].starts_with(kind));
    let number = *found.next()?;
    if found.next().is_some() || !records[&number].starts_with(start) {
        return None;
    }
    read_list(number, records[&number])
}

/// The list of the surface bodies in a file, and the one of their colors if it has one. The first is a
/// representation of any kind, as long as it's the only one that lists a surface.
fn surface_lists(order: &[u64], records: &HashMap<u64, &str>) -> Option<Vec<Listed>> {
    let mut found = Vec::new();
    for number in order {
        let kind = records[number].split('(').next().unwrap_or("").trim();
        if !kind.ends_with("SHAPE_REPRESENTATION") {
            continue;
        }
        let surface = |item: &u64| records.get(item).is_some_and(|record| is_surface(record));
        let shapes = references(records[number]);
        if !shapes.iter().any(surface) {
            continue;
        }
        let mut list = read_list(*number, records[number])?;
        (list.items, list.also) = list.items.iter().copied().partition(surface);
        found.push(list);
    }
    if found.len() != 1 {
        return None;
    }
    let kind = &STYLES[..=STYLES.find('(')?];
    if order.iter().any(|n| records[n].starts_with(kind)) {
        found.push(listed(order, records, STYLES)?);
    }
    Some(found)
}

impl<'a> File<'a> {
    /// `None` when the file isn't built the way Fusion writes one part of solids, or of surfaces.
    fn read(text: &'a str) -> Option<Self> {
        let start = text.find("DATA;")? + "DATA;".len();
        let (head, data) = text.split_at(start);
        let mut order = Vec::new();
        let mut records: HashMap<u64, &str> = HashMap::new();
        let mut from = 0;
        let mut quoted = false;
        let mut ended = false;
        for (at, c) in data.char_indices() {
            match c {
                '\'' => quoted = !quoted,
                ';' if !quoted => {
                    let record = data[from..at].trim();
                    from = at + 1;
                    if record == "ENDSEC" {
                        ended = true;
                        break;
                    }
                    let (number, body) = record.strip_prefix('#')?.split_once('=')?;
                    let number: u64 = number.trim().parse().ok()?;
                    let body = body.trim();
                    // A comment could hold anything, and a second record would be ambiguous.
                    let comment = body
                        .split('\'')
                        .step_by(2)
                        .any(|piece| piece.contains("/*"));
                    if comment || records.insert(number, body).is_some() {
                        return None;
                    }
                    order.push(number);
                }
                _ => {}
            }
        }
        if !ended {
            return None;
        }
        let surfaces = !records.values().any(|record| is_solid(record));
        let is_shape: fn(&str) -> bool = if surfaces { is_surface } else { is_solid };
        let lists = if surfaces {
            surface_lists(&order, &records)?
        } else {
            vec![
                listed(&order, &records, SHAPES)?,
                listed(&order, &records, STYLES)?,
            ]
        };
        // A shape that isn't listed would be lost, and anything else that is listed misread.
        let shapes = records.values().filter(|record| is_shape(record)).count();
        let known = |item: &u64| records.get(item).is_some_and(|record| is_shape(record));
        if shapes != lists[0].items.len() || !lists[0].items.iter().all(known) {
            return None;
        }
        let mut shapes = HashSet::new();
        let mut queue: Vec<u64> = lists.iter().flat_map(|list| list.items.clone()).collect();
        while let Some(number) = queue.pop() {
            let record = records.get(&number)?;
            if shapes.insert(number) {
                queue.extend(references(record));
            }
        }
        // The lists are 0 and 1. A reference into the shapes finds no number here.
        let mut place: HashMap<u64, u64> = HashMap::new();
        for (index, list) in lists.iter().enumerate() {
            place.insert(list.number, index as u64);
        }
        let mut others = Vec::new();
        for number in &order {
            if !shapes.contains(number) && !place.contains_key(number) {
                place.insert(*number, others.len() as u64 + 2);
                others.push(*number);
            }
        }
        let mut rest = Vec::new();
        for number in &others {
            let record = renumbered(records[number], |n| place.get(&n).copied())?;
            rest.push(without_time(&record));
        }
        for list in &lists {
            rest.push(without_time(&list.start));
            for item in list.also.iter().chain([&list.context]) {
                rest.push(place.get(item)?.to_string());
            }
        }
        Some(File {
            head,
            order,
            records,
            lists,
            surfaces,
            shapes,
            rest,
        })
    }
}

/// One file with the shapes of all `files`, in order. They have the same `rest`.
fn merged(files: &[&File]) -> Option<String> {
    let (first, others) = files.split_first()?;
    // Without a free number above the highest one, the files stay apart.
    let mut next = first.order.iter().max()?.checked_add(1)?;
    let mut lists: Vec<Vec<u64>> = first.lists.iter().map(|list| list.items.clone()).collect();
    let mut added = String::new();
    for file in others {
        let mut new = HashMap::new();
        for number in file.order.iter().filter(|n| file.shapes.contains(*n)) {
            new.insert(*number, next);
            next = next.checked_add(1)?;
        }
        for number in file.order.iter().filter(|n| file.shapes.contains(*n)) {
            let record = renumbered(file.records[number], |n| new.get(&n).copied())?;
            added.push_str(&format!("#{}={record};\n", new[number]));
        }
        for (all, list) in lists.iter_mut().zip(&file.lists) {
            all.extend(list.items.iter().map(|item| new[item]));
        }
    }
    let mut out = String::with_capacity(added.len() + LARGEST / 4);
    out.push_str(first.head);
    out.push('\n');
    for number in &first.order {
        let record = match first.lists.iter().position(|list| list.number == *number) {
            Some(index) => {
                let list = &first.lists[index];
                let items = lists[index].iter().chain(&list.also);
                let items: Vec<String> = items.map(|n| format!("#{n}")).collect();
                format!("{}{}),#{})", list.start, items.join(","), list.context)
            }
            None => first.records[number].to_string(),
        };
        out.push_str(&format!("#{number}={record};\n"));
    }
    out.push_str(&added);
    out.push_str("ENDSEC;\nEND-ISO-10303-21;\n");
    Some(out)
}

/// Put files together: for each new file, which of `texts` it holds and its text. A file with
/// anything of its own but shapes and their colors, such as another unit or material, and one for
/// which `alone` is set, stays as it is. So do surfaces when there are only a few.
pub fn together(texts: Vec<String>, alone: &[bool]) -> Vec<(Vec<usize>, String)> {
    let mut files: Vec<Option<File>> = texts
        .iter()
        .zip(alone)
        .map(|(text, alone)| if *alone { None } else { File::read(text) })
        .collect();
    let sheets = files.iter().flatten().filter(|file| file.surfaces).count();
    if sheets <= FEW_SURFACES {
        for file in &mut files {
            if file.as_ref().is_some_and(|file| file.surfaces) {
                *file = None;
            }
        }
    }
    let mut groups: Vec<(usize, Vec<usize>)> = Vec::new();
    for (index, file) in files.iter().enumerate() {
        let size = texts[index].len();
        let fits = |(sum, group): &(usize, Vec<usize>)| -> bool {
            let (Some(file), Some(first)) = (file, &files[group[0]]) else {
                return false;
            };
            let room = if file.surfaces {
                group.len() < MOST_SURFACES
            } else {
                *sum + size <= LARGEST
            };
            room && file.surfaces == first.surfaces && file.rest == first.rest
        };
        match groups.iter().position(fits) {
            Some(found) => {
                groups[found].0 += size;
                groups[found].1.push(index);
            }
            None => groups.push((size, vec![index])),
        }
    }
    let mut out = Vec::new();
    for (_, group) in groups {
        let parts: Vec<&File> = group.iter().filter_map(|n| files[*n].as_ref()).collect();
        let text = if group.len() > 1 {
            merged(&parts)
        } else {
            None
        };
        match text {
            Some(text) => out.push((group, text)),
            None => out.extend(group.into_iter().map(|n| (vec![n], texts[n].clone()))),
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A file as Fusion writes it, with its numbers moved up by `offset`.
    fn file(name: &str, offset: u64, time: &str, color: &str, unit: &str) -> String {
        let data = format!(
            "#10=MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',(#12),#16);\n\
             #11=ADVANCED_BREP_SHAPE_REPRESENTATION('',(#13),#16);\n\
             #12=STYLED_ITEM('',(#15),#13);\n\
             #13=MANIFOLD_SOLID_BREP('{name}',#14);\n\
             #14=CLOSED_SHELL('a; #7 b',());\n\
             #15=COLOUR_RGB('{color}',1.,0.,0.);\n\
             #16=(\nLENGTH_UNIT()\nSI_UNIT({unit},.METRE.)\n);\n\
             #17=PRODUCT('{time}','FusionComponent',$,(#11));\n"
        );
        let data = renumbered(&data, |n| Some(n + offset)).unwrap();
        format!("ISO-10303-21;\nHEADER;\nENDSEC;\n\nDATA;\n{data}ENDSEC;\nEND-ISO-10303-21;\n")
    }

    const TIME: &str = "2026-01-31-20-58-48-723";
    const LATER: &str = "2026-01-31-20-58-49-5";

    #[test]
    fn solids_and_colors_of_all_files_end_up_in_one() {
        let one = file("Case", 0, TIME, "Red", ".MILLI.");
        let two = file("Lid", 40, LATER, "Blue", ".MILLI.");
        let found = together(vec![one, two], &[false, false]);
        assert_eq!(found.len(), 1);
        assert_eq!(found[0].0, [0, 1]);
        let text = &found[0].1;
        assert!(text.starts_with("ISO-10303-21;\nHEADER;"));
        let all = File::read(text).unwrap();
        assert_eq!(all.lists[0].items, [13, 19]);
        assert_eq!(all.lists[1].items, [12, 18]);
        assert_eq!(all.lists[0].context, 16);
        assert_eq!(all.records[&19], "MANIFOLD_SOLID_BREP('Lid',#20)");
        assert_eq!(all.records[&18], "STYLED_ITEM('',(#21),#19)");
        // Quoted text is no reference.
        assert_eq!(all.records[&20], "CLOSED_SHELL('a; #7 b',())");
        assert_eq!(all.records[&21], "COLOUR_RGB('Blue',1.,0.,0.)");
        // One product and one unit are left.
        assert_eq!(all.order.len(), 8 + 4);
        assert_eq!(text.matches("PRODUCT(").count(), 1);
    }

    /// A file with one surface body, with its numbers moved up by `offset`.
    fn sheet(name: &str, offset: u64) -> String {
        let data = format!(
            "#11=MANIFOLD_SURFACE_SHAPE_REPRESENTATION('',(#13,#17),#16);\n\
             #13=SHELL_BASED_SURFACE_MODEL('{name}',(#14));\n#14=OPEN_SHELL('',());\n\
             #16=REPRESENTATION_CONTEXT('','3D');\n#17=AXIS2_PLACEMENT_3D('',$,$,$);\n"
        );
        let data = renumbered(&data, |n| Some(n + offset)).unwrap();
        format!("ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n{data}ENDSEC;\nEND-ISO-10303-21;\n")
    }

    #[test]
    fn many_surfaces_share_files_of_up_to_500() {
        let sizes = |count: u64| -> Vec<usize> {
            let texts: Vec<String> = (0..count).map(|n| sheet(&format!("S{n}"), n)).collect();
            let alone = vec![false; texts.len()];
            let groups = together(texts, &alone);
            groups.iter().map(|(members, _)| members.len()).collect()
        };
        assert_eq!(sizes(20), [1; 20]);
        assert_eq!(sizes(30), [30]);
        assert_eq!(sizes(1200), [500, 500, 200]);
    }

    #[test]
    fn a_file_of_surfaces_lists_each_once_and_holds_no_solid() {
        let mut texts: Vec<String> = (0..21).map(|n| sheet(&format!("S{n}"), 3 * n)).collect();
        let solid = file("Case", 0, TIME, "Red", ".MILLI.");
        texts.insert(5, solid.clone());
        let found = together(texts, &[false; 22]);
        assert_eq!(found.len(), 2);
        assert!(found.contains(&(vec![5], solid)));
        let (members, text) = &found[0];
        assert_eq!(members.len(), 21);
        let all = File::read(text).unwrap();
        assert!(all.surfaces);
        assert_eq!(all.lists[0].items.len(), 21);
        // The origin is there once, behind the surfaces.
        assert_eq!(all.lists[0].also, [17]);
        for (at, number) in all.lists[0].items.iter().enumerate() {
            let label = format!("SHELL_BASED_SURFACE_MODEL('S{at}',");
            assert!(
                all.records[number].starts_with(&label),
                "{}",
                all.records[number]
            );
        }
    }

    #[test]
    fn files_that_differ_in_more_than_their_shapes_stay_apart() {
        let one = file("Case", 0, TIME, "Red", ".MILLI.");
        let others = [
            file("Lid", 40, TIME, "Red", "$"),
            one.replace("FusionComponent", "Something else"),
            one.replace("MANIFOLD_SOLID_BREP", "SHELL_BASED_SURFACE_MODEL"),
            one.replace("SI_UNIT(", "SI_UNIT(/* ; */"),
            one.replace("ENDSEC;\nEND-ISO-10303-21;\n", ""),
        ];
        for other in others {
            let texts = vec![one.clone(), other.clone(), one.clone()];
            let found = together(texts, &[false; 3]);
            assert_eq!(found.len(), 2, "{other}");
            assert_eq!(found[0].0, [0, 2]);
            assert_eq!(found[1], (vec![1], other));
        }
        let found = together(vec![one.clone(), one.clone()], &[false, true]);
        assert_eq!(found, [(vec![0], one.clone()), (vec![1], one)]);
    }
}
