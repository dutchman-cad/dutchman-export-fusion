"""Additional readings of shared rounds, after the existing readers.

All calculations use unpicked_blend's snapshots in cm. No live entity is kept across a
timeline roll. In particular, a listed edge in another component is never evidence that
an edge here was picked: a placement of those edges is only a rebuild-checked trial.
"""

import itertools
import math
from types import SimpleNamespace

from . import unpicked_blend as blend, units
from .common import items
from .features import Unsupported

_FAILED = (Unsupported, ImportError, AttributeError, KeyError, RuntimeError, TypeError, ValueError, ArithmeticError)


def hints(feature):
    """Copy listed curves and the chain setting while the marker is before the step."""
    curves, chain = [], False
    try:
        sets = items(feature.edgeSets)
        chain = bool(sets) and all(getattr(es, "isTangentChain", False) is True for es in sets)
        for es in sets:
            for edge in items(getattr(es, "edges", None) or getattr(es, "entities", None)):
                # The same evaluator calls as the snapshot reader, without needing face ids.
                row = blend._edge(edge, {blend.face_moves.face_key(f): i for i, f in enumerate(items(edge.faces))})
                if row is not None:
                    curves.append(row)
    except _FAILED:
        return [], False
    return curves, chain


def _where(face, number, name):
    at = ", ".join(f"{units.cm_to_mm(v):.6g}" for v in face.point)
    return f"face {number + 1} ({face.kind or 'freeform'}) of {name} at ({at}) mm"


def _edge_where(was, edge, name):
    kinds = "/".join(was.faces[i].kind or "freeform" for i in edge.faces)
    at = ", ".join(f"{units.cm_to_mm(v):.6g}" for v in edge.samples[2])
    return f"edge ({kinds}) of {name} at ({at}) mm"


def _read(was, now, name, size, kind):
    """Name each old sharp edge with its own new blend, including a consumed side.

    A consumed face needs measured blends bordering every surviving neighbor of
    that face. That is still a trial: their intersection may change the trim.
    """
    before = [next((j for j in range(i) if blend._same(was.faces[j], f)), i)
              for i, f in enumerate(was.faces)]
    after = [next((before[i] for i, old in enumerate(was.faces) if blend._same(old, f)), None)
             for f in now.faces]
    new = [j for j, surface in enumerate(after) if surface is None]
    picks, unexplained = [], []
    for edge in was.edges:
        pair = [before[i] for i in edge.faces]
        if pair[0] == pair[1]:
            continue
        kept = [e for e in now.edges if {after[i] for i in e.faces} == set(pair)]
        if any(blend._to_line(p, edge.line) <= blend._BESIDE for e in kept for p in e.samples):
            continue
        one, other = (was.faces[i] for i in edge.faces)
        gaps = [blend._gap(f, edge.samples[2]) for f in (one, other)]
        if None not in gaps and math.dist(gaps[0][1], gaps[1][1]) < blend._SMOOTH:
            continue
        own, strict = [], True
        for j in new:
            face = now.faces[j]
            if kind == "chamfer":
                measured = borders = blend._chamfer_size(face, one, other, edge.samples)
                fits = measured is not None and all(abs(d - size) <= blend._FIT for d in measured)
            else:
                measured, borders = blend._round_size(face, one, other, edge.samples) or (None, None)
                fits = measured is not None and abs(measured - size) <= blend._FIT
            if not fits:
                continue
            # Both borders must run beside the old surfaces, except for a side that
            # has been used up. Its neighbors are checked once all picks are known.
            if not all(side not in after or blend._runs_along(now, after, j, side, away, edge)
                       for side, away in zip(pair, borders)):
                continue
            own.append(j)
            strict &= all(side in after for side in pair)
        if own:
            picks.append(SimpleNamespace(edge=edge, size=size if kind == "fillet" else (size, size),
                                         new=own, strict=strict, at=_edge_where(was, edge, name)))
        else:
            unexplained.append(edge)
    # A surviving side can lose an end edge when a neighboring face is consumed.
    # Such an edge is not an additional pick, but both its surfaces must be accounted for.
    consumed = {i for i, surface in enumerate(before) if surface not in after}
    for i in consumed:
        own = [p for p in picks if i in p.edge.faces]
        covered = {j for p in own for j in p.new}
        neighbors = was.faces[i].beside
        if not own or not neighbors or not all(
                any(after[k] == before[n] for j in covered for k in now.faces[j].beside)
                for n in neighbors) or not all(
                all(before[k] in after for k in p.edge.faces if k != i) for p in own):
            raise Unsupported(f"{_where(was.faces[i], i, name)} disappeared without neighboring blends that explain it")
    for edge in unexplained:
        if not any(i in consumed for i in edge.faces):
            raise Unsupported(f"{_edge_where(was, edge, name)} disappeared without a new {kind} of its stated size")
    owned = {j for p in picks for j in p.new}
    for j, face in enumerate(now.faces):
        if any(blend._same(face, old) for old in was.faces) and not face.beside & owned and not any(
                blend._same(face, old) and blend._unchanged(old, face) for old in was.faces):
            raise Unsupported(f"{_where(face, j, name)} changed away from the explained blends")
    if not picks:
        if new:
            j = new[0]
            raise Unsupported(f"{_where(now.faces[j], j, name)} has no old edge that explains it")
        return [], True
    try:
        blend._check_new(now, new, picks, name, kind)
    except Unsupported:
        owned = {j for p in picks for j in p.new}
        j = next((j for j in new if j not in owned), new[0])
        raise Unsupported(f"{_where(now.faces[j], j, name)} has no old edge or meeting corner that explains it") from None
    strict = not consumed and all(p.strict and len(p.new) == 1 for p in picks) and all(
        before.count(side) == after.count(side) == 1 for side in set(before))
    corners = [now.faces[j] for j in new if j not in owned]
    # Adjacency locates a corner, but cannot measure a freeform blend or prove
    # the extra flat of a default chamfer against a mitered one.
    strict &= not corners or kind == "fillet" and all(
        face.kind == "Sphere" and abs(face.radius - size) <= blend._FIT for face in corners)
    # One new face shared by different old edges can also be a chain seed; never
    # claim a proof of exactly which picks Fusion used in that case.
    strict &= all(sum(j in p.new for p in picks) == 1 for j in new if any(j in p.new for p in picks))
    return picks, strict


def _row(points, kind, size, chain=False):
    if kind == "fillet":
        return {"edge_sets": [{"radius_mm": units.cm_to_mm(size), "edges": [
            {"point": blend._mm(p)} for p in points]}], "tangent_chain": chain}
    row = {"distance_mm": units.cm_to_mm(size), "edges": [blend._mm(p) for p in points]}
    if chain:
        row["tangent_chain"] = True
    return row


def _placed(curves, was):
    """Try translations and coordinate-plane reflections, only onto complete actual edges.

    Bound both the alignment search and its output. Other rotations and partial matches
    are deliberately left to the face reader; no placement is inferred as a proof.
    """
    if not curves or len(curves) > 64 or len(was.edges) > 4096:
        return []
    found, attempts = [], 0

    def bounds(line):
        return [[way(p[k] for p in line) for k in range(3)] for way in (min, max)]

    boxes = [bounds(e.line) for e in was.edges]
    length_of = lambda line: sum(math.dist(a, b) for a, b in zip(line, line[1:]))
    lengths = [length_of(e.line) for e in was.edges]

    # Neither a translation nor one of these reflections changes an edge's length or the size of
    # its box, so most edges of a large part need no attempt.
    def alike(curve):
        low, high = bounds(curve.line)
        size, length = [b - a for a, b in zip(low, high)], length_of(curve.line)
        return [i for i, (box, other) in enumerate(zip(boxes, lengths))
                if abs(other - length) <= blend._BESIDE
                and all(abs(b - a - c) <= 2 * blend._BESIDE for a, b, c in zip(*box, size))]

    could = [alike(curve) for curve in curves]
    if not all(could):
        return []
    # The curve with the fewest edges like it needs the fewest attempts.
    first = min(range(len(curves)), key=lambda i: len(could[i]))
    seed = curves[first]

    def matches(moved, number):
        edge = was.edges[number]
        box = bounds(moved)
        if any(abs(a - b) > blend._BESIDE for one, two in zip(box, boxes[number]) for a, b in zip(one, two)):
            return False
        return (all(blend._to_line(p, edge.line) <= blend._BESIDE for p in moved)
                and all(blend._to_line(p, moved) <= blend._BESIDE for p in edge.line))

    # A plain translation is the most frequent placement, so it comes first for every edge.
    for signs in itertools.product((1, -1), repeat=3):
        for target in (was.edges[i] for i in could[first]):
            attempts += 1
            if attempts > 2048:
                return found
            shift = [q - sign * p for p, q, sign in zip(seed.samples[2], target.samples[2], signs)]
            picked = []
            for curve, like in zip(curves, could):
                moved = [[sign * p + d for sign, p, d in zip(signs, point, shift)] for point in curve.line]
                match = next((was.edges[i] for i in like if matches(moved, i)), None)
                if match is None or match in picked:
                    break
                picked.append(match)
            if len(picked) == len(curves):
                points = [e.samples[2] for e in picked]
                if points not in found:
                    found.append(points)
                    if len(found) == 8:
                        return found
    return found


def _radii(before, after, size):
    """A reading with every radius that the new rounds show, when there are more than the stated `size`.

    Fusion lists a step's edges, and with them its sets, for one component only. So a step can round other
    edges of this part with a radius that it doesn't state. Each new face has to be explained."""
    picks = []
    for name, was in before.items():
        own, _ = blend._picked_edges(was, after[name], name, "fillet", None)
        blend._check_away(was, after[name], name, own)
        picks.extend(own)
    groups = [(size, [])]
    for pick in picks:
        group = next((edges for radius, edges in groups if abs(radius - pick.size) <= blend._FIT), None)
        if group is None:
            groups.append((pick.size, group := []))
        group.append(pick.edge.samples[2])
    if len(groups) < 2 or not groups[0][1]:
        return None  # one radius explains them
    return {"edge_sets": [_row(points, "fillet", radius)["edge_sets"][0] for radius, points in groups],
            "tangent_chain": False}


def readings(before, bodies, size, kind, listed=((), False)):
    """(fields, proof) readings, or a face/edge-specific refusal. Hints are always trials."""
    after = blend._bodies(SimpleNamespace(bRepBodies=bodies), True, False)
    if set(before) != set(after):
        raise Unsupported("bodies appeared or vanished")
    curves, chain = listed
    points, certain, problem = [], True, None
    for name, was in before.items():
        try:
            own, strict = _read(was, after[name], name, size, kind)
            points.extend(p.edge.samples[2] for p in own)
            certain &= strict
        except _FAILED as why:
            problem = why
            break
    rows = [(_row(points, kind, size), certain)] if points and problem is None else []
    # Only try a common placement for all listed edges on one changed body. Combining
    # unrelated per-body placements would invent a selection Fusion never listed.
    if len(before) == 1:
        was = next(iter(before.values()))
        now = next(iter(after.values()))
        if blend._differs(was, now):
            for placed in _placed(curves, was):
                row = (_row(placed, kind, size, chain), False)
                if row[0] not in [r for r, _ in rows]:
                    rows.append(row)
    if kind == "fillet":
        try:
            row = _radii(before, after, size)
        except _FAILED:
            row = None  # some new face has no edge that explains it
        if row:
            rows.append((row, False))
    if not rows:
        if problem is not None:
            raise Unsupported(str(problem))
        raise Unsupported("no edge of this part's solid bodies is gone after it")
    return rows
