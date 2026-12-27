"""An emboss on a round wall, on several faces, or moved and turned on its face.

SolidCraft lays the sketch straight onto a flat face. It rolls it onto a cylinder: the sketch touches
the wall in one line, lengths across that line become lengths of arc on the wall, and lengths along
the axis stay. The depth is measured along the radius. That is exact only for a sketch whose plane
touches the wall, so another one is written as a copy that does.

Which rule Fusion follows isn't assumed. The faces that the step raised or sank are laid flat by
SolidCraft's rule and compared with the sketch: their area, every corner, and a point on every edge
have to fit one shift and one turn of the sketch, and the volume has to change by just as much. The
copy of the sketch gets that shift and turn. Lengths here are in mm.
"""

import math

from . import formulas, geometry, units
from .common import items, param_value, type_name
from .features import (Unsupported, _native_item, _profile_refs, _required, _split_steps, _sub, inner_point)
from .sketch import copied_row
from .text import (_GAUSS, _integrals, _loop_integrals, _loops, _numbered, _on_curve, _pieces, _placed_curves,
                   inner_spots, text_profiles)

_AREA = 1e-4     # share by which an area may differ, as for an emboss on one flat face
_VOLUME = 1e-3   # share of the change of the volume
_PLACE = 1e-3    # mm, the accuracy of a centroid
_SURFACE = 1e-4  # mm by which a face may lie off the surface it has to be on
_TOUCH = 1e-7    # mm, within which SolidCraft takes a plane to touch a wall


def _along(point, *terms):
    """The point moved by each length along its direction."""
    return [p + sum(length * way[i] for length, way in terms) for i, p in enumerate(point)]


def _turned(point, turn):
    c, s = math.cos(turn), math.sin(turn)
    return [c * point[0] - s * point[1], s * point[0] + c * point[1]]


def _chained(curves, outer, what):
    """One loop of a region: whether it is the outer one, its curves in order, and its polygon."""
    known = {curve["id"]: (kind, curve) for kind, curve in curves}
    found = _loops(curves, what)
    if len(found) != 1:
        raise Unsupported(f"{what} has a loop that isn't one closed chain")
    ids, polygon = found[0]
    return outer, [known[i] for i in ids], polygon


def _profile_regions(profiles):
    """The loops of each sketch profile, from the pieces of curves that Fusion states for it."""
    regions, what = [], "a sketch profile"
    for profile in profiles:
        loops = []
        for loop in items(profile.profileLoops):
            try:
                pieces = [piece.geometry for piece in items(loop.profileCurves)]
                curves = _placed_curves(pieces, units.point3_mm, units.vector3, what)
            except (AttributeError, RuntimeError, TypeError, ValueError):
                raise Unsupported(f"{what}: Fusion couldn't give the curves of its outline") from None
            if not curves:
                raise Unsupported(f"{what}: its outline leaves the sketch plane")
            loops.append(_chained(_numbered(curves), bool(loop.isOuter), what))
        regions.append(sorted(loops, key=lambda loop: not loop[0]))
    return regions


def _text_regions(outlines, refs):
    known = {curve["id"]: (kind, curve) for kind in ("lines", "arcs", "circles", "splines")
             for curve in outlines.get(kind, [])}
    return [sorted((_chained([known[i] for i in loop["curves"]], loop["outer"], "a text outline")
                    for loop in ref["loops"]), key=lambda loop: not loop[0]) for ref in refs]


def _measure(regions, wave=None):
    """[area, both first moments] of the regions together. With `wave`, a vector k in the sketch,
    also the integral of cos(k p) and sin(k p) over them, by the divergence theorem."""
    def of(kind, curve):
        total = _integrals(kind, curve)
        if wave:
            turns = 0j
            for low, high, at in _pieces(kind, curve):
                half = (high - low) / 8
                for middle in (low + half * n for n in (1, 3, 5, 7)):
                    for node, weight in _GAUSS:
                        x, y, dx, dy = at(middle + half * node)
                        phase = wave[0] * x + wave[1] * y
                        turns += half * weight * complex(math.cos(phase), math.sin(phase)) * (wave[0] * dy - wave[1] * dx)
            turns *= -1j / (wave[0] ** 2 + wave[1] ** 2)
            total += [turns.real, turns.imag]
        return total

    total = [0.0] * (5 if wave else 3)
    for loops in regions:
        for outer, chain, _polygon in loops:
            total = [t + (v if outer else -v) for t, v in zip(total, _loop_integrals(chain, of))]
    if not total[0] > 0:
        raise Unsupported("its profiles have no area")
    return total


class _Sketch:
    """The plane of the exported sketch."""

    def __init__(self, plane):
        self.origin, self.x, self.y = plane["origin"], plane["x_dir"], plane["y_dir"]
        self.normal = geometry.normalize(geometry.cross(self.x, self.y))

    def flat(self, point):
        away = _sub(point, self.origin)
        return [geometry.dot(away, self.x), geometry.dot(away, self.y)]


class _Flat:
    """A flat face, onto which the sketch goes straight along the normal."""

    around = None

    def __init__(self, face, out, at):
        self.out, self.height = out, geometry.dot(out, at)

    def same(self, other):
        return (isinstance(other, _Flat) and geometry.close(self.out, other.out, 1e-7)
                and abs(self.height - other.height) <= _SURFACE)

    def takes(self, sketch):
        if abs(abs(geometry.dot(sketch.normal, self.out)) - 1) > 1e-9:
            raise Unsupported("its sketch is not parallel to the face")
        self.sketch = sketch
        return [self]

    def raised(self, face, out, at, depth):
        return (type_name(face.geometry) == "Plane" and geometry.close(out, self.out, 1e-7)
                and abs(geometry.dot(at, self.out) - self.height - depth) <= _SURFACE)

    def grown(self, depth):
        """How much larger the raised face is than the sketch, and the volume over each mm2 of it."""
        return 1.0, depth

    def lay(self, point):
        return self.sketch.flat(point)

    def spot(self, point):
        """Where a point of the sketch lands."""
        at = _along(self.sketch.origin, (point[0], self.sketch.x), (point[1], self.sketch.y))
        return _along(at, (self.height - geometry.dot(at, self.out), self.out))

    def shift(self, regions, turn, faces, depth):
        """The shift that puts the turned sketch where the faces are, from their centers."""
        area, *moment = _measure(regions)
        total = sum(face["area"] for face in faces)
        center = self.sketch.flat([sum(face["area"] * face["center"][i] for face in faces) / total for i in range(3)])
        return [a - b for a, b in zip(center, _turned([m / area for m in moment], turn))]

    def plane(self, regions, turn, shift):
        """The plane of a copy of the sketch that is moved so, or None when it needs none."""
        s = self.sketch
        if not turn and shift == [0, 0]:
            return None
        ways = [_turned([1, 0], turn), _turned([0, 1], turn)]
        return dict(origin=_along(s.origin, (shift[0], s.x), (shift[1], s.y)),
                    **{key: _along([0, 0, 0], (way[0], s.x), (way[1], s.y))
                       for key, way in zip(("x_dir", "y_dir"), ways)})


class _Round:
    """The wall of a cylinder, outside or in a bore, onto which the sketch is rolled."""

    def __init__(self, face, out, at):
        wall = face.geometry
        self.at, self.axis = units.point3_mm(wall.origin), geometry.normalize(units.vector3(wall.axis))
        self.radius = units.cm_to_mm(wall.radius)
        away = _sub(at, self.at)
        self.outside = geometry.dot(out, _along(away, (-geometry.dot(away, self.axis), self.axis))) > 0

    def _coaxial(self, other):
        away = _sub(other.at, self.at)
        off = _along(away, (-geometry.dot(away, self.axis), self.axis))
        return (abs(abs(geometry.dot(self.axis, other.axis)) - 1) <= 1e-9
                and math.hypot(*off) <= _SURFACE and self.outside == other.outside)

    def same(self, other):
        return isinstance(other, _Round) and self._coaxial(other) and abs(self.radius - other.radius) <= _SURFACE

    def takes(self, sketch):
        """The wall as seen from the line that the sketch touches. In a bore that can be either side."""
        if abs(geometry.dot(sketch.normal, self.axis)) > 1e-8:
            raise Unsupported("its sketch plane isn't parallel to the axis of the cylinder")
        side = geometry.dot(_sub(sketch.origin, self.at), sketch.normal)
        signs = (1,) if self.outside else (1, -1) if abs(side) <= _SURFACE else (1 if side > 0 else -1,)
        return [_Unrolled(self, sketch, sign) for sign in signs]


class _Unrolled:
    def __init__(self, wall, sketch, sign):
        self.wall, self.sketch, self.radius = wall, sketch, wall.radius
        self.radial = [sign * v for v in sketch.normal]
        self.tangent = geometry.cross(wall.axis, self.radial)
        # Both directions of the wall, and where the sketch's origin lies along them.
        self.across, self.up = ([geometry.dot(way, sketch.x), geometry.dot(way, sketch.y)]
                                for way in (self.tangent, wall.axis))
        away = _sub(sketch.origin, wall.at)
        self.start, self.base = geometry.dot(away, self.tangent), geometry.dot(away, wall.axis)
        self.around = 2 * math.pi * self.radius

    def _reach(self, depth):
        reach = self.radius + (depth if self.wall.outside else -depth)
        if not reach > 0:
            raise Unsupported("its depth reaches the axis of the cylinder")
        return reach

    def raised(self, face, out, at, depth):
        if type_name(face.geometry) != "Cylinder":
            return False
        other = _Round(face, out, at)
        return self.wall._coaxial(other) and abs(other.radius - self._reach(depth)) <= _SURFACE

    def grown(self, depth):
        reach = self._reach(depth)
        change = (reach ** 2 - self.radius ** 2) / (2 * self.radius)
        return reach / self.radius, change if self.wall.outside else -change

    def lay(self, point):
        away = _sub(point, self.wall.at)
        turn = math.atan2(geometry.dot(away, self.tangent), geometry.dot(away, self.radial))
        across, up = self.radius * turn - self.start, geometry.dot(away, self.wall.axis) - self.base
        return [across * a + up * b for a, b in zip(self.across, self.up)]

    def spot(self, point):
        turn = (self.start + geometry.dot(point, self.across)) / self.radius
        return _along(self.wall.at, (self.base + geometry.dot(point, self.up), self.wall.axis),
                      (self.radius * math.cos(turn), self.radial), (self.radius * math.sin(turn), self.tangent))

    def shift(self, regions, turn, faces, depth):
        """The center of a bent face lies off the wall. Its height is that of the flat outline, and
        its direction from the axis is the mean of the directions, which the sketch gives as well."""
        reach = self._reach(depth)
        area, mx, my, cos, sin = _measure(regions, [v / self.radius for v in _turned(self.across, -turn)])
        drawn = complex(cos, sin)
        if abs(drawn) < 1e-3 * area:
            raise Unsupported("its profiles go so far around the cylinder that their center doesn't show where they are")
        total, seen, height = 0.0, 0j, 0.0
        for face in faces:
            away = _sub(face["center"], self.wall.at)
            total += face["area"]
            seen += face["area"] * complex(geometry.dot(away, self.radial), geometry.dot(away, self.tangent))
            height += face["area"] * geometry.dot(away, self.wall.axis)
        ratio = seen * self.radius / (reach ** 2 * drawn)
        if abs(abs(ratio) - 1) > _AREA:
            raise Unsupported("the faces at its depth don't go around the cylinder as far as its profiles")
        across = self.radius * math.atan2(ratio.imag, ratio.real) - self.start
        across -= self.around * round(across / self.around)
        up = height / total - self.base - geometry.dot(self.up, _turned([mx / area, my / area], turn))
        return [across * a + up * b for a, b in zip(self.across, self.up)]

    def _span(self, regions, turn, shift):
        across = [self.start + geometry.dot(self.across, [a + b for a, b in zip(_turned(p, turn), shift)])
                  for loops in regions for _outer, _chain, polygon in loops for p in polygon]
        return min(across), max(across)

    def plane(self, regions, turn, shift):
        s, wall = self.sketch, self.wall
        low, high = self._span(regions, turn, shift)
        if high - low >= self.around * (1 - 1e-6):
            raise Unsupported("its profiles go all the way around the cylinder")
        gap = self.radius - geometry.dot(_sub(s.origin, wall.at), self.radial)
        if not turn and shift == [0, 0] and abs(gap) <= _TOUCH and low < 0 < high:
            return None
        # The copy touches the wall in the middle of the profiles, so it's on the wall wherever they are.
        middle = (low + high) / 2
        turned = middle / self.radius
        radial = _along([0, 0, 0], (math.cos(turned), self.radial), (math.sin(turned), self.tangent))
        tangent = _along([0, 0, 0], (-math.sin(turned), self.radial), (math.cos(turned), self.tangent))
        ways = [_turned([1, 0], turn), _turned([0, 1], turn)]
        across = self.start + geometry.dot(self.across, shift) - middle
        up = self.base + geometry.dot(self.up, shift)
        return dict(origin=_along(wall.at, (up, wall.axis), (self.radius, radial), (across, tangent)),
                    **{key: _along([0, 0, 0], (geometry.dot(way, self.across), tangent),
                                   (geometry.dot(way, self.up), wall.axis))
                       for key, way in zip(("x_dir", "y_dir"), ways)})


def _surface(face):
    """The surface a face is on, with the side the material isn't on."""
    wall = getattr(face, "geometry", None)
    kind = "" if wall is None else type_name(wall)
    if kind == "Cone":
        raise Unsupported("it goes onto a cone; SolidCraft projects a sketch straight onto a cone and "
                          "doesn't roll it, so the outline would get another size")
    if kind not in ("Plane", "Cylinder"):
        raise Unsupported(f"it goes onto a curved face ({kind or 'of unknown type'}), and only flat faces and "
                          "cylinders can be checked")
    at = face.pointOnFace
    ok, out = face.evaluator.getNormalAtPoint(at)
    if not ok:
        raise Unsupported("Fusion does not give the direction perpendicular to the face being embossed")
    return (_Flat if kind == "Plane" else _Round)(face, geometry.normalize(units.vector3(out)), units.point3_mm(at))


def _holder(faces, point):
    """The index of the one face that a point (mm) is on."""
    import adsk.core
    spot = adsk.core.Point3D.create(*(v / units.CM_TO_MM for v in point))
    found = []
    for n, face in enumerate(faces):
        ok, at = face.evaluator.getParameterAtPoint(spot)
        if ok and face.evaluator.isParameterOnFace(at):
            found.append(n)
    if len(found) != 1:
        raise Unsupported(f"one of its profiles is over {len(found)} of its {len(faces)} faces, so it isn't known "
                          "which face takes it")
    return found[0]


def read(feature, tid, name, suppressed, ctx):
    """The step with its faces as they are just before it, for settle()."""
    def refuse(why):
        raise Unsupported(f"EmbossFeature {name}: {why}") from None

    if suppressed:
        refuse("a suppressed emboss has no result to check")
    if getattr(ctx, "read_only", False):
        refuse("a linked design's timeline isn't rolled, so its result can't be compared with the bodies before it")
    try:
        profiles, faces = items(_required(feature, "profiles")), items(_required(feature, "inputFaces"))
        stated = units.cm_to_mm(param_value(_required(feature, "depth")))
        placed = {key: param_value(_required(feature, key))
                  for key in ("horizontalDistance", "verticalDistance", "rotationAngle")}
        depth, turn = float(stated), float(placed["rotationAngle"])
        moves = [float(units.cm_to_mm(placed[key])) for key in ("horizontalDistance", "verticalDistance")]
        if not all(map(math.isfinite, (depth, turn, *moves))) or not depth:
            refuse("its depth must not be zero, and its placement must be known")
        if not faces:
            refuse("Fusion gives no face that it goes onto")
        surfaces = [_surface(face) for face in faces]
        if not all(surfaces[0].same(other) for other in surfaces[1:]):
            refuse(f"it goes onto {len(faces)} faces that aren't all in one plane or on one cylinder")
        outlines, texts = None, []
        if any(type_name(p) == "SketchText" for p in profiles):
            outlines, refs, texts = text_profiles(profiles, tid, name, ctx, _profile_refs)
            sid, regions = outlines["id"], _text_regions(outlines, refs)
        else:
            sid, refs = _profile_refs(profiles, ctx)
            regions = _profile_regions(profiles)
        sketch = _Sketch((outlines or ctx.sketch_entries[sid])["plane"])
        views = surfaces[0].takes(sketch)
        moved = max(map(abs, moves)) > 1e-8 or abs(turn) > 1e-9
        on = [0] * len(regions)
        if len(faces) > 1:
            # Where a moved sketch lands is only known from the result, when these faces have changed.
            if moved:
                refuse("it goes onto several faces and is moved or turned on them, so it isn't known which face "
                       "takes which profile")
            if len(views) > 1:
                refuse("its sketch goes through the axis of the bore, so it isn't known which side takes it")
            on = [_holder(faces, views[0].spot(next(inner_spots([loop[2] for loop in loops])))) for loops in regions]
        picks = [(units.point3_mm(inner_point(face)), str(face.body.name)) for face in faces]
        volumes = {str(face.body.name): float(face.body.volume) * units.CM3_TO_MM3 for face in faces}
    except Unsupported as why:
        refuse(str(why).split(f"EmbossFeature {name}: ")[-1])
    except StopIteration:
        refuse("no point is proven inside one of its profiles")
    entry = _native_item(tid, name, suppressed, "emboss", dict(
        sketch=sid, profiles=refs, face=picks[on[0]][0], targets=[picks[on[0]][1]], depth=abs(stated),
        mode="emboss" if depth > 0 else "deboss"))
    entry["_laid"] = dict(views=views, regions=regions, on=on, picks=picks, volumes=volumes, depth=depth, moves=moves,
                          turn=turn if abs(turn) > 1e-9 else 0.0, moved=moved, outlines=outlines, texts=texts)
    for key, value in placed.items():
        formulas.leave_out(entry, key, value)  # it only shows in where the copy of the sketch lies
    if outlines:
        entry["_path_sketches"] = [outlines]
    if type_name(faces[0].geometry) == "Cylinder":
        ctx.still_sketches.add(sid)  # its plane has to touch the wall, which stays where it is
    return entry


def _raised(view, feature, depth):
    """The faces at the depth, with what is compared of them."""
    found = []
    for face in items(_required(feature, "faces")):
        if type_name(face.geometry) not in ("Plane", "Cylinder"):
            continue
        at = face.pointOnFace
        ok, out = face.evaluator.getNormalAtPoint(at)
        if ok and view.raised(face, geometry.normalize(units.vector3(out)), units.point3_mm(at), depth):
            edges = items(face.edges)
            if not edges:
                raise Unsupported("a face at its depth has no edges to check")
            found.append(dict(area=float(face.area) * units.CM2_TO_MM2, center=units.point3_mm(face.centroid),
                              points=[units.point3_mm(v.geometry) for v in items(face.vertices)]
                              + [units.point3_mm(edge.pointOnEdge) for edge in edges]))
    return found


def _snapped(shift, moves):
    """The shift with each part that agrees with a length the step states set to that length."""
    stated = [0.0, *moves, *(-v for v in moves)]
    nearest = [min(stated, key=lambda value: abs(value - part)) for part in shift]
    return nearest if all(abs(a - b) <= _PLACE for a, b in zip(nearest, shift)) else shift


def _fits(view, check, faces, turn):
    """The shift with which the turned sketch gives exactly these faces. Raises Unsupported."""
    shift = _snapped(view.shift(check["regions"], turn, faces, check["depth"]), check["moves"])
    if not check["moved"] and view.around is None and shift != [0, 0] or len(check["picks"]) > 1 and shift != [0, 0]:
        raise Unsupported("it does not lie straight over its profiles")
    curves = [curve for loops in check["regions"] for _outer, chain, _polygon in loops for curve in chain]
    rounds = [0] if view.around is None else [0, view.around, -view.around]
    for face in faces:
        for point in face["points"]:
            laid = [a - b for a, b in zip(view.lay(point), shift)]
            spots = [_turned([a + way * b for a, b in zip(laid, getattr(view, "across", [0, 0]))], -turn) for way in rounds]
            if not any(_on_curve(spot, kind, curve) for spot in spots for kind, curve in curves):
                raise Unsupported("an edge of a face at its depth leaves the outline of its profiles, so Fusion "
                                  "didn't lay the sketch on the face as SolidCraft does")
    return shift


def settle(feature, entry, ctx):
    """Prove where the sketch lies on the face and write the step so. `feature` reads as it is just
    after the step. Returns (the sketches to put before the step, the notes to give)."""
    name, check = entry["name"], entry.pop("_laid")
    try:
        return _settle(feature, entry, ctx, check)
    except Unsupported as why:
        raise Unsupported(f"EmbossFeature {name}: {why}") from None


def _settle(feature, entry, ctx, check):
    name, depth, regions, params = entry["name"], check["depth"], check["regions"], entry["parameters"]
    area = _measure(regions)[0]
    problem = view = shift = turn = None
    for view in check["views"]:
        faces = _raised(view, feature, depth)
        larger, high = view.grown(depth)
        if abs(sum(face["area"] for face in faces) - area * larger) > _AREA * area * larger:
            raise Unsupported("the faces at its depth do not have the area of its profiles")
        for turn in dict.fromkeys((check["turn"], -check["turn"])):
            try:
                shift = _fits(view, check, faces, turn)
                break
            except Unsupported as why:
                problem = problem or why
        if shift is not None:
            break
    if shift is None:
        raise problem
    after = {}
    for body in items(_required(feature, "bodies")):
        after.setdefault(str(body.name), []).append(float(body.volume) * units.CM3_TO_MM3)
    for body, before in check["volumes"].items():
        mine = [loops for loops, face in zip(regions, check["on"]) if check["picks"][face][1] == body]
        if not mine:
            continue
        change = _measure(mine)[0] * high
        if len(after.get(body, [])) != 1 or abs(after[body][0] - before - change) > _VOLUME * abs(change):
            raise Unsupported("the volume does not change by its profiles times its depth")

    notes = [f"Info: {name}: text {words} is exported as its outline curves; it keeps "
             "its shape but can't be edited as text" for words in check["texts"]]
    used = sorted(set(check["on"]))
    rows, steps = [], []
    for face in used:
        # SolidCraft looks for the wall at the line that the sketch touches, so each face has its own.
        mine = [loops for loops, on in zip(regions, check["on"]) if on == face]
        plane, sid, suffix = view.plane(mine, turn, shift), params["sketch"], f"f{len(steps) + 1}"
        if plane and check["outlines"] and len(used) == 1:
            formulas.fix_plane(check["outlines"], plane)  # its sketch is this step's own
        elif plane:
            alone = len(used) == 1
            row = copied_row(ctx, sid, f"{entry['id']}_laid{'' if alone else suffix}",
                             name if alone else f"{name}_{suffix}")
            formulas.fix_plane(row, plane)
            sid = row["id"]
            rows.append(row)
        point, body = check["picks"][face]
        refs = [ref for ref, on in zip(params["profiles"], check["on"]) if on == face]
        steps.append((suffix, {"parameters": dict(params, sketch=sid, profiles=refs, face=point, targets=[body])}))
    if rows and not check["outlines"]:
        notes.append(f"Info: {name}: SolidCraft gets a copy of its sketch where Fusion laid it on the face; a "
                     "change to the first sketch doesn't change the copy")
    entry.update(_split_steps(dict(entry), steps, ctx) if len(steps) > 1 else steps[0][1])
    return rows, notes
