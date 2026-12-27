"""A drilled hole at the edge of a plate, or around a narrower hole, also written as a turned cut."""

import math

from . import features, geometry, units
from .common import items, type_name

_NEAR = 1e-6  # mm


def _whole_mouth(faces, position, way):
    """Whether the hole's own wall starts with a full circle. None without a wall on its axis."""
    found = None
    for face in faces:
        surface = face.geometry
        if type_name(surface) != "Cylinder":
            continue
        if abs(geometry.dot(geometry.normalize(units.vector3(surface.axis)), way)) < 1 - 1e-9:
            continue
        offset = [a - b for a, b in zip(units.point3_mm(surface.origin), position)]
        along = geometry.dot(offset, way)
        if math.dist(offset, [along * part for part in way]) > _NEAR:
            continue
        rims = []
        for edge in items(face.edges):
            points, _ = features._edge_line(edge)
            heights = [geometry.dot([a - b for a, b in zip(point, position)], way) for point in points]
            rims.append((min(heights), max(heights), type_name(edge.geometry) == "Circle3D"))
        if not rims:
            continue
        start = min(low for low, _high, _whole in rims)
        found = bool(found) or any(whole and high - start <= _NEAR for _low, high, whole in rims)
    return found


def _around_a_hole(faces, position, way, radius):
    """Whether the floor of the hole is a ring: a narrower hole was already there, so its center is in the air."""
    for wall in faces:
        if type_name(wall.geometry) != "Cylinder":
            continue
        for edge in items(wall.edges):
            for floor in items(edge.faces):
                if type_name(floor.geometry) not in ("Plane", "Cone"):
                    continue
                for rim in items(floor.edges):
                    circle = rim.geometry
                    if type_name(circle) != "Circle3D" or units.cm_to_mm(circle.radius) > radius - _NEAR:
                        continue
                    offset = [a - b for a, b in zip(units.point3_mm(circle.center), position)]
                    along = geometry.dot(offset, way)
                    if along > _NEAR and math.dist(offset, [along * part for part in way]) <= _NEAR:
                        return True
    return False


def _turned(entry, position, number):
    """One hole as half of its outline, turned once around its axis."""
    way, radius, depth = entry["direction"], entry["diameter_mm"] / 2, entry["extent"]["distance_mm"]
    tip = entry.get("tip_angle_deg", 180)
    end = depth + (radius / math.tan(math.radians(tip / 2)) if tip < 180 - 1e-9 else 0)
    least = min(range(3), key=lambda axis: abs(way[axis]))
    side = geometry.normalize(geometry.cross(way, [float(axis == least) for axis in range(3)]))
    corners = [[0.0, 0.0], [end, 0.0], [depth, radius], [0.0, radius]]
    lines = [dict(id=f"l{n + 1}", start=corners[n], end=corners[(n + 1) % 4], construction=False) for n in range(4)]
    label = "" if number is None else f"_{number}"
    tid, name = entry["id"] + "_turned" + label, entry["name"] + label
    sketch = dict(id=tid + "_profile", name=name + " profile", kind="sketch", suppressed=False, visible=False,
                  plane=dict(origin=position, x_dir=way, y_dir=side), lines=lines, arcs=[], circles=[], points=[])
    cut = dict(id=tid, name=name, kind="revolve", suppressed=False, sketch=sketch["id"],
               profiles=[dict(loops=[dict(outer=True, curves=["l1", "l2", "l3", "l4"])])],
               axis=dict(type="sketch_line", entity="l1", point=position, direction=way),
               angle_deg=360.0, angle2_deg=0.0, symmetric=False, operation="cut", body_name=None)
    return [sketch, cut]


def settle(feature, entry):
    """SolidCraft drills only from a point on a face. Give a hole beside one a cut of the same shape as another way."""
    if entry["hole_type"] != "simple" or entry["extent"]["type"] != "distance" or "_more_steps" in entry:
        return
    try:
        faces, positions = items(feature.sideFaces), entry["positions"]
        way, radius = entry["direction"], entry["diameter_mm"] / 2
        if all(_whole_mouth(faces, position, way) is not False
               and not _around_a_hole(faces, position, way, radius) for position in positions):
            return
        steps = [step for n, position in enumerate(positions, 1)
                 for step in _turned(entry, position, n if len(positions) > 1 else None)]
    except (AttributeError, RuntimeError, TypeError, ValueError, features.Unsupported):
        return
    entry.setdefault("other_ways", []).append({"if_shape_differs": True, "steps": steps})
