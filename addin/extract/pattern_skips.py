"""Rectangular patterns with suppressed elements, as SolidCraft's `skip`.

SolidCraft numbers the instances of a rectangular pattern one row at a time: the original is 1, then
direction two runs through all of its instances before direction one takes a step. A pattern without
a second direction is numbered along the first one. A centered direction is numbered one step ahead, one
behind, two ahead, and so on, or the other way when it is reversed. Fusion states how many elements are suppressed,
but not in an order that is known. So its own order and ids are never used: the copies to skip are
the places where the faces show no copy, just after the pattern.
"""

from . import formulas, units
from .common import items
from .features import (Unsupported, _copies_missing, _copy_names, _face_numbers, _is_seed, _new_faces,
                       _part_faces, _pattern_faces, _pattern_shift, _same_placements, _seed_faces)

_WHAT = "pattern suppressed elements"


def note(feature, check, skips, ctx):
    """Add what settle needs from just before a pattern with `skips` suppressed elements."""
    if not skips:
        return check
    if check.get("repeats", 1) > 1:
        raise Unsupported(f"{_WHAT}: its direction Two has no length, so more than one element stands in "
                          "each place")
    what = [_WHAT, check["what"]] if "measure" in check or check["what"].startswith("rectangular") else [_WHAT]
    return {**check, "needs_proof": True, "skips": skips, "ctx": ctx, "seed": _seed_faces(feature), "what": "; ".join(what),
            "faces_before": None if getattr(ctx, "read_only", False) else _part_faces(feature)}


def instances(own):
    """Where SolidCraft puts the instances of one rectangular pattern, in cm and in the order of its
    numbers. The first one is the original, number 1."""
    def along(index):
        count = own.get(f"count{index}", 1) if index == 1 or f"dir{index}" in own else 1
        if count == 1:
            return [[0.0, 0.0, 0.0]]
        spaced = own[f"distance{index}"] == "count_spacing"
        step = own[f"spacing{index}"] if spaced else own[f"extent{index}"] / (count - 1)
        key = "" if index == 1 else str(index)
        way = -1 if own.get("reversed" + key) else 1
        centered = own.get("alignment" + key) == "center"
        return [[way * (((i + 1) // 2 if i % 2 else -(i // 2)) if centered else i) * step / units.CM_TO_MM * v
                 for v in own[f"dir{index}"]] for i in range(count)]
    return [_pattern_shift([p + q for p, q in zip(one, two)]) for one in along(1) for two in along(2)]


def _elements(feature):
    """(all elements, the live ones, how many are suppressed), as far as Fusion gives them."""
    try:
        every = items(getattr(feature, "patternElements", None))
        live = [element for element in every if getattr(element, "isSuppressed", False) is not True]
    except (AttributeError, RuntimeError, TypeError):
        return [], [], 0
    return every, live, len(every) - len(live)


def _placements(elements):
    try:
        return [[[float(e.transform.getCell(r, c)) for c in range(4)] for r in range(3)] for e in elements]
    except (AttributeError, RuntimeError, TypeError):
        return []


def settle(feature, entry, check):
    """Find the copies that are missing, with the marker just after the pattern, and state their
    numbers. Returns the further timeline items the pattern needs, as settle_pattern does."""
    skips, what, seed = check["skips"], check["what"], check["seed"]
    every, live, hidden = _elements(feature)
    if hidden and hidden != skips:
        raise Unsupported(f"{what}: the pattern lists {skips} and its elements show {hidden}")
    if "measure" in check:
        placed = _placements(every) or _placements(live)
        if not placed:
            raise Unsupported(f"{what}: Fusion doesn't give the positions of the pattern's instances")
        candidates = [owns for owns, _ in check["measure"](placed)]
    else:
        candidates = [owns for owns, _ in check["candidates"]]
    if not seed:
        raise Unsupported(f"{what}: Fusion doesn't give the faces of what it repeats")

    try:
        read = [face for element in live for face in _pattern_faces(element.faces)]
    except (AttributeError, RuntimeError, TypeError):
        read = []
    after = None if check["faces_before"] is None else _part_faces(feature)
    new = [] if after is None else _new_faces(after, check["faces_before"])
    fits, expected = [], None
    for found, part in [(read, False), (new, True)]:
        if not found or fits:
            continue
        for owns in candidates:
            # The halves of a symmetric direction share the original, which both of them count.
            copies = [(half, number, place) for half, own in enumerate(owns)
                      for number, place in enumerate(instances(own), 1) if number > 1]
            places = [_pattern_shift([0.0, 0.0, 0.0])] + [place for _, _, place in copies]
            expected = expected or places
            missing = _copies_missing(seed, found, places, part)
            if missing is not None and len(missing) == skips:
                gone = {copies[index - 1][:2] for index in missing}
                fits.append((owns, copies, gone))
    if not (read or new):
        raise Unsupported(f"{what}: Fusion doesn't give the faces that show where the pattern's copies are")
    if not fits:
        numbers = _face_numbers(seed, expected, read or new) if expected else ""
        raise Unsupported(f"{what}: the faces of the pattern's copies aren't where its distance and direction "
                          f"put all but {skips} of them{numbers}")

    def standing(fit):
        return [place for half, number, place in fit[1] if (half, number) not in fit[2]]
    if not all(_same_placements(standing(fit), standing(fits[0])) for fit in fits[1:]):
        raise Unsupported(f"{what}: the copies' faces fit more than one direction, so it can't be told")
    owns, copies, gone = fits[0]
    if hidden:
        # The positions Fusion states for the elements that are left have to be the same places.
        stated = _placements(live)
        original = _pattern_shift([0.0, 0.0, 0.0])
        # Elements that all state the original's place say nothing about where they are.
        if any(not _is_seed(p) for p in stated) and not _same_placements(stated, [original, *standing(fits[0])]):
            raise Unsupported(f"{what}: the faces of the copies and the positions of the elements don't agree")
    owns = [{**own} for own in owns]
    for key in ("count1", "count2"):  # the numbers of the skipped copies hold for these counts only
        if key in owns[0]:
            formulas.fixed_count(owns[0][key], entry["name"], check["ctx"], "a pattern with suppressed copies")
        for own in owns:
            if key in own:
                own[key] = int(own[key])
    if "before" in check:
        _name_copies(feature, check["before"], owns, copies, gone)
    rows = []
    for half, own in enumerate(owns):
        mine = [number for each, number, _ in copies if each == half]
        skip = [number for number in mine if (half, number) in gone]
        if skip:
            own["skip"] = skip
        if len(skip) < len(mine):  # a half without any copy left makes nothing
            rows.append(own)
    if not rows:
        raise Unsupported(f"{what}: every copy is suppressed")
    # The first one is the step itself, also when it is the second half that is left.
    rows[0]["name"] = entry["name"]
    entry["parameters"], *others = rows
    return [{**entry, "id": entry["id"] + "_opposite", "name": params["name"], "parameters": params}
            for params in others]


def _name_copies(feature, before, owns, copies, gone):
    """State the names of the new bodies. SolidCraft keeps a name for a skipped copy too, so that one
    gets an empty name in its place."""
    left = [copy for copy in copies if copy[:2] not in gone]
    sources = owns[0]["bodies"]
    names = _copy_names(feature, before, sources, [place for _, _, place in left])
    if names is None:
        return
    told = {(source, *copy[:2]): names[at * len(left) + index]
            for at, source in enumerate(sources) for index, copy in enumerate(left)}
    for half, own in enumerate(owns):
        own["body_names"] = [told.get((source, half, number), "") for source in sources
                             for each, number, _ in copies if each == half]
