"""A lost through-cut profile from the rims its straight walls left in a plate.

Only the trial reader uses this outline. Topology identifies whole new loops, including islands;
the rebuilt part, rather than the stated extent, decides whether this reading can be kept.
All Fusion reads are inside unread.settle_extrude's guarded recovery boundary.
"""

from types import SimpleNamespace

from . import geometry, text, units
from .common import items, type_name
from .face_moves import face_key
from .features import Unsupported, _face_profile, _profile_frame


def _refuse():
    raise Unsupported("its side faces don't show a closed start outline")


def _edges(face):
    return [edge for loop in items(face.loops) for edge in items(loop.edges)]


def before(component):
    """Remember identities only; no Fusion face is kept across a timeline roll."""
    return {str(body.name): {face_key(face) for face in items(getattr(body, "faces", None))}
            for body in items(component.bRepBodies)}


def _level(face, normal):
    plane = face.geometry
    if type_name(plane) != "Plane":
        _refuse()
    if not abs(abs(geometry.dot(geometry.normalize(units.vector3(plane.normal)), normal)) - 1) <= 1e-8:
        _refuse()
    return geometry.dot(units.point3_mm(plane.origin), normal)


def profile(feature, entry, state, name):
    """Use only complete rims beside the new walls; never complete a rim with an older wall."""
    walls = items(feature.sideFaces)
    keys = {face_key(face) for face in walls}
    bodies = [body for body in items(feature.parentComponent.bRepBodies) if str(body.name) == name]
    if not walls or len(keys) != len(walls) or len(bodies) != 1:
        _refuse()
    if keys & state.get("faces_before", {}).get(name, set()):
        _refuse()
    body_keys = {face_key(face) for face in items(bodies[0].faces)}
    if not keys <= body_keys:
        _refuse()
    caps, beside = {}, {}
    for wall in walls:
        ends = set()
        for edge in _edges(wall):
            neighbors = items(edge.faces)
            if not neighbors or not any(face_key(face) == face_key(wall) for face in neighbors):
                _refuse()
            for face in neighbors:
                key = face_key(face)
                if key not in body_keys:
                    _refuse()
                if key not in keys:
                    caps[key] = face
                    ends.add(key)
        beside[face_key(wall)] = ends
    if len(caps) < 2:
        _refuse()
    frame = _profile_frame(next(iter(caps.values())))
    normal = units.vector3(frame[3])
    levels = {key: _level(face, normal) for key, face in caps.items()}
    low, high = min(levels.values()), max(levels.values())
    depth = high - low
    if not depth > 1e-5 or any(min(abs(at-low), abs(at-high)) > 1e-5 for at in levels.values()):
        _refuse()
    first = next(face for key, face in caps.items() if abs(levels[key]-low) <= 1e-5)
    frame = (first.geometry.origin, *frame[1:])
    # Both planes must already have belonged to this body before the cut.
    for at in (low, high):
        if not any(abs(abs(geometry.dot(n, normal)) - 1) < 1e-8
                   and abs(level * geometry.dot(n, normal) * units.CM_TO_MM - at) <= 1e-5
                   for n, level in state["levels"].get(name, [])):
            _refuse()
    if state["distance"] is not None and state["distance"] + 1e-5 < depth:
        _refuse()
    for wall in walls:
        surface = wall.geometry
        kind = type_name(surface)
        if kind == "Plane":
            if not abs(geometry.dot(geometry.normalize(units.vector3(surface.normal)), normal)) <= 1e-8:
                _refuse()
        elif kind == "Cylinder":
            if not abs(abs(geometry.dot(geometry.normalize(units.vector3(surface.axis)), normal)) - 1) <= 1e-8:
                _refuse()
        else:
            _refuse()
        ends = [levels[key] for key in beside[face_key(wall)]]
        if not ends or abs(min(ends)-low) > 1e-5 or abs(max(ends)-high) > 1e-5:
            _refuse()

    # All edges in a selected cap loop must border new walls. A mixed loop is an old hole
    # joined to this cut, and neither the cached profile nor the missing part can be inferred.
    sketch, loops, covered = None, [], set()
    for key, face in caps.items():
        if abs(levels[key]-low) > 1e-5:
            continue
        for loop in items(face.loops):
            edges = items(loop.edges)
            adjoining = [{face_key(f) for f in items(edge.faces)} - {key} for edge in edges]
            if not any(neighbors & keys for neighbors in adjoining):
                continue
            if not edges or any(len(neighbors) != 1 or not neighbors <= keys for neighbors in adjoining):
                _refuse()
            if any(type_name(edge.geometry) not in ("Line3D", "Arc3D", "Circle3D") for edge in edges):
                _refuse()
            covered.update(wall_key for neighbors in adjoining for wall_key in neighbors)
            # The material side of a cap rim is the opposite of the removed material's side.
            outline = SimpleNamespace(loops=[SimpleNamespace(isOuter=True, edges=edges)])
            sketch, refs = _face_profile(outline, entry["id"], frame, sketch)
            cut_loop = refs[0]["loops"][0]
            cut_loop["outer"] = not bool(loop.isOuter)
            loops.append(cut_loop)
    if covered != keys or not loops:
        _refuse()
    known = {row["id"]: (kind, row) for kind in ("lines", "arcs", "circles") for row in sketch[kind]}
    outlines = []
    for loop in loops:
        parts = text._loops([known[cid] for cid in loop["curves"]], entry["name"])
        if len(parts) != 1:
            _refuse()
        outlines += parts
    text._refuse_touching([(polygon, entry["name"], True) for _ids, polygon in outlines])
    profiles = [{"loops": [{"outer": i == 0, "curves": ids} for i, (ids, _polygon) in enumerate(region)]}
                for region in text._regions(outlines)]
    expected = {frozenset(loop["curves"]): loop["outer"] for loop in loops}
    if any(expected[frozenset(loop["curves"])] != loop["outer"] for region in profiles for loop in region["loops"]):
        _refuse()
    # The first cap may have been at either end; place the sketch at the lower level in its frame.
    origin = sketch["plane"]["origin"]
    shift = low - geometry.dot(origin, normal)
    sketch["plane"]["origin"] = [v + shift*n for v, n in zip(origin, normal)]
    entry.update(profiles=profiles, _path_sketches=[sketch], extent=geometry.extrude_extent("one_side", depth), _plate=depth)
