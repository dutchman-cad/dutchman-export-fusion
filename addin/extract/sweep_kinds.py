"""Sweeps with a twist, a taper, a guide rail, or only a part of their path.

SolidCraft's sweep turns the section about the path from its start, right-handed along the direction
of travel, and scales it about the path's start, both evenly with the path's length. One guide rail
sizes the section by the rail's distance from the path. It has no start or end along the path.

Fusion's API doesn't say in which direction a taper goes, what a share of the path is measured from,
or how a rail sizes the profile, and no export has shown it yet. So every reading that SolidCraft
can build is worked out here with the marker just before the step (`plan`), and the end faces of the
finished sweep, read just after it, have to show which one it is (`settle`). When they don't, the
step is refused.
"""

import copy
import math
from types import SimpleNamespace

from . import formulas, geometry, object_end, region, units
from .common import items, native, param_value, type_name
from .features import Unsupported, _in_feature_space
from .sweep_path import JOINT, Path, add, sub, turned, world

MAX_TWIST = 1440.0  # degrees
_SCALES = (0.01, 100.0)  # the end scales SolidCraft takes
_NEAR = 0.01  # mm between a point worked out here and the same point in Fusion
_AREA = 1e-4  # the part of an area by which an end face may differ
_SQUARE = 1e-7  # between the path and the normal of the profile's plane


def options(feature):
    """What the step asks for besides a plain sweep. Refuses what SolidCraft has no form for."""
    twist = units.rad_to_deg(param_value(getattr(feature, "twistAngle", None), 0.0))
    if not math.isfinite(twist) or abs(twist) > MAX_TWIST:
        raise Unsupported("sweep with a twist of more than 1440 degrees: SolidCraft stops there")
    taper = units.rad_to_deg(param_value(getattr(feature, "taperAngle", None), 0.0))
    if not math.isfinite(taper) or abs(taper) >= 90:
        raise Unsupported("sweep with a taper angle of 90 degrees or more")
    shares = param_value(getattr(feature, "distanceOne", None), 1.0), param_value(getattr(feature, "distanceTwo", None))
    one, two = (None if share is None else float(share) for share in shares)
    for share in (one, two or 0.0):
        if not -1e-12 <= share < math.inf:
            raise Unsupported(f"partial sweep: a share of {share:g} of its path isn't 0 or more")
    twist, taper = (formulas.derived(0.0, angle) if abs(angle) <= 1e-9 else angle for angle in (twist, taper))
    if any(items(getattr(feature, key, None)) for key in ("guideSurface", "guideSurfaces")):
        raise Unsupported("sweep with a guide surface: SolidCraft's sweep has no guide surface, which "
                          "would turn the profile to keep its angle to that surface")
    rail = items(getattr(feature, "guideRail", None))
    asked = SimpleNamespace(twist=twist, taper=taper, one=one, two=two, shares=shares, rail=rail,
                            partial=abs(one - 1) > 1e-12 or abs(two or 0.0) > 1e-12)
    # A path has no more than all of itself. The end faces show whether Fusion stopped there too.
    asked.one, asked.two = min(one, 1.0), None if two is None else min(two, 1.0)
    if twist and taper:
        raise Unsupported("sweep with a taper angle and a twist: it isn't known whether the sides lean "
                          "before or after they turn")
    if rail and (twist or taper or asked.partial):
        raise Unsupported("sweep with a guide rail and a twist, a taper, or a part of the path: "
                          "SolidCraft's guide rail takes none of them")
    return asked


def plan(feature, entry, asked, ctx, made, faces=None):
    """Finish the entry of a sweep. `made` holds the sketches written for its path edges and for the
    model faces it takes as its profile. `faces` are those faces, as they lie in the step's component.
    A step whose result has to show something first gets a "_sweep" entry for `settle`."""
    # The part of the path is cut at its length as it is now.
    for key, share in zip(("distanceOne", "distanceTwo"), asked.shares):
        formulas.leave_out(entry, key, share)
    if not asked.taper:
        formulas.leave_out(entry, "taperAngle", asked.taper)
    # Those were always exported. When they can't be checked, they still are, with a note.
    known = not (asked.taper or asked.rail or asked.partial)
    if entry["suppressed"]:
        if known:
            return entry
        raise Unsupported("a suppressed sweep with a taper, a guide rail, or a part of its path has no "
                          "end faces that show how Fusion measured it")
    try:
        check = _check(feature, entry, asked, ctx, made, known, faces)
    except (Unsupported, AttributeError, KeyError, TypeError, ValueError, ZeroDivisionError, RuntimeError) as why:
        if isinstance(why, _NoTwist):
            raise
        reason = str(why) if isinstance(why, Unsupported) else "its profile or path can't be measured"
        if not known:
            # A spatial rail can turn and size the profile in ways the end-face reader
            # does not prove. Keep that reading only in a whole-part comparison trial.
            if asked.rail and _trial_spatial_rail(entry, asked.rail, ctx, reason):
                return entry
            raise Unsupported(f"sweep: {reason}") from None
        if asked.twist:
            _unchecked(ctx, entry, asked.twist, reason)
        return entry
    if check is not None:
        if known and not asked.twist and asked.two is None:
            # The whole-path reading was always exported. Keep it first, including
            # when its profile is displaced, and try the new ways only if it differs.
            ways = _straight_end_ways(entry, check)
            if ways:
                entry["other_ways"] = ways
            if (getattr(check, "displaced", False) and getattr(ctx, "trying", False)
                    and not getattr(ctx, "read_only", False)):
                # Read the finished faces for the new trials without replacing the
                # whole-path reading that was always exported.
                check.keep_whole = True
                entry["_sweep"] = check
        else:
            entry["_sweep"] = check
    return entry


def _trial_spatial_rail(entry, rail, ctx, reason):
    refs = []
    for pick in rail:
        curve = native(getattr(pick, "entity", pick))
        sid, eid = ctx.resolve(ctx.spatial_curves, curve) or (None, None)
        if sid is None or eid is None:
            return False
        refs.append({"sketch": sid, "curve": eid})
    if len({ref["sketch"] for ref in refs}) != 1:
        return False
    Path(refs, ctx.sketch_entries)  # a gap is never a trial
    if not ctx.tries(entry["name"], reason):
        return False
    entry["guide_rail"] = {"sketch": refs[0]["sketch"], "curves": [ref["curve"] for ref in refs]}
    entry["rail_fit"] = "scale"
    return True


class _NoTwist(Unsupported):
    """A twist that would come out different, so not even a note makes it right."""


def _unchecked(ctx, entry, twist, reason):
    ctx.warn(f"{entry['name']}: whether its twist of {twist:g} degrees turns the way SolidCraft's does "
             f"couldn't be checked: {reason}. Compare the direction of the twist with Fusion")


def _check(feature, entry, asked, ctx, made, known, faces):
    own = {row["id"]: row for row in made}
    sketches = {**getattr(ctx, "sketch_entries", {}), **own}
    path = Path(entry["path"], sketches)
    plane = sketches[entry["sketch"]]["plane"]
    if path.closed:
        raise Unsupported("its path is closed, so it has no end face to compare")
    normal = geometry.normalize(geometry.cross(plane["x_dir"], plane["y_dir"]))
    try:
        at = _profile_station(path, plane["origin"], normal)
    except Unsupported as why:
        if "doesn't meet" not in str(why):
            raise
        return SimpleNamespace(displaced=True, path=path, plane=plane, asked=asked, own=own,
                               sketches=sketches, reason=str(why))
    if at > path.length - JOINT:
        path.reverse()
        at = 0.0
    inside = at > JOINT
    if known and not asked.twist and (not inside or asked.two is None):
        return None  # the plain sweep from one end of the path to the other
    if inside and asked.twist and known:
        raise _NoTwist("sweep with a twist whose profile stands part way along its path: SolidCraft's "
                       "twist starts at the path's start, not at the profile")
    if inside and (asked.twist or asked.taper or asked.rail):
        raise Unsupported("its profile stands part way along its path, and SolidCraft's twist, scale, and "
                          "guide rail start at the path's start, not at the profile")
    try:
        regions = [_region(profile, feature, ctx) for profile in faces or items(feature.profile)]
    except (AttributeError, RuntimeError, TypeError, ValueError):
        if not known:
            raise Unsupported("its profile can't be measured") from None
        regions = []
    corners, sides, circles = _outline(feature, entry, sketches[entry["sketch"]])
    check = SimpleNamespace(
        asked=asked, path=path, at=at, known=known, own=own, regions=regions, corners=corners, sides=sides,
        parallel=entry["orientation"] == "parallel", across=None,
        straight=path.straight() and _square(path, normal), round=False)
    start = path.point(0.0)
    if asked.twist or asked.taper or asked.rail:
        if len(path.pieces) == 1 and any(
                math.dist(part.middle, start) >= math.dist(part.middle, path.point(path.length)) for part in regions):
            raise Unsupported("the far end of its path is as near to its profile as the near one, so SolidCraft "
                              "could start at the wrong end")
        check.round = not sides and bool(circles) and all(
            math.dist(center, start) <= JOINT for center, _radius in circles)
    if asked.taper:
        check.candidates = _tapers(check, entry, circles)
    elif asked.rail:
        check.candidates = _rails(check, entry, asked.rail, ctx, sketches, plane["origin"], normal)
    else:
        check.candidates = _parts(check)
    if not check.candidates:
        raise Unsupported("no part of its path has the stated share of its length")
    return check


def _square(path, normal):
    way = path.direction(0.0)
    return math.dist(way, [v * geometry.dot(way, normal) for v in normal]) <= _SQUARE


def _profile_station(path, origin, normal):
    """How far along the path the profile's plane crosses it."""
    height = lambda point: geometry.dot(sub(point, origin), normal)
    marks, before = [], None
    for s, point in path.samples():
        h = height(point)
        if abs(h) <= JOINT:
            if not marks or s - marks[-1] > 10 * JOINT:
                marks.append(s)
            before = None
            continue
        if before and before[1] * h < 0:
            low, high = before[0], s
            for _ in range(60):
                middle = (low + high) / 2
                if height(path.point(middle)) * before[1] > 0:
                    low = middle
                else:
                    high = middle
            marks.append((low + high) / 2)
        before = (s, h)
    if not marks:
        raise Unsupported("its path doesn't meet the plane of its profile, so it isn't known where the sweep starts")
    if len(marks) > 1:
        raise Unsupported("its path meets the plane of its profile more than once, so it isn't known where "
                          "the sweep starts")
    return marks[0]


def _region(profile, feature, ctx):
    """A region's area in mm2 and its middle in the part, in mm."""
    profile = _in_feature_space(profile, feature, ctx)
    area, middle = object_end._area_and_middle(profile)
    return SimpleNamespace(area=float(area) * units.CM2_TO_MM2, middle=[units.cm_to_mm(v) for v in middle])


def _outline(feature, entry, sketch):
    """The corners of the profile, its sides as (from, to) with None for one that isn't straight, and
    its whole circles as (center, radius), all in the part."""
    corners, sides, circles = [], [], []
    for straight, ends, circle in _pieces(feature, entry, sketch):
        if circle:
            circles.append((world(sketch["plane"], circle["center"]), circle["radius_mm"]))
            continue
        ends = [world(sketch["plane"], point) for point in ends]
        sides.append(ends if straight else None)
        for point in ends:
            if all(math.dist(point, other) > JOINT for other in corners):
                corners.append(point)
    return corners, sides, circles


def _pieces(feature, entry, sketch):
    """(whether it is straight, its ends in the sketch in mm, the row of a whole circle or None) for
    every curve around the profile."""
    rows = {row["id"]: (kind, row) for kind in ("lines", "arcs", "circles", "splines") for row in sketch.get(kind, [])}
    drawn = [rows[eid] for ref in entry["profiles"] for loop in ref["loops"] for eid in loop["curves"]]
    try:
        # Where curves cross, Fusion's pieces are the parts of them that bound the profile.
        shapes = [piece.geometry for profile in items(feature.profile) for loop in items(profile.profileLoops)
                  for piece in items(loop.profileCurves)]
        ends = [region._ends(shape) for shape in shapes]
    except (AttributeError, RuntimeError, TypeError, ValueError):
        shapes, ends = [], []
    if len(shapes) == len(drawn) and None not in ends:
        # A whole ellipse has no ends and no radius: a side that isn't straight.
        return [(type_name(shape) == "Line3D", pair, row if type_name(shape) == "Circle3D" else None)
                for shape, pair, (_kind, row) in zip(shapes, ends, drawn)]
    return [(kind == "lines", () if kind == "circles" else
             (row["points"][0], row["points"][-1]) if kind == "splines" else (row["start"], row["end"]),
             row if kind == "circles" else None) for kind, row in drawn]


def _candidate(low, high, twist=0.0, scale=1.0, fit=None, lean=0.0):
    return SimpleNamespace(low=low, high=high, twist=twist, scale=scale, fit=fit, lean=lean)


def _end_scale(chosen, asked):
    """The size of the tapered end, with the formula that the taper angle gives it. The length of the
    path and the size of the profile are numbers there, because the curves of a sketch don't change."""
    if not formulas.follows(asked.taper) or not asked.taper.formula or formulas.follows(asked.shares[0]):
        return formulas.derived(chosen.scale, asked.taper)
    sign = "-" if chosen.lean < 0 else "+"
    return formulas.Size(chosen.scale, f"1 {sign} tan({asked.taper.formula}) * {abs(chosen.lean):.17g}", 1.0, True)


def _parts(check):
    """The parts of the path, and the twists over them, that the step can mean."""
    asked, path, at = check.asked, check.path, check.at
    if at <= JOINT:
        # With the profile at one end of the path there is only one side to go to.
        high = path.length * asked.one
        if not high > JOINT:
            raise Unsupported("it covers no part of its path")
        if not asked.twist:
            return [_candidate(0.0, high)]
        # The angle may be for the part that is swept, or for the whole path.
        parts = asked.twist, formulas.derived(asked.twist * asked.one, asked.shares[0])
        turns = dict.fromkeys(sign * twist for twist in parts for sign in (1, -1))
        return [_candidate(0.0, high, twist) for twist in turns]
    behind, ahead = at, path.length - at
    one, two = asked.one, asked.two or 0.0
    found = {}
    for first, second in ((one, two), (two, one)):
        for forward, back in ((first * ahead, second * behind), (first * path.length, second * path.length)):
            if forward <= ahead + JOINT and back <= behind + JOINT and forward + back > JOINT:
                low, high = max(at - back, 0.0), min(at + forward, path.length)
                found.setdefault((round(low, 5), round(high, 5)), _candidate(low, high))
    return list(found.values())


def _tapers(check, entry, circles):
    """A taper moves every side of the profile by the same distance. That is a scale only when all
    sides are equally far from the path."""
    if not check.straight:
        raise Unsupported("a taper angle is only exported along a straight path square to its profile, where "
                          "it is the angle between the sides and the path")
    loops = [loop for ref in entry["profiles"] for loop in ref["loops"]]
    path = check.path
    start, way = path.point(0.0), path.direction(0.0)
    refusal = Unsupported("a taper moves every side of the profile by the same distance, and SolidCraft scales the "
                          "profile about the path. Both are the same only for one circle around the path, or for "
                          "straight sides that are all equally far from it")
    if len(loops) != 1:
        raise refusal
    if circles and not check.sides:
        center, reach = circles[0]
        if len(circles) != 1 or math.dist(center, start) > JOINT:
            raise refusal
    else:
        reach = _inner_radius(check, start, way)
        if reach is None:
            raise refusal
    high = path.length * check.asked.one
    if not high > JOINT:
        raise Unsupported("it covers no part of its path")
    grown = high * math.tan(math.radians(check.asked.taper)) / reach
    found = [_candidate(0.0, high, scale=1 + sign * grown, lean=sign * high / reach) for sign in (1, -1)
             if _SCALES[0] <= 1 + sign * grown <= _SCALES[1]]
    if not found:
        raise Unsupported("its taper is too steep for the end scales SolidCraft takes, from 0.01 to 100")
    return found


def _inner_radius(check, start, way):
    """How far all sides of a polygon are from the path, or None when they aren't equally far or a
    side isn't straight. The corners then lie on no far side of any of them, so the path runs inside."""
    sides, reach = check.sides, None
    if len(sides) < 3 or None in sides:
        return None
    for a, b in sides:
        along = geometry.normalize(sub(b, a))
        out = sub(a, start)
        out = sub(out, [v * geometry.dot(out, along) for v in along])
        far = math.sqrt(geometry.dot(out, out))
        if far <= JOINT or reach is not None and abs(far - reach) > JOINT:
            return None
        out = [v / far for v in out]
        if any(geometry.dot(sub(corner, start), out) > far + JOINT for corner in check.corners):
            return None
        reach = far
    return reach


def _rails(check, entry, rail, ctx, sketches, origin, normal):
    """One straight rail beside a straight path: the profile grows evenly on both, so its size at the
    end shows how it grows all the way."""
    only = "a guide rail is only exported when it and the path are straight sketch lines in one plane, and the path is " \
           "square to the profile"
    if not check.straight or len(rail) != 1:
        raise Unsupported(only)
    picked = getattr(rail[0], "entity", rail[0])
    curve = native(picked)
    parent = getattr(curve, "parentSketch", None)
    sid, eid = ctx.path_curve(curve)
    if type_name(curve) != "SketchLine" or sid is None or eid is None:
        raise Unsupported(only)
    path = check.path
    line = Path([{"sketch": sid, "curve": eid}], sketches)
    start, way = path.point(0.0), path.direction(0.0)
    if abs(geometry.dot(sub(line.point(0.0), origin), normal)) > JOINT:
        line.reverse()
    first, last = line.point(0.0), line.point(line.length)
    if abs(geometry.dot(sub(first, origin), normal)) > JOINT:
        raise Unsupported("its guide rail doesn't start in the plane of its profile")
    ahead = geometry.dot(sub(last, first), way)
    if ahead < path.length - JOINT:
        raise Unsupported("its guide rail ends before its path does")
    out = sub(first, start)
    reach = math.sqrt(geometry.dot(out, out))
    if reach <= JOINT:
        raise Unsupported("its guide rail starts on its path, so it can't size the profile")
    check.across = [v / reach for v in out]
    end = sub(add(first, sub(last, first), path.length / ahead), path.point(path.length))
    grown = geometry.dot(end, check.across)
    if math.dist(end, [v * grown for v in check.across]) > JOINT or grown <= JOINT:
        raise Unsupported(only)
    entry["guide_rail"] = {"sketch": sid, "curves": [eid]}
    fits = ("scale",) if abs(grown - reach) <= JOINT else ("scale", "stretch")
    return [_candidate(0.0, path.length, scale=grown / reach, fit=fit) for fit in fits]


def _image(check, candidate, point, station):
    """Where the sweep puts a point of the profile when it is `station` along the path."""
    path, base = check.path, check.path.point(check.at)
    vector = sub(point, base)
    if candidate.twist or candidate.scale != 1:
        share = station / candidate.high
        way = path.direction(0.0)
        grown = 1 + (candidate.scale - 1) * share
        if candidate.fit == "stretch":
            vector = add(vector, check.across, (grown - 1) * geometry.dot(vector, check.across))
        else:
            along = [v * geometry.dot(vector, way) for v in way]
            vector = add(along, sub(vector, along), grown)
        vector = turned(vector, way, math.radians(candidate.twist) * share)
    if not check.parallel:
        for axis, angle in path.turning(check.at, station):
            vector = turned(vector, axis, angle)
    return add(path.point(station), vector)


def _grown_area(candidate):
    return candidate.scale if candidate.fit == "stretch" else candidate.scale ** 2


def _faces(feature):
    """(area, middle, corners) of the end faces in mm, or None when they can't be read."""
    found = []
    try:
        for key in ("startFaces", "endFaces"):
            for face in items(getattr(feature, key, None)):
                face = native(face)
                if not object_end._of_the_step(face, feature):
                    return None
                corners = [units.point3_mm(vertex.geometry) for edge in items(face.edges)
                           for vertex in (edge.startVertex, edge.endVertex) if vertex is not None]
                found.append((float(face.area) * units.CM2_TO_MM2, units.point3_mm(face.centroid), corners))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return None
    return found or None


def _side_points(feature):
    """Points on the edges of the side faces, in mm, away from their middles where they can be read:
    half way up, a square that turned to the left can look like one that turned to the right."""
    found = []
    try:
        for face in items(getattr(feature, "sideFaces", None)):
            for edge in items(native(face).edges):
                try:
                    evaluator = edge.evaluator
                    ok, low, high = evaluator.getParameterExtents()
                    for share in (.23, .37) if ok else ():
                        good, point = evaluator.getPointAtParameter(low + (high - low) * share)
                        if good:
                            found.append(units.point3_mm(point))
                except (AttributeError, RuntimeError, TypeError, ValueError):
                    found.append(units.point3_mm(edge.pointOnEdge))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return []
    return found


def _is_there(check, candidate, faces, station):
    """Whether every region of the profile has its end face where the candidate puts it."""
    grown = _grown_area(candidate) if station == candidate.high else 1.0
    corners = [_image(check, candidate, corner, station) for corner in check.corners]
    ends = []
    for part in check.regions:
        middle, area = _image(check, candidate, part.middle, station), part.area * grown
        face = next((f for f in faces if abs(f[0] - area) <= _AREA * area and math.dist(f[1], middle) <= _NEAR), None)
        if face is None:
            return False
        ends += face[2]
    return all(any(math.dist(corner, end) <= _NEAR for end in ends) for corner in corners)


def _shown(check, candidate, faces):
    # A side with no length has the profile itself for its end, which another body can cover.
    return ((candidate.high <= check.at + JOINT or _is_there(check, candidate, faces, candidate.high))
            and (candidate.low >= check.at - JOINT or _is_there(check, candidate, faces, candidate.low)))


def _by_sides(check, candidates, feature):
    """The candidates that the edges between the ends agree with best."""
    if not check.straight or not check.corners:
        return candidates
    points = _side_points(feature)
    start, way = check.path.point(0.0), check.path.direction(0.0)
    hits = []
    for candidate in candidates:
        count = 0
        for point in points:
            station = geometry.dot(sub(point, start), way)
            if .02 * candidate.high < station < .98 * candidate.high:
                count += any(math.dist(point, _image(check, candidate, corner, station)) <= _NEAR
                             for corner in check.corners)
        hits.append(count)
    most = max(hits)
    return [c for c, count in zip(candidates, hits) if count == most] if most else candidates


def settle(feature, entry, check, ctx):
    """Write into the entry what the end faces of the finished sweep show, or refuse it. Returns the
    sketches for the parts of its path. `feature` is the step as it reads just after it."""
    if getattr(check, "displaced", False):
        return _carried_path(feature, entry, check, ctx)
    asked, name = check.asked, entry["name"]
    faces = _faces(feature) if check.regions else None
    fits = [c for c in check.candidates if _shown(check, c, faces)] if faces else []
    if len(fits) > 1 and asked.twist and not check.round:
        fits = _by_sides(check, fits, feature)
    if len(fits) > 1 and check.round:
        fits = fits[:1]  # a circle around the path looks the same however it turns
    if len(fits) != 1:
        chosen = _unproven(entry, check, ctx, faces, fits)
    else:
        chosen = fits[0]
    entry["path"], sketches = check.path.cut(chosen.low, chosen.high, entry["id"], name, check.own)
    if not check.known:
        # The path was measured from the profile as both are now, so neither can move alone.
        ctx.still_sketches.update([entry["sketch"], *(row["sketch"] for row in entry["path"])])
    if asked.twist:
        entry["twist_deg"] = chosen.twist
        if abs(chosen.twist - asked.twist) > 1e-9:
            ctx.warn(f"Info: {name}: Fusion states a twist of {asked.twist:g} degrees, and its faces show "
                     f"{chosen.twist:g} degrees the way SolidCraft counts, so that is exported")
    if asked.taper:
        entry["end_scale"] = _end_scale(chosen, asked)
        ctx.warn(f"Info: {name}: its taper of {asked.taper:g} degrees is exported as the size of its end, "
                 f"{chosen.scale:.6g} times the profile, which is the same shape here")
    if asked.rail:
        entry["rail_fit"] = chosen.fit
    if chosen.low > JOINT or chosen.high < check.path.length - JOINT:
        ctx.warn(f"Info: {name}: SolidCraft's sweep always follows its whole path, so the swept part of the "
                 f"path, {chosen.high - chosen.low:.6g} of {check.path.length:.6g} mm, is exported as a path of its own")
    return sketches



def _carried_path(feature, entry, check, ctx):
    """Keep the existing readings first, then offer trials from the nearest end."""
    if (getattr(ctx, "trying", False)
            and (entry.get("suppressed") or getattr(ctx, "read_only", False))):
        raise Unsupported("sweep: " + check.reason)
    later = _nearest_end_ways(feature, entry, check, ctx)
    if getattr(check, "keep_whole", False):
        if later:
            entry.setdefault("other_ways", []).extend(later)
        return []
    ways = _straight_end_ways(entry, check)
    ways.extend(later)
    try:
        rows = _carried_reading(feature, entry, check, ctx)
    except Unsupported:
        if (not ways and not getattr(ctx, "trying", False)
                and _can_try_nearest_end(entry, check, ctx)):
            # Register the refusal on the first reading so the part gets a trial.
            # No new reading is written until that trial reads the step again.
            ctx.tries(entry["name"], check.reason)
        if not ways or not ctx.tries(entry["name"], check.reason):
            raise
        steps = ways.pop(0)["steps"]
        rows, chosen = steps[:-1], steps[-1]
        entry.update(chosen)
    if ways:
        entry.setdefault("other_ways", []).extend(ways)
    return rows


def _can_try_nearest_end(entry, check, ctx):
    return (not getattr(ctx, "read_only", False) and not entry.get("suppressed")
            and getattr(check, "displaced", False) and not check.path.closed
            and entry.get("orientation") == "perpendicular"
            and not check.asked.taper and not check.asked.rail)


def _nearest_end_ways(feature, entry, check, ctx):
    """Whole-path trials from the end nearest the profile plane, after older readings.

    A square tangent lets a copy of the profile move along it to the end, or lets a
    straight link reach the end from the unchanged profile plane. Neither is proof.
    """
    if not getattr(ctx, "trying", False) or not _can_try_nearest_end(entry, check, ctx):
        return []
    try:
        path = check.path
        profile = check.sketches[entry["sketch"]]
        normal = geometry.normalize(geometry.cross(check.plane["x_dir"], check.plane["y_dir"]))
        height = lambda point: geometry.dot(sub(point, check.plane["origin"]), normal)
        way = copy.deepcopy(path)
        if abs(height(way.point(way.length))) < abs(height(way.point(0.0))):
            way.reverse()
        start, along = way.point(0.0), way.direction(0.0)
        base = {key: copy.deepcopy(value) for key, value in entry.items()
                if key not in ("other_ways", "_path_sketches", "_sweep")}
        moved, refs = [], way.refs()
        square = _square(way, normal)
        if square:
            gap = height(start) / geometry.dot(along, normal)
            row = copy.deepcopy(profile)
            row.update(id=entry["id"] + "_nearest_profile", name=entry["name"] + " moved profile",
                       constraints=[], dimensions=[])
            row.pop("formulas", None)
            formulas.fix_plane(row, {
                "origin": add(profile["plane"]["origin"], along, gap),
                "x_dir": list(profile["plane"]["x_dir"]), "y_dir": list(profile["plane"]["y_dir"])})
            moved.append(row)
        sweep = {**base, "path": refs, "sketch": moved[0]["id"] if moved else entry["sketch"]}
        ways = [{"steps": [*moved, sweep], "if_shape_differs": True}]
        if square and abs(gap) > JOINT:
            at_plane = add(start, along, -gap)
            link = _straight_sketch(entry["id"] + "_nearest_link", entry["name"], at_plane,
                                    [v * math.copysign(1.0, gap) for v in along], abs(gap))
            ways.append({"steps": [link, {**base, "path": [{"sketch": link["id"], "curve": "line"}, *refs]}],
                         "if_shape_differs": True})
            # The two readings have the same far end. A surviving flat start cap,
            # even a trimmed one, can distinguish their start planes.
            if (_start_plane_shown(feature, at_plane, along)
                    and not _start_plane_shown(feature, start, along)):
                ways.reverse()
        for number, reading in enumerate(ways, 1):
            _snapshot_nearest_path(reading, entry, check, number)
        return ways
    except (Unsupported, AttributeError, RuntimeError, TypeError, ValueError, KeyError, ZeroDivisionError):
        return []  # an optional reading cannot cost an existing one


def _start_plane_shown(feature, point, along):
    """Whether a flat face of this step is square to the path on this start plane."""
    for key in ("startFaces", "faces", "endFaces"):
        try:
            faces = items(getattr(feature, key, None))
        except (AttributeError, RuntimeError, TypeError, ValueError):
            continue
        for face in faces:
            try:
                face = native(face)
                if not object_end._of_the_step(face, feature) or type_name(face.geometry) != "Plane":
                    continue
                normal = geometry.normalize(units.vector3(face.geometry.normal))
                if (math.dist(along, [v * geometry.dot(along, normal) for v in normal]) <= _SQUARE
                        and abs(geometry.dot(sub(units.point3_mm(face.geometry.origin), point), normal))
                        <= _NEAR / 10):
                    return True
            except (AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
                continue
    return False


def _snapshot_nearest_path(reading, entry, check, number):
    """Keep captured path edges intact if an older reading trims them in place."""
    sweep, snapshots = reading["steps"][-1], {}
    for ref in sweep["path"]:
        sid = ref["sketch"]
        if sid not in check.own or sid in snapshots:
            continue
        row = copy.deepcopy(check.sketches[sid])
        row.update(id=f"{entry['id']}_nearest{number}_edge{len(snapshots) + 1}",
                   name=entry["name"] + " path snapshot", constraints=[], dimensions=[])
        snapshots[sid] = row
    sweep["path"] = [{**ref, "sketch": snapshots[ref["sketch"]]["id"]}
                     if ref["sketch"] in snapshots else dict(ref) for ref in sweep["path"]]
    reading["steps"] = [*snapshots.values(), *reading["steps"]]


def _straight_end_ways(entry, check):
    """Independent sketches for three readings of a nearby straight end, never proof.

    Extending back to the plane must not double back over the first line. Moving the
    profile instead keeps its offset from that line. Neither changes a source sketch.
    """
    try:
        path, asked = check.path, check.asked
        share = asked.shares[0]
        if (entry.get("suppressed") or entry.get("orientation") != "perpendicular" or path.closed
                or not math.isfinite(path.length)
                or asked.twist or asked.taper or asked.rail or asked.two is not None
                or not 1.0 <= share <= 2.0):
            return []
        normal = geometry.normalize(geometry.cross(check.plane["x_dir"], check.plane["y_dir"]))
        ends = []
        for reverse in (False, True):
            way = copy.deepcopy(path)
            if reverse:
                way.reverse()
            if way.pieces[0].kind != "lines" or not _square(way, normal):
                continue
            start, along = way.point(0.0), way.direction(0.0)
            gap = geometry.dot(sub(start, check.plane["origin"]), normal) / geometry.dot(along, normal)
            if not JOINT < abs(gap) <= path.length:
                continue
            ends.append((abs(gap), way, gap))
        if not ends:
            return []
        # The nearest eligible end comes first.
        ends.sort(key=lambda end: end[0])
        ways = []
        base = {key: copy.deepcopy(value) for key, value in entry.items()
                if key not in ("other_ways", "_path_sketches", "_sweep")}
        profile = check.sketches[entry["sketch"]]
        for number, (_distance, way, gap) in enumerate(ends, 1):
            prefix = f"{entry['id']}_end{number}"
            refs = way.refs()
            if gap > JOINT:
                # Replace the first straight edge by one that reaches back to the plane.
                first = _straight_sketch(prefix + "_plane", entry["name"],
                                         add(way.point(0.0), way.direction(0.0), -gap),
                                         way.direction(0.0), gap + way.pieces[0].length)
                extended = [{"sketch": first["id"], "curve": "line"}, *refs[1:]]
                ways.append({"steps": [first, {**base, "path": extended}], "if_shape_differs": True})
                extra = (share - 1.0) * path.length
                if extra > JOINT and way.pieces[-1].kind == "lines":
                    continued_first = copy.deepcopy(first)
                    continued_first["id"] = prefix + "_extra_plane"
                    last = _straight_sketch(prefix + "_extra", entry["name"], way.point(way.length),
                                             way.direction(way.length), extra)
                    continued = [{"sketch": continued_first["id"], "curve": "line"}, *refs[1:],
                                 {"sketch": last["id"], "curve": "line"}]
                    ways.append({"steps": [continued_first, last, {**base, "path": continued}],
                                 "if_shape_differs": True})
            moved = copy.deepcopy(profile)
            moved.update(id=prefix + "_profile", name=entry["name"] + " moved profile",
                         constraints=[], dimensions=[])
            moved.pop("formulas", None)
            formulas.fix_plane(moved, {
                "origin": add(profile["plane"]["origin"], way.direction(0.0), gap),
                "x_dir": list(profile["plane"]["x_dir"]), "y_dir": list(profile["plane"]["y_dir"])})
            ways.append({"steps": [moved, {**base, "sketch": moved["id"], "path": refs}],
                         "if_shape_differs": True})
        # An earlier reading can trim a captured edge in place. Snapshot those sources
        # now, with distinct ids per way, before asking that reading to settle.
        for number, reading in enumerate(ways, 1):
            sweep = reading["steps"][-1]
            snapshots = {}
            for ref in sweep["path"]:
                sid = ref["sketch"]
                if sid not in check.own or sid in snapshots:
                    continue
                row = copy.deepcopy(check.sketches[sid])
                row.update(id=f"{entry['id']}_way{number}_edge{len(snapshots) + 1}",
                           name=entry["name"] + " path snapshot", constraints=[], dimensions=[])
                snapshots[sid] = row
            sweep["path"] = [{**ref, "sketch": snapshots[ref["sketch"]]["id"]}
                             if ref["sketch"] in snapshots else dict(ref) for ref in sweep["path"]]
            reading["steps"] = [*snapshots.values(), *reading["steps"]]
        return ways
    except (Unsupported, AttributeError, RuntimeError, TypeError, ValueError, KeyError, ZeroDivisionError):
        return []  # optional readings cannot cost an existing one


def _straight_sketch(sid, name, start, direction, length):
    side = [1.0, 0.0, 0.0] if abs(direction[0]) < .9 else [0.0, 1.0, 0.0]
    return {"id": sid, "name": name + " path continuation", "kind": "sketch", "suppressed": False,
            "plane": {"origin": start, "x_dir": direction,
                      "y_dir": geometry.normalize(geometry.cross(direction, side))},
            "lines": [{"id": "line", "start": [0, 0], "end": [length, 0]}],
            "arcs": [], "circles": [], "points": [], "constraints": [], "dimensions": []}


def _carried_reading(feature, entry, check, ctx):
    """A translated whole planar path is only a trial, even when both caps agree."""
    reason = "sweep: its end faces don't show a whole flat path carried to its profile"
    try:
        path, asked = check.path, check.asked
        if asked.twist or asked.taper or asked.rail or asked.two is not None:
            raise Unsupported(reason)
        rows = _from_before(feature, entry, check, ctx)
        if rows is not None:
            return rows
        if path.length * asked.one <= JOINT:
            raise Unsupported(reason)
        planes = [piece.plane for piece in path.pieces]
        normal = geometry.normalize(geometry.cross(planes[0]["x_dir"], planes[0]["y_dir"]))
        if any(abs(geometry.dot(sub(point, planes[0]["origin"]), normal)) > JOINT
               for _, point in path.samples()):
            raise Unsupported(reason)
        if (not items(getattr(feature, "startFaces", None))
                or not items(getattr(feature, "endFaces", None))):
            return _carried_sides(feature, entry, check, ctx, reason)
        ends = []
        for key in ("startFaces", "endFaces"):
            caps = items(getattr(feature, key, None))
            if len(caps) != 1:
                raise Unsupported(reason)
            cap = native(caps[0])
            if not object_end._of_the_step(cap, feature):
                raise Unsupported(reason)
            surface = cap.geometry
            if type_name(surface) != "Plane":
                raise Unsupported(reason)
            ends.append((units.point3_mm(cap.centroid), geometry.normalize([surface.normal.x, surface.normal.y, surface.normal.z])))
        profile_normal = geometry.normalize(geometry.cross(check.plane["x_dir"], check.plane["y_dir"]))
        start, start_normal = ends[0]
        regions = [_region(profile, feature, ctx) for profile in items(feature.profile)]
        area = sum(part.area for part in regions)
        middle = [sum(part.middle[i] * part.area for part in regions) / area for i in range(3)]
        if math.dist(start, middle) > _NEAR:
            raise Unsupported(reason)
        end, end_normal = ends[1]
        if (abs(geometry.dot(sub(start, check.plane["origin"]), profile_normal)) > JOINT
                or abs(abs(geometry.dot(start_normal, profile_normal)) - 1) > _SQUARE):
            raise Unsupported(reason)
        shift = sub(start, path.point(0))
        expected = add(path.point(path.length * asked.one), shift)
        if (math.dist(expected, end) > _NEAR
                or abs(abs(geometry.dot(end_normal, path.direction(path.length * asked.one))) - 1) > _SQUARE):
            raise Unsupported(reason)
        if not ctx.tries(entry["name"], check.reason):
            raise Unsupported("sweep: " + check.reason)
        snapshots, refs = [], []
        left = path.length * asked.one
        for i, piece in enumerate(path.pieces, 1):
            if left <= JOINT:
                break
            source = check.sketches[piece.sketch]
            row = {**source, "id": f"{entry['id']}_carried{i}",
                   "name": f"{entry['name']} carried path {i}",
                   "plane": {**source["plane"], "origin": add(source["plane"]["origin"], shift)},
                   "constraints": [], "dimensions": []}
            for kind in ("lines", "arcs", "splines", "circles", "points"):
                row[kind] = []
            row[piece.kind] = [{**piece.cut(0, min(left, piece.length)), "id": piece.row["id"]}]
            left -= piece.length
            snapshots.append(row)
            refs.append({"sketch": row["id"], "curve": piece.row["id"]})
        entry["path"] = refs
        return snapshots
    except (AttributeError, RuntimeError, TypeError, ValueError, KeyError, ZeroDivisionError):
        raise Unsupported(reason) from None


def _starts_before(feature, check):
    """(path, gap before it, where it ends, direction at its start, direction at its end) when the
    planes of the finished faces show one such reading, or None."""
    path, asked = check.path, check.asked
    square = geometry.normalize(geometry.cross(check.plane["x_dir"], check.plane["y_dir"]))
    share = asked.shares[0] if getattr(asked, "shares", None) else asked.one
    faces = [native(face) for key in ("faces", "startFaces", "endFaces") for face in items(getattr(feature, key, None))]
    flat = [face for face in faces if type_name(face.geometry) == "Plane" and object_end._of_the_step(face, feature)]
    readings = []
    for turned_round in (False, True):
        way = Path(path.refs(), check.sketches)
        if turned_round:
            way.reverse()
        start, along = way.point(0.0), way.direction(0.0)
        gap = geometry.dot(sub(start, check.plane["origin"]), along)
        end = way.length * share - gap
        # A gap as small as the measuring would fit the plain reading as well.
        if abs(abs(geometry.dot(square, along)) - 1) > _SQUARE or gap <= 4 * _NEAR or end <= JOINT:
            continue
        ahead = way.direction(way.length if end >= way.length else end)
        stop = add(way.point(min(end, way.length)), ahead, max(0.0, end - way.length))
        for face in flat:
            normal = geometry.normalize(units.vector3(face.geometry.normal))
            if (abs(abs(geometry.dot(normal, ahead)) - 1) <= _SQUARE
                    and abs(geometry.dot(sub(units.point3_mm(face.geometry.origin), stop), ahead)) <= _NEAR / 10):
                readings.append((way, gap, end, along, ahead))
                break
    return readings[0] if len(readings) == 1 else None


def _from_before(feature, entry, check, ctx):
    """The sketches of a path that starts at its profile, a bit before the path's own start, or None.

    Fusion then goes straight on from the path's start back to the profile, and measures the stated
    share of the path's length from the profile. So the sweep ends short of where the path does, or
    goes straight on past it. The plane of its end face shows that; the cut can take a part of the
    face away, so its middle isn't compared. It is only a trial all the same.
    """
    try:
        found = _starts_before(feature, check)
    except (Unsupported, AttributeError, RuntimeError, TypeError, ValueError, KeyError, ZeroDivisionError):
        found = None  # the other readings are still tried
    if found is None:
        return None
    if not ctx.tries(entry["name"], check.reason):
        raise Unsupported("sweep: " + check.reason)
    way, gap, end, along, ahead = found

    def straight(which, start, direction, length):
        side = [1.0, 0.0, 0.0] if abs(direction[0]) < .9 else [0.0, 1.0, 0.0]
        across = geometry.normalize(geometry.cross(direction, side))
        return {"id": f"{entry['id']}_{which}", "name": f"{entry['name']} path {which}", "kind": "sketch",
                "suppressed": False, "plane": {"origin": start, "x_dir": direction, "y_dir": across},
                "lines": [{"id": "line", "start": [0, 0], "end": [length, 0]}],
                "arcs": [], "circles": [], "points": [], "constraints": [], "dimensions": []}

    refs, rows = way.cut(0.0, min(end, way.length), entry["id"], entry["name"], check.own)
    first = straight("before", add(way.point(0.0), along, -gap), along, gap)
    rows, refs = [first, *rows], [{"sketch": first["id"], "curve": "line"}, *refs]
    if end - way.length > JOINT:
        last = straight("after", way.point(way.length), ahead, end - way.length)
        rows.append(last)
        refs.append({"sketch": last["id"], "curve": "line"})
    entry["path"] = refs
    return rows


def _carried_sides(feature, entry, check, ctx, reason):
    """A cut that runs out of stock: require every tangent piece at one wall offset.

    This is evidence for a trial only. The body's mass properties still decide whether
    the translation and the straight continuation are the reading Fusion used.
    """
    path, asked = check.path, check.asked
    if entry.get("operation") != "cut" or len(path.pieces) < 3:
        raise Unsupported(reason)
    if any(p.kind not in ("lines", "arcs") for p in path.pieces):
        raise Unsupported(reason)
    if any(math.dist(a.at(a.length)[1], b.at(0)[1]) > _SQUARE
           for a, b in zip(path.pieces, path.pieces[1:])):
        raise Unsupported(reason)
    # A translation along the common plane normal preserves the axes of its arcs.
    normal = geometry.normalize(geometry.cross(path.pieces[0].plane["x_dir"],
                                                path.pieces[0].plane["y_dir"]))
    regions = [_region(profile, feature, ctx) for profile in items(feature.profile)]
    area = sum(p.area for p in regions)
    middle = [sum(p.middle[i] * p.area for p in regions) / area for i in range(3)]
    reverse = bool(getattr(feature, "isDirectionFlipped", False))
    if reverse:
        path = Path(path.refs(), check.sketches)
        path.reverse()
    profile_normal = geometry.normalize(geometry.cross(check.plane["x_dir"], check.plane["y_dir"]))
    if abs(abs(geometry.dot(profile_normal, path.direction(0))) - 1) > _SQUARE:
        raise Unsupported(reason)
    shift = sub(middle, path.point(0))
    if math.dist(shift, [v * geometry.dot(shift, normal) for v in normal]) > JOINT:
        raise Unsupported(reason)
    surfaces = [native(face).geometry for face in items(getattr(feature, "sideFaces", None))
                if object_end._of_the_step(native(face), feature)]
    offsets = None
    for piece in path.pieces:
        found = []
        for surface in surfaces:
            kind = type_name(surface)
            if piece.kind == "lines" and kind == "Plane":
                out = geometry.normalize(units.vector3(surface.normal))
                if (abs(geometry.dot(out, piece.at(0)[1])) > _SQUARE
                        or abs(geometry.dot(out, normal)) > _SQUARE):
                    continue
                side = geometry.normalize(geometry.cross(normal, piece.at(0)[1]))
                found.append(geometry.dot(sub(units.point3_mm(surface.origin),
                                               add(piece.at(0)[0], shift)), side))
            elif piece.kind == "arcs" and kind == "Cylinder":
                axis = geometry.normalize(units.vector3(surface.axis))
                center = add(world(piece.plane, piece.row["center"]), shift)
                delta = sub(units.point3_mm(surface.origin), center)
                if (abs(abs(geometry.dot(axis, normal)) - 1) > _SQUARE
                        or math.dist(delta, [v * geometry.dot(delta, axis) for v in axis]) > JOINT):
                    continue
                sign = math.copysign(1, piece.row["sweep_deg"]) * (-1 if piece.flipped else 1)
                found.append(sign * (piece.row["radius_mm"] - units.cm_to_mm(surface.radius)))
        offsets = found if offsets is None else [d for d in offsets if any(abs(d - f) <= JOINT for f in found)]
        if not offsets:
            raise Unsupported(reason)
    corners, _sides, circles = _outline(feature, entry, check.sketches[entry["sketch"]])
    side = geometry.normalize(geometry.cross(normal, path.direction(0)))
    reaches = [geometry.dot(sub(p, middle), side) for p in corners]
    reaches += [geometry.dot(sub(c, middle), side) + sign * r for c, r in circles for sign in (-1, 1)]
    if not any(abs(d - r) <= JOINT for d in offsets for r in reaches):
        raise Unsupported(reason)
    if not ctx.tries(entry["name"], reason):
        raise Unsupported(reason)
    refs, rows = path.cut(0, path.length * asked.one, entry["id"], entry["name"], {})
    # Copy whole curves too; none of the source body's sketches may move.
    moved, result = [], []
    sources = {**check.sketches, **{row["id"]: row for row in rows}}
    for i, ref in enumerate(refs, 1):
        source = sources[ref["sketch"]]
        sid = f"{entry['id']}_carried{i}"
        moved.append({**source, "id": sid, "constraints": [], "dimensions": [],
                      "plane": {**source["plane"], "origin": add(source["plane"]["origin"], shift)}})
        result.append({"sketch": sid, "curve": ref["curve"]})
    extra = max(0, asked.shares[0] - 1) * path.length
    if extra > JOINT:
        start = add(path.point(path.length), shift)
        sid = f"{entry['id']}_continued"
        moved.append({"id": sid, "name": entry["name"] + " continuation", "kind": "sketch",
                      "suppressed": False, "plane": {"origin": start, "x_dir": path.direction(path.length),
                                                       "y_dir": normal},
                      "lines": [{"id": "line", "start": [0, 0], "end": [extra, 0]}],
                      "arcs": [], "circles": [], "points": [], "constraints": [], "dimensions": []})
        result.append({"sketch": sid, "curve": "line"})
    entry["path"] = result
    return moved


def _unproven(entry, check, ctx, faces, fits):
    """What to export when the faces don't show one reading: a sweep that was always exported, as
    Fusion states it, and nothing else."""
    asked = check.asked
    whole = _candidate(0.0, check.path.length, asked.twist)
    if not faces:
        reason = "its profile or its end faces can't be measured"
    elif fits:
        reason = "its end faces fit more than one reading of the step"
    else:
        reason = "no end face is where the stated values put it"
    if not check.known:
        raise Unsupported(f"sweep with {_kind(asked)}: {reason}, so it isn't known how Fusion measured it")
    if not asked.twist:
        ctx.warn(f"{entry['name']}: its profile stands part way along its path, and {reason}. It is exported "
                 "along the whole path. Compare both ends with Fusion")
        return whole
    if faces and not fits and _elsewhere(check, faces):
        raise Unsupported(f"sweep with a twist: its end face isn't where a twist of {asked.twist:g} degrees along the path "
                          "puts it, whichever way it turns")
    _unchecked(ctx, entry, asked.twist, reason)
    return whole


def _elsewhere(check, faces):
    """Whether a whole end face that isn't the start of the sweep was found."""
    return any(abs(area - part.area) <= _AREA * part.area and math.dist(middle, part.middle) > _NEAR
               for area, middle, _corners in faces for part in check.regions)


def _kind(asked):
    if asked.taper:
        return "a taper angle"
    if asked.rail:
        return "a guide rail"
    return "a part of its path and a twist" if asked.twist else "a part of its path"
