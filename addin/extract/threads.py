"""The label of a cosmetic thread: its size, class, hand, and length.

A cosmetic thread is exported in two steps. An offset of its faces gives the cylinders the size
that Fusion gave them (features.settle_thread), and SolidCraft's own cosmetic thread, which changes
no shape, then says which thread it is. A label that can't be stated is left out with a note: the
shape doesn't depend on it.
"""

import math

from . import geometry, units
from .common import items

_SAME = 1e-4  # mm between two radii, axes, or ends that are one


def _off_axis(point, cylinder):
    """How far a point (mm) is from the axis of a cylinder, as features._thread_cylinder gives it."""
    _radius, _inside, origin, axis = cylinder
    apart = [b - a for a, b in zip(origin, point)]
    along = geometry.dot(apart, axis)
    return math.dist(apart, [along * v for v in axis])


def on_several(ends, cylinders, refuse):
    """What a partial thread on several faces states for all of them. `ends` has the length, offset,
    and start point of each face on its own. None when the faces don't share their start: Fusion
    names one end, and SolidCraft takes one point for it, so which part of each face is threaded
    isn't known. The size of the cylinders is, because Fusion resizes each of them as a whole."""
    first = cylinders[0]
    for other in cylinders[1:]:
        if abs(other[0] - first[0]) > _SAME:
            refuse('on faces of different radius')
        if other[1] != first[1]:
            refuse('on a hole and a shaft at once')
    start = geometry.dot(ends[0]['from'], first[3])
    for end, other in zip(ends[1:], cylinders[1:]):
        if (abs(abs(geometry.dot(other[3], first[3])) - 1) > 1e-9 or _off_axis(other[2], first) > _SAME
                or abs(geometry.dot(end['from'], first[3]) - start) > _SAME):
            return None
    return ends[0]


def label(info, picks, parameters):
    """What the thread is called, read before the step. `parameters` are those of solid.thread;
    the emitter writes Fusion's name for the size as SolidCraft does."""
    return {'bodies': [pick['body'] for pick in picks],
            'parameters': {'standard': str(getattr(info, 'threadType', None) or ''),
                           **{key: value for key, value in parameters.items() if key != 'faces'}}}


def label_step(feature, entry, stated, resized, ctx):
    """The step that labels the cylinders, read just after the thread, where they have their new
    size. None, with a note, when no point on them can be read."""
    from .features import Unsupported, inner_point
    name = entry['name']
    try:
        points = [units.point3_mm(inner_point(face)) for face in items(feature.faces)]
    except (AttributeError, RuntimeError, TypeError, ValueError, Unsupported):
        points = []
    if not points or len(points) != len(stated['bodies']):
        ctx.warn(f"Info: {name}: its cylinders have their size, but no point on them can be read to label them "
                 f"as {stated['parameters']['designation']}")
        return None
    return {'id': f"{entry['id']}_label" if resized else entry['id'],
            'name': f'{name} (cosmetic)' if resized else name, 'suppressed': False, 'kind': 'thread',
            'parameters': {'faces': [{'body': body, 'point': point} for body, point in zip(stated['bodies'], points)],
                           **stated['parameters']}}
