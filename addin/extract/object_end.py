"""An extrude to an object whose target Fusion doesn't give, even with the marker just before it.

The finished extrude can still prove where it ended: when flat end faces, parallel to the sketch and
at one height, cover the whole profile, the step is a distance. Anything else is refused. The
profile is read with the marker just before the step, the end faces with the marker just after it.

A cut or an intersect over a cavity may give a face that the body already had as an end face; that
isn't known. So their end faces must not lie where a flat face of a body was before the step.
"""

import itertools

from . import geometry, units
from .common import items, native, type_name
from .features import Unsupported, _MovedProfile, _profile_frame

GONE = "to-entity extrude: target entity is unavailable"
_AREA = 1e-4  # the part of the profile's area by which the end faces may differ from it
_AWAY = 1e-3  # cm between the middle of the profile and that of the end faces, seen along the extrude
_LEVEL = 1e-4  # mm between two heights that are one


def _area_and_middle(profile):
    """A profile's area in cm2 and its centroid as a point of the model in cm."""
    if type_name(profile) == "BRepFace":
        return profile.area, units.vector3(profile.centroid)
    try:
        import adsk.fusion
        properties = profile.areaProperties(adsk.fusion.CalculationAccuracy.VeryHighCalculationAccuracy)
    except (ImportError, AttributeError, TypeError):
        properties = profile.areaProperties()
    middle = units.vector3(properties.centroid)
    origin, x, y, _normal = (units.vector3(v) for v in _profile_frame(profile))
    return properties.area, [o + middle[0] * a + middle[1] * b for o, a, b in zip(origin, x, y)]


def _flat_height(face, origin_mm, normal):
    """How far along the normal a flat face parallel to the sketch lies, in mm, else None."""
    plane = face.geometry
    if (type_name(plane) != "Plane" or abs(abs(geometry.dot(
            geometry.normalize(units.vector3(plane.normal)), normal)) - 1.0) > 1e-8):
        return None
    return geometry.dot([a - b for a, b in zip(units.point3_mm(plane.origin), origin_mm)], normal)


def _footprint(face, axes):
    """The box around a face along the two axes of the sketch, as two (low, high) pairs in cm."""
    box = face.boundingBox
    corners = list(itertools.product(*zip(units.vector3(box.minPoint), units.vector3(box.maxPoint))))
    spans = [[geometry.dot(corner, axis) for corner in corners] for axis in axes]
    return [(min(span), max(span)) for span in spans]


def _overlap(a, b):
    return all(min(high, other_high) - max(low, other_low) > _AWAY
               for (low, high), (other_low, other_high) in zip(a, b))


def _weighted(pieces):
    """The total area and the common centroid of (area, centroid) pairs."""
    total = sum(area for area, _ in pieces)
    return total, [sum(area * middle[axis] for area, middle in pieces) / total for axis in range(3)]


def before(profiles, side, known_mm, start_offset, bodies=None):
    """What `fill` needs, read with the marker just before the extrude. `side` is None for an extrude
    to one side; with two sides it is the side that ends at the object (0 along the sketch's normal),
    and `known_mm` is the distance of the other one. `bodies` are those a cut or an intersect works
    on, and None for another operation."""
    lead = GONE + ", and "
    if any(isinstance(p, _MovedProfile) for p in profiles):
        raise Unsupported(lead + "its sketch is in another component, so its end faces can't be compared")
    if side is not None and not known_mm > 0:
        raise Unsupported(lead + "its other side doesn't go the opposite way")
    try:
        area, middle = _weighted([_area_and_middle(p) for p in profiles])
        origin, x, y, normal = _profile_frame(profiles[0])
        proof = {"origin": units.point3_mm(origin), "normal": geometry.normalize(units.vector3(normal)),
                 "axes": [geometry.normalize(units.vector3(x)), geometry.normalize(units.vector3(y))],
                 "area": area, "middle": middle, "side": side, "known_mm": known_mm,
                 "start_offset_mm": start_offset, "old": []}
    except (AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
        raise Unsupported(lead + "its profile can't be measured") from None
    if bodies is None:
        return proof
    unread = lead + "the faces its bodies had before the step can't be read"
    if not bodies:
        raise Unsupported(unread)
    try:
        for body in bodies:
            for face in items(native(body).faces):
                face = native(face)
                height = _flat_height(face, proof["origin"], proof["normal"])
                if height is not None:
                    proof["old"].append((height - start_offset, _footprint(face, proof["axes"])))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        raise Unsupported(unread) from None
    return proof


def fill(feature, entry, proof):
    """Give the entry its distance from the end faces of the finished extrude, or refuse it."""
    lead = GONE + ", and "
    normal, side = proof["normal"], proof["side"]
    ends, others = [], []
    try:
        faces = items(feature.endFaces)
        if side is not None:
            faces += items(feature.startFaces)
        for face in faces:
            face = native(face)
            height = _flat_height(face, proof["origin"], normal)
            if height is None:
                raise Unsupported(lead + "the extrude ends on a slanted or curved face")
            height -= proof["start_offset_mm"]
            # With two sides, the faces of the other side lie the other way.
            if side is not None and height * (1 if side == 0 else -1) <= _LEVEL:
                others.append(height)
                continue
            if proof["old"]:
                here = _footprint(face, proof["axes"])
                if any(abs(height - old) <= _LEVEL and _overlap(here, there) for old, there in proof["old"]):
                    raise Unsupported(lead + "an end face lies where the body already had a face, so it "
                                             "may not be where the extrude ends")
            ends.append((height, face.area, units.vector3(face.centroid)))
        if side is not None:
            known = proof["known_mm"] * (-1 if side == 0 else 1)
            # Faces elsewhere, or one lone end at the other side's distance: the sides may run the
            # other way round.
            if (any(abs(height - known) > _LEVEL for height in others)
                    or not others and any(abs(abs(height) - abs(known)) <= _LEVEL for height, _, _ in ends)):
                raise Unsupported(lead + "the end faces don't show which side is which")
        if not ends:
            raise Unsupported(lead + "the extrude has no end face to measure")
        heights = {round(height, 6) for height, _, _ in ends}
        if len(heights) != 1 or abs(min(heights)) <= 1e-6:
            raise Unsupported(lead + "the extrude doesn't end at one height")
        area, middle = _weighted([(a, m) for _, a, m in ends])
        away = [a - b for a, b in zip(middle, proof["middle"])]
        along = geometry.dot(away, normal)
        if (abs(area - proof["area"]) > _AREA * proof["area"]
                or max(abs(a - along * n) for a, n in zip(away, normal)) > _AWAY):
            raise Unsupported(lead + "the end faces don't match the profile, so they don't prove where "
                                     "all of it ends")
    except (AttributeError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
        raise Unsupported(lead + "the end faces of the extrude can't be read") from None
    height = heights.pop()
    if side is None:
        entry["extent"] = geometry.extrude_extent("one_side", height)
    else:
        distances = [proof["known_mm"], proof["known_mm"]]
        distances[side] = abs(height)
        entry["extent"] = geometry.extrude_extent("two_sides", *distances)
