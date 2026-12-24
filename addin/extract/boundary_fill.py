"""Reads Boundary Fill: selected cells between solid bodies and planes that become a new body, are
joined to the bodies they touch, or are cut out of the tools they are in.

Fusion states neither which bodies a join or a cut changes nor what it calls them. The bodies just
before the step and just after it show that: their names, volumes, and boxes, and on which side of
them a point of each selected cell is. Checks are in cm, like Fusion's API.
"""

from . import geometry, units
from .common import items, native, type_name
from .features import (Unsupported, _box, _native_item, _plane_there, _raw, _reference, _removal, _required)

# adsk.fusion.FeatureOperations.
_OPERATIONS = {0: "join", 1: "cut", 3: "new"}
_INSIDE, _OUTSIDE = 0, 2  # adsk.fusion.PointContainment
_SAME = 1e-6  # relative: a volume that didn't change


def _refuse(name, why):
    raise Unsupported(f"BoundaryFillFeature {name}: {why}")


def _tools(feature, name, ctx):
    """The tool bodies by name, and the tool planes."""
    bodies, planes = [], []
    for picked in _raw(_required(feature, "tools")):
        tool = native(picked)
        if type_name(tool) == "BRepBody":
            if getattr(tool, "isSolid", True) is False:
                _refuse(name, f"its tool {tool.name} is a surface body, and SolidCraft fills between solid "
                              "bodies and planes only")
            if str(tool.name) not in ctx.named_bodies:
                _refuse(name, f"no exported step names its tool body {tool.name}")
            bodies.append(str(tool.name))
            continue
        plane = getattr(tool, "geometry", None)
        if type_name(plane) == "Plane":
            plane = _plane_there(_reference(picked, feature, ctx, f"BoundaryFillFeature {name}: a tool plane"),
                                 plane)
        normal = geometry.normalize(units.vector3(plane.normal)) if type_name(plane) == "Plane" else [0, 0, 0]
        if not geometry.dot(normal, normal) > 0.99:
            _refuse(name, "a tool is neither a body nor a plane")
        axis = next((i for i in range(3) if abs(normal[i]) > 1 - 1e-9), None)
        planes.append(dict(origin=units.point3_mm(plane.origin), normal=normal) if axis is None else
                      dict(base=("YZ", "XZ", "XY")[axis], offset_mm=units.point3_mm(plane.origin)[axis]))
    if not bodies:
        _refuse(name, "SolidCraft needs a body among the tools")
    if len(set(bodies)) != len(bodies):
        _refuse(name, "two of its tool bodies have the same name")
    return bodies, planes


def extract_boundary_fill(feature, tid, name, suppressed, ctx):
    """The tools and the selected cells, with the marker just before the step."""
    if suppressed:
        _refuse(name, "a suppressed fill has no result to check")
    operation = _OPERATIONS.get(int(_required(feature, "operation")))
    if operation is None:
        _refuse(name, "only a fill that makes a new body, joins, or cuts is supported")
    if operation != "new" and getattr(ctx, "read_only", False):
        _refuse(name, "a linked design is only read at its end, and the bodies a join or a cut changes show "
                      "only around the step")
    bodies, planes = _tools(feature, name, ctx)
    tries, volumes, boxes = [], [], []
    for cell in items(_required(feature, "bRepCells")):
        if not cell.isSelected:
            continue
        solid = cell.cellBody
        box = _box(solid, f"BoundaryFillFeature {name}")
        # A cell is a temporary body. Fusion answers wrongly whether a point is inside one, and can
        # end when asked again, so its points are checked on the bodies of the design.
        tries.append([units.vector3(solid.physicalProperties.centerOfMass),
                      [(low + high) / 2 for low, high in zip(*box)]])
        volumes.append(float(solid.volume))
        boxes.append(box)
    if not tries:
        _refuse(name, "no selected cells")
    entry = _native_item(tid, name, suppressed, "boundary_fill", dict(
        tools=bodies, planes=planes, cells=[], remove_tools=bool(_required(feature, "isRemoveTools"))))
    entry["_fill"] = dict(volumes=volumes, tries=tries, boxes=boxes)
    if operation != "new":
        entry["_fill"].update(operation=operation, known=set(ctx.named_bodies),
                              before=_solids(feature, tries, name))
    return entry


# ---- a new body

def _held(box, point, room=1e-6):
    return all(low - room <= v <= high + room for low, v, high in zip(box[0], point, box[1]))


def _around(boxes):
    """The box around all of the boxes."""
    return [[pick(box[side][axis] for box in boxes) for axis in range(3)] for side, pick in enumerate((min, max))]


def _same_box(a, b, near=1e-4):
    return all(geometry.close(now, expected, near) for now, expected in zip(a, b))


def _point_in_cell(made, tries, box, others, name):
    """A point in one cell, in cm: the cell's center of mass, or else the middle of its box.
    SolidCraft picks the cell by it. The point is inside the body `made` of all selected cells and
    outside the boxes of the other ones, so no other cell can hold it."""
    import adsk.core
    codes = []
    for point in tries:
        codes.append(int(made.pointContainment(adsk.core.Point3D.create(*point))))
        if codes[-1] == _INSIDE and not any(_held(other, point) for other in others):
            return point
    shown = lambda values: [round(v, 4) for v in values]
    _refuse(name, f"no point is proven inside a selected cell (in cm: center of mass "
                  f"{shown(tries[0])} has containment {codes[0]}, the middle of the box {shown(tries[1])} has "
                  f"{codes[1]}, box {shown(box[0])} to {shown(box[1])})")


def _settle_new(made, entry, check):
    name, boxes, volume = entry["name"], check["boxes"], sum(check["volumes"])
    if (abs(float(made.volume) - volume) > 1e-4 * volume
            or not _same_box(_box(made, f"BoundaryFillFeature {name}"), _around(boxes))):
        _refuse(name, "the body it made is not its selected cells")
    entry["parameters"]["cells"] = [
        [units.cm_to_mm(v) for v in _point_in_cell(made, tries, boxes[i], boxes[:i] + boxes[i + 1:], name)]
        for i, tries in enumerate(check["tries"])]
    entry["body_name"] = str(made.name)


# ---- a join or a cut

def _solids(feature, tries, name):
    """The solid bodies at the marker by name: volume, box, number of lumps, and for each cell where
    each of its points is."""
    import adsk.core
    found = {}
    for body in items(_required(feature, "parentComponent").bRepBodies):
        if body.isSolid is False:
            continue
        label = str(body.name)
        if label in found:
            _refuse(name, f"two bodies have the name {label}, so it isn't known which one it changes")
        found[label] = dict(
            volume=float(body.volume), box=_box(body, f"BoundaryFillFeature {name}"),
            lumps=getattr(getattr(body, "lumps", None), "count", None),
            codes=[[int(body.pointContainment(adsk.core.Point3D.create(*point))) for point in cell]
                   for cell in tries])
    return found


def _changed(was, now):
    return abs(now["volume"] - was["volume"]) > _SAME * was["volume"] or not _same_box(was["box"], now["box"], 1e-6)


def _near(cells, whole):
    """How far a volume may be from the one that the cells give, so that no whole cell can hide in it."""
    return 1e-4 * min(cells) + 1e-7 * whole


def _cell_points(check, proves, name):
    """For each cell, a point (mm) outside the boxes of the other ones for which `proves` holds. It
    gets the numbers of the cell and of its point."""
    points = []
    for cell, tries in enumerate(check["tries"]):
        others = check["boxes"][:cell] + check["boxes"][cell + 1:]
        point = next((point for at, point in enumerate(tries) if proves(cell, at)
                      and not any(_held(other, point) for other in others)), None)
        if point is None:
            _refuse(name, f"the bodies around the step don't show a point inside selected cell {cell + 1}")
        points.append([units.cm_to_mm(v) for v in point])
    return points


def _settle_join(check, changed, gone, after, tools, removes, name):
    """The body that the cells were joined to, the ones that became part of it, and the cells' points."""
    before, cells = check["before"], check["volumes"]
    if len(changed) != 1:
        _refuse(name, f"it joins, and {len(changed)} bodies changed at the step instead of one")
    target = changed[0]
    now = after[target]
    if now["lumps"] != 1:
        _refuse(name, f"the body {target} that it joins to isn't one connected piece")

    def fits(taken):
        parts = [before[target], *(before[body] for body in taken)]
        whole = sum(part["volume"] for part in parts) + sum(cells)
        return (abs(now["volume"] - whole) <= _near(cells, whole)
                and _same_box(now["box"], _around([part["box"] for part in parts] + check["boxes"])))
    # A body that is gone was joined, or it was a tool that the step removes.
    ways = [gone]
    if removes and set(gone) & set(tools):
        ways.append([body for body in gone if body not in tools])
    ways = [taken for taken in ways if fits(taken)]
    if len(ways) != 1:
        _refuse(name, f"the body {target} after it is not that body with its selected cells")
    taken = ways[0]
    for body in [target, *taken] if taken else ():
        # SolidCraft joins the bodies that the cells touch.
        if not any(all(low <= top + 1e-4 and high >= bottom - 1e-4 for low, high, bottom, top in
                       zip(*before[body]["box"], *cell)) for cell in check["boxes"]):
            _refuse(name, f"it joins {body}, which no selected cell touches")
    points = _cell_points(check, lambda cell, at: now["codes"][cell][at] == _INSIDE and all(
        before[body]["codes"][cell][at] == _OUTSIDE for body in [target, *taken]), name)
    return [target, *taken], points


def _settle_cut(check, changed, after, tools, name):
    """The bodies that the cells were cut out of, and the cells' points."""
    before, held = check["before"], {}
    if not changed:
        _refuse(name, "it cuts, and no body that is left changed at the step")
    for body in changed:
        if body not in tools:
            # A cell lies wholly inside or outside a tool only.
            _refuse(name, f"it cuts {body}, which is not one of its tools, so its cells don't show what it loses")
        was, now = before[body], after[body]
        if now["lumps"] != 1:
            _refuse(name, f"it cuts {body} into separate pieces")
        held[body] = {cell for cell, codes in enumerate(was["codes"])
                      if any(code == _INSIDE and now["codes"][cell][at] == _OUTSIDE for at, code in enumerate(codes))}
        lost = [check["volumes"][cell] for cell in held[body]]
        if not lost or abs(was["volume"] - sum(lost) - now["volume"]) > _near(lost, was["volume"]):
            _refuse(name, f"the body {body} after it is not that body without its selected cells")
    points = _cell_points(check, lambda cell, at: any(
        cell in held[body] and before[body]["codes"][cell][at] == _INSIDE
        and after[body]["codes"][cell][at] == _OUTSIDE for body in changed), name)
    return changed, points


def settle_boundary_fill(feature, entry):
    """Compare what the step left with its cells, and state the cells by points inside them. The
    marker is just after the step."""
    name, check = entry["name"], entry.pop("_fill")
    operation = check.get("operation", "new")
    if operation == "new":
        made = items(_required(feature, "bodies"))
        if len(made) != 1:
            _refuse(name, f"it made {len(made)} bodies, and only one can be named")
        _settle_new(made[0], entry, check)
        return
    parameters, before = entry["parameters"], check["before"]
    tools, removes = parameters["tools"], parameters["remove_tools"]
    after = _solids(feature, check["tries"], name)
    added = [body for body in after if body not in before]
    gone = [body for body in before if body not in after]
    changed = [body for body in before if body in after and _changed(before[body], after[body])]
    if operation == "join" and len(added) == 1 and not changed and set(gone) <= (set(tools) if removes else set()):
        # Its cells touch no body, so they are one of their own.
        _settle_new(next(body for body in items(feature.parentComponent.bRepBodies)
                         if str(body.name) == added[0]), entry, check)
        parameters["remove_tools"] = bool(gone)
        if gone and set(gone) != set(tools):
            _refuse(name, "it removes only some of its tools")
        return
    if added:
        _refuse(name, f"it {operation}s, and the step also made {', '.join(added)}")
    if operation == "join":
        participants, points = _settle_join(check, changed, gone, after, tools, removes, name)
    else:
        participants, points = _settle_cut(check, changed, after, tools, name)
    left = [body for body in gone if body not in participants]
    if left and (not removes or not set(left) <= set(tools)):
        _refuse(name, f"{', '.join(left)} is gone after it, and it isn't a tool that the step removes")
    unknown = [body for body in participants if body not in check["known"]]
    if unknown:
        _refuse(name, f"no exported step names the body it changes: {', '.join(unknown)}")
    # SolidCraft would remove the tools before it changes a body, and Fusion's are gone only after it.
    parameters.update(operation=operation, participants=participants, cells=points, remove_tools=False)
    if left:
        entry["_more_steps"] = [{**step, "bodies": left} for step in _removal(entry, name, left[0])]
