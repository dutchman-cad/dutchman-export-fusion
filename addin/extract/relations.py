"""Reads what holds a sketch together: its constraints, dimensions, and fixed curves.

Each becomes a relation between exported curves and points, stated by ids such as `l1`, `l1.start`,
`c2.center`, `p3`, or `origin`. The emitter decides which of them SolidCraft can take without moving
anything. A relation that can't be stated completely is counted and named, never stated in part.
"""

import math

from . import units
from .common import items, native, token, type_name

# How near two exported places have to be to be one place, in mm: SolidCraft's CONNECT_TOL.
SAME_MM = 1e-6
# How far a pair of offset curves may miss the offset's distance, in mm: a corner's width.
PAIR_MM = 1e-4

# Constraint type -> (relation, the members that name what it holds).
_CONSTRAINTS = {
    "HorizontalConstraint": ("horizontal", ("line",)),
    "VerticalConstraint": ("vertical", ("line",)),
    "HorizontalPointsConstraint": ("horizontal", ("pointOne", "pointTwo")),
    "VerticalPointsConstraint": ("vertical", ("pointOne", "pointTwo")),
    "ParallelConstraint": ("parallel", ("lineOne", "lineTwo")),
    "PerpendicularConstraint": ("perpendicular", ("lineOne", "lineTwo")),
    "CollinearConstraint": ("collinear", ("lineOne", "lineTwo")),
    "CoincidentConstraint": ("coincident", ("point", "entity")),
    "ConcentricConstraint": ("concentric", ("entityOne", "entityTwo")),
    "EqualConstraint": ("equal", ("curveOne", "curveTwo")),
    "MidPointConstraint": ("midpoint", ("point", "midPointCurve")),
    "TangentConstraint": ("tangent", ("curveOne", "curveTwo")),
    "SmoothConstraint": ("curvature", ("curveOne", "curveTwo")),
    "SymmetryConstraint": ("symmetry", ("entityOne", "entityTwo", "symmetryLine")),
}
# Dimension type -> (relation, members).
_DIMENSIONS = {
    "SketchLinearDimension": ("distance", ("entityOne", "entityTwo")),
    "SketchOffsetDimension": ("distance", ("line", "entityTwo")),
    "SketchAngularDimension": ("angle", ("lineOne", "lineTwo")),
    "SketchRadialDimension": ("radius", ("entity",)),
    "SketchDiameterDimension": ("diameter", ("entity",)),
    "SketchEllipseMajorRadiusDimension": ("major_radius", ("ellipse",)),
    "SketchEllipseMinorRadiusDimension": ("minor_radius", ("ellipse",)),
    "SketchConcentricCircleDimension": ("distance", ("circleOne", "circleTwo")),
    "SketchLinearDiameterDimension": ("linear_diameter", ("line", "entityTwo")),
}
_ORIENTATIONS = {0: "aligned", 1: "horizontal", 2: "vertical"}


class _Lost(Exception):
    """A relation that can't be stated; its text says why, in a few words."""


def flag(entity, name, failed=None):
    """Whether Fusion says yes to a property. One that it doesn't offer or refuses counts as no."""
    try:
        return getattr(entity, name, False) is True
    except Exception as why:
        if failed:
            failed(f"{name}: {why}")
        return False


class Places:
    """The exported id of each sketch curve and sketch point, and where the points are."""

    def __init__(self, failed=None):
        self.failed = failed
        self.ids = {}      # entity token -> id
        self.entities = []  # (entity, id)
        self.at = {"origin": [0.0, 0.0]}
        self.rows = {}     # curve id -> its row
        self.shared = []   # (id, id) of places that one sketch point holds together
        self.fixed = []    # (id, "fixed" or "projected")

    def curve(self, entity, row, points=()):
        """Register a curve and its (sketch point, name, place) ends and center."""
        eid = row["id"]
        self.rows[eid] = row
        self._keep(entity, eid)
        held = self._held(entity)
        if held:
            self.fixed.append((eid, held))
        for point, name, at in points:
            if point is not None:
                self.point(point, f"{eid}.{name}", at, count_fixed=not held)

    def point(self, entity, ref, at, count_fixed=True):
        self.at[ref] = list(at)
        first = self.ids.get(token(native(entity)))
        if first is not None:
            if first != ref:
                self.shared.append((first, ref))
            return
        self._keep(entity, ref)
        held = count_fixed and self._held(entity)
        if held:
            self.fixed.append((ref, held))

    def origin(self, entity):
        """The sketch point that Fusion makes on the origin. SolidCraft has one there too."""
        entity = native(entity)
        self.ids.setdefault(token(entity), "origin")
        self.entities.append((entity, "origin"))

    def _keep(self, entity, ref):
        entity = native(entity)
        self.ids.setdefault(token(entity), ref)
        self.entities.append((entity, ref))

    def _held(self, entity):
        if flag(entity, "isReference", self.failed):
            return "projected"
        if flag(entity, "isFixed", self.failed) or type_name(entity) == "SketchFixedSpline":
            return "fixed"
        return None

    def find(self, entity):
        """The id of a sketch curve or point, or None. A point that has no id of its own is found by
        its place: the exporter writes only one of the points that lie on each other."""
        entity = native(entity)
        found = self.ids.get(token(entity))
        if found is not None:
            return found
        kind = type_name(entity)
        for known, ref in self.entities:
            if type_name(known) == kind and known == entity:
                return ref
        if kind == "SketchPoint":
            geometry = entity.geometry
            if abs(getattr(geometry, "z", 0.0)) > 1e-7:
                return None
            place = units.point2_mm(geometry)
            return next((ref for ref, at in self.at.items() if math.dist(at, place) <= SAME_MM), None)
        return None


def _kind(eid, places):
    """line, round, ellipse, spline, or point."""
    row = places.rows.get(eid)
    if row is None:
        return "point"
    if "radius_mm" in row:
        return "round"
    if "ellipse" in row:
        return "ellipse"
    return "spline" if "knots" in row else "line"


def _members(entity, names, places):
    refs = []
    for name in names:
        member = getattr(entity, name, None)
        if member is None:
            raise _Lost("Fusion doesn't say what it holds")
        ref = places.find(member)
        if ref is None:
            raise _Lost("it holds something that isn't in the exported sketch")
        refs.append(ref)
    return refs


def _mirrored(a, b, line, places):
    """The point pairs that mirror two lines or arcs. SolidCraft pairs the ends of curves in the
    order they are drawn in, so each pair is stated by its place."""
    row = places.rows[line]
    (ox, oy), (ex, ey) = row["start"], row["end"]
    length = math.hypot(ex - ox, ey - oy)
    if length <= PAIR_MM:
        raise _Lost("its symmetry line has no length")
    ux, uy = (ex - ox) / length, (ey - oy) / length

    def image(point):
        dx, dy = point[0] - ox, point[1] - oy
        along = 2 * (dx * ux + dy * uy)
        return [ox + along * ux - dx, oy + along * uy - dy]

    first, second = image(places.at[a + ".start"]), image(places.at[a + ".end"])
    for ends in ((".start", ".end"), (".end", ".start")):
        if (math.dist(first, places.at[b + ends[0]]) <= PAIR_MM
                and math.dist(second, places.at[b + ends[1]]) <= PAIR_MM):
            return [(a + ".start", b + ends[0]), (a + ".end", b + ends[1])]
    return None


def _symmetry(refs, places):
    a, b, line = refs
    kinds = {_kind(a, places), _kind(b, places)}
    if _kind(line, places) != "line" or len(kinds) != 1:
        raise _Lost("SolidCraft has no symmetry of two different things")
    kind = kinds.pop()
    if kind == "point":
        return [{"type": "symmetry", "refs": refs}]
    if kind == "line":
        pairs = _mirrored(a, b, line, places)
        if pairs is None:
            # The lines are mirrored, but not where they end.
            return [{"type": "symmetry", "refs": refs}]
        return [{"type": "symmetry", "refs": [p, q, line], "part": bool(i)} for i, (p, q) in enumerate(pairs)]
    if kind == "round":
        return [{"type": "symmetry", "refs": refs}]
    raise _Lost("SolidCraft has no symmetry of splines or ellipses")


def _constraint(entity, places):
    """The relations of one constraint."""
    name = type_name(entity)
    if name == "PolygonConstraint":
        lines = [places.find(line) for line in items(entity.lines)]
        if len(lines) < 3 or None in lines or any(_kind(line, places) != "line" for line in lines):
            raise _Lost("a side of the polygon isn't in the exported sketch")
        return [{"type": "polygon", "refs": lines}]
    if name in ("CircularPatternConstraint", "RectangularPatternConstraint"):
        return _pattern(entity, places, name.startswith("Rect"))
    if name not in _CONSTRAINTS:
        raise _Lost("the exporter has nothing in SolidCraft for it")
    kind, names = _CONSTRAINTS[name]
    refs = _members(entity, names, places)
    if len(set(refs)) < len(refs):
        # Two points that are one in the export already lie on each other.
        return []
    if kind == "symmetry":
        return _symmetry(refs, places)
    return [{"type": kind, "refs": refs}]


def _pattern(entity, places, straight):
    """A pattern's copies are as large as what they repeat, and copied straight they are parallel to
    it. Its spacing has no form in SolidCraft for curves that are drawn already."""
    def listed(*names):
        for name in names:
            found = items(getattr(entity, name, None))
            if found:
                return [places.find(e) for e in found]
        raise _Lost("Fusion doesn't list what it repeats")

    seeds, copies = listed("inputEntities", "entities"), listed("createdEntities")
    if None in seeds or None in copies:
        raise _Lost("it repeats something that isn't in the exported sketch")
    rows = []
    for copy in copies:
        kind = _kind(copy, places)
        if kind not in ("line", "round"):
            continue
        same = [seed for seed in seeds if _kind(seed, places) == kind
                and abs(_size(seed, places) - _size(copy, places)) <= PAIR_MM]
        if len(same) != 1:
            continue
        rows.append({"type": "equal", "refs": [same[0], copy]})
        if straight and kind == "line":
            rows.append({"type": "parallel", "refs": [same[0], copy]})
    for row in rows:
        row["part"] = True
    raise _Partly("only the sizes of its copies are held, not their spacing", rows)


class _Partly(_Lost):
    """A relation of which `rows` can be stated and the rest is lost."""

    def __init__(self, why, rows):
        super().__init__(why)
        self.rows = rows


def _size(eid, places):
    row = places.rows[eid]
    return row["radius_mm"] if "radius_mm" in row else math.dist(row["start"], row["end"])


def _line_gap(child, parent):
    (ax, ay), (bx, by) = parent["start"], parent["end"]
    length = math.hypot(bx - ax, by - ay)
    if length <= PAIR_MM:
        return None
    gaps = [((x - ax) * (by - ay) - (y - ay) * (bx - ax)) / length for x, y in (child["start"], child["end"])]
    return abs(gaps[0]) if abs(gaps[0] - gaps[1]) <= PAIR_MM else None


def _offset(entity, dimension, places):
    """An offset as SolidCraft can hold it between curves that are drawn already: each curve beside
    the one it came from, parallel or with one center, at one distance."""
    parents = [places.find(e) for e in items(entity.parentCurves)]
    children = [places.find(e) for e in items(entity.childCurves)]
    if None in parents or None in children:
        raise _Lost("one of its curves isn't in the exported sketch")
    if not parents or len(parents) != len(children):
        raise _Lost("its curves don't pair up one by one")
    pairs, gaps, bent = [], [], 0
    for parent, child in zip(parents, children):
        kind = _kind(parent, places)
        if kind != _kind(child, places):
            raise _Lost("its curves don't pair up one by one")
        one, two = places.rows[parent], places.rows[child]
        if kind == "line":
            gap = _line_gap(two, one)
        elif kind == "round":
            near = math.dist(one["center"], two["center"]) <= PAIR_MM
            gap = abs(one["radius_mm"] - two["radius_mm"]) if near else None
        else:
            bent += 1
            continue
        if gap is None:
            raise _Lost("its curves don't pair up one by one")
        pairs.append((kind, parent, child))
        gaps.append(gap)
    if not gaps or max(gaps) - min(gaps) > PAIR_MM or gaps[0] <= PAIR_MM:
        raise _Lost("its curves don't pair up at one distance")
    value = _value(dimension, "distance") if dimension is not None else {}
    if value and abs(abs(value["value"]) - gaps[0]) > PAIR_MM:
        raise _Lost("its distance isn't the one between its curves")
    if value and value["value"] < 0:
        # The formula gives the distance to the other side.
        value = dict({"driven": True} if value.get("driven") else {}, value=-value["value"])
    rows = []
    for kind, parent, child in pairs:
        rows.append({"type": "parallel" if kind == "line" else "concentric", "refs": [parent, child],
                     "part": bool(rows)})
    if value:
        # Straight sides first: they decide where the arcs between them end.
        for kind, parent, child in sorted(pairs, key=lambda pair: pair[0] != "line"):
            refs = [child + ".start", parent] if kind == "line" else [parent, child]
            rows.append({"type": "distance", "refs": refs, **value, "part": rows[-1]["type"] == "distance"})
    if bent:
        raise _Partly("SolidCraft has no offset between splines that are drawn already", rows)
    return rows


def _value(entity, kind):
    param = getattr(entity, "parameter", None)
    if param is None:
        raise _Lost("Fusion gives no value for it")
    raw = float(param.value)
    if not math.isfinite(raw):
        raise _Lost("Fusion gives no value for it")
    row = {"value": units.rad_to_deg(raw) if kind == "angle" else units.cm_to_mm(raw)}
    expression, name = getattr(param, "expression", None), getattr(param, "name", None)
    if expression:
        row["expression"] = str(expression)
    if name:
        row["parameter"] = str(name)
    driving = getattr(entity, "isDriving", True)
    if driving is False:
        row["driven"] = True
    return row


def _dimension(entity, places):
    name = type_name(entity)
    if name == "SketchOffsetCurvesDimension":
        constraint = _of_offset(entity)
        if constraint is None:
            raise _Lost("Fusion doesn't say which offset it measures")
        return _offset(constraint, entity, places)
    if name not in _DIMENSIONS:
        raise _Lost("the exporter has nothing in SolidCraft for it")
    kind, names = _DIMENSIONS[name]
    refs = _members(entity, names, places)
    kinds = [_kind(ref, places) for ref in refs]
    if name == "SketchLinearDimension" and kinds[0] == "line" and refs[0] == refs[1]:
        refs, kinds = [refs[0] + ".start", refs[0] + ".end"], ["point", "point"]
    elif kind in ("distance", "linear_diameter") and "line" in kinds:
        # From a point to a line. Of two lines, SolidCraft would measure the angle if they weren't
        # quite parallel, so the second one goes by an end.
        if kinds[0] == "line":
            refs, kinds = refs[::-1], kinds[::-1]
        if kinds[0] == "line":
            refs, kinds = [refs[0] + ".start", refs[1]], ["point", "line"]
    row = {"type": kind, "refs": refs, **_value(entity, kind)}
    if name == "SketchLinearDimension":
        orientation = _ORIENTATIONS.get(getattr(entity, "orientation", None))
        if orientation:
            row["orientation"] = orientation
    return [row]


def _of_offset(dimension):
    """The offset constraint that a dimension sets the distance of, or None."""
    return getattr(dimension, "offsetConstraint", None) if type_name(dimension) == "SketchOffsetCurvesDimension" else None


def _spoken(name):
    """`SketchOffsetCurvesDimension` as "offset curves dimension"."""
    name = name[len("Sketch"):] if name.startswith("Sketch") else name
    return "".join(" " + c.lower() if c.isupper() else c for c in name).strip() or "constraint"


def read(sketch, name, places, ctx):
    """The relations of a sketch, in the order Fusion lists them. Counts what can't be stated."""
    rows, lost = [], {}
    for first, ref in places.shared:
        # Lines and arcs that end on one point do so in SolidCraft too. It ties no other place.
        rows.append({"type": "coincident", "refs": [first, ref], "part": True})
    for ref, why in places.fixed:
        rows.append({"type": "fix", "refs": [ref], "why": why})
    projected = sum(why == "projected" for _ref, why in places.fixed)
    if projected:
        ctx.warn(f"Info: sketch {name}: fixed at their place, without a link to what they come "
                 f"from: {projected} projected, included, or intersected curves and points")
    dimensions = items(getattr(sketch, "sketchDimensions", None))
    sizes = {}
    for dimension in dimensions:
        try:
            of = _of_offset(dimension)
            if of is not None:
                sizes[token(native(of))] = dimension
        except Exception:
            pass  # Said below, where the dimension itself is read.

    def take(entity, reader):
        try:
            rows.extend(reader())
        except _Partly as part:
            rows.extend(part.rows)
            _count(lost, entity, str(part))
        except _Lost as why:
            _count(lost, entity, str(why))
        except Exception as why:  # Fusion raises for a member it can't give.
            _count(lost, entity, f"Fusion couldn't read it: {why}")

    used = set()

    def constraint_rows(constraint):
        if type_name(constraint) == "OffsetConstraint":
            size = sizes.get(token(constraint))
            if size is not None:
                used.add(token(size))
            return _offset(constraint, size, places)
        return _constraint(constraint, places)

    for constraint in items(getattr(sketch, "geometricConstraints", None)):
        take(constraint, lambda c=constraint: constraint_rows(c))
    for dimension in dimensions:
        take(dimension, lambda d=dimension: [] if token(d) in used else _dimension(d, places))
    for row in rows:
        if not row.get("part", True):
            del row["part"]
    for (what, why), count in lost.items():
        ctx.warn(f"Info: sketch {name}: {count} {what}{'' if count == 1 else 's'} can't be carried over, "
                 f"and the curves stay where they are: {why}")
    return rows


def _count(lost, entity, why):
    try:
        name = _spoken(type_name(entity))
    except Exception as error:
        name, why = "relation", f"{why}; {error}"
    key = (name, why)
    lost[key] = lost.get(key, 0) + 1


def _points(row):
    """The points of an exported sketch that a relation can name, with their places."""
    for kind, names in (("lines", ("start", "end")), ("arcs", ("start", "end", "center")), ("circles", ("center",))):
        for curve in row.get(kind, []):
            for name in names:
                yield f"{curve['id']}.{name}", curve[name]
    for point in row.get("points", []):
        yield point["id"], point["position"]


def leave_out(sketch, eid, line):
    """Take a line that isn't exported out of the sketch's relations. A point of it that another
    curve has too goes by that curve; what still needs the line goes with it."""
    if "relations" not in sketch:
        return
    stands_in = {}
    for end in ("start", "end"):
        found = next((ref for ref, at in _points(sketch) if math.dist(at, line[end]) <= SAME_MM), None)
        if found:
            stands_in[f"{eid}.{end}"] = found
    kept = []
    for row in sketch["relations"]:
        refs = [stands_in.get(ref, ref) for ref in row["refs"]]
        if all(ref.split(".")[0] != eid for ref in refs) and len(set(refs)) == len(refs):
            kept.append(dict(row, refs=refs))
    sketch["relations"] = kept
    if not kept:
        del sketch["relations"]
