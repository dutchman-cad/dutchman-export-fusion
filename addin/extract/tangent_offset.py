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


def _match(before, after, distance, picked, tangent):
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


def _round_radius(face):
    return face.minor if face.kind == "Torus" else face.radius


def _round_image(a, b, distance):
    """Possible round travel; its neighbors must still determine the whole move."""
    if (a.kind != b.kind or a.kind not in ("Cylinder", "Torus")
            or not fm._parallel(a.axis, b.axis) or a.sense != b.sense):
        return False
    old, new = _round_radius(a), _round_radius(b)
    return new > fm._LENGTH and any(abs(new - old - step) <= fm._LENGTH
                                   for step in (0, a.sense * distance))


def _contact(round_face, support):
    """A signed tangency constraint, including which side of the support it uses."""
    if support.kind == "Plane":
        cosine = geometry.dot(round_face.axis, support.normal)
        if round_face.kind == "Cylinder" and abs(cosine) > fm._TURN:
            return None
        if round_face.kind == "Torus" and abs(cosine) < 1 - fm._TURN:
            return None
        radius = round_face.radius if round_face.kind == "Cylinder" else round_face.minor
        gap = geometry.dot(support.normal, round_face.origin) - support.level
        if abs(abs(gap) - radius) <= fm._LENGTH:
            return ("plane", 1 if gap > 0 else -1), support.normal
    if support.kind == "Cylinder" and fm._parallel(round_face.axis, support.axis):
        radial = fm._across(fm._sub(round_face.origin, support.origin), support.axis)
        gap = fm._length(radial)
        if round_face.kind == "Torus":
            if gap > fm._LENGTH:
                return None
            for side in (-1, 1):
                if abs(support.radius - round_face.radius - side * round_face.minor) <= fm._LENGTH:
                    return ("ring", side), support.axis
        elif gap > fm._LENGTH:
            for side in (-1, 1):
                if abs(gap - abs(support.radius + side * round_face.radius)) <= fm._LENGTH:
                    return ("circle", side), [v / gap for v in radial]
    return None


def _follows(i, was, now, mapping, resolved, moved):
    """Two independent old contacts must survive on already explained neighbors.

    Resolving outwards from direct offsets prevents a pair of traveling rounds
    from explaining one another without an offset to drive them.
    """
    a, b = was.faces[i], now.faces[mapping[i]]
    contacts, driven = [], False
    for k in sorted(a.beside & resolved):
        if mapping[k] not in b.beside:
            continue
        one = _contact(a, was.faces[k])
        two = _contact(b, now.faces[mapping[k]])
        if one and two and one[0] == two[0] and geometry.dot(one[1], two[1]) > fm._TURN:
            contacts.append(one)
            driven |= k in moved
    if not driven:
        return False
    if a.kind == "Torus":
        return any(tag[0] == "ring" for tag, _ in contacts) and any(
            tag[0] == "plane" for tag, _ in contacts)
    return any(fm._length(fm._cross(u, v)) > fm._TURN
               for n, (_, u) in enumerate(contacts) for _, v in contacts[n + 1:])


def _levels(box, direction):
    values = [geometry.dot(direction, corner) for corner in product(*zip(*box))]
    return min(values), max(values)


def _swept_between(i, was, now, mapping, moved):
    """A lost trim must fit in a closing gap between surviving neighbors.

    A picked plane can also sweep a shallow groove cap completely away. In
    that case its two surviving neighbors must meet after the sweep. This is
    a trial, not a claim that a kernel can remove the cap on its own.
    """
    face = was.faces[i]
    neighbors = sorted(face.beside & mapping.keys())
    for p in neighbors:
        a, b = was.faces[p], now.faces[mapping[p]]
        if a.kind != "Plane" or p not in moved:
            continue
        step = b.level - a.level
        if abs(step) <= fm._LENGTH:
            continue
        direction = [v * (1 if step > 0 else -1) for v in a.normal]
        start, finish = (a.level, b.level) if step > 0 else (-a.level, -b.level)
        low, high = _levels(face.box, direction)
        for q in neighbors:
            if q == p or mapping[q] not in b.beside:
                continue
            other, later = was.faces[q], now.faces[mapping[q]]
            # The whole old trim is within the advancing plane's swept slab.
            if low >= start - fm._LENGTH and high <= finish + fm._LENGTH:
                return True
            # Or two boundaries close the gap together. Boxes give conservative
            # bounds; tilted or overlapping envelopes are deliberately refused.
            far, _ = _levels(other.box, direction)
            end, _ = _levels(later.box, direction)
            if (q in moved and far > start + fm._LENGTH and far > end + fm._LENGTH
                    and low >= start - fm._LENGTH and high <= far + fm._LENGTH
                    and finish >= end - fm._LENGTH):
                return True
    return False


def _consumption_readings(was, now, distance, picks, tangent):
    """At most two complete one-to-one readings of a part that loses small trims.

    No face ids, centroid distances, or search order decide an image. A third
    reading or an exhausted search budget refuses this additional fallback.
    Split and merged surviving faces belong to the older matcher instead.
    """
    if len(was.faces) > fm._MOST or not 0 < len(was.faces) - len(now.faces) <= fm._MOST:
        return []
    edges = {}
    for i, a in enumerate(was.faces):
        pairs = []
        for j, b in enumerate(now.faces):
            if fm._same_surface(a, b) and _local(a, b, False, distance):
                pairs.append((j, "stay"))
            elif i in picks | tangent and fm._reaches(a, b, distance) and _local(a, b, True, distance):
                pairs.append((j, "offset"))
            elif _round_image(a, b, distance):
                pairs.append((j, "follow"))
        if len(pairs) > fm._MOST:
            return []
        edges[i] = pairs
    missing = {i for i, pairs in edges.items() if not pairs}
    if (len(missing) != len(was.faces) - len(now.faces) or missing & picks
            or not missing):
        return []
    todo = sorted(set(edges) - missing, key=lambda i: (len(edges[i]), i))
    readings, budget = [], [4096]

    def check(mapping, kinds):
        resolved = {i for i in mapping if kinds[i] != "follow"}
        pending = set(mapping) - resolved
        moved = {i for i in mapping if kinds[i] == "offset"}
        if not picks <= moved:
            return
        while pending:
            ready = {i for i in pending if _follows(i, was, now, mapping, resolved, moved)}
            if not ready:
                return
            resolved |= ready
            moved |= ready
            pending -= ready
        if len(moved | missing) > fm._MOST:
            return
        if not all(_swept_between(i, was, now, mapping, moved) for i in missing):
            return
        near = moved | missing | {k for i in moved | missing for k in was.faces[i].beside}
        for i, j in mapping.items():
            a, b = was.faces[i], now.faces[j]
            if i not in near and (abs(a.area - b.area) > fm._SHARE * a.area
                                  or not fm._near(a.box[0], b.box[0]) or not fm._near(a.box[1], b.box[1])
                                  or {mapping[k] for k in a.beside if k in mapping} != b.beside):
                return
        # Only actual normal offsets are selected. Rounds that retain their
        # radii travel with their supports; explicitly offsetting them changes
        # the tube radius instead. A changed section radius must be selected.
        selection = picks | {i for i in mapping if kinds[i] == "offset" or (
            kinds[i] == "follow" and abs(_round_radius(was.faces[i])
                                        - _round_radius(now.faces[mapping[i]])) > fm._LENGTH)}
        readings.append(selection)

    def visit(n, mapping, kinds, used):
        budget[0] -= 1
        if budget[0] < 0 or len(readings) > 2:
            return
        if n == len(todo):
            check(mapping, kinds)
            return
        i = todo[n]
        for j, kind in edges[i]:
            if j not in used:
                visit(n + 1, {**mapping, i: j}, {**kinds, i: kind}, used | {j})
                if budget[0] < 0 or len(readings) > 2:
                    return

    visit(0, {}, {}, set())
    return readings if budget[0] >= 0 and len(readings) <= 2 else []


def match(before, after, distance, picked, tangent):
    """Preserve strict proofs, then try complete readings of consumed trims."""
    try:
        proven, ways, unmatched = _match(before, after, distance, picked, tangent)
    except Unsupported:
        proven, ways, unmatched = None, [], None
    if proven is not None or tangent is None or set(before) != set(after) or len(before) != 1:
        return proven, ways, unmatched
    name = next(iter(before))
    was, now = before[name], after[name]
    if any(body != name or key not in was.keys for body, key in [*picked, *tangent]):
        return proven, ways, unmatched
    picks = {was.keys[key] for _, key in picked}
    neighbors = {was.keys[key] for _, key in tangent}
    readings = _consumption_readings(was, now, distance, picks, neighbors)
    if readings:
        chosen = [was.keys[key] for _, key in picked]
        ways += [(f"closing gap {n}", "surviving surfaces explain the rounds and consume the narrow faces",
                  [(name, fm._mm(was.faces[i].point)) for i in chosen + sorted(selection - picks)])
                 for n, selection in enumerate(readings, 1)]
    return None, ways, unmatched
