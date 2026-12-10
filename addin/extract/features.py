"""Reads Fusion features: extrude, revolve, fillet and hole.

Each function returns a neutral timeline item, or raises Unsupported with a
sentence the caller turns into an "unsupported" entry plus a warning.
"""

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
        sid = ctx.sketch_ids.get(token(parent)) if parent is not None else None
        if sid is None:
            raise Unsupported("the profile's sketch is not earlier in the timeline")
        if sketch_id not in (None, sid):
            raise Unsupported("profiles from more than one sketch")
        sketch_id = sid
        loops = []
        for loop in items(prof.profileLoops):
            curves = []
            for pc in items(loop.profileCurves):
                eid = ctx.entity_ids.get(token(pc.sketchEntity))
                if eid is None:
                    raise Unsupported("a profile curve is not a sketch curve of this design")
                curves.append(eid)
            loops.append({"outer": bool(loop.isOuter), "curves": curves})
        refs.append({"loops": loops})
    return sketch_id, refs


def _dist_mm(defn):
    return units.cm_to_mm(param_value(defn.distance))


def extract_extrude(feature, tid, name, suppressed, ctx):
    sketch_id, refs = _profile_refs(feature.profile, ctx)
    operation = _operation(feature, ctx, name)

    extent = None
    two = bool(getattr(feature, "hasTwoExtents", False))
    if two:
        e1, e2 = feature.extentOne, feature.extentTwo
        if type_name(e1) == "DistanceExtentDefinition" and type_name(e2) == "DistanceExtentDefinition":
            extent = geometry.extrude_extent("two_sides", _dist_mm(e1), _dist_mm(e2))
    else:
        defn = feature.extentDefinition
        kind = type_name(defn)
        if kind == "DistanceExtentDefinition":
            extent = geometry.extrude_extent("one_side", _dist_mm(defn))
        elif kind == "SymmetricExtentDefinition":
            extent = geometry.extrude_extent(
                "symmetric", _dist_mm(defn), symmetric_full_length=bool(getattr(defn, "isFullLength", True))
            )
        elif kind == "ThroughAllExtentDefinition":
            direction = _DIRECTIONS.get(int(getattr(defn, "direction", 0)), "positive")
            extent = geometry.extrude_extent("through_all", through_direction=direction)
    if extent is None:
        raise Unsupported("this extent type is not supported")

    taper = 0.0
    try:
        taper = units.rad_to_deg(param_value(feature.taperAngle, 0.0))
    except Exception:
        taper = 0.0
    if abs(taper) > 1e-9:
        raise Unsupported("a tapered extrude")

    return {
        "id": tid, "name": name, "kind": "extrude", "suppressed": suppressed,
        "sketch": sketch_id, "profiles": refs, "operation": operation,
        "extent": extent, "taper_deg": 0.0,
    }


def extract_revolve(feature, tid, name, suppressed, ctx):
    sketch_id, refs = _profile_refs(feature.profile, ctx)
    operation = _operation(feature, ctx, name)
    axis = feature.axis
    if type_name(axis) != "SketchLine":
        raise Unsupported("the revolve axis is not a sketch line")
    axis_id = ctx.entity_ids.get(token(axis))
    if axis_id is None:
        raise Unsupported("the revolve axis is not in an earlier sketch")
    defn = feature.extentDefinition
    if type_name(defn) != "AngleExtentDefinition":
        raise Unsupported("this revolve extent is not a single angle")
    angle = units.rad_to_deg(param_value(defn.angle))
    if angle <= 0 or angle > 360 + 1e-9:
        raise Unsupported(f"a revolve angle of {angle:g} degrees")
    return {
        "id": tid, "name": name, "kind": "revolve", "suppressed": suppressed,
        "sketch": sketch_id, "profiles": refs,
        "axis": {"type": "sketch_line", "entity": axis_id},
        "angle_deg": angle, "operation": operation,
    }


def extract_fillet(feature, tid, name, suppressed, ctx):
    sets = []
    for es in items(feature.edgeSets):
        if type_name(es) != "ConstantRadiusFilletEdgeSet":
            raise Unsupported("only constant-radius fillets are supported")
        edges = []
        for edge in items(es.edges):
            edges.append({"point": units.point3_mm(edge.pointOnEdge)})
        if not edges:
            raise Unsupported("a fillet with no readable edges")
        sets.append({"radius_mm": units.cm_to_mm(param_value(es.radius)), "edges": edges})
    if not sets:
        raise Unsupported("a fillet with no edge sets")
    return {
        "id": tid, "name": name, "kind": "fillet", "suppressed": suppressed,
        "edge_sets": sets,
    }


def extract_hole(feature, tid, name, suppressed, ctx):
    hole_type = _HOLE_TYPES.get(int(feature.holeType))
    if hole_type is None:
        raise Unsupported("this hole type")
    pos_def = feature.holePositionDefinition
    if type_name(pos_def) != "SketchPointsHolePositionDefinition":
        raise Unsupported("holes placed by edges are not supported yet")
    positions, direction = [], None
    for sp in items(pos_def.sketchPoints):
        positions.append(units.point3_mm(sp.worldGeometry))
        if direction is None:
            _o, _x, _y, z_axis = sp.parentSketch.transform.getAsCoordinateSystem()
            # The sketch normal points out of the face the hole starts on.
            direction = geometry.negate(geometry.normalize(units.vector3(z_axis)))
    if not positions:
        raise Unsupported("a hole with no position")

    extent_def = feature.extentDefinition
    kind = type_name(extent_def)
    if kind == "DistanceExtentDefinition":
        extent = {"type": "distance", "distance_mm": abs(_dist_mm(extent_def))}
    elif kind == "ThroughAllExtentDefinition":
        extent = {"type": "through_all"}
    else:
        raise Unsupported("this hole extent")

    item = {
        "id": tid, "name": name, "kind": "hole", "suppressed": suppressed,
        "hole_type": hole_type, "positions": positions, "direction": direction,
        "diameter_mm": units.cm_to_mm(param_value(feature.holeDiameter)),
        "extent": extent,
    }
    if hole_type == "counterbore":
        item["counterbore_diameter_mm"] = units.cm_to_mm(param_value(feature.counterboreDiameter))
        item["counterbore_depth_mm"] = units.cm_to_mm(param_value(feature.counterboreDepth))
    elif hole_type == "countersink":
        item["countersink_diameter_mm"] = units.cm_to_mm(param_value(feature.countersinkDiameter))
        item["countersink_angle_deg"] = units.rad_to_deg(param_value(feature.countersinkAngle))
    return item
