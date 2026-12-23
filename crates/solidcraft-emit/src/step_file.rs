//! Several stored bodies in one STEP file.
//!
//! SolidCraft keeps the last 500 files it has read, so a design made of more files than that is read
//! from the start each time it is built. The files of one part differ only in their shapes and
//! colors: those go into the first file, and everything else has to be the same in all of them.

use std::collections::{HashMap, HashSet};

const SHAPES: &str = "ADVANCED_BREP_SHAPE_REPRESENTATION('',(";
const STYLES: &str = "MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',(";

/// The most text put together. Larger files are read at the same time when they are apart.
const LARGEST: usize = 2_000_000;

/// The records of a file: each number with the text behind its equals sign.
struct File<'a> {
    /// All text up to and with `DATA;`.
    head: &'a str,
    order: Vec<u64>,
    records: HashMap<u64, &'a str>,
    /// The record that lists the solids, and the one that lists their colors.
    lists: [Listed; 2],
    /// The records of the shapes and their colors.
    shapes: HashSet<u64>,
    /// The other records with numbers that don't depend on the file: product, units, material.
    rest: Vec<String>,
}

/// A record that lists others: its number, those it lists, and the context behind them.
struct Listed {
    number: u64,
    items: Vec<u64>,
    context: u64,
}

fn is_solid(record: &str) -> bool {
    record.starts_with("MANIFOLD_SOLID_BREP(") || record.starts_with("BREP_WITH_VOIDS(")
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

/// The only record that starts as `start` does, read as a list.
fn listed(order: &[u64], records: &HashMap<u64, &str>, start: &str) -> Option<Listed> {
    let kind = &start[..=start.find('(')?];
    let mut found = order.iter().filter(|n| records[*n].starts_with(kind));
    let number = *found.next()?;
    if found.next().is_some() {
        return None;
    }
    let (items, context) = records[&number].strip_prefix(start)?.split_once(')')?;
    let context = context.trim().strip_prefix(',')?.strip_suffix(')')?;
    let number_of = |text: &str| -> Option<u64> { text.trim().strip_prefix('#')?.parse().ok() };
    Some(Listed {
        number,
        items: items.split(',').map(number_of).collect::<Option<_>>()?,
        context: number_of(context)?,
    })
}

impl<'a> File<'a> {
    /// `None` when the file isn't built the way Fusion writes one part of solids.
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
        let lists = [
            listed(&order, &records, SHAPES)?,
            listed(&order, &records, STYLES)?,
        ];
        // A solid that isn't listed would be lost, and anything else that is listed misread.
        let solids = records.values().filter(|record| is_solid(record)).count();
        let known = |item: &u64| records.get(item).is_some_and(|record| is_solid(record));
        if solids != lists[0].items.len() || !lists[0].items.iter().all(known) {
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
        // The two lists are 0 and 1. A reference into the shapes finds no number here.
        let mut place: HashMap<u64, u64> = HashMap::new();
        place.insert(lists[0].number, 0);
        place.insert(lists[1].number, 1);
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
            rest.push(place.get(&list.context)?.to_string());
        }
        Some(File {
            head,
            order,
            records,
            lists,
            shapes,
            rest,
        })
    }
}

/// One file with the solids of all `files`, in order. They have the same `rest`.
fn merged(files: &[&File]) -> Option<String> {
    let (first, others) = files.split_first()?;
    let mut next = first.order.iter().max()? + 1;
    let mut lists = [first.lists[0].items.clone(), first.lists[1].items.clone()];
    let mut added = String::new();
    for file in others {
        let mut new = HashMap::new();
        for number in file.order.iter().filter(|n| file.shapes.contains(*n)) {
            new.insert(*number, next);
            next += 1;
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
                let items: Vec<String> = lists[index].iter().map(|n| format!("#{n}")).collect();
                let start = [SHAPES, STYLES][index];
                format!(
                    "{start}{}),#{})",
                    items.join(","),
                    first.lists[index].context
                )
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
/// anything of its own but solids and their colors, such as another unit or material, and one for
/// which `alone` is set, stays as it is.
pub fn together(texts: Vec<String>, alone: &[bool]) -> Vec<(Vec<usize>, String)> {
    let files: Vec<Option<File>> = texts
        .iter()
        .zip(alone)
        .map(|(text, alone)| if *alone { None } else { File::read(text) })
        .collect();
    let mut groups: Vec<(usize, Vec<usize>)> = Vec::new();
    for (index, file) in files.iter().enumerate() {
        let size = texts[index].len();
        let fits = |(sum, group): &(usize, Vec<usize>)| -> bool {
            let same = match (file, &files[group[0]]) {
                (Some(file), Some(first)) => file.rest == first.rest,
                _ => false,
            };
            same && *sum + size <= LARGEST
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
