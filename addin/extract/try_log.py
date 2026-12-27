"""The durable account of readings, including ones that never reach the checker."""


def start(part, step, tried):
    records = part.setdefault("tries", [])
    used = {record["id"] for record in records}
    number = len(records) + 1
    while f"read{number}" in used:
        number += 1
    record = dict(id=f"read{number}", part="part", step=step, tried=tried,
                  outcome="not reached", reason="no SolidCraft to check with", pending=True)
    records.append(record)
    return record


def finish(records, outcome, reason=""):
    for record in records:
        record.update(outcome=outcome, reason=reason, pending=False)


def from_context(ctx):
    part = {}
    if ctx.trying:
        return []  # the enclosing trial/version owns this reading's records
    for step in ctx.tried:
        start(part, step, "most likely reading")
    return part.get("tries", [])


def parts(model):
    return model["assembly"]["documents"] if model.get("assembly") else {"part": model}


def sync(model):
    """Also used without a converter, so every export has the same JSON account."""
    records = []
    for key, part in parts(model).items():
        for record in part.get("tries", []):
            record["part"] = key
            records.append({name: value for name, value in record.items() if name != "pending"})
    if records:
        model.setdefault("check", dict(compared=False, wrong_bodies=[], extra_bodies=[],
                                      editable_steps=0, fell_back=[], trials=[]))["tries"] = records
    return records


def merge(target, source):
    """Keep records from discarded runs too; ids belong to a part, across all runs."""
    for key, part in parts(source).items():
        own = parts(target).get(key)
        if own is None or not part.get("tries"):
            continue
        records = own.setdefault("tries", [])
        by_id = {record["id"]: record for record in records}
        for record in part.get("tries", []):
            if record["id"] in by_id:
                by_id[record["id"]].update(record)
            else:
                records.append(dict(record))


def summaries(model):
    for part in parts(model).values():
        records = part.get("tries", [])
        if not records:
            continue
        counts = [f"{sum(record['outcome'] == outcome for record in records)} {outcome}"
                  for outcome in ("kept", "refused", "not reached")
                  if any(record["outcome"] == outcome for record in records)]
        reasons = list(dict.fromkeys(f"{record['step']}: {record['reason']}" for record in records
                                     if record["outcome"] != "kept"))
        name = part.get("source", {}).get("document") or "Part"
        detail = f" ({'; '.join(reasons)})" if reasons else ""
        noun = "try" if len(records) == 1 else "tries"
        yield f"{name}: {len(records)} {noun}: {', '.join(counts)}{detail}"
