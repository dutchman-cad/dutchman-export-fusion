"""A trial cut of a closed pocket selected by its boundary faces: a straight one as an extrusion, one that is
round about a single axis as a revolution."""

import math
from types import SimpleNamespace

from . import features, geometry, units
from .common import items, type_name


def read(faces, tid):
    """Return sketch, cut and repeatable seed, or None without changing a refusal.

    The selected shell must have just one open rim in a plane parallel to its
    floor. This is evidence for a trial, never a proof of the resulting solid.
    Fusion objects are consumed here, before any timeline move.
    """
    try:
        faces = _pocket(faces)
        return _read(faces, tid) or _turned(faces, tid)
    except (AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError, features.Unsupported):
        return None


def _pocket(faces):
    """The selected faces without flat ones that touch no other selected face. Such a face lies beside the
    pocket, and has nothing to repeat."""
    def meets(a, b):
        return any(features._same_entity(b, other) for edge in items(a.edges) for other in items(edge.faces))
    kept = [face for face in faces if type_name(face.geometry) != 'Plane'
            or any(meets(face, other) for other in faces if other is not face)]
    return kept if 1 < len(kept) < len(faces) else faces


def _turned(faces, tid):
    """The cut of a pocket whose faces are all round about one axis, from its flat floor to its flat mouth."""
    floors = [face for face in faces if type_name(face.geometry) == 'Plane' and len(items(face.edges)) == 1]
    if len(floors) != 1 or len({str(face.body.name) for face in faces}) != 1:
        return None
    floor, rest = floors[0], [face for face in faces if face is not floors[0]]
    _origin, x, _y, normal = features._profile_frame(floor)
    way, side = units.vector3(normal), units.vector3(x)
    start = items(floor.edges)[0]
    centre = units.point3_mm(start.geometry.center)

    def place(edge):
        """How far a circle is from the floor, and its radius (mm)."""
        circle = edge.geometry
        if type_name(circle) != 'Circle3D' or not _along(circle.normal, way):
            raise ValueError  # not a circle about the axis
        return _height(circle.center), units.cm_to_mm(circle.radius)

    def _height(point):
        """How far a point of the axis is from the floor (mm)."""
        delta = [a - b for a, b in zip(units.point3_mm(point), centre)]
        height = geometry.dot(delta, way)
        if math.dist(delta, [height * part for part in way]) > _AXIS:
            raise ValueError
        return height

    here, lines, arcs = place(start), [], []
    if abs(here[0]) > _AXIS:
        return None
    lines.append(dict(id='l1', start=[0.0, 0.0], end=[here[1], 0.0], construction=False))
    order, edge = ['l1'], start
    while rest:
        face = next((face for face in rest if any(features._same_entity(edge, own) for own in items(face.edges))), None)
        own = items(face.edges) if face is not None else []
        if len(own) != 2:
            return None
        rest.remove(face)
        edge = next(other for other in own if not features._same_entity(edge, other))
        there, surface, kind = place(edge), face.geometry, type_name(face.geometry)
        ends = dict(start=[here[1], here[0]], end=[there[1], there[0]], construction=False)
        if kind == 'Sphere':
            middle = [0.0, _height(surface.origin)]
            angles = [math.atan2(end[1] - middle[1], end[0]) for end in (ends['start'], ends['end'])]
            if angles[0] > angles[1]:
                ends['start'], ends['end'] = ends['end'], ends['start']
            arcs.append(dict(id=f'a{len(arcs) + 1}', center=middle, radius_mm=units.cm_to_mm(surface.radius),
                             sweep_deg=math.degrees(abs(angles[1] - angles[0])), **ends))
            order.append(arcs[-1]['id'])
        elif kind in ('Plane', 'Cylinder', 'Cone'):
            if not _along(surface.normal if kind == 'Plane' else surface.axis, way):
                return None
            lines.append(dict(id=f'l{len(lines) + 1}', **ends))
            order.append(lines[-1]['id'])
        else:
            return None
        here = there
    depth, mouth = here
    if depth <= _AXIS or len(order) < 2:
        return None  # the floor of a pocket looks at its mouth
    for ends in ((mouth, depth), (0.0, depth)), ((0.0, depth), (0.0, 0.0)):
        lines.append(dict(id=f'l{len(lines) + 1}', start=list(ends[0]), end=list(ends[1]), construction=False))
        order.append(lines[-1]['id'])
    sketch = dict(kind='sketch', id=tid + '_profile', name='Model face profile', suppressed=False, visible=False,
                  plane=dict(origin=centre, x_dir=side, y_dir=way), lines=lines, arcs=arcs, circles=[], points=[])
    name = tid + '_cut'
    cut = dict(id=name, name=name, kind='revolve', suppressed=False, sketch=sketch['id'],
               profiles=[dict(loops=[dict(outer=True, curves=order)])],
               axis=dict(type='sketch_line', entity=order[-1], point=centre, direction=way),
               angle_deg=360.0, angle2_deg=0.0, symmetric=False, operation='cut', body_name=None,
               targets=[str(floor.body.name)])
    return [sketch, cut], SimpleNamespace(objectType='RevolveFeature', name=name, operation=1, faces=faces)


_AXIS = 1e-5  # mm, how well the circles have to stand on one axis


def _along(direction, way):
    return abs(abs(geometry.dot(geometry.normalize(units.vector3(direction)), way)) - 1) < 1e-8


def _read(faces, tid):
    if len(faces) < 2 or any(type_name(f.geometry) not in ('Plane', 'Cylinder') for f in faces):
        return None
    bodies = {str(f.body.name) for f in faces}
    if len(bodies) != 1:
        return None
    edges = []
    for face in faces:
        for edge in items(face.edges):
            if not any(features._same_entity(edge, old) for old in edges):
                edges.append(edge)
    if not edges:
        return None
    rim = []
    for edge in edges:
        adjacent = items(edge.faces)
        count = sum(any(features._same_entity(f, other) for other in adjacent) for f in faces)
        if count == 1:
            rim.append(edge)
        elif count != 2:
            return None
    if not rim:
        return None
    answers = []
    for floor in faces:
        if type_name(floor.geometry) != 'Plane':
            continue
        if any(any(features._same_entity(edge, other) for other in rim) for edge in items(floor.edges)):
            continue
        origin, x, y, normal = features._profile_frame(floor)
        n, o = units.vector3(normal), units.vector3(origin)
        sides = [f for f in faces if f is not floor]
        straight = True
        for side in sides:
            surface = side.geometry
            axis = surface.normal if type_name(surface) == 'Plane' else surface.axis
            alignment = abs(geometry.dot(geometry.normalize(units.vector3(axis)), n))
            if (alignment > 1e-8 if type_name(surface) == 'Plane' else abs(alignment - 1) > 1e-8):
                straight = False
                break
        if not straight:
            continue
        points = []
        for edge in rim:
            curve = edge.geometry
            if type_name(curve) == 'Line3D':
                points += [units.vector3(curve.startPoint), units.vector3(curve.endPoint)]
            elif type_name(curve) in ('Circle3D', 'Arc3D'):
                if abs(abs(geometry.dot(geometry.normalize(units.vector3(curve.normal)), n)) - 1) > 1e-8:
                    break
                points.append(units.vector3(curve.center))
            else:
                break
        else:
            depths = [geometry.dot([a-b for a, b in zip(point, o)], n) for point in points]
            if not depths or min(depths) <= 1e-6 or max(depths) - min(depths) > 1e-6:
                continue
            # The floor's outward normal points into a pocket. Its extrusion removes
            # the same volume again at the seed position, then the pattern copies it.
            sketch, regions = features._face_profile(floor, tid)
            name = tid + '_cut'
            cut = dict(id=name, name=name, kind='extrude', suppressed=False,
                       sketch=sketch['id'], profiles=regions, operation='cut',
                       taper_deg=0.0, start_offset_mm=0.0, body_name=None,
                       targets=list(bodies), extent=geometry.extrude_extent('one_side', units.cm_to_mm(depths[0])))
            seed = SimpleNamespace(objectType='ExtrudeFeature', name=name, operation=1, faces=faces)
            answers.append(([sketch, cut], seed))
    return answers[0] if len(answers) == 1 else None
