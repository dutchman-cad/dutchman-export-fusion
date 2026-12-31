"""Reads Fusion features: extrude, revolve, fillet and hole.

Each function returns a neutral timeline item, or raises Unsupported with a
sentence the caller turns into an "unsupported" entry plus a warning.
"""

import copy
import itertools
import math
from types import SimpleNamespace

from . import combine_across, formulas, geometry, places, scratch, step_groups, stray, threads, units
from . import region as outline_check
from . import profile_point
from .bodies import _properties
from .common import component_key, is_direct, items, native, param_value, token, type_name


class Unsupported(Exception):
    pass


class TargetGone(Unsupported):
    """Fusion doesn't give what an extrude ends at."""


class BothWays(Unsupported):
    """What an extrude ends at lies on both sides of its profile."""


# A point has no outside, so only the finished extrude shows which way its offset went.
POINT_OFFSET = "to-entity offset: a point doesn't say which way its offset goes"


class NothingHere(Unsupported):
    """A step shared between components that selects nothing of this part."""


def own_picks(picks, ctx):
    """The selections on bodies of the part being read, for a step that changes several parts'
    bodies. Each part gets the step with its own edges."""
    part = getattr(ctx, "own_part", None)
    if part is None:
        return picks
    found = []
    for pick in picks:
        if type_name(pick) not in ("BRepEdge", "BRepFace"):
            raise Unsupported("it selects more than edges and faces, so it isn't known which of its "
                              "edges are on this part")
        owner = _owner_component(pick)
        if owner is None:
            raise Unsupported("an edge it selects doesn't say which component it is on")
        if component_key(owner) == part:
            found.append(pick)
    return found


class LostInput(Unsupported):
    """A selection that is empty where it should be readable. Fusion may say what became of it."""


class Unread(LostInput, RuntimeError):
    """A property that Fusion refuses to give. Still a RuntimeError, like Fusion's own, for the
    readers that can do without it."""


def _read(owner, key):
    """`owner.key`, or Unread with the name of the property when Fusion refuses it."""
    try:
        return getattr(owner, key)
    except Unread:
        raise
    except RuntimeError as exc:
        raise Unread(f"Fusion doesn't give its {key} ({exc})") from exc


class Reads:
    """A feature whose refused properties are named. Only for reading it."""

    def __init__(self, feature):
        self.__dict__["_feature"] = feature

    def __getattr__(self, key):
        return _read(self._feature, key)

    def __setattr__(self, key, value):
        raise TypeError("a feature is only read")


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
        raise Unsupported(f"its operation (number {op}: not join, cut, intersect, or new body) can't be exported")
    return _OPERATIONS[op]


def _target_point(definition):
    target = native(getattr(definition, "entity", None) or getattr(definition, "toEntity", None))
    if abs(param_value(getattr(definition, "offset", None), 0.0)) > 1e-12:
        raise Unsupported("end at an object with an offset: SolidCraft can't end a step at a distance from this kind of face")
    point = getattr(target, "pointOnFace", None)
    if point is None:
        point = getattr(target, "geometry", None)
    if point is None or not hasattr(point, "x"):
        raise Unsupported("end at an object: Fusion gives no point on the selected face or corner")
    return units.point3_mm(point)


def _profile_samples(profile):
    """Points strictly inside the profile, in its own axes: the centroid, then a grid, nearest first."""
    from types import SimpleNamespace
    if type_name(profile) == "SketchText":
        from .text import interior_points
        yield from interior_points(profile)
        return
    if type_name(profile) == "BRepFace":
        center = profile.centroid
        origin, x, y, _normal = _profile_frame(profile)
        delta = [a-b for a, b in zip(units.vector3(center), units.vector3(origin))]
        center = SimpleNamespace(x=geometry.dot(delta, units.vector3(x)), y=geometry.dot(delta, units.vector3(y)))
        yield center  # the ray itself shows whether it meets the target
        return
    center = profile.areaProperties().centroid
    if _profile_contains(profile, center):
        yield center
    points = []
    for loop in items(profile.profileLoops):
        for curve in items(loop.profileCurves):
            evaluator = curve.geometry.evaluator
            ok, low, high = evaluator.getParameterExtents()
            if ok:
                ok, stroke = evaluator.getStrokes(low, high, 1e-3)
                points.extend(stroke if ok else [])
    if not points:
        return
    low, high = [min(p.x for p in points), min(p.y for p in points)], [max(p.x for p in points), max(p.y for p in points)]
    steps = 8
    grid = [SimpleNamespace(x=low[0] + (high[0]-low[0])*(i+.5)/steps, y=low[1] + (high[1]-low[1])*(j+.5)/steps)
            for i in range(steps) for j in range(steps)]
    for point in sorted(grid, key=lambda p: (p.x-center.x)**2 + (p.y-center.y)**2):
        if _profile_contains(profile, point):
            yield point


def _target_hit(target, body, profile, start_offset, direction, offset=False):
    """Where a line from inside the profile first meets the target, on which face, and which way it goes.

    Fusion doesn't state which way a one-sided extrude to an object goes, so without a
    `direction` both ways are tried. A target on both sides is refused. With an `offset`, a point
    where the target runs along the extrude doesn't count: there it has no outside to go to.
    """
    grazed = False
    try:
        import adsk.core
        import adsk.fusion
        component = body.parentComponent
        sketch = getattr(profile, "parentSketch", None)
        owner = getattr(sketch, "parentComponent", None) or getattr(getattr(profile, "body", None), "parentComponent", None)
        if owner is not None and owner != component:
            if isinstance(profile, _MovedProfile):
                raise Unsupported(
                    f"to-entity extrude: its sketch is in another component ({profile.source}) and the "
                    f"target is in component {getattr(component, 'name', 'unnamed')}; where they meet "
                    "can't be worked out for this kind of target")
            raise Unsupported("to-entity extrude: the target is in another component than the profile")
        origin, x, y, normal = _profile_frame(profile)
        n = geometry.normalize(units.vector3(normal))
        for local in _profile_samples(profile):
            base = [o + local.x * a + local.y * b + start_offset / 10 * c
                    for o, a, b, c in zip(units.vector3(origin), units.vector3(x), units.vector3(y), n)]
            sides = []
            for way in (direction,) if direction else (1, -1):
                points = adsk.core.ObjectCollection.create()
                faces = component.findBRepUsingRay(
                    adsk.core.Point3D.create(*base), adsk.core.Vector3D.create(*(way * v for v in n)),
                    adsk.fusion.BRepEntityTypes.BRepFaceEntityType, -1.0, False, points)
                reached = []
                for face, point in zip(items(faces), items(points)):
                    if (face.body if target == body else face) != target:
                        continue
                    travel = way * geometry.dot([v - o for v, o in zip(units.vector3(point), base)], n)
                    if math.isfinite(travel) and travel > 1e-8:
                        reached.append((travel, point, face))
                if reached:
                    _travel, point, face = min(reached, key=lambda hit: hit[0])
                    sides.append((point, face, way))
            if len(sides) > 1:
                raise BothWays("to-entity extrude: the target lies on both sides of the profile")
            if sides:
                if not (offset and _grazes(*sides[0][:2], n)):
                    return sides[0]
                grazed = True
    except (ImportError, AttributeError, RuntimeError, TypeError):
        raise Unsupported("to-entity extrude: Fusion couldn't find where the profile meets its target") from None
    if grazed:
        raise Unsupported("to-entity offset: the target runs along the extrude")
    raise Unsupported("to-entity extrude: the profile doesn't meet its target")


def _grazes(point, face, normal):
    """Whether a face runs along the extrude at this point."""
    try:
        ok, outward = face.evaluator.getNormalAtPoint(point)
        return bool(ok) and abs(geometry.dot(units.vector3(outward), normal)) < 1e-9
    except (AttributeError, RuntimeError):
        return False  # _outward_offset finds the outside in another way, or refuses


def _has_offset(definition):
    return abs(param_value(getattr(definition, "offset", None), 0.0)) > 1e-12


def _face_extent(definition, target, profile, start_offset, direction):
    surface = getattr(target, "geometry", None)
    kind = type_name(surface)
    planar = hasattr(surface, "normal") and hasattr(surface, "origin")
    if not planar and kind not in ("Cylinder", "Cone", "Sphere", "Torus"):
        raise Unsupported("extrude up to an object: SolidCraft can't end on this kind of face: " + (kind or "unknown"))
    # The runner refuses versions older than 0.61, which includes both the
    # slanted-face (0.44) and analytic terminal-face (0.52) capabilities.
    return _object_extent(definition, profile, *_target_hit(
        target, getattr(target, "body", None), profile, start_offset, direction, _has_offset(definition)))


_IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]


def _owner_component(entity):
    """The component an entity belongs to, or None when it doesn't say."""
    for path in (("body", "parentComponent"), ("parentSketch", "parentComponent"),
                 ("parentComponent",), ("component",)):
        value = entity
        for member in path:
            try:
                value = getattr(value, member, None)
            except RuntimeError:  # Fusion raises for a property the object does not offer
                value = None
        if value is not None:
            return value
    return None


def _from_other_component(raw, profile, rolled, lead, strict=False, direction=False, choose=None):
    """(the placement that carries a selection into the profile's component, the selection's
    component), or None when both are in one component or stand in the same place.

    `raw` is the selection as the definition gives it: only then does it still say through which
    occurrence it was picked. The placements are the occurrences' own at the marker, which is just
    before the feature. They aren't taken for the step's when the two components stood otherwise on
    screen than the timeline has them.
    """
    there, here = _owner_component(native(raw)), _owner_component(profile)
    if strict and there is None:
        raise Unsupported(f"{lead}: the step's sketch is carried over from another component, and Fusion "
                          "doesn't say which component this is in")
    if there is None or here is None or there is here or component_key(there) == component_key(here):
        return None
    from .assembly import compose, reflected
    from .joints import inverse, occurrence_path
    lead += ": it is in another component (" + str(getattr(there, "name", "unnamed")) + ")"

    def refuse(why):
        raise Unsupported(lead + " and " + why)
    if not rolled:
        refuse("a linked design's timeline isn't rolled, so the placements at this step can't be read")
    try:
        if component_key(there)[0] != component_key(here)[0]:
            refuse("the two components belong to different designs")
        root = here.parentDesign.rootComponent
        picked = getattr(raw, "assemblyContext", None)

        def placement(component, context, alternatives=False):
            if component_key(component) == component_key(root):
                return _IDENTITY
            found = places.placed(root, component)
            if context is not None:
                found = [row for row in found if row[0] == occurrence_path(context)]
            why = (f"component {getattr(component, 'name', 'unnamed')} has {len(found)} matching "
                   "occurrences, so no single placement is proven")
            if not found:
                refuse(why)
            matrices = [row[1] for row in found]
            for matrix in matrices:
                if reflected(matrix):
                    refuse(f"component {getattr(component, 'name', 'unnamed')} is placed as a mirror image")
            indices = [i for i in range(12) if not direction or i % 4 != 3]
            unique = []
            for matrix in matrices:
                if not any(all(abs(matrix[i] - other[i]) <= 1e-9 for i in indices)
                           for other in unique):
                    unique.append(matrix)
            if len(unique) == 1:
                return unique[0]
            if not alternatives or choose is None or len(found) > 6:
                refuse(why)
            return choose(unique, lead + " and " + why)
        # A step of another component that this part gets says through which occurrence.
        home_at = getattr(profile, "home_at", None)
        relative = compose(inverse(placement(here, home_at)), placement(there, picked, True))
        if not getattr(profile, "timeline_placement", False) and stray.apart(
                       root, component_key(here), component_key(there),
                       *(None if each is None else occurrence_path(each) for each in (home_at, picked))):
            # The top component itself can't be moved.
            names = " or ".join(str(getattr(each, "name", "unnamed")) for each in (there, here)
                                if component_key(each) != component_key(root))
            refuse(f"component {names} was {stray.WHY}")
    except (AttributeError, RuntimeError, TypeError, ValueError):
        refuse("the occurrences' placements can't be read")
    if all(abs(a - b) <= 1e-9 for a, b in zip(relative, _IDENTITY)):
        return None
    return relative, str(getattr(there, "name", "unnamed"))


def placement_ways(entry, ctx):
    """Other sketch placements, only on a trial's consuming step."""
    saved = getattr(ctx, "placement_ways", None)
    ctx.placement_ways = None
    if not saved:
        return
    sid, sketches = saved
    def replaced(value, target):
        if isinstance(value, dict):
            return {key: replaced(item, target) for key, item in value.items()}
        if isinstance(value, list):
            return [replaced(item, target) for item in value]
        return target if value == sid else value
    base = {key: value for key, value in entry.items() if key != "other_ways"}
    entry.setdefault("other_ways", []).extend(
        {"steps": [sketch, replaced(base, sketch["id"])], "if_shape_differs": True}
        for sketch in sketches)


def _raw(collection):
    """items() as Fusion hands them over: a proxy still says through which occurrence it was picked."""
    if collection is None:
        return []
    try:
        return list(collection)
    except TypeError:
        if hasattr(collection, "item") and hasattr(collection, "count"):
            return [collection.item(i) for i in range(collection.count)]
        return [collection]


def _reference(raw, feature, ctx, what, suppressed=False, direction=False):
    """How to carry what a step names into the frame of the part the step is written in: a placement
    in mm to apply to the entity's own coordinates, or None when they are that part's already.
    Raises Unsupported when the entity is elsewhere and the places at the step don't prove how.

    `raw` is the entity as the definition gives it, and the marker is just before the feature.
    """
    if raw is None:
        return None
    try:
        proxy = getattr(raw, "assemblyContext", None) is not None
    except RuntimeError:
        proxy = False
    if proxy and _owner_component(native(raw)) is None and _owner_component(feature) is not None:
        raise Unsupported(f"{what}: it is picked in an occurrence, and Fusion doesn't say which component it is in")
    carried = _from_other_component(raw, getattr(ctx, "home", None) or feature,
                                    not getattr(ctx, "read_only", False), what, direction=direction)
    if carried is None:
        return None
    if suppressed:
        raise Unsupported(f"{what}: it is in another component ({carried[1]}) and the step is suppressed, "
                          "so the placements at this step can't be read")
    return carried[0]


def _xyz_there(relative, point):
    """A point in cm moved by a placement in mm, as Fusion states a point."""
    x, y, z = (v / units.CM_TO_MM for v in _carried_point(relative, [units.cm_to_mm(v)
                                                                    for v in units.vector3(point)]))
    return SimpleNamespace(x=x, y=y, z=z)


def _way_there(relative, vector):
    from .joints import turned
    x, y, z = turned(relative, units.vector3(vector))
    return SimpleNamespace(x=x, y=y, z=z)


def _plane_there(relative, plane):
    """A plane's geometry where it lies in the part; `plane` itself when `relative` is None, or when
    it has no origin and normal to move."""
    if relative is None or getattr(plane, "origin", None) is None or getattr(plane, "normal", None) is None:
        return plane
    return SimpleNamespace(objectType=getattr(plane, "objectType", type_name(plane)),
                           origin=_xyz_there(relative, plane.origin), normal=_way_there(relative, plane.normal))


def check_copied_sketches(feature, named, ctx, suppressed):
    """Refuse a step that uses a sketch row copied for an earlier step, when the sketch doesn't stand
    in this part as it did there. The steps that copy a sketch check their own; `ctx.checked_sketches`
    holds those."""
    for sid in sorted(named - ctx.checked_sketches):
        source = ctx.copied_sources.get(sid)
        if source is None:
            continue
        name = ctx.sketch_entries.get(sid, {}).get("name", sid)
        now = _reference(source, feature, ctx, f"sketch {name}", suppressed)
        before = ctx.copied_sketches.get(sid)
        if any(abs(a - b) > 1e-9 for a, b in zip(before or _IDENTITY, now or _IDENTITY)):
            raise Unsupported(f"sketch {name}: it is in another component "
                              f"({getattr(source.parentComponent, 'name', 'unnamed')}) and doesn't stand "
                              "where it did for the earlier step that uses it")


def _copy_source(raw):
    """What _reference needs to find a copied sketch's place again, without keeping Fusion's object."""
    owner = _owner_component(native(raw))
    if owner is None:
        return None
    chain, context = None, getattr(raw, "assemblyContext", None)
    names = []
    while context is not None:
        names.append(str(context.name))
        context = getattr(context, "assemblyContext", None)
    for name in reversed(names):
        chain = SimpleNamespace(name=name, assemblyContext=chain)
    return SimpleNamespace(parentComponent=owner, assemblyContext=chain)


def _carried_point(relative, point):
    """A point in mm moved by a row-major 3x4 placement in mm."""
    return [sum(relative[r*4+k] * point[k] for k in range(3)) + relative[r*4+3] for r in range(3)]


def _move_plane(plane, relative):
    """A sketch row's plane moved by a row-major 3x4 placement in mm."""
    from .joints import turned
    origin = _carried_point(relative, plane["origin"])
    x, y = turned(relative, plane["x_dir"]), turned(relative, plane["y_dir"])
    moved = {"origin": origin, "x_dir": x, "y_dir": y}
    standard, offset = geometry.classify_plane(origin, x, y)
    if standard:
        moved.update(standard=standard, offset_mm=offset)
    return moved


def _copy_sketch(sketch, sid, ctx, relative):
    """A sketch without an earlier row of its own, as a row moved by `relative` (None: not moved)."""
    from .sketch import extract_sketch
    if relative:
        sketch = native(sketch)  # its plane in its own component, which `relative` starts from
    row = extract_sketch(sketch, sid, str(sketch.name), False, ctx)
    if relative:
        for drawn in (row, *row.get("_more_sketches", [])):
            if drawn["kind"] == "sketch_3d":
                for curve in drawn["curves"]:
                    for key in ("start", "through", "end"):
                        if key in curve:
                            curve[key] = _carried_point(relative, curve[key])
                    if "points" in curve:
                        curve["points"] = [_carried_point(relative, p) for p in curve["points"]]
                for point in drawn["points"]:
                    point["position"] = _carried_point(relative, point["position"])
            else:
                formulas.fix_plane(drawn, _move_plane(drawn["plane"], relative))
    for drawn in (row, *row.get("_more_sketches", [])):
        ctx.copied_sketches[drawn["id"]] = relative
    return row


def _carried_note(ctx, step, what, component):
    ctx.warn(f"Info: {step}: its {what} stands in component {component}; it is exported here with the step")


def input_sketch(feature, raw, sketch, sid, step, what, ctx, read_only, suppressed):
    """The row to add for a profile or path sketch of an extrude, revolve, or sweep that has no
    earlier row, or None. A sketch of another component is moved into the feature's component.
    Raises Unsupported when the placements don't prove where it lies there.

    `raw` is the profile or curve as the feature gives it, and the marker is just before the feature.
    """
    found = ctx.resolve(ctx.sketch_ids, sketch)
    if found is not None and found not in ctx.copied_sketches:
        return None
    ctx.checked_sketches.add(found or sid)
    candidates = []
    def choose(matrices, why):
        if (suppressed or found is not None or getattr(ctx, "placement_ways", None)
                or not _tries(ctx, step, why)):
            raise Unsupported(why)
        candidates.extend(matrices)
        return matrices[0]
    carried = _from_other_component(raw, getattr(ctx, "home", None) or feature, not read_only, what,
                                    choose=choose)

    relative, component = carried if carried else (None, None)
    if relative and suppressed:
        raise Unsupported(f"{what}: it is in another component ({component}) and the step is suppressed, "
                          "so the placements at this step can't be read")
    if found is not None:
        # One row has one plane, so every step that uses it has to see the sketch in the same place.
        before = ctx.copied_sketches[found]
        if any(abs(a - b) > 1e-9 for a, b in zip(before or _IDENTITY, relative or _IDENTITY)):
            owner = getattr(_owner_component(native(raw)), "name", "unnamed")
            why = (f"{what}: it is in another component ({owner}) and doesn't stand where it "
                   "did for the earlier step that uses it")
            if suppressed or read_only or not _tries(ctx, step, why):
                raise Unsupported(why)
        else:
            return None
    row = _copy_sketch(sketch, sid, ctx, relative)
    if found is not None:
        number = 2
        names = {entry.get("name") for entry in ctx.sketch_entries.values()}
        while f"{sketch.name} ({number})" in names:
            number += 1
        row["name"] = f"{sketch.name} ({number})"
        ctx.checked_sketches.add(sid)
    if candidates:
        from .assembly import compose
        from .joints import inverse
        # Convert source placements to relative placements with the same destination frame.
        destination = compose(relative or _IDENTITY, inverse(candidates[0]))
        own_plane = _move_plane(row["plane"], inverse(relative or _IDENTITY))
        alternatives = []
        for index, matrix in enumerate(candidates[1:], 1):
            other = copy.deepcopy(row)
            other["id"] = sid + "_place" + str(index)
            other["name"] = row["name"] + "_place" + str(index)
            formulas.fix_plane(other, _move_plane(own_plane, compose(destination, matrix)))
            alternatives.append(other)
        ctx.placement_ways = (sid, alternatives)

    if _owner_component(native(raw)) is not None:
        source = _copy_source(raw)
        if component_key(source.parentComponent) != component_key(getattr(feature, "parentComponent", None)):
            for drawn in (row, *row.get("_more_sketches", [])):
                ctx.copied_sources[drawn["id"]] = source
    if relative:
        _carried_note(ctx, step, f"sketch {row['name']}", component)
    return row


class _MovedProfile:
    """A profile whose sketch row was moved into the feature's component: the same regions, with
    the sketch's frame as it lies there. Every reader of the frame has to get it from this."""

    assemblyContext = None

    def __init__(self, profile, relative, component, home_at=None, borrowed=False):
        from types import SimpleNamespace
        # A step another component lends to this part can give the profile where an occurrence
        # puts it; `relative` starts from the sketch's own component.
        sketch = native(profile.parentSketch) if borrowed else profile.parentSketch
        self.home_at = home_at
        origin, x, y, z = sketch.transform.getAsCoordinateSystem()
        from .joints import turned
        vector = lambda v: SimpleNamespace(x=v[0], y=v[1], z=v[2])
        frame = (vector([v / units.CM_TO_MM for v in _carried_point(relative, units.point3_mm(origin))]),
                 *(vector(turned(relative, units.vector3(axis))) for axis in (x, y, z)))
        self._profile = profile
        self.source = str(getattr(profile.parentSketch.parentComponent, "name", "unnamed"))
        self.parentSketch = SimpleNamespace(
            parentComponent=component,
            transform=SimpleNamespace(getAsCoordinateSystem=lambda: frame))

    def __getattr__(self, name):
        return getattr(self._profile, name)


class _MovedFace(_MovedProfile):
    """A flat profile face of another component, with its plane as it lies in the step's component."""

    def __init__(self, face, relative, component):
        self._profile = face
        self.home_at = None
        self.source = str(getattr(_owner_component(face), "name", "unnamed"))
        self.geometry = _plane_there(relative, face.geometry)
        self.body = SimpleNamespace(parentComponent=component)
        self._relative = relative

    @property
    def centroid(self):
        return _xyz_there(self._relative, self._profile.centroid)


def _moved_by(sketch_id, ctx):
    """How the sketch row of this id was moved into the feature's component, or None."""
    return getattr(ctx, "copied_sketches", {}).get(sketch_id)


def _in_feature_space(profile, feature, ctx):
    sketch = getattr(profile, "parentSketch", None)
    if sketch is None:
        return profile
    relative = _moved_by(ctx.resolve(ctx.sketch_ids, sketch), ctx)
    home = getattr(ctx, "home", None)
    if home is not None:
        # Even a sketch that isn't moved now stands for this part, which the targets are read for.
        moved = _MovedProfile(profile, relative or _IDENTITY, home.parentComponent, home.home_at, True)
        moved.timeline_placement = getattr(home, "timeline_placement", False)
        return moved
    return profile if relative is None else _MovedProfile(profile, relative, feature.parentComponent)


def _finish_borrowed(entry, ctx, finished):
    """Finish an occurrence reading with the same measured extrude checks as its first reading."""
    from . import extrude_ends, extrude_taper, object_end, thin_walls, through_side
    proof = entry.pop("_object_end", None)
    if proof:
        object_end.fill(finished(), entry, proof)
    frame, last = entry.pop("_ends_on_model", None), entry.pop("_last_faces", None)
    if frame:
        fill_through_all_end(finished(), entry, frame, last)
    either = entry.pop("_either_way", None)
    if either:
        extrude_ends.settle_way(finished(), entry, either)
    sided = entry.pop("_through_side", None)
    if sided:
        through_side.settle(finished(), entry, sided, ctx)
    started = entry.pop("_through_start", None)
    if started:
        through_side.settle_start(finished(), entry, started, ctx)
    heights = entry.pop("_end_heights", None)
    if heights:
        extrude_ends.check_heights(finished(), heights)
    if "_thin_wall" in entry:
        thin_walls.settle(finished(), entry, entry.pop("_thin_wall"), ctx)
    leaning = entry.pop("_walls", None)
    if leaning:
        return extrude_taper.settle(finished(), entry, leaning, ctx.sketch_entries[entry["sketch"]]["plane"])
    return None


def borrowed_ways(read, tid, name, entry, ctx):
    """Read the other receiving occurrences afresh, including their sketches and extrude ends.
    Each reading has its own reference maps so later steps keep the first reading's references."""
    homes = getattr(getattr(ctx, "home", None), "other_homes", [])
    if not ctx.trying or getattr(ctx, "read_only", False) or entry.get("suppressed"):
        return
    for index, home in enumerate(homes, 2):
        other = copy.copy(ctx)
        for key, value in vars(ctx).items():
            if isinstance(value, (dict, list, set)):
                setattr(other, key, value.copy())
        other.home, other.placement_ways = home, None
        rows = []
        try:
            from . import surfaces
            feature = read(True)
            other.cut_bodies = other.starts.changed_bodies() or None
            for raw, sketch in surfaces.profile_sketches(feature.profile):
                sid = f"{tid}_occurrence{index}_profile"
                found = other.resolve(other.sketch_ids, sketch)
                other.sketch_ids = {key: value for key, value in other.sketch_ids.items() if value != found}
                row = input_sketch(feature, raw, sketch, sid, name, "profile sketch", other, False, False)
                if row:
                    rows.extend([row, *row.pop("_more_sketches", [])])
                    other.sketch_entries.update((drawn["id"], drawn) for drawn in rows)
            made = extract_extrude(feature, tid, name, False, other)
            snapshot = _finish_borrowed(made, other, lambda: read(False))
            if snapshot:
                rows = [row for row in rows if row["id"] != snapshot["id"]]
                rows.append(snapshot)
            more = made.pop("_more_steps", [])
            if any(key.startswith("_") for key in made):
                continue  # an unknown geometry check cannot be left unfinished
            if other.cut_bodies:
                made["targets"] = [str(body.name) for body in other.cut_bodies]
            from .start_shape import _replace_inputs
            _replace_inputs(made, other.starts.body_aliases)
        except (Unsupported, AttributeError, RuntimeError, TypeError, ValueError):
            continue
        rows.extend([made, *more])
        entry.setdefault("other_ways", []).append({"if_shape_differs": True, "steps": rows})


def _outward_offset(definition, profile, target, point, way, relative=None):
    """The definition's offset in mm along the extrude (`way` is 1 along the profile's normal, or -1).

    Fusion measures it outward from the target: along the normal of a face, or of a construction
    plane. So the same value makes an extrude longer or shorter, depending on the side it comes from.
    """
    offset = units.cm_to_mm(param_value(getattr(definition, "offset", None), 0.0))
    if not offset:
        return 0.0
    if type_name(target) == "BRepFace":
        try:
            ok, outward = target.evaluator.getNormalAtPoint(point)
        except (AttributeError, RuntimeError):
            ok = False
        if not ok:
            if relative:
                raise Unsupported("to-entity offset: Fusion doesn't show which side of the target face is outside")
            from .extrude_ends import outward_along
            return offset * outward_along(target, point, way,
                                          geometry.normalize(units.vector3(_profile_frame(profile)[3])))
    else:
        outward = target.geometry.normal
    outward = units.vector3(outward)
    if relative:
        from .joints import turned
        outward = turned(relative, outward)
    along = way * geometry.dot(outward, geometry.normalize(units.vector3(_profile_frame(profile)[3])))
    if abs(along) < 1e-9:
        raise Unsupported("to-entity offset: the target runs along the extrude")
    return offset if along > 0 else -offset


def _object_extent(definition, profile, point, face, way):
    result = {"type": "to_entity", "point_mm": units.point3_mm(point),
              "extend_to_face": bool(getattr(definition, "isExtended", False))}
    # SolidCraft's offset is along the extrude, as in To Object.
    offset = _outward_offset(definition, profile, face, point, way)
    if offset:
        result["to_offset"] = offset
    return result


def _body_extent(definition, body, profile, start_offset, direction):
    return _object_extent(definition, profile, *_target_hit(body, body, profile, start_offset, direction,
                                                             _has_offset(definition)))


def _extrude_to_entity(definition, profile, start_offset, direction=None, rolled=True):
    # Resolving entity can fail in Fusion's internal targets.size() validation.
    target = raw = None
    for attribute in ("entity", "toEntity"):
        try:
            raw = getattr(definition, attribute, None)
            target = native(raw)
        except RuntimeError:
            continue
        if target is not None:
            break
    if target is None:
        raise TargetGone("extrude up to an object: Fusion does not give the object it ends at")
    try:
        if type_name(target) == "BRepBody":
            return _body_extent(definition, target, profile, start_offset, direction)
        # A sketch point's geometry is in the axes of its sketch.
        plane = getattr(target, "worldGeometry" if type_name(target) == "SketchPoint" else "geometry", None)
        if type_name(target) == "BRepFace" and not (hasattr(plane, "normal") and hasattr(plane, "origin")):
            return _face_extent(definition, target, profile, start_offset, direction)
        carried = _from_other_component(raw, profile, rolled, "to-entity extrude",
                                        strict=isinstance(profile, _MovedProfile))
        if carried:
            return _carried_extent(definition, target, plane, profile, start_offset, *carried)
        if plane is None or not hasattr(plane, "normal") or not hasattr(plane, "origin"):
            if _has_offset(definition):
                if type_name(target) in ("BRepVertex", "ConstructionPoint", "SketchPoint"):
                    raise TargetGone(POINT_OFFSET)
                raise Unsupported("end at an object with an offset: SolidCraft can't end a step at a distance from this kind of face")
            point = getattr(target, "pointOnFace", None)
            if point is None:
                point = plane
            if point is None or not hasattr(point, "x"):
                raise Unsupported("extrude up to an object: this kind of object can't end it; "
                                  "pick a face, a body, a vertex, or a plane")
            return {"type": "to_entity", "point_mm": units.point3_mm(point),
                    "extend_to_face": bool(getattr(definition, "isExtended", False))}
        origin, _x, _y, normal = _profile_frame(profile)
        n = geometry.normalize(units.vector3(normal))
        pn = geometry.normalize(units.vector3(plane.normal))
        if abs(abs(geometry.dot(n, pn)) - 1.0) > 1e-8:
            if type_name(target) != "BRepFace":
                raise Unsupported("extrude up to an object: a slanted target must be a face of a body")
            return _face_extent(definition, target, profile, start_offset, direction)
        delta = [a-b for a, b in zip(units.point3_mm(plane.origin), units.point3_mm(origin))]
        distance = geometry.dot(delta, n) - start_offset
        way = 1 if distance >= 0 else -1
        distance += way * _outward_offset(definition, profile, target,
                                          getattr(target, "pointOnFace", None), way)
        return geometry.extrude_extent("one_side", distance)
    except RuntimeError:
        raise Unsupported("extrude up to an object: Fusion does not give the shape of the object it ends at or the offset from it") from None


def _carried_extent(definition, target, plane, profile, start_offset, relative, component):
    """An extrude to a flat face, a construction plane, or a vertex of another component."""
    lead = f"to-entity extrude: it is in another component ({component}) and "
    if hasattr(plane, "normal") and hasattr(plane, "origin"):
        distance = _carried_distance(profile, plane, relative, lead + "isn't parallel to the sketch")
        distance -= start_offset
        way = 1 if distance >= 0 else -1
        distance += way * _outward_offset(definition, profile, target,
                                          getattr(target, "pointOnFace", None), way, relative)
        return geometry.extrude_extent("one_side", distance)
    if type_name(target) != "BRepVertex" or not hasattr(plane, "x"):
        raise Unsupported(lead + "only a flat face, a construction plane, or a vertex can be carried over")
    if _has_offset(definition):
        raise TargetGone(POINT_OFFSET)
    return {"type": "to_entity", "point_mm": _carried_point(relative, units.point3_mm(plane)),
            "extend_to_face": bool(getattr(definition, "isExtended", False))}


def _carried_distance(profile, plane, relative, not_parallel):
    """How far along the profile's normal another component's plane lies, in mm."""
    from .joints import turned
    origin, _x, _y, normal = _profile_frame(profile)
    n = geometry.normalize(units.vector3(normal))
    pn = geometry.normalize(turned(relative, units.vector3(plane.normal)))
    if abs(abs(geometry.dot(n, pn)) - 1.0) > 1e-8:
        raise Unsupported(not_parallel)
    point = _carried_point(relative, units.point3_mm(plane.origin))
    distance = geometry.dot([a-b for a, b in zip(point, units.point3_mm(origin))], n)
    return distance


def _revolve_target_move(definition, feature, ctx, strict):
    """How to move a revolve's target into the feature's component, where a carried sketch is."""
    try:
        raw = getattr(definition, "entity", None)
        if raw is None:
            raw = getattr(definition, "toEntity", None)
    except RuntimeError:
        return None  # the target reader says so
    if raw is None:
        return None
    if strict:  # the profile was moved over, so a target that doesn't say where it is can't stay
        carried = _from_other_component(raw, feature, not getattr(ctx, "read_only", False),
                                        "revolve target", strict=True)
        return carried[0] if carried else None
    return _reference(raw, feature, ctx, "revolve target")


def _revolve_target_point(definition, relative=None):
    """Read point targets without substituting a plane's arbitrary origin."""
    extent = type_name(definition)
    try:
        target = native(getattr(definition, "entity", None))
        if target is None:
            target = native(getattr(definition, "toEntity", None))
    except RuntimeError:
        raise Unsupported(f"revolve end {extent}: Fusion does not give the object it ends at just before the step") from None
    kind = type_name(target) or ("missing target" if target is None else "unknown target kind")
    prefix = f"revolve extent {extent}: target {kind}"
    try:
        point = _target_point(definition)
        return _carried_point(relative, point) if relative else point
    except RuntimeError:
        raise Unsupported(prefix + ": Fusion does not give its shape just before the step") from None
    except Unsupported as exc:
        if "offset" in str(exc):
            raise Unsupported(prefix + ": " + str(exc)) from None
        raise Unsupported(
            prefix + ": Fusion gives no point on the face or plane it ends at. A plane must pass through the revolve axis"
        ) from None


def _revolve_plane_angle(definition, sketch, refs, axis_model, relative=None):
    """Solve n·(a + R(axis, theta)(p-a) - origin) = 0 exactly.

    Linear profile boundaries attain extrema at vertices. Only a unique
    contact angle is accepted; curved boundaries need a separate solver.
    """
    target = native(getattr(definition, "entity", None) or getattr(definition, "toEntity", None))
    if type_name(target) != "ConstructionPlane":
        return None
    prefix = "revolve target ConstructionPlane: "
    def refuse(reason):
        raise Unsupported(prefix + reason)
    try:
        plane = target.geometry
        origin = units.point3_mm(plane.origin)
        normal = geometry.normalize(units.vector3(plane.normal))
    except (AttributeError, RuntimeError, ValueError):
        refuse("Fusion does not give the plane it ends at")
    if relative:
        from .joints import turned
        origin, normal = _carried_point(relative, origin), turned(relative, normal)
    if abs(param_value(getattr(definition, "offset", None), 0.0)) > 1e-12:
        refuse("offset termination is unsupported")
    if getattr(definition, "matchShape", False):
        refuse("ending at an object with Match Shape is not supported")
    lines = {line["id"]: line for line in sketch["lines"]}
    axis = lines[axis_model["entity"]]
    frame = sketch["plane"]
    def world(p):
        return [frame["origin"][i] + p[0]*frame["x_dir"][i] + p[1]*frame["y_dir"][i] for i in range(3)]
    dot = lambda a, b: sum(x*y for x, y in zip(a, b))
    sub = lambda a, b: [x-y for x, y in zip(a, b)]
    a = world(axis["start"])
    direction = geometry.normalize(sub(world(axis["end"]), a))
    distance = dot(normal, sub(a, origin))
    if abs(dot(normal, direction)) < 1e-9 and abs(distance) < 1e-7:
        refuse("target plane contains the axis")
    roots = []
    initial = []
    for ref in refs:
        for loop in ref["loops"]:
            for cid in loop["curves"]:
                if cid not in lines:
                    refuse("curved profile requires an exact plane-contact solver")
                for endpoint in ("start", "end"):
                    v = sub(world(lines[cid][endpoint]), a)
                    axial = dot(v, direction)
                    radial = [v[i]-axial*direction[i] for i in range(3)]
                    cross = [direction[1]*radial[2]-direction[2]*radial[1],
                             direction[2]*radial[0]-direction[0]*radial[2],
                             direction[0]*radial[1]-direction[1]*radial[0]]
                    c = distance + axial*dot(normal, direction)
                    x, y = dot(normal, radial), dot(normal, cross)
                    initial.append(c+x)
                    radius = math.hypot(x, y)
                    if radius < 1e-10:
                        if abs(c) < 1e-7:
                            refuse("profile touches the plane at every angle")
                        continue
                    ratio = -c/radius
                    if abs(ratio) > 1+1e-10:
                        continue
                    phase = math.atan2(y, x)
                    delta = math.acos(max(-1, min(1, ratio)))
                    for root in (phase+delta, phase-delta):
                        angle = math.degrees(root) % 360
                        if not any(abs(angle-other) < 1e-7 for other in roots):
                            roots.append(angle)
    if initial and min(initial) <= 1e-7 and max(initial) >= -1e-7:
        refuse("profile already intersects the target plane")
    if not roots:
        refuse("target plane is never reached by the swept profile")
    if len(roots) != 1:
        refuse("profile meets the target plane at multiple ambiguous angles")
    return roots[0]


def _line_under(piece, sketch, eid, ctx):
    """The id of the sketch line that a straight piece of a profile lies on.

    Where separate sketch lines run along one straight line, Fusion names the first of them for
    every piece. The ends of the piece say which one it is; `eid` stays when they don't.
    """
    def ends(line):
        if type_name(line) != "Line3D":
            return None
        return [(p.x, p.y) for p in (line.startPoint, line.endPoint)]

    def covers(line, piece):
        (ax, ay), (bx, by) = line
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        near = 1e-6  # cm
        return length > near and all(
            abs((x - ax) * dy - (y - ay) * dx) <= near * length
            and -near * length <= (x - ax) * dx + (y - ay) * dy <= length * (length + near)
            for x, y in piece)

    try:
        wanted = ends(piece.geometry)
        named = ends(piece.sketchEntity.geometry)
        if not wanted or not named or covers(named, wanted):
            return eid
        found = {ctx.resolve(ctx.entity_ids, line) for line in items(sketch.sketchCurves.sketchLines)
                 if not getattr(line, "isConstruction", False) and covers(ends(line.geometry), wanted)}
    except Exception:  # Not every evaluated piece has ends; its name still counts.
        return eid
    found.discard(None)
    return found.pop() if len(found) == 1 else eid


def _curve_id(piece, sketch, ctx):
    """The exported id of the sketch curve a piece of a profile lies on, or None."""
    eid = ctx.resolve(ctx.entity_ids, piece.sketchEntity)
    if eid is None:
        eid = ctx.entity_ids.get(token(getattr(piece.sketchEntity, "nativeObject", None)))
    if eid is None:
        return None
    eid = _line_under(piece, sketch, eid, ctx)
    return _curve_under(piece, sketch, eid, ctx)


def _rows(sketch, ctx):
    """A sketch's exported curves by id: those that can bound a region, with their kinds, and the
    ids of the construction curves, which can't."""
    sid = None if sketch is None else ctx.resolve(ctx.sketch_ids, sketch)
    entry = ctx.sketch_entries.get(sid)
    if entry is None:
        return {}, set()
    found = ctx.curve_rows.get(sid)
    if found is None or found[0] is not entry:
        every = [(kind, row) for kind in ("lines", "arcs", "circles", "splines") for row in entry.get(kind, [])]
        found = ctx.curve_rows[sid] = (
            entry, {row["id"]: (kind, row) for kind, row in every if not row.get("construction")},
            {row["id"] for _kind, row in every if row.get("construction")})
    return found[1], found[2]


def _holds_points(row, points):
    from .text import _on_curve
    return all(_on_curve(point, *row) for point in points)


def _curve_under(piece, sketch, eid, ctx):
    """The id of the exported curve that the piece really lies on.

    Where curves run along one another, Fusion can name one that doesn't reach the piece, or a
    construction curve, and the list would be without the one that does bound the region. `eid`
    stays when it holds the piece, or when no curve does.
    """
    rows, built = _rows(sketch, ctx)
    if eid not in rows and eid not in built:
        return eid
    points = outline_check.piece_points(piece)
    if not points:
        return eid
    if eid in rows and _holds_points(rows[eid], points):
        # Fusion can name the arc for the straight piece of a line that lies on it. SolidCraft
        # then bounds the region by that line, unless the line is shorter than a corner is wide.
        if (rows[eid][0] == "lines" or type_name(getattr(piece, "geometry", None)) != "Line3D"
                or math.dist(points[0], points[1]) <= outline_check.JOIN_MM):
            return eid
        rows = {other: row for other, row in rows.items() if row[0] == "lines"}
    return next((other for other, row in rows.items() if _holds_points(row, points)), eid)


def _lines_along(piece, sketch, ctx):
    """The ids of the exported lines that hold a straight piece together, one after another. Fusion can
    give two lines that continue each other as one piece of an outline. None when one is missing, or
    when two run along each other, so that either could bound the region."""
    points = outline_check.piece_points(piece)
    if type_name(getattr(piece, "geometry", None)) != "Line3D" or len(points) < 2:
        return None
    (ax, ay), (bx, by) = points[0][:2], points[1][:2]
    length, near = math.dist((ax, ay), (bx, by)), outline_check.JOIN_MM
    if length <= near:
        return None
    dx, dy = (bx - ax) / length, (by - ay) / length
    found = []
    for eid, (kind, row) in _rows(sketch, ctx)[0].items():
        if kind != "lines":
            continue
        ends = [(x - ax, y - ay) for x, y in (row["start"], row["end"])]
        if any(abs(x * dy - y * dx) > near for x, y in ends):
            continue
        low, high = sorted(x * dx + y * dy for x, y in ends)
        if min(high, length) - max(low, 0) > near:
            found.append((low, high, eid))
    found.sort()
    if len(found) < 2 or found[0][0] > near or found[-1][1] < length - near:
        return None
    if any(abs(other[0] - one[1]) > near for one, other in zip(found, found[1:])):
        return None
    return [eid for _low, _high, eid in found]


def _missing_curve(piece, sketch, eid, ctx):
    """What to say when the curve written for a piece can't bound the region there, else None."""
    rows, built = _rows(sketch, ctx)
    if eid not in rows and eid not in built:
        return None
    points = outline_check.piece_points(piece)
    if eid in rows and (not points or _holds_points(rows[eid], points)):
        return None
    ends = " to ".join(f"({x:.6g}, {y:.6g})" for x, y in points[:2])
    where = f" from {ends} mm" if ends else ""
    return (f"sketch {getattr(sketch, 'name', '')}: the piece of a region's outline{where} lies on none of the curves "
            "that are exported to bound it, so the curve list would be incomplete")


def _doubled_lines(sketch, ctx):
    """The ids of the sketch lines that run along one another for part of their length.

    SolidCraft may then name a piece of a region's boundary after the other line.
    """
    try:
        lines = []
        for line in items(sketch.sketchCurves.sketchLines):
            if getattr(line, "isConstruction", False):
                continue
            a, b = line.geometry.startPoint, line.geometry.endPoint
            lines.append((ctx.resolve(ctx.entity_ids, line), a.x, a.y, b.x, b.y))
    except Exception:  # Without the lines' ends, the curve names stand as they are.
        return set()
    near = 1e-6  # cm
    found = set()
    for i, (first, ax, ay, bx, by) in enumerate(lines):
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        if length <= near:
            continue
        for second, cx, cy, ex, ey in lines[i + 1:]:
            ends = ((cx - ax, cy - ay), (ex - ax, ey - ay))
            if any(abs(x * dy - y * dx) > near * length for x, y in ends):
                continue
            low, high = sorted((x * dx + y * dy) / length for x, y in ends)
            if min(high, length) - max(low, 0) > near:
                found.update((first, second))
    found.discard(None)
    return found


def _runs_along(profile, sketch, ctx):
    """Whether another curve of the sketch runs within tolerance along a side of the region, such
    as a short leftover line whose ends are both on an arc.

    SolidCraft can then take that curve into the region's outline, or cut the side where it ends.
    """
    from .text import _samples
    rows, _built = _rows(sketch, ctx)
    if not rows:
        return False
    try:
        sides = [(outline_check.piece_points(piece), _curve_id(piece, sketch, ctx))
                 for loop in items(profile.profileLoops) for piece in items(loop.profileCurves)]
    except Exception:  # _profile_refs has said what it couldn't read.
        return False
    middles = {}
    for other, (kind, row) in rows.items():
        samples = _samples(kind, row)
        middle = ([(a + b) / 2 for a, b in zip(*samples)] if len(samples) == 2 else samples[len(samples) // 2])
        middles[other] = (samples[0], middle, samples[-1])
    tried = set()
    for points, eid in sides:
        # Both ends alone don't tell an arc from its chord.
        if len(points) < 3:
            continue
        for other, row in rows.items():
            if other == eid:
                continue
            if _holds_points(row, points):
                return True  # it is drawn under the side
            if eid in rows and (eid, other) not in tried:
                tried.add((eid, other))
                if _holds_points(rows[eid], middles[other]):
                    return True  # it lies on the side's curve
    return False


def _pick_shared_outlines(profiles, refs, sketch, ctx):
    """State `pick_point` for each region that its curves don't name for certain: another region of
    its sketch has the same outer curves, or another curve runs along one of its sides.

    SolidCraft has to pick such a region by a point inside. The same goes for a region that lists a
    spline or an ellipse once for each of its pieces: SolidCraft wants as many as it cuts the curve
    into itself, which can differ. Without a point, such a curve is listed once.
    """
    try:
        outlines = [frozenset(_curve_id(piece, sketch, ctx) for loop in items(region.profileLoops)
                              if loop.isOuter for piece in items(loop.profileCurves))
                    for region in items(sketch.profiles)]
    except Exception:  # The regions of a sketch can't always be listed.
        outlines = []
    doubled = _doubled_lines(sketch, ctx)
    entry = ctx.sketch_entries.get(ctx.resolve(ctx.sketch_ids, sketch) if sketch is not None else None, {})
    plain = {row["id"] for kind in ("lines", "arcs", "circles") for row in entry.get(kind, [])}
    for profile, ref in zip(profiles, refs):
        pieces = [cid for loop in ref["loops"] for cid in loop["curves"]]
        cut = {cid for cid in pieces if entry and cid not in plain and pieces.count(cid) > 1}
        outer = frozenset(cid for loop in ref["loops"] if loop["outer"] for cid in loop["curves"])
        along = _runs_along(profile, sketch, ctx)
        if outlines.count(outer) < 2 and not along and not cut and doubled.isdisjoint(pieces):
            continue
        point = ref.get("point")
        if point is None:
            try:
                inside = _interior_point(profile)
            except Exception:  # Curve evaluators are optional, as for the centroid above.
                inside, along = None, False
            point = inside and [units.cm_to_mm(value) for value in inside]
        if point:
            ref["pick_point"] = point
            continue
        if along:
            ctx.warn(f"sketch {getattr(sketch, 'name', '')}: a curve runs along a side of a region, and no "
                     "point inside the region was found to pick it by, so SolidCraft may take another outline")
        for loop in ref["loops"] if cut else ():
            curves = loop["curves"]
            loop["curves"] = [cid for i, cid in enumerate(curves) if cid not in cut or cid not in curves[:i]]


def _interior_point(profile):
    """Keep a safe existing fallback, otherwise search all trimmed loops."""
    try:
        preferred = _legacy_interior_point(profile)
    except Exception:
        preferred = None
    point, narrow = profile_point.choose(profile, preferred)
    return preferred if narrow else point


def _legacy_interior_point(profile):
    """A point well inside the material of a region, in sketch centimeters, or None.

    Horizontal lines cross the sampled outer and inner loops, and the middle of the stretch of
    material that is farthest from every boundary is taken. It must be farther from them than
    the sampling can be wrong, so that it can't lie in a neighboring region or a hole.
    """
    margin, joined = 1e-3, 1e-5  # cm
    segments, joints = [], []
    for loop in items(profile.profileLoops):
        ends = []
        for curve in items(loop.profileCurves):
            evaluator = curve.geometry.evaluator
            ok, low, high = evaluator.getParameterExtents()
            if not ok:
                return None
            ok, points = evaluator.getStrokes(low, high, margin / 10)
            if not ok or len(points) < 2:
                return None
            points = [(p.x, p.y) for p in points]
            segments.extend(zip(points, points[1:]))
            ends += [points[0], points[-1]]
        # Every end has to meet another one, or the loop is open and inside means nothing.
        for i, (x, y) in enumerate(ends):
            if not any(i != j and math.hypot(x - u, y - v) <= joined for j, (u, v) in enumerate(ends)):
                return None
        joints += ends
    if not segments:
        return None

    def clearance(x, y):
        nearest = math.inf
        for (ax, ay), (bx, by) in segments:
            dx, dy = bx - ax, by - ay
            length2 = dx * dx + dy * dy
            t = max(0, min(1, ((x - ax) * dx + (y - ay) * dy) / length2)) if length2 else 0
            nearest = min(nearest, math.hypot(x - ax - t * dx, y - ay - t * dy))
        return nearest

    heights = [p[1] for segment in segments for p in segment]
    bottom, top = min(heights), max(heights)
    best, found = margin, None
    for step in range(1, 32):
        y = bottom + (top - bottom) * step / 32
        if any(abs(y - v) <= 2 * joined for _u, v in joints):
            continue
        crossings = sorted((bx - ax) * (y - ay) / (by - ay) + ax
                           for (ax, ay), (bx, by) in segments if (ay > y) != (by > y))
        if len(crossings) % 2:
            continue
        for left, right in zip(crossings[::2], crossings[1::2]):
            x = (left + right) / 2
            if (right - left) / 2 > best:
                room = clearance(x, y)
                if room > best:
                    best, found = room, [x, y]
    return found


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
        loops, chains = [], []
        sketch_name = str(getattr(parent, "name", "") or ctx.sketch_entries.get(sid, {}).get("name", sid))
        found = items(prof.profileLoops)
        if not found:
            raise Unsupported(f"sketch {sketch_name}: Fusion lists no outline for a region")
        listed = [(bool(loop.isOuter), items(loop.profileCurves)) for loop in found]
        cleared = None
        if all(pieces for _outer, pieces in listed) and any(
                outline_check.check_loop(pieces, sketch_name)[0] for _outer, pieces in listed):
            cleared = outline_check.untangle(prof, listed)
        for outer, pieces in cleared or listed:
            curves = []
            if not pieces:
                raise Unsupported(f"sketch {sketch_name}: Fusion lists no curves for an outline of a region")
            for pc in pieces:
                try:
                    eid = _curve_id(pc, parent, ctx)
                except (AttributeError, RuntimeError, TypeError, ValueError):
                    raise Unsupported(f"sketch {sketch_name}: Fusion doesn't say which curve bounds "
                                      "a part of a region") from None
                if eid is None:
                    curve = pc.sketchEntity
                    kind = type_name(curve) or "Unknown"
                    label = str(getattr(curve, "name", "") or kind)
                    why = ctx.resolve(ctx.curve_refusals, curve)
                    raise Unsupported(
                        f"profile curve {label} ({kind}): no exact SolidCraft sketch translation is available"
                        + (f"; {why}" if why else ""))
                missing = _missing_curve(pc, parent, eid, ctx)
                several = _lines_along(pc, parent, ctx) if missing else None
                if missing and not several:
                    raise Unsupported(missing)
                curves += several or [eid]
            open_loop, chain, note = outline_check.check_loop(pieces, sketch_name)
            if open_loop:
                raise Unsupported(open_loop)
            if note:
                ctx.warn(note)
            chains.append((outer, chain))
            loops.append({"outer": outer, "curves": curves})
        wrong_area = outline_check.check_area(prof, chains, sketch_name)
        if wrong_area:
            raise Unsupported(wrong_area)
        ref = {"loops": loops}
        if cleared:
            # The line inside the region stays in the sketch, so only a point names the region.
            inside = _interior_point(SimpleNamespace(profileLoops=[
                SimpleNamespace(profileCurves=pieces) for _outer, pieces in cleared]))
            if inside is None:
                raise Unsupported(f"sketch {sketch_name}: a line ends inside a region, and no point proves "
                                  "which region it is")
            ref["pick_point"] = [units.cm_to_mm(value) for value in inside]
            ctx.warn(f"Info: sketch {sketch_name}: a line that ends inside a region isn't part of its outline")
        # A centroid is an exact region pick only when it is inside that profile.
        # Fusion provides the centroid in sketch coordinates. Keep loop picks for
        # holes and other regions whose centroid can lie outside the material.
        if len(loops) == 1 and not cleared:
            try:
                if _centroid_inside(prof):
                    center = prof.areaProperties().centroid
                    ref["point"] = [units.cm_to_mm(center.x), units.cm_to_mm(center.y)]
            except Exception:
                # Area properties and curve evaluators are optional. The exact
                # loop references above already identify the region, including
                # while Fusion cannot evaluate a rolled-back profile.
                pass
        # Keep a safe centroid byte for byte; otherwise search all trimmed loops.
        # Regions with holes keep their existing loop selection unless a point is required.
        preferred = ref.get("point")
        preferred = [value / 10 for value in preferred] if preferred else None
        inside, narrow = profile_point.choose(prof, preferred)
        if narrow:
            ctx.warn(f"sketch {sketch_name}: no point at least 0.001 mm from the region's border was found, "
                     "so its existing profile selection is kept")
        elif inside is not None and inside is not preferred and len(loops) == 1 and not cleared:
            ref["point"] = [units.cm_to_mm(value) for value in inside]
        refs.append(ref)
    _pick_shared_outlines(profiles, refs, getattr(profiles[0], "parentSketch", None), ctx)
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


def _profile_contains(profile, center):
    """Even-odd containment over all loops, excluding their sampled boundary."""
    inside = False
    for loop in items(profile.profileLoops):
        result = _loop_contains(loop, center)
        if result is None:
            return False
        if result:
            inside = not inside
    return inside


def _loop_contains(loop, center):
    polygon = []
    for curve in items(loop.profileCurves):
        evaluator = curve.geometry.evaluator
        ok, low, high = evaluator.getParameterExtents()
        if not ok:
            return None
        ok, points = evaluator.getStrokes(low, high, 1e-6)
        if not ok or len(points) < 2:
            return None
        if polygon:
            distance = lambda p: (p.x-polygon[-1].x)**2 + (p.y-polygon[-1].y)**2
            if distance(points[-1]) < distance(points[0]):
                points = list(reversed(points))
        polygon.extend(points)
    inside = False
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        dx, dy = b.x-a.x, b.y-a.y
        length2 = dx*dx + dy*dy
        if length2 > 0:
            t = max(0, min(1, ((center.x-a.x)*dx + (center.y-a.y)*dy)/length2))
            if (center.x-a.x-t*dx)**2 + (center.y-a.y-t*dy)**2 <= 1e-12:
                return None
        if (a.y > center.y) != (b.y > center.y):
            if center.x < (b.x-a.x)*(center.y-a.y)/(b.y-a.y)+a.x:
                inside = not inside
    return inside


def _dist_mm(defn):
    return units.cm_to_mm(param_value(defn.distance))


def _body_name(feature):
    bodies = items(getattr(feature, "bodies", None))
    if len(bodies) == 1 and int(feature.operation) in (3, 4):
        name = getattr(bodies[0], "name", None)
        if not name:
            raise Unsupported("Fusion doesn't give the name of the new body")
        return str(name)
    return None


def _profile_frame(profile):
    if type_name(profile) != "BRepFace":
        return profile.parentSketch.transform.getAsCoordinateSystem()
    from types import SimpleNamespace
    from .wire import cross
    plane = profile.geometry
    if type_name(plane) != "Plane":
        raise Unsupported("a profile face is curved")
    n = geometry.normalize(units.vector3(plane.normal))
    if getattr(profile, "isParamReversed", False):
        n = [-v for v in n]
    x = geometry.normalize(cross([1, 0, 0] if abs(n[0]) < .9 else [0, 1, 0], n))
    y = cross(n, x)
    vector = lambda v: SimpleNamespace(x=v[0], y=v[1], z=v[2])
    return plane.origin, vector(x), vector(y), vector(n)


# Fusion takes two points this close for one, so a boundary this near a flat face lies in it.
_FUSION_POINT_MM = 1e-5


def _edge_accuracy(edge):
    """How far in mm an edge may lie from the faces it bounds. Fusion states that for an edge that
    joins its faces less closely than its own accuracy. More than the export's accuracy isn't taken."""
    try:
        if getattr(edge, "isTolerant", False) is True:
            stated = units.cm_to_mm(float(edge.tolerance))
            if math.isfinite(stated):
                return min(max(stated, _FUSION_POINT_MM), _ROUND_TOLERANCE_MM)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass
    return _FUSION_POINT_MM


def _face_profile(face, tid, frame=None, sketch=None):
    """Snapshot trimmed input loops as exact planar sketch curves."""
    from . import face_outline
    origin, x, y, normal = frame or _profile_frame(face)
    o = units.point3_mm(origin)
    x, y, n = map(units.vector3, (x, y, normal))
    reach = _FUSION_POINT_MM
    def project(point):
        delta = [a-b for a, b in zip(units.point3_mm(point), o)]
        away = abs(geometry.dot(delta, n))
        if not away <= reach:
            raise Unsupported(f"model face profile boundary leaves its plane by {away:.2g} mm, "
                              f"and {reach:.2g} mm is the most that Fusion's accuracy explains")
        return [geometry.dot(delta, axis) for axis in (x, y)]
    sketch = sketch if sketch is not None else dict(kind="sketch", id=tid + "_profile", name="Model face profile",
                  suppressed=False, visible=False,  # Fusion has no sketch here
                  plane=dict(origin=o, x_dir=x, y_dir=y),
                  lines=[], arcs=[], circles=[], points=[])
    loops = []
    for loop in items(face.loops):
        curves = []
        for edge in items(loop.edges):
            g = edge.geometry
            reach = _edge_accuracy(edge)
            kind = type_name(g)
            eid = "e" + str(sum(len(sketch[k]) for k in ("lines", "arcs", "circles")) + 1)
            if kind in face_outline.FREE:
                splines = sketch.setdefault("splines", [])
                eid = f"s{len(splines) + 1}"
                splines.append(face_outline.free_curve(edge, g, project, (x, y, n), reach, eid))
            curves.append(eid)
            if kind == "Line3D":
                sketch["lines"].append(dict(id=eid, start=project(g.startPoint), end=project(g.endPoint), construction=False))
            elif kind in ("Circle3D", "Arc3D"):
                if abs(abs(geometry.dot(geometry.normalize(units.vector3(g.normal)), n)) - 1) > 1e-8:
                    raise Unsupported("model face profile circular boundary leaves its plane")
                center = project(g.center)
                radius = units.cm_to_mm(g.radius)
                part = face_outline.circle_part(edge, center, radius, project, reach) if kind == "Circle3D" else None
                if part:
                    sketch["arcs"].append(dict(id=eid, center=center, radius_mm=radius, **part, construction=False))
                elif kind == "Circle3D" or abs(abs(g.endAngle - g.startAngle) - 2 * math.pi) < 1e-9:
                    sketch["circles"].append(dict(id=eid, center=center, radius_mm=radius, construction=False))
                else:
                    sweep = units.rad_to_deg(g.endAngle-g.startAngle)
                    if geometry.dot(units.vector3(g.normal), n) < 0:
                        sweep = -sweep
                    sketch["arcs"].append(dict(id=eid, center=center, radius_mm=radius,
                        start=project(g.startPoint), end=project(g.endPoint), sweep_deg=sweep, construction=False))
            elif kind not in face_outline.FREE:
                raise Unsupported("model face profile boundary geometry " + kind + ": this boundary cannot be drawn exactly in a sketch")
        if not curves:
            raise Unsupported("profile from a model face: Fusion gives an outline with no curves")
        loops.append(dict(outer=bool(loop.isOuter), curves=curves))
    if not loops or sum(loop["outer"] for loop in loops) != 1:
        raise Unsupported("profile from a model face: Fusion must give exactly one outer outline")
    face_outline.check(face, sketch, loops)
    return sketch, [{"loops": loops}]


def _face_profiles(feature, tid, ctx, suppressed, picked=None):
    """(a sketch with the outlines of the flat model faces a step takes as its profile, its regions,
    the faces to read places from, how the sketch was moved into the step's component, or None).
    `picked` are the faces, when the step doesn't hold them as its profile."""
    from . import face_outline
    raws = _raw(feature.profile if picked is None else picked)
    profiles = [native(raw) for raw in raws]
    if any(type_name(p) != "BRepFace" for p in profiles):
        raise Unsupported("model face profile mixes faces and sketch profiles")
    # A face states its geometry in its own component, which can stand elsewhere than the step's.
    places_of = [_reference(raw, feature, ctx, "profile face", suppressed) for raw in raws]
    relative = places_of[0]
    if any(abs(a - b) > 1e-9 for place in places_of for a, b in zip(place or _IDENTITY, relative or _IDENTITY)):
        raise Unsupported("the profile faces are in components that don't stand in the same place")
    # All regions use the first face's frame, including oppositely oriented faces.
    frames = [_profile_frame(p) for p in profiles]
    frame = frames[0]
    origin, _x, _y, normal = frame
    n = units.vector3(normal)
    sketch, refs = None, []
    for face, other in zip(profiles, frames):
        delta = [a-b for a, b in zip(units.point3_mm(other[0]), units.point3_mm(origin))]
        if (abs(abs(geometry.dot(n, units.vector3(other[3]))) - 1) > 1e-8
                or abs(geometry.dot(delta, n)) > _FUSION_POINT_MM):
            raise Unsupported("the profile faces are not in one plane")
        sketch, regions = _face_profile(face, tid, frame, sketch)
        refs.extend(regions)
    # Adjacent regions share sketch entities, as evaluated sketch profiles do.
    aliases = {}
    for kind in ("lines", "arcs", "circles"):
        canonical = []
        def signature(curve):
            return {k: v for k, v in curve.items() if k != "id"}
        for curve in sketch[kind]:
            shape = signature(curve)
            reverse = dict(shape)
            if kind != "circles":
                reverse["start"], reverse["end"] = shape["end"], shape["start"]
            if kind == "arcs":
                reverse["sweep_deg"] = -shape["sweep_deg"]
            same = next((old for old in canonical
                         if signature(old) in (shape, reverse)), None)
            if same is None:
                canonical.append(curve)
            else:
                aliases[curve["id"]] = same["id"]
        sketch[kind] = canonical
    aliases.update(face_outline.merge_splines(sketch))
    for region in refs:
        for loop in region["loops"]:
            loop["curves"] = [aliases.get(c, c) for c in loop["curves"]]
    if relative:
        sketch["plane"] = _move_plane(sketch["plane"], relative)
        profiles = [_MovedFace(p, relative, feature.parentComponent) for p in profiles]
    return sketch, refs, profiles, relative


def _check_borrowed(feature, profiles, home):
    """Refuse what can't be moved into another component with an extrude that stands elsewhere."""
    from . import surfaces
    lead = "it stands in another component than the body it changes, and "
    if surfaces.is_surface(feature) or any(type_name(p) != "Profile" for p in profiles):
        raise Unsupported(lead + "only a profile of a sketch can be moved over")
    two = bool(getattr(feature, "hasTwoExtents", False))
    extents = ([feature.extentOne, feature.extentTwo] if two
               else [getattr(feature, "extentOne", None) or feature.extentDefinition])
    for extent in extents:
        kind = type_name(extent)
        if kind == "ThroughAllExtentDefinition" and int(feature.operation) != 1:
            raise Unsupported(lead + "only a cut can be moved over with a through-all end")
        if kind != "ToEntityExtentDefinition":
            continue
        try:
            target = native(getattr(extent, "entity", None) or getattr(extent, "toEntity", None))
        except RuntimeError:
            continue  # the target reader says so
        plane = getattr(target, "geometry", None)
        curved = type_name(target) == "BRepFace" and not (hasattr(plane, "normal") and hasattr(plane, "origin"))
        if type_name(target) == "BRepBody" or curved:
            there = _owner_component(target)
            if there is None or component_key(there) != component_key(home.parentComponent):
                raise Unsupported(lead + "it ends on a body or a curved face of another component")


def _check_end_readable(exc, suppressed, read_only, *sides):
    """Refuse a step with a lost target when the faces it made can't be read either."""
    lead = "extrude extent " + " / ".join(type_name(e) for e in sides) + ": " if sides else ""
    if read_only:
        raise Unsupported(lead + str(exc) + ", and a linked design's timeline isn't rolled back to the step")
    if suppressed:
        raise Unsupported(lead + str(exc))


def _two_distances(first, second):
    """Return (extent, how far it starts from the profile plane) for two distance sides in mm.

    The shape runs from the first distance to the second one with its sign turned, whichever of them
    is negative: 15 and 5 run from -5 to 15, 15 and -5 from 5 to 15, 5 and -15 the same, -5 and 15
    from -15 to -5, and -15 and -5 from -15 to 5. With one side at 0, it runs from the profile to the
    other side: -12 and 0 from -12 to 0.
    """
    if first is None or second is None:
        return None, 0.0
    low, high = sorted((first, -second))
    if high - low <= 1e-6:
        raise Unsupported("two-sided extrude: its two distances end at the same place, so it has no thickness")
    if low < 0 < high:
        return geometry.extrude_extent("two_sides", high, -low), 0.0
    return geometry.extrude_extent("one_side", high - low), low


def extract_extrude(feature, tid, name, suppressed, ctx):
    read_only = getattr(ctx, "read_only", False)
    if read_only and not getattr(ctx, "linked_extrude_note", False):
        ctx.warn("Info: the bodies changed by this linked extrude were not checked. Its settings were read without moving the linked timeline")
        ctx.linked_extrude_note = True
    from . import thin_walls
    inferred_wall = thin_walls.is_open(feature) and getattr(feature, "isSolid", True) is not False
    thin = None
    if bool(getattr(feature, "isThinExtrude", False)):
        try:
            thin = thin_walls.read(feature)
            inferred_wall = False
        except Unsupported as exc:
            missing = ("thin extrude: Fusion does not give which side of the profile has the wall",
                       "thin extrude: Fusion gives no wall thickness greater than zero",
                       "thin extrude: Fusion gives an unknown choice for which side of the profile has the wall",
                       "thin extrude: Fusion does not list the choices for which side of the profile has the wall")
            if not inferred_wall or str(exc) not in missing:
                raise
            thin = {"thickness_mm": 1.0, "side": "center"}
    elif inferred_wall and any(type_name(piece) == "Path" for piece in items(feature.profile)):
        thin = {"thickness_mm": 1.0, "side": "center"}
    else:
        inferred_wall = False
    wall = wall_curves = None  # what shows where a thin wall is, and the curves of an open one
    face_sketch = None
    texts = []
    profiles = items(feature.profile)
    from . import surfaces
    if getattr(ctx, "home", None) is not None:
        _check_borrowed(feature, profiles, ctx.home)
    open_curves = None
    if thin and thin_walls.is_open(feature):
        sketch_id, refs, wall_curves, stand_in = thin_walls.open_profile(feature, ctx)
        profiles = [stand_in]
    elif surfaces.is_surface(feature) and not thin:
        surfaces.check_extrude(feature)
        sketch_id, refs, open_curves, stand_in = surfaces.open_profile(feature, ctx)
        profiles = [stand_in]
    elif any(type_name(p) == "BRepFace" for p in profiles):
        face_sketch, refs, profiles, _relative = _face_profiles(feature, tid, ctx, suppressed)
        sketch_id = face_sketch["id"]
        ctx.warn("Extrude profile captured from a model face")
    elif any(type_name(p) == "SketchText" for p in profiles):
        if thin:
            raise Unsupported("thin extrude of a sketch text: where its walls lie is unverified")
        moved = next((p for p in (_in_feature_space(p, feature, ctx) for p in profiles)
                      if isinstance(p, _MovedProfile)), None)
        if moved:
            raise Unsupported(f"a sketch text in another component ({moved.source}): text can't be "
                              "carried over")
        from .text import text_profiles
        face_sketch, refs, texts = text_profiles(profiles, tid, name, ctx, _profile_refs)
        sketch_id = face_sketch["id"]
    else:
        sketch_id, refs = _profile_refs(profiles, ctx)
    if thin and (wall_curves or thin["side"] != "center" or getattr(feature, "isSolid", True) is False):
        wall = thin_walls.before(thin, face_sketch or ctx.sketch_entries[sketch_id], refs, profiles, wall_curves,
                                 suppressed)
    if inferred_wall:
        wall.update(infer=True, ctx=ctx, distance=False)
    # From here on the profiles are only read for their place, which is the sketch row's.
    profiles = [_in_feature_space(p, feature, ctx) for p in profiles]
    operation = _operation(feature, ctx, name)
    start = getattr(feature, "startExtent", None)
    start_offset = 0.0
    if type_name(start) == "OffsetStartDefinition":
        start_offset = units.cm_to_mm(param_value(start.offset))
    elif type_name(start) == "FromEntityStartDefinition":
        raw = getattr(start, "entity", None)
        start_target = native(raw)
        plane = getattr(start_target, "geometry", None)
        if plane is None or not hasattr(plane, "normal"):
            raise Unsupported("extrude start at an object: Fusion does not give its plane")
        relative = None
        carried = _from_other_component(raw, profiles[0], not read_only, "from-entity start",
                                        strict=isinstance(profiles[0], _MovedProfile))
        if carried:
            relative, component = carried
            start_offset = _carried_distance(
                profiles[0], plane, relative,
                f"extrude start at an object: it is in another component ({component}) and isn't parallel to the sketch")
        else:
            origin, _x, _y, normal = _profile_frame(profiles[0])
            n = geometry.normalize(units.vector3(normal))
            pn = geometry.normalize(units.vector3(plane.normal))
            if abs(abs(geometry.dot(n, pn)) - 1) > 1e-8:
                raise Unsupported("extrude start at an object: its plane is not parallel to the sketch")
            start_offset = geometry.dot(
                [a-b for a, b in zip(units.point3_mm(plane.origin), units.point3_mm(origin))], n)
        # The object's own place is only known as it is now, so the sum has no formula.
        start_offset += formulas.unstated(_outward_offset(
            start, profiles[0], start_target, getattr(start_target, "pointOnFace", None), 1, relative))
    elif start is not None and type_name(start) != "ProfilePlaneStartDefinition":
        raise Unsupported("extrude start " + type_name(start) + ": only the profile plane, an offset, or a flat parallel object can be the start")


    extent = None
    draft_from = start_offset
    gone = None  # (side, the other side's distance, why) when only the finished extrude shows an end
    sides = heights = None
    either = None  # the extents both ways when the object lies on both sides
    swapped = False  # whether the second side is the one that ends on a slanted or curved face
    ends_on_model = False
    bare = ()  # the ways in which nothing of a through-all cut's bodies lies
    open_side = None  # how far a through-all without a stated side can go both ways
    same_way = None  # (way, start in mm from the start plane) when a cut's second side goes along with a through-all
    two = bool(getattr(feature, "hasTwoExtents", False))
    kinds = [type_name(e) for e in ((feature.extentOne, feature.extentTwo) if two else ())]
    both_through = two and set(kinds) == {"ThroughAllExtentDefinition"}
    from . import extrude_ends, extrude_taper
    if two and not both_through:
        extent, sides, gone, turned, swapped = extrude_ends.two_ends(
            feature, ctx, profiles[0], start_offset, suppressed, read_only)
        if sides:
            heights = extrude_ends.end_heights(profiles[0], start_offset, sides) if turned else None
            through = next((n for n, end in enumerate(kinds) if end == "ThroughAllExtentDefinition"), None)
            if through is not None and sides[1 - through] < 0:
                same_way = (1 if through == 0 else -1, -float(sides[1 - through]))
            extent, back = _two_distances(*sides)
            start_offset += back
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
            try:
                extent = _extrude_to_entity(defn, profiles[0], start_offset, rolled=not read_only)
            except TargetGone as exc:
                _check_end_readable(exc, suppressed, read_only)
                extent, gone = {"type": "distance"}, (None, None, str(exc))
            except BothWays:
                if suppressed or read_only:
                    raise
                either = extrude_ends.either_way(defn, profiles[0], start_offset)
                extent = either[1]
        elif kind == "ThroughAllExtentDefinition":
            if int(feature.operation) != 1:
                direction = int(getattr(defn, "direction", 0))
                extent = {"type": "through_all", "direction": "symmetric" if two or direction == 2 else
                          "negative" if bool(getattr(defn, "isFlipDirection", False)) or direction == 1 else "positive"}
                ends_on_model = int(feature.operation) in (0, 3, 4)
                if not (ends_on_model or two or suppressed or read_only or extrude_ends.states_side(defn)):
                    try:
                        open_side = extrude_ends.reach(feature, ctx, profiles[0], start_offset, read_only)
                    except Unsupported:
                        pass  # the way stays as it is stated, and the comparison with Fusion decides
            else:
                ahead, behind = extrude_ends.reach(feature, ctx, profiles[0], start_offset, read_only)
                bare = [way for way, far in ((1, ahead), (-1, behind)) if far <= 1e-9]
                if (min(ahead, behind) > 1e-9 and not (two or suppressed or read_only)
                        and not extrude_ends.states_side(defn)):
                    # The finished step shows the way. Until then it is written as one that goes ahead.
                    open_side, behind = (ahead, behind), 0.0
                extent = extrude_ends.through_cut(defn, two, ahead, behind)
    if extent is None and inferred_wall:
        wall["distance"] = True
        extent = geometry.extrude_extent("one_side", 1.0)
    if extent is None:
        raise Unsupported("extrude extent " + type_name(getattr(feature, "extentOne", None)) +
                          (" / " + type_name(feature.extentTwo) if two else "") +
                          ": Fusion does not give the distance from the sketch to the end plane")

    if gone or formulas.is_unstated(*extent.values()):
        # The end stays where it was measured, so a start that moves alone would move the end too.
        start_offset = formulas.unstated(start_offset)
    used = (feature.extentOne, feature.extentTwo) if two and not both_through else (defn,)
    if type_name(start) == "FromEntityStartDefinition" or any(
            type_name(e) not in ("DistanceExtentDefinition", "SymmetricExtentDefinition") for e in used):
        ctx.still_sketches.add(sketch_id)  # so would a sketch that moves

    # Modern Fusion exposes independent angles. Do not hide failed evaluated
    # parameters as zero draft: that changes both volume and side faces.
    def taper_degrees(*attributes):
        for attribute in attributes:
            try:
                value = getattr(feature, attribute, None)
                if value is not None:
                    return units.rad_to_deg(param_value(value))
            except (RuntimeError, ValueError, TypeError):
                raise Unsupported("extrude " + attribute + ": Fusion does not give this taper angle") from None
        return 0.0

    taper = taper_degrees("taperAngleOne", "taperAngle")
    taper2 = taper_degrees("taperAngleTwo", "taperAngle") if two else None
    if wall:
        if taper or taper2:
            raise Unsupported("a thin extrude with a taper: only a wall centered on the outline of a region can have one")
        if two:  # each extent has a wall of its own, so the faces have to show both
            wall.update(level=float(draft_from), halves=[way for way in (1, -1) if way not in bare])
    walls = None
    if taper or taper2:
        through = "ThroughAllExtentDefinition" in (kinds or [type_name(getattr(feature, "extentOne", None)
                                                                      or feature.extentDefinition)])
        if extent["type"] == "to_entity" and two:
            if through:
                raise Unsupported("extrude with a taper: one side goes through all and the other one ends on a "
                                  "slanted or curved face")
            if extent["extend_to_face"]:
                raise Unsupported("extrude with a taper: SolidCraft can't extend the face it ends at then")
            if swapped:
                taper, taper2 = taper2, taper  # SolidCraft's first side is the one that ends at the object
        elif extent["type"] == "through_all" and not ends_on_model:
            if two:
                raise Unsupported("extrude with a taper: SolidCraft takes none on the second side of an "
                                  "intersect that goes through all both ways")
        elif through or sides and min(sides) <= 0:
            if thin or open_curves or texts:
                raise Unsupported("extrude with a taper: a through-all, or two sides that end on one side of the "
                                  "sketch, can only be proven for a solid extrude of a sketch region or a face")
            if suppressed or read_only:
                raise Unsupported("extrude with a taper: a through-all, or two sides that end on one side of the "
                                  "sketch, needs the finished step, and it " + (
                                      "is suppressed" if suppressed else "is in a linked design, whose timeline "
                                                                         "isn't rolled"))
            walls = extrude_taper.before(profiles, face_sketch, refs, draft_from, (taper, taper2), bare)

    if sides and extent["type"] == "two_sides":
        if not (suppressed or read_only or thin or heights or taper or taper2 or getattr(ctx, "home", None)):
            extent = _two_ends_on_offset((feature.extentOne, feature.extentTwo), sides, extent, profiles[0],
                                         start_offset, feature, ctx)
    elif not (suppressed or read_only or thin or gone or either or sides or getattr(ctx, "home", None)):
        end = ((feature.extentTwo if swapped else feature.extentOne) if two else
               getattr(feature, "extentOne", None) or feature.extentDefinition)
        if type_name(end) == "ToEntityExtentDefinition" and not (
                extent["type"] == "distance" and (taper or taper2)):
            extent = _end_on_offset(end, extent, profiles[0], start_offset, feature, ctx)

    side_proof = start_proof = None
    if open_side or same_way:
        side_proof, start_proof = _through_proofs(feature, ctx, profiles, draft_from, open_side, same_way,
                                                  bool(thin), bool(taper or taper2))

    proof = None
    if gone:
        from . import object_end
        if thin or open_curves or texts or taper or taper2:
            raise Unsupported(gone[2] + ", and its end faces only prove the distance of a solid "
                              "extrude of a sketch region or a face without taper")
        try:
            proof = object_end.before(profiles, *gone[:2], start_offset, gone[2])
        except Unsupported as exc:
            if not two:
                raise
            raise Unsupported(f"extrude extent {type_name(feature.extentOne)} / {type_name(feature.extentTwo)}: "
                              f"{exc}") from None

    if open_curves:
        return surfaces.extrude_entry(dict(
            id=tid, name=name, suppressed=suppressed, sketch=sketch_id, curves=refs, operation=operation,
            extent=extent, taper_deg=taper, taper2_deg=taper2, start_offset_mm=start_offset, body_name=None),
            open_curves, _plain_frame(profiles[0]), ctx)

    for words in texts:
        ctx.warn(f"Info: {name}: text {words} is exported as its outline curves; it keeps its shape "
                 "but can't be edited as text")
    return {
        "id": tid, "name": name, "kind": "extrude", "suppressed": suppressed,
        "sketch": sketch_id, ("curves" if wall_curves else "profiles"): refs, "operation": operation,
        **({"_path_sketches": [face_sketch]} if face_sketch else {}),
        "extent": extent, "taper_deg": taper, "start_offset_mm": start_offset,
        **({"taper2_deg": taper if taper2 is None else taper2}
           if extent["type"] == "two_sides" or "distance2_mm" in extent else {}),
        **({"thin": thin} if thin else {}),
        **({"_thin_wall": wall} if wall else {}),
        **({"_ends_on_model": _plain_frame(profiles[0])} if ends_on_model else {}),
        **({"_last_faces": extrude_ends.last_faces(feature, profiles, start_offset)}
           if ends_on_model and not (suppressed or read_only) else {}),
        **({"_end_heights": heights} if heights else {}),
        **({"_either_way": either} if either else {}),
        **({"_text_side": extrude_ends._frame(profiles[0])} if texts and not (suppressed or read_only) else {}),
        **({"_through_side": side_proof} if side_proof else {}),
        **({"_through_start": start_proof} if start_proof else {}),
        **({"_walls": walls} if walls else {}),
        **({"_object_end": proof} if proof else {}),
        "body_name": None,  # the timeline reader fills it in once the feature has made its body
        "targets": [] if read_only else _participants(feature, operation),
    }


def _through_proofs(feature, ctx, profiles, start_offset, open_side, same_way, thin, tapered):
    """What the finished step needs to show the way of a through-all without a stated side, and where a
    cut starts whose second side goes the same way as its through-all. The other one of the two is None.

    `start_offset` is the plane that Fusion counts both sides from."""
    from . import extrude_ends, through_side
    cut = int(feature.operation) == 1
    lead = through_side.OPEN_SIDE if open_side else extrude_ends.SAME_WAY + ", and "
    try:
        if thin:
            raise Unsupported(lead + "the wall of a thin extrude isn't its profile")
        worked = extrude_ends.worked_on(feature, ctx, profiles[0], False)
        if open_side:
            ahead, behind = open_side
            zones = {1: (0.0, ahead), -1: (-behind, 0.0)}
        else:
            way, near = same_way
            ahead, behind = extrude_ends.reach(feature, ctx, profiles[0], start_offset, False)
            far, back = (ahead, behind) if way == 1 else (behind, ahead)
            zones = {"cut": (near, far), "between": (0.0, near), "other": (-back, 0.0)}
            if way == -1:
                zones = {zone: (-high, -low) for zone, (low, high) in zones.items()}
        proof = through_side.before(feature, ctx, profiles, start_offset, worked, zones, tapered, lead)
    except Unsupported:
        if cut:
            raise
        return None, None  # an intersect keeps the way it is stated with
    if open_side:
        return {**proof, "reach": open_side}, None
    return None, {**proof, "way": way, "near": near, "back": back}


def side_without_curve(feature, entry, sketch):
    """Whether a side face of the finished extrude stands on none of the profile curves the step
    names: a flat face on no line, or a cylinder on no circle or arc. A profile that is gone from
    the design leaves such faces in Fusion's cached result. Only straight sides are told apart, and
    a face of any other kind says nothing. The sketch row and the faces are in one component."""
    if entry.get("kind") != "extrude" or entry.get("thin") or entry.get("taper_deg") or entry.get("taper2_deg"):
        return False
    plane = sketch["plane"]
    x, y = plane["x_dir"], plane["y_dir"]
    normal = geometry.normalize([x[1]*y[2] - x[2]*y[1], x[2]*y[0] - x[0]*y[2], x[0]*y[1] - x[1]*y[0]])

    def flat(point):
        away = _sub(units.point3_mm(point), plane["origin"])
        return geometry.dot(away, x), geometry.dot(away, y)

    named = {curve for profile in entry["profiles"] for loop in profile["loops"] for curve in loop["curves"]}
    lines = [row for row in sketch["lines"] if row["id"] in named]
    rounds = [row for row in (*sketch["arcs"], *sketch["circles"]) if row["id"] in named]
    for face in items(getattr(feature, "sideFaces", None)):
        shape = getattr(face, "geometry", None)
        kind = type_name(shape)
        if kind == "Cylinder":
            if abs(abs(geometry.dot(geometry.normalize(units.vector3(shape.axis)), normal)) - 1) > 1e-8:
                continue
            u, v = flat(shape.origin)
            radius = units.cm_to_mm(shape.radius)
            if not any(math.hypot(row["center"][0] - u, row["center"][1] - v) < 1e-3
                       and abs(row["radius_mm"] - radius) < 1e-3 for row in rounds):
                return True
        elif kind == "Plane":
            across = geometry.normalize(units.vector3(shape.normal))
            if abs(geometry.dot(across, normal)) > 1e-8:
                continue
            u, v = flat(shape.origin)
            du, dv = geometry.dot(across, x), geometry.dot(across, y)
            if not any(all(abs((end[0] - u) * du + (end[1] - v) * dv) < 1e-3 for end in (row["start"], row["end"]))
                       for row in lines):
                return True
    return False


def _participants(feature, operation):
    """The names of the bodies an extrude joins, cuts, or intersects. A new body needs none, so there
    it doesn't matter when Fusion refuses them."""
    try:
        return [str(b.name) for b in items(getattr(feature, "participantBodies", None))]
    except RuntimeError:
        if operation == "new":
            return []
        raise


def _plain_frame(profile):
    """The profile plane's origin in mm and its unit normal, as numbers that outlive a timeline move."""
    origin, _x, _y, normal = _profile_frame(profile)
    return units.point3_mm(origin), geometry.normalize(units.vector3(normal))


def fill_through_all_end(feature, entry, frame, last=None):
    """Added material goes "through all" only as far as the model reaches. Measure that length on
    the finished feature: SolidCraft's through-all runs past the model.

    `frame` is the profile's plane, read before the feature: afterwards Fusion refuses to give a
    profile that is a model face, because the feature has used that face up. `last` are the last faces
    of the model that it met then, for an end that isn't flat."""
    both = entry["extent"]["direction"] == "symmetric"
    origin, normal = frame
    ends, curved = set(), []
    faces = items(getattr(feature, "endFaces", None))
    if both:
        faces += items(getattr(feature, "startFaces", None))
    for face in faces:
        plane = getattr(face, "geometry", None)
        if (type_name(plane) != "Plane" or abs(abs(geometry.dot(
                geometry.normalize(units.vector3(plane.normal)), normal)) - 1.0) > 1e-8):
            curved.append(face)
            continue
        ends.add(round(geometry.dot(_sub(units.point3_mm(plane.origin), origin), normal)
                       - entry["start_offset_mm"], 6))
    if curved:
        from .extrude_ends import end_on_face
        entry["extent"] = end_on_face(feature, entry, curved, ends, both, last)
        return
    extent = None
    if both and len(ends) == 2 and min(ends) < 0 < max(ends):
        extent = geometry.extrude_extent("two_sides", max(ends), -min(ends))
    elif not both and len(ends) == 1:
        extent = geometry.extrude_extent("one_side", ends.pop())
    if extent is None:
        raise Unsupported("extrude: a through-all without one flat end is not supported yet")
    # The end was measured, so the start may not move without it.
    entry.update(extent=extent, start_offset_mm=formulas.unstated(entry["start_offset_mm"]))


def extract_revolve(feature, tid, name, suppressed, ctx):
    from . import surfaces
    if surfaces.is_surface(feature):
        extent = type_name(getattr(feature, "extentDefinition", None))
        if extent in ("ToEntityExtentDefinition", "OneSideToExtentDefinition"):
            raise Unsupported("a surface revolve up to an object: SolidCraft's takes angles only")
        sketch_id, ids, curves, _frame = surfaces.open_profile(feature, ctx)
        entry = _revolve_entry(feature, tid, name, suppressed, ctx, sketch_id, [])
        entry.pop("profiles")
        return surfaces.revolve_entry({**entry, "curves": ids}, curves, native(feature.axis), ctx)
    profiles = items(feature.profile)
    if not any(type_name(p) == "BRepFace" for p in profiles):
        return _revolve_entry(feature, tid, name, suppressed, ctx, *_profile_refs(profiles, ctx))
    sketch, refs, _faces, relative = _face_profiles(feature, tid, ctx, suppressed)
    ctx.sketch_entries[sketch["id"]] = sketch  # the axis is checked against it, and drawn in it
    if relative:
        ctx.copied_sketches[sketch["id"]] = relative
    try:
        entry = _revolve_entry(feature, tid, name, suppressed, ctx, sketch["id"], refs)
    except Exception:
        del ctx.sketch_entries[sketch["id"]]  # a refused step leaves no sketch
        ctx.copied_sketches.pop(sketch["id"], None)
        raise
    ctx.warn("Revolve profile captured from a model face")
    return {**entry, "_path_sketches": [sketch]}


def _axis_line(line):
    """A point on a line, in cm, and its direction; None when `line` isn't a straight one. A
    construction axis is an InfiniteLine3D, with an origin and a direction. A straight edge or
    sketch line is a Line3D, which has only its two ends."""
    if type_name(line) == "Line3D":
        start, end = line.startPoint, line.endPoint
        along = SimpleNamespace(x=end.x - start.x, y=end.y - start.y, z=end.z - start.z)
        return (start, along) if along.x or along.y or along.z else None
    origin, direction = getattr(line, "origin", None), getattr(line, "direction", None)
    return None if origin is None or direction is None else (origin, direction)


def _row_line(sketch, line_id):
    """(a point in mm, the direction) of a line of an exported sketch, in the part's space, or None."""
    row = next((row for row in (sketch or {}).get("lines", []) if row["id"] == line_id), None)
    if row is None or row["start"] == row["end"]:
        return None
    plane = sketch["plane"]
    start, end = ([o + a * x + b * y for o, x, y in zip(plane["origin"], plane["x_dir"], plane["y_dir"])]
                  for a, b in (row["start"], row["end"]))
    return start, geometry.normalize(_sub(end, start))


def _revolve_entry(feature, tid, name, suppressed, ctx, sketch_id, refs):
    operation = _operation(feature, ctx, name)
    axis = native(feature.axis)
    axis_model = None
    moved = _moved_by(sketch_id, ctx)
    # A sketch line of another component has no row in this part: it is drawn in the profile's
    # sketch from where it stands, like a model edge. So is every line beside the outline of a face,
    # which has a sketch of its own.
    from_face = any(type_name(p) == "BRepFace" for p in items(feature.profile))
    elsewhere = None
    if not moved and type_name(axis) == "SketchLine" and (
            from_face or ctx.resolve(ctx.entity_ids, axis) is None):
        elsewhere = _reference(feature.axis, feature, ctx, "revolve axis", suppressed)
    drawn = type_name(axis) == "SketchLine" and (from_face or elsewhere is not None)
    axis_row = None
    if type_name(axis) == "SketchLine" and not drawn:
        if moved and ctx.resolve(ctx.sketch_ids, getattr(axis, "parentSketch", None)) != sketch_id:
            owner = getattr(_owner_component(axis), "name", "unnamed")
            raise Unsupported(f"the revolve axis is a line of another sketch, in component {owner}, and the "
                              "profile's sketch is carried over from another component")
        axis_sketch = ctx.resolve(ctx.sketch_ids, getattr(axis, "parentSketch", None))
        if axis_sketch not in (None, sketch_id):
            check_copied_sketches(feature, {axis_sketch}, ctx, suppressed)
        axis_id = ctx.entity_ids.get(token(axis))
        if axis_id is None or (axis_sketch is None and getattr(axis, "parentSketch", None) is not None):
            raise Unsupported("the revolve axis is not in an earlier sketch")
        if axis_sketch in (None, sketch_id):
            axis_model = {"type": "sketch_line", "entity": axis_id}
        else:
            # The program looks the id up in the profile's sketch, where another line can have it.
            axis_row = _row_line(ctx.sketch_entries.get(axis_sketch), axis_id)
            if axis_row is None:
                raise Unsupported("the revolve axis is a line of another sketch, and its ends can't be read")
    if axis_model is None:
        # A sketch line's worldGeometry is in the space of its sketch's component.
        line = axis_row or _axis_line(getattr(axis, "worldGeometry", None) if drawn
                                      else getattr(axis, "geometry", None))
        if line is None:
            raise Unsupported("revolve: Fusion does not give a straight axis or edge for its axis")
        point, direction = axis_row or (units.point3_mm(line[0]), geometry.normalize(units.vector3(line[1])))
        relative = elsewhere
        if axis_row:
            relative = None  # the row of its sketch is in this part's space already
        elif relative is None and moved:
            carried = _from_other_component(feature.axis, feature, not getattr(ctx, "read_only", False),
                                            "revolve axis", strict=True)
            relative = carried[0] if carried else None
        elif relative is None:
            relative = _reference(feature.axis, feature, ctx, "revolve axis", suppressed)
        if relative:
            from .joints import turned
            point, direction = _carried_point(relative, point), turned(relative, direction)
        sketch = ctx.sketch_entries[sketch_id]
        plane = sketch["plane"]
        x, y = plane["x_dir"], plane["y_dir"]
        normal = [x[1]*y[2]-x[2]*y[1], x[2]*y[0]-x[0]*y[2], x[0]*y[1]-x[1]*y[0]]
        delta = [a-b for a, b in zip(point, plane["origin"])]
        dot = lambda a, b: sum(u*v for u, v in zip(a, b))
        start = [dot(delta, x), dot(delta, y)]
        along = [dot(direction, x), dot(direction, y)]
        if abs(dot(delta, normal)) > 1e-6 or abs(dot(direction, normal)) > 1e-8:
            # Most likely the profile turns about the axis as it falls square onto the plane. SolidCraft has to prove it.
            why = "revolve axis does not lie in the profile plane"
            if math.hypot(*along) < 1e-6 or not ctx.tries(name, why):
                raise Unsupported(why)
            along = [v / math.hypot(*along) for v in along]
            point = [o + start[0] * a + start[1] * b for o, a, b in zip(plane["origin"], x, y)]
            direction = [along[0] * a + along[1] * b for a, b in zip(x, y)]
        end = [start[0] + along[0], start[1] + along[1]]
        axis_id = "axis_" + tid
        sketch["lines"].append({"id": axis_id, "start": start, "end": end, "construction": True})
        ctx.still_sketches.add(sketch_id)  # the axis isn't the sketch's own, and stays where it is
        axis_model = {"type": "sketch_line", "entity": axis_id,
                      "point": point, "direction": direction}
    definition = getattr(feature, "extentDefinition", None)
    if type_name(definition) in ("ToEntityExtentDefinition", "OneSideToExtentDefinition"):
        ctx.still_sketches.add(sketch_id)  # the angle is measured from where the sketch is now
        relative = _revolve_target_move(definition, feature, ctx, bool(moved))
        angle = _revolve_plane_angle(definition, ctx.sketch_entries[sketch_id], refs, axis_model, relative)
        extent = ({"angle_deg": angle} if angle is not None else
                  {"to_point_mm": _revolve_target_point(definition, relative), "angle_deg": 360})
        return {"id": tid, "name": name, "kind": "revolve", "suppressed": suppressed,
                "sketch": sketch_id, "profiles": refs, "axis": axis_model, **extent,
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
            raise Unsupported("revolve extent " + type_name(defn) + ": Fusion does not give the angle or a point on the face it ends at")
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
    from . import sweep_kinds
    asked = sweep_kinds.options(feature)
    # adsk.fusion.SweepOrientationTypes: parallel 0, perpendicular 1. A guide rail turns the profile itself.
    orientation = 1 if asked.rail else int(feature.orientation)
    if orientation not in (0, 1):
        raise Unsupported("sweep orientation " + str(orientation))
    path = []
    path_sketches = []
    faces = None
    if any(type_name(p) == "BRepFace" for p in items(feature.profile)):
        face_sketch, refs, faces, moved = _face_profiles(feature, tid, ctx, suppressed)
        sketch_id = face_sketch["id"]
        path_sketches.append(face_sketch)
        ctx.warn("Sweep profile captured from a model face")
    else:
        sketch_id, refs = _profile_refs(feature.profile, ctx)
        moved = _moved_by(sketch_id, ctx)
    for index, entry in enumerate(items(feature.path)):
        curve = native(getattr(entry, "entity", None))
        parent = getattr(curve, "parentSketch", None)
        sid = ctx.resolve(ctx.sketch_ids, parent) if parent is not None else None
        eid = ctx.entity_ids.get(token(curve))
        if parent is not None:
            sid, eid = ctx.path_curve(curve)
        ref = getattr(ctx, "base_edge_refs", {}).get(token(curve))
        if ref is None:
            ref = getattr(ctx, "base_edge_refs", {}).get(token(getattr(curve, "nativeObject", None)))
        if ref is not None:
            sid, eid = ref
        if (sid is None or eid is None) and type_name(curve) == "BRepEdge":
            # Capture evaluated geometry before the sweep, without changing the body.
            # Independent planes let a chain of planar curves form a spatial path.
            from types import SimpleNamespace
            from .wire import extract_wires
            local = SimpleNamespace()
            wire = extract_wires([SimpleNamespace(edges=[curve])],
                                 f"{tid}-path-{index + 1}",
                                 f"{name} path {index + 1}", False, local)
            # The edge was measured in its own component.
            read_only = getattr(ctx, "read_only", False)
            carried = _from_other_component(entry.entity, feature, not read_only, "sweep path edge",
                                            strict=moved is not None)
            if carried:
                if suppressed:
                    raise Unsupported(f"sweep path edge: it is in another component ({carried[1]}) and the "
                                      "step is suppressed, so the placements at this step can't be read")
                for sketch in wire["sketches"]:
                    sketch["plane"] = _move_plane(sketch["plane"], carried[0])
                _carried_note(ctx, name, "path edge", carried[1])
            for sketch in wire["sketches"]:
                sketch["suppressed"] = suppressed
            path_sketches.extend(wire["sketches"])
            sid, eid = local.base_edge_refs[token(curve)]
        if sid is None or eid is None:
            why = getattr(ctx, "curve_refusals", {}).get(token(curve))
            if why:
                raise Unsupported("sweep path: " + why)
            raise Unsupported("sweep path entity " + type_name(curve) +
                              " is not an exported sketch curve or an exactly representable model edge")
        path.append({"sketch": sid, "curve": eid})
    if not path:
        raise Unsupported("sweep has no path curves")
    from .sweep_path import Path
    path_rows = {**getattr(ctx, "sketch_entries", {}), **{row["id"]: row for row in path_sketches}}
    # A flat path is SolidCraft's to judge, as before. A gap in a 3D one is named here, with both points.
    if any(path_rows.get(piece["sketch"], {}).get("kind") == "sketch_3d" for piece in path):
        Path(path, path_rows)
    entry = {"id": tid, "name": name, "kind": "sweep", "suppressed": suppressed,
             "sketch": sketch_id, "profiles": refs, "path": path,
             "_path_sketches": path_sketches,
             "orientation": "parallel" if orientation == 0 else "perpendicular",
             "twist_deg": asked.twist,
             "operation": _operation(feature, ctx, name), "body_name": _body_name(feature),
             "targets": [str(b.name) for b in items(getattr(feature, "participantBodies", None))]}
    return sweep_kinds.plan(feature, entry, asked, ctx, path_sketches, faces)


def _split_steps(entry, steps, ctx, plural=()):
    """One Fusion feature as several steps: `entry` is the first, the rest follow it.

    `steps` holds each step's name suffix and own fields. A pattern or mirror that repeats the
    feature must repeat every step, so their names are kept. `plural` lists the suffixes of steps
    that make several holes, which a pattern can't name.
    """
    name = entry["name"]
    made = [{**entry, "id": entry["id"] if i == 0 else f"{entry['id']}_{suffix}",
             "name": f"{name}_{suffix}", **fields} for i, (suffix, fields) in enumerate(steps)]
    ctx.split_steps[name] = None if plural else [step["name"] for step in made]
    ctx.warn(f"Info: {name}: exported as {len(made)} steps: " + ", ".join(step["name"] for step in made))
    return {**made[0], "_more_steps": made[1:]}


def split_extrude_bodies(feature, entry, sketch, ctx):
    """A new-body extrude of several regions names no body, so later steps can't name them. When
    each region's prism is shown to be one of the bodies, export one extrude for each region."""
    profiles = entry["profiles"]
    if sketch is None or len(profiles) < 2 or entry.get("thin") or any("point" not in p for p in profiles):
        return entry
    plane = sketch["plane"]
    x, y = plane["x_dir"], plane["y_dir"]
    normal = [x[1] * y[2] - x[2] * y[1], x[2] * y[0] - x[0] * y[2], x[0] * y[1] - x[1] * y[0]]
    try:
        bodies = items(feature.bodies)
        names = [str(body.name) for body in bodies]
        if len(bodies) != len(profiles) or not all(names) or len(set(names)) != len(names):
            return entry
        import adsk.core
        made = []
        for profile in profiles:
            u, v = profile["point"]
            base = [(o + u * a + v * b) / units.CM_TO_MM for o, a, b in zip(plane["origin"], x, y)]
            holding = []
            for name, body in zip(names, bodies):
                middle = [(low + high) / 2 for low, high in zip(*_box(body, "extrude"))]
                # The region's point, moved along the extrude to the middle of the body.
                along = geometry.dot([m - b for m, b in zip(middle, base)], normal)
                spot = adsk.core.Point3D.create(*[b + along * n for b, n in zip(base, normal)])
                if int(body.pointContainment(spot)) == 0:
                    holding.append(name)
            if len(holding) != 1:
                return entry
            made.append(holding[0])
    except (AttributeError, ImportError, RuntimeError, TypeError, Unsupported):
        return entry
    if len(set(made)) != len(made):
        return entry
    return _split_steps(entry, [(f"s{n}", {"profiles": [profile], "body_name": body})
                                for n, (profile, body) in enumerate(zip(profiles, made), 1)], ctx)


def _seed_names(entities, ctx):
    """The step names a pattern or mirror repeats, with every step of a split feature."""
    names = []
    for entity in entities:
        name = str(entity.name)
        steps = [name] if ctx is None else ctx.split_steps.get(name, [name])
        if isinstance(steps, str):
            raise Unsupported(f"it repeats {name}, {steps}")
        if steps is None:
            raise Unsupported(f"it repeats {name}, which is exported as one step per depth with several holes "
                              "in a step; those holes can't be repeated by name")
        names += steps
    return names


def _fillet_set_edges(edge_set, feature, label, ctx=None):
    """The edges one set rounds when it is made by itself, with its tangent chain."""
    chain = getattr(edge_set, "isTangentChain", None)
    if chain is None:
        chain = getattr(feature, "isTangentChain", None)
    edges = own_picks(items(getattr(edge_set, "edges", None) or getattr(edge_set, "entities", None)), ctx)
    if chain is False:
        return edges
    found = list(edges)
    points = [units.point3_mm(edge.pointOnEdge) for edge in found]
    for edge in edges:
        connected = getattr(edge, "tangentiallyConnectedEdges", None)
        if connected is None:
            raise Unsupported(f"{label}: its tangent chain can't be read, so the sets can't be made one by one")
        for other in items(connected):
            point = units.point3_mm(other.pointOnEdge)
            if any(geometry.close(point, known) for known in points):
                continue
            if chain is None:
                raise Unsupported(f"{label}: Fusion doesn't say whether it follows its tangent chain")
            found.append(other)
            points.append(point)
    return found


def _tries(ctx, name, why):
    """Whether this reading of the part may take a step that Fusion doesn't prove (see Context.tries)."""
    return hasattr(ctx, "tries") and ctx.tries(name, why)


def _split_fillet_sets(feature, sets, entry, ctx):
    """Edge sets that one step can't hold, as one step each.

    Two sets that meet at a vertex share a corner whose shape depends on both being made
    together, so they are refused.
    """
    steps, corners = [], []
    for number, (edge_set, fields) in enumerate(sets, 1):
        label = f"{type_name(edge_set)} {number}"
        # A set with a changing radius can be several chains, which are one step each.
        chain = fields.get("_law") or fields.get("_guess")
        edges = ([row.edge for row in chain[1]] if chain
                 else _fillet_set_edges(edge_set, feature, label, ctx))
        ends = []
        for edge in edges:
            for key in ("startVertex", "endVertex"):
                vertex = getattr(edge, key, None)
                if vertex is None:
                    raise Unsupported(f"{label}: the vertices of its edges can't be read, "
                                      "so a corner shared with another set can't be ruled out")
                ends.append(units.point3_mm(vertex.geometry))
        for other, known in enumerate(corners, 1):
            if any(geometry.close(a, b) for a in ends for b in known):
                raise Unsupported(f"fillet edge sets {other} and {number} share a vertex; "
                                  "their corner depends on both being made together")
        corners.append(ends)
        if fields.get("fillet_type") == "variable":
            steps.append((f"s{number}", fields))  # already read with its whole chain
            continue
        radius = fields["edge_sets"][0]["radius_mm"]
        steps.append((f"s{number}", {**fields, "tangent_chain": False, "edge_sets": [
            {"radius_mm": radius, "edges": [{"point": units.point3_mm(e.pointOnEdge)} for e in edges]}]}))
    return _split_steps(entry, steps, ctx)


def _sticks_out(edge):
    """Whether the material at an edge fills less than half of the space around it, as at the outside of a
    box. False for an edge that goes in, and None when the body doesn't show it clearly.

    With the outward normals a and b of its faces, both points beside the edge along a - b and b - a are
    outside the body at an edge that sticks out, and inside it at one that goes in.
    """
    import adsk.core
    faces = items(edge.faces)
    if len(faces) != 2 or _same_entity(*faces):
        return None
    a, b = (_outward(face, edge.pointOnEdge) for face in faces)
    apart = math.dist(a, b)
    if apart < .1:
        return None  # nearly smooth: the two points are too close to the faces
    at = units.vector3(edge.pointOnEdge)
    inside = {int(edge.body.pointContainment(adsk.core.Point3D.create(
        *[p + way * _BESIDE_EDGE * (u - v) / apart for p, u, v in zip(at, a, b)]))) == 0 for way in (1, -1)}
    return None if len(inside) != 1 else not inside.pop()


def _fillet_ways(sets):
    """Other ways to write a fillet of plain radii, for a SolidCraft that refuses it as one step: the edges
    that go in before those that stick out, and one step for each set. `sets` are (radius in mm, edges).
    Gives [[(name suffix, edge sets of the step)]].
    """
    try:
        rows = [(radius, [(units.point3_mm(edge.pointOnEdge), edge) for edge in edges]) for radius, edges in sets]
    except (AttributeError, RuntimeError, TypeError):
        return []
    try:
        return rounding_ways([(radius, [(point, _sticks_out(edge)) for point, edge in edges])
                              for radius, edges in rows])
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError, Unsupported):
        # Without knowing which way each edge goes, the sets can still be made one by one.
        return rounding_ways([(radius, [(point, None) for point, _ in edges]) for radius, edges in rows])


def rounding_ways(rows):
    """The ways of _fillet_ways(), for sets of (radius in mm, [(point on an edge in mm, whether the edge
    sticks out, or None when that isn't known)]).

    Rounds that meet can come out different when they are made one after another. The converter only takes
    a way whose finished body matches Fusion's.
    """
    rows = [(radius, edges) for radius, edges in rows if edges]
    points = [point for _, edges in rows for point, _ in edges]
    if len(points) < 2 or any(geometry.close(p, q) for p, q in itertools.combinations(points, 2)):
        return []

    def chosen(wanted):
        kept = [(radius, [{"point": point} for point, out in edges if out is wanted]) for radius, edges in rows]
        return [{"radius_mm": radius, "edges": edges} for radius, edges in kept if edges]
    ways = []
    if {out for _, edges in rows for _, out in edges} == {True, False}:
        ways.append([("concave", chosen(False)), ("convex", chosen(True))])
    if len(rows) > 1:
        apart = [(f"s{n}", [{"radius_mm": radius, "edges": [{"point": point} for point, _ in edges]}])
                 for n, (radius, edges) in enumerate(rows, 1)]
        if [made for _, made in apart] not in [[made for _, made in way] for way in ways]:
            ways.append(apart)
    return ways


def _name_ways(entry, ways):
    """Put the other ways to write a fillet on its row, with the names their steps get."""
    if ways and not entry.get("suppressed"):
        own = {key: value for key, value in entry.items()
               if not key.startswith("_") and key not in ("other_ways", "other_points")}
        entry["other_ways"] = [{"steps": [
            {**own, "id": f"{entry['id']}_{suffix}", "name": f"{entry['name']}_{suffix}", "tangent_chain": False,
             "edge_sets": edge_sets} for suffix, edge_sets in way]} for way in ways]


# How far along an edge its other point is, as a share of its length.
_OTHER_POINT = .3


def _point_along(edge, share):
    """The point of an edge in mm at this share of its length, or None when the edge doesn't show it."""
    evaluator = edge.evaluator
    ok, low, high = evaluator.getParameterExtents()
    if not ok:
        return None
    if type_name(edge.geometry) in ("Line3D", "Arc3D", "Circle3D"):
        ok, point = evaluator.getPointAtParameter(low + share * (high - low))
        return units.point3_mm(point) if ok else None
    ok, points = evaluator.getStrokes(low, high, 1e-5)
    line = [units.point3_mm(point) for point in points] if ok else []
    left = share * sum(math.dist(a, b) for a, b in zip(line, line[1:]))
    for a, b in zip(line, line[1:]):
        length = math.dist(a, b)
        if length and left <= length:
            return [p + left / length * (q - p) for p, q in zip(a, b)]
        left -= length
    return None


def note_other_points(entry, feature):
    """Put another point of each edge beside the steps of a fillet or chamfer, under "other_points".

    A step picks an edge by the point in its middle. SolidCraft's body can have a corner just there,
    where Fusion has one edge, and then refuses the step because two edges meet at the point. The
    converter then takes the other point of that edge. Whatever can't be read has no other point.

    A step whose edges go on smoothly only into each other gets "whole_chains": it means the same with
    its tangent chain. The converter uses that when the edge that Fusion has in one piece is several in
    SolidCraft's body, and the step picked only one of them.
    """
    rows = [row for row in (entry, *entry.get("_more_steps", [])) if not row.get("suppressed")]
    wanted = {}  # the points that the steps pick their edges by -> the edge's other point
    live = {}  # the same points -> Fusion's edge
    for row in rows:
        for point in _picked_points(row):
            wanted[tuple(point)] = None
    try:
        edges, picks = [], []
        for edge_set in items(getattr(feature, "edgeSets", None)):
            picks += items(getattr(edge_set, "edges", None) or getattr(edge_set, "entities", None))
        if not picks and getattr(feature, "ruleFilletSettings", None) is not None:
            picks = _rule_fillet_picks(feature.ruleFilletSettings)
        for pick in picks:
            edges += [pick] if hasattr(pick, "pointOnEdge") else [
                edge for face in _faces_picked(pick) for edge in items(getattr(face, "edges", None))]
        # A step can also state the edges of a tangent chain that Fusion's set only implies.
        for find in (lambda edge: [edge], lambda edge: items(getattr(edge, "tangentiallyConnectedEdges", None))):
            if all(wanted.values()):
                break
            for edge in [found for one in edges for found in find(one)]:
                try:
                    middle = tuple(units.point3_mm(edge.pointOnEdge))
                    if middle in wanted and wanted[middle] is None:
                        live[middle] = edge
                        other = _point_along(edge, _OTHER_POINT)
                        if other is not None and not geometry.close(other, middle):
                            wanted[middle] = other
                except (AttributeError, RuntimeError, TypeError, ValueError):
                    continue  # the other edges can still have one
    except (AttributeError, RuntimeError, TypeError, ValueError, Unsupported):
        pass  # the points found so far are as good
    for row in rows:
        points = _picked_points(row)
        name_other_points(row, [(point, wanted[tuple(point)]) for point in points])
        # A radius that changes along the edge would run along the whole chain.
        if "fillet_type" not in row and _whole_chains({tuple(point) for point in points}, live):
            row["whole_chains"] = True


def _whole_chains(points, live):
    """Whether every edge at `points` goes on smoothly only into edges that are at `points` too."""
    try:
        return bool(points) and all(
            tuple(units.point3_mm(other.pointOnEdge)) in points
            for point in points for other in items(live[point].tangentiallyConnectedEdges))
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return False  # an edge that can't be read shows nothing


def _picked_points(row):
    """The points by which a fillet or chamfer row picks its edges."""
    if row["kind"] == "chamfer":
        return row.get("edges", [])
    return [edge["point"] for edge_set in row.get("edge_sets", []) for edge in edge_set["edges"]]


def name_other_points(row, points):
    """Put (point on an edge, another point on it or None) on a fillet or chamfer row."""
    known = [{"point": list(point), "instead": list(other)} for point, other in points if other is not None]
    if known:
        row["other_points"] = known


# How far (cm) beside an edge a body is asked whether it is there.
_BESIDE_EDGE = 1e-3
# How far (mm) the middle of a round may be from where its radius puts it, and how much the normals of
# an edge's two faces may differ for the edge to be a smooth one, with nothing to round.
_ROUND_TOLERANCE_MM = 1e-3
_SMOOTH = 1e-3


def _outward(face, point):
    ok, normal = face.evaluator.getNormalAtPoint(point)
    if not ok:
        raise Unsupported("fillet of picked faces: Fusion doesn't give the normal of a face beside an edge")
    return geometry.normalize(units.vector3(normal))


def _round_middles(edge, radius):
    """Where the round of this edge has its middle, at the edge's sample point, and the direction it
    faces there: [(point in mm, normal)] for an edge that sticks out and for one that goes in. None
    for a smooth edge, which has nothing to round.

    A ball of the radius that touches both faces is at C = P -/+ r (a + b) / (1 + a.b), and its
    nearest point to P is the middle of the round. This is exact where the two faces run straight
    away from the edge, such as planes and the walls of round holes and bosses. For other faces the
    round isn't there, and the edge stays unproven.
    """
    point = units.point3_mm(edge.pointOnEdge)
    faces = items(getattr(edge, "faces", None))
    if len(faces) == 1:
        return None  # the seam of a closed face, or the rim of an open surface
    if len(faces) != 2:
        raise Unsupported("fillet of picked faces: an edge doesn't lie between two faces")
    a, b = (_outward(face, edge.pointOnEdge) for face in faces)
    both = [p + q for p, q in zip(a, b)]
    if math.dist(a, b) < _SMOOTH:
        return None
    length = math.sqrt(geometry.dot(both, both))
    if length < _SMOOTH:
        raise Unsupported("fillet of picked faces: two faces fold back on each other at an edge")
    away = radius * (2 / length - 1)  # 2 / length = 1 / cos(half the angle between the normals)
    unit = [v / length for v in both]
    return [([p - way * away * u for p, u in zip(point, unit)], unit) for way in (1, -1)]


def only_smooth_edges(feature):
    """Whether every edge that a fillet or chamfer selects is a smooth one: two faces that meet
    tangentially, so there is nothing to cut. The marker is just before the feature. False when
    that can't be read for one of them."""
    try:
        edges = [edge for es in items(feature.edgeSets)
                 for edge in items(getattr(es, "edges", None) or getattr(es, "entities", None))]
        for edge in edges:
            faces = items(edge.faces)
            if len(faces) != 2 or _same_entity(*faces):
                return False
            a, b = (_outward(face, edge.pointOnEdge) for face in faces)
            if math.dist(a, b) >= _SMOOTH:
                return False
    except (AttributeError, RuntimeError, TypeError, Unsupported):
        return False
    return bool(edges)


def _faces_picked(pick):
    """The faces of a picked face or feature. The marker is just before the fillet."""
    kind = type_name(pick)
    if kind == "BRepFace":
        return [pick]
    faces = _feature_faces(pick) if kind.endswith("Feature") else None
    if not faces:
        raise Unsupported(f"fillet of a picked {kind or 'selection of unknown type'}: Fusion doesn't give its faces")
    return faces


def _rule_fillet_picks(settings):
    """The faces and features of a rule fillet, or for the rule "between" the edges between its two sides."""
    if settings is None:
        raise Unsupported("rule fillet: Fusion doesn't give its settings")
    if settings.isConstantRadius is not True:
        raise Unsupported("rule fillet with two different offsets: only a constant radius can be exported")
    if int(settings.topologyType) != 0:
        raise Unsupported("rule fillet of only the edges that stick out or only those that go in isn't supported")
    if int(settings.ruleType) == 0:
        return items(settings.facesOrFeatures)
    first, second = ([face for pick in items(side) for face in _faces_picked(pick)]
                     for side in (settings.facesOrFeaturesOne, settings.facesOrFeaturesTwo))
    edges = []
    for face in first:
        for edge in items(getattr(face, "edges", None)):
            others = [other for other in items(edge.faces) if not _same_entity(other, face)]
            if (any(_same_entity(other, known) for other in others for known in second)
                    and not any(_same_entity(edge, known) for known in edges)):
                edges.append(edge)
    return edges


def _rule_fillet(feature, suppressed, ctx):
    """A rule fillet as the edges it rounds. It holds faces and no edge sets; `settle_fillet` proves
    from its result that exactly these edges were rounded."""
    picks, radius = [], 1.0
    if not suppressed and not getattr(ctx, "read_only", False):  # refused below with the reason
        settings = getattr(feature, "ruleFilletSettings", None)
        picks = _rule_fillet_picks(settings)
        radius = units.cm_to_mm(param_value(settings.radius))
        if not picks:
            raise LostInput("rule fillet: it has no readable faces, or no edge lies between them")
        if getattr(ctx, "own_part", None) is not None:
            picks = own_picks(picks, ctx)
            if not picks:
                raise NothingHere("it rounds no edge of this part")
    # The rule itself names every face, so no tangent chain is followed.
    selection = SimpleNamespace(edges=picks, isTangentChain=False)
    return _fillet_of_faces(feature, [(selection, {"edge_sets": [{"radius_mm": radius}]})], suppressed, ctx)


def _fillet_of_faces(feature, separate, suppressed, ctx):
    """The sets of a fillet that rounds whole faces or features, as their edges.

    The marker is just before the fillet, where a face still has the edges that are rounded. Which
    of them Fusion rounded shows only in its result, so `settle_fillet` proves each one there.
    """
    if suppressed:
        raise Unsupported("fillet of picked faces: the step is suppressed, so no result shows which edges it rounds")
    if getattr(ctx, "read_only", False):
        raise Unsupported("fillet of picked faces: a linked design can only be read at its end, "
                          "where those edges are gone")
    sets, checks, known, rounded, by_set = [], [], [], [], []
    for number, (es, fields) in enumerate(separate, 1):
        radius = fields["edge_sets"][0]["radius_mm"]
        chain = getattr(es, "isTangentChain", None)
        if chain is None:
            chain = getattr(feature, "isTangentChain", None)
        found = []
        for pick in own_picks(items(getattr(es, "edges", None) or getattr(es, "entities", None)), ctx):
            found += [pick] if hasattr(pick, "pointOnEdge") else [
                edge for face in _faces_picked(pick) for edge in items(getattr(face, "edges", None))]
        edges = []
        for edge in found:  # grows with the edges of the tangent chain
            point = units.point3_mm(edge.pointOnEdge)
            if any(geometry.close(point, other) for other in known):
                continue
            known.append(point)
            middles = _round_middles(edge, radius)
            if middles is None:
                continue
            edges.append({"point": point})
            checks.append((point, middles))
            rounded.append((edge, radius))
            if chain is False:
                continue
            connected = getattr(edge, "tangentiallyConnectedEdges", None)
            if connected is None:
                raise Unsupported("fillet of picked faces: the tangent chain of an edge can't be read")
            found += items(connected)
        if not edges and not (found == [] and getattr(ctx, "own_part", None) is not None):
            raise Unsupported(f"fillet of picked faces: set {number} has no sharp edge of its own")
        sets.append({"radius_mm": radius, "edges": edges})
        by_set.append((radius, [edge for edge, _ in rounded[sum(len(own) for _, own in by_set):]]))
    return {"edge_sets": sets, "tangent_chain": False,
            "_rounded": (checks, _middles_beside(rounded, known), _fillet_ways(by_set))}


def _middles_beside(rounded, known):
    """Where the rounds of the other edges at the ends of the rounded ones would be, as
    [(distance from the edge, middles)], or None when those edges can't be read."""
    known, found = list(known), []
    try:
        for edge, radius in rounded:
            for vertex in (edge.startVertex, edge.endVertex):
                for other in items(vertex.edges) if vertex is not None else []:
                    point = units.point3_mm(other.pointOnEdge)
                    if any(geometry.close(point, seen) for seen in known):
                        continue
                    known.append(point)
                    middles = _round_middles(other, radius)
                    if middles is not None:
                        found.append((math.dist(point, middles[0][0]), middles))
    except (AttributeError, RuntimeError, Unsupported):
        return None
    return found


def _on_face(face, point, normal, reach=_ROUND_TOLERANCE_MM, turn=1e-4):
    """Whether the face passes through `point` (mm), inside its edges, and faces along `normal` there."""
    import adsk.core
    evaluator = face.evaluator
    target = adsk.core.Point3D.create(*[v / units.CM_TO_MM for v in point])
    ok, parameter = evaluator.getParameterAtPoint(target)
    if not ok or not evaluator.isParameterOnFace(parameter):
        return False
    # Off the surface, Fusion gives the parameter of the nearest point on it.
    ok, nearest = evaluator.getPointAtParameter(parameter)
    if not ok or math.dist(units.point3_mm(nearest), point) > reach:
        return False
    ok, facing = evaluator.getNormalAtPoint(nearest)
    return ok and geometry.dot(geometry.normalize(units.vector3(facing)), normal) > 1 - turn


def settle_fillet(feature, entry):
    """Prove that the fillet rounded exactly the edges of `entry`, from the faces it made. The marker
    is just after the step.

    Every edge must have a face of the fillet where its round belongs. Every face of the fillet must
    be such a round, or the corner between two or more of them; another one would be the round of an
    edge that isn't listed.
    """
    checks, others, ways = entry.pop("_rounded")
    try:
        faces = _feature_faces(feature)
        if not faces:
            raise Unsupported("fillet of picked faces: Fusion doesn't give the faces the fillet made")
        explained = set()
        for point, middles in checks:
            hits = {i for i, face in enumerate(faces) for middle, normal in middles if _on_face(face, middle, normal)}
            if len(hits) != 1:
                raise Unsupported("fillet of picked faces: no face of the result shows that the edge at "
                                  f"({', '.join(f'{v:g}' for v in point)}) mm was rounded")
            explained |= hits
        for i, face in enumerate(faces):
            if i in explained:
                continue
            beside = {j for edge in items(getattr(face, "edges", None)) for other in items(getattr(edge, "faces", None))
                      for j in explained if _same_entity(other, faces[j])}
            # The round of an edge that isn't listed can also lie between two others. That edge then
            # ends where they do. The test is a loose one, so a curved round is seen too.
            if len(beside) < 2 or others is None or any(
                    _on_face(face, middle, normal, max(away / 2, _ROUND_TOLERANCE_MM), .1)
                    for away, middles in others for middle, normal in middles):
                raise Unsupported("fillet of picked faces: the fillet also made a face that none of the "
                                  "edges of the picked faces explains")
    except ImportError:
        raise Unsupported("fillet of picked faces: Fusion cannot measure the finished faces to check which edges were rounded") from None
    except (AttributeError, RuntimeError, TypeError) as exc:
        raise Unsupported(f"fillet of picked faces: the faces the fillet made can't be read: {exc}") from exc
    _name_ways(entry, ways)


_UNSPLIT = "the edges it {} on this part can't be worked out: "


def _rounding(feature, kind):
    """The one radius or distance (cm) of a fillet or chamfer whose other edges can be worked out."""
    sets = items(getattr(feature, "edgeSets", None))
    wanted = "ConstantRadiusFilletEdgeSet" if kind == "fillet" else "EqualDistanceChamferEdgeSet"
    why = _UNSPLIT.format("rounds" if kind == "fillet" else "cuts")
    if not sets or any(type_name(es) != wanted for es in sets) or (kind == "fillet" and (
            getattr(feature, "isG2", False) or getattr(feature, "isRollingBallCorner", True) is False
            or any(getattr(es, "isChordLength", False) or int(getattr(es, "continuity", 1) or 1) != 1
                   or abs((param_value(getattr(es, "tangencyWeight", None)) or 1) - 1) > 1e-9 for es in sets))):
        raise Unsupported(why + "only a plain constant radius or equal distance can be")
    sizes = [param_value(es.radius if kind == "fillet" else es.distance) for es in sets]
    if not all(size and size > 0 and abs(size - sizes[0]) <= 1e-9 for size in sizes):
        raise Unsupported(why + "its sets don't all have the same size")
    return formulas.only(sizes)


def _chamfer_middles(edge, distance):
    """Like _round_middles, for the flat of an equal-distance chamfer."""
    point = units.point3_mm(edge.pointOnEdge)
    faces = items(getattr(edge, "faces", None))
    if len(faces) != 2:
        return None
    a, b = (_outward(face, edge.pointOnEdge) for face in faces)
    if math.dist(a, b) < _SMOOTH:
        return None
    unit = geometry.normalize([p + q for p, q in zip(a, b)])
    away = distance * math.dist(a, b) / 2
    return [([p - way * away * u for p, u in zip(point, unit)], unit) for way in (1, -1)]


def _edge_line(edge):
    """Points along an edge, in mm, and its middle point."""
    evaluator = edge.evaluator
    ok, low, high = evaluator.getParameterExtents()
    if ok:
        ok, middle = evaluator.getPointAtParameter((low + high) / 2)
    if ok:
        ok, points = evaluator.getStrokes(low, high, 1e-6)
    if not ok or len(points) < 2:
        raise Unsupported("an edge can't be evaluated")
    return [units.point3_mm(point) for point in points], units.point3_mm(middle)


def _on_line(point, line):
    for a, b in zip(line, line[1:]):
        along = _sub(b, a)
        length = _dot(along, along)
        share = max(0.0, min(1.0, _dot(_sub(point, a), along) / length)) if length else 0.0
        if math.dist(point, [p + share * q for p, q in zip(a, along)]) <= _ROUND_TOLERANCE_MM:
            return True
    return False


def _blends(body, kind, size):
    """The body's faces that could be the round (cylinders of the radius) or flat of a step."""
    if kind == "chamfer":
        return [face for face in items(body.faces) if type_name(face.geometry) == "Plane"]
    return [face for face in items(body.faces) if type_name(face.geometry) == "Cylinder"
            and abs(face.geometry.radius - size) <= 1e-6]


def find_rounding(feature, tid, name, kind, bodies):
    """The entry of a fillet or chamfer for a part whose edges the step doesn't list, from the part's
    changed `bodies` just before it. `settle_rounding` finds the edges just after it."""
    why = _UNSPLIT.format("rounds" if kind == "fillet" else "cuts")
    try:
        size = _rounding(feature, kind)
        corner = int(getattr(feature, "cornerType", 0) or 0) if kind == "chamfer" else 0
        meet = {0: 0, 1: 0, 2: 3}.get(corner, 2)  # how many edges at a vertex have a corner of another shape
        found = []
        for body in bodies:
            edges = []
            for edge in items(body.edges):
                try:
                    middles = (_round_middles if kind == "fillet" else _chamfer_middles)(edge, units.cm_to_mm(size))
                except Unsupported:
                    middles = []  # nothing can prove this one
                if middles is not None:
                    ends = [units.point3_mm(v.geometry) for v in (edge.startVertex, edge.endVertex)] if meet else []
                    edges.append((units.point3_mm(edge.pointOnEdge), _edge_line(edge)[1], middles, ends))
            found.append((str(body.name), edges, len(_blends(body, kind, size))))
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        raise Unsupported(f"{why}the bodies just before it can't be read: {exc}") from exc
    entry = {"id": tid, "name": name, "kind": kind, "suppressed": False, "_derived": (size, found, meet)}
    if kind == "fillet":
        entry.update(edge_sets=[{"radius_mm": units.cm_to_mm(size), "edges": []}], tangent_chain=False)
    else:
        entry.update(distance_mm=units.cm_to_mm(size), edges=[])
    from . import unpicked_blend
    from types import SimpleNamespace
    try:
        entry["_round_before"] = unpicked_blend._bodies(SimpleNamespace(bRepBodies=bodies), True, True)
    except (Unsupported, AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        pass  # The existing proof can still work when the fuller snapshot cannot be read.
    from . import shared_blends
    entry["_round_hints"] = shared_blends.hints(feature)
    return entry


def settle_rounding(entry, bodies, ctx=None):
    """Keep all earlier readings first; append the additional shared-edge readings."""
    from . import shared_blends
    before, derived = entry.get("_round_before"), entry["_derived"]
    listed = entry.pop("_round_hints", ((), False))
    refused = None
    try:
        certain = _rounding_readings(entry, bodies, ctx)
    except Unsupported as why:
        refused, certain = why, False
    if entry.pop("_round_trial_refused", False):
        # An earlier reading is available, but this pass does not allow trials.
        # Leave its refusal intact; the trial pass will append the new readings.
        raise refused
    if certain or before is None or derived[2]:
        if refused is not None:
            raise refused
        return
    try:
        readings = shared_blends.readings(before, bodies, derived[0], entry["kind"], listed)
    except shared_blends._FAILED as why:
        if refused is not None:
            if isinstance(refused, NothingHere):
                # Keep the specific no-change result only when the added reader
                # also found no changed edge, rather than an unexplained face.
                if str(why) == "no edge of this part's solid bodies is gone after it":
                    raise refused
            raise Unsupported(f"{refused}; {why}") from None
        return  # No new reading must disturb an existing trial.
    if refused is not None:
        row, proven = readings.pop(0)
        if not proven and not _tries(ctx, entry["name"], str(refused)):
            raise refused
        entry.update(row)
    own = {k: v for k, v in entry.items() if not k.startswith("_") and k != "other_ways"}
    fields = ("edge_sets", "edges", "distance_mm", "tangent_chain")
    known = [own] + [step for way in entry.get("other_ways", []) for step in way["steps"]]
    for row, _ in readings:
        candidate = {**own, **row}
        if any(all(candidate.get(k) == old.get(k) for k in fields) for old in known):
            continue
        entry.setdefault("other_ways", []).append({
            "if_shape_differs": True,
            "note": "shared edges placed on this part are tried only when the rebuilt body matches",
            "steps": [candidate]})
        known.append(candidate)
        if len(candidate.get("edge_sets", ())) > 1:
            # It explains a round that every reading with one radius leaves out. Those can't match, and a later
            # step would stop at the sharp edge without another way of this one being tried. So it comes first.
            way = entry["other_ways"].pop()
            way["steps"] = [own]
            entry.update({key: candidate[key] for key in fields if key in candidate})
            entry["other_ways"].insert(0, way)


def _rounding_readings(entry, bodies, ctx=None):
    """Keep the original proof, or offer a reading from new rounds for a checked trial."""
    before = entry.pop("_round_before", None)
    derived = entry["_derived"]
    if before is None:
        _settle_rounding(entry, bodies, ctx)
        return True
    try:
        _settle_rounding(entry, bodies, ctx, trying=False)
    except Unsupported as refused:
        from . import unpicked_blend
        failed = (Unsupported, ImportError, AttributeError, KeyError, RuntimeError, TypeError, ValueError, ArithmeticError)
        try:
            if entry["kind"] != "fillet":
                raise Unsupported(str(refused))  # only rounds have the stricter reading
            row, ways = unpicked_blend.other_part_rounds(before, bodies, derived[0])
        except failed as why:
            try:
                row, certain = unpicked_blend.other_part_blends(before, bodies, derived[0], entry["kind"])
            except failed:
                if isinstance(why, NothingHere):
                    raise why from None
                entry["_derived"] = derived
                _settle_rounding(entry, bodies, ctx)  # the edges that are gone can still be tried
                return False
            if not _tries(ctx, entry["name"], str(refused)):
                entry["_round_trial_refused"] = True
                raise refused
            entry.update(row)
            if certain is not None:
                entry["other_ways"] = [{
                    "if_shape_differs": True,
                    "note": "only the edges whose new faces and borders prove them are tried",
                    "steps": [{**entry, **certain}]}]
            return False
        if not _tries(ctx, entry["name"], str(refused)):
            entry["_round_trial_refused"] = True
            raise refused
        entry.update(row)
        _name_ways(entry, ways)
        alternatives = entry.get("other_ways", [])
        if alternatives:
            most = max(len(step["edge_sets"][0]["edges"])
                       for way in alternatives for step in way["steps"])
            for way in alternatives:
                for step in way["steps"]:
                    step["tangent_chain"] = len(step["edge_sets"][0]["edges"]) < most
        return False
    return True


def _settle_rounding(entry, bodies, ctx=None, trying=True):
    """The edges that are gone from the part's `bodies` just after the step are the ones it rounded,
    if its new faces prove it: as many as edges, each where one edge's round or flat belongs."""
    size, found, meet = entry.pop("_derived")
    kind = entry["kind"]
    why = _UNSPLIT.format("rounds" if kind == "fillet" else "cuts")
    after = {str(body.name): body for body in bodies}
    points = []
    try:
        for name, edges, before in found:
            if name not in after:
                raise Unsupported(f"{why}{name} is gone after it")
            lines = [_edge_line(edge)[0] for edge in items(after[name].edges)]
            gone = [(point, middles, ends) for point, middle, middles, ends in edges
                    if not any(_on_line(middle, line) for line in lines)]
            if meet and _edges_meet([ends for *_, ends in gone], meet):
                raise Unsupported(why + "they meet at a corner that is neither the default nor the mitered kind")
            faces = _blends(after[name], kind, size)
            hits = [{i for i, face in enumerate(faces) for middle, normal in middles
                     if _on_face(face, middle, normal)} for _, middles, _ in gone]
            if (not gone or len(faces) - before != len(gone) or any(len(hit) != 1 for hit in hits)
                    or len(set().union(*hits)) != len(gone)):
                said = f"{why}the faces of {name} after it don't prove them"
                if not trying or not gone or not _tries(ctx, entry["name"], said):
                    raise Unsupported(said)
            points += [point for point, _, _ in gone]
    except ImportError:
        raise Unsupported(why + "Fusion cannot measure the finished faces to check the result") from None
    except (AttributeError, RuntimeError, TypeError) as exc:
        raise Unsupported(f"{why}the bodies just after it can't be read: {exc}") from exc
    if kind == "fillet":
        entry["edge_sets"][0]["edges"] = [{"point": point} for point in points]
    else:
        entry["edges"] = points


_VARIABLE = "variable radius fillet: "


def _variable_radii(edge_set):
    """The radii of a variable set as [(position, radius in mm)], from its start (0) to its end (1).
    One radius all along comes back as that radius alone: [(0, radius)]."""
    if getattr(edge_set, "startRadius", None) is None or getattr(edge_set, "endRadius", None) is None:
        raise Unsupported(_VARIABLE + "Fusion doesn't give the radius at both ends")
    first, last = (units.cm_to_mm(param_value(r)) for r in (edge_set.startRadius, edge_set.endRadius))
    between = [units.cm_to_mm(param_value(r)) for r in items(getattr(edge_set, "midRadii", None))]
    positions = [param_value(p) for p in items(getattr(edge_set, "midPositions", None))]
    if len(positions) != len(between):
        raise Unsupported(f"{_VARIABLE}Fusion doesn't give one position for each radius between the ends "
                          f"(radii: {len(between)}, positions: {len(positions)})")
    if min(first, last, *between) < 0 or max(first, last) <= 0:
        raise Unsupported(_VARIABLE + "at least one of its ends needs a radius above 0")
    if all(abs(r - first) <= 1e-9 for r in (last, *between)):
        return [(0.0, first)]
    if any(r <= 0 for r in between):
        raise Unsupported(_VARIABLE + "a radius of 0 between the ends isn't supported, only one at an end")
    radii = [(0.0, first), *sorted(zip(positions, between)), (1.0, last)]
    if len(radii) > 100 or any(b[0] - a[0] <= 1e-9 for a, b in zip(radii, radii[1:])):
        raise Unsupported(_VARIABLE + "the positions of the radii between the ends aren't separate shares of "
                          "the length from 0 to 1")
    slope = last - first
    if all(abs(r - first - slope * t) <= 1e-9 for t, r in radii):
        return [radii[0], radii[-1]]  # the ones between change nothing
    return radii


class _RoundedEdge:
    """A straight edge or an arc that a changing radius runs along, from the point `start` to `end` (mm).

    `at` gives a place by its share of the length. The two faces beside the edge have to run straight
    away from it: flat ones beside a line, and flat, cylindrical, or conical ones beside an arc. A round
    that rolls along the edge then has its place in the plane square to the edge, like one between two
    flat faces.
    """

    def __init__(self, edge, start, end):
        self.edge, self.start, self.end = edge, start, end
        curve = getattr(edge, "geometry", None)
        self.kind, self.axis, self.turn = type_name(curve), None, 0.0
        self.length, self.normals, self.may_be_split = math.dist(start, end), None, False
        if self.kind != "Arc3D":
            return
        center, axis = getattr(curve, "center", None), getattr(curve, "normal", None)
        if center is None or axis is None:
            raise Unsupported(_VARIABLE + "Fusion doesn't give the center and the axis of an arc it runs along")
        self.center, self.axis = units.point3_mm(center), geometry.normalize(units.vector3(axis))
        middle, reach = _edge_line(edge)[1], math.dist(self.center, start)
        if any(abs(math.dist(self.center, point) - reach) > _ROUND_TOLERANCE_MM
               or abs(geometry.dot(_sub(point, self.center), self.axis)) > _ROUND_TOLERANCE_MM
               for point in (start, middle, end)):
            raise Unsupported(_VARIABLE + "the ends of an arc it runs along don't lie on that arc")
        self.turn = self._angle(end)
        if self._angle(middle) > self.turn:  # it runs the other way around the axis
            self.turn -= 2 * math.pi
        self.length = reach * abs(self.turn)

    def _angle(self, point):
        a, b = _sub(self.start, self.center), _sub(point, self.center)
        return math.atan2(geometry.dot(self.axis, geometry.cross(a, b)), geometry.dot(a, b)) % (2 * math.pi)

    def _turned(self, vector, angle):
        if self.axis is None:
            return list(vector)
        c, s, along = math.cos(angle), math.sin(angle), geometry.dot(self.axis, vector)
        return [c * v + s * w + (1 - c) * along * n
                for v, w, n in zip(vector, geometry.cross(self.axis, vector), self.axis)]

    def at(self, share):
        """The point (mm) at a share of the length, and the direction of the edge there."""
        if self.axis is None:
            run = _sub(self.end, self.start)
            return [p + share * v for p, v in zip(self.start, run)], geometry.normalize(run)
        arm = self._turned(_sub(self.start, self.center), share * self.turn)
        way = geometry.normalize(geometry.cross(self.axis, arm))
        return [c + v for c, v in zip(self.center, arm)], way if self.turn > 0 else geometry.negate(way)

    def read_sides(self):
        """Read what the two faces beside the edge show, before the round replaces it: their outward
        normals, and whether SolidCraft can have the seam of a round face on this arc, which makes two
        edges of it."""
        faces = items(getattr(self.edge, "faces", None))
        kinds = ("Plane",) if self.axis is None else ("Plane", "Cylinder", "Cone")
        if len(faces) != 2 or any(type_name(getattr(face, "geometry", None)) not in kinds for face in faces):
            raise Unsupported(_VARIABLE + "where its radii are can only be proven between two flat faces" + (
                "" if self.axis is None else ", or along an arc between flat, cylindrical, and conical faces"))
        normals = [_outward(face, self.edge.pointOnEdge) for face in faces]
        if math.dist(*normals) < _SMOOTH or 1 + geometry.dot(*normals) < _SMOOTH:
            raise Unsupported(_VARIABLE + "the two faces beside one of its edges don't meet at an angle")
        if self.axis is not None:
            back = -self._angle(units.point3_mm(self.edge.pointOnEdge))
            normals = [self._turned(normal, back) for normal in normals]
            self.may_be_split = abs(self.turn) > math.pi + 1e-6 or any(
                self._goes_around(face) for face in faces if type_name(face.geometry) != "Plane")
        if any(abs(geometry.dot(normal, self.at(0)[1])) > _SMOOTH for normal in normals):
            raise Unsupported(_VARIABLE + "the faces beside one of its edges don't run straight away from it")
        self.normals = normals

    def sides(self, share):
        return [self._turned(normal, share * self.turn) for normal in self.normals]

    def _goes_around(self, face):
        """Whether the face has a border all around the axis, but for a gap of 3 degrees at most."""
        angles = sorted(self._angle(point) for edge in items(face.edges) for point in _edge_line(edge)[0])
        gaps = [b - a for a, b in zip(angles, angles[1:] + [angles[0] + 2 * math.pi])] if angles else []
        return not gaps or max(gaps) < math.radians(3)



class _SampledRoundedEdge(_RoundedEdge):
    """A trial only: chord lengths locate samples without claiming an exact curve law."""

    def __init__(self, row):
        self.__dict__.update(row.__dict__)
        self.line, _ = _edge_line(self.edge)
        if math.dist(self.line[-1], self.start) < math.dist(self.line[0], self.start):
            self.line.reverse()
        self.lengths = [0.0]
        for a, b in zip(self.line, self.line[1:]):
            self.lengths.append(self.lengths[-1] + math.dist(a, b))
        self.length = self.lengths[-1]
        if not math.isfinite(self.length) or self.length <= 0:
            raise Unsupported("an edge can't be evaluated")

    def at(self, share):
        distance = share * self.length
        i = next((i for i in range(len(self.line) - 1)
                  if self.lengths[i + 1] > distance), len(self.line) - 2)
        a, b = self.line[i:i + 2]
        run = _sub(b, a)
        size = math.dist(a, b)
        fraction = (distance - self.lengths[i]) / size
        return [p + fraction * v for p, v in zip(a, run)], geometry.normalize(run)

    def sides(self, share):
        point, _ = self.at(share)
        import adsk.core
        point = adsk.core.Point3D.create(*[v / units.CM_TO_MM for v in point])
        faces = items(self.edge.faces)
        if len(faces) != 2:
            raise Unsupported("an edge can't be evaluated")
        return [_outward(face, point) for face in faces]

    def parameter_share(self, share):
        evaluator = self.edge.evaluator
        ok, low, high = evaluator.getParameterExtents()
        if not ok:
            raise Unsupported("an edge can't be evaluated")
        ok, point = evaluator.getPointAtParameter(low + share * (high - low))
        if not ok:
            raise Unsupported("an edge can't be evaluated")
        point = units.point3_mm(point)
        choices = []
        for i, (a, b) in enumerate(zip(self.line, self.line[1:])):
            run = _sub(b, a)
            size = geometry.dot(run, run)
            if not size:
                continue
            t = max(0.0, min(1.0, geometry.dot(_sub(point, a), run) / size))
            near = [p + t * v for p, v in zip(a, run)]
            choices.append((math.dist(point, near), (self.lengths[i] + t * math.sqrt(size)) / self.length))
        return min(choices)[1]


def _curve_trial(chain, radii, ctx):
    """Keep the existing chain checks. A chain that can't be tried says what stopped it."""
    try:
        sampled = [(_SampledRoundedEdge(edge) if edge.kind not in ("Line3D", "Arc3D") else edge)
                   for edge in chain]
        _chain_proof(sampled, radii, False, False, ctx, trial=True)
        return sampled
    except (Unsupported, AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError) as why:
        said = str(why).removeprefix(_VARIABLE) if isinstance(why, Unsupported) else type(why).__name__
        raise Unsupported(_VARIABLE + "where its radii are can only be proven along straight edges and arcs, and "
                          f"it can't be tried along its curves: {said}") from None


def _open_chains(edges):
    """The chains that these edges make, in the order of their first edges, each as its edges from one
    end to the other. Every chain has two ends."""
    left = []
    for edge in edges:
        ends = [getattr(edge, key, None) for key in ("startVertex", "endVertex")]
        if None in ends or geometry.close(*(units.point3_mm(vertex.geometry) for vertex in ends)):
            raise Unsupported(_VARIABLE + "a closed edge has no end that the radii could start from")
        left.append((edge, *(units.point3_mm(vertex.geometry) for vertex in ends)))
    chains = []
    while left:
        group = [left.pop(0)]
        for _, *own in group:  # it grows while it is read
            near = [row for row in left if any(geometry.close(a, b) for a in own for b in row[1:])]
            group += near
            left = [row for row in left if not any(row is other for other in near)]
        points = [point for _, *ends in group for point in ends]
        counts = [sum(geometry.close(point, other) for other in points) for point in points]
        if max(counts) > 2:
            raise Unsupported(_VARIABLE + "its edges branch, so they have no single length that the radii run along")
        loose = [point for point, count in zip(points, counts) if count == 1]
        if not loose:
            raise Unsupported(_VARIABLE + "its edges close on themselves, so they have no end that the radii "
                              "could start from")
        # Begin where the first pick begins, if that is an end of the chain.
        at = next((point for point in loose if geometry.close(point, group[0][1])), loose[0])
        chain = []
        while group:
            found = next(row for row in group if any(geometry.close(at, end) for end in row[1:]))
            group = [row for row in group if row is not found]
            edge, start, end = found
            if not geometry.close(at, start):
                start, end = end, start  # the edge runs against the chain
            chain.append(_RoundedEdge(edge, start, end))
            at = end
        chains.append(chain)
    return chains


def _law_fields(radii, start, end):
    """The fields of a variable fillet whose radii run from the point `start` to `end`."""
    if radii[0][1] <= 0:
        # The schema has the 0 at the far end. Read from there, the radii are the same.
        radii, start = [(1.0 - position, radius) for position, radius in reversed(radii)], end
    return radii[0][1], {"radius2_mm": radii[-1][1], "start": start,
                         **({"mid": [list(row) for row in radii[1:-1]]} if len(radii) > 2 else {})}


def _read_chain_sides(chain):
    """Read the faces beside every edge of a chain. They have to go on smoothly from edge to edge."""
    for edge in chain:
        edge.read_sides()
    for one, other in zip(chain, chain[1:]):
        (a, b), after = one.sides(1), other.sides(0)
        if not any(math.dist(a, c) <= _SMOOTH and math.dist(b, d) <= _SMOOTH for c, d in (after, after[::-1])):
            raise Unsupported(_VARIABLE + "the faces beside its edges don't go on smoothly from one edge to the next")


def _variable_fillets(edge_set, picks, radii, feature, suppressed, ctx):
    """[(a point on the first edge, the start radius, the fields)] of a set with a changing radius, one
    for each chain of its edges.

    SolidCraft runs the radii along one edge, or along its whole open tangent chain. See
    `_solidcraft_positions` for where it puts them.

    Fusion states no end that a chain starts from, and not what it measures a position along.
    `settle_variable_fillets` proves both from the finished round. A single straight edge without radii
    between its ends is taken to run from its start vertex, unless its round shows the other end.
    """
    if len(picks) == 1 and getattr(picks[0], "tangentiallyConnectedEdges", None) is None:
        edges = picks
    else:
        edges = _fillet_set_edges(edge_set, feature, _VARIABLE[:-2], ctx)
    chains = _open_chains(edges)
    found = []
    for chain in chains:
        picked = next(edge for edge in edges if any(edge is known.edge for known in chain))
        radius, law = _law_fields(radii, chain[0].start, chain[-1].end)
        guess = None
        try:
            proof = _chain_proof(chain, radii, len(chains) > 1, suppressed, ctx)
        except Unsupported as why:
            if suppressed or getattr(ctx, "read_only", False) or not _tries(ctx, str(getattr(feature, "name", "")), str(why)):
                raise
            if any(edge.kind not in ("Line3D", "Arc3D") for edge in chain):
                chain = _curve_trial(chain, radii, ctx)
            proof, guess = None, (radii, chain)
        found.append((units.point3_mm(picked.pointOnEdge), radius, {
            "fillet_type": "variable", "tangent_chain": len(chain) > 1, **law,
            **({"_law": proof} if proof else {}), **({"_guess": guess} if guess else {})}))
    return found


def _one_tangent_chain(chain):
    """Whether Fusion itself says that these edges continue each other smoothly. It only knows the edge
    between a flat face and a round about another axis as a curve close to it, so that its ends can point
    a little beside the next edge."""
    return all(any(geometry.close(units.point3_mm(near.pointOnEdge), units.point3_mm(other.edge.pointOnEdge))
                   for near in items(getattr(one.edge, "tangentiallyConnectedEdges", None)))
               for one, other in zip(chain, chain[1:]))


def _chain_proof(chain, radii, several, suppressed, ctx, trial=False):
    """What `settle_variable_fillets` needs for this chain: (radii, chain, whether the step can't go
    without the proof). None for an edge whose round can't show anything and doesn't have to."""
    hidden = suppressed or getattr(ctx, "read_only", False)
    if len(chain) == 1 and len(radii) == 2 and not several and chain[0].kind in ("", "Line3D"):
        if chain[0].kind and not hidden:
            try:
                _read_chain_sides(chain)
                return radii, chain, False
            except (AttributeError, RuntimeError, TypeError, Unsupported):
                pass  # its round can't show the start
        return None
    if not trial and any(edge.kind not in ("Line3D", "Arc3D") for edge in chain):
        raise Unsupported(_VARIABLE + "where its radii are can only be proven along straight edges and arcs")
    if (any(math.dist(one.at(1)[1], other.at(0)[1]) > _SMOOTH for one, other in zip(chain, chain[1:]))
            and not (trial and _one_tangent_chain(chain))):
        raise Unsupported(_VARIABLE + "its edges meet at a corner, and SolidCraft runs the radii only along edges "
                          "that continue each other smoothly")
    if len(chain) > 1:
        # SolidCraft follows the whole chain, so the step has to as well.
        points = [units.point3_mm(row.edge.pointOnEdge) for row in chain]
        for row in chain:
            connected = getattr(row.edge, "tangentiallyConnectedEdges", None)
            if connected is None:
                raise Unsupported(_VARIABLE + "its tangent chain can't be read")
            if not all(any(geometry.close(units.point3_mm(other.pointOnEdge), known) for known in points)
                       for other in items(connected)):
                raise Unsupported(_VARIABLE + "its edges are only a part of their tangent chain, and SolidCraft "
                                  "runs the radii along the whole one")
    if hidden:
        raise Unsupported(_VARIABLE + "only the finished round shows where its radii are, and "
                          + ("the step is suppressed" if suppressed else "in a linked design the edges can't be read "
                             "together with it"))
    if not trial:
        _read_chain_sides(chain)
    return radii, chain, True


def _radius_at(radii, position, smooth):
    """The radius that SolidCraft gives a position between 0 and 1: straight between the radii, or
    `smooth`, as cubic pieces that take their slope at each radius from its two neighbors."""
    i = next(i for i in range(len(radii) - 1) if position <= radii[i + 1][0])
    (t0, r0), (t1, r1) = radii[i], radii[i + 1]
    length = t1 - t0
    u = (position - t0) / length
    if not smooth:
        return r0 + (r1 - r0) * u

    def slope(k):
        (a, low), (b, high) = radii[max(k - 1, 0)], radii[min(k + 1, len(radii) - 1)]
        return (high - low) / (b - a) * length
    return ((1 + 2 * u) * (1 - u) ** 2 * r0 + u * (1 - u) ** 2 * slope(i)
            + u * u * (3 - 2 * u) * r1 + u * u * (u - 1) * slope(i + 1))


# SolidCraft holds an arc as pieces of up to 91 degrees, each a rational curve of degree 2. Its speed is
# the slowest at the ends of a piece and the fastest in the middle, by cos(a quarter of the angle) ** 2.
_ARC_SPEED = math.cos(math.radians(91 / 4)) ** 2


def _why_loose(chain, radii, smooth):
    """Why SolidCraft doesn't place the radii by the length of this chain, or None when it does."""
    if all(edge.axis is None for edge in chain):
        return None
    if len(chain) > 1:
        return ("it gives each edge of a chain a share by the inner form of its curve, and the form of an arc "
                "isn't known here")
    if len(radii) > 2 and not smooth:
        return ("it places a sharp change of the radius on an arc by the inner form of the curve, which isn't "
                "known here")
    if chain[0].may_be_split:
        return "the arc is on a face that goes all the way around, whose seam can split the edge in SolidCraft"
    return None


def _solidcraft_positions(chain, number, share, loose):
    """The least and the greatest position (0 to 1) that SolidCraft can give the place at this share of
    the length of edge `number`.

    As SolidCraft 0.71 does it: along one edge, a position is a share of the length. In a chain, each
    edge gets a part of the positions as large as the interval of its curve, scaled so that the speeds
    of two curves agree where they meet, and by length inside its part. For straight edges that is the
    length again. For an arc, it depends on how the arc is cut into pieces. The same goes for an arc
    with a sharp change of the radius inside it, which is read along the curve's own interval.
    """
    before, after, slack = [0.0, 0.0], [0.0, 0.0], 1.0
    for i, edge in enumerate(chain):
        if loose and edge.axis is not None:
            slack *= _ARC_SPEED
        part = 1.0 if i < number else 0.0 if i > number else share
        for side, own in ((before, part), (after, 1 - part)):
            side[0] += edge.length * own * slack
            side[1] += edge.length * own / slack
    return before[0] / (before[0] + after[1]), before[1] / (before[1] + after[0])


def _proof_places(chain, radii):
    """Where the finished round is measured, as (number of the edge, share of its length): at three
    places between any two radii, counted from either end, and at three on each edge."""
    places = {(i, share) for i in range(len(chain)) for share in (.25, .5, .75)}
    total = sum(edge.length for edge in chain)
    for (a, _), (b, _) in zip(radii, radii[1:]):
        for position in (a + (b - a) * share for share in (.25, .5, .75)):
            for along in (position * total, (1 - position) * total):
                for i, edge in enumerate(chain):
                    if along <= edge.length or i == len(chain) - 1:
                        places.add((i, round(min(along / edge.length, 1.0), 9)))
                        break
                    along -= edge.length
    return sorted(places)


def _measured_radius(edge, share, way, borders):
    """The radius (mm) that the borders of the finished round show at a share of the edge's length, or
    None. `way` is 1 for an edge that sticks out and -1 for one that goes in.

    In the plane square to the edge, a ball that touches both faces has its center at
    C = P -/+ r (a + b) / (1 + a.b), and touches them at C +/- r a and C +/- r b. So on each face, the
    border is at r times a known step from the edge. This also holds while the radius changes.
    """
    at, along = edge.at(share)
    a, b = edge.sides(share)
    deep = 1 + geometry.dot(a, b)
    shown = []
    for side in (a, b):
        step = [way * (n - (u + v) / deep) for n, u, v in zip(side, a, b)]
        size, radii = geometry.dot(step, step), []
        for line in borders:
            heights = [geometry.dot(_sub(point, at), along) for point in line]
            for p, q, low, high in zip(line, line[1:], heights, heights[1:]):
                if low * high > 0 or low == high:
                    continue
                cut = _sub([u + (v - u) * low / (low - high) for u, v in zip(p, q)], at)
                radius = geometry.dot(cut, step) / size
                if radius > 1e-6 and math.dist(cut, [radius * v for v in step]) <= _ROUND_TOLERANCE_MM:
                    radii.append(radius)
        shown.append(radii)
    return min(((r + s) / 2 for r in shown[0] for s in shown[1] if abs(r - s) <= _ROUND_TOLERANCE_MM), default=None)


def _worst_place(chain, radii, places, shown, smooth, backward):
    """How well the measured radii fit SolidCraft's: (how far one is outside of what SolidCraft can have,
    (the greatest difference that SolidCraft can have, its place, the measured radius there, the least and
    the greatest radius of SolidCraft there, why these two differ))."""
    why, rows = _why_loose(chain, radii, smooth), []
    for (number, share), radius in zip(places, shown):
        low, high = _solidcraft_positions(chain, number, share, why is not None)
        if backward:
            low, high = 1 - high, 1 - low
        low, high = max(low, 0.0), min(high, 1.0)
        spots = [low, high, *(t for t, _ in radii if low < t < high)]
        if smooth and why:
            spots += [low + (high - low) * i / 16 for i in range(1, 16)]
        given = [_radius_at(radii, spot, smooth) for spot in spots]
        rows.append((max(abs(radius - r) for r in given), (number, share), radius, min(given), max(given), why))
    outside = max(max(least - radius, radius - greatest, 0.0) for _, _, radius, least, greatest, _ in rows)
    return outside, max(rows, key=lambda row: row[0])


def _place_words(edge, share):
    return "({:.3f}, {:.3f}, {:.3f})".format(*edge.at(share)[0])


def _prove_radii(chain, radii, borders):
    """(whether the radii run from the end of the chain, whether they change smoothly), where the
    finished round and SolidCraft's agree within a thousandth of a millimeter at every place."""
    places = _proof_places(chain, radii)
    tries = [[_measured_radius(chain[i], share, way, borders) for i, share in places] for way in (1, -1)]
    shown = min(tries, key=lambda found: found.count(None))
    if None in shown:
        number, share = places[shown.index(None)]
        raise Unsupported(f"{_VARIABLE}the borders of the finished round don't show its radii at "
                          f"{_place_words(chain[number], share)}")
    best = None
    for smooth in (False, True) if len(radii) > 2 else (False,):
        for backward in (False, True):
            outside, worst = _worst_place(chain, radii, places, shown, smooth, backward)
            if worst[0] <= _ROUND_TOLERANCE_MM:
                return backward, smooth
            # Without a proof, report the reading that fits best.
            if best is None or (outside, worst[0]) < best[:2]:
                best = outside, worst[0], worst
    _, (number, share), radius, low, high, why = best[2]
    text = (f"{_VARIABLE}at {_place_words(chain[number], share)}, the finished round in Fusion has a radius of "
            f"{radius:.4f} mm, and SolidCraft's ")
    raise Unsupported(text + (f"would have {low:.4f} mm" if why is None else
                              f"is only known to be from {low:.4f} to {high:.4f} mm: {why}"))


def _law_ways(step, radii, chain):
    """The other ways to run the radii of a variable fillet: from the other end, and changing smoothly."""
    ways, start, end = [], chain[0].start, chain[-1].end
    for smooth in (False, True) if len(radii) > 2 else (False,):
        for ends in ((start, end), (end, start)):
            own = {key: value for key, value in step.items()
                   if key not in ("mid", "smooth", "start", "radius2_mm", "other_ways", "_more_steps", "_guess")}
            radius, law = _law_fields(radii, *ends)
            own["edge_sets"] = [{**step["edge_sets"][0], "radius_mm": radius}]
            own.update(law, **({"smooth": True} if smooth else {}))
            ways.append({"steps": [own], "if_shape_differs": True,
                         "note": f"Info: {step['name']}: its radii run another way than read first"})
    return ways[1:]



def _curve_parameter_law(chain, radii, backward):
    """A trial law with length shares between edges and parameter shares inside each edge.

    Fusion gives no parameter for a whole chain. Keep its measured lengths as the edge intervals,
    and try each edge's own parameter inside its interval, walking from either end of the chain.
    """
    walked = list(reversed(chain)) if backward else chain
    total = sum(edge.length for edge in walked)
    converted = []
    for position, radius in radii:
        distance, before = position * total, 0.0
        for number, edge in enumerate(walked):
            if distance <= edge.length or number == len(walked) - 1:
                share = min(distance / edge.length, 1.0)
                if 0 < share < 1 and edge.kind != "Line3D":
                    sampled = edge if isinstance(edge, _SampledRoundedEdge) else _SampledRoundedEdge(edge)
                    # The evaluator's low parameter can be at either end of the walked edge.
                    reverse_parameter = (sampled.parameter_share(0) > .5) != backward
                    share = sampled.parameter_share(1 - share if reverse_parameter else share)
                    if backward:
                        share = 1 - share
                converted.append(((before + share * edge.length) / total, radius))
                break
            distance -= edge.length
            before += edge.length
    if any(not math.isfinite(t) for t, _ in converted) or any(
            b[0] - a[0] <= 1e-9 for a, b in zip(converted, converted[1:])):
        raise Unsupported("an edge can't be evaluated")
    return converted


def _curve_law_ways(step, radii, chain, borders=()):
    """Keep the earlier curve readings first, then add parameter walks and smooth changes."""
    def reading(law, backward, smooth=False):
        own = {k: v for k, v in step.items()
               if k not in ("_guess", "other_ways", "_more_steps", "mid", "smooth", "start", "radius2_mm")}
        ends = (chain[0].start, chain[-1].end)
        radius, fields = _law_fields(law, *(ends[::-1] if backward else ends))
        own.update(fields, **({"smooth": True} if smooth else {}))
        own["edge_sets"] = [{**step["edge_sets"][0], "radius_mm": radius}]
        return {"steps": [own], "if_shape_differs": True,
                "note": f"Info: {step['name']}: its radii run another way than read first"}

    laws = [radii]
    # These were the original curve readings. Keep their order, including the border ranking.
    if len(chain) == 1:
        try:
            converted = [(chain[0].parameter_share(t), r) for t, r in radii]
        except (Unsupported, AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
            converted = radii
        if any(abs(a - b) > 1e-9 for (a, _), (b, _) in zip(radii, converted)):
            if all(b[0] - a[0] > 1e-9 for a, b in zip(converted, converted[1:])):
                laws.append(converted)
    ranked = []
    for law in laws:
        for backward in (False, True):
            score = math.inf
            try:
                places = _proof_places(chain, law)
                for direction in (1, -1):
                    shown = [_measured_radius(chain[i], share, direction, borders) for i, share in places]
                    if shown and None not in shown:
                        score = min(score, _worst_place(chain, law, places, shown, False, backward)[1][0])
            except (Unsupported, ImportError, AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
                pass
            ranked.append((score, reading(law, backward)))
    ways = [way for _, way in sorted(ranked, key=lambda row: row[0])]

    def append(way):
        own = dict(way["steps"][0])
        mid = own.pop("mid", [])
        for known in ways:
            row = dict(known["steps"][0])
            other_mid = row.pop("mid", [])
            if own == row and len(mid) == len(other_mid) and all(
                    abs(t - u) <= 1e-9 and r == s for (t, r), (u, s) in zip(mid, other_mid)):
                return
        ways.append(way)

    # _law_ways already supplies the reversed length law and smooth length laws.
    for way in _law_ways(step, radii, chain):
        append(way)
    for backward in (False, True):
        try:
            law = _curve_parameter_law(chain, radii, backward)
        except (Unsupported, AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
            continue  # The length readings remain usable without a readable parameter law.
        for smooth in (False, True) if len(radii) > 2 else (False,):
            append(reading(law, backward, smooth))
    return ways


def guess_variable_fillets(entry):
    """Give each variable fillet that nothing proves the other ways its radii can run."""
    for step in (entry, *entry.get("_more_steps", [])):
        guess = step.pop("_guess", None)
        if guess:
            radii, chain = guess
            if any(isinstance(edge, _SampledRoundedEdge) for edge in chain):
                ways = _curve_law_ways(step, radii, chain)
                step.update(ways[0]["steps"][0])
                step["other_ways"] = ways[1:]
            else:
                step["other_ways"] = _law_ways(step, *guess)


def settle_variable_fillets(feature, entry, ctx=None):
    """Prove from the finished round where the radii of each variable set in `entry` are, and from
    which end they run. The marker is just after the step. Where the proof isn't needed, a round
    that shows nothing leaves the set as it is. Returns the notes for the report.

    The distance from the edge to the two borders of the round shows the radius at a place.
    """
    notes = []
    steps = [(step, step.pop("_law")) for step in (entry, *entry.get("_more_steps", [])) if "_law" in step]
    borders = []
    try:
        borders = [_edge_line(edge)[0] for face in _feature_faces(feature) or [] for edge in items(face.edges)]
    except (AttributeError, RuntimeError, TypeError, Unsupported) as exc:
        if any(needed for _, (*_, needed) in steps):
            raise Unsupported(f"{_VARIABLE}the borders of the finished round can't be read: {exc}") from exc
    for step in (entry, *entry.get("_more_steps", [])):
        guess = step.get("_guess")
        if guess and any(isinstance(edge, _SampledRoundedEdge) for edge in guess[1]):
            ways = _curve_law_ways(step, *guess, borders)
            step.pop("_guess")
            step.update(ways[0]["steps"][0])
            step["other_ways"] = ways[1:]
    for step, (radii, chain, needed) in steps:
        try:
            backward, smooth = _prove_radii(chain, radii, borders)
        except Unsupported as why:
            if needed:
                if not _tries(ctx, entry["name"], str(why)):
                    raise
                step["_guess"] = radii, chain
            continue
        ends = (chain[0].start, chain[-1].end)
        for key in ("mid", "smooth"):
            step.pop(key, None)
        step["edge_sets"][0]["radius_mm"], law = _law_fields(radii, *(ends[::-1] if backward else ends))
        step.update(law, **({"smooth": True} if smooth else {}))
        if any(edge.axis is not None for edge in chain):
            notes.append(f"Info: {step['name']}: its radius changes along an arc, which needs SolidCraft 0.69 or "
                         "newer. An older one puts the radii in slightly different places")
    return notes


_OTHER_FILLETS = {
    "AsymmetricFilletEdgeSet": "fillet with a different radius on each side: only one radius is supported",
    "ChordLengthFilletEdgeSet": "chord length fillet: it has a width instead of a radius, which isn't supported",
}


def extract_fillet(feature, tid, name, suppressed, ctx):
    # SolidCraft's curvature section is restricted to straight edges between
    # planar faces, with an equivalent circular setback. Fusion section/radius
    # equivalence has not been established; corner="g2" is a different option.
    g2_reason = ("curvature (G2) fillet: not supported yet, because SolidCraft's curvature fillet "
                 "isn't the same shape as Fusion's")
    if bool(getattr(feature, "isG2", False)):
        raise Unsupported(g2_reason)
    fillet_type = int(getattr(feature, "filletFeatureType", 0) or 0)
    if fillet_type == 2:
        from . import full_round
        return full_round.extract(feature, tid, name, suppressed, ctx)
    if fillet_type == 1:
        return {"id": tid, "name": name, "kind": "fillet", "suppressed": suppressed,
                **_rule_fillet(feature, suppressed, ctx)}
    for edge_set in items(feature.edgeSets):
        if int(getattr(edge_set, "continuity", 1) or 1) != 1:
            raise Unsupported(g2_reason)
    options = {}
    if getattr(feature, "isRollingBallCorner", True) is False:
        if getattr(feature, "setbackVertices", None) is None:
            raise Unsupported("setback fillet: Fusion doesn't give the setback distances of its corners")
        corners = items(_required(feature, "setbackVertices"))
        if getattr(ctx, "own_part", None) is not None:
            raise Unsupported("setback fillet: its corners can't be split between the parts")
        options.update(corner="g2", setbacks=[])
        for corner in corners:
            distances = [units.cm_to_mm(param_value(d)) for d in items(_required(corner, "distances"))]
            if not distances or max(distances) - min(distances) > 1e-9:
                raise Unsupported("setback fillet: unequal per-edge distances; each corner needs one setback distance for all its edges")
            options["setbacks"].append(dict(vertex=units.point3_mm(_required(corner, "vertex").geometry),
                                            distance=formulas.only(distances)))
        if not corners:
            raise Unsupported("setback fillet: Fusion does not give the corner points where the setbacks start")
    if options and len(items(feature.edgeSets)) != 1:
        raise Unsupported("setback fillet with several radius sets: only one set can be exported")
    sets, separate, picked_faces = [], [], False
    for es in items(feature.edgeSets):
        fields, radii = {}, None
        weight = param_value(getattr(es, "tangencyWeight", None))
        if weight is not None and abs(weight - 1) > 1e-9:
            raise Unsupported(f"fillet with a tangency weight of {weight:g}: only a weight of 1 gives a round of the radius")
        variable = type_name(es) == "VariableRadiusFilletEdgeSet"
        if type_name(es) not in ("ConstantRadiusFilletEdgeSet", "VariableRadiusFilletEdgeSet"):
            raise Unsupported(_OTHER_FILLETS.get(type_name(es)) or f"{type_name(es)}: unknown kind of fillet")
        if variable:
            if options:
                raise Unsupported("variable radius fillet with setback corners: not supported yet")
            if getattr(ctx, "own_part", None) is not None and not own_picks(
                    items(getattr(es, "edges", None) or getattr(es, "entities", None)), ctx):
                continue  # the set is on another part
            radii = _variable_radii(es)
            variable = len(radii) > 1  # one radius all along is a constant round
        if bool(getattr(es, "isChordLength", False)) and len(items(feature.edgeSets)) != 1:
            raise Unsupported("chord-length fillet: only one set of edges can be exported")
        edges = []
        picks = items(getattr(es, "edges", None) or getattr(es, "entities", None))
        picked = own_picks(picks, ctx)
        if picks and not picked:
            continue  # the set is on another part
        for edge in picked:
            if hasattr(edge, "pointOnEdge"):
                edges.append({"point": units.point3_mm(edge.pointOnEdge)})
            elif variable or options or bool(getattr(es, "isChordLength", False)):
                raise Unsupported("fillet of picked faces or steps: only a plain constant radius can be exported")
            else:
                picked_faces = True
                edges.append(None)
        if not edges:
            # The timeline reader is just before the step here, except in these two cases. With the
            # marker there, a set without edges has lost them in the design itself.
            why = ("a linked design can only be read at its end, where the fillet has used them up"
                   if getattr(ctx, "read_only", False)
                   else "the step is suppressed, so it isn't read where they are" if suppressed else "")
            if why:
                raise Unsupported("a fillet with no readable edges: " + why)
            raise LostInput("a fillet with no readable edges")
        if variable:
            # One edge stands for its whole chain.
            for point, radius, fields in _variable_fillets(es, picked, radii, feature, suppressed, ctx):
                sets.append({"radius_mm": radius, "edges": [{"point": point}]})
                separate.append((es, {**fields, "edge_sets": [sets[-1]]}))
            continue
        radius = radii[0][1] if radii else units.cm_to_mm(param_value(es.radius))
        sets.append({"radius_mm": radius, "edges": edges})
        separate.append((es, {**fields, "edge_sets": [sets[-1]]}))
    if not sets:
        if getattr(ctx, "own_part", None) is not None and items(feature.edgeSets):
            raise NothingHere("it rounds no edge of this part")
        raise Unsupported("a fillet with no edge sets")
    entry = {"id": tid, "name": name, "kind": "fillet", "suppressed": suppressed}
    if picked_faces:
        if any(fields.keys() - {"edge_sets"} for _es, fields in separate) or any(
                getattr(es, "isChordLength", False) for es, _fields in separate):
            raise Unsupported("fillet of picked faces or steps: only a plain constant radius can be exported")
        return {**entry, **_fillet_of_faces(feature, separate, suppressed, ctx)}
    if len(sets) > 1 and any("fillet_type" in fields for _es, fields in separate):
        # One step holds several constant sets, but only one variable set.
        return _split_fillet_sets(feature, separate, entry, ctx)
    if ctx is not None and not options and not any(
            "fillet_type" in fields or getattr(es, "isChordLength", False) for es, fields in separate):
        ordered = _in_pick_order(feature, separate, entry, ctx)
        if ordered is not None:
            from . import narrow_rounds
            return narrow_rounds.prepare(feature, separate, ordered, ctx)
        from . import full_round
        rounded = full_round.of_two_rounds(feature, separate, entry, ctx)
        if rounded is not None:
            return rounded
        entry["edge_sets"] = sets
        try:
            _name_ways(entry, _fillet_ways([
                (fields["edge_sets"][0]["radius_mm"], _fillet_set_edges(es, feature, type_name(es), ctx))
                for es, fields in separate]))
        except (AttributeError, RuntimeError, TypeError, Unsupported):
            pass  # the step has only this one way
        from . import narrow_rounds
        narrow_rounds.prepare(feature, separate, entry, ctx)
    if len(sets) == 1:
        options.update(separate[0][1])
    return {
        **entry,
        "edge_sets": sets, **options,
        **({"fillet_type": "chord"} if bool(getattr(items(feature.edgeSets)[0], "isChordLength", False)) else {}),
    }


def _line_ends(edge):
    """The two ends (mm) of a straight edge, or None."""
    if type_name(getattr(edge, "geometry", None)) != "Line3D":
        return None
    return [units.point3_mm(getattr(edge, key).geometry) for key in ("startVertex", "endVertex")]


def _low_wall(first, first_radius, second, second_radius, sides=False):
    """How high the flat wall between a convex and a concave edge is, and how much of it the round of
    `first` needs (mm), when it is too low for both rounds. Else None.

    Both edges are straight and parallel. A round of radius r touches the wall at r tan(t / 2) from its
    edge, where t is the angle between the normals of the two faces at the edge. With `sides`, it also
    gives whether each edge is convex: (height, first, second).
    """
    if type_name(first) != "BRepEdge" or type_name(second) != "BRepEdge":
        return None
    beside = [items(getattr(edge, "faces", None)) for edge in (first, second)]
    if [len(faces) for faces in beside] != [2, 2]:
        return None
    walls = [(i, j) for i in (0, 1) for j in (0, 1) if _same_entity(beside[0][i], beside[1][j])]
    ends = [_line_ends(edge) for edge in (first, second)]
    if len(walls) != 1 or None in ends:
        return None
    wall = beside[0][walls[0][0]]
    if type_name(getattr(wall, "geometry", None)) != "Plane":
        return None
    start, run = ends[0][0], _sub(ends[0][1], ends[0][0])
    long, way = math.hypot(*run), geometry.normalize(run)
    if math.hypot(*geometry.cross(way, geometry.normalize(_sub(ends[1][1], ends[1][0])))) > 1e-6:
        return None
    # Only where the two edges run beside each other can their rounds meet.
    along = sorted(geometry.dot(_sub(end, start), way) for end in ends[1])
    low, high = max(0.0, along[0]), min(long, along[1])
    if high - low <= 1e-6:
        return None
    offset = _sub(ends[1][0], start)
    across = _sub(offset, [geometry.dot(offset, way) * v for v in way])
    height = math.hypot(*across)
    if height <= 1e-6:
        return None
    up = [v / height for v in across]  # on the wall, from the first edge to the second
    reach, sticks_out = [], []
    for edge, faces, own, inward, radius in ((first, beside[0], walls[0][0], up, first_radius),
                                             (second, beside[1], walls[0][1], [-v for v in up], second_radius)):
        facing, other = (_outward(f, edge.pointOnEdge) for f in (faces[own], faces[1 - own]))
        both = math.hypot(*[a + b for a, b in zip(facing, other)])
        if both < _SMOOTH:
            return None
        reach.append(radius * math.dist(facing, other) / both)
        # The other face looks away from the wall at a convex edge, and toward it at a concave one.
        lean = geometry.dot(other, inward)
        if abs(lean) < _SMOOTH:
            return None
        sticks_out.append(lean < 0)
    if sticks_out[0] == sticks_out[1] or height >= sum(reach) - 1e-6:
        return None
    middle = [s + (low + high) / 2 * w + height / 2 * u for s, w, u in zip(start, way, up)]
    if not _on_face(wall, middle, _outward(wall, first.pointOnEdge)):
        return None  # the face has a gap there: the edges face each other across it
    return (height, *sticks_out) if sides else (height, reach[0])


def _in_pick_order(feature, separate, entry, ctx):
    """The fillet as several steps in the order of its picks, or None when one step does.

    Where the rounds of a convex and a concave edge don't both fit on the wall between them, Fusion
    keeps the one picked first in its place, and the other one gives way. SolidCraft favors the convex
    one within a step, whatever the order of its edges. `round_order` checks the order just after the step.
    """
    picks, problem = [], None  # [number of the set, radius, the edges the pick rounds]
    for number, (es, fields) in enumerate(separate):
        radius = fields["edge_sets"][0]["radius_mm"]
        try:
            for edge in own_picks(items(getattr(es, "edges", None) or getattr(es, "entities", None)), ctx):
                if not any(_same_entity(edge, known) for _, _, edges in picks for known in edges):
                    alone = SimpleNamespace(edges=[edge], isTangentChain=getattr(es, "isTangentChain", None))
                    try:
                        edges = _fillet_set_edges(alone, feature, f"{type_name(es)} {number + 1}", ctx)
                    except Unsupported as why:  # it only matters if there is a conflict
                        edges, problem = [edge], why
                    picks.append((number, radius, edges))
        except (AttributeError, RuntimeError, TypeError):
            return None
    turn, clash, uncertain, pairs = [0] * len(picks), set(), False, []
    for later in range(len(picks)):
        for sooner in range(later):
            for a in picks[sooner][2]:
                for b in picks[later][2]:
                    try:
                        found = _low_wall(a, picks[sooner][1], b, picks[later][1])
                    except (AttributeError, ImportError, RuntimeError, TypeError, Unsupported):
                        continue  # what can't be read is left to the comparison with Fusion's shape
                    if found is None:
                        continue
                    height, reach = found
                    if reach >= height - 1e-6:
                        why = ("the rounds of two edges overlap on the wall between them, and the first one uses up "
                               "the whole wall")
                        if not _tries(ctx, entry["name"], why):
                            raise Unsupported(why)
                        uncertain = True
                    clash |= {sooner, later}
                    pairs.append((sooner, a, later, b))
                    turn[later] = max(turn[later], turn[sooner] + 1)
    if not clash:
        return None
    if problem is not None:
        raise problem
    ends = []
    for _, _, edges in picks:
        found = [getattr(edge, key, None) for edge in edges for key in ("startVertex", "endVertex")]
        ends.append([None if vertex is None else units.point3_mm(vertex.geometry) for vertex in found])
    for one in clash:
        for other in range(len(picks)):
            if other != one and any(a is None or b is None or geometry.close(a, b)
                                    for a in ends[one] for b in ends[other]):
                why = ("the rounds of two edges overlap on the wall between them, and one of these edges meets another edge of the step in a corner. The corner needs both in one step; the overlap needs them one after the other")
                if not _tries(ctx, entry["name"], why):
                    raise Unsupported(why)
                uncertain = True
    steps = []
    for step in range(max(turn) + 1):
        sets = []
        for number, (_, fields) in enumerate(separate):
            edges = [{"point": units.point3_mm(edge.pointOnEdge)} for (own, _, edges), at in zip(picks, turn)
                     if own == number and at == step for edge in edges]
            if edges:
                sets.append({"radius_mm": fields["edge_sets"][0]["radius_mm"], "edges": edges})
        steps.append((f"s{step + 1}", {"tangent_chain": False, "edge_sets": sets}))
    if uncertain:
        # All edges at once keep a shared corner whole. After that the usual order, and then every pick
        # alone. An edge that an earlier round used up makes that way fail.
        made = {**entry, "edge_sets": [fields["edge_sets"][0] for _, fields in separate]}
        ways = [[(suffix, fields["edge_sets"]) for suffix, fields in steps]]
        alone = [(f"s{n}", [{"radius_mm": radius, "edges": [
            {"point": units.point3_mm(edge.pointOnEdge)} for edge in edges]}])
                 for n, (_, radius, edges) in enumerate(picks, 1)]
        if len(alone) > len(steps):
            ways.append(alone)
        _name_ways(made, ways)
        for way in made.get("other_ways", []):
            way["if_shape_differs"] = True
        return made
    made = _split_steps(entry, steps, ctx)
    from . import round_order
    round_order.note(made, picks, pairs)
    return made


def _named_edge(definition):
    """The one edge a position definition names, or None. Fusion's proxies list their properties,
    so the edge is found by what it is."""
    edges = []
    for key in dir(definition):
        if key.startswith("_"):
            continue
        try:
            value = getattr(definition, key)
        except (AttributeError, RuntimeError, TypeError):
            continue
        if type_name(value) == "BRepEdge" and not any(_same_entity(value, edge) for edge in edges):
            edges.append(value)
    return edges[0] if len(edges) == 1 else None


def _check_hole_at_center(definition, position, direction, refuse, feature, ctx):
    """Fusion's evaluated position of a hole placed at center must be on the axis of the circular
    edge that its definition names."""
    edge = _named_edge(definition)
    if edge is None:
        refuse("its definition doesn't name one edge")
    relative = _reference(edge, feature, ctx, "the circular edge of the hole")
    circle = getattr(native(edge), "geometry", None)
    if type_name(circle) not in ("Circle3D", "Arc3D"):
        refuse(f"the edge it names is {type_name(circle) or 'of an unreadable shape'}, not circular")
    normal, center = circle.normal, circle.center
    if relative:
        normal, center = _way_there(relative, normal), _xyz_there(relative, center)
    normal = geometry.normalize(units.vector3(normal))
    if abs(geometry.dot(normal, direction)) < 1 - 1e-9:
        refuse("the hole doesn't run along the axis of the circular edge it names")
    offset = _sub(position, units.point3_mm(center))
    across = _sub(offset, [geometry.dot(offset, direction) * v for v in direction])
    if math.hypot(*across) > 1e-3:
        refuse("the hole's position isn't at the center of the circular edge it names")


def _check_hole_by_offsets(definition, position, direction, refuse, feature, ctx):
    """Fusion's evaluated position of a hole placed by offsets must be on the plane that its
    definition names, square to it, and at the stated distance from each edge."""
    def stated(what, *names):
        for name in names:
            try:
                value = getattr(definition, name, None)
            except RuntimeError:
                value = None
            if value is not None:
                return value
        refuse(f"Fusion doesn't give {what}")

    flat = stated("the plane it is on", "planarEntity")
    plane = getattr(native(flat), "geometry", None)
    if getattr(plane, "origin", None) is None or getattr(plane, "normal", None) is None:
        refuse("what it is placed on isn't flat")
    plane = _plane_there(_reference(flat, feature, ctx, "the plane of the hole"), plane)
    normal = geometry.normalize(units.vector3(plane.normal))
    if abs(geometry.dot(normal, direction)) < 1 - 1e-9:
        refuse("the hole doesn't run square to the plane it is on")
    if abs(geometry.dot(_sub(position, units.point3_mm(plane.origin)), normal)) > 1e-3:
        refuse("the hole's position isn't on the plane it names")

    def check(which, edge, distance):
        relative = _reference(edge, feature, ctx, f"the {which} edge of the hole")
        line = _axis_line(getattr(native(edge), "geometry", None))
        if line is None:
            refuse(f"the {which} edge isn't straight")
        start, along = line
        if relative:
            start, along = _xyz_there(relative, start), _way_there(relative, along)
        along = geometry.normalize(units.vector3(along))
        offset = _sub(position, units.point3_mm(start))
        # Across the edge within the plane: an edge can lie beside the plane.
        offset = _sub(offset, [geometry.dot(offset, normal) * v for v in normal])
        if abs(geometry.dot(along, normal)) > 1e-9:
            refuse(f"the {which} edge isn't parallel to the plane")
        across = _sub(offset, [geometry.dot(offset, along) * v for v in along])
        try:
            distance = abs(units.cm_to_mm(float(param_value(distance))))
        except (RuntimeError, TypeError, ValueError):
            refuse(f"the distance from the {which} edge can't be read")
        if abs(math.hypot(*across) - distance) > 1e-3:
            refuse(f"the hole isn't at the stated distance from the {which} edge")

    check("first", stated("its first edge", "edgeOne"), stated("the distance from its first edge", "offsetOne"))
    try:
        second = getattr(definition, "edgeTwo", None)
    except RuntimeError:
        refuse("its second edge can't be read")
    if second is not None:
        check("second", second, stated("the distance from its second edge", "offsetTwo"))


def _hole_on_sketch_face(points):
    """Prove the sketch points already lie on their flat supporting face."""
    if not points:
        return False
    try:
        for raw in points:
            point = native(raw)
            face = point.parentSketch.referencePlane
            plane = face.geometry
            if type_name(face) != "BRepFace" or type_name(plane) != "Plane":
                return False
            normal = geometry.normalize(units.vector3(plane.normal))
            if abs(geometry.dot(_sub(units.point3_mm(point.worldGeometry),
                                     units.point3_mm(plane.origin)), normal)) > 1e-6:
                return False
            ok, parameter = face.evaluator.getParameterAtPoint(point.worldGeometry)
            if not ok or not face.evaluator.isParameterOnFace(parameter):
                return False
        return True
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def settle_hole_mouth(feature, entry, ctx, name=None):
    """Read only this step's coaxial cylinders and flat rims, just after the cut."""
    rows = [entry, *entry.get("_more_steps", [])]
    made = []
    changed = False
    for row in rows:
        for position in row["positions"]:
            mouths = []
            try:
                for face in items(feature.sideFaces):
                    cylinder = face.geometry
                    # The mouth is on the widest face: below a head, the narrow cylinder starts later.
                    if type_name(cylinder) != ("Cone" if row["hole_type"] == "countersink" else "Cylinder"):
                        continue
                    if row["hole_type"] == "counterbore" and abs(
                            units.cm_to_mm(2 * cylinder.radius) - row["counterbore_diameter_mm"]) > 1e-6:
                        continue
                    axis = geometry.normalize(units.vector3(cylinder.axis))
                    direction = row["direction"]
                    if abs(geometry.dot(axis, direction)) < 1 - 1e-9:
                        continue
                    offset = _sub(position, units.point3_mm(cylinder.origin))
                    along = geometry.dot(offset, direction)
                    if math.hypot(*_sub(offset, [along * v for v in direction])) > 1e-6:
                        continue
                    rims = []
                    for edge in items(face.edges):
                        points, _ = _edge_line(edge)
                        heights = [geometry.dot(_sub(p, position), direction) for p in points]
                        rims.append((min(heights), max(heights)))
                    if row["hole_type"] == "countersink" and len(rims) < 2:
                        continue  # the drill's tip, which has one rim
                    if rims:
                        low, high = min(rims)
                        # A slanted entrance is deliberately left to the existing reading.
                        if high - low > 1e-6:
                            mouths.append(0.0)
                        else:
                            mouths.append(low)
            except (AttributeError, RuntimeError, TypeError, ValueError, Unsupported):
                mouths = []
            gap = min(mouths) if mouths else 0.0
            fields = {"positions": [position], "extent": dict(row["extent"])}
            if gap > 1e-6:
                changed = True
                if row["hole_type"] == "countersink":
                    raise Unsupported("a countersink starts in the air and its size at the mouth can't be proven")
                depth = row["extent"]["distance_mm"] - gap
                if depth <= 1e-6:
                    raise Unsupported("a hole starts in the air and has no remaining depth at its mouth")
                fields["extent"]["distance_mm"] = depth
                fields["positions"] = [[p + gap * v for p, v in zip(position, row["direction"])]]
                if row["hole_type"] == "counterbore":
                    remaining = row["counterbore_depth_mm"] - gap
                    if remaining <= 1e-6:
                        raise Unsupported("a counterbore starts in the air and has no remaining counterbore depth")
                    fields["counterbore_depth_mm"] = remaining
            else:
                fields.update({k: row[k] for k in ("counterbore_depth_mm",) if k in row})
            made.append(fields)
    if not changed:
        return entry
    groups = []
    for fields in sorted(made, key=lambda f: f["extent"]["distance_mm"]):
        if groups and {k: v for k, v in fields.items() if k != "positions"} == {
                k: v for k, v in groups[-1].items() if k != "positions"}:
            groups[-1]["positions"].extend(fields["positions"])
        else:
            groups.append(fields)
    base = {k: v for k, v in entry.items() if k != "_more_steps"}
    if name is not None:
        base["name"] = name
    if len(groups) == 1:
        if len(rows) > 1:
            ctx.split_steps[base["name"]] = [base["name"]]
        return {**base, **groups[0]}
    return _split_steps(base, [(f"d{i}", fields) for i, fields in enumerate(groups, 1)], ctx,
                        plural=[i for i, fields in enumerate(groups, 1) if len(fields["positions"]) > 1])


def settle_lost_hole_position(feature, entry, ctx, refusal):
    """Recover axes from this cut's faces, never from the finished body's other holes."""
    try:
        if getattr(ctx, "read_only", False):
            raise Unsupported(refusal)
        groups = []
        try:
            direction = geometry.normalize(units.vector3(feature.direction))
            oriented = True
        except (AttributeError, RuntimeError, TypeError, ValueError):
            direction, oriented = None, False
        complete = oriented and abs(entry.get("tip_angle_deg", 180) - 180) <= 1e-9
        for face in items(feature.sideFaces):
            surface = face.geometry
            kind = type_name(surface)
            if kind not in ("Cylinder", "Cone"):
                complete = False
                continue
            axis = geometry.normalize(units.vector3(surface.axis))
            if direction is None:
                direction = axis
            if abs(geometry.dot(axis, direction)) < 1 - 1e-9:
                raise Unsupported(refusal)
            origin = units.point3_mm(surface.origin)
            group = next((g for g in groups if math.hypot(*_sub(
                _sub(origin, g[0]), [geometry.dot(_sub(origin, g[0]), direction) * v
                                       for v in direction])) <= 1e-6), None)
            if group is None:
                group = (origin, [])
                groups.append(group)
            rims = []
            for edge in items(face.edges):
                points, _ = _edge_line(edge)
                heights = [geometry.dot(p, direction) for p in points]
                if not heights:
                    raise Unsupported(refusal)
                if max(heights) - min(heights) > 1e-6:
                    complete = False
                rims.extend(heights)
                # Full circular boundaries prove an intact wall; arcs only support a trial.
                if type_name(edge.geometry) != "Circle3D":
                    complete = False
            if not rims:
                raise Unsupported(refusal)
            group[1].append((kind, units.cm_to_mm(surface.radius) * 2 if kind == "Cylinder" else None,
                             min(rims), max(rims)))
        if not groups:
            raise Unsupported(refusal)
        positions = []
        for origin, walls in groups:
            cylinders = [w for w in walls if w[0] == "Cylinder"]
            diameter = entry["diameter_mm"]
            allowed = [diameter]
            if entry["hole_type"] == "counterbore":
                allowed.append(entry["counterbore_diameter_mm"])
            if not cylinders or any(min(abs(w[1] - d) for d in allowed) > 1e-6 for w in cylinders):
                raise Unsupported(refusal)
            if not any(abs(w[1] - diameter) <= 1e-6 for w in cylinders):
                raise Unsupported(refusal)
            low, high = min(w[2] for w in walls), max(w[3] for w in walls)
            covered = low
            for wall in sorted(walls, key=lambda w: w[2]):
                if wall[2] > covered + 1e-6:
                    complete = False
                covered = max(covered, wall[3])
            depth = entry["extent"].get("distance_mm")
            if depth is not None:
                if high - low > depth + 1e-6:
                    raise Unsupported(refusal)
                complete = complete and abs(high - low - depth) <= 1e-6
            else:
                # Side faces alone do not prove that the bottom is open.
                complete = False
            if entry["hole_type"] == "counterbore":
                heads = [w for w in cylinders if abs(w[1] - allowed[-1]) <= 1e-6]
                if not heads:
                    raise Unsupported(refusal)
                complete = complete and any(abs(w[2] - low) <= 1e-6 and
                    abs(w[3] - low - entry["counterbore_depth_mm"]) <= 1e-6 for w in heads)
            if entry["hole_type"] == "countersink" or any(w[0] == "Cone" for w in walls):
                # The sampled rims don't prove a cone's angle or its full opening.
                complete = False
            positions.append([p + (low - geometry.dot(origin, direction)) * v
                              for p, v in zip(origin, direction)])
        if not complete and not _tries(ctx, entry["name"], refusal):
            raise Unsupported(refusal)
        entry["positions"], entry["direction"] = positions, direction
        return settle_hole_mouth(feature, entry, ctx)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        raise Unsupported(refusal) from None


def extract_hole(feature, tid, name, suppressed, ctx):
    hole_type = _HOLE_TYPES.get(int(feature.holeType))
    if hole_type is None:
        raise Unsupported(f"hole {name}: hole type {feature.holeType} is not supported")
    lost_position = None
    try:
        pos_def = feature.holePositionDefinition
    except (AttributeError, RuntimeError) as exc:
        lost_position = f"Fusion doesn't give how the hole is positioned ({exc})"
        pos_def = None
    placement = type_name(pos_def)
    sketch_placements = ("SketchPointHolePositionDefinition", "SketchPointsHolePositionDefinition")
    if lost_position is None and placement not in (*sketch_placements, "PointHolePositionDefinition",
                         "ConcentricHolePositionDefinition", "EdgeHolePositionDefinition",
                         "AtCenterHolePositionDefinition", "PlaneAndOffsetsHolePositionDefinition"):
        raise Unsupported(f"HoleFeature {name}: placement {placement}")
    positions, direction = [], None
    if placement not in sketch_placements:
        try:
            center = getattr(feature, "position", None)
            vector = getattr(feature, "direction", None)
        except (AttributeError, RuntimeError):
            center = vector = None
        if lost_position is not None and (center is None or vector is None):
            if suppressed:
                raise Unsupported(lost_position)
            center = type("Point", (), dict(x=0, y=0, z=0))()
            vector = type("Vector", (), dict(x=0, y=0, z=1))()
        if center is None or vector is None:
            raise Unsupported(f"HoleFeature {name}: {placement} gives no hole position or direction")
        positions = [units.point3_mm(center)]
        direction = geometry.normalize(units.vector3(vector))
        checks = {"AtCenterHolePositionDefinition": _check_hole_at_center,
                  "PlaneAndOffsetsHolePositionDefinition": _check_hole_by_offsets}
        if placement in checks:
            def refuse(why):
                raise Unsupported(f"HoleFeature {name}: placement {placement}: {why}")
            if suppressed or getattr(ctx, "read_only", False):
                refuse("its edge can only be read just before the step, and the timeline isn't there")
            checks[placement](pos_def, positions[0], direction, refuse, feature, ctx)
    sketch_points = _raw(getattr(pos_def, "sketchPoints", None))
    if placement == "SketchPointHolePositionDefinition":
        point = getattr(pos_def, "sketchPoint", None)
        if point is None:
            raise Unsupported(f"hole {name}: its {placement} position gives no sketch point")
        sketch_points = [point]
    for raw in sketch_points:
        sp = native(raw)
        relative = _reference(raw, feature, ctx, "hole position", suppressed)
        position = units.point3_mm(sp.worldGeometry)
        positions.append(_carried_point(relative, position) if relative else position)
        if direction is None:
            _o, _x, _y, z_axis = sp.parentSketch.transform.getAsCoordinateSystem()
            # The sketch normal points out of the face the hole starts on.
            direction = geometry.negate(geometry.normalize(units.vector3(z_axis)))
            if relative:
                from .joints import turned
                direction = turned(relative, direction)
    if not positions:
        raise Unsupported("a hole with no position")
    try:
        evaluated_direction = getattr(feature, "direction", None)
    except (AttributeError, RuntimeError):
        evaluated_direction = None
    if evaluated_direction is not None:
        direction = geometry.normalize(units.vector3(evaluated_direction))

    extent_def = feature.extentDefinition
    if type_name(extent_def) == "OneSideToExtentDefinition":
        # Hole to-extent definitions expose toEntity directly, not extent.
        target = native(getattr(extent_def, "toEntity", None))
        if target is None:
            raise Unsupported("one-side to-entity hole: Fusion did not provide a target entity")
    kind = type_name(extent_def)
    if kind in ("DistanceExtentDefinition", "DistanceHoleExtentDefinition"):
        extents = [({"type": "distance", "distance_mm": abs(_dist_mm(extent_def))}, positions)]
    elif kind in ("ThroughAllExtentDefinition", "AllHoleExtentDefinition", "AllExtentDefinition"):
        extents = [({"type": "through_all"}, positions)]
    elif kind in ("ToEntityExtentDefinition", "ToEntityHoleExtentDefinition", "OneSideToExtentDefinition"):
        picked = getattr(extent_def, "toEntity", None) or getattr(extent_def, "entity", None)
        plane = getattr(native(picked), "geometry", None)
        plane = _plane_there(_reference(picked, feature, ctx, "to-entity hole target", suppressed), plane)
        if plane is None or not hasattr(plane, "normal"):
            raise Unsupported("hole up to an object: Fusion does not give the plane it ends at")
        normal = geometry.normalize(units.vector3(plane.normal))
        denominator = geometry.dot(direction, normal)
        if abs(denominator) < 1e-9:
            raise Unsupported("to-entity hole direction is parallel to target")
        if abs(abs(denominator) - 1.0) > 1e-9:
            raise Unsupported(f"HoleFeature {name}: oblique to-entity termination")
        for key in ("toEntityOffset", "offset"):
            if param_value(getattr(extent_def, key, None), 0):
                raise Unsupported(f"HoleFeature {name}: to-entity hole with an offset from its target; "
                                  "which way the offset runs is not verified")
        origin = units.point3_mm(plane.origin)
        distances = [geometry.dot([a-b for a, b in zip(origin, pos)], normal) / denominator
                     for pos in positions]
        if min(distances) <= 0:
            raise Unsupported(f"HoleFeature {name}: to-entity hole with a position at or past its target (nonpositive depth)")
        # One depth per step, shallowest first; the positions of a depth keep Fusion's order.
        extents = []
        for distance, position in sorted(zip(distances, positions), key=lambda pair: pair[0]):
            if not extents or distance - extents[-1][0]["distance_mm"] > 1e-6:
                extents.append(({"type": "distance", "distance_mm": distance}, []))
            extents[-1][1].append(position)
        if len(extents) == 1:
            extents = [({"type": "distance", "distance_mm": distances[0]}, positions)]
    else:
        raise Unsupported("this hole extent: " + kind)

    item = {
        "id": tid, "name": name, "kind": "hole", "suppressed": suppressed,
        "hole_type": hole_type, "positions": extents[0][1], "direction": direction,
        "diameter_mm": units.cm_to_mm(param_value(feature.holeDiameter)),
        "extent": extents[0][0],
    }
    # HoleTapTypes: 0 simple, 1 clearance, 2 tapped, 3 taper tapped.
    tap_type = getattr(feature, "holeTapType", None)
    tapped = None
    if tap_type == 3:
        raise Unsupported(f"HoleFeature {name}: taper tapped hole")
    if tap_type == 2:
        try:
            modeled = getattr(feature, "isModeled", None)
        except RuntimeError:
            modeled = None
        # Fusion doesn't say it for a hole, so the hole's faces have to show that the thread is
        # cosmetic. In a linked design they are read at the end, and also need the thread's diameter.
        if modeled is not False and (modeled is not None or suppressed):
            raise Unsupported(f"HoleFeature {name}: modeled or unknown tapped thread geometry")
        info = _required(feature, "tappedHoleInfo")
        tapped = {"minor": getattr(info, "minorDiameter", None), "stated_cosmetic": modeled is False}
        item["thread"] = {
            "modeled": False,
            "standard": str(_required(info, "threadType")),
            "designation": str(_required(info, "threadDesignation")),
            "class": str(_required(info, "threadClass")),
            "right_handed": bool(_required(info, "isRightHanded")),
        }
    tip = getattr(feature, "tipAngle", None)
    if tip is not None:
        angle = units.rad_to_deg(param_value(tip))
        if hole_type == "counterbore" and angle <= 180 - 1e-9 and extents[0][0]["type"] == "through_all":
            ctx.warn(f"Info: {name}: the {angle:g} degree drill tip is left out; a through hole has no bottom")
        else:
            item["tip_angle_deg"] = angle
    if hole_type == "counterbore":
        item["counterbore_diameter_mm"] = units.cm_to_mm(param_value(feature.counterboreDiameter))
        item["counterbore_depth_mm"] = units.cm_to_mm(param_value(feature.counterboreDepth))
    elif hole_type == "countersink":
        item["countersink_diameter_mm"] = units.cm_to_mm(param_value(feature.countersinkDiameter))
        item["countersink_angle_deg"] = units.rad_to_deg(param_value(feature.countersinkAngle))
    if len(extents) > 1:
        item = _split_steps(item, [(f"d{i}", {"extent": depth, "positions": group})
                                   for i, (depth, group) in enumerate(extents, 1)], ctx,
                            plural=[i for i, (_depth, group) in enumerate(extents, 1) if len(group) > 1])
    if tapped is not None and not suppressed:
        # Fusion ignores holeDiameter under a thread; the timeline reader takes this out again
        # and reads the diameter it cut.
        item["_tapped"] = tapped
    if (not suppressed and not getattr(ctx, "read_only", False)
            and all(depth["type"] == "distance" for depth, _group in extents)
            and not _hole_on_sketch_face(sketch_points)):
        item["_hole_mouth"] = name
    if lost_position is not None and not suppressed:
        item["_lost_hole_position"] = lost_position
    return item


def settle_tapped_hole(feature, entry, state, read_only):
    """Give a cosmetic tapped hole the diameter of its cut cylinder. `feature` is read with the
    marker just after it, except in a linked design, where later steps may have changed the face."""
    unread = f"HoleFeature {entry['name']}: the diameter Fusion cut for this tapped hole can't be read"
    try:
        faces = items(feature.sideFaces if state["stated_cosmetic"] else feature.faces)
        kinds = {type_name(f.geometry) for f in faces}
        radii = [float(f.geometry.radius) for f in faces if type_name(f.geometry) == "Cylinder"]
    except (AttributeError, RuntimeError, TypeError):
        raise Unsupported(unread) from None
    # A modeled thread has helical faces; a cosmetic one leaves the faces of a plain hole.
    if not state["stated_cosmetic"] and not (kinds and kinds <= {"Cylinder", "Plane", "Cone"}):
        thread = entry.get("thread", {})
        size = " ".join(filter(None, (thread.get("designation"), thread.get("class"))))
        raise Unsupported(f"HoleFeature {entry['name']}: modeled or unknown tapped thread geometry; its faces are "
                          + (", ".join(sorted(k or "unknown" for k in kinds)) or "not given")
                          + (f"; the thread is {size}" if size else ""))
    if "counterbore_diameter_mm" in entry:
        counterbore = entry["counterbore_diameter_mm"] / 20
        radii = [r for r in radii if abs(r - counterbore) > 1e-6]
    if not radii or not 0 < min(radii) <= max(radii) <= min(radii) + 1e-6:
        raise Unsupported(unread)
    if read_only and (state["minor"] is None or abs(2 * radii[0] - state["minor"]) > 1e-6):
        raise Unsupported(unread + ": a linked design's timeline isn't rolled, and its face isn't "
                          "at the thread's minor diameter")
    for step in [entry, *entry.get("_more_steps", [])]:
        step["diameter_mm"] = units.cm_to_mm(2 * radii[0])


def extract_plane(feature, tid, name, suppressed, ctx):
    """Snapshot the evaluated plane, independent of its construction method.

    Fusion resolves offset, angle, three-point, midplane and tangent definitions
    into a Plane geometry. Sketches already carry their own evaluated frame.
    """
    plane = feature.geometry
    normal = geometry.normalize(units.vector3(plane.normal))
    # Choose a stable perpendicular frame; this frame is not the sketch frame.
    seed = [1.0, 0.0, 0.0] if abs(normal[0]) < 0.9 else [0.0, 1.0, 0.0]
    def cross(a, b):
        return [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]]
    x = geometry.normalize(cross(seed, normal))
    y = cross(normal, x)
    return {"id": tid, "name": name, "kind": "construction_plane",
            "suppressed": suppressed,
            "plane": {"origin": units.point3_mm(plane.origin), "x_dir": x, "y_dir": y}}


def _solids(text):
    return text.count("MANIFOLD_SOLID_BREP(") + text.count("BREP_WITH_VOIDS(")


def _step_text(manager, component, path):
    options = manager.createSTEPExportOptions(path, component)
    if not manager.execute(options):
        raise Unsupported("base feature STEP export failed for the isolated component")
    with open(path, encoding="utf-8") as stream:
        return stream.read()


def _styles(text):
    """The STEP records behind each styled shape: [COLOUR_RGB record number, its color text] by shape."""
    import re
    records = dict(re.findall(r"^#(\d+)\s*=\s*(.*?);\s*$", text, re.M | re.S))
    found = []
    for record in records.values():
        if not record.startswith(("STYLED_ITEM", "OVER_RIDING_STYLED_ITEM")):
            continue
        # Follow only the style, which is the first list, down to its color.
        queue, seen = re.findall(r"#(\d+)", record.split(")", 1)[0]), set()
        while queue:
            number = queue.pop()
            if number in seen:
                continue
            seen.add(number)
            inside = records.get(number, "")
            if inside.startswith("COLOUR_RGB"):
                found.append((number, inside))
            queue += re.findall(r"#(\d+)", inside)
    return found


def _with_color(text, colored):
    """`text` with the color of the one shape in `colored`, or as it is when that isn't clear."""
    import re
    # The color's name can hold commas and brackets, as in 'Opaque(48,59,150)'.
    named = r"COLOUR_RGB\(\s*'(?:[^']|'')*'\s*,"
    theirs = {re.sub(r"\s", "", re.sub(named, "", record, count=1)) for _, record in _styles(colored)}
    ours = {number for number, _ in _styles(text)}
    if len(theirs) != 1 or len(ours) != 1:
        return text
    return re.sub(rf"^(#{ours.pop()}\s*=\s*{named})[^;]*;", lambda m: m[1] + next(iter(theirs)) + ";",
                  text, count=1, flags=re.M)


def _colored_step_text(manager, design, body, path):
    """The STEP file of the body as Fusion itself copies it, which has the right color. Fusion may move
    that copy, so only its color is used. None when Fusion can't copy it, as from a linked design."""
    import adsk.core
    holder = None
    try:
        holder = design.rootComponent.occurrences.addNewComponent(adsk.core.Matrix3D.create())
        body.copyToComponent(holder)
        return _step_text(manager, holder.component, path)
    except (AttributeError, RuntimeError, OSError, Unsupported):
        return None
    finally:
        if holder is not None:
            holder.deleteMe()


def _isolated_step_text(manager, design, body, path):
    """The STEP file of a copy of `body` in a component of its own, which is deleted again."""
    import adsk.core
    import adsk.fusion
    temporary = design.rootComponent.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    base = None
    try:
        isolated = temporary.component
        copied = adsk.fusion.TemporaryBRepManager.get().copy(body)
        if is_direct(design):
            # Without a timeline there are no base features; bodies are added as they are.
            isolated.bRepBodies.add(copied)
        else:
            base = isolated.features.baseFeatures.add()
            base.startEdit()
            isolated.bRepBodies.add(copied, base)
            base.finishEdit()
            base = None
        # Fusion drops a name given during the edit: the STEP file then says
        # "Body1", and the converter skips a body whose name doesn't match.
        for stored_body in items(isolated.bRepBodies):
            stored_body.name = str(body.name)
        return _step_text(manager, isolated, path)
    finally:
        try:
            if base is not None:
                base.finishEdit()
        finally:
            temporary.deleteMe()


def _shape_text(session, manager, design, body, path):
    """The STEP file of a copy of `body` alone: written in the export's scratch document, else in a
    component of its own in `design`."""
    if session is not None and getattr(body, "isSolid", True):
        def put(root):
            import adsk.fusion
            copied = root.bRepBodies.add(adsk.fusion.TemporaryBRepManager.get().copy(body))
            copied.name = str(body.name)
        text = session.write(put, _step_text, path)
        # A body of separate lumps has a solid for each.
        if text is not None and _solids(text):
            return text
    return _isolated_step_text(manager, design, body, path)


def _color_text(session, manager, design, body, path):
    """As `_colored_step_text`, from the scratch document when that can take the copy. The scratch
    copy costs little, so each body is tried there. The slow copy in the open design isn't tried again
    in a component where it failed."""
    if session is None:
        return _colored_step_text(manager, design, body, path)
    text = session.write(lambda root: body.copyToComponent(root), _step_text, path)
    if text is not None and _solids(text):
        return text
    component = getattr(body, "parentComponent", None)
    key = None if component is None else component_key(component)
    if key is not None and key in session.uncopyable:
        return None
    text = _colored_step_text(manager, design, body, path)
    if text is None and key is not None:
        session.uncopyable.add(key)
        session.notes.append(f"Info: {getattr(component, 'name', 'Component')}: Fusion couldn't copy "
                             f"{body.name} to read its color. Stored bodies of this component that can't be "
                             "copied either way keep the color of their shape")
    return text


def _corners(body):
    """Up to four corners of a body in mm, to know it by in a file. Nothing for one without any."""
    try:
        return [units.point3_mm(vertex.geometry) for vertex in items(body.vertices)[:4]]
    except (AttributeError, RuntimeError, TypeError):
        return []


def _surface_facts(body):
    """The area and the box that SolidCraft has to give a surface body read from a shared file. Nothing
    for what Fusion doesn't give."""
    facts = {}
    try:
        facts["area_mm2"] = float(body.area) * units.CM2_TO_MM2
    except (AttributeError, RuntimeError, TypeError):
        pass
    try:
        box = body.boundingBox
        facts["bounds_mm"] = [units.point3_mm(box.minPoint), units.point3_mm(box.maxPoint)]
    except (AttributeError, RuntimeError, TypeError):
        pass
    return facts


def _surfaces_together(session, bodies, directory, name, ctx):
    """{place in `bodies`: STEP file} of the surface bodies, written many at a time. A group that Fusion
    doesn't write clearly is left out here, with a note, and written one by one."""
    import os
    texts = {}
    if session is None:
        return texts
    surfaces = [at for at, body in enumerate(bodies)
                if getattr(body, "isSolid", None) is False and items(getattr(body, "faces", None))]
    for number, group in enumerate(step_groups.chunks(surfaces)):
        # The names of the copies. The bodies' own can be there twice.
        labels = {f"surface-{at}": bodies[at] for at in group}

        def write(add, suffix, corners, labels=labels, number=number):
            def put(root):
                for label, body in labels.items():
                    copied = add(root, body)
                    copied.name = label
            path = os.path.join(directory, f"group-{number}{suffix}.step")
            text = session.write(put, _step_text, path, len(labels))
            if text is None:
                raise step_groups.Unclear(session.why or "Fusion didn't write it")
            return step_groups.split(text, {label: (str(body.name), _corners(body) if corners else [])
                                            for label, body in labels.items()})

        def copy(root, body):
            import adsk.fusion
            return root.bRepBodies.add(adsk.fusion.TemporaryBRepManager.get().copy(body))

        try:
            files = write(copy, "", True)
        except step_groups.Unclear as exc:
            ctx.warn(f"Info: {name}: {len(group)} surface bodies are written one by one, because their shared "
                     f"file can't be used: {exc}")
            continue
        try:
            # As in _color_text: only the colors of this file are used, as Fusion may move such a copy.
            colored = write(lambda root, body: body.copyToComponent(root), "-color", False)
        except step_groups.Unclear:
            colored = {}  # each is asked for its color alone
        for at in group:
            label = f"surface-{at}"
            texts[at] = (_with_color(files[label], colored[label]) if label in colored else files[label],
                         label in colored)
    return texts


def extract_base(feature, tid, name, suppressed, ctx):
    collection = getattr(feature, "bodies", None)
    if collection is None:
        raise Unsupported("base feature: Fusion does not give its bodies")
    bodies = items(collection)
    if not bodies:
        return {"id": tid, "name": name, "kind": "empty_base", "suppressed": suppressed}
    if all(getattr(b, "faces", None) is not None and not items(b.faces) for b in bodies):
        from .wire import extract_wires
        return extract_wires(bodies, tid, name, suppressed, ctx)
    import os
    import tempfile
    payloads = []
    # A linked design can't take the temporary component: it is only open for reading. The design
    # that shows it can, and its export manager reaches the linked component too.
    home = getattr(ctx, "host_design", None) or feature.parentComponent.parentDesign
    manager = home.exportManager
    session = scratch.current()
    with tempfile.TemporaryDirectory(prefix="dutchman-step-", dir=ctx.step_directory) as directory:
        together = _surfaces_together(session, bodies, directory, name, ctx)
        for index, body in enumerate(bodies):
            path = os.path.join(directory, str(index) + ".step")
            if index in together:
                text, has_color = together[index]
                if not has_color:
                    colored = _color_text(session, manager, home, body, os.path.join(directory, f"{index}-color.step"))
                    if colored is not None:
                        text = _with_color(text, colored)
                payloads.append({"name": str(body.name), "step_text": text, **_surface_facts(body)})
                continue
            # STEP export geometry is a Component, not a BRepBody. Export the component itself only
            # when it contains exactly this base feature's body, and nothing below it.
            component = feature.parentComponent
            component_bodies = items(getattr(component, "bRepBodies", None))
            alone = (len(component_bodies) == 1 and token(component_bodies[0]) == token(body)
                     and not items(getattr(component, "occurrences", None)))
            text = _step_text(manager, component, path) if alone else None
            if text is None or _solids(text) != 1:
                # A file without the solid comes from a component that is hidden in the design.
                try:
                    text = _shape_text(session, manager, home, body, path)
                    # A surface body has no solid; a solid body without one would arrive as nothing.
                    if getattr(body, "isSolid", None) is True and not _solids(text):
                        raise Unsupported(f"the STEP file of {body.name} has no solid")
                except (Unsupported, RuntimeError) as exc:
                    if ctx.left_out is None:
                        raise
                    ctx.left_out.append((str(body.name), str(exc)))
                    continue
                # A temporary copy has no color, and Fusion's API can name another one than it shows.
                colored = _color_text(session, manager, home, body, os.path.join(directory, f"{index}-color.step"))
                if colored is not None:
                    text = _with_color(text, colored)
            payloads.append({"name": str(body.name), "step_text": text})
    return {"id": tid, "name": name, "kind": "base_step", "suppressed": suppressed,
            "step_bodies": payloads}



def extract_occurrence(feature, tid, name, suppressed, ctx):
    raise Unsupported("assembly occurrence transforms and body instances are not supported")


def _mirror_combine(feature):
    """Fusion's isCombine: whether a mirrored body is joined to its original. None if unreadable."""
    try:
        combine = getattr(feature, "isCombine", None)
    except RuntimeError:
        return None
    return combine if isinstance(combine, bool) else None


def _component_body_names(feature):
    component = getattr(feature, "parentComponent", None)
    bodies = getattr(component, "bRepBodies", None)
    if bodies is None:
        raise Unsupported("mirror of bodies and features: the bodies of its component are unavailable, "
                          "so the bodies it makes can't be named")
    return [str(b.name) for b in items(bodies)]


# Features that make, move, or replace whole bodies, whatever operation they state.
_BODY_MAKERS = {"BaseFeature", "MirrorFeature", "RectangularPatternFeature", "CircularPatternFeature",
                "PathPatternFeature", "SplitBodyFeature", "MoveFeature", "CombineFeature", "RemoveFeature"}


def _makes_bodies(feature):
    """Whether a feature makes a body of its own, rather than changing one that is there."""
    if type_name(feature) in _BODY_MAKERS:
        return True
    try:
        operation = getattr(feature, "operation", None)
    except RuntimeError:
        raise Unsupported(f"mirror of bodies and features: the operation of {feature.name} is unavailable, "
                          "so whether it makes a body is unknown") from None
    return operation is not None and int(operation) in (3, 4)  # new body, new component


def _is_cut(body, plane):
    """Whether a body lies on both sides of the mirror plane, as far as its bounds say: a mirrored
    feature could then change the original too."""
    import itertools
    box = getattr(body, "boundingBox", None)
    if box is None:
        raise Unsupported(f"mirror of bodies and features: the bounds of {body.name} are unavailable, "
                          "so whether the mirror plane cuts it is unknown")
    origin = units.point3_mm(plane.origin)
    normal = geometry.normalize(units.vector3(plane.normal))
    heights = [geometry.dot([a - b for a, b in zip(corner, origin)], normal) for corner in
               itertools.product(*zip(units.point3_mm(box.minPoint), units.point3_mm(box.maxPoint)))]
    return min(heights) < -1e-3 and max(heights) > 1e-3  # mm; a body may touch the plane


def extract_mirror(feature, tid, name, suppressed, ctx, seeds=()):
    """`seeds` are the features that made the selected faces, when the mirror repeats faces."""
    from . import mirror_proof
    picked = getattr(feature, "mirrorPlane", None)
    plane = getattr(native(picked), "geometry", None)
    if plane is None or not hasattr(plane, "normal"):
        raise Unsupported("mirror: Fusion does not give the position and direction of its plane")
    plane = _plane_there(_reference(picked, feature, ctx, "mirror plane", suppressed), plane)
    entities = list(seeds) or items(feature.inputEntities)
    if not entities:
        raise Unsupported("mirror has no readable selections")
    bodies = [e for e in entities if type_name(e) == "BRepBody"]
    sources = [e for e in entities if type_name(e).endswith("Feature")]
    if len(bodies) + len(sources) != len(entities):
        raise Unsupported("mirror inputs can only be bodies and features; selected: " + ", ".join(
            f"{type_name(e)} {getattr(e, 'name', '')}".strip() for e in entities))
    combine = _mirror_combine(feature)

    def mirror(entry_id, selection, selected):
        return {"id": entry_id, "name": name, "kind": "mirror", "suppressed": suppressed,
                selection: (_seed_names(selected, ctx) if selection == "features"
                            else [str(e.name) for e in selected]),
                "plane": {"origin": units.point3_mm(plane.origin),
                          "normal": geometry.normalize(units.vector3(plane.normal))}}

    if not sources:
        entry = mirror(tid, "bodies", bodies)
        if suppressed:
            if combine:
                entry["combine"] = True
        else:
            # The timeline reader takes this out again and settles whether the copies were joined.
            entry["_mirrored"] = _part_body_names(feature, entry["bodies"])
        return entry
    if not bodies:
        entry = mirror(tid, "features", sources)
        if seeds:
            entry["_mirrored_faces"] = mirror_proof.note_faces(feature, ctx)
        return entry

    # A mirror in the model takes one kind of input, so this step becomes two. Measured in Fusion:
    # a plate and its hole, mirrored together, give two plates with one hole each. The bodies go
    # first: their copies are separate bodies, so the originals are unchanged when the features
    # are mirrored. The other way round, the copies could also hold the mirrored features. Where the
    # copies are joined, or the plane cuts a body, the finished bodies have to show the order.
    if combine is None:
        raise Unsupported("mirror of bodies and steps: Fusion does not say whether the mirrored bodies are joined to their originals")
    if combine and suppressed:
        raise Unsupported("mirror of bodies and steps joined to their originals: the step is suppressed, so no body shows which is mirrored first")
    names = [getattr(e, "name", None) for e in entities]
    if not all(names):
        raise Unsupported("mirror of bodies and features: every input needs a name")
    if len({str(b.name) for b in bodies}) != len(bodies):
        raise Unsupported("mirror of bodies and features: two selected bodies have the same name")
    makers = [str(e.name) for e in sources if _makes_bodies(e)]
    if makers:
        raise Unsupported("mirror of bodies and features: " + ", ".join(makers) + " makes or replaces whole bodies, "
                          "so its mirror could be a second copy of a mirrored body")
    first = mirror(tid, "bodies", bodies)
    first["combine"] = False
    first["_feature_mirror"] = mirror(tid + "_features", "features", sources)
    if not suppressed:
        if getattr(ctx, "read_only", False):
            raise Unsupported("mirror of bodies and features: a linked design's timeline isn't rolled, "
                              "so the bodies it makes can't be told from the others")
        cut = [str(body.name) for body in bodies if _is_cut(body, plane)]
        first["_bodies_before"] = _component_body_names(feature)
        if combine or cut:
            first["_order"] = mirror_proof.note_bodies(feature, sources, combine, cut)
    return first


def record_mixed_mirror(feature, entry, before, ctx, state=None):
    """State what a mirror of bodies and features made, read just after it. Returns which of its two
    mirrors comes first, "bodies" or "features", or "joined" when that of the bodies is all it takes.
    `state` is what mirror_proof.note_bodies read, when only the finished bodies can tell.

    When a copy's name can't be told, a later step that names one is refused by
    `check_mirror_links` instead of being sent to a body that may not be there.
    """
    from collections import Counter

    from . import mirror_proof
    order = mirror_proof.settle_bodies(feature, entry, state) if state else "bodies"
    if order == "joined":
        entry["combine"] = True
        return order
    after = _component_body_names(feature)
    made = list((Counter(after) - Counter(before)).elements())
    if len(after) != len(before) + len(entry["bodies"]) or len(made) != len(entry["bodies"]):
        raise Unsupported(f"mirror of bodies and features: expected one new body for each of the {len(entry['bodies'])} "
                          f"selected bodies, but the component went from {len(before)} to {len(after)} bodies")
    if len(set(after)) != len(after):
        raise Unsupported("mirror of bodies and features: two bodies have the same name after it, "
                          "so later steps can't tell them apart")
    if "body_names" not in entry:
        _name_mirror_copies(feature, entry, before)
    if "body_names" not in entry:
        for body in made:
            ctx.mirrored_bodies[body] = entry["name"]
    ctx.split_mirrors.add(entry["name"])
    return order


# The fields of a model entry that name an existing body.
_BODY_FIELDS = {"body", "bodies", "target", "targets", "tools", "surface_bodies"}


def check_mirror_links(entry, ctx):
    """Refuse a step that names a body, or the step itself, of a mirror written as two."""
    if not ctx.split_mirrors:
        return

    def named(value, fields):
        if isinstance(value, dict):
            for key, inner in value.items():
                if key in fields:
                    for text in inner if isinstance(inner, list) else [inner]:
                        if isinstance(text, str):
                            yield text
                yield from named(inner, fields)
        elif isinstance(value, list):
            for inner in value:
                yield from named(inner, fields)

    for body in named(entry, _BODY_FIELDS):
        if body in ctx.mirrored_bodies:
            raise Unsupported(f"uses body {body}, made by {ctx.mirrored_bodies[body]}, a mirror of bodies and "
                              "features; which of its copies has that name can't be told")
    for source in named(entry, {"features"}):
        if source in ctx.split_mirrors:
            raise Unsupported(f"uses {source}, a mirror of bodies and features, which is written as two mirrors")


def _part_body_names(feature, sources):
    """The names of all bodies of the feature's component, or None when they can't be read or
    don't hold the source bodies."""
    try:
        names = [str(b.name) for b in items(feature.parentComponent.bRepBodies)]
    except (AttributeError, RuntimeError, TypeError):
        return None
    return names if all(source in names for source in sources) else None


def _copy_names(feature, before, sources, placements):
    """The names Fusion gave the new bodies of a pattern or mirror of the bodies `sources`, in the
    order SolidCraft makes them: source by source, and for each source placement by placement.
    Each placement is the rows of a 3 x 4 matrix, in cm, and the body it made is the one with its
    center of mass where the placement puts the source's. None when that doesn't name every new
    body once; `before` holds the body names from just before the step."""
    after = None if before is None else _part_body_names(feature, sources)
    if after is None:
        return None
    new = [name for name in after if name not in before]
    if len(new) != len(sources) * len(placements) or len(set(after)) != len(after):
        return None
    from .bodies import _properties
    try:
        centers = {str(b.name): units.vector3(_properties(b).centerOfMass)
                   for b in items(feature.parentComponent.bRepBodies)
                   if str(b.name) in new or str(b.name) in sources}
    except (AttributeError, RuntimeError, TypeError):
        return None
    names = []
    for source in sources:
        for placement in placements:
            at = [geometry.dot(row[:3], centers[source]) + row[3] for row in placement]
            hits = [name for name in new if geometry.close(at, centers[name], 1e-4)]
            if len(hits) != 1 or hits[0] in names:
                return None
            names += hits
    return names


def _name_pattern_copies(feature, before, fit):
    """State the new bodies' names on each pattern of `fit`, so later steps find them by the names
    Fusion gave them. SolidCraft's own names for them are others."""
    owns, placements = fit
    moved = [p for p in placements if not _is_seed(p)]
    groups = [moved]
    if len(owns) == 2:
        # The two halves of a symmetric pattern. The placements run from the far end of the
        # second half to the far end of the first.
        first = next(value for key, value in owns[0].items() if key.startswith('count')) - 1
        groups = [moved[len(moved) - first:], moved[:len(moved) - first][::-1]]
    sources = owns[0]['bodies']
    names = _copy_names(feature, before, sources, [p for group in groups for p in group])
    if names is None:
        return
    # Within one pattern the names go source by source, so take each pattern's share of each.
    per_source = len(names) // len(sources)
    start = 0
    for own, group in zip(owns, groups):
        own['body_names'] = [name for at in range(0, len(names), per_source)
                             for name in names[at + start:at + start + len(group)]]
        start += len(group)


def note_pattern_bodies(feature, entry, check):
    """The body names from just before a pattern of bodies, for settle_pattern to tell its copies."""
    params = entry.get('parameters', {})
    if params.get('bodies') and not params.get('join'):
        check['before'] = _part_body_names(feature, params['bodies'])
        # What the pattern takes can only be read here, before it.
        check['moves'] = _moved_bodies(items(getattr(feature, 'inputEntities', None))) is not None


def settle_mirror(feature, entry, before, read_only):
    """Say whether each mirrored body was joined to its source. `feature` is read with the marker
    just after it, and `before` holds the body names from just before. A linked design's timeline
    isn't rolled, so there only the feature's own setting can say."""
    flag = _mirror_combine(feature)
    after = None if read_only or before is None else _part_body_names(feature, entry["bodies"])
    if after is None:
        combine = flag
    else:
        added = len(after) - len(before)
        if added == len(entry["bodies"]):
            combine = False  # also copies that were to be joined but don't touch their sources
        elif added == 0 and flag is not False:
            combine = True
        else:
            raise Unsupported(f"the mirror added {added} bodies for {len(entry['bodies'])} mirrored, "
                              "so which copies it joined isn't known")
    if combine is None:
        raise Unsupported("it can't be read whether the mirrored copies are joined to their bodies")
    if combine:
        entry["combine"] = True
    elif after is not None:
        _name_mirror_copies(feature, entry, before)


def _name_mirror_copies(feature, entry, before):
    """State the names Fusion gave the mirrored bodies, when where they stand tells them apart."""
    from .mirror_proof import image
    names = _copy_names(feature, before, entry["bodies"], [image(entry["plane"])])
    if names:
        entry["body_names"] = names


# What a move definition can name, to move along, about, from, or to.
_MOVE_REFERENCES = ("linearEntity", "axisEntity", "originPoint", "targetPoint")


def _has_occurrences(feature):
    try:
        return bool(items(feature.parentComponent.parentDesign.rootComponent.allOccurrences))
    except (AttributeError, RuntimeError):
        return False


def extract_move(feature, tid, name, suppressed, ctx):
    copies = bool(getattr(feature, "isCopy", False))
    entities = items(getattr(feature, "inputEntities", None))
    if copies and any(type_name(e) != "BRepBody" for e in entities):
        raise Unsupported("Move/Copy with Create Copy on: only bodies can be copied, and it copies "
                          + ", ".join(sorted({type_name(e) or "something unknown" for e in entities})))
    part = getattr(ctx, "own_part", None)
    home = None
    if part is not None and all(type_name(e) == "BRepBody" for e in entities):
        # The step moves bodies of several parts, and this one takes its own. Without any, the step is
        # left out of this part later on, as one that only changes other components.
        own = [e for e in entities if component_key(_owner_component(e)) == part]
        if own and len(own) < len(entities) and copies:
            raise Unsupported("Move/Copy with Create Copy on: it copies bodies of several parts")
        entities, home = own or entities, _owner_component(own[0]) if own else None
    if entities and all(type_name(e) == "BRepFace" for e in entities):
        return _extract_move_faces(feature, entities, tid, name, suppressed, ctx)
    if not entities or any(type_name(e) != "BRepBody" or not getattr(e, "name", None) for e in entities):
        raise Unsupported("Move/Copy: only bodies with a name, or faces, can be moved")
    definition = lost = None
    spaces = []
    if home is not None and component_key(home) != component_key(feature.parentComponent):
        lost = "Move/Copy: it stands in another component"
        spaces = _move_spaces(None, feature, ctx, home)
    try:
        definition = getattr(feature, "definition", None)
    except RuntimeError as exc:
        if suppressed:
            raise
        lost = str(exc) if isinstance(exc, Unread) else f"Fusion doesn't give its definition ({exc})"
        if getattr(ctx, "read_only", False):
            raise LostInput(f"{lost}, and a linked design's timeline isn't rolled, so where the step "
                            "put its bodies can't be checked") from exc
    for key in _MOVE_REFERENCES if lost is None else ():
        try:
            picked = getattr(definition, key, None)
        except RuntimeError:
            if not _has_occurrences(feature):
                continue  # everything it can name is in the one component
            lost = f"Move/Copy: Fusion doesn't give what its {key} is"
            if not suppressed and getattr(ctx, "read_only", False):
                raise LostInput(f"{lost}, and a linked design's timeline isn't rolled, so where the step "
                                "put its bodies can't be checked") from None
            if suppressed:
                raise Unsupported(lost) from None
            spaces = _move_spaces(None, feature, ctx)
            break
        if _reference(picked, feature, ctx, f"move {key}", suppressed):
            # The matrix is Fusion's own, and which component's space it is stated in then isn't known.
            # Where the bodies stand after the step decides, so each space it can be is tried there.
            owner = getattr(_owner_component(native(picked)), "name", "unnamed")
            lost = f"Move/Copy: its {key} is in another component ({owner}) that stands elsewhere"
            if getattr(ctx, "read_only", False):
                raise LostInput(f"{lost}, and a linked design's timeline isn't rolled, so where the step "
                                "put its bodies can't be checked")
            spaces = _move_spaces(picked, feature, ctx)
            break
    transform = getattr(definition, "transform", None)
    if transform is None:
        transform = getattr(feature, "transform", None)
    if transform is None:
        if lost:
            raise LostInput(f"{lost}, nor how far the bodies moved")
        raise Unsupported("Move/Copy: Fusion doesn't give how far the bodies moved")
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
    entry = {"id": tid, "name": name, "kind": "move", "suppressed": suppressed,
             "bodies": [str(e.name) for e in entities], "matrix": matrix}
    if copies:
        from . import placed_copies
        # Where the faces of the copies are also proves a move whose definition is lost.
        return {**entry, "copy": True} if suppressed else placed_copies.note_copy(feature, entry, ctx)
    if lost:
        from .unread import body_faces
        entry["_lost_move"] = lost, body_faces(entities, lost), spaces, home or feature.parentComponent
    elif not suppressed and hasattr(ctx, "moves_read"):
        ctx.moves_read[token(feature)] = dict(entry)
    return entry


def _move_spaces(picked, feature, ctx, home=None):
    """The spaces besides the part's own that a move can be stated in when it names something in another
    component, or when `home`, the component of its bodies, isn't its own: each as the placement, in mm,
    that carries it into the part's. Read just before the step."""
    from .assembly import compose, reflected
    from .joints import inverse
    found = [_reference(picked, feature, ctx, "move")]
    try:
        root = feature.parentComponent.parentDesign.rootComponent
        homes = places.placed(root, home or getattr(ctx, "home", None) or feature.parentComponent)
        # The space of the top component. With several occurrences it isn't known which one is meant.
        if len(homes) == 1 and not reflected(homes[0][1]):
            found.append(inverse(homes[0][1]))
            stands = places.placed(root, feature.parentComponent) if home is not None else []
            if len(stands) == 1 and not reflected(stands[0][1]):
                found.append(compose(found[-1], stands[0][1]))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass
    return [space for space in found if space is not None]


def _face_translation(definition):
    """The translation in cm that a Move Face definition states."""
    kind = type_name(definition)
    if kind == "MoveFeatureTranslateXYZDefinition":
        move = [formulas.real(param_value(getattr(definition, key))) for key in ("xDistance", "yDistance", "zDistance")]
        # Two of them only make a move along a face's normal by the sizes they have now.
        used = [value for value in move if value or formulas.follows(value)]
        return move if len(used) == 1 else [formulas.unstated(value) for value in move]
    if kind == "MoveFeatureFreeMoveDefinition":
        cells = definition.transform
        matrix = [[float(cells.getCell(r, c)) for c in range(4)] for r in range(3)]
        if any(abs(matrix[r][c] - (1 if r == c else 0)) > 1e-9 for r in range(3) for c in range(3)):
            raise Unsupported("move face: it turns the faces; only a straight move can be exported")
        return [row[3] for row in matrix]
    raise Unsupported(f"move face: the move is defined as {kind or 'an unknown kind'}; "
                      "only a free move or an X, Y, and Z translation is read")


def _extract_move_faces(feature, faces, tid, name, suppressed, ctx):
    """A flat face moved straight along its normal, between faces that only get longer or shorter,
    is the same shape as that face offset by the distance."""
    if suppressed:
        raise Unsupported("move face: it is suppressed, so no faces show where it moves them")
    if getattr(ctx, "read_only", False):
        raise Unsupported("move face: a linked design's timeline isn't rolled, so the faces can't be read")
    try:
        move = _face_translation(getattr(feature, "definition", None))
        distances, points, planes = [], [], []
        for face in faces:
            surface = face.geometry
            if type_name(surface) != "Plane":
                raise Unsupported(f"move face: it moves a face on a {type_name(surface) or 'unknown surface'}; "
                                  "only flat faces can be exported")
            ok, outward = face.evaluator.getNormalAtPoint(face.pointOnFace)
            if not ok:
                raise Unsupported("move face: Fusion does not show which side of a face is outside")
            normal = geometry.normalize(units.vector3(outward))
            distance = geometry.dot(move, normal)
            if math.dist(move, [distance * v for v in normal]) > 1e-9:
                raise Unsupported("move face: the move isn't straight along the normal of every moved face")
            for edge in items(face.edges):
                for other in items(edge.faces):
                    if any(_same_entity(other, moved) for moved in faces):
                        continue
                    beside = other.geometry
                    kind = type_name(beside)
                    if kind == "Plane" and abs(geometry.dot(geometry.normalize(units.vector3(beside.normal)),
                                                            normal)) <= 1e-9:
                        continue
                    if kind == "Cylinder" and abs(abs(geometry.dot(
                            geometry.normalize(units.vector3(beside.axis)), normal)) - 1) <= 1e-9:
                        continue
                    raise Unsupported(f"move face: a neighboring {kind or 'unknown'} surface doesn't run "
                                      "along the move, so an offset isn't proven to give the same shape")
            point = face.pointOnFace
            distances.append(distance)
            points.append(units.point3_mm(point))
            planes.append((normal, geometry.dot([point.x, point.y, point.z], normal) + distance))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        raise Unsupported("move face: the faces or the move can't be read before the feature") from None
    if max(distances) - min(distances) > 1e-9:
        raise Unsupported("move face: the faces move by different amounts along their own normals")
    if not abs(distances[0]) > 1e-9 or not math.isfinite(distances[0]):
        raise Unsupported("move face: it moves the faces by no distance")
    return {"id": tid, "name": name, "kind": "offset_faces", "suppressed": suppressed,
            "distance_mm": units.cm_to_mm(formulas.only(distances)), "faces": points, "_moved_faces": planes}


def check_moved_faces(feature, planes):
    """With the marker just after a Move Face, each moved face has to be where the move put it.
    Fusion doesn't say in which space every definition states its move, so this decides."""
    try:
        made = []
        for face in items(feature.faces):
            surface = face.geometry
            if type_name(surface) == "Plane":
                made.append((geometry.normalize(units.vector3(surface.normal)), surface.origin))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        raise Unsupported("move face: the faces after the feature can't be read") from None
    for normal, level in planes:
        if not any(abs(abs(geometry.dot(normal, other)) - 1) <= 1e-8
                   and abs(geometry.dot([origin.x, origin.y, origin.z], normal) - level) <= 1e-6
                   for other, origin in made):
            raise Unsupported("move face: no face of the finished feature is where the stated move puts it")


def _split_tool_plane(tool):
    """The plane that a splitting tool cuts along, as (origin in cm, unit normal), or None. A flat
    face or plane states it; a straight sketch line cuts along the sketch's own normal."""
    kind = type_name(tool)
    try:
        if kind in ('ConstructionPlane', 'BRepFace'):
            plane = tool.geometry
            if type_name(plane) != 'Plane':
                return None
            origin, normal = plane.origin, units.vector3(plane.normal)
        elif kind == 'SketchLine':
            line, sketch = tool.worldGeometry, tool.parentSketch
            origin = line.startPoint
            along = [b - a for a, b in zip(units.vector3(origin), units.vector3(line.endPoint))]
            normal = geometry.cross(along, geometry.cross(units.vector3(sketch.xDirection),
                                                          units.vector3(sketch.yDirection)))
        else:
            return None
    except (AttributeError, RuntimeError):
        return None
    normal = geometry.normalize(normal)
    if not geometry.dot(normal, normal) > 0.99:
        return None
    return units.vector3(origin), normal


def _split_plane(tool):
    """The origin (mm) and normal of a splitting tool, or a refusal that names what the tool is.

    Fusion also splits with a solid, a surface, a curved face, or a sketch curve. A circle has a
    normal too, but no origin, so the kind of the shape decides and not one of its members.
    """
    if tool is None:
        raise Unsupported("split body: Fusion doesn't give the splitting tool")
    try:
        plane = getattr(tool, "geometry", None)
        if plane is None and hasattr(tool, "normal"):
            plane = tool
        kind = type_name(plane)
        origin, normal = getattr(plane, "origin", None), getattr(plane, "normal", None)
    except RuntimeError as exc:
        raise Unsupported(f"split: the shape of its {type_name(tool) or 'unknown'} tool can't be read: {exc}") from exc
    if kind not in ("", "Plane") or origin is None or normal is None:
        shape = f" ({kind})" if kind and plane is not tool else ""
        raise Unsupported(f"split body: its tool is a "
                          f"{type_name(tool) or 'tool of unknown type'}{shape}, not a plane or a flat face")
    return units.point3_mm(origin), geometry.normalize(units.vector3(normal))


def _bodies_split(feature):
    try:
        # Fusion gives the bodies it splits as a collection, and only just before the step.
        return items(getattr(feature, "splitBodies", None)) or items(getattr(feature, "splitBody", None))
    except RuntimeError:
        return []


def extract_split(feature, tid, name, suppressed, ctx):
    tool = native(getattr(feature, "splittingTool", None))
    bodies = _bodies_split(feature)
    if type_name(tool) == "SketchArc" and getattr(tool, "parentSketch", None) is not None:
        if len(bodies) > 1:
            raise Unsupported(f"split of {len(bodies)} bodies at once ({', '.join(str(body.name) for body in bodies)}): "
                              "a split by a sketch arc can only be exported for one body")
        return _split_by_arc(feature, tool, tid, name, suppressed, ctx)
    cut = _split_tool(feature, tool)
    if cut is None and not suppressed:
        cut = _split_flat_offset(feature, tool, bodies, ctx)
    if cut is None:
        origin, normal = _split_plane(tool)
        relative = _reference(feature.splittingTool, feature, ctx, "split body tool", suppressed)
        if relative:
            from .joints import turned
            origin, normal = _carried_point(relative, origin), turned(relative, normal)
        fields, tool_body = {"plane": {"origin": origin, "normal": [-v for v in normal]}}, None
    else:
        fields, tool_body = cut
    flat = None if cut is not None or suppressed else _unextended_face(feature, tool)
    if flat is not None and getattr(ctx, "read_only", False):
        raise Unsupported("split body: its tool is a flat face that isn't extended, and the pieces that show "
                          "how far it cuts can only be read just after the step")
    if cut is None and len(bodies) < 2:
        # At the end of a linked design only the pieces are left; the first one keeps the body's name.
        body = next(iter(bodies or items(getattr(feature, "bodies", None))), None)
        if body is None:
            raise Unsupported("split body: Fusion doesn't give the body that is split")
        entry = {"id": tid, "name": name, "kind": "split", "suppressed": suppressed, "body": str(body.name),
                 **fields}
        if not suppressed and not getattr(ctx, "read_only", False):
            entry["_plane"] = {"flat": flat}
            volumes = _lump_volumes(body)
            if volumes is not None:
                entry["_plane"]["lump_volumes_mm3"] = volumes
        return entry
    if suppressed or getattr(ctx, "read_only", False):
        raise Unsupported("split body: the bodies and the tool can only be read just before the step, "
                          "and the timeline isn't there")
    if not bodies:
        raise Unsupported("split body: Fusion doesn't give the body that is split")
    before = [_before_split(body) for body in bodies]
    names = [body[0] for body in before]
    if len(set(names)) != len(names):
        raise Unsupported("split body: two of the bodies it splits have the same name")
    if len(before) > 1 and tool_body in names:
        raise Unsupported(f"split body: its tool is on {tool_body}, which is one of the several bodies it splits")
    # "_split" holds names and numbers only; settle_split reads the pieces after the step.
    if flat is not None and flat.get("body") in names:
        flat = {"why": f"its tool is on {flat['body']}, which is one of the several bodies it splits"}
    return {"id": tid, "name": name, "kind": "split", "suppressed": suppressed, "body": names[0], **fields,
            "_split": {"bodies": before, "tool": tool_body, "keep": cut is not None, "flat": flat}}


def _unextended_face(feature, tool):
    """For a flat face that isn't extended, what writing it as a face tool takes, as names and
    numbers, or why it can't be written that way. None for every other tool."""
    if type_name(tool) != "BRepFace" or getattr(feature, "isSplittingToolExtended", None) is not False:
        return None
    what = "a BRepFace (Plane) that isn't extended"
    try:
        body = getattr(tool, "body", None)
        if body is None:
            return {"why": f"its tool is {what}, and Fusion doesn't say which body it is on"}
        return {"body": _tool_body_name(feature, body, what), "point": units.point3_mm(tool.pointOnFace)}
    except Unsupported as why:
        return {"why": str(why).removeprefix("split body: ")}
    except (AttributeError, RuntimeError) as exc:
        return {"why": f"its tool is {what} that can't be read: {exc}"}


def _boxes_tell(plane, results):
    """Whether the pieces' boxes show that each lies wholly on its own side of the plane: the rule
    by which the writer names the pieces of a plane split (split_names). A cut by the whole plane
    then gives these two pieces and cuts nothing else."""
    if len(results) != 2 or results[0]["name"] == results[1]["name"]:
        return False
    sides = set()
    for result in results:
        center, (low, high) = result["center_of_mass_mm"], result["bounds_mm"]
        side = geometry.dot(_sub(center, plane["origin"]), plane["normal"])
        if (abs(side) < 1e-7 or not result["volume_mm3"] > 0
                or any(not low[i] <= center[i] <= high[i] for i in range(3))):
            return False
        for corner in itertools.product(*zip(low, high)):
            height = geometry.dot(_sub(corner, plane["origin"]), plane["normal"])
            if (height < -1e-7) if side > 0 else (height > 1e-7):
                return False
        sides.add(side > 0)
    return len(sides) == 2


def _name_plane_split(row, keep, other, flat, refuse):
    """Say which piece keeps the name where the boxes don't. A flat face that isn't extended stays
    a plane only where the boxes prove the plane; else it is written as the face itself."""
    if _boxes_tell(row["plane"], row["result_bodies"]):
        return
    one_lump = all(getattr(getattr(piece, "lumps", None), "count", 1) == 1 for piece in (keep, other))
    point = _point_only_on(keep, other) if one_lump else None
    if flat is None:
        if point:
            row["keep_name_at"] = point
        return
    if "why" in flat:
        refuse(flat["why"])
    if not point:
        refuse("its tool is a flat face that isn't extended, and no point tells its two pieces apart")
    del row["plane"]
    row.update(tool={"body": flat["body"], "point": flat["point"]}, tool_sheet="faces", keep_name_at=point)


def _uses_up(feature, tool):
    """Whether the tool's body is gone just after the step."""
    return tool is not None and tool not in [
        str(b.name) for b in items(_required(feature, "parentComponent").bRepBodies)]


def _removal(entry, name, tool):
    return [{"id": f"{entry['id']}_r", "name": f"{name}_remove", "kind": "remove", "suppressed": False,
             "bodies": [tool]}]


def _name_three_pieces(entry, keep, others, ctx):
    """A plane that leaves three pieces: a point finds the one that keeps the name. SolidCraft makes
    the other two in the order in which their material was built, which Fusion doesn't state, so both
    orders are tried."""
    if (len(others) != 2 or len({str(piece.name) for piece in (keep, *others)}) != 3
            or any(getattr(getattr(piece, "lumps", None), "count", 1) != 1 for piece in (keep, *others))
            or not _tries(ctx, entry["name"], "the plane leaves three pieces, and Fusion doesn't say which "
                                              "one SolidCraft makes first")):
        return
    point = _point_only_on(keep, *others)
    if not point:
        return
    entry["keep_name_at"] = point
    rows = {row["name"]: row for row in entry["result_bodies"]}
    first, second = (rows[str(piece.name)] for piece in others)
    entry["result_bodies"] = [rows[entry["body"]], first, second]
    entry.setdefault("other_ways", []).append({"if_shape_differs": True, "steps": [
        {**{key: value for key, value in entry.items() if key != "other_ways" and not key.startswith("_")},
         "result_bodies": [rows[entry["body"]], second, first]}]})


def _lump_volumes(body):
    """The volumes of two separate lumps before a split, when they can be read."""
    try:
        lumps = body.lumps
        if lumps.count != 2:
            return None
        volumes = [float(lump.volume) * units.CM3_TO_MM3 for lump in items(lumps)]
        if len(volumes) == 2 and all(math.isfinite(v) and v > 0 for v in volumes):
            return volumes
    except (AttributeError, RuntimeError, TypeError, ValueError, OverflowError):
        pass
    return None


def _split_combined_pieces(entry, keep, others, check, previous, ctx):
    """Leave two pieces of the preceding Combine apart, then split only the touched one."""
    if (not previous or previous.get("kind") != "combine" or previous.get("suppressed")
            or previous.get("operation") not in ("cut", "intersect")
            or previous.get("target") != entry["body"] or previous.get("lump_count") != 2
            or "plane" not in entry or check["flat"] is not None or len(others) != 2):
        return False
    try:
        pieces = (keep, *others)
        if (len({str(piece.name) for piece in pieces}) != 3
                or any(getattr(getattr(piece, "lumps", None), "count", 1) != 1 for piece in pieces)):
            return False
        rows = {row["name"]: row for row in entry["result_bodies"]}
        candidates = []
        volumes = check.get("lump_volumes_mm3")
        for other in others:
            untouched = rows[str(other.name)]
            rest = [rows[str(piece.name)] for piece in pieces if piece is not other]
            low, high = untouched["bounds_mm"]
            heights = [geometry.dot(_sub(corner, entry["plane"]["origin"]), entry["plane"]["normal"])
                       for corner in itertools.product(*zip(low, high))]
            sides = [geometry.dot(_sub(row["center_of_mass_mm"], entry["plane"]["origin"]),
                                  entry["plane"]["normal"]) for row in rest]
            if not (min(sides) < -1e-7 and max(sides) > 1e-7):
                continue
            if volumes is not None:
                volume, left = untouched["volume_mm3"], sum(row["volume_mm3"] for row in rest)
                tolerance = 1e-4 * sum(volumes)
                if not any(abs(volume - a) <= tolerance and abs(left - b) <= tolerance
                           for a, b in (volumes, volumes[::-1])):
                    continue
            point = _point_only_on(keep, *others)
            if point:
                # Oblique boxes can cross the plane even when the material doesn't. Prefer boxes
                # that prove the sides, but leave the other reading to the shape comparison.
                score = int(min(heights) >= -1e-7 or max(heights) <= 1e-7) * 2
                score += int(_boxes_tell(entry["plane"], rest))
                candidates.append((score, str(other.name), point))
    except (AttributeError, RuntimeError, TypeError, ValueError, KeyError):
        return False
    if not candidates or not _tries(ctx, entry["name"], "the preceding cut leaves separate pieces, and Fusion "
                                   "doesn't say which one SolidCraft names first"):
        return False
    candidates.sort(key=lambda candidate: -candidate[0])
    base = {key: value for key, value in entry.items() if key != "other_ways" and not key.startswith("_")}
    ways = [{**base, "uncut_body": body, "uncut_first": first, "keep_name_at": point}
            for _score, body, point in candidates[:2] for first in (True, False)]
    entry.update(ways[0])
    entry["other_ways"] = [{"if_shape_differs": True,
                            "note": "the separate pieces are named in another order before the plane split",
                            "steps": [way]} for way in ways[1:]]
    return True


def settle_plane_split(feature, entry, ctx=None, previous=None):
    """Name the pieces of one body's plane split, from the bodies just after the step."""
    check = entry.pop("_plane")
    flat = check["flat"]
    name, body = entry["name"], entry["body"]

    def refuse(why):
        raise Unsupported(f"SplitBodyFeature {name}: {why}")

    entry["result_bodies"] = split_result_bodies(feature)
    pieces = items(getattr(feature, "bodies", None))
    keep = [piece for piece in pieces if str(piece.name) == body]
    if len(pieces) != 2 or len(keep) != 1:
        if flat is not None:
            refuse("its tool is a flat face that isn't extended, and it doesn't leave two pieces, one with "
                   "the body's name")
        if len(keep) == 1 and not _uses_up(feature, (entry.get("tool") or {}).get("body")):
            others = [piece for piece in pieces if piece is not keep[0]]
            if not _split_combined_pieces(entry, keep[0], others, check, previous, ctx):
                _name_three_pieces(entry, keep[0], others, ctx)
        return
    other = next(piece for piece in pieces if piece is not keep[0])
    _name_plane_split(entry, keep[0], other, flat, refuse)
    tool = entry.get("tool", {}).get("body")
    if _uses_up(feature, tool):
        if tool in [str(piece.name) for piece in pieces]:
            refuse(f"it uses up its tool {tool}, and a piece has that name")
        entry["_more_steps"] = _removal(entry, name, tool)


def _before_split(body):
    """A body to be split, as its name, volume, and box."""
    name = str(getattr(body, "name", None) or "")
    if not name or getattr(body, "isSolid", None) is not True:
        raise Unsupported("split body: only the split of a solid body with a name can be exported with this "
                          "tool or with several bodies")
    low, high = _box(body, "split body")
    return name, float(_properties(body).volume), low, high


# Surfaces that SolidCraft runs on by itself when it extends a tool face, as Fusion does. It continues
# a bounded surface, such as a spline's, straight past its edges, which isn't Fusion's extension. Such a
# tool is written as it is when the pieces show that the cut stays on it.
_RUNS_ON = ("Cylinder", "Cone")
_CURVED = (*_RUNS_ON, "Sphere", "Torus", "EllipticalCylinder", "EllipticalCone", "NurbsSurface")


def _split_tool(feature, tool):
    """(the step's fields, the name of the tool's body) for a tool that isn't a plane or a flat
    face, or None for those two and for what _split_plane refuses by name."""
    kind = type_name(tool)
    try:
        shape = type_name(tool.geometry) if kind == "BRepFace" else ""
    except (AttributeError, RuntimeError):
        return None
    try:
        if kind == "SketchLine" and getattr(tool, "parentSketch", None) is not None:
            return _split_line(feature, tool), None
        if kind == "BRepBody":
            return _split_surface(feature, tool)
        if shape in _CURVED:
            return _split_face_tool(feature, tool)
    except (AttributeError, RuntimeError) as exc:
        raise Unsupported(f"split body: its tool is a {kind} that can't be read: {exc}") from exc
    return None


def offset_surface_name(entity, feature, ctx):
    """The name of the exported offset surface that a body is, or that a face is on. None for anything
    else, also when no exported step gives the body that name or it is in another component."""
    made = getattr(ctx, "offset_surfaces", None)
    if not made or getattr(ctx, "read_only", False):
        return None
    try:
        body = entity if type_name(entity) == "BRepBody" else getattr(entity, "body", None)
        if body is None or body.isSolid is not False:
            return None
        name, home = str(body.name), feature.parentComponent
        if (name not in made or name not in ctx.named_bodies
                or component_key(body.parentComponent) != component_key(home)
                or [str(other.name) for other in items(home.bRepBodies)].count(name) != 1):
            return None
        return name
    except (AttributeError, RuntimeError, TypeError):
        return None


def _split_flat_offset(feature, tool, bodies, ctx):
    """A split by a flat face of an exported offset surface, as that face, so that it follows the
    offset. None for every other tool, and where only a plane can state the split."""
    name = offset_surface_name(tool, feature, ctx) if type_name(tool) == "BRepFace" else None
    if name is None:
        return None  # before its shape is read: a face that Fusion can't read is refused by name elsewhere
    if (type_name(getattr(tool, "geometry", None)) != "Plane"
            or not bodies or any(getattr(body, "isSolid", None) is not True for body in bodies)
            or not isinstance(getattr(feature, "isSplittingToolExtended", None), bool)):
        return None
    return {"tool": {"body": name, "point": units.point3_mm(inner_point(tool))},
            "tool_sheet": "extended" if feature.isSplittingToolExtended else "faces"}, name


def _two_ends_on_offset(ends, sides, extent, profile, start_offset, feature, ctx):
    """The same for two flat ends of which one is at an exported offset surface: SolidCraft's first side
    ends there, and the other one runs its distance the opposite way."""
    for side, definition in enumerate(ends):
        if type_name(definition) != "ToEntityExtentDefinition":
            continue
        plain = {"type": "distance"}
        found = _end_on_offset(definition, plain, profile, start_offset, feature, ctx)
        if found is not plain:
            return {**found, "distance2_mm": sides[1 - side]}
    return extent


def _end_on_offset(definition, extent, profile, start_offset, feature, ctx):
    """The end of an extrude at an exported offset surface, as a point on it and its body's name instead
    of a distance, so that it follows the offset. `extent` itself for every other object."""
    try:
        target = native(getattr(definition, "entity", None) or getattr(definition, "toEntity", None))
    except RuntimeError:
        return extent
    if type_name(target) not in ("BRepFace", "BRepBody"):
        return extent
    name = offset_surface_name(target, feature, ctx)
    if name is None:
        return extent
    if extent["type"] == "to_entity":
        return {**extent, "body": name}
    if extent["type"] != "distance" or type_name(target) != "BRepFace":
        return extent
    origin, _x, _y, normal = _profile_frame(profile)
    level = geometry.dot([a - b for a, b in zip(units.point3_mm(target.geometry.origin), units.point3_mm(origin))],
                         geometry.normalize(units.vector3(normal))) - start_offset
    way = 1 if level >= 0 else -1
    offset = _outward_offset(definition, profile, target, getattr(target, "pointOnFace", None), way)
    if abs(level) <= 1e-6 or abs(level) + offset <= 1e-6:
        return extent  # the object lies where the extrude starts, or the offset leads back past it
    # Fusion ends on the whole plane of a flat face, also beside the face.
    return {"type": "to_entity", "point_mm": units.point3_mm(inner_point(target)), "extend_to_face": True,
            "body": name, **({"to_offset": offset} if offset else {})}


def _extended(feature, what):
    extended = getattr(feature, "isSplittingToolExtended", None)
    if not isinstance(extended, bool):
        raise Unsupported(f"split body: its tool is {what}, and Fusion doesn't say whether it is extended")
    return extended


def _split_line(feature, line):
    """A straight sketch line. Extended, it cuts along the whole plane through it, which is how
    SolidCraft splits by one. The plane is written, because a script has no id to name the sketch by."""
    what = "a SketchLine (Line3D)"
    if not _extended(feature, what):
        raise Unsupported(f"split body: its tool is {what} that isn't extended, and it isn't known that "
                          "Fusion then cuts along the whole plane through the line")
    component, home = getattr(feature, "parentComponent", None), getattr(line.parentSketch, "parentComponent", None)
    if component is None or home is None or component_key(component) != component_key(home):
        raise Unsupported(f"split body: its tool is {what} that isn't known to be in the component of the split")
    plane = _split_tool_plane(line)
    if plane is None:
        raise Unsupported(f"split body: its tool is {what} that can't be read")
    origin, normal = plane
    return {"plane": {"origin": [units.cm_to_mm(v) for v in origin], "normal": normal}}


def _tool_body_name(feature, body, what):
    """The name by which SolidCraft finds the tool's body in the component of the split."""
    name = str(getattr(body, "name", None) or "")
    component, home = getattr(feature, "parentComponent", None), getattr(body, "parentComponent", None)
    if component is None or home is None or component_key(component) != component_key(home):
        raise Unsupported(f"split body: its tool is {what} that isn't known to be in the component of the split")
    if not name or [str(b.name) for b in items(component.bRepBodies)].count(name) != 1:
        raise Unsupported(f"split body: its tool is {what} on a body whose name doesn't name exactly one body")
    return name


def _split_face_tool(feature, face):
    shape = type_name(face.geometry)
    what = f"a BRepFace ({shape})"
    body = getattr(face, "body", None)
    if body is None:
        raise Unsupported(f"split body: its tool is {what}, and Fusion doesn't say which body it is on")
    extended = _extended(feature, what)
    name = _tool_body_name(feature, body, what)
    # Not extended, SolidCraft's "faces" cuts with the picked face exactly as it is.
    fields = {"tool": {"body": name, "point": units.point3_mm(face.pointOnFace)},
              "tool_sheet": "extended" if extended and shape in _RUNS_ON else "faces"}
    if extended and shape not in _RUNS_ON:
        fields["_within"] = dict(point=units.vector3(face.pointOnFace), why=(
            f"its tool is {what} that is extended, and SolidCraft doesn't continue that surface the way Fusion does"))
    return fields, name


def _split_surface(feature, body):
    what = f"a BRepBody {getattr(body, 'name', '')}".rstrip()
    solid = getattr(body, "isSolid", None)
    if solid is not False:
        why = ("a solid body, and SolidCraft only cuts with every face of a surface body" if solid is True
               else "and Fusion doesn't say whether it is solid")
        raise Unsupported(f"split body: its tool is {what}, {why}")
    name = _tool_body_name(feature, body, what)
    faces = items(body.faces)
    if not faces:
        raise Unsupported(f"split body: its tool is {what} without faces")
    sheet, within = "body", {}
    if _extended(feature, what):
        # SolidCraft cuts with a whole surface body only as it is. One face that runs on by itself
        # is the same as that face extended.
        if len(faces) != 1 or type_name(faces[0].geometry) not in ("Plane", *_RUNS_ON):
            within["_within"] = dict(point=None, why=(
                f"its tool is {what}, a surface body that is extended, and only one flat, cylinder, or cone face "
                "can be extended the way Fusion does"))
        else:
            sheet = "extended"
    return {"tool": {"body": name, "point": units.point3_mm(faces[0].pointOnFace)}, "tool_sheet": sheet,
            **within}, name


def _within_tool(feature, within, tool, keep, other, refuse):
    """A tool that Fusion extends cuts the same as it is when the cut never goes past its edge."""
    from . import cuts
    found = [body for body in items(_required(feature, "parentComponent").bRepBodies) if str(body.name) == tool]
    if len(found) != 1:
        refuse(f"{within['why']}; the tool is gone after it, so it isn't known that it cuts no farther than "
               "its edge")
    try:
        cuts.prove_within(keep, other, found[0], within["point"])
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError, Unsupported) as why:
        refuse(f"{within['why']}; {why if isinstance(why, Unsupported) else 'its pieces cannot be measured'}")


def settle_split(feature, entry, ctx):
    """One step for each body split, with its two pieces, from the bodies just after the step."""
    check, within = entry.pop("_split"), entry.pop("_within", None)
    name = entry["name"]

    def refuse(why):
        raise Unsupported(f"SplitBodyFeature {name}: {why}")

    pieces = items(_required(feature, "bodies"))
    names = [str(piece.name) for piece in pieces]
    if len(set(names)) != len(names):
        refuse("two of the pieces have the same name")
    if len(pieces) != 2 * len(check["bodies"]):
        refuse(f"it leaves {len(pieces)} bodies from {len(check['bodies'])}, and only two pieces of each body "
               "can be told apart")
    if any(getattr(getattr(piece, "lumps", None), "count", 1) != 1 for piece in pieces):
        refuse("a piece is in several lumps")
    results = {row["name"]: row for row in split_result_bodies(feature)}
    originals = {body[0] for body in check["bodies"]}
    others = [piece for piece in pieces if str(piece.name) not in originals]
    plane = entry.pop("plane", None)
    made = []
    for body, volume, low, high in check["bodies"]:
        keep = next((piece for piece in pieces if str(piece.name) == body), None)
        if keep is None:
            refuse(f"no piece keeps the name of {body}")
        left = volume - float(_properties(keep).volume)
        fits = [piece for piece in others if abs(float(_properties(piece).volume) - left) <= 1e-4 * volume]
        if len(fits) > 1:
            fits = [piece for piece in fits if _fill_box((keep, piece), low, high)]
        if len(fits) != 1:
            refuse(f"the volumes and boxes don't tell which piece is the rest of {body}")
        other = fits[0]
        others = [piece for piece in others if piece is not other]
        if within:
            _within_tool(feature, within, check["tool"], keep, other, refuse)
        row = {"body": body, "result_bodies": [results[str(keep.name)], results[str(other.name)]]}
        if check["keep"]:
            row["keep_name_at"] = _point_only_on(keep, other) or refuse(
                f"no point tells the piece that keeps the name {body} from the other one")
        if plane is not None:
            row["plane"] = plane
            if not check["keep"]:
                _name_plane_split(row, keep, other, check["flat"], refuse)
        made.append(row)
    tool = check["tool"] or next((row["tool"]["body"] for row in made if "tool" in row), None)
    used_up = _uses_up(feature, tool)
    if used_up and (len(made) > 1 or tool in names):
        refuse(f"it uses up its tool {tool}, which can only be exported for a split of one body whose pieces "
               "have other names")
    entry.pop("body")
    if len(made) > 1:
        entry.update(_split_steps(dict(entry), [(f"s{n}", row) for n, row in enumerate(made, 1)], ctx))
        return
    entry.update(made[0])
    if used_up:
        entry["_more_steps"] = _removal(entry, name, tool)


def _fill_box(pieces, low, high):
    """Whether the boxes of the pieces together are the box from low to high, in cm."""
    boxes = [_box(piece, "split body") for piece in pieces]
    return (all(abs(min(box[0][i] for box in boxes) - low[i]) <= 1e-4 for i in range(3))
            and all(abs(max(box[1][i] for box in boxes) - high[i]) <= 1e-4 for i in range(3)))


def _point_only_on(keep, *others):
    """A point of `keep`, in mm, that lies outside all `others`, or None. Fusion is asked first. For some
    bodies it can't tell, but a point outside a body's box is outside the body too."""
    import adsk.core
    outside = 2

    def as_fusion_says(other, point):
        return int(other.pointContainment(adsk.core.Point3D.create(point.x, point.y, point.z))) == outside

    def beside_its_box(other, point):
        box = other.boundingBox
        return any(getattr(point, a) < getattr(box.minPoint, a) - 1e-5
                   or getattr(point, a) > getattr(box.maxPoint, a) + 1e-5 for a in "xyz")

    for apart in (as_fusion_says, beside_its_box):
        try:
            for face in items(getattr(keep, "faces", None)):
                point = face.pointOnFace
                if all(apart(other, point) for other in others):
                    return units.point3_mm(point)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            pass
    return None


def _split_by_arc(feature, arc, tid, name, suppressed, ctx):
    """A split by a sketch arc. Not extended, Fusion cuts with the arc as drawn, and refuses a body that
    this doesn't cut through. Extended, it goes on from the ends of the arc along their tangents.

    SolidCraft splits by a surface body exactly as it is, so the row asks for a surface from the arc,
    or from the arc with a line on each end. settle_split_arc reads from the pieces which of the two
    Fusion cut along.
    """
    def refuse(why):
        raise Unsupported(f"SplitBodyFeature {name}: split by a sketch arc: {why}")

    if suppressed or getattr(ctx, "read_only", False):
        refuse("the body can only be read just before the step, and the timeline isn't there")
    bodies = _bodies_split(feature)
    if not bodies:
        refuse("Fusion doesn't give the body")
    sid = ctx.resolve(ctx.sketch_ids, arc.parentSketch)
    eid = ctx.resolve(ctx.entity_ids, arc)
    sketch = ctx.sketch_entries.get(sid)
    row = next((row for row in (sketch or {}).get("arcs", []) if row["id"] == eid), None)
    if row is None:
        refuse("its sketch isn't exported before the step")
    if row["construction"]:
        refuse("the arc is construction geometry, which a surface can't be made from")
    plane, (u, v) = sketch["plane"], row["center"]
    x, y = plane["x_dir"], plane["y_dir"]

    def world(a, b):
        return [o + a * i + b * j for o, i, j in zip(plane["origin"], x, y)]

    axis = geometry.normalize(geometry.cross(x, y))
    center = world(u, v)
    sweep = math.radians(row["sweep_deg"])
    turn = math.atan2(row["start"][1] - v, row["start"][0] - u) + sweep / 2
    point = world(u + row["radius_mm"] * math.cos(turn), v + row["radius_mm"] * math.sin(turn))
    body = bodies[0]
    box = getattr(body, "boundingBox", None)
    if box is None:
        refuse("the body has no evaluated box")
    corners = [list(corner) for corner in
               itertools.product(*zip(units.point3_mm(box.minPoint), units.point3_mm(box.maxPoint)))]
    # Past the body on both sides of the sketch, and past it along the tangents.
    reach = max(abs(geometry.dot(_sub(corner, center), axis)) for corner in corners) + 1
    far = max(math.dist(corner, center) for corner in corners) + row["radius_mm"] + 1
    # Each end with the way out of it, along the tangent, in the sketch.
    ends = []
    for (a, b), way in ((row["start"], -1), (row["end"], 1)):
        way = math.copysign(way, sweep * way) / row["radius_mm"]
        ends.append(((a, b), (-(b - v) * way, (a - u) * way)))
    chain = {"kind": "sketch", "id": tid + "_tool", "name": f"{name} tool", "suppressed": False,
             "visible": False,  # Fusion has no sketch here
             "plane": dict(plane), "circles": [], "points": [], "arcs": [{**row, "id": "e2"}],
             "lines": [{"id": key, "start": [a, b], "end": [a + far * i, b + far * j], "construction": False}
                       for key, ((a, b), (i, j)) in zip(("e1", "e3"), ends)]}
    faces = [face for face in items(body.faces)]
    volume = float(_properties(body).volume) * units.CM3_TO_MM3
    return {"id": tid, "name": name, "kind": "split", "suppressed": suppressed, "body": str(body.name),
            "curve_tool": {"sketch": sid, "curves": [eid], "point": point, "distance_mm": 2 * reach},
            "_arc_split": dict(
                center=center, axis=axis, radius=row["radius_mm"], sweep=sweep, volume=volume, chain=chain,
                extended=_extended(feature, "a sketch arc"), start=_sub(world(*row["start"]), center),
                ends=[(world(*at), geometry.normalize(_sub(world(*way), world(0, 0)))) for at, way in ends],
                planes=[_plane_of(f) for f in faces if type_name(f.geometry) == "Plane"],
                cylinders=[_cylinder_of(f) for f in faces if type_name(f.geometry) == "Cylinder"])}


_ON_CUT = 1e-4  # mm


def _plane_of(face):
    normal = geometry.normalize(units.vector3(face.geometry.normal))
    return normal, geometry.dot(normal, units.point3_mm(face.geometry.origin))


def _cylinder_of(face):
    surface = face.geometry
    return (geometry.normalize(units.vector3(surface.axis)), units.point3_mm(surface.origin),
            units.cm_to_mm(surface.radius))


def _is_plane(one, other):
    side = geometry.dot(one[0], other[0])
    return abs(side) > 1 - 1e-12 and abs(one[1] - math.copysign(other[1], side * other[1])) <= _ON_CUT


def _is_cylinder(one, other):
    return (abs(geometry.dot(one[0], other[0])) > 1 - 1e-12 and abs(one[2] - other[2]) <= _ON_CUT
            and math.hypot(*geometry.cross(_sub(one[1], other[1]), other[0])) <= _ON_CUT)


def _edge_marks(face, refuse):
    """The points that show how far a face made by the cut goes: the ends and the middle of its edges."""
    marks = []
    for edge in items(face.edges):
        ends = [getattr(edge, key, None) for key in ("startVertex", "endVertex")]
        if None in ends or type_name(edge.geometry) == "Circle3D":
            refuse("a face that the cut made goes all the way round")
        marks += [units.point3_mm(vertex.geometry) for vertex in ends]
        if type_name(edge.geometry) != "Line3D":
            marks.append(units.point3_mm(edge.pointOnEdge))
    if not marks:
        refuse("a face that the cut made has no edges")
    return marks


def settle_split_arc(feature, entry):
    """Read from the two pieces whether Fusion cut along the arc alone or went on along its tangents.
    Every face that the body didn't have before has to be on the arc or on one of the two lines.
    Returns the sketch of the tool when the arc's own sketch doesn't have it."""
    check = entry.pop("_arc_split")

    def refuse(why):
        raise Unsupported(f"SplitBodyFeature {entry['name']}: split by a sketch arc: {why}")

    pieces = items(_required(feature, "bodies"))
    if len(pieces) != 2:
        refuse(f"it leaves {len(pieces)} bodies, and only a split into two can be checked")
    keep = [piece for piece in pieces if str(piece.name) == entry["body"]]
    if len(keep) != 1 or str(pieces[0].name) == str(pieces[1].name):
        refuse("its pieces don't have the names that show which one is the body split")
    if any(getattr(getattr(piece, "lumps", None), "count", 1) != 1 for piece in pieces):
        refuse("a piece is in several lumps")
    volume = sum(float(_properties(piece).volume) * units.CM3_TO_MM3 for piece in pieces)
    if abs(volume - check["volume"]) > 1e-4 * check["volume"]:
        refuse(f"its pieces hold {volume:.4f} mm3, and the body held {check['volume']:.4f} mm3")
    axis, center, radius = check["axis"], check["center"], check["radius"]
    lines = [(geometry.normalize(geometry.cross(way, axis)), at, way) for at, way in check["ends"]]
    straight, kept = False, []
    for piece in pieces:
        made = False
        for face in items(piece.faces):
            kind = type_name(face.geometry)
            if kind == "Plane" and not any(_is_plane(_plane_of(face), old) for old in check["planes"]):
                line = next((line for line in lines
                             if _is_plane(_plane_of(face), (line[0], geometry.dot(line[0], line[1])))), None)
                if line is None or any(geometry.dot(_sub(mark, line[1]), line[2]) < -_ON_CUT
                                       for mark in _edge_marks(face, refuse)):
                    refuse("it cut along a flat face that doesn't go on from an end of the arc")
                straight = True
            elif kind == "Cylinder" and not any(_is_cylinder(_cylinder_of(face), old) for old in check["cylinders"]):
                if not _is_cylinder(_cylinder_of(face), (axis, center, radius)):
                    refuse("it cut along a round face that isn't the arc's")
                for mark in _edge_marks(face, refuse):
                    out, spare = _sub(mark, center), _ON_CUT / radius
                    turn = math.atan2(geometry.dot(geometry.cross(check["start"], out), axis),
                                      geometry.dot(check["start"], out)) * math.copysign(1, check["sweep"])
                    if not (-spare <= turn <= abs(check["sweep"]) + spare or turn + math.tau <= abs(check["sweep"]) + spare):
                        refuse("it cut along the arc's circle beyond the ends of the arc")
                made = True
            elif piece is keep[0]:
                kept.append(face)
        if not made:
            refuse("a piece has no round face on the arc, where the cut should have made one")
    if straight and not check["extended"]:
        refuse("it went on from the ends of the arc, though Fusion says that the arc isn't extended")
    if straight and abs(check["sweep"]) > math.pi + 1e-9:
        refuse("the lines that go on from its ends would cross")
    for face in kept:
        try:
            entry["keep_name_at"] = units.point3_mm(inner_point(face))
            break
        except Unsupported:
            continue
    else:
        refuse("no point tells the piece that keeps the name from the other one")
    if not straight:
        return None
    entry["curve_tool"].update(sketch=check["chain"]["id"], curves=["e1", "e2", "e3"])
    return check["chain"]


def extract_remove(feature, tid, name, suppressed, ctx):
    # RemoveFeature.entity can be a body proxy or an entire occurrence.
    entities = items(getattr(feature, "bodies", None))
    if not entities:
        entities = items(getattr(feature, "entity", None))
    bodies = []
    for entity in entities:
        if type_name(entity) == "Occurrence":
            selected = items(getattr(entity, "bRepBodies", None))
            if not selected:
                raise Unsupported("remove occurrence: readable named bodies are unavailable")
        else:
            selected = [entity]
        for body in selected:
            body = getattr(body, "nativeObject", None) or body
            if type_name(body) != "BRepBody" or not getattr(body, "name", None):
                raise Unsupported("Remove: only solid or surface bodies with a name can be removed")
            if token(body) not in {token(b) for b in bodies}:
                bodies.append(body)
    if not bodies:
        raise Unsupported("Remove: Fusion doesn't give the removed body")
    names = [str(b.name) for b in bodies]
    if len(set(names)) != len(names):
        raise Unsupported("remove body: two of the bodies it removes have the same name")
    return {"id": tid, "name": name, "kind": "remove", "suppressed": suppressed,
            "bodies": names}


def split_result_bodies(feature):
    """Read identities and geometry at the marker immediately after the split."""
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
        f"AssemblyConstraintSet {name}: constraints between components can't be exported; "
        "the parts stay where they stand, without them")


def shell_walls(feature):
    """The inside and outside thickness of a shell in cm, for the kinds that SolidCraft has."""
    inside = param_value(getattr(feature, "insideThickness", None), 0.0)
    outside = param_value(getattr(feature, "outsideThickness", None), 0.0)
    if inside < 0 or outside < 0 or not (inside > 0 or outside > 0):
        raise Unsupported("shell requires a positive inside or outside thickness")
    both = inside > 0 and outside > 0
    if both and abs(inside - outside) > 1e-9:
        raise Unsupported(f"shell to both sides with {units.cm_to_mm(inside):g} mm inside and "
                          f"{units.cm_to_mm(outside):g} mm outside: SolidCraft's two-sided shell puts "
                          "half of one thickness on each side")
    if int(getattr(feature, "shellType", 0)) != 0:
        raise Unsupported("rounded shell offsets are unsupported")
    return inside, outside


def runs_smoothly(edge):
    """Whether the two faces at an edge go over into each other there. False at a seam."""
    faces = items(edge.faces)
    if len(faces) != 2 or _same_entity(*faces):
        return False
    normals = []
    for face in faces:
        ok, normal = face.evaluator.getNormalAtPoint(edge.pointOnEdge)
        if not ok:
            raise Unsupported("shell: Fusion doesn't give the normal of a face beside an edge, so it isn't known "
                              "whether an opened face runs smoothly into its neighbor")
        normals.append(geometry.normalize(units.vector3(normal)))
    return math.dist(*normals) < _SMOOTH


# Measured with a flat top that goes over into a round: Fusion leaves 14 faces, and SolidCraft 11, with
# another volume. An opened face beside another opened one has no wall between them.
SMOOTH_OPENING = ("shell: an opened face runs smoothly into a face that stays, and SolidCraft ends the wall "
                  "there in another way than Fusion")


def _check_openings(selections):
    """Refuse a shell with an opened face that is tangent to a face that stays, along a shared edge."""
    try:
        for face in selections:
            for edge in items(getattr(face, "edges", None)):
                stays = [other for other in items(edge.faces)
                         if not any(_same_entity(other, opened) for opened in selections)]
                if stays and runs_smoothly(edge):
                    raise Unsupported(SMOOTH_OPENING)
    except (AttributeError, RuntimeError, TypeError) as exc:
        raise Unsupported("shell: the edges of an opened face can't be read, so it isn't known whether it runs "
                          f"smoothly into its neighbor: {exc}") from exc


def extract_shell(feature, tid, name, suppressed, ctx):
    inside, outside = shell_walls(feature)
    both = inside > 0 and outside > 0
    selections = items(getattr(feature, "inputEntities", None))
    if not selections or any(type_name(e) != "BRepFace" for e in selections):
        raise Unsupported("shell requires explicit removable face selections")
    thickness = 2 * formulas.only((inside, outside)) if both else inside or outside
    if not both and formulas.follows(outside if inside else inside):
        thickness = formulas.unstated(thickness)  # the other side is only 0 for now
    if not suppressed:  # the marker isn't at a suppressed step, and it changes no shape
        _check_openings(selections)
    entry = {"id": tid, "name": name, "kind": "shell", "suppressed": suppressed,
             "thickness_mm": units.cm_to_mm(thickness),
             "direction": "both" if both else "inside" if inside else "outside",
             "faces": [units.point3_mm(e.pointOnFace) for e in selections]}
    if both and not suppressed:
        entry["_shell"] = _shell_growth(selections, outside)
    _state_owners(entry, _bodies_picked(selections, feature, ctx))
    return entry


def _box(body, what="shell to both sides"):
    box = getattr(body, "boundingBox", None)
    if box is None:
        raise Unsupported(f"{what}: a body has no evaluated box to check the result with")
    return units.vector3(box.minPoint), units.vector3(box.maxPoint)


def _shell_growth(selections, outside):
    """The body and the box in cm that a two-sided shell has to leave: grown by the outside
    thickness on every side of the box, except where an opened face lies on that side."""
    bodies = {str(face.body.name) for face in selections}
    if len(bodies) != 1:
        raise Unsupported("shell to both sides: opened faces of several bodies")
    low, high = _box(selections[0].body)
    grown = [[v - outside for v in low], [v + outside for v in high]]
    for face in selections:
        if type_name(face.geometry) != "Plane":
            continue
        ok, normal = face.evaluator.getNormalAtPoint(face.pointOnFace)
        if not ok:
            raise Unsupported("shell to both sides: Fusion doesn't show which side of a face is outside")
        normal, point = geometry.normalize(units.vector3(normal)), units.vector3(face.pointOnFace)
        for axis in range(3):
            for side, edge, way in ((0, low, -1), (1, high, 1)):
                if normal[axis] * way > 1 - 1e-9 and abs(point[axis] - edge[axis]) <= 1e-5:
                    grown[side][axis] = edge[axis]
    return dict(body=bodies.pop(), box=grown)


def settle_shell(feature, entry):
    """Compare the box of the shelled body with the one a two-sided shell leaves."""
    check = entry.pop("_shell")
    made = [body for body in items(_required(feature, "bodies")) if str(body.name) == check["body"]]
    if len(made) != 1 or not all(geometry.close(now, expected, 1e-4)
                                 for now, expected in zip(_box(made[0]), check["box"])):
        raise Unsupported("shell to both sides: the body afterward doesn't reach where the outside "
                          "thickness puts it")


def _chamfer_face_edges(edge_set, selections):
    """The edges a chamfer's selections stand for. Fusion chamfers all edges of a selected face;
    the marker is just before the chamfer, where that face still has the edges it had."""
    faces = [e for e in selections if type_name(e) == "BRepFace"]
    if not faces:
        return selections
    if any(type_name(e) not in ("BRepEdge", "BRepFace") for e in selections):
        return [e for e in selections if type_name(e) != "BRepFace"]  # the caller names what else there is
    if type_name(edge_set) != "EqualDistanceChamferEdgeSet":
        raise Unsupported("chamfer selects a face with unequal sizes, and which side gets the first one isn't proven")
    edges = []

    def add(edge):
        if not any(_same_entity(edge, known) for known in edges):
            edges.append(edge)
    for selection in selections:
        if type_name(selection) != "BRepFace":
            add(selection)
            continue
        for edge in items(selection.edges):
            beside = items(edge.faces)
            if len(beside) == 2 and _same_entity(*beside):
                continue  # the seam of a closed face, with nothing to cut
            if len(beside) != 2:
                raise Unsupported("chamfer selects a face with an edge that isn't between two faces")
            normals = []
            for face in beside:
                ok, normal = face.evaluator.getNormalAtPoint(edge.pointOnEdge)
                if not ok:
                    raise Unsupported("chamfer selects a face, and the faces beside one of its edges can't be read")
                normals.append(geometry.normalize(units.vector3(normal)))
            if geometry.dot(*normals) > 1 - 1e-9:
                raise Unsupported("chamfer selects a face with a smooth edge, which can't be chamfered")
            add(edge)
    if getattr(edge_set, "isTangentChain", None) is not False:
        for edge in edges:
            for other in items(edge.tangentiallyConnectedEdges):
                if not any(_same_entity(other, known) for known in edges):
                    raise Unsupported("chamfer selects a face, and its tangent chain runs past that face's edges")
    return edges


def _box_gap(a, b):
    """A lower bound, in cm, of the distance between two edges: the distance between their boxes."""
    low_a, high_a = units.vector3(a.minPoint), units.vector3(a.maxPoint)
    low_b, high_b = units.vector3(b.minPoint), units.vector3(b.maxPoint)
    return math.hypot(*(max(low_b[i] - high_a[i], low_a[i] - high_b[i], 0.0) for i in range(3)))


def _chamfer_edge(edge):
    """An edge's ends and box. A chamfer of distance d changes nothing farther than d from its edge
    only when the edge is a full circle, or a straight line that ends square on flat faces."""
    vertices = [edge.startVertex, edge.endVertex]
    ends = [units.vector3(v.geometry) for v in vertices]
    curve = type_name(edge.geometry)
    if geometry.close(ends[0], ends[1], 1e-7):
        if curve != "Circle3D":
            raise Unsupported(f"a closed {curve} edge")
    elif curve != "Line3D":
        raise Unsupported(f"an open {curve} edge")
    else:
        along = geometry.normalize([b - a for a, b in zip(*ends)])
        sides = items(edge.faces)
        for vertex in vertices:
            for face in items(vertex.faces):
                if any(_same_entity(face, side) for side in sides):
                    continue
                if type_name(face.geometry) != "Plane" or abs(geometry.dot(
                        geometry.normalize(units.vector3(face.geometry.normal)), along)) < 1 - 1e-9:
                    raise Unsupported("an edge that doesn't end square on a flat face")
    return ends, edge.boundingBox


def _chamfer_parts(edge_set, label, sized, ctx, name=None):
    """The steps that one edge set needs, as (own fields, edges, how far each edge's cut reaches in cm, what
    the finished chamfer has to show). It is one, or two when SolidCraft needs both values of `flip`. `label`
    names the set where its edges are refused, and `sized` where its sizes are."""
    kind = type_name(edge_set)
    distance = param_value(getattr(edge_set, "distance", None) or getattr(edge_set, "distanceOne", None))
    if distance is None or not distance > 0:
        raise Unsupported(f"{sized}: chamfer distance must be positive")
    edges = _chamfer_set_edges(edge_set, label, ctx)
    fields = {"distance_mm": units.cm_to_mm(distance)}
    if kind == "EqualDistanceChamferEdgeSet":
        found = [(None, edges, [distance] * len(edges), [])]
    else:
        from . import chamfer_sides
        sizes = {}
        if kind == "TwoDistancesChamferEdgeSet":
            sizes["second"] = second = param_value(getattr(edge_set, "distanceTwo", None))
            if second is None or not second > 0:
                raise Unsupported("chamfer second distance must be positive")
            fields["distance2_mm"] = units.cm_to_mm(second)
        else:
            sizes["angle"] = angle = param_value(getattr(edge_set, "angle", None))
            if angle is None or not 0 < units.rad_to_deg(angle) < 180:
                raise Unsupported("chamfer angle must be between 0 and 180 degrees")
            fields["angle_deg"] = units.rad_to_deg(angle)
        found = chamfer_sides.parts(edges, sized, getattr(edge_set, "isFlipped", None) is True, distance, ctx=ctx, name=name or label, **sizes)
    return [({**fields, **({} if flip is None else {"reference_flip": flip}),
              "edges": [units.point3_mm(edge.pointOnEdge) for edge in own]}, own, reaches, proofs)
            for flip, own, reaches, proofs in found]


def _split_chamfer_sets(feature, sets, entry, ctx):
    """Edge sets as one step for each of their parts: `sets` holds (edge set, its parts). Fusion makes them
    together, so this needs proof from the edges that no chamfer changes an edge of another step.
    Without that proof, only a trial may keep the readable sets in definition order."""
    mixed = len(sets) == 1 and len(sets[0][1]) == 2
    may_try = mixed and not entry.get("suppressed") and not getattr(ctx, "read_only", False)
    if (any(len(parts) == 2 for _, parts in sets) and getattr(ctx, "trying", False)
            and not entry.get("suppressed") and not getattr(ctx, "read_only", False)
            and entry["name"] not in getattr(ctx, "tried", [])):
        # A trial of another step must not change a split that the older checks already prove.
        proven = copy.copy(ctx)
        proven.trying = False
        proven.tries = lambda name, why: False
        try:
            return _split_chamfer_sets(feature, sets, entry, proven)
        except Unsupported:
            pass
    if (len(sets) > 1 and any(len(parts) == 2 for _, parts in sets)
            and getattr(ctx, "trying", False) and not entry.get("suppressed")
            and not getattr(ctx, "read_only", False)):
        return _mixed_chamfer_sets_trial(sets, entry, ctx)
    if may_try and getattr(ctx, "trying", False):
        return _mixed_chamfer_steps(feature, sets[0], entry, ctx)
    if len(sets) == 1 and type_name(sets[0][0]) == "TwoDistancesChamferEdgeSet":
        try:
            special = _mixed_chamfer_steps(feature, sets[0], entry, ctx)
        except Unsupported as why:
            if may_try:
                _tries(ctx, entry["name"], str(why))
            raise
        except (AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
            special = None
        if special is not None:
            return special
    noted = []

    def unproven(why):
        if noted:  # one note for the step says enough
            return
        if (len(sets) < 2 and not may_try) or not _tries(ctx, entry["name"], why):
            raise Unsupported(why)
        noted.append(why)

    steps, made = [], []
    for number, (edge_set, parts) in enumerate(sets, 1):
        label = f"chamfer set {number}"
        chain = _fillet_set_edges(edge_set, feature, label, ctx)
        if len(chain) != sum(len(edges) for _, edges, _, _ in parts):
            raise Unsupported(f"{label}: its tangent chain has edges that the set doesn't list, "
                              "so the sets can't be made one by one")
        for fields, edges, reaches, _ in parts:
            if None in reaches:
                why = (f"{label}: how far its angle cuts along the second face can't be worked out, "
                       "so the sets can't be made one by one")
                if may_try:
                    _tries(ctx, entry["name"], why)
                raise Unsupported(why)
            shapes = []
            for edge, reach in zip(edges, reaches):
                try:
                    shapes.append((*_chamfer_edge(edge), reach))
                except (AttributeError, RuntimeError, TypeError) as exc:
                    raise Unsupported(f"{label}: its edges can't be read, so the sets can't be made one by one") from exc
                except Unsupported as why:
                    unproven(f"{label} has {why}, so it isn't proven that it leaves the other sets' "
                             "edges unchanged")
            for other, known in made:
                for (ends, box, reach), (others, their_box, their_reach) in itertools.product(shapes, known):
                    if any(geometry.close(a, b, 1e-6) for a in ends for b in others):
                        unproven(f"chamfer edge sets {other} and {number} share a vertex; "
                                 "their corner depends on both being made together")
                    if _box_gap(box, their_box) > reach + their_reach + 1e-6:
                        continue
                    if other == number:
                        unproven(f"{label}: its edges need opposite reference faces and are too close together "
                                 "to be cut one after the other")
                    else:
                        unproven(f"chamfer edge sets {other} and {number} are too close together "
                                 "to prove that neither changes an edge of the other")
            made.append((number, shapes))
            steps.append((f"s{len(steps) + 1}", fields))
    return _split_steps(entry, steps, ctx)


def _mixed_chamfer_steps(feature, own, entry, ctx):
    """Two reference groups that meet: keep whole groups, and select surviving points conservatively."""
    from . import chamfer_sides as sides
    label = "chamfer set 1"
    edge_set, parts = own
    if len(parts) != 2:
        return None
    if (getattr(ctx, "trying", False) and not entry.get("suppressed")
            and not getattr(ctx, "read_only", False)):
        why = (f"{label}: its edges need opposite reference faces and are too close together "
               "to be cut one after the other")
        if _tries(ctx, entry["name"], why):
            return _mixed_chamfer_trial(parts, entry)
    rows = [[SimpleNamespace(edge=e, ends=sides._ends(e)) for e in part[1]] for part in parts]
    if any(row.ends is None for group in rows for row in group):
        return None
    if not any(sides._meeting(a, b) for a in rows[0] for b in rows[1]):
        return None  # retain the existing separation and square-end checks
    chain = _fillet_set_edges(edge_set, feature, "chamfer set 1", ctx)
    if len(chain) != sum(len(part[1]) for part in parts):
        raise Unsupported(f"{label}: its tangent chain has edges that the set doesn't list, "
                          "so the sets can't be made one by one")
    for a, reach in zip(parts[0][1], parts[0][2]):
        for b, other_reach in zip(parts[1][1], parts[1][2]):
            ar, br = SimpleNamespace(ends=sides._ends(a)), SimpleNamespace(ends=sides._ends(b))
            if not sides._meeting(ar, br):
                if (reach is None or other_reach is None or
                        _box_gap(a.boundingBox, b.boundingBox) <= reach + other_reach + 1e-6):
                    raise Unsupported(f"{label}: its edges need opposite reference faces and are too close together "
                                      "to be cut one after the other")
    parts = sorted(parts, key=lambda part: -len(part[1]))
    first, second = parts
    fields = dict(second[0])
    points = []
    for edge in second[1]:
        # A box contains its whole edge. Outside every earlier cut's reach, a point survives.
        candidates = [edge.pointOnEdge, *sides._points(edge)]
        safe = None
        for candidate in candidates:
            at = units.vector3(candidate)
            if all(reach is not None and math.hypot(*(
                    max(units.vector3(other.boundingBox.minPoint)[i] - at[i],
                        at[i] - units.vector3(other.boundingBox.maxPoint)[i], 0.0)
                    for i in range(3))) > reach + 1e-6
                   for other, reach in zip(first[1], first[2])):
                safe = units.point3_mm(candidate)
                break
        if safe is None:
            raise Unsupported(f"{label}: its edges need opposite reference faces and are too close together "
                              "to be cut one after the other")
        points.append(safe)
    fields["edges"] = points
    return _split_steps(entry, [("s1", first[0]), ("s2", fields)], ctx)


def _chamfer_after(first, second):
    """Pick surviving points for the second group, or the farthest candidates in an unproven trial."""
    from . import chamfer_sides as sides
    points = []
    for edge in second[1]:
        candidates = [edge.pointOnEdge, *sides._points(edge)]
        ranked = []
        for candidate in candidates:
            at = units.vector3(candidate)
            gaps = [math.hypot(*(max(units.vector3(other.boundingBox.minPoint)[i] - at[i],
                                     at[i] - units.vector3(other.boundingBox.maxPoint)[i], 0.0)
                                 for i in range(3)))
                    for other in first[1]]
            clearance = min(gap if reach is None else gap - reach
                            for gap, reach in zip(gaps, first[2]))
            proven = all(reach is not None and gap > reach + 1e-6
                         for gap, reach in zip(gaps, first[2]))
            ranked.append((proven, clearance, candidate))
        # Keep the older selection when a candidate is proven safe. Otherwise maximize the
        # smallest clearance from an earlier cut. An unknown reach gives only a ranking, not proof.
        chosen = next((candidate for proven, _, candidate in ranked if proven), None)
        if chosen is None:
            chosen = max(ranked, key=lambda row: row[1])[2]
        points.append(units.point3_mm(chosen))
    return points


def _mixed_chamfer_trial(parts, entry):
    """Four ordered readings of one mixed set, each kept together so a way replaces both cuts."""
    first, second = sorted(parts, key=lambda part: -len(part[1]))
    forward, reverse = _chamfer_after(first, second), _chamfer_after(second, first)
    base = {key: value for key, value in entry.items() if key != "other_ways" and not key.startswith("_")}

    def reading(one, points, chain):
        return {**base, **one[0], "opposite_edges": points, "tangent_chain": chain}

    readings = [reading(first, forward, True), reading(second, reverse, True),
                reading(first, forward, False), reading(second, reverse, False)]
    row = {**entry, **readings[0]}
    row["other_ways"] = [*entry.get("other_ways", []),
                         *({"if_shape_differs": True, "steps": [way]} for way in readings[1:])]
    return row


def _mixed_chamfer_sets_trial(sets, entry, ctx):
    """Keep each set's two reference cuts together, while retaining the order of several sets."""
    steps = []
    for number, (_, parts) in enumerate(sets, 1):
        suffix = f"s{number}"
        own = {**entry, "id": entry["id"] if number == 1 else f"{entry['id']}_{suffix}",
               "name": f"{entry['name']}_{suffix}"}
        if len(parts) == 2:
            label = f"chamfer set {number}"
            why = (f"{label}: its edges need opposite reference faces and are too close together "
                   "to be cut one after the other")
            if not _tries(ctx, entry["name"], why):
                raise Unsupported(why)
            own = _mixed_chamfer_trial(parts, own)
        else:
            own.update(parts[0][0])
        steps.append((suffix, own))
    return _split_steps(entry, steps, ctx)


def _chamfer_set_edges(edge_set, label, ctx=None):
    edges = own_picks(items(getattr(edge_set, "edges", None)), ctx)
    if not edges:
        raise Unsupported(f"{label} requires explicit edge selections; Fusion gave none")
    edges = _chamfer_face_edges(edge_set, edges)
    if not edges:
        raise Unsupported(f"{label} requires explicit edge selections; its faces have no edge to cut")
    others = sorted({type_name(e) or "unknown" for e in edges if type_name(e) != "BRepEdge"})
    if others:
        raise Unsupported(f"{label} requires explicit edge selections; it also selects " + ", ".join(others))
    return edges


def flat_corner_note(name):
    """Fusion's default corner has a small flat where three chamfers meet. SolidCraft cuts a mitered one."""
    return (f"{name}: three or more chamfered edges meet at a corner. Fusion cuts a small flat there, and "
            "SolidCraft a pointed corner, so the shape is slightly different at that corner")


def _edges_meet(ends, count):
    """Whether `count` or more of the edges with these ends (mm) share a vertex."""
    return any(sum(any(geometry.close(point, end) for end in other) for other in ends) >= count
               for own in ends for point in own)


def _past_corners(start, end, corners, distance):
    """The middle (cm) of what the cuts of `corners` leave of a straight edge, or None when nothing is left.
    Each cut takes twice the chamfer's `distance` from its end of the edge."""
    cut = [2 * distance if any(geometry.close(at, corner) for corner in corners) else 0.0 for at in (start, end)]
    length = math.dist(start, end)
    if length <= sum(cut) + 1e-6:
        return None
    share = (cut[0] + length - cut[1]) / 2 / length
    return [a + share * (b - a) for a, b in zip(start, end)]


def _flat_corners(edges, distance, ctx):
    """How to cut the flats of a default corner in SolidCraft, for the edges of one equal-distance set:
    the corners (mm), a point on each edge (mm) that is still there once the corners are cut off, and the
    name of the body. None when any of the corners isn't proven to be a plain one.

    Three chamfers of distance d that meet at a square corner have the planes y + z = d, x + z = d, and
    x + y = d. They cross in pairs on the three faces, at (d, d, 0), (d, 0, d), and (0, d, d). Fusion's
    flat goes through those points, so it is the plane x + y + z = 2d: the one that cuts off the corner
    2d along each edge. Cut first, it leaves edges that begin 2d from the corner.
    """
    try:
        rows, corners = [], []  # (edge, its two vertices, their points in cm)
        for edge in edges:
            vertices = (edge.startVertex, edge.endVertex)
            rows.append((edge, vertices, [units.vector3(vertex.geometry) for vertex in vertices]))
        names = {str(edge.body.name) for edge in edges}
        if len(names) != 1 or not names <= ctx.named_bodies:
            return None  # SolidCraft takes the nearest body when none is named
        for _, vertices, ends in rows:
            for vertex, at in zip(vertices, ends):
                if any(geometry.close(at, known) for known in corners):
                    continue
                meeting = [(edge, own) for edge, _, own in rows if any(geometry.close(at, end) for end in own)]
                if len(meeting) < 3:
                    continue
                if len(meeting) > 3 or any(type_name(edge.geometry) != "Line3D" for edge, _ in meeting):
                    return None
                ways = [geometry.normalize(_sub(own[1], own[0]) if geometry.close(at, own[0])
                                           else _sub(own[0], own[1])) for _, own in meeting]
                if any(abs(geometry.dot(a, b)) > 1e-9 for a, b in itertools.combinations(ways, 2)):
                    return None
                # A corner that sticks out has three flat faces, and each looks away from one edge.
                faces, across = items(vertex.faces), set()
                for face in faces:
                    ok, normal = face.evaluator.getNormalAtPoint(vertex.geometry)
                    if not ok or type_name(face.geometry) != "Plane":
                        return None
                    normal = geometry.normalize(units.vector3(normal))
                    across |= {i for i, way in enumerate(ways) if geometry.dot(normal, way) < -1 + 1e-9}
                if len(faces) != 3 or len(across) != 3:
                    return None
                corners.append(at)
        points = []
        for edge, _, (start, end) in rows:
            if not any(geometry.close(at, corner) for at in (start, end) for corner in corners):
                points.append(units.point3_mm(edge.pointOnEdge))
                continue
            middle = _past_corners(start, end, corners, distance)
            if middle is None:
                return None
            points.append([units.cm_to_mm(v) for v in middle])
    except (AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
        return None
    return ([[units.cm_to_mm(v) for v in at] for at in corners], points, names.pop()) if corners else None


def cut_corners(row, corners, points, body):
    """Make a chamfer's `row` cut the flats of `corners` first. All points are in mm, and `points` are on
    what is left of its edges. The chamfer without the flats stays as a second way to write the row."""
    plain = {key: value for key, value in row.items() if key != "_more_steps"}
    plain["body"] = body
    row.update(flat_corners=corners, edges=points, body=body, other_ways=[
        {"steps": [plain], "if_shape_differs": True, "note": flat_corner_note(row["name"])}])


def _cut_flat_corners(entry, feature, sets, ctx):
    """Make the chamfer cut the flats of its corners, when every corner is proven. Gives whether it does.

    The chamfer without them stays as a second way to write each step, for a SolidCraft that refuses the
    cut: its shape is only slightly different, and it's compared with Fusion's like any other."""
    rows = [entry, *entry.get("_more_steps", [])]
    if len(rows) != len(sets) or any(type_name(es) != "EqualDistanceChamferEdgeSet" for es in sets):
        return False
    found = []
    for number, edge_set in enumerate(sets, 1):
        edges = _chamfer_set_edges(edge_set, f"chamfer set {number}", ctx)
        try:
            if (all(type_name(edge) == "BRepEdge" for edge in items(edge_set.edges))
                    and len(_fillet_set_edges(edge_set, feature, "chamfer", ctx)) != len(edges)):
                return False  # its tangent chain has edges that the step doesn't list
            ends = [[units.point3_mm(v.geometry) for v in (edge.startVertex, edge.endVertex)] for edge in edges]
        except (AttributeError, RuntimeError, Unsupported):
            return False
        cut = _flat_corners(edges, param_value(edge_set.distance), ctx) if _edges_meet(ends, 3) else None
        if cut is None and _edges_meet(ends, 3):
            return False
        found.append(cut)
    if not any(found):
        return False
    for row, cut in zip(rows, found):
        if cut is not None:
            cut_corners(row, *cut)
    return True


def _check_chamfer_corners(feature, sets, ctx=None):
    """SolidCraft cuts mitered corners. Fusion's default corner and its blended one have the same shape as
    that where two edges share a vertex. Where three or more do, the default corner has a flat as well,
    and a blended one is refused. Returns whether there is such a default corner."""
    corner = int(getattr(feature, "cornerType", 0) or 0)
    if corner == 1:
        return False
    what = {0: "default", 2: "blended"}.get(corner, "special")
    ends = []
    for number, edge_set in enumerate(sets, 1):
        label = f"chamfer set {number} with a {what} corner"
        try:
            edges = _chamfer_set_edges(edge_set, label, ctx)
            if all(type_name(edge) == "BRepEdge" for edge in items(edge_set.edges)):
                edges = _fillet_set_edges(edge_set, feature, label, ctx)
        except Unsupported:
            if corner:
                raise
            return False  # the step itself says why it can't be exported
        for edge in edges:
            try:
                ends.append([units.point3_mm(v.geometry) for v in (edge.startVertex, edge.endVertex)])
            except (AttributeError, RuntimeError):
                if corner:
                    raise Unsupported(f"{label}: the vertices of its edges can't be read") from None
    if corner:
        if _edges_meet(ends, 3 if corner == 2 else 2):
            raise Unsupported(f"chamfer with a {what} corner: only a default or mitered corner can be exported "
                              f"where {'three or more ' if corner == 2 else ''}chamfered edges meet")
        return False
    return _edges_meet(ends, 3)


def extract_chamfer(feature, tid, name, suppressed, ctx):
    sets = items(getattr(feature, "edgeSets", None))
    if sets and getattr(ctx, "own_part", None) is not None:
        sets = [es for es in sets if own_picks(items(getattr(es, "edges", None)), ctx)]
        if not sets:
            raise NothingHere("it cuts no edge of this part")
    flat = _check_chamfer_corners(feature, sets, ctx)
    entry = _chamfer_entry(feature, sets, tid, name, suppressed, ctx)
    if flat and not _cut_flat_corners(entry, feature, sets, ctx):
        ctx.warn(flat_corner_note(name))
    return entry


_CHAMFER_SETS = ("EqualDistanceChamferEdgeSet", "TwoDistancesChamferEdgeSet", "DistanceAndAngleChamferEdgeSet")


def _chamfer_entry(feature, sets, tid, name, suppressed, ctx):
    if suppressed or getattr(ctx, "read_only", False):
        ctx = copy.copy(ctx)
        ctx.trying = False
        ctx.tries = lambda name, why: False
    kinds = [type_name(edge_set) for edge_set in sets]
    if not kinds or any(kind not in _CHAMFER_SETS for kind in kinds):
        raise Unsupported("chamfer " + ", ".join(kinds) + ": only sets with Equal distance, Two distances, or "
                          "Distance and angle can be exported")
    entry = {"id": tid, "name": name, "kind": "chamfer", "suppressed": suppressed}
    if len(sets) == 1:
        found = [(sets[0], _chamfer_parts(sets[0], "chamfer", kinds[0], ctx, name))]
    else:
        found = [(edge_set, _chamfer_parts(edge_set, f"chamfer set {number}", f"chamfer set {number}", ctx, name))
                 for number, edge_set in enumerate(sets, 1)]
    parts = [part for _, own in found for part in own]
    entry = {**entry, **parts[0][0]} if len(parts) == 1 else _split_chamfer_sets(feature, found, entry, ctx)
    proofs = [proof for *_, own in parts for proof in own]
    if proofs and not suppressed and not getattr(ctx, "read_only", False):
        entry["_sides"] = proofs  # `chamfer_sides.prove` compares them with the finished chamfer
    return entry


def extract_joint(feature, tid, name, suppressed, ctx):
    motion = getattr(feature, "jointMotion", None)
    raise Unsupported(f"{type_name(feature)} {name}: {type_name(motion) or 'unknown motion'} between components: SolidCraft has nothing exact for it")


def selected_pattern_faces(feature):
    """The faces a pattern repeats, or [] when it repeats anything else as well."""
    entities = items(getattr(feature, 'inputEntities', None))
    return entities if all(type_name(e) == 'BRepFace' for e in entities) else []


# Fusion features whose own faces can stand for them, and that SolidCraft can repeat as features.
_FACE_MAKERS = {'ExtrudeFeature': 'extrude', 'RevolveFeature': 'revolve', 'SweepFeature': 'sweep',
                'LoftFeature': 'loft', 'HoleFeature': 'hole'}


def _feature_faces(feature):
    """The faces of a feature, or None when Fusion refuses to give them. They then have no known
    maker, which refuses the pattern."""
    try:
        return items(getattr(feature, 'faces', None))
    except (AttributeError, RuntimeError):
        return None


def _surface_name(face):
    try:
        return type_name(face.geometry) or 'unknown surface'
    except (AttributeError, RuntimeError):
        return 'unknown surface'


def _same_entity(a, b):
    # Fusion compares two wrappers of one entity as equal.
    return a is b or token(a) == token(b) or bool(a == b)


def face_makers(faces, earlier, what="pattern", tries=lambda why: False):
    """The earlier steps that made exactly the selected faces, as (step, faces as they are now).
    `earlier` holds (timeline object, feature, exported entry); the marker is just before
    the step, and `what` names its kind. `tries` says whether the features may be repeated although the
    selected faces don't prove that this does the same (see Context.tries)."""
    owners = [[] for _ in faces]
    makers, unread = [], []
    for step in earlier:
        _, feature, entry = step
        own = _feature_faces(feature)
        if own is None:
            unread.append(entry['name'])
            continue
        hits = [[i for i, face in enumerate(faces) if _same_entity(face, other)] for other in own]
        if not any(hits):
            continue
        name = entry['name']
        for i in {i for found in hits for i in found}:
            owners[i].append(name)
        makers.append((step, own, sum(map(bool, hits))))
    repeats = [maker for maker in makers if maker[0][2].get('kind') == _FACE_MAKERS.get(type_name(maker[0][1]), '')
               and maker[0][2].get('operation', 'cut') in ('join', 'cut')]
    for names in owners:
        if len(names) > 1:
            why = f'{what} of faces: ' + ' and '.join(names) + ' both made or changed a selected face'
            if not repeats or not tries(why):
                raise Unsupported(why)
            makers = repeats  # the other steps only changed the faces
            break
    for (_, feature, entry), own, selected in makers:
        name = entry['name']
        if selected < len(own):
            why = f'{what} of faces: only some of the faces of {name} are selected ({selected} of {len(own)})'
            if not repeats or not tries(why):
                raise Unsupported(why)
        if entry.get('kind') == 'unsupported':
            raise Unsupported(f"{what} of faces: {name} made them, and it can't be exported itself")
        if entry.get('kind') != _FACE_MAKERS.get(type_name(feature), ''):
            why = (f'{what} of faces: {name} made them, and a {type_name(feature)} '
                   "can't be repeated as a feature")
            if entry.get('kind') == 'offset_faces' and what == 'mirror':
                tries(why)  # a trial knows whose faces the offset moved, and doesn't come here
            raise Unsupported(why)
        if entry['kind'] != 'hole' and entry.get('operation') not in ('join', 'cut'):
            raise Unsupported(f"{what} of faces: {name} doesn't add to or cut a body")
    if not all(owners):
        missing = [_surface_name(face) for face, names in zip(faces, owners) if not names]
        raise Unsupported(f'{what} of faces: no earlier feature in this component made all the selected faces, '
                          "and the first reading doesn't repeat faces on their own"
                          f'; without a maker: {len(missing)} of {len(faces)} ({", ".join(sorted(set(missing)))})'
                          + (f"; Fusion doesn't give the faces of {', '.join(unread)}" if unread else ''))
    try:
        return [(step, _pattern_faces(own)) for step, own, _ in makers]
    except (AttributeError, RuntimeError, TypeError):
        raise Unsupported(f"{what} of faces: Fusion doesn't give the shape of the selected faces") from None


def makers_of(faces, earlier, offsets=False):
    """The earlier steps that can be repeated and have one of `faces` among theirs."""
    found = []
    for step in earlier:
        entry = step[2]
        makes = entry.get("kind") in _FACE_MAKERS.values() or (offsets and entry.get("kind") == "offset_faces")
        if not makes or entry.get("operation", "cut") not in ("join", "cut"):
            continue
        own = _feature_faces(step[1]) or ()
        if any(_same_entity(face, other) for face in faces for other in own):
            found.append(step)
    return found


def before_offsets(earlier, picked, moved):
    """Look behind the offsets that made a face of `picked`: the steps in `earlier` without them, the faces
    to look for, and the offsets' entries. `moved` holds the steps whose faces each offset moved."""
    offsets, faces, needed = [], list(picked), set()
    for step in reversed(earlier):
        entry = step[2]
        makers = (moved.get(entry["id"]) or moved.get(entry["name"])) if entry.get("kind") == "offset_faces" else None
        if not makers:
            continue
        # Fusion can give a moved face to the step that made it, and then lists none for the offset.
        own = _feature_faces(step[1]) or [face for maker in makers for face in _feature_faces(maker[1]) or ()]
        mine = [face for face in faces if any(_same_entity(face, other) for other in own)]
        if mine or entry["name"] in needed:
            offsets.append((entry, makers))
            needed.update(maker[2]["name"] for maker in makers)
            faces = [face for face in faces if face not in mine]
    offsets.reverse()
    leaves = []
    for entry, makers in offsets:
        for maker in makers:
            if maker[2].get("kind") != "offset_faces" and all(maker[2] is not old[2] for old in leaves):
                leaves.append(maker)
    return [(entry, leaves) for entry, _ in offsets], faces


def mirror_offsets(entry, offsets):
    """Move the images of the faces that the offsets moved too, as further steps of the mirror."""
    offsets = [row for offset in offsets for row in (offset, *offset.get("_more_steps", []))]
    plane = entry["plane"]
    def image(point):
        reach = 2 * geometry.dot([a - b for a, b in zip(point, plane["origin"])], plane["normal"])
        return [a - reach * n for a, n in zip(point, plane["normal"])]
    entry["_more_steps"] = entry.get("_more_steps", []) + [
        {key: value for key, value in offset.items() if key in ("kind", "suppressed", "distance_mm", "body")}
        | {"id": f"{entry['id']}_offset{n}", "name": f"{entry['name']}_offset{n}",
           "faces": [image(point) for point in offset["faces"]]}
        for n, offset in enumerate(offsets, 1)]


def check_faces_unchanged(feature, name, now, what="pattern"):
    """Compare a feature's faces just after it, where the marker is, with those before the pattern."""
    try:
        made = _pattern_faces(_feature_faces(feature))
    except (AttributeError, RuntimeError, TypeError):
        made = []
    if len(made) != len(now) or not _faces_fit(made, now, [_pattern_shift([0, 0, 0])]):
        raise Unsupported(f'{what} of faces: a later step changed the faces of {name}')


def _pattern_selection(feature, ctx=None, allow_components=False, seeds=(), allow_suppressed=False,
                       face_picks=None):
    """`seeds` are the features that made the selected faces, when the pattern repeats faces."""
    if face_picks is not None:
        return {'faces': face_picks, 'body': face_picks[0]['body']}
    selections = getattr(feature, 'inputEntities', None)
    if selections is None:
        raise Unsupported('pattern: Fusion doesn\'t give what it repeats')
    entities = list(seeds) or items(selections)
    kinds = [type_name(e) for e in entities]
    # Refuse geometry and assembly selections before requiring seed names:
    # faces need not have names, and occurrences cannot map to body copies.
    refused = []
    if 'BRepFace' in kinds:
        refused.append('face')
    if 'Occurrence' in kinds and not (allow_components and all(k == 'Occurrence' for k in kinds)):
        refused.append('occurrence')
    if refused:
        raise Unsupported('pattern ' + ' and '.join(refused) + ' selections are not supported (mixed or unsupported kinds: ' + ', '.join(sorted(set(kinds))) + '); ' + ', '.join(type_name(e) + ' ' + str(getattr(e, 'name', '')) for e in entities))
    if not entities:
        raise Unsupported('pattern: what it repeats has no name to find it by')
    if allow_components and all(kind == 'Occurrence' for kind in kinds):
        key = 'components'
    elif all(kind == 'BRepBody' for kind in kinds):
        key = 'bodies'
    elif all(kind.endswith('Feature') for kind in kinds):
        key = 'features'
    elif all(kind == 'BRepBody' or kind.endswith('Feature') for kind in kinds):
        raise Unsupported('pattern mixed body and feature selections are not supported; ' + ', '.join(type_name(e) + ' ' + str(getattr(e, 'name', '')) for e in entities))
    else:
        raise Unsupported('pattern unsupported selection types: ' + ', '.join(sorted(set(kinds))) +
                          '; ' + ', '.join(type_name(e) + ' ' + str(getattr(e, 'name', '')) for e in entities))
    if any(not getattr(e, 'name', None) for e in entities):
        raise Unsupported('pattern: what it repeats has no name to find it by')
    # Fusion's property is suppressedElementsIds.
    if not allow_suppressed and _suppressed_count(feature):
        raise Unsupported('pattern suppressed elements')
    moved = _moved_bodies(entities) if key == 'features' else None
    if moved:
        return {'bodies': moved, 'join': False}
    names = _seed_names(entities, ctx) if key == 'features' else [str(e.name) for e in entities]
    return {key: names, 'join': key == 'features'}


def _moved_bodies(entities, allow_copies=False):
    """The names of the bodies that the steps `entities` move, or None when one isn't a move of bodies.
    When Fusion makes new bodies, the pattern is one of these bodies."""
    names = []
    for entity in entities:
        if type_name(entity) != 'MoveFeature' or (not allow_copies and getattr(entity, 'isCopy', False)):
            return None
        try:
            bodies = items(getattr(entity, 'inputEntities', None))
        except RuntimeError:
            bodies = []
        try:
            bodies = bodies or items(getattr(entity, 'bodies', None))
        except RuntimeError:
            return None
        if not bodies or any(type_name(body) != 'BRepBody' or not getattr(body, 'name', None) for body in bodies):
            return None
        names += [name for name in (str(body.name) for body in bodies) if name not in names]
    return names


def _check_moves(feature, entry, check):
    """A pattern of moves must make bodies, or be a trial of repeating one translation in place."""
    before = check.get('move_before', check.get('before'))
    if before is None or not (check.get('moves') or 'move_before' in check):
        return False
    after = _part_body_names(feature, ())
    if after is not None and len(after) <= len(before):
        why = "it repeats a move, and Fusion made no new body for it"
        move = check.get('repeat_move')
        try:
            hidden = any(getattr(e, 'isSuppressed', False) is True
                         for e in items(getattr(feature, 'patternElements', None)))
        except (AttributeError, RuntimeError, TypeError):
            hidden = True
        if (move is None or sorted(after) != sorted(before) or hidden
                or not _tries(check.get('move_ctx'), entry['name'], why)):
            raise Unsupported(why)
        entry.clear()
        entry.update(move)
        return True
    if check.get('move_refused') is not None:
        raise check['move_refused']
    return False


def _rectangular_move(feature, tid, name, suppressed, ctx, seeds):
    """Read a possible repeated translation before the marker moves; never keep Fusion objects."""
    if seeds or suppressed or getattr(ctx, 'read_only', False):
        return None
    try:
        entities = items(feature.inputEntities)
        if not entities or not all(type_name(e).endswith('Feature') for e in entities):
            return None
        moves = [e for e in entities if type_name(e) == 'MoveFeature']
        bodies = _moved_bodies(moves, allow_copies=True)
        before = _part_body_names(feature, bodies or ())
        if not bodies or before is None:
            return None
    except (AttributeError, RuntimeError, TypeError):
        return None
    check = {'move_before': before, 'move_bodies': bodies, 'move_ctx': ctx, 'repeat_move': None}
    try:
        if (len(entities) != 1 or getattr(moves[0], 'isCopy', False)
                or getattr(moves[0], 'isSuppressed', False) or _suppressed_count(feature)):
            return check
        # Reuse the Move reader's rigid matrix and its conversion from cm to mm.
        known = ctx.resolve(getattr(ctx, 'moves_read', {}), moves[0])
        move = ({**known, 'id': tid, 'name': name} if known
                else extract_move(Reads(moves[0]), tid, name, suppressed, ctx))
        if move['kind'] != 'move' or '_lost_move' in move:
            return check
        matrix = move['matrix']
        if any(abs(matrix[r][c] - (1 if r == c else 0)) > 1e-9 for r in range(3) for c in range(3)):
            return check
        counts = [_pattern_count(getattr(feature, 'quantity' + suffix)) for suffix in ('One', 'Two')]
        repeats = int(counts[0]) * int(counts[1]) - 1
        matrix = [list(row) for row in matrix]
        for row in matrix[:3]:
            row[3] *= repeats
        if all(math.isfinite(value) for row in matrix for value in row):
            check['repeat_move'] = {**move, 'matrix': matrix}
    except (Unsupported, AttributeError, RuntimeError, TypeError, ValueError, OverflowError):
        pass
    return check


def _suppressed_count(feature):
    """How many elements the pattern says are suppressed."""
    return max(len(items(getattr(feature, key, None))) for key in ('suppressedElementsIds', 'suppressedElements'))


def _pattern_count(value):
    import math
    value = param_value(value)
    if value is None or not math.isfinite(value) or value < 1 or int(value) != value:
        raise Unsupported('pattern quantity must be a positive integer')
    return formulas.whole(value)


class _NoPatternLine(Unsupported):
    """What a pattern follows or turns about isn't a line we can read. Its instances may still show it."""


def _pattern_axis(entity, circular=False):
    """The line a pattern follows or turns about: its direction, a point on it, and whether Fusion
    states its sense. A straight or round edge fixes the line, but not which way the pattern runs."""
    entity = native(entity)
    # A sketch curve's `geometry` is in the sketch's own axes.
    axis = getattr(entity, 'worldGeometry' if type_name(entity).startswith('Sketch') else 'geometry', None)
    kind = type_name(axis)
    stated = hasattr(axis, 'direction')
    if stated:
        vector = units.vector3(axis.direction)
        origin = getattr(axis, 'origin', None) or getattr(axis, 'startPoint', None)
    elif kind == 'Line3D':
        origin = axis.startPoint
        vector = [b - a for a, b in zip(units.vector3(origin), units.vector3(axis.endPoint))]
    elif circular and kind in ('Circle3D', 'Arc3D'):
        origin, vector = axis.center, units.vector3(axis.normal)
    else:
        raise _NoPatternLine(('pattern axis requires a straight line, a round edge, or a construction axis' if circular
                              else 'pattern direction requires a straight line or construction axis')
                             + '; Fusion gives ' + (type_name(entity) or 'none'))
    if circular and origin is None:
        raise _NoPatternLine('circular pattern axis has no origin')
    direction = geometry.normalize(vector)
    if not geometry.dot(direction, direction) > 0.99:
        raise Unsupported('pattern direction is zero')
    return direction, origin, stated


def _read_pattern_axis(feature, key, ctx, suppressed, circular=False):
    """What _pattern_axis gives, moved into the pattern's part, and None; or None, and why the line
    can't be read."""
    try:
        picked = getattr(feature, key, None)
        direction, origin, stated = _pattern_axis(picked, circular)
    except _NoPatternLine as why:
        return None, str(why)
    except RuntimeError as exc:
        return None, f"Fusion couldn't read the pattern's {key}: {exc}"
    relative = _reference(picked, feature, ctx, f"pattern {key}", suppressed, direction=not circular)
    if relative:
        from .joints import turned
        direction = turned(relative, direction)
        origin = None if origin is None else _xyz_there(relative, origin)
    return (direction, origin, stated), None


def _pattern_shift(vector):
    """A move by `vector`, as the rows of a 3 x 4 matrix."""
    return [[float(i == j) for j in range(3)] + [vector[i]] for i in range(3)]


def _pattern_turn(origin, axis, angle):
    """A right-hand turn about the line through `origin` along the unit vector `axis`."""
    c, s = math.cos(angle), math.sin(angle)
    x, y, z = axis
    skew = [[0, -z, y], [z, 0, -x], [-y, x, 0]]
    rows = [[c * (i == j) + s * skew[i][j] + (1 - c) * axis[i] * axis[j] for j in range(3)] for i in range(3)]
    return [row + [origin[i] - geometry.dot(row, origin)] for i, row in enumerate(rows)]


def _same_placement(a, b):
    # Rotation cells have no unit; the last column is in cm.
    return all(geometry.close(p[:3], q[:3], 1e-7) and abs(p[3] - q[3]) <= 1e-5 for p, q in zip(a, b))


def _is_seed(placement):
    return _same_placement(placement, _pattern_shift([0, 0, 0]))


def _measured_directions(placed, steps):
    """The unit vectors from the seed to each instance that is one step away, in cm. Of two opposite
    ones only the first is kept, because a pattern is tried both ways along each."""
    found = []
    for placement in placed:
        vector = [row[3] for row in placement]
        length = math.sqrt(geometry.dot(vector, vector))
        if _is_seed(placement) or not any(abs(length - step) <= 1e-5 for step in steps):
            continue
        unit = geometry.normalize(vector)
        if not any(geometry.close(unit, other, 1e-7) or geometry.close(unit, geometry.negate(other), 1e-7)
                   for other in found):
            found.append(unit)
    return found


def _measured_axis(placed):
    """The line that the most clearly turned instance turned about: its unit vector and its point
    nearest the origin, in cm. None when no instance is turned. The caller compares every instance."""
    turned = []
    for m in placed:
        skew = [(m[2][1] - m[1][2]) / 2, (m[0][2] - m[2][0]) / 2, (m[1][0] - m[0][1]) / 2]
        turned.append((math.sqrt(geometry.dot(skew, skew)), (m[0][0] + m[1][1] + m[2][2] - 1) / 2, skew, m))
    sine, cosine, vector, m = max(turned, key=lambda t: t[0])
    if sine <= 1e-6:
        # Only half a turn has no such part. Its matrix is twice the axis times itself, less the identity.
        sine, cosine, _, m = min(turned, key=lambda t: t[1])
        if cosine > 0:
            return None
        i = max(range(3), key=lambda k: m[k][k])
        vector = [m[r][i] + (r == i) for r in range(3)]
    axis = geometry.normalize(vector)
    move = [row[3] for row in m]
    along = geometry.dot(move, axis)
    move = [v - along * a for v, a in zip(move, axis)]
    half = sine / (1 - cosine)  # the cotangent of half the angle
    return axis, [(v + half * w) / 2 for v, w in zip(move, geometry.cross(axis, move))]


def _same_placements(found, expected):
    """Whether the two lists hold the same placements, in any order."""
    left = list(found)
    for placement in expected:
        match = next((i for i, other in enumerate(left) if _same_placement(placement, other)), None)
        if match is None:
            return False
        del left[match]
    return not left


def _pattern_faces(faces):
    out = []
    for face in items(faces):
        out.append((type_name(face.geometry), float(face.area), units.vector3(face.centroid)))
    return out


def _faces_fit(seed, found, placements):
    """Whether `found` is exactly the seed's faces at every placement. The seed's own may be missing."""
    left = list(found)
    for placement in placements:
        own = _same_placement(placement, _pattern_shift([0, 0, 0]))
        for kind, area, center in seed:
            at = [geometry.dot(row[:3], center) + row[3] for row in placement]
            match = next((i for i, (k, a, c) in enumerate(left) if k == kind
                          and abs(a - area) <= 1e-6 * area and geometry.close(at, c, 1e-4)), None)
            if match is not None:
                del left[match]
            elif not own:
                return False
    return not left


def _seed_faces(feature):
    """The faces of what the pattern repeats, or None when they can't be read."""
    try:
        return [face for entity in items(feature.inputEntities)
                for face in _pattern_faces([entity] if type_name(entity) == 'BRepFace' else entity.faces)]
    except (AttributeError, RuntimeError, TypeError):
        return None


def _part_faces(feature):
    """All faces of the bodies of the pattern's component, or None when they can't be read."""
    try:
        return [face for body in items(feature.parentComponent.bRepBodies) for face in _pattern_faces(body.faces)]
    except (AttributeError, RuntimeError, TypeError):
        return None


def _face_at(faces, kind, area, center):
    """The index of the face of this surface type and area at `center`, or None."""
    return next((i for i, (k, a, c) in enumerate(faces) if k == kind
                 and abs(a - area) <= 1e-6 * area and geometry.close(center, c, 1e-4)), None)


def _moved(placement, point):
    return [geometry.dot(row[:3], point) + row[3] for row in placement]


def _new_faces(after, before):
    """The faces of `after` that `before` doesn't have."""
    left = list(after)
    for face in before:
        match = _face_at(left, *face)
        if match is not None:
            del left[match]
    return left


def _copies_missing(seed, found, placements, part):
    """Which copies `found` lacks, when it holds exactly the seed's faces at all the others, or None
    when it doesn't. The first placement is the seed's own. `part` says that `found` holds the part's
    new faces, which also include faces the pattern changed, and not the seed's own."""
    left, missing = list(found), []
    for index, placement in enumerate(placements):
        if part and not index:
            continue
        hits = 0
        for kind, area, center in seed:
            match = _face_at(left, kind, area, _moved(placement, center))
            if match is not None:
                del left[match]
                hits += 1
        if index and hits != len(seed):
            if hits:
                return None
            missing.append(index)
    if part:
        extra = any(k == kind and abs(a - area) <= 1e-6 * area for k, a, _ in left for kind, area, _ in seed)
    else:
        extra = bool(left)
    return None if extra else missing


def _face_numbers(seed, placements, found):
    """Where up to three faces of copies were expected and where faces are, for a warning."""
    def shown(points):
        return ' '.join(str([round(v, 4) + 0.0 for v in p]) for p in points[:3])
    expected = [_moved(p, center) for p in placements[1:] for _, _, center in seed]
    return (f' (face centers in cm; expected {len(expected)}, such as {shown(expected)}; '
            f'read {len(found)}, such as {shown([c for _, _, c in found])})')


def _settle_turns(feature, entry, check):
    """Prove a circular pattern by the faces after it. The `transform` of a pattern element gives a
    turn that isn't where the copy is, so it never places one; it only shows an unreadable axis."""
    try:
        elements = items(getattr(feature, 'patternElements', None))
        live = [e for e in elements if getattr(e, 'isSuppressed', False) is not True]
    except (AttributeError, RuntimeError, TypeError):
        elements, live = [], []
    declared, hidden = check['skips'], len(elements) - len(live)
    if declared and hidden and declared != hidden:
        raise Unsupported(f'circular pattern suppressed elements: the pattern lists {declared} '
                          f'and its elements show {hidden}')
    skips = declared or hidden
    params = entry['parameters']
    if skips and 'components' in params:
        raise Unsupported("circular pattern of components: suppressed elements, and SolidCraft can't skip "
                          "copies of components")
    needs_proof = check['needs_proof'] or bool(skips)
    candidates = check.get('candidates')
    if candidates is None:
        try:
            placed = [[[float(e.transform.getCell(r, c)) for c in range(4)] for r in range(3)] for e in elements]
        except (AttributeError, RuntimeError, TypeError):
            placed = []
        if not any(not _is_seed(p) for p in placed):
            raise Unsupported(check['what'] + ": Fusion doesn't give the positions of the pattern's instances")
        candidates = check['measure'](placed)
    seed, fits, read = check['seed'], [], []
    if seed:
        try:
            read = [face for e in live for face in _pattern_faces(e.faces)]
        except (AttributeError, RuntimeError, TypeError):
            read = []
        sources = [(read, False)] if read else []
        after = None if check['faces_before'] is None else _part_faces(feature)
        new = [] if after is None else _new_faces(after, check['faces_before'])
        if new:
            sources.append((new, True))
        for found, part in sources:
            for own, placements in candidates:
                missing = _copies_missing(seed, found, placements, part)
                if missing is not None and len(missing) == skips:
                    fits.append((own, placements, missing))
            if fits:
                break
        read = read or new
    if not fits:
        if read:
            raise Unsupported(check['what'] + ": the faces of the pattern's copies aren't where its angle and "
                              "count put them" + _face_numbers(seed, candidates[0][1], read))
        if needs_proof:
            raise Unsupported(check['what'] + ": Fusion doesn't give the faces that show where the pattern's "
                              "copies are")
        own, placements = candidates[0]
        fits = [(own, placements, [])]

    def occupied(fit):
        return [p for i, p in enumerate(fit[1]) if i not in fit[2]]
    if not all(_same_placements(occupied(fit), occupied(fits[0])) for fit in fits[1:]):
        raise Unsupported(check['what'] + ": the copies' faces fit more than one direction, so it can't be told")
    own, placements, missing = fits[0]
    params = entry['parameters'] = {**params, **own}
    if missing:
        params['skip'] = [i + 1 for i in missing]  # instance 1 is the original
        params['count'] = formulas.fixed_count(params['count'], entry['name'], check['ctx'],
                                               'a pattern with suppressed copies')
    if 'before' in check:
        _name_pattern_copies(feature, check['before'], ([params], occupied(fits[0])))
        names = params.get('body_names')
        if names and missing:
            # SolidCraft keeps a name for every copy, also a skipped one.
            made = iter(names)
            params['body_names'] = ['' if i in missing else next(made)
                                    for _ in params['bodies'] for i in range(1, len(placements))]
    return []


def _measured_check(params, measure, why, misfit):
    """What settle_pattern needs when the pattern's line can't be read, for the reason `why`.
    `measure` gives the candidates that the placements of the instances allow."""
    return {'measure': lambda placed: [([{**params, **own} for own in owns], at) for owns, at in measure(placed)],
            'needs_proof': True, 'what': why, 'misfit': misfit}


def _pattern_check(feature, params, candidates, stated, symmetric=False, of_faces=False):
    """What settle_pattern needs. A candidate is the parameters of one or more patterns and where
    they put the instances, in cm; the first one is what Fusion's own values say. A pattern of faces
    always needs proof. `symmetric` names a symmetric direction, which does too."""
    needs_proof = of_faces or symmetric or not stated and not all(
        _same_placements(c[1], candidates[0][1]) for c in candidates[1:])
    seed = None
    if needs_proof:
        seed = _seed_faces(feature)
    return {'candidates': [([{**params, **own} for own in owns], placed) for owns, placed in candidates],
            'needs_proof': needs_proof, 'seed': seed,
            'what': symmetric if symmetric else 'pattern of faces' if of_faces else 'pattern sense'}


def _placement_numbers(candidates, placed):
    """Where up to three instances were expected and where Fusion put them, for a warning."""
    if not candidates or not placed:
        return ''

    def shown(placements):
        moved = [p for p in placements if not _is_seed(p)][:3]
        return ' '.join(str([[round(v, 4) + 0.0 for v in row] for row in p]) for p in moved)
    expected = candidates[0][1]
    return (f" (rows in cm; expected {len(expected)} instances, such as {shown(expected)}; "
            f"read {len(placed)}, such as {shown(placed)})")


def settle_pattern(feature, entry, check):
    from . import selected_faces
    return selected_faces.settle(feature, entry, check, _settle_pattern)


def _settle_pattern(feature, entry, check):
    """Compare the candidates with where Fusion put the instances, read just after the pattern.
    Returns the further timeline items the pattern needs."""
    if _check_moves(feature, entry, check):
        return []
    # Never read patternElements with the marker before the pattern: that ends Fusion 2707.
    if check.get('settle'):
        return check['settle'](feature, entry, check)
    if check.get('turns'):
        return _settle_turns(feature, entry, check)
    if check.get('skips'):
        from . import pattern_skips
        return pattern_skips.settle(feature, entry, check)
    try:
        elements = items(getattr(feature, 'patternElements', None))
        hidden = any(getattr(e, 'isSuppressed', False) is True for e in elements)
    except (AttributeError, RuntimeError, TypeError):
        elements, hidden = [], False
    if hidden:
        raise Unsupported("pattern suppressed elements: its elements show some, and the pattern doesn't list them")
    fits, placed, candidates = None, [], check.get('candidates', [])
    try:
        placed = [[[float(e.transform.getCell(r, c)) for c in range(4)] for r in range(3)] for e in elements]
        # Instances that all sit on the seed say nothing about where the pattern runs.
        shown = any(not _is_seed(p) for p in placed)
    except (AttributeError, RuntimeError, TypeError):
        shown = False
    if shown:
        candidates = check['measure'](placed) if 'measure' in check else check['candidates']
        times = sorted({1, check.get('repeats', 1)})
        fits = [c for c in candidates if any(_same_placements(placed, c[1] * n) for n in times)]
    unproven = fits is None and check['needs_proof']
    if unproven and check.get('seed'):
        try:
            found = [face for e in elements for face in _pattern_faces(e.faces)]
        except (AttributeError, RuntimeError, TypeError):
            found = []
        if found:
            fits = [c for c in check['candidates'] if _faces_fit(check['seed'], found, c[1])]
    if fits is None:
        if check['needs_proof']:
            raise Unsupported(check['what'] + ": Fusion doesn't give the positions of the pattern's instances")
        if 'before' in check and candidates:
            _name_pattern_copies(feature, check['before'], (candidates[0][0][:1], candidates[0][1]))
            entry['parameters'].update({k: v for k, v in candidates[0][0][0].items() if k == 'body_names'})
        return []
    if not fits:
        raise Unsupported(check['what'] + ': ' + check.get(
            'misfit', "the pattern's instances aren't where its distance and direction put them")
            + _placement_numbers(candidates, placed))
    if 'before' in check:
        _name_pattern_copies(feature, check['before'], fits[0])
    first, *others = fits[0][0]
    entry['parameters'] = first
    return [{**entry, 'id': entry['id'] + '_opposite', 'name': params['name'], 'parameters': params}
            for params in others]


# adsk.fusion.PatternDistanceType
_PATTERN_EXTENT = 0
_PATTERN_SPACING = 1


def extract_rectangular_pattern(feature, tid, name, suppressed, ctx, seeds=()):
    from . import selected_faces
    return selected_faces.extract(_extract_rectangular_pattern, feature, tid, name, suppressed, ctx, seeds)


def _extract_rectangular_pattern(feature, tid, name, suppressed, ctx, seeds=()):
    move = _rectangular_move(feature, tid, name, suppressed, ctx, seeds)
    try:
        entry = _read_rectangular_pattern(feature, tid, name, suppressed, ctx, seeds)
    except (Unsupported, AttributeError, RuntimeError, TypeError, ValueError) as refused:
        if move is None:
            raise
        # Direction and spacing do not place a repeated Move. Defer the usual refusal until the
        # bodies after the pattern show whether this is one; new bodies keep the original reading.
        entry = {'id': tid, 'name': name, 'kind': 'rectangular_pattern', 'suppressed': suppressed,
                 'parameters': {'name': name, 'bodies': move['move_bodies'], 'join': False},
                 '_pattern': {'needs_proof': False, 'move_refused': refused}}
    if move is not None:
        entry['_pattern'].update(move)
    return entry


def _read_rectangular_pattern(feature, tid, name, suppressed, ctx, seeds=(), face_picks=None):
    from . import pattern_skips
    params = _pattern_selection(feature, ctx, seeds=seeds, allow_suppressed=True, face_picks=face_picks)
    params['name'] = name
    # Fusion PatternDistanceType: Extent = 0, Spacing = 1.
    distance_type = int(feature.patternDistanceType)
    if distance_type not in (_PATTERN_EXTENT, _PATTERN_SPACING):
        raise Unsupported('rectangular pattern unknown distance mode')
    counts = [_pattern_count(getattr(feature, 'quantity' + suffix, 1)) for suffix in ('One', 'Two')]
    stated, symmetric, unread = True, '', []
    # How often Fusion's instances repeat each place: more than once after a direction of no length.
    repeats = 1
    # Per direction: its unit vector, or None when only the instances can show it, the lengths its
    # step can have in cm, and a function that gives the ways to run along a vector. A way is the
    # parameters of each pattern it takes, and its offsets in cm.
    directions = []
    for suffix, count, other in [('One', counts[0], counts[1]), ('Two', counts[1], counts[0])]:
        if suffix == 'Two' and count == 1:
            continue
        label = 'rectangular pattern symmetric direction ' + suffix
        both_ways = count > 1 and bool(getattr(feature, 'isSymmetricInDirection' + suffix, False))
        axis, why = _read_pattern_axis(feature, f'direction{suffix}Entity', ctx, suppressed)
        if axis is None and count == 1 and other > 1:
            continue  # a direction with one instance does nothing, so direction two is the only one
        direction, _, known = axis or (None, None, True)
        distance = param_value(getattr(feature, 'distance' + suffix, None))
        if distance is None:
            raise Unsupported('rectangular pattern missing distance ' + suffix)
        if not math.isfinite(distance):
            raise Unsupported('rectangular pattern non-finite distance ' + suffix)
        if count == 1 and other > 1 and abs(distance) < 1e-9:
            continue  # the same, and SolidCraft refuses a direction without a length
        if axis is None and suffix == 'Two' and distance == 0 and _adds_nothing_twice(feature, seeds):
            # Its instances lie on those of direction One, and a second join or cut in one place
            # changes nothing.
            repeats = count
            continue
        if axis is None:
            if count == 1:
                raise Unsupported(f'direction {suffix}: {why}, and the pattern has only one instance to show it')
            unread.append(f'direction {suffix}: {why}')
        elif distance < 0:
            direction = geometry.negate(direction)
        if both_ways:
            symmetric = label + (': an even count' if count % 2 == 0 else '')
        else:
            stated = stated and (known or count == 1)
        if both_ways:
            count = formulas.fixed_count(count, name, ctx)
        steps, ways = _pattern_ways(len(directions) + 1, count, abs(distance), distance_type, both_ways, other > 1)
        directions.append((direction, steps, ways))

    def candidates(placed=()):
        found = []
        for direction, steps, ways in directions:
            along = [direction] if direction else _measured_directions(placed, steps)
            found.append([way for vector in along for way in ways(vector)])
        runs = found[0]
        if len(found) == 2:
            runs = [([{**a, **b} for a in owns for b in others],
                     [[p + q for p, q in zip(u, v)] for u in offsets for v in more])
                    for owns, offsets in found[0] for others, more in found[1]]
        return [([own if i == 0 else {**own, 'name': name + ' (opposite)'} for i, own in enumerate(owns)],
                 [_pattern_shift(v) for v in offsets]) for owns, offsets in runs]
    entry = {'id': tid, 'name': name, 'kind': 'rectangular_pattern', 'suppressed': suppressed, 'parameters': params}
    if unread:
        entry['_pattern'] = _measured_check(
            params, candidates, '; '.join(unread),
            "the pattern's instances don't show it, because they aren't moved in straight, even rows by its distance")
        entry['_pattern']['repeats'] = repeats
        entry['_pattern'] = pattern_skips.note(feature, entry['_pattern'], _suppressed_count(feature), ctx)
        return entry
    check = _pattern_check(feature, params, candidates(), stated, symmetric=symmetric, of_faces=bool(seeds))
    check['repeats'] = repeats
    if repeats > 1:
        check['misfit'] = ("the pattern's instances don't show that direction Two, of distance zero, adds "
                           "nothing to direction One")
    check = pattern_skips.note(feature, check, _suppressed_count(feature), ctx)
    return {**entry, 'parameters': check['candidates'][0][0][0], '_pattern': check}


def _adds_nothing_twice(feature, seeds):
    """Whether a second instance in the same place changes nothing: every repeated feature only
    joins or cuts."""
    entities = list(seeds) or items(getattr(feature, 'inputEntities', None))
    return all(type_name(e) == 'HoleFeature' or type_name(e).endswith('Feature')
               and getattr(e, 'operation', None) in (0, 1) for e in entities)


def _pattern_ways(index, count, distance, distance_type, symmetric, grid=False):
    """The lengths that a step of direction `index` can have, and a function that gives the ways to
    run along a unit vector: that way first, and then the opposite one. `grid` says that the
    pattern has another direction too."""
    spacing = distance_type == _PATTERN_SPACING
    if not symmetric:
        step = distance if spacing else distance / max(count - 1, 1)
        mode = 'spacing' if spacing else 'extent'

        def one_sided(direction):
            return [([{f'dir{index}': d, f'count{index}': count, f'distance{index}': 'count_' + mode,
                       mode + str(index): units.cm_to_mm(distance)}],
                     [[i * step * v for v in d] for i in range(count)])
                    for d in (direction, geometry.negate(direction))]
        return [step], one_sided
    # Two one-sided patterns that share the seed. Fusion doesn't say whether an extent covers both
    # sides or each one, nor which side gets the odd instance of an even count, so all of these are
    # tried against the instances.
    more, fewer = count // 2, (count - 1) // 2
    steps = [distance] if spacing else [distance / (count - 1), distance / more]

    def two_sided(direction):
        opposite = geometry.negate(direction)
        ways = []
        for ahead, behind in dict.fromkeys([(more, fewer), (fewer, more)]):
            for step in steps:
                ways.append(([{f'dir{index}': d, f'count{index}': n + 1, f'distance{index}': 'count_spacing',
                               f'spacing{index}': units.cm_to_mm(step)}
                              for d, n in ((direction, ahead), (opposite, behind)) if n],
                             [[i * step * v for v in direction] for i in range(-behind, ahead + 1)]))
        return ways

    def centered(direction):
        # In a grid the two halves would repeat instances, so SolidCraft's own `center` alignment
        # is used: one step ahead, one behind, two ahead, and so on, or the other way when reversed.
        key = '' if index == 1 else str(index)
        return [([{f'dir{index}': direction, f'count{index}': count, f'distance{index}': 'count_spacing',
                   f'spacing{index}': units.cm_to_mm(step), 'alignment' + key: 'center', 'reversed' + key: way < 0}],
                 [[way * ((i + 1) // 2 if i % 2 else -(i // 2)) * step * v for v in direction] for i in range(count)])
                for step in dict.fromkeys(steps) for way in ((1, -1) if count % 2 == 0 else (1,))]
    return steps, centered if grid else two_sided


def _pattern_turns(count, angle, symmetric):
    """The ways a circular pattern can place its copies: SolidCraft's parameters beside the axis, and
    the angle of each copy about the axis, the original's first, in the order of SolidCraft's numbers."""
    size, stated = abs(angle), 1 if angle > 0 else -1
    # A full turn has no instance at its end, which is the seed again, and nothing beside it.
    full = abs(size - 2 * math.pi) <= 1e-9
    if full or not symmetric or count == 1:
        step = size / (count if full else max(count - 1, 1))
        return [({'reversed': way < 0}, [way * i * step for i in range(count)]) for way in (stated, -stated)]
    # SolidCraft's `center` alignment puts the copies one step ahead, one behind, two ahead, and so on.
    # Fusion doesn't say whether the angle covers both sides or each one, so both are tried, and both
    # directions, which decide the side of the odd copy of an even count.
    places = [(i + 1) // 2 if i % 2 else -(i // 2) for i in range(count)]
    ways = []
    for step in dict.fromkeys([size / (count - 1), size / (count // 2)]):
        span = step * (count - 1)
        if span < 2 * math.pi - 1e-9:
            ways += [({'angle': units.rad_to_deg(span), 'alignment': 'center', 'reversed': way < 0},
                      [way * place * step for place in places]) for way in (stated, -stated)]
    return ways


def extract_circular_pattern(feature, tid, name, suppressed, ctx, seeds=()):
    from . import selected_faces
    return selected_faces.extract(_read_circular_pattern, feature, tid, name, suppressed, ctx, seeds)


def _read_circular_pattern(feature, tid, name, suppressed, ctx, seeds=(), face_picks=None):
    params = _pattern_selection(feature, ctx, allow_components=True, seeds=seeds, allow_suppressed=True,
                                face_picks=face_picks)
    of_components = 'components' in params
    symmetric = bool(getattr(feature, 'isSymmetric', False))
    skips = _suppressed_count(feature)
    if of_components and symmetric:
        raise Unsupported('circular pattern of components: symmetric distribution')
    if of_components and skips:
        raise Unsupported("circular pattern of components: suppressed elements, and SolidCraft can't skip "
                          "copies of components")
    line, why = _read_pattern_axis(feature, 'axis', ctx, suppressed, circular=True)
    angle = param_value(feature.totalAngle)
    if not math.isfinite(angle) or angle == 0 or abs(angle) > 2 * math.pi + 1e-9:
        raise Unsupported('circular pattern total angle must be nonzero and at most one turn')
    count = _pattern_count(feature.quantity)
    if symmetric:
        count = formulas.fixed_count(count, name, ctx)
    params.update({'count': count, 'angle': units.rad_to_deg(abs(angle)), 'name': name})

    def turns(direction, origin):
        axis = {'origin': [units.cm_to_mm(v) for v in origin], 'dir': direction}
        return [({'axis': axis, **own}, [_pattern_turn(origin, direction, a) for a in angles])
                for own, angles in _pattern_turns(count, angle, symmetric)]
    entry = {'id': tid, 'name': name, 'kind': 'circular_pattern', 'suppressed': suppressed, 'parameters': params}
    reasons = [reason for reason, holds in (('circular pattern symmetric distribution', symmetric),
                                            ('circular pattern suppressed elements', skips),
                                            ('pattern of faces', seeds)) if holds]
    check = {'turns': True, 'skips': skips, 'ctx': ctx}
    needs_proof = bool(reasons)
    if line is None:
        def measure(placed):
            found = _measured_axis(placed)
            if found is None:
                raise Unsupported(why + ": the pattern's instances are moved without being turned, so they show no axis")
            return turns(*found)
        check['measure'], needs_proof = measure, True
        reasons.append(why)
    else:
        direction, origin, stated = line
        candidates = check['candidates'] = turns(direction, units.vector3(origin))
        entry['parameters'] = {**params, **candidates[0][0]}
        # Component patterns are never replayed: their occurrences are placed one by one.
        if stated and of_components:
            return entry
        needs_proof = needs_proof or not stated and not all(
            _same_placements(c[1], candidates[0][1]) for c in candidates[1:])
    check.update(needs_proof=needs_proof, what='; '.join(reasons) or 'pattern sense', seed=_seed_faces(feature),
                 faces_before=None if getattr(ctx, 'read_only', False) else _part_faces(feature))
    entry['_pattern'] = check
    return entry


def extract_path_pattern(feature, tid, name, suppressed, ctx):
    """A pattern along one straight line is a rectangular pattern, when its instances show that.
    `path_patterns.extract` reads every other path, and calls this for a straight one."""
    path = items(getattr(feature, 'path', None))
    if len(path) != 1:
        raise Unsupported('pattern along a path: exactly one straight path curve is required')
    pe = path[0]
    curve = native(getattr(pe, 'entity', None))
    g = getattr(curve, 'worldGeometry', None)
    if type_name(curve) == 'BRepEdge':
        g = getattr(curve, 'geometry', None)
    if type_name(g) != 'Line3D':
        raise Unsupported('pattern along a path: this curved path cannot be reproduced exactly')
    a, b = g.startPoint, g.endPoint
    delta = [b.x - a.x, b.y - a.y, b.z - a.z]
    length = math.sqrt(sum(v * v for v in delta))
    if not math.isfinite(length) or length <= 0:
        raise Unsupported('pattern along a path: the path line has zero, infinite, or undefined length')
    if bool(getattr(pe, 'isOpposedToEntity', False)):
        delta = [-v for v in delta]
    distance = param_value(getattr(feature, 'distance', None))
    mode = getattr(feature, 'patternDistanceType', None)
    if mode not in (_PATTERN_EXTENT, _PATTERN_SPACING):
        raise Unsupported('pattern along a path: Fusion gives an unknown choice between spacing and total length')
    if distance is None or not math.isfinite(distance):
        raise Unsupported('PathPatternFeature distance: missing or non-finite')
    count = _pattern_count(feature.quantity)
    symmetric = count > 1 and bool(getattr(feature, 'isSymmetric', False))
    if symmetric:
        count = formulas.fixed_count(count, name, ctx)
    extent = abs(distance) * (count - 1) if mode == _PATTERN_SPACING else abs(distance)
    if extent > length + 1e-9:
        raise Unsupported('PathPatternFeature distance: exceeds finite path length')
    params = _pattern_selection(feature, ctx, allow_suppressed=True)
    params['name'] = name
    # Fusion states where the pattern starts, whether it is flipped, and whether instances turn
    # with the path. On a straight line none of that needs interpreting: only instances that are
    # moved along the line by this step, without turning, are a rectangular pattern.
    direction = [v / length * (-1 if distance < 0 else 1) for v in delta]
    relative = _reference(getattr(pe, 'entity', None), feature, ctx, 'pattern path', suppressed)
    if relative:
        from .joints import turned
        direction = turned(relative, direction)
    if not distance:
        raise Unsupported('PathPatternFeature distance: zero')
    from .path_patterns import distances
    try:
        start = float(param_value(getattr(feature, 'startPoint', None)) or 0) * length
    except (RuntimeError, TypeError, ValueError):
        start = 0.0
    candidates = [([own if i == 0 else {**own, 'name': name + ' (opposite)'} for i, own in enumerate(owns)],
                   [_pattern_shift(v) for v in offsets])
                  for stated in distances(abs(distance), start, mode, symmetric)
                  for owns, offsets in _pattern_ways(1, count, stated, mode, symmetric)[1](direction)]
    check = _pattern_check(feature, params, candidates, False, symmetric=(
        'PathPatternFeature symmetric placement' if symmetric else 'PathPatternFeature placement'))
    return {'id': tid, 'name': name, 'kind': 'rectangular_pattern', 'suppressed': suppressed,
            'parameters': check['candidates'][0][0][0], '_pattern': check}


def extract_rule_fillet(feature, tid, name, suppressed, ctx):
    # Only consume evaluated edge sets, never infer a rule from its output faces.
    if not items(getattr(feature, "edgeSets", None)):
        raise Unsupported("rule fillet: Fusion doesn't list the edges that the rule rounds")
    entry = extract_fillet(feature, tid, name, suppressed, ctx)
    entry["tangent_chain"] = False
    return entry


def extract_thicken(feature, tid, name, suppressed, ctx):
    import math
    thickness = param_value(getattr(feature, "thickness", None))
    if thickness is None or not math.isfinite(thickness) or thickness == 0:
        raise Unsupported("thicken: Fusion must give a finite thickness other than zero")
    second = param_value(getattr(feature, "thicknessTwo", None))
    if not second and formulas.follows(second):
        thickness = formulas.unstated(thickness)  # the other side is only 0 for now
    from . import thickening
    entry = thickening.read(feature, tid, name, suppressed, ctx, thickness)
    if entry:
        return entry
    # Copy a single selected face exactly; never promote it to its whole body.
    inputs = items(getattr(feature, "inputFaces", None))
    bodies = []
    source_faces = []
    for entity in inputs:
        body = entity if type_name(entity) == "BRepBody" else getattr(entity, "body", None)
        if body is None or not getattr(body, "name", None):
            raise Unsupported("thicken: the selected faces must belong to named bodies")
        if type_name(entity) == "BRepFace":
            if len(inputs) != 1 or not hasattr(entity, "pointOnFace"):
                raise Unsupported("Thicken of several picked faces: only one face, or whole surface bodies, can be thickened")
            copied = tid + "_thicken_surface"
            source_faces.append({"body": str(body.name), "point": units.point3_mm(entity.pointOnFace), "body_name": copied})
            bodies.append(copied)
            continue
        if getattr(body, "isSolid", True):
            raise Unsupported("thicken: a whole solid body cannot be thickened")
        if str(body.name) not in bodies:
            bodies.append(str(body.name))
    if not bodies:
        raise Unsupported("thicken: none of the selected surface bodies was exported")
    if getattr(feature, "isSymmetric", None) is None:
        raise Unsupported("thicken: Fusion does not say whether it thickens one side or both sides")
    if int(feature.operation) == 4:
        raise Unsupported("ThickenFeature new component placement")
    if int(getattr(feature, "thickenType", 0) or 0) != 0 and any(
            type_name(entity) == "BRepBody" and len(items(getattr(entity, "faces", None))) != 1 for entity in inputs):
        raise Unsupported("ThickenFeature with rounded corners: only sharp corners can be exported "
                          "where faces of the surface meet")
    return {"id": tid, "name": name, "kind": "thicken", "suppressed": suppressed,
            "surface_bodies": bodies, "source_faces": source_faces,
            # A copy of a picked face is only there to be thickened: Fusion has no such body.
            # Fusion gives each side its one value, and SolidCraft takes the whole.
            "remove_source_faces": bool(source_faces),
            "thickness_mm": units.cm_to_mm(thickness * 2 if feature.isSymmetric else thickness),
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
        raise Unsupported("Combine: the target and every tool must be a body with a name")
    names = [str(b.name) for b in bodies]
    # Bodies of different components can have one name. Each part then gets names of its own for them.
    raws = _raw(target) + _raw(getattr(feature, "toolBodies", None))
    if len(set(names)) != len(names) and (suppressed or combine_across.same_name_twice(raws)):
        raise Unsupported("Combine: two of its bodies have the same name")
    op = int(feature.operation)
    if op not in (0, 1, 2):
        raise Unsupported(f"Combine operation number {op}: only join, cut, and intersect can be exported")
    entry = {"id": tid, "name": name, "kind": "combine", "suppressed": suppressed,
            "target": names[0], "tools": names[1:], "operation": _OPERATIONS[op],
            "keep_tools": bool(feature.isKeepToolBodies)}
    if op in (1, 2) and not suppressed and not getattr(ctx, "read_only", False):
        entry["_combine_pieces"] = True
    return entry


def settle_combine(feature, entry):
    """Record separate pieces only from the target just after a cut or intersect."""
    try:
        targets = [body for body in items(feature.bodies) if str(body.name) == entry["target"]]
        if len(targets) != 1:
            return
        count = targets[0].lumps.count
        if isinstance(count, int) and not isinstance(count, bool) and count > 1:
            entry["lump_count"] = count
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass


def named_bodies(timeline):
    """The body names the exported steps so far give in SolidCraft, as the emitter follows them."""
    names = set()
    for entry in timeline:
        if entry.get("suppressed"):
            continue
        kind = entry.get("kind")
        if kind == "remove":
            names -= set(entry["bodies"])
        elif kind == "combine" and not entry["keep_tools"]:
            names -= set(entry["tools"])
        elif kind == "split":
            names.discard(entry["body"])
        elif kind == "surface_stitch":
            names -= set(entry["bodies"])
        elif kind == "boundary_fill":
            fill = entry["parameters"]
            names -= set(fill["tools"] if fill["remove_tools"] else ())
            if fill.get("operation") == "join":
                names -= set(fill["participants"][1:])  # they become part of the first one
        elif kind == "rename_body":
            names.discard(entry["body"])
        names |= {body["name"] for key in ("step_bodies", "result_bodies") for body in entry.get(key, [])}
        for owner in (entry, entry.get("parameters", {})):
            names |= set(owner.get("body_names", ()))
            if owner.get("body_name"):
                names.add(owner["body_name"])
    return names


def extract_copy_body(feature, tid, name, suppressed, ctx):
    """A pasted body equals its source, in the same place. Read just after the step: the source is
    still there then, and the copy exists."""
    if suppressed:
        raise Unsupported("the copy is suppressed, so it has no body to read")
    if getattr(ctx, "read_only", False):
        raise Unsupported("a linked design can only be read at its end, and the copied body "
                          "may have changed since the step")
    sources = items(getattr(feature, "sourceBody", None))
    copies = items(getattr(feature, "bodies", None))
    if len(sources) != len(copies) or not sources:
        raise Unsupported(f"one new body for each source body is required, but Fusion gives "
                          f"{len(sources)} and {len(copies)}")
    if len(sources) == 1:
        return _copy_one(feature, sources[0], copies[0], tid, name, suppressed, ctx)
    steps = [(f"s{n}", _copy_one(feature, source, copied, tid, f"{name}_s{n}", suppressed, ctx))
             for n, (source, copied) in enumerate(_pair_copies(sources, copies), 1)]
    fields = [(suffix, {key: value for key, value in step.items() if key not in ("id", "name")})
              for suffix, step in steps]
    return _split_steps({"id": tid, "name": name}, fields, ctx)


def _copy_shape(body):
    """What must agree between a body and its copy in place: faces, volume, area, center of mass,
    and box."""
    from .bodies import _properties
    try:
        properties, box = _properties(body), body.boundingBox
        return (len(items(body.faces)), float(properties.volume), float(properties.area),
                [*units.point3_mm(properties.centerOfMass), *units.point3_mm(box.minPoint),
                 *units.point3_mm(box.maxPoint)])
    except (AttributeError, RuntimeError, TypeError) as exc:
        raise Unsupported("the geometry of a source or new body can't be read, "
                          "so they can't be paired") from exc


def _pair_copies(sources, copies):
    """Each source with its copy, when the geometry allows only one pairing."""
    shapes = [_copy_shape(body) for body in sources]
    pairs, taken = [], set()
    for copied in copies:
        faces, volume, area, places = _copy_shape(copied)
        fits = [i for i, (f, v, a, at) in enumerate(shapes)
                if f == faces and math.isclose(v, volume, rel_tol=1e-6) and math.isclose(a, area, rel_tol=1e-6)
                and all(abs(x - y) <= 1e-3 for x, y in zip(at, places))]
        if len(fits) != 1 or fits[0] in taken:
            raise Unsupported(f"geometry doesn't tell which source body {getattr(copied, 'name', '')} copies"
                              if fits else
                              f"no source body has the geometry of {getattr(copied, 'name', '')}")
        taken.add(fits[0])
        pairs.append((sources[fits[0]], copied))
    return pairs


def _copy_one(feature, source, copied, tid, name, suppressed, ctx):
    if any(type_name(b) != "BRepBody" or getattr(b, "isSolid", None) is not True for b in (source, copied)):
        raise Unsupported("only solid bodies are supported")
    if not getattr(source, "name", None) or not getattr(copied, "name", None):
        raise Unsupported("the source or the new body has no readable name")
    component, origin = getattr(feature, "parentComponent", None), getattr(source, "parentComponent", None)
    if component is None or origin is None:
        raise Unsupported("the component of the source or of the new body is unavailable")
    here = [str(b.name) for b in items(getattr(component, "bRepBodies", None))]
    target = str(copied.name)
    if here.count(target) != 1:
        raise Unsupported(f"the new body's name {target} doesn't name exactly one body of its component")
    from .bodies import _properties
    faces = [len(items(getattr(b, "faces", None))) for b in (source, copied)]
    before, after = _properties(source), _properties(copied)
    differs = (not faces[0] or faces[0] != faces[1] or not float(before.volume) > 0
               or not math.isclose(float(before.volume), float(after.volume), rel_tol=1e-6))
    if differs or component_key(component) != component_key(origin):
        # Keep the copy's exact shape when this part cannot express its link to the source.
        from types import SimpleNamespace
        try:
            entry = extract_base(SimpleNamespace(bodies=[copied], parentComponent=component),
                                 tid, name, suppressed, ctx)
        except Exception as exc:
            raise Unsupported(f"the new body could not be stored as one solid: {exc}") from exc
        if (entry["kind"] != "base_step" or len(entry["step_bodies"]) != 1
                or _solids(entry["step_bodies"][0]["step_text"]) != 1):
            raise Unsupported("the new body could not be stored as one solid")
        if differs:
            ctx.warn(f"Info: {name}: the new body doesn't have the faces and volume of its source; "
                     "its shape just after this step is stored, and it no longer follows its source")
        # Only a copy in its source's own component can end up as the only body that could be meant.
        ctx.body_copies = ("other component" if component_key(component) != component_key(origin)
                           else ctx.body_copies or "same component")
        return entry
    if here.count(str(source.name)) != 1:
        raise Unsupported(f"the source body's name {source.name} doesn't name exactly one body of its component")
    if math.dist(units.point3_mm(before.centerOfMass), units.point3_mm(after.centerOfMass)) > 1e-3:
        raise Unsupported("the new body isn't in the place of its source")
    ctx.body_copies = ctx.body_copies or "same component"
    # A second instance at distance zero is the copy: SolidCraft counts the original as the first.
    # The timeline reader takes "_copies" out once it knows that a step names the source.
    return {"id": tid, "name": name, "kind": "rectangular_pattern", "suppressed": suppressed,
            "_copies": str(source.name),
            "parameters": {"bodies": [str(source.name)], "join": False, "dir1": [1.0, 0.0, 0.0],
                           "count1": 2, "distance1": "count_spacing", "spacing1": 0.0,
                           "name": name, "body_name": target}}


# Steps that make new geometry, or state every body they work on by name.
_BODIES_STATED = {"sketch", "sketch_3d", "construction_plane", "base_step", "base_wire", "empty_base", "sheet_face",
                  "sheet_contour", "combine", "move", "remove", "split", "rename_body"}
# Steps whose join, cut, or intersect can name its bodies in the model.
_TAKES_TARGETS = {"extrude", "sweep", "loft", "thicken"}
_TAKES_NONE = {"revolve", "coil", "coil_native"}


# The steps that pick faces by a point. Without a body's name, SolidCraft changes the first body with a
# face there. The timeline reader keeps the name when SolidCraft knows it.
PICKS_FACES = ("offset_faces", "move_face", "delete_faces", "shell")


def _one_picked_body(picks, ctx):
    names = {str(getattr(getattr(pick, "body", None), "name", None) or "") for pick in picks}
    if len(names) != 1 or not names <= ctx.named_bodies:
        raise Unsupported("after a copied body, its picks must be on one body that an exported step names")
    return names.pop()


def settle_copied_bodies(feature, entry, ctx):
    """After a copy, two bodies have the same faces in the same places, so a point no longer says
    which body a step works on. State the body, or refuse the step."""
    kind = entry.get("kind")
    if not ctx.body_copies or entry.get("suppressed") or kind == "unsupported" or kind in _BODIES_STATED:
        return
    if kind in PICKS_FACES and (entry.get("body") or entry.get("_owners")):
        return
    if kind in ("fillet", "chamfer", "shell") and entry.get("body"):
        return  # worked out from the bodies around the step
    if ctx.body_copies == "same component":
        try:
            if len(items(feature.parentComponent.bRepBodies)) == 1:
                return  # the other one is gone, so nothing can be mistaken for this body
        except (AttributeError, RuntimeError):
            pass
    parameters = entry.get("parameters", {})
    if kind in ("split_face", "boundary_fill"):
        return  # it names its bodies
    if kind in ("rectangular_pattern", "circular_pattern") and parameters.get("faces") and parameters.get("body"):
        return
    if kind in ("mirror", "rectangular_pattern", "circular_pattern", "path_pattern", "scale") and (entry.get("bodies") or parameters.get("bodies")):
        return
    if kind in _TAKES_TARGETS | _TAKES_NONE:
        if entry.get("extent", {}).get("type") in ("to", "to_entity") or "to_point_mm" in entry:
            raise Unsupported("after a copied body, the model can't state which body's face it ends on")
        if (entry.get("operation") or parameters.get("operation")) == "new":
            return
        if kind in _TAKES_TARGETS and entry.get("targets"):
            return
        raise Unsupported("after a copied body, the bodies it joins, cuts, or intersects must be stated by name")
    if kind == "fillet" and "_full_round" in entry:
        body = _one_picked_body([SimpleNamespace(body=SimpleNamespace(name=name))
                                 for name in entry["_full_round"].bodies], ctx)
        for row in (entry, *entry.get("_more_steps", [])):
            row["body"] = body
        return
    if kind == "fillet":
        owner = getattr(feature, "resolvedFeature", None) or feature
        entry["body"] = _one_picked_body(
            [edge for es in items(getattr(owner, "edgeSets", None))
             for edge in items(getattr(es, "edges", None) or getattr(es, "entities", None))], ctx)
        return
    if kind == "draft":
        parameters["body"] = _one_picked_body(items(getattr(feature, "inputFaces", None)), ctx)
        return
    raise Unsupported(f"after a copied body, the model can't state which body this {kind} step picks: "
                      "the copy and its source have the same faces in the same places")


def extract_delete_faces(feature, tid, name, suppressed, ctx):
    # The timeline reader rolls before this feature, where deleted faces still exist.
    said = None  # what Fusion raised for a selection, to tell an empty step from an unreadable one
    try:
        faces, owned = [], []
        for key in ("deletedFaces", "faces", "inputFaces", "inputEntities"):
            try:
                selection = getattr(feature, key)
            except AttributeError:
                continue
            except Exception as exc:
                said = said or str(exc)
                continue
            if selection is not None:
                faces = items(selection)
                if faces:
                    break
        if not 1 <= len(faces) <= 4096:
            raise ValueError(f"Fusion gives {len(faces)} deleted faces" if faces or not said
                             else f"Fusion raised: {said}")
        points = []
        for face in faces:
            face = native(face)
            if type_name(face) != "BRepFace":
                raise ValueError(f"a deleted entity is a {type_name(face) or 'thing without a type'}, not a face")
            point = face.pointOnFace
            if not all(hasattr(point, axis) for axis in ("x", "y", "z")):
                raise ValueError("a deleted face has no complete point")
            pick = units.point3_mm(point)
            if not all(math.isfinite(v) and abs(v) < 1e9 for v in pick):
                raise ValueError("a deleted face's point is out of range")
            points.append(pick)
            owned.append(face)
    except Exception as exc:
        why = ("a linked design's timeline isn't rolled" if getattr(ctx, "read_only", False) else str(exc))
        raise Unsupported(f"DeleteFaceFeature: the deleted faces can't be read just before the step ({why})") from None
    if getattr(ctx, "own_part", None) is not None:
        points = [point for point, face in zip(points, owned) if own_picks([face], ctx)]
        owned = own_picks(owned, ctx)
        if not points:
            raise Unsupported("DeleteFaceFeature: it changes this part, but none of its faces is on this part")
    heal = None
    for key in ("isHealing", "heal", "isHeal"):
        try:
            value = getattr(feature, key)
        except Exception:
            continue
        if isinstance(value, bool):
            heal = value
            break
    if heal is None:
        # Fusion's Delete Face always heals (leaving the gap open is the patch
        # workspace's Delete), and some versions don't report the setting. The
        # rebuild check still compares the result with Fusion's bodies.
        heal = True
    entry = {"id": tid, "name": name, "kind": "delete_faces", "suppressed": suppressed,
             "faces": points, "heal": heal}
    _state_owners(entry, _bodies_picked(owned, feature, ctx))
    return entry


_CLEAR = 1e-3  # cm that a picked point keeps from the edges of its face


def _clearance(point, edges):
    """How far a point is from the nearest of the edges, each given as a chain of points, in cm."""
    nearest = math.inf
    for chain in edges:
        for a, b in zip(chain, chain[1:]):
            way, out = [q - p for p, q in zip(a, b)], [q - p for p, q in zip(a, point)]
            size = geometry.dot(way, way)
            share = max(0.0, min(1.0, geometry.dot(out, way) / size)) if size else 0.0
            nearest = min(nearest, math.dist(out, [share * v for v in way]))
    return nearest


def inner_point(face, room_wanted=_CLEAR, measured=False):
    """A point (cm) inside a face, away from its edges and out of its holes: the one Fusion gives when
    it is such a point, otherwise the clearest of a grid over the face. The timeline has to be where
    the face is wanted. A face that doesn't let itself be measured keeps Fusion's point. Where the
    point has to keep more than the least distance from the edges, `room_wanted` (cm), it is refused.
    `measured` also refuses an unmeasurable boundary instead of keeping an unchecked point."""
    given = face.pointOnFace
    try:
        evaluator, edges = face.evaluator, []
        for edge in items(face.edges):
            ok, low, high = edge.evaluator.getParameterExtents()
            ok, chain = edge.evaluator.getStrokes(low, high, _CLEAR / 10) if ok else (False, [])
            if not ok:
                raise ValueError("an edge can't be measured")
            edges.append([_xyz(p) for p in chain])

        def inside(point):
            ok, at = evaluator.getParameterAtPoint(point)
            return ok and evaluator.isParameterOnFace(at) and _clearance(_xyz(point), edges)
        if inside(given) >= room_wanted:
            return given
        import adsk.core
        span = evaluator.parametricRange()
        low, high = span.minPoint, span.maxPoint
        for steps in (4, 9, 25):
            best = (0, None)
            for i in range(steps):
                for j in range(steps):
                    at = adsk.core.Point2D.create(low.x + (high.x - low.x) * (i + .5) / steps,
                                                  low.y + (high.y - low.y) * (j + .5) / steps)
                    if not evaluator.isParameterOnFace(at):
                        continue
                    ok, point = evaluator.getPointAtParameter(at)
                    room = _clearance(_xyz(point), edges) if ok else 0
                    if room > best[0]:
                        best = (room, point)
            if best[0] >= room_wanted:
                return best[1]
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError):
        if measured or room_wanted > _CLEAR:
            raise Unsupported("the edges of a face it picks can't be measured") from None
        return given
    if room_wanted > _CLEAR:
        raise Unsupported("a face it picks has slanted sides and is too small to tell a point that was inside it "
                          "before the step")
    raise Unsupported("a face it picks is so narrow that no point is clearly inside it")


def _edge_shift(face, distance):
    """How far (cm) the outline of a face can shift along the face when the face moves by `distance`
    along its normals: the sides beside it can lean. Exact for flat sides of a flat face."""
    shift = 0.0
    for edge in items(getattr(face, "edges", None)):
        for other in items(edge.faces):
            if _same_entity(other, face):
                continue
            for point in _edge_points(edge):
                lean = abs(geometry.dot(_offset_normal(face, point), _offset_normal(other, point)))
                if lean > 1 - 1e-9:
                    raise Unsupported("a face it picks runs smoothly into another one, so its outline before the "
                                      "step can't be worked out")
                shift = max(shift, abs(distance) * lean / math.sqrt(1 - lean * lean))
    return shift


def _edge_points(edge):
    """Points along an edge at which the faces beside it are compared."""
    try:
        ok, low, high = edge.evaluator.getParameterExtents()
        ok, points = edge.evaluator.getStrokes(low, high, .01) if ok else (False, [])
    except (AttributeError, RuntimeError):
        ok, points = False, []
    return items(points) if ok else [edge.pointOnEdge]


def _point_before(face, distance):
    """A point (cm) of a face as it was before it moved by `distance` (cm) along its normals, read
    where the timeline stands after that. A point goes back along the normal there, which is exact
    for a flat, round, or conical face: its offset has the same normals."""
    kind = type_name(getattr(face, "geometry", None))
    if kind not in ("Plane", "Cylinder", "Cone", "Sphere", "Torus"):
        raise Unsupported("a linked design's timeline isn't rolled, and where a freeform face was before the step "
                          "can't be worked out")
    try:
        spot = inner_point(face, _CLEAR + _edge_shift(face, distance))
        point, normal = _xyz(spot), geometry.normalize(_offset_normal(face, spot))
        if on_body(getattr(face, "body", None), point) is False:
            raise Unsupported("a linked design's timeline isn't rolled, and a face it picks isn't on its body now")
        if kind != "Plane":
            # From the axis, or the middle of the round, to the point: a face can't have crossed that.
            out = [a - b for a, b in zip(point, _xyz(face.geometry.origin))]
            if kind != "Sphere":
                axis = geometry.normalize(_xyz(face.geometry.axis))
                along = geometry.dot(out, axis)
                radial = [a - along * b for a, b in zip(out, axis)]
                if kind == "Torus":
                    ring = geometry.normalize(radial)
                    out = [a - face.geometry.majorRadius * b for a, b in zip(out, ring)]
                else:
                    out = radial
            size = math.hypot(*out)
            if size <= 1e-6 or size - distance * geometry.dot(out, normal) / size <= 1e-6:
                raise Unsupported("a face it picks would have had no size before the step")
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        raise Unsupported(f"a linked design's timeline isn't rolled, and a face it picks can't be measured: {exc}"
                          ) from None
    return tuple(p - distance * n for p, n in zip(point, normal))


def _picked_faces(feature):
    """The faces an offset picks, or none when Fusion doesn't give them."""
    for key in ("inputFaces", "inputEntities", "entities", "faces"):
        try:
            faces = items(getattr(feature, key, None))
        except RuntimeError:
            continue
        if faces:
            return faces
    return []


def _moved_since(face, later):
    """How far (cm) later offsets of a linked design moved the same face again. `later` gives the
    features after the step."""
    total = 0.0
    for feature in later:
        if type_name(feature) == "PressPullFeature":
            feature = getattr(feature, "resolvedFeature", None)
        if type_name(feature) != "OffsetFacesFeature":
            continue
        faces, distance = _picked_faces(feature), param_value(getattr(feature, "distance", None))
        if not faces or distance is None:
            raise Unsupported("a linked design's timeline isn't rolled, and it can't be read which faces a later "
                              "offset moved")
        if any(_same_entity(native(other), face) for other in faces):
            total += distance
    return total


def on_body(body, point):
    """Whether a point (cm) is on the surface of a body now, or None when Fusion doesn't say."""
    try:
        import adsk.core
        import adsk.fusion
        found = body.pointContainment(adsk.core.Point3D.create(*point))
        return found == adsk.fusion.PointContainment.PointOnPointContainment
    except (AttributeError, ImportError, RuntimeError, TypeError):
        return None


def part_bodies(feature, ctx):
    """The bodies of the part that a step is written for, at the timeline's position."""
    component = getattr(getattr(ctx, "starts", None), "component", None) or getattr(feature, "parentComponent", None)
    try:
        return items(component.bRepBodies)
    except (AttributeError, RuntimeError):
        return []


def _bodies_picked(faces, feature, ctx):
    """The name of the body of each picked face, or None when that isn't known or can't matter,
    because the part has one body."""
    if len(part_bodies(feature, ctx)) < 2:
        return None
    try:
        owners = [str(face.body.name) for face in faces]
    except (AttributeError, RuntimeError, TypeError):
        return None
    return owners if all(owners) else None


def check_face_bodies(entry, known, ctx, bodies):
    """Keep the body names that SolidCraft knows on the steps that pick faces by a point. Where it
    doesn't know the name, the point has to say which body is meant, so it can't be on another one of
    `bodies` too, which are those just before the step."""
    for step in [entry, *entry.get("_more_steps", [])]:
        points = step.get("faces") or [step[key] for key in ("face",) if key in step]  # an edge step has neither
        owners = step.get("_owners") or [step.get("body")] * len(points)
        for owner, point in zip(owners, points):
            if owner is None or owner in known:
                continue
            if ctx.body_copies:
                raise Unsupported("after a copied body, no exported step names the body it moves faces of")
            at = [v / units.CM_TO_MM for v in point]
            others = [str(body.name) for body in bodies if str(body.name) != owner and on_body(body, at)]
            if others:
                raise Unsupported(f"the face it picks on {owner} also touches {', '.join(others)}, and no exported "
                                  f"step names {owner}, so SolidCraft can't tell which of them is meant")
        if step.get("body") and step["body"] not in known:
            del step["body"]


def name_edge_body(entry, feature, known, ctx):
    """Say which body a round or chamfer is on, when one of its edge points lies on another body too, as
    where a tool is kept in the pocket that it cut. SolidCraft refuses such a point without the name."""
    bodies = part_bodies(feature, ctx)
    if len(bodies) < 2:
        return
    try:
        owner = getattr(feature, "resolvedFeature", None) or feature
        names = {str(edge.body.name) for es in items(getattr(owner, "edgeSets", None))
                 for edge in items(getattr(es, "edges", None) or getattr(es, "entities", None))}
    except (AttributeError, RuntimeError, TypeError):
        return
    if len(names) != 1 or not names <= known:
        return
    [name] = names
    others = [body for body in bodies if str(body.name) != name]
    ways = [step for way in entry.get("other_ways", []) for step in way["steps"]]
    for step in (entry, *entry.get("_more_steps", []), *ways):
        if step["kind"] not in ("fillet", "chamfer") or step.get("body"):
            continue
        points = [edge["point"] for row in step.get("edge_sets", []) for edge in row["edges"]] + step.get("edges", [])
        if any(on_body(body, [v / units.CM_TO_MM for v in point]) for point in points for body in others):
            step["body"] = name


def _state_owners(entry, owners):
    """Note the bodies of the picked faces: on the step when it is one body, else for one step each."""
    if owners and len(set(owners)) == 1:
        entry["body"] = owners[0]
    elif owners:
        entry["_owners"] = owners


def split_by_body(entry, known, ctx):
    """An offset or deletion of faces on several bodies as one step for each body: SolidCraft's works
    on one."""
    owners = entry.pop("_owners", None)
    if owners is None:
        return entry
    groups = {}
    for owner, point in zip(owners, entry["faces"]):
        groups.setdefault(owner, []).append(point)
    return _split_steps(entry, [(f"b{n}", {"faces": points, **({"body": owner} if owner in known else {})})
                                for n, (owner, points) in enumerate(groups.items(), 1)], ctx)


def extract_offset_faces(feature, tid, name, suppressed, ctx):
    import math
    read_only = getattr(ctx, "read_only", False)
    faces = _picked_faces(feature)
    if not faces or any(type_name(f) != "BRepFace" or not hasattr(f, "pointOnFace") for f in faces):
        from . import unpicked_offset
        return unpicked_offset.read(feature, tid, name, suppressed, ctx)
    faces = [native(face) for face in faces]  # a part is written in its own space
    distance = param_value(getattr(feature, "distance", None))
    if distance is None or not math.isfinite(distance):
        raise Unsupported("offset faces: Fusion gives no finite signed distance")
    try:
        if read_only and not suppressed:
            # The faces stand where the end of the timeline leaves them.
            later = list(getattr(ctx, "later_steps", list)())
            spots = [_point_before(f, distance + _moved_since(f, later)) for f in faces]
        else:
            spots = [inner_point(f) for f in faces]
        points = [[units.cm_to_mm(v) for v in (spot if isinstance(spot, tuple) else _xyz(spot))] for spot in spots]
    except RuntimeError:
        raise Unsupported("offset faces: Fusion gives no points on the picked faces just before the step") from None
    if any(not math.isfinite(v) for p in points for v in p):
        raise Unsupported("offset faces: Fusion gives points with infinite or undefined coordinates on the picked faces")
    if not suppressed and not read_only and any(on_body(getattr(f, "body", None), _xyz(spot)) is False for f, spot in zip(faces, spots)):
        raise Unsupported("a face it picks isn't on its body just before it")
    entry = {"id": tid, "name": name, "kind": "offset_faces", "suppressed": suppressed,
             "distance_mm": units.cm_to_mm(distance), "faces": points}
    _state_owners(entry, _bodies_picked(faces, feature, ctx))
    unread = False
    try:
        tangent = _tangent_faces(faces) if distance and not suppressed else []
    except Unsupported:
        tangent, unread = [], True
    if read_only and (tangent or unread):
        raise Unsupported(_NO_TANGENT + ": a linked design's timeline isn't rolled")
    slanted = [] if read_only or suppressed or not distance else _slanted_beside(faces)
    unread = unread or slanted is None
    if tangent or unread or slanted:
        # Fusion lists only the picked faces but can move their tangent neighbors and chamfers with
        # them. The timeline reader takes this out again and compares the body after the step.
        entry["_tangent"] = _tangent_state(faces, tangent, unread, distance, ctx)
        entry["_tangent"]["slanted"] = slanted or []
    if len(faces) == 1 and distance and not suppressed and not read_only:
        merge = _merge_state(faces[0], tid, distance, ctx)
        if merge:
            entry["_merge"] = merge
    return entry


_NO_TANGENT = "it can't be read which faces tangent to the selected ones it moved"


def _tangent_state(faces, tangent, unread, distance, ctx):
    """What settle_offset_faces needs from just before the step: points to test, and every face of
    the picked faces' bodies to compare."""
    from . import face_moves
    rows = flat = before = keys = None
    tangent_keys = None
    blind = ""
    try:
        if not unread:
            rows = [(str(f.body.name), _xyz(p), _offset_normal(f, p))
                    for f, p in ((f, inner_point(f)) for f in faces + tangent)]
            # The way a picked flat face goes. A rounded corner beside it can travel along unchanged.
            flat = [normal for face, (_, _, normal) in zip(faces, rows)
                    if type_name(getattr(face, "geometry", None)) == "Plane"]
    except (AttributeError, RuntimeError, TypeError, ValueError, Unsupported):
        rows = None
    try:
        keys = [(str(face.body.name), face_moves.face_key(face)) for face in faces]
        before = face_moves.shapes_of({name: face.body for (name, _), face in zip(keys, faces)}.values())
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError) as exc:
        before = None
        blind = f"the faces just before it can't be read: {' '.join(str(exc).split())}"
    if before is not None and not unread:
        try:
            tangent_keys = [(str(face.body.name), face_moves.face_key(face)) for face in tangent]
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            pass  # the old snapshot and point proof are still usable
    if rows is None and before is None:
        raise Unsupported(f"{_NO_TANGENT}: {blind}")
    # A part that got another component's step looks at its own bodies, not at that component's.
    part = getattr(ctx, "offset_part", None)
    return {"distance": distance, "picked": len(faces), "rows": rows, "flat": flat, "keys": keys,
            "before": before, "blind": blind, "component": part, "ctx": ctx, "tangent_keys": tangent_keys}


def _xyz(point):
    return (float(point.x), float(point.y), float(point.z))


def _offset_normal(face, point):
    ok, normal = face.evaluator.getNormalAtPoint(point)
    if not ok:
        raise Unsupported(_NO_TANGENT)
    return _xyz(normal)


def _tangent_faces(picked, cosine=1 - 1e-6):
    """The faces joined to `picked` through tangent edges, directly or through one another. `cosine` is
    that of the largest angle between two faces that still counts as tangent."""
    seen, queue = list(picked), list(picked)
    try:
        while queue:
            face = queue.pop()
            for edge in items(getattr(face, "edges", None)):
                for other in items(edge.faces):
                    if any(_same_entity(other, known) for known in seen):
                        continue
                    here, there = (_offset_normal(f, edge.pointOnEdge) for f in (face, other))
                    if geometry.dot(here, there) > cosine:
                        seen.append(other)
                        queue.append(other)
    except (AttributeError, RuntimeError):
        raise Unsupported(_NO_TANGENT) from None
    return seen[len(picked):]


def _slanted_beside(picked):
    """(body name, a point) of each flat or conical face that meets a picked flat face at a slant, as
    a chamfer does. None when that can't be read."""
    found = []
    try:
        for face in picked:
            if type_name(getattr(face, "geometry", None)) != "Plane":
                continue
            for edge in items(getattr(face, "edges", None)):
                for other in items(edge.faces):
                    if (type_name(getattr(other, "geometry", None)) not in ("Plane", "Cone")
                            or any(_same_entity(other, known) for known in picked)):
                        continue
                    here, there = (_offset_normal(f, f.pointOnFace) for f in (face, other))
                    if 1e-6 < abs(geometry.dot(here, there)) < 1 - 1e-6:
                        found.append((str(other.body.name), _xyz(inner_point(other))))
    except (AttributeError, RuntimeError, Unsupported):
        return None
    return found


def _merge_state(face, tid, distance, ctx):
    """What settle_merge needs from just before the step when a flat face goes as far as another one
    that looks the same way. SolidCraft's Offset Face refuses to merge the two."""
    from . import face_moves
    if type_name(getattr(face, "geometry", None)) != "Plane":
        return None
    try:
        name, key = str(face.body.name), face_moves.face_key(face)
        before = face_moves.shapes_of([face.body])
        shape = before[name].faces[before[name].keys[key]]
        if not face_moves.lands_on(before[name].faces, shape, distance):
            return None
        frame = _profile_frame(face)
        way = geometry.dot(units.vector3(frame[3]), shape.normal)
        return {"before": before, "picked": [(name, key)], "distance": distance, "way": math.copysign(1, way),
                "outline": _face_profile(face, tid, frame), "component": getattr(ctx, "offset_part", None)}
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, Unsupported):
        return None  # it stays an offset


def settle_merge(feature, entry, state):
    """Write the step as an extrude of the picked face's outline when that face merged with another one
    between square walls. Returns the sketch, or None when it stays an offset."""
    from . import face_moves
    (name, _), = state["picked"]
    component = state["component"] or feature.parentComponent
    try:
        after = face_moves.shapes_of(body for body in items(component.bRepBodies) if str(body.name) == name)
        if name not in after or not face_moves.merged_straight(state["before"], after, state["distance"], state["picked"]):
            return None
    except (AttributeError, KeyError, RuntimeError, ValueError, Unsupported):
        return None
    sketch, regions = state["outline"]
    for key in ("faces", "distance_mm", "body", "_owners", "_tangent"):
        entry.pop(key, None)
    entry.update(kind="extrude", sketch=sketch["id"], profiles=regions, taper_deg=0.0, start_offset_mm=0.0,
                 operation="join" if state["distance"] > 0 else "cut", body_name=None, targets=[name],
                 extent=geometry.extrude_extent("one_side", units.cm_to_mm(state["distance"]) * state["way"]))
    return sketch


def settle_offset_faces(feature, entry, state, read_only):
    """Add the tangent neighbors that the step moved to its faces. `feature` is read with the
    marker just after it. Points of the faces tell which moved; where they don't, the faces of the
    bodies before and after the step are compared."""
    from . import face_moves
    if read_only:
        raise Unsupported(_NO_TANGENT + ": a linked design's timeline isn't rolled")
    try:
        component = state["component"] or getattr(feature, "parentComponent", None)
        bodies = {str(body.name): body for body in items(getattr(component, "bRepBodies", None))}
    except (AttributeError, RuntimeError, TypeError, ValueError) as why:
        raise Unsupported(f"{_NO_TANGENT}: {why}") from None
    if any(not on_body(bodies.get(name), point) for name, point in state.get("slanted", ())):
        _settle_chamfers(entry, state, bodies)
        return
    if state["rows"] is not None:
        try:
            _settle_by_points(component, entry, state)
            return
        except Unsupported:
            if state["before"] is None:
                raise Unsupported(f"{_NO_TANGENT}: {state['blind']}") from None
    try:
        after = face_moves.shapes_of(body for body in items(component.bRepBodies)
                                     if str(body.name) in state["before"])
        topology = any(name not in after or len(was.faces) != len(after[name].faces)
                       for name, was in state["before"].items())
        if topology:
            found, ways, unmatched = _offset_topology(state, after)
            if found is not None:
                entry["faces"] += [point for _, point in found[len(entry["faces"]):]]
                if "_owners" in entry:
                    entry["_owners"] = [name for name, _ in found]
                return
        try:
            if topology and set(after) == set(state["before"]) and any(
                    len(body.faces) > face_moves._MOST for body in state["before"].values()):
                # Preserve the count refusal without entering the old quadratic matcher.
                name = next(n for n in state["before"] if n in after
                            and len(state["before"][n].faces) != len(after[n].faces))
                raise Unsupported(f"{name} has {len(state['before'][name].faces)} faces before it and "
                                  f"{len(after[name].faces)} after it, so faces appeared or vanished")
            found = face_moves.offset_faces(state["before"], after, state["distance"], state["keys"])
        except Unsupported as why:
            if topology:
                refusal = str(why) + (f"; {unmatched} faces couldn't be matched" if unmatched is not None else "")
                reason = f"{_NO_TANGENT}: {refusal}"
                if not _tries(state["ctx"], entry["name"], reason):
                    raise Unsupported(refusal) from None
                _use_tangent_trials(entry, ways)
                return
            if not _tries(state["ctx"], entry["name"], f"{_NO_TANGENT}: {why}"):
                raise
            _offset_blend_trial(entry, state, after)
            own = {key: value for key, value in entry.items()
                   if not key.startswith("_") and key != "other_ways"}
            ways = [{"if_shape_differs": True, "steps": [{**own, "faces": [point for _, point in reading]}]}
                    for reading in face_moves.offset_readings(state["before"], after, state["distance"],
                                                              state["keys"])[1:3]]
            if ways:
                entry["other_ways"] = entry.get("other_ways", []) + ways
            return  # the picked faces alone are the first trial
    except (Unsupported, AttributeError, RuntimeError, ValueError) as why:
        raise Unsupported(f"{_NO_TANGENT}: {why}") from None
    # The picked ones come first, and their points are known to be well inside them.
    entry["faces"] += [point for _, point in found[len(entry["faces"]):]]
    if "_owners" in entry:
        entry["_owners"] = [name for name, _ in found]


def _offset_topology(state, after):
    from . import tangent_offset
    try:
        return tangent_offset.match(state["before"], after, state["distance"], state["keys"],
                                    state.get("tangent_keys"))
    except (Unsupported, AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return None, [], None


def _use_tangent_trials(entry, ways):
    """Keep the named picks first, then at most two alternatives checked as a part."""
    own = {key: value for key, value in entry.items() if not key.startswith("_") and key != "other_ways"}
    ways = sorted(ways, key=lambda way: way[0] != "matched tangent neighbors")
    selections, alternatives = [entry["faces"]], []
    # A partial surface match is a better second try than the whole tangent chain.
    for label, why, reading in ways:
        # The picked points were measured inside the faces before the step. Keep them.
        faces = entry["faces"] + [point for _, point in reading[len(entry["faces"]):]]
        if faces not in selections:
            selections.append(faces)
            alternatives.append({"if_shape_differs": True, "note": f"{label}: {why}",
                                 "steps": [{**own, "faces": faces}]})
    if alternatives:
        entry["other_ways"] = alternatives[:2]


def _settle_chamfers(entry, state, bodies):
    """A face beside the picked ones that may be a chamfer isn't where it was, or was cut away there.
    The faces before and after the step tell which."""
    from . import face_moves
    topology, tangent_ways = False, []
    try:
        if state["before"] is None:
            raise Unsupported(state["blind"])
        after = face_moves.shapes_of(bodies[name] for name in state["before"])
        topology = any(len(state["before"][name].faces) != len(after[name].faces) for name in after)
        if topology:
            found, tangent_ways, unmatched = _offset_topology(state, after)
            if found is not None:
                entry["faces"] += [point for _, point in found[len(entry["faces"]):]]
                if "_owners" in entry:
                    entry["_owners"] = [name for name, _ in found]
                return
            if any(len(body.faces) > face_moves._MOST for body in state["before"].values()):
                name = next(n for n in state["before"]
                            if len(state["before"][n].faces) != len(after[n].faces))
                why = (f"{name} has {len(state['before'][name].faces)} faces before it and "
                       f"{len(after[name].faces)} after it, so faces appeared or vanished")
                if unmatched is not None:
                    why += f"; {unmatched} faces couldn't be matched"
                raise Unsupported(why)
        try:
            found = face_moves.offset_faces(state["before"], after, state["distance"], state["keys"])
        except Unsupported as why:
            if len(state["keys"]) != 1:
                raise
            point = [v / units.CM_TO_MM for v in entry["faces"][0]]
            chamfers = lambda certain: face_moves.with_chamfers(
                state["before"], after, state["distance"], state["keys"][0], point, certain)
            try:
                rows = chamfers(True)
            except Unsupported as other:
                refusal = f"{why}; {other}"
                if _offset_chamfer_along_trial(entry, state, after, bodies, refusal):
                    return
                try:
                    ways = _offset_blend_ways(entry, state, after)
                except (Unsupported, AttributeError, KeyError, RuntimeError, TypeError, ValueError):
                    ways = None
                if ways is not None:
                    if not _tries(state["ctx"], entry["name"], refusal):
                        raise Unsupported(refusal) from None
                    entry["other_ways"] = ways
                    return
                try:
                    rows = chamfers(False)
                except Unsupported:
                    rows = None
                if rows is None or not _tries(state["ctx"], entry["name"], refusal):
                    raise Unsupported(refusal) from None
            named = "body" in entry
            face_moves.fill_steps(entry, rows, named)
            return
    except (Unsupported, AttributeError, KeyError, RuntimeError, ValueError) as why:
        refusal = f"it can't be told whether it moved the chamfers beside the selected faces: {why}"
        if topology and _tries(state["ctx"], entry["name"], refusal):
            _use_tangent_trials(entry, tangent_ways)
            return
        raise Unsupported(refusal) from None
    entry["faces"] += [point for _, point in found[len(entry["faces"]):]]
    if "_owners" in entry:
        entry["_owners"] = [name for name, _ in found]


def _offset_chamfer_along_trial(entry, state, after, bodies, refusal):
    """Try measured offsets and, when a cut fits, translate the entire chamfered end."""
    from . import face_moves, moved_end
    try:
        name, _ = state["keys"][0]
        point = [v / units.CM_TO_MM for v in entry["faces"][0]]
        ways = face_moves.chamfer_along_ways(
            state["before"], after, state["distance"], state["keys"][0], point,
            entry["name"], moved_end.within(bodies[name]))
    except (Unsupported, AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return False
    if not _tries(state["ctx"], entry["name"], refusal):
        raise Unsupported(refusal)
    alternatives = []
    for rows in ways[1:]:
        made = {"id": entry["id"], "name": entry["name"]}
        # These rows already name their split, moved, removed, and joined bodies.
        face_moves.fill_steps(made, rows, False)
        alternatives.append({"if_shape_differs": True, "steps": [made, *made.pop("_more_steps", [])]})
    face_moves.fill_steps(entry, ways[0], "body" in entry)
    if alternatives:
        entry["other_ways"] = alternatives
    return True


def _offset_blend_ways(entry, state, after):
    """Name the alternate steps exactly as fill_steps does, without changing the picked wall."""
    from . import face_moves
    if len(state["keys"] or ()) != 1:
        raise Unsupported(face_moves.NO_STEP)
    point = [v / units.CM_TO_MM for v in entry["faces"][0]]
    ways = []
    for rows in face_moves.offset_blend_ways(state["before"], after, state["distance"], state["keys"][0], point):
        made = {"id": entry["id"], "name": entry["name"]}
        face_moves.fill_steps(made, rows, "body" in entry)
        steps = [made, *made.pop("_more_steps", [])]
        ways.append({"steps": steps, "if_shape_differs": True})
    return ways


def _offset_blend_trial(entry, state, after):
    """A failed proof of tangent travel may still have alternate blend readings."""
    try:
        entry["other_ways"] = _offset_blend_ways(entry, state, after)
    except (Unsupported, AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        pass  # the picked faces alone remain the existing trial


def _settle_by_points(component, entry, state):
    """A face moved when its point, pushed out by the distance, is on the body
    and the point itself no longer is; it stayed when that is the other way around. A neighbor that
    did neither, but stands one distance further along a picked flat face's normal, traveled with
    that face: moving the flat face alone does the same, so it isn't listed."""
    try:
        import adsk.core
        import adsk.fusion
        on_boundary = adsk.fusion.PointContainment.PointOnPointContainment
        bodies = {str(b.name): b for b in items(component.bRepBodies)}

        def on(name, point):
            return bodies[name].pointContainment(adsk.core.Point3D.create(*point)) == on_boundary

        moved = []
        for index, (name, point, normal) in enumerate(state["rows"]):
            def along(way):
                return tuple(p + state["distance"] * n for p, n in zip(point, way))

            pushed = along(normal)
            was, now = on(name, point), on(name, pushed)
            if now and not was:
                if index >= state["picked"]:
                    moved.append((name, [units.cm_to_mm(v) for v in point]))
            elif index >= state["picked"] and not was and any(on(name, along(way)) for way in state["flat"]):
                continue
            elif index < state["picked"] or not was or now:
                raise Unsupported(_NO_TANGENT)
    except Unsupported:
        raise
    except Exception:
        raise Unsupported(_NO_TANGENT) from None
    entry["faces"] += [point for _, point in moved]
    if "_owners" in entry:
        entry["_owners"] += [name for name, _ in moved]


def _required(feature, key):
    try:
        value = _read(feature, key)
    except AttributeError:
        value = None
    if value is None:
        raise Unsupported(f'{type_name(feature)} {getattr(feature, "name", "")}: missing {key}')
    return value


def _native_item(tid, name, suppressed, kind, parameters):
    return dict(id=tid, name=name, suppressed=suppressed, kind=kind, parameters=parameters)


def _partial_thread(feature, name, faces):
    """Length, offset, and start point of a thread over part of a cylinder, or None when several
    faces don't share them.

    Fusion's high end is taken to be the one further along the cylinder's axis.
    """
    def refuse(why):
        raise Unsupported(f'ThreadFeature {name}: partial length {why}')

    if len(faces) > 1:
        return threads.on_several([_partial_thread(feature, name, [face]) for face in faces],
                                  [_thread_cylinder(face, name) for face in faces], refuse)
    length = units.cm_to_mm(param_value(_required(feature, 'threadLength')))
    offset = units.cm_to_mm(param_value(_required(feature, 'threadOffset')))
    if not (math.isfinite(length) and math.isfinite(offset) and length > 0 and offset >= 0):
        refuse('needs a positive length and an offset of zero or more')
    location = getattr(feature, 'threadLocation', None)
    if location is None:
        refuse('start end is unavailable')
    try:
        import adsk.fusion
    except ImportError:
        refuse('Fusion does not list the choices for which end the thread starts at')
    enum = getattr(adsk.fusion, 'ThreadLocations', None)
    ends = [high for member, high in (('HighEndThreadLocation', True), ('LowEndThreadLocation', False))
            if getattr(enum, member, None) == location]
    if len(ends) != 1:
        refuse('Fusion gives an unknown choice for which end the thread starts at')

    cylinder = faces[0].geometry
    origin, axis = cylinder.origin, cylinder.axis
    norm = math.hypot(axis.x, axis.y, axis.z)
    if not norm > 0:
        refuse('cylinder axis is unavailable')
    unit = (axis.x / norm, axis.y / norm, axis.z / norm)
    rims = []
    for edge in items(getattr(faces[0], 'edges', None)):
        curve = getattr(edge, 'geometry', None)
        if type_name(curve) not in ('Circle3D', 'Arc3D'):
            continue
        delta = (curve.center.x - origin.x, curve.center.y - origin.y, curve.center.z - origin.z)
        along = sum(d * u for d, u in zip(delta, unit))
        # Only circles around the axis at the cylinder's radius bound its ends (cm).
        if (math.dist(delta, [along * u for u in unit]) <= 1e-5
                and abs(curve.radius - cylinder.radius) <= 1e-5):
            rims.append((along, edge))
    positions = [along for along, _ in rims]
    if not rims or max(positions) - min(positions) <= 1e-5 or any(
            min(along - min(positions), max(positions) - along) > 1e-5 for along in positions):
        refuse('needs a cylinder with two circular ends')
    edge = (max if ends[0] else min)(rims, key=lambda rim: rim[0])[1]
    point = getattr(edge, 'pointOnEdge', None)
    if point is None:
        refuse('start edge point is unavailable')
    return {'extent': 'length', 'length': length, 'offset': offset, 'from': units.point3_mm(point)}


def extract_thread(feature, tid, name, suppressed, ctx):
    info = _required(feature, 'threadInfo')
    modeled = _required(feature, 'isModeled')
    if not isinstance(modeled, bool):
        raise Unsupported(f'thread {name}: Fusion does not say whether it cuts a groove or only adds a label')
    faces_value = getattr(feature, 'inputCylindricalFaces', None)
    if faces_value is None:
        faces_value = getattr(feature, 'threadedFaces', None)
    if faces_value is None:
        raise Unsupported(f'thread {name}: Fusion does not give the selected cylinders or the threaded faces')
    faces = own_picks(items(faces_value), ctx)
    if not faces:
        raise Unsupported(f'thread {name}: Fusion lists no cylinders to thread')
    picks = []
    for face in faces:
        if type_name(face.geometry) != 'Cylinder':
            raise Unsupported(f'ThreadFeature {name}: non-cylindrical threaded face')
        picks.append({'body': str(face.body.name), 'point': units.point3_mm(face.pointOnFace)})
    p = dict(faces=picks, designation=str(_required(info, 'threadDesignation')),
             modeled=modeled, hand='right' if _required(info, 'isRightHanded') else 'left')
    cls = _required(info, 'threadClass')
    if cls:
        p['class'] = str(cls)
    full = _required(feature, 'isFullLength')
    if modeled:
        # The numbers are in docs/fusion-partial-thread.md.
        raise Unsupported(f"ThreadFeature {name}: modeled {'full-length' if full else 'partial'} thread shape is "
                          f"unverified: {' '.join(filter(None, (p['designation'], p.get('class'))))}, {p['hand']}-hand. "
                          "SolidCraft's groove isn't Fusion's: it leaves 0.5% more volume on a measured M20x2.5 rod")
    partial = {} if full else _partial_thread(feature, name, faces)

    # Cosmetic solid.thread only labels the cylinder. Fusion resizes all of it, even for a partial
    # thread, and settle_thread measures by how much once the step is done.
    if suppressed:
        raise Unsupported(f'ThreadFeature {name}: a suppressed thread has no resized cylinder to measure')
    if getattr(ctx, 'read_only', False):
        raise Unsupported(f'ThreadFeature {name}: a linked design can only be read at its end, where '
                          'the cylinder already has its new size')
    entry = dict(id=tid, name=name, kind='offset_faces', suppressed=suppressed,
                 faces=[units.point3_mm(inner_point(face)) for face in faces], distance_mm=None,
                 _thread=[_thread_cylinder(face, name) for face in faces],
                 _thread_part=getattr(ctx, 'own_part', None))
    _state_owners(entry, _bodies_picked(faces, feature, ctx))
    if partial is None:
        ctx.warn(f"Info: {name}: its cylinders get their size, but not the label {p['designation']}: the thread covers "
                 "only part of several faces that don't start at the same end")
    else:
        entry['_label'] = threads.label(info, picks, {**p, **partial})
    return entry


def _thread_cylinder(face, name):
    """The cylinder's radius in mm, whether it is a hole, a point on its axis in mm, and the axis."""
    inside = getattr(face, 'isParamReversed', None)
    if not isinstance(inside, bool):
        raise Unsupported(f"ThreadFeature {name}: Fusion doesn't say whether the cylinder is a hole or a shaft")
    try:
        cylinder = face.geometry
        radius = units.cm_to_mm(cylinder.radius)
        origin, axis = units.point3_mm(cylinder.origin), geometry.normalize(units.vector3(cylinder.axis))
    except (AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
        raise Unsupported(f'ThreadFeature {name}: cosmetic cylinder size is unavailable') from None
    if not math.isfinite(radius) or radius <= 0:
        raise Unsupported(f'ThreadFeature {name}: cosmetic cylinder size is unavailable')
    return radius, inside, origin, axis


def _resized_in_order(before, faces, name):
    """The resized cylinder of each selected one. Fusion mostly lists both in the same order, but not
    always when a thread has several holes. Then each has to be on the axis of just one, or, when some
    share an axis, clearly nearest to it."""
    made = [_thread_cylinder(face, name) for face in faces]

    def along(old, new):
        """How far the new cylinder's point went along the old axis, or None when it left that axis."""
        apart = [b - a for a, b in zip(old[2], new[2])]
        run = geometry.dot(apart, old[3])
        same = (old[1] == new[1] and abs(abs(geometry.dot(old[3], new[3])) - 1) <= 1e-9
                and math.dist(apart, [run * v for v in old[3]]) <= 1e-4)
        return abs(run) if same else None

    if all(along(old, new) is not None for old, new in zip(before, made)):
        return made
    chosen = []
    for old in before:
        fits = sorted((run, i) for i, new in enumerate(made) if (run := along(old, new)) is not None)
        if not fits or fits[0][1] in chosen or (len(fits) > 1 and fits[1][0] - fits[0][0] <= 1e-4):
            raise Unsupported(f'ThreadFeature {name}: a resized cylinder is not on the axis of the selected one')
        chosen.append(fits[0][1])
    return [made[i] for i in chosen]


def settle_thread(feature, entry):
    """Size a cosmetic thread from the cylinders Fusion made, read just after the step. No table of
    classes is needed, so this holds for every standard. Returns the rows it takes, one per amount;
    none when every cylinder already had the size of its thread."""
    name, before = entry['name'], entry.pop('_thread')
    entry.pop('_label', None)
    owners = entry.pop('_owners', None) or [entry.get('body')] * len(before)
    # inputCylindricalFaces is readable only before the step. The faces the step made are in `faces`.
    faces = items(getattr(feature, 'faces', None))
    part = entry.pop('_thread_part', None)
    if part is not None:
        from types import SimpleNamespace
        faces = own_picks(faces, SimpleNamespace(own_part=part))
    if len(faces) != len(before) or any(type_name(face.geometry) != 'Cylinder' for face in faces):
        raise Unsupported(f"ThreadFeature {name}: Fusion doesn't give the cylinders it resized")
    amounts = {}
    for point, old, new, owner in zip(entry['faces'], before, _resized_in_order(before, faces, name), owners):
        # A face moves outward from the material: a shaft grows, a hole gets smaller.
        amount = old[0] - new[0] if old[1] else new[0] - old[0]
        if abs(amount) > 1e-6:
            amounts.setdefault((round(amount, 7), owner), []).append((point, amount))
    rows = []
    for (_, owner), moved in amounts.items():
        number = len(rows) + 1
        rows.append({**entry, 'faces': [point for point, _ in moved], 'distance_mm': moved[0][1],
                     **({'body': owner} if owner else {}),
                     **({'id': f"{entry['id']}_{number}", 'name': f'{name} ({number})'} if rows else {})})
    return rows


def extract_coil(feature, tid, name, suppressed, ctx):
    # Native CoilFeature is not exposed in several Fusion API versions. Do not
    # derive its placement from a result bounding box.
    if not any(hasattr(feature, key) for key in ('taperAngle', 'section', 'diameter', 'pitch', 'axis')):
        raise Unsupported(f"coil {name}: Fusion gives none of its settings: no taper angle, diameter, pitch, section, or position")
    taper = param_value(_required(feature, 'taperAngle'))
    if taper != 0:
        raise Unsupported(f'coil {name}: a taper angle is not supported')
    section = str(_required(feature, 'section'))
    position = str(_required(feature, 'sectionPosition'))
    if section not in ('circular', 'square'):
        raise Unsupported(f'CoilFeature {name}: section {section}')
    if position not in ('inside', 'center', 'outside'):
        raise Unsupported(f'CoilFeature {name}: section position {position} is not supported')
    picked = _required(feature, 'axis')
    entity = native(picked)
    line = _axis_line(getattr(entity, 'worldGeometry' if type_name(entity) == 'SketchLine' else 'geometry', entity))
    if line is None:
        raise Unsupported(f'CoilFeature {name}: axis origin/direction unavailable')
    relative = _reference(picked, feature, ctx, 'coil axis', suppressed)
    if relative:
        line = _xyz_there(relative, line[0]), _way_there(relative, line[1])
    if _required(feature, 'isDirectionFlipped'):
        raise Unsupported(f"CoilFeature {name}: a flipped direction, which SolidCraft's coil doesn't take")
    # Not worked out from the bodies: that needs the exact volume of the coil.
    _required(feature, 'operation')
    p = dict(diameter=units.cm_to_mm(param_value(_required(feature, 'diameter'))),
             section_size=units.cm_to_mm(param_value(_required(feature, 'sectionSize'))),
             pitch=units.cm_to_mm(param_value(_required(feature, 'pitch'))),
             revolutions=param_value(_required(feature, 'revolutions')),
             base=units.point3_mm(line[0]), axis=geometry.normalize(units.vector3(line[1])),
             section=section, section_position=position,
             clockwise=bool(_required(feature, 'isClockwise')),
             reversed=bool(_required(feature, 'isDirectionFlipped')),
             start_angle=units.rad_to_deg(param_value(_required(feature, 'startAngle'))),
             operation=_operation(feature, ctx, name))
    if int(feature.operation) == 4:
        p['operation'] = 'new_component'
    return _native_item(tid, name, suppressed, 'coil_native', p)


def extract_emboss(feature, tid, name, suppressed, ctx):
    """An emboss or deboss on one flat face. settle_emboss proves where it landed from the result.
    emboss.py reads one that lies on a cylinder, on several faces, or moved or turned on its face."""
    profiles, faces = items(_required(feature, 'profiles')), items(_required(feature, 'inputFaces'))
    if (len(faces) != 1 or type_name(faces[0].geometry) != 'Plane'
            or any(abs(float(param_value(_required(feature, key)))) > 1e-9
                   for key in ('horizontalDistance', 'verticalDistance', 'rotationAngle'))):
        from . import emboss
        return emboss.read(feature, tid, name, suppressed, ctx)
    outlines, texts = None, []
    if any(type_name(p) == 'SketchText' for p in profiles):
        from .text import outline_regions, text_profiles
        try:
            outlines, refs, texts = text_profiles(profiles, tid, name, ctx, _profile_refs)
        except Unsupported as why:
            raise Unsupported(f'EmbossFeature {name}: {why}') from None
        sketch = outlines['id']
    else:
        sketch, refs = _profile_refs(profiles, ctx)
    # `faces` would be the faces the emboss made; `inputFaces` are the ones it wraps onto.
    face = faces[0]
    if suppressed:
        raise Unsupported(f'EmbossFeature {name}: a suppressed emboss has no result to check')
    depth = formulas.real(param_value(_required(feature, 'depth')))
    if not math.isfinite(depth) or not depth:
        raise Unsupported(f'EmbossFeature {name}: depth must not be zero')
    ok, normal = face.evaluator.getNormalAtPoint(face.pointOnFace)
    if not ok:
        raise Unsupported(f"EmbossFeature {name}: Fusion doesn't show which side of a face is outside")
    normal = geometry.normalize(units.vector3(normal))
    area, moment = 0.0, [0.0, 0.0, 0.0]
    for profile in profiles:
        origin, x, y, plane_normal = _profile_frame(profile)
        if abs(abs(geometry.dot(geometry.normalize(units.vector3(plane_normal)), normal)) - 1) > 1e-9:
            raise Unsupported(f'EmbossFeature {name}: its sketch is not parallel to the face')
        if outlines:
            continue  # a text has no area properties: its outline curves give them
        props = profile.areaProperties()
        at = [o + u * props.centroid.x + v * props.centroid.y for o, u, v in
              zip(units.vector3(origin), units.vector3(x), units.vector3(y))]
        area += float(props.area)
        moment = [m + float(props.area) * c for m, c in zip(moment, at)]
    regions = []
    if outlines:
        # Texts and profiles share one sketch, so every profile has the same frame.
        origin, x, y = (units.vector3(v) for v in _profile_frame(profiles[0])[:3])
        for region in outline_regions(outlines, refs):
            at = [o + (u * region['centroid'][0] + v * region['centroid'][1]) / 10 for o, u, v in zip(origin, x, y)]
            regions.append(dict(region, at=at, frame=(origin, x, y)))
            area += region['area'] / 100
            moment = [m + region['area'] / 100 * c for m, c in zip(moment, at)]
    body = face.body
    # Fusion's depth is positive out of the body and negative into it.
    entry = _native_item(tid, name, suppressed, 'emboss', dict(
        sketch=sketch, profiles=refs, face=units.point3_mm(face.pointOnFace), targets=[str(body.name)],
        depth=units.cm_to_mm(abs(depth)), mode='emboss' if depth > 0 else 'deboss'))
    for key in ('horizontalDistance', 'verticalDistance', 'rotationAngle'):
        formulas.leave_out(entry, key, param_value(_required(feature, key)))  # it is only 0 for now
    entry['_emboss'] = dict(body=str(body.name), volume=float(body.volume), depth=depth, normal=normal,
                            offset=geometry.dot(normal, units.vector3(face.pointOnFace)), area=area,
                            centroid=[m / area for m in moment], regions=regions,
                            notes=[f"Info: {name}: text {words} is exported as its outline curves; it keeps "
                                   "its shape but can't be edited as text" for words in texts])
    if outlines:
        entry['_path_sketches'] = [outlines]
    return entry


def settle_emboss(feature, entry):
    """The face raised or sunk by the depth has the profiles' area and lies straight over or under
    them, and the body's volume changes by that much. A text is also checked region by region and
    edge by edge. Returns the notes to give once all of that holds."""
    name, check = entry['name'], entry.pop('_emboss')
    normal, depth, area = check['normal'], check['depth'], check['area']
    total, moment, raised = 0.0, [0.0, 0.0, 0.0], []
    for face in items(_required(feature, 'faces')):
        if type_name(face.geometry) != 'Plane':
            continue
        ok, out = face.evaluator.getNormalAtPoint(face.pointOnFace)
        height = geometry.dot(normal, units.vector3(face.pointOnFace)) - check['offset']
        if ok and geometry.close(geometry.normalize(units.vector3(out)), normal, 1e-7) \
                and abs(height - depth) <= 1e-5:
            raised.append(face)
            total += float(face.area)
            moment = [m + float(face.area) * c for m, c in zip(moment, units.vector3(face.centroid))]
    if abs(total - area) > 1e-4 * area:
        raise Unsupported(f'EmbossFeature {name}: the faces at its depth do not have the area of its profiles')
    # Straight along the face's normal from the profiles: no shift, no turn about another point.
    apart = [m / total - c for m, c in zip(moment, check['centroid'])]
    along = geometry.dot(apart, normal)
    if not geometry.close([a - along * n for a, n in zip(apart, normal)], [0, 0, 0], 1e-4):
        raise Unsupported(f'EmbossFeature {name}: it does not lie straight over its profiles')
    if check['regions']:
        from .text import check_text_faces
        check_text_faces(raised, check['regions'], *check['regions'][0]['frame'], normal, name)
    made = [body for body in items(_required(feature, 'bodies')) if str(body.name) == check['body']]
    change = area * depth
    if len(made) != 1 or abs(float(made[0].volume) - check['volume'] - change) > 1e-3 * abs(change):
        raise Unsupported(f'EmbossFeature {name}: the volume does not change by its profiles times its depth')
    return check['notes']


def _extent(body, name):
    """The box of a body in cm and its volume in cm3, as numbers that outlive a timeline move."""
    box, volume = getattr(body, 'boundingBox', None), getattr(body, 'volume', None)
    if box is None or volume is None:
        raise Unsupported(f'ScaleFeature {name}: a body has no evaluated box and volume')
    return ([float(box.minPoint.x), float(box.minPoint.y), float(box.minPoint.z)],
            [float(box.maxPoint.x), float(box.maxPoint.y), float(box.maxPoint.z)], float(volume))


def extract_scale(feature, tid, name, suppressed, ctx):
    """Scaled bodies. settle_scale proves the factors, their axes, and the point from the result."""
    if suppressed:
        raise Unsupported(f'ScaleFeature {name}: a suppressed scale has no result to check')
    bodies = items(_required(feature, 'inputEntities'))
    others = sorted({type_name(body) or 'unknown' for body in bodies if type_name(body) != 'BRepBody'})
    if not bodies or others:
        raise Unsupported(f'ScaleFeature {name}: only bodies can be scaled; it selects '
                          + (', '.join(others) or 'nothing'))
    names = [str(body.name) for body in bodies]
    if len(set(names)) != len(names):
        raise Unsupported(f'ScaleFeature {name}: two of its bodies have the same name')
    picked = _required(feature, 'point')
    point = native(picked)
    at = getattr(point, 'worldGeometry' if type_name(point) == 'SketchPoint' else 'geometry', None)
    if not all(hasattr(at, key) for key in ('x', 'y', 'z')):
        raise Unsupported(f'ScaleFeature {name}: the point it scales about is unavailable')
    relative = _reference(picked, feature, ctx, 'the point it scales about')
    if relative:
        at = _xyz_there(relative, at)
    keys = ('scaleFactor',) * 3 if _required(feature, 'isUniform') else ('xScale', 'yScale', 'zScale')
    factors = [formulas.real(param_value(_required(feature, key))) for key in keys]
    if not all(math.isfinite(factor) and factor > 0 for factor in factors):
        raise Unsupported(f'ScaleFeature {name}: factors must be positive')
    uniform = len(set(factors)) == 1
    entry = _native_item(tid, name, suppressed, 'scale', dict(
        {'factor': formulas.only(factors)} if uniform else {'factors': factors},
        bodies=names, origin=units.point3_mm(at), name=name))
    entry['_scale'] = dict(origin=[float(at.x), float(at.y), float(at.z)], factors=factors,
                           before={body_name: _extent(body, name) for body_name, body in zip(names, bodies)})
    return entry


def settle_scale(feature, entry):
    """Compare the bodies just after the scale with the ones just before it, scaled."""
    name, check = entry['name'], entry.pop('_scale')
    origin, factors, before = check['origin'], check['factors'], check['before']
    after = {str(body.name): body for body in items(_required(feature, 'bodies'))}
    if set(after) != set(before):
        raise Unsupported(f'ScaleFeature {name}: the bodies it made are not the bodies it scaled')
    for body_name, (low, high, volume) in before.items():
        new_low, new_high, new_volume = _extent(after[body_name], name)
        for was, now in ((low, new_low), (high, new_high)):
            expected = [o + f * (v - o) for o, f, v in zip(origin, factors, was)]
            if not geometry.close(expected, now, 1e-4):
                raise Unsupported(f'ScaleFeature {name}: {body_name} is not where its factors and point put it')
        expected = volume * factors[0] * factors[1] * factors[2]
        if abs(new_volume - expected) > 1e-4 * abs(expected):
            raise Unsupported(f'ScaleFeature {name}: the volume of {body_name} does not follow its factors')


def _loft_chain(path, ctx, made=None, tid=None, name=None, suppressed=False):
    refs = []
    for entity in items(path):
        curve = native(getattr(entity, 'entity', entity))
        current, eid = ctx.path_curve(curve)
        if current is None or eid is None:
            raise Unsupported('loft guide rail or center line: its sketch curves were not exported')
        refs.append(dict(sketch=current, curve=eid))
    if not refs:
        raise Unsupported('loft guide rail or center line: Fusion lists no curves')
    from .sweep_path import Path, SpatialPiece, world
    one = len({ref['sketch'] for ref in refs}) == 1
    if one and ctx.sketch_entries.get(refs[0]['sketch'], {}).get('kind') != 'sketch_3d':
        return dict(sketch=refs[0]['sketch'], curves=[ref['curve'] for ref in refs])
    chain = Path(refs, ctx.sketch_entries)
    if one:
        return dict(sketch=refs[0]['sketch'], curves=[ref['curve'] for ref in refs])
    if made is None:
        raise Unsupported('loft guide rail or center line: its sketch curves were not exported')
    # A split source sketch can put the pieces in several rows. The target takes one
    # sketch for a rail, so give this chain a spatial row of its own, without refitting.
    curves = []
    for piece in chain.pieces:
        eid = f'w{len(curves) + 1}'
        if piece.kind == 'lines':
            row = dict(type='line', points=[piece.at(0)[0], piece.at(piece.length)[0]])
        elif piece.kind == 'arcs':
            row = dict(type='arc', start=piece.at(0)[0], through=piece.at(piece.length / 2)[0],
                       end=piece.at(piece.length)[0])
        elif isinstance(piece, SpatialPiece):
            row = dict(piece.row)
            if piece.flipped:
                row['points'] = list(reversed(row['points']))
        else:
            from .sketch_3d import _spline
            from types import SimpleNamespace
            # The same exact uniform-knot test as the spatial sketch reader.
            source = piece.row
            controls = source['points']
            g = SimpleNamespace(objectType='NurbsCurve3D', isPeriodic=False,
                                isRational=bool(source.get('weights')), degree=source['degree'],
                                controlPoints=[SimpleNamespace(x=p[0], y=p[1], z=0.0) for p in controls],
                                knots=source['knots'], getData=lambda: (True, None, None, None, None, source['weights']))
            try:
                _spline(SimpleNamespace(geometry=g))
            except Exception:
                raise Unsupported('loft guide rail or center line: its spline cannot be written exactly as one 3D curve chain') from None
            points = [world(piece.plane, p) for p in controls]
            row = dict(type='spline', points=list(reversed(points)) if piece.flipped else points)
        curves.append(dict(row, id=eid))
    sid = f'{tid}_rail_{len(made) + 1}'
    made.append(dict(id=sid, name=f'{name} rail {len(made) + 1}', kind='sketch_3d',
                     suppressed=suppressed, curves=curves, points=[]))
    ctx.sketch_entries[sid] = made[-1]
    return dict(sketch=sid, curves=[curve['id'] for curve in curves])


def _loft_section(feature, picked, tid, ctx, suppressed):
    """(the section, the sketch made for it when it is flat model faces, or None)."""
    if not any(type_name(native(raw)) == 'BRepFace' for raw in _raw(picked)):
        sid, refs = _profile_refs(picked, ctx)
        return {'sketch': sid, 'profiles': refs}, None
    sketch, refs, _faces, _relative = _face_profiles(feature, tid, ctx, suppressed, picked)
    return {'sketch': sketch['id'], 'profiles': refs}, sketch


def _check_shaped_loft(sections, shaped, options, suppressed, ctx, what):
    """Refuse what can't stand beside a tangent or direction end, before the sections are read. Returns the
    tangent ends whose neighbor faces lean, each with the degrees."""
    if suppressed or getattr(ctx, 'read_only', False):
        raise Unsupported(what + 'it can only be exported when the walls of the finished loft prove its weight, '
                          + ('and the step is suppressed' if suppressed
                             else "and a linked design that isn't opened doesn't show them"))
    if getattr(ctx, 'home', None) is not None:
        raise Unsupported(what + 'the step stands in another component than the body it changes, so its walls '
                                 "can't be compared")
    if len(sections) != 2:
        raise Unsupported(what + 'it has a section between its ends, and only a loft of two sections can be compared')
    if 'centerline' in options:
        raise Unsupported(what + "SolidCraft's loft takes no end condition together with a center line")
    if 'rails' in options:
        raise Unsupported(what + "SolidCraft's loft takes no end condition with three or more guide rails, and "
                                 "with two it isn't proven that it follows them as Fusion does")
    if 'connectors' in options:
        raise Unsupported(what + "SolidCraft's loft takes no such end together with connectors")
    from . import loft_ends
    leans = []
    for index in shaped:
        if type_name(sections[index].endCondition) == 'LoftTangentEndCondition':
            lean = loft_ends.check_end([native(raw) for raw in _raw(_required(sections[index], 'entity'))], what)
            if lean:
                leans.append(('end' if index else 'start', lean))
    return leans


def extract_loft(feature, tid, name, suppressed, ctx):
    if not hasattr(feature, 'loftSections'):
        raise Unsupported(name + ': LoftFeature sections and rails state unavailable')
    if getattr(feature, 'isClosed', True):
        raise Unsupported('LoftFeature closed or unknown closure')
    # Fusion exposes guides through centerLineOrRails. Do not drop them when
    # the runtime cannot provide their state (older API versions included).
    guides = getattr(feature, 'centerLineOrRails', None)
    if guides is None or not hasattr(guides, 'count'):
        raise Unsupported('loft: Fusion does not say whether it uses guide rails or a center line')
    options, rail_sketches = {}, []
    if guides.count:
        if not hasattr(guides, 'item') and not hasattr(guides, '__iter__'):
            raise Unsupported('loft: Fusion does not give its guide rails or center line')
        chains = [_loft_chain(_required(g, 'entity'), ctx, rail_sketches, tid, name, suppressed)
                  for g in items(guides)]
        center = bool(_required(guides, 'isCenterLine'))
        if center and len(chains) != 1:
            raise Unsupported('LoftFeature centerline: expected one chain')
        if not center and len(chains) == 1:
            # SolidCraft sizes the whole section by the rail, on the far side too. Fusion doesn't.
            raise Unsupported('LoftFeature with one guide rail: SolidCraft grows every side of the sections '
                              'with the rail, so it gives another shape than Fusion')
        options['centerline' if center else 'rails'] = chains[0] if center else chains
    if int(feature.operation) == 4:
        raise Unsupported(name + ': LoftFeature new component ownership')
    connectors, connector_sketches = [], []
    for connector in items(getattr(feature, 'connectors', None)):
        points, sids = [], []
        for point in items(connector):
            picked = _required(point, 'curve')
            curve = ctx.resolve(ctx.entity_ids, picked)
            sids.append(ctx.resolve(ctx.sketch_ids, getattr(picked, 'parentSketch', None)))
            at = param_value(_required(point, 'parameter'))
            if curve is None or not 0 <= at <= 1:
                raise Unsupported(name + ': LoftFeature connector curve/normalized parameter')
            points.append(dict(curve=curve, at=at))
        connectors.append(points)
        connector_sketches.append(sids)
    if connectors:
        options['connectors'] = connectors
    sections, shaped, sketches = [], [], []  # `shaped` are the ends that the finished loft has to prove
    ends = items(feature.loftSections)
    what = ''
    for index, section in enumerate(ends):
        # Fusion states an end condition on the first and last section only; every
        # section between them is just passed through.
        if index in (0, len(ends) - 1):
            location = 'start' if index == 0 else 'end'
            condition = type_name(getattr(section, 'endCondition', None))
            if condition in (None, '', 'NoneType'):
                raise Unsupported(f'loft {location}: Fusion does not give its end condition, so a free end cannot be assumed')
            # SolidCraft's end continuity is relative to an extrusion normal to the
            # section plane. A tangent or direction end can be that, which the finished loft has
            # to prove. A smooth one also asks for a curvature, which isn't worked out.
            if condition in ('LoftTangentEndCondition', 'LoftDirectionEndCondition'):
                what = what or f'LoftFeature {location} condition {condition}: '
                shaped.append(index)
            elif condition != 'LoftFreeEndCondition':
                raise Unsupported(f'LoftFeature {location} condition {condition}: '
                                  'only a free, tangent, or direction end is supported; SolidCraft needs the '
                                  'evaluated direction and weight of any other')
    leans = _check_shaped_loft(ends, shaped, options, suppressed, ctx, what) if shaped else []
    for index, section in enumerate(ends):
        row, sketch = _loft_section(feature, _required(section, 'entity'), f'{tid}_section_{index + 1}', ctx, suppressed)
        sections.append(row)
        sketches.append(sketch)
    if connectors and any(len(c) != len(sections) for c in connectors):
        raise Unsupported('LoftFeature connector must select every section')
    # A connector names a curve by its id alone, which is looked up in the section's own sketch.
    if any(sid != section['sketch'] for sids in connector_sketches for sid, section in zip(sids, sections)):
        raise Unsupported('LoftFeature connector names a curve that is not in the sketch of its section')
    if len(sections) < 2:
        raise Unsupported('LoftFeature needs at least two sections')
    if not hasattr(feature, 'isSolid') or not feature.isSolid:
        raise Unsupported('LoftFeature surface loft')
    made = [sketch for sketch in sketches if sketch]
    from . import loft_ends
    rows = [sketch or ctx.sketch_entries.get(section['sketch']) for sketch, section in zip(sketches, sections)]
    compared = sections
    if shaped and all(rows):  # a plain loft needs no comparison, so it is never refused for its outline
        compared = [dict(section, _outline=loft_ends.section_outline(
            sketch, section, _required(end, 'entity'), what, ctx, name))
            for sketch, section, end in zip(rows, sections, ends)]
    if shaped:
        if not all(rows):
            raise Unsupported(what + "the sketch of a section isn't a step of its own, so its outline can't be compared")
        options['_loft'] = loft_ends.prepare(
            rows, compared, [index in shaped for index in range(2)],
            [(place, loft_ends.stated_weight(ends[index])) for index, place in enumerate(('start', 'end'))
             if index in shaped], what, leans)
    elif (len(sections) == 2 and not options and all(rows) and not suppressed and not getattr(ctx, 'read_only', False)
          and getattr(ctx, 'home', None) is None):
        # Which corners the finished loft joins is read just after the step.
        check = loft_ends.prepare_plain(rows, sections)
        if check:
            options['_loft'] = check
    if made:
        ctx.warn('Loft section captured from a model face')
    if made or rail_sketches:
        options['_path_sketches'] = made + rail_sketches
    return {'id': tid, 'name': name, 'kind': 'loft', 'suppressed': suppressed,
            'sections': sections, **options,
            'operation': _operation(feature, ctx, name),
            'body_name': _body_name(feature),
            'targets': [str(b.name) for b in items(getattr(feature, 'participantBodies', None))]}


def _extract_wall(feature, tid, name, suppressed, ctx, kind):
    from . import walls
    required = ('profile', 'thickness', 'isSymmetric', 'isDirectionFlipped',
                'isNormalDirection', 'isExtendProfile')
    if any(not hasattr(feature, key) for key in required):
        raise Unsupported(name + ': ' + type_name(feature) + ' profile extension and thickness direction state unavailable')
    groups = {}
    for curve in items(feature.profile):
        parent = getattr(curve, 'parentSketch', None)
        current = ctx.resolve(ctx.sketch_ids, parent) if parent is not None else None
        eid = ctx.resolve(ctx.entity_ids, curve)
        if current is None or eid is None:
            raise Unsupported(type_name(feature) + ' profile must contain only curves of exported sketches')
        groups.setdefault(current, []).append(eid)
    if not groups:
        raise Unsupported(type_name(feature) + ' empty open profile')
    thickness = units.cm_to_mm(param_value(feature.thickness))
    if thickness <= 0:
        raise Unsupported(type_name(feature) + ' nonpositive thickness')
    sid, curves = next(iter(groups.items()))
    entry = {'id': tid, 'name': name, 'kind': kind, 'suppressed': suppressed,
             'sketch': sid, 'curves': curves, 'thickness_mm': thickness,
             'direction': 'normal' if feature.isNormalDirection else 'in_plane',
             'symmetric': bool(feature.isSymmetric), 'flip': bool(feature.isDirectionFlipped),
             'extend': bool(feature.isExtendProfile)}
    return walls.watch(feature, entry, groups, ctx)


def extract_rib(feature, tid, name, suppressed, ctx):
    return _extract_wall(feature, tid, name, suppressed, ctx, 'rib')


def extract_web(feature, tid, name, suppressed, ctx):
    return _extract_wall(feature, tid, name, suppressed, ctx, 'web')

def extract_press_pull(feature, tid, name, suppressed, ctx):
    # Fusion normally records resolved Press Pull as OffsetFaces/Extrude/Fillet.
    from . import unpicked_blend
    resolved = getattr(feature, "resolvedFeature", None)
    readers = {"OffsetFacesFeature": extract_offset_faces, "ExtrudeFeature": extract_extrude,
               "FilletFeature": unpicked_blend.extract_fillet}
    reader = readers.get(type_name(resolved))
    if reader is None:
        raise Unsupported("press pull: Fusion does not give the resulting offset, extrude, or fillet settings")
    return reader(resolved, tid, name, suppressed, ctx)


# Fusion sheet metal. FlangeFeature covers three definitions (adsk.fusion
# FlangeFeatureDefinitionTypes). The base flange maps onto the shared sheet_face
# kind, the edge flange onto sheet_flange, and contour flanges onto
# sheet_contour, or sheet_flange on a plate (contour_flange.py). Unsupported sheet metal features are refused by name.
_FLANGE_EDGE, _FLANGE_BASE, _FLANGE_CONTOUR = 1, 2, 3
_FLANGE_NAMES = {_FLANGE_EDGE: 'edge flange', _FLANGE_BASE: 'base flange', _FLANGE_CONTOUR: 'contour flange'}
# FlangeHeightDatumTypes: inner faces, outer faces, tangent to bend.
_FLANGE_DATUMS = {0: 'inner', 1: 'outer', 2: 'tangent'}
# BendPositionTypes. Only the two positions whose volume and extents were
# checked against Fusion's own bodies are mapped: Inside is SolidCraft's
# default (outer virtual sharp on the edge) and Start Edge is the bend starting
# at the edge. Outside is SolidCraft's material_outside: Fusion bodies at 60, 90 and 120
# degrees match its volume and bounding box. Tangent to Side and Legacy are a SolidCraft position and
# a shift from it: flange_options.py works them out and checks them against the bend Fusion made.
_FLANGE_POSITIONS = {1: 'material_outside', 2: 'inside', 3: 'outside'}
_FLANGE_POSITION_NAMES = {0: 'Legacy', 1: 'Outside', 2: 'Inside', 3: 'Start Edge', 4: 'Tangent to Side'}
_FLANGE_WIDTH_NAMES = {1: 'symmetric', 2: 'two-sided', 3: 'two-offsets'}
_FLANGE_FULL = 0
# BendReliefShapes, with names for the refusal text.
_RELIEF_TEAR = 1
_RELIEF_NAMES = {0: 'Straight', 1: 'Tear', 2: 'Round'}
_CM_TOLERANCE = 1e-6


def _sheet_rule(feature):
    comp = getattr(feature, 'parentComponent', None)
    rule = getattr(comp, 'activeSheetMetalRule', None) if comp is not None else None
    return rule


def _rule_mm(rule, key):
    value = getattr(rule, key, None)
    value = None if value is None else getattr(value, 'value', value)
    if value is None:
        return None
    return units.cm_to_mm(value)


def extract_sheet_flange(feature, tid, name, suppressed, ctx):
    kind = type_name(feature)
    try:
        definition = getattr(feature, 'definition', None)
        dtype = getattr(feature, 'definitionType', None)
        if definition is None or dtype is None:
            raise Unsupported(f'{kind} {name}: flange definition unavailable')
        dtype = int(dtype)
    except Unsupported:
        raise
    except Exception:
        raise Unsupported(f'{kind} {name}: flange definition could not be read') from None
    if dtype == _FLANGE_BASE:
        try:
            return _extract_base_flange(feature, definition, tid, name, suppressed, ctx)
        except Unsupported:
            raise
        except Exception:
            raise Unsupported('base flange definition orientation or profile loops are unavailable') from None
    if dtype == _FLANGE_CONTOUR:
        from . import contour_flange
        return contour_flange.read(feature, tid, name, suppressed, ctx)
    if dtype == _FLANGE_EDGE:
        return _extract_edge_flange(feature, definition, tid, name, suppressed, ctx)
    raise Unsupported(f'{kind} {name}: {_FLANGE_NAMES.get(dtype, "flange type " + str(dtype))} '
                      'is not mapped onto sheet.flange')


def carried_base_sketch(feature, sid, ctx, read_only):
    """The sketch of a base flange whose profile stands in another component than the feature, as a
    row in the feature's own component, or None when there is no such sketch. Fusion can leave a
    flange made in one component, and its body, in the root component. Raises Unsupported when the
    placements don't prove where the sketch lies there."""
    try:
        if int(feature.definitionType) != _FLANGE_BASE:
            return None
        profiles = feature.definition.profiles
        profile = next(iter(items(profiles)))
        sketch = profile.parentSketch
        there, here = sketch.parentComponent, feature.parentComponent
        if ctx.resolve(ctx.sketch_ids, sketch) is not None or component_key(there) == component_key(here):
            return None
    except (AttributeError, RuntimeError, TypeError, ValueError, StopIteration):
        return None  # the flange reader says what is wrong
    # The selection as the definition gives it still says which occurrence it was picked through.
    raw = profiles if type_name(profiles) == 'Profile' else profile
    carried = _from_other_component(raw, feature, not read_only, "base flange profile")
    row = _copy_sketch(sketch, sid, ctx, carried[0] if carried else None)
    ctx.checked_sketches.add(sid)
    ctx.copied_sources[sid] = _copy_source(raw)
    ctx.warn(f"Info: {feature.name}: its sketch {row['name']} stands in component {there.name}; "
             "it is exported here with the step")
    return row


def _extract_base_flange(feature, definition, tid, name, suppressed, ctx):
    kind = type_name(feature)
    side = getattr(definition, 'orientation', None)
    if side is None or int(side) not in (0, 1):
        raise Unsupported(f'{kind} {name}: base flange orientation '
                          f'{"unavailable" if side is None else "centered"} is not mapped')
    sid, refs = _profile_refs(getattr(definition, 'profiles', None), ctx)
    # Thickness, bend radius and K-factor come from the sheet metal rule, which
    # may not exist before the first sheet metal feature: fill_sheet_face_rule
    # reads it with the timeline just after the feature.
    return {'id': tid, 'name': name, 'kind': 'sheet_face', 'suppressed': suppressed,
            'sketch': sid, 'profiles': refs, 'thickness_mm': None, 'bend_radius_mm': None,
            'k_factor': None, 'flip': int(side) == 1}


def fill_sheet_face_rule(feature, entry):
    """Read rule properties defensively; they may not evaluate after rollback."""
    try:
        _fill_sheet_face_rule(feature, entry)
    except Unsupported:
        raise
    except Exception as error:
        reason = str(error).strip().splitlines()[0][:160] if str(error).strip() else ''
        detail = f'{type(error).__name__}: {reason}' if reason else type(error).__name__
        raise Unsupported('base flange sheet metal rule thickness, bend radius, or K-factor '
                          f'could not be read (Fusion reported {detail})') from None


def _fill_sheet_face_rule(feature, entry):
    """Set the base flange's thickness, bend radius and K-factor from the active rule."""
    kind, name = type_name(feature), entry['name']
    rule = _sheet_rule(feature)
    if rule is None:
        raise Unsupported(f'{kind} {name}: the sheet metal rule is unavailable')
    thickness = _rule_mm(rule, 'thickness')
    radius = _rule_mm(rule, 'bendRadius')
    k = param_value(getattr(rule, 'kFactor', None))
    if thickness is None or radius is None or k is None or not math.isfinite(thickness) or not math.isfinite(radius) or thickness <= 0 or radius < 0 or not 0 <= float(k) <= 1:
        raise Unsupported(f'{kind} {name}: the sheet metal rule thickness, bend radius, or K-factor is unavailable')
    if _base_override(feature) or _base_override(getattr(feature, 'definition', None)):
        raise Unsupported(f'{kind} {name}: a bend radius override on a base flange is not mapped')
    bodies = items(getattr(feature, 'bodies', None))
    if len(bodies) != 1 or not getattr(bodies[0], 'name', None):
        raise Unsupported(f'{kind} {name}: base flange: Fusion must give exactly one named finished body')
    entry.update(thickness_mm=thickness, bend_radius_mm=radius, k_factor=float(k),
                 body_name=str(bodies[0].name))
    # SolidCraft closes flange corners with the gap of the rule the base was made with,
    # not the flange's, and uses its own default when the base rule names none.
    gap = _rule_mm(rule, 'gap')
    if gap is not None and math.isfinite(gap) and gap >= 0:
        entry['gap_mm'] = gap
    if getattr(rule, 'reliefShape', None) == 0:
        width, depth = (_rule_mm(rule, key) for key in ('reliefWidth', 'reliefDepth'))
        if any(v is None or not math.isfinite(v) or v <= 0 for v in (width, depth)):
            raise Unsupported(f'{kind} {name}: bend relief Straight dimensions are not supported yet')
        entry.update(bend_relief_shape='rectangular', relief_width_mm=width, relief_depth_mm=depth)


def _rule_signature(rule):
    if rule is None:
        return None
    return (getattr(rule, 'id', None) or getattr(rule, 'name', None),
            _rule_mm(rule, 'thickness'), _rule_mm(rule, 'bendRadius'),
            param_value(getattr(rule, 'kFactor', None)),
            getattr(rule, 'reliefShape', None), _rule_mm(rule, 'reliefWidth'),
            _rule_mm(rule, 'reliefDepth'), _rule_mm(rule, 'gap'))


def _base_override(owner):
    """True when a base flange reports an active bend radius override.

    Fusion raises on base flanges instead of returning an override ("Base flanges do not
    support sheet metal rule overrides"), so a failed read means there is no override.
    """
    if owner is None:
        return False
    try:
        return _overridden(getattr(owner, 'bendRadiusOverride', None))
    except Exception:
        return False


def _overridden(override):
    return override is not None and bool(getattr(override, 'isOverridden', False))


def _vertex_key(vertex):
    point = getattr(vertex, 'geometry', None)
    if point is None:
        return None
    return tuple(round(units.cm_to_mm(getattr(point, axis)), 4) for axis in ('x', 'y', 'z'))


def _edge_ends(edge):
    ends = [_vertex_key(getattr(edge, 'startVertex', None)), _vertex_key(getattr(edge, 'endVertex', None))]
    return None if None in ends else ends


def _free_corner(edge, vertex, side_normal):
    """True when the sheet ends at this end of the edge, so no bend relief is cut there."""
    others = [e for e in items(getattr(vertex, 'edges', None)) if e is not edge]
    if len(items(getattr(vertex, 'edges', None))) != 3 or side_normal is None:
        return False
    along = _edge_dir(edge)
    if along is None:
        return False
    for other in others:
        d = _edge_dir(other, from_vertex=vertex)
        if d is None:
            return False
        dot_along = abs(sum(x * y for x, y in zip(along, d)))
        into = sum(x * y for x, y in zip(side_normal, d))
        if dot_along < 1e-6 and into < -1e-6:
            return True
    return False


def _edge_dir(edge, from_vertex=None):
    start, end = getattr(edge, 'startVertex', None), getattr(edge, 'endVertex', None)
    if start is None or end is None:
        return None
    p, q = start.geometry, end.geometry
    if from_vertex is not None and _vertex_key(from_vertex) == _vertex_key(end):
        p, q = q, p
    v = [q.x - p.x, q.y - p.y, q.z - p.z]
    n = sum(c * c for c in v) ** 0.5
    return None if n < _CM_TOLERANCE else [c / n for c in v]


def _wall_normal(edge):
    """Outward normal at the edge of the thin wall face it lies on (the smaller of its two faces)."""
    faces = items(getattr(edge, 'faces', None))
    point = getattr(edge, 'pointOnEdge', None)
    if len(faces) != 2 or point is None or any(getattr(f, 'area', None) is None for f in faces):
        return None
    wall = min(faces, key=lambda f: f.area)
    evaluator = getattr(wall, 'evaluator', None)
    if evaluator is None:
        return None
    ok, normal = evaluator.getNormalAtPoint(point)
    return [normal.x, normal.y, normal.z] if ok else None


def _extract_edge_flange(feature, definition, tid, name, suppressed, ctx):
    kind = type_name(feature)
    required = ('edgeDefinitions', 'distance', 'angle', 'heightDatumType', 'bendPositionType',
                'isFlipped', 'extentType')
    missing = [key for key in required if getattr(definition, key, None) is None]
    if missing:
        raise Unsupported(f'{kind} {name}: edge flange options unavailable: ' + ', '.join(missing))
    if int(definition.extentType) != 0:
        raise Unsupported(f'{kind} {name}: a flange height up to an object is not mapped')
    from . import flange_options
    number = int(definition.bendPositionType)
    position = _FLANGE_POSITIONS.get(number)
    shifted = number in flange_options.SHIFTED
    if position is None and not shifted:
        label = _FLANGE_POSITION_NAMES.get(int(definition.bendPositionType), str(definition.bendPositionType))
        raise Unsupported(f'{kind} {name}: bend position {label} is not supported yet')
    datum = _FLANGE_DATUMS.get(int(definition.heightDatumType))
    if datum is None:
        raise Unsupported(f'{kind} {name}: height datum {definition.heightDatumType} is not mapped')
    for label, override in (('two-bend corner', 'twoBendCornerOverride'),
                            ('three-bend corner', 'threeBendCornerOverride')):
        # Some API versions expose overrides on the definition. Never treat an
        # override object with an unreadable state as an inactive override.
        for owner in (feature, definition):
            value = getattr(owner, override, None)
            if value is None:
                continue
            active = getattr(value, 'isOverridden', None)
            if active is None:
                raise Unsupported(f'{kind} {name}: {label} override state is unavailable')
            if bool(active) and override == 'threeBendCornerOverride':
                raise Unsupported(
                    f'{kind} {name}: a {label} override is not mapped; '
                    f"shape { {0: 'no replacement', 1: 'intersection', 2: 'full round', 3: 'round with radius'}.get(getattr(value, 'shape', None), 'unavailable') }; "
                    'its corner relief shape and size cannot be reproduced exactly')
    edge_defs = items(definition.edgeDefinitions)
    if not edge_defs:
        raise Unsupported(f'{kind} {name}: no resolved flange edges')
    points, ends, edges, widths = [], [], [], []
    for edge_def in edge_defs:
        width = int(getattr(edge_def, 'widthType', -1))
        if width != _FLANGE_FULL and width not in _FLANGE_WIDTH_NAMES:
            raise Unsupported(f'{kind} {name}: flange width type {width} is not supported yet')
        widths.append(width)
        edge = getattr(edge_def, 'edge', None)
        if edge is None or type_name(edge) != 'BRepEdge' or getattr(edge, 'pointOnEdge', None) is None:
            raise Unsupported(f'{kind} {name}: flange edge pick is not a resolved edge')
        edge_ends = _edge_ends(edge)
        if edge_ends is None:
            raise Unsupported(f'{kind} {name}: flange edge ends are unavailable')
        points.append(units.point3_mm(edge.pointOnEdge))
        ends.append(edge_ends)
        edges.append(edge)
    seen = set()
    meeting = False
    for pair in ends:
        for key in pair:
            if key in seen:
                meeting = True
            seen.add(key)
    height = units.cm_to_mm(param_value(definition.distance))
    angle = units.rad_to_deg(param_value(definition.angle))
    if height <= 0 or angle <= 0 or angle > 180:
        raise Unsupported(f'{kind} {name}: invalid height or angle')
    radius_override = getattr(feature, 'bendRadiusOverride', None)
    if _overridden(radius_override):
        radius = units.cm_to_mm(param_value(getattr(radius_override, 'bendRadius', None), None) or 0.0)
        if getattr(radius_override, 'bendRadius', None) is None:
            raise Unsupported(f'{kind} {name}: the bend radius override value is unavailable')
    else:
        rule = _sheet_rule(feature)
        radius = _rule_mm(rule, 'bendRadius') if rule is not None else None
        if radius is None:
            raise Unsupported(f'{kind} {name}: the sheet metal rule bend radius is unavailable')
    if radius < 0:
        raise Unsupported(f'{kind} {name}: invalid bend radius')
    relief_override = getattr(feature, 'bendReliefOverride', None)
    if _overridden(relief_override):
        shape = int(getattr(relief_override, 'shape', -1))
    else:
        rule = _sheet_rule(feature)
        shape = int(getattr(rule, 'reliefShape', -1)) if rule is not None else -1
    partial = {_FLANGE_WIDTH_NAMES[width] for width in widths if width != _FLANGE_FULL}
    label = f"a {partial.pop() if len(partial) == 1 else 'partial'} width" if partial else None
    if label and meeting:
        raise Unsupported(f'{kind} {name}: {label} on flange edges that meet at a corner '
                          'is not supported yet')
    if label and shape not in (_RELIEF_TEAR, 0):
        raise Unsupported(f'{kind} {name}: {label} with bend relief '
                          f'{_RELIEF_NAMES.get(shape, "shape " + str(shape))} is not supported yet; '
                          'only Tear and Straight are')
    straight = None
    if label and shape == 0:
        straight = flange_options.straight_relief(f'{kind} {name}: {label} with bend relief Straight',
                                                  feature, relief_override, edges, shifted, ctx)
    if shape != _RELIEF_TEAR and not straight:
        # A relief is only cut where the sheet runs on past the bend's end. With the
        # flange on a full edge ending at free corners of the sheet there is none,
        # so the shape cannot change the body. Anything else is refused.
        for edge in edges:
            normal = _wall_normal(edge)
            if not all(_free_corner(edge, v, normal)
                       for v in (getattr(edge, 'startVertex', None), getattr(edge, 'endVertex', None))):
                raise Unsupported(f'{kind} {name}: bend relief {_RELIEF_NAMES.get(shape, "shape " + str(shape))} '
                                  'is not mapped where the sheet runs on past the bend')
    p = dict(type='edge', name=name, edges=points, height=height, angle=angle, radius=radius,
             position=position, height_from=datum, flip=bool(definition.isFlipped),
             bend_relief_shape='tear')
    entry = _native_item(tid, name, suppressed, 'sheet_flange', p)
    if straight:
        p['bend_relief_shape'] = 'rectangular'
        entry['relief_rule'] = straight['rule']
    if label or shifted:
        where = f'{kind} {name}: ' + (label or f'bend position {_FLANGE_POSITION_NAMES[number]}')
        entry['_width'] = dict(_flange_width_picks(where, feature, edges, radius), widths=widths,
                               label=label, straight=straight)
        if label:
            flange_options.orient(entry['_width'], ctx)
        if shifted:
            flange_options.place(f'{kind} {name}: bend position {_FLANGE_POSITION_NAMES[number]}', number,
                                 param_value(definition.angle), entry)
    if meeting:
        _fill_flange_corner(feature, definition, entry, radius)
    return entry


def _xyz_mm(point):
    return [units.cm_to_mm(getattr(point, axis)) for axis in ('x', 'y', 'z')]


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _sub(a, b):
    return [x - y for x, y in zip(a, b)]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _flange_width_picks(prefix, feature, edges, radius):
    """What flange_options.settle needs from the model as it stands before the flange."""
    rule = _sheet_rule(feature)
    thickness = _rule_mm(rule, 'thickness') if rule is not None else None
    if thickness is None or thickness <= 0:
        raise Unsupported(f'{prefix} is not supported yet without the sheet metal rule thickness')
    picks = []
    for edge in edges:
        start, end = _xyz_mm(edge.startVertex.geometry), _xyz_mm(edge.endVertex.geometry)
        # The wall face is the thin one at the edge; the other face is the sheet's plate face.
        wall = _wall_normal(edge)
        plate = face = None
        faces = items(getattr(edge, 'faces', None))
        if wall is not None:
            face = max(faces, key=lambda f: f.area)
            evaluator = getattr(face, 'evaluator', None)
            if evaluator is not None:
                ok, normal = evaluator.getNormalAtPoint(edge.pointOnEdge)
                plate = [normal.x, normal.y, normal.z] if ok else None
        # Whether the sheet ends with the edge, at its start and at its end.
        free = [_free_corner(edge, vertex, wall) for vertex in (edge.startVertex, edge.endVertex)]
        picks.append(dict(start=start, end=end, wall=wall, plate=plate, free=free, face=face))
    return dict(picks=picks, radius=radius, thickness=thickness)


def _fill_flange_corner(feature, definition, entry, radius):
    prefix = f"{type_name(feature)} {entry['name']}: two-bend corner "
    miter = getattr(definition, 'isMiteredCorners', None)
    if miter is not True:
        raise Unsupported(prefix + f'mitered corner setting {miter} is not supported')
    rule = _sheet_rule(feature)
    override = getattr(feature, 'twoBendCornerOverride', None)
    state = getattr(override, 'isOverridden', None)
    if state is None:
        raise Unsupported(prefix + 'override state is unavailable')
    owner = override if state else rule
    shape = getattr(owner, 'shape' if state else 'twoBendReliefShape', None)
    placement = getattr(owner, 'placement' if state else 'twoBendReliefPlacement', None)
    if shape not in (0, 1, 2, 3) or (shape in (1, 3) and state):
        label = {0: 'round', 1: 'square', 2: 'tear', 3: 'trim-to-bend',
                 4: 'linear weld', 5: 'arc weld', 6: 'laser weld'}.get(shape, 'unavailable')
        raise Unsupported(prefix + ('trim-to-bend corner relief is not mapped yet; ' if shape == 3 else '')
                          + f'relief shape {shape} ({label}) is not supported yet: '
                          'exact relief cut geometry has not been verified')
    # These are distinct Fusion enums: zero is No for rules, Tangent for overrides.
    placements = ({0: 'Tangent', 1: 'Intersection', 2: 'Vertex'} if state else
                  {0: 'No', 1: 'Intersection', 2: 'Tangent', 3: 'Vertex'})
    if placement != (1 if shape == 1 or (shape == 0 and not state) else 0) or (shape == 0 and state):
        label = placements.get(placement, 'unavailable')
        relief = {0: 'round', 1: 'square', 2: 'tear', 3: 'trim-to-bend'}[shape]
        source = ' as a corner override' if state and placement == 1 else ''
        raise Unsupported(prefix + f'{relief} relief placement {placement} ({label}){source} is not supported yet')
    if shape == 2:
        # SolidCraft's tear leaves the two bends with a different miter than Fusion's.
        raise Unsupported(prefix + 'tear relief shape 2 is not supported yet: '
                          "SolidCraft's bends at the corner differ from Fusion's")
    gap = _rule_mm(rule, 'gap')
    thickness = _rule_mm(rule, 'thickness')
    k = getattr(rule, 'kFactor', None)
    if shape == 3:
        # Notch size is T+R; SolidCraft applies the angle-dependent base trim.
        size = thickness + radius if thickness is not None else None
    else:
        size = _rule_mm(owner, 'size' if state else 'twoBendReliefSize')
    for label, value, positive in (('gap', gap, False), ('thickness', thickness, True),
                                   ('relief size', size, True)):
        if value is None or not math.isfinite(value) or (value <= 0 if positive else value < 0):
            raise Unsupported(prefix + f'{label} {value} is unavailable or invalid')
    if k is None or not math.isfinite(k) or not 0 <= k <= 1:
        raise Unsupported(prefix + f'K-factor {k} is missing or outside the accepted range')
    if entry['parameters'].get('position') not in ('inside', 'outside'):
        # Corner reliefs were measured with Inside and Start Edge bends only.
        position = _FLANGE_POSITION_NAMES[int(definition.bendPositionType)]
        raise Unsupported(prefix + f'a corner relief with bend position {position} is not supported yet')
    if shape in (0, 1):
        relief = 'round' if shape == 0 else 'square'
        if (entry['parameters'].get('position') != 'inside'
                or entry['parameters'].get('height_from') != 'outer'):
            raise Unsupported(prefix + f'{relief} relief requires Inside bends and Outer Faces height; not supported yet')
    if shape == 1 and size < thickness + radius:
        raise Unsupported(prefix + 'square relief smaller than the bend zone is not supported yet')
    # The round size is a diameter; nothing smaller than 2(T+R) has a Fusion measurement.
    if shape == 0 and size < 2 * (thickness + radius) - 1e-6:
        raise Unsupported(prefix + 'round relief size smaller than twice the thickness plus bend radius '
                          'is not supported yet')
    # The relief was worked out for the radius as it is now, so the radius can't change alone.
    entry['parameters'].update(corner_relief_shape={0: 'round', 1: 'rectangular', 2: 'tear', 3: 'notch'}[shape],
                               corner_relief=float(size), radius=formulas.unstated(radius))
    entry['relief_rule'] = dict(thickness=thickness, bend_radius=float(radius), k_factor=k,
                                unfold_method='k_factor', bend_relief_shape='tear', gap=gap)


# Timeline types with no mapping, and the reason named in the refusal.
SHEET_METAL_REFUSALS = {
    'BendFeature': 'a sheet metal bend between faces has no SolidCraft counterpart',
    'UnfoldFeature': 'unfold: the flattened shape is needed; it cannot be rebuilt from the available settings',
    'RefoldFeature': 'refold: the flattened shape is needed; it cannot be rebuilt from the available settings',
    'FlatPatternFeature': 'the flat pattern is computed from the folded sheet and is not exported as a separate step',
    'SheetMetalRuleFeature': 'a sheet metal rule edit (thickness, bend radius, K-factor) changes earlier steps and cannot be exported yet',
}


def refuse_sheet_metal(feature, tid, name, suppressed, ctx):
    kind = type_name(feature)
    raise Unsupported(f'{kind} {name}: ' + SHEET_METAL_REFUSALS.get(kind, 'sheet metal feature is not mapped'))


# HemFeatureDefinitionTypes
_HEM_NAMES = {1: 'flat hem', 2: 'open hem', 3: 'rolled hem', 4: 'teardrop hem', 5: 'rope hem', 6: 'double hem'}


def extract_sheet_hem(feature, tid, name, suppressed, ctx):
    """Convert Fusion's outer-apex dimension to the return leg's flat length."""
    prefix = f'HemFeature {name}: '
    try:
        kind = _HEM_NAMES.get(int(feature.definitionType), 'hem of an unknown kind')
    except (AttributeError, RuntimeError, TypeError, ValueError):
        kind = None
    if kind:
        raise Unsupported(prefix + f"{kind}: how its size and bend position map onto SolidCraft's hem "
                          "isn't proven yet, so it can't be exported")
    # A missing/failed API read is not a hem kind. In particular, length and
    # gap on the definition do not prove that this is a single hem.
    try:
        hem_type = getattr(feature, 'hemType', None)
    except Exception:
        hem_type = None
    if hem_type is None:
        raise Unsupported(prefix + 'Fusion does not give the hem type, so it cannot be exported')
    if str(hem_type) != 'single':
        raise Unsupported(prefix + f'hem type {hem_type} is not supported yet; only single hems are supported')
    if getattr(feature, 'isFullLength', None) is not True:
        raise Unsupported(prefix + 'the hem uses part of an edge, or Fusion does not give its width; only full-edge hems can be exported')
    definition = getattr(feature, 'definition', None)
    if definition is None:
        raise Unsupported(prefix + 'definition is unavailable')
    values = [param_value(getattr(definition, key, None), None) for key in ('length', 'gap')]
    if any(value is None for value in values):
        raise Unsupported(prefix + 'Fusion does not give the hem length or gap')
    length, gap = [units.cm_to_mm(value) for value in values]
    rule = _sheet_rule(feature)
    thickness = _rule_mm(rule, 'thickness') if rule is not None else None
    if (thickness is None or not all(math.isfinite(v) for v in (length, gap, thickness))
            or thickness <= 0 or gap < 0):
        raise Unsupported(prefix + 'invalid or unavailable sheet thickness or hem gap')
    length -= thickness + gap / 2
    if length <= 0:
        raise Unsupported(prefix + 'length is at or below the outer bend radius')
    flip = getattr(definition, 'isFlipped', None)
    if flip is None:
        raise Unsupported(prefix + 'Fusion does not say which way the hem is folded')
    edges = items(getattr(feature, 'edges', None))
    if not edges:
        raise Unsupported(prefix + 'Fusion does not give the selected hem edges')
    points = []
    for edge in edges:
        if type_name(edge) != 'BRepEdge' or getattr(edge, 'pointOnEdge', None) is None:
            raise Unsupported(prefix + 'the hem selection is not a model edge')
        geometry = getattr(edge, 'geometry', None)
        if type_name(geometry) != 'Line3D':
            raise Unsupported(prefix + 'the hem edge is curved, or Fusion does not give its shape; only straight edges can be exported')
        points.append(units.point3_mm(edge.pointOnEdge))
    return _native_item(tid, name, suppressed, 'sheet_hem',
                        dict(name=name, edges=points, length=length, gap=gap, flip=bool(flip)))


def _mesh_triangles(body):
    """A mesh body's points and the indices of its triangles. Fusion keeps triangles, quads, and
    polygons in lists of their own; the mesh it draws holds triangles only."""
    mesh = body.mesh
    if not (items(mesh.quadNodeIndices) or items(mesh.polygonNodeIndices)):
        return items(mesh.nodeCoordinates), list(mesh.triangleNodeIndices)
    shown = body.displayMesh
    return items(shown.nodeCoordinates), list(shown.nodeIndices)


def extract_meshes(component, ctx):
    """Keep each mesh independently addressable, including hidden meshes."""
    out = []
    for index, body in enumerate(items(getattr(component, "meshBodies", None))):
        try:
            vertices, indices = _mesh_triangles(body)
            if not vertices or not indices or len(indices) % 3:
                raise Unsupported("mesh has no complete triangles")
            lines = []
            for vertex in vertices:
                lines.append("v " + " ".join(str(v) for v in units.point3_mm(vertex)))
            for start in range(0, len(indices), 3):
                face = indices[start:start + 3]
                if any(i < 0 or i >= len(vertices) for i in face):
                    raise Unsupported("mesh triangle index is out of range")
                lines.append("f " + " ".join(str(i + 1) for i in face))
            out.append({"kind": "base_mesh", "name": str(body.name),
                        "id": f"mesh{index}", "body_name": str(body.name), "suppressed": False,
                        "visible": bool(getattr(body, "isLightBulbOn", True)),
                        "obj_text": "\n".join(lines) + "\n"})
        except Exception as exc:
            ctx.warn(f"{getattr(body, 'name', 'mesh')}: its mesh could not be read: {exc}; the mesh body is left out")
    return out


def refuse_primitive(feature, tid, name, suppressed, ctx):
    raise Unsupported(f"{type_name(feature)} {name}: the original primitive size and position cannot be read; the finished body does not show them")


def _primitive_operation(feature, ctx, name):
    """The operation of a primitive step, or None when its Fusion object has none. The caller then
    works it out from the bodies before and after the step (primitive_operation.py)."""
    try:
        feature.operation
    except AttributeError:
        return None
    except RuntimeError as exc:
        raise Unsupported(f"its operation can't be read: {exc}") from exc
    return _operation(feature, ctx, name)


def extract_box(feature, tid, name, suppressed, ctx):
    """Recover only an exact rectangular operand, never a boolean result's bounds."""
    if getattr(feature, "faces", None) is not None:
        return extract_primitive(feature, tid, name, suppressed, ctx)
    operation = _primitive_operation(feature, ctx, name)
    if operation not in ("new", None):
        raise Unsupported("box join/cut/intersect: Fusion does not give the original box position and dimensions")
    bodies = items(getattr(feature, "bodies", None))
    if len(bodies) != 1:
        raise Unsupported("box: one evaluated solid body is required")
    body = bodies[0]
    faces = items(getattr(body, "faces", None))
    edges = items(getattr(body, "edges", None))
    vertices = items(getattr(body, "vertices", None))
    if (len(faces) != 6 or len(edges) != 12 or len(vertices) != 8
            or any(type_name(f.geometry) != "Plane" for f in faces)
            or any(type_name(e.geometry) != "Line3D" for e in edges)):
        raise Unsupported("box: six planar faces, twelve straight edges, and eight corners unavailable")
    points = [units.point3_mm(v.geometry) for v in vertices]
    lo = [min(p[i] for p in points) for i in range(3)]
    hi = [max(p[i] for p in points) for i in range(3)]
    import itertools
    corners = list(itertools.product(*zip(lo, hi)))
    if any(b-a <= 1e-8 for a, b in zip(lo, hi)) or any(
            sum(all(abs(a-b) < 1e-7 for a, b in zip(p, c)) for p in points) != 1
            for c in corners):
        raise Unsupported("box: a rotated original box is not supported yet")
    w, d, h = [b-a for a, b in zip(lo, hi)]
    outline = [[0, 0], [w, 0], [w, d], [0, d]]
    lines = [dict(id=f"e{i}", start=a, end=b, construction=False)
             for i, (a, b) in enumerate(zip(outline, outline[1:]+outline[:1]))]
    sketch = dict(id=tid+"_profile", name=name+" profile", kind="sketch", suppressed=suppressed,
                  plane=dict(origin=lo, x_dir=[1, 0, 0], y_dir=[0, 1, 0]),
                  lines=lines, arcs=[], circles=[], points=[])
    result = dict(id=tid, name=name, kind="extrude", suppressed=suppressed,
                  sketch=sketch["id"], profiles=[dict(loops=[dict(outer=True, curves=[l["id"] for l in lines])])],
                  operation=operation, extent=dict(type="distance", distance_mm=h, direction="positive"),
                  taper_deg=0, start_offset_mm=0, body_name=_body_name(feature) if operation else None,
                  targets=[], _path_sketches=[sketch])
    if operation is None:
        # The size comes from the finished body, so it is the box's own only if the body is new.
        result["_operand"] = dict(shape="box", center=[(a + b) / 2 for a, b in zip(lo, hi)],
                                  axes=[[1, 0, 0], [0, 1, 0], [0, 0, 1]], sizes=[w, d, h], from_body=True)
    return result


def _primitive_unit(vector):
    values = units.vector3(vector)
    length = math.sqrt(_dot(values, values))
    if not math.isfinite(length) or length < 1e-9:
        raise Unsupported("primitive: invalid face direction")
    return [v / length for v in values]


def _primitive_frame(axis):
    seed = min(([1, 0, 0], [0, 1, 0], [0, 0, 1]), key=lambda v: abs(_dot(v, axis)))
    cross = _cross(seed, axis)
    length = math.sqrt(_dot(cross, cross))
    x = [v / length for v in cross]
    return x, _cross(axis, x)


def extract_primitive(feature, tid, name, suppressed, ctx):
    """Reconstruct only complete analytic operands from creation-time feature faces."""
    kind = type_name(feature)
    faces = items(getattr(feature, 'faces', None))
    if not faces:
        return refuse_primitive(feature, tid, name, suppressed, ctx)
    geometries = [f.geometry for f in faces]
    lines, arcs, circles = [], [], []
    height = None
    if kind == 'BoxFeature':
        if len(faces) != 6 or any(type_name(g) != 'Plane' for g in geometries):
            raise Unsupported('box: the original box must have six flat faces')
        groups = []
        for face in faces:
            plane = face.geometry
            normal = _primitive_unit(plane.normal)
            origin = units.point3_mm(plane.origin)
            group = next((g for g in groups if abs(abs(_dot(g['axis'], normal)) - 1) < 1e-7), None)
            if group is None:
                group = dict(axis=normal, planes=[])
                groups.append(group)
            group['planes'].append(_dot(origin, group['axis']))
        if len(groups) != 3 or any(len(g['planes']) != 2 for g in groups):
            raise Unsupported('box: opposite plane pairs required')
        x, y, z = [g['axis'] for g in groups]
        if any(abs(_dot(a, b)) > 1e-7 for a, b in ((x, y), (x, z), (y, z))):
            raise Unsupported('box: its face directions are not perpendicular')
        if _dot(_cross(x, y), z) < 0:
            z = [-v for v in z]
            groups[2]['planes'] = [-v for v in groups[2]['planes']]
        lows = [min(g['planes']) for g in groups]
        sizes = [max(g['planes']) - min(g['planes']) for g in groups]
        if any(not math.isfinite(v) or v <= 1e-7 for v in sizes):
            raise Unsupported('box: positive finite extents required')
        origin = [sum(v * axis[i] for v, axis in zip(lows, (x, y, z))) for i in range(3)]
        # Every trimmed face corner must belong to the reconstructed box.
        for face in faces:
            face_normal = _primitive_unit(face.geometry.normal)
            face_origin = units.point3_mm(face.geometry.origin)
            vertices = items(getattr(face, 'vertices', None))
            if len(vertices) != 4:
                raise Unsupported('box: four consistent corners per face required')
            if any(abs(_dot(_sub(units.point3_mm(v.geometry), face_origin), face_normal)) > 1e-6 for v in vertices):
                raise Unsupported('box: mismatching face plane and corners')
            local = [[_dot(_sub(units.point3_mm(v.geometry), origin), a) for a in (x, y, z)] for v in vertices]
            corners = {tuple(round(c / size) for c, size in zip(p, sizes)) for p in local}
            if len(corners) != 4 or any(min(abs(c), abs(c-size)) > 1e-6 for p in local for c, size in zip(p, sizes)):
                raise Unsupported('box: mismatching face corners')
        w, d, height = sizes
        operand = dict(shape='box', axes=[x, y, z], sizes=sizes, center=[
            o + sum(size / 2 * axis[i] for size, axis in zip(sizes, (x, y, z))) for i, o in enumerate(origin)])
        outline = [[0, 0], [w, 0], [w, d], [0, d]]
        lines = [dict(id=f'e{i}', start=a, end=b, construction=False)
                 for i, (a, b) in enumerate(zip(outline, [outline[1], outline[2], outline[3], outline[0]]))]
    elif kind == 'CylinderFeature':
        cylinders = [g for g in geometries if type_name(g) == 'Cylinder']
        planes = [g for g in geometries if type_name(g) == 'Plane']
        if len(cylinders) != 1 or len(planes) != 2 or len(faces) != 3:
            raise Unsupported('cylinder: cylindrical face and two end planes required')
        cylinder, = cylinders
        z = _primitive_unit(cylinder.axis)
        center = units.point3_mm(cylinder.origin)
        if any(abs(abs(_dot(_primitive_unit(p.normal), z)) - 1) > 1e-7 for p in planes):
            raise Unsupported('cylinder: end planes do not match axis')
        ends = [_dot(_sub(units.point3_mm(p.origin), center), z) for p in planes]
        height = max(ends) - min(ends)
        origin = [a + min(ends)*b for a, b in zip(center, z)]
        x, y = _primitive_frame(z)
        radius = units.cm_to_mm(cylinder.radius)
        operand = dict(shape='cylinder', axis=z, radius=radius, height=height,
                       center=[o + height / 2 * v for o, v in zip(origin, z)])
        circles = [dict(id='c0', center=[0, 0], radius_mm=radius, construction=False)]
    elif kind in ('SphereFeature', 'TorusFeature'):
        expected = 'Sphere' if kind == 'SphereFeature' else 'Torus'
        if len(geometries) != 1 or type_name(geometries[0]) != expected:
            raise Unsupported('primitive: complete analytic surface required')
        surface, = geometries
        origin = units.point3_mm(surface.origin)
        y = _primitive_unit(surface.axis) if expected == 'Torus' else [0, 0, 1]
        x, unused = _primitive_frame(y)
        if expected == 'Sphere':
            radius = units.cm_to_mm(surface.radius)
            operand = dict(shape='sphere', center=origin, radius=radius)
            arcs = [dict(id='a0', center=[0, 0], start=[0, -radius], end=[0, radius], radius_mm=radius, sweep_deg=180, construction=False)]
            lines = [dict(id='e0', start=[0, radius], end=[0, -radius], construction=False)]
        else:
            radius = units.cm_to_mm(surface.minorRadius)
            major = units.cm_to_mm(surface.majorRadius)
            if not math.isfinite(major) or major <= radius:
                raise Unsupported('torus: ring radii required')
            operand = dict(shape='torus', center=origin, axis=y, radius=radius, major=major)
            circles = [dict(id='c0', center=[major, 0], radius_mm=radius, construction=False)]
    else:
        return refuse_primitive(feature, tid, name, suppressed, ctx)
    if height is not None and (not math.isfinite(height) or height <= 1e-7):
        raise Unsupported('primitive: positive finite height required')
    if kind != 'BoxFeature' and (not math.isfinite(radius) or radius <= 1e-7):
        raise Unsupported('primitive: positive finite radius required')
    if not all(math.isfinite(v) for v in origin):
        raise Unsupported('primitive: finite placement required')
    curves = [c['id'] for c in lines + arcs + circles]
    sketch = dict(id=tid+'_profile', name=name+' profile', kind='sketch', suppressed=suppressed,
                  plane=dict(origin=origin, x_dir=x, y_dir=y), lines=lines, arcs=arcs, circles=circles, points=[])
    operation = _primitive_operation(feature, ctx, name)
    result = dict(id=tid, name=name, suppressed=suppressed, sketch=sketch['id'],
                  profiles=[dict(loops=[dict(outer=True, curves=curves)])], operation=operation,
                  body_name=_body_name(feature) if operation else None, _path_sketches=[sketch])
    if operation is None:
        result['_operand'] = operand
    if height is not None:
        result.update(kind='extrude', extent=dict(type='distance', distance_mm=height, direction='positive'), taper_deg=0, start_offset_mm=0, targets=[])
    else:
        lines.append(dict(id='axis', start=[0, 0], end=[0, 1], construction=True))
        result.update(kind='revolve', angle_deg=360, axis=dict(type='sketch_line', entity='axis'))
    return result
