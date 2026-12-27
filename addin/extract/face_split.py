"""Reads Split Face: flat and cylindrical faces split along a plane, and flat, cylindrical, and
spherical faces split along the curves of a sketch.

A wrong split leaves the volume, the area, and the box of the body as they are, so the comparison at
the end of an export can't notice it. The pieces just after the step have to prove it here instead.
Lengths are in cm, like Fusion's API.
"""

import itertools
import math
from types import SimpleNamespace

from . import cuts, geometry, units
from .common import items, type_name
from .features import (Unsupported, _carried_point, _raw, _reference, _required, _split_steps,
                       _split_tool_plane)

# Curves that split along the normal of their sketch. A straight line alone splits along a plane.
_CURVES = ("SketchLine", "SketchCircle", "SketchArc", "SketchEllipse", "SketchEllipticalArc", "SketchFittedSpline",
           "SketchFixedSpline", "SketchControlPointSpline")


def _refuse(name, why):
    raise Unsupported(f"SplitFaceFeature {name}: {why}")


# ---- faces as numbers that outlive a timeline move

def _surface(face, name):
    """What tells one surface from another."""
    shape = face.geometry
    kind = type_name(shape)
    if kind == "Plane":
        ok, normal = face.evaluator.getNormalAtPoint(face.pointOnFace)
        if not ok:
            _refuse(name, "Fusion does not give the direction perpendicular to the face being split")
        normal = geometry.normalize(units.vector3(normal))
        return dict(kind=kind, way=normal, at=geometry.dot(normal, units.vector3(face.pointOnFace)))
    if kind == "Cylinder":
        axis, at = geometry.normalize(units.vector3(shape.axis)), units.vector3(shape.origin)
        along = geometry.dot(at, axis)
        return dict(kind=kind, way=axis, at=[a - along * w for a, w in zip(at, axis)], radius=float(shape.radius))
    if kind == "Sphere":
        return dict(kind=kind, at=units.vector3(shape.origin), radius=float(shape.radius))
    return None


def _same_surface(a, b):
    if a is None or b is None or a["kind"] != b["kind"]:
        return False
    if a["kind"] == "Plane":
        return geometry.close(a["way"], b["way"], 1e-7) and abs(a["at"] - b["at"]) <= 1e-5
    if a["kind"] == "Cylinder" and abs(abs(geometry.dot(a["way"], b["way"])) - 1) > 1e-10:
        return False
    return geometry.close(a["at"], b["at"], 1e-5) and abs(a["radius"] - b["radius"]) <= 1e-5


def _piece(face, name):
    """A flat or cylindrical face: its surface, its area, and points that reach as far as it does. A
    flat face with a curved edge is bounded by its box, which holds everything the outline does. On
    a cylinder the height over a plane changes evenly along its straight lines, so it is greatest and
    least somewhere on the edges."""
    surface = _surface(face, name)
    if surface is None or surface["kind"] == "Sphere":
        _refuse(name, "only flat and cylindrical faces can be checked against the result")
    if surface["kind"] == "Cylinder":
        outline = [point for chain in cuts.edge_chains(face) for point in chain]
        if not outline:
            _refuse(name, "a cylindrical face has no edges")
    elif all(type_name(edge.geometry) == "Line3D" for edge in items(face.edges)):
        outline = [units.vector3(vertex.geometry) for vertex in items(face.vertices)]
    else:
        box = face.boundingBox
        outline = [list(corner) for corner in itertools.product(*zip(units.vector3(box.minPoint),
                                                                     units.vector3(box.maxPoint)))]
    return dict(surface=surface, area=float(face.area), outline=outline)


def _sides(piece, origin, normal):
    """(is some of it in front of the plane, is some of it behind)."""
    near = 1e-4 if piece["surface"]["kind"] == "Cylinder" else 1e-5  # its edges are read as short lines
    heights = [geometry.dot([p - o for p, o in zip(point, origin)], normal) for point in piece["outline"]]
    return max(heights) > near, min(heights) < -near


def _on(body, surfaces, name):
    """The faces of a body that are on one of the surfaces."""
    return [face for face in items(body.faces) if any(_same_surface(_surface(face, name), s) for s in surfaces)]


# ---- the tool

def _plane_of(tool, raw, feature, ctx):
    plane = _split_tool_plane(tool)
    relative = _reference(raw, feature, ctx, "split face tool")
    if not relative:
        return plane
    from .joints import turned
    origin, normal = plane
    origin = [v / units.CM_TO_MM for v in _carried_point(relative, [units.cm_to_mm(v) for v in origin])]
    return origin, turned(relative, normal)


def _curves_of(tools, raws, feature, name, ctx):
    """The sketch whose curves are the tool. SolidCraft splits with every curve of a sketch that isn't
    construction, so they all have to be picked."""
    from .surfaces import _sketch_curves
    if any(bool(getattr(tool, "isConstruction", False)) for tool in tools):
        _refuse(name, "it splits with construction geometry")
    sketch, ids = _sketch_curves(tools, ctx, f"SplitFaceFeature {name}: the tool")
    row = ctx.sketch_entries.get(sketch)
    if row is None:
        _refuse(name, "the sketch of its tool isn't exported")
    drawn = {curve["id"] for key in ("lines", "arcs", "circles", "splines") for curve in row.get(key, [])
             if not curve.get("construction")}
    if drawn != set(ids):
        _refuse(name, f"it splits with {len(ids)} of the {len(drawn)} curves of sketch {row.get('name', sketch)}, "
                      "and SolidCraft always takes all of them")
    if any(_reference(raw, feature, ctx, "split face tool") for raw in raws):
        _refuse(name, "the sketch of its tool stands in another component")
    try:
        return sketch, cuts.Swept(tools)
    except Unsupported as why:
        _refuse(name, str(why))


# ---- the step

def extract_split_face(feature, tid, name, suppressed, ctx):
    """Faces split along a plane or along sketch curves, as one step for each body.
    settle_split_face proves from the pieces that the whole tool did the cutting, and nothing else."""
    selected = getattr(feature, "splittingTool", None)
    tools, raws = items(selected), _raw(selected)
    if not tools:
        raise Unsupported(f"split face {name}: " + (
            "the step is suppressed, so its splitting tool cannot be read" if suppressed else
            "Fusion does not give its splitting tool; check the tool selection in Fusion and export again"))
    drawn = all(type_name(tool) in _CURVES and getattr(tool, "parentSketch", None) is not None for tool in tools)
    if len(tools) > 1 and not drawn:
        raise Unsupported(f"split face {name} with {len(tools)} tools: " + (
            "the step is suppressed, so its selected faces cannot be checked" if suppressed else
            "only one plane, or the curves of one sketch, are supported"))
    tool_type = type_name(tools[0])
    if not tool_type:
        raise Unsupported(f"split face {name}: " + (
            "the step is suppressed, so its splitting tool cannot be identified" if suppressed else
            "Fusion does not identify its splitting tool; check the tool selection in Fusion and export again"))
    flat = len(tools) == 1 and _split_tool_plane(tools[0]) is not None
    if suppressed:
        raise Unsupported(f"split face {name}: the step is suppressed, so the faces it splits cannot be read")
    if not flat and not drawn:
        raise Unsupported(
            f"split face {name} with {tool_type} tool: only one plane, flat face, or straight "
            "sketch line can be the splitting tool, or the curves of a sketch")
    faces = items(_required(feature, "facesToSplit"))
    if not faces:
        _refuse(name, "no faces")
    entry = {"id": tid, "name": name, "kind": "split_face", "suppressed": suppressed}
    if flat:
        origin, normal = plane = _plane_of(tools[0], raws[0], feature, ctx)
        entry["plane"], swept = {"origin": [units.cm_to_mm(v) for v in origin], "normal": normal}, None
    else:
        plane = None
        entry["sketch"], swept = _curves_of(tools, raws, feature, name, ctx)
        entry["loops"] = True  # curves that meet cut as one run
    by_body = {}
    for face in faces:
        by_body.setdefault(str(face.body.name), []).append(face)
    checks = {body: (_before_plane if flat else _before_curves)(mine, plane, name) for body, mine in by_body.items()}
    rows = [{"body": body, "faces": [units.point3_mm(face.pointOnFace) for face in mine]}
            for body, mine in by_body.items()]
    if len(rows) == 1:
        entry.update(rows[0])
    else:
        entry = _split_steps(entry, [(f"b{n}", row) for n, row in enumerate(rows, 1)], ctx)
    entry["_split_face"] = dict(plane=plane, swept=swept, bodies=checks)
    return entry


def _before_plane(faces, plane, name):
    split = [_piece(face, name) for face in faces]
    if not all(all(_sides(piece, *plane)) for piece in split):
        _refuse(name, "the plane does not cross every face it splits")
    # Every face of the body on the surfaces being split, so the pieces can be counted and summed.
    around = _on(faces[0].body, [piece["surface"] for piece in split], name)
    return dict(split=split, around=[_piece(face, name) for face in around])


def _before_curves(faces, _plane, name):
    split = []
    for face in faces:
        surface = _surface(face, name)
        if surface is None:
            _refuse(name, f"it splits a {type_name(face.geometry) or 'face of unknown shape'} with sketch curves, "
                          "and where they meet it can't be worked out")
        if len(_on(face.body, [surface], name)) != 1:
            _refuse(name, "another face lies on the same surface as one it splits, so the pieces don't show "
                          "which face they come from")
        try:
            edges = cuts.edge_chains(face)
        except Unsupported as why:
            _refuse(name, str(why))
        split.append(dict(surface=surface, area=float(face.area), edges=edges))
    return dict(split=split)


def settle_split_face(feature, entry):
    """Compare the faces just after the step with the ones it split."""
    name, check = entry["name"], entry.pop("_split_face")
    left = {}
    for body in items(_required(feature, "bodies")):
        left.setdefault(str(body.name), []).append(body)
    for label, before in check["bodies"].items():
        # The body of a step on one body can be listed once for each of its pieces.
        made = left.get(label, [])[:1]
        if not made:
            _refuse(name, f"the body {label} isn't there after it")
        if check["swept"] is None:
            _settle_plane(made[0], before, check["plane"], name)
        else:
            _settle_curves(made[0], before, check["swept"], name)


def _settle_plane(body, before, plane, name):
    """On each surface that held a split face, the pieces must cover the same area, be more in number,
    and each lie on one side of the splitting plane."""
    made = [_piece(face, name) for face in _on(body, [piece["surface"] for piece in before["split"]], name)]
    for face in before["split"]:
        was, now = ([p for p in pieces if _same_surface(p["surface"], face["surface"])]
                    for pieces in (before["around"], made))
        _check_pieces(now, sum(p["area"] for p in was), len(was), name)
        if any(all(_sides(p, *plane)) for p in now):
            _refuse(name, "the result is not cut along the whole plane of its tool")


def _settle_curves(body, before, swept, name):
    """The pieces of each face must cover the same area, have all their new edges on the curves, and
    have an edge wherever the curves cross them."""
    for face in before["split"]:
        now = _on(body, [face["surface"]], name)
        _check_pieces([dict(area=float(piece.area)) for piece in now], face["area"], 1, name)
        pieces = [SimpleNamespace(faces=[piece], edges=items(piece.edges)) for piece in now]
        try:
            swept.prove(pieces, face["edges"])
        except Unsupported as why:
            _refuse(name, str(why))


def _check_pieces(now, area, count, name):
    if len(now) <= count or not math.isclose(sum(p["area"] for p in now), area, rel_tol=1e-6):
        _refuse(name, "the faces after it are not the pieces of the faces split")
