"""Reads Fusion features: extrude, revolve, fillet and hole.

Each function returns a neutral timeline item, or raises Unsupported with a
sentence the caller turns into an "unsupported" entry plus a warning.
"""

import math

from . import geometry, units
from .common import items, param_value, token, type_name


class Unsupported(Exception):
    pass


# adsk.fusion.FeatureOperations
_OPERATIONS = {0: "join", 1: "cut", 2: "intersect", 3: "new", 4: "new"}
# adsk.fusion.HoleTypes
_HOLE_TYPES = {0: "simple", 1: "counterbore", 2: "countersink"}
# adsk.fusion.ExtentDirections
_DIRECTIONS = {0: "positive", 1: "negative", 2: "symmetric"}


def _operation(feature, ctx, name):
    op = int(feature.operation)
    if op == 4:
        ctx.warn(f"{name}: new component is exported as a new body")
    if op not in _OPERATIONS:
        raise Unsupported(f"operation {op}")
    return _OPERATIONS[op]


def _target_point(definition):
    target = getattr(definition, "entity", None)
    if abs(param_value(getattr(definition, "offset", None), 0.0)) > 1e-12:
        raise Unsupported("to-entity offset: SolidCraft has no equivalent surface offset")
    point = getattr(target, "pointOnFace", None)
    if point is None:
        point = getattr(target, "geometry", None)
    if point is None or not hasattr(point, "x"):
        raise Unsupported("to-entity target has no evaluated face or vertex point")
    return units.point3_mm(point)


def _profile_refs(profile_or_collection, ctx):
    """Return (sketch timeline id, [profile refs]) for one or more profiles."""
    profiles = items(profile_or_collection)
    if not profiles:
        raise Unsupported("no profile")
    sketch_id = None
    refs = []
    for prof in profiles:
        if type_name(prof) != "Profile":
            raise Unsupported(f"the profile is a {type_name(prof) or 'face'}, not a sketch profile")
        parent = getattr(prof, "parentSketch", None)
        sid = ctx.resolve(ctx.sketch_ids, parent) if parent is not None else None
        if sid is None and parent is not None:
            sid = ctx.sketch_ids.get(token(getattr(parent, "nativeObject", None)))
        if sid is None:
            raise Unsupported("the profile's sketch is not earlier in the timeline")
        if sketch_id not in (None, sid):
            raise Unsupported("profiles from more than one sketch")
        sketch_id = sid
        loops = []
        for loop in items(prof.profileLoops):
            curves = []
            for pc in items(loop.profileCurves):
                eid = ctx.resolve(ctx.entity_ids, pc.sketchEntity)
                if eid is None:
                    eid = ctx.entity_ids.get(token(getattr(pc.sketchEntity, "nativeObject", None)))
                if eid is None:
                    curve = pc.sketchEntity
                    kind = type_name(curve) or "Unknown"
                    label = str(getattr(curve, "name", "") or kind)
                    raise Unsupported(
                        f"profile curve {label} ({kind}): no exact SolidCraft sketch translation is available")
                curves.append(eid)
            loops.append({"outer": bool(loop.isOuter), "curves": curves})
        ref = {"loops": loops}
        # A centroid is an exact region pick only when it is inside that profile.
        # Fusion provides the centroid in sketch coordinates. Keep loop picks for
        # holes and other regions whose centroid can lie outside the material.
        if len(loops) == 1 and hasattr(prof, "areaProperties") and _centroid_inside(prof):
            center = prof.areaProperties().centroid
            ref["point"] = [units.cm_to_mm(center.x), units.cm_to_mm(center.y)]
        refs.append(ref)
    return sketch_id, refs


def _centroid_inside(profile):
    """Check the proposed pick against the actual trimmed profile boundary."""
    center = profile.areaProperties().centroid
    polygon = []
    for curve in items(items(profile.profileLoops)[0].profileCurves):
        evaluator = curve.geometry.evaluator
        ok, low, high = evaluator.getParameterExtents()
        if not ok:
            return False
        ok, points = evaluator.getStrokes(low, high, 1e-6)
        if not ok or len(points) < 2:
            return False
        if polygon:
            distance = lambda p: (p.x-polygon[-1].x)**2 + (p.y-polygon[-1].y)**2
            if distance(points[-1]) < distance(points[0]):
                points = list(reversed(points))
        polygon.extend(points)
    inside = False
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        if (a.y > center.y) != (b.y > center.y):
            if center.x < (b.x-a.x)*(center.y-a.y)/(b.y-a.y)+a.x:
                inside = not inside
    return inside


def _dist_mm(defn):
    return units.cm_to_mm(param_value(defn.distance))


def _body_name(feature):
    bodies = items(getattr(feature, "bodies", None))
    return str(bodies[0].name) if len(bodies) == 1 and int(feature.operation) in (3, 4) else None


def extract_extrude(feature, tid, name, suppressed, ctx):
    thin = None
    if bool(getattr(feature, "isThinExtrude", False)):
        thickness = units.cm_to_mm(param_value(getattr(feature, "thinExtrudeWallThicknessOne", None), 0.0))
        location = getattr(feature, "thinExtrudeWallLocationOne", None)
        # Only centered walls have orientation-independent equivalence. Fusion's
        # side-one convention has not been verified against profile loop winding.
        try:
            import adsk.fusion
            centered = adsk.fusion.ThinExtrudeWallLocation.CenterThinExtrudeWallLocation
        except (ImportError, AttributeError):
            raise Unsupported("thin extrude: Fusion wall-location enum is unavailable") from None
        if location != centered:
            raise Unsupported("thin extrude: one-sided wall orientation versus profile loop winding is unverified")
        if thickness <= 0:
            raise Unsupported("thin extrude: evaluated wall thickness is missing or nonpositive")
        if bool(getattr(feature, "hasTwoExtents", False)):
            second = units.cm_to_mm(param_value(getattr(feature, "thinExtrudeWallThicknessTwo", None), 0.0))
            if second != thickness or getattr(feature, "thinExtrudeWallLocationTwo", None) != centered:
                raise Unsupported("thin extrude: different walls on the two axial extents are not representable")
        thin = {"thickness_mm": thickness, "side": "center"}
    sketch_id, refs = _profile_refs(feature.profile, ctx)
    operation = _operation(feature, ctx, name)
    start = getattr(feature, "startExtent", None)
    start_offset = 0.0
    if type_name(start) == "OffsetStartDefinition":
        start_offset = units.cm_to_mm(param_value(start.offset))
    elif type_name(start) == "FromEntityStartDefinition":
        plane = getattr(getattr(start, "entity", None), "geometry", None)
        if plane is None or not hasattr(plane, "normal"):
            raise Unsupported("from-entity start has no evaluated plane")
        origin, _x, _y, normal = items(feature.profile)[0].parentSketch.transform.getAsCoordinateSystem()
        n = geometry.normalize(units.vector3(normal))
        pn = geometry.normalize(units.vector3(plane.normal))
        if abs(abs(geometry.dot(n, pn)) - 1) > 1e-8:
            raise Unsupported("from-entity start is not parallel to the sketch")
        start_offset = geometry.dot([a-b for a, b in zip(units.point3_mm(plane.origin), units.point3_mm(origin))], n)
        start_offset += units.cm_to_mm(param_value(getattr(start, "offset", None), 0.0))
    elif start is not None and type_name(start) != "ProfilePlaneStartDefinition":
        raise Unsupported("extrude start " + type_name(start) + ": emitter has no verified start offset field")


    extent = None
    two = bool(getattr(feature, "hasTwoExtents", False))
    both_through = two and all(type_name(e) == "ThroughAllExtentDefinition" for e in (feature.extentOne, feature.extentTwo))
    if two and not both_through:
        e1, e2 = feature.extentOne, feature.extentTwo
        if type_name(e1) == "DistanceExtentDefinition" and type_name(e2) == "DistanceExtentDefinition":
            extent = geometry.extrude_extent("two_sides", _dist_mm(e1), _dist_mm(e2))
    else:
        defn = getattr(feature, "extentOne", None) or feature.extentDefinition
        kind = type_name(defn)
        if kind == "DistanceExtentDefinition":
            extent = geometry.extrude_extent(
                "symmetric" if bool(getattr(feature, "isSymmetric", False)) else "one_side",
                (-abs(_dist_mm(defn)) if int(getattr(feature, "extentDirection", 0)) == 1
                 else _dist_mm(defn)), symmetric_full_length=True)
        elif kind == "SymmetricExtentDefinition":
            extent = geometry.extrude_extent(
                "symmetric", _dist_mm(defn), symmetric_full_length=bool(getattr(defn, "isFullLength", True))
            )
        elif kind == "ToEntityExtentDefinition":
            target = getattr(defn, "entity", None)
            plane = getattr(target, "geometry", None)
            if plane is None or not hasattr(plane, "normal") or not hasattr(plane, "origin"):
                extent = {"type": "to_entity", "point_mm": _target_point(defn),
                          "extend_to_face": bool(getattr(defn, "isExtended", False))}
            else:
                prof = items(feature.profile)[0]
                origin, _x, _y, normal = prof.parentSketch.transform.getAsCoordinateSystem()
                n = geometry.normalize(units.vector3(normal))
                pn = geometry.normalize(units.vector3(plane.normal))
                dot = lambda a, b: sum(x*y for x, y in zip(a, b))
                if abs(abs(dot(n, pn)) - 1.0) > 1e-8:
                    raise Unsupported("to-entity extrude target is not parallel to the profile")
                delta = [a-b for a, b in zip(units.point3_mm(plane.origin), units.point3_mm(origin))]
                distance = dot(delta, n) - start_offset
                offset = units.cm_to_mm(param_value(getattr(defn, "offset", None), 0.0))
                distance += offset if distance >= 0 else -offset
                extent = geometry.extrude_extent("one_side", distance)
        elif kind == "ThroughAllExtentDefinition":
            if int(feature.operation) != 1:
                direction = int(getattr(defn, "direction", 0))
                extent = {"type": "through_all", "direction": "symmetric" if two or direction == 2 else
                          "negative" if bool(getattr(defn, "isFlipDirection", False)) or direction == 1 else "positive"}
            else:
                bodies = items(getattr(feature, "participantBodies", None))
                if not bodies:
                    bodies = items(getattr(getattr(feature, "parentComponent", None), "bRepBodies", None))
                origin, _, _, normal = items(feature.profile)[0].parentSketch.transform.getAsCoordinateSystem()
                origin = units.point3_mm(origin)
                normal = geometry.normalize(units.vector3(normal))
                import itertools
                projections = []
                for body in bodies:
                    box = getattr(body, "boundingBox", None)
                    if box is None:
                        raise Unsupported("through-all participant has no evaluated bounds")
                    for corner in itertools.product(*zip(units.point3_mm(box.minPoint), units.point3_mm(box.maxPoint))):
                        projections.append(geometry.dot([a-b for a, b in zip(corner, origin)], normal) - start_offset)
                if not projections:
                    raise Unsupported("through-all extrude has no evaluated participant bounds")
                for taper_name in ("taperAngle", "taperAngleOne", "taperAngleTwo"):
                    try:
                        tapered = abs(param_value(getattr(feature, taper_name, None), 0.0)) > 1e-12
                    except RuntimeError:
                        tapered = False
                    if tapered:
                        raise Unsupported("a tapered through-all cut")
                ahead = max(projections)
                behind = -min(projections)
                if two or both_through or int(getattr(defn, "direction", 0)) == 2:
                    extent = geometry.extrude_extent("two_sides", max(ahead, 0.0) + 1.0, max(behind, 0.0) + 1.0)
                elif ahead > 1e-9 and behind > 1e-9:
                    # Material on both sides of the profile: only Fusion's own side flag decides.
                    if hasattr(defn, "isFlipDirection"):
                        flip = bool(defn.isFlipDirection)
                    elif int(getattr(defn, "direction", -1)) in (0, 1):
                        flip = int(defn.direction) == 1
                    else:
                        raise Unsupported("a through-all cut with material on both sides and no stated side")
                    extent = geometry.extrude_extent("one_side", -(behind + 1.0) if flip else ahead + 1.0)
                elif ahead > 1e-9:
                    extent = geometry.extrude_extent("one_side", ahead + 1.0)
                elif behind > 1e-9:
                    # All the material lies behind the profile: a through-all cut goes there.
                    extent = geometry.extrude_extent("one_side", -(behind + 1.0))
                else:
                    raise Unsupported("a through-all cut whose bodies don't reach past its profile")
    if extent is None:
        raise Unsupported("extrude extent " + type_name(getattr(feature, "extentOne", None)) +
                          (" / " + type_name(feature.extentTwo) if two else "") +
                          ": no evaluated planar distance available")

    # Modern Fusion exposes independent angles. Do not hide failed evaluated
    # parameters as zero draft: that changes both volume and side faces.
    def taper_degrees(*attributes):
        for attribute in attributes:
            try:
                value = getattr(feature, attribute, None)
                if value is not None:
                    return units.rad_to_deg(param_value(value))
            except (RuntimeError, ValueError, TypeError):
                raise Unsupported("extrude " + attribute + ": evaluated taper is unavailable") from None
        return 0.0

    taper = taper_degrees("taperAngleOne", "taperAngle")
    taper2 = taper_degrees("taperAngleTwo", "taperAngle") if two else None
    if two and extent["type"] != "two_sides" and (taper or taper2):
        raise Unsupported("extrude: tapered two-sided through-all extent")

    return {
        "id": tid, "name": name, "kind": "extrude", "suppressed": suppressed,
        "sketch": sketch_id, "profiles": refs, "operation": operation,
        "extent": extent, "taper_deg": taper, "start_offset_mm": start_offset,
        **({"taper2_deg": taper2} if extent["type"] == "two_sides" else {}),
        **({"thin": thin} if thin else {}),
        "body_name": _body_name(feature),
        "targets": [str(b.name) for b in items(getattr(feature, "participantBodies", None))],
    }


def extract_revolve(feature, tid, name, suppressed, ctx):
    sketch_id, refs = _profile_refs(feature.profile, ctx)
    operation = _operation(feature, ctx, name)
    axis = feature.axis
    axis_model = None
    if type_name(axis) == "SketchLine":
        axis_id = ctx.entity_ids.get(token(axis))
        if axis_id is None:
            raise Unsupported("the revolve axis is not in an earlier sketch")
        axis_model = {"type": "sketch_line", "entity": axis_id}
    else:
        line = getattr(axis, "geometry", None)
        if type_name(line) not in ("Line3D", "InfiniteLine3D"):
            raise Unsupported("revolve axis is not an evaluated linear axis or edge")
        point = units.point3_mm(line.origin)
        direction = geometry.normalize(units.vector3(line.direction))
        sketch = ctx.sketch_entries[sketch_id]
        plane = sketch["plane"]
        x, y = plane["x_dir"], plane["y_dir"]
        normal = [x[1]*y[2]-x[2]*y[1], x[2]*y[0]-x[0]*y[2], x[0]*y[1]-x[1]*y[0]]
        delta = [a-b for a, b in zip(point, plane["origin"])]
        dot = lambda a, b: sum(u*v for u, v in zip(a, b))
        if abs(dot(delta, normal)) > 1e-6 or abs(dot(direction, normal)) > 1e-8:
            raise Unsupported("revolve axis does not lie in the profile plane")
        start = [dot(delta, x), dot(delta, y)]
        end = [start[0]+dot(direction, x), start[1]+dot(direction, y)]
        axis_id = "axis_" + tid
        sketch["lines"].append({"id": axis_id, "start": start, "end": end, "construction": True})
        axis_model = {"type": "sketch_line", "entity": axis_id,
                      "point": point, "direction": direction}
    definition = getattr(feature, "extentDefinition", None)
    if type_name(definition) == "ToEntityExtentDefinition":
        return {"id": tid, "name": name, "kind": "revolve", "suppressed": suppressed,
                "sketch": sketch_id, "profiles": refs, "axis": axis_model,
                "to_point_mm": _target_point(definition), "angle_deg": 360,
                "operation": operation, "body_name": _body_name(feature)}
    extent_name = type_name(definition)
    if extent_name and extent_name not in (
        "FullExtentDefinition", "AngleExtentDefinition", "TwoSidesAngleExtentDefinition"
    ):
        raise Unsupported("revolve extent " + extent_name)
    symmetric = bool(getattr(feature, "isSymmetric", False)) or int(getattr(feature, "extentType", -1)) == 1
    try:
        # Fusion states a symmetric revolve on its angle extent, with the angle of one side.
        symmetric = symmetric or bool(getattr(getattr(feature, "extentDefinition", None), "isSymmetric", False))
    except RuntimeError:
        pass
    try:
        angle_two = param_value(getattr(feature, "angleTwo", None), 0.0)
    except RuntimeError:
        # Fusion can reject reading the inactive second extent.
        angle_two = 0.0
    angle_one = getattr(feature, "angleOne", None)
    definition = getattr(feature, "extentDefinition", None)
    if type_name(definition) == "TwoSidesAngleExtentDefinition":
        angle_one = definition.angleOne
        angle_two = param_value(definition.angleTwo)
        symmetric = False
    if extent_name == "FullExtentDefinition":
        angle = 360.0
        angle_two = 0.0
        symmetric = False
    elif angle_one is not None:
        angle = units.rad_to_deg(param_value(angle_one))
    else:
        defn = feature.extentDefinition
        if type_name(defn) == "FullExtentDefinition":
            angle = 360.0
        elif type_name(defn) != "AngleExtentDefinition":
            raise Unsupported("revolve extent " + type_name(defn) + ": evaluated angle or target face point is unavailable")
        else:
            angle = units.rad_to_deg(param_value(defn.angle))
    total = 2 * abs(angle) if symmetric else abs(angle) + abs(units.rad_to_deg(angle_two))
    if not math.isfinite(total) or total > 360 + 1e-9:
        raise Unsupported("revolve combined angle exceeds a full turn or is non-finite")
    if abs(angle) <= 1e-9 or abs(angle) > 360 + 1e-9:
        raise Unsupported(f"a revolve angle of {angle:g} degrees")
    return {
        "id": tid, "name": name, "kind": "revolve", "suppressed": suppressed,
        "sketch": sketch_id, "profiles": refs,
        "axis": axis_model,
        "angle_deg": 2 * angle if symmetric else angle, "angle2_deg": units.rad_to_deg(angle_two),
        "symmetric": symmetric, "operation": operation, "body_name": _body_name(feature),
    }


def extract_sweep(feature, tid, name, suppressed, ctx):
    # A taper angle is not SolidCraft's linear end scale. Keep that distinction explicit.
    for field, label in (("taperAngle", "taper"),):
        if abs(param_value(getattr(feature, field, None), 0.0)) > 1e-12:
            raise Unsupported("sweep " + label + " has no verified exact translation")
    twist = units.rad_to_deg(param_value(getattr(feature, "twistAngle", None), 0.0))
    if not math.isfinite(twist) or abs(twist) > 1440:
        raise Unsupported("sweep twistAngle outside SolidCraft range of +/-1440 degrees")
    if getattr(feature, "guideRail", None) is not None or getattr(feature, "guideSurface", None) is not None:
        raise Unsupported("sweep guide rails or guide surface have no verified exact translation")
    for field, expected in (("distanceOne", 1.0), ("distanceTwo", 0.0)):
        if abs(param_value(getattr(feature, field, None), expected) - expected) > 1e-12:
            raise Unsupported("partial or two-sided sweep path has no verified exact translation")
    orientation = int(feature.orientation)
    if orientation not in (0, 1):
        raise Unsupported("sweep orientation " + str(orientation))
    sketch_id, refs = _profile_refs(feature.profile, ctx)
    path = []
    for entry in items(feature.path):
        curve = getattr(entry, "entity", None)
        parent = getattr(curve, "parentSketch", None)
        sid = ctx.resolve(ctx.sketch_ids, parent) if parent is not None else None
        eid = ctx.entity_ids.get(token(curve))
        ref = getattr(ctx, "base_edge_refs", {}).get(token(curve))
        if ref is None:
            ref = getattr(ctx, "base_edge_refs", {}).get(token(getattr(curve, "nativeObject", None)))
        if ref is not None:
            sid, eid = ref
        if sid is None or eid is None:
            raise Unsupported("sweep path is not an earlier exported sketch curve")
        path.append({"sketch": sid, "curve": eid})
    if not path:
        raise Unsupported("sweep has no path curves")
    return {"id": tid, "name": name, "kind": "sweep", "suppressed": suppressed,
            "sketch": sketch_id, "profiles": refs, "path": path,
            "orientation": "perpendicular" if orientation == 0 else "parallel",
            "twist_deg": twist,
            "operation": _operation(feature, ctx, name), "body_name": _body_name(feature),
            "targets": [str(b.name) for b in items(getattr(feature, "participantBodies", None))]}


def extract_fillet(feature, tid, name, suppressed, ctx):
    if bool(getattr(feature, "isG2", False)):
        raise Unsupported("curvature (G2) fillet continuity")
    options = {}
    if getattr(feature, "isRollingBallCorner", True) is False:
        corners = items(_required(feature, "setbackVertices"))
        options.update(corner="g2", setbacks=[])
        for corner in corners:
            distances = [units.cm_to_mm(param_value(d)) for d in items(_required(corner, "distances"))]
            if not distances or max(distances) - min(distances) > 1e-9:
                raise Unsupported("setback fillet: unequal per-edge distances; solid.fillet requires one distance per vertex")
            options["setbacks"].append(dict(vertex=units.point3_mm(_required(corner, "vertex").geometry), distance=distances[0]))
        if not corners:
            raise Unsupported("setback fillet: no evaluated setback vertices")
    if options and len(items(feature.edgeSets)) != 1:
        raise Unsupported("setback fillet: multiple radius sets require per-edge radius emission")
    sets = []
    for es in items(feature.edgeSets):
        variable = type_name(es) == "VariableRadiusFilletEdgeSet"
        if type_name(es) not in ("ConstantRadiusFilletEdgeSet", "VariableRadiusFilletEdgeSet"):
            raise Unsupported(f"{type_name(es)}: unresolved edge selection")
        if variable:
            # The shared fillet command selects either variable radius or chord
            # length. Emitting chord here would discard the endpoint radii.
            if bool(getattr(es, "isChordLength", False)):
                raise Unsupported("VariableRadiusFilletEdgeSet: chord-length variable radii cannot be represented by solid.fillet")
            if len(items(feature.edgeSets)) != 1 or options:
                raise Unsupported("VariableRadiusFilletEdgeSet: multiple sets or setback corner")
            selected = items(getattr(es, "edges", None) or getattr(es, "entities", None))
            if len(selected) != 1 or not getattr(selected[0], "startVertex", None):
                raise Unsupported("VariableRadiusFilletEdgeSet: one oriented open edge required")
            if items(getattr(es, "midPositions", None)):
                raise Unsupported("VariableRadiusFilletEdgeSet: intermediate radius interpolation unavailable")
            if getattr(es, "startRadius", None) is None or getattr(es, "endRadius", None) is None:
                raise Unsupported("VariableRadiusFilletEdgeSet: evaluated endpoint radii unavailable")
            options.update(fillet_type="variable", radius2_mm=units.cm_to_mm(param_value(es.endRadius)),
                           start=units.point3_mm(selected[0].startVertex.geometry), tangent_chain=False)
        if int(getattr(es, "continuity", 1) or 1) != 1:
            raise Unsupported("curvature (G2) fillet continuity")
        if bool(getattr(es, "isChordLength", False)) and len(items(feature.edgeSets)) != 1:
            raise Unsupported("chord-length fillet multiple edge sets")
        edges = []
        for edge in items(getattr(es, "edges", None) or getattr(es, "entities", None)):
            if not hasattr(edge, "pointOnEdge"):
                raise Unsupported("fillet face or feature selections are not edge selections")
            edges.append({"point": units.point3_mm(edge.pointOnEdge)})
        if not edges:
            raise Unsupported("a fillet with no readable edges")
        sets.append({"radius_mm": units.cm_to_mm(param_value(es.startRadius if variable else es.radius)), "edges": edges})
    if not sets:
        raise Unsupported("a fillet with no edge sets")
    return {
        "id": tid, "name": name, "kind": "fillet", "suppressed": suppressed,
        "edge_sets": sets, **options,
        **({"fillet_type": "chord"} if bool(getattr(items(feature.edgeSets)[0], "isChordLength", False)) else {}),
    }


def extract_hole(feature, tid, name, suppressed, ctx):
    hole_type = _HOLE_TYPES.get(int(feature.holeType))
    if hole_type is None:
        raise Unsupported(f"HoleFeature {name}: holeType {feature.holeType}")
    pos_def = feature.holePositionDefinition
    placement = type_name(pos_def)
    if placement not in ("SketchPointsHolePositionDefinition", "PointHolePositionDefinition",
                         "ConcentricHolePositionDefinition", "EdgeHolePositionDefinition"):
        raise Unsupported(f"HoleFeature {name}: placement {placement}")
    positions, direction = [], None
    if type_name(pos_def) != "SketchPointsHolePositionDefinition":
        center = getattr(feature, "position", None)
        vector = getattr(feature, "direction", None)
        if center is None or vector is None:
            raise Unsupported(f"HoleFeature {name}: {placement} has no evaluated position/direction")
        positions = [units.point3_mm(center)]
        direction = geometry.normalize(units.vector3(vector))
    for sp in items(getattr(pos_def, "sketchPoints", None)):
        positions.append(units.point3_mm(sp.worldGeometry))
        if direction is None:
            _o, _x, _y, z_axis = sp.parentSketch.transform.getAsCoordinateSystem()
            # The sketch normal points out of the face the hole starts on.
            direction = geometry.negate(geometry.normalize(units.vector3(z_axis)))
    if not positions:
        raise Unsupported("a hole with no position")
    evaluated_direction = getattr(feature, "direction", None)
    if evaluated_direction is not None:
        direction = geometry.normalize(units.vector3(evaluated_direction))

    extent_def = feature.extentDefinition
    if type_name(extent_def) == "OneSideToExtentDefinition":
        # Hole to-extent definitions expose toEntity directly, not extent.
        target = getattr(extent_def, "toEntity", None)
        if target is None:
            raise Unsupported("one-side to-entity hole: Fusion did not provide a target entity")
    kind = type_name(extent_def)
    if kind in ("DistanceExtentDefinition", "DistanceHoleExtentDefinition"):
        extent = {"type": "distance", "distance_mm": abs(_dist_mm(extent_def))}
    elif kind in ("ThroughAllExtentDefinition", "AllHoleExtentDefinition", "AllExtentDefinition"):
        extent = {"type": "through_all"}
    elif kind in ("ToEntityExtentDefinition", "ToEntityHoleExtentDefinition", "OneSideToExtentDefinition"):
        plane = getattr(getattr(extent_def, "toEntity", None) or getattr(extent_def, "entity", None), "geometry", None)
        if plane is None or not hasattr(plane, "normal"):
            raise Unsupported("to-entity hole target has no evaluated plane")
        normal = geometry.normalize(units.vector3(plane.normal))
        denominator = geometry.dot(direction, normal)
        if abs(denominator) < 1e-9:
            raise Unsupported("to-entity hole direction is parallel to target")
        if abs(abs(denominator) - 1.0) > 1e-9:
            raise Unsupported(f"HoleFeature {name}: oblique to-entity termination")
        origin = units.point3_mm(plane.origin)
        distances = [geometry.dot([a-b for a, b in zip(origin, pos)], normal) / denominator
                     for pos in positions]
        if min(distances) <= 0 or max(distances) - min(distances) > 1e-6:
            raise Unsupported("to-entity hole positions have different or nonpositive depths")
        extent = {"type": "distance", "distance_mm": distances[0]}

    else:
        raise Unsupported("this hole extent: " + kind)

    item = {
        "id": tid, "name": name, "kind": "hole", "suppressed": suppressed,
        "hole_type": hole_type, "positions": positions, "direction": direction,
        "diameter_mm": units.cm_to_mm(param_value(feature.holeDiameter)),
        "extent": extent,
    }
    info = getattr(feature, "tapInfo", None)
    if info is not None:
        modeled = getattr(feature, "isModeled", None)
        if modeled is not False:
            raise Unsupported(f"HoleFeature {name}: modeled or unknown tapped thread geometry")
        item["thread"] = {
            "modeled": False,
            "standard": str(_required(info, "threadType")),
            "designation": str(_required(info, "threadDesignation")),
            "class": str(_required(info, "threadClass")),
            "right_handed": bool(_required(info, "isRightHanded")),
        }
    tip = getattr(feature, "tipAngle", None)
    if tip is not None:
        item["tip_angle_deg"] = units.rad_to_deg(param_value(tip))
    if hole_type == "counterbore":
        item["counterbore_diameter_mm"] = units.cm_to_mm(param_value(feature.counterboreDiameter))
        item["counterbore_depth_mm"] = units.cm_to_mm(param_value(feature.counterboreDepth))
    elif hole_type == "countersink":
        item["countersink_diameter_mm"] = units.cm_to_mm(param_value(feature.countersinkDiameter))
        item["countersink_angle_deg"] = units.rad_to_deg(param_value(feature.countersinkAngle))
    return item


def _construction_vector(value, label, point=False):
    try:
        v = units.point3_mm(value) if point else units.vector3(value)
        if len(v) != 3 or not all(math.isfinite(c) for c in v):
            raise ValueError("non-finite coordinates")
        if not point and geometry.dot(v, v) < geometry.TOL ** 2:
            raise ValueError("zero direction")
        return v if point else geometry.normalize(v)
    except Exception as exc:
        raise Unsupported(f"construction {label}: evaluated geometry unavailable or invalid") from exc


def _construction_geometry(feature):
    try:
        g = feature.geometry
        if g is None:
            raise ValueError("missing geometry")
        return g
    except Exception as exc:
        raise Unsupported("construction definition has no evaluated geometry") from exc


def extract_plane(feature, tid, name, suppressed, ctx):
    """Use Fusion's evaluated plane for every construction definition."""
    plane = _construction_geometry(feature)
    origin = _construction_vector(getattr(plane, "origin", None), "plane origin", point=True)
    normal = _construction_vector(getattr(plane, "normal", None), "plane normal")
    seed = [1.0, 0.0, 0.0] if abs(normal[0]) < 0.9 else [0.0, 1.0, 0.0]
    x = geometry.normalize(geometry.cross(seed, normal))
    y = geometry.cross(normal, x)
    return {"id": tid, "name": name, "kind": "construction_plane",
            "suppressed": suppressed,
            "plane": {"origin": origin, "x_dir": x, "y_dir": y}}


def extract_axis(feature, tid, name, suppressed, ctx):
    line = _construction_geometry(feature)
    return {"id": tid, "name": name, "kind": "construction_axis",
            "suppressed": suppressed,
            "axis": {
                "origin": _construction_vector(getattr(line, "origin", None), "axis origin", point=True),
                "direction": _construction_vector(getattr(line, "direction", None), "axis direction")}}


def extract_point(feature, tid, name, suppressed, ctx):
    return {"id": tid, "name": name, "kind": "construction_point",
            "suppressed": suppressed,
            "point": _construction_vector(_construction_geometry(feature), "point", point=True)}


def extract_base(feature, tid, name, suppressed, ctx):
    collection = getattr(feature, "bodies", None)
    if collection is None:
        raise Unsupported("base feature body collection is unavailable")
    bodies = items(collection)
    if not bodies:
        return {"id": tid, "name": name, "kind": "empty_base", "suppressed": suppressed}
    if all(getattr(b, "faces", None) is not None and not items(b.faces) for b in bodies):
        from .wire import extract_wires
        return extract_wires(bodies, tid, name, suppressed, ctx)
    import os
    import tempfile
    payloads = []
    manager = feature.parentComponent.parentDesign.exportManager
    with tempfile.TemporaryDirectory(prefix="dutchman-step-", dir=ctx.step_directory) as directory:
        for index, body in enumerate(bodies):
            path = os.path.join(directory, str(index) + ".step")
            # STEP export geometry is a Component, not a BRepBody. Export only
            # when that component contains exactly this base feature's body.
            component = feature.parentComponent
            component_bodies = items(getattr(component, "bRepBodies", None))
            if len(bodies) != 1 or len(component_bodies) != 1 or token(component_bodies[0]) != token(body):
                raise Unsupported("base feature STEP export requires an isolated single-body component")
            try:
                options = manager.createSTEPExportOptions(path, component)
                exported = manager.execute(options)
            except Exception:
                raise Unsupported("base feature STEP export: Fusion rejected the component geometry") from None
            if not exported:
                raise Unsupported("base feature STEP export failed for the isolated component")
            with open(path, encoding="utf-8") as stream:
                payloads.append({"name": str(body.name), "step_text": stream.read()})
    return {"id": tid, "name": name, "kind": "base_step", "suppressed": suppressed,
            "step_bodies": payloads}



def extract_occurrence(feature, tid, name, suppressed, ctx):
    raise Unsupported("assembly occurrence transforms and body instances are not supported")


def extract_mirror(feature, tid, name, suppressed, ctx):
    plane = getattr(getattr(feature, "mirrorPlane", None), "geometry", None)
    if plane is None or not hasattr(plane, "normal"):
        raise Unsupported("mirror plane has no evaluated planar geometry")
    entities = items(feature.inputEntities)
    if not entities:
        raise Unsupported("mirror has no readable selections")
    if all(type_name(e) == "BRepBody" for e in entities):
        selection = "bodies"
    elif all(type_name(e).endswith("Feature") for e in entities):
        selection = "features"
    else:
        raise Unsupported("mirror requires all bodies or all features")
    return {"id": tid, "name": name, "kind": "mirror", "suppressed": suppressed,
            selection: [str(e.name) for e in entities],
            "plane": {"origin": units.point3_mm(plane.origin),
                      "normal": geometry.normalize(units.vector3(plane.normal))}}


def extract_move(feature, tid, name, suppressed, ctx):
    if bool(getattr(feature, "isCopy", False)):
        raise Unsupported("Move/Copy body copy mode has no exact neutral translation")
    entities = items(getattr(feature, "inputEntities", None))
    if entities and all(type_name(e) == "BRepFace" for e in entities):
        return extract_move_face(feature, tid, name, suppressed, ctx)
    if not entities or any(type_name(e) != "BRepBody" or not getattr(e, "name", None) for e in entities):
        raise Unsupported("move requires body identity mapping for named body inputs")
    definition = getattr(feature, "definition", None)
    transform = getattr(definition, "transform", None)
    if transform is None:
        transform = getattr(feature, "transform", None)
    if transform is None:
        raise Unsupported("move has no evaluated rigid transform")
    import math
    matrix = [[float(transform.getCell(r, c)) for c in range(4)] for r in range(4)]
    if not all(math.isfinite(v) for row in matrix for v in row):
        raise Unsupported("move transform contains non-finite values")
    if any(abs(matrix[3][c] - (1 if c == 3 else 0)) > 1e-9 for c in range(4)):
        raise Unsupported("move transform is not affine")
    rotation = [row[:3] for row in matrix[:3]]
    if any(abs(geometry.dot(a, b) - (1 if i == j else 0)) > 1e-9
           for i, a in enumerate(rotation) for j, b in enumerate(rotation)):
        raise Unsupported("move transform is not rigid")
    a, b, c = rotation
    determinant = a[0]*(b[1]*c[2]-b[2]*c[1])-a[1]*(b[0]*c[2]-b[2]*c[0])+a[2]*(b[0]*c[1]-b[1]*c[0])
    if abs(determinant - 1) > 1e-9:
        raise Unsupported("move transform contains a reflection")
    for row in matrix[:3]:
        row[3] = units.cm_to_mm(row[3])
    return {"id": tid, "name": name, "kind": "move", "suppressed": suppressed,
            "bodies": [str(e.name) for e in entities], "matrix": matrix}


def _split_tool(feature, what):
    """The splitting tool as ("plane", plane) or ("face", {"body", "point"}); anything else is refused."""
    if getattr(feature, "isSplittingToolExtended", True) is False:
        raise Unsupported(f"{what} tool is not extended: SolidCraft extends the tool's surface, so a trimmed tool is refused")
    tool = getattr(feature, "splittingTool", None)
    kind = type_name(tool)
    if kind == "BRepBody":
        faces = items(getattr(tool, "faces", None))
        if len(faces) != 1:
            raise Unsupported(f"{what} tool body with {len(faces)} faces: only a single-face surface body can be a tool")
        tool, kind = faces[0], "BRepFace"
    if kind == "BRepFace":
        owner = getattr(tool, "body", None)
        point = getattr(tool, "pointOnFace", None)
        if owner is None or not getattr(owner, "name", None) or point is None:
            raise Unsupported(f"{what} tool face: a named body and a point on the face are required")
        return "face", {"body": str(owner.name), "point": units.point3_mm(point)}
    if kind in ("Sketch", "SketchCurve", "SketchLine", "SketchArc", "SketchFittedSpline", "Path", "Profile"):
        raise Unsupported(f"{what} tool {kind}: only a plane, a face or a single-face surface body is supported")
    plane = getattr(tool, "geometry", None)
    if plane is None and hasattr(tool, "normal"):
        plane = tool
    if plane is None or not hasattr(plane, "normal"):
        raise Unsupported(f"{what} requires an evaluated plane, face or surface body as the splitting tool")
    return "plane", plane


def extract_split(feature, tid, name, suppressed, ctx):
    body = getattr(feature, "splitBody", None)
    if body is None:
        bodies = items(getattr(feature, "bodies", None))
        body = bodies[0] if bodies else None
    if body is None or not getattr(body, "name", None):
        raise Unsupported("split requires a named body")
    method, tool = _split_tool(feature, "split")
    entry = {"id": tid, "name": name, "kind": "split", "suppressed": suppressed, "body": str(body.name)}
    if method == "face":
        entry["tool_face"] = tool
    else:
        entry["plane"] = {"origin": units.point3_mm(tool.origin),
                          "normal": [-v for v in geometry.normalize(units.vector3(tool.normal))]}
    return entry


# adsk.fusion.SplitFaceSplitTypes
_SURFACE_INTERSECTION_SPLIT = 2


def extract_split_face(feature, tid, name, suppressed, ctx):
    split_type = getattr(feature, "splitType", None)
    if split_type is not None and int(split_type) != _SURFACE_INTERSECTION_SPLIT:
        raise Unsupported("split face: only the surface-intersection split type is supported (not along-vector or closest-point)")
    faces = items(getattr(feature, "facesToSplit", None)) or items(getattr(feature, "faces", None))
    if not faces or any(type_name(f) != "BRepFace" or getattr(f, "pointOnFace", None) is None for f in faces):
        raise Unsupported("split face requires explicit face selections")
    owners = {str(getattr(getattr(f, "body", None), "name", "")) for f in faces}
    if len(owners) != 1 or "" in owners:
        raise Unsupported("split face: the faces must belong to one named body")
    method, tool = _split_tool(feature, "split face")
    entry = {"id": tid, "name": name, "kind": "split_face", "suppressed": suppressed,
             "body": owners.pop(), "faces": [units.point3_mm(f.pointOnFace) for f in faces]}
    if method == "face":
        entry["tool_face"] = tool
    else:
        # Unlike the body split, the face split keeps the plane's own orientation.
        entry["plane"] = {"origin": units.point3_mm(tool.origin),
                          "normal": geometry.normalize(units.vector3(tool.normal))}
    return entry


# adsk.fusion.SurfaceContinuityTypes
_CONTINUITY = {0: "g0", 1: "g1", 2: "g2"}


def extract_patch(feature, tid, name, suppressed, ctx):
    if int(feature.operation) != 3:
        raise Unsupported("patch operation other than new body: stitching the patch into a target is not represented")
    if items(getattr(feature, "interiorRailsAndPoints", None)):
        raise Unsupported("patch interior rails or points are not represented")
    boundary = getattr(feature, "boundaryCurve", None)
    entities = items(getattr(boundary, "pathEntities", None)) if boundary is not None else []
    if not entities or any(type_name(e) != "BRepEdge" for e in entities):
        raise Unsupported("patch boundary must be a loop of model edges; sketch-curve boundaries are not represented")
    continuity = int(getattr(feature, "continuity", 0))
    if continuity not in _CONTINUITY:
        raise Unsupported(f"patch continuity {continuity}: only G0, G1 and G2 are supported")
    owners = {str(e.body.name) for e in entities if getattr(getattr(e, "body", None), "name", None)}
    entry = {"id": tid, "name": name, "kind": "patch", "suppressed": suppressed,
             "edges": [units.point3_mm(e.pointOnEdge) for e in entities],
             "continuity": _CONTINUITY[continuity], "body_name": None}
    if len(owners) == 1:
        entry["body"] = owners.pop()
    return entry


def extract_stitch(feature, tid, name, suppressed, ctx):
    surfaces = items(getattr(feature, "stitchSurfaces", None))
    if not surfaces or any(type_name(s) != "BRepBody" or not getattr(s, "name", None) for s in surfaces):
        raise Unsupported("stitch requires named surface bodies; face selections are not represented")
    if int(feature.operation) != 3:
        raise Unsupported("stitch into a target body (join) is not represented; only a new body")
    tolerance = param_value(getattr(feature, "tolerance", None))
    if tolerance is None or tolerance <= 0:
        raise Unsupported("stitch tolerance: an evaluated positive value is required")
    return {"id": tid, "name": name, "kind": "stitch", "suppressed": suppressed,
            "surface_bodies": [str(s.name) for s in surfaces],
            "tolerance_mm": units.cm_to_mm(tolerance), "body_name": None}


def _cell_point(cell):
    point = getattr(cell, "pointOnCell", None)
    if point is None:
        com = getattr(getattr(cell, "physicalProperties", None), "centerOfMass", None)
        point = com
    return point


def extract_boundary_fill(feature, tid, name, suppressed, ctx):
    if int(feature.operation) == 4:
        raise Unsupported("boundary fill new component placement")
    tools = items(getattr(feature, "tools", None))
    if not tools or any(type_name(t) != "BRepBody" or not getattr(t, "name", None) for t in tools):
        raise Unsupported("boundary fill requires named tool bodies")
    cells = items(getattr(feature, "bRepCells", None))
    points = [_cell_point(c) for c in cells]
    if not cells or any(p is None for p in points):
        raise Unsupported("boundary fill cells: no point inside each selected cell could be read")
    entry = {"id": tid, "name": name, "kind": "boundary_fill", "suppressed": suppressed,
             "tools": [str(t.name) for t in tools],
             "cells": [units.point3_mm(p) for p in points],
             "operation": _operation(feature, ctx, name),
             "remove_tools": bool(getattr(feature, "isRemoveTools", False))}
    if entry["operation"] == "new":
        entry["body_name"] = None
    else:
        entry["targets"] = [str(b.name) for b in items(getattr(feature, "participantBodies", None))]
    return entry


def extract_remove(feature, tid, name, suppressed, ctx):
    bodies = items(getattr(feature, "bodies", None))
    if not bodies or any(type_name(b) != "BRepBody" or not getattr(b, "name", None) for b in bodies):
        raise Unsupported("remove body requires named BRepBody inputs")
    return {"id": tid, "name": name, "kind": "remove", "suppressed": suppressed,
            "bodies": [str(b.name) for b in bodies]}


def split_result_bodies(feature):
    """Read identities and geometry at the marker immediately after the split."""
    from .bodies import _properties
    results = []
    for body in items(getattr(feature, "bodies", None)):
        props = _properties(body)
        box = body.boundingBox
        results.append({
            "name": str(body.name),
            "volume_mm3": float(props.volume) * units.CM3_TO_MM3,
            "center_of_mass_mm": units.point3_mm(props.centerOfMass),
            "bounds_mm": [units.point3_mm(box.minPoint), units.point3_mm(box.maxPoint)],
        })
    return results


def extract_assembly_constraints(feature, tid, name, suppressed, ctx):
    """Assembly relationships cannot be replaced with solid modelling operations."""
    raise Unsupported(
        f"AssemblyConstraintSet {name}: assembly relationships have no exact "
        "SolidCraft translation; occurrence placement alone does not preserve them")


def extract_shell(feature, tid, name, suppressed, ctx):
    inside = param_value(getattr(feature, "insideThickness", None), 0.0)
    outside = param_value(getattr(feature, "outsideThickness", None), 0.0)
    if inside < 0 or outside < 0 or (inside > 0) == (outside > 0):
        raise Unsupported("shell requires one positive inside or outside thickness; two-sided shells are unsupported")
    selections = items(getattr(feature, "inputEntities", None))
    if not selections or any(type_name(e) != "BRepFace" for e in selections):
        raise Unsupported("shell requires explicit removable face selections; closed-body shells are unsupported")
    if int(getattr(feature, "shellType", 0)) != 0:
        raise Unsupported("rounded shell offsets are unsupported")
    return {"id": tid, "name": name, "kind": "shell", "suppressed": suppressed,
            "thickness_mm": units.cm_to_mm(inside or outside),
            "direction": "inside" if inside else "outside",
            "faces": [units.point3_mm(e.pointOnFace) for e in selections]}


def extract_chamfer(feature, tid, name, suppressed, ctx):
    if items(getattr(feature, "setbackVertices", None)):
        raise Unsupported(f"ChamferFeature {name}: corner setbacks have no exact solid.chamfer translation")
    sets = items(getattr(feature, "edgeSets", None))
    if len(sets) != 1 or type_name(sets[0]) not in ("EqualDistanceChamferEdgeSet", "TwoDistancesChamferEdgeSet", "DistanceAndAngleChamferEdgeSet"):
        raise Unsupported(f"ChamferFeature {name}: " + ", ".join(type_name(es) for es in sets) + ": requires one supported edge set")
    edge_set = sets[0]
    edges = items(getattr(edge_set, "edges", None))
    if not edges or any(type_name(e) != "BRepEdge" for e in edges):
        raise Unsupported("chamfer requires explicit edge selections")
    options = {}
    tangent = getattr(edge_set, "isTangentChain", False)
    if not isinstance(tangent, bool):
        raise Unsupported(f"ChamferFeature {name}: unknown isTangentChain")
    options["tangent_chain"] = tangent
    kind = type_name(edge_set)
    if kind != "EqualDistanceChamferEdgeSet":
        flips = []
        for edge in edges:
            faces = items(getattr(edge, "faces", None))
            if len(faces) != 2:
                raise Unsupported(kind + ": two adjacent faces required")
            normals = []
            for face in faces:
                ok, normal = face.evaluator.getNormalAtPoint(edge.pointOnEdge)
                if not ok:
                    raise Unsupported(kind + ": face normal unavailable")
                normals.append(normal.z)
            if abs(normals[0] - normals[1]) < 1e-9:
                raise Unsupported(kind + ": tied upward reference faces")
            reference = getattr(edge_set, "referenceFace", None)
            if reference is None or token(reference) not in [token(f) for f in faces]:
                raise Unsupported(kind + ": evaluated referenceFace unavailable")
            first = [token(f) for f in faces].index(token(reference))
            if getattr(edge_set, "isFlipped", False) is True:
                first = 1 - first
            flips.append(normals[first] < normals[1-first])
        if len(set(flips)) != 1:
            raise Unsupported(kind + ": mixed reference face ordering")
        options["reference_flip"] = flips[0]
        if kind == "TwoDistancesChamferEdgeSet":
            options["distance2_mm"] = units.cm_to_mm(param_value(edge_set.distanceTwo))
        else:
            options["angle_deg"] = units.rad_to_deg(param_value(edge_set.angle))
    raw_distance = getattr(edge_set, "distance", None)
    if raw_distance is None:
        raw_distance = getattr(edge_set, "distanceOne", None)
    distance = param_value(raw_distance)
    if distance is None or not math.isfinite(distance) or distance <= 0:
        raise Unsupported(f"ChamferFeature {name}: distance must be positive and finite")
    second = options.get("distance2_mm", 1)
    angle = options.get("angle_deg", 45)
    if not math.isfinite(second) or second <= 0 or not math.isfinite(angle) or not 0 < angle < 180:
        raise Unsupported(f"ChamferFeature {name}: invalid second distance or angle")
    return {"id": tid, "name": name, "kind": "chamfer", "suppressed": suppressed,
            "distance_mm": units.cm_to_mm(distance), **options,
            "edges": [units.point3_mm(e.pointOnEdge) for e in edges]}


def extract_joint(feature, tid, name, suppressed, ctx):
    motion = getattr(feature, "jointMotion", None)
    raise Unsupported(f"{type_name(feature)} {name}: {type_name(motion) or 'unknown motion'} assembly relationship has no exact SolidCraft translation")


def _pattern_selection(feature):
    entities = items(feature.inputEntities)
    if not entities or any(not getattr(e, 'name', None) for e in entities):
        raise Unsupported('pattern requires named seed selections')
    if all(type_name(e) == 'BRepBody' for e in entities):
        key = 'bodies'
    elif all(type_name(e).endswith('Feature') for e in entities):
        key = 'features'
    else:
        raise Unsupported('pattern mixed, face, or occurrence selections')
    if items(getattr(feature, 'suppressedElements', None)):
        raise Unsupported('pattern suppressed elements')
    return {key: [str(e.name) for e in entities], 'join': key == 'features'}


def _pattern_count(value):
    import math
    value = param_value(value)
    if value is None or not math.isfinite(value) or value < 1 or int(value) != value:
        raise Unsupported('pattern quantity must be a positive integer')
    return int(value)


def _pattern_axis(entity):
    axis = getattr(entity, 'geometry', None)
    if axis is None or not hasattr(axis, 'direction'):
        raise Unsupported('pattern direction requires a straight line or construction axis')
    direction = geometry.normalize(units.vector3(axis.direction))
    if geometry.dot(direction, direction) < 0.99:
        raise Unsupported('pattern direction is zero')
    origin = getattr(axis, 'origin', None) or getattr(axis, 'startPoint', None)
    return direction, origin


def extract_rectangular_pattern(feature, tid, name, suppressed, ctx):
    params = _pattern_selection(feature)
    distance_type = int(feature.patternDistanceType)
    if distance_type not in (0, 1):
        raise Unsupported('rectangular pattern unknown distance mode')
    for suffix, index in [('One', 1), ('Two', 2)]:
        count = _pattern_count(getattr(feature, 'quantity' + suffix, 1))
        if index == 2 and count == 1:
            continue
        if bool(getattr(feature, 'isSymmetricInDirection' + suffix, False)):
            raise Unsupported('rectangular pattern symmetric direction ' + suffix)
        direction, _ = _pattern_axis(getattr(feature, 'direction' + suffix + 'Entity', None))
        distance = param_value(getattr(feature, 'distance' + suffix, None))
        if distance is None:
            raise Unsupported('rectangular pattern missing distance ' + suffix)
        import math
        if not math.isfinite(distance):
            raise Unsupported('rectangular pattern non-finite distance ' + suffix)
        if distance < 0:
            direction = geometry.negate(direction)
        params.update({f'dir{index}': direction, f'count{index}': count,
                       f'distance{index}': 'count_spacing' if distance_type == 0 else 'count_extent',
                       ('spacing' if distance_type == 0 else 'extent') + str(index): units.cm_to_mm(abs(distance))})
    params['name'] = name
    return {'id': tid, 'name': name, 'kind': 'rectangular_pattern',
            'suppressed': suppressed, 'parameters': params}


def extract_circular_pattern(feature, tid, name, suppressed, ctx):
    import math
    params = _pattern_selection(feature)
    if bool(getattr(feature, 'isSymmetric', False)):
        raise Unsupported('circular pattern symmetric distribution')
    direction, origin = _pattern_axis(feature.axis)
    if origin is None:
        raise Unsupported('circular pattern axis has no origin')
    angle = param_value(feature.totalAngle)
    if not math.isfinite(angle) or angle == 0 or abs(angle) > 2 * math.pi + 1e-9:
        raise Unsupported('circular pattern total angle must be nonzero and at most one turn')
    params.update({'axis': {'origin': units.point3_mm(origin), 'dir': direction},
                   'count': _pattern_count(feature.quantity), 'angle': units.rad_to_deg(abs(angle)),
                   'reversed': angle < 0, 'name': name})
    return {'id': tid, 'name': name, 'kind': 'circular_pattern',
            'suppressed': suppressed, 'parameters': params}


def extract_path_pattern(feature, tid, name, suppressed, ctx):
    """A single directed line with identical orientation is a linear pattern.

    Do not flatten a chain or sample a curve: those change instance placement.
    """
    import math
    if bool(getattr(feature, 'isSymmetric', False)):
        raise Unsupported('PathPatternFeature symmetric distribution')
    if getattr(feature, 'orientation', None) != 0:
        raise Unsupported('PathPatternFeature orientation: only identical orientation is supported')
    if param_value(getattr(feature, 'startPoint', None)) != 0:
        raise Unsupported('PathPatternFeature startPoint: only an explicit zero offset is supported')
    path = items(getattr(feature, 'path', None))
    if len(path) != 1:
        raise Unsupported('PathPatternFeature path placement: requires one straight path entity')
    pe = path[0]
    curve = getattr(pe, 'entity', None)
    g = getattr(curve, 'worldGeometry', None)
    if type_name(curve) == 'BRepEdge':
        g = getattr(curve, 'geometry', None)
    if type_name(g) != 'Line3D':
        raise Unsupported('PathPatternFeature path placement: curved paths have no exact translation')
    a, b = g.startPoint, g.endPoint
    delta = [b.x - a.x, b.y - a.y, b.z - a.z]
    length = math.sqrt(sum(v * v for v in delta))
    if not math.isfinite(length) or length <= 0:
        raise Unsupported('PathPatternFeature path placement: zero or non-finite line')
    if bool(getattr(pe, 'isOpposedToEntity', False)):
        delta = [-v for v in delta]
    distance = param_value(getattr(feature, 'distance', None))
    mode = getattr(feature, 'patternDistanceType', None)
    if mode not in (0, 1):
        raise Unsupported('PathPatternFeature patternDistanceType')
    if distance is None or not math.isfinite(distance):
        raise Unsupported('PathPatternFeature distance: missing or non-finite')
    count = _pattern_count(feature.quantity)
    extent = abs(distance) * (count - 1) if mode == 0 else abs(distance)
    if extent > length + 1e-9:
        raise Unsupported('PathPatternFeature distance: exceeds finite path length')
    params = _pattern_selection(feature)
    params.update({'dir1': [v / length * (-1 if distance < 0 else 1) for v in delta],
                   'count1': count, 'distance1': 'count_spacing' if mode == 0 else 'count_extent',
                   ('spacing1' if mode == 0 else 'extent1'): units.cm_to_mm(abs(distance)),
                   'name': name})
    return {'id': tid, 'name': name, 'kind': 'rectangular_pattern',
            'suppressed': suppressed, 'parameters': params}


def extract_rule_fillet(feature, tid, name, suppressed, ctx):
    # Only consume evaluated edge sets, never infer a rule from its output faces.
    if not items(getattr(feature, "edgeSets", None)):
        raise Unsupported("RuleFilletFeature rule predicates/exclusions: evaluated edgeSets unavailable; solid.fillet requires resolved input edges")
    entry = extract_fillet(feature, tid, name, suppressed, ctx)
    entry["tangent_chain"] = False
    return entry


def extract_thicken(feature, tid, name, suppressed, ctx):
    import math
    thickness = param_value(getattr(feature, "thickness", None))
    if thickness is None or not math.isfinite(thickness) or thickness == 0:
        raise Unsupported("ThickenFeature thickness: a finite nonzero evaluated value is required")
    # Copy a single selected face exactly; never promote it to its whole body.
    inputs = items(getattr(feature, "inputFaces", None))
    bodies = []
    source_faces = []
    for entity in inputs:
        body = entity if type_name(entity) == "BRepBody" else getattr(entity, "body", None)
        if body is None or not getattr(body, "name", None):
            raise Unsupported("ThickenFeature inputFaces: requires named input bodies")
        if type_name(entity) == "BRepFace":
            if len(inputs) != 1 or not hasattr(entity, "pointOnFace"):
                raise Unsupported("ThickenFeature inputFaces: partial surface chains require connected-face reconstruction")
            copied = tid + "_thicken_surface"
            source_faces.append({"body": str(body.name), "point": units.point3_mm(entity.pointOnFace), "body_name": copied})
            bodies.append(copied)
            continue
        if getattr(body, "isSolid", True):
            raise Unsupported("ThickenFeature inputFaces: whole solid bodies cannot be thickened")
        if str(body.name) not in bodies:
            bodies.append(str(body.name))
    if not bodies:
        raise Unsupported("ThickenFeature inputFaces: no exported surface bodies for surface.thicken")
    if getattr(feature, "isSymmetric", None) is None:
        raise Unsupported("ThickenFeature isSymmetric: evaluated side mode unavailable")
    second = param_value(getattr(feature, "thicknessTwo", None), 0.0)
    if second != 0:
        raise Unsupported("ThickenFeature thicknessTwo: independent second-side thickness is not represented")
    if getattr(feature, "isChainSelection", False):
        raise Unsupported("ThickenFeature tangent face chain: resolved inputFaces required")
    if int(feature.operation) == 4:
        raise Unsupported("ThickenFeature new component placement")
    return {"id": tid, "name": name, "kind": "thicken", "suppressed": suppressed,
            "surface_bodies": bodies, "source_faces": source_faces, "thickness_mm": units.cm_to_mm(thickness),
            "symmetric": bool(feature.isSymmetric), "operation": _operation(feature, ctx, name),
            "targets": [str(b.name) for b in items(getattr(feature, "participantBodies", None))],
            "body_name": _body_name(feature)}


def extract_combine(feature, tid, name, suppressed, ctx):
    if bool(getattr(feature, "isNewComponent", False)):
        raise Unsupported("Combine new component placement is unsupported")
    target = getattr(feature, "targetBody", None)
    tools = items(getattr(feature, "toolBodies", None))
    bodies = [target] + tools
    if not tools or any(type_name(b) != "BRepBody" or not getattr(b, "name", None) for b in bodies):
        raise Unsupported("Combine target/tool body identities require named BRepBody inputs")
    names = [str(b.name) for b in bodies]
    if len(set(names)) != len(names):
        raise Unsupported("Combine target/tool body identities are ambiguous or repeated")
    op = int(feature.operation)
    if op not in (0, 1, 2):
        raise Unsupported(f"Combine operation {op}")
    return {"id": tid, "name": name, "kind": "combine", "suppressed": suppressed,
            "target": names[0], "tools": names[1:], "operation": _OPERATIONS[op],
            "keep_tools": bool(feature.isKeepToolBodies)}


def extract_offset_faces(feature, tid, name, suppressed, ctx):
    import math
    faces = items(getattr(feature, "faces", None))
    if not faces or any(type_name(f) != "BRepFace" or not hasattr(f, "pointOnFace") for f in faces):
        raise Unsupported("OffsetFaces explicit evaluated face selections are required")
    distance = param_value(getattr(feature, "distance", None))
    if distance is None or not math.isfinite(distance):
        raise Unsupported("OffsetFaces signed distance is unavailable or non-finite")
    return {"id": tid, "name": name, "kind": "offset_faces", "suppressed": suppressed,
            "distance_mm": units.cm_to_mm(distance),
            "faces": [units.point3_mm(f.pointOnFace) for f in faces]}


def _required(feature, key):
    value = getattr(feature, key, None)
    if value is None:
        raise Unsupported(f'{type_name(feature)} {getattr(feature, "name", "")}: missing {key}')
    return value


def _native_item(tid, name, suppressed, kind, parameters):
    return dict(id=tid, name=name, suppressed=suppressed, kind=kind, parameters=parameters)


def extract_thread(feature, tid, name, suppressed, ctx):
    info = _required(feature, 'threadInfo')
    modeled = _required(feature, 'isModeled')
    if not isinstance(modeled, bool):
        raise Unsupported(f'ThreadFeature {name}: unknown isModeled')
    # A catalogue name is not necessarily a SolidCraft series key. Only this
    # verified common standard is currently translated.
    standard = str(_required(info, 'threadType'))
    if standard not in ('ISO Metric profile', 'ANSI Unified Screw Threads'):
        raise Unsupported(f'ThreadFeature {name}: standard {standard}')
    faces = items(_required(feature, 'threadedFaces'))
    if not faces:
        raise Unsupported(f'ThreadFeature {name}: no threadedFaces')
    picks = []
    for face in faces:
        if type_name(face.geometry) != 'Cylinder':
            raise Unsupported(f'ThreadFeature {name}: non-cylindrical threaded face')
        picks.append({'body': str(face.body.name), 'point': units.point3_mm(face.pointOnFace)})
    designation = str(_required(info, 'threadDesignation')).strip()
    if not designation:
        raise Unsupported(f'ThreadFeature {name}: empty threadDesignation')
    right = _required(info, 'isRightHanded')
    full = _required(feature, 'isFullLength')
    if not isinstance(right, bool) or not isinstance(full, bool):
        raise Unsupported(f'ThreadFeature {name}: unknown handedness or full length')
    p = dict(faces=picks, designation=designation,
             modeled=modeled, hand='right' if right else 'left')
    cls = _required(info, 'threadClass')
    if cls:
        p['class'] = str(cls)
    if not full:
        p.update(extent='length', length=units.cm_to_mm(param_value(_required(feature, 'threadLength'))),
                 offset=units.cm_to_mm(param_value(_required(feature, 'threadOffset'))))
        # API does not expose a reliable start-end pick on all versions.
        raise Unsupported(f'ThreadFeature {name}: partial length start end is unavailable')
    return _native_item(tid, name, suppressed, 'thread', p)


def extract_coil(feature, tid, name, suppressed, ctx):
    # Native CoilFeature is not exposed in several Fusion API versions. Do not
    # derive its placement from a result bounding box.
    taper = param_value(_required(feature, 'taperAngle'))
    if taper != 0:
        raise Unsupported(f'CoilFeature {name}: taperAngle unsupported by solid.coil')
    section = str(_required(feature, 'section'))
    position = str(_required(feature, 'sectionPosition'))
    if section not in ('circular', 'square', 'triangle'):
        raise Unsupported(f'CoilFeature {name}: section {section}')
    if position not in ('inside', 'center', 'outside'):
        raise Unsupported(f'CoilFeature {name}: sectionPosition {position}')
    axis = _required(feature, 'axis')
    axis = getattr(axis, 'geometry', axis)
    if not hasattr(axis, 'origin') or not hasattr(axis, 'direction'):
        raise Unsupported(f'CoilFeature {name}: axis origin/direction unavailable')
    p = dict(diameter=units.cm_to_mm(param_value(_required(feature, 'diameter'))),
             section_size=units.cm_to_mm(param_value(_required(feature, 'sectionSize'))),
             pitch=units.cm_to_mm(param_value(_required(feature, 'pitch'))),
             revolutions=param_value(_required(feature, 'revolutions')),
             base=units.point3_mm(axis.origin), axis=geometry.normalize(units.vector3(axis.direction)),
             section=section, section_position=position,
             clockwise=bool(_required(feature, 'isClockwise')),
             reversed=bool(_required(feature, 'isDirectionFlipped')),
             start_angle=units.rad_to_deg(param_value(_required(feature, 'startAngle'))),
             operation=_operation(feature, ctx, name))
    if int(feature.operation) == 4:
        p['operation'] = 'new_component'
    return _native_item(tid, name, suppressed, 'coil_native', p)


def extract_emboss(feature, tid, name, suppressed, ctx):
    sketch, refs = _profile_refs(_required(feature, 'profiles'), ctx)
    faces = items(_required(feature, 'faces'))
    if len(faces) != 1:
        raise Unsupported(f'EmbossFeature {name}: wrapping across multiple faces')
    if type_name(faces[0].geometry) != 'Plane':
        raise Unsupported(f'EmbossFeature {name}: curved surface wrapping alignment unverified')
    # Alignment/offset options must be read, not silently reset.
    for key in ('tangentialChain',):
        if _required(feature, key):
            raise Unsupported(f'EmbossFeature {name}: {key}')
    # Require evaluated sketch-local placement rather than infer it from faces.
    p = dict(sketch=sketch, profiles=refs, face=units.point3_mm(faces[0].pointOnFace),
             targets=[str(faces[0].body.name)],
             depth=units.cm_to_mm(param_value(_required(feature, 'depth'))),
             mode='deboss' if _required(feature, 'isDeboss') else 'emboss',
             offset_x=units.cm_to_mm(param_value(_required(feature, 'offsetX'))),
             offset_y=units.cm_to_mm(param_value(_required(feature, 'offsetY'))),
             angle=units.rad_to_deg(param_value(_required(feature, 'angle'))))
    return _native_item(tid, name, suppressed, 'emboss', p)


def extract_draft(feature, tid, name, suppressed, ctx):
    if not _required(feature, 'isNeutralPlane'):
        raise Unsupported(f'DraftFeature {name}: parting-line draft')
    plane = _required(feature, 'neutralPlane')
    g = getattr(plane, 'geometry', None)
    if type_name(g) != 'Plane':
        raise Unsupported(f'DraftFeature {name}: neutral plane geometry unavailable')
    direction = _required(feature, 'pullDirection')
    direction = getattr(direction, 'geometry', direction)
    if not all(hasattr(direction, k) for k in ('x', 'y', 'z')):
        raise Unsupported(f'DraftFeature {name}: pull direction must be an evaluated vector')
    faces = items(_required(feature, 'faces'))
    if not faces:
        raise Unsupported(f'DraftFeature {name}: no faces')
    angle = units.rad_to_deg(param_value(_required(feature, 'angle')))
    return _native_item(tid, name, suppressed, 'draft', dict(
        faces=[units.point3_mm(f.pointOnFace) for f in faces], angle=angle,
        neutral=dict(origin=units.point3_mm(g.origin), normal=units.vector3(g.normal)),
        pull=units.vector3(direction)))


def _loft_chain(path, ctx):
    curves, sid = [], None
    for entity in items(path):
        curve = getattr(entity, 'entity', entity)
        current = ctx.resolve(ctx.sketch_ids, getattr(curve, 'parentSketch', None))
        eid = ctx.resolve(ctx.entity_ids, curve)
        if current is None or eid is None or sid not in (None, current):
            raise Unsupported('LoftFeature rails/centerline: unmapped sketch chain')
        sid = current
        curves.append(eid)
    if not curves:
        raise Unsupported('LoftFeature rails/centerline: empty chain')
    return dict(sketch=sid, curves=curves)


def extract_loft(feature, tid, name, suppressed, ctx):
    if not hasattr(feature, 'loftSections'):
        raise Unsupported(name + ': LoftFeature sections and rails state unavailable')
    if getattr(feature, 'isClosed', True):
        raise Unsupported('LoftFeature closed or unknown closure')
    # Fusion exposes guides through centerLineOrRails. Do not drop them when
    # the runtime cannot provide their state (older API versions included).
    guides = getattr(feature, 'centerLineOrRails', None)
    if guides is None or not hasattr(guides, 'count'):
        raise Unsupported('LoftFeature rails/centerline state unavailable')
    options = {}
    if guides.count:
        if not hasattr(guides, 'item') and not hasattr(guides, '__iter__'):
            raise Unsupported('LoftFeature rails/centerline: collection unavailable')
        chains = [_loft_chain(_required(g, 'entities'), ctx) for g in items(guides)]
        center = bool(_required(guides, 'isCenterLine'))
        if center and len(chains) != 1:
            raise Unsupported('LoftFeature centerline: expected one chain')
        options['centerline' if center else 'rails'] = chains[0] if center else chains
    if int(feature.operation) == 4:
        raise Unsupported(name + ': LoftFeature new component ownership')
    connectors = []
    for connector in items(getattr(feature, 'connectors', None)):
        points = []
        for point in items(connector):
            curve = ctx.resolve(ctx.entity_ids, _required(point, 'curve'))
            at = param_value(_required(point, 'parameter'))
            if curve is None or not 0 <= at <= 1:
                raise Unsupported(name + ': LoftFeature connector curve/normalized parameter')
            points.append(dict(curve=curve, at=at))
        connectors.append(points)
    if connectors:
        options['connectors'] = connectors
    sections = []
    for section in items(feature.loftSections):
        if not hasattr(section, 'continuity') or int(section.continuity) not in (0, 1, 2):
            raise Unsupported('LoftFeature end continuity/direction requires evaluated section conditions')
        sid, refs = _profile_refs(section.profile, ctx)
        sections.append({'sketch': sid, 'profiles': refs})
    ends = items(feature.loftSections)
    continuity = ['g' + str(int(end.continuity)) for end in (ends[0], ends[-1])] if ends else []
    if any(c != 'g0' for c in continuity):
        if guides.count or connectors:
            raise Unsupported('LoftFeature continuity with guides/connectors: solid.loft cannot combine them')
        options['continuity'] = continuity
    if connectors and any(len(c) != len(sections) for c in connectors):
        raise Unsupported('LoftFeature connector must select every section')
    if len(sections) < 2:
        raise Unsupported('LoftFeature needs at least two sections')
    if not hasattr(feature, 'isSolid') or not feature.isSolid:
        raise Unsupported('LoftFeature surface loft')
    return {'id': tid, 'name': name, 'kind': 'loft', 'suppressed': suppressed,
            'sections': sections, **options, 'operation': _operation(feature, ctx, name),
            'body_name': _body_name(feature),
            'targets': [str(b.name) for b in items(getattr(feature, 'participantBodies', None))]}


def _extract_wall(feature, tid, name, suppressed, ctx, kind):
    required = ('profile', 'thickness', 'isSymmetric', 'isDirectionFlipped',
                'isNormalDirection', 'isExtendProfile')
    if any(not hasattr(feature, key) for key in required):
        raise Unsupported(name + ': ' + type_name(feature) + ' profile extension and thickness direction state unavailable')
    curves = []
    sid = None
    for curve in items(feature.profile):
        parent = getattr(curve, 'parentSketch', None)
        current = ctx.resolve(ctx.sketch_ids, parent) if parent is not None else None
        eid = ctx.resolve(ctx.entity_ids, curve)
        if current is None or eid is None or (sid is not None and current != sid):
            raise Unsupported(type_name(feature) + ' profile must contain exported curves from one sketch')
        sid = current
        curves.append(eid)
    if not curves:
        raise Unsupported(type_name(feature) + ' empty open profile')
    thickness = units.cm_to_mm(param_value(feature.thickness))
    if thickness <= 0:
        raise Unsupported(type_name(feature) + ' nonpositive thickness')
    return {'id': tid, 'name': name, 'kind': kind, 'suppressed': suppressed,
            'sketch': sid, 'curves': curves, 'thickness_mm': thickness,
            'direction': 'normal' if feature.isNormalDirection else 'in_plane',
            'symmetric': bool(feature.isSymmetric), 'flip': bool(feature.isDirectionFlipped),
            'extend': bool(feature.isExtendProfile)}


def extract_rib(feature, tid, name, suppressed, ctx):
    return _extract_wall(feature, tid, name, suppressed, ctx, 'rib')


def extract_web(feature, tid, name, suppressed, ctx):
    return _extract_wall(feature, tid, name, suppressed, ctx, 'web')

def extract_press_pull(feature, tid, name, suppressed, ctx):
    # Fusion normally records resolved Press Pull as OffsetFaces/Extrude/Fillet.
    resolved = getattr(feature, "resolvedFeature", None)
    readers = {"OffsetFacesFeature": extract_offset_faces, "ExtrudeFeature": extract_extrude,
               "FilletFeature": extract_fillet}
    reader = readers.get(type_name(resolved))
    if reader is None:
        raise Unsupported("PressPullFeature: resolved OffsetFaces/Extrude/Fillet feature unavailable")
    return reader(resolved, tid, name, suppressed, ctx)


# Fusion sheet metal. Only the edge flange has a mapping onto the shared
# sheet_flange kind; the other sheet metal features are refused by name.
_SHEET_FLANGE_POSITIONS = {'inside': 'inside', 'outside': 'outside', 'material_outside': 'material_outside'}
_SHEET_HEIGHT_DATUMS = {'outer': 'outer', 'inner': 'inner', 'tangent': 'tangent'}


def extract_sheet_flange(feature, tid, name, suppressed, ctx):
    kind = type_name(feature)
    required = ('edges', 'height', 'angle', 'bendRadius', 'position', 'heightDatum',
                'isDirectionFlipped', 'bendReliefShape')
    missing = [key for key in required if getattr(feature, key, None) is None]
    if missing:
        raise Unsupported(f'{kind} {name}: sheet metal options unavailable: ' + ', '.join(missing))
    position = _SHEET_FLANGE_POSITIONS.get(str(feature.position))
    datum = _SHEET_HEIGHT_DATUMS.get(str(feature.heightDatum))
    if position is None or datum is None:
        raise Unsupported(f'{kind} {name}: flange position {feature.position} or height datum '
                          f'{feature.heightDatum} is not mapped')
    if str(feature.bendReliefShape) != 'tear':
        raise Unsupported(f'{kind} {name}: bend relief {feature.bendReliefShape} is not mapped')
    edges = items(feature.edges)
    if not edges:
        raise Unsupported(f'{kind} {name}: no resolved flange edges')
    points = []
    for edge in edges:
        if type_name(edge) != 'BRepEdge' or getattr(edge, 'pointOnEdge', None) is None:
            raise Unsupported(f'{kind} {name}: flange edge pick is not a resolved edge')
        points.append(units.point3_mm(edge.pointOnEdge))
    height = units.cm_to_mm(param_value(feature.height))
    angle = units.rad_to_deg(param_value(feature.angle))
    radius = units.cm_to_mm(param_value(feature.bendRadius))
    if height <= 0 or angle <= 0 or angle > 180 or radius < 0:
        raise Unsupported(f'{kind} {name}: invalid height, angle or bend radius')
    p = dict(type='edge', name=name, edges=points, height=height, angle=angle, radius=radius,
             position=position, height_from=datum, flip=bool(feature.isDirectionFlipped),
             bend_relief_shape='tear')
    return _native_item(tid, name, suppressed, 'sheet_flange', p)


# Timeline types with no mapping, and the reason named in the refusal.
SHEET_METAL_REFUSALS = {
    'ContourFlangeFeature': 'contour flange profile, distance, and attachment are not mapped onto sheet.flange',
    'BendFeature': 'a sheet metal bend between faces has no SolidCraft counterpart',
    'UnfoldFeature': 'unfold needs the flattened state; no geometry-preserving translation',
    'RefoldFeature': 'refold needs the flattened state; no geometry-preserving translation',
    'FlatPatternFeature': 'the flat pattern is derived geometry and is not a timeline construct',
    'SheetMetalRuleFeature': 'a sheet metal rule edit (thickness, bend radius, K-factor) changes earlier features and is not mapped',
}


def refuse_sheet_metal(feature, tid, name, suppressed, ctx):
    kind = type_name(feature)
    raise Unsupported(f'{kind} {name}: ' + SHEET_METAL_REFUSALS.get(kind, 'sheet metal feature is not mapped'))


def refuse_delete_face(feature, tid, name, suppressed, ctx):
    raise Unsupported("DeleteFaceFeature: SolidCraft has no delete-and-heal or delete-to-surface command")


def extract_scale(feature, tid, name, suppressed, ctx):
    bodies = items(getattr(feature, "inputEntities", None))
    if not bodies or any(type_name(b) != "BRepBody" or not getattr(b, "name", None) for b in bodies):
        raise Unsupported("ScaleFeature: named body inputs required; face/component scaling is unsupported")
    origin = getattr(getattr(feature, "point", None), "geometry", None)
    if origin is None or not all(hasattr(origin, a) for a in ("x", "y", "z")):
        raise Unsupported("ScaleFeature: evaluated scale point required")
    uniform = getattr(feature, "isUniform", None)
    if uniform is None:
        raise Unsupported("ScaleFeature: uniform/nonuniform mode unavailable")
    keys = ["scaleFactor"] * 3 if uniform else ["xScale", "yScale", "zScale"]
    factors = [param_value(getattr(feature, k, None)) for k in keys]
    if any(v is None or not math.isfinite(v) or v <= 0 for v in factors):
        raise Unsupported("ScaleFeature: positive finite scale factors required")
    return dict(id=tid, name=name, kind="scale", suppressed=suppressed,
                bodies=[str(b.name) for b in bodies], factors=factors, origin=units.point3_mm(origin))


def extract_replace_face(feature, tid, name, suppressed, ctx):
    faces = items(getattr(feature, "sourceFaces", None))
    targets = items(getattr(feature, "targetFaces", None))
    if not faces or len(targets) != 1:
        raise Unsupported("ReplaceFaceFeature: explicit sources and one planar target required")
    if bool(getattr(feature, "isTangentChain", False)):
        raise Unsupported("ReplaceFaceFeature: tangent chain selection is unsupported")
    plane = getattr(targets[0], "geometry", None)
    if plane is None or not hasattr(plane, "normal") or any(
            type_name(f) != "BRepFace" or not hasattr(getattr(f, "geometry", None), "normal") for f in faces):
        raise Unsupported("ReplaceFaceFeature: curved source or target surfaces are unsupported")
    return dict(id=tid, name=name, kind="replace_face", suppressed=suppressed,
                faces=[units.point3_mm(f.pointOnFace) for f in faces],
                target={"origin": units.point3_mm(plane.origin), "normal": geometry.normalize(units.vector3(plane.normal))})


def extract_move_face(feature, tid, name, suppressed, ctx):
    faces = items(feature.inputEntities)
    if len(faces) != 1:
        raise Unsupported("MoveFeature faces: simultaneous multi-face transforms are unsupported")
    transform = getattr(getattr(feature, "definition", None), "transform", None)
    if transform is None:
        transform = getattr(feature, "transform", None)
    if transform is None:
        raise Unsupported("MoveFeature face: evaluated translation required")
    matrix = [[float(transform.getCell(r, c)) for c in range(4)] for r in range(4)]
    if not all(math.isfinite(v) for row in matrix for v in row) or any(
            abs(matrix[r][c] - (1 if r == c else 0)) > 1e-9
            for r in range(4) for c in range(4) if c != 3 or r == 3):
        raise Unsupported("MoveFeature face: rotation or nonrigid transform is unsupported")
    return dict(id=tid, name=name, kind="move_face", suppressed=suppressed,
                face=units.point3_mm(faces[0].pointOnFace),
                translate=[units.cm_to_mm(matrix[r][3]) for r in range(3)])


def extract_surface_offset(feature, tid, name, suppressed, ctx):
    """Copy/offset explicitly selected planar faces without expanding chains."""
    import math
    distance = param_value(getattr(feature, 'distance', None))
    if distance is None or not math.isfinite(distance):
        raise Unsupported('OffsetFeature distance: finite evaluated distance required')
    selected = items(getattr(feature, 'inputEntities', None))
    faces = []
    body_name = None
    for face in selected:
        if type_name(face) != 'BRepFace' or type_name(getattr(face, 'geometry', None)) != 'Plane':
            raise Unsupported('OffsetFeature inputEntities: only explicit planar faces have a verified exact offset')
        body = getattr(face, 'body', None)
        current = getattr(body, 'name', None)
        if not current or (body_name is not None and current != body_name):
            raise Unsupported('OffsetFeature inputEntities: faces must belong to one named body')
        body_name = str(current)
        point = units.point3_mm(face.pointOnFace)
        if not all(math.isfinite(v) for v in point):
            raise Unsupported('OffsetFeature inputEntities: non-finite face pick')
        faces.append(point)
    if not faces:
        raise Unsupported('OffsetFeature inputEntities: no resolved planar faces')
    return dict(id=tid, name=name, kind='surface_offset', suppressed=suppressed,
                body=body_name, faces=faces, distance_mm=units.cm_to_mm(distance),
                body_name=tid + '_surface')


SURFACE_REFUSALS = {
    'ExtendFeature': 'edge extension mode and neighbouring boundary reconstruction are not verified for surface.extend',
    'TrimFeature': 'trim tools and retained regions are not mapped onto surface.trim',
    'UntrimFeature': 'inner loop selection and outer boundary restoration are not mapped onto surface.untrim',
    'RuledSurfaceFeature': 'ruling direction, angle and corner treatment are not mapped onto surface.ruled',
}


def refuse_surface(feature, tid, name, suppressed, ctx):
    kind = type_name(feature)
    raise Unsupported(f'{kind} {name}: ' + SURFACE_REFUSALS[kind])
