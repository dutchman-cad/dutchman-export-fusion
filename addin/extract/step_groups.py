"""Many surface bodies in one STEP file.

Writing a STEP file takes Fusion a fraction of a second, whatever is in it, so thousands of loose
surfaces took many minutes one by one. They are written together instead. Each copy gets a name of its
own for that, and the file is taken apart again by these names, never by the order of its records. What
comes out is the file that each surface would have had alone, so nothing after this has to know about it.

Whatever isn't clear raises `Unclear`, and the caller writes the surfaces one by one as before."""

import re

FEW = 20    # up to this many surfaces are written one by one
MOST = 500  # surfaces in one file

_SURFACE = "SHELL_BASED_SURFACE_MODEL"
_SOLIDS = ("MANIFOLD_SOLID_BREP", "BREP_WITH_VOIDS", "FACETED_BREP")
_STYLES = ("STYLED_ITEM", "OVER_RIDING_STYLED_ITEM")
_STYLE_LIST = "MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION"
_POINT_TOLERANCE_MM = 1e-3


class Unclear(Exception):
    """The file can't be taken apart for certain."""


def chunks(rows):
    """`rows` in lists of up to MOST, or nothing when there are too few to be worth it."""
    return [rows[at:at + MOST] for at in range(0, len(rows), MOST)] if len(rows) > FEW else []


def _records(text):
    """(all text up to and with `DATA;`, {number: record}) of a STEP file with one data section."""
    start = text.find("DATA;")
    if start < 0:
        raise Unclear("it has no data")
    start += len("DATA;")
    records, begin = {}, start
    for found in re.compile(r"'[^']*'|;").finditer(text, start):
        if found[0] != ";":
            continue
        record, begin = text[begin:found.start()].strip(), found.end()
        if record == "ENDSEC":
            return text[:start], records
        number, equals, body = record.partition("=")
        number = number.strip()
        if not equals or not re.fullmatch(r"#\d+", number) or int(number[1:]) in records:
            raise Unclear("the stored surface file contains a malformed or repeated shape definition")
        records[int(number[1:])] = body.strip()
    raise Unclear("it isn't complete")


def _unquoted(record):
    return re.sub(r"'[^']*'", "''", record)


def _references(record):
    return [int(number) for number in re.findall(r"#(\d+)", _unquoted(record))]


def _kind(record):
    return record.partition("(")[0].strip()


def _behind(start, references):
    """The number `start` and those of all the records behind it."""
    seen, queue = set(), [start]
    while queue:
        number = queue.pop()
        if number not in seen:
            seen.add(number)
            queue += references.get(number, ())
    return seen


def _coordinates(record):
    found = re.fullmatch(r"CARTESIAN_POINT\s*\(\s*''\s*,\s*\(([^()]*)\)\s*\)", _unquoted(record))
    try:
        return [float(value) for value in found[1].split(",")] if found else None
    except ValueError:
        return None


def _has_corner(numbers, records, references, corners):
    """Whether one of the points `corners`, in mm, is a corner of the surface."""
    for number in numbers:
        if _kind(records.get(number, "")) != "VERTEX_POINT":
            continue
        for at in map(_coordinates, (records.get(n, "") for n in references[number])):
            if at and len(at) == 3 and any(
                    all(abs(a - b) <= _POINT_TOLERANCE_MM for a, b in zip(at, corner)) for corner in corners):
                return True
    return False


def _list_of(record):
    """(what is before its first list, the items in it, what is behind) of a representation."""
    found = re.fullmatch(r"([A-Z_0-9]+\s*\(\s*'(?:[^']|'')*'\s*,\s*\()([^()]*)(\).*)", record, re.S)
    if not found:
        return None
    items = [item.strip() for item in found[2].split(",")]
    if not all(re.fullmatch(r"#\d+", item) for item in items):
        return None
    return found[1], [int(item[1:]) for item in items], found[3]


def split(text, wanted):
    """The STEP file of each surface in `text`. `wanted` has the label of each in the file, and for it
    (the name it is to have, corners of the body in mm or nothing). Gives {label: file}."""
    head, records = _records(text)
    references = {number: _references(record) for number, record in records.items()}
    if any(_kind(record) in _SOLIDS for record in records.values()):
        raise Unclear("it holds a solid")
    surfaces = {}
    for number, record in records.items():
        if _kind(record) != _SURFACE:
            continue
        found = re.match(_SURFACE + r"\s*\(\s*'((?:[^']|'')*)'\s*,", record)
        label = found[1] if found else ""
        if label not in wanted:
            raise Unclear(f"it calls a surface {label!r}, which none of them is called" if label
                          else "it doesn't say which surface is which")
        if label in surfaces:
            raise Unclear(f"it has more than one surface for {wanted[label][0]}")
        surfaces[label] = number
        records[number] = _SURFACE + "('" + wanted[label][0].replace("'", "''") + "'," + record[found.end():]
    lost = [wanted[label][0] for label in wanted if label not in surfaces]
    if lost:
        raise Unclear(f"it lacks {len(lost)} of {len(wanted)} surfaces, such as {lost[0]}")

    own = {label: _behind(number, references) for label, number in surfaces.items()}
    millimeters = any(re.search(r"SI_UNIT\s*\(\s*\.MILLI\.\s*,\s*\.METRE\.\s*\)", record)
                      for record in records.values())
    if not millimeters and any(corners for _, corners in wanted.values()):
        raise Unclear("it isn't in millimeters")
    owners = {}
    for label, numbers in own.items():
        name, corners = wanted[label]
        if corners and not _has_corner(numbers, records, references, corners):
            raise Unclear(f"the surface that it calls {name} has none of that body's corners")
        for number in numbers:
            owners.setdefault(number, []).append(label)

    # The color of a surface, or of a face of it, goes along with it.
    for number, record in records.items():
        if _kind(record) not in _STYLES:
            continue
        behind = re.findall(r"#(\d+)", _unquoted(record).partition(")")[2])
        colored = owners.get(int(behind[0]), []) if behind else []
        if len(colored) > 1:
            raise Unclear("two surfaces share a colored face")
        if colored:
            own[colored[0]] |= _behind(number, references)
    owned = set().union(*own.values()) if own else set()

    # Everything else belongs to the file as a whole. A list in it is cut down to the one surface.
    shared, lists = [], {}
    for number, record in records.items():
        if number in owned:
            continue
        shared.append(number)
        if not owned.intersection(references[number]):
            continue
        kind, parts = _kind(record), _list_of(record)
        if not (kind.endswith("SHAPE_REPRESENTATION") or kind == _STYLE_LIST) or not parts \
                or owned.intersection(int(n) for n in re.findall(r"#(\d+)", _unquoted(parts[2]))):
            raise Unclear(f"a {kind or 'record'} in it ties the surfaces together")
        lists[number] = parts
    pointed_at = {n for number in shared for n in references[number]}
    files = {}
    for label, numbers in own.items():
        out = [head, "\n"]
        for number in shared:
            record = records[number]
            if number in lists:
                before, listed, after = lists[number]
                kept = [n for n in listed if n in numbers or n not in owned]
                if not kept:
                    if number in pointed_at:
                        raise Unclear("one of its lists would be empty")
                    continue  # as in the file of a surface without a color
                record = before + ",".join(f"#{n}" for n in kept) + after
            out.append(f"#{number}={record};\n")
        out += [f"#{number}={records[number]};\n" for number in sorted(numbers) if number in records]
        out.append("ENDSEC;\nEND-ISO-10303-21;\n")
        files[label] = "".join(out)
    return files
