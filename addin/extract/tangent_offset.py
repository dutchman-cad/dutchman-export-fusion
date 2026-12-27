"""Match trimmed faces across an Offset Face without assuming a fixed face count.

Only saved, plain Python shapes are used here. A kind/box tree bounds the search;
surfaces, not face ids or a nearest-centroid guess, decide each correspondence.
Split and merged trims are compared together, with the existing motion and body
checks. Uncertain selections are returned separately and are never proof.
"""

from itertools import product
from types import SimpleNamespace as Shape

from . import face_moves as fm, geometry
from .features import Unsupported


def _union(faces):
    return [[min(f.box[0][k] for f in faces) for k in range(3)],
            [max(f.box[1][k] for f in faces) for k in range(3)]]


def _overlap(a, b):
    return all(a[0][k] <= b[1][k] + fm._LENGTH and b[0][k] <= a[1][k] + fm._LENGTH
               for k in range(3))


class _Boxes:
    def __init__(self, faces, indices):
        self.box = _union([faces[i] for i in indices])
        self.indices, self.children = indices, ()
        if len(indices) > 8:
            axis = max(range(3), key=lambda k: self.box[1][k] - self.box[0][k])
            ordered = sorted(indices, key=lambda i: sum(faces[i].box[end][axis] for end in (0, 1)))
            mid = len(ordered) // 2
            self.indices = ()
            self.children = (_Boxes(faces, ordered[:mid]), _Boxes(faces, ordered[mid:]))

    def near(self, box, faces, found):
        if not _overlap(self.box, box):
            return
        for i in self.indices:
            if _overlap(faces[i].box, box):
                found.add(i)
                if len(found) > fm._MOST:
                    raise Unsupported(f"more than {fm._MOST} faces changed")
        for child in self.children:
            child.near(box, faces, found)


def _shift(a, move):
    fields = dict(vars(a))
    for key in ("point", "centroid", "origin", "apex"):
        if key in fields:
            fields[key] = fm._add(fields[key], move)
    fields["box"] = [fm._add(end, move) for end in a.box]
    if a.kind == "Plane":
        fields["level"] += geometry.dot(move, a.normal)
    return Shape(**fields)


def _search_box(a, distance):
    # A cone's apex can travel farther than the normal distance. No tolerance
    # is changed: this box only limits candidates; _reaches checks each surface.
    reach = abs(distance / a.slope) if a.kind == "Cone" else abs(distance)
    return [[v - reach for v in a.box[0]], [v + reach for v in a.box[1]]]


def _local(a, b, moved, distance):
    if a.kind == "Plane":
        box = _shift(a, [distance * n for n in a.normal]).box if moved else a.box
        # Require overlap in the face, rather than just contact at its edge.
        # This keeps equal-distance twins on separate trims from trading places.
        for k in range(3):
            if abs(a.normal[k]) < 1 - fm._TURN:
                if min(box[1][k], b.box[1][k]) - max(box[0][k], b.box[0][k]) <= fm._LENGTH:
                    return False
        return _overlap(box, b.box)
    return _overlap(_search_box(a, distance) if moved else a.box, b.box)


def _joined(indices, faces):
    reached, pending = set(), [next(iter(indices))]
    while pending:
        i = pending.pop()
        if i not in reached:
            reached.add(i)
            pending.extend((faces[i].beside & indices) - reached)
    return reached == indices


def _sum(faces):
    return Shape(**{**vars(faces[0]), "area": sum(f.area for f in faces), "box": _union(faces)})


def _collapsed(a, distance):
    if a.kind not in ("Cylinder", "Sphere") or a.radius + a.sense * distance > fm._LENGTH:
        return None
    # A whole circular wall can be used up exactly at its axis. Past the axis
    # there is no analytic offset surface to check, so leave that case uncertain.
    if abs(a.radius + a.sense * distance) > fm._LENGTH:
        return None
    return Shape(**{**vars(a), "radius": 0.0, "area": 0.0})


def _used_up(i, was, distance, picks):
    """A neighboring trim entirely inside the slab swept by a picked plane."""
    a = was.faces[i]
    for p in a.beside & picks:
        flat = was.faces[p]
        if flat.kind != "Plane":
            continue
        levels = [geometry.dot(flat.normal, corner) - flat.level
                  for corner in product(*zip(*a.box))]
        low, high = sorted((0, distance))
        if min(levels) >= low - fm._LENGTH and max(levels) <= high + fm._LENGTH:
            return True
    return False


def _body(was, now, distance, picks, tangent):
    groups = {}
    for j, b in enumerate(now.faces):
        groups.setdefault(b.kind, []).append(j)
    trees = {kind: _Boxes(now.faces, indices) for kind, indices in groups.items()}
    flats = [was.faces[i] for i in picks if was.faces[i].kind == "Plane"]
    edges, reverse, missing = {}, {}, set()
    for i, a in enumerate(was.faces):
        nearby = set()
        if a.kind in trees:
            trees[a.kind].near(_search_box(a, distance), now.faces, nearby)
        matches = []
        for j in sorted(nearby):
            b = now.faces[j]
            if fm._same_surface(a, b) and _local(a, b, False, distance):
                matches.append((j, "stay"))
            if (i in picks or i in tangent) and fm._reaches(a, b, distance) and _local(a, b, True, distance):
                matches.append((j, "offset"))
            if i in tangent and a.kind in ("Cylinder", "Sphere") and not fm._same_surface(a, b):
                if any(fm._same_surface(moved, b) and _overlap(moved.box, b.box)
                       for moved in (_shift(a, [distance * n for n in f.normal]) for f in flats)):
                    matches.append((j, "travel"))
        edges[i] = matches
        for j, _ in matches:
            reverse.setdefault(j, set()).add(i)
        if not matches:
            missing.add(i)
    unmatched = len(missing) + len(set(range(len(now.faces))) - set(reverse))
    # A new unexplained face, or a lost face away from the selection, isn't a
    # bounded ambiguity in tangent propagation.
    eaten = {i for i in missing if _used_up(i, was, distance, picks)}
    if len(reverse) != len(now.faces) or missing - tangent - picks - eaten:
        return None, None, unmatched
    uncertain = {i for i, pairs in edges.items() if len({kind for _, kind in pairs}) > 1}
    uncertain |= {i for i in missing - eaten if _collapsed(was.faces[i], distance) is None}
    if uncertain - tangent or any(not any(kind == "offset" for _, kind in edges[i])
                                  and _collapsed(was.faces[i], distance) is None for i in picks):
        return None, None, unmatched
    known = {i for i, pairs in edges.items() if pairs and all(kind == "offset" for _, kind in pairs)}
    if uncertain:
        # At most one uncertain connected patch gives two choices. Distinct
        # patches would multiply those choices; do not hide that behind a cap.
        if _joined(uncertain, was.faces):
            return None, known, unmatched
        return None, None, unmatched

    # Connected components of the correspondence graph join split/merged trims.
    components, todo = [], set(range(len(was.faces))) - missing
    while todo:
        left, right, pending = set(), set(), [min(todo)]
        while pending:
            i = pending.pop()
            if i in left:
                continue
            left.add(i)
            for j, _ in edges[i]:
                right.add(j)
                pending.extend(reverse[j] - left)
        todo -= left
        kinds = {kind for i in left for _, kind in edges[i]}
        if (len(kinds) != 1 or not _joined(left, was.faces) or not _joined(right, now.faces)
                or any(not fm._same_surface(was.faces[min(left)], was.faces[i]) for i in left)
                or any(not fm._same_surface(now.faces[min(right)], now.faces[j]) for j in right)):
            return None, None, unmatched
        components.append((left, right, kinds.pop()))
    for i in sorted(missing):
        components.append(({i}, set(), "stay" if i in eaten else "offset"))
    old, new, index = [], [], {}
    for n, (left, right, kind) in enumerate(components):
        old.append(_sum([was.faces[i] for i in sorted(left)]))
        new.append(_sum([now.faces[j] for j in sorted(right)]) if right else
                   Shape(**{**vars(old[-1]), "area": 0.0}) if kind == "stay" else
                   _collapsed(was.faces[min(left)], distance))
        index.update((i, n) for i in left)
    for n, (left, right, _) in enumerate(components):
        old[n].beside = {index[k] for i in left for k in was.faces[i].beside} - {n}
    changed = {n for n, (_, right, kind) in enumerate(components) if kind != "stay" or not right}
    near = changed | {k for n in changed for k in old[n].beside}
    ends = {j: n for n, (_, right, _) in enumerate(components) for j in right}
    for n, (_, right, _) in enumerate(components):
        beside = {ends[k] for j in right for k in now.faces[j].beside} - {n}
        if n not in near and old[n].beside != beside:
            return None, None, unmatched
    return (components, old, new, index), None, unmatched


def match(before, after, distance, picked, tangent):
    """(proven selection or None, named trial selections, unmatched count).

    Every supplied snapshot was already read for the old fallback. This function
    performs no Fusion calls, including when matching fails.
    """
    if set(before) != set(after) or tangent is None:
        return None, [], None
    chosen = [(name, before[name].keys[key]) for name, key in picked
              if name in before and key in before[name].keys]
    neighbors = [(name, before[name].keys[key]) for name, key in tangent
                 if name in before and key in before[name].keys]
    if len(chosen) != len(picked) or len(neighbors) != len(tangent):
        return None, [], None
    changed, matched, old_bodies, new_bodies, vanished = [], {}, {}, {}, []
    known, uncertain, unmatched = [], False, 0
    for name, was in before.items():
        now = after[name]
        picks = {i for body, i in chosen if body == name}
        tangents = {i for body, i in neighbors if body == name}
        result, possible, count = _body(was, now, distance, picks, tangents)
        unmatched += count
        if result is None:
            if possible is None or uncertain:
                return None, [], unmatched if len(before) == 1 else None
            uncertain = True
            known += [(name, i) for i in sorted(possible) if i not in picks]
            continue
        components, old, new, _ = result
        old_bodies[name] = Shape(**{**vars(was), "faces": old})
        new_bodies[name] = Shape(**{**vars(now), "faces": new})
        matched[name] = {i: i for i in range(len(old))}
        for n, (left, _, kind) in enumerate(components):
            if kind == "offset":
                known += [(name, i) for i in sorted(left - picks)]
            if kind != "stay":
                changed.append(Shape(body=name, index=n, a=old[n], b=new[n],
                                     motion=fm._motion(old[n], new[n]), still=[(old[k], new[k])
                                     for k in old[n].beside if fm._same_surface(old[k], new[k])]))
            elif not components[n][1]:
                vanished.append((name, n))
    def points(selection):
        return [(name, fm._mm(before[name].faces[i].point)) for name, i in selection]

    if not uncertain:
        fit, _ = fm._offset_fit(changed, distance)
        if fit and len(vanished) <= 1:
            try:
                fm._prove(old_bodies, new_bodies, changed, matched, vanished[0] if vanished else None)
                return points(chosen + known), [], unmatched
            except Unsupported:
                pass
        if known and len({name for name, _ in chosen}) == 1:
            return None, [("matched tangent neighbors", "only neighbors with an offset match may have moved",
                           points(chosen + known))], unmatched
        return None, [], unmatched
    if len({name for name, _ in chosen}) > 1:
        return None, [], unmatched
    selections, ways = [], []
    for label, why, selection in (
            ("all tangent neighbors", "the tangent chain may have moved together", chosen + neighbors),
            ("no tangent neighbors", "the picked faces may have moved alone", chosen),
            ("matched tangent neighbors", "only neighbors with an offset match may have moved", chosen + known)):
        selection = list(dict.fromkeys(selection))
        if set(selection) not in selections:
            selections.append(set(selection))
            ways.append((label, why, points(selection)))
    return None, ways if 2 <= len(ways) <= 3 else [], unmatched
