"""Finite cuts for whole round holes selected by a face pattern, only in a trial."""

import copy
import math
from types import SimpleNamespace

from . import features, geometry, units
from .common import items, type_name


def read(faces, tid):
    """Return independent hole rows and their seeds, or keep the caller's refusal.

    Circular rims, surface areas, shared edges, and measured bounds at a curved
    opening account for every selected face. No feature history, tessellation,
    or through-all cut is used.
    All Fusion properties are read inside this guard, before the timeline moves.
    """
    try:
        return _read(faces, tid)
    except (AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError,
            OverflowError, features.Unsupported):
        return None


def _vector(value):
    result = units.vector3(value)
    if not all(math.isfinite(v) for v in result):
        raise ValueError()
    return result


def _unit(value):
    result = geometry.normalize(_vector(value))
    if geometry.dot(result, result) < .99:
        raise ValueError()
    return result


def _sub(a, b):
    return [x - y for x, y in zip(a, b)]


def _same(a, b):
    return features._same_entity(a, b)


def _area(face, expected):
    actual = float(face.area)
    if (not math.isfinite(actual) or not math.isfinite(expected) or expected <= 0
            or abs(actual - expected) > 1e-6 * expected):
        raise ValueError()


def _rims(face):
    rims = []
    for edge in items(face.edges):
        curve = edge.geometry
        if type_name(curve) == 'Line3D':
            # A periodic wall can have a seam, incident only to that same face.
            adjacent = items(edge.faces)
            if not adjacent or not all(_same(face, other) for other in adjacent):
                raise ValueError()
            continue
        if type_name(curve) != 'Circle3D':
            raise ValueError()
        radius = float(curve.radius)
        if not math.isfinite(radius) or radius <= 0:
            raise ValueError()
        rims.append(SimpleNamespace(edge=edge, center=_vector(curve.center),
                                    axis=_unit(curve.normal), radius=radius))
    return rims


def _on_axis(point, origin, axis):
    delta = _sub(point, origin)
    return math.hypot(*geometry.cross(delta, axis)) <= 1e-6


def _trimmed_rims(face):
    """Bound a round wall's curved opening by its measured box, never by a guessed depth.

    Only an axis parallel to a box axis gives its axial extrema directly. One
    complete circular rim must remain; the other boundary must meet a curved
    tube wall. The finite cylinder encloses that boundary. Only the part trial
    can show that copying this cut into the other positions removes the same
    material. In particular, these bounds say nothing about a blind pocket.
    """
    surface = face.geometry
    if type_name(surface) != 'Cylinder' or face.isParamReversed is not True:
        raise ValueError()
    axis, origin, radius = _unit(surface.axis), _vector(surface.origin), float(surface.radius)
    coordinate = max(range(3), key=lambda i: abs(axis[i]))
    if abs(abs(axis[coordinate]) - 1) > 1e-12 or not math.isfinite(radius) or radius <= 0:
        raise ValueError()
    circles, curved = [], []
    for edge in items(face.edges):
        kind = type_name(edge.geometry)
        if kind == 'Circle3D':
            circles.append(edge)
        elif kind == 'Line3D':
            if not items(edge.faces) or any(not _same(face, f) for f in items(edge.faces)):
                raise ValueError()
        elif kind in ('NurbsCurve3D', 'Ellipse3D'):
            others = [f for f in items(edge.faces) if not _same(face, f)]
            if (len(others) != 1 or type_name(others[0].geometry) != 'Cylinder'
                    or abs(geometry.dot(_unit(others[0].geometry.axis), axis)) > 1 - 1e-9):
                raise ValueError()
            curved.append(edge)
        else:
            raise ValueError()
    if len(circles) != 1 or len(curved) != 1:
        raise ValueError()
    if any(not _same(face, other) and type_name(other.geometry) != 'Plane'
           for other in items(circles[0].faces)):
        raise ValueError()
    circle = circles[0].geometry
    center = _vector(circle.center)
    circle_radius = float(circle.radius)
    if (not math.isfinite(circle_radius) or not _on_axis(center, origin, axis)
            or abs(circle_radius - radius) > 1e-6
            or abs(abs(geometry.dot(_unit(circle.normal), axis)) - 1) > 1e-9):
        raise ValueError()
    box = face.boundingBox
    low, high = _vector(box.minPoint), _vector(box.maxPoint)
    boundary = curved[0].boundingBox
    a, b = _vector(boundary.minPoint)[coordinate], _vector(boundary.maxPoint)[coordinate]
    start = center[coordinate]
    if (any(lo > hi for lo, hi in zip(low, high)) or a > b
            or a < low[coordinate] - 1e-6 or b > high[coordinate] + 1e-6
            or not (start < a or start > b)):
        raise ValueError()
    # Both ends of the wall, including the curved edge, account for its bounds.
    end = b if start < a else a
    if (abs(min(start, end) - low[coordinate]) > 1e-6
            or abs(max(start, end) - high[coordinate]) > 1e-6):
        raise ValueError()
    area = float(face.area)
    shortest, longest = sorted((abs(a - start), abs(b - start)))
    if (not math.isfinite(area) or not 2 * math.pi * radius * shortest <= area
            <= 2 * math.pi * radius * longest):
        raise ValueError()
    rims = []
    for level in (start, end):
        point = list(center)
        point[coordinate] = level
        rims.append(SimpleNamespace(edge=SimpleNamespace(faces=[face]), center=point, axis=axis, radius=radius))
    return rims


def _read(faces, tid):
    if not faces or any(_same(face, other) for i, face in enumerate(faces) for other in faces[:i]):
        return None
    data = []
    for face in faces:
        kind = type_name(face.geometry)
        if kind not in ('Cylinder', 'Plane', 'Cone'):
            return None
        trimmed = False
        try:
            rims = _rims(face)
        except ValueError:
            rims, trimmed = _trimmed_rims(face), True
            if any(_same(other, selected) for edge in items(face.edges) for other in items(edge.faces)
                   if not _same(other, face) for selected in faces):
                return None  # the bounded opening must not hide a selected connecting face
        if not rims:
            return None
        body = face.body
        if body.isSolid is not True or not str(body.name):
            return None
        data.append(SimpleNamespace(face=face, kind=kind, rims=rims, body=body, neighbors=set(), trimmed=trimmed))
    # Use shared topology, not proximity, to keep distinct holes separate.
    for i, a in enumerate(data):
        for j, b in enumerate(data[:i]):
            if any(_same(r.edge, s.edge) for r in a.rims for s in b.rims):
                if not _same(a.body, b.body):
                    return None
                a.neighbors.add(j)
                b.neighbors.add(i)
    left, rows, seeds, groups = set(range(len(data))), [], [], []
    while left:
        group, pending = set(), [min(left)]
        while pending:
            index = pending.pop()
            if index not in group:
                group.add(index)
                pending.extend(data[index].neighbors - group)
        left -= group
        groups.append(group)
        made = _hole([data[i] for i in sorted(group)], tid, len(rows))
        if not made:
            return None
        rows.extend(made)
        seeds.extend(SimpleNamespace(objectType='HoleFeature', name=row['name']) for row in made)
    # A missing connecting ring must not turn one incomplete stepped hole into
    # two apparently complete holes that happen to share an axis and an end.
    for i, group in enumerate(groups):
        for j in group:
            a = data[j]
            if a.kind != 'Cylinder':
                continue
            axis = _unit(a.face.geometry.axis)
            origin = _vector(a.face.geometry.origin)
            low, high = sorted(geometry.dot(r.center, axis) for r in a.rims)
            for other in groups[:i]:
                for k in other:
                    b = data[k]
                    if (b.kind != 'Cylinder' or not _same(a.body, b.body)
                            or abs(abs(geometry.dot(axis, _unit(b.face.geometry.axis))) - 1) > 1e-9
                            or not _on_axis(_vector(b.face.geometry.origin), origin, axis)):
                        continue
                    lo, hi = sorted(geometry.dot(r.center, axis) for r in b.rims)
                    if min(high, hi) >= max(low, lo) - 1e-6:
                        return None
    return rows, seeds


def _hole(group, tid, number):
    cylinders = [d for d in group if d.kind == 'Cylinder']
    if not cylinders:
        return None
    origin = _vector(cylinders[0].face.geometry.origin)
    axis = _unit(cylinders[0].face.geometry.axis)
    open_rims, caps, chamfers = [], [], []
    for d in group:
        for rim in d.rims:
            if (abs(abs(geometry.dot(rim.axis, axis)) - 1) > 1e-9
                    or not _on_axis(rim.center, origin, axis)):
                return None
            rim.level = geometry.dot(_sub(rim.center, origin), axis)
            adjacent = [other for other in group
                        if any(_same(rim.edge, r.edge) for r in other.rims)]
            if len(adjacent) == 1:
                if d.kind not in ('Cylinder', 'Cone'):
                    return None
                # A rim along an unselected continuation of the wall is not
                # an opening of a whole hole.
                if any(not _same(d.face, other) and type_name(other.geometry) != 'Plane'
                       for other in items(rim.edge.faces)):
                    return None
                open_rims.append(rim)
            elif len(adjacent) != 2:
                return None
        surface = d.face.geometry
        if d.kind in ('Cylinder', 'Cone'):
            if (abs(abs(geometry.dot(_unit(surface.axis), axis)) - 1) > 1e-9
                    or not _on_axis(_vector(surface.origin), origin, axis)):
                return None
        if d.kind == 'Cylinder':
            radius = float(surface.radius)
            if (not math.isfinite(radius) or radius <= 0
                    or d.face.isParamReversed is not True or len(d.rims) != 2):
                return None
            if any(abs(r.radius - radius) > 1e-6 for r in d.rims):
                return None
            d.low, d.high = sorted(r.level for r in d.rims)
            d.radius = radius
            if not d.trimmed:
                _area(d.face, 2 * math.pi * radius * (d.high - d.low))
        elif d.kind == 'Plane':
            if (len(d.rims) not in (1, 2)
                    or abs(abs(geometry.dot(_unit(surface.normal), axis)) - 1) > 1e-9
                    or max(r.level for r in d.rims) - min(r.level for r in d.rims) > 1e-6):
                return None
            radii = sorted(r.radius for r in d.rims)
            _area(d.face, math.pi * (radii[-1] ** 2 - (radii[0] ** 2 if len(radii) == 2 else 0)))
            if len(d.rims) == 1:
                caps.append(d)
        else:
            if len(d.rims) not in (1, 2):
                return None
            # As in face_moves, the tangent plane gives the cone's apex without
            # assuming which reference circle Fusion uses for its origin.
            point = _vector(d.face.pointOnFace)
            ok, normal = d.face.evaluator.getNormalAtPoint(d.face.pointOnFace)
            if not ok:
                return None
            normal = _unit(normal)
            delta = _sub(point, origin)
            radial = _sub(delta, [geometry.dot(delta, axis) * v for v in axis])
            slope = geometry.dot(normal, axis)
            if abs(slope) < 1e-9 or geometry.dot(normal, radial) >= 0:
                return None
            d.apex = geometry.dot(normal, delta) / slope
            rim = d.rims[0]
            height = abs(d.apex - rim.level)
            if len(d.rims) == 1:
                _area(d.face, math.pi * rim.radius * math.hypot(rim.radius, height))
                caps.append(d)
            else:
                a, b = sorted(d.rims, key=lambda r: r.radius)
                height = abs(a.level - b.level)
                if (height <= 1e-6 or b.radius - a.radius <= 1e-6
                        or (a.level - d.apex) * (b.level - d.apex) <= 0
                        or abs(a.radius * abs(b.level - d.apex)
                               - b.radius * abs(a.level - d.apex)) > 1e-6):
                    return None
                _area(d.face, math.pi * (a.radius + b.radius) * math.hypot(b.radius - a.radius, height))
                # Only the wider rim may open at the mouth. Interior cones are
                # not a countersink and cannot be stated by these hole rows.
                if not any(b is r for r in open_rims) or any(a is r for r in open_rims):
                    return None
                chamfers.append(d)
    if len(chamfers) > 1 or (any(d.trimmed for d in group) and len(group) != 1):
        return None
    mouth = None
    if chamfers:
        inner, mouth = sorted(chamfers[0].rims, key=lambda r: r.radius)
        open_rims = [inner if r is mouth else r for r in open_rims]
    if not (len(open_rims) == 2 and not caps or len(open_rims) == 1 and len(caps) == 1):
        return None
    cylinders.sort(key=lambda d: d.low)
    if any(abs(a.high - b.low) > 1e-6 for a, b in zip(cylinders, cylinders[1:])):
        return None
    low, high = cylinders[0].low, cylinders[-1].high
    if any(min(abs(r.level - low), abs(r.level - high)) > 1e-6 for r in open_rims):
        return None
    # A cap must close the opposite end from the mouth; all other flat faces
    # must be the rings between two consecutive cylindrical walls.
    forward = (abs(inner.level - low) <= 1e-6 if mouth else
               not caps or abs(open_rims[0].level - low) <= 1e-6)
    end = high if forward else low
    if caps and abs(caps[0].rims[0].level - end) > 1e-6:
        return None
    for d in group:
        if d.kind == 'Plane' and len(d.rims) == 2:
            beside = [c for c in cylinders if any(_same(a.edge, b.edge) for a in c.rims for b in d.rims)]
            if len(beside) != 2 or abs(beside[0].high - beside[1].low) > 1e-6:
                return None
    if caps and caps[0].kind == 'Cone' and (caps[0].apex - end) * (1 if forward else -1) <= 1e-6:
        return None
    direction = axis if forward else geometry.negate(axis)
    ordered = cylinders if forward else cylinders[::-1]
    rows = []
    for cylinder in ordered:
        level = cylinder.low if forward else cylinder.high
        name = f'{tid}_hole{number + len(rows) + 1}'
        tip = 180.0
        if cylinder is ordered[-1] and caps and caps[0].kind == 'Cone':
            tip = math.degrees(2 * math.atan2(cylinder.radius, abs(caps[0].apex - end)))
        rows.append(dict(id=name, name=name, kind='hole', suppressed=False, hole_type='simple',
                         positions=[[units.cm_to_mm(p + level * v) for p, v in zip(origin, axis)]],
                         direction=direction, diameter_mm=units.cm_to_mm(cylinder.radius) * 2,
                         extent=dict(type='distance', distance_mm=units.cm_to_mm(cylinder.high - cylinder.low)),
                         tip_angle_deg=tip))
    if mouth:
        first = ordered[0]
        if abs(first.radius - inner.radius) > 1e-6:
            return None
        row = rows[0]
        row['hole_type'] = 'countersink'
        row['positions'] = [[units.cm_to_mm(p + mouth.level * v) for p, v in zip(origin, axis)]]
        row['extent']['distance_mm'] += units.cm_to_mm(abs(mouth.level - inner.level))
        row['countersink_diameter_mm'] = units.cm_to_mm(mouth.radius) * 2
        row['countersink_angle_deg'] = math.degrees(2 * math.atan2(
            mouth.radius - inner.radius, abs(mouth.level - inner.level)))
    return rows


def pattern(feature, faces, tid, ctx):
    """Read holes only when the pattern's own counts, distances and axes read too."""
    recovered = read(faces, tid)
    if recovered is None:
        return None
    try:
        rows, seeds = recovered
        kind = type_name(feature)
        reader = {'RectangularPatternFeature': features.extract_rectangular_pattern,
                  'CircularPatternFeature': features.extract_circular_pattern}.get(kind)
        if reader is None:
            return None
        # Preflight must not add formula warnings to the first, refused reading.
        trial_ctx = copy.copy(ctx)
        trial_ctx.warnings = list(ctx.warnings)
        entry = reader(feature, tid, tid, False, trial_ctx, seeds=seeds)
        if 'measure' in entry['_pattern']:
            raise ValueError()
        return rows, seeds
    except (AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError,
            OverflowError, features.Unsupported):
        raise features.Unsupported() from None
