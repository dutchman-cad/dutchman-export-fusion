"""Conservative second readings of a mirror whose selections or plane are gone.

Snapshots contain values only: no Fusion object survives a timeline move.
The face signatures are necessary evidence, not a complete boundary proof, so
these readings always require the finished-part comparison.
"""

from . import features, geometry, mirror_proof, units
from .common import items, native, type_name
from .features import Unsupported

_UNREADABLE = (AttributeError, RuntimeError, TypeError, ValueError)


def _get(owner, key):
    try:
        return getattr(owner, key, None)
    except _UNREADABLE:
        return None


def missing(feature):
    picked = _get(feature, "mirrorPlane")
    plane = _get(native(picked), "geometry") if picked is not None else None
    return not _get(feature, "inputEntities") or _get(plane, "normal") is None


def start(feature, tid, name, ctx, earlier):
    if getattr(ctx, "read_only", False):
        raise Unsupported("lost mirror: the earlier shapes can't be read in a linked design")
    before = mirror_proof._read(feature)
    if not before or any(not body.faces for body in before.values()):
        raise Unsupported("lost mirror: the bodies before the step can't be read")
    picks = items(_get(feature, "inputEntities"))
    selected = [str(pick.name) for pick in picks if type_name(pick) == "BRepBody"]
    if picks and len(selected) != len(picks):
        raise Unsupported("lost mirror: the readable inputs aren't whole bodies")
    plane = None
    picked = _get(feature, "mirrorPlane")
    try:
        value = native(picked).geometry
        value = features._plane_there(features._reference(picked, feature, ctx, "mirror plane", False), value)
        plane = {"origin": units.point3_mm(value.origin),
                 "normal": geometry.normalize(units.vector3(value.normal))}
    except _UNREADABLE:
        pass
    makers = []
    if not picks and plane is not None:
        for obj, _, row in earlier:
            if row.get("kind") not in features._FACE_MAKERS.values():
                continue
            try:
                source = native(obj.entity)
                faces = features._pattern_faces(source.faces)
                if faces:
                    makers.append((row["name"], faces))
            except _UNREADABLE:
                continue
    return {"id": tid, "name": name, "kind": "mirror", "suppressed": False,
            "_lost_mirror": (before, selected, plane, makers)}


def _planes(before, after, selected):
    found = []
    for name, old in before.items():
        if selected and name not in selected:
            continue
        for key, new in after.items():
            if key in before:
                continue
            a, b = old.measures[1], new.measures[1]
            delta = [y - x for x, y in zip(a, b)]
            if geometry.dot(delta, delta) < 1e-12:
                continue
            normal = geometry.normalize(delta)
            plane = {"origin": [(x + y) * 5 for x, y in zip(a, b)], "normal": normal}
            rows = mirror_proof.image(plane)
            if not any(features._same_placement(rows, mirror_proof.image(other)) for other in found):
                found.append(plane)
    return found


def _bodies(before, after, selected, plane):
    rows = mirror_proof.image(plane)
    new = [name for name in after if name not in before]
    changed = [name for name in before if name not in after or
               not mirror_proof._same_faces(before[name].faces, after[name].faces)]
    if changed or not new:
        return []
    if len(new) > 16:
        return []
    choices = []
    for name in new:
        hits = [key for key, old in before.items() if (not selected or key in selected)
                and mirror_proof._same_faces(after[name].faces, mirror_proof._imaged(old.faces, rows))]
        if not hits:
            return []
        choices.append(hits)
    combinations = 1
    for hits in choices:
        combinations *= len(hits)
    if combinations > 256:
        return []
    import itertools
    return [(list(seeds), new) for seeds in itertools.product(*choices)
            if len(set(seeds)) == len(seeds) and (not selected or set(seeds) == set(selected))]


def settle(feature, entry, state, ctx):
    before, selected, plane, makers = state
    after = mirror_proof._read(feature)
    if after is None:
        raise Unsupported("lost mirror: the bodies after the step can't be read")
    planes = [plane] if plane else _planes(before, after, selected)
    answers = []
    for candidate in planes:
        for seeds, copies in _bodies(before, after, selected, candidate):
            answers.append({"bodies": seeds, "body_names": copies, "plane": candidate})
    # With both selections and plane gone, more than one plane is not evidence.
    if plane is None and not selected and len({str(answer["plane"]) for answer in answers}) > 1:
        answers = []
    if not answers and plane is not None and set(before) == set(after):
        joined = []
        rows = mirror_proof.image(plane)
        valid = True
        for key, old in before.items():
            new = after[key]
            if mirror_proof._same_faces(old.faces, new.faces):
                continue
            if selected and key not in selected:
                valid = False
                break
            volume, center = new.measures
            single, middle = old.measures
            halfway = [(a + b) / 2 for a, b in zip(middle, features._moved(rows, middle))]
            # Only disjoint interiors: overlapping unions need a boundary proof.
            if (single <= 0 or abs(volume - 2 * single) > 1e-6 * volume
                    or not geometry.close(center, halfway, 1e-4)
                    or not mirror_proof._same_faces(new.faces, old.faces + mirror_proof._imaged(old.faces, rows))):
                valid = False
                break
            joined.append(key)
        if valid and joined and (not selected or set(joined) == set(selected)):
            answers.append({"bodies": joined, "combine": True, "plane": plane})
    if not answers and plane is not None and not selected:
        old = [face for body in before.values() for face in body.faces]
        now = [face for body in after.values() for face in body.faces]
        new = features._new_faces(now, old)
        for name, faces in makers:
            if new and mirror_proof._same_faces(new, mirror_proof._imaged(faces, mirror_proof.image(plane))):
                answers.append({"features": [name], "plane": plane})
    if not answers:
        old = [face for body in before.values() for face in body.faces]
        now = [face for body in after.values() for face in body.faces]
        count = len(features._new_faces(now, old))
        raise Unsupported(f"lost mirror: {count} new face(s) have no proven partner")
    why = "lost mirror: the face measurements don't prove a unique boundary and input history"
    if not features._tries(ctx, entry["name"], why):
        raise Unsupported(why)
    entry.update(answers[0])
