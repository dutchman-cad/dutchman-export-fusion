"""Components that don't stand on screen where the timeline has them.

A step is read with the marker at the step, where Fusion shows the captured positions as they were
then. Rolling there also undoes a move that was never captured, and puts joints to rest, so for a
component that was moved in one of these ways the marker doesn't show where it was seen when the
step was made. The export's first roll shows which components these are, without another pass over
the timeline.
"""

from .common import component_key, items
from .joints import inverse, occurrence_path

# Why a place can't be known, to follow the names of what stands elsewhere.
WHY = ("moved, or a joint turned, without a captured position, so where it stood at this step "
       "isn't known; capture or revert the position in Fusion and export again")

_IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
_NOTED = {}  # a design's root component -> [(component key, occurrence path, on screen, in the timeline)]


def forget():
    _NOTED.clear()


def note(design, rows):
    """`rows` is runner.placements() as taken from the screen, and the timeline has just been
    rolled. Nothing is kept when everything still stands where it did."""
    found, moved = [], False
    for occurrence, _matrix, cells in rows:
        try:
            key = component_key(occurrence.component)
            path = occurrence_path(occurrence)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            continue  # refused by name where it is placed
        try:
            now = list(occurrence.transform2.asArray())[:12]
        except (AttributeError, RuntimeError, TypeError):
            now = None
        screen = list(cells)[:12]
        moved = moved or _differ(screen, now)
        found.append((key, path, screen, now))
    if moved:
        _NOTED[component_key(design.rootComponent)] = found


def _differ(a, b):
    return b is None or any(abs(x - y) > 1e-7 for x, y in zip(a, b))


def apart(root, one, other, one_path=None, other_path=None):
    """Whether one component stands to the other, on screen, otherwise than the timeline has it.
    Two that were moved together still stand to each other as they did. A path picks one
    occurrence of a component; without it, every occurrence counts."""
    from .assembly import compose
    root_key = component_key(root)
    found = _NOTED.get(root_key)
    if found is None or one == other:
        return False

    def places(key, path):
        if key == root_key:
            return [(_IDENTITY, _IDENTITY)]
        return [(screen, now) for each, where, screen, now in found
                if each == key and (path is None or where == path)]

    for screen, now in places(one, one_path):
        for other_screen, other_now in places(other, other_path):
            if now is None or other_now is None:
                return True
            if _differ(compose(inverse(screen), other_screen), compose(inverse(now), other_now)):
                return True
    return False
