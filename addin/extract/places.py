"""Where the occurrences of a component stand at the timeline's position.

A large assembly has thousands of occurrences, and a step needs the places of one or two
components. Only those are read, and during an export each is read once for each position of the
timeline: with the marker at one position, everything stands where it did there before.
"""

from .common import component_key, items

_READ = None  # (design, marker) -> {component key: [(occurrence path, 3x4 placement in mm)]}


def begin():
    """Start an export. Returns what `end` takes, so an export inside another one keeps its reads."""
    global _READ
    before = _READ
    _READ = {} if before is None else before
    return before


def end(before):
    global _READ
    _READ = before


def placed(root, component):
    """(occurrence path, placement) for every occurrence of `component` below `root`."""
    from .assembly import matrix_mm
    from .joints import occurrence_path
    key = component_key(component)
    read = _at_marker(root)
    if read is not None and key in read:
        return read[key]
    by_component = getattr(root, "allOccurrencesByComponent", None)
    if by_component is not None:
        found = items(by_component(component))
    else:
        every = getattr(root, "allOccurrences", None) or getattr(root, "occurrences", None)
        found = [each for each in items(every) if component_key(each.component) == key]
    rows = [(occurrence_path(each), matrix_mm(each.transform2)) for each in found]
    if read is not None:
        read[key] = rows
    return rows


def _at_marker(root):
    """What has been read at the timeline's position, or None when nothing is kept."""
    if _READ is None:
        return None
    try:
        marker = int(root.parentDesign.timeline.markerPosition)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return None  # without a position, nothing tells when the places change
    return _READ.setdefault((component_key(root), marker), {})
