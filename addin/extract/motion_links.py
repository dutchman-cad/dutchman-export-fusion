"""Relations between joints and parts that aren't joints: motion links, contact sets, and tangent
relationships.

SolidCraft has the same thing as a motion link: one value of a joint follows one value of another,
as `ratio * value + offset`, in degrees and mm. link() works that out. What Fusion states for a
motion link isn't confirmed, though, so why_left_out() names each link, and none is exported yet.
"""
from .common import items
from .joints import ANGLES

UNCONFIRMED = ("Fusion's values for its ratio and its direction aren't confirmed, and a wrong ratio would "
               'move the parts wrongly')


def link(first, second, step, moves, reverse=False):
    """The motion link of two exported joints. While the first one moves by `step`, the second one
    moves by `moves`, in degrees for an angle and in mm for a length.

    `first` and `second` are (the exported joint, which of its values). The offset is chosen so that
    both joints keep the values they stand at: SolidCraft sets the second one when it opens the design.
    """
    names = [str(row['name']) for row, _ in (first, second)]
    if names[0] == names[1]:
        raise ValueError(f'it links the joint {names[0]} with itself')
    stands = []
    for row, channel in (first, second):
        # An as-built joint has no values: where its parts stand counts as zero.
        values = row.get('values') or [0.0] * len(row.get('limits') or [])
        if not 0 <= channel < len(values):
            raise ValueError(f"the joint {row['name']} has no motion number {channel + 1}")
        stands.append(values[channel])
    if not step or not moves:
        raise ValueError('it moves one of its joints by nothing')
    ratio = (-moves if reverse else moves) / step
    return dict(a=names[0], ia=first[1], b=names[1], ib=second[1], ratio=ratio,
                offset=stands[1] - ratio*stands[0])


def only_motion(row):
    """Which value of an exported joint a link means, when it has just one."""
    count = len(row.get('limits') or [])
    if count != 1:
        raise ValueError(f"the joint {row['name']} has {count} motions, and which one is linked isn't known")
    return 0


def is_angle(row, channel):
    return channel in ANGLES.get(row['type'], ())


def why_left_out(entity):
    """Why a motion link isn't exported, with the joints it links where Fusion names them."""
    names = []
    for member in ('jointOne', 'jointTwo'):
        try:
            names.append(str(getattr(entity, member).name))
        except (AttributeError, RuntimeError):
            break
    return (f"it links {' and '.join(names)}; " if len(names) == 2 else '') + UNCONFIRMED


def _listed(owner, member):
    """(what a collection holds, why it couldn't be read or None)."""
    try:
        return items(getattr(owner, member, None)), None
    except (RuntimeError, TypeError) as exc:
        return [], str(exc)


def _is_out(entity):
    try:
        return bool(getattr(entity, 'isSuppressed', False))
    except RuntimeError:
        return False


def left_out(design, components, said=()):
    """Name every contact set and tangent relationship. Returns (Info notes, warnings).

    `said` is what was said already. A tangent relationship has a place in the timeline, too.
    """
    notes, warnings = [], []

    def name(owner, member, what, lost):
        found, failure = _listed(owner, member)
        where = str(getattr(owner, 'name', '') or 'the design')
        if failure:
            notes.append(f"Info: {where}: its {what}s could not be read: {failure}; skipped")
        for entity in found:
            title = str(getattr(entity, 'name', what))
            label = f"{where}/{title}"
            # The timeline names it with the design it is in, not with its component.
            if any(f'/{title}: ' in text and what in text.replace('TangentRelationship', what) for text in said):
                continue
            if _is_out(entity):
                notes.append(f"Info: {label}: suppressed {what} skipped")
            else:
                warnings.append(f"{label}: the {what} isn't carried over; {lost}")

    for component in components:
        name(component, 'tangentRelationships', 'tangent relationship',
             'its parts keep their places, but no longer slide along each other')
    name(design, 'contactSets', 'contact set',
         'its parts keep their places, but can be moved through each other')
    return notes, warnings
