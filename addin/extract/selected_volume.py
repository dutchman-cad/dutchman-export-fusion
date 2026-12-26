"""A trial extrusion of a closed, straight pocket selected by its boundary faces."""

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
        return _read(faces, tid)
    except (AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError, features.Unsupported):
        return None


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
