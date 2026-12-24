"""An edge flange's bend position, width, and Straight relief, read from the bend that Fusion made.

What the flange's definition says is only a claim until the bend shows it. With the marker just after
the flange, the bend's cylinders give the stretch of the edge that they cover, and how far inside the
edge the bend starts. So neither the sign and order of Fusion's width distances nor the meaning of a
bend position has to be assumed. docs/fusion-steps.md lists the options.
"""

import math

from . import formulas, units
from .common import items, token, type_name
from .features import (_FLANGE_FULL, Unsupported, _cross, _dot, _overridden, _rule_mm, _rule_signature,
                       _sheet_rule, _split_steps, _sub, _xyz_mm)

LEGACY, TANGENT_TO_SIDE = 0, 4
# The bend positions that are one of SolidCraft's and a shift from there.
SHIFTED = (LEGACY, TANGENT_TO_SIDE)
_SAME = 1e-4   # mm between two setbacks that are one
_PLACE = 1e-3  # mm between where a bend starts and where it was worked out to start


def shifted_start(number, angle, radius, thickness):
    """SolidCraft's position nearest to a Fusion bend position, how far out from there the bend has
    to move, and how far inside the picked edge it starts then (all in mm, the angle in radians).

    With inner radius R, thickness T, and bend angle a:
    Tangent to Side starts the bend R + T inside the edge at every angle, so that the bend's outer
    cylinder touches the side of the sheet. SolidCraft's `tangent` starts it at (R + T) sin(a) below
    90 degrees, and at R + T from there on.
    Legacy starts it at R tan(a/2) + T / sin(a). The first part is SolidCraft's `material_outside`.
    """
    if number == TANGENT_TO_SIDE:
        inset = radius + thickness
        return "tangent", inset * math.sin(min(angle, math.pi / 2)) - inset, inset
    shift = thickness / math.sin(angle)
    return "material_outside", -shift, radius * math.tan(angle / 2) + shift


def place(prefix, number, angle, entry):
    """Write where the bend starts; settle() checks it against the bend."""
    data = entry["_width"]
    if math.sin(angle) < 1e-6:
        raise Unsupported(f"{prefix} is not supported yet with a bend of 180 degrees")
    position, offset, data["inset"] = shifted_start(number, angle, data["radius"], data["thickness"])
    data["place"] = prefix
    entry["parameters"]["position"] = position
    # The offset is only right for this angle and radius, so they can't change without it.
    for key in ("angle", "radius"):
        entry["parameters"][key] = formulas.unstated(entry["parameters"][key])
    if abs(offset) > 1e-9:
        entry["parameters"]["offset"] = round(offset, 9)


def _override_mm(override, *keys):
    values = [_rule_mm(override, key) for key in keys]
    return next((value for value in values if value is not None), None)


def straight_relief(prefix, feature, override, edges, shifted, ctx):
    """The rule that states a Straight relief's size, and the base flange whose rule carries it.

    SolidCraft keeps one relief size for each sheet, on the rule of its base flange, while the shape
    is each flange's own. So a size of the flange's own can only be written when the base flange has
    the same one, or states none.
    """
    if shifted:
        raise Unsupported(f"{prefix} is not supported yet with bend position Tangent to Side or Legacy: "
                          "how deep Fusion cuts the relief there hasn't been measured")
    signature = _rule_signature(_sheet_rule(feature))
    names = {getattr(getattr(edge, "body", None), "name", None) for edge in edges}
    bases = [base for base in ctx.sheet_bases if base.get("body_name") in names]
    records = getattr(ctx, "sheet_rule_records", {})
    if (signature is None or signature[0] is None or len(bases) != 1
            or records.get(bases[0]["id"]) != signature):
        raise Unsupported(f"{prefix} is not supported yet with a different or unverified base rule")
    size = signature[5:7]
    if _overridden(override):
        size = _override_mm(override, "width", "reliefWidth"), _override_mm(override, "depth", "reliefDepth")
    if any(value is None or not math.isfinite(value) or value <= 0 for value in size):
        raise Unsupported(f"{prefix} is not supported yet without its width and depth")
    width, depth = size
    stated = bases[0].get("relief_width_mm"), bases[0].get("relief_depth_mm")
    if None not in stated and any(abs(a - b) > 1e-6 for a, b in zip(stated, size)):
        raise Unsupported(f"{prefix} {width:g} x {depth:g} mm is not supported yet: another relief of this sheet "
                          f"is {stated[0]:g} x {stated[1]:g} mm, and SolidCraft keeps one size for a sheet")
    return dict(base=bases[0], prefix=prefix, width=width, depth=depth, rule=dict(
        thickness=signature[1], bend_radius=signature[2], k_factor=signature[3], unfold_method="k_factor",
        bend_relief_shape="rectangular", relief_width=width, relief_depth=depth))


def _bend_faces(faces, picks, index, radius, thickness):
    """The bend's inner and outer cylinder faces on one edge, as (radius, face, axis point in mm)."""
    def axis_distance(point, pick):
        along = _sub(pick["end"], pick["start"])
        offset = _sub(point, pick["start"])
        t = _dot(offset, along) / _dot(along, along)
        foot = _sub(offset, [t * c for c in along])
        return math.sqrt(_dot(foot, foot))

    along = _sub(picks[index]["end"], picks[index]["start"])
    length = math.sqrt(_dot(along, along))
    along = [c / length for c in along]
    found = []
    for face in faces:
        surface = getattr(face, "geometry", None)
        if surface is None or type_name(surface) != "Cylinder":
            continue
        axis = [surface.axis.x, surface.axis.y, surface.axis.z]
        if math.sqrt(_dot(_cross(axis, along), _cross(axis, along))) > 1e-6:
            continue
        match = [r for r in _bend_radii(radius, thickness) if abs(units.cm_to_mm(surface.radius) - r) < 1e-4]
        origin = _xyz_mm(surface.origin)
        if match and min(range(len(picks)), key=lambda i: axis_distance(origin, picks[i])) == index:
            found.append((match[0], face, origin))
    return found


def _bend_radii(radius, thickness):
    return [r for r in (radius, radius + thickness) if r > 1e-6]


def _check_place(prefix, bend, pick, inset, radius, thickness):
    """Refuse a flange whose bend doesn't start where its bend position was worked out to put it."""
    if pick["wall"] is None or {r for r, _, _ in bend} != set(_bend_radii(radius, thickness)):
        raise Unsupported(f"{prefix} is not supported yet where the bend faces do not show where the bend starts")
    for _, _, origin in bend:
        # The bend starts straight below its axis.
        found = -_dot(_sub(origin, pick["start"]), pick["wall"])
        if abs(found - inset) > _PLACE:
            raise Unsupported(f"{prefix} is not supported yet here: Fusion starts the bend {found:.6g} mm inside "
                              f"the edge, and {inset:.6g} mm was expected")


def _bend_span(prefix, bend, pick, radius, thickness):
    """The stretch of one edge the new bend covers, as what is left of the edge at each end, in mm."""
    along = _sub(pick["end"], pick["start"])
    length = math.sqrt(_dot(along, along))
    along = [c / length for c in along]
    spans = {r: [] for r in _bend_radii(radius, thickness)}
    for r, face, _ in bend:
        stations = [_dot(_sub(_xyz_mm(v.geometry), pick["start"]), along) for v in items(face.vertices)]
        if stations:
            spans[r].append((min(stations), max(stations)))
    found = [span for each in spans.values() for span in each]
    if not all(spans.values()) or any(abs(a - b) > 1e-3 for span in found for a, b in zip(span, found[0])):
        raise Unsupported(f"{prefix} is not supported yet where the bend faces do not give one stretch of the edge")
    low, high = found[0]
    if low < -1e-3 or high > length + 1e-3 or high - low <= 1e-3:
        raise Unsupported(f"{prefix} is not supported yet where the bend runs past its edge")
    return [round(max(low, 0.0), 6), round(max(length - high, 0.0), 6)]


def orient(data, ctx):
    """State for each picked edge whether SolidCraft's start of it is Fusion's start vertex, or None.

    SolidCraft measures start_setback from the end met first walking along the edge with the sheet on
    the left, seen from the side the base flange's thickness grew to. That side goes on across every
    bend, so it's known for any face that smooth faces join to a base flange. This is read with the
    marker just before the flange: its new bend replaces the edge.
    """
    for pick in data["picks"]:
        face, pick["forward"] = pick.pop("face"), None
        if pick["wall"] is None or pick["plate"] is None:
            continue
        seen = _side_of_outline(pick, data["thickness"], ctx)
        if seen is None and face is not None:
            try:
                seen = _side_through_bends(face, data["thickness"], ctx)
            except (AttributeError, RuntimeError, TypeError):
                seen = None
        if seen is not None:
            inward = [-c for c in pick["wall"]]
            walk = _dot(_cross(inward, [seen * c for c in pick["plate"]]), _sub(pick["end"], pick["start"]))
            pick["forward"] = walk > 0 if abs(walk) > 1e-6 else None


def _planes(thickness, ctx):
    """The base flanges of this thickness, each with its sketch, axes, and normal."""
    for base in ctx.sheet_bases:
        sketch = ctx.sketch_entries.get(base["sketch"])
        if sketch is not None and abs(base["thickness_mm"] - thickness) <= 1e-6:
            x, y = sketch["plane"]["x_dir"], sketch["plane"]["y_dir"]
            yield base, sketch, (x, y, _cross(x, y))


def _in_plane(point, sketch, axes):
    offset = _sub(point, sketch["plane"]["origin"])
    return [_dot(offset, axis) for axis in axes]


def _grown_side(normal, height, axes, thickness):
    """1 for a face on the side a base flange grew to, -1 for one on its sketch plane, else None."""
    facing = _dot(normal, axes[2])
    if abs(abs(facing) - 1) > 1e-6:
        return None
    # A face on the sketch plane looks away from the growth direction; one a thickness away, along it.
    if abs(height) <= 1e-3:
        return -1
    if abs(abs(height) - thickness) <= 1e-3 and (height > 0) == (facing > 0):
        return 1
    return None


def _on_outline(points, sketch):
    return any(_on_segment(points, line) for line in sketch["lines"] if not line["construction"])


def _side_of_outline(pick, thickness, ctx):
    """The side of the plate face at an edge that lies on the outline of a base flange."""
    found = set()
    for _, sketch, axes in _planes(thickness, ctx):
        flat = [_in_plane(pick[key], sketch, axes) for key in ("start", "end")]
        if abs(flat[1][2] - flat[0][2]) > 1e-3 or not _on_outline(flat, sketch):
            continue
        found.add(_grown_side(pick["plate"], flat[0][2], axes, thickness))
    found.discard(None)
    return found.pop() if len(found) == 1 else None


def _side_through_bends(face, thickness, ctx):
    """The side of a plate face, from the base flange that smooth faces join it to. A face of the
    base flange is known by its body, its place, and an edge on the sketch's outline."""
    body, found = getattr(face.body, "name", None), set()
    planes = [row for row in _planes(thickness, ctx) if body and row[0].get("body_name") == body]
    waiting, known = [face], {token(face)}
    while planes and waiting:
        other = waiting.pop()
        for each in items(other.tangentiallyConnectedFaces):
            if token(each) not in known:
                known.add(token(each))
                waiting.append(each)
        if type_name(other.geometry) != "Plane":
            continue
        ok, normal = other.evaluator.getNormalAtPoint(other.pointOnFace)
        if not ok:
            return None
        ends = [[_xyz_mm(vertex.geometry) for vertex in (edge.startVertex, edge.endVertex)]
                for edge in items(other.edges) if edge.startVertex is not None and edge.endVertex is not None]
        for _, sketch, axes in planes:
            height = _in_plane(_xyz_mm(other.pointOnFace), sketch, axes)[2]
            side = _grown_side([normal.x, normal.y, normal.z], height, axes, thickness)
            if side is not None and any(
                    _on_outline([_in_plane(point, sketch, axes) for point in pair], sketch) for pair in ends):
                found.add(side)
    return found.pop() if len(found) == 1 else None


def _on_segment(points, line):
    a, b = line["start"], line["end"]
    along = [b[0] - a[0], b[1] - a[1]]
    length = math.hypot(*along)
    if length <= 1e-6:
        return False
    for point in points:
        offset = [point[0] - a[0], point[1] - a[1]]
        station = (offset[0] * along[0] + offset[1] * along[1]) / length
        across = (offset[0] * along[1] - offset[1] * along[0]) / length
        if abs(across) > 1e-3 or station < -1e-3 or station > length + 1e-3:
            return False
    return True


def _check_relief(straight, setbacks, free):
    """Refuse a Straight relief at an end where Fusion's cut hasn't been measured."""
    for setback, ends in zip(setbacks, free):
        if setback <= _SAME and not ends:
            raise Unsupported(f"{straight['prefix']} is not supported yet where the sheet runs on past "
                              "the end of the edge")
        if _SAME < setback < straight["width"] - _SAME:
            raise Unsupported(f"{straight['prefix']} is not supported yet where the {setback:g} mm of sheet beside "
                              f"the bend are narrower than the relief of {straight['width']:g} mm")


def settle(feature, entry, ctx):
    """Check the bend's place and read its width, with the marker just after the flange.

    Returns the step. Edges with other setbacks become steps of their own: SolidCraft has one pair for
    a flange. No two of them meet at a corner, so no corner changes.
    """
    data = entry.pop("_width")
    picks, radius, thickness, label = (data[key] for key in ("picks", "radius", "thickness", "label"))
    faces = items(getattr(feature, "faces", None))
    bends = [_bend_faces(faces, picks, index, radius, thickness) for index in range(len(picks))]
    if "place" in data:
        for bend, pick in zip(bends, picks):
            _check_place(data["place"], bend, pick, data["inset"], radius, thickness)
    if not label:
        return entry
    prefix, straight = f"{type_name(feature)} {entry['name']}: {label}", data["straight"]
    groups = []
    for index, (bend, pick, width) in enumerate(zip(bends, picks, data["widths"])):
        pair = [0.0, 0.0] if width == _FLANGE_FULL else _bend_span(prefix, bend, pick, radius, thickness)
        if straight:
            _check_relief(straight, pair, pick["free"])
        if abs(pair[0] - pair[1]) > _SAME:
            if pick["forward"] is None:
                raise Unsupported(f"{prefix} with unequal offsets is not supported yet except on the outline of a "
                                  "base flange, or where smooth faces join the sheet to one")
            if not pick["forward"]:
                pair.reverse()
        for known, members in groups:
            if all(abs(a - b) <= _SAME for a, b in zip(known, pair)):
                members.append(index)
                break
        else:
            groups.append((pair, [index]))
    if straight:
        straight["base"].update(bend_relief_shape="rectangular", relief_width_mm=straight["width"],
                                relief_depth_mm=straight["depth"])
    parameters = entry["parameters"]
    made = [{**parameters, "edges": [parameters["edges"][index] for index in members],
             "start_setback": pair[0], "end_setback": pair[1]} for pair, members in groups]
    if len(made) == 1:
        parameters.update(made[0])
        return entry
    return _split_steps(entry, [(f"e{n}", {"parameters": {**row, "name": f"{entry['name']}_e{n}"}})
                                for n, row in enumerate(made, 1)], ctx)
