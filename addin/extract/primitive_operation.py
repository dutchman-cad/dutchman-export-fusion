"""Works out what a primitive step did when Fusion doesn't give its operation.

Fusion's box step has no `operation`. The bodies just before and just after the step show it: a new
body, or bodies that grew by the primitive, shrank by it, or became the overlap. Each of these is
tested against the volumes, the centers of mass, and the corners, and a test only fails when the
operation could not have given that result. So the one that is left is the one that ran. When two
are left, or none, the step is refused.

Everything here is plain numbers in mm, because Fusion's objects go stale when the timeline moves.
"""

import itertools
import math

from . import features, units
from .bodies import _properties
from .common import items

# How far a volume or a center of mass may be off, as a share of the sizes involved. Fusion's highest
# accuracy is better than this. A wider limit can only leave two answers, never pick a wrong one.
_SHARE = 1e-5
_NEAR = 1e-3  # mm: a corner this close to the primitive's surface is on it
_CELL = 1e-2  # mm: the grid that corners are looked up in

_LEAD = "Fusion doesn't give the operation of this step, and "


def refuse(why):
    raise features.Unsupported(_LEAD + why)


def _corners(body):
    """Every vertex, and those where three or more edges meet, or None when they can't be read.
    A vertex on a plain circle isn't a corner: Fusion may drop it when the circle is cut."""
    try:
        points, corners = [], []
        for vertex in items(body.vertices):
            point = units.point3_mm(vertex.geometry)
            if not all(math.isfinite(v) for v in point):
                return None
            points.append(point)
            if len(items(vertex.edges)) >= 3:
                corners.append(point)
        return points, corners
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return None


def read_bodies(component, when):
    """The solid bodies of the part at the timeline's current position, by name."""
    try:
        bodies = items(component.bRepBodies)
        solids = [(str(body.name), body) for body in bodies if getattr(body, "isSolid", True)]
    except (AttributeError, RuntimeError):
        refuse(f"the bodies just {when} it can't be read")
    found = {}
    for name, body in solids:
        if name in found:
            refuse(f"two bodies just {when} it have the name {name}, so they can't be told apart")
        try:
            properties = _properties(body)
            volume = float(properties.volume) * units.CM3_TO_MM3
            center = units.point3_mm(properties.centerOfMass)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            volume, center = math.nan, []
        if not math.isfinite(volume) or volume <= 0 or not all(math.isfinite(v) for v in center):
            refuse(f"the volume or center of mass of {name} just {when} it can't be read")
        found[name] = dict(volume=volume, center=center, corners=_corners(body))
    return found


class _Solid:
    """The primitive itself: a box, cylinder, sphere, or torus."""

    def __init__(self, shape):
        self.kind, self.center = shape["shape"], shape["center"]
        self.axes, self.sizes = shape.get("axes"), shape.get("sizes")
        self.axis, self.radius = shape.get("axis"), shape.get("radius")
        self.height, self.major = shape.get("height"), shape.get("major")
        if self.kind == "box":
            self.volume = math.prod(self.sizes)
            self.reach = math.hypot(*self.sizes) / 2
        elif self.kind == "cylinder":
            self.volume = math.pi * self.radius ** 2 * self.height
            self.reach = math.hypot(self.radius, self.height / 2)
        elif self.kind == "sphere":
            self.volume = 4 / 3 * math.pi * self.radius ** 3
            self.reach = self.radius
        else:
            self.volume = 2 * math.pi ** 2 * self.major * self.radius ** 2
            self.reach = self.major + self.radius

    def depth(self, point, filled=False):
        """How far inside the surface the point is; negative outside. `filled` closes the hole of a
        torus: the center of mass of a piece of it can be there."""
        away = [a - b for a, b in zip(point, self.center)]
        if self.kind == "box":
            return min(size / 2 - abs(features._dot(away, axis)) for size, axis in zip(self.sizes, self.axes))
        if self.kind == "sphere":
            return self.radius - math.hypot(*away)
        along = features._dot(away, self.axis)
        out = math.sqrt(max(features._dot(away, away) - along ** 2, 0))
        if self.kind == "cylinder":
            return min(self.height / 2 - abs(along), self.radius - out)
        if filled:
            return min(self.radius - abs(along), self.major + self.radius - out)
        return self.radius - math.hypot(out - self.major, along)


def _same(a, b):
    size = math.hypot(*a["center"]) + a["volume"] ** (1 / 3)
    return (abs(a["volume"] - b["volume"]) <= _SHARE * max(a["volume"], b["volume"])
            and math.dist(a["center"], b["center"]) <= max(1e-4, _SHARE * size))


def _kept(points, after):
    """Whether every one of `points` is still a corner afterward."""
    cells = {tuple(math.floor(v / _CELL) for v in point) for point in after}
    return all(any(cell in cells for cell in itertools.product(
        *({math.floor((v - _NEAR) / _CELL), math.floor((v + _NEAR) / _CELL)} for v in point)))
        for point in points)


def _fitting(solid, before, after):
    """The operations that can turn the bodies `before` into the bodies `after`."""
    old, new = sum(b["volume"] for b in before), sum(b["volume"] for b in after)
    close = _SHARE * (old + new + solid.volume)
    # First moments about the primitive's center, so its own moment is zero.
    far = solid.reach + max(math.dist(b["center"], solid.center) for b in before + after)
    close_moment = 2 * close * far

    def moment(bodies):
        return [sum(b["volume"] * (b["center"][i] - solid.center[i]) for b in bodies) for i in range(3)]

    def piece(volume, turn):
        """Whether a piece of the primitive can have this volume and first moment."""
        if volume < -close:
            return False
        if volume <= close:
            return math.hypot(*turn) <= 2 * close_moment
        middle = [c + t / volume for c, t in zip(solid.center, turn)]
        return solid.depth(middle, filled=True) >= -(close_moment / volume + _NEAR)

    def overlap(volume, turn):
        return (volume <= old + close and piece(volume, turn)
                and piece(solid.volume - volume, [-t for t in turn]))

    lost = [a - b for a, b in zip(moment(before), moment(after))]
    points = [point for body in after for point in body["corners"][0]]
    corners = [point for body in before for point in body["corners"][1]]
    depths = [solid.depth(point) for point in points]
    hollow = not any(depth > _NEAR for depth in depths)
    within = not any(depth < -_NEAR for depth in depths)
    fits = []
    # Joined bodies become one, and no corner is left inside the primitive.
    if len(after) == 1 and hollow and overlap(old + solid.volume - new, lost):
        fits.append("join")
    # A cut leaves nothing inside the primitive, and changes nothing outside it.
    if hollow and overlap(old - new, lost) and _kept(
            [p for p in corners if solid.depth(p) < -_NEAR], points):
        fits.append("cut")
    # An intersect leaves nothing outside the primitive, and changes nothing inside it.
    if within and overlap(new, moment(after)) and _kept(
            [p for p in corners if solid.depth(p) > _NEAR], points):
        fits.append("intersect")
    return fits


def settle(entry, shape, before, after):
    """Put the operation in `entry`. Returns the names of the bodies that the step changed."""
    solid = _Solid(shape)
    changed = [name for name in before if name not in after or not _same(before[name], after[name])]
    results = [name for name in after if name in changed or name not in before]
    if not changed and not results:
        refuse("no body of this part changed at it, so its bodies don't show the operation")
    if not changed:
        made = after[results[0]]
        if len(results) != 1 or not _same(made, dict(volume=solid.volume, center=solid.center)):
            refuse(f"the new bodies ({', '.join(results)}) don't have the volume and center of mass of the primitive")
        entry.update(operation="new", body_name=results[0])
        return []
    if shape.get("from_body"):
        raise features.Unsupported("box join/cut/intersect: Fusion does not give the original box position and dimensions")
    if not results:
        refuse(f"nothing is left of the bodies it changed ({', '.join(changed)}), so they don't show the operation")
    unread = [name for name in changed if before[name]["corners"] is None]
    unread += [name for name in results if after[name]["corners"] is None and name not in unread]
    if unread:
        refuse(f"the corners of {', '.join(unread)} can't be read, so its bodies don't show the operation")
    fits = _fitting(solid, [before[name] for name in changed], [after[name] for name in results])
    if not fits:
        refuse(f"no join, cut, or intersect with the primitive gives the change of {', '.join(changed)}")
    if len(fits) > 1:
        refuse(f"more than one fits the change of {', '.join(changed)}: {' and '.join(fits)}")
    if entry["kind"] == "extrude":
        entry["targets"] = changed
    elif len(changed) != len(before):
        # A revolve in the model has no list of the bodies it works on.
        others = ", ".join(name for name in before if name not in changed)
        raise features.Unsupported(f"{fits[0]}: the model can't state that this step leaves {others} as it is")
    entry.update(operation=fits[0], body_name=None)
    return changed
