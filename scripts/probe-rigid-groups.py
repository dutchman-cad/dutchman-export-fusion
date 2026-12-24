"""Fusion probe: how does a rigid group name its members?

Run it from Fusion's Scripts and Add-Ins dialog with a design open that has rigid groups, best one with
linked subassemblies. It only reads. It changes nothing, saves nothing, and opens no dialog. The answer is
written to the Text Commands window.

For every rigid group, also those of linked designs, it says:
- how many members Fusion lists, and how many of them come without an occurrence
- whether the component that owns the group is a member itself
- the same two facts when the group is seen through each placement of its component
- which subassemblies it names without naming every part inside them
- what Fusion says about the state of the group, and whether a member is suppressed
"""
import traceback

import adsk.core
import adsk.fusion


def listed(group):
    """(the members, None for one without an occurrence)"""
    found = group.occurrences
    return [found.item(i) for i in range(found.count)]


def suppressed(occurrence):
    try:
        return bool(occurrence.timelineObject.isSuppressed)
    except Exception:
        return False


def below(occurrence):
    """Every occurrence inside this one, by its full path."""
    names = []
    for child in occurrence.childOccurrences:
        names.append(child.fullPathName)
        names += below(child)
    return names


def members(say, lead, owner, found):
    there = [member for member in found if member is not None]
    itself = [member.fullPathName for member in there if member.component == owner]
    say(f"{lead}: {len(found)} members, {len(found) - len(there)} without an occurrence; "
        f"the owner itself: {itself or 'not listed'}")
    names = {member.fullPathName for member in there}
    for member in there:
        if suppressed(member):
            say(f"      suppressed: {member.fullPathName}")
        inner = below(member)
        left = [name for name in inner if name not in names]
        if left and member.component != owner:
            say(f"      {member.fullPathName}: {len(left)} of the {len(inner)} occurrences in it aren't named")


def run(_context):
    app = adsk.core.Application.get()
    say = app.log
    try:
        design = adsk.fusion.Design.cast(app.activeProduct)
        if not design:
            say("Open a design first.")
            return
        root = design.rootComponent
        owners, seen = [root], {root.entityToken}
        placed = root.allOccurrences
        for i in range(placed.count):
            component = placed.item(i).component
            key = f"{component.parentDesign.parentDocument.name}/{component.entityToken}"
            if key not in seen:
                seen.add(key)
                owners.append(component)
        for owner in owners:
            groups = owner.rigidGroups
            for i in range(groups.count):
                group = groups.item(i)
                top = owner == owner.parentDesign.rootComponent
                say(f"{owner.name}/{group.name}: owned by {'the top' if top else 'an inner'} component of its design, "
                    f"suppressed={group.isSuppressed}")
                try:
                    entry = group.timelineObject
                    say(f"    state {entry.healthState}: {entry.errorOrWarningMessage!r}")
                except Exception as exc:
                    say(f"    its state can't be read: {exc}")
                try:
                    members(say, "    seen from its component", owner, listed(group))
                except Exception as exc:
                    say(f"    its members can't be read: {exc}")
                for j in range(placed.count):
                    placement = placed.item(j)
                    if placement.component != owner:
                        continue
                    try:
                        view = group.createForAssemblyContext(placement)
                        members(say, f"    seen through {placement.fullPathName}", owner, listed(view))
                    except Exception as exc:
                        say(f"    seen through {placement.fullPathName}: {type(exc).__name__}: {exc}")
        say("Done.")
    except Exception:
        say(traceback.format_exc())
