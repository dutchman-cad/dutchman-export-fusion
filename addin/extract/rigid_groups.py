"""Whom a rigid group holds, and which parts and subassemblies hold together through all of them.

A member is known by its occurrence names from the component that owns the group down to it. That
component can be a member itself: its names are then the empty tuple.
"""
from .common import component_key, items


def below_owner(owner, occurrence):
    """The names of a group's member, from the component that owns the group down to it. The empty
    tuple is that component itself, and None is a member that Fusion gives no occurrence for."""
    if occurrence is None:
        return None
    names = []
    while occurrence is not None:
        component = getattr(occurrence, 'component', None)
        # Fusion can name the member through a placement of the owner. What is above that placement
        # tells only where the group was looked at. A component never holds itself, so an
        # occurrence of the owner is the owner, and not a part below it.
        if component is not None and component_key(component) == owner:
            return tuple(names)
        names.insert(0, str(occurrence.name))
        occurrence = getattr(occurrence, 'assemblyContext', None)
    return tuple(names)


def group_members(group, owner, placements):
    """The names of each member, without repeats, and the number of members Fusion gives no occurrence
    for. `placements` are the occurrences of the owner in the open design, or None for one that
    isn't listed.

    Inside a linked design its top component has no occurrence, so the group can't name it there.
    Seen through a placement it has one. That list is used only when it proves what is missing: it
    has the same members and the owner in place of the one without a name.
    """
    found = [below_owner(owner, member) for member in items(group.occurrences)]
    known = list(dict.fromkeys(member for member in found if member is not None))
    nameless = found.count(None)
    if nameless == 1 and () not in known:
        for placement in placements:
            if placement is None:
                continue
            try:
                there = [below_owner(owner, member)
                         for member in items(group.createForAssemblyContext(placement).occurrences)]
            except Exception:
                continue  # it can't be seen from there, and the member stays unnamed
            if len(there) == len(found) and None not in there and set(there) == {(), *known}:
                return [*known, ()], 0
    return known, nameless


class Held:
    """What holds together. Each entry is the place of a part or subassembly, as occurrence names from
    the top. A subassembly without bodies of its own is only a frame, but parts can be held to it."""

    def __init__(self):
        self.above = {}
        self.parts = {}  # the first place of each set -> the part that stands for the set
        self.second = set()  # parts that stand for a set only when there is no other

    def top(self, place):
        """The one place that all places held together share."""
        while self.above.setdefault(place, place) != place:
            place = self.above[place]
        return place

    def part_of(self, place):
        """A part held together with this place, or None."""
        return self.parts.get(self.top(place))

    def add(self, place, part, second=False):
        """Say which exported part stands at the place."""
        if second:
            self.second.add(part)
        self._stand(self.top(place), part)

    def join(self, one, two):
        one, two = self.top(one), self.top(two)
        if one != two:
            self.above[two] = one
            if two in self.parts:
                self._stand(one, self.parts.pop(two))

    def _stand(self, top, part):
        now = self.parts.get(top)
        if now is None or (now in self.second and part not in self.second):
            self.parts[top] = part


def some(names, most=5):
    """The names in a sentence, cut short when there are many."""
    names = list(names)
    return ', '.join(names[:most]) + (f', and {len(names) - most} more' if len(names) > most else '')


def untold_text(untold, nameless, total, owner):
    """Which members of a group can't be told, and why."""
    reasons = list(untold)
    if nameless:
        what = f'{nameless} of them' if untold or nameless > 1 else 'it'
        reasons.append(f'Fusion names no part for {what}, and one without a name can be {owner} itself')
    return f"{len(untold) + nameless} of its {total} members can't be told: {some(reasons, 3)}"
