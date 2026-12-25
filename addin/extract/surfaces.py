"""Reads the steps that make and change surface bodies: extrudes and revolves of open curves, Patch,
Stitch, Trim, and Extend.

Each reader takes its inputs with the timeline marker just before the step, and states what the
step has to leave behind: its area, its reach, or its bodies. `settle` compares that with the
finished step, and refuses it by name when they differ. Checks are in cm, like Fusion's API.
"""

import math
from types import SimpleNamespace

from . import cuts, formulas, geometry, units
from .common import component_key, items, native, param_value, token, type_name
from .cuts import curve_points as _curve_points
from .features import (Unsupported, _box, _carried_point, _operation, _reference, _required,
                       _split_tool_plane, inner_point)

NEAR = 1e-4  # cm: two places that count as one
AREA = 1e-4  # relative

# Rows that work on bodies they name.
ON_BODIES = ("surface_patch", "surface_stitch", "surface_trim", "surface_extend")


def _refuse(feature_type, name, why):
    raise Unsupported(f"{feature_type} {name}: {why}")


def _same_area(found, expected):
    return expected > 0 and abs(float(found) - expected) <= AREA * expected


# ---- curves

def _closed_outline(curves):
    """The points around the one closed loop that the point lists make, or None."""
    rest = [list(points) for points in curves]
    outline = rest.pop(0)
    while rest:
        for index, points in enumerate(rest):
            if math.dist(points[0], outline[-1]) <= NEAR:
                break
            if math.dist(points[-1], outline[-1]) <= NEAR:
                points.reverse()
                break
        else:
            return None
        outline += rest.pop(index)[1:]
    return outline[:-1] if len(outline) > 3 and math.dist(outline[0], outline[-1]) <= NEAR else None


def _flat_area(outline):
    """(area, unit normal) of a flat closed outline, or None when it leaves its plane."""
    first = outline[0]
    total = [0.0, 0.0, 0.0]
    for a, b in zip(outline, outline[1:] + outline[:1]):
        turn = geometry.cross([p - f for p, f in zip(a, first)], [p - f for p, f in zip(b, first)])
        total = [t + v / 2 for t, v in zip(total, turn)]
    area = math.sqrt(geometry.dot(total, total))
    if area <= 1e-9:
        return None
    normal = [v / area for v in total]
    if any(abs(geometry.dot([p - f for p, f in zip(point, first)], normal)) > NEAR for point in outline):
        return None
    return area, normal


def _sketch_of(curve, ctx):
    parent = getattr(curve, "parentSketch", None)
    return None if parent is None else ctx.resolve(ctx.sketch_ids, parent)


def _sketch_curves(curves, ctx, what):
    """(sketch id, [curve ids]) of whole sketch curves from one exported sketch."""
    sketch, ids = None, []
    for curve in curves:
        kind = type_name(curve) or "unknown curve"
        if kind == "BRepEdge":
            raise Unsupported(f"{what} uses a model edge, and SolidCraft takes sketch curves here")
        sid, eid = _sketch_of(curve, ctx), ctx.resolve(ctx.entity_ids, curve)
        if sid is None:
            raise Unsupported(f"{what} uses a {kind} whose sketch is not earlier in the timeline")
        if eid is None:
            raise Unsupported(f"{what} uses a {kind} without an exact SolidCraft sketch curve")
        if sketch not in (None, sid):
            raise Unsupported(f"{what} uses curves from more than one sketch")
        if eid in ids:
            raise Unsupported(f"{what} uses the same curve twice")
        sketch = sid
        ids.append(eid)
    if not ids:
        raise Unsupported(f"{what} has no curves")
    return sketch, ids


def _drawn(entry, eid):
    for kind in ("lines", "arcs", "circles"):
        for row in entry[kind]:
            if row["id"] == eid:
                return kind, row
    return "splines", None


def _along(entry, eid, curve, weight=lambda x, y: 1.0):
    """(points, integral of `weight` over the curve's length) in the sketch, in mm. `weight` is
    linear, so lines and arcs are exact. Also returned: whether the weight changes its sign."""
    kind, row = _drawn(entry, eid)
    if kind in ("arcs", "circles"):
        (cx, cy), radius = row["center"], row["radius_mm"]
        start = math.atan2(row["start"][1] - cy, row["start"][0] - cx) if kind == "arcs" else 0.0
        turn = math.radians(row["sweep_deg"]) if kind == "arcs" else 2 * math.pi
        steps = max(8, math.ceil(abs(turn) / 0.01))
        points = [[cx + radius * math.cos(start + turn * i / steps),
                   cy + radius * math.sin(start + turn * i / steps)] for i in range(steps + 1)]
        middle, end = weight(cx, cy), start + turn
        across, up = weight(cx + radius, cy) - middle, weight(cx, cy + radius) - middle
        whole = radius * abs(middle * turn + across * (math.sin(end) - math.sin(start))
                             - up * (math.cos(end) - math.cos(start)))
    else:
        points = ([row["start"], row["end"]] if row is not None else
                  [[units.cm_to_mm(v) for v in point[:2]] for point in _curve_points(curve.geometry)])
        whole = abs(sum(math.dist(a, b) * (weight(*a) + weight(*b)) / 2 for a, b in zip(points, points[1:])))
    sides = [weight(*point) for point in points]
    return points, whole, min(sides) < -1e-6 and max(sides) > 1e-6


def _pick(edge):
    """Where to point SolidCraft at an edge, in mm.

    A closed edge has a seam, where Fusion may give its point. SolidCraft takes a pick there for the
    seam of the face, which is not on the boundary. So a closed edge is picked 150 degrees round
    from Fusion's seam, which also stays clear of a seam on the other side or a quarter turn away."""
    if _corners(edge):
        return units.point3_mm(edge.pointOnEdge)
    vertex = edge.startVertex
    seam = units.vector3(edge.pointOnEdge if vertex is None else vertex.geometry)
    points = _curve_points(edge.geometry)
    # On a circle, 150 degrees round is sin(75 degrees) of the way to the farthest point.
    away = math.sin(math.radians(75)) * max(math.dist(seam, point) for point in points)
    return [units.cm_to_mm(v) for v in min(points, key=lambda point: abs(math.dist(seam, point) - away))]


# ---- extrude and revolve of open curves

def is_surface(feature):
    """Whether an extrude or a revolve makes a surface: it says so, or its profile is a path."""
    return (getattr(feature, "isSolid", True) is False
            or any(type_name(piece) == "PathEntity" for piece in items(feature.profile)))


def profile_sketches(profile):
    """(the piece as picked, its sketch) for each of a profile's pieces: a closed region states its
    own sketch, a path its curves'."""
    for piece in items(profile):
        raw = getattr(piece, "entity", None) if type_name(piece) == "PathEntity" else piece
        curve = native(raw) if type_name(piece) == "PathEntity" else raw
        parent = getattr(curve, "parentSketch", None)
        if parent is not None:
            yield raw, parent


def _profile_curves(profile):
    """The sketch curves around a profile, in every loop of it."""
    return [native(part.sketchEntity) for loop in items(profile.profileLoops) for part in items(loop.profileCurves)]


def open_profile(feature, ctx):
    """(sketch id, curve ids, the curves, a stand-in with the frame of a profile)."""
    if getattr(feature, "isSolid", None) is not False:
        raise Unsupported("its profile is a path, and Fusion doesn't say that it makes a surface")
    curves = []
    for piece in items(feature.profile):
        kind = type_name(piece)
        if kind == "PathEntity":
            curves.append(native(piece.entity))
        elif kind == "Profile":
            curves += _profile_curves(piece)
        else:
            raise Unsupported(f"a surface from a {kind or 'face'}: only sketch curves are supported")
    sketch, ids = _sketch_curves(curves, ctx, "the profile")
    return sketch, ids, curves, SimpleNamespace(objectType="adsk::fusion::Profile",
                                                parentSketch=curves[0].parentSketch)


def check_extrude(feature):
    """Refuse what SolidCraft's Surface Extrude doesn't take, before any of it is read."""
    if bool(getattr(feature, "isThinExtrude", False)):
        raise Unsupported("a thin extrude can't be a surface")
    if int(feature.operation) not in (3, 4):
        raise Unsupported("a surface extrude that isn't a new body")
    extents = ([feature.extentOne, feature.extentTwo] if bool(getattr(feature, "hasTwoExtents", False))
               else [getattr(feature, "extentOne", None) or feature.extentDefinition])
    for extent in extents:
        if type_name(extent) not in ("DistanceExtentDefinition", "SymmetricExtentDefinition"):
            raise Unsupported(f"a surface extrude with a {type_name(extent)}: SolidCraft's takes distances only")


def extrude_entry(entry, curves, frame, ctx):
    """Turn the row of an extrude into the row of a surface extrude, with what it must leave."""
    if entry["taper_deg"] or entry.get("taper2_deg"):
        raise Unsupported("a surface extrude with a taper: SolidCraft's has none")
    extent, start = entry["extent"], entry["start_offset_mm"]
    distance = extent["distance_mm"]
    low, high = {"positive": (0, distance), "negative": (-distance, 0),
                 "symmetric": (-distance / 2, distance / 2)}.get(
                     extent.get("direction"), (-extent.get("distance2_mm", 0), distance))
    sketch = ctx.sketch_entries[entry["sketch"]]
    length = sum(_along(sketch, eid, curve)[1] for eid, curve in zip(entry["curves"], curves))
    row = {key: entry[key] for key in ("id", "name", "suppressed", "sketch", "curves", "operation",
                                       "extent", "start_offset_mm", "body_name")}
    row["kind"] = "surface_extrude"
    row["_surface"] = dict(area=length * (high - low) / 100, solid=False, frame=frame,
                           reach=(start + low, start + high))
    return row


def revolve_entry(entry, curves, axis, ctx):
    """Turn the row of a revolve into the row of a surface revolve, with what it must leave."""
    if entry["operation"] != "new":
        raise Unsupported("a surface revolve that isn't a new body")
    if type_name(axis) == "SketchLine" and _sketch_of(axis, ctx) != entry["sketch"]:
        raise Unsupported("a surface revolve about a line of another sketch")
    sketch = ctx.sketch_entries[entry["sketch"]]
    kind, line = _drawn(sketch, entry["axis"]["entity"])
    if kind != "lines":
        raise Unsupported("a surface revolve whose axis is not a line of its sketch")
    (ax, ay), (bx, by) = line["start"], line["end"]
    length = math.dist(line["start"], line["end"])
    if length <= 1e-9:
        raise Unsupported("a surface revolve about a line without a length")

    def away(x, y):
        return ((bx - ax) * (y - ay) - (by - ay) * (x - ax)) / length

    moment, ends, sides = 0.0, [], set()
    for eid, curve in zip(entry["curves"], curves):
        points, part, crosses = _along(sketch, eid, curve, away)
        if crosses:
            raise Unsupported("a surface revolve of a curve that crosses the axis")
        moment += part
        sides.update(math.copysign(1, away(*point)) for point in points if abs(away(*point)) > 1e-6)
        ends += [points[0], points[-1]]
    if len(sides) != 1:
        raise Unsupported("a surface revolve needs its curves on one side of the axis")
    # An end that no other curve meets, off the axis, leaves the turned surface open.
    loose = [end for i, end in enumerate(ends) if abs(away(*end)) > 1e-3
             and not any(i != j and math.dist(end, other) <= 1e-3 for j, other in enumerate(ends))]
    row = {**entry, "kind": "surface_revolve"}
    if row.get("symmetric"):
        row["angle2_deg"] = 0.0  # the angle is the whole turn
    turn = abs(row["angle_deg"]) + abs(row.get("angle2_deg") or 0)
    row["_surface"] = dict(area=moment * math.radians(turn) / 100, frame=None, reach=None,
                           solid=not loose and abs(turn - 360) <= 1e-9)
    return row


def _one_body(feature, kind, name):
    made = items(_required(feature, "bodies"))
    if len(made) != 1:
        _refuse(kind, name, f"it leaves {len(made)} bodies, and only one can be followed")
    return made[0]


def _settle_swept(feature, entry, check):
    kind, name = type_name(feature), entry["name"]
    body = _one_body(feature, kind, name)
    if not _same_area(body.area, check["area"]):
        _refuse(kind, name, f"its surface has an area of {float(body.area) * 100:.4f} mm2, and its curves "
                            f"give {check['area'] * 100:.4f} mm2")
    if bool(body.isSolid) != check["solid"]:
        _refuse(kind, name, "SolidCraft would make a solid of this closed turn, and Fusion keeps a surface"
                if check["solid"] else "its curves give an open surface, and Fusion made a solid")
    if check["reach"]:
        origin, normal = check["frame"]
        heights = [geometry.dot([p - o for p, o in zip(units.point3_mm(edge.pointOnEdge), origin)], normal)
                   for edge in items(body.edges)]
        heights += [geometry.dot([p - o for p, o in zip(units.point3_mm(vertex.geometry), origin)], normal)
                    for vertex in items(body.vertices)]
        if not heights or not geometry.close((min(heights), max(heights)), check["reach"], 1e-3):
            _refuse(kind, name, "its surface doesn't reach as far as its distances say")


# ---- Patch

def extract_patch(feature, tid, name, suppressed, ctx):
    """A flat patch of one closed loop, from the curves of one sketch or the edges of one body. One that is
    tangent to the faces beside it, or that passes through inner curves, is the same flat face when all
    of those lie in its plane. settle shows from the finished face whether they do."""
    kind = "PatchFeature"
    if suppressed:
        _refuse(kind, name, "a suppressed patch has no result to check")
    bent = ("it also passes through interior curves or points"
            if items(getattr(feature, "interiorRailsAndPoints", None)) else None)
    curves = []
    for piece in items(_required(feature, "boundaryCurve")):
        kind_of = type_name(piece)
        if kind_of == "Profile":  # what Fusion lists for a boundary picked as one closed sketch curve
            curves += _profile_curves(piece)
        else:
            curves.append(native(piece.entity) if kind_of == "PathEntity" else piece)
    if not curves:
        _refuse(kind, name, "its boundary is empty")
    edges = [curve for curve in curves if type_name(curve) == "BRepEdge"]
    if edges and len(edges) != len(curves):
        _refuse(kind, name, "its boundary mixes sketch curves and model edges")
    outline = _closed_outline([_curve_points(curve.geometry) for curve in curves])
    if outline is None:
        _refuse(kind, name, "its boundary is not one closed loop")
    flat = _flat_area(outline)
    if flat is None:
        # No single surface is right here. SolidCraft fits one of its own over the loop, with a tolerance.
        _refuse(kind, name, "its boundary is not flat: SolidCraft fits a smooth surface of its own over such "
                            "a loop, and Fusion doesn't state the rule that it fills one by")
    entry = dict(id=tid, name=name, kind="surface_patch", suppressed=suppressed, body_name=None)
    if edges:
        bodies = {str(edge.body.name) for edge in edges}
        if len(bodies) != 1:
            _refuse(kind, name, "its edges are on more than one body")
        if bool(_required(feature, "isGroupEdges")):
            meets = [int(_required(feature, "groupContinuity"))]
        else:
            ok, _edges, meets, *_ = feature.getContinuity()
            if not ok:
                _refuse(kind, name, "Fusion doesn't give the continuity of its edges")
        # adsk.fusion.SurfaceContinuityTypes: 0 is connected, without a tangent or a curvature.
        if any(int(value) != 0 for value in meets):
            bent = bent or "it is tangent to the faces beside it"
        entry.update(body=bodies.pop(), edges=[_pick(edge) for edge in edges])
        origin, normal = outline[0], flat[1]
    else:
        sketch, ids = _sketch_curves(curves, ctx, f"{kind} {name}: the boundary")
        _nothing_inside(ctx.sketch_entries[sketch], ids, outline, name)
        entry.update(sketch=sketch, curves=ids)
        place, _x, _y, up = curves[0].parentSketch.transform.getAsCoordinateSystem()
        origin, normal = units.vector3(place), geometry.normalize(units.vector3(up))
    _operation(feature, ctx, name)
    entry["_surface"] = dict(area=flat[0], origin=origin, normal=normal, bent=bent)
    return entry


def _nothing_inside(sketch, ids, outline, name):
    """SolidCraft fills a region of the sketch, so nothing else drawn there may divide it."""
    outline = [[units.cm_to_mm(v) for v in point[:2]] for point in outline]

    def inside(x, y):
        hit = False
        for (ax, ay), (bx, by) in zip(outline, outline[1:] + outline[:1]):
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                hit = not hit
        return hit

    for group in ("lines", "arcs", "circles", "splines"):
        for row in sketch.get(group, []):
            if row["id"] in ids or row.get("construction"):
                continue
            points = row["points"] if group == "splines" else _along(sketch, row["id"], None)[0]
            middles = [[(p + q) / 2 for p, q in zip(a, b)] for a, b in zip(points, points[1:])]
            if any(inside(*point) for point in [*points, *middles]):
                _refuse("PatchFeature", name, "its sketch has other curves inside the boundary")


def _settle_patch(feature, entry, check):
    kind, name = "PatchFeature", entry["name"]
    body = _one_body(feature, kind, name)
    faces = items(body.faces)
    if len(faces) != 1 or type_name(faces[0].geometry) != "Plane":
        _refuse(kind, name, f"{check['bent']}, so it is not one flat face" if check["bent"]
                else "it is not one flat face")
    plane = faces[0].geometry
    apart = [p - o for p, o in zip(units.vector3(plane.origin), check["origin"])]
    if (abs(abs(geometry.dot(geometry.normalize(units.vector3(plane.normal)), check["normal"])) - 1) > 1e-8
            or abs(geometry.dot(apart, check["normal"])) > NEAR):
        _refuse(kind, name, "it is not in the plane of its boundary")
    if not _same_area(body.area, check["area"]):
        _refuse(kind, name, "it doesn't have the area of its boundary")
    entry["body_name"] = str(body.name)


# ---- Stitch

def extract_stitch(feature, tid, name, suppressed, ctx):
    """Surface bodies sewn into one. A closed one becomes a solid, in SolidCraft too."""
    kind = "StitchFeature"
    if suppressed:
        _refuse(kind, name, "a suppressed stitch has no result to check")
    bodies = items(_required(feature, "stitchSurfaces"))
    if len(bodies) < 2:
        _refuse(kind, name, "it needs at least two surfaces")
    if any(type_name(body) != "BRepBody" or body.isSolid is not False for body in bodies):
        _refuse(kind, name, "it selects something other than whole surface bodies")
    names = [str(body.name) for body in bodies]
    if len(set(names)) != len(names):
        _refuse(kind, name, "two of its surfaces have the same name")
    tolerance = units.cm_to_mm(param_value(_required(feature, "tolerance")))
    if not math.isfinite(tolerance) or tolerance < 0:
        _refuse(kind, name, "its tolerance is unavailable")
    return dict(id=tid, name=name, kind="surface_stitch", suppressed=suppressed, bodies=names,
                tolerance_mm=tolerance, body_name=None,
                _surface=dict(area=sum(float(body.area) for body in bodies)))


def _settle_stitch(feature, entry, check):
    kind, name = "StitchFeature", entry["name"]
    body = _one_body(feature, kind, name)
    if not _same_area(body.area, check["area"]):
        _refuse(kind, name, "the body it makes doesn't have the area of its surfaces")
    if len(items(_required(body, "shells"))) != 1:
        _refuse(kind, name, "its surfaces don't all meet")
    closed = all(len(items(edge.faces)) == 2 for edge in items(body.edges))
    if bool(body.isSolid) != closed:
        _refuse(kind, name, "its surfaces close, and Fusion keeps them a surface" if closed
                else "it leaves open edges on a solid")
    if closed and int(_required(feature, "operation")) != 3:
        _refuse(kind, name, "the solid it makes is not a new body")
    made = str(body.name)
    if made in entry["bodies"]:
        # SolidCraft sews the others into the first one, which keeps its name.
        entry["bodies"].sort(key=lambda other: other != made)
    entry["body_name"] = made


# ---- Trim

def _reach_points(body):
    """Points around the edges of a cell of a trim."""
    return [point for edge in items(body.edges) for point in _curve_points(edge.geometry)]


def _trimmed_body(feature, cells, name):
    """The surface body that the cells are the pieces of."""
    area = sum(float(cell.cellBody.area) for cell in cells)
    boxes = [_box(cell.cellBody, f"TrimFeature {name}") for cell in cells]
    box = [[pick(one[side][axis] for one in boxes) for axis in range(3)]
           for side, pick in enumerate((min, max))]
    found = [body for body in items(_required(feature, "parentComponent").bRepBodies)
             if body.isSolid is False and _same_area(body.area, area)
             and all(geometry.close(a, b, 1e-3)
                     for a, b in zip(_box(body, f"TrimFeature {name}"), box))]
    if len(found) != 1:
        _refuse("TrimFeature", name, f"its pieces fit {len(found)} surface bodies, and it must trim exactly one")
    return found[0]


def extract_trim(feature, tid, name, suppressed, ctx):
    """One surface body trimmed by a plane, by another surface body, or by sketch curves."""
    kind = "TrimFeature"
    if suppressed:
        _refuse(kind, name, "a suppressed trim has no result to check")
    cells = items(_required(feature, "bRepCells"))
    # A selected cell of a trim is removed.
    kept = [cell for cell in cells if not cell.isSelected]
    if not kept or len(kept) == len(cells):
        _refuse(kind, name, "it removes nothing or everything")
    body = _trimmed_body(feature, cells, name)
    faces = [face for cell in cells for face in items(cell.cellBody.faces)]
    flat = all(type_name(face.geometry) == "Plane" for face in faces)
    keep, gone = ([units.vector3(inner_point(items(cell.cellBody.faces)[0])) for cell in cells
                   if bool(cell.isSelected) is removed] for removed in (False, True))
    entry = dict(id=tid, name=name, kind="surface_trim", suppressed=suppressed, body=str(body.name))
    keep_mm = [[units.cm_to_mm(v) for v in point] for point in keep]
    # Several points pick pieces; a single one would keep its whole side.
    picked_alone = keep_mm if len(keep_mm) > 1 else keep_mm * 2
    picked = _required(feature, "trimTool")
    tool = native(picked)
    sheet = _tool_sheet(tool, flat)
    if sheet is None and type_name(tool) == "BRepBody" and len(items(tool.faces)) == 1:
        tool = items(tool.faces)[0]
    proven = False  # whether each piece was shown to be one that SolidCraft makes, so its point must fit
    if sheet is not None:
        _trim_by_sheet(sheet, picked, cells, body, feature, ctx, entry, name)
        entry["keep"], proven = picked_alone, True
    elif _cuts_by_curve(tool, faces, flat):
        _trim_by_curve(tool, picked, cells, body, feature, ctx, entry, name)
        entry["keep"], proven = picked_alone, True
    elif type_name(tool) == "SketchCircle":
        entry["curves"] = _trim_circle(tool, cells, ctx, name)
        entry["keep"] = keep_mm
    else:
        plane = _split_tool_plane(tool)
        if plane is None:
            _refuse(kind, name, f"it trims with a {type_name(tool) or 'tool'} that is neither a plane, a flat "
                                "face, a surface body, nor a sketch curve")
        relative = _reference(picked, feature, ctx, "trim tool")
        if relative:
            from .joints import turned
            origin, normal = plane
            origin = [v / units.CM_TO_MM for v in _carried_point(relative, [units.cm_to_mm(v) for v in origin])]
            plane = origin, turned(relative, normal)
        if type_name(tool) != "ConstructionPlane" and not flat:
            # SolidCraft cuts with the whole plane. Only flat pieces show at their edges where it goes.
            _refuse(kind, name, "it trims a curved surface with a tool that ends, and SolidCraft would cut on")
        sides = [_side(cell.cellBody, *plane) for cell in cells]
        if 0 in sides:
            _refuse(kind, name, "the plane of its tool cuts more than the trim does")
        stay = {side for cell, side in zip(cells, sides) if not cell.isSelected}
        lost = {side for cell, side in zip(cells, sides) if cell.isSelected}
        if stay & lost:
            entry["keep"] = picked_alone
        elif len(stay) == 1:
            entry["keep"] = keep_mm[:1]
        else:
            _refuse(kind, name, "the pieces on each side of its tool don't show what it cuts")
        entry["plane"] = dict(origin=[units.cm_to_mm(v) for v in plane[0]], normal=plane[1])
    entry["_surface"] = dict(area=sum(float(cell.cellBody.area) for cell in kept),
                             points=(keep, gone, proven))
    return entry


# Sketch curves that SolidCraft takes as a tool, besides those that the plane of a line stands for.
_CURVES = ("SketchLine", "SketchCircle", "SketchArc", "SketchEllipse", "SketchEllipticalArc", "SketchFittedSpline",
           "SketchFixedSpline", "SketchControlPointSpline", "SketchConicCurve")


def _tool_sheet(tool, flat):
    """The surface body that cuts exactly as it is, or None for a tool that is read in another way. One
    flat face cuts a flat surface along its plane, as it always did here."""
    kind = type_name(tool)
    if kind == "BRepBody":
        faces = items(tool.faces)
        alone = len(faces) == 1 and type_name(faces[0].geometry) == "Plane"
        return None if alone and flat else tool
    if kind == "BRepFace" and type_name(tool.geometry) != "Plane" or kind == "BRepFace" and not flat:
        # A face that is a whole surface body is that body.
        body = getattr(tool, "body", None)
        if body is not None and body.isSolid is False and len(items(body.faces)) == 1:
            return body
    return None


def _trim_by_sheet(sheet, picked, cells, body, feature, ctx, entry, name):
    kind, tool = "TrimFeature", str(sheet.name)
    if sheet.isSolid is not False:
        _refuse(kind, name, f"it trims with the solid body {tool}, and SolidCraft takes a surface body only")
    if tool == entry["body"]:
        _refuse(kind, name, "it trims a surface with itself")
    home, owner = getattr(feature, "parentComponent", None), getattr(sheet, "parentComponent", None)
    if (_reference(picked, feature, ctx, "trim tool") or home is None
            or owner is not None and component_key(owner) != component_key(home)):
        _refuse(kind, name, f"its tool {tool} is in another component")
    if [str(other.name) for other in items(home.bRepBodies)].count(tool) != 1:
        _refuse(kind, name, f"the name of its tool {tool} doesn't name exactly one body")
    try:
        cuts.prove_sheet(sheet, [cell.cellBody for cell in cells], cuts.edge_chains(body))
    except Unsupported as why:
        _refuse(kind, name, str(why))
    entry["tool"] = dict(body=tool)


def _cuts_by_curve(tool, faces, flat):
    """Whether a sketch curve is written as one. A straight line cuts a flat surface along its plane,
    and a circle a flat surface that is parallel to its sketch, as they always did here."""
    kind = type_name(tool)
    if kind not in _CURVES or getattr(tool, "parentSketch", None) is None or kind == "SketchLine" and flat:
        return False
    if kind != "SketchCircle" or not flat:
        return True
    normal = geometry.normalize(units.vector3(tool.parentSketch.transform.getAsCoordinateSystem()[3]))
    return any(abs(abs(geometry.dot(geometry.normalize(units.vector3(face.geometry.normal)), normal)) - 1) > 1e-8
               for face in faces)


def _trim_by_curve(tool, picked, cells, body, feature, ctx, entry, name):
    kind = "TrimFeature"
    if bool(getattr(tool, "isConstruction", False)):
        _refuse(kind, name, "it trims with construction geometry")
    sketch, ids = _sketch_curves([tool], ctx, f"{kind} {name}: the tool")
    if _reference(picked, feature, ctx, "trim tool"):
        _refuse(kind, name, "the sketch of its tool stands in another component")
    try:
        cuts.Swept([tool]).prove([cell.cellBody for cell in cells], cuts.edge_chains(body))
    except Unsupported as why:
        _refuse(kind, name, str(why))
    entry["curves"] = dict(sketch=sketch, curves=ids)


def _side(body, origin, normal):
    """1 or -1 for a cell on one side of the plane, 0 for one that lies across it or in it."""
    heights = [geometry.dot([p - o for p, o in zip(point, origin)], normal) for point in _reach_points(body)]
    low, high = min(heights, default=0), max(heights, default=0)
    if low >= -NEAR and high > NEAR:
        return 1
    return -1 if high <= NEAR and low < -NEAR else 0


def _trim_circle(tool, cells, ctx, name):
    """A circle over a flat surface parallel to its sketch, with its two pieces."""
    kind = "TrimFeature"
    sketch, ids = _sketch_curves([tool], ctx, f"{kind} {name}: the tool")
    _origin, _x, _y, up = tool.parentSketch.transform.getAsCoordinateSystem()
    normal = geometry.normalize(units.vector3(up))
    circle = tool.worldGeometry
    area, center = math.pi * float(circle.radius) ** 2, units.vector3(circle.center)

    def is_disk(body):
        inner = items(body.faces)
        if len(inner) != 1 or not _same_area(body.area, area):
            return False
        apart = [p - c for p, c in zip(units.vector3(inner[0].centroid), center)]
        along = geometry.dot(apart, normal)
        return geometry.close([a - along * n for a, n in zip(apart, normal)], [0, 0, 0], NEAR)

    if len(cells) != 2 or sum(is_disk(cell.cellBody) for cell in cells) != 1:
        _refuse(kind, name, "its pieces are not the inside and the outside of its circle")
    return dict(sketch=sketch, curves=ids)


def _settle_changed(feature, entry, check):
    kind, name = type_name(feature), entry["name"]
    body = _one_body(feature, kind, name)
    if str(body.name) != entry["body"]:
        _refuse(kind, name, "the body it leaves has another name than the one it changes")
    if not _same_area(body.area, check["area"]) or abs(float(body.area) - check["area"]) > check.get("near", math.inf):
        _refuse(kind, name, "the area it leaves is not the one its inputs give")
    if "corners" in check:
        left = [units.vector3(vertex.geometry) for vertex in items(body.vertices)]
        if len(left) != len(check["corners"]) or any(
                min(math.dist(corner, point) for point in left) > NEAR for corner in check["corners"]):
            _refuse(kind, name, "its corners are not where its moved edges cross")
    if "faces" in check:
        extra = len(items(body.faces)) - check["faces"]
        if extra not in (0, 1):
            _refuse(kind, name, f"its tangent extension changes the number of faces by {extra}")
        if extra:
            entry["mode"] = "tangent"  # the strip is a face of its own
    keep, gone, proven = check.get("points", ((), (), False))
    stays, goes = ([cuts.on_body(body, point) for point in points] for points in (keep, gone))
    # Without a measurement, the sides of a plane or a circle still show which piece is which.
    if False in stays or True in goes or proven and (None in stays or None in goes):
        _refuse(kind, name, "the points in its pieces don't show which of them it keeps")


# ---- Extend

def extract_extend(feature, tid, name, suppressed, ctx):
    """Straight edges of flat faces, and round ends of cylinders, pushed out along their surface. On
    those a natural and a tangent extension have the same shape; settle tells them apart by the faces."""
    kind = "ExtendFeature"
    if suppressed:
        _refuse(kind, name, "a suppressed extend has no result to check")
    # adsk.fusion.SurfaceExtendTypes: 0 natural, 1 tangent, 2 perpendicular.
    how = int(_required(feature, "extendType"))
    if how not in (0, 1):
        _refuse(kind, name, {2: "a perpendicular extension stands at 90 degrees to its surface, and SolidCraft's "
                                "takes angles below that only"}.get(how, f"extension type {how}"))
    # adsk.fusion.SurfaceExtendAlignment: 0 free edges, 1 aligned with the edges beside them.
    aligned = int(_required(feature, "extendAlignment"))
    if aligned not in (0, 1):
        _refuse(kind, name, f"alignment {aligned}")
    distance = formulas.real(param_value(_required(feature, "distance")))
    if not math.isfinite(distance) or distance <= 0:
        _refuse(kind, name, "its distance must be positive")
    edges = items(_required(feature, "edges"))
    if not edges:
        _refuse(kind, name, "it has no edges")
    body = edges[0].body
    if any(str(edge.body.name) != str(body.name) for edge in edges) or body.isSolid is not False:
        _refuse(kind, name, "its edges are not on one surface body")
    if how == 1 and len(edges) > 1:
        _refuse(kind, name, "a tangent extension of several edges doesn't state how its strips meet")
    check = {}
    if any(math.dist(units.vector3(a.geometry), units.vector3(b.geometry)) <= NEAR
           for i, edge in enumerate(edges) for other in edges[:i]
           for a in _corners(edge) for b in _corners(other)):
        if not aligned:
            _refuse(kind, name, "two of its edges meet, and free edges don't state how the corner is filled")
        check["corners"] = _moved_corners(body, edges, distance, name)
        added = _flat_area(check["corners"])[0] - float(body.area)
        if added <= 0:
            _refuse(kind, name, "its edges don't move out")
    else:
        added = sum(_strip(edge, distance, bool(aligned), how == 1, name) for edge in edges)
    if how == 1:
        check["faces"] = len(items(body.faces))
    return dict(id=tid, name=name, kind="surface_extend", suppressed=suppressed, body=str(body.name),
                edges=[_pick(edge) for edge in edges],
                distance_mm=units.cm_to_mm(distance), neighbours=bool(aligned),
                _surface=dict(area=float(body.area) + added, near=1e-3 * added, **check))


def _moved_corners(body, edges, distance, name):
    """The corners of a flat surface with straight edges after some of them, which may meet, are moved
    out. Each corner is where the lines of its two edges cross then, as SolidCraft makes it."""
    kind, faces, sides = "ExtendFeature", items(body.faces), items(body.edges)
    if (len(faces) != 1 or type_name(faces[0].geometry) != "Plane"
            or any(type_name(side.geometry) != "Line3D" for side in sides)):
        _refuse(kind, name, "two of its edges meet, which is only supported on one flat face with straight edges")
    outline = _closed_outline([_curve_points(side.geometry) for side in sides])
    flat = outline and _flat_area(outline)
    if not flat:
        _refuse(kind, name, "two of its edges meet on a surface with a hole or without one closed outline")
    normal, lines = flat[1], []
    for start, end in zip(outline, outline[1:] + outline[:1]):
        way = geometry.normalize([b - a for a, b in zip(start, end)])
        middle = [(a + b) / 2 for a, b in zip(start, end)]
        picked = any(math.dist(middle, [(a + b) / 2 for a, b in zip(*_curve_points(edge.geometry))]) <= NEAR
                     for edge in edges)
        out = geometry.cross(way, normal)
        lines.append(([a + distance * o for a, o in zip(start, out)] if picked else start, way, out))
    corners = []
    for (at, way, _out), (other, _way, out) in zip([lines[-1]] + lines[:-1], lines):
        lean = geometry.dot(way, out)
        if abs(lean) < 1e-6:
            _refuse(kind, name, "two edges beside each other run in one line, so their corner isn't defined")
        step = geometry.dot([o - a for o, a in zip(other, at)], out) / lean
        corners.append([a + step * w for a, w in zip(at, way)])
    for (_at, way, _out), start, end in zip(lines, corners, corners[1:] + corners[:1]):
        if geometry.dot([b - a for a, b in zip(start, end)], way) <= NEAR:
            _refuse(kind, name, "the edges beside an extended one meet before its distance")
    return corners


def _corners(edge):
    """The two ends of an edge; none for a closed one."""
    ends = [vertex for vertex in (edge.startVertex, edge.endVertex) if vertex is not None]
    if len(ends) == 2 and math.dist(*(units.vector3(end.geometry) for end in ends)) <= NEAR:
        return []
    return ends


def _strip(edge, distance, aligned, tangent, name):
    """The area that the extension of one edge adds."""
    kind = "ExtendFeature"
    faces = items(edge.faces)
    if len(faces) != 1:
        _refuse(kind, name, "an edge is not on the outside of its surface")
    face, curve = faces[0], edge.geometry
    surface, corners = face.geometry, _corners(edge)
    outward = []  # the edge beside each end, continued past it
    for corner in corners:
        at = units.vector3(corner.geometry)
        beside = [other for other in items(face.edges) if token(other) != token(edge)
                  and any(math.dist(at, units.vector3(end.geometry)) <= NEAR for end in _corners(other))]
        if len(beside) != 1 or type_name(beside[0].geometry) != "Line3D":
            _refuse(kind, name, "an edge beside the extended one isn't a single straight edge")
        far = max((units.vector3(end.geometry) for end in _corners(beside[0])), key=lambda p: math.dist(at, p))
        outward.append(geometry.normalize([a - f for a, f in zip(at, far)]))
    if type_name(surface) == "Cylinder" and type_name(curve) in ("Arc3D", "Circle3D"):
        axis = geometry.normalize(units.vector3(surface.axis))
        round_end = geometry.normalize(units.vector3(curve.normal))
        if any(abs(abs(geometry.dot(axis, way)) - 1) > 1e-8 for way in [round_end, *outward]):
            _refuse(kind, name, "an edge is not the square end of a cylinder")
        return float(edge.length) * distance
    if type_name(surface) != "Plane" or type_name(curve) != "Line3D" or len(corners) != 2:
        _refuse(kind, name, "only straight edges of flat faces and round ends of cylinders are supported")
    start, end = (units.vector3(corner.geometry) for corner in corners)
    along = geometry.normalize([b - a for a, b in zip(start, end)])
    across = geometry.cross(units.vector3(surface.normal), along)
    leans = [geometry.dot(way, across) for way in outward]
    if min(abs(lean) for lean in leans) < 1e-6 or leans[0] * leans[1] < 0:
        _refuse(kind, name, "the edges beside the extended one don't lead past it")
    length = math.dist(start, end)
    # The edges beside it go on as they are, so the extended edge gets longer or shorter.
    slides = [geometry.dot(way, along) / abs(lean) for way, lean in zip(outward, leans)]
    if tangent and any(abs(slide) > 1e-6 for slide in slides):
        _refuse(kind, name, "a tangent extension beside slanted edges doesn't state where its sides run")
    if not aligned and any(abs(slide) > 1e-6 for slide in slides):
        _refuse(kind, name, "its edges are free of slanted ones beside them, and SolidCraft continues those")
    longer = length + distance * (slides[1] - slides[0])
    if longer <= NEAR:
        _refuse(kind, name, "the edges beside the extended one meet before its distance")
    return distance * (length + longer) / 2


_SETTLE = {"surface_extrude": _settle_swept, "surface_revolve": _settle_swept, "surface_patch": _settle_patch,
           "surface_stitch": _settle_stitch, "surface_trim": _settle_changed, "surface_extend": _settle_changed}


def settle(feature, entry):
    """Compare the step with what its inputs give. The marker is just after it."""
    _SETTLE[entry["kind"]](feature, entry, entry.pop("_surface"))
