"""How many steps of each part came over editable, how many as a fixed change, and how many were lost.

A fixed change is what a refused step cut away or added, written as a finished piece (see `store_changes` in
start_shape.py). It keeps the steps before it editable. It isn't editable itself, so it has a count of its own."""
from .second_look import _number
from .start_shape import _changes_body

NOTE = ("A fixed step keeps the shape it had when you exported. You can't edit it. When you edit an earlier step, it "
        "stays where it is. SolidCraft may then leave a wrong shape without a message, so look at that place after an edit.")
# Rows that were refused, but aren't steps on a body.
_NO_STEP = {"Sketch", "ConstructionPlane", "Joint", "AsBuiltJoint", "Occurrence"}


def numbers_of(timeline):
    """The numbers of the timeline steps that change a body, those that were refused too."""
    found = {_number(row.get("id")) for row in timeline if _changes_body(row) or (
        row["kind"] == "unsupported" and not row.get("suppressed") and row.get("fusion_type") not in _NO_STEP)}
    return sorted(found - {None})


def counts(model):
    """[(name of the part, editable, fixed, lost)] of the parts that have steps, as the last check left them."""
    documents = (model.get("assembly") or {}).get("documents") or {"part": model}
    finished = set((model.get("check") or {}).get("finished_parts", ()))
    found = []
    for key, part in documents.items():
        steps = set(part.get("step_numbers") or ())
        if not steps:
            continue
        rows = [] if key in finished else [row for row in part.get("timeline", []) if not row.get("suppressed")]
        fixed = {_number(step) for row in rows if row.get("fixed_change")
                 for step in (row["fixed_change"].get("id"), *(row["fixed_change"].get("with") or ()))}
        editable = {_number(row.get("id")) for row in rows if _changes_body(row) and not row.get("fixed")}
        editable, fixed = steps & (editable - fixed), steps & fixed
        found.append((str((part.get("source") or {}).get("document") or key), len(editable), len(fixed),
                      len(steps - editable - fixed)))
    return found


def total(rows):
    return tuple(sum(row[at] for row in rows) for at in (1, 2, 3))


def lines(model):
    """What the result window says about the steps, or [] when the design has none."""
    editable, fixed, lost = total(counts(model))
    if not editable + fixed + lost:
        return []
    return [f"Steps: {editable} editable, {fixed} fixed, {lost} lost"] + ([NOTE] if fixed else [])


def table(model):
    """The same for each part, for the list that can be copied. Parts whose steps are all editable are only counted."""
    rows = counts(model)
    some = [row for row in rows if row[2] or row[3]]
    if not some:
        return []
    whole = len(rows) - len(some)
    return ["\nSteps of each part (editable, fixed, lost):",
            *(f"  {name}: {editable}, {fixed}, {lost}" for name, editable, fixed, lost in some),
            *([f"  every step editable: {whole} other {'part' if whole == 1 else 'parts'}"] if whole else [])]


def fixed_names(model):
    """The names of the steps that are fixed changes."""
    documents = (model.get("assembly") or {}).get("documents") or {"part": model}
    return {str(row["fixed_change"].get("name")) for part in documents.values()
            for row in part.get("timeline", []) if row.get("fixed_change")}
